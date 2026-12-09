# -*- coding: utf-8 -*-
"""
阶段 0：批量抓取 5 个热门视频的弹幕，并产出「数据规模 vs 分析效果」对比数据。

用法：
    python batch_phase0.py            # 抓取 + 入库 + 统计
    python batch_phase0.py --stats    # 只统计库里已有的

设计要点（为什么这么写）：
  1. 每个视频按 duration 分段（每片 6 分钟），逐片请求，片间 sleep 1.5 秒——
     匿名池接口对高频请求很敏感，慢一点换稳定。
  2. 每片都记录 HTTP 状态与耗时，最后汇总 429/失败率，用来证明「限流是真实存在的」。
  3. 抓完立刻按 bvid 入库（INSERT IGNORE 去重），不依赖页面轮询。
  4. 统计口径统一：情绪桶非空率 / 名场面数 / 热力非空格率 / 词表规模，
     这几个指标正是「数据量够不够」的直接体现。
"""
import argparse
import json
import os
import sys
import time

import bili
import db
import textmine

# 5 个视频：短(82s) / 短中(144s) / 中(409s) / 中长(760s) / 长(1994s)
TARGETS = [
    "BV1hZySzXEtg",   # 82s   1,462 条
    "BV1rryhzDEy8",   # 144s  1,308 条
    "BV121yjzQEWf",   # 409s  3,506 条
    "BV12GypzBEfE",   # 760s  3,807 条
    "BV1Aiy9zWEDc",   # 1994s 4,840 条
]

DELAY = 1.5          # 片间间隔（秒）
REPORT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phase0_report.json")


def crawl_one(bvid):
    """抓一个视频：取信息 → 逐片拉弹幕 → 入库。返回本片的统计。"""
    t0 = time.time()
    info = bili.get_video_info(bvid)
    cid, duration = info["cid"], info["duration"]
    segs = bili.segments_for(duration)

    print("\n─── %s ───" % bvid)
    print("   标题: %s" % info["title"][:44])
    print("   时长: %ds   分段: %d   站内弹幕: %d" % (duration, segs, info["total_danmaku"]))

    db.upsert_video(info)

    rows, seg_stat = [], []
    for seg in range(1, segs + 1):
        st = time.time()
        try:
            part = bili.fetch_segment(cid, seg)
            rows.extend(part)
            seg_stat.append({"seg": seg, "n": len(part), "ms": int((time.time() - st) * 1000), "err": None})
            print("   片 %d/%d  %5d 条  %6d ms" % (seg, segs, len(part), (time.time() - st) * 1000))
        except bili.BiliError as exc:
            seg_stat.append({"seg": seg, "n": 0, "ms": int((time.time() - st) * 1000), "err": str(exc)[:120]})
            print("   片 %d/%d  失败: %s" % (seg, segs, str(exc)[:100]))
        if seg < segs:
            time.sleep(DELAY)

    # 按 dmid 去重（同一片内也可能重复）
    seen, uniq = set(), []
    for r in rows:
        if r["dmid"] not in seen:
            seen.add(r["dmid"])
            uniq.append(r)

    inserted = db.insert_danmaku(uniq, bvid) if uniq else 0
    elapsed = time.time() - t0

    ok = sum(1 for s in seg_stat if not s["err"])
    print("   合计 %d 条（去重后 %d），新增入库 %d，耗时 %.1fs，成功片 %d/%d"
          % (len(rows), len(uniq), inserted, elapsed, ok, segs))

    return {
        "bvid": bvid,
        "title": info["title"],
        "up": info["up_name"],
        "duration": duration,
        "total_danmaku_site": info["total_danmaku"],
        "segments": segs,
        "fetched": len(rows),
        "unique": len(uniq),
        "inserted": inserted,
        "seconds": round(elapsed, 1),
        "segments_ok": ok,
        "segments_failed": segs - ok,
        "seg_detail": seg_stat,
        "coverage_pct": round(len(uniq) * 100.0 / info["total_danmaku"], 2) if info["total_danmaku"] else None,
    }


def analyze(bvid, buckets=40):
    """对一个视频算「分析效果」指标——数据量够不够，看这几个数就知道。"""
    video = db.get_video(bvid) or {}
    duration = video.get("duration") or 0
    rows = db.texts_with_time(bvid) if hasattr(db, "texts_with_time") else []

    if not rows:
        rows = db.all_points(bvid, limit=200000) or []

    emo = textmine.emotion_series(rows, duration, buckets=buckets)
    nonempty = [b for b in emo if b.get("volume")]
    hl = db.highlights(bvid, window=3.0, top=8, min_count=4)
    heat = db.heatmap(bvid, x_buckets=40)
    texts = [r["content"] for r in rows]
    words = textmine.word_freq(texts, top=200)

    cells = heat.get("cells", []) if isinstance(heat, dict) else []
    return {
        "bvid": bvid,
        "rows": len(rows),
        "emotion_buckets": len(emo),
        "emotion_nonempty": len(nonempty),
        "emotion_fill_pct": round(len(nonempty) * 100.0 / len(emo), 1) if emo else 0,
        "highlights": len(hl.get("items", [])) if isinstance(hl, dict) else 0,
        "heat_cells": len(cells),
        "heat_fill_pct": round(len(cells) * 100.0 / (24 * 40), 1),
        "words": len(words),
        "words_ge3": sum(1 for w in words if w["weight"] >= 3) if words and isinstance(words[0], dict) else 0,
        "duration": duration,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", action="store_true", help="只统计，不抓取")
    args = ap.parse_args()

    db.init_db()
    results = []

    if args.stats:
        bvids = [r["bvid"] for r in (db.watch_list() or [])] or TARGETS
    else:
        bvids = TARGETS
        for bvid in bvids:
            try:
                results.append(crawl_one(bvid))
            except Exception as exc:          # 单视频失败不影响其他
                print("   ! %s 抓取异常: %s" % (bvid, str(exc)[:120]))
            time.sleep(DELAY)

    print("\n" + "=" * 78)
    print("数据规模 vs 分析效果")
    print("=" * 78)
    head = "%-14s %8s %7s %6s %6s %6s %6s %6s %6s" % (
        "bvid", "时长", "条数", "覆盖率", "情绪%", "名场面", "热力%", "词数", "耗时")
    print(head)
    print("-" * 78)

    out = []
    for bvid in bvids:
        try:
            a = analyze(bvid)
        except Exception as exc:
            print("%-14s 统计失败: %s" % (bvid, str(exc)[:50]))
            continue
        base = next((r for r in results if r["bvid"] == bvid), {})
        row = dict(a, **{k: base.get(k) for k in ("seconds", "inserted", "coverage_pct", "segments_failed")})
        out.append(row)
        print("%-14s %7ds %7d %5.1f%% %5.1f%% %7d %5.1f%% %6d %5.0fs" % (
            bvid, a["duration"], a["rows"], base.get("coverage_pct") or 0,
            a["emotion_fill_pct"], a["highlights"], a["heat_fill_pct"], a["words"],
            base.get("seconds") or 0))

    if out:
        with open(REPORT, "w", encoding="utf-8") as f:
            json.dump({"crawl": results, "analysis": out}, f, ensure_ascii=False, indent=2)
        print("\n报告已写入 %s" % REPORT)


if __name__ == "__main__":
    sys.exit(main())
