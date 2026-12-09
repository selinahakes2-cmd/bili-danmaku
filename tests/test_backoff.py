"""轮询退避的单元测试。

这一块是纯逻辑（没有网络、没有数据库），所以可以直接把时间当参数喂进去。
测试的目的不是"覆盖率"，是锁住三个容易写错的点：
  1. 退避是有上限的，不能无限拉长；
  2. 拉到新弹幕必须立刻回到最快档，否则"新弹幕两分钟才出现"会变成"两小时"；
  3. 抖动不能越界 —— 算成 0.5 倍或 3 倍都等于把间隔改坏了。
"""

import time
import unittest
from unittest import mock

import app as app_module


class TestBackoffDelay(unittest.TestCase):
    def test_steps_are_monotonic(self):
        delays = [app_module.backoff_delay(n) for n in range(4)]
        self.assertEqual(delays, sorted(delays), "退避间隔必须单调不减")
        self.assertEqual(delays[0], 5.0, "第一档应该就是基础间隔")

    def test_capped_at_last_step(self):
        self.assertEqual(app_module.backoff_delay(3), 120.0)
        self.assertEqual(app_module.backoff_delay(99), 120.0, "超过档位不能继续涨")

    def test_never_below_base_interval(self):
        # 有人在配置里把 POLL_INTERVAL 调到 60，退避就不能给出 5 秒
        self.assertEqual(app_module.backoff_delay(0, base=60), 60.0)
        self.assertEqual(app_module.backoff_delay(1, base=60), 60.0)
        self.assertEqual(app_module.backoff_delay(3, base=60), 120.0)

    def test_negative_streak_treated_as_zero(self):
        self.assertEqual(app_module.backoff_delay(-5), 5.0)


class TestJitter(unittest.TestCase):
    def test_within_bounds(self):
        for bvid in ("BV1Aiy9zWEDc", "BV121yjzQEWf", "BV1rryhzDEy8", "x"):
            factor = app_module.jitter_factor(bvid)
            self.assertGreaterEqual(factor, 0.85)
            self.assertLessEqual(factor, 1.15)

    def test_deterministic(self):
        self.assertEqual(
            app_module.jitter_factor("BV1Aiy9zWEDc"),
            app_module.jitter_factor("BV1Aiy9zWEDc"),
        )

    def test_spreads_different_videos(self):
        # 不同 bvid 应该拿到不同的偏移，否则"错开请求"的目的达不到
        factors = {app_module.jitter_factor(b) for b in
                   ("BV1Aiy9zWEDc", "BV121yjzQEWf", "BV1rryhzDEy8")}
        self.assertGreater(len(factors), 1)


class TestScheduleAfter(unittest.TestCase):
    def setUp(self):
        self._saved = (dict(app_module._zero_streak), dict(app_module._next_due))
        app_module._zero_streak.clear()
        app_module._next_due.clear()

    def tearDown(self):
        app_module._zero_streak.clear()
        app_module._zero_streak.update(self._saved[0])
        app_module._next_due.clear()
        app_module._next_due.update(self._saved[1])

    def test_streak_grows_without_new_rows(self):
        first = app_module._schedule_after("BV1Aiy9zWEDc", 0)
        second = app_module._schedule_after("BV1Aiy9zWEDc", 0)
        third = app_module._schedule_after("BV1Aiy9zWEDc", 0)
        self.assertEqual(app_module._zero_streak["BV1Aiy9zWEDc"], 3)
        self.assertLess(first, second)
        self.assertLess(second, third)

    def test_reset_on_new_rows(self):
        app_module._schedule_after("BV1Aiy9zWEDc", 0)
        app_module._schedule_after("BV1Aiy9zWEDc", 0)
        delay = app_module._schedule_after("BV1Aiy9zWEDc", 7)
        self.assertEqual(app_module._zero_streak["BV1Aiy9zWEDc"], 0, "有新增就该清零")
        self.assertLess(delay, 6.0, "有新增应该立刻回到最快档")

    def test_due_time_in_future(self):
        before = time.monotonic()
        delay = app_module._schedule_after("BV1Aiy9zWEDc", 0)
        self.assertGreaterEqual(app_module._next_due["BV1Aiy9zWEDc"], before + delay - 0.01)


class TestSyncOnceRespectsBackoff(unittest.TestCase):
    def setUp(self):
        self._saved = dict(app_module._next_due)
        app_module._next_due.clear()
        self.called = []

    def tearDown(self):
        app_module._next_due.clear()
        app_module._next_due.update(self._saved)

    def _fake_sync(self, bvid, cid, duration=None, manual=False):
        self.called.append(bvid)
        return {"bvid": bvid, "fetched": 10, "inserted": 0, "pages": 1,
                "history": 0, "error": None}

    def test_only_due_videos_are_polled(self):
        targets = [("BV1due", 1, 10.0), ("BV2wait", 2, 10.0)]
        app_module._next_due["BV2wait"] = time.monotonic() + 60
        with mock.patch.object(app_module, "_targets", return_value=targets), \
                mock.patch.object(app_module, "sync_video", side_effect=self._fake_sync):
            result = app_module.sync_once()
        self.assertEqual(self.called, ["BV1due"], "没到期的视频不该发请求")
        self.assertEqual(result["skipped"], 1)

    def test_all_not_due_makes_no_request(self):
        targets = [("BV1wait", 1, 10.0)]
        app_module._next_due["BV1wait"] = time.monotonic() + 60
        with mock.patch.object(app_module, "_targets", return_value=targets), \
                mock.patch.object(app_module, "sync_video", side_effect=self._fake_sync):
            result = app_module.sync_once()
        self.assertEqual(self.called, [])
        self.assertEqual(result["videos"], 0)
        self.assertEqual(result["skipped"], 1)

    def test_manual_ignores_backoff(self):
        targets = [("BV1wait", 1, 10.0), ("BV2wait", 2, 10.0)]
        for bvid, _, _ in targets:
            app_module._next_due[bvid] = time.monotonic() + 3600
        with mock.patch.object(app_module, "_targets", return_value=targets), \
                mock.patch.object(app_module, "sync_video", side_effect=self._fake_sync):
            app_module.sync_once(manual=True)
        self.assertEqual(sorted(self.called), ["BV1wait", "BV2wait"], "手动同步要立刻全拉")


class TestCoverCacheEviction(unittest.TestCase):
    def setUp(self):
        app_module._cover_cache.clear()

    def tearDown(self):
        app_module._cover_cache.clear()

    def test_oldest_evicted_not_whole_cache(self):
        app_module._COVER_CACHE_MAX = 5
        for i in range(5):
            app_module._cover_cache_put(f"u{i}", (b"x", "image/png"))
        app_module._cover_cache_put("u5", (b"x", "image/png"))
        self.assertEqual(len(app_module._cover_cache), 5)
        self.assertNotIn("u0", app_module._cover_cache, "最老的一条该被淘汰")
        self.assertIn("u5", app_module._cover_cache)
        # 关键：不是全清 —— 原来的实现会让 len 掉到 1
        self.assertIn("u4", app_module._cover_cache)


if __name__ == "__main__":
    unittest.main()
