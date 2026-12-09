"""数据源抽象层。

**这不是"支持多平台"的准备工作，而是把平台相关的决策收进一处。**

app.py 现在只依赖下面这四个方法：
    get_video_info(key)  → 视频元数据（cid / 标题 / 时长 / 总弹幕数）
    segments_for(d)      → 这个时长要请求几片
    sync_once(...)       → 拉一轮，返回 (rows, pages_ok, errors, history_ok)
    advanced_payload(r)  → 把高级弹幕原始文本解析成前端要的形状

以后要接别的平台（A 站、YouTube live chat），实现同样四个方法即可，
不需要动 Flask 路由、不需要动前端、也不需要动数据库。

**为什么不直接在 bili.py 里加个 class**：bili.py 现在混着 protobuf 解析、
HTTP 细节和签名逻辑，把它整个包一层比改它安全——29 个测试都压在那套函数上。
"""

import bili


class VideoSource(object):
    """所有数据源的最小契约。照着 bili.py 的实际用法裁出来的，不多一个方法。"""

    #: 用于日志和 /api/health 的标识
    name = "abstract"

    #: 这个数据源的"抓取失败"异常类型，app.py 用它决定要不要记 last_error
    error = None

    def get_video_info(self, key=None):
        """key 可以是 bvid 也可以是地址；None 表示"配置里那支"。"""
        raise NotImplementedError

    def segments_for(self, duration):
        raise NotImplementedError

    def sync_once(self, cid, duration=None, progress=None, history=None):
        raise NotImplementedError

    def advanced_payload(self, raw):
        raise NotImplementedError


class BiliSource(VideoSource):
    """B 站实现：全部委托给 bili.py 里的既有函数，一行逻辑都不重复。"""

    name = "bili"
    error = bili.BiliError

    def get_video_info(self, key=None):
        return bili.get_video_info(key)

    def segments_for(self, duration):
        return bili.segments_for(duration)

    def sync_once(self, cid, duration=None, progress=None, history=None):
        return bili.sync_once(cid, duration=duration, progress=progress, history=history)

    def advanced_payload(self, raw):
        return bili.advanced_payload(raw)


_SOURCES = {
    "bili": BiliSource,
}


def get_source(name=None):
    """按名字拿一个数据源实例；不传就用默认的 bili。"""
    key = (name or "bili").strip().lower()
    try:
        return _SOURCES[key]()
    except KeyError:
        raise ValueError("未知数据源：%s（可选：%s）" % (key, ", ".join(sorted(_SOURCES))))


def available():
    """给 /api/health 和文档用。"""
    return sorted(_SOURCES)
