"""跑图任务怎么记特殊奇波：带上对好的刷新点；跑完用飞过的轨迹核对只在小地图边上闪过的。还有扫过的地方怎么记。"""
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import swept
from src.kibo.run_recorder import RunRecorder
from src.tasks.KiboRouteTask import KiboRouteTask

SNAP = {"id": 7, "x": 101., "y": 99., "sure": .97}


class RecordTests(unittest.TestCase):
    def check(self, mark):
        task = SimpleNamespace(book=Mock(add=Mock(return_value=None)), frame=None, log_info=Mock(), config={})
        state = SimpleNamespace(region="xysg", located=True, m_per_px=.25, x=100., y=100., special_kibo=None)
        store = Mock(clock=lambda: 50., marks=lambda region: [mark])
        with patch("src.kibo.kibo_marks.KiboMarks.shared", return_value=store):
            KiboRouteTask._check_kibo(task, state, SimpleNamespace(name="路线甲"))
        return task.book.add

    def test_pictures_around_a_special_one_are_marked_to_stay(self):
        """挂一夜会抽稀旧画面：看到特殊奇波前后那几秒的要留着，不能只当一句普通的话。"""
        with tempfile.TemporaryDirectory() as root, patch("shutil.disk_usage", return_value=SimpleNamespace(free=10 << 30)):
            recorder = RunRecorder(root)
            self.addCleanup(recorder.close)
            recorder.tick(None, np.zeros((36, 64, 3), np.uint8))
            picture = next(iter(recorder._storage.saved.values()))
            picture.marked = False                              # 开头三张本来就留
            task = SimpleNamespace(book=Mock(), frame=None, log_info=lambda text, **_: recorder.event(text), config={}, _recorder=recorder)
            mark = dict(id="a", region="xysg", x=100., y=100., precise_hits=3, last=49., radius=4.)
            with patch("src.kibo.kibo_marks.KiboMarks.shared", return_value=Mock(clock=lambda: 50., marks=lambda region: [mark])):
                KiboRouteTask._check_kibo(task, SimpleNamespace(region="xysg", located=True, m_per_px=.25, x=100., y=100., special_kibo=None), SimpleNamespace(name="路线甲"))
            self.assertTrue(picture.marked)
            recorder.close()

    def test_official_spawn_point_goes_into_the_record(self):
        mark = dict(id="a", region="xysg", x=100., y=100., precise_hits=3, last=49., radius=4., source="小地图", edge=False)
        self.assertEqual(SNAP, self.check(dict(mark, snap=SNAP)).call_args.kwargs["snap"])
        self.assertIsNone(self.check(mark).call_args.kwargs["snap"])       # 没对过的交给记录簿自己对


class RecheckTests(unittest.TestCase):
    def recheck(self, **store):
        task, store = SimpleNamespace(log_info=Mock(), logger=Mock()), Mock(**store)
        with patch("src.kibo.kibo_marks.KiboMarks.shared", return_value=store), \
                patch("src.kibo.kibo_marks.flown", side_effect=lambda folder: ["飞过的", folder]):
            KiboRouteTask._recheck_marks(task, "这一趟")
        return task, store

    def test_marks_are_checked_against_the_flown_track(self):
        task, store = self.recheck(recheck=Mock(return_value=2))
        store.recheck.assert_called_once_with([["飞过的", "这一趟"]])
        self.assertIn("2 处", task.log_info.call_args.args[0])

    def test_nothing_wrong_says_nothing(self):
        self.recheck(recheck=Mock(return_value=0))[0].log_info.assert_not_called()

    def test_failure_never_spoils_the_end_of_a_run(self):
        task, _ = self.recheck(recheck=Mock(side_effect=OSError("磁盘满了")))
        task.logger.warning.assert_called_once()
        task.log_info.assert_not_called()


class SweptTests(unittest.TestCase):
    """跑图时扫过的地方：开跑登记账本，每写一行记录就记一笔，收尾存好再撤掉。"""

    def setUp(self):
        self.task = SimpleNamespace(log_info=Mock(), logger=Mock(),
                                    _recorder=SimpleNamespace(folder=SimpleNamespace(name="20261222_103841"), listen=None))
        self.addCleanup(swept.set_live, None)

    def test_run_registers_its_book_before_the_first_row(self):
        with patch.object(swept, "prepare") as prepare:
            KiboRouteTask._swept_start(self.task)
        prepare.assert_called_once_with("xysg", "fls")
        tracker = swept.live()
        self.assertEqual("20261222_103841", tracker.run)
        self.assertEqual(tracker.feed, self.task._recorder.listen)

    def test_no_book_never_stops_the_run(self):
        with patch.object(swept, "prepare", side_effect=OSError("地形数据坏了")):
            KiboRouteTask._swept_start(self.task)
        self.assertIsNone(swept.live())
        self.assertIsNone(self.task._recorder.listen)
        self.task.logger.warning.assert_called_once()

    def test_end_saves_then_lets_go(self):
        tracker = Mock(save=Mock(side_effect=lambda: self.assertIs(tracker, swept.live())))
        swept.set_live(tracker)
        KiboRouteTask._swept_end(self.task)
        tracker.save.assert_called_once_with()
        self.assertIsNone(swept.live())

    def test_full_disk_still_lets_go(self):
        swept.set_live(Mock(save=Mock(side_effect=OSError("磁盘满了"))))
        KiboRouteTask._swept_end(self.task)
        self.assertIsNone(swept.live())
        self.task.logger.warning.assert_called_once()

    def test_end_without_a_book_is_quiet(self):
        KiboRouteTask._swept_end(self.task)
        self.task.logger.warning.assert_not_called()

    def test_eggs_seen_on_the_way_are_told_after_the_run(self):
        with patch("src.kibo.egg_sightings.update", return_value={"xysg": (23, 16), "fls": (0, 3)}) as update:
            KiboRouteTask._count_eggs(self.task, "这一趟的文件夹")
        update.assert_called_once_with("这一趟的文件夹")
        self.task.log_info.assert_called_once_with("一路上新芽山谷看到 23 个蛋")
        with patch("src.kibo.egg_sightings.update", side_effect=OSError("磁盘满了")):
            KiboRouteTask._count_eggs(self.task, "这一趟的文件夹")          # 记不下来也不碍事
        self.task.logger.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
