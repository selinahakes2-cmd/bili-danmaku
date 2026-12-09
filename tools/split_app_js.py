"""把 1676 行的 static/app.js 按职责拆成三个文件。

为什么不是 ES Module：页面用的是普通 <script src>，index.html 里没有
type="module"，改成 module 会让执行时机从"解析即执行"变成"全部加载完才执行"，
页面里已有的内联脚本和 DOMContentLoaded 顺序会跟着变。这里保持经典脚本，
三个文件共享全局作用域，只是把 1676 行的单文件按职责切开。

分类规则是显式的（白名单），不靠猜：新加函数默认落在 app.js，
要挪进 core/viz 就得在这里加名字——故意留一点摩擦，防止又长回一坨。
"""

import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "static", "app.js")
OUT_DIR = os.path.join(ROOT, "static", "js")

START_RE = re.compile(r"^(?:async\s+function\s+(\w+)|function\s+(\w+)|"
                      r"(?:const|let|var)\s+(\w+)\s*=)")

CORE = {
    "POLL_MS", "DENSITY_MS", "state", "$", "api", "mmss", "ago", "num",
    "DEMO", "API_MAP",
}

VIZ = {
    # 高级弹幕复现器
    "replay", "loadReplay", "stageCtx", "drawStage", "updateReplayUi",
    "replayLoop", "playReplay", "pauseReplay",
    # 3D 弹幕星河
    "nebula", "hash01", "loadNebula", "nebulaProject", "nebulaDraw",
    "nebulaLoop", "bindNebula",
    # 弹幕瀑布
    "rain", "rainSetup", "rainSpawn", "rainLoop", "startRain",
    # 词云
    "CLOUD_COLORS", "cloud", "loadWords", "layoutCloud", "drawCloudFrame",
    "cloudLoop", "startCloudLoop", "cloudClick",
    # 情绪曲线 / 时段热力（画的部分）
    "drawMood", "drawHeatmap",
}

HEADERS = {
    "core.js": (
        "core.js —— 常量、全局状态、取数封装、格式化\n"
        "谁都要用，所以排在最前面加载。"
    ),
    "viz.js": (
        "viz.js —— 所有 canvas 可视化的绘制逻辑\n"
        "六个块：弹幕瀑布背景、高级弹幕复现器、3D 星河、词云、情绪曲线、时段热力。\n"
        "这里只负责\"画\"，数据从 app.js 的 loader 传进来。"
    ),
    "app.js": (
        "app.js —— 页面逻辑：各板块的 loader、事件绑定、轮询与启动\n"
        "依赖 core.js（工具）与 viz.js（绘制），所以最后加载。"
    ),
}


def classify(name):
    if name in CORE:
        return "core.js"
    if name in VIZ:
        return "viz.js"
    return "app.js"


def main():
    with io.open(SRC, "r", encoding="utf-8") as fh:
        lines = fh.read().split("\n")

    starts = []
    for i, line in enumerate(lines):
        m = START_RE.match(line)
        if m:
            stacks = [g for g in m.groups() if g]
            if stacks:
                starts.append((i, stacks[0]))
    if not starts:
        sys.exit("没找到任何顶层声明，文件格式变了？")

    # 第一块之前的头部注释整段划给 core.js
    blocks = []
    head_end = starts[0][0]
    blocks.append(("core.js", 0, head_end, None))
    for idx, (ln, name) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else len(lines)
        blocks.append((classify(name), ln, end, name))

    buckets = {"core.js": [], "viz.js": [], "app.js": []}
    seen = set()
    for target, a, b, name in blocks:
        chunk = "\n".join(lines[a:b]).rstrip("\n")
        if not chunk.strip():
            continue
        if name:
            if name in seen:
                sys.exit("重复的顶层声明：%s" % name)
            seen.add(name)
        buckets[target].append(chunk)

    if not os.path.isdir(OUT_DIR):
        os.makedirs(OUT_DIR)

    for fname, chunks in buckets.items():
        banner = ("/* " + "=" * 70 + "\n * " + HEADERS[fname] +
                  "\n * 本文件由 tools/split_app_js.py 生成，手改请直接改源文件。\n"
                  " * " + "=" * 70 + " */\n")
        body = banner + "\n\n".join(chunks) + "\n"
        path = os.path.join(OUT_DIR, fname)
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)
        print("  %-9s %5d 行  %6.1f KB  %d 块" %
              (fname, body.count("\n"), len(body.encode("utf-8")) / 1024.0, len(chunks)))

    print("\n共分类 %d 个顶层声明" % len(seen))


if __name__ == "__main__":
    main()
