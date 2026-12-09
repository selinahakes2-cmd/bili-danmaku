# -*- coding: utf-8 -*-
"""
textmine.py —— 弹幕文本挖掘：分词、词云、情绪打分。

为什么单独一个文件：
    分词和情绪判断是"文本算法"，跟抓取（bili.py）、入库（db.py）、
    路由（app.py）都不该搅在一起。这一层只吃 (progress, content) 这样的
    简单行，吐 dict，方便单独测。

为什么情绪用词典而不是模型：
    弹幕只有几个字，是"哈哈哈/泪目/破防/太绝了"这类强信号词，
    词典法又快又能解释（能指出是被哪个词判正的）；
    装 snownlp 要多 40 MB 模型、每条要跑一遍模型，这里不值当。

# 【板块 1】停用词与词典
# 【板块 2】切词与词频
# 【板块 3】情绪打分
# 【板块 4】情绪时间序列
"""

import math
from collections import Counter

import jieba

jieba.setLogLevel(60)          # 关掉 jieba 的 "Building prefix dict" 提示


# ====================================================================== #
# 【板块 1】停用词与情绪词典
#   作用：把"没有信息量的词"和"带情绪的形容词/动词"分开装。
#   原理：弹幕里最高频的词往往是虚词和口头禅（哈哈、这个、什么），
#        不剔掉词云就是一坨"哈哈哈"；情绪词则要能正负对立。
# ====================================================================== #
STOPWORDS = set("""
的 了 是 在 我 你 他 她 它 们 这 那 个 就 都 也 还 又 再 才 只 把 被 让 给 和 与 及 或
啊 呀 吧 呢 吗 哦 噢 喔 嗯 哈 呵 嘿 喂 哇 诶 欸 哎 唉 咦 噢 咯 啦 嘞 咯 呗 嘛 捏
一个 一下 一些 一样 一起 一直 一点 一定 一般 一共 一切 一边 一会 没什么 什么 怎么
这个 那个 这样 那样 这种 那种 这里 那里 现在 时候 已经 可以 没有 就是 不是 还是
真的 好像 感觉 觉得 应该 可能 因为 所以 但是 然后 而且 如果 虽然 不过 直接 整个
视频 弹幕 前排 前面 后面 楼上 楼下 第 次 遍 秒 分钟 UP up up主 主 三连 投币 收藏
哈哈 哈哈哈 哈哈哈哈 哈哈哈哈哈哈 草 233 2333 666 前方 高能 空降 预警 已阅 路过 打卡
""".split())

# 正向情绪词（出现即 +1）
POS_WORDS = set("""
好 棒 赞 强 牛 牛逼 厉害 精彩 优秀 完美 舒服 开心 高兴 快乐 幸福 喜欢 爱 感动 泪目
笑死 好笑 搞笑 有趣 有意思 绝了 神作 神 强无敌 燃 帅 美 漂亮 可爱 好听 好看 好评
破防 泪崩 哭了 想哭 泪目 心疼 温暖 治愈 震撼 惊艳 惊叹 顶级 极致 天花板 无解 无敌
支持 感谢 谢谢 谢谢up 辛苦 专业 硬核 高质量 用心 良心 值得 推荐 爱了 上头 循环
""".split())

# 负向情绪词（出现即 -1）
NEG_WORDS = set("""
差 烂 垃圾 无聊 难看 难听 失望 恶心 讨厌 恨 烦 难受 尴尬 拉胯 拉 崩 崩了 完蛋
拉稀 稀烂 劝退 无聊 尴尬 离谱 抄袭 水 敷衍 糊弄 服了 无语 裂开 寄 寄了 白给
可惜 遗憾 糟糕 暴毙 退钱 举报 差评 不行 一般般 浪费 浪费时间 破 坏 卡 卡顿
""".split())

# 否定词：后面跟情绪词要翻转
NEGATORS = set("不 没 没有 别 无 未 非 莫 勿 毫无 并不 不是".split())

# 正向表情/符号（emoji 在弹幕里很常见）
POS_SIGNS = set("哈哈 哈哈哈 哈哈哈哈 笑 草 233 2333 666 牛批 awsl 泪目 dddd".split())

