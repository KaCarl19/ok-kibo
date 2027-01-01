import logging
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class HelperQuestionTests(unittest.TestCase):
    """后台桌面的助手没应声的时候，窗口不许跟着不动（2026-12-26 实机：一卡 1 到 4 秒）。"""

    def test_the_window_thread_never_waits(self):
        from threading import Event, Thread
        import time
        from ok.device.capture_methods.child_session import ChildSessionWindow
        from src.ui import ok_patches
        answer, asked = Event(), []

        def call(cmd):
            asked.append(cmd)
            answer.wait(5)
            return {"exists": True, "width": 1920}
        with patch.object(ChildSessionWindow, "info", ChildSessionWindow.info):
            ok_patches.window_never_waits_for_the_helper()
            ok_patches.window_never_waits_for_the_helper()
            window = ChildSessionWindow(SimpleNamespace(call=call), Event())
            window._info_time = -99.
            began = time.monotonic()
            for _ in range(20):
                self.assertFalse(window.exists, "还没问到，先当没有")
            self.assertLess(time.monotonic() - began, .5)
            self.assertEqual(1, len(asked), "问着的时候不再叫人去问")
            answer.set()
            until = time.monotonic() + 5
            while not window.exists and time.monotonic() < until:
                time.sleep(.01)
            self.assertEqual((True, 1920), (window.exists, window.width))
            got = []
            worker = Thread(target=lambda: got.append(window.info(refresh=True)))
            worker.start(), worker.join(5)
            self.assertEqual((1, 2), (len(got), len(asked)), "别的线程照旧现问")


class NumberBoxPatchTest(unittest.TestCase):
    def tearDown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_typed_value_saved_without_enter(self):
        from PySide6.QtWidgets import QApplication
        from src.ui import ok_patches
        ok_patches.apply()
        from ok.ui.qt.kit.inputs import NumberBox
        app = QApplication.instance() or QApplication([])
        box = NumberBox(5, 1, 99)
        seen = []
        box.valueChanged.connect(seen.append)
        box.spin_box.lineEdit().selectAll()
        box.spin_box.lineEdit().insert("6")  # 只打字，不按回车、不移开焦点
        self.assertEqual(seen, [6])
        box.deleteLater()

    def test_number_box_with_renamed_spin_attribute(self):
        from src.ui import ok_patches

        class ChangedNumberBox:
            pass

        with patch("ok.ui.qt.kit.inputs.NumberBox", ChangedNumberBox):
            ok_patches.number_box_commits_while_typing()
            ChangedNumberBox()

    def test_start_commits_focused_spin_before_dispatch(self):
        from PySide6.QtWidgets import QApplication, QSpinBox
        from ok.ui.qt.tasks import tasks_page
        from src.ui import ok_patches
        app = QApplication.instance() or QApplication([])
        box = QSpinBox()
        box.setRange(10, 99)
        box.setValue(50)
        box.setKeyboardTracking(False)
        box.lineEdit().setText("67")
        observed = []
        with patch.object(tasks_page, "start_task", lambda *args: observed.append(box.value())):
            ok_patches.apply()
            with patch.object(QApplication, "focusWidget", return_value=box.lineEdit()):
                tasks_page.start_task(None, None)
        self.assertEqual(observed, [67])
        box.deleteLater()

    def test_pressing_start_lets_the_software_back_in(self):
        """号被退出来以后，任务页、首页、小窗上的开始都经过这里：用户点了才放行。暂停着接着跑的、头一次跑的说明他点了取消的、不进游戏的任务，不算。"""
        from PySide6.QtWidgets import QApplication
        from ok.ui.qt.tasks import tasks_page
        from src.kibo import kicked
        from src.ui import ok_patches
        from tests.test_child_prepare import UNHELD
        QApplication.instance() or QApplication([])
        yes = lambda task: task.config.update(_first_run_alert=task.first_run_alert)
        for name, task, answer, free in (
                ("开始", dict(), None, True), ("接着跑", dict(enabled=True, paused=True), None, False), ("看过说明的", dict(first_run_alert="说明", config={"_first_run_alert": "说明"}), None, True),
                ("说明点了确定", dict(first_run_alert="说明"), yes, True), ("说明点了取消", dict(first_run_alert="说明"), None, False),
                ("三维路线预检", dict(ENTERS_GAME=False), None, False), ("它的说明点了确定", dict(ENTERS_GAME=False, first_run_alert="说明"), yes, False)):
            task, began = SimpleNamespace(**{"enabled": False, "paused": False, "config": {}, "first_run_alert": None, "ENTERS_GAME": True, **task}), []

            def start(task, parent):
                answer and answer(task)
                task.enabled = name != "说明点了取消"
                began.append(kicked.held())
            with self.subTest(name), patch.object(tasks_page, "start_task", start), patch.multiple(kicked, **UNHELD):
                ok_patches.apply()
                kicked.stop(kicked.Out(kicked.KICKED))
                tasks_page.start_task(task, None)
                self.assertEqual(free, kicked.held() is None)
                self.assertEqual(name in ("开始", "看过说明的"), began == [None], "要赶在开始之前放行，不然那一趟头一步就被拦下")
                task.enabled = False
                with patch.object(tasks_page, "start_pending", return_value=True):
                    self.assertEqual(free, kicked.held() is None, "还在等游戏打开的也算")
                self.assertIsNotNone(kicked.held(), "停了、没进去就完了：接着拦")

    def test_the_task_list_plans_the_new_way_too(self):
        """从任务列表那一页点开始的，选着「让软件规划」：以前绕过了 actions，跑的是停用了的老规划。"""
        from src.ui import actions, ok_patches
        class KiboRouteTask(SimpleNamespace):
            pass
        for name, more, setting, want in (("平常", {}, {}, True), ("暂停着接着跑的", dict(enabled=True, paused=True), {}, False),
                                          ("只量不跑的", {}, {"仅校准转向": True}, False), ("选的是默认路线", {}, {actions.SOURCE: actions.WHOLE}, False)):
            task = KiboRouteTask(enabled=False, paused=False, config={actions.SOURCE: actions.AUTO, **setting})
            vars(task).update(more)
            with self.subTest(name), patch.object(actions, "_task", return_value=task), patch.object(actions, "_borrow") as borrow:
                ok_patches._plan_the_new_way(task)
                self.assertEqual([((task, {actions.SOURCE: actions.WHOLE, actions.LEFT: True, actions.FIRST: 1}),)] if want else [], borrow.call_args_list)
        with patch.object(actions, "_borrow") as borrow:
            ok_patches._plan_the_new_way(SimpleNamespace(config={actions.SOURCE: actions.AUTO}))
        borrow.assert_not_called()

    def test_which_tasks_enter_the_game(self):
        from src.tasks.AIControlTask import AIControlTask
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.tasks.MeshPlanTask import MeshPlanTask
        self.assertEqual([True, True, False], [getattr(task, "ENTERS_GAME", False) for task in (KiboRouteTask, AIControlTask, MeshPlanTask)])


