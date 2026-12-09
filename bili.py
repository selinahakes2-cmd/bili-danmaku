# -*- coding: utf-8 -*-
"""
B 站数据层：把"网页上的视频"变成"Python 里的字典"。

只做两件事：
  1. BV 号 → cid + 视频信息（标题、UP、时长、总弹幕数、封面）
  2. cid + 分片号 → 这一片的弹幕列表（protobuf 二进制，自己解）

为什么不用第三方库：
  protobuf 的解码规则很简单（varint + length-delimited），
  自己写 40 行就够，省得为了一个接口装 protobuf 编译器。
"""

import json
import re
import time

import requests

import config


# ====================================================================== #
# 【板块 1】异常类型
#   作用：把"B 站返回错误码"和"网络炸了"分开，上层好分别处理。
#   原理：统一继承 BiliError，路由里 except BiliError 就能一把抓。
# ====================================================================== #
class BiliError(RuntimeError):
    """B 站接口层面的错误（返回码非 0、数据缺失等）"""


class BiliNetworkError(BiliError):
    """网络层错误（超时、连接重置）"""


# ====================================================================== #
# 【板块 2】protobuf 最小解码器
#   作用：把 seg.so 吐出来的二进制解析成 (字段号, 类型, 值) 列表。
#   原理：protobuf 每个字段 = 「key + 值」，key = (字段号 << 3) | 类型：
#           类型 0 = varint（数字）      类型 2 = 长度前缀（字符串/嵌套消息）
#           类型 5 = 4 字节定长          类型 1 = 8 字节定长
#         varint 是「每字节 7 位数据 + 1 位续位」的变长整数。
# ====================================================================== #
def _read_varint(buf, i):
    result = 0
    shift = 0
    while True:
        byte = buf[i]
        i += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, i
        shift += 7


def _parse_message(buf):
    """把一段 protobuf 拆成 [(字段号, 类型, 值), ...]"""
    out = []
    i = 0
    n = len(buf)
    while i < n:
        key, i = _read_varint(buf, i)
        field, wire = key >> 3, key & 0x07
        if wire == 0:
            value, i = _read_varint(buf, i)
            out.append((field, 0, value))
        elif wire == 2:
            length, i = _read_varint(buf, i)
            out.append((field, 2, buf[i:i + length]))
            i += length
        elif wire == 5:
            out.append((field, 5, buf[i:i + 4]))
            i += 4
        elif wire == 1:
            out.append((field, 1, buf[i:i + 8]))
            i += 8
        else:                      # 未知类型，放弃后面的内容，避免死循环
            break
    return out


