"""首页的离屏回归：人话状态、三项设置和开始停止。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tests import _floating_env as env

from PySide6.QtWidgets import QApplication


def make_task(**config):
    return SimpleNamespace(config=dict(config), enabled=False, paused=False, info={})


class HomeViewTest(unittest.TestCase):
    def test_long_lost_position_points_at_the_minimap_setting(self) -> None:
        from src.ui.HomeTab import LOST_HINT_S, view

        base = dict(window=True, located=False, region=None, risk=True, running=False, pending=False, paused=False)
        self.assertNotIn("锁定方向", view(**base, lost_for=LOST_HINT_S - 1).place[1])
        hint = view(**base, lost_for=LOST_HINT_S + 5).place[1]
        self.assertIn("锁定方向", hint)
        self.assertIn("35 秒", hint)
        self.assertNotIn("锁定方向", view(**dict(base, located=True), lost_for=99).place[1])

    def test_states_read_as_plain_words(self) -> None:
        from src.ui.HomeTab import view

        fresh = view(window=False, located=False, region=None, risk=False, running=False, pending=False, paused=False)
        self.assertEqual(fresh.button, "开始跑图")
        self.assertIn("第 3 条", fresh.detail)
        self.assertFalse(fresh.game[0])
        ready = view(window=True, located=True, region="fls", risk=True, running=False, pending=False, paused=False)
        self.assertEqual(ready.headline, "准备好了")
        self.assertIn("弗利斯城邦", ready.place[1])
        running = view(window=True, located=True, region="xysg", risk=True, running=True, pending=False,
                       paused=False, progress="新芽山谷 第 1/3 段 · 点 3/51")
        self.assertEqual(running.button, "停止")
        self.assertIn("3/51", running.detail)
        pending = view(window=False, located=False, region=None, risk=True, running=False, pending=True, paused=False)
        self.assertEqual(pending.button, "停止")
        lost = view(window=True, located=False, region=None, risk=True, running=False, pending=False, paused=False)
        self.assertIn("小地图", lost.place[1])


class HomeTabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def page(self, task):
        from src.ui import HomeTab as home

        page = home.HomeTab()
        self.addCleanup(page.deleteLater)
        page.task = lambda: task
        page.marks = lambda: 0
        page._pending = lambda _task: False
        page.refresh()
        return page, home

    def test_registered_first_and_named(self) -> None:
        from src.config import config

        self.assertEqual(config["custom_tabs"][0], ["src.ui.HomeTab", "HomeTab"])

    def test_start_is_refused_until_risk_is_ticked(self) -> None:
        task = make_task()
        page, home = self.page(task)
        with patch("ok.ui.qt.tasks.tasks_page.start_task") as start:
            page._toggle()
        start.assert_not_called()
        self.assertIn("第 3 条", page.headline.text())
        page.agree.setChecked(True)
        self.assertIs(task.config[home.RISK], True)
        with patch("ok.ui.qt.tasks.tasks_page.start_task") as start:
            page._toggle()
        start.assert_called_once()
        self.assertEqual(task.config[home.SOURCE], home.FULL_MAP)
        self.assertEqual(task.config[home.REGION], home.BOTH)

    def test_choice_writes_the_three_basic_settings(self) -> None:
        from src.tasks import KiboRouteTask as route

        task = make_task(**{"从第几段开始": 4})
        page, home = self.page(task)
        self.assertEqual((home.FULL_MAP, home.BOTH), (route.FULL_MAP, route.BOTH_MAPS))
        self.assertTrue(set(route.FULL_REGIONS) <= set(page.choices))
        page._choose("新芽山谷")
        self.assertEqual(task.config[home.REGION], "新芽山谷")
        self.assertEqual(task.config[home.SOURCE], route.FULL_MAP)
        self.assertEqual(task.config[home.FIRST], 1)

    def test_running_task_shows_stop_and_locks_choices(self) -> None:
        task = make_task(**{"我已了解键鼠模拟的封号风险": True})
        task.enabled = True
        page, _ = self.page(task)
        self.assertEqual(page.go.text(), "停止")
        self.assertFalse(page.choices["新芽山谷"].isEnabled())
        page.settled.at = 0.                                    # 「停止」已经显示了一会儿
        with patch("src.ui.actions.stop_all") as stop:         # 走统一的停止，界面才知道是人停的
            page._toggle()
        stop.assert_called_once_with()

    def _flying(self, progress="新芽山谷 第 2/5 段 · 点 3/51"):
        from src.ui import HomeTab as home
        self.now, self.route = 100., make_task(**{home.RISK: True, home.SOURCE: home.FULL_MAP})
        self.route.enabled, self.route.info = True, {"进度": progress}
        self.game = self.enterContext(patch.object(home.actions, "game_open", return_value=True))
        self.enterContext(patch.object(home.time, "monotonic", lambda: self.now))
        self.enterContext(patch.object(home.actions, "_now", lambda: self.now))
        self.pause = self.enterContext(patch.object(home.actions, "pause_run", side_effect=lambda: setattr(self.route, "paused", True)))
        self.hold = self.enterContext(patch.object(home.actions, "on_hold", side_effect=lambda: self.route.enabled and self.route.paused))
        self.resume = self.enterContext(patch.object(home.actions, "resume_run", return_value=""))
        self.stop = self.enterContext(patch.object(home.actions, "stop_all"))
        page, _ = self.page(self.route)
        self.now += 2
        return page

    def test_stopping_before_it_is_done_asks_once(self) -> None:
        """主人改成先暂停再问。不能再等 15 秒当他同意继续，第二下哪怕连点也停。"""
        page = self._flying()
        env.push(page.go)
        self.pause.assert_called_once_with()
        self.hold.assert_called()
        self.stop.assert_not_called()
        self.assertIn("已暂停", page.headline.text())
        self.assertEqual(("接着跑", "就停在这里"), (page.resume.text(), page.go.text()))
        self.assertFalse(page.resume.isHidden())
        self.assertIn("路线还没飞完", page.detail.text())
        self.assertIn("3 分钟", page.detail.text())
        self.assertIn("4 段", page.detail.text(), "第 2/5 段还没跑到头，连现在这段在内还剩四段")
        env.push(page.go)
        self.stop.assert_called_once_with()
        self.assertTrue(page.resume.isHidden())
        self.assertFalse(page.stop_timer.isActive())
        self.resume.assert_not_called()

    def test_hidden_confirmation_still_ends_at_three_minutes(self):
        page = self._flying("回头看 没看清的特殊奇波")
        page.show()
        env.push(page.go)
        self.assertIn("没看清的特殊奇波", page.detail.text())
        self.assertNotIn("看完就跑完了", page.detail.text(), "后面多半还要补漏")
        self.assertTrue(page.stop_timer.isActive())
        self.assertEqual(180000, page.stop_timer.interval())
        self.now += 16
        page.refresh()
        page.hide()
        self.assertTrue(page.stop_timer.isActive())
        self.now += 163
        page.show()
        page.hide()
        self.addCleanup(page.close)
        self.stop.assert_not_called()
        self.now += 1
        page.stop_timer.timeout.emit()
        self.stop.assert_called_once_with()
        self.resume.assert_not_called()
        self.assertFalse(page.stop_timer.isActive())
        page.refresh()
        self.assertTrue(page.resume.isHidden())
        self.stop.assert_called_once_with()

    def test_resume_only_on_explicit_click_while_still_paused(self):
        page = self._flying()
        env.push(page.go)
        self.now += 10
        page.refresh()
        self.resume.assert_not_called()
        env.push(page.resume)
        self.resume.assert_called_once_with()
        self.stop.assert_not_called()
        self.assertFalse(page.stop_timer.isActive())
        self.assertTrue(page.resume.isHidden())

    def test_stale_confirmation_never_restarts_or_stops_another_run(self):
        page = self._flying()
        env.push(page.go)
        self.route.paused = False
        env.push(page.resume)
        self.now += 180
        page.stop_timer.timeout.emit()
        self.resume.assert_not_called()
        self.stop.assert_not_called()
        self.assertTrue(page.resume.isHidden())

    def test_resume_at_timeout_means_stop(self):
        page = self._flying()
        env.push(page.go)
        self.now += 180
        env.push(page.resume)
        self.stop.assert_called_once_with()
        self.resume.assert_not_called()

    def test_later_manual_pause_does_not_inherit_the_timer(self):
        page = self._flying()
        self.route._paused_at = self.now
        env.push(page.go)
        self.now += 180
        self.route._paused_at = self.now - 1            # 离开首页时已经接着跑过一次，又按了普通暂停键
        page.stop_timer.timeout.emit()
        self.stop.assert_not_called()
        self.assertFalse(page.stop_timer.isActive())

    def test_explicit_stop_cancels_a_resume_from_elsewhere(self):
        page = self._flying()
        env.push(page.go)
        self.route.paused = False                      # 按键刚刚继续，画面还没来得及变
        env.push(page.go)
        self.stop.assert_called_once_with()
        self.resume.assert_not_called()

    def test_resume_refuses_withdrawn_consent_and_lost_game(self):
        from src.ui import HomeTab as home
        page = self._flying()
        for why in ("risk", "out", "lost"):
            with self.subTest(why=why):
                self.stop.reset_mock()
                self.route.paused, self.route.config[home.RISK] = False, True
                self.route.info["跑图状态"] = ""
                page.refresh()
                self.now += 2
                env.push(page.go)
                self.route.config[home.RISK] = why != "risk"
                if why == "lost":
                    self.route.info["跑图状态"] = "后台桌面断了，停在原地等它接上"
                with patch.object(home.kicked, "held", return_value=True if why == "out" else None):
                    env.push(page.resume)
                self.resume.assert_not_called()
                self.stop.assert_called_once_with()

    def test_counts_only_marks_this_trip_has_not_revisited(self):
        from src.kibo.map_service import MapService
        page = self._flying("回头看 没看清的特殊奇波")
        self.route._run_summary = SimpleNamespace(maps={"xysg": object()}, looked={"old": False})
        marks = [{"region": "xysg", "id": key} for key in ("old", "one", "two")] + [{"region": "fls", "id": "other"}]
        with patch.object(MapService, "running", return_value=SimpleNamespace(kibo_marks=SimpleNamespace(likely=lambda: marks))):
            env.push(page.go)
        self.assertIn("2 只特殊奇波没看清", page.detail.text())
        env.push(page.go)

    def test_wait_until_still_and_never_resume_a_lost_game(self):
        page = self._flying()
        self.route._fronting = False
        env.push(page.go)
        self.assertTrue(self.route.paused)
        self.assertTrue(page.resume.isHidden())
        self.assertNotIn("已暂停", page.headline.text())
        self.route._fronting = True
        page.refresh()
        self.assertFalse(page.resume.isHidden())
        self.game.return_value = False
        env.push(page.resume)
        self.resume.assert_not_called()
        self.stop.assert_called_once_with()

    def test_pause_refused_or_failed_stops_instead(self):
        page = self._flying()
        for failure in (None, RuntimeError("不能暂停")):
            with self.subTest(failure=failure):
                self.pause.side_effect = failure
                self.stop.reset_mock()
                self.now += 2
                env.push(page.go)
                self.stop.assert_called_once_with()
                self.assertTrue(page.resume.isHidden())
                self.assertFalse(page.stop_timer.isActive())
                self.resume.assert_not_called()

    def test_other_stops_still_do_not_ask(self):
        page = self._flying()
        for more in (dict(进度="新芽山谷 第 1/3 段 · 点 3/51", 跑图状态="游戏掉线，正在重开游戏"),
                     dict(进度="新芽山谷 第 1/3 段 · 点 3/51", 跑图状态="后台桌面断了，停在原地等它接上"),
                     dict(进度="新芽山谷 第 1/19 个蛋"), dict(进度="回头看 漏看的地方"), dict(进度=""), dict(进度="新芽山谷 第 1/3 段", 已暂停=True)):
            with self.subTest(more=more):
                self.stop.reset_mock()
                self.route.paused, self.route.info = bool(more.get("已暂停")), more
                page.refresh()
                self.now += 2
                env.push(page.go)
                self.stop.assert_called_once_with()
                self.pause.assert_not_called()
                self.resume.assert_not_called()

    def test_click_meant_for_start_never_stops(self) -> None:
        """2026-12-22 真出过：软件启动时卡了五秒，主人对着「开始跑图」点下去，这时已经自动在排队开始，结果被当成了停止。"""
        task = make_task(**{"我已了解键鼠模拟的封号风险": True})
        with patch("src.ui.actions.stop_all") as stop, patch("ok.ui.qt.tasks.tasks_page.start_task") as start:
            page, home = self.page(task)
            self.assertEqual("开始跑图", page.go.text())
            page._pending = lambda _task: True                 # 点下去的时候按钮上写的还是「开始跑图」
            page._toggle()
            self.assertEqual("停止", page.go.text())
            page._toggle()                                     # 按钮刚换成「停止」，手还没反应过来
            stop.assert_not_called()
            start.assert_not_called()
            page.settled.at = 0.
            page._toggle()
            stop.assert_called_once_with()

    def test_words_match_what_is_on_the_screen(self) -> None:
        """小地图在左上角；时间是估的要说明；停止键真的是停止。"""
        from src.ui.HomeTab import CHOICES, view
        lost = view(window=True, located=False, region=None, risk=True, running=False, pending=False, paused=False)
        self.assertIn("左上角", lost.place[1])
        for _, _, note in CHOICES:
            self.assertIn("先估", note)
        paused = view(window=True, located=True, region="xysg", risk=True, running=True, pending=False, paused=True)
        self.assertNotIn("F9", paused.detail)
        page, _ = self.page(make_task())
        self.assertNotIn("启动按钮", page.tip.text())
        self.assertNotIn("F9", page.tip.text())                   # 没有停止键时不写
        page.window().run_bar = SimpleNamespace(hotkey=lambda: "F10")
        page.refresh()
        self.assertIn("按 F10 也能停", page.tip.text())

    def test_message_stays_long_enough_to_read(self) -> None:
        """首页每秒刷新一次，提醒的话以前一秒就被盖掉。"""
        from src.ui import HomeTab as home
        now = [100.]
        with patch.object(home.time, "monotonic", lambda: now[0]):
            page, _ = self.page(make_task())
            page._toggle()
            page.refresh()
            self.assertIn("第 3 条", page.headline.text())
            now[0] += home.NOTE_S + 1
            page.refresh()
            self.assertEqual("还差一步", page.headline.text())

    def test_another_route_is_not_swapped_without_a_word(self) -> None:
        task = make_task(**{"我已了解键鼠模拟的封号风险": True, "路线来源": "路线文件", "路线文件": "a.json"})
        page, home = self.page(task)
        with patch("ok.ui.qt.tasks.tasks_page.start_task") as start:
            page._toggle()
            start.assert_not_called()
            self.assertEqual("路线文件", task.config[home.SOURCE])
            page.refresh()
            self.assertIn("路线文件", page.detail.text())
            page._toggle()
            start.assert_called_once()
        self.assertEqual(home.FULL_MAP, task.config[home.SOURCE])

    def test_asks_again_when_the_page_was_left_in_between(self) -> None:
        task = make_task(**{"我已了解键鼠模拟的封号风险": True, "路线来源": "路线文件"})
        page, _ = self.page(task)
        with patch("ok.ui.qt.tasks.tasks_page.start_task") as start:
            page._toggle()
            page.hide()
            page.show()
            page.hide()
            page._toggle()
        start.assert_not_called()

    def test_starting_in_the_middle_is_written_down(self) -> None:
        task = make_task(**{"我已了解键鼠模拟的封号风险": True, "路线来源": "整图全覆盖", "整图地图": "新芽山谷", "从第几段开始": 3})
        page, home = self.page(task)
        self.assertFalse(page.later.isHidden())
        self.assertIn("第 3 段", page.later_text.text())
        page.from_start.clicked.emit()
        self.assertEqual(1, task.config[home.FIRST])
        self.assertTrue(page.later.isHidden())
        task.config[home.FIRST], task.enabled = 3, True
        page.refresh()
        self.assertTrue(page.later.isHidden())                    # 已经在跑，进度里写着第几段

    def test_narrow_window_stacks_rows_instead_of_clipping(self) -> None:
        from PySide6.QtWidgets import QBoxLayout
        page, home = self.page(make_task())
        page.fit(home.NARROW - 1)
        self.assertEqual(page._choices.direction(), QBoxLayout.Direction.TopToBottom)
        self.assertEqual(page._found.direction(), QBoxLayout.Direction.TopToBottom)
        page.fit(home.NARROW + 200)
        self.assertEqual(page._choices.direction(), QBoxLayout.Direction.LeftToRight)
        self.assertTrue(page.risk.text.wordWrap())
        self.assertEqual(page.agree.text(), "")
        self.assertIn("封号", page.risk.text.text())


if __name__ == "__main__":
    unittest.main()