class OurLogTests(unittest.TestCase):
    def test_messages_from_our_modules_reach_the_file(self):
        """框架只给 ok 这个日志接了文件。我们自己的模块记的错，也要到得了那里。"""
        from src.ui import ok_patches
        ok_patches.apply()
        seen = []
        handler = logging.Handler()
        handler.emit = seen.append
        logging.getLogger("ok").addHandler(handler)
        try:
            logging.getLogger("src.kibo.some_module").warning("出错了")
            logging.getLogger("src.kibo.some_module").debug("细枝末节")
        finally:
            logging.getLogger("ok").removeHandler(handler)
        self.assertEqual([row.getMessage() for row in seen], ["出错了"])


class EggStartGuardTests(unittest.TestCase):
    def setUp(self):
        from ok.core import start_controller
        from src.tasks import MeshPlanTask as mesh
        from src.ui import ok_patches

        class Controller(start_controller.StartController):
            def __init__(self):
                # 不创建框架启动线程。只保留原任务解析、排队和清退过程。
                self.handler = Mock()
                self.starting = False
                self.start_timeout = 120
                self.start_exe = True
                self.start_device = Mock(return_value=False)

        self.controller = Controller()
        self.patches = ok_patches
        self.mesh = mesh
        self.task = mesh.MeshPlanTask(executor=Mock(), app=Mock())
        self.task.config = {mesh.EGGS: True, "新芽山谷": True}
        self.task.log_info = Mock()
        self.other = Mock(enabled=False)
        self.executor = Mock(exclusive_owner=None, current_task=None, onetime_tasks=[self.task, self.other])
        self.manager = Mock()
        runtime = SimpleNamespace(device_manager=self.manager, executor=self.executor)
        self.enterContext(patch.object(start_controller, "og", runtime))
        self.enterContext(patch.object(start_controller, "communicate"))
        ok_patches.install_egg_guard(Controller)
        installed = Controller.start
        ok_patches.install_egg_guard(Controller)
        self.assertIs(Controller.start, installed)

    def assert_no_device(self):
        self.assertFalse(self.manager.mock_calls)
        self.controller.start_device.assert_not_called()
        self.executor.enqueue_onetime_task.assert_not_called()
        self.executor.start.assert_not_called()
        self.assertFalse(self.task.enabled)
        self.assertFalse(self.controller.is_task_pending(self.task))

    def test_task_page_guides_in_place_including_paused_task(self):
        from PySide6.QtWidgets import QApplication, QWidget
        from ok.ui.qt.tasks import tasks_page
        from ok.ui.qt import kit
        self.app = QApplication.instance() or QApplication([])
        parent = QWidget()
        from PySide6.QtCore import QEvent
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(parent.deleteLater)
        self.task.unpause = Mock()
        with patch.object(tasks_page, "start_task", autospec=True) as original, patch.object(kit, "show_toast") as toast:
            self.patches.apply()
            for paused in (False, True):
                self.task._enabled = paused
                self.task._paused = paused
                tasks_page.start_task(self.task, parent)
                toast.assert_called_once_with(parent, self.mesh.EGG_GUIDE, duration=8000)
                toast.reset_mock()
            original.assert_not_called()
            self.task.unpause.assert_not_called()
            self.task._enabled = False
            self.task.config.clear()
            tasks_page.start_task(self.task, parent)
            original.assert_called_once_with(self.task, parent)
        self.assert_no_device()

    def test_index_object_and_headless_starts_never_reach_device(self):
        for source in (self.task, 0):
            with self.subTest(source=source):
                self.assertFalse(self.controller.start(source, exit_after=True))
                self.assertFalse(self.controller.do_start(source, exit_after=True))
                self.assertFalse(self.controller.starting)
                self.controller.handler.post.assert_not_called()
                self.assert_no_device()
        self.assertFalse(self.task.exit_after_task)
        self.task.log_info.assert_called_with(self.mesh.EGG_GUIDE)

    def test_does_not_queue_behind_or_resume_an_active_task(self):
        self.executor.current_task = self.other
        self.executor.paused = True
        self.controller._add_pending(self.other)
        self.controller.starting = True
        self.controller._active_task = self.other
        self.controller._cancel_requested.set()
        self.task.config[self.mesh.ON_SITE] = True
        self.assertFalse(self.controller.start(self.task))
        self.assertFalse(self.controller.do_start(0, exit_after=True))
        self.assertTrue(self.controller.starting)
        self.assertIs(self.controller._active_task, self.other)
        self.assertTrue(self.controller._cancel_requested.is_set())
        self.assertTrue(self.controller.is_task_pending(self.other))
        self.assertIs(self.executor.current_task, self.other)
        self.controller.handler.post.assert_not_called()
        self.other.unpause.assert_not_called()
        self.other.disable.assert_not_called()
        self.assert_no_device()

    def test_changed_after_submission_rechecked_and_pending_cleaned(self):
        self.task.config[self.mesh.EGGS] = False
        self.controller.start(0)
        self.assertTrue(self.controller.is_task_pending(self.task))
        self.task.config[self.mesh.EGGS] = True
        self.controller.handler.post.call_args.args[0]()
        self.assertFalse(self.controller.starting)
        self.assert_no_device()
        self.task.log_info.assert_called_once_with(self.mesh.EGG_GUIDE)

    def test_normal_preflight_and_other_tasks_keep_original_dispatch(self):
        self.task.config.clear()
        for target in (self.task, self.other):
            with self.subTest(target=target):
                self.controller.start(target)
                self.assertTrue(self.controller.is_task_pending(target))
                self.controller.handler.post.call_args.args[0]()
                self.assertFalse(self.controller.is_task_pending(target))
        self.assertEqual(self.manager.do_refresh.call_count, 2)
        self.assertEqual(self.controller.start_device.call_count, 2)
        self.task.log_info.assert_not_called()


class DesktopShortcutDefaultTests(unittest.TestCase):
    def test_new_installs_do_not_create_desktop_shortcut(self):
        from ok.util import GlobalConfig as G
        from src.ui import ok_patches
        ok_patches.no_desktop_shortcut_by_default()
        self.assertFalse(G._shortcut_options_default[G.CREATE_DESKTOP_SHORTCUT])
        self.assertFalse(G._basic_options_default[G.CREATE_DESKTOP_SHORTCUT])
        self.assertTrue(G._shortcut_options_default[G.CREATE_START_MENU_SHORTCUT])


