# -*- coding: utf-8 -*-
"""
Flask 服务层：把"轮询 B 站"和"给页面供数据"分开。

两条线：
  · 后台线程 poller：每 POLL_INTERVAL 秒拉一次弹幕分片，增量入库
  · HTTP 路由：页面每 2 秒来问一次"有没有新的"，顺便拿统计和密度

为什么不把抓取放在请求里：
  请求里抓取会让页面卡住（豆瓣那版就是这样，点一下等 7 秒）。
  后台线程持续跑，页面永远是"读数据库"，快且不会互相阻塞。
"""

import csv
import hmac
import io
import json
import os
import threading
import time
import zlib
from datetime import datetime
from urllib.parse import urlparse

import requests
from flask import Flask, Response, jsonify, render_template, request

import bili
import config
import db
import sources
import textmine

app = Flask(__name__)
app.json.ensure_ascii = False

# 数据源：目前只有 B 站。路由层只认这四个方法，换平台不用动路由和前端。
SOURCE = sources.get_source(config.SOURCE if hasattr(config, "SOURCE") else None)

# ---------------------------------------------------------------------- #
# 【板块 0】演示模式（无需 MySQL / 无需 cookie / 不联网）
#   作用：DEMO_MODE=1 时，所有 /api/* 直接回放 demo/api/ 下的冻结快照。
#   原理：before_request 在路由之前短路，命中就返回 JSON，不碰数据库；
#        没命中的接口再走真实路由（演示模式下基本都会命中）。
#   为什么不改造成 SQLite：那要重写整个 db.py；快照方案只加一个中间层，
#        并且天然保证"演示时一条外部请求都不会发出去"。
# ---------------------------------------------------------------------- #
DEMO_MODE = os.environ.get("DEMO_MODE", "") == "1"
_DEMO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo", "api")
_DEMO_INDEX = {"json": {}, "text": {}}


