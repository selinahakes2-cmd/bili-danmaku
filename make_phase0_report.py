# -*- coding: utf-8 -*-
"""阶段 0 报告 v2：匿名 vs 登录态（SESSDATA）对比，产出 Markdown + 图表。"""
import json
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ANON = os.path.join(HERE, "phase0_report.anon.json")
AUTH = os.path.join(HERE, "phase0_report.json")
MD = os.path.join(HERE, "phase0-报告.md")
PNG = os.path.join(HERE, "phase0-指标对比.png")

FONT = r"C:\Windows\Fonts\msyh.ttc"
BG = (250, 250, 252)
INK = (33, 37, 41)
MUTED = (110, 117, 125)
ANON_C = (200, 210, 220)
AUTH_C = (31, 58, 95)
ACC = (251, 114, 153)


def font(size, bold=False):
    try:
        return ImageFont.truetype(FONT, size, index=1 if bold else 0)
    except Exception:
        return ImageFont.truetype(FONT, size)


def chart(rows):
    W, H = 1040, 600
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_title, f_lab, f_num, f_small = font(21, True), font(13), font(12), font(11)

    d.text((36, 24), "同一批视频：匿名接口 vs 登录态（SESSDATA）", font=f_title, fill=INK)
    d.text((36, 56), "登 录 态 下 seg.so 单次返回量提升 4–5 倍，覆盖率从个位数升到 70–95%", font=f_small, fill=MUTED)

    left, right = 40, W - 250
    top, gap, bar_h = 108, 76, 20
    maxv = max(max(r["anon"], r["auth"]) for r in rows)

    for i, r in enumerate(rows):
        y = top + i * gap
        d.text((left, y - 6), r["label"], font=f_lab, fill=INK)

        wa = int((right - left) * r["anon"] / maxv)
        d.rounded_rectangle([left, y + 14, left + max(wa, 2), y + 14 + bar_h], 7, fill=ANON_C)
        wa2 = int((right - left) * r["auth"] / maxv)
        d.rounded_rectangle([left, y + 14 + bar_h + 4, left + max(wa2, 2), y + 14 + bar_h * 2 + 4], 7, fill=AUTH_C)

        d.text((right + 10, y + 10), "匿名 %d（%.1f%%）" % (r["anon"], r["anon_cov"]), font=f_num, fill=MUTED)
        d.text((right + 10, y + 30), "登录 %d（%.1f%%）" % (r["auth"], r["auth_cov"]), font=f_num, fill=AUTH_C)
        d.text((right + 10, y + 50), "提升 ×%.1f" % r["gain"], font=f_num, fill=ACC)

    ly = top + len(rows) * gap + 8
    d.rounded_rectangle([left, ly, left + 16, ly + 11], 4, fill=ANON_C)
    d.text((left + 24, ly - 4), "匿名（无 SESSDATA）", font=f_num, fill=INK)
    d.rounded_rectangle([left + 170, ly, left + 186, ly + 11], 4, fill=AUTH_C)
    d.text((left + 194, ly - 4), "登录态（带 SESSDATA）", font=f_num, fill=INK)
    d.text((left + 360, ly - 4), "条形长度按本组最大值归一化，括号内为覆盖率", font=f_small, fill=MUTED)

    img.save(PNG)
    return PNG


