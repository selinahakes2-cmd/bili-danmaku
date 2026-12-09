-- ====================================================================
-- B 站弹幕采集 —— 建表脚本（供 DBeaver 手动执行）
-- 与应用启动时 db.init_db() 的 DDL 等价，二选一即可。
-- 库：douban_top100（沿用之前的库，表名换成 bili_ / danmaku / sync_log）
-- ====================================================================

CREATE DATABASE IF NOT EXISTS douban_top100
  DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE douban_top100;

-- 视频元信息：一个 BV 号一行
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 弹幕：主键 =  B 站弹幕 id，天然去重，重复插入会被 IGNORE
-- content = 给人看的正文；raw = 原始内容（高级弹幕是完整 JSON，普通弹幕为 NULL）
-- kind    = text / advanced / advanced_path / advanced_broken
CREATE TABLE IF NOT EXISTS danmaku (
  dmid       BIGINT       NOT NULL PRIMARY KEY,
  bvid       VARCHAR(20)  NOT NULL,
  progress   INT          NOT NULL DEFAULT 0 COMMENT '出现在视频第几毫秒',
  mode       TINYINT      NOT NULL DEFAULT 1 COMMENT '1/4/5=普通，7=高级弹幕',
  fontsize   TINYINT      NOT NULL DEFAULT 25,
  color      INT          NOT NULL DEFAULT 16777215,
  ctime      BIGINT       NOT NULL DEFAULT 0 COMMENT '发送时间戳（秒）',
  content    VARCHAR(200) NOT NULL COMMENT '给人看的正文：普通弹幕原文，高级弹幕取出的文字',
  raw        TEXT         NULL     COMMENT '原始内容：高级弹幕是完整 JSON，普通弹幕为 NULL',
  kind       VARCHAR(16)  NOT NULL DEFAULT 'text'
             COMMENT 'text / advanced / advanced_path / advanced_broken',
  spam       TINYINT      NOT NULL DEFAULT 0 COMMENT '1=刷屏（同内容在本视频重复≥8次）',
  created_at DATETIME     NOT NULL,
  KEY idx_dm_bvid_ctime (bvid, ctime),
  KEY idx_dm_bvid_progress (bvid, progress),
  KEY idx_dm_bvid_spam (bvid, spam)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 老库升级（表已存在时 CREATE TABLE IF NOT EXISTS 不会补列，手动补这些）
-- ALTER TABLE danmaku ADD COLUMN raw  TEXT    NULL;
-- ALTER TABLE danmaku ADD COLUMN kind VARCHAR(16) NOT NULL DEFAULT 'text';
-- ALTER TABLE danmaku ADD COLUMN spam TINYINT NOT NULL DEFAULT 0;
-- ALTER TABLE danmaku ADD INDEX idx_dm_bvid_spam (bvid, spam);

-- 监控列表：一个 BV 号一行，程序按这个列表轮询
CREATE TABLE IF NOT EXISTS watch_video (
  bvid     VARCHAR(20)  NOT NULL PRIMARY KEY,
  cid      BIGINT       NOT NULL,
  title    VARCHAR(300) NOT NULL DEFAULT '',
  enabled  TINYINT      NOT NULL DEFAULT 1,
  added_at DATETIME     NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 同步日志：每次轮询一行
CREATE TABLE IF NOT EXISTS sync_log (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  bvid        VARCHAR(20) NOT NULL,
  started_at  DATETIME    NOT NULL,
  finished_at DATETIME    NULL,
  fetched     INT         NOT NULL DEFAULT 0,
  inserted    INT         NOT NULL DEFAULT 0,
  message     VARCHAR(300) NULL,
  INDEX idx_synclog_bvid_id (bvid, id),
  INDEX idx_synclog_started (started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 常用查询
-- SELECT COUNT(*) FROM danmaku;
-- SELECT * FROM danmaku ORDER BY ctime DESC LIMIT 20;
-- SELECT COUNT(*) AS n, FLOOR(progress/1000) AS sec FROM danmaku GROUP BY sec ORDER BY n DESC LIMIT 10;
-- SELECT kind, COUNT(*) FROM danmaku GROUP BY kind;             -- 看看高级弹幕占多少
-- SELECT progress, content, raw FROM danmaku WHERE kind='advanced' LIMIT 5;  -- 高级弹幕的解析结果 vs 原文
-- SELECT content, COUNT(*) n FROM danmaku WHERE bvid='BV1cD4y1S7Yx'
--   GROUP BY content HAVING n >= 5 ORDER BY n DESC LIMIT 10;    -- 手工看一眼刷屏榜
-- SELECT * FROM watch_video;                                    -- 正在监控哪些视频
