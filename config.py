# -*- coding: utf-8 -*-
"""
配置中心：所有"会变的东西"集中在这里，其它模块只读不写。

为什么单独一个文件：
  数据库口令、目标视频、轮询间隔这些东西改起来最频繁，
  散落在代码里会改一处漏一处；集中之后，换视频只改 BILI_BVID 一行。
"""

import os

# ====================================================================== #
# 【板块 1】数据库连接
#   作用：告诉 PyMySQL 连哪个 MySQL、用哪个库。
#   原理：每个键都允许用环境变量覆盖，方便换机器时不改代码。
#   注意：本机 MySQL 跑在 WSL 里，3306 由 wslrelay 转发到 127.0.0.1，
#         写 localhost 可能走 IPv6(::1) 而失败，所以默认写 127.0.0.1。
#         下面这对 user/password 是**本地示例口令**（只监听 127.0.0.1 的
#         开发库），部署到任何能被别人访问的地方之前，请用
#         DOUBAN_DB_USER / DOUBAN_DB_PASSWORD 换成自己的强口令。
# ====================================================================== #
DB_CONFIG = {
    "host": os.environ.get("DOUBAN_DB_HOST", "127.0.0.1"),
    "port": int(os.environ.get("DOUBAN_DB_PORT", "3306")),
    "user": os.environ.get("DOUBAN_DB_USER", "douban"),
    "password": os.environ.get("DOUBAN_DB_PASSWORD", "douban123456"),
    "database": os.environ.get("DOUBAN_DB_NAME", "douban_top100"),
    "charset": "utf8mb4",
}

# ====================================================================== #
# 【板块 2】B 站接口参数
#   作用：目标视频、要调哪个接口、多久拉一次。
#   原理：
#     · 先用 view 接口把 BV 号换成 cid（弹幕是按 cid 存的，不是 BV 号）
#     · 再用 seg.so 拉"某个 6 分钟分片"的弹幕，返回 protobuf 二进制
#     · 老接口 x/v1/dm/list.so 实测只给 120 条，已被截断，不能用
# ====================================================================== #
BILI_BVID = os.environ.get("BILI_BVID", "BV1Aiy9zWEDc")

#: 用哪个数据源（sources.py 里注册的名字）。目前只有 "bili"。
#: 留着这个开关不是要支持多平台，而是让"换源"成为一个配置项而不是一次改代码。
SOURCE = os.environ.get("SOURCE", "bili")

API_VIEW = "https://api.bilibili.com/x/web-interface/view"
API_SEG = "https://api.bilibili.com/x/v2/dm/web/seg.so"

# 分片序号：1 = 视频 0~6 分钟。追新弹幕只需要反复拉第 1 片。
SEGMENT_INDEX = int(os.environ.get("BILI_SEGMENT", "1"))

# 最多拉几个分片（6 分钟一片）。设上限是防 duration 字段异常时死循环：
# 29 秒的短视频 = 1 片；1 小时直播回放 = 10 片。
MAX_SEGMENTS = int(os.environ.get("BILI_MAX_SEGMENTS", "12"))

# 轮询间隔（秒）。太小会被风控（返回空/412），5 秒足够"准实时"。
POLL_INTERVAL = float(os.environ.get("BILI_POLL", "5"))

# 单次请求超时（秒）
HTTP_TIMEOUT = 15

# B 站对没有 Referer / UA 的请求会拒绝或返回空，这两个头必须带
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
    "Accept": "*/*",
}

# ====================================================================== #
# 【板块 3】本机服务
#   作用：Flask 监听在哪。
#   原理：只绑 127.0.0.1 = 只允许本机访问，不对外暴露端口。
# ====================================================================== #
HOST = os.environ.get("BILI_HOST", "127.0.0.1")
PORT = int(os.environ.get("BILI_PORT", "5000"))

# 启动时自动开始轮询（关掉就只能在页面上手动点"同步一次"）
AUTO_POLL = os.environ.get("BILI_AUTO_POLL", "1") == "1"

# ====================================================================== #
# 【板块 4】访问口令（可选，默认关闭）
#   作用：给页面加一道门 —— 只有知道口令的人才看得到数据、点得动"同步"。
#   原理：HTTP Basic 认证。浏览器第一次访问会弹一个原生登录框，
#         用户名随便填（默认 guest），密码 = ACCESS_PASSWORD。
#   注意：
#     · 不设环境变量 = 不启用（本机自己用不受影响）
#     · 一旦把服务开到局域网/公网，务必设置它，否则同网段谁都能触发抓取
#     · Basic 认证是明文（base64），只有在 HTTPS 下才安全；
#       内网穿透/上云时必须套 HTTPS（cloudflared、nginx 都会自动给）
# ====================================================================== #
ACCESS_USER = os.environ.get("DOUBAN_USER", "guest")
ACCESS_PASSWORD = os.environ.get("DOUBAN_PASS", "")

# ====================================================================== #
# 【板块 5】登录态（可选，默认关闭）—— 打开它才能拿"全量历史弹幕"
#   作用：不登录时 seg.so 只返回一个几百条的"池子"，登录后才能调
#         history/seg.so 拿到这条视频的全部历史弹幕。
#   原理：B 站用 Cookie 里的 SESSDATA 认人。这里只从环境变量读，
#         不写进代码、不写进数据库、不打日志。
#   用法（PowerShell，临时生效，关窗口就没）：
#         $env:BILI_SESSDATA="你的 SESSDATA 值"; .\start.bat
#   注意：
#     · 这是你自己的账号凭据，等于把登录态交给程序用；
#       只在信任的本机跑，别提交进 git、别贴到聊天里
#     · 拿不到也别慌：程序会自动退回匿名池模式，页面上会标"池子模式"
# ====================================================================== #
SESSDATA = (os.environ.get("BILI_SESSDATA") or "").strip()
HISTORY_ENABLED = bool(SESSDATA)

# 全量历史弹幕接口（必须带 Cookie）
API_HISTORY_SEG = "https://api.bilibili.com/x/v2/dm/web/history/seg.so"
