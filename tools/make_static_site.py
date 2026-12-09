"""把演示快照导出成一个纯静态站点（无后端、可放 GitHub Pages）。

为什么值得做：
    Flask 版要起 Python、要 5099 端口，别人想看一眼得先 clone + 装依赖。
    导成静态站之后，把 dist-static/ 整个目录丢到任何静态托管上就能访问，
    面试/答辩时也可以直接本地开一个 http.server 演示。

实现要点：
    · 页面本身（templates/index.html + static/*）原样复用，不维护第二套前端；
    · 前端调的是 /api/xxx，静态站里对应 api/xxx.json —— 用 demo-map.js 建映射，
      再让 static-shim.js 劫持 window.fetch 做重写，app.js 一行都不用改；
    · 映射用相对路径（new URL(..., document.baseURI)），所以部署在
      https://user.github.io/repo/ 这种子路径下也能跑。
"""

import io
import json
import os
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_DIR = os.path.join(ROOT, "demo", "api")
OUT_DIR = os.path.join(ROOT, "dist-static")
STATIC_DIR = os.path.join(ROOT, "static")


def _read_index():
    path = os.path.join(DEMO_DIR, "index.json")
    if not os.path.exists(path):
        sys.exit("没有演示快照：%s\n先跑一遍 tools/make_demo_snapshot.py" % path)
    with io.open(path, encoding="utf-8") as fp:
        return json.load(fp)


def _render_home():
    """用 test_client 渲一次首页，拿到的 HTML 和 Flask 真实返回的一致。"""
    os.environ["DEMO_MODE"] = "1"
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)      # 直接跑 tools/ 里的脚本时，让 import app 能找到项目根
    import app as app_module          # 必须在设了 DEMO_MODE 之后导入

    with app_module.app.test_client() as client:
        resp = client.get("/")
        if resp.status_code != 200:
            sys.exit("渲染首页失败：HTTP %s" % resp.status_code)
        return resp.get_data(as_text=True)


def _rewrite_html(html):
    """把 Flask 的绝对路径改成相对路径，并插入两个 shim 脚本。"""
    html = html.replace('href="/static/', 'href="assets/')
    html = html.replace('src="/static/', 'src="assets/')
    # 导出链接也走静态文件
    html = html.replace('href="/api/export.csv"', 'href="api/export.csv"')
    html = html.replace('href="/api/export.ass"', 'href="api/export.ass"')

    # 先插 shim（此时引用的还是 assets/js/core.js 这类干净路径）
    shim = ('<script src="assets/demo-map.js"></script>\n'
            '  <script src="assets/static-shim.js"></script>\n  ')
    marker = '<script src="assets/js/core.js"></script>'
    if marker not in html:
        sys.exit("首页里找不到 core.js 引用，模板改过了？")
    html = html.replace(marker, shim + marker)

    # 再统一加版本号：静态站没有 Flask 的 url_for，浏览器会把 style.css 缓存死，
    # 改了 CSS 用户看不到（本地预览时就踩过这个坑）。时间戳强制失效。
    version = time.strftime("%Y%m%d%H%M%S")
    for name in ("style.css", "js/core.js", "js/viz.js", "js/app.js",
                 "demo-map.js", "static-shim.js"):
        html = html.replace('assets/' + name, 'assets/%s?v=%s' % (name, version))
    return html


def _patch_demo_flags(mapping):
    """给 status/health 快照写上 demo 标记，页面才会显示「演示快照 / 不联网」。"""
    extra = {
        "/api/status": {"demo": True, "running": False, "state": "demo"},
        "/api/health": {"demo": True, "running": False, "database": "demo-snapshot"},
    }
    for api_path, fields in extra.items():
        filename = mapping.get(api_path)
        if not filename:
            continue
        target = os.path.join(OUT_DIR, "api", filename)
        try:
            with io.open(target, encoding="utf-8") as fp:
                obj = json.load(fp)
        except (IOError, ValueError):
            continue
        if not isinstance(obj, dict):
            continue
        obj.update(fields)
        with io.open(target, "w", encoding="utf-8", newline="\n") as fp:
            json.dump(obj, fp, ensure_ascii=False, indent=2)