def _load_demo_index():
    """把 demo/api/index.json 读进内存：{"json": {路径: 文件名}, "text": {...}}"""
    idx_path = os.path.join(_DEMO_DIR, "index.json")
    if not os.path.exists(idx_path):
        return
    try:
        with open(idx_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _DEMO_INDEX["json"] = data.get("json") or {}
        _DEMO_INDEX["text"] = data.get("text") or {}
    except (OSError, ValueError):
        pass


def _demo_serve():
    """演示模式的短路层：命中快照就返回，绝不访问数据库。"""
    if not DEMO_MODE:
        return None
    path = request.path
    if path in _DEMO_INDEX["text"]:
        fname = _DEMO_INDEX["text"][path]
        full = os.path.join(_DEMO_DIR, fname)
        if os.path.exists(full):
            with open(full, "r", encoding="utf-8") as fh:
                body = fh.read()
            mime = "text/csv; charset=utf-8" if fname.endswith(".csv") else "text/plain; charset=utf-8"
            return Response(body, mimetype=mime)
    if path in _DEMO_INDEX["json"]:
        fname = _DEMO_INDEX["json"][path]
        full = os.path.join(_DEMO_DIR, fname)
        if os.path.exists(full):
            with open(full, "r", encoding="utf-8") as fh:
                raw = fh.read()
            # 快照里的状态是"抓取当时"的，演示模式下要如实说明，
            # 否则页面会显示"数据库正常/正在轮询"，而实际上什么都没连
            if path in ("/api/health", "/api/status"):
                try:
                    obj = json.loads(raw)
                    obj["demo"] = True
                    obj["running"] = False
                    if not obj.get("state") or obj.get("state") == "polling":
                        obj["state"] = "demo"
                    if path == "/api/health":
                        obj["database"] = "demo-snapshot"
                    raw = json.dumps(obj, ensure_ascii=False)
                except ValueError:
                    pass
            return Response(raw, mimetype="application/json; charset=utf-8")
    return None


# 注意：这个短路层**始终**注册，靠函数内部的 DEMO_MODE 判断是否真的接管。
# 只在 DEMO_MODE 为真时才注册的话，测试里把 DEMO_MODE 打开也不生效（钩子早就定下来了）。
_load_demo_index()
app.before_request(_demo_serve)


# ====================================================================== #
# 【板块 1】全局状态
#   作用：记录轮询线程"正在干什么"，给 /api/status 用。
#   原理：一个 dict + 一把锁。线程写、请求读，锁保证不会读到半截数据。
# ====================================================================== #
_state_lock = threading.Lock()
#: 进程启动时刻，给 /api/metrics 的 uptime 用（重启就归零，这是有意的）
_STARTED_AT = time.time()
_state = {
    "running": False,          # 线程是否在跑
    "state": "idle",           # idle / polling / error
    "polls": 0,                # 累计轮询次数
    "inserted_total": 0,       # 累计新增弹幕条数
    "last_poll": None,         # 上次轮询时间
    "last_fetched": 0,         # 上次拉到多少条
    "last_inserted": 0,        # 上次新增多少条
    "last_error": None,        # 上次错误信息
    "last_bvid": None,         # 上次同步的是哪个视频
    "last_pages": 0,           # 上次成功拉到几个分片
    "zero_rounds": 0,          # 连续多少轮拉到 0 条（判定接口静默失效用）
}
_stop_event = threading.Event()
_poller_thread = None
_video = {}                    # 缓存视频信息（cid 等）


def _set_state(**kwargs):
    with _state_lock:
        _state.update(kwargs)


# ====================================================================== #
# 【板块 1b】轮询退避
#   问题：原来每 5 秒把「全部视频 × 全部分片」重拉一遍 —— 3 支视频就是
#        每秒约 2 个外部请求、24 小时不停，而真正新增的弹幕占比只有 0.1%。
#        大部分请求纯属空转，还把失败率抬高了（对方限流会开始返回错误）。
#   做法：按视频各自退避。连续 N 轮没有新增就拉长间隔（5→15→45→120 秒封顶），
#        一旦拉到新弹幕立刻回到 5 秒。
#        为什么要抖动：三支视频如果同拍，每 5 秒就会「三个请求挤在同一瞬间」，
#        对流控不友好；用 bvid 的 crc32 做确定性偏移（±15%），既能错开、
#        又是可复现的（同样的 bvid 每次偏移一样，方便测试和排查）。
# ====================================================================== #
BACKOFF_STEPS = (5, 15, 45, 120)   # 连续无新增时的轮询间隔（秒）
_next_due = {}                     # bvid -> monotonic 到期时刻
_zero_streak = {}                  # bvid -> 连续无新增轮数


def backoff_delay(streak, base=None, steps=BACKOFF_STEPS):
    """连续无新增 streak 轮之后，下一次该隔多久再拉。"""
    base = config.POLL_INTERVAL if base is None else base
    idx = min(max(int(streak), 0), len(steps) - 1)
    return float(max(base, steps[idx]))


def jitter_factor(bvid, spread=0.15):
    """按 bvid 算一个确定的 ±spread 倍率，用来错开多支视频的请求瞬间。"""
    h = (zlib.crc32(str(bvid).encode("utf-8")) % 1000) / 1000.0
    return 1.0 - spread + 2.0 * spread * h


def _schedule_after(bvid, inserted):
    """一轮同步后更新这支视频的退避状态，返回下一次间隔（秒）。"""
    streak = 0 if inserted else _zero_streak.get(bvid, 0) + 1
    _zero_streak[bvid] = streak
    delay = backoff_delay(streak) * jitter_factor(bvid)
    _next_due[bvid] = time.monotonic() + delay
    return delay


def backoff_state():
    now = time.monotonic()
    return {
        bvid: {"zero_streak": _zero_streak.get(bvid, 0),
               "next_in": round(max(0.0, due - now), 1)}
        for bvid, due in list(_next_due.items())
    }


def snapshot():
    with _state_lock:
        data = dict(_state)
    data["video"] = _video
    data["interval"] = config.POLL_INTERVAL
    # 池子模式 / 全量模式（配了 SESSDATA 才有历史接口）
    data["history"] = config.HISTORY_ENABLED
    # 连续 3 轮一条都没拉到 → 大概率是接口改版或被风控，而不是"没人发弹幕"
    data["stale"] = data.get("zero_rounds", 0) >= 3
    # 每支视频当前退到多慢、下一次还有几秒 —— 调轮询参数时看这个最直观
    data["backoff"] = backoff_state()
    return data


# ====================================================================== #
# 【板块 2】一次同步
#   作用：拉这条视频的所有分片 → 去重入库 → 标刷屏 → 写同步日志 → 更新状态。
#   原理：
#     · 整个过程幂等（同一条弹幕 dmid 第二次插不进去），重复调用不会产生脏数据
#     · 分片数按时长算（bili.segments_for），所以 29 秒的短片仍只请求 1 次
#     · 刷屏标记只在真有新增时才跑一遍 UPDATE，省掉无意义的写
# ====================================================================== #
_CLUSTER_AT = {}          # bvid -> 上次做梗聚类的时间戳（节流用）


def _refresh_clusters(bvid, force=False):
    """
    同义刷屏：把"换了说法但在刷同一个梗"的弹幕也标记掉。

    为什么要节流：聚类要读几百条原文算相似度，每 5 秒跑一次纯属浪费；
    而且刷屏是"累积性"的，5 分钟内变化可以忽略。
    """
    now = time.time()
    if not force and now - _CLUSTER_AT.get(bvid, 0) < 300:
        return 0
    rows = db.content_counts(bvid, min_n=2, limit=600)
    if not rows:
        return 0
    clusters = textmine.cluster_phrases(rows, threshold=0.72, min_total=4)
    contents = []
    for cluster in clusters:
        contents.extend(v["content"] for v in cluster["variants"])
    marked = db.mark_spam_contents(bvid, contents)
    _CLUSTER_AT[bvid] = now
    return marked


def _refresh_video_meta(bvid, max_age_seconds=1800):
    """站内总条数/播放量这类元数据，超过 max_age_seconds 就重拉一次。

    只影响「覆盖率」的分母，失败也不该拖累同步，所以异常全部吞掉。
    """
    try:
        video = db.get_video(bvid) or {}
        updated = video.get("updated_at")
        if updated and (datetime.now() - updated).total_seconds() < max_age_seconds:
            return False
        db.upsert_video(SOURCE.get_video_info(bvid))
        return True
    except Exception:
        return False


def sync_video(bvid, cid, duration=None, manual=False):
    started = datetime.now()
    try:
        # 轮询线程传进来的 duration 是 None，导致 segments_for() 只算出 1 片，
        # 于是 1994 秒的视频永远只抓到第 1 片。这里补一次库里的真实时长。
        if not duration:
            duration = (db.get_video(bvid) or {}).get("duration")
        # 站内总条数会随时间变化（热门视频还在涨），不刷新的话覆盖率分母永远
        # 停在第一次入库的值，算出「库内 4432 条 / 站内 1310 条 = 327%」这种数。
        # 每 30 分钟最多刷一次元数据，代价可以忽略。
        _refresh_video_meta(bvid)
        # history=False：history/seg.so 现在是死接口，任何视频都返回
        # {"code":-400,"message":"请求错误"}，每次白跑 N 个请求还往 sync_log 写「N 片失败」。
        rows, pages_ok, errors, history_ok = SOURCE.sync_once(cid, duration, history=False)
        inserted = db.insert_danmaku(rows, bvid)
        if inserted:
            db.mark_spam(bvid)
            _refresh_clusters(bvid)
        message = "manual" if manual else None
        if history_ok:
            message = (message or "") + f"历史{history_ok}片"
        if errors:
            message = (message or "") + f"（{len(errors)} 片失败）"
        # 只在"真有新增"或"带备注（人工/历史/失败）"时落日志：
        # 轮询每 5 秒一次，全记下来一天就是上千行，页面又只需要看最近发生了什么
        if inserted or message:
            db.log_sync(bvid, started, len(rows), inserted, message, datetime.now())
        with _state_lock:
            _state.update({
                "state": "idle",
                "last_poll": started.strftime("%Y-%m-%d %H:%M:%S"),
                "last_fetched": len(rows),
                "last_inserted": inserted,
                "last_error": None,
                "polls": _state["polls"] + 1,
                "inserted_total": _state["inserted_total"] + inserted,
                "last_bvid": bvid,
                "last_pages": pages_ok,
            })
        return {"bvid": bvid, "fetched": len(rows), "inserted": inserted,
                "pages": pages_ok, "history": history_ok, "error": None}
    except SOURCE.error as exc:
        db.log_sync(bvid, started, 0, 0, f"失败：{exc}", datetime.now())
        with _state_lock:
            _state.update({
                "state": "error",
                "last_poll": started.strftime("%Y-%m-%d %H:%M:%S"),
                "last_error": str(exc),
                "polls": _state["polls"] + 1,
                "last_bvid": bvid,
            })
        return {"bvid": bvid, "fetched": 0, "inserted": 0, "pages": 0,
                "history": 0, "error": str(exc)}


def _targets():
    """这一轮要同步哪些视频：监控列表里的全部（没配就用主视频）"""
    watched = db.watch_list(include_disabled=False)
    if watched:
        return [(row["bvid"], row["cid"], None) for row in watched]
    if _video.get("cid"):
        return [(_video["bvid"], _video["cid"], _video.get("duration"))]
    return []


def sync_once(manual=False):
    targets = _targets()
    if not targets:
        return {"fetched": 0, "inserted": 0, "error": "视频信息还没就绪"}

    # 手动点「立即同步」不看退避，立刻全拉一遍；后台轮询只拉到期的那几支
    if manual:
        due = targets
    else:
        now = time.monotonic()
        due = [t for t in targets if _next_due.get(t[0], 0.0) <= now]

    if not due:
        return {"fetched": 0, "inserted": 0, "videos": 0, "failed": 0,
                "skipped": len(targets), "zero_rounds": _state["zero_rounds"],
                "error": None}

    results = []
    for bvid, cid, duration in due:
        res = sync_video(bvid, cid, duration, manual)
        res["next_delay"] = round(_schedule_after(bvid, res.get("inserted") or 0), 1)
        results.append(res)

    fetched = sum(r["fetched"] for r in results)
    inserted = sum(r["inserted"] for r in results)
    failed = [r for r in results if r["error"]]

    # 静默失效检测：一整轮一条都没拉到、又没报错，说明接口"答应"了但没给数据
    with _state_lock:
        zero = 0 if fetched else _state["zero_rounds"] + 1
        _state["zero_rounds"] = zero

    return {
        "fetched": fetched,
        "inserted": inserted,
        "videos": len(results),
        "failed": len(failed),
        "skipped": len(targets) - len(due),
        "zero_rounds": zero,
        "error": failed[0]["error"] if failed and len(failed) == len(results) else None,
    }


def _poll_loop():
    _set_state(running=True, state="idle")
    rounds = 0
    while not _stop_event.is_set():
        _set_state(state="polling")
        try:
            sync_once()
        except Exception as exc:               # 轮询线程不能因为一次异常就整条死掉
            _set_state(state="error", last_error=f"{type(exc).__name__}: {exc}")
        rounds += 1
        if rounds % 720 == 0:                  # 约每小时清理一次老日志
            try:
                db.prune_sync_log(days=7)
            except Exception:
                pass
        _stop_event.wait(config.POLL_INTERVAL)
    _set_state(running=False, state="idle")


def ensure_poller():
    """第一次用到时启动轮询线程（Flask 多线程下只启动一次）"""
    global _poller_thread
    if _poller_thread and _poller_thread.is_alive():
        return
    if not config.AUTO_POLL:
        return
    _stop_event.clear()
    _poller_thread = threading.Thread(target=_poll_loop, name="poller", daemon=True)
    _poller_thread.start()


# ====================================================================== #
# 【板块 3.5】访问口令（可选）
#   作用：设了 DOUBAN_PASS 之后，所有请求都要先过 Basic 认证，
#         否则返回 401 让浏览器弹登录框。
#   原理：before_request 挂在 Flask 最前面，任何路由（含 /static）都会先走它。
#         用 hmac.compare_digest 比密码，避免按字符逐位比较的计时侧信道。
#   为什么不做成正则/表单登录：这里只是给内网演示加一道门，不值得上用户体系；
#         Basic 认证改一行环境变量就开关，删掉也不影响任何业务逻辑。
# ====================================================================== #
def _auth_ok():
    if not config.ACCESS_PASSWORD:
        return True                       # 没设口令 = 不启用，本机照常用
    auth = request.authorization
    if not auth or auth.type != "basic":
        return False
    user_ok = hmac.compare_digest((auth.username or ""), config.ACCESS_USER)
    pass_ok = hmac.compare_digest((auth.password or ""), config.ACCESS_PASSWORD)
    return user_ok and pass_ok


@app.before_request
def _guard():
    if _auth_ok():
        return None
    return Response(
        "需要访问口令（用户名 " + config.ACCESS_USER + "，密码见管理员提供）",
        401,
        {"WWW-Authenticate": 'Basic realm="danmaku", charset="UTF-8"'},
    )


# ====================================================================== #
# 【板块 4】启动准备
#   作用：建表 + 拉一次视频信息（拿 cid）。
#   原理：cid 是所有弹幕请求的前提，拿不到就什么都干不了，
#        所以放在启动阶段并允许失败（失败时 /api/health 会报 database/视频 状态）。
# ====================================================================== #
def bootstrap():
    if DEMO_MODE:
        # 演示模式：视频信息也从快照里读，不联网、不建库
        snap = os.path.join(_DEMO_DIR, "video.json")
        if os.path.exists(snap):
            try:
                with open(snap, "r", encoding="utf-8") as fh:
                    _video.update(json.load(fh))
            except (OSError, ValueError):
                pass
        _set_state(last_error=None)
        return
    db.init_db()
    try:
        info = SOURCE.get_video_info()
        db.upsert_video(info)
        db.watch_add(info["bvid"], info["cid"], info["title"])   # 主视频进监控列表
        _video.update(info)
        _set_state(last_error=None)
    except SOURCE.error as exc:
        _set_state(last_error=f"视频信息获取失败：{exc}")
        cached = db.get_video()
        if cached:
            _video.update(cached)


# ====================================================================== #
# 【板块 4】页面路由
# ====================================================================== #
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/metrics")
def api_metrics():
    """数字版的自证：同步了多少轮、真正新增占比、覆盖率、失败轮次。

    /api/health 回答"现在还活着吗"，这个接口回答"这段时间干了多少活、有没有在空转"。
    时间窗可用 ?hours=N 调（默认 24 小时）。
    """
    try:
        hours = int(request.args.get("hours", 24))
    except (TypeError, ValueError):
        hours = 24
    hours = min(24 * 30, max(1, hours))

    snap = snapshot()
    try:
        agg = db.metrics(hours=hours)
        db_ok = True
    except Exception as exc:                     # 数据库挂了也要给出进程内的数
        agg = {"error": str(exc)}
        db_ok = False

    return jsonify({
        "ok": db_ok,
        "source": SOURCE.name,
        "database": "up" if db_ok else "down",
        "uptime_seconds": int(time.time() - _STARTED_AT),
        # 进程内（重启归零，只反映本次运行）
        "process": {
            "polls": snap["polls"],
            "last_fetched": snap["last_fetched"],
            "last_inserted": snap["last_inserted"],
            "zero_rounds": snap["zero_rounds"],
            "stale": snap["stale"],
            "last_error": snap.get("last_error"),
        },
        # 持久化（来自 sync_log，重启不丢）
        "window": agg,
    })


@app.get("/api/health")
def api_health():
    snap = snapshot()
    return jsonify({
        "ok": True,
        "database": "up" if db.ping() else "down",
        "source": SOURCE.name,
        "bvid": config.BILI_BVID,
        "cid": _video.get("cid"),
        "running": snap["running"],
        # stale=true 表示连续 3 轮一条都没拉到 —— 大概率接口改版/被风控
        "stale": snap["stale"],
        "zero_rounds": snap["zero_rounds"],
        # 排查"服务到底跑多久了、轮询了几轮"时不用再翻进程启动时间
        "uptime_seconds": round(time.time() - _STARTED_AT, 1),
        "polls": snap.get("polls", 0),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })




def _bvid():
    """当前请求针对哪个视频：多视频监控时前端会带 ?bvid="""
    return (request.args.get("bvid") or "").strip() or None


def _video_for(bvid=None):
    """取视频元信息：优先数据库（含别的视频），兜底内存里的主视频"""
    video = db.get_video(bvid) if bvid else None
    return video or ({} if bvid else _video)


@app.get("/api/video")
def api_video():
    bvid = _bvid()
    video = db.get_video(bvid) or ({} if bvid else _video)
    if not video:
        return jsonify({"error": "还没有视频信息"}), 503
    return jsonify(video)


# ====================================================================== #
# 【板块 5】封面代理
#   作用：把 B 站图床的封面转到本地域名下。
#   原理：B 站图床（hdslb.com）校验 Referer，浏览器直连会 403；
#        由后端带上 Referer 代取一次，再原样吐给页面。
#   安全：校验协议 + 域名白名单，避免变成任意 URL 的代理（SSRF）。
# ====================================================================== #
ALLOWED_COVER_HOSTS = ("hdslb.com", "bilibili.com")
_cover_cache = {}
_COVER_CACHE_MAX = 200


def _cover_cache_put(url, payload):
    """FIFO 逐出。

    原来是「超过 200 条就 clear() 全清」：一次清空之后紧接着来的那批请求
    全部穿透到上游，等于每隔一阵就把图床打一次；FIFO 每次只淘汰最老的一条。
    """
    while len(_cover_cache) >= _COVER_CACHE_MAX:
        _cover_cache.pop(next(iter(_cover_cache)), None)
    _cover_cache[url] = payload


@app.get("/api/cover")
def api_cover():
    url = (request.args.get("url") or "").strip()
    parsed = urlparse(url)
    host_ok = any(parsed.netloc.endswith(h) for h in ALLOWED_COVER_HOSTS)
    if parsed.scheme not in ("http", "https") or not host_ok:
        return jsonify({"error": "不支持的图片地址"}), 400

    cached = _cover_cache.get(url)
    if cached:
        return Response(cached[0], mimetype=cached[1], headers={"Cache-Control": "public, max-age=86400"})

    try:
        upstream = requests.get(url, headers=config.HEADERS, timeout=config.HTTP_TIMEOUT)
        upstream.raise_for_status()
    except requests.RequestException as exc:
        return jsonify({"error": f"取图失败：{exc}"}), 502

    mime = upstream.headers.get("Content-Type", "image/jpeg").split(";")[0]
    data = upstream.content
    _cover_cache_put(url, (data, mime))
    return Response(data, mimetype=mime, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/danmaku")
def api_danmaku():
    limit = min(max(int(request.args.get("limit", 50)), 1), 200)
    offset = max(int(request.args.get("offset", 0)), 0)
    keyword = (request.args.get("keyword") or "").strip() or None
    year = (request.args.get("year") or "").strip() or None
    rows, total = db.query_danmaku(limit=limit, offset=offset, keyword=keyword,
                                   year=year, bvid=_bvid())
    return jsonify({"items": rows, "total": total, "limit": limit, "offset": offset})


# ====================================================================== #
# 【板块 5b】弹幕考古时间轴
#   作用：按年（或月）汇总，返回每个时间段的条数、最早/最晚、最热的一条。
#   原理：纯 SQL 聚合，前端拿去做"一条视频活了几年"的横向条带图。
# ====================================================================== #
@app.get("/api/timeline")
def api_timeline():
    bucket = request.args.get("bucket", "year")
    if bucket not in ("year", "month"):
        bucket = "year"
    bvid = _bvid()
    data = db.timeline(bvid=bvid, bucket=bucket)
    data["duration"] = _video_for(bvid).get("duration")
    return jsonify(data)


# ====================================================================== #
# 【板块 5c】高级弹幕复现器 + 3D 粒子墙的数据源
#   作用：
#     · /api/advanced → 高级弹幕的坐标、时长、字体、透明度（画动画用）
#     · /api/points   → 全量弹幕的轻量投影（3D 粒子墙用）
#   原理：坐标换算统一放在 bili.advanced_payload()，接口只负责搬运。
# ====================================================================== #
@app.get("/api/advanced")
def api_advanced():
    limit = min(max(int(request.args.get("limit", 400)), 1), 2000)
    bvid = _bvid()
    items = []
    for row in db.advanced_rows(bvid=bvid, limit=limit):
        payload = SOURCE.advanced_payload(row.get("raw") or "")
        if not payload:
            continue
        items.append({
            "dmid": row["dmid"],
            "progress": int(row["progress"]),
            "color": int(row.get("color") or 16777215),
            "ctime": int(row.get("ctime") or 0),
            "kind": row["kind"],
            "text": payload["text"] or row["content"],
            "x0": payload["x0"], "y0": payload["y0"],
            "x1": payload["x1"], "y1": payload["y1"],
            "dur": payload["dur"], "delay": payload["delay"],
            "alpha": payload["alpha"], "font": payload["font"],
            "size": payload["size"], "path": payload["path"],
        })
    return jsonify({"items": items, "total": len(items),
                    "duration": _video_for(bvid).get("duration") or 30})


@app.get("/api/points")
def api_points():
    limit = min(max(int(request.args.get("limit", 2000)), 1), 5000)
    rows, total = db.all_points(bvid=_bvid(), limit=limit)
    # sampled 是给前端看的：3D 墙只画一部分点时，标题里要说明白，
    # 别让人以为"屏幕上就是全部弹幕"。
    return jsonify({"items": rows, "total": total, "sampled": total > len(rows)})


@app.get("/api/highlights")
def api_highlights():
    """名场面定位：自动找出弹幕最密、讨论最杂的几段"""
    window = min(max(float(request.args.get("window", 3)), 1.0), 20.0)
    top = min(max(int(request.args.get("top", 8)), 1), 30)
    return jsonify(db.highlights(bvid=_bvid(), window=window, top=top))


@app.get("/api/stats")
def api_stats():
    bvid = _bvid()
    data = db.stats(bvid=bvid)
    video = _video_for(bvid)
    total_video = video.get("total_danmaku") or 0
    data.update({"total_video_danmaku": total_video})
    # 覆盖率：库里 326 条 / B 站 21,677 条 = 1.5% —— 不标出来很容易误以为"抓全了"
    # 封顶 100%：历史分片/已删除弹幕会让库内条数偶尔超过当前站内计数
    cov = (data["total"] / total_video * 100) if total_video else None
    data["coverage"] = round(min(cov, 100.0), 1) if cov is not None else None
    return jsonify(data)


@app.get("/api/density")
def api_density():
    buckets = min(max(int(request.args.get("buckets", 30)), 5), 120)
    return jsonify(db.density(bvid=_bvid(), buckets=buckets))


@app.get("/api/status")
def api_status():
    return jsonify(snapshot())


@app.get("/api/syncs")
def api_syncs():
    return jsonify({"items": db.recent_syncs()})


# ====================================================================== #
# 【板块 5d】多视频监控列表
#   作用：看看现在盯了哪些视频、加一个、删一个。
#   原理：加的时候先调 view 接口拿 cid（弹幕按 cid 抓），顺手把标题存下来，
#        这样监控列表不用每次刷新都去请求 B 站。
# ====================================================================== #
@app.get("/api/watch")
def api_watch():
    items = db.watch_list()
    if not items:                       # 还没配置时，把主视频当成默认那一条
        main = db.get_video() or _video
        if main:
            items = [{"bvid": main["bvid"], "cid": main["cid"],
                      "title": main.get("title", ""), "enabled": 1,
                      "added_at": None}]
    return jsonify({"items": items, "current": config.BILI_BVID})


@app.post("/api/watch")
def api_watch_add():
    payload = request.get_json(silent=True) or {}
    bvid = (payload.get("bvid") or "").strip()
    if not bvid.upper().startswith("BV"):
        return jsonify({"error": "只接受 BV 号，例如 BV1cD4y1S7Yx"}), 400
    try:
        info = SOURCE.get_video_info(bvid)
    except SOURCE.error as exc:
        return jsonify({"error": f"拿不到视频信息：{exc}"}), 502
    db.upsert_video(info)
    db.watch_add(info["bvid"], info["cid"], info["title"])
    # 新加的视频先同步一次，不然页面上是空的
    first = sync_video(info["bvid"], info["cid"], info.get("duration"))
    return jsonify({"ok": True, "video": info, "sync": first}), 201


@app.delete("/api/watch/<bvid>")
def api_watch_remove(bvid):
    # 和新增保持同一套输入校验：非法 BV 直接 400，而不是"删了个不存在的"还回 200
    if not (bvid or "").upper().startswith("BV"):
        return jsonify({"error": "只接受 BV 号，例如 BV1cD4y1S7Yx"}), 400
    removed = db.watch_remove(bvid)
    return jsonify({"ok": True, "removed": removed})


# ====================================================================== #
# 【板块 5e】词云 + 情绪曲线 + 刷屏榜
#   作用：给"炫"的那三块提供数据。
#   原理：取数在 db（SQL 过滤），算法在 textmine（jieba 分词 + 词典打分），
#        接口只负责把两者接起来，没有缓存也不慢（几百条的量）。
# ====================================================================== #
@app.get("/api/words")
def api_words():
    top = min(max(int(request.args.get("top", 60)), 10), 200)
    bvid = (request.args.get("bvid") or "").strip() or None
    rows = db.texts_with_time(bvid=bvid, include_spam=False)
    # 带时间戳的词频：动态词云要知道每个词大概出现在第几秒
    words = textmine.words_with_time(rows, top=top)
    return jsonify({"items": words, "total": len(rows), "top": top})


@app.get("/api/clusters")
def api_clusters():
    """同义刷屏 / 梗聚类：把"换个说法刷同一个梗"的弹幕归堆"""
    bvid = _bvid()
    min_total = min(max(int(request.args.get("min_total", 3)), 2), 50)
    rows = db.content_counts(bvid=bvid or config.BILI_BVID, min_n=2, limit=600)
    clusters = textmine.cluster_phrases(rows, threshold=0.72, min_total=min_total)
    return jsonify({"items": clusters, "total": len(rows)})


@app.get("/api/heatmap")
def api_heatmap():
    """看客时段热力：视频内位置 × 观看小时"""
    buckets = min(max(int(request.args.get("buckets", 40)), 10), 60)
    return jsonify(db.heatmap(bvid=_bvid(), x_buckets=buckets))


@app.get("/api/emotion")
def api_emotion():
    buckets = min(max(int(request.args.get("buckets", 40)), 6), 120)
    bvid = (request.args.get("bvid") or "").strip() or None
    video = db.get_video(bvid) or _video
    rows = db.texts_with_time(bvid=bvid, include_spam=False)
    data = textmine.emotion_series(rows, (video or {}).get("duration"), buckets)
    return jsonify(data)


@app.get("/api/spam")
def api_spam():
    bvid = (request.args.get("bvid") or "").strip() or None
    return jsonify({"items": db.spam_groups(bvid=bvid)})


# ====================================================================== #
# 【板块 5f】导出
#   作用：把弹幕导出成 CSV（给 Excel/数据分析）或 ASS 字幕（给播放器）。
#   原理：
#     · CSV 直接写内存 StringIO，加 UTF-8 BOM 让 Excel 不麻爪
#     · ASS 用最简字幕头 + Dialogue 行，时间轴 = 弹幕出现秒 → +3 秒
#       （ASS 的时间格式是 h:mm:ss.cc，两位百分秒）
# ====================================================================== #
def _export_rows(bvid=None):
    limit = 20000
    return db.texts_with_time(bvid=bvid, include_spam=True, limit=limit)


def _ass_time(seconds):
    if seconds < 0:
        seconds = 0
    hours = int(seconds // 3600)
    minutes = int(seconds % 3600 // 60)
    secs = seconds % 60
    return f"{hours:d}:{minutes:02d}:{secs:05.2f}"


def _mmss(ms):
    """毫秒 → mm:ss（给 CSV 的 time 列用，Excel 里好排序）"""
    total = max(0, int(ms) // 1000)
    return f"{total // 60:02d}:{total % 60:02d}"


@app.get("/api/export.csv")
def api_export_csv():
    bvid = (request.args.get("bvid") or "").strip() or None
    rows, _ = db.query_danmaku(limit=20000, offset=0, bvid=bvid)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["dmid", "bvid", "progress_ms", "time", "ctime", "日期",
                     "mode", "kind", "spam", "content"])
    for row in rows:
        ctime = int(row.get("ctime") or 0)
        stamp = datetime.fromtimestamp(ctime).strftime("%Y-%m-%d %H:%M:%S") if ctime else ""
        writer.writerow([
            row["dmid"], bvid or config.BILI_BVID, row["progress"],
            _mmss(row["progress"]),
            ctime, stamp, row["mode"], row["kind"], row.get("spam", 0), row["content"],
        ])
    data = "\ufeff" + buffer.getvalue()
    name = f"danmaku-{(bvid or config.BILI_BVID)}.csv"
    return Response(data, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/export.ass")
def api_export_ass():
    bvid = (request.args.get("bvid") or "").strip() or None
    rows = _export_rows(bvid=bvid)
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "PlayResX: 1920",
        "PlayResY: 1080",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Danmaku,Microsoft YaHei,42,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,2,0,7,0,0,0,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for row in rows:
        start = max(0.0, row["progress"] / 1000)
        text = (row.get("content") or "").replace("{", "(").replace("}", ")")
        text = text.replace("\n", " ")
        end = start + max(3.0, min(8.0, len(text) * 0.16 + 2))
        color = int(row.get("color") or 16777215)
        bgr = ((color & 0xFF) << 16) | (color & 0xFF00) | ((color >> 16) & 0xFF)
        lines.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Danmaku,,0,0,0,,"
            f"{{\\c&H{bgr:06X}&}}{text}"
        )
    data = "\n".join(lines)
    name = f"danmaku-{(bvid or config.BILI_BVID)}.ass"
    return Response(data, mimetype="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ====================================================================== #
# 【板块 6】手动同步
#   作用：页面上"立即同步一次"按钮调它。
#   原理：直接同步执行一次（约 0.2 秒），比后台排队更直观。
# ====================================================================== #
@app.post("/api/sync")
def api_sync():
    result = sync_once(manual=True)
    status_code = 502 if result["error"] else 200
    return jsonify(result), status_code


@app.errorhandler(500)
def handle_500(exc):
    return jsonify({"error": str(exc)}), 500


# ====================================================================== #
# 【板块 7】入口
#   作用：直接 python app.py 时起服务。
#   原理：先 bootstrap（建表 + 拿 cid），再起轮询线程，最后监听。
#        use_reloader 必须关掉 —— 重载器会把进程 fork 两份，轮询线程翻倍。
# ====================================================================== #
if __name__ == "__main__":
    bootstrap()
    if not DEMO_MODE:
        ensure_poller()          # 演示模式不轮询：没有数据库，也不该往外发请求
    app.run(host=config.HOST, port=config.PORT, debug=False, use_reloader=False)
