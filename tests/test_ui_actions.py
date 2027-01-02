"""界面动作：停止要停干净，没有在做的事就什么都不动。没勾风险绝不开始，也不替人打勾；用户选的路线不悄悄换掉。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.kibo import tested
from src.kibo.run_index import Run, RunIndex
from src.ui import actions, ok_patches


def make_task(enabled=False, name="KiboRouteTask"):
    task = type(name, (), {})()
    task.enabled, task.unpause = enabled, Mock()
    task.disable = Mock(side_effect=lambda: setattr(task, "enabled", False))
    return task


class StopAllTests(unittest.TestCase):
    def setUp(self):
        self.route, self.ai = make_task(), make_task(name="AIControlTask")
        self.pending = []
        self.controller = SimpleNamespace(is_task_pending=lambda task: task in self.pending,
                                          cancel_task=Mock(side_effect=lambda task: self.pending.remove(task)),
                                          cancel_start=Mock(), starting=False)
        self.executor = SimpleNamespace(onetime_tasks=[self.route, self.ai], exclusive_owner=None, release_exclusive=Mock())
        self.enterContext(patch("ok.og.executor", self.executor, create=True))
        self.enterContext(patch("ok.og.app", SimpleNamespace(start_controller=self.controller), create=True))
        self.enterContext(patch.object(ok_patches, "_ai_hold", False))

    def test_nothing_running_touches_nothing(self):
        self.assertEqual([], actions.stop_all())
        self.route.disable.assert_not_called()
        self.route.unpause.assert_not_called()
        self.controller.cancel_start.assert_not_called()
        self.executor.release_exclusive.assert_not_called()

    def test_running_task_stops_and_the_others_stay(self):
        self.route.enabled = True
        self.assertEqual([self.route], actions.stop_all())
        self.assertFalse(self.route.enabled)
        self.ai.disable.assert_not_called()
        self.assertFalse(ok_patches._ai_hold)

    def test_task_waiting_for_the_game_is_dropped(self):
        self.pending.append(self.route)
        self.assertEqual([self.route], actions.stop_all())
        self.controller.cancel_task.assert_called_once_with(self.route)

    def test_a_chore_is_told_to_halt(self):
        """作业（看一遍家园这些）借的是通道，停止键照样停它。做完的那件不去碰。"""
        self.ai.enabled, self.ai.errand = True, SimpleNamespace(halt=False, report=None)
        self.assertEqual([self.ai], actions.stop_all())
        self.assertTrue(self.ai.errand.halt)
        self.ai.errand = SimpleNamespace(halt=False, report=object())
        actions.stop_all()
        self.assertFalse(self.ai.errand.halt)

    def test_launch_without_a_task_is_cancelled(self):
        self.controller.starting = True
        actions.stop_all()
        self.controller.cancel_start.assert_called_once_with()

    def test_another_program_holding_the_game_is_let_go(self):
        self.executor.exclusive_owner = "mcp:别的程序"
        actions.stop_all()
        self.executor.release_exclusive.assert_called_once_with("mcp:别的程序")

    def test_ai_channel_does_not_reopen_by_itself_after_stop(self):
        """停止键按下去，AI 通道几秒后又自己打开、接着操作，那就等于没停。"""
        self.ai.enabled = True
        actions.stop_all()
        self.assertTrue(ok_patches._ai_hold)

    def test_a_look_in_the_middle_of_stopping_does_not_undo_it(self):
        """看着通道的那条线隔几秒看一眼。正好停到一半、通道还开着的时候看，不能当成有人亲手打开了。"""
        self.executor.get_task_by_class_name = lambda _name: self.ai
        for stop in (actions.stop_all, actions.close_channel):
            with self.subTest(stop.__name__):
                self.ai.enabled, self.executor.current_task = True, self.ai
                self.ai.disable = lambda: (ok_patches._ai_waits(self.executor, self.ai), setattr(self.ai, "enabled", False))
                stop()
                self.assertFalse(self.ai.enabled)
                self.assertTrue(ok_patches._ai_hold)

    def test_remembers_when_it_was_pressed(self):
        """状态机靠它分清是人停的还是自己停的。没有东西可停也要记。"""
        with patch.object(actions, "_run", actions._Run()), patch.object(actions, "_now", lambda: 12.):
            self.assertIsNone(actions.stopped_at())
            actions.stop_all()
            self.assertEqual(12., actions.stopped_at())

    def test_before_the_window_is_ready(self):
        with patch("ok.og.executor", None, create=True):
            self.assertEqual([], actions.stop_all())


    def test_closing_the_channel_leaves_the_run_alone(self):
        """状态条上「接口开着」点一下只关接口。正在跑的图不能跟着停，接口也不能几秒后又自己打开。"""
        self.executor.get_task_by_class_name = lambda name: self.ai if name == "AIControlTask" else self.route
        self.route.enabled = self.ai.enabled = True
        actions.close_channel()
        self.assertEqual((True, False), (self.route.enabled, self.ai.enabled))
        self.assertTrue(ok_patches._ai_hold)

    def test_taking_back_paid_content_also_reaches_the_open_channel(self):
        """接口打开时抄了一份「允许」，只改设置的话，正开着的这次还能花钱。"""
        from src.tasks import AIControlTask
        self.assertEqual(AIControlTask.PAID, actions.PAID)
        self.executor.get_task_by_class_name = lambda _name: self.ai
        self.ai.config, self.ai.allow_paid = {actions.PAID: True}, True
        actions.forbid_paid()
        self.assertEqual((False, False), (self.ai.config[actions.PAID], self.ai.allow_paid))


class KeeperTests(unittest.TestCase):
    """AI 通道自动打开：按过停止以后不再自己打开，手动打开过一次再恢复。"""

    def test_hold_until_opened_by_hand(self):
        with patch.object(ok_patches, "_ai_hold", True):
            ai = SimpleNamespace(enabled=False)
            self.assertTrue(ok_patches._ai_held(ai))
            ai.enabled = True
            self.assertFalse(ok_patches._ai_held(ai))
            ai.enabled = False
            self.assertFalse(ok_patches._ai_held(ai))


class Running(unittest.TestCase):
    """开始和接着跑共用的假软件。时间自己拨，不真的等。"""

    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))    # 假游戏用核对过的版本
        self.app = QApplication.instance() or QApplication([])
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.task = make_task()
        self.task.running, self.task.paused, self.task.info = False, False, {}
        self.task.config = {actions.RISK: True, actions.SOURCE: "整图全覆盖", actions.MAP: "两图都跑", actions.FIRST: 4}
        self.executor = SimpleNamespace(onetime_tasks=[self.task], exclusive_owner=None, release_exclusive=Mock(), paused=False,
                                        get_task_by_class_name=lambda name: self.task if name == "KiboRouteTask" else None)
        self.back, self.now, self.key, self.key_ok = True, 1000., "F9", True
        bar = SimpleNamespace(hotkey=lambda: self.key)
        self.start_task, self.watch = Mock(side_effect=self.launch), Mock()
        self.enterContext(patch("ok.og.executor", self.executor, create=True))
        self.enterContext(patch("ok.og.app", SimpleNamespace(start_controller=None), create=True))
        self.enterContext(patch("ok.og.device_manager", SimpleNamespace(uses_child_session=lambda: self.back), create=True))
        self.enterContext(patch("ok.og.main_window", SimpleNamespace(run_bar=bar), create=True))
        self.enterContext(patch("ok.ui.qt.tasks.tasks_page.start_task", self.start_task))
        self.enterContext(patch("src.kibo.watch.shared", lambda: self.watch))
        self.enterContext(patch.object(actions, "_now", lambda: self.now))
        self.enterContext(patch.object(actions, "RESTORE", folder / "restore_map.json"))
        self.enterContext(patch.object(actions, "_run", actions._Run()))
        self.index = RunIndex(folder)
        self.enterContext(patch.object(actions, "run_index", lambda: self.index))
        self.enterContext(patch.object(tested, "_notes", tested.Notes(folder / "tested.json")))
        tested.notes().check("")                               # 游戏里的三样自己对过了。没对过的见 test_tested_panel.py
        self.bar = bar
        self.addCleanup(actions._stop_timer)

    def launch(self, task, _parent):
        self.used, self.order = dict(task.config), getattr(task, "map_order", None)
        task.enabled = True

    def step(self, seconds):
        """拨快时间，叫一声定时器。"""
        self.now += seconds
        actions._tick()


class PauseTests(Running):
    def test_only_a_run_that_lets_go_of_the_keys_can_pause(self):
        """暂停时要是还按着方向键，人会一直往前走。"""
        self.task.pause = Mock()
        actions.pause_run()
        self.task.enabled = True
        actions.pause_run()
        self.task.pause.assert_not_called()
        self.task.KEYS_UP_ON_PAUSE = True
        actions.pause_run()
        self.task.paused = True
        actions.pause_run()
        self.task.pause.assert_called_once_with()


class PauseKeyTests(Running):
    """按一下暂停键。返回的是要跟他说的那句，照做了、没在跑的是空的。"""

    def setUp(self):
        super().setUp()
        self.task.KEYS_UP_ON_PAUSE, self.executor.current_task = True, self.task
        self.task.pause = Mock(side_effect=lambda: setattr(self.task, "paused", True))
        self.task.unpause = Mock(side_effect=lambda: setattr(self.task, "paused", False))
        self.now += 100

    def tap(self, after=5.):
        self.now += after
        return actions.press_pause()

    def run_it(self, **more):
        self.task.enabled = self.task.running = True
        for key, value in (dict(_entered=True) | more).items():
            setattr(self.task, key, value)

    def test_nothing_running_nothing_happens(self):
        """绝不能误开一趟。"""
        self.assertEqual(["", ""], [self.tap(), self.tap()])
        self.start_task.assert_not_called()
        self.task.pause.assert_not_called()
        self.assertEqual(0, actions.counting())
        self.executor.get_task_by_class_name = lambda _name: None
        self.assertEqual("", self.tap(), "软件还没准备好")

    def test_pause_then_go_on(self):
        self.run_it()
        self.assertEqual(("", True), (self.tap(), self.task.paused))
        self.assertEqual(("", False), (self.tap(), self.task.paused))
        self.start_task.assert_not_called()

    def test_my_own_desktop_counts_first(self):
        self.back = False
        self.run_it()
        self.tap()
        self.assertEqual(("", True, actions.COUNT_S), (self.tap(), self.task.paused, actions.counting()))
        self.step(actions.COUNT_S)
        self.assertFalse(self.task.paused)

    def test_pressed_again_while_counting(self):
        """数到一半又按：不数了，还停着。"""
        self.back = False
        self.run_it()
        self.tap()
        self.tap()
        self.assertIn("还停着", self.tap(1))
        self.assertEqual((0, True), (actions.counting(), self.task.paused))
        self.step(9)
        self.assertTrue(self.task.paused)

    def test_pressed_while_counting_to_start(self):
        self.back = False
        self.assertEqual("", actions.start_run())
        self.assertIn("没有开始", self.tap(1))
        self.step(9)
        self.start_task.assert_not_called()

    def test_quick_taps_are_one(self):
        self.run_it()
        self.tap()
        for _ in range(8):                                     # 一直连着点，不会来回闪
            self.assertEqual("", self.tap(.3))
        self.assertTrue(self.task.paused)
        self.task.pause.assert_called_once_with()
        self.task.unpause.assert_not_called()
        self.tap(1)
        self.assertFalse(self.task.paused)

    def test_opening_the_game_cannot_be_paused(self):
        """在后台打开游戏那几分钟，任务不看暂停。先记着，进去了就停；要说清楚，不能装作已经停了。"""
        self.run_it(_entered=False)
        said = self.tap()
        self.assertRegex(said, "停不下来.*进去以后就停.*F9")
        self.assertTrue(self.task.paused, "任务自己记着，进到大世界头一次看就停")
        self.assertRegex(self.tap(), "不停了")
        self.assertFalse(self.task.paused)

    def test_opening_again_after_a_drop(self):
        self.run_it(info={"跑图状态": "游戏掉线，正在重开游戏"})
        self.assertIn("停不下来", self.tap())
        self.assertTrue(self.task.paused)

    def test_on_my_own_desktop_loading_can_be_paused(self):
        """自己的桌面上等加载，任务是听暂停的。"""
        self.back = False
        self.run_it(_entered=False)
        self.assertEqual(("", True), (self.tap(), self.task.paused))

    def test_waiting_in_line(self):
        """还排着队等游戏打开：任务还没开始，框架不让暂停。轮到它了马上停。"""
        waits = [True]
        with patch("ok.og.app", SimpleNamespace(start_controller=SimpleNamespace(is_task_pending=lambda _task: waits[0], starting=True)), create=True):
            self.executor.current_task = None
            self.assertIn("停不下来", self.tap())
            self.assertTrue(actions.holding())
            self.step(1)
            self.task.pause.assert_not_called()
            self.assertIn("不停了", self.tap())
            self.assertFalse(actions.holding())
            self.tap()
            waits[0], self.executor.current_task = False, self.task
            self.run_it(_entered=False)
            self.step(1)
            self.task.pause.assert_called_once_with()
            self.assertFalse(actions.holding())

    def test_waiting_in_line_and_never_came(self):
        waits = [True]
        with patch("ok.og.app", SimpleNamespace(start_controller=SimpleNamespace(is_task_pending=lambda _task: waits[0], starting=True)), create=True):
            self.executor.current_task = None
            self.tap()
            waits[0] = False
            self.step(9)
        self.assertFalse(actions.holding(), "没等到，那一下就不算数了，不能留给下一趟")

    def test_stopping_takes_it_back(self):
        with patch("ok.og.app", SimpleNamespace(start_controller=SimpleNamespace(is_task_pending=lambda _task: True, starting=True, cancel_task=Mock())), create=True), \
                patch("ok.ui.qt.tasks.tasks_page.stop_task"):
            self.executor.current_task = None
            self.tap()
            actions.stop_all()
        self.assertFalse(actions.holding())

    def hunt(self, phase="fight", **more):
        loop = SimpleNamespace(phase=phase, held=False, waiting=False, question=None, _answer=None, port=SimpleNamespace(order=None), stop=Mock(), reply=Mock())
        vars(loop).update(more)
        self.run_it(hunt=loop)
        return loop

    def test_hunting(self):
        self.hunt()
        self.assertEqual(("", True), (self.tap(), self.task.paused))
        self.assertEqual(("", False), (self.tap(), self.task.paused))

    def test_hunting_is_asking(self):
        """停着等他选一个：按一下等于替他选了，会选错。"""
        loop = self.hunt("ask", question=SimpleNamespace(key="yours", text="抓到了没有", options=("抓到了", "没抓到")))
        self.assertIn("等你选一个", self.tap())
        self.assertFalse(self.task.paused)
        loop.reply.assert_not_called()

    def test_hunting_is_wrapping_up(self):
        """这时停手，世界等级就留在低的那一档。"""
        for phase in ("clean", "fight"):
            self.hunt(phase, held=phase == "fight")
            self.assertRegex(self.tap(), "收尾.*停不下来")
            self.assertFalse(self.task.paused)

    def test_hunting_waits_for_a_hand(self):
        """它自己停下来等人帮一下，弄好了按一下就接着打，和点「弄好了，接着打」一样。"""
        self.hunt("paused", held=True, waiting=True)
        self.task.paused = True
        self.assertEqual(("", False), (self.tap(), self.task.paused))

    def test_only_measuring(self):
        self.run_it()
        self.task.config["仅校准转向"] = True
        self.assertRegex(self.tap(), "量.*停不下来")
        self.assertFalse(self.task.paused)

    def errand(self, **more):
        ai = make_task("AIControlTask")
        vars(ai).update(dict(name="AI 操控通道", enabled=True, errand=SimpleNamespace(title="看一遍家园", report=None)) | more)
        self.executor.onetime_tasks.append(ai)
        self.executor.get_task_by_class_name = lambda name: self.task if name == "KiboRouteTask" else ai
        return ai

    def test_errands_cannot_be_paused(self):
        ai = self.errand()
        self.assertRegex(self.tap(), "看一遍家园.*停不下来.*做完就停.*F9")
        ai.errand.report = object()
        self.assertEqual("", self.tap(), "做完了，接口空开着，不算在做事")

    def test_others_cannot_be_paused(self):
        other = make_task("RecordRouteTask")
        other.name, other.enabled = "录制我的路线", True
        self.executor.onetime_tasks.append(other)
        self.assertRegex(self.tap(), "录制我的路线.*停不下来")

    def test_without_a_stop_key_it_names_the_button(self):
        self.key = ""
        self.errand()
        said = self.tap()
        self.assertIn("点「停止」", said)
        self.assertNotIn("按 ", said)

    def test_stopped_by_the_framework_because_the_window_shrank(self):
        """他最小化了游戏，框架停着：按暂停是要它回来以后也别接着跑。旧界面运行栏停的整个软件，按一下是接着跑。"""
        self.back = False
        self.run_it(_child=None, _frame_paused=1.)
        self.executor.paused = True
        self.assertEqual("", self.tap())
        self.task.pause.assert_called_once_with()
        self.task.paused, self.task._frame_paused, self.back = False, None, True
        self.assertEqual("", self.tap())
        self.task.unpause.assert_called_once_with()

    def test_another_program_has_it(self):
        self.executor.exclusive_owner = "别的"
        self.assertRegex(self.tap(), "别的程序.*停不下来")

    def test_a_task_that_keeps_the_keys_down(self):
        self.run_it(KEYS_UP_ON_PAUSE=False)
        self.assertIn("停不下来", self.tap())
        self.task.pause.assert_not_called()

    def test_the_framework_refuses(self):
        self.run_it()
        self.task.pause.side_effect = Exception("Can only pause current task")
        with self.assertLogs("src.ui.actions", "ERROR"):
            self.assertIn("停不下来", self.tap())


class StartTests(Running):
    def test_refusal_while_confirming_cannot_replace_the_active_plan(self):
        prepare = Mock()
        with patch("src.ui.guard11_ui.permit", return_value=True), patch.object(actions, "_refusal", side_effect=("", "busy")), \
                patch.object(actions, "_take_back") as take_back:
            self.assertEqual("busy", actions._start(None, 1, prepare=prepare, ticket="reserved"))
        prepare.assert_not_called()
        self.start_task.assert_not_called()
        take_back.assert_called_once_with("reserved", "")

    def test_version_and_pause_refusals_reach_every_caller(self):
        from src.kibo.channel import orders
        from src.ui import egg_layer, line_layer
        for reason, word in (("guard11", "版本"), ("guard11_pause", "暂停")):
            for table in (egg_layer.REFUSED, line_layer.REFUSED):
                self.assertIn(word, table[reason][0])
            self.assertIn(word, orders.WHY[reason])

    def test_timed_and_resumed_starts_cannot_ask_even_without_borrowed_settings(self):
        with patch("src.ui.guard11_ui._ask", return_value=False) as ask, patch("src.kibo.guard11.current", return_value=("zh-CN", None)):
            for also in ({}, {actions.MAP: "两图都跑"}):
                with actions.lending(also, auto=True):
                    self.assertEqual("guard11", actions._start(object(), 1, {actions.SOURCE: actions.HUNT}))
            ask.assert_not_called()
            self.start_task.assert_not_called()

    def test_starts_from_the_first_part(self):
        """以前改过「从第几段开始」，忘了改回来就会少跑几段。"""
        self.assertEqual("", actions.start_run())
        self.start_task.assert_called_once()
        self.assertEqual(1, self.used[actions.FIRST])
        self.watch.stop.assert_called_once_with(handover=True)

    def test_without_the_tick_nothing_starts_and_nobody_ticks_it(self):
        for value in (False, None, "true", 1):
            self.task.config[actions.RISK] = value
            self.assertEqual("risk", actions.start_run())
            self.assertEqual("risk", actions.resume_run(2))
            self.assertEqual(value, self.task.config[actions.RISK])
        self.start_task.assert_not_called()

    def test_what_the_last_run_said_is_gone_before_this_one_starts(self):
        """框架要等游戏连上才清。这一趟没等到就停了的话，上一趟的「到了甲地」会被当成它的结果。"""
        self.task.went, self.task.info = (True, "跑完了：到了甲地。"), {"跑图状态": "跑完了", "进度": "第 3/7 段"}
        self.start_task.side_effect = lambda task, _parent: self.assertEqual((None, {}), (task.went, task.info))
        actions.start_run()
        self.start_task.assert_called_once()

    def test_the_chosen_route_is_not_swapped(self):
        self.task.config[actions.SOURCE] = "路线文件"
        actions.start_run()
        self.assertEqual(("路线文件", "两图都跑"), (self.used[actions.SOURCE], self.used[actions.MAP]))

    def test_second_press_right_after_does_not_count(self):
        """连点两下：第一下开始，第二下不能变成停止。停止键不受影响。"""
        actions.press(SimpleNamespace(do="start_run", arg=None))
        self.assertEqual("soon", actions.press(SimpleNamespace(do="stop_all", arg=None)))
        self.assertTrue(self.task.enabled)
        self.assertEqual([self.task], actions.stop_all())
        self.now += 1
        self.assertEqual("", actions.press(SimpleNamespace(do="start_run", arg=None)))
        self.now += 1
        self.assertEqual("", actions.press(SimpleNamespace(do="stop_all", arg=None)))
        self.assertFalse(self.task.enabled)

    def test_buttons_for_the_window_are_left_to_it(self):
        self.assertIsNone(actions.press(SimpleNamespace(do="go_game", arg=None)))

    def test_already_running_is_left_alone(self):
        for how in ("enabled", "running"):
            setattr(self.task, how, True)
            self.assertEqual("busy", actions.start_run())
            setattr(self.task, how, False)
        self.executor.exclusive_owner = "mcp:x"
        self.assertEqual("owner", actions.start_run())
        self.start_task.assert_not_called()

    def test_a_new_version_on_its_way_comes_first(self):
        """下载好了软件自己就重开，不等谁收尾：打奇波打到一半被掐断的话，世界等级就留在低的那一档了。只是在查有没有新版的不拦。"""
        for hidden, want in ((True, "update"), (False, "")):
            card = SimpleNamespace(_busy=True, check_progress=SimpleNamespace(isHidden=lambda: hidden))
            with self.subTest(hidden=hidden), patch("ok.og.main_window", SimpleNamespace(run_bar=None, about_tab=SimpleNamespace(update_card=card)), create=True):
                self.assertEqual(want, actions.start_run())

    def test_before_the_software_is_ready(self):
        with patch("ok.og.executor", None, create=True):
            self.assertEqual("none", actions.start_run())
            self.assertEqual("none", actions.resume_run(2))

    def test_everything_open_is_locked_first(self):
        """窗口登记进来的：自动锁上「调整界面」。登记的那个坏了也不能拦着开始。"""
        lock = Mock()
        with patch.object(actions, "before_start", [Mock(side_effect=RuntimeError), lock]), self.assertLogs("src.ui.actions", "ERROR"):
            actions.start_run()
        lock.assert_called_once_with()
        self.start_task.assert_called_once()


class CardTests(Running):
    """路上会去抓特殊奇波的：没看过用卡的清单就不开始；点过头的凭证交给任务，没开始成就收回。"""

    def setUp(self):
        super().setUp()
        from src.kibo import capture_plan
        self.plan = capture_plan
        self.task.config.update({"发现后": "记录并去抓", actions.FOLLOW: True, actions.CLIMB: True})
        self.enterContext(patch.dict(capture_plan._tickets, clear=True))
        self.enterContext(patch.object(actions.catch_skips, "READY", True))

    def test_nothing_asked_while_it_is_not_ready(self):
        """没在游戏里试过以前：就算设置里存着「去抓」，也当成只记下来，不问用卡，也不说为什么抓不了。"""
        with patch.object(actions.catch_skips, "READY", False):
            self.assertEqual((False, ""), (actions.wants_cards(self.task), actions.why_no_catch(self.task)))
            self.assertEqual("", actions.start_run())
        self.assertEqual("", self.task.cards)

    def ticket(self):
        return self.plan.agree(self.plan.Offer("路上碰到的", (), ("1000001",), 3, 10, (None,)))

    def kept(self, ticket):
        return ticket in self.plan._tickets

    def last(self, **more):
        ResumeTests.last(self, **more)

    def test_asks_before_anything_starts(self):
        self.last()
        for act in (actions.start_run, lambda: actions.resume_run(2), lambda: actions.press(SimpleNamespace(do="start_run", arg=None)),
                    lambda: actions.press(SimpleNamespace(do="resume_run", arg=2))):
            self.assertEqual("cards", act())
        self.start_task.assert_not_called()
        self.assertFalse(actions.just_started(), "没开始，紧接着点「同意」不能被当成连点")

    def test_not_asked_when_it_will_not_catch(self):
        """没选去抓的一句都不问。选了、可这一趟抓不了的照样开始，只是没有凭证。"""
        for change, why in (({"发现后": "记录并继续"}, ""), ({"发现后": "记录并停止"}, ""), ({actions.SOURCE: "路线文件"}, "start.note_route"), ({actions.FOLLOW: False}, "start.note_low"),
                            ({actions.CLIMB: False}, "start.note_low")):
            with self.subTest(change), patch.dict(self.task.config, change):
                self.assertEqual((False, why), (actions.wants_cards(self.task), actions.why_no_catch(self.task)))
                self.assertEqual("", actions.start_run())
                self.assertEqual("", self.task.cards)
            self.task.enabled = False
            self.now += 60
        for self.back in (False, True):
            self.assertEqual((True, ""), (actions.wants_cards(self.task), actions.why_no_catch(self.task)), "两种桌面都会去抓")
        self.assertEqual((False, ""), (actions.wants_cards(None), actions.why_no_catch(None)))

    def test_other_troubles_come_first(self):
        self.task.config[actions.RISK] = False
        self.assertEqual("risk", actions.start_run())
        self.assertEqual("day", (self.task.config.update({actions.RISK: True}), actions.resume_run(2))[1])

    def test_the_yes_goes_with_the_run(self):
        ticket = self.ticket()
        self.start_task.side_effect = lambda task, parent: (self.assertEqual(ticket, task.cards), self.launch(task, parent))
        self.assertEqual("", actions.start_run(ticket=ticket))
        self.start_task.assert_called_once()
        self.assertTrue(self.kept(ticket))

    def test_just_record_starts_without_one(self):
        self.last()
        self.task.cards = "上一回剩下的"
        self.assertEqual("", actions.press(SimpleNamespace(do="resume_run", arg=2), ticket=""))
        self.assertEqual("", self.task.cards)

    def test_everything_else_starts_without_one(self):
        from src.kibo import consent, goto
        with patch.object(consent, "given", return_value=True), patch.object(goto, "write_order"), \
                patch("src.tasks.hunt_hands.read_order", create=True):
            for go in (lambda: actions.fly_map("新芽山谷"), lambda: actions.fly_line("线.json"), lambda: actions.fetch_eggs("新芽山谷"), actions.hunt, lambda: actions.go_to(None)):
                self.task.cards = "上一回剩下的"
                self.assertEqual("", go())
                self.assertEqual("", self.task.cards, "没有人看过清单的，一张都不许投")
                self.task.enabled = False
                self.now += 60

    def test_did_not_start_so_the_yes_is_taken_back(self):
        for spoil, why, act in ((lambda: self.task.config.update({actions.RISK: False}), "risk", actions.start_run), (lambda: setattr(self.task, "enabled", True), "busy", actions.start_run),
                                (lambda: setattr(actions._run, "started_at", self.now), "soon", actions.start_run),
                                (lambda: setattr(actions._run, "started_at", self.now), "soon", lambda ticket: actions.press(SimpleNamespace(do="start_run", arg=None), ticket=ticket)),
                                (lambda: None, "day", lambda ticket: actions.resume_run(3, ticket=ticket))):
            ticket = self.ticket()
            spoil()
            self.assertEqual(why, act(ticket=ticket))
            self.assertFalse(self.kept(ticket), why)
            self.task.enabled, self.task.config[actions.RISK], actions._run.started_at = False, True, float("-inf")

    def test_called_off_while_counting(self):
        """用自己的桌面要先数几秒。数着的时候反悔了、开始不了了，带着的凭证都收回。"""
        self.back = False
        for undo in (actions.cancel_count, actions.stop_all, lambda: (self.task.config.update({actions.RISK: False}), self.step(6))):
            self.task.config[actions.RISK] = True
            ticket = self.ticket()
            self.assertEqual("", actions.start_run(ticket=ticket))
            undo()
            self.assertFalse(self.kept(ticket))
            self.now += 60
        self.task.config[actions.RISK] = True
        ticket = self.ticket()
        actions.start_run(ticket=ticket)
        self.step(6)
        self.assertEqual((ticket, True), (self.task.cards, self.kept(ticket)), "数完了就带着走")

    def test_stopped_while_the_game_was_opening(self):
        ticket = self.ticket()
        actions.start_run(ticket=ticket)
        actions.stop_all()
        self.assertEqual(("", False), (self.task.cards, self.kept(ticket)))

    def test_turned_away_at_the_first_run_note(self):
        """第一次运行的说明框里点了取消：没跑起来，点过的头不能留给半小时里从别处开始的那一趟。框还开着的时候不许收。"""
        ticket = self.ticket()

        def cancel(task, _parent):
            actions.take_back_unused()                      # 框开着，外面的定时器照样在走
            self.assertEqual((ticket, True), (task.cards, self.kept(ticket)))
        self.start_task.side_effect = cancel
        actions.start_run(ticket=ticket)
        self.assertEqual(("", False), (self.task.cards, self.kept(ticket)))

    def test_the_game_did_not_open(self):
        """排着队等游戏打开的先留着；没打开成，下一眼就收回。"""
        ticket, pending = self.ticket(), []
        controller = SimpleNamespace(is_task_pending=lambda task: task in pending, starting=False)
        self.enterContext(patch("ok.og.app", SimpleNamespace(start_controller=controller), create=True))
        self.start_task.side_effect = lambda task, _parent: pending.append(task)
        actions.start_run(ticket=ticket)
        actions.take_back_unused()
        self.assertTrue(self.kept(ticket))
        pending.clear()
        controller.starting = True
        actions.take_back_unused()
        self.assertTrue(self.kept(ticket), "正从排队换成开跑的那一下，两边都不算")
        controller.starting = False
        actions.take_back_unused()
        self.assertEqual(("", False), (self.task.cards, self.kept(ticket)))
        actions.take_back_unused()

    def test_running_keeps_it(self):
        ticket = self.ticket()
        actions.start_run(ticket=ticket)
        actions.take_back_unused()
        self.assertEqual((ticket, True), (self.task.cards, self.kept(ticket)))

    def test_paused_run_is_not_asked_again(self):
        self.task.enabled = self.task.running = self.task.paused = True
        self.assertEqual("", actions.resume_run())
        self.task.unpause.assert_called_once_with()

    def test_borrowed_settings_go_back_before_asking(self):
        """刚飞完一条画的线，设置还没还：问的是用户自己选的路线，不是借来的。"""
        actions.fly_line("线.json")
        self.task.enabled = False
        self.now += 60
        self.assertEqual("cards", actions.start_run())
        self.assertEqual("整图全覆盖", self.task.config[actions.SOURCE])


class CountTests(Running):
    """用我现在的桌面跑：先数 5 秒，让人把手拿开，也留个反悔的机会。"""

    def setUp(self):
        super().setUp()
        self.back = False

    def test_counts_five_then_starts(self):
        self.assertEqual("", actions.start_run())
        self.assertEqual(5, actions.counting())
        self.step(3.2)
        self.assertEqual(2, actions.counting())
        self.start_task.assert_not_called()
        self.assertEqual(4, self.task.config[actions.FIRST])          # 还没开始，设置一个都不动
        self.step(1.9)
        self.start_task.assert_called_once()
        self.assertEqual((0, 1), (actions.counting(), self.used[actions.FIRST]))

    def test_the_real_clock_drives_it(self):
        """不替定时器做事，让它自己走一遍。"""
        import time
        with patch.object(actions, "_now", time.monotonic), patch.object(actions, "COUNT_S", .15):
            actions.start_run()
            until = time.monotonic() + 3
            while not self.start_task.called and time.monotonic() < until:
                self.app.processEvents()
        self.start_task.assert_called_once()
        self.assertFalse(actions._run.timer.isActive())

    def test_can_be_called_off(self):
        actions.start_run()
        self.now += 2
        self.assertEqual("", actions.press(SimpleNamespace(do="cancel_count", arg=None)))
        self.step(10)
        self.assertEqual(0, actions.counting())
        self.start_task.assert_not_called()

    def test_stop_key_calls_it_off(self):
        actions.start_run()
        actions.stop_all()
        self.step(10)
        self.start_task.assert_not_called()

    def test_needs_a_stop_key_that_works(self):
        self.key = ""
        self.assertEqual("hotkey", actions.start_run())
        self.key, self.bar._kibo_hotkey_ok = "F9", False
        self.assertEqual("hotkey", actions.start_run())
        self.bar._kibo_hotkey_ok = True
        self.assertEqual("", actions.start_run())
        self.back = True
        self.key = ""
        self.now += 60
        actions.cancel_count()
        self.assertEqual("", actions.start_run())                     # 在后台跑不占鼠标键盘，没有停止键也能点「停止」

    def test_list_paused_while_counting(self):
        with actions.lending({actions.EGGS_AFTER: False}, auto=True):
            self.assertEqual("", actions.start_run())
        with patch("src.kibo.pause_notice.blocked", side_effect=lambda *features: "lists" in features):
            self.step(6)
        self.start_task.assert_not_called()

    def test_tick_taken_back_while_counting(self):
        actions.start_run()
        self.task.config[actions.RISK] = False
        self.step(6)
        self.start_task.assert_not_called()
        self.assertEqual(0, actions.counting())


class ResumeTests(Running):
    def last(self, **more):
        from src.kibo.records import BEIJING
        from src.kibo.run_index import TIME, day_of
        from datetime import datetime
        now = datetime.now(BEIJING)
        self.index.append(Run(**{**dict(id="a", day=day_of(now), start=now.strftime(TIME), end=now.strftime(TIME), choice="两图都跑", regions=("xysg",),
                                        seg=2, total=3, ended="stopped"), **more}))

    def test_an_old_number_on_the_button_starts_at_the_top(self):
        """换新线以前停下的，索引说从第 1 段；按钮上还留着老段号的，也从头。"""
        self.last(seg=1)
        self.assertEqual("", actions.resume_run(5))
        self.assertEqual(1, self.used[actions.FIRST])

    def test_from_the_part_it_stopped_at(self):
        self.last()
        self.assertEqual("", actions.resume_run(2))
        self.assertEqual((2, "两图都跑"), (self.used[actions.FIRST], self.used[actions.MAP]))        # 第二张还没跑，选的还是两张

    def test_only_on_the_same_game_day(self):
        self.last(day="2020-01-01", start="2020-01-01 08:00:00", end="2020-01-01 09:00:00")
        self.assertEqual("day", actions.resume_run(2))
        self.start_task.assert_not_called()

    def test_flown_past_four_in_the_morning_can_go_on(self):
        """昨天 3 点 50 开始、今天 4 点 10 被月卡画面挡住：「关掉了，接着跑」要管用。"""
        self.last(day="2020-01-01", start="2020-01-01 08:00:00")
        self.assertEqual("", actions.resume_run(2))

    def test_stopped_in_the_second_map(self):
        """段号只对第一张要跑的图起作用，所以先借成只跑第二张。用户选的要还回去。"""
        self.last(regions=("xysg", "fls"), seg=3, total=5)
        actions.resume_run(3)
        self.assertEqual((3, "弗利斯城邦"), (self.used[actions.FIRST], self.used[actions.MAP]))
        self.step(1)
        self.assertEqual("弗利斯城邦", self.task.config[actions.MAP])          # 任务还在开游戏，没读到设置
        self.task.info["进度"] = "弗利斯城邦 第 3/5 段 · 点 1/40"
        self.step(1)
        self.assertEqual("两图都跑", self.task.config[actions.MAP])
        self.assertFalse(actions.RESTORE.exists())

    def test_only_the_second_map_was_flown(self):
        """上一趟只跑了第二张（接着跑时借成的），第一张今天飞齐过了：接着跑的还是第二张。不借的话，会拿它的段号去飞第一张。"""
        self.last(id="0", ended="done", choice="新芽山谷", seg=3)
        self.last(choice="弗利斯城邦", regions=("fls",), seg=3, total=5)
        actions.resume_run(3)
        self.assertEqual((3, "弗利斯城邦"), (self.used[actions.FIRST], self.used[actions.MAP]))
        self.assertEqual((), self.order)

    def test_the_map_not_flown_yet_comes_after(self):
        """玩家（1.1.2）：两张都跑，人在弗利斯，所以先跑弗利斯；中途停过再接着跑，以前借成只跑弗利斯，新芽山谷一段没跑就说跑完了。"""
        for more in ({}, dict(choice=""), dict(choice="弗利斯城邦")):          # 日志里补出来的那种不知道选的是哪张；自己只选了弗利斯、后来换成两张都跑的
            with self.subTest(more):
                self.last(**{**dict(regions=("fls",), seg=3, total=5), **more})
                actions.resume_run(3)
                self.assertEqual((3, "两图都跑", ("fls", "xysg")), (self.used[actions.FIRST], self.used[actions.MAP], self.order))
                self.assertFalse(actions.RESTORE.exists())
                self.task.enabled, self.now = False, self.now + 60

    def test_the_order_does_not_depend_on_where_he_stands(self):
        """停在新芽山谷第 2 段以后自己走去了弗利斯：段号还是新芽山谷的。"""
        self.last()
        actions.resume_run(2)
        self.assertEqual(("xysg", "fls"), self.order)
        self.task.enabled, self.now = False, self.now + 60
        actions.start_run()
        self.assertEqual((), self.order, "从头跑的由任务自己排")

    def test_the_map_already_chosen_is_not_borrowed(self):
        self.task.config[actions.MAP] = "弗利斯城邦"
        self.last(choice="两图都跑", regions=("xysg", "fls"), seg=3, total=5)
        actions.resume_run(3)
        self.assertEqual((3, "弗利斯城邦"), (self.used[actions.FIRST], self.used[actions.MAP]))
        self.assertFalse(actions.RESTORE.exists())

    def test_old_progress_is_not_a_sign(self):
        """排队等游戏的时候，上一趟的进度还留着没清。"""
        self.last(regions=("xysg", "fls"), seg=3)
        self.task.info["进度"] = "弗利斯城邦 第 3/5 段 · 点 7/40"
        self.start_task.side_effect = lambda task, _parent: setattr(task, "running", True)
        actions.resume_run(3)
        self.step(1)
        self.assertEqual("弗利斯城邦", self.task.config[actions.MAP])
        self.task.enabled = True                                        # 框架先标成开着，下一行才清旧进度
        self.step(1)
        self.assertEqual("弗利斯城邦", self.task.config[actions.MAP])
        for progress in ("", "弗利斯城邦 第 3/5 段 · 点 1/40"):
            self.task.info["进度"] = progress
            self.step(1)
        self.assertEqual("两图都跑", self.task.config[actions.MAP])

    def test_gives_the_map_back_when_the_run_never_got_going(self):
        self.last(regions=("xysg", "fls"), seg=3)
        actions.resume_run(3)
        self.task.enabled = False
        self.step(1)
        self.assertEqual("两图都跑", self.task.config[actions.MAP])

    def test_gives_the_map_back_after_a_crash(self):
        self.last(regions=("xysg", "fls"), seg=3)
        actions.resume_run(3)
        with patch.object(actions, "_run", actions._Run()):             # 软件没了，重新打开
            self.task.enabled = False
            actions.restore_map()
        self.assertEqual("两图都跑", self.task.config[actions.MAP])
        actions.restore_map()                                           # 没有要还的就什么都不动
        self.assertEqual("两图都跑", self.task.config[actions.MAP])

    def test_the_planned_switch_never_stays_on(self):
        """「只飞今天没看过的」「只去看没看清的」只有借着的时候才是真。要还的没写下来、软件又没了，下次打开也要关掉：界面上看不到它。后一项留着，以后每一趟整图一段都不飞。"""
        for key in (actions.LEFT, actions.LOOKS):
            with self.subTest(key):
                self.task.config[key] = True
                with patch.object(actions, "_run", actions._Run()):
                    actions.restore_map()
                self.assertIs(False, self.task.config[key])

    def test_torn_up_only_after_everything_is_back(self):
        self.last(regions=("xysg", "fls"), seg=3)
        actions.resume_run(3)
        with patch.object(actions, "_run", actions._Run()):
            self.task.enabled = False

            class Dying(dict):
                def __setitem__(self, key, value):
                    raise RuntimeError("还到一半，软件没了")
            mine, self.task.config = self.task.config, Dying(self.task.config)
            self.assertRaises(RuntimeError, actions.restore_map)
            self.assertTrue(actions.RESTORE.exists())
            self.task.config = mine
            actions.restore_map()
        self.assertEqual("两图都跑", self.task.config[actions.MAP])

    def test_too_early_to_give_it_back(self):
        """软件刚打开，任务还没装好：要还的先留着，不能没还成就把那条记录删了。"""
        self.last(regions=("xysg", "fls"), seg=3)
        actions.resume_run(3)
        with patch.object(actions, "_run", actions._Run()):
            self.task.enabled = False
            with patch("ok.og.executor", None, create=True):
                actions.restore_map()
            self.assertTrue(actions.RESTORE.exists())
            actions.restore_map()
        self.assertEqual("两图都跑", self.task.config[actions.MAP])
        self.assertFalse(actions.RESTORE.exists())

    def test_the_note_after_a_crash(self):
        """蓝屏、断电以后记录可能全是空字节：写的时候催它落盘；真坏了的丢掉，说一声，别的照常，不会每次打开都报一遍。"""
        self.last(regions=("xysg", "fls"), seg=3)
        with patch.object(actions.os, "fsync") as synced:
            actions.resume_run(3)
        self.assertTrue(synced.called)
        for left in (b"\0" * 374, b"[1]", b"{"):
            actions.RESTORE.write_bytes(left)
            with patch.object(actions, "_run", actions._Run()), self.assertLogs(actions.logger, "WARNING"), self.subTest(left[:4]):
                self.task.enabled = False
                actions.restore_map()
                self.assertFalse(actions.RESTORE.exists())

    def test_what_the_user_picked_meanwhile_wins(self):
        self.last(regions=("xysg", "fls"), seg=3)
        actions.resume_run(3)
        self.task.config[actions.MAP] = "新芽山谷"
        self.task.enabled = False
        self.step(1)
        self.assertEqual("新芽山谷", self.task.config[actions.MAP])

    def test_single_map_needs_no_borrowing(self):
        self.last(choice="弗利斯城邦", regions=("fls",), seg=3)
        self.task.config[actions.MAP] = "弗利斯城邦"
        actions.resume_run(3)
        self.assertEqual("弗利斯城邦", self.used[actions.MAP])
        self.assertFalse(actions.RESTORE.exists())

    def test_paused_run_just_goes_on(self):
        self.task.enabled = self.task.running = self.task.paused = True
        self.assertEqual("", actions.resume_run())
        self.task.unpause.assert_called_once_with()
        self.start_task.assert_not_called()

    def test_paused_run_on_my_own_desktop_counts_first(self):
        """手还放在鼠标上就接着动，人会吓一跳，角色也会被带歪。和开始一样先数 5 秒，数的时候能取消，取消了还是暂停着。"""
        self.back, self.task.enabled, self.task.running, self.task.paused = False, True, True, True
        self.assertEqual("", actions.resume_run())
        self.task.unpause.assert_not_called()
        self.assertEqual(actions.COUNT_S, actions.counting())
        self.assertEqual("soon", actions.resume_run(), "连点两下不能数两遍")
        actions.cancel_count()
        self.step(9)
        self.task.unpause.assert_not_called()
        actions.resume_run()
        self.step(5)
        self.task.unpause.assert_called_once_with()
        self.start_task.assert_not_called()

    def test_on_hold_is_the_same_trip(self):
        """外壳照它决定「接着跑」点下去要不要把游戏切到最前面。停下了、另开一趟的不算。"""
        self.assertFalse(actions.on_hold())
        self.task.enabled = self.task.paused = True
        self.assertTrue(actions.on_hold())
        self.task.paused, self.executor.paused = False, True
        self.assertTrue(actions.on_hold())
        self.task.enabled = False
        self.assertFalse(actions.on_hold())

    def test_a_run_stopped_while_counting_stays_stopped(self):
        self.back, self.task.enabled, self.task.running, self.task.paused = False, True, True, True
        actions.resume_run()
        self.task.enabled = self.task.running = False
        self.step(5)
        self.task.unpause.assert_not_called()

    def test_software_wide_pause_goes_on_too(self):
        self.task.enabled = self.task.running = self.executor.paused = True
        actions.resume_run()
        self.task.unpause.assert_called_once_with()

    def test_nothing_to_carry_on(self):
        self.assertEqual("day", actions.resume_run())
        self.start_task.assert_not_called()


class LineTests(Running):
    """飞地图上画的线：只借这一趟，飞完原样还回去。"""

    MINE = {actions.SOURCE: "整图全覆盖", actions.FILE: "我录的.json", actions.FOLLOW: False, actions.CLIMB: False, actions.REFILL: 20}

    def setUp(self):
        super().setUp()
        self.task.config.update(self.MINE)

    def mine(self):
        return {key: self.task.config[key] for key in self.MINE}

    def test_flies_the_line_close_to_the_ground_and_nothing_else(self):
        self.assertEqual("", actions.fly_line("线.json"))
        self.assertEqual({actions.SOURCE: actions.REPLAY, actions.FILE: "线.json", actions.FOLLOW: True, actions.CLIMB: True, actions.REFILL: 0},
                         {key: self.used[key] for key in self.MINE})
        self.assertEqual(1, self.used[actions.FIRST])

    def test_picking_eggs_borrows_and_needs_a_yes_the_first_time(self):
        from src.kibo import consent
        with patch.object(consent, "given", return_value=False):
            self.assertEqual("first", actions.fetch_eggs("弗利斯城邦"))
            self.assertEqual(self.MINE, self.mine())
        with patch.object(consent, "given", side_effect=lambda kind, who="": (kind, who) == actions.PICKING):
            self.assertEqual("", actions.fetch_eggs("弗利斯城邦"))
        self.assertEqual((actions.EGGS, "弗利斯城邦", True, True, 0),
                         tuple(self.used[key] for key in (actions.SOURCE, actions.MAP, actions.FOLLOW, actions.CLIMB, actions.REFILL)))
        self.assertEqual("去捡蛋", actions.EGGS)

    def test_another_server_never_hits_back(self):
        """外服捡东西的时候不还手：打架在那边还没做好，先试的那段话里也没有鼠标左键。国服照他自己选的。"""
        from src.kibo import consent, game_version, servers
        self.task.config[actions.CLEAR] = True
        self.enterContext(patch.object(consent, "given", return_value=True))
        self.enterContext(patch.dict(servers.CAN["ja"], egg=servers.TRY))
        for lang, hits in ((None, True), ("zh-CN", True), ("ja", False)):
            with self.subTest(lang=lang), patch.object(game_version, "server", return_value=lang), patch.object(actions, "just_started", return_value=False):
                self.assertEqual(("", hits, hits), (actions.fetch_eggs("弗利斯城邦"), self.used[actions.CLEAR], actions.fights()))
                self.task.enabled = self.task.running = False
                actions.restore_map()
                self.assertIs(True, self.task.config[actions.CLEAR], "只借这一趟")

    def test_the_open_home_game_is_not_taken_for_the_last_one(self):
        """上回留着外服，现在开着国服：打群落、捡蛋照国服来，不问「没人试过」，被缠上照样还手。"""
        from src.kibo import consent, game_version, servers
        from src.tasks import hunt_hands
        from src.ui.panels import p_hunt
        self.task.config[actions.CLEAR] = True
        self.enterContext(patch.object(consent, "given", lambda *who: who[0] != "new_server"))
        self.enterContext(patch.object(game_version, "server", return_value="zh-TW"))
        self.enterContext(patch.object(hunt_hands, "write_order"))
        self.enterContext(patch.object(actions, "just_started", return_value=False))
        for proof, home in ((servers.Proof("zh-CN", "", False), True), (None, False)):
            with self.subTest(proof=proof), patch.multiple("src.kibo.game_launcher", here=lambda: proof, _heard=(float("-inf"), None)):
                self.assertEqual((home, False, not home, not home), (actions.fights(), actions.shut("hunt"), bool(actions.newcomer("hunt")), bool(actions.newcomer("egg"))))
                with patch.dict(servers.CAN["zh-TW"], hunt=servers.SHUT):
                    self.assertEqual(not home, actions.shut("hunt"))
                self.assertEqual("" if home else "first", actions.fetch_eggs("弗利斯城邦"))
                if home:
                    self.assertIs(True, self.used[actions.CLEAR])
                    self.task.enabled = self.task.running = False
                    actions.restore_map()
                    self.assertEqual("", actions.hunt(kinds=[("500002", True)], region="新芽山谷", hours=1.))
                    self.task.enabled = self.task.running = False
                    actions.restore_map()
        self.assertEqual("", p_hunt.barred("xysg", SimpleNamespace(server="", where="back"), {})[0])
        self.assertIn("韩服", p_hunt.barred("xysg", SimpleNamespace(server="韩服", where="back"), {})[0])

    def test_where_it_is_not_ready_nothing_starts(self):
        """这个服还没做好的：首页「再去一趟」、AI 叫的也不开始，不白开一趟游戏。"""
        from src.kibo import consent, game_version, servers
        from src.tasks import hunt_hands
        self.enterContext(patch.object(consent, "given", return_value=True))
        for lang in servers.MADE:
            self.enterContext(patch.dict(servers.CAN[lang], egg=servers.SHUT, hunt=servers.SHUT))
        write = self.enterContext(patch.object(hunt_hands, "write_order"))
        for lang, name in (("ja", "日服"), ("zh-TW", "繁中服")):
            with self.subTest(lang=lang), patch.object(game_version, "server", return_value=lang):
                self.assertEqual("abroad", actions.fetch_eggs("弗利斯城邦"))
                with self.assertRaisesRegex(ValueError, f"{name}现在还不能反复打奇波"):
                    actions.hunt(kinds=[("500002", True)], region="新芽山谷", hours=1.)
        write.assert_not_called()
        self.start_task.assert_not_called()

    def test_the_first_hunt_on_another_server_needs_a_yes(self):
        """AI 叫的、「再打一次」都从这里过：国服点过头不算，那个服还没人试过要另外点。"""
        from src.kibo import consent, game_version, servers
        from src.tasks import hunt_hands
        given = {actions.HUNTING}
        self.enterContext(patch.object(game_version, "server", return_value="ja"))
        self.enterContext(patch.object(consent, "given", lambda *who: who in given))
        write = self.enterContext(patch.object(hunt_hands, "write_order"))
        order = dict(kinds=[("500002", True)], region="新芽山谷", hours=1.)
        self.assertEqual("first", actions.hunt(**order))
        for word in ("日服反复打奇波还没有人试过", "只打 1 圈", "只有游戏画面是简体中文的才打", "奇波的名字也要是简体的", "是日文的不打，多看到几只就停下"):
            self.assertIn(word, actions.new_words("hunt"))
        self.assertNotIn("简体", actions.new_words("egg"))
        write.assert_not_called()
        self.start_task.assert_not_called()
        given.add(("new_server", "ja:hunt"))
        self.assertEqual("", actions.hunt(**order))

    def test_hunting_a_first_time_in_the_traditional_client(self):
        """繁中服的反复打奇波先试一圈：没点头、没说做对没有的都不开始；说过没做对的写着等更新。捡东西照旧不还手，说过做对了也一样。"""
        import tempfile
        from pathlib import Path
        from src.kibo import consent, game_version, hunt_loop, server_trial, servers
        from src.tasks import hunt_hands
        given = {actions.HUNTING}
        self.assertEqual([servers.TRY] * 2, [servers.CAN[lang]["hunt"] for lang in ("zh-TW", "ja")])
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(server_trial, "STORE", folder / "trial.json"))
        self.enterContext(patch.object(hunt_hands, "STATE", folder / "hunt_state.json"))
        self.enterContext(patch.object(game_version, "server", return_value="zh-TW"))
        self.enterContext(patch.object(consent, "given", lambda *who: who in given))
        self.enterContext(patch.object(hunt_hands, "write_order"))
        order = dict(kinds=[("500002", True)], region="新芽山谷", hours=1.)
        with patch.dict(servers.CAN["zh-TW"], hunt=servers.SHUT):
            self.assertTrue(actions.shut("hunt"))
        self.assertEqual((False, ("new_server", "zh-TW:hunt"), False), (actions.shut("hunt"), actions.newcomer("hunt"), actions.fights()))
        for word in ("繁中服反复打奇波还没有人试过", "只打 1 圈", "先换世界等级", "打完换回原来的", "叫你来抓"):
            self.assertIn(word, actions.new_words("hunt"))
        self.assertNotIn("简体中文", actions.new_words("hunt"), "繁中服两种文字都行")
        self.assertIn("不还手", actions.new_words("egg"))
        self.assertEqual("first", actions.hunt(**order))
        given.add(("new_server", "zh-TW:hunt"))
        self.assertEqual((), actions.newcomer("hunt"))
        server_trial._write("zh-TW:hunt", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})
        self.assertEqual("first", actions.hunt(**order))
        said, lang = actions.doubt("hunt")
        self.assertIn("繁中服先试的那一圈没打完就停了", said)
        self.assertIn("再试一圈", said)
        self.assertNotIn("以后照平常", said, "半路停的，说做对了也不放开")
        server_trial._write("zh-TW:hunt", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None, "whole": True})
        said, lang = actions.doubt("hunt")
        self.assertIn("繁中服先试过一回反复打奇波了", said)
        self.assertIn("以后照平常那样打", said)
        self.assertNotIn("还没换回去", said, "等级好好换回来了的不提")
        hunt_loop.Store(hunt_hands.STATE).save({"schema": hunt_loop.SCHEMA, "ledger": {"restore": {"xysg": {"original": 5, "ours": [1]}}}})
        for word in ("还没换回去：新芽山谷原来是「灵之星流」", "点左上角写着等级的按钮"):
            self.assertIn(word, actions.doubt("hunt")[0], "半路停的，等级还低着：问的时候就写明原来是哪一档")
        self.assertTrue(actions.judged("hunt", False, lang))
        self.assertTrue(actions.shut("hunt"))
        with self.assertRaisesRegex(ValueError, "上回没做对，这一样先关着.+新芽山谷原来是「灵之星流」"):
            actions.hunt(**order)
        self.start_task.assert_not_called()
        server_trial._write("zh-TW:hunt", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": True})
        self.assertEqual((False, ()), (actions.fights(), actions.doubt("hunt")))
        self.assertEqual("", actions.hunt(**order))

    def test_the_big_button_can_go_on_picking(self):
        """停下来以后首页那颗「接着捡剩下的」走的是同一条路。"""
        from src.kibo import consent
        with patch.object(consent, "given", return_value=True):
            self.assertEqual("", actions.press(SimpleNamespace(do="fetch_eggs", arg="弗利斯城邦")))
        self.assertEqual((actions.EGGS, "弗利斯城邦"), (self.used[actions.SOURCE], self.used[actions.MAP]))

    def hunter(self, **more):
        """正在反复打奇波。流程换成假的，只看叫了它什么。"""
        self.task.enabled = True
        self.task.hunt = loop = Mock(phase="fight", held=False, waiting=False, question=None, **more)
        loop.stop.side_effect = lambda *_a: setattr(loop, "held", True)       # 真流程一叫停就进收尾
        return loop

    def test_first_stop_lets_the_hunt_close_up(self):
        """停止先让它收尾：停手，把世界等级调回去，再自己结束。正在收尾时再点一下，才马上放手。"""
        loop = self.hunter()
        self.assertEqual([self.task], actions.stop_all())
        loop.stop.assert_called_once_with()
        self.assertTrue(self.task.enabled)
        self.assertIsNotNone(actions.stopped_at())
        for _ in range(3):
            self.now += .3
            self.assertEqual([self.task], actions.stop_all())
            self.assertTrue(self.task.enabled, "连点了两下、停止键按着没松，还是刚才那一下")
        self.now += 1.1
        self.assertEqual([self.task], actions.stop_all())
        loop.stop.assert_called_once_with()
        self.assertFalse(self.task.enabled)

    def test_a_stop_nobody_pressed_says_so(self):
        """没人理，软件自己叫的停：缘故照实写，不写成「你按了停止」。"""
        loop = self.hunter()
        self.assertEqual([self.task], actions.stop_all(why="等了 30 分钟没人来"))
        loop.stop.assert_called_once_with("等了 30 分钟没人来")

    def test_stop_while_paused_goes_on_to_close_up(self):
        """先按了暂停、流程还没走到停下来等人那一步，这时候点停止：不解开暂停的话，它随后停下来等人点「继续」，等级永远调不回去。"""
        loop = self.hunter()
        self.task.paused, self.task.unpause = True, Mock()
        self.assertEqual([self.task], actions.stop_all())
        loop.stop.assert_called_once_with()
        self.task.unpause.assert_called_once_with()
        self.assertTrue(self.task.enabled)

    def test_stop_while_the_whole_software_is_paused(self):
        """旧界面运行栏上的暂停停的是整个软件，任务自己不知道：正在等画面的会一直卡着，停止也得解开它。"""
        loop = self.hunter()
        self.executor.paused, self.task.unpause = True, Mock()
        self.assertEqual([self.task], actions.stop_all())
        loop.stop.assert_called_once_with()
        self.task.unpause.assert_called_once_with()
        self.assertTrue(self.task.enabled)

    def test_the_button_that_says_let_go_lets_go(self):
        """按钮上写着「马上放手」，连着点也一下就放，不当成是刚才那一下。"""
        self.hunter()
        actions.stop_all()
        self.now += .9
        self.assertEqual("", actions.press(SimpleNamespace(do="stop_all", arg=True)))
        self.assertFalse(self.task.enabled)

    def test_a_plain_stop_that_lands_as_it_closes_by_itself(self):
        """按钮上还写着「停止」，按下去那一刻它正好到点了、自己开始收尾：本来就在停了，不能当成马上放手。停止键没有字，照旧。"""
        loop = self.hunter()
        loop.phase = "clean"
        self.assertEqual("", actions.press(SimpleNamespace(do="stop_all", arg=None)))
        self.assertTrue(self.task.enabled)
        loop.stop.assert_not_called()

    def test_stopping_one_that_is_closing_by_itself(self):
        """到点了自己在收尾，按钮上写的是「马上放手」：点一下就是马上。"""
        loop = self.hunter()
        loop.phase = "clean"
        self.assertEqual([self.task], actions.stop_all())
        loop.stop.assert_not_called()
        self.assertFalse(self.task.enabled)

    def test_first_stop_still_stops_the_others(self):
        """收尾的只是打奇波那一趟。开着的 AI 接口照平常停，不能因为在收尾就还让它进来。"""
        loop, channel = self.hunter(), make_task(True, "AIControlTask")
        self.executor.onetime_tasks.append(channel)
        with patch("src.ui.ok_patches.hold_ai_channel") as hold:
            self.assertEqual([self.task, channel], actions.stop_all())
        hold.assert_called_once_with()
        self.assertEqual((True, False, True), (self.task.enabled, channel.enabled, actions.closing_hunt()))
        loop.phase = "done"
        self.assertFalse(actions.closing_hunt())

    def test_at_once_means_at_once(self):
        """替用户操作的 AI 叫的停、软件要退出的时候：不收尾，马上放手。"""
        loop = self.hunter()
        self.assertEqual([self.task], actions.stop_all(at_once=True))
        loop.stop.assert_not_called()
        self.assertFalse(self.task.enabled)

    def test_answering_the_hunt(self):
        loop = self.hunter()
        loop.reply.return_value = True
        self.assertTrue(actions.answer_hunt("sweep", "不扫了，直接刷"))
        loop.reply.assert_called_once_with("不扫了，直接刷", "sweep")
        loop.reply.return_value = False                                  # 已经换了一问
        self.assertFalse(actions.answer_hunt("sweep", "不扫了，直接刷"))
        self.task.hunt = None
        self.assertFalse(actions.answer_hunt("sweep", "不扫了，直接刷"))

    def test_answering_while_paused_goes_on(self):
        """暂停着的流程一步都不走，光记下答了什么，界面上看着就是没反应。"""
        self.hunter().reply.return_value = True
        self.task.paused = True
        self.task.unpause = Mock()
        self.assertTrue(actions.answer_hunt("sweep", "不扫了，直接刷"))
        self.task.unpause.assert_called_once_with()

    def test_hunting_writes_its_order_only_when_it_can_start(self):
        """正在跑的那一趟可能就照着单子打：没点过头、开始不了的时候，单子一个字都不能动。"""
        from src.kibo import consent
        from src.tasks import KiboRouteTask as route, hunt_hands
        order = dict(kinds=[("500002", True)], region="新芽山谷", hours=1.)
        with patch.object(hunt_hands, "write_order") as write:
            with patch.object(consent, "given", return_value=False):
                self.assertEqual("first", actions.hunt(**order))
            with patch.object(consent, "given", side_effect=lambda kind, who="": (kind, who) == hunt_hands.HUNTING):
                self.task.enabled = True
                self.assertEqual("busy", actions.hunt(**order))
                self.task.enabled = False
                write.assert_not_called()
                write.side_effect = ValueError("不认识「某某」这种奇波")
                with self.assertRaises(ValueError):
                    actions.hunt(**order)
                self.start_task.assert_not_called()
                self.assertEqual(self.MINE, self.mine())
                write.side_effect = PermissionError("正被别的程序占着")
                with self.assertRaisesRegex(ValueError, "没存下来"):
                    actions.hunt(**order)
                self.start_task.assert_not_called()
                write.side_effect = None
                self.assertEqual("", actions.hunt(**order), "单子没写成的那一次不算开始过，马上就能再来")
        write.assert_called_with(**order)
        self.assertEqual((route.HUNT, True, True, 0), tuple(self.used[key] for key in (actions.SOURCE, actions.FOLLOW, actions.CLIMB, actions.REFILL)))
        self.assertEqual(hunt_hands.HUNTING, actions.HUNTING)

    def test_an_order_from_the_ai_knows_the_tick(self):
        """他在那一页勾过「主线做完了」的，AI 开的单子也算数；没勾的不替他认，自己开的单子照写的来。"""
        from types import SimpleNamespace as NS
        from src.kibo import consent
        from src.tasks import hunt_hands
        order = dict(kinds=[("500002", True)], region="新芽山谷", hours=1.)
        for done, more, want in ((["xysg"], {}, {"past": True}), (["fls"], {}, {}), (None, {}, {}), (["xysg"], {"past": False}, {"past": False})):
            window = NS(_kibo_mode=NS(prefs=NS(data={"hunt": {"done": done}})))
            with self.subTest(done=done, **more), patch.object(consent, "given", return_value=True), patch.object(actions, "_start", side_effect=lambda _w, _n, _s, late: late() and ""), \
                    patch.object(hunt_hands, "write_order") as write:
                actions.hunt(window, **order, **more)
                write.assert_called_once_with(**order, **want)

    def test_an_order_from_the_ai_does_not_take_the_level(self):
        """他在那一页选了打第 5 级的，只管他自己开的单子：AI 开的照旧不写，流程在最低那一级打。那一页开的单子每次都写。"""
        from types import SimpleNamespace as NS
        from src.kibo import consent
        from src.tasks import hunt_hands
        order, window = dict(kinds=[("500002", True)], region="新芽山谷", hours=1.), NS(_kibo_mode=NS(prefs=NS(data={"hunt": {"done": ["xysg"], "low": 5}})))
        for more, want in (({}, {"past": True}), ({"past": False, "low": 5}, {"past": False, "low": 5})):
            with self.subTest(**more), patch.object(consent, "given", return_value=True), patch.object(actions, "_start", side_effect=lambda _w, _n, _s, late: late() and ""), \
                    patch.object(hunt_hands, "write_order") as write:
                actions.hunt(window, **order, **more)
                write.assert_called_once_with(**order, **want)

    def test_the_same_order_once_more(self):
        """不给单子就照上次那一张，一个字都不改写。读不出来的不开始。"""
        from src.kibo import consent
        from src.tasks import hunt_hands
        with patch.object(hunt_hands, "write_order") as write, patch.object(consent, "given", return_value=True), \
                patch.object(hunt_hands, "read_order", side_effect=ValueError("单子读不出来，请重新选一遍。")) as read:
            with self.assertRaises(ValueError):
                actions.hunt()
            self.start_task.assert_not_called()
            read.side_effect = None
            self.assertEqual("", actions.hunt())
            self.start_task.assert_called_once()
        write.assert_not_called()

    def test_going_somewhere_does_nothing_else_on_the_way(self):
        from src.kibo import goto
        from src.tasks import KiboRouteTask as route
        self.task.config[actions.EGGS_AFTER] = True
        with patch.object(goto, "write_order") as write:
            self.assertEqual("", actions.go_to("那里"))
        write.assert_called_once_with("那里")
        self.assertEqual((route.GOTO, True, True, 0, False),
                         tuple(self.used[key] for key in (actions.SOURCE, actions.FOLLOW, actions.CLIMB, actions.REFILL, route.EGGS_AFTER)))
        self.task.enabled = False
        self.step(1)
        self.assertTrue(self.task.config[route.EGGS_AFTER])                      # 飞完原样还回去
        self.assertEqual(self.MINE, self.mine())

    def test_where_to_is_written_only_when_it_really_goes(self):
        """用自己的桌面要先数几秒。数的时候反悔了，上一回要去的还得在：「再去一次」照着它。"""
        from src.kibo import goto
        self.back = False
        with patch.object(goto, "write_order") as write:
            self.assertEqual("", actions.go_to("乙地"))
            self.step(2)
            actions.cancel_count()
            self.step(9)
            write.assert_not_called()
            self.now += 60
            self.assertEqual("", actions.go_to("丙地"))
            self.step(9)
            write.assert_called_once_with("丙地")
        self.assertTrue(self.task.enabled)

    def test_not_written_down_after_the_count_is_told(self):
        """数完秒才写单子，写不下来的时候，点的那一下早过去了：自己说一声，不能什么反应都没有。"""
        from src.kibo import goto
        self.back = False
        with patch.object(goto, "write_order", side_effect=PermissionError), patch("ok.core.notifications.alert_error") as told, self.assertLogs(actions.logger, "ERROR"):
            self.assertEqual("", actions.go_to("乙地"))
            self.step(9)
        told.assert_called_once()
        self.assertFalse(self.task.enabled)

    def test_flying_one_map_for_the_ai_also_only_borrows(self):
        self.task.config.update({actions.SOURCE: "路线文件", actions.MAP: "两图都跑"})
        self.assertEqual("", actions.fly_map("弗利斯城邦", 2))
        self.assertEqual(("整图全覆盖", "弗利斯城邦", 2), tuple(self.used[key] for key in (actions.SOURCE, actions.MAP, actions.FIRST)))
        self.task.enabled = False
        self.step(1)
        self.assertEqual(("路线文件", "两图都跑"), (self.task.config[actions.SOURCE], self.task.config[actions.MAP]))

    def test_settings_come_back_only_when_the_run_is_over(self):
        """任务飞的时候还会再看「路线来源」，不能像借地图那样起飞就还。"""
        actions.fly_line("线.json")
        self.step(1)
        self.task.info["进度"] = "新芽山谷 第 1/1 段 · 点 3/20"
        self.step(1)
        self.assertEqual(actions.REPLAY, self.task.config[actions.SOURCE])
        self.task.enabled = False
        self.step(1)
        self.assertEqual(self.MINE, self.mine())
        self.assertFalse(actions.RESTORE.exists())

    def test_settings_come_back_after_a_crash(self):
        actions.fly_line("线.json")
        with patch.object(actions, "_run", actions._Run()):
            self.task.enabled = False
            actions.restore_map()
        self.assertEqual(self.MINE, self.mine())

    def test_only_what_the_user_changed_meanwhile_stays(self):
        actions.fly_line("线.json")
        self.task.config[actions.REFILL] = 5
        self.task.enabled = False
        self.step(1)
        self.assertEqual(dict(self.MINE, **{actions.REFILL: 5}), self.mine())

    def test_note_from_the_older_version_still_works(self):
        """升级之前借的地图，升级以后打开也还得回去。"""
        actions.RESTORE.write_text('{"mine": "两图都跑", "lent": "弗利斯城邦"}', encoding="utf-8")
        self.task.config[actions.MAP] = "弗利斯城邦"
        actions.restore_map()
        self.assertEqual("两图都跑", self.task.config[actions.MAP])

    def test_without_the_tick_nothing_is_borrowed(self):
        self.task.config[actions.RISK] = False
        self.assertEqual("risk", actions.fly_line("线.json"))
        self.assertEqual(self.MINE, self.mine())


class SettledTests(unittest.TestCase):
    """界面卡一下的时候，手冲着「开始」去，按下去已经是「停止」了。"""

    def setUp(self):
        self.clock = [100.]
        self.enterContext(patch.object(actions, "_now", lambda: self.clock[0]))
        self.settled = actions.Settled()

    def after(self, seconds, word):
        self.clock[0] += seconds
        self.settled.show(word)
        return bool(self.settled)

    def test_the_first_moment_after_a_new_word_does_not_count(self):
        self.assertFalse(self.after(0, "开始跑图"))
        self.assertTrue(self.after(.9, "开始跑图"))
        self.assertFalse(self.after(5, "停止"))
        self.assertFalse(self.after(.7, "停止"))
        self.assertTrue(self.after(.2, "停止"))
        self.assertFalse(self.after(5, "接着跑"), "反过来也一样：刚停好就变成「接着跑」，那一下本来是要停的")

    def test_a_button_that_was_hidden_starts_over(self):
        self.after(0, "停止")
        self.assertTrue(self.after(5, "停止"))
        self.assertFalse(self.after(0, None), "藏着的按钮点不到")
        self.assertFalse(self.after(5, "停止"))

    def test_the_stop_key_is_never_held_up(self):
        """按键走的是 stop_all，里面不看按钮上的字换了多久。"""
        import inspect
        self.assertNotIn("ettled", inspect.getsource(actions.stop_all))


class HeardTests(unittest.TestCase):
    """旧任务页上的「停止」是框架的，不经过 stop_all。不记下来，状态机只看到任务没了，会说成「出了点没见过的事」。"""

    def test_the_moment_is_remembered(self):
        stop, task = Mock(), make_task()
        with patch.object(actions, "_now", lambda: 1234.):
            actions.heard(stop)(task)
        stop.assert_called_once_with(task)
        self.assertEqual(1234., actions.stopped_at())


class KeyNamesTests(unittest.TestCase):
    def test_settings_are_still_called_that(self):
        """跑图任务的设置改了名字，这里写的就成了没人读的键。"""
        source = (Path(__file__).resolve().parents[1] / "src/tasks/KiboRouteTask.py").read_text(encoding="utf-8")
        for key in (actions.RISK, actions.MAP, actions.FIRST, actions.SOURCE, actions.FILE, actions.CLIMB, actions.REFILL):
            self.assertIn(f'"{key}": ', source)
        self.assertIn(f'FOLLOW_SWITCH = "{actions.FOLLOW}"', source)
        self.assertIn(f'MY_REPLAY = "{actions.REPLAY}"', source)


if __name__ == "__main__":
    unittest.main()