# 合并成 [(词, 权重)] 并按长度倒序：长词优先匹配，
# 否则"太强"会被拆成"太"+"强"、"不好"会被当成两个词。
_LEXICON = sorted(
    [(w, 1.0) for w in POS_WORDS] + [(w, -1.0) for w in NEG_WORDS],
    key=lambda item: len(item[0]),
    reverse=True,
)


# ====================================================================== #
# 【板块 2】切词与词频
#   作用：把一堆弹幕切成词，统计出现最多的前 N 个。
#   原理：
#     · jieba 精确模式切中文，英文/数字会被切成独立 token
#     · 过滤：停用词、长度 < 2、纯数字、纯标点、含 URL 的
#     · 词云只看"内容词"，所以 spam（刷屏）在取数时已经被 db 排除了
# ====================================================================== #
def _clean_token(token):
    token = token.strip()
    if len(token) < 2:
        return None
    if token in STOPWORDS:
        return None
    if token.isdigit():
        return None
    if all(not ch.isalnum() for ch in token):
        return None
    return token


def word_freq(texts, top=60, min_len=2, max_len=8):
    """
    texts: 可迭代的字符串
    返回 [{"word": ..., "n": ...}, ...]（按次数倒序）
    """
    counter = Counter()
    for text in texts:
        if not text:
            continue
        for token in jieba.cut(str(text)):
            token = _clean_token(token)
            if not token or not (min_len <= len(token) <= max_len):
                continue
            counter[token] += 1
    return [{"word": w, "n": n} for w, n in counter.most_common(top)]


# ====================================================================== #
# 【板块 3】情绪打分
#   作用：给一条弹幕打 -1 ~ +1 的分。
#   原理：
#     · 不做"按词查表"，而是**在原文里做最长匹配**：
#       从每个位置开始试词典里最长的词，命中就跳过去。
#       这样"太强/不好/笑死我了"这类连写都能整词命中，
#       不会被 jieba 切成"太"+"强"而与词典错位
#     · 命中词前面 3 个字里若有否定词（不/没/别…），整个权重翻符号
#     · 最后用 sqrt(命中数) 归一化，避免长弹幕分数被词数放大
# ====================================================================== #
def sentiment(text):
    if not text:
        return 0.0
    s = str(text)
    n = len(s)
    score = 0.0
    hits = 0
    i = 0
    while i < n:
        for word, weight in _LEXICON:
            if s.startswith(word, i):
                window = s[max(0, i - 3):i]
                flipped = any(neg in window for neg in NEGATORS)
                score += -weight if flipped else weight
                hits += 1
                i += len(word)
                break
        else:
            i += 1
    if not hits:
        return 0.0
    raw = score / math.sqrt(hits)
    return max(-1.0, min(1.0, raw))


