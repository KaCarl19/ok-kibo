"""跑图画面只留最近几趟：只删画面，日志和小结一直留着。"""
import tempfile
import unittest
from pathlib import Path

from src.kibo.run_recorder import prune


class PruneTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "runs"

    def run_folder(self, name, frames=3, extra=()):
        folder = self.root / name
        (folder / "frames").mkdir(parents=True)
        (folder / "log.jsonl").write_text("{}\n", encoding="utf-8")
        (folder / "coverage.json").write_text("{}", encoding="utf-8")
        for k in range(frames):
            (folder / "frames" / f"{k:06d}.jpg").write_bytes(b"12345")
        for name in extra:
            (folder / name).write_bytes(b"x")
        return folder

    def left(self, folder):
        return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())

    def test_only_pictures_of_older_runs_go(self):
        old = self.run_folder("20261201_010000", extra=("recovery_1.jpg", "teleport_2.png", "wall.bin"))
        new = [self.run_folder(f"20261202_0{k}0000") for k in range(5)]
        self.assertEqual((5, 17), prune(self.root, keep=5))
        self.assertEqual(["coverage.json", "log.jsonl", "wall.bin"], self.left(old))
        for folder in new:
            self.assertEqual(5, len(self.left(folder)))
        self.assertEqual((0, 0), prune(self.root, keep=5))

    def test_runs_without_pictures_do_not_use_up_the_quota(self):
        """刚点开始就停的趟没有画面，不能把真正飞过的那趟挤掉。"""
        flown = self.run_folder("20261201_010000")
        for k in range(6):
            self.run_folder(f"20261202_0{k}0000", frames=0)
        prune(self.root, keep=5)
        self.assertEqual(5, len(self.left(flown)))

    def test_marked_runs_and_other_folders_stay(self):
        kept = self.run_folder("20261201_010000", extra=("keep.txt",))
        other = self.run_folder("我自己放的")
        for k in range(3):
            self.run_folder(f"20261202_0{k}0000")
        prune(self.root, keep=1)
        self.assertEqual(6, len(self.left(kept)))
        self.assertEqual(5, len(self.left(other)))

    def test_run_being_written_stays_even_when_nothing_is_kept(self):
        writing, old = self.run_folder("20261202_010000"), self.run_folder("20261201_010000")
        prune(self.root, keep=0, writing=writing)
        self.assertEqual(5, len(self.left(writing)))
        self.assertEqual(2, len(self.left(old)))

    def test_old_height_samples_go_too(self):
        """2026-12-23 以前每趟另存两百对测高样张在旁边一个文件夹里，没人清，主人那里攒了两万多个文件。"""
        self.run_folder("20261202_010000")
        samples = self.root.parent / "visual_height"
        samples.mkdir()
        for name in ("a1_a.png", "a1_b.png", "a1.json"):
            (samples / name).write_bytes(b"123")
        self.assertEqual((3, 9), prune(self.root))
        self.assertFalse(samples.exists())
        samples.mkdir()
        (samples / "我自己的.txt").write_bytes(b"1")
        self.assertEqual((0, 0), prune(self.root))
        self.assertTrue((samples / "我自己的.txt").exists())

    def test_missing_folder_or_locked_file_is_no_error(self):
        self.assertEqual((0, 0), prune(self.root))
        old = self.run_folder("20261201_010000")
        from unittest.mock import patch
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual((0, 0), prune(self.root, keep=0))
        self.assertEqual(5, len(self.left(old)))


if __name__ == "__main__":
    unittest.main()
