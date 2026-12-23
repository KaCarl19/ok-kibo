"""升级后换上新版随包整图路线（老版本留在 user_data/routes 的旧分段不能挡住新路线）。"""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.tasks import KiboRouteTask as module


class BundledRoutesUpgradeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "src" / "tasks").mkdir(parents=True)
        self.bundled = self.root / "assets" / "routes" / "full"
        self.bundled.mkdir(parents=True)
        self.user = self.root / "user_data" / "routes"
        for i in (1, 2):
            (self.bundled / f"full-fls-{i:02d}.json").write_text(f"new{i}", encoding="utf-8")
        self.task = mock.Mock()
        patcher = mock.patch.object(module, "__file__", str(self.root / "src" / "tasks" / "KiboRouteTask.py"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def segments(self):
        return module.KiboRouteTask._full_segments(self.task, "fls")

    def test_fresh_install_copies_bundled(self):
        self.assertEqual(["full-fls-01.json", "full-fls-02.json"], [f.name for f in self.segments()])
        self.assertEqual("new1", (self.user / "full-fls-01.json").read_text(encoding="utf-8"))

    def test_old_segments_are_replaced_once(self):
        self.user.mkdir(parents=True)
        for i in range(1, 5):
            (self.user / f"full-fls-{i:02d}.json").write_text(f"old{i}", encoding="utf-8")
        (self.user / "full-xysg-01.json").write_text("other", encoding="utf-8")
        files = self.segments()
        self.assertEqual(["full-fls-01.json", "full-fls-02.json"], [f.name for f in files])
        self.assertEqual("new2", files[1].read_text(encoding="utf-8"))
        self.assertEqual("old4", (self.user / "old" / "full-fls-04.json").read_text(encoding="utf-8"))
        self.assertEqual("other", (self.user / "full-xysg-01.json").read_text(encoding="utf-8"))
        # 同一版随包路线只换一次：之后本地改过的路线保留
        files[0].write_text("mine", encoding="utf-8")
        self.assertEqual("mine", self.segments()[0].read_text(encoding="utf-8"))

    def test_leftover_old_bundled_segments_are_ignored(self):
        (self.bundled / "full-fls-01.json").write_text('{"actions": [1]}', encoding="utf-8")
        (self.bundled / "full-fls-02.json").write_text('{"actions": [2]}', encoding="utf-8")
        (self.bundled / "full-fls-03.json").write_text('{"waypoints": []}', encoding="utf-8")
        self.assertEqual(["full-fls-01.json", "full-fls-02.json"], [f.name for f in self.segments()])

    def test_changed_bundle_replaces_again(self):
        self.segments()
        (self.bundled / "full-fls-02.json").write_text("newer", encoding="utf-8")
        self.assertEqual("newer", self.segments()[1].read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
