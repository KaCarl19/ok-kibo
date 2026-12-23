"""任务正在跑的时候拿来拿去，任务不受影响；每个小窗上都有「停止」。用框架真的执行器、任务和事件总线。"""
import time
import unittest
from unittest.mock import patch

from tests import _floating_env as env      # 要排在 ok 前面：它先换好工作目录
from ok import BaseTask, TaskExecutor
from src.ui import actions

load_tests = env.own_process(__name__)
ROUNDS = 25


class BeatTask(BaseTask):
    """每 5 毫秒干一次活，记下时间、报一次进度。相当于跑图任务的主循环。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "节拍任务"
        self.beats, self.stop_after = [], 0

    def run(self):
        from ok.ui.qt.Communicate import communicate
        while time.monotonic() < self.stop_after:
            self.sleep(0.005)
            self.next_frame()
            self.beats.append(time.monotonic())
            self.info["进度"] = len(self.beats)
            if len(self.beats) % 10 == 0:
                communicate.task.emit(self)
        self.info["跑图状态"] = "跑完了"


class WhileRunning(env.Case):
    tabs = env.ALL

    def setUp(self):
        super().setUp()
        from ok import og
        from ok.util.GlobalConfig import GlobalConfig
        self.executor = TaskExecutor(self.env.devices, exit_event=self.env.exit_event, global_config=GlobalConfig([]),
                                     config={"locale": "zh_CN"}, config_folder="configs")
        self.beat = BeatTask(executor=self.executor, app=self.env.app)
        self.beat.config = {}
        self.executor.onetime_tasks = [self.beat]
        og.executor = self.window.executor = self.executor
        self.window.tasks_page.refresh_tasks()
        self.addCleanup(self.stop)

    def stop(self):
        self.beat.disable()
        self.env.exit_event.set()
        if self.executor.thread is not None:
            self.executor.thread.join(5)

    def wait(self, done, seconds=5):
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            env.pump(0.01)
        self.assertTrue(done())

    def start(self, seconds):
        self.beat.stop_after = time.monotonic() + seconds
        self.beat._enabled = True
        self.executor.start()
        self.wait(lambda: self.beat.beats)

    @staticmethod
    def gaps(beats):
        return sorted(b - a for a, b in zip(beats, beats[1:]))

    def test_task_keeps_its_pace_while_pages_fly_around(self):
        from ok.ui.qt.Communicate import communicate
        pages = [self.page(name) for name in
                 ("TasksPage", "HomeTab", "MapTab", "DailyPatrolTab", "EggsTab", "RoutePlanTab", "LogPage")]
        heard = []
        communicate.task.connect(heard.append)
        self.addCleanup(communicate.task.disconnect, heard.append)
        self.start(60)
        begin, started, longest = len(self.beat.beats), time.monotonic(), 0.0
        for index in range(ROUNDS):
            page = pages[index % len(pages)]
            tick = time.perf_counter()
            self.host.detach(page)
            longest = max(longest, time.perf_counter() - tick)
            env.pump(0.01)
            tick = time.perf_counter()
            self.assertTrue(self.host.dock(page, show=index % 2 == 0))
            longest = max(longest, time.perf_counter() - tick)
            env.pump(0.01)
        elapsed = time.monotonic() - started
        self.assertTrue(self.beat.running and self.beat.enabled)      # 拿了这么多次，任务还在跑
        self.assertFalse(self.executor.paused)
        during = self.beat.beats[begin:]
        self.beat.stop_after = 0
        self.wait(lambda: not self.beat.running)
        self.assertEqual("跑完了", self.beat.info["跑图状态"])            # 正常收尾，不是被打断
        self.assertGreater(len(heard), 5)
        gaps = self.gaps(during)
        print(f"\n  {elapsed:.1f} 秒里搬了 {ROUNDS * 2} 次：任务走了 {len(during)} 拍，间隔中位 {gaps[len(gaps) // 2] * 1000:.0f} 毫秒、"
              f"最长 {gaps[-1] * 1000:.0f} 毫秒；搬一次最多占住界面 {longest * 1000:.0f} 毫秒", flush=True)
        self.assertLess(gaps[-1], 1.0)
        self.assertGreater(len(during), 100)

    def test_tasks_page_outside_still_shows_live_progress(self):
        page = self.window.tasks_page
        self.start(20)
        frame = self.out(page)
        env.pump(0.1)
        self.assertIs(page.rows[self.beat].window(), frame)

    def test_stop_in_a_small_window_really_stops_the_task(self):
        self.enterContext(patch.object(actions, "FLIP_S", 0))          # 刚冒出来的那一会儿点了不算，另有一条专门查
        self.start(20)
        frames = [self.out(self.page(name)) for name in ("MapTab", "HomeTab")]
        for frame in frames:
            self.assertTrue(frame.stop_strip.isVisible())
            self.assertIn("节拍任务", frame.stop_strip.text.text())
        env.press(frames[0].stop_strip.stop_button)
        self.wait(lambda: not self.beat.running)
        self.assertFalse(self.beat.enabled)
        self.assertFalse(any(frame.stop_strip.isVisible() for frame in frames))     # 每个小窗上的都跟着收

    def test_window_actions_never_touch_the_executor(self):
        """拿、放、锁、换透明度、一直在最前面、放回去，都不该碰到开始、暂停、停止。"""
        calls = []
        names = ("start", "pause", "stop", "stop_current_task", "enqueue_onetime_task", "acquire_exclusive", "submit")
        with patch.multiple(self.executor, **{name: (lambda *_a, _n=name, **_k: calls.append(_n)) for name in names}):
            self.host.set_unlocked(True)
            for name in ("HomeTab", "MapTab"):
                frame = self.out(self.page(name))
                frame.set_pinned(True)
                frame.set_opacity(0.7)
                frame.showMinimized()
                self.window.switch_to(self.page(name))
            self.host.dock_all()
            self.host.set_unlocked(False)
        self.assertEqual(calls, [])


class StopStrip(env.Case):
    """小窗顶上那一条：有在做的事才出现，写着在做什么。有「停止」就一定停得掉。"""

    def setUp(self):
        super().setUp()
        self.frame = self.out(self.page("MapTab"))
        self.strip = self.frame.stop_strip

    def test_a_click_meant_for_something_else_does_not_stop(self):
        """那一条刚冒出来就点到的，手是冲着下面原来的东西去的，不算。过一会儿再点就停。停止键不受限制，它不走这里。"""
        now = [100.]
        self.enterContext(patch.object(actions, "_now", lambda: now[0]))
        self.task.enabled = True
        self.host.tick()
        env.press(self.strip.stop_button)
        self.assertTrue(self.task.enabled and self.strip.isVisible())
        now[0] += actions.FLIP_S + .01
        self.host.tick()
        env.press(self.strip.stop_button)
        self.assertFalse(self.task.enabled or self.strip.isVisible())

    def test_not_there_when_nothing_is_running(self):
        self.assertFalse(self.strip.isVisible())

    def test_shows_up_within_a_second_or_so(self):
        self.task.enabled = True
        env.pump(1.2)
        self.assertTrue(self.strip.isVisible())
        self.task.enabled = False
        env.pump(1.2)
        self.assertFalse(self.strip.isVisible())

    def test_says_what_is_going_on_and_can_always_stop_it(self):
        """顶上写着有事在做，点了「停止」就得真的停下；和停止键调的是同一个函数。"""
        controller, executor = self.env.app.start_controller, self.env.executor
        self.enterContext(patch.object(actions, "FLIP_S", 0))
        cases = (("自动跑图", lambda: setattr(self.task, "enabled", True)), ("AI 操控通道", lambda: setattr(self.ai, "enabled", True)),
                 ("正在打开游戏", lambda: controller.pending.append(self.task)), ("正在打开游戏", lambda: setattr(controller, "starting", True)),
                 ("别的程序", lambda: setattr(executor, "exclusive_owner", "mcp:别的程序")), ("5 秒后开始", self.count_down))
        for words, begin in cases:
            with self.subTest(words=words):
                begin()
                self.host.tick()
                self.assertTrue(self.strip.isVisible())
                self.assertIn(words, self.strip.text.text())
                env.press(self.strip.stop_button)
                self.assertEqual("", self.f.doing())
                self.assertFalse(self.strip.isVisible())
                self.assertFalse(self.task.enabled or self.ai.enabled or controller.pending or controller.starting
                                 or executor.exclusive_owner or actions.counting())

    def count_down(self):
        """用自己的桌面跑：点了开始先数五秒。"""
        self.task.config[actions.RISK] = True
        with patch.object(self.env.devices, "uses_child_session", return_value=False):
            self.assertEqual("", actions.start_run(self.window))

    def test_long_sentence_is_shortened_not_cut(self):
        self.task.name = "名字特别长的一个任务，长到小窗里一行写不下"
        self.task.enabled = True
        self.frame.resize(self.frame.minimumSize())
        self.host.tick()
        env.pump(0.02)
        self.assertTrue(self.strip.text.text().endswith("…"))
        self.assertIn("写不下」正在运行", self.strip.text.toolTip())
        self.assertGreaterEqual(self.strip.stop_button.width(), self.strip.stop_button.minimumSizeHint().width())

    def test_paused_task_is_not_called_running(self):
        self.task.enabled = self.task.paused = True
        self.host.tick()
        self.assertIn("暂停", self.strip.text.text())

    def test_names_the_stop_key_the_user_really_has(self):
        options = self.window.run_bar.basic_options
        self.addCleanup(options.__setitem__, "Start/Stop", options["Start/Stop"])
        self.task.enabled = True
        for key, hint in (("F9", "F9"), ("F11", "F11"), ("None", "")):
            options["Start/Stop"] = key
            self.host.tick()
            self.assertEqual(hint, self.strip.stop_button.hint())

    def test_small_messages_do_not_cover_the_stop_button(self):
        from ok.ui.qt.kit import show_toast
        self.task.enabled = True
        self.host.tick()
        toast = show_toast(self.page("MapTab"), "测试提示", duration=0)
        env.pump(0.02)
        self.assertGreaterEqual(toast.y(), self.strip.geometry().bottom())
        self.task.enabled = False
        self.host.tick()
        self.assertLess(toast.y(), self.f.TITLE_BAR_HEIGHT + 10)

    def test_does_not_poll_when_every_page_is_home(self):
        self.assertTrue(self.host.beat.isActive())
        self.host.dock_all()
        self.assertFalse(self.host.beat.isActive())

    def test_risk_box_is_still_required_outside(self):
        """安全规则不因拿出去而变松：没勾风险说明，小窗里的「开始跑图」照样不让开始。"""
        from src.ui.HomeTab import RISK
        home = self.page("HomeTab")
        self.out(home)
        with patch("ok.ui.qt.tasks.tasks_page.start_task") as started:
            home.go.clicked.emit()
            started.assert_not_called()
            self.assertIn("第 3 条", home.headline.text())
            home.agree.setChecked(True)
            self.assertIs(self.task.config[RISK], True)
            home.go.clicked.emit()
            started.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