SHIM_JS = r"""(function () {
  // 静态站没有后端：把 /api/xxx 的请求翻译成同目录下的快照文件。
  // 映射由 demo-map.js 提供（生成时写入），这里只负责查表 + 拼相对地址。
  var base = document.baseURI;
  var map = window.__API_MAP__ || {};
  var realFetch = window.fetch ? window.fetch.bind(window) : null;

  function resolve(path) {
    var clean = String(path || '').split('?')[0].split('#')[0];
    var file = map[clean];
    if (!file) return null;
    return new URL('api/' + file, base).toString();
  }

  window.fetch = function (input, init) {
    var url = typeof input === 'string' ? input : (input && input.url) || '';
    var mapped = resolve(url);
    if (mapped) return realFetch(mapped, init);
    if (String(url).indexOf('/api/') === 0) {
      // 快照里没有的接口（比如写操作的 POST）：返回一个如实说明的假响应，
      // 而不是让页面弹一个看不懂的网络错误。
      return Promise.resolve(new Response(
        JSON.stringify({ ok: false, demo: true, error: '静态演示站不支持写操作' }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      ));
    }
    return realFetch(input, init);
  };
})();
"""


def build():
    index = _read_index()
    mapping = {}
    if os.path.isdir(OUT_DIR):
        shutil.rmtree(OUT_DIR)
    os.makedirs(os.path.join(OUT_DIR, "api"))
    os.makedirs(os.path.join(OUT_DIR, "assets"))

    # 1) 快照文件
    copied = 0
    for group in ("json", "text"):
        for api_path, filename in (index.get(group) or {}).items():
            src = os.path.join(DEMO_DIR, filename)
            if not os.path.exists(src):
                continue
            shutil.copy2(src, os.path.join(OUT_DIR, "api", filename))
            mapping[api_path] = filename
            copied += 1

    # 2) 静态资源（含 js/ 子目录；*.orig 是拆分的基准文件，不进站点）
    skipped = []
    for root, _dirs, files in os.walk(STATIC_DIR):
        for name in files:
            src = os.path.join(root, name)
            rel = os.path.relpath(src, STATIC_DIR)
            if rel.endswith(".orig"):
                skipped.append(rel)
                continue
            dst = os.path.join(OUT_DIR, "assets", rel)
            parent = os.path.dirname(dst)
            if not os.path.isdir(parent):
                os.makedirs(parent)
            shutil.copy2(src, dst)
    if skipped:
        print("  跳过 %d 个基准文件：%s" % (len(skipped), ", ".join(sorted(skipped))))

    # 2.5) 状态类接口补上"这是快照"的标记
    #      Flask 版是运行时改 JSON 注进去的；静态站没人改，只能在生成时写死，
    #      否则页面会显示"数据库正常 / 已停止"，看着像后端坏了。
    _patch_demo_flags(mapping)

    # 3) 映射 + shim + 首页
    with io.open(os.path.join(OUT_DIR, "assets", "demo-map.js"), "w",
                 encoding="utf-8", newline="\n") as fp:
        fp.write("window.__API_MAP__ = ")
        fp.write(json.dumps(mapping, ensure_ascii=False, indent=2, sort_keys=True))
        fp.write(";\n")
    with io.open(os.path.join(OUT_DIR, "assets", "static-shim.js"), "w",
                 encoding="utf-8", newline="\n") as fp:
        fp.write(SHIM_JS)

    html = _rewrite_html(_render_home())
    with io.open(os.path.join(OUT_DIR, "index.html"), "w",
                 encoding="utf-8", newline="\n") as fp:
        fp.write(html)

    # 4) 说明文件（不是 Jekyll 模板，避免 GitHub Pages 二次处理）
    with io.open(os.path.join(OUT_DIR, "README.md"), "w",
                 encoding="utf-8", newline="\n") as fp:
        fp.write(
            "# 静态演示站\n\n"
            "这个目录是 `tools/make_static_site.py` 生成的一次性快照，"
            "没有任何后端。\n\n"
            "本地预览：`python -m http.server 5100`，然后打开 "
            "http://127.0.0.1:5100/\n\n"
            "部署：把本目录整个上传到任意静态托管（GitHub Pages / Netlify / "
            "对象存储）即可，子路径部署也能用。\n\n"
            "数据来自某一次真实采集的快照，不会更新；要新数据请重新生成。\n"
        )

    total = 0
    for dirpath, _dirnames, filenames in os.walk(OUT_DIR):
        for name in filenames:
            total += os.path.getsize(os.path.join(dirpath, name))
    return copied, total


if __name__ == "__main__":
    files, size = build()
    print("静态站已生成：%s" % OUT_DIR)
    print("  接口快照 %d 个，整站 %.1f MB" % (files, size / 1024.0 / 1024.0))
    print("  本地预览：cd dist-static; python -m http.server 5100")
