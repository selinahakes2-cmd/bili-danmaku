# -*- coding: utf-8 -*-
"""
阶段 0 数据采集与「数据规模 vs 分析效果」对比（不依赖数据库）。

为什么不用数据库：
    本机 MySQL 跑在 WSL 里，而 WSL 的 systemd 引导不稳定（dmesg 可见
    `/sbin/init failed to start within 10000ms`），服务每隔一两分钟就被
    停一次。阶段 0 只需要「抓多少条、能分析出什么」，把数据放在内存里
    算完就落 JSON + SQLite 备份，反而更稳。

产出：
    phase0_report.json   每个视频的抓取统计 + 分析效果指标
    phase0_rows.sqlite   原始弹幕（方便后续换回 MySQL 或做二次分析）
"""
import json
import os
import sqlite3
import statistics
import sys
import time

import bili
import textmine

# 短 / 短中 / 中 / 中长 / 长，外加一个基线（原项目那个 29 秒视频）
TARGETS = [
    ("BV1cD4y1S7Yx", "基线·29s"),
    ("BV1hZySzXEtg", "短·82s"),
    ("BV1rryhzDEy8", "短中·144s"),
    ("BV121yjzQEWf", "中·409s"),
    ("BV12GypzBEfE", "中长·760s"),
    ("BV1Aiy9zWEDc", "长·1994s"),
]

DELAY = 1.5
HERE = os.path.dirname(os.path.abspath(__file__))
REPORT = os.path.join(HERE, "phase0_report.json")
SQLITE = os.path.join(HERE, "phase0_rows.sqlite")


def fetch_video(bvid):
    """抓一个视频的全部弹幕，返回 (info, rows, seg_stat)。"""
    info = bili.get_video_info(bvid)
    cid, duration = info["cid"], info["duration"]
    segs = bili.segments_for(duration)

    rows, seg_stat = [], []
    for seg in range(1, segs + 1):
        t0 = time.time()
        hist, pool, err = None, None, None
        for attempt in range(1, 4):
            try:
                if bili.config.HISTORY_ENABLED:
                    try:
                        hist = bili.fetch_history_segment(cid, seg)
                    except bili.BiliError as hexc:
                        if seg == 1 and attempt == 1:
                            print("     (history 接口不可用，仅用池子): %s" % str(hexc)[:56])
                        hist = []
                pool = bili.fetch_segment(cid, seg)
                break
            except bili.BiliError as exc:
                err = exc
                if attempt < 3:
                    time.sleep(2.5 * attempt)
        if pool is None and hist is None:
            seg_stat.append({"seg": seg, "n": 0, "ms": int((time.time() - t0) * 1000), "err": str(err)[:100]})
            print("     片 %d/%d  失败(3 次): %s" % (seg, segs, str(err)[:80]))
        else:
            merged = {}
            for r in (hist or []):
                merged[r["dmid"]] = r
            for r in (pool or []):
                merged.setdefault(r["dmid"], r)
            part = list(merged.values())
            rows.extend(part)
            seg_stat.append({"seg": seg, "n": len(part), "ms": int((time.time() - t0) * 1000),
                             "hist": len(hist or []), "pool": len(pool or []), "err": None})
            print("     片 %d/%d  历史 %4d + 池 %4d = %5d 条  %6d ms" % (
                seg, segs, len(hist or []), len(pool or []), len(part), (time.time() - t0) * 1000))
        if seg < segs:
            time.sleep(DELAY)

    seen, uniq = set(), []
    for r in rows:
        if r["dmid"] not in seen:
            seen.add(r["dmid"])
            uniq.append(r)
    return info, uniq, seg_stat


def highlights_py(rows, window=3.0, top=8, min_count=4):
    """纯 Python 版名场面定位（与 db.highlights 同思路：滑窗 + 多样性加权 + 去重叠）。"""
    pts = sorted(((r["progress"] / 1000.0, r.get("content") or "") for r in rows), key=lambda x: x[0])
    span = window
    best = []
    lo = 0
    for hi in range(len(pts)):
        while pts[hi][0] - pts[lo][0] > span:
            lo += 1
        seg = pts[lo:hi + 1]
        n = len(seg)
        if n < min_count:
            continue
        uniq = len({c for _, c in seg if c})
        diversity = uniq / n if n else 0
        score = n * (0.55 + 0.45 * diversity)
        best.append({"start": pts[lo][0], "n": n, "score": score})

    best.sort(key=lambda x: -x["score"])
    picked = []
    for b in best:
        if all(abs(b["start"] - p["start"]) >= span * 0.9 for p in picked):
            picked.append(b)
        if len(picked) >= top:
            break
    return picked


