"""连着两段都被地形困住，平常整趟停。游戏更新过、地图可能改了的，先跳过接着飞，满四段才停。"""
import types
import unittest
from unittest import mock

from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask

STUCK, AFOOT = module.NoHeadway("没往前走"), module.NoMount("召不出")
OLD = module.BEFORE_UPDATE


class DeadLegsTests(unittest.TestCase):
    def setUp(self):
        self.task = KiboRouteTask.__new__(KiboRouteTask)
        vars(self.task).update(config={"从第几段开始": 1}, _skipped=[], log_info=mock.Mock(), logger=mock.Mock(), _box_next=float("inf"), _catcher=None, _hold_forward=mock.Mock(), _diagnostic=mock.Mock(),
                               _transfer=mock.Mock(return_value=False), _transfer_failures=0, _gave_up="", _child=None,
                               _state=lambda: types.SimpleNamespace(mounted=True), _full_segments=lambda region: list(range(6)))
        self.enterContext(mock.patch.object(module.pc_look, "in_front", lambda: "", create=True))
        self.enterContext(mock.patch.object(KiboRouteTask, "_recover_game", return_value=False))

    def full(self, *errors, differs=True):
        ran, left = [], list(errors)

        def segment(region, k, total, path):
            ran.append(k)
            if left and (error := left.pop(0)):
                raise error
        with mock.patch.object(KiboRouteTask, "_map_may_differ", return_value=differs):
            return self.task._run_full(["fls"], segment, mock.Mock(apply=mock.Mock(return_value=False))), ran

    def said(self):
        return [call.args[0] for call in self.task.log_info.call_args_list]

    def test_the_same_game_stops_after_two(self):
        self.assertEqual((False, [1, 2]), self.full(STUCK, STUCK, differs=False))
        self.assertFalse([one for one in self.said() if "更新过" in one])

    def test_an_updated_one_goes_on(self):
        self.assertEqual((True, [1, 2, 3, 4, 5, 6]), self.full(STUCK, STUCK, STUCK))
        self.assertEqual(2, len([one for one in self.said() if "更新过" in one]))

    def test_four_in_a_row_are_enough(self):
        from src.kibo import plain_words, run_index
        self.assertEqual((False, [1, 2, 3, 4]), self.full(*[STUCK] * 6))
        self.assertEqual("stuck", plain_words.classify(self.task._gave_up))
        self.assertIn("连着 4 段", self.task._gave_up)
        self.assertTrue(any(run_index._reason(one) for one in self.said()))

    def test_no_mount_has_nothing_to_do_with_the_map(self):
        self.assertEqual((False, [1, 2]), self.full(AFOOT, AFOOT))


class MayDifferTests(unittest.TestCase):
    """版本号只有游戏关着的时候看得到：进了游戏才下载的更新，记着的还是老号。"""

    def ask(self, seen, now=module.UPDATED_AT + 3600, age="", lang="", ground="same"):
        task = KiboRouteTask.__new__(KiboRouteTask)
        with mock.patch.object(KiboRouteTask, "_foreign", return_value=lang), mock.patch.object(KiboRouteTask, "_ground_by_age", return_value=(None, age)) as self.asked, \
                mock.patch.object(module.game_version, "_seen", return_value={} if seen is None else {"zh-CN": seen}), \
                mock.patch.object(module.game_version, "ground", return_value=ground), mock.patch.object(module, "time", types.SimpleNamespace(time=lambda: now)):
            return task._map_may_differ("fls")

    def test_the_mainland_server(self):
        before, after = module.UPDATED_AT - 86400, module.UPDATED_AT + 60
        for seen, now, age, want in (
                ({"version": OLD, "seen_at": before}, before, "", False),           # 更新前照旧
                ({"version": OLD, "seen_at": before}, before, "old", True),
                ({"version": OLD, "seen_at": before}, after, "", True),
                ({"version": OLD + 5, "seen_at": before}, after, "", True),         # 停机以前又小更新过一回的
                ({"version": OLD, "seen_at": after}, after, "", True),              # 开游戏前看的，进去才下载
                ({"version": OLD}, after, "", True),                                # 以前的记法没有时刻
                ({"version": OLD + 9999, "seen_at": after}, after, "", False),      # 新版，核对过地图没变
                ({"version": OLD + 9999, "seen_at": after}, after, "old", True),
                (None, after, "", False)):                                          # 没看过的认不出，照旧
            with self.subTest(seen=seen, late=now == after, age=age):
                self.assertIs(want, self.ask(seen, now, age))

    def test_the_other_servers(self):
        self.assertIs(True, self.ask(None, lang="ja", ground="unknown"))
        self.assertIs(False, self.ask(None, lang="ja", ground="same"))

    def test_it_can_be_switched_off_and_never_breaks_a_run(self):
        with mock.patch.object(module, "SKIP_WHEN_UPDATED", False):
            self.assertIs(False, self.ask({"version": OLD, "seen_at": 1}))
        task = KiboRouteTask.__new__(KiboRouteTask)
        with mock.patch.object(KiboRouteTask, "_foreign", side_effect=OSError):
            self.assertIs(False, task._map_may_differ("fls"))


if __name__ == "__main__":
    unittest.main()