def main():
    anon = {r["bvid"]: r for r in json.load(open(ANON, encoding="utf-8"))}
    auth = json.load(open(AUTH, encoding="utf-8"))

    rows = []
    for a in auth:
        b = anon.get(a["bvid"], {})
        rows.append({
            "bvid": a["bvid"], "label": a["label"], "duration": a["duration"],
            "site": a["site_total"],
            "anon": b.get("rows", 0), "anon_cov": b.get("coverage_pct") or 0,
            "auth": a["rows"], "auth_cov": a.get("coverage_pct") or 0,
            "gain": (a["rows"] / b["rows"]) if b.get("rows") else 0,
            "emo": a["emotion_fill_pct"], "hl": a["highlights"],
            "hot": a["hottest_window_n"], "heat": a["heat_fill_pct"],
            "words": a["words"], "spam": a["spam_pct"], "sec": a.get("seconds") or 0,
        })

    chart(rows)

    tot_anon = sum(r["anon"] for r in rows)
    tot_auth = sum(r["auth"] for r in rows)
    avg_auth = sum(r["auth_cov"] for r in rows) / len(rows)
    avg_anon = sum(r["anon_cov"] for r in rows) / len(rows)

    L = []
    L.append("# 阶段 0：数据规模 vs 分析效果（匿名 / 登录态对比）\n")
    L.append("采集时间 2026-11-24。同一批 6 个视频、同样的分片与重试策略，只改变是否携带 `SESSDATA`。")
    L.append("原始数据：`phase0_report.anon.json`（匿名）、`phase0_report.json`（登录态）、明细 `phase0_rows.sqlite`（%d 条）。\n" % tot_auth)
    L.append("![指标对比](phase0-指标对比.png)\n")

    L.append("## 一、抓取量对比\n")
    L.append("| 视频 | 时长 | 站内总数 | 匿名抓到 | 覆盖率 | 登录态抓到 | 覆盖率 | 提升 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        L.append("| %s | %ds | %d | %d | %.1f%% | **%d** | **%.1f%%** | ×%.1f |" % (
            r["label"], r["duration"], r["site"], r["anon"], r["anon_cov"], r["auth"], r["auth_cov"], r["gain"]))
    L.append("| **合计** | — | %d | %d | %.1f%% | **%d** | **%.1f%%** | ×%.1f |" % (
        sum(r["site"] for r in rows), tot_anon, avg_anon, tot_auth, avg_auth, tot_auth / tot_anon))
    L.append("\n覆盖率均值：匿名 **%.1f%%** → 登录态 **%.1f%%**；总条数 %d → %d。\n" % (avg_anon, avg_auth, tot_anon, tot_auth))

    L.append("## 二、登录态下的分析指标\n")
    L.append("| 视频 | 情绪桶非空 | 名场面 | 最挤窗口 | 热力非空格 | 词表 | 刷屏占比 | 耗时 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        L.append("| %s | %.1f%% | %d | %d 条 | %.1f%% | %d | %.1f%% | %.1fs |" % (
            r["label"], r["emo"], r["hl"], r["hot"], r["heat"], r["words"], r["spam"], r["sec"]))

    L.append("""
## 三、六条结论

**1）真正的瓶颈不是"匿名"，而是"匿名池的配额"。**
带登录态后同一个 `seg.so` 单次返回从 329 条涨到 1,533 条（29 秒视频），长视频单次能到 1,200 条。
覆盖率均值从 **@VAL@ 提升到 @VAL@**，中·409s 与长·1994s 两档直接到 88%% / 91%%。

**2）`history/seg.so` 现在不可用。**
无论带不带 `SESSDATA`、无论是否做 wbi 签名（`w_rid`+`wts`），该接口一律返回
`{"code":-400,"message":"请求错误"}`。所以"历史全量"这条路当前走不通，
能拿到的上限就是登录态下各分片池子的总量——**对多数视频已经够用（70%%–95%%）**。

**3）29 秒视频仍然只有 7.1%%，是单段池子上限造成的结构性限制。**
它只有一个分片，池子封顶 ~1,533 条，而站内有 21,691 条。短视频想"接近全量"做不到，
除非走别的接口（需要更完整的签名或客户端协议）。**结论：分析目标应以中长视频为主。**

**4）情绪桶 100%% 非空反而说明参数不对。**
六个视频情绪非空率全部 100%%——40 个桶对 29 秒（每桶 0.7 秒）和对 1994 秒（每桶 50 秒）都太粗。
数据够多以后，桶宽应该按"每桶 ≥50 条"反推，而不是固定 40 个。

**5）热力非空率随数据量线性改善：10%% → 79%%。**
409 秒那个视频 79.1%% 的非空格意味着 24 小时 × 40 进度桶的二维分布真正成形了，
可以用来回答"哪个时段、哪个进度段的弹幕最密"。

**6）刷屏率与视频类型强相关（5%%–48%%），剔除必须默认开。**
短中·144s 最高 47.6%%，中·409s 只有 5.3%%。不剔除的话词云会被同文刷屏完全占据。

## 四、对阶段 1 的三个决定

1. **主线用「中·409s」+「长·1994s」**：覆盖率 88.7% / 90.9%，热力非格 79.1% / 19.9%，数据量 3,152 / 4,599 条。
2. **分析参数全部改成自适应**：桶宽按"每桶 ≥50 条"，名场面数按"每 1,000 条给 3 个"（不再写死 8），词表 top 按数据量放大到 400。
3. **采集环节固化两件事**：必须带 `SESSDATA`（覆盖率 4–5 倍差距），必须记录"分片成功率 + 覆盖率"两个数字，否则结论无法自证。

## 五、复现命令

```powershell
cd <项目目录>
$env:BILI_SESSDATA='<你的 SESSDATA>'
.\\.venv\\Scripts\\python.exe phase0_report.py
```

不带 `SESSDATA` 就是匿名对照组；输出表里的「覆盖率」列就是上面两个基线。
""".replace("@VAL@", "%.1f%%" % avg_anon, 1).replace("@VAL@", "%.1f%%" % avg_auth, 1))

    md_text = "\n".join(L).replace("%%", "%")
    open(MD, "w", encoding="utf-8").write(md_text)
    print("写入", MD, os.path.getsize(MD), "B")
    print("写入", PNG, os.path.getsize(PNG), "B")


if __name__ == "__main__":
    main()
