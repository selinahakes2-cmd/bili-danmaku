# -*- coding: utf-8 -*-
"""
把一次真实运行的数据抓成"演示快照"，让项目在没有 MySQL、没有 cookie 的机器上也能跑起来。

用法（需要本机 MySQL 起着，服务能在测试客户端里访问到数据库）：
    .venv\\Scripts\\python.exe tools\\make_demo_snapshot.py

产出：
    demo/api/index.json      {"json": {路径: 文件名}, "text": {路径: 文件名}}
    demo/api/*.json          各接口冻结的响应体
    demo/api/*.csv / *.ass   导出的文本快照
    demo/api/video.json      视频信息（演示模式的 bootstrap 用它代替联网）

为什么用 test_client 而不是 requests：
    不占用 5000 端口，也不依赖"服务已经开着"，本脚本自己起进程内的 app。
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

os.environ["DEMO_MODE"] = ""          # 抓快照时必须走真实数据库

import app as appmod  # noqa: E402  （必须在设置环境变量之后导入）

# 需要抓的接口：路径 -> 输出文件名（不含扩展名）
JSON_ENDPOINTS = {
    "/api/health": "health",
    "/api/video": "video_info",
    "/api/danmaku": "danmaku",
    "/api/timeline": "timeline",
    "/api/advanced": "advanced",
    "/api/points": "points",
    "/api/highlights": "highlights",
    "/api/stats": "stats",
    "/api/density": "density",
    "/api/status": "status",
    "/api/metrics": "metrics",
    "/api/syncs": "syncs",
    "/api/watch": "watch",
    "/api/words": "words",
    "/api/clusters": "clusters",
    "/api/heatmap": "heatmap",
    "/api/emotion": "emotion",
    "/api/spam": "spam",
}

TEXT_ENDPOINTS = {
    "/api/export.csv": ("export", "csv"),
    "/api/export.ass": ("export", "ass"),
}


def main():
    out_dir = os.path.join(ROOT, "demo", "api")
    os.makedirs(out_dir, exist_ok=True)

    appmod.bootstrap()
    client = appmod.app.test_client()

    index = {"json": {}, "text": {}}
    for path, name in JSON_ENDPOINTS.items():
        resp = client.get(path)
        body = resp.get_data(as_text=True)
        # 校验是合法 JSON，坏掉的接口不要写进快照（宁可缺一块也别让演示白屏）
        try:
            parsed = json.loads(body)
        except ValueError:
            print("  SKIP %-22s 不是 JSON（status=%s）" % (path, resp.status_code))
            continue
        if resp.status_code >= 400:
            print("  SKIP %-22s status=%s" % (path, resp.status_code))
            continue
        fname = name + ".json"
        with io.open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
            json.dump(parsed, fh, ensure_ascii=False)
        index["json"][path] = fname
        size = os.path.getsize(os.path.join(out_dir, fname))
        print("  OK   %-22s -> %-20s %8d B" % (path, fname, size))

    for path, (name, ext) in TEXT_ENDPOINTS.items():
        resp = client.get(path)
        if resp.status_code >= 400:
            print("  SKIP %-22s status=%s" % (path, resp.status_code))
            continue
        fname = "%s.%s" % (name, ext)
        with io.open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
            fh.write(resp.get_data(as_text=True))
        index["text"][path] = fname
        print("  OK   %-22s -> %-20s %8d B" % (path, fname, os.path.getsize(os.path.join(out_dir, fname))))

    with io.open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=2)

    # 视频信息单独存一份：演示模式的 bootstrap 用它，不联网
    if "/api/video" in index["json"]:
        with io.open(os.path.join(out_dir, index["json"]["/api/video"]), "r", encoding="utf-8") as fh:
            vid = json.load(fh)
        if isinstance(vid, dict) and "video" in vid:
            vid = vid["video"]
        with io.open(os.path.join(out_dir, "video.json"), "w", encoding="utf-8") as fh:
            json.dump(vid, fh, ensure_ascii=False)

    total = sum(os.path.getsize(os.path.join(out_dir, f)) for f in os.listdir(out_dir))
    print("\n完成：%d 个 JSON + %d 个文本，合计 %.1f KB" % (len(index["json"]), len(index["text"]), total / 1024.0))
    print("目录：%s" % out_dir)


if __name__ == "__main__":
    main()