# ====================================================================== #
# 【板块 4】情绪时间序列
#   作用：把每条弹幕的分数按时间桶平均，画成一条"情绪曲线"。
#   原理：
#     · 桶宽 = 视频时长 / buckets，保证固定根数的柱子
#     · 每组三个值：条数 volume、平均情绪 score、正/负条数占比
#     · 没有弹幕的桶 score 记 None，前端画成断线而不是掉到 0
# ====================================================================== #
def emotion_series(rows, duration, buckets=40):
    # 注意单位：view 接口给的 duration 是**秒**，弹幕 progress 是**毫秒**
    try:
        seconds = float(duration or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds <= 0:
        seconds = 30.0
    duration_ms = int(seconds * 1000)
    buckets = max(6, min(int(buckets), 120))
    width = duration_ms / buckets

    vols = [0] * buckets
    sums = [0.0] * buckets
    pos = [0] * buckets
    neg = [0] * buckets

    for row in rows:
        try:
            progress = int(row.get("progress") or 0)
        except (TypeError, ValueError):
            continue
        idx = min(buckets - 1, max(0, int(progress / width)))
        value = sentiment(row.get("content"))
        vols[idx] += 1
        sums[idx] += value
        if value > 0.15:
            pos[idx] += 1
        elif value < -0.15:
            neg[idx] += 1

    items = []
    for i in range(buckets):
        n = vols[i]
        items.append({
            "t": round(i * width / 1000, 2),           # 桶起点（秒）
            "volume": n,
            "score": round(sums[i] / n, 3) if n else None,
            "pos": pos[i],
            "neg": neg[i],
        })
    total = sum(vols)
    return {
        "buckets": buckets,
        "duration": seconds,
        "total": total,
        "items": items,
        "average": round(sum(sums) / total, 3) if total else 0.0,
    }


# ====================================================================== #
# 【板块 5】同义刷屏识别（梗聚类）
#   作用：把"说法不一样但其实是同一个梗"的弹幕归成一类。
#   原理：
#     · 先归一化：去空格/标点、全角转半角、英文小写
#       （弹幕为了避审核常在字之间加空格：「埃 及 国 歌」）
#     · 用 difflib 的相似度（基于最长匹配子串，对"加一个字/换一个词"很敏感）
#     · 单遍贪心聚类：按条数从多到少，和每个簇的代表比，够像就并入
#       簇代表始终是"N×原文"里最热的那条，人看着最直观
#   为什么不用 embedding：
#     弹幕是短文本，几百条量级，SequenceMatcher 毫秒级；
#     上模型要多几百 MB 且没法解释"为什么这俩归一类"。
# ====================================================================== #
_SIM_STRIP = set(" \t\r\n　!！?？,，.。;；:：、~～…·-—_+=*&^%$#@/\\|()（）[]【】{}<>《》\"'“”‘’")


def normalize(text):
    """把一条弹幕压成"只留字"的形式，用于相似度比较"""
    if not text:
        return ""
    out = []
    for ch in str(text):
        if ch in _SIM_STRIP:
            continue
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:          # 全角 ASCII → 半角
            ch = chr(code - 0xFEE0)
        out.append(ch.lower())
    return "".join(out)


def similarity(a, b):
    """两条弹幕（已归一化）的相似度，0~1"""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if len(short) / len(long_) < 0.6:          # 长度差太多，不可能是同一个梗
        return 0.0
    from difflib import SequenceMatcher
    return SequenceMatcher(None, a, b).ratio()


def cluster_phrases(items, threshold=0.72, min_total=4, max_variants=4):
    """
    items: [{"content": str, "n": int}, ...]（通常是"按原文聚合后的条数"）
    返回 [{"rep": str, "total": int, "variants": [{"content","n"}], "keys": [str]}]
          total = 簇内所有变体的条数之和，按 total 倒序
    """
    clusters = []
    for item in sorted(items, key=lambda x: -int(x.get("n") or 0)):
        text = str(item.get("content") or "")
        key = normalize(text)
        n = int(item.get("n") or 0)
        if len(key) < 2 or n <= 0:
            continue
        placed = False
        for cluster in clusters:
            if similarity(key, cluster["_key"]) >= threshold:
                cluster["total"] += n
                cluster["variants"].append({"content": text, "n": n})
                cluster["keys"].append(key)
                placed = True
                break
        if not placed:
            clusters.append({
                "rep": text,
                "total": n,
                "variants": [{"content": text, "n": n}],
                "keys": [key],
                "_key": key,
            })
    out = []
    for cluster in clusters:
        if cluster["total"] < min_total:
            continue
        cluster.pop("_key", None)
        cluster["variants"] = cluster["variants"][:max_variants]
        cluster["kinds"] = len(cluster["variants"])
        out.append(cluster)
    return sorted(out, key=lambda c: -c["total"])


# ====================================================================== #
# 【板块 6】带时间的词频
#   作用：给动态词云提供"每个词大概出现在视频第几秒"。
#   原理：
#     · 一条弹幕可能被切成多个词，这个词的 t = 它出现过的弹幕 progress 平均
#     · 只保留词频前 N 的词，避免返回几千个点
# ====================================================================== #
def words_with_time(rows, top=60, min_len=2, max_len=8):
    """
    rows: [{"progress": ms, "content": str}, ...]
    返回 [{"word","n","t"}...]，t 单位是秒
    """
    counter = Counter()
    sums = {}
    for row in rows:
        text = row.get("content")
        if not text:
            continue
        try:
            progress = float(row.get("progress") or 0)
        except (TypeError, ValueError):
            progress = 0.0
        for token in jieba.cut(str(text)):
            token = _clean_token(token)
            if not token or not (min_len <= len(token) <= max_len):
                continue
            counter[token] += 1
            sums[token] = sums.get(token, 0.0) + progress
    items = []
    for word, n in counter.most_common(top):
        items.append({
            "word": word,
            "n": n,
            "t": round(sums[word] / n / 1000, 2) if n else 0.0,
        })
    return items