class OldBoxesTests(unittest.TestCase):
    def test_saved_picture_only_carries_what_was_just_read(self):
        """GitHub #4：加载画面上的一句提示，画到了后来飞在天上的截图里。"""
        import time
        from ok.core.screenshot import Screenshot
        from src.ui import ok_patches
        ok_patches.old_boxes_stay_off_new_pictures()
        ok_patches.old_boxes_stay_off_new_pictures()               # 换语言会再来一回，不能套两层
        now, queue = time.time(), Mock()
        shot = SimpleNamespace(ui_dict={"加载时的提示": [[], now - 3, None], "刚认出来的": [[], now, None]}, task_queue=queue)
        Screenshot.add_task(shot, "画面", "文件夹", "名字", True, None)
        frame, boxes, *_ = queue.put.call_args.args[0]
        self.assertEqual(("画面", ["刚认出来的"]), (frame, list(boxes)))

    def test_picture_the_user_takes_leaves_old_boxes_out_too(self):
        """用户自己点的截图、Ctrl+Alt+S 不排队，框架直接拿现成的框去画。"""
        import time
        from PIL import Image, ImageFont
        from ok.core.screenshot import Screenshot
        from src.ui import ok_patches
        ok_patches.old_boxes_stay_off_new_pictures()

        def box(x):
            return SimpleNamespace(x=x, y=10, width=20, height=20, name="字", confidence=0)
        red, now, saved = (255, 0, 0), time.time(), {}
        old, new = [[box(10)], now - 3, red], [[box(100)], now, red]
        shot = SimpleNamespace(ui_dict={}, pil_font=ImageFont.load_default(10), to_pil_image=lambda frame, processor=None: Image.new("RGB", (200, 100)),
                               save_pil_image=lambda name, folder, image: saved.update({name.rsplit("_", 1)[1]: image.copy()}))

        def drawn(boxes):
            """旧的、新的各画上了没有；一个框都没有时框架不存 boxed 那张。"""
            saved.clear()
            Screenshot.generate_screen_shot(shot, "画面", boxes, "没有这个文件夹", "名字", True, None, processor=None)
            self.assertIn("original", saved)
            return "boxed" in saved and [saved["boxed"].getpixel((x, 10)) == red for x in (10, 100)]
        shot.ui_dict = {"加载时的提示": old}
        self.assertFalse(drawn(shot.ui_dict))
        shot.ui_dict = {"加载时的提示": old, "刚认出来的": new}
        self.assertEqual([False, True], drawn(shot.ui_dict))
        self.assertEqual(["加载时的提示", "刚认出来的"], list(shot.ui_dict), "游戏画面上正显示的框不能跟着少")
        self.assertEqual([True, True], drawn(shot.ui_dict.copy()), "排队的入队时已经筛过，轮到它时等了多久都不再筛")