# ====================================================================== #
# 【板块 3】视频信息
#   作用：输入 BV 号，拿到 cid / 标题 / UP / 时长 / 总弹幕数 / 封面。
#   原理：调 x/web-interface/view，它的 data.pages[0].cid 就是第一集的 cid。
#        多 P 视频要按 pages 列表分别取 cid，这里只取第 1 个 P。
# ====================================================================== #
def get_video_info(bvid=None):
    bvid = bvid or config.BILI_BVID
    try:
        resp = requests.get(
            config.API_VIEW,
            params={"bvid": bvid},
            headers=config.HEADERS,
            timeout=config.HTTP_TIMEOUT,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.RequestException as exc:
        raise BiliNetworkError(f"请求视频信息失败：{exc}") from exc

    if payload.get("code") != 0:
        raise BiliError(
            f"视频信息返回错误 code={payload.get('code')} {payload.get('message')}"
        )

    data = payload["data"]
    pages = data.get("pages") or []
    if not pages:
        raise BiliError("视频没有任何分 P，拿不到 cid")

    return {
        "bvid": data["bvid"],
        "cid": pages[0]["cid"],
        "title": data["title"],
        "up_name": data["owner"]["name"],
        "duration": data["duration"],
        "total_danmaku": data["stat"]["danmaku"],
        "total_view": data["stat"]["view"],
        "cover": data["pic"],
        "pubdate": data.get("pubdate", 0),
    }


# ====================================================================== #
# 【板块 4】内容清洗 + 高级弹幕解析
#   作用：把 B 站各种"不是人话"的弹幕变成能直接显示的文字，
#         同时把原始内容完整留档（高级弹幕原文是 JSON，丢了就再也画不出来）。
#   原理：
#     · 普通弹幕（mode=1/4/5）→ 去控制字符、合并连续空白、截到 200 字
#     · 高级弹幕（mode=7）→ 正文其实是 JSON 数组，第 5 项才是人看的字
#         数组 14 项：[fromX, fromY, "1-1", alpha, 文字, 0, 0, toX, toY,
#                      durMs, delay, 1, 字体, 字号]
#         数组 15 项：尾部再多一段 "M585,212L585,212" 的 SVG 路径（轨迹弹幕）
#     · JSON 解析不了（老数据被库里 200 字上限截断过）→ 标 advanced_broken
#   顺序很关键：先解析再截断。反过来截，JSON 就被腰斩，永远解不出来。
# ====================================================================== #
ADVANCED_MODE = 7          # B 站约定：mode=7 就是高级弹幕
MAX_TEXT = 200             # danmaku.content 是 VARCHAR(200)
MAX_RAW = 4000             # 原文兜底上限，防止某天出现超大 JSON 撑爆表

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(text):
    """去掉控制字符、把连续空白压成一个空格"""
    return re.sub(r"\s+", " ", _CTRL_RE.sub("", text)).strip()


def parse_advanced(text):
    """高级弹幕正文 JSON → (可读文字, 类型)；解析失败返回 (None, 'advanced_broken')"""
    try:
        arr = json.loads(text)
    except (ValueError, TypeError):
        return None, "advanced_broken"
    if isinstance(arr, list) and len(arr) >= 5 and isinstance(arr[4], str):
        kind = "advanced_path" if len(arr) >= 15 else "advanced"
        return clean_text(arr[4]), kind
    return None, "advanced_broken"


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def advanced_payload(raw):
    """
    把高级弹幕的 raw JSON 拆成"能直接画"的字段。

    数组结构（下标从 0 起）：
      0 fromX   1 fromY   2 "1-1"(模式串)  3 透明度   4 文字
      5 ??      6 ??      7 toX            8 toY
      9 dur(ms) 10 delay(ms) 11 ??  12 字体  13 字号  14 SVG 路径（仅 15 项时）

    坐标系有个坑：同一批数据里混着两套单位 ——
      · 0.785 这种小数 = 相对宽度/高度的百分比（0~1）
      · 385   这种整数 = 千分比（0~1000）
    统一成 0~1：绝对值 ≤1 的原样用，否则除以 1000。
    """
    try:
        arr = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(arr, list) or len(arr) < 14:
        return None

    def coord(v):
        f = _as_float(v)
        return f if abs(f) <= 1 else f / 1000.0

    text = arr[4] if isinstance(arr[4], str) else ""
    alpha_raw = _as_float(arr[3], 1.0)
    # 透明度也有两套写法：0~1 的小数，或 0~5 左右的分档，统一压到 0.15~1
    alpha = alpha_raw if 0 < alpha_raw <= 1 else min(1.0, max(0.15, alpha_raw / 5.0))

    return {
        "text": clean_text(text)[:80],
        "x0": round(coord(arr[0]), 4),
        "y0": round(coord(arr[1]), 4),
        "x1": round(coord(arr[7]), 4),
        "y1": round(coord(arr[8]), 4),
        "dur": max(int(_as_float(arr[9])), 0),
        "delay": max(int(_as_float(arr[10])), 0),
        "alpha": round(alpha, 3),
        "font": (arr[12] if isinstance(arr[12], str) else "SimHei")[:32],
        "size": max(int(_as_float(arr[13], 1)), 1),
        "path": (arr[14][:400] if len(arr) >= 15 and isinstance(arr[14], str) else None),
    }


# ====================================================================== #
# 【板块 5】拉弹幕分片
#   作用：拿到这一片里所有弹幕，转成字典列表。
#   原理：
#     · seg.so 返回 DmSegMobileReply，其中字段 1 是重复的 DanmakuElem
#     · 每个 DanmakuElem 里：1=弹幕id 2=出现位置(ms) 3=模式 4=字号
#       5=颜色 6=发送者哈希 7=正文 8=发送时间戳
#   注意：同一片反复拉是幂等的，重复的靠弹幕 id 去重，不会重复入库。
# ====================================================================== #
# protobuf 里各字段的编号（写死，来自 B 站的 dm.proto）
F_ID, F_PROGRESS, F_MODE, F_FONTSIZE = 1, 2, 3, 4
F_COLOR, F_CTIME, F_CONTENT = 5, 8, 7


def _parse_rows(body):
    """把 protobuf 二进制拆成弹幕 dict 列表（seg.so 和 history/seg.so 格式一样）"""
    rows = []
    for field, wire, value in _parse_message(body):
        if field != 1 or wire != 2:
            continue
        item = {f: v for f, _, v in _parse_message(value)}
        raw_text = item.get(F_CONTENT, b"")
        if isinstance(raw_text, bytes):
            raw_text = raw_text.decode("utf-8", "replace")
        raw_text = raw_text.strip()
        if not raw_text:
            continue

        mode = item.get(F_MODE, 1)
        kind = "text"
        raw = None
        if mode == ADVANCED_MODE:
            raw = raw_text[:MAX_RAW]              # 原文留档：只防超长，不做语义截断
            readable, kind = parse_advanced(raw_text)
            content = (readable or raw_text)[:MAX_TEXT]
        else:
            content = clean_text(raw_text)[:MAX_TEXT]
            if not content:
                continue

        rows.append({
            "dmid": item.get(F_ID),
            "progress": item.get(F_PROGRESS, 0),
            "mode": mode,
            "fontsize": item.get(F_FONTSIZE, 25),
            "color": item.get(F_COLOR, 16777215),
            "ctime": item.get(F_CTIME, 0),
            "content": content,
            "raw": raw,
            "kind": kind,
        })
    return rows


def _cookie_headers():
    """
    只有配置了 SESSDATA 才带 Cookie。
    这是账号凭据：只在内存里拼成请求头用，绝不打印、绝不入库。
    """
    if not config.HISTORY_ENABLED:
        return {}
    return {"Cookie": f"SESSDATA={config.SESSDATA}"}


def _get_dm(url, params, label):
    """请求一个弹幕接口并解析；两类接口共用（只有 URL 和 Cookie 不同）"""
    headers = dict(config.HEADERS)
    headers.update(_cookie_headers())
    try:
        resp = requests.get(url, params=params, headers=headers,
                            timeout=config.HTTP_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise BiliNetworkError(f"{label}请求失败：{exc}") from exc

    body = resp.content
    # 被风控/未登录时返回的是 JSON 错误或空包，不是 protobuf
    if not body:
        raise BiliError(f"{label}返回空内容（可能被限流，稍后再试）")
    if body[:1] == b"{":
        text = body[:160].decode("utf-8", "replace")
        if "-101" in text:
            raise BiliError(f"{label}需要登录：设置环境变量 BILI_SESSDATA 后重启")
        raise BiliError(f"{label}返回 JSON 错误：{text}")
    return _parse_rows(body)


def fetch_segment(cid, segment=None):
    """匿名池接口：只返回最近的一部分弹幕（几秒一刷，够"追新"用）"""
    segment = segment or config.SEGMENT_INDEX
    return _get_dm(config.API_SEG,
                   {"type": 1, "oid": cid, "segment_index": segment},
                   "弹幕分片")


def fetch_history_segment(cid, segment=None):
    """
    全量历史接口：带 SESSDATA 才可用，返回这一片里**所有**历史弹幕。
    没配置登录态时直接返回空列表（调用方会退回池子模式）。
    """
    if not config.HISTORY_ENABLED:
        return []
    segment = segment or config.SEGMENT_INDEX
    return _get_dm(config.API_HISTORY_SEG,
                   {"type": 1, "oid": cid, "segment_index": segment},
                   "历史分片")


# ====================================================================== #
# 【板块 6】多分片抓取 + 兼容入口
#   作用：视频超过 6 分钟时，把后面的分片也拉下来，不再只抓开头。
#   原理：
#     · seg.so 按 6 分钟一片（360 秒）切片，segment_index 从 1 开始
#     · 分片数 = ceil(时长 / 360)，用 view 接口返回的 duration 算
#     · 拉到的分片按 dmid 去重（不同分片偶尔会重叠边界弹幕）
#     · 单片失败不整体失败：记下错误继续拉下一片，最后再决定要不要抛
#   为什么要设上限：万一 duration 字段异常（B 站偶发 0 或超大），
#        不能让它循环几千次把人家接口和自己都拖死。
# ====================================================================== #
SEGMENT_SECONDS = 360


def segments_for(duration):
    """根据视频时长算要拉几个分片（至少 1 个，最多 config.MAX_SEGMENTS 个）"""
    try:
        seconds = int(duration or 0)
    except (TypeError, ValueError):
        seconds = 0
    if seconds <= 0:
        return 1
    count = (seconds + SEGMENT_SECONDS - 1) // SEGMENT_SECONDS
    return max(1, min(count, int(config.MAX_SEGMENTS)))


def fetch_all_segments(cid, duration=None, progress=None, history=None):
    """
    把这条视频该拉的弹幕全部拉下来。

    progress(seg, total) 是可选回调，给前端显示"第几片"用的。
    history=True 时额外来一遍全量历史接口（需要 SESSDATA）；
    不传就按 config.HISTORY_ENABLED 自动判断。
    返回 (rows, pages_ok, errors, history_ok)。
    """
    if history is None:
        history = config.HISTORY_ENABLED
    total = segments_for(duration)
    merged = {}
    pages_ok = 0
    errors = []
    history_ok = 0

    # 第一轮：全量历史（有登录态才走），把老弹幕一次性补齐
    for seg in range(1, total + 1) if history else []:
        if progress:
            progress(seg, total)
        try:
            rows = fetch_history_segment(cid, seg)
        except BiliError as exc:
            errors.append(f"历史分片 {seg}: {exc}")
            continue
        history_ok += 1
        for row in rows:
            merged[row["dmid"]] = row
        time.sleep(0.4)                    # 历史接口更容易被限流，慢一点

    # 第二轮：匿名池（负责"追新"；也是没登录时的唯一数据来源）
    for seg in range(1, total + 1):
        if progress and not history:
            progress(seg, total)
        try:
            rows = fetch_segment(cid, seg)
        except BiliError as exc:
            errors.append(f"分片 {seg}: {exc}")
            if seg == 1 and not merged:
                raise                  # 一片都没拿到才冒泡，否则用已拿到的
            continue
        pages_ok += 1
        for row in rows:
            merged[row["dmid"]] = row
        time.sleep(0.35)                   # 多片之间稍微歇一下，别显得像在刷
    return list(merged.values()), pages_ok, errors, history_ok


def sync_once(cid, duration=None, progress=None, history=None):
    """一次完整同步：拉所有分片（被 app.py 的轮询线程调用）"""
    return fetch_all_segments(cid, duration, progress, history)


def now_ts():
    return int(time.time())
