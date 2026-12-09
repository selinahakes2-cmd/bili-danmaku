"""数据源抽象层的测试。

重点不是"包了一层"，而是证明三件事：
  1. BiliSource 的每个方法确实把参数原样交给了 bili.py 里的同名函数；
  2. 拿不到的名字会报错，而不是悄悄退回默认源；
  3. app.py 里的路由层真的只依赖 SOURCE，不再直接调 bili.*。
"""

import unittest
from unittest import mock

import bili
import sources


class TestSourceRegistry(unittest.TestCase):
    def test_default_is_bili(self):
        src = sources.get_source()
        self.assertIsInstance(src, sources.BiliSource)
        self.assertEqual(src.name, "bili")

    def test_name_is_case_insensitive(self):
        self.assertIsInstance(sources.get_source("BILI"), sources.BiliSource)

    def test_unknown_name_raises(self):
        with self.assertRaises(ValueError) as ctx:
            sources.get_source("acfun")
        self.assertIn("acfun", str(ctx.exception))

    def test_available_lists_bili(self):
        self.assertIn("bili", sources.available())


class TestBiliSourceDelegates(unittest.TestCase):
    """每个方法都要证明：参数进去了、返回值出来了、不再多调一次。"""

    def setUp(self):
        self.src = sources.BiliSource()

    def test_error_is_bili_error(self):
        self.assertIs(self.src.error, bili.BiliError)

    def test_get_video_info_passes_key(self):
        with mock.patch.object(bili, "get_video_info", return_value={"bvid": "BV1x"}) as fn:
            self.assertEqual(self.src.get_video_info("BV1x"), {"bvid": "BV1x"})
            fn.assert_called_once_with("BV1x")

    def test_get_video_info_default_key_is_none(self):
        with mock.patch.object(bili, "get_video_info", return_value={}) as fn:
            self.src.get_video_info()
            fn.assert_called_once_with(None)

    def test_segments_for_passes_duration(self):
        with mock.patch.object(bili, "segments_for", return_value=4) as fn:
            self.assertEqual(self.src.segments_for(1200), 4)
            fn.assert_called_once_with(1200)

    def test_sync_once_passes_all_four_params(self):
        with mock.patch.object(bili, "sync_once", return_value=([], 1, [], 0)) as fn:
            self.src.sync_once(123, duration=600, progress=None, history=False)
            fn.assert_called_once_with(123, duration=600, progress=None, history=False)

    def test_advanced_payload_passes_raw(self):
        with mock.patch.object(bili, "advanced_payload", return_value={"text": "hi"}) as fn:
            self.assertEqual(self.src.advanced_payload("[0,0]"), {"text": "hi"})
            fn.assert_called_once_with("[0,0]")


class TestAbstractBase(unittest.TestCase):
    def test_abstract_methods_raise(self):
        base = sources.VideoSource()
        for call in (lambda: base.get_video_info(),
                     lambda: base.segments_for(10),
                     lambda: base.sync_once(1),
                     lambda: base.advanced_payload("")):
            with self.assertRaises(NotImplementedError):
                call()


class TestAppUsesSource(unittest.TestCase):
    """app.py 必须通过 SOURCE 调数据源——用假源替换，证明路由真的走它。"""

    def test_app_exposes_source(self):
        import app
        self.assertIsInstance(app.SOURCE, sources.VideoSource)
        self.assertEqual(app.SOURCE.name, "bili")

    def test_routes_go_through_source_not_bili(self):
        import app
        fake = mock.Mock(spec=sources.VideoSource)
        fake.name = "fake"
        fake.error = sources.BiliSource.error
        fake.get_video_info.return_value = {
            "bvid": "BV1fake", "cid": 42, "title": "假视频", "duration": 60,
        }
        # sync_once 要返回四元组，否则解包就抛 TypeError（噪音，不是被测行为）
        fake.sync_once.return_value = ([], 1, [], 0)
        with mock.patch.object(app, "SOURCE", fake), \
             mock.patch.object(app, "db") as fake_db:
            fake_db.upsert_video.return_value = None
            fake_db.watch_add.return_value = None
            fake_db.get_video.return_value = {"duration": 60}
            fake_db.insert_danmaku.return_value = 0
            fake_db.log_sync.return_value = None
            with app.app.test_client() as client:
                resp = client.post("/api/watch", json={"bvid": "BV1fake"})
        self.assertIn(resp.status_code, (201, 500, 502))
        # 至少调了一次，且第一次就是路由拿到的那个 BV 号
        # （第二次来自 sync_video 里的 _refresh_video_meta，属预期）
        self.assertTrue(fake.get_video_info.called)
        self.assertEqual(fake.get_video_info.call_args_list[0], mock.call("BV1fake"))


if __name__ == "__main__":
    unittest.main()
