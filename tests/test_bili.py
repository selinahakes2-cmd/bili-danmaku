# -*- coding: utf-8 -*-
r"""
单元测试：只测「不联网也能测」的部分 —— protobuf 解码 + 弹幕字段映射。

为什么测这个：解析代码一旦退化，页面就只剩空白，而它又不报错，
所以必须有一个不依赖 B 站可用性的测试兜底。

运行：.\.venv\Scripts\python.exe -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bili  # noqa: E402


# ----------------------------------------------------------------------
# 手写一个 protobuf 编码器（只实现测试需要的 varint / length-delimited），
# 这样测试不依赖网络，也不依赖 .proto 文件。
# ----------------------------------------------------------------------
def varint(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def key(field, wire):
    return varint((field << 3) | wire)


def pb_int(field, value):
    return key(field, 0) + varint(value)


def pb_bytes(field, value):
    return key(field, 2) + varint(len(value)) + value


def make_elem(dmid, progress, mode, fontsize, color, ctime, content):
    return b"".join([
        pb_int(1, dmid),
        pb_int(2, progress),
        pb_int(3, mode),
        pb_int(4, fontsize),
        pb_int(5, color),
        pb_bytes(7, content.encode("utf-8")),
        pb_int(8, ctime),
    ])


def make_reply(elems):
    return b"".join(pb_bytes(1, e) for e in elems)


class TestProtobuf(unittest.TestCase):
    def test_varint_roundtrip(self):
        for n in (0, 1, 127, 128, 300, 16777215, 2238982464906035712):
            raw = varint(n)
            value, pos = bili._read_varint(raw, 0)
            self.assertEqual(value, n)
            self.assertEqual(pos, len(raw))

    def test_parse_single_elem(self):
        elem = make_elem(
            dmid=36791504295952389, progress=9966, mode=1,
            fontsize=25, color=16777215, ctime=1597316400,
            content="已经无法自拔（指抽卡）",
        )
        fields = {f: v for f, _, v in bili._parse_message(elem)}
        self.assertEqual(fields[1], 36791504295952389)
        self.assertEqual(fields[2], 9966)
        self.assertEqual(fields[3], 1)
        self.assertEqual(fields[7].decode("utf-8"), "已经无法自拔（指抽卡）")
        self.assertEqual(fields[8], 1597316400)

    def test_parse_reply_counts_elems(self):
        reply = make_reply([
            make_elem(1, 100, 1, 25, 16777215, 1600000000, "第一条"),
            make_elem(2, 200, 1, 25, 255, 1600000001, "第二条"),
        ])
        elems = [v for f, w, v in bili._parse_message(reply) if f == 1 and w == 2]
        self.assertEqual(len(elems), 2)


class TestFieldMapping(unittest.TestCase):
    """把 fetch_segment 里的字段映射逻辑单独测一遍（不联网）"""

    def _rows_from(self, reply):
        rows = []
        for field, wire, value in bili._parse_message(reply):
            if field != 1 or wire != 2:
                continue
            item = {f: v for f, _, v in bili._parse_message(value)}
            text = item.get(bili.F_CONTENT, b"")
            if isinstance(text, bytes):
                text = text.decode("utf-8", "replace")
            text = text.strip()
            if not text:
                continue
            rows.append({
                "dmid": item.get(bili.F_ID),
                "progress": item.get(bili.F_PROGRESS, 0),
                "mode": item.get(bili.F_MODE, 1),
                "fontsize": item.get(bili.F_FONTSIZE, 25),
                "color": item.get(bili.F_COLOR, 16777215),
                "ctime": item.get(bili.F_CTIME, 0),
                "content": text[:200],
            })
        return rows

    def test_mapping(self):
        reply = make_reply([make_elem(42, 3000, 5, 18, 15138834, 1700000000, "  海猫  ")])
        rows = self._rows_from(reply)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["dmid"], 42)
        self.assertEqual(r["progress"], 3000)
        self.assertEqual(r["mode"], 5)
        self.assertEqual(r["color"], 15138834)
        self.assertEqual(r["content"], "海猫")          # 两端空白被裁掉
        self.assertEqual(r["ctime"], 1700000000)

    def test_empty_content_skipped(self):
        reply = make_reply([make_elem(43, 100, 1, 25, 16777215, 1700000001, "   ")])
        self.assertEqual(self._rows_from(reply), [])

    def test_long_content_truncated(self):
        reply = make_reply([make_elem(44, 0, 1, 25, 16777215, 1700000002, "字" * 300)])
        self.assertEqual(len(self._rows_from(reply)[0]["content"]), 200)


if __name__ == "__main__":
    unittest.main()
