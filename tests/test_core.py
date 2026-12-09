# -*- coding: utf-8 -*-
"""
核心逻辑单元测试（不联网、不连库，纯离线跑）

为什么要有这份测试：B 站接口改版、protobuf 字段变动、聚类的阈值调过头，
这三种情况在页面上都只表现为"数据看着怪"，很难立刻发现。
把纯函数钉死之后，改代码时 `python -m unittest discover -s tests` 就能报警。

跑法：
    .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import bili          # noqa: E402
import config        # noqa: E402
import textmine      # noqa: E402


# ----------------------------------------------------------------------
# protobuf 编码小工具：用来"人工造"一段 seg.so 响应，测解析而不依赖网络
# ----------------------------------------------------------------------
def _varint(value):
    out = b""
    while True:
        piece = value & 0x7F
        value >>= 7
        if value:
            out += bytes([piece | 0x80])
        else:
            out += bytes([piece])
            return out


def _tag(field, wire):
    return _varint((field << 3) | wire)


def _varint_field(field, value):
    return _tag(field, 0) + _varint(int(value))


def _bytes_field(field, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return _tag(field, 2) + _varint(len(data)) + data


def _elem(dmid=123456, progress=1500, mode=1, color=16777215, text="你好", ctime=1600000000):
    body = (
        _varint_field(1, dmid)
        + _varint_field(2, progress)
        + _varint_field(3, mode)
        + _varint_field(4, 25)
        + _varint_field(5, color)
        + _bytes_field(7, text)
        + _varint_field(8, ctime)
    )
    return body


def _reply(*elems):
    return b"".join(_bytes_field(1, e) for e in elems)


ADV_14 = [0.785, 0.25, "1-1", 0.9, "法老王倾情演唱", 0, 0, 973, 680, 4500, 300, 1, "SimHei", 5]
ADV_15 = ADV_14 + ["M585,212L585,212"]


class TestSegments(unittest.TestCase):
    """分片数量：29 秒的视频必须只请求 1 次，别为了"全量"去拉不存在的分片"""

    def test_short_video_single_segment(self):
        self.assertEqual(bili.segments_for(29), 1)

    def test_exact_boundary(self):
        self.assertEqual(bili.segments_for(bili.SEGMENT_SECONDS), 1)

    def test_one_second_over(self):
        self.assertEqual(bili.segments_for(bili.SEGMENT_SECONDS + 1), 2)

    def test_unknown_duration(self):
        self.assertEqual(bili.segments_for(0), 1)
        self.assertEqual(bili.segments_for(None), 1)

    def test_absurd_duration_is_capped(self):
        self.assertLessEqual(bili.segments_for(10 ** 9), config.MAX_SEGMENTS)


class TestProtobufParsing(unittest.TestCase):
    """seg.so 的二进制解析：字段号错一位，整页数据就会变成空"""

    def test_plain_danmaku(self):
        rows = bili._parse_rows(_reply(_elem()))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["dmid"], 123456)
        self.assertEqual(row["progress"], 1500)
        self.assertEqual(row["content"], "你好")
        self.assertEqual(row["kind"], "text")
        self.assertIsNone(row["raw"])
        self.assertEqual(row["ctime"], 1600000000)

    def test_multiple_elems_and_empty_text_filtered(self):
        rows = bili._parse_rows(_reply(_elem(dmid=1), _elem(dmid=2, text="  "), _elem(dmid=3, text="世界")))
        self.assertEqual([r["dmid"] for r in rows], [1, 3])

    def test_advanced_inline_json(self):
        rows = bili._parse_rows(_reply(_elem(dmid=9, mode=7, text=json.dumps(ADV_14, ensure_ascii=False))))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["kind"], "advanced")
        self.assertEqual(row["content"], "法老王倾情演唱")
        self.assertIn("法老王", row["raw"])          # 原文必须留档，不能被截成半截 JSON

    def test_broken_advanced_kept_as_broken(self):
        rows = bili._parse_rows(_reply(_elem(dmid=10, mode=7, text="[300,0.5,\"1-1\",0.9,\"残")))
        self.assertEqual(rows[0]["kind"], "advanced_broken")


class TestAdvancedPayload(unittest.TestCase):
    """复现器画图要用的字段：坐标必须归一化到 0~1，两套单位都要认"""

    def test_fraction_coords_kept(self):
        p = bili.advanced_payload(json.dumps(ADV_14, ensure_ascii=False))
        self.assertAlmostEqual(p["x0"], 0.785, places=3)
        self.assertAlmostEqual(p["y0"], 0.25, places=3)

    def test_permille_coords_divided(self):
        p = bili.advanced_payload(json.dumps(ADV_14, ensure_ascii=False))
        self.assertAlmostEqual(p["x1"], 0.973, places=3)
        self.assertAlmostEqual(p["y1"], 0.68, places=3)

    def test_duration_and_delay(self):
        p = bili.advanced_payload(json.dumps(ADV_14, ensure_ascii=False))
        self.assertEqual(p["dur"], 4500)
        self.assertEqual(p["delay"], 300)

    def test_path_only_for_15_items(self):
        self.assertIsNone(bili.advanced_payload(json.dumps(ADV_14, ensure_ascii=False))["path"])
        self.assertEqual(
            bili.advanced_payload(json.dumps(ADV_15, ensure_ascii=False))["path"],
            "M585,212L585,212",
        )

    def test_garbage_returns_none(self):
        self.assertIsNone(bili.advanced_payload("not json"))
        self.assertIsNone(bili.advanced_payload("[1,2]"))


class TestTextMining(unittest.TestCase):
    """聚类 / 情绪：阈值调错会直接把正常弹幕打成刷屏"""

    def test_normalize_strips_spaces_and_width(self):
        # normalize 的职责是"去掉空格与标点、全角转半角"，标点不该保留
        self.assertEqual(textmine.normalize("３００ 条 ！！"), "300条")

    def test_similarity_high_for_variants(self):
        self.assertGreater(textmine.similarity("300", "+300"), 0.7)

    def test_similarity_low_for_unrelated(self):
        self.assertLess(textmine.similarity("300", "法老王倾情演唱"), 0.4)

    def test_cluster_groups_variants(self):
        items = [
            {"content": "300", "n": 4},
            {"content": "+300", "n": 2},
            {"content": "法老王倾情演唱", "n": 3},
        ]
        clusters = textmine.cluster_phrases(items, threshold=0.72, min_total=4)
        self.assertTrue(clusters)
        self.assertEqual(clusters[0]["total"], 6)
        self.assertEqual(clusters[0]["rep"], "300")

    def test_cluster_ignores_small_groups(self):
        items = [{"content": "aaa", "n": 1}, {"content": "bbb", "n": 1}]
        self.assertEqual(textmine.cluster_phrases(items, threshold=0.72, min_total=4), [])

    def test_sentiment_positive_and_negated(self):
        self.assertGreater(textmine.sentiment("太强了 绝了"), 0)
        self.assertGreater(textmine.sentiment("不差"), 0)     # 否定词翻转
        self.assertLess(textmine.sentiment("真的很差 垃圾"), 0)
        self.assertLess(textmine.sentiment("不好"), 0)

    def test_word_freq_filters_stopwords_and_short(self):
        words = textmine.word_freq(["海猫 的 金字塔", "海猫 金字塔", "金字塔"])
        got = {w["word"]: w["n"] for w in words}
        self.assertEqual(got.get("金字塔"), 3)
        self.assertNotIn("的", got)

    def test_words_with_time(self):
        rows = [
            {"progress": 1000, "content": "海猫 金字塔", "kind": "text"},
            {"progress": 3000, "content": "海猫", "kind": "text"},
        ]
        words = textmine.words_with_time(rows, top=5)
        top = words[0]
        self.assertEqual(top["word"], "海猫")
        self.assertGreater(top["t"], 0)


class TestEmotion(unittest.TestCase):
    """情绪曲线的分桶：duration 是秒，不是毫秒（这个单位曾经搞错过一次）"""

    def test_buckets_cover_whole_video(self):
        rows = [
            {"progress": 0, "content": "好听"},
            {"progress": 29000, "content": "好听"},
        ]
        data = textmine.emotion_series(rows, duration=29, buckets=10)
        self.assertEqual(data["buckets"], 10)
        self.assertEqual(len(data["items"]), 10)
        self.assertGreater(data["items"][0]["volume"], 0)
        self.assertGreater(data["items"][-1]["volume"], 0)     # 29 秒的点必须落在最后一桶
        self.assertEqual(data["total"], 2)


if __name__ == "__main__":
    unittest.main()
