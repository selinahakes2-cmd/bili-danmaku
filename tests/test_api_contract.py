"""接口契约测试。

前端有 18 个地方依赖 /api/*，但之前一个契约测试都没有：
改个字段名、少个 key，页面某块就在浏览器里静默不显示，而 29 个用例全绿。

这里锁三件事：
  1. 路由表里每个无参 GET /api/* 都能在演示快照里找到对应文件
     （新增接口忘了做快照 → 立刻红，而不是等演示时页面空白）；
  2. 每个接口真的能返回 200 + 合法 JSON（或文本）；
  3. 几个关键字段名不能改（前端按名字取值，改名等于破坏契约）。

测试用演示快照当夹具：不连数据库、不发外部请求、结果稳定。
"""

import json
import os
import unittest
from unittest import mock

import app as app_module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_DIR = os.path.join(ROOT, "demo", "api")

#: 故意不做演示快照的接口：/api/cover 是图片代理（返回二进制、且必须带 ?url=），
#: 快照里只存 JSON 与文本两种形态。新增豁免必须写清理由，别默默加。
SNAPSHOT_EXEMPT = {"/api/cover"}


def _index():
    with open(os.path.join(DEMO_DIR, "index.json"), encoding="utf-8") as fh:
        return json.load(fh)


class DemoFixtureMixin(object):
    """把 DEMO_MODE 打开，让 /api/* 全部回放快照。"""

    @classmethod
    def setUpClass(cls):
        app_module._load_demo_index()
        cls._patcher = mock.patch.object(app_module, "DEMO_MODE", True)
        cls._patcher.start()

    @classmethod
    def tearDownClass(cls):
        cls._patcher.stop()


class TestEveryRouteHasSnapshot(DemoFixtureMixin, unittest.TestCase):
    """新增接口必须同步做快照——这是最容易忘、也最容易在演示时翻车的地方。"""

    def test_no_route_missing_from_snapshot(self):
        idx = _index()
        known = set(idx.get("json") or {}) | set(idx.get("text") or {})

        missing = []
        for rule in app_module.app.url_map.iter_rules():
            if not rule.rule.startswith("/api/"):
                continue
            if rule.arguments:            # 带路径参数的路由（/api/watch/<bvid>）不查
                continue
            if "GET" not in (rule.methods or set()):
                continue
            if rule.rule in SNAPSHOT_EXEMPT:
                continue
            if rule.rule not in known:
                missing.append(rule.rule)

        self.assertEqual(missing, [], "这些接口没有演示快照：%s" % missing)

    def test_snapshot_files_exist(self):
        idx = _index()
        for group in ("json", "text"):
            for api_path, filename in (idx.get(group) or {}).items():
                full = os.path.join(DEMO_DIR, filename)
                self.assertTrue(os.path.exists(full), "%s → %s 缺文件" % (api_path, filename))


class TestEveryRouteResponds(DemoFixtureMixin, unittest.TestCase):
    """每个接口都要真的能跑通一次，不能只是"文件在"。"""

    @classmethod
    def setUpClass(cls):
        super(TestEveryRouteResponds, cls).setUpClass()
        cls.client = app_module.app.test_client()

    def _json_routes(self):
        idx = _index()
        return sorted((idx.get("json") or {}).keys())

    def test_all_json_routes_return_200(self):
        for path in self._json_routes():
            with self.subTest(path=path):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 200, "%s 返回 %s" % (path, resp.status_code))
                body = resp.get_json(silent=True)
                self.assertIsNotNone(body, "%s 不是合法 JSON" % path)

    def test_text_routes_return_200(self):
        idx = _index()
        for path in sorted((idx.get("text") or {}).keys()):
            with self.subTest(path=path):
                resp = self.client.get(path)
                self.assertEqual(resp.status_code, 200)
                self.assertTrue(resp.get_data(), "%s 返回空内容" % path)


class TestKeyFieldsAreStable(DemoFixtureMixin, unittest.TestCase):
    """前端按字段名取值，改名 = 破坏契约。挑最有代表性的几处锁住。"""

    @classmethod
    def setUpClass(cls):
        super(TestKeyFieldsAreStable, cls).setUpClass()
        cls.client = app_module.app.test_client()

    def _get(self, path):
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200)
        return resp.get_json()

    def test_stats_fields(self):
        body = self._get("/api/stats")
        for key in ("total", "coverage", "today", "last_min", "last_hour", "last_sync"):
            self.assertIn(key, body, "/api/stats 少了 %s" % key)

    def test_danmaku_is_list_of_items(self):
        body = self._get("/api/danmaku")
        items = body.get("items") if isinstance(body, dict) else body
        self.assertIsInstance(items, list)
        self.assertTrue(items, "演示快照里一条弹幕都没有")
        first = items[0]
        for key in ("dmid", "progress", "content", "ctime"):
            self.assertIn(key, first, "弹幕对象少了 %s" % key)

    def test_density_shape(self):
        body = self._get("/api/density")
        for key in ("buckets", "counts", "duration"):
            self.assertIn(key, body, "/api/density 少了 %s" % key)
        self.assertEqual(len(body["counts"]), body["buckets"])

    def test_highlights_shape(self):
        body = self._get("/api/highlights")
        for key in ("window", "duration", "total", "items"):
            self.assertIn(key, body, "/api/highlights 少了 %s" % key)
        if body["items"]:
            item = body["items"][0]
            # 名场面用的是起止毫秒（不是单个 progress），前端拿 start_ms 跳到播放位置
            for key in ("start_ms", "end_ms", "n", "score", "samples"):
                self.assertIn(key, item, "名场面对象少了 %s" % key)

    def test_status_fields(self):
        body = self._get("/api/status")
        for key in ("running", "state", "polls"):
            self.assertIn(key, body, "/api/status 少了 %s" % key)

    def test_health_declares_demo(self):
        body = self._get("/api/health")
        self.assertTrue(body.get("demo"))
        self.assertEqual(body.get("database"), "demo-snapshot")

    def test_metrics_fields(self):
        body = self._get("/api/metrics")
        self.assertIn("process", body)
        self.assertIn("window", body)


class TestWriteRoutesValidateInput(unittest.TestCase):
    """写接口的边界（不需要演示快照，靠输入校验就能测）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = app_module.app.test_client()

    def test_watch_rejects_non_bv(self):
        resp = self.client.post("/api/watch", json={"bvid": "abc123"})
        self.assertEqual(resp.status_code, 400)

    def test_watch_rejects_empty(self):
        resp = self.client.post("/api/watch", json={})
        self.assertEqual(resp.status_code, 400)

    def test_watch_delete_needs_valid_bv(self):
        resp = self.client.delete("/api/watch/notbv")
        self.assertEqual(resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
