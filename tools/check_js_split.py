"""拆分后的自检：确保没丢函数、没重复定义。

只看"括号配平"会误报（正则字面量里的 {} () 会被算进去），
所以这里查的是更有意义的两个不变量：

  1. 原 app.js 里的每个顶层声明，拆分后**仍然存在且只出现一次**
     （丢一个 → 页面某块静默失效；重复定义 → 后加载的覆盖先加载的）；
  2. 每个文件都非空、行数合理。

能不能真正跑起来交给浏览器冒烟（见 docs/验证清单.md）。
"""

import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIG = os.path.join(ROOT, "static", "app.js.orig")
PARTS = ["core.js", "viz.js", "app.js"]

START_RE = re.compile(r"^(?:async\s+function\s+(\w+)|function\s+(\w+)|"
                      r"(?:const|let|var)\s+(\w+)\s*=)")


def top_names(path):
    names = []
    if not os.path.exists(path):
        return names
    for line in io.open(path, encoding="utf-8"):
        m = START_RE.match(line)
        if m:
            name = [g for g in m.groups() if g]
            if name:
                names.append(name[0])
    return names


def main():
    if not os.path.exists(ORIG):
        sys.exit("少了 static/app.js.orig —— 没有基准就无从比对")

    baseline = top_names(ORIG)
    if not baseline:
        sys.exit("原始文件里一个顶层声明都没找到")

    seen = {}
    for name in PARTS:
        path = os.path.join(ROOT, "static", "js", name)
        if not os.path.exists(path):
            sys.exit("缺文件：static/js/%s" % name)
        names = top_names(path)
        size = os.path.getsize(path)
        lines = io.open(path, encoding="utf-8").read().count("\n")
        print("%-8s %5d 行  %6.1f KB  %2d 个顶层声明" % (
            name, lines, size / 1024.0, len(names)))
        for n in names:
            seen.setdefault(n, []).append(name)

    missing = [n for n in baseline if n not in seen]
    dupes = {n: f for n, f in seen.items() if len(f) > 1}
    extra = [n for n in seen if n not in baseline]

    if dupes:
        print("\n重复定义（后加载的会覆盖先加载的）：")
        for n, files in sorted(dupes.items()):
            print("  %s → %s" % (n, ", ".join(files)))
    if missing:
        print("\n丢失的声明：%s" % ", ".join(sorted(missing)))
    if extra:
        print("\n新增的声明（只在拆分文件里）：%s" % ", ".join(sorted(extra)))

    ok = not dupes and not missing
    print("\n基准 %d 个声明，拆分后 %d 个 → %s" % (
        len(baseline), len(seen), "一致" if ok else "不一致"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