class RouteSelfLaunchTest(unittest.TestCase):
    def controller(self, task, exists, reachable=True, *, reply=None, sessions=None, refresh=None,
                   registrations=None, on_wait=None, on_ping=None, exit_event=None, start_timeout=1,
                   registration_timeout=1, elevated=True, client_override=None, own="", user=None, tab=None):
        from src.ui import ok_patches

        calls = []

        class Controller:
            def _start_child_session(self, device, initial_refresh_done=False):
                calls.append("original")
                return "original"

        ok_patches.install_route_self_launch(Controller)
        c = Controller()
        c.__dict__["_active_task"] = task
        c.start_timeout = start_timeout
        c.registration_timeout = registration_timeout
        c.exit_event = exit_event
        client = client_override or Mock()
        self.client = client
        if client_override is None:
            client.agent_info.return_value = {"session": 7, "pid": 27, "elevated": elevated}
            client.agent_info.side_effect = registrations
            client.try_call.return_value = ({"ok": True, "session": 7, "elevated": elevated} if reply is None else reply) if reachable else None
            client.try_call.side_effect = on_ping
        self.elapsed = 0

        def pause(delay):
            self.elapsed += delay
            if on_wait:
                on_wait()

        manager = SimpleNamespace(child_session_client=lambda: client, do_refresh=Mock(side_effect=refresh),
                                  hwnd_window=SimpleNamespace(exists=exists), child_session_config={"resolution": (1920, 1080)})
        self.manager = manager
        session_iter = iter(sessions) if sessions is not None else None
        last_session = 7
        def next_session():
            nonlocal last_session
            if session_iter is None:
                return last_session
            try:
                last_session = next(session_iter)
            except StopIteration:
                pass
            return last_session
        with patch.object(ok_patches, "time", monotonic=lambda: self.elapsed, sleep=pause), \
                patch("src.kibo.game_launcher.on_own_desktop", return_value=own), patch("src.kibo.game_launcher.game_path"), \
                patch("ok.child_session.host.settings", return_value={"elevate": elevated}), \
                patch("ok.child_session.win_api.child_session_id", side_effect=next_session), \
                patch("ok.child_session.win_api.current_session_id", return_value=1), \
                patch("src.kibo.child_apps.has_user", side_effect=lambda _session: user() if callable(user) else user), patch("ok.og.main_window", SimpleNamespace(child_session_tab=tab), create=True), \
                patch("src.kibo.helper_trail.clues", return_value="线索在这里"), \
                patch("ok.og.device_manager", manager, create=True), patch("ok.core.events.communicate") as comm:
            result = c._start_child_session({"device": "windows"})
        return result, calls, comm

    def _route_keys(self):
        from src.ui import ok_patches
        values = [c for c in ok_patches.route_launches_itself.__code__.co_consts
                  if isinstance(c, str)]
        return values[-2], values[-1]

    @staticmethod
    def patches():
        from src.ui import ok_patches
        return ok_patches

    @staticmethod
    def reason(comm):
        """跑图等待失败时显示给玩家的那句话。"""
        done, message, _ = comm.starting_emulator.emit.call_args.args
        assert done is True
        return message

    def route(self, risk=True):
        risk_key, _ = self._route_keys()
        return type("KiboRouteTask", (), {"config": {risk_key: risk}})()

    def route_subclass(self, risk=True, auto=True):
        risk_key, auto_key = self._route_keys()
        class KiboRouteTask:
            pass
        class RouteTaskProxy(KiboRouteTask):
            config = {risk_key: risk, auto_key: auto}
        return RouteTaskProxy()

    def test_open_on_the_own_desktop_is_said_at_once(self):
        """用户 2026-12-24：自己桌面上开着游戏，点了开始先等登录、再等两分半，最后只说「请手动点」。"""
        from src.kibo.game_launcher import HERE
        for own in ("game_here", "launcher_here"):
            for task in (self.route(), self.channel()):
                with self.subTest(own=own, task=type(task).__name__), self.assertLogs("ok.kibo.ok_patches", "INFO") as log:
                    result, calls, comm = self.controller(task, exists=False, own=own)
                self.assertEqual((False, [], 0), (result, calls, self.elapsed))
                comm.starting_emulator.emit.assert_called_once_with(True, HERE[own], 0)
                comm.child_session_connect.emit.assert_not_called()
                self.assertIn(f"原因={own}", "".join(log.output))
        self.assertEqual((True, []), self.controller(self.route(), exists=False, own="maybe_here")[:2])        # 说不准的不拦

    def test_nobody_pressed_start_so_nothing_is_said(self):
        """软件一打开自己来的那一回，他没点过开始。缘故由后台桌面页写。"""
        from types import SimpleNamespace as NS
        with patch("ok.og.executor", NS(get_task_by_class_name=lambda name: self.channel()), create=True):
            self.assertEqual((True, []), self.controller(None, exists=False, own="game_here")[:2])

    def test_waiting_for_the_sign_in_is_shown_while_it_waits(self):
        """停在输密码那一步要等两分钟，等的时候首页就得说去哪看。平常十几秒就好，太早说只会吓人。"""
        from src.kibo.game_launcher import ASKS, DESK_SIGN_IN
        task, seen = self.route(), []
        task.asks = ""
        self.assertIn(DESK_SIGN_IN, ASKS)
        for left in (None, {"session": 6, "pid": 20}):          # 上一次登录留下的登记，不算登好了
            seen.clear()
            self.controller(task, exists=False, registrations=[left] * 400, start_timeout=120, user=False, on_wait=lambda: seen.append((self.elapsed, task.asks)))
            self.assertEqual({""}, {asks for at, asks in seen if at < 20})
            self.assertEqual({DESK_SIGN_IN}, {asks for at, asks in seen if at > 30})
        self.assertEqual("", task.asks, "不等了就收掉")
        new, seen[:] = {"session": 7, "pid": 27, "elevated": True}, []
        self.controller(task, exists=False, registrations=[None] * 80 + [new] * 3, start_timeout=120, user=False, on_wait=lambda: seen.append(task.asks))
        self.assertEqual((DESK_SIGN_IN, ""), (seen[-1], task.asks))

    def test_says_which_of_the_three_it_is(self):
        """12-24 玩家截图：桌面都看到了，还叫他填密码。没登录进去、登录好了助手没起来、说不准，各说各的。"""
        from src.kibo.game_launcher import ASKS, DESK_LATE, DESK_SIGN_IN, DESK_UNSURE
        mod, task = self.patches(), self.route()
        task.asks = ""
        self.assertLessEqual({DESK_LATE, DESK_UNSURE}, ASKS)
        told = SimpleNamespace(_logged_in=True, view=SimpleNamespace(is_connected=True))
        for user, tab, ask, why in ((False, None, DESK_SIGN_IN, mod._SESSION_WAIT), (True, None, DESK_LATE, mod._SESSION_LATE), (None, None, DESK_UNSURE, mod._SESSION_UNSURE),
                                    (None, told, DESK_LATE, mod._SESSION_LATE), (False, told, DESK_UNSURE, mod._SESSION_UNSURE)):
            for left in (None, {"session": 6, "pid": 20}):
                with self.subTest(user=user, told=tab is not None, left=left), self.assertLogs("ok.kibo.ok_patches", "WARNING") as log:
                    seen = []
                    _, _, comm = self.controller(task, exists=False, registrations=[left] * 400, start_timeout=120, user=user, tab=tab, on_wait=lambda: seen.append((self.elapsed, task.asks)))
                    self.assertEqual({""}, {asks for at, asks in seen if at < 20})
                    self.assertEqual({ask}, {asks for at, asks in seen if at > 30})
                    self.assertEqual(why, self.reason(comm))
                    self.assertEqual(why is mod._SESSION_LATE, "线索在这里" in "".join(log.output))
        for text in (DESK_LATE, mod._SESSION_LATE, mod._SESSION_MUTE):
            self.assertIn("登录好了", text)
            self.assertNotIn("PIN", text)

    def test_just_typed_the_password_gives_the_helper_a_moment(self):
        """停在输密码好久，刚填好：助手也要十几秒，不能马上就说它没起来。"""
        from src.kibo.game_launcher import DESK_LATE, DESK_SIGN_IN
        task, seen = self.route(), []
        task.asks = ""
        self.controller(task, exists=False, registrations=[None] * 400, start_timeout=120, user=lambda: self.elapsed >= 60, on_wait=lambda: seen.append((self.elapsed, task.asks)))
        self.assertEqual({DESK_SIGN_IN}, {asks for at, asks in seen if 30 < at < 60})
        self.assertEqual({""}, {asks for at, asks in seen if 61 < at < 80})
        self.assertEqual({DESK_LATE}, {asks for at, asks in seen if at > 90})

    def test_turned_away_says_the_code_at_once(self):
        task, seen = self.route(), []
        task.asks = ""
        tab = SimpleNamespace(_kibo_signin="saved", _kibo_code=2055, _status=dict(saved_user="x"), _starting=False, _logged_in=False, view=SimpleNamespace(is_connected=False))
        for session in (None, 7):                               # 有时候连接断了，那块停在登录的桌面还留着
            seen.clear()
            _, _, comm = self.controller(task, exists=False, sessions=[session] * 400, registrations=[None] * 400, user=False, start_timeout=30, tab=tab, on_wait=lambda: seen.append((self.elapsed, task.asks)))
            self.assertIn("没登录进去（代码 2055）", self.reason(comm))
            self.assertTrue(all("（代码 2055）" in asks for at, asks in seen if at > 1))
            self.assertEqual({""}, {asks for _at, asks in seen[:1]}, "还没去连，上一次的代码不算这一次的")
            self.assertIn("到「后台桌面」页点「重新填密码」", self.reason(comm), "人在首页，那个按钮不在这里")
        from src.kibo.plain_words import classify
        from src.ui import desk
        for code in (*desk.FAILS, 8455):
            tab._kibo_code = code
            self.assertEqual("desk", classify(desk.turned_away(tab)), code)
        tab._starting = True
        self.assertEqual("", desk.turned_away(tab), "又去登录了，上一次的不再说")

    def test_cannot_read_the_state_is_not_called_not_signed_in(self):
        _, _, comm = self.controller(self.route(), exists=False, registrations=OSError("读不出来"))
        self.assertEqual(self.patches()._SESSION_UNSURE, self.reason(comm))

    def test_what_it_says_is_for_people(self):
        from src.kibo.plain_words import classify, plain
        from src.ui.ui_state import _spoken
        mod = self.patches()
        for text in (mod._SESSION_WAIT, mod._SESSION_LATE, mod._SESSION_UNSURE, mod._SESSION_MUTE, mod._SESSION_CHANGED, mod._SESSION_PERMISSION):
            with self.subTest(text):
                self.assertNotIn("子会话", text)
                self.assertIn("「后台桌面」页", text)
                self.assertEqual(("desk", text), (classify(text), plain(text)))
                self.assertTrue(all(_spoken(text)))
        self.assertIn("输密码", mod._SESSION_WAIT)

    def test_host_permission_binds_route_wait_when_manager_cache_has_no_elevate(self):
        result, calls, _ = self.controller(self.route(), False, elevated=False)
        self.assertEqual((result, calls), (True, []))

    @staticmethod
    def channel(risk=True, auto=True, paid=False):
        from src.tasks.AIControlTask import AUTO, PAID, RISK
        return type("AIControlTask", (), {"config": {RISK: risk, AUTO: auto, PAID: paid}, "world_first": Mock()})()

    def test_channel_started_by_hand_opens_the_game_itself(self):
        """框架只会打开启动器，再干等两分钟报「启动超时」。勾了风险就由我们自己点。"""
        channel = self.channel(auto=False)
        result, calls, comm = self.controller(channel, exists=False)
        self.assertEqual((result, calls), (True, []))
        channel.world_first.assert_called_once_with()
        comm.starting_emulator.emit.assert_called_once_with(True, None, 0)
        self.assertEqual(self.controller(self.channel(), exists=True)[:2], ("original", ["original"]))        # 游戏开着，照框架原来的走
        self.assertEqual(self.controller(self.channel(), exists=None)[:2], (False, []))                       # 说不清开没开，不往下走
        self.assertEqual(self.controller(self.channel(risk=False), exists=False)[:2], ("original", ["original"]))

    def test_launch_when_the_software_opens_leaves_the_game_to_us(self):
        """设置里开了「自动开游戏」：框架一打开软件就去开启动器，和「回到大世界」抢着看同一个窗口。"""
        from types import SimpleNamespace as NS
        for channel, ours in ((self.channel(), True), (self.channel(auto=False), False), (self.channel(risk=False), False),
                              (self.channel(paid=True), False), (None, False)):
            for exists in (False, True):                               # 正点着启动器时，框架会把启动器当成游戏窗口
                with self.subTest(ours=ours, exists=exists), \
                        patch("ok.og.executor", NS(get_task_by_class_name=lambda name: channel), create=True):
                    result, calls, comm = self.controller(None, exists=exists)
                    self.assertEqual((result, calls), (True, []) if ours else ("original", ["original"]))
                    if ours:
                        comm.starting_emulator.emit.assert_called_once_with(True, None, 0)
                        channel.world_first.assert_not_called()        # 由后台桌面页交代，见 test_child_prepare

    def test_route_task_skips_framework_wait_when_game_is_closed(self):
        result, calls, comm = self.controller(self.route(), exists=False)
        self.assertIs(result, True)
        self.assertEqual(calls, [])
        comm.starting_emulator.emit.assert_called_once_with(True, None, 0)

    def test_everything_else_keeps_the_framework_flow(self):
        for task, exists, reachable in ((self.route(), True, True), (self.route(risk=False), False, True),
                                        (object(), False, True), (None, False, True)):
            with self.subTest(task=task, exists=exists, reachable=reachable):
                result, calls, _ = self.controller(task, exists, reachable)
                self.assertEqual(result, "original")

    def test_route_subclass_keeps_auto_entry_and_explicit_opt_out_disables_it(self):
        from src.ui.ok_patches import route_launches_itself, route_task_owns_child_wait
        self.assertTrue(route_launches_itself(self.route_subclass()))
        self.assertFalse(route_launches_itself(self.route_subclass(auto=False)))
        self.assertTrue(route_task_owns_child_wait(self.route_subclass(auto=False)))

    def test_opt_out_route_still_skips_framework_wait_without_click_authority(self):
        result, calls, comm = self.controller(self.route_subclass(auto=False), exists=False)
        self.assertIs(result, True)
        self.assertEqual(calls, [])
        comm.starting_emulator.emit.assert_called_once_with(True, None, 0)

    def test_legacy_route_without_new_option_stays_auto_enabled(self):
        from src.ui.ok_patches import route_launches_itself
        self.assertTrue(route_launches_itself(self.route()))

    def test_invalid_probe_cannot_launch_or_fall_through_to_framework_launch(self):
        for reply in (False, {}, {"ok": False, "session": 7}, {"ok": 1, "session": 7},
                      {"ok": True}, {"ok": True, "session": 7.0}, {"ok": True, "session": 9}):
            self.assertEqual(self.controller(self.route(), False, reply=reply)[:2], (False, []))
        self.assertEqual(self.controller(self.route(), False, sessions=(7, 8))[:2], (False, []))
        self.assertEqual(self.controller(self.route(), None)[:2], (False, []))

    def test_risk_revoked_during_refresh(self):
        task = self.route()
        result = self.controller(task, False, refresh=lambda _: task.config.clear())
        self.assertEqual(result[:2], (False, []))

    def test_refresh_that_returns_after_deadline_never_launches(self):
        def slow_refresh(_):
            self.elapsed = 2

        result, calls, _ = self.controller(self.route(), False,
                                           refresh=slow_refresh,
                                           start_timeout=1)
        self.assertEqual((result, calls), (False, []))
        self.manager.do_refresh.assert_called_once_with(True)

    def test_stale_registration_is_not_contacted_and_wait_is_bounded(self):
        old = {"session": 6, "pid": 20}
        result, calls, comm = self.controller(self.route(), False, registrations=[old, old])
        self.assertEqual((result, calls, self.elapsed), (False, [], 1))
        self.client.try_call.assert_not_called()
        self.manager.do_refresh.assert_not_called()
        comm.child_session_connect.emit.assert_called_once_with()
        self.assertTrue(comm.starting_emulator.emit.call_args.args[1])

    def test_connection_can_finish_during_wait(self):
        new = {"session": 7, "pid": 27, "elevated": True}
        for sessions, states in [([None, 7, 7, 7], [new] * 3),
                                 (None, [{"session": 6, "pid": 20}] + [new] * 3)]:
            result, calls, comm = self.controller(self.route(), False, sessions=sessions, registrations=states)
            self.assertEqual((result, calls), (True, []))
            self.client.try_call.assert_called_once_with("ping")
            self.manager.do_refresh.assert_called_once_with(True)
            comm.child_session_connect.emit.assert_called_once_with()

    def test_wait_uses_configured_timeout_beyond_legacy_twenty_seconds(self):
        old = {"session": 6, "pid": 20}
        result, calls, comm = self.controller(self.route(), False,
                                              registrations=[None] * 100, start_timeout=25, registration_timeout=2)
        self.assertEqual((result, calls, self.elapsed), (False, [], 25))
        self.client.try_call.assert_not_called()
        self.manager.do_refresh.assert_not_called()
        comm.starting_emulator.emit.assert_any_call(False, None, 25)

    def test_stale_registration_does_not_shorten_login_wait(self):
        # 上一次子会话留下的登记是常态，它不能把整段登录等待缩短成登记期限。
        old = {"session": 6, "pid": 20, "elevated": True}
        result, calls, comm = self.controller(self.route(), False,
                                              registrations=[old] * 60,
                                              start_timeout=25, registration_timeout=1, user=True)
        self.assertEqual((result, calls, self.elapsed), (False, [], 25))
        self.client.try_call.assert_not_called()
        self.assertEqual(self.reason(comm), self.patches()._SESSION_LATE)

    def test_current_session_registration_keeps_login_window(self):
        # 助手已经登记在当前子会话但还连不上，等待也不能短于框架原来的登录时限。
        result, calls, comm = self.controller(self.route(), False, reachable=False,
                                              start_timeout=25, registration_timeout=1)
        self.assertEqual((result, calls, self.elapsed), (False, [], 25))
        self.assertEqual(self.reason(comm), self.patches()._SESSION_MUTE)

    def test_late_registration_gets_registration_window(self):
        # 登录快到期才出现的当前会话登记，仍然给足一段登记时间。
        new = {"session": 7, "pid": 27, "elevated": True}
        result, calls, _ = self.controller(self.route(), False, reachable=False,
                                           registrations=[None] * 3 + [new] * 20,
                                           start_timeout=2, registration_timeout=3)
        self.assertEqual((result, calls, self.elapsed), (False, [], 4.5))

    def test_permission_mismatch_reports_permission_reason(self):
        ordinary = {"session": 7, "pid": 27, "elevated": False}
        result, calls, comm = self.controller(self.route(), False, elevated=True,
                                              registrations=[ordinary] * 20)
        self.assertEqual((result, calls), (False, []))
        self.client.try_call.assert_not_called()
        self.assertEqual(self.reason(comm), self.patches()._SESSION_PERMISSION)
        self.assertIn("权限", self.patches()._SESSION_PERMISSION)

    def test_session_change_during_wait_relocks_to_new_session(self):
        # 实机 12-19 23:47：刚停掉子会话就开始跑图，系统先报告正在注销的旧会话，随后换成新会话。
        old = {"session": 6, "pid": 20, "elevated": True}
        new = {"session": 7, "pid": 27, "elevated": True}
        result, calls, comm = self.controller(
            self.route(), False, sessions=[6, 6, 7], registrations=[old, new, new],
            on_ping=[None, {"ok": True, "session": 7, "elevated": True}])
        self.assertEqual((result, calls), (True, []))
        self.assertEqual(self.client.try_call.call_count, 2)
        self.manager.do_refresh.assert_called_once_with(True)
        comm.child_session_connect.emit.assert_called_once_with()

    def test_session_vanishing_then_new_session_is_accepted(self):
        old = {"session": 6, "pid": 20, "elevated": True}
        new = {"session": 7, "pid": 27, "elevated": True}
        result, calls, comm = self.controller(
            self.route(), False, sessions=[6, 6, None, 7], registrations=[old, new, new],
            on_ping=[None, {"ok": True, "session": 7, "elevated": True}], start_timeout=3)
        self.assertEqual((result, calls), (True, []))
        self.manager.do_refresh.assert_called_once_with(True)
        comm.child_session_connect.emit.assert_called_once_with()

    def test_old_session_registration_is_not_contacted_after_relock(self):
        old = {"session": 6, "pid": 20, "elevated": True}
        result, calls, comm = self.controller(
            self.route(), False, sessions=[6, 6, 7], registrations=[old] * 10, reachable=False,
            start_timeout=2, user=True)
        self.assertEqual((result, calls, self.elapsed), (False, [], 2))
        self.assertEqual(self.client.try_call.call_count, 1)
        self.manager.do_refresh.assert_not_called()
        self.assertEqual(self.reason(comm), self.patches()._SESSION_LATE)

    def test_illegal_session_after_relock_still_rejected(self):
        for bad in (1, 0, -3, True, 7.0, "7"):
            with self.subTest(bad=bad):
                result, calls, comm = self.controller(self.route(), False, sessions=[7, 7, bad],
                                                      reachable=False)
                self.assertEqual((result, calls, self.elapsed), (False, [], .5))
                self.assertEqual(self.reason(comm), self.patches()._SESSION_CHANGED)

    def test_session_change_after_login_deadline_is_rejected(self):
        new = {"session": 7, "pid": 27, "elevated": True}
        result, calls, comm = self.controller(
            self.route(), False, sessions=[7, 7, 7, 8], registrations=[None] + [new] * 5,
            reachable=False, start_timeout=1, registration_timeout=3)
        self.assertEqual((result, calls, self.elapsed), (False, [], 1))
        self.assertEqual(self.reason(comm), self.patches()._SESSION_CHANGED)

    def test_hung_probe_is_capped_and_retried(self):
        import time as real_time

        class ProbeClient:
            instances = []
            def __init__(self, project_dir):
                self.project_dir = project_dir
                self.pings = 0
                ProbeClient.instances.append(self)
            def agent_info(self):
                return {"session": 7, "pid": 27, "elevated": True}
            def try_call(self, _):
                self.pings += 1
                real_time.sleep(.3)
                return {"ok": True, "session": 7, "elevated": True}

        shared = ProbeClient("project")
        with patch.object(self.patches(), "_PROBE_SLICE", .05, create=True):
            result, calls, _ = self.controller(self.route(), False, client_override=shared,
                                               start_timeout=2)
        self.assertEqual((result, calls), (False, []))
        self.assertEqual(shared.pings, 0)
        self.assertGreaterEqual(len(ProbeClient.instances), 4)

    def test_elevation_required_rejects_ordinary_registration(self):
        ordinary = {"session": 7, "pid": 27, "elevated": False}
        result, calls, _ = self.controller(self.route(), False, elevated=True,
                                           registrations=[ordinary] * 20,
                                           registration_timeout=1)
        self.assertEqual((result, calls), (False, []))
        self.assertEqual(self.elapsed, 1)

    def test_refresh_binding_change_never_launches(self):
        def replace_client(_):
            self.manager.child_session_client = lambda: object()

        result, calls, _ = self.controller(self.route(), False, refresh=replace_client)
        self.assertEqual((result, calls), (False, []))
        self.manager.do_refresh.assert_called_once_with(True)

    def test_blocking_independent_probe_does_not_block_shared_client(self):
        import time as real_time

        class ProbeClient:
            instances = []
            def __init__(self, project_dir):
                self.project_dir = project_dir
                self.info = {"session": 7, "pid": 27, "elevated": True}
                self.pings = 0
                ProbeClient.instances.append(self)
            def agent_info(self):
                return self.info
            def try_call(self, _):
                self.pings += 1
                if len(ProbeClient.instances) > 1:
                    real_time.sleep(.2)
                return {"ok": True, "session": 7, "elevated": True}

        shared = ProbeClient("project")
        # 当前会话的登记不再把等待缩短到登记期限，所以这里用很短的登录时限让探活来不及返回。
        result, calls, _ = self.controller(self.route(), False, client_override=shared,
                                           start_timeout=.05, registration_timeout=.05)
        self.assertEqual((result, calls), (False, []))
        self.assertEqual(shared.pings, 0)
        self.assertGreaterEqual(len(ProbeClient.instances), 2)

    def test_agent_replaced_around_refresh_or_unreachable_never_launches(self):
        start = {"session": 7, "pid": 20, "elevated": True}
        other = {"session": 7, "pid": 21, "elevated": True}
        for kwargs in (dict(reachable=False), dict(registrations=[None, None]), dict(sessions=[7, 7, 8]),
                       dict(registrations=[OSError()]), dict(registrations=[{"session": 7.0, "pid": 12}])):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.controller(self.route(), False, **kwargs)[:2], (False, []))
        for registrations in ([start, other], [start, start, other],
                              [{"session": 7, "pid": 20, "elevated": False}, other, other]):
            with self.subTest(registrations=registrations):
                self.assertEqual(self.controller(self.route(), False,
                                                 registrations=registrations)[:2], (True, []))

    def test_invalid_session_is_not_contacted(self):
        for bad in [True, False, 0, -1, 1, 7.0]:
            self.assertEqual(self.controller(self.route(), False, sessions=[bad])[:2], (False, []))
            self.client.try_call.assert_not_called()

    def test_cancel_while_waiting_and_late_reply(self):
        task = self.route()
        self.assertEqual(self.controller(task, False, registrations=[None],
                                         on_wait=task.config.clear)[:2], (False, []))
        self.client.try_call.assert_not_called()

        def slow_reply(_):
            self.elapsed = 1
            return {"session": 7, "ok": True}

        self.assertEqual(self.controller(self.route(), False, on_ping=slow_reply)[:2], (False, []))
        self.manager.do_refresh.assert_not_called()

    def test_shutdown_during_wait_does_not_retry(self):
        event = Mock()
        event.is_set.return_value = False
        event.wait.return_value = True
        result = self.controller(self.route(), False, registrations=[None], exit_event=event)
        self.assertEqual(result[:2], (False, []))
        event.wait.assert_called_once_with(0.5)
        self.client.try_call.assert_not_called()

    def test_agent_launch_waits_for_profile(self):
        from src.ui.ok_patches import _after_session_login

        class Tab:
            _disposed = False
            _logged_in = False
            view = SimpleNamespace(is_connected=True)
            _start_agent_launcher = Mock()

            def _on_login_complete(self):
                self._logged_in = True
                self._start_agent_launcher()

        start = Tab._start_agent_launcher
        start._kibo_after_login = False
        _after_session_login(Tab)
        _after_session_login(Tab)
        tab = Tab()
        tab._start_agent_launcher()
        start.assert_not_called()
        tab._on_login_complete()
        tab.view.is_connected = False
        tab._on_login_complete()
        start.assert_called_once_with(tab)

    def test_missing_login_notification_starts_agent_once_after_login(self):
        from src.ui.ok_patches import _after_session_login

        class Tab:
            _disposed = False
            _logged_in = True
            view = SimpleNamespace(is_connected=True)
            _start_agent_launcher = Mock()
            _on_login_complete = Mock()

        start = Tab._start_agent_launcher
        start._kibo_after_login = False
        _after_session_login(Tab)
        tab = Tab()
        from threading import Thread
        worker = Thread(target=tab._start_agent_launcher)
        worker.start()
        worker.join()
        start.assert_not_called()
        tab._start_agent_launcher()
        tab._start_agent_launcher()
        start.assert_called_once_with(tab)

    def test_status_fallback_starts_only_current_child_session_once_per_generation(self):
        from src.ui.ok_patches import _after_session_login, _fallback_agent_after_status

        class Tab:
            _disposed = False
            _logged_in = False
            _launch_generation = 4
            view = SimpleNamespace(is_connected=True)
            _start_agent_launcher = Mock()
            _on_login_complete = Mock()

        start = Tab._start_agent_launcher
        start._kibo_after_login = False
        _after_session_login(Tab)
        tab = Tab()
        with patch("ok.child_session.win_api.child_session_id", return_value=7), \
                patch("ok.child_session.win_api.current_session_id", return_value=1):
            _fallback_agent_after_status(tab, {"session": 7})
            _fallback_agent_after_status(tab, {"session": 7})
            self.assertEqual(start.call_count, 1)
            tab._launch_generation = 5
            _fallback_agent_after_status(tab, {"session": 7})
        self.assertEqual(start.call_count, 2)

    def test_not_started_while_it_still_asks_for_the_password(self):
        """一次登录只起一回。停在输密码时就起掉，等他填好就没有人再起了：桌面看得到，助手永远不来。"""
        from src.ui import ok_patches
        now, user = [100.], [False]
        tab = SimpleNamespace(_disposed=False, _logged_in=False, _launch_generation=4, view=SimpleNamespace(is_connected=True), _start_agent_launcher=Mock(), _kibo_began=95.)
        with patch("ok.child_session.win_api.child_session_id", return_value=7), patch("ok.child_session.win_api.current_session_id", return_value=1), \
                patch("src.kibo.child_apps.has_user", side_effect=lambda _session: user[0]), patch.object(ok_patches.time, "monotonic", lambda: now[0]):
            look = lambda: ok_patches._fallback_agent_after_status(tab, {"session": 7})
            look()
            tab._start_agent_launcher.assert_not_called()
            user[0] = True
            look()
            tab._start_agent_launcher.assert_called_once_with()
            user[0], now[0] = False, 300.
            look()
            self.assertEqual(2, tab._start_agent_launcher.call_count, "万一是 Windows 说错了，也不能永远不起")

    def test_status_fallback_rejects_unknown_or_main_session(self):
        from src.ui.ok_patches import _after_session_login, _fallback_agent_after_status

        class Tab:
            _disposed = False
            _logged_in = False
            _launch_generation = 1
            view = SimpleNamespace(is_connected=True)
            _start_agent_launcher = Mock()
            _on_login_complete = Mock()

        start = Tab._start_agent_launcher
        start._kibo_after_login = False
        _after_session_login(Tab)
        tab = Tab()
        for child, main in ((8, 1), (1, 1), (None, 1)):
            with self.subTest(child=child, main=main), \
                    patch("ok.child_session.win_api.child_session_id", return_value=child), \
                    patch("ok.child_session.win_api.current_session_id", return_value=main):
                _fallback_agent_after_status(tab, {"session": 7})
        start.assert_not_called()

    def test_signed_in_again_while_the_last_helper_is_still_being_started(self):
        """上一回登录起助手的还没走完，又登了一回：框架那时什么都不做就回来。不能记成起过了，等它走完再起。"""
        from src.ui.ok_patches import _after_session_login, _fallback_agent_after_status

        class Tab:
            _disposed = _logged_in = False
            _launch_generation = 2
            _launching_agent = True
            view = SimpleNamespace(is_connected=True)
            _start_agent_launcher = Mock()
            _on_login_complete = Mock()

        launch = Tab._start_agent_launcher
        launch._kibo_after_login = False
        _after_session_login(Tab)
        tab = Tab()
        tab._kibo_login_signal = True
        tab._start_agent_launcher()
        launch.assert_not_called()
        self.assertEqual((False, False), (tab._kibo_agent_started, tab._kibo_login_signal))
        tab._launching_agent = False
        with patch("ok.child_session.win_api.child_session_id", return_value=7), patch("ok.child_session.win_api.current_session_id", return_value=1):
            _fallback_agent_after_status(tab, {"session": 7})
        launch.assert_called_once()

    def test_status_fallback_ignores_tab_without_optional_launcher(self):
        from src.ui.ok_patches import _fallback_agent_after_status

        class Tab:
            _disposed = False
            _launch_generation = 1
            view = SimpleNamespace(is_connected=True)

        tab = Tab()
        with patch("ok.child_session.win_api.child_session_id", return_value=7), \
                patch("ok.child_session.win_api.current_session_id", return_value=1):
            _fallback_agent_after_status(tab, {"session": 7})
        self.assertFalse(getattr(tab, "_kibo_agent_started", False))


