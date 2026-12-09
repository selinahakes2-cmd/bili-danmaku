# -*- coding: utf-8 -*-
"""
存储层：MySQL + PyMySQL。

三张表：
  bili_video  一个视频一行（标题、cid、时长…），元信息缓存
  danmaku     一条弹幕一行，主键就是 B 站的弹幕 id → 天然去重
  sync_log    每次轮询记一行，能看出"什么时候新增了几条"

关键设计：弹幕是"持续增加的流"，所以只能 INSERT IGNORE 增量写，
不能像豆瓣那样先 DELETE 再覆盖（覆盖会把历史全抹掉）。
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pymysql

import config


# ====================================================================== #
# 【板块 1】建表语句
#   作用：第一次启动时自动把三张表建好，重复执行无副作用。
#   原理：IF NOT EXISTS + 主键约束；danmaku.dmid 是主键，
#        所以同一条弹幕插入两次会被 MySQL 直接忽略。
# ====================================================================== #
SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS bili_video (
        bvid          VARCHAR(20)  NOT NULL PRIMARY KEY,
        cid           BIGINT       NOT NULL,
        title         VARCHAR(300) NOT NULL,
        up_name       VARCHAR(100) NOT NULL,
        duration      INT          NOT NULL DEFAULT 0,
        total_danmaku INT          NOT NULL DEFAULT 0,
        total_view    BIGINT       NOT NULL DEFAULT 0,
        cover         VARCHAR(300) NULL,
        updated_at    DATETIME     NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS danmaku (
        dmid      BIGINT       NOT NULL PRIMARY KEY,
        bvid      VARCHAR(20)  NOT NULL,
        progress  INT          NOT NULL DEFAULT 0,
        mode      TINYINT      NOT NULL DEFAULT 1,
        fontsize  TINYINT      NOT NULL DEFAULT 25,
        color     INT          NOT NULL DEFAULT 16777215,
        ctime     BIGINT       NOT NULL DEFAULT 0,
        content   VARCHAR(200) NOT NULL COMMENT '给人看的正文：普通弹幕原文，高级弹幕取出的文字',
        raw       TEXT         NULL     COMMENT '原始内容：高级弹幕是完整 JSON，普通弹幕为 NULL',
        kind      VARCHAR(16)  NOT NULL DEFAULT 'text'
                  COMMENT 'text / advanced / advanced_path / advanced_broken',
        spam      TINYINT      NOT NULL DEFAULT 0 COMMENT '1 = 判定为刷屏（同文高频）',
        created_at DATETIME    NOT NULL,
        KEY idx_dm_bvid_ctime (bvid, ctime),
        KEY idx_dm_bvid_progress (bvid, progress),
        KEY idx_dm_bvid_spam (bvid, spam)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS watch_video (
        bvid      VARCHAR(20)  NOT NULL PRIMARY KEY,
        cid       BIGINT       NOT NULL,
        title     VARCHAR(300) NOT NULL DEFAULT '',
        enabled   TINYINT      NOT NULL DEFAULT 1,
        added_at  DATETIME     NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_log (
        id          BIGINT AUTO_INCREMENT PRIMARY KEY,
        bvid        VARCHAR(20) NOT NULL,
        started_at  DATETIME    NOT NULL,
        finished_at DATETIME    NULL,
        fetched     INT         NOT NULL DEFAULT 0,
        inserted    INT         NOT NULL DEFAULT 0,
        message     VARCHAR(300) NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
]


# ====================================================================== #
# 【板块 2】连接与事务
#   作用：每次操作新建连接（Flask 多线程下最省心），用完必关。
#   原理：PyMySQL 的连接不是线程安全的，线程池共享会串包；
#        100 条弹幕级别的写入，建连接的开销可以忽略。
# ====================================================================== #
def connect():
    return pymysql.connect(
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
        **config.DB_CONFIG
    )


@contextmanager
def transaction():
    """with transaction() as cur: ...  正常结束提交，异常回滚"""
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ping():
    """健康检查用：能连上就 True"""
    try:
        conn = connect()
        conn.close()
        return True
    except Exception:
        return False


# ====================================================================== #
# 【板块 3】初始化
#   作用：建表 + 给老库补新列。
#   原理：
#     · 建表用 IF NOT EXISTS，幂等，重复跑无副作用
#     · CREATE TABLE IF NOT EXISTS 有个坑：表已经存在时它什么都不做，
#       后来加的新列不会自动补上。所以再查一次 information_schema，
#       缺哪列就 ALTER 补哪列（老库平滑升级，不用手动改表）
# ====================================================================== #
# 老库缺列时补的 ALTER 语句：列名 → DDL
MIGRATIONS = {
    "raw": "ALTER TABLE danmaku ADD COLUMN raw TEXT NULL "
           "COMMENT '原始内容：高级弹幕是完整 JSON，普通弹幕为 NULL'",
    "kind": "ALTER TABLE danmaku ADD COLUMN kind VARCHAR(16) NOT NULL DEFAULT 'text' "
            "COMMENT 'text / advanced / advanced_path / advanced_broken'",
    "spam": "ALTER TABLE danmaku ADD COLUMN spam TINYINT NOT NULL DEFAULT 0 "
            "COMMENT '1 = 判定为刷屏（同文高频）'",
}


def init_db():
    with transaction() as cur:
        for statement in SCHEMA_STATEMENTS:
            cur.execute(statement)
        # 补齐老库缺的列
        cur.execute(
            "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'danmaku'",
            (config.DB_CONFIG["database"],),
        )
        existing = {row["COLUMN_NAME"] for row in cur.fetchall()}
        for name, ddl in MIGRATIONS.items():
            if name not in existing:
                cur.execute(ddl)

        # 索引也一样：老表不会因为 CREATE TABLE IF NOT EXISTS 多出新索引
        cur.execute(
            "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'danmaku'",
            (config.DB_CONFIG["database"],),
        )
        indexes = {row["INDEX_NAME"] for row in cur.fetchall()}
        if "idx_dm_bvid_spam" not in indexes:
            cur.execute("ALTER TABLE danmaku ADD KEY idx_dm_bvid_spam (bvid, spam)")


# ====================================================================== #
# 【板块 4】视频元信息写入
#   作用：把 get_video_info() 的结果存起来（没有就插入，有就更新）。
#   原理：ON DUPLICATE KEY UPDATE —— 主键冲突时改成更新，
#        这样每次启动都能刷新"总弹幕数"这类会变的字段。
# ====================================================================== #
def upsert_video(info):
    sql = """
        INSERT INTO bili_video
            (bvid, cid, title, up_name, duration, total_danmaku, total_view, cover, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            cid = VALUES(cid), title = VALUES(title), up_name = VALUES(up_name),
            duration = VALUES(duration), total_danmaku = VALUES(total_danmaku),
            total_view = VALUES(total_view), cover = VALUES(cover),
            updated_at = VALUES(updated_at)
    """
    with transaction() as cur:
        cur.execute(sql, (
            info["bvid"], info["cid"], info["title"], info["up_name"],
            info["duration"], info["total_danmaku"], info["total_view"],
            info.get("cover"), datetime.now(),
        ))


def get_video(bvid=None):
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute("SELECT * FROM bili_video WHERE bvid = %s", (bvid,))
        return cur.fetchone()


# ====================================================================== #
# 【板块 5】弹幕增量写入（核心）
#   作用：把一批弹幕写进库，返回"真正新增了几条"。
#   原理：INSERT IGNORE 遇到主键重复直接跳过，rowcount 就是新插入的行数。
#        一次 executemany 把整批塞进去，比逐条 execute 快一个数量级。
#        每行写两遍内容：content 是清洗后给人看的，raw 是原文（只有高级
#        弹幕才有，普通弹幕存 NULL，不占空间）。
# ====================================================================== #
def insert_danmaku(rows, bvid=None):
    if not rows:
        return 0
    bvid = bvid or config.BILI_BVID
    sql = """
        INSERT IGNORE INTO danmaku
            (dmid, bvid, progress, mode, fontsize, color, ctime,
             content, raw, kind, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """
    now = datetime.now()
    params = [
        (r["dmid"], bvid, r["progress"], r["mode"], r["fontsize"],
         r["color"], r["ctime"], r["content"], r.get("raw"),
         r.get("kind") or "text", now)
        for r in rows if r.get("dmid")
    ]
    if not params:
        return 0
    # 自我修复用的补丁：早年 content 被 200 字截断的高级弹幕存成了坏数据，
    # 下次再拉到同一条时把完整的 raw 和解析结果补回去（普通弹幕不参与）
    repair = [
        (r["content"], r.get("raw"), r.get("kind") or "text", r["dmid"])
        for r in rows if (r.get("kind") or "text") != "text" and r.get("dmid")
    ]
    with transaction() as cur:
        affected = cur.executemany(sql, params)
        if repair:
            cur.executemany(
                "UPDATE danmaku SET content = %s, raw = %s, kind = %s "
                "WHERE dmid = %s AND kind = 'advanced_broken'",
                repair,
            )
    return affected


# ====================================================================== #
# 【板块 6】查询接口
#   作用：给前端喂数据 —— 弹幕列表、统计、时间密度、同步日志。
#   原理：
#     · 列表按 ctime 倒序（最新的在最上面）
#     · 统计用聚合查询，一条 SQL 拿多个数，省往返
#     · 密度按 progress 分桶（每条弹幕出现在视频第几秒）
# ====================================================================== #
def query_danmaku(limit=50, offset=0, keyword=None, bvid=None, year=None):
    bvid = bvid or config.BILI_BVID
    where = "bvid = %s"
    args = [bvid]
    if keyword:
        where += " AND content LIKE %s"
        args.append(f"%{keyword}%")
    if year:
        # 原来写的是 DATE_FORMAT(FROM_UNIXTIME(ctime),'%Y') = %s：
        # 列上套函数，idx_dm_bvid_ctime 直接失效，翻到 2020 年那一页要扫完整个 bvid。
        # 改成半开区间 [当年1月1日, 次年1月1日)，走索引。
        span = _year_span(year)
        if span:
            where += " AND ctime >= %s AND ctime < %s"
            args.extend(span)
    with transaction() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM danmaku WHERE {where}", args)
        total = cur.fetchone()["n"]
        cur.execute(
            f"SELECT dmid, progress, mode, color, ctime, content, kind, raw, spam "
            f"FROM danmaku WHERE {where} ORDER BY ctime DESC, dmid DESC LIMIT %s OFFSET %s",
            args + [int(limit), int(offset)],
        )
        rows = cur.fetchall()
    return rows, total


def _year_span(year):
    """把 2020 变成 [2020-01-01 00:00:00 +08:00, 2021-01-01 00:00:00 +08:00) 的 epoch 秒。

    用 +08:00 是因为"弹幕是哪一年的"在页面上的含义就是观众本地日历的年份；
    数据库里 ctime 是 UTC epoch，所以按东八区取边界。
    """
    try:
        y = int(year)
    except (TypeError, ValueError):
        return None
    if y < 2000 or y > 2100:
        return None
    tz = timezone(timedelta(hours=8))
    start = datetime(y, 1, 1, tzinfo=tz)
    end = datetime(y + 1, 1, 1, tzinfo=tz)
    return int(start.timestamp()), int(end.timestamp())


def stats(bvid=None):
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "SELECT COUNT(*) AS total, "
            "       MIN(ctime) AS first_ctime, MAX(ctime) AS last_ctime, "
            "       SUM(ctime >= UNIX_TIMESTAMP() - 60)   AS last_min, "
            "       SUM(ctime >= UNIX_TIMESTAMP() - 3600) AS last_hour, "
            "       SUM(FROM_UNIXTIME(ctime) >= CURDATE()) AS today "
            "FROM danmaku WHERE bvid = %s",
            (bvid,),
        )
        row = cur.fetchone() or {}
        cur.execute(
            "SELECT id, started_at, finished_at, fetched, inserted, message "
            "FROM sync_log WHERE bvid = %s ORDER BY id DESC LIMIT 1",
            (bvid,),
        )
        last = cur.fetchone()
    row = {k: (v or 0) for k, v in row.items()}
    row["last_sync"] = last
    return row


def density(bvid=None, buckets=30):
    """把视频时长等分成 buckets 段，统计每段的弹幕条数"""
    bvid = bvid or config.BILI_BVID
    video = get_video(bvid) or {}
    duration = max(int(video.get("duration") or 1), 1)
    bucket_ms = max(duration * 1000 // buckets, 1)
    with transaction() as cur:
        cur.execute(
            "SELECT LEAST(FLOOR(progress / %s), %s) AS bucket, COUNT(*) AS n "
            "FROM danmaku WHERE bvid = %s GROUP BY bucket ORDER BY bucket",
            (bucket_ms, buckets - 1, bvid),
        )
        rows = cur.fetchall()
    counts = [0] * buckets
    for r in rows:
        counts[int(r["bucket"])] = int(r["n"])
    return {"bucket_ms": bucket_ms, "buckets": buckets, "duration": duration, "counts": counts}


# ====================================================================== #
# 【板块 6】弹幕考古：按年/月聚合
#   作用：给"这条视频的弹幕活了多少年"画一条时间轴。
#   原理：
#     · ctime 是发送时间戳，FROM_UNIXTIME 转成日期再 DATE_FORMAT 分出年月
#     · 每个时间段除了条数，还顺带算"高级弹幕占比""平均长度""最热的那条"
#     · 最热那条用窗口函数 ROW_NUMBER() 分组排序取第 1（MySQL 8 才有），
#       比拿回所有行在 Python 里排序省事也省内存
# ====================================================================== #
def timeline(bvid=None, bucket="year"):
    bvid = bvid or config.BILI_BVID
    fmt = "%Y" if bucket == "year" else "%Y-%m"
    with transaction() as cur:
        cur.execute(
            "SELECT DATE_FORMAT(FROM_UNIXTIME(ctime), %s) AS label, "
            "       COUNT(*) AS n, MIN(ctime) AS first_ctime, MAX(ctime) AS last_ctime, "
            "       SUM(kind LIKE 'advanced%%') AS advanced, "
            "       ROUND(AVG(CHAR_LENGTH(content)), 1) AS avg_len "
            "FROM danmaku WHERE bvid = %s GROUP BY label ORDER BY label",
            (fmt, bvid),
        )
        rows = cur.fetchall()
        cur.execute(
            "SELECT label, content, n FROM ("
            "  SELECT DATE_FORMAT(FROM_UNIXTIME(ctime), %s) AS label, content, COUNT(*) AS n, "
            "         ROW_NUMBER() OVER (PARTITION BY DATE_FORMAT(FROM_UNIXTIME(ctime), %s) "
            "                            ORDER BY COUNT(*) DESC, content) AS rk "
            "  FROM danmaku WHERE bvid = %s GROUP BY label, content) t WHERE rk = 1",
            (fmt, fmt, bvid),
        )
        tops = {r["label"]: {"content": r["content"], "count": int(r["n"])}
                for r in cur.fetchall()}

    total = sum(int(r["n"]) for r in rows) or 1
    for r in rows:
        r["n"] = int(r["n"])
        r["advanced"] = int(r["advanced"] or 0)
        r["avg_len"] = float(r["avg_len"] or 0)
        r["share"] = round(r["n"] / total, 4)
        r["top"] = tops.get(r["label"])
    return {"bucket": bucket, "total": total, "items": rows}


# ====================================================================== #
# 【板块 7】高级弹幕取数（给复现器用）
#   作用：把库里所有高级弹幕连同原始 JSON 一起取出，交给前端画动画。
#   原理：只取 kind 是 advanced / advanced_path 的，按出现时间排序；
#        解析成坐标/时长这一步放在 bili.advanced_payload() 里做。
# ====================================================================== #
def advanced_rows(bvid=None, limit=400):
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "SELECT dmid, progress, color, ctime, content, raw, kind FROM danmaku "
            "WHERE bvid = %s AND kind IN ('advanced', 'advanced_path') "
            "ORDER BY progress, dmid LIMIT %s",
            (bvid, int(limit)),
        )
        return cur.fetchall()


def all_points(bvid=None, limit=2000):
    """3D 粒子墙用：全量弹幕的轻量投影（不带 raw，省流量）。

    返回 (rows, total)：total 是这支视频的总条数，
    前端拿它判断"是不是只画了一部分"（9,000 条只画 2,000 个点）。
    """
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM danmaku WHERE bvid = %s", (bvid,))
        total = int((cur.fetchone() or {}).get("n") or 0)
        cur.execute(
            "SELECT dmid, progress, content, color, kind, mode FROM danmaku "
            "WHERE bvid = %s ORDER BY progress, dmid LIMIT %s",
            (bvid, int(limit)),
        )
        return cur.fetchall(), total


def log_sync(bvid, started_at, fetched, inserted, message=None, finished_at=None):
    with transaction() as cur:
        cur.execute(
            "INSERT INTO sync_log (bvid, started_at, finished_at, fetched, inserted, message) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (bvid, started_at, finished_at or datetime.now(), fetched, inserted, message),
        )


def prune_sync_log(days=7):
    """
    清理老的同步日志。

    为什么需要：轮询每 5 秒一轮，一天就上千行，一个月 5 万行 ——
    这张表只是给页面看"最近发生了什么"，留 7 天足够，再老的全是噪音。
    """
    with transaction() as cur:
        cur.execute(
            "DELETE FROM sync_log WHERE started_at < NOW() - INTERVAL %s DAY",
            (int(days),),
        )
        return cur.rowcount


def recent_syncs(limit=10, bvid=None):
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "SELECT id, started_at, finished_at, fetched, inserted, message "
            "FROM sync_log WHERE bvid = %s ORDER BY id DESC LIMIT %s",
            (bvid, int(limit)),
        )
        return cur.fetchall()


def metrics(hours=24):
    """给 /api/metrics 用的聚合。

    为什么从 sync_log 算而不在内存里记：进程会重启（开机自启、手动重起），
    内存计数器一重启就归零，"今天到底抓了多少"就断片了。sync_log 本来就有。
    """
    hours = max(1, int(hours))
    watched_filter = "bvid IN (SELECT bvid FROM watch_video WHERE enabled = 1)"
    with transaction() as cur:
        cur.execute(
            "SELECT COUNT(*) AS rounds, "
            "       COALESCE(SUM(fetched), 0)  AS fetched, "
            "       COALESCE(SUM(inserted), 0) AS inserted, "
            "       SUM(CASE WHEN message LIKE %s THEN 1 ELSE 0 END) AS failed "
            "FROM sync_log WHERE started_at >= NOW() - INTERVAL %s HOUR",
            ("%失败%", hours),
        )
        agg = cur.fetchone() or {}

        # 分子只算"当前还在监控的"视频：分母 site_total 也是这个范围。
        # 早先这里用的是全库 COUNT(*)，于是被禁用的 BV1cD4y1S7Yx（333 条）
        # 一直躺在分子里、分母里却没有它 —— 覆盖率凭空高出几个点。
        cur.execute(f"SELECT COUNT(*) AS n FROM danmaku WHERE {watched_filter}")
        total = int((cur.fetchone() or {}).get("n") or 0)

        cur.execute(f"SELECT COUNT(*) AS n FROM danmaku WHERE spam = 1 AND {watched_filter}")
        spam = int((cur.fetchone() or {}).get("n") or 0)

        # 全库条数单独给一个字段，想看"总共抓到过多少"时不用再猜口径
        cur.execute("SELECT COUNT(*) AS n FROM danmaku")
        all_rows = int((cur.fetchone() or {}).get("n") or 0)

        cur.execute("SELECT COUNT(*) AS n FROM watch_video WHERE enabled = 1")
        watched = int((cur.fetchone() or {}).get("n") or 0)

        cur.execute(
            "SELECT COALESCE(SUM(total_danmaku), 0) AS n FROM bili_video "
            "WHERE bvid IN (SELECT bvid FROM watch_video WHERE enabled = 1)"
        )
        site_total = int((cur.fetchone() or {}).get("n") or 0)

    rounds = int(agg.get("rounds") or 0)
    fetched = int(agg.get("fetched") or 0)
    inserted = int(agg.get("inserted") or 0)
    return {
        "window_hours": hours,
        "rounds": rounds,
        "fetched": fetched,
        "inserted": inserted,
        "failed_rounds": int(agg.get("failed") or 0),
        # 去重后的"真正新弹幕"占比：轮询大部分时候都是 0，这个数掉到 0 附近说明已饱和
        "insert_ratio": round(inserted / fetched, 4) if fetched else 0.0,
        "danmaku_total": total,          # 仅启用中的监控视频
        "danmaku_all": all_rows,         # 全库（含已禁用/历史）
        "spam_total": spam,
        "watched_videos": watched,
        "site_total": site_total,
        "coverage": round(total * 100.0 / site_total, 2) if site_total else 0.0,
    }


# ====================================================================== #
# 【板块 8】刷屏判定
#   作用：同一句话被大量复制（比如那串象形字刷了 13 次）就标 spam=1。
#   原理：一条 UPDATE + 子查询，按 content 分组数次数，超过阈值整组打标。
#        不用触发器、不用定时任务，每次同步后跑一次即可（326 条级别瞬间完成）。
#   为什么按"全文频次"而不按"时间窗"：
#        弹幕的爆发本来就在几秒内，按全文频次算出的就是那批刷屏；
#        按时间窗要额外窗口函数，收益不大且容易把正常梗判死。
# ====================================================================== #
def mark_spam(bvid=None, min_count=8):
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "UPDATE danmaku d JOIN ("
            "  SELECT content FROM danmaku WHERE bvid = %s "
            "  GROUP BY content HAVING COUNT(*) >= %s"
            ") t ON d.content = t.content "
            "SET d.spam = 1 WHERE d.bvid = %s",
            (bvid, int(min_count), bvid),
        )
        return cur.rowcount


def spam_groups(bvid=None, min_count=5):
    """刷屏榜：哪几句话被刷得最凶"""
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "SELECT content, COUNT(*) AS n, MIN(progress) AS first_ms "
            "FROM danmaku WHERE bvid = %s AND spam = 1 "
            "GROUP BY content HAVING COUNT(*) >= %s ORDER BY n DESC LIMIT 10",
            (bvid, int(min_count)),
        )
        return cur.fetchall()


# ====================================================================== #
# 【板块 9】监控列表（多视频）
#   作用：一个表记录"要盯哪些视频"，轮询线程挨个同步。
#   原理：bvid 主键，enabled=0 等于暂时不抓（不用删）。
# ====================================================================== #
def watch_list(include_disabled=True):
    with transaction() as cur:
        sql = "SELECT bvid, cid, title, enabled, added_at FROM watch_video"
        if not include_disabled:
            sql += " WHERE enabled = 1"
        cur.execute(sql + " ORDER BY added_at")
        return cur.fetchall()


def watch_add(bvid, cid, title=""):
    with transaction() as cur:
        cur.execute(
            "INSERT INTO watch_video (bvid, cid, title, enabled, added_at) "
            "VALUES (%s, %s, %s, 1, %s) "
            "ON DUPLICATE KEY UPDATE cid = VALUES(cid), title = VALUES(title), enabled = 1",
            (bvid, int(cid), title or "", datetime.now()),
        )


def watch_remove(bvid):
    with transaction() as cur:
        cur.execute("DELETE FROM watch_video WHERE bvid = %s", (bvid,))
        return cur.rowcount


# ====================================================================== #
# 【板块 10】文本挖掘取数（给词云 / 情绪曲线用）
#   作用：把弹幕正文 + 出现时间一次性捞给上层，分词和打分放在 Python 里做。
#   原理：为什么不写在 SQL 里 —— 中文分词 MySQL 做不了；
#        326 行的量，全取出来在内存里算比装插件省事得多。
# ====================================================================== #
def texts_with_time(bvid=None, include_spam=False, limit=20000):
    bvid = bvid or config.BILI_BVID
    sql = ("SELECT progress, content, kind FROM danmaku "
           "WHERE bvid = %s AND kind IN ('text', 'advanced')")
    if not include_spam:
        sql += " AND spam = 0"
    sql += " ORDER BY progress LIMIT %s"
    with transaction() as cur:
        cur.execute(sql, (bvid, int(limit)))
        return cur.fetchall()


# ====================================================================== #
# 【板块 11】名场面定位（滑窗找"弹幕最密 + 内容最杂"的时段）
#   作用：自动找出这条视频里观众反应最强烈的那几段，并给出代表作。
#   原理：
#     · 把弹幕按 progress 排序，用双指针滑一个固定长度的窗口（默认 3 秒）
#     · 窗口里条数越多 = 越热闹；但不只看条数 —— 一百个人刷同一句是刷屏，
#       三十个人说三十句才是真讨论，所以乘一个"多样性系数"
#     · 多样性 = 不同内容数 / 条数（0~1），score = 条数 × (0.55 + 0.45 × 多样性)
#     · 最后做一次"去重叠"：按分数从高到低挑，和已选窗口中心距离太近的丢掉，
#       否则 Top8 会全挤在同一个高潮点
#   为什么在 Python 里滑窗：窗口大小要能调，SQL 写窗口函数能实现但改起来麻烦，
#        几千行数据在内存里滑一遍是微秒级的事。
# ====================================================================== #
def highlights(bvid=None, window=3.0, top=8, min_count=4):
    """返回 {"window", "duration", "total", "items"}；items 按分数倒序"""
    bvid = bvid or config.BILI_BVID
    sql = ("SELECT progress, content, ctime FROM danmaku "
           "WHERE bvid = %s AND kind IN ('text', 'advanced') AND spam = 0 "
           "ORDER BY progress")
    with transaction() as cur:
        cur.execute(sql, (bvid,))
        rows = cur.fetchall()
        cur.execute("SELECT duration FROM bili_video WHERE bvid = %s", (bvid,))
        video = cur.fetchone() or {}
        cur.execute("SELECT COUNT(*) AS n FROM danmaku WHERE bvid = %s", (bvid,))
        total = (cur.fetchone() or {}).get("n", 0)

    duration = int(video.get("duration") or 0)
    span = max(1, int(round(float(window) * 1000)))     # 窗口宽度（毫秒）
    n = len(rows)
    if n < min_count:
        return {"window": window, "duration": duration, "total": total, "items": []}

    # 1) 双指针滑窗，算出每个起点的条数 / 不同内容数 / 总和长度
    windows = []
    j = 0
    distinct = {}
    for i in range(n):
        start = rows[i]["progress"]
        while j < n and rows[j]["progress"] - start <= span:
            txt = rows[j]["content"]
            distinct[txt] = distinct.get(txt, 0) + 1
            j += 1
        count = j - i
        uniq = len(distinct)
        if count >= min_count:
            diversity = uniq / count if count else 0.0
            windows.append({
                "start_ms": start,
                "end_ms": start + span,
                "n": count,
                "uniq": uniq,
                "diversity": round(diversity, 3),
                "score": round(count * (0.55 + 0.45 * diversity), 2),
            })
        # 左指针右移：把它那个内容从桶里扣掉
        txt = rows[i]["content"]
        distinct[txt] -= 1
        if distinct[txt] <= 0:
            del distinct[txt]

    # 2) 去重叠：分数高的优先，中心点相距不足一个窗口的丢弃
    windows.sort(key=lambda w: (-w["score"], -w["n"]))
    picked = []
    for w in windows:
        center = (w["start_ms"] + w["end_ms"]) / 2
        if any(abs(center - (p["start_ms"] + p["end_ms"]) / 2) < span * 0.9 for p in picked):
            continue
        picked.append(w)
        if len(picked) >= int(top):
            break

    # 3) 给每个名场面配上"代表作"：窗口内最多 3 条，尽量不重复
    #    过长的（高级弹幕坐标串）不适合当代表，跳过
    for w in picked:
        samples = []
        for row in rows:
            if not (w["start_ms"] <= row["progress"] <= w["end_ms"]):
                continue
            text = (row["content"] or "").strip()
            if not text or len(text) > 30 or text in samples:
                continue
            samples.append(text)
            if len(samples) >= 3:
                break
        w["samples"] = samples

    picked.sort(key=lambda w: w["start_ms"])
    return {"window": window, "duration": duration, "total": total, "items": picked}


# ====================================================================== #
# 【板块 12】梗聚类取数 + 同义刷屏标记 + 看客时段热力
#   作用：给"同义刷屏识别"和"看客时段热力"两张图供数。
#   原理：
#     · content_counts 只把"重复过的原文"捞出来（HAVING n >= 2），
#       相似度计算放在 Python（textmine.cluster_phrases）里做，
#       MySQL 没有字符串相似度函数可用来做这件事
#     · mark_spam_contents 按"簇里出现的所有原文"批量打标记，
#       比 mark_spam 的"完全相同才算刷屏"更宽：换标点、加空格、少一个字都算同一梗
#     · heatmap 是 progress（视频内位置）× hour（观看时刻）二维计数，
#       用来回答"这视频哪一段最热闹、什么时候最有人看"
# ====================================================================== #
def content_counts(bvid=None, min_n=2, limit=800):
    """按原文聚合：只取重复出现过的，条数倒序"""
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "SELECT content, COUNT(*) AS n FROM danmaku "
            "WHERE bvid = %s AND spam = 0 AND CHAR_LENGTH(content) >= 2 "
            "GROUP BY content HAVING n >= %s ORDER BY n DESC LIMIT %s",
            (bvid, int(min_n), int(limit)),
        )
        return cur.fetchall()


def mark_spam_contents(bvid, contents):
    """把一批原文标成刷屏；返回影响行数"""
    items = [c for c in dict.fromkeys(contents) if c]
    if not items:
        return 0
    chunk = 200
    total = 0
    with transaction() as cur:
        for i in range(0, len(items), chunk):
            part = items[i:i + chunk]
            marks = ",".join(["%s"] * len(part))
            cur.execute(
                "UPDATE danmaku SET spam = 1 WHERE bvid = %s AND spam = 0 "
                "AND content IN (" + marks + ")",
                tuple([bvid] + part),
            )
            total += cur.rowcount
    return total


def heatmap(bvid=None, x_buckets=40):
    """progress × 观看小时 的二维计数"""
    bvid = bvid or config.BILI_BVID
    with transaction() as cur:
        cur.execute(
            "SELECT progress, HOUR(FROM_UNIXTIME(ctime)) AS h FROM danmaku "
            "WHERE bvid = %s AND spam = 0",
            (bvid,),
        )
        rows = cur.fetchall()

    xb = max(10, min(int(x_buckets), 60))
    maxp = max([int(r["progress"] or 0) for r in rows] or [0]) or 1
    grid = {}
    for row in rows:
        try:
            progress = int(row["progress"] or 0)
            hour = int(row["h"] or 0)
        except (TypeError, ValueError):
            continue
        x = min(xb - 1, max(0, int(progress / maxp * xb)))
        key = (x, hour)
        grid[key] = grid.get(key, 0) + 1

    cells = [[x, h, n] for (x, h), n in grid.items()]
    hours = sorted({h for (_, h) in grid})
    return {
        "x_buckets": xb,
        "x_max_ms": maxp,
        "cells": cells,
        "max": max([n for (_, _, n) in cells] or [0]),
        "hour_min": hours[0] if hours else 0,
        "hour_max": hours[-1] if hours else 23,
        "total": len(rows),
    }
