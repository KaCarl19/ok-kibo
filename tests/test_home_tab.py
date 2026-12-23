"""首页的离屏回归：人话状态、三项设置和开始停止。"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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