class DressTest(unittest.TestCase):
    def test_someone_watches_which_version_the_game_is(self):
        """自己开游戏的人不经过软件，要有人替他看着。窗口画出来以后才开始，放在后台，退出时跟着走。"""
        from threading import Event, current_thread, main_thread
        from ok import og
        from src.ui import ok_patches
        window, later, began, done = SimpleNamespace(exit_event=Event()), [], [], Event()

        def watch(manager, leaving, each):
            began.append((manager(), leaving, each, current_thread() is main_thread()))
            done.set()
        with patch("PySide6.QtCore.QTimer.singleShot", lambda ms, _window, call: later.append((ms, call))), patch.object(og, "device_manager", "设备", create=True), \
                patch("src.ui.mode.install", return_value=None), patch("src.ui.window_fixes.install"), patch("src.ui.account_watch.install"), \
                patch("src.ui.GuideTab.install_guide"), patch("src.ui.floating.start"), patch("src.ui.ai_door.Door"), patch("src.kibo.game_launcher.watch_version", watch):
            ok_patches.dress(window)
            self.assertEqual([], began)
            for ms, call in later:
                self.assertGreater(ms, 0)
                call()
            self.assertTrue(done.wait(5))
        from src.tasks.AIControlTask import rest_digits
        self.assertEqual([("设备", window.exit_event, rest_digits, False)], began)


