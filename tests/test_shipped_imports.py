"""发布代码只能 import 标准库、项目自身和 requirements.txt 里的包。

2026-12-10：apmap 的截图类 import mss，开发 .venv 里有、安装包里没有，安装版定位全挂，开发测试却全过。"""
import ast
import importlib.metadata as metadata
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 明确做成可选（缺了有退路）的包，以及安装器自带的模块
OPTIONAL = {"mss", "pyappify", "ADLXPybind", "winrt"}  # winrt：抓捕结算识别，开发环境同样没有，有 try 保护


def shipped_files():
    for folder in ("src", "apmap"):
        for path in (ROOT / folder).rglob("*.py"):
            parts = path.relative_to(ROOT).parts
            if "tests" in parts or "__pycache__" in parts or parts[:2] in (("apmap", "tools"), ("apmap", "promo"), ("apmap", "ai")):
                continue
            if path.name in ("height_model.py",):
                continue
            yield path


class ShippedImportTests(unittest.TestCase):
    def test_third_party_imports_are_in_requirements(self):
        required = {re.split(r"[=<>!~\[; ]", line.strip(), 1)[0].lower().replace("_", "-")
                    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith(("#", "-"))}
        providers = metadata.packages_distributions()
        local = {p.stem for p in ROOT.iterdir()} | {p.stem for p in (ROOT / "apmap").iterdir()} | {"ok"}
        missing = {}
        for path in shipped_files():
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else [])
                for name in names:
                    top = name.split(".")[0]
                    if top in sys.stdlib_module_names or top in local or top in OPTIONAL:
                        continue
                    dists = {d.lower().replace("_", "-") for d in providers.get(top, [])}
                    if not dists & required:
                        missing.setdefault(top, set()).add(str(path.relative_to(ROOT)))
        self.assertEqual(missing, {}, "这些包安装版里没有")

    def test_optional_packages_are_guarded(self):
        """可选包只能在 try/except ImportError 或 HAS_MSS 判断里导入。"""
        source = (ROOT / "apmap/bsm/capture.py").read_text(encoding="utf-8")
        self.assertIn("except ImportError", source)
        self.assertEqual(len(re.findall(r"^\s+import mss$", source, re.M)), 1)
        self.assertIn("if HAS_MSS:\n            import mss", source)


if __name__ == "__main__":
    unittest.main()
