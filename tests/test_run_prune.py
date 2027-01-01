"""跑图画面只留最近几趟：只删画面，日志和小结一直留着。"""
import os
import tempfile
import time
import unittest
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace

from src.kibo.run_recorder import keep_newest, prune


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

    def test_pictures_of_a_dive_are_pictures_too(self):
        """每次下探多存的那几十张在自己的小文件夹里，以前没人数也没人清。"""
        old, kept, writing = (self.run_folder(f"2026120{k}_010000", frames=0, extra=("keep.txt",) * (k == 2)) for k in (1, 2, 3))
        for folder in (old, kept, writing):
            for name in ("probe_0001_burst", "probe_0012_burst", "我自己的"):
                (folder / name).mkdir()
                (folder / name / "0000.jpg").write_bytes(b"1234")
        self.assertEqual((2, 8), prune(self.root, keep=0, writing=writing))
        self.assertEqual(["coverage.json", "log.jsonl", "我自己的/0000.jpg"], self.left(old))
        self.assertEqual((6, 5), (len(self.left(kept)), len(self.left(writing))))

    def test_runs_without_pictures_do_not_use_up_the_quota(self):
        """刚点开始就停的趟没有画面，不能把真正飞过的那趟挤掉。"""
        flown = self.run_folder("20261201_010000")
        for k in range(6):
            self.run_folder(f"20261202_0{k}0000", frames=0)
        prune(self.root, keep=5)
        self.assertEqual(5, len(self.left(flown)))

    def test_kept_runs_only_need_the_first_picture(self):
        """保护的趟不用翻，最近要留的趟找到第一张就够了；该清的还要清完。"""
        from unittest.mock import patch
        from src.kibo.run_recorder import pictures_of

        old, kept, marked, writing = (self.run_folder(f"2026120{k}_010000") for k in range(1, 5))
        (marked / "keep.txt").touch()
        seen = []

        def counted(folder):
            for picture in pictures_of(folder):
                seen.append(folder)
                yield picture

        with patch("src.kibo.run_recorder.pictures_of", counted):
            self.assertEqual((3, 15), prune(self.root, keep=1, writing=writing))
        self.assertEqual([kept, old, old, old], seen)
        self.assertEqual((2, 5, 6, 5), tuple(len(self.left(f)) for f in (old, kept, marked, writing)))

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


class NewestTests(unittest.TestCase):
    """启动时存的图、给 AI 看的图，只留最近的。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = time.time()

    def shots(self, count, name="shot_{}.png", size=10, age=3600):
        """第 0 张最旧，一张隔一秒，最新的那张是 age 秒以前的。"""
        for k in range(count):
            path = self.root / name.format(k)
            path.write_bytes(b"x" * size)
            os.utime(path, (self.now - age - count + k,) * 2)

    def left(self):
        return {p.name for p in self.root.iterdir()}

    def test_only_the_newest_and_only_our_own_names(self):
        self.shots(8)
        others = {"result.json", "log.jsonl", "session.json", "pitch_pair.png", "我的 shot_1.png", "shot_1.png.bak"}
        for name in others:
            (self.root / name).write_bytes(b"x")
            os.utime(self.root / name, (1, 1))
        (self.root / "shot_dir.png").mkdir()
        self.assertEqual(5, keep_newest(self.root, r"shot_.+\.png", 3))
        self.assertEqual({"shot_5.png", "shot_6.png", "shot_7.png", "shot_dir.png"} | others, self.left())
        self.assertEqual(0, keep_newest(self.root, r"shot_.+\.png", 3))

    def test_size_counts_too_but_fresh_ones_stay(self):
        self.shots(6)
        self.assertEqual(3, keep_newest(self.root, r"shot_.+\.png", 99, 35))
        self.assertEqual({"shot_3.png", "shot_4.png", "shot_5.png"}, self.left())
        os.utime(self.root / "shot_4.png", (self.now - 30,) * 2)
        os.utime(self.root / "shot_5.png", (self.now - 20,) * 2)
        self.assertEqual(1, keep_newest(self.root, r"shot_.+\.png", 0, young=600))
        self.assertEqual({"shot_4.png", "shot_5.png"}, self.left())

    def test_a_big_pile_goes_a_bit_at_a_time_oldest_first(self):
        self.shots(9)
        self.assertEqual(4, keep_newest(self.root, r"shot_.+\.png", 2, at_once=4))
        self.assertEqual({f"shot_{k}.png" for k in (4, 5, 6, 7, 8)}, self.left())

    def test_future_files_do_not_push_out_new_ones_after_clock_rollback(self):
        from unittest.mock import patch
        self.shots(4, age=10)
        self.shots(2, "shot_before_{}.png", age=-3600)
        with patch("src.kibo.run_recorder.time.time", return_value=self.now):
            self.assertEqual(2, keep_newest(self.root, r"shot_.+\.png", 2, 20))
        self.assertEqual({"shot_2.png", "shot_3.png", "shot_before_0.png", "shot_before_1.png"}, self.left())
        with patch("src.kibo.run_recorder.time.time", return_value=self.now + 7200):
            self.assertEqual(2, keep_newest(self.root, r"shot_.+\.png", 2, 20))

    def test_file_clock_a_few_milliseconds_ahead_still_counts(self):
        from unittest.mock import patch
        self.shots(4)
        os.utime(self.root / "shot_3.png", (self.now + .015,) * 2)
        with patch("src.kibo.run_recorder.time.time", return_value=self.now):
            self.assertEqual(2, keep_newest(self.root, r"shot_.+\.png", 2))
        self.assertEqual({"shot_2.png", "shot_3.png"}, self.left())

    def test_one_that_is_open_is_skipped(self):
        self.shots(4)
        with open(self.root / "shot_0.png", "rb"):                 # Windows 上开着的删不掉
            self.assertEqual(2, keep_newest(self.root, r"shot_.+\.png", 1))
        self.assertEqual({"shot_0.png", "shot_3.png"}, self.left())
        self.assertEqual(0, keep_newest(self.root / "没有", ".*", 1))

    def test_the_two_places_that_save_them(self):
        """真的存一张，看旧的收没收。"""
        import numpy as np
        from src.kibo import game_launcher
        from src.tasks.AIControlTask import AIControlTask
        frame = np.zeros((40, 60, 3), np.uint8)
        self.enterContext(chdir(self.root))
        for folder, name, save, most in (("user_data/launch_shots", "{}.jpg", lambda _where: game_launcher.save_shot(frame), 60),
                                         ("user_data/ai_control", "shot_{}.png", lambda where: AIControlTask._read_image(SimpleNamespace(directory=where), "shot", {}, frame, 9 ** 30), 200)):
            with self.subTest(folder):
                self.root = Path(folder)
                self.root.mkdir(parents=True)
                (self.root / "result.json").write_text("{}")
                own = {name.format(f"1{more}") for more in (" - 副本", "_标注", "x")} | {name.format("")}
                for one in own:                                     # 他另存在旁边的，修改时间也是旧的
                    (self.root / one).write_bytes(b"mine")
                    os.utime(self.root / one, (1, 1))
                self.shots(most + 3, name)
                save(self.root)
                self.assertEqual(set(), (own | {"result.json"}) - self.left(), "不是软件起的名字，一个都不动")
                self.assertEqual(most, len(self.left() - own - {"result.json"}))
                self.assertEqual([False] * 4 + [True], [name.format(k) in self.left() for k in range(5)])


if __name__ == "__main__":
    unittest.main()