class SmallBoxTests(unittest.TestCase):
    def test_words_can_be_read_whatever_windows_is_set_to(self):
        """玩家 2026-12-24 的截图：Windows 浅色、软件深色，「去捡蛋」那个小弹窗浅字压在浅底上。真的画出来，量字和底差多少。"""
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox, QPushButton, QWidget
        from ok.ui.qt.kit.theme import Theme, contrast_ratio, theme
        from src.ui import ok_patches
        from src.ui.panels import style
        app = QApplication.instance() or QApplication([])
        ok_patches.small_boxes_follow_the_theme()
        was, mode = app.palette(), theme._mode
        self.addCleanup(app.setPalette, was)
        self.addCleanup(theme.set_theme, mode)
        for system, window, ink in (("浅色", "#f3f3f3", "#000000"), ("深色", "#202020", "#ffffff")):
            palette = QPalette()
            for role in (QPalette.Window, QPalette.Base, QPalette.Button):
                palette.setColor(role, QColor(window))
            for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
                palette.setColor(role, QColor(ink))
            app.setPalette(palette)
            for ours in (Theme.DARK, Theme.LIGHT):
                theme.set_theme(ours)
                host = QWidget()
                style(host)
                parent = QWidget(host)
                entry = QInputDialog(parent)
                entry.setLabelText("路线名称")
                for box in (QMessageBox(QMessageBox.NoIcon, "去捡蛋", "现在还不知道哪里有蛋。", QMessageBox.Yes | QMessageBox.No, parent), entry):
                    with self.subTest(windows=system, ours=ours.value, box=type(box).__name__):
                        box.show()
                        app.processEvents()
                        picture = box.grab().toImage()
                        words = box.palette().color(QPalette.WindowText)
                        self.assertGreater(contrast_ratio(words, picture.pixelColor(2, 2)), 7.)
                        for button in box.findChildren(QPushButton):
                            at = button.mapTo(box, button.rect().topLeft())
                            self.assertGreater(contrast_ratio(button.palette().color(QPalette.ButtonText), picture.pixelColor(at.x() + 8, at.y() + 5)), 7., button.text())
                        box.close()
                host.deleteLater()


class ChannelAfterStopTest(unittest.TestCase):
    """按过停止以后，AI 通道要等有人亲手打开一次，才又会自己打开。"""

    def test_opening_it_by_hand_ends_the_wait_although_it_makes_the_app_busy(self):
        """2026-12-22 实机：停止以后从别处打开过，忙完一件事它还是不自己回来：通道开着就算在忙，先看忙不忙就永远问不到「打开过没有」。"""
        from src.ui import ok_patches
        ai = SimpleNamespace(enabled=False)
        executor = SimpleNamespace(current_task=None, exclusive_owner=None, onetime_tasks=[ai])
        with patch.object(ok_patches, "_ai_hold", True):
            self.assertTrue(ok_patches._ai_waits(executor, ai))          # 停着
            ai.enabled, executor.current_task = True, ai                 # 有人亲手打开
            self.assertTrue(ok_patches._ai_waits(executor, ai))          # 正开着，不用再开
            ai.enabled, executor.current_task = False, None              # 别的任务来了，它让出、任务做完
            self.assertFalse(ok_patches._ai_waits(executor, ai))


if __name__ == "__main__":
    unittest.main()
