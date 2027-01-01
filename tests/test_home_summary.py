"""离屏核对新手第一趟、跑图中能看到的消息。"""
import re

from PySide6.QtWidgets import QAbstractButton, QLabel

from tests import _floating_env as env
from tests.test_home_panels import Board, Home, inside, words
from tests.test_ui_state import running

load_tests = env.own_process(__name__)


class FirstRun(Home):
    def test_keep_the_four_explicit_actions_and_readable_instructions(self):
        self.window.resize(1280, 720)
        self.tick()
        panel = self.start

        def words():
            labels = panel.findChildren(QLabel)
            buttons = [b for b in panel.findChildren(QAbstractButton) if not any(l.text() == b.text() for l in b.findChildren(QLabel))]
            return "".join(w.text() for w in labels + buttons if w.isVisible() and not w.visibleRegion().isEmpty())

        steps = [words()]
        for message in ("先自己打开游戏", "手柄要先断开", "登录密码", "最多 3 分钟"):
            self.assertIn(message, steps[0])
        self.tap(panel.option_buttons[0])
        steps.append(words())
        for message in ("长按跳跃", "锁定方向", "蝴蝶坐骑", "传送点"):
            self.assertIn(message, steps[1])
        self.tap(panel.go)
        steps.append(words())
        self.assertFalse(panel.agree.isChecked())
        self.assertIn("我已了解键鼠模拟的封号风险", steps[2])
        self.agree()
        steps.append(words())
        for step in steps[2:]:
            self.assertIn("可能因此封你的号", step)
            self.assertIn("F9", step)
        self.assertLess(len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", "".join(steps))), 850)
        self.tap(panel.go)
        self.assertFalse(self.started)
        self.assertIn("5 秒", panel.title.text())


class Summary(Board):
    def test_today_empty_state_knows_it_is_running(self):
        from src.ui.panels.p_home import TodayPanel
        panel = self.put(TodayPanel(), 320, 230)
        self.feed(panel, running(), daily_here=True)
        self.assertNotIn("跑起来以后", panel.empty.text())
        self.assertIn("位置", panel.empty.text())
        env.push(panel.history)
        self.assertEqual([("see_block", "history")], self.did())

    def test_zero_without_chest_data_is_not_a_completion(self):
        from src.ui.panels.p_daily import DailyHome
        panel = self.put(DailyHome(), 360, 120)
        self.feed(panel, running(stock=()))
        self.assertNotIn("今天捡完了，0 个", "".join(words(panel)))
        self.assertIn("宝箱：今天暂无记录", words(panel))

    def test_last_confirmed_find_and_next_map_replace_diagnostics_in_simple(self):
        from dataclasses import replace
        from src.ui.panels.p_found import Find
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 430, 503)
        facts = running(height=None, height_from="", blocked=0)
        recent = Find("b", "xysg", 0., 0., facts.now.replace(minute=31), "今天", "传送点东边 18 米", guess="可能是 目绒兔")
        earlier = replace(recent, id="a", at=facts.now.replace(hour=1), place="另一处")
        later = replace(recent, at=facts.now)
        today = earlier, recent, replace(later, id="c", wrong="you", place="看错了"), replace(later, id="d", maybe=True, place="还没看清")
        self.feed(panel, facts, today=today)
        summary = "".join(words(panel))
        self.assertIn("目绒兔", summary)
        self.assertIn("传送点东边 18 米", summary)
        self.assertIn("弗利斯城邦", summary)
        self.assertNotIn("被挡住", summary)
        self.assertNotIn("离地", summary)
        self.assertTrue(inside(panel, panel.go))
        self.assertEqual(0, panel.area.verticalScrollBar().maximum())
        self.assertEqual("stop_all", panel.go.press.do)
        self.feed(panel, facts, today=(earlier,))
        self.assertIn("另一处", "".join(words(panel)))
        self.feed(panel, facts, advanced=True, today=today)
        advanced = "".join(words(panel))
        self.assertIn("被挡住", advanced)
        self.assertIn("离地", advanced)
        self.assertNotIn("最近发现", advanced)

    def test_no_history_never_claims_a_find(self):
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 500, 530)
        self.feed(panel, running(next=None, found=0))
        self.assertIn("今天还没发现特殊奇波", "".join(words(panel)))
        self.assertIn("记下位置继续跑", panel.ahead.text())
        self.feed(panel, running(next=None, found=0, on_found="stop"))
        self.assertIn("记下位置就停", panel.ahead.text())
        self.assertTrue(inside(panel, panel.go))
        self.assertEqual("stop_all", panel.go.press.do)
