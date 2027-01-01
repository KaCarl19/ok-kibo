"""认不认得出游戏把扫描范围改大了：拿蛋图标头一眼的米数。只提示，不改设置。"""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import range_watch, scan_range

EGGS = 1., [(1, 0., 0., 100.), (2, 1000., 0., 100.), (3, 2000., 0., 100.)]        # 一个像素一米


class Watch(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(range_watch, "_version", lambda: 7))
        self.path, self.runs = self.folder / "seen.json", 0

    def run_of(self, *passes, torn=False):
        """passes 每回 (哪个蛋在哪, 头一眼离几米)：从那里往蛋跟前飞。"""
        self.runs += 1
        run = self.folder / f"20261230_12000{self.runs}"
        run.mkdir()
        rows, t = [{"t": 0., "located_fix": True, "region": "fls", "x": 0, "y": 0}], 0.
        for x, far in passes:
            t += 60.
            for k in range(4):
                gap = far - 10 * k
                rows.append({"t": t + k, "nest": {"eggs": [int(math.hypot(gap, 20.)), None]}, "nest_at": [x + gap, 0.], "nest_guess": [120., 1.]})
        text = "\n".join(map(json.dumps, rows)) + ("\n{\"nest_at\": [1" if torn else "\n")
        (run / "log.jsonl").write_text(text, encoding="utf-8")
        return run

    def learn(self, *passes, **more):
        range_watch.learn(self.run_of(*passes, **more), self.path, nests=lambda region: EGGS)

    def test_only_the_first_look_counts(self):
        run = self.run_of((0., 90.), (1000., 60.), (0., 95.))
        self.assertEqual([92, 63], range_watch.firsts(run, nests=lambda region: EGGS), "飞远了又看到的不算：图标到一百五十米还在")

    def test_the_game_as_it_is_now(self):
        """真记录里范围 100 米时最远 115 米：再怎么飞都不许说变大了。"""
        for _ in range(6):
            self.learn(*[(0., 113.)] * 5)
        self.assertIsNone(range_watch.hint(self.path))

    def test_it_grew(self):
        self.learn((0., 180.), (1000., 90.))
        self.assertIsNone(range_watch.hint(self.path), "一回说明不了什么")
        self.learn((1000., 150.), (2000., 192.), torn=True)
        self.assertEqual((3, 193, 200), range_watch.hint(self.path))
        with scan_range.pretend(200):
            self.assertIsNone(range_watch.hint(self.path), "改过以后不再说")

    def test_the_same_run_is_not_counted_twice_and_old_ones_go(self):
        run = self.run_of((0., 180.), (1000., 180.))
        for _ in range(3):
            range_watch.learn(run, self.path, nests=lambda region: EGGS)
        self.assertIsNone(range_watch.hint(self.path))
        self.learn((2000., 180.))
        self.assertIsNotNone(range_watch.hint(self.path))
        for _ in range(range_watch.KEEP):
            self.learn((0., 90.))
        self.assertIsNone(range_watch.hint(self.path), "很久以前的不再算")

    def test_nothing_to_go_on(self):
        self.assertIsNone(range_watch.hint(self.path))
        range_watch.learn(self.run_of((0., 180.)), self.path, nests=lambda region: None)          # 没有数据包
        self.assertFalse(self.path.exists())
        with self.assertLogs(range_watch.logger, "WARNING"):
            range_watch.learn(self.folder / "没有这一趟", self.path)
        self.path.write_text('[{"far": "x"}, 3, {"far": [180, 180, 180]}, {"far": [190, 190, 190], "game": 6}]', encoding="utf-8")
        self.assertIsNone(range_watch.hint(self.path), "没写是哪一版的、上一版的都不算")
        self.path.write_text('[{"far": "x"}, 3, {"far": [180, 180, 180], "game": 7}]', encoding="utf-8")
        self.assertEqual(200, range_watch.hint(self.path)[2])
        self.path.write_text("{", encoding="utf-8")
        self.assertIsNone(range_watch.hint(self.path))

    def test_one_that_could_not_be_told_apart_was_still_there(self):
        """新芽的默认路线正好从两个蛋巢正中间飞过：近的时候一直分不清是哪个，飞到一百四十米外才分得清，就成了「头一眼一百四十米」。
        分不清的那几眼，两个都算早就看到了。照真地图和随包路线模拟，三十批蛋里有十八批会这样把范围改大。"""
        eggs = 1., [(1, 0., 0., 100.), (2, 0., 60., 100.)]
        run = self.folder / "分不清"
        run.mkdir()
        rows = [{"t": 0., "located_fix": True, "region": "fls", "x": 0, "y": 0}]
        for k, (x, y) in enumerate([(80., 30.), (110., 30.), (140., -20.), (145., -40.)]):
            rows.append({"t": 60. + k, "nest": {"eggs": [int(math.hypot(x, y, 20.))]}, "nest_at": [x, y], "nest_guess": [120., 1.]})
        (run / "log.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
        self.assertEqual([], range_watch.firsts(run, nests=lambda region: eggs))

    def test_what_is_already_showing_at_the_start_does_not_count(self):
        """上一趟留下的图标到一百五十米还在：一开跑就看到的，不是刚冒出来的。"""
        run = self.run_of((0., 180.))
        text = (run / "log.jsonl").read_text(encoding="utf-8").replace('"t": 60.0', '"t": 1.0').replace('"t": 61.0', '"t": 2.0')
        (run / "log.jsonl").write_text(text, encoding="utf-8")
        self.assertEqual([], range_watch.firsts(run, nests=lambda region: EGGS))

    def test_two_eggs_that_both_fit_say_nothing(self):
        run = self.run_of((0., 180.))
        self.assertEqual([], range_watch.firsts(run, nests=lambda region: (1., [(1, 0., 0., 100.), (2, 3., 0., 100.)])))


if __name__ == "__main__":
    unittest.main()
