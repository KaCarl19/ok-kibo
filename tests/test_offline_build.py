"""使用最小模拟项目，离线验证部署清单和静态检查。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools import offline_build


class OfflineBuildTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for name in offline_build.REQUIRED:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text('raise RuntimeError("不可执行应用入口")', encoding="utf8")
        self.manifest = self.root / "deploy.txt"
        self.manifest.write_text("\n".join((*offline_build.ENTRY, "apmap", "src")), encoding="utf8")

    def test_compiles_without_import_or_local_artifacts(self):
        count = len(offline_build.REQUIRED)
        self.assertEqual(offline_build.build(self.root), (count, count))
        self.assertFalse(list(self.root.rglob("*.pyc")))
        self.assertFalse(list(self.root.rglob("*.zip")))

    def test_incomplete_manifest_is_an_error(self):
        self.manifest.write_text("src\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "部署清单"):
            offline_build.build(self.root)

    def test_syntax_errors_in_untracked_modules_are_not_skipped(self):
        (self.root / "src/extra.py").write_text("def broken(", encoding="utf8")
        with self.assertRaises((SyntaxError, offline_build.tokenize.TokenError)):
            offline_build.build(self.root)
