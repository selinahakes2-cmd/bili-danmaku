"""打一个"能直接传 GitHub"的发布包（zip）。

为什么不用 `git archive`：这台机器上不一定装了 git，而且 .gitignore 的语义
（目录规则、取反、斜杠）自己实现一遍更可控 —— 规则少，宁可显式列。

用法：
    python tools/make_release_zip.py
    python tools/make_release_zip.py --out D:\某个目录\bili-danmaku.zip

输出：<项目根>/../bili-danmaku-<日期>.zip，顶层目录名固定 bili-danmaku/，
解压后就是一个干净的仓库根（README / LICENSE / .gitignore 都在第一层）。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import pathlib
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
ARCHIVE_ROOT = "bili-danmaku"

# 整目录排除：占空间或可再生成
EXCLUDE_DIRS = {
    ".venv",
    "__pycache__",
    "dist-static",   # tools/make_static_site.py 随时能重新生成（2.4 MB）
    ".git",
    ".idea",
    ".vscode",
    "logs",
}

# 单文件排除：本地数据、凭据、编辑器产物
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".sqlite", ".sqlite-journal", ".log", ".dpapi"}
EXCLUDE_NAMES = {"thumbs.db", "desktop.ini", ".env", "phase0_rows.sqlite"}

# 必须出现在包里的东西（少一个就报错，别等传上去才发现）
REQUIRED = [
    "README.md",
    "LICENSE",
    "requirements.txt",
    "schema.sql",
    "app.py",
    "db.py",
    "bili.py",
    "textmine.py",
    "sources.py",
    "config.py",
    ".gitignore",
    ".dockerignore",
    ".env.example",
    "Dockerfile",
    "docker-compose.yml",
    "CONTRIBUTING.md",
    "CHANGELOG.md",
    ".github/workflows/tests.yml",
    "demo/api/index.json",          # 契约测试依赖它
    "templates/index.html",
    "static/js/core.js",
    "static/js/viz.js",
    "static/js/app.js",
    "tests/test_api_contract.py",
]


def keep(rel: pathlib.PurePosixPath) -> bool:
    if any(part in EXCLUDE_DIRS for part in rel.parts[:-1]) or rel.parts[0] in EXCLUDE_DIRS:
        return False
    name = rel.name.lower()
    if name in EXCLUDE_NAMES:
        return False
    if pathlib.PurePosixPath(name).suffix in EXCLUDE_SUFFIXES:
        return False
    return True


def collect() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel = pathlib.PurePosixPath(path.relative_to(ROOT).as_posix())
        if keep(rel):
            files.append(path)
    return sorted(files)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="打发布包")
    ap.add_argument("--out", help="输出 zip 路径（默认项目旁边）")
    args = ap.parse_args(argv)

    files = collect()
    present = {p.relative_to(ROOT).as_posix() for p in files}
    missing = [r for r in REQUIRED if r not in present]
    if missing:
        print("[FAIL] 包里缺少必需文件：")
        for m in missing:
            print("       -", m)
        return 1

    if args.out:
        out = pathlib.Path(args.out)
    else:
        stamp = _dt.date.today().strftime("%Y%m%d")
        out = ROOT.parent / f"bili-danmaku-github-{stamp}.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    total = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            rel = path.relative_to(ROOT).as_posix()
            zf.write(path, f"{ARCHIVE_ROOT}/{rel}")
            total += path.stat().st_size

    size = out.stat().st_size
    print(f"打包完成：{out}")
    print(f"  {len(files)} 个文件，原始 {total / 1024 / 1024:.2f} MB，压缩后 {size / 1024 / 1024:.2f} MB")
    print(f"  顶层目录：{ARCHIVE_ROOT}/")

    # 顺手做一次"不该出现的东西"检查
    bad = [
        p for p in present
        if p.startswith((".venv/", "dist-static/")) or p.endswith((".sqlite", ".dpapi", ".log"))
    ]
    if bad:
        print("[WARN] 包里有疑似不该提交的文件：")
        for b in bad[:10]:
            print("       -", b)
        return 1

    print("  检查：没有 .venv / dist-static / *.sqlite / *.dpapi / *.log")
    return 0


if __name__ == "__main__":
    sys.exit(main())