def analyze(rows, duration):
    """对一个视频算分析效果指标。"""
    if not rows:
        return {"rows": 0, "unique_contents": 0, "avg_len": 0, "emotion_buckets": 0,
                "emotion_nonempty": 0, "emotion_fill_pct": 0.0, "highlights": 0,
                "hottest_window_n": 0, "heat_cells": 0, "heat_fill_pct": 0.0,
                "words": 0, "words_top1": None, "spam_rows": 0, "spam_pct": 0.0, "top_dup": 0}
    emo = textmine.emotion_series(rows, duration, buckets=40)
    emo_items = emo.get("items", []) if isinstance(emo, dict) else []
    nonempty = sum(1 for b in emo_items if b.get("volume"))

    hl = highlights_py(rows, window=3.0, top=8, min_count=4)

    # 热力：小时 × progress 分桶（40 桶），统计非空格数（上限 24×40）
    cells = set()
    for r in rows:
        hour = time.localtime(r.get("ctime") or 0).tm_hour
        bucket = min(int((r["progress"] / 1000.0) / max(duration, 1) * 40), 39)
        cells.add((hour, bucket))

    texts = [r.get("content") or "" for r in rows]
    words = textmine.word_freq(texts, top=200)

    # 刷屏占比：同文出现 >= 8 次算刷屏
    from collections import Counter
    cnt = Counter(t for t in texts if t)
    spam_rows = sum(c for t, c in cnt.items() if c >= 8)
    top_dup = max(cnt.values()) if cnt else 0

    lens = [len(t) for t in texts if t]
    return {
        "rows": len(rows),
        "unique_contents": len(cnt),
        "avg_len": round(statistics.mean(lens), 1) if lens else 0,
        "emotion_buckets": len(emo_items),
        "emotion_nonempty": nonempty,
        "emotion_fill_pct": round(nonempty * 100.0 / len(emo_items), 1) if emo_items else 0,
        "highlights": len(hl),
        "hottest_window_n": hl[0]["n"] if hl else 0,
        "heat_cells": len(cells),
        "heat_fill_pct": round(len(cells) * 100.0 / (24 * 40), 1),
        "words": len(words),
        "words_top1": (words[0]["word"] if words else None),
        "spam_rows": spam_rows,
        "spam_pct": round(spam_rows * 100.0 / len(rows), 1),
        "top_dup": top_dup,
    }


def save_sqlite(all_rows):
    if os.path.exists(SQLITE):
        os.remove(SQLITE)
    con = sqlite3.connect(SQLITE)
    con.execute("""CREATE TABLE danmaku(
        bvid TEXT, dmid INTEGER PRIMARY KEY, progress INTEGER, mode INTEGER,
        fontsize INTEGER, color INTEGER, ctime INTEGER, content TEXT, kind TEXT)""")
    con.executemany("INSERT OR IGNORE INTO danmaku VALUES(?,?,?,?,?,?,?,?,?)",
                    [(r["bvid"], r["dmid"], r["progress"], r["mode"], r["fontsize"],
                      r["color"], r["ctime"], r["content"], r["kind"]) for r in all_rows])
    con.commit()
    con.close()


def main():
    results, all_rows = [], []

    for bvid, label in TARGETS:
        print("\n─── %s  %s ───" % (bvid, label))
        t0 = time.time()
        info = rows = seg_stat = None
        for attempt in range(1, 4):
            try:
                info, rows, seg_stat = fetch_video(bvid)
                break
            except Exception as exc:
                print("   ! 第 %d 次失败: %s" % (attempt, str(exc)[:110]))
                if attempt < 3:
                    time.sleep(3.0)
        if info is None:
            results.append({"bvid": bvid, "label": label, "error": "重试 3 次仍失败"})
            continue

        a = analyze(rows, info["duration"])
        rec = dict(a,
                   bvid=bvid, label=label, title=info["title"], up=info["up_name"],
                   duration=info["duration"], site_total=info["total_danmaku"],
                   segments=len(seg_stat),
                   segments_ok=sum(1 for s in seg_stat if not s["err"]),
                   seconds=round(time.time() - t0, 1),
                   coverage_pct=round(len(rows) * 100.0 / info["total_danmaku"], 2) if info["total_danmaku"] else None)
        results.append(rec)
        all_rows.extend(dict(r, bvid=bvid) for r in rows)
        print("   完成: %d 条 / 站内 %d 条（%.2f%%），耗时 %.1fs"
              % (len(rows), info["total_danmaku"], rec["coverage_pct"] or 0, rec["seconds"]))

    print("\n" + "=" * 96)
    print("%-22s %7s %7s %7s %7s %7s %7s %7s %7s" % (
        "视频", "时长s", "抓到", "覆盖%", "情绪%", "高潮", "热力%", "词数", "刷屏%"))
    print("-" * 96)
    for r in results:
        if r.get("error"):
            print("%-22s  失败: %s" % (r["label"], r["error"][:50]))
            continue
        print("%-22s %7d %7d %6.1f%% %6.1f%% %7d %6.1f%% %7d %6.1f%%" % (
            r["label"], r["duration"], r["rows"], r.get("coverage_pct") or 0,
            r["emotion_fill_pct"], r["highlights"], r["heat_fill_pct"],
            r["words"], r["spam_pct"]))

    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    if all_rows:
        save_sqlite(all_rows)
    print("\n报告: %s\n明细库: %s\n弹幕总数: %d" % (REPORT, SQLITE, len(all_rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
