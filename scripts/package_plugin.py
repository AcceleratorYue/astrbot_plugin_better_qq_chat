"""打包插件为 AstrBot 官方可安装 zip（顶层含插件目录名文件夹）。

用法：
    python scripts/package_plugin.py
输出：
    dist/astrbot_plugin_better_qq_chat-<version>.zip
    （解压后顶层为 astrbot_plugin_better_qq_chat/，可直接在 WebUI 上传安装）
"""

from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR_NAME = "astrbot_plugin_better_qq_chat"
DIST = ROOT / "dist"
EXCLUDE_DIRS = {"tests", "scripts", "dist", "__pycache__", ".git", ".github", ".ruff_cache", "data", "docs"}
EXCLUDE_FILES = {".gitignore", ".gitattributes", "audit.log"}


def read_version() -> str:
    for line in (ROOT / "metadata.yaml").read_text(encoding="utf-8").splitlines():
        if line.startswith("version:"):
            return line.split(":", 1)[1].strip()
    return "dev"


def build_zip(target: Path) -> tuple[Path, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(ROOT.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT)
            if any(part in EXCLUDE_DIRS for part in rel.parts):
                continue
            if path.name in EXCLUDE_FILES or path.suffix == ".pyc":
                continue
            zf.write(path, f"{PLUGIN_DIR_NAME}/{rel.as_posix()}")
            count += 1
    return target, count


def main() -> None:
    version = read_version()
    target, count = build_zip(DIST / f"{PLUGIN_DIR_NAME}-{version}.zip")
    print(f"打包完成: {target} ({count} files, 顶层目录 {PLUGIN_DIR_NAME}/)")


if __name__ == "__main__":
    main()
