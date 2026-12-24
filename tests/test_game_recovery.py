"""跑图中游戏崩溃或掉线：重开后从断的那一段重来（纯逻辑，不接游戏）。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask


def task(lost):
    t = SimpleNamespace(log_info=Mock(), info_set=Mock(), _transfer_pending=True, _skipped=[],
                        _transfer_failures=0, _diagnostic=Mock(), config={"从第几段开始": 1})
    t._game_lost = lost
    t._note_skip = lambda label, reason: t._skipped.append(label)
    return t


class GameRecoveryTest(unittest.TestCase):
    def test_healthy_game_is_not_restarted(self):
        t = task(None)
        with patch.object(KiboRouteTask, "_game_lost", return_value=None), \
                patch.object(KiboRouteTask, "_restore_game") as restore:
            self.assertFalse(KiboRouteTask._recover_game(t, "新芽山谷第 2/3 段"))
        restore.assert_not_called()

    def test_lost_game_is_restarted_at_most_twice(self):
        t = task(None)
        with patch.object(KiboRouteTask, "_game_lost", return_value="游戏掉线了"), \
                patch.object(KiboRouteTask, "_restore_game") as restore:
            for _ in range(module.MAX_GAME_RECOVERY):
                self.assertTrue(KiboRouteTask._recover_game(t, "新芽山谷第 2/3 段"))
            self.assertFalse(KiboRouteTask._recover_game(t, "新芽山谷第 2/3 段"))
        self.assertEqual(restore.call_count, module.MAX_GAME_RECOVERY)
        self.assertFalse(t._transfer_pending)
        self.assertIn("不再重试", t.log_info.call_args.args[0])

    def test_failed_restart_gives_up_with_plain_words(self):
        t = task(None)
        with patch.object(KiboRouteTask, "_game_lost", return_value="游戏窗口不见了，可能崩溃或被关掉"), \
                patch.object(KiboRouteTask, "_restore_game", side_effect=RuntimeError("启动器没反应")):
            self.assertFalse(KiboRouteTask._recover_game(t, "弗利斯城邦第 1/5 段"))
        self.assertIn("请手动把游戏开到大世界", t.log_info.call_args.args[0])

    def test_segment_is_flown_again_after_a_reconnect(self):
        """落地、等传送的时候断了线，已经接回来了：这一段从头飞，不算跳过，也不用再问是不是掉线。"""
        t = task(None)
        t._full_segments = lambda region: ["a", "b", "c"]
        calls = []

        def run_segment(region, k, total, path):
            calls.append(k)
            if calls == [1, 2]:
                raise module.Rejoined("游戏掉线重连过，这一步要重来")
            return True
        optimizer = SimpleNamespace(apply=lambda r: False, start=lambda r: None, busy=lambda r: False)
        with patch.object(KiboRouteTask, "_recover_game", side_effect=AssertionError("已经接回来了")), \
                patch.object(module, "_end_transfer_window", lambda _t: None):
            self.assertTrue(KiboRouteTask._run_full(t, ["xysg"], run_segment, optimizer))
        self.assertEqual(calls, [1, 2, 2, 3])

    def test_segment_loop_reruns_the_broken_segment(self):
        t = task(None)
        t._full_segments = lambda region: ["a", "b", "c"]
        calls = []

        def run_segment(region, k, total, path):
            calls.append(k)
            if calls == [1, 2]:
                raise RuntimeError("截图失败")
            return True

        optimizer = SimpleNamespace(apply=lambda r: False, start=lambda r: None, busy=lambda r: False)
        with patch.object(KiboRouteTask, "_recover_game", side_effect=[True]) as recover, \
                patch.object(module, "_end_transfer_window", lambda _t: None):
            self.assertTrue(KiboRouteTask._run_full(t, ["xysg"], run_segment, optimizer))
        self.assertEqual(calls, [1, 2, 2, 3])
        recover.assert_called_once()
        self.assertEqual(t._skipped, [])

    def test_segment_loop_skips_as_before_when_game_is_fine(self):
        t = task(None)
        t._full_segments = lambda region: ["a", "b"]
        calls = []

        def run_segment(region, k, total, path):
            calls.append(k)
            if k == 1:
                raise RuntimeError("传送失败")
            return True

        optimizer = SimpleNamespace(apply=lambda r: False, start=lambda r: None, busy=lambda r: False)
        with patch.object(KiboRouteTask, "_recover_game", return_value=False), \
                patch.object(module, "_end_transfer_window", lambda _t: None):
            self.assertTrue(KiboRouteTask._run_full(t, ["xysg"], run_segment, optimizer))
        self.assertEqual(calls, [1, 2])
        self.assertEqual(len(t._skipped), 1)

    def test_one_bad_segment_file_does_not_end_the_run(self):
        """2026-12-22 实飞：第 4 段有两个一样的点，检查抛 ValueError，整趟在第 5 分钟停了，后面 7 段都没跑。"""
        t = task(None)
        t._full_segments = lambda region: ["a", "b"]
        calls = []

        def run_segment(region, k, total, path):
            calls.append(k)
            if k == 1:
                raise ValueError("路线含重复相邻点")
            return True

        optimizer = SimpleNamespace(apply=lambda r: False, start=lambda r: None, busy=lambda r: False)
        with patch.object(KiboRouteTask, "_recover_game", return_value=False), \
                patch.object(module, "_end_transfer_window", lambda _t: None):
            self.assertTrue(KiboRouteTask._run_full(t, ["xysg"], run_segment, optimizer))
        self.assertEqual([1, 2], calls)
        self.assertEqual(1, len(t._skipped))

    def test_each_run_may_save_itself_once_from_failed_teleports(self):
        """上一趟自救过，软件没关，这一趟又连着五次没传送成：照样先自救一次，不能当场停。"""
        from tests import test_run_summary as full

        def setup(t):
            t._transfer_recovered = True                                  # 上一趟用掉的

            def walk(*_, **__):
                t._transfer_failures = 5
                raise RuntimeError("未确认传送点面板")
            t._walk_with_transfers.side_effect = walk
        with patch.object(KiboRouteTask, "_recover_game", return_value=False):
            t, _ = full.SummaryTests().run_two_maps(setup=setup)
        said = [call.args[0] for call in t.log_info.call_args_list]
        self.assertEqual(1, sum(one.startswith("连续五次传送失败：关闭界面") for one in said), "一趟一次")

    def test_lost_detection_reads_window_and_screen_words(self):
        t = SimpleNamespace(next_frame=lambda: "frame")
        client = Mock()
        with patch("src.kibo.map_service.uses_child_session", return_value=True), \
                patch("ok.og") as og:
            og.device_manager.child_session_client.return_value = client
            client.call.return_value = {"exists": False}
            self.assertIn("窗口不见了", KiboRouteTask._game_lost(t))
            client.call.return_value = {"exists": True}
            t.ocr = lambda *a, **k: [SimpleNamespace(name="与服务器断开连接"), SimpleNamespace(name="确定")]
            self.assertEqual(KiboRouteTask._game_lost(t), "游戏掉线了")
            t.ocr = lambda *a, **k: [SimpleNamespace(name="提升高度")]
            self.assertIsNone(KiboRouteTask._game_lost(t))
        with patch("src.kibo.map_service.uses_child_session", return_value=False):
            self.assertIsNone(KiboRouteTask._game_lost(t))


if __name__ == "__main__":
    unittest.main()
