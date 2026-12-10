"""打审核包：只含源码、测试、文档、图标与界面素材；排除个人数据与 AI 协作文件。

用法：.venv/Scripts/python.exe tools/build_review_zip.py
输出：dist_review/ok-kibo-review-<北京日期><后缀>.zip 与 files.txt
"""
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOP_DIRS = ["src", "tests", "tools", "docs", ".agents", "i18n", ".github", "icons", "assets", "apmap"]
TOP_FILES = ["main.py", "main_debug.py", "web_main.py", "web_main_debug.py", "requirements.txt",
             "requirements-web.txt", "requirements-docs.txt", "pyproject.toml", "pyappify.yml",
             "mkdocs.yml", "deploy.txt", "README.md", "README_en.md", "run_tests.ps1",
             ".gitignore", ".update_repo_gitignore", "LICENSE"]
# 个人数据、AI 协作、缓存与大体积地图瓦片（审核只看代码）
EXCLUDE_PREFIX = ["apmap/data/", "apmap/config.json", "apmap/logs/", "apmap/samples/", "apmap/maps/",
                  "icons/_template_backup/", "tools/mcp_",
                  # 闭源高度模型（主人 2026-12-10）
                  "src/kibo/height_model.py", "tools/height_", "tests/test_height_model.py", "models/height/"]
EXCLUDE_PARTS = {"__pycache__", ".convenv", ".venv", "user_data", "screenshots", "logs", "ai"}
EXCLUDE_NAMES = {"CLAUDE.md", "AGENTS.md", "GEMINI.md"}


def wanted(rel: str) -> bool:
    parts = rel.split("/")
    if EXCLUDE_PARTS & set(parts[:-1]) or parts[-1] in EXCLUDE_NAMES:
        return False
    if rel.endswith((".pyc", ".log")):
        return False
    return not any(rel.startswith(p) for p in EXCLUDE_PREFIX)


def main():
    files = [f for f in TOP_FILES if (ROOT / f).is_file()]
    for d in TOP_DIRS:
        files += [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / d).rglob("*")) if p.is_file()]
    files = [f for f in files if wanted(f)]
    out = ROOT / "dist_review"
    out.mkdir(exist_ok=True)
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d")
    suffix = sys.argv[1] if len(sys.argv) > 1 else ""
    target = out / f"ok-kibo-review-{stamp}{suffix}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(ROOT / f, f)
    (out / "files.txt").write_text("\n".join(files) + "\n", encoding="utf-8")
    print(target, len(files), f"{target.stat().st_size/1e6:.1f} MB")


if __name__ == "__main__":
    main()
