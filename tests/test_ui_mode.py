"""简易和进阶：右上角换、左栏跟着变、小窗跟着收放、记住上次的选择。偏好文件坏了用默认，连着两次没能正常打开就用旧界面。

窗口用的都是旧界面：新外壳装不上时退回的就是它，得一直能用。新外壳里的换模式在 test_shell。"""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtWidgets import QWidget
from src.kibo.hunt_loop import Question
from src.ui import mode
from src.ui.advanced_nav import ADVANCED

load_tests = env.own_process(__name__)


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="kibo-mode-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "kibo_ui.json"

    def write(self, **data):
        self.path.write_text(json.dumps({"version": 1, **data}), "utf-8")

    def stored(self):
        return json.loads(self.path.read_text("utf-8"))


class PrefsTests(Folder):
    def test_first_time_is_simple(self):
        prefs = mode.Prefs(self.path)
        self.assertEqual(("simple", False, 0), (prefs.get("mode"), prefs.get("legacy"), prefs.get("boot_fail")))
        self.assertFalse(self.path.exists())                                  # 没改过东西就不写文件

    def test_choice_is_remembered(self):
        mode.Prefs(self.path).put(mode="advanced")
        self.assertEqual("advanced", mode.Prefs(self.path).get("mode"))

    def test_broken_file_opens_with_defaults_and_is_kept(self):
        for text in ("", "{", "[]", "null", '{"mode": "advanced"}'):
            with self.subTest(text=text), patch("src.ui.layout_store.logger"):
                self.path.write_text(text, "utf-8")
                prefs = mode.Prefs(self.path)
                self.assertEqual("simple", prefs.get("mode"))
                self.assertTrue(prefs.put(mode="advanced"))
                self.assertEqual("advanced", self.stored()["mode"])
                self.path.unlink()
                Path(f"{self.path}.bak").unlink(missing_ok=True)
        self.assertTrue(list(self.path.parent.glob("kibo_ui.broken-*.json")))

    def test_file_saved_by_notepad_is_fine(self):
        """用回旧界面有时要人手改这个文件，老的记事本会在开头多存三个看不见的字节。"""
        self.path.write_text(json.dumps({"version": 1, "legacy": True}), "utf-8-sig")
        self.assertTrue(mode.Prefs(self.path).get("legacy"))

    def test_one_bad_value_only_loses_itself(self):
        for bad in ("专家", 3, None, [], {}):
            with self.subTest(bad=bad):
                self.write(mode=bad, legacy=True, boot_fail=1)
                prefs = mode.Prefs(self.path)
                self.assertEqual(("simple", True, 1), (prefs.get("mode"), prefs.get("legacy"), prefs.get("boot_fail")))
        self.write(mode="advanced", legacy="yes", boot_fail=-4)
        prefs = mode.Prefs(self.path)
        self.assertEqual(("advanced", False, 0), (prefs.get("mode"), prefs.get("legacy"), prefs.get("boot_fail")))

    def test_what_others_wrote_stays_in_the_file(self):
        self.write(mode="simple", seen={"hello": True}, last_map="新芽山谷")
        mode.Prefs(self.path).put(mode="advanced")
        self.assertEqual({"version": 1, "mode": "advanced", "seen": {"hello": True}, "last_map": "新芽山谷"}, self.stored())

    def test_unwritable_place_does_not_stop_anyone(self):
        prefs = mode.Prefs(self.path)
        with patch("src.ui.layout_store.os.replace", side_effect=PermissionError("只读")), patch("src.ui.layout_store.logger"):
            self.assertFalse(prefs.put(mode="advanced"))
        self.assertEqual("advanced", prefs.get("mode"))                       # 这一次还是照他选的来


class OldInterfaceTests(Folder):
    """连着两次没能正常打开，下一次用旧界面。"""

    def open(self, fine):
        prefs = mode.Prefs(self.path)
        why = prefs.begin()
        if fine:
            prefs.opened()
        return why

    def test_two_failures_in_a_row(self):
        self.assertEqual("", self.open(fine=False))
        self.assertEqual("", self.open(fine=False))
        self.assertEqual("crash", self.open(fine=True))
        self.assertEqual("", self.open(fine=True))                            # 旧界面打开过了，下次再试新的

    def test_one_good_start_forgets_the_failure(self):
        for fine in (False, True, False, True, False):
            self.assertEqual("", self.open(fine))

    def test_keeps_using_the_old_one_while_it_keeps_failing(self):
        self.assertEqual(["", "", "crash", "crash"], [self.open(fine=False) for _ in range(4)])

    def test_user_asked_for_the_old_one(self):
        self.write(legacy=True)
        self.assertEqual("legacy", self.open(fine=True))

    def test_hard_switches_work_without_the_file(self):
        """界面坏得点不动时用：环境变量，或者在 configs 里放一个空文件。"""
        with patch.dict(os.environ, {"KIBO_OLD_UI": "1"}):
            self.assertEqual("switch", self.open(fine=True))
        flag = self.path.with_name("old_ui.flag")
        flag.touch()
        self.assertEqual("switch", self.open(fine=True))
        flag.unlink()
        self.assertEqual("", self.open(fine=True))


    def test_next_time_and_back_again(self):
        prefs = mode.Prefs(self.path)
        self.assertFalse(prefs.next_old())
        self.assertTrue(prefs.choose_old(True))
        self.assertTrue(prefs.next_old())
        self.assertEqual("legacy", self.open(fine=True))
        self.assertTrue(mode.Prefs(self.path).choose_old(False))
        self.assertEqual("", self.open(fine=True))

    def test_choosing_the_new_one_removes_the_hard_switches_it_can(self):
        """他点了「换回新界面」，那个空文件就跟着删；环境变量软件去不掉，要说一声。"""
        flag = self.path.with_name("old_ui.flag")
        flag.touch()
        self.assertTrue(mode.Prefs(self.path).choose_old(False))
        self.assertFalse(flag.exists())
        with patch.dict(os.environ, {"KIBO_OLD_UI": "1"}):
            self.assertFalse(mode.Prefs(self.path).choose_old(False))

    def test_going_back_forgets_the_failures(self):
        self.write(boot_fail=2)
        prefs = mode.Prefs(self.path)
        self.assertEqual("crash", prefs.begin())
        prefs.choose_old(False)
        self.assertEqual("", self.open(fine=True))


class Window(env.Case):
    tabs = [env.HOME, env.MAP, env.EGGS, env.ROUTES, env.AGENT]
    mode = "simple"

    def setUp(self):
        super().setUp()
        self.advanced = {name for _module, name in self.tabs} & set(ADVANCED)

    def hidden(self):
        return {type(page).__name__ for page in self.window._pages.values() if self.item(page).isHidden()}

    def pick(self, name):
        env.press(self.window._kibo_mode.switch.item(name))
        env.pump(0.02)

    def messages(self):
        from ok.ui.qt.kit.feedback import toast_host
        return [t.message_label.text() for t in toast_host(self.window).toasts]


class Switching(Window):
    def test_switch_sits_at_the_right_of_the_title_bar(self):
        switch, bar = self.window._kibo_mode.switch, self.window.title_bar
        self.assertEqual(["简易", "进阶"], [switch.item(key).text() for key in switch.keys()])
        self.assertEqual(["简易", "进阶"], [switch.item(key).accessibleName() for key in switch.keys()])
        for width in (1200, 600):
            self.window.resize(width, 800)
            env.pump(0.02)
            gap = bar.minimize_button.x() - switch.geometry().right()
            self.assertTrue(0 < gap < 40, gap)
            self.assertLess(bar.title_label.geometry().right(), switch.x())

    def test_switch_can_be_pressed_and_the_title_still_moves_the_window(self):
        switch, bar = self.window._kibo_mode.switch, self.window.title_bar
        self.assertEqual([False, False], [env.moves_window(switch.item(key)) for key in switch.keys()])
        self.assertTrue(env.moves_window(bar.title_label))
        self.assertTrue(env.moves_window(bar))                                # 正中间的空白处

    def test_simple_hides_and_advanced_shows_everything(self):
        self.assertEqual("simple", self.window._kibo_mode.switch.current_key())
        self.assertEqual(self.advanced, self.hidden())
        self.pick("advanced")
        self.assertEqual(set(), self.hidden())
        self.assertIn("已经换成进阶。多出来的页在左边，正在跑的不受影响。", self.messages())
        self.pick("simple")
        self.assertEqual(self.advanced, self.hidden())
        self.assertIn("已经换成简易。进阶里改过的设置还在用。", self.messages())

    def test_choice_survives_a_restart(self):
        self.pick("advanced")
        self.assertEqual("advanced", json.loads(env.PREFS.read_text("utf-8"))["mode"])
        env.reopened()
        old, self.window = self.window, env.main_window(self.env, self.tabs)
        self.addCleanup(env.close, old)
        self.assertEqual("advanced", self.window._kibo_mode.switch.current_key())
        self.assertEqual(set(), self.hidden())

    def test_page_that_disappears_is_not_left_on_screen(self):
        self.pick("advanced")
        self.go(self.page("EggsTab"))
        self.pick("simple")
        self.assertIs(self.page("HomeTab"), self.window.current_page())
        self.assertEqual(self.advanced, self.hidden())

    def test_page_both_modes_have_stays(self):
        self.pick("advanced")
        self.go(self.page("MapTab"))
        self.pick("simple")
        self.assertIs(self.page("MapTab"), self.window.current_page())

    def test_other_ways_into_an_advanced_page_show_where_you_are(self):
        """新手引导最后一步会去自定义路线。人在那一页时左栏露出它，走开再藏起来，不替他换模式。"""
        page = self.page("RoutePlanTab")
        self.go(page)
        self.assertEqual(self.advanced - {"RoutePlanTab"}, self.hidden())
        self.assertEqual(page.objectName(), self.window.navigation.current_key())
        self.go(self.page("HomeTab"))
        self.assertEqual(self.advanced, self.hidden())
        self.assertEqual("simple", self.window._kibo_mode.current)

    def test_home_page_says_where_the_rest_went(self):
        """以前左边有个「进阶功能」可以点开，现在没有了，首页上要说清楚去哪找。"""
        home = self.page("HomeTab")
        home.refresh()
        self.assertIn("右上角的「进阶」", home.tip.text())
        self.pick("advanced")
        home.refresh()
        self.assertNotIn("右上角", home.tip.text())

    def test_changing_it_from_code_turns_the_switch_too(self):
        """提示条上的「换到进阶」也会换模式，标题栏那个开关不能还停在原来那边。"""
        self.window._kibo_mode.choose("advanced")
        self.assertEqual("advanced", self.window._kibo_mode.switch.current_key())
        self.assertEqual(set(), self.hidden())

    def test_running_task_is_not_touched(self):
        self.task.enabled = True
        self.pick("advanced")
        self.pick("simple")
        self.assertTrue(self.task.enabled)
        self.assertEqual([], self.env.app.start_controller.started)


class EveryPage(Window):
    tabs = [*env.ALL, env.GATHER]

    def test_these_pages_are_only_in_advanced(self):
        self.assertEqual(set(ADVANCED), self.hidden())
        self.pick("advanced")
        self.assertEqual(set(), self.hidden())


class SmallWindows(Window):
    mode = "advanced"

    def test_advanced_only_windows_are_put_away_and_come_back_where_they_were(self):
        both, eggs, agent = self.out(self.page("MapTab")), self.out(self.page("EggsTab")), self.out(self.page("AgentPanel"))
        eggs.setGeometry(1500, 300, 760, 520)
        eggs.set_opacity(0.8)
        self.go(self.page("HomeTab"))
        self.host.set_unlocked(True)
        place = both.geometry()
        self.pick("simple")
        self.assertEqual([self.page("MapTab")], self.host.outside())          # 两边都有的原地不动
        self.assertEqual(place, both.geometry())
        self.assertFalse(eggs.isVisible() or agent.isVisible())
        self.assertIn("已经换成简易。收起了 2 个进阶才有的小窗，换回来还在原处。", self.messages())
        self.assertFalse(self.host.unlocked)
        self.assertIs(self.page("HomeTab"), self.window.current_page())
        self.pick("advanced")
        self.assertEqual({"MapTab", "EggsTab", "AgentPanel"}, {type(p).__name__ for p in self.host.outside()})
        self.assertEqual((1500, 300, 760, 520), eggs.geometry().getRect())
        self.assertAlmostEqual(0.8, eggs.windowOpacity(), places=2)

    def test_put_away_windows_are_still_remembered_after_a_restart(self):
        self.out(self.page("EggsTab")).setGeometry(1500, 300, 760, 520)
        self.pick("simple")
        env.close(self.window)
        env.reopened()
        self.window = env.main_window(self.env, self.tabs)
        self.host = self.f.install(self.window)
        self.assertEqual([], self.host.restore())                             # 简易里不摆出来
        self.pick("advanced")
        self.assertEqual([self.page("EggsTab")], self.host.outside())
        self.assertEqual((1500, 300, 760, 520), self.host.frame_of(self.page("EggsTab")).geometry().getRect())

    def test_window_with_an_open_question_stays(self):
        from ok.ui.qt.kit import Dialog
        page = self.page("AgentPanel")
        frame = self.out(page)
        dialog = Dialog(page, "确定要这样做吗", "测试")
        dialog.open()
        self.pick("simple")
        self.assertTrue(self.host.is_out(page) and frame.isVisible())
        dialog.reject()
        self.assertTrue(self.host.dock(page))
        self.assertIn("AgentPanel", self.hidden())

    def test_main_window_showing_the_note_of_a_page_that_goes_away(self):
        page = self.page("EggsTab")
        self.go(page)
        self.out(page)                                                        # 主窗口上是「在外面的小窗里」那一页
        self.pick("simple")
        self.assertIs(self.page("HomeTab"), self.window.current_page())
        self.assertFalse(self.host.is_out(page))

    def test_transparency_is_only_offered_in_advanced(self):
        frame = self.out(self.page("MapTab"))
        self.assertTrue(frame.fade_button.isVisible())
        self.pick("simple")
        self.assertFalse(frame.fade_button.isVisible())
        self.pick("advanced")
        self.assertTrue(frame.fade_button.isVisible())


class Failed(Window):
    """打开之前已经连着 fails 次没能正常打开。"""

    auto_start = 40
    record = {"version": 1, "screens": [], "pages": {"MapTab": {"open": True, "rect": [1500, 220, 900, 640]}}}
    fails = 2

    def setUp(self):
        with patch.object(mode, "PATH", "configs/failed.json"):
            Path(mode.PATH).write_text(json.dumps({"version": 1, "mode": "simple", "boot_fail": self.fails}), "utf-8")
            self.addCleanup(lambda: Path("configs/failed.json").unlink(missing_ok=True))
            super().setUp()
            env.pump(0.2)

    def told(self):
        from ok.ui.qt.kit.feedback import toast_host
        return toast_host(self.window).toasts


class AfterTwoFailures(Failed):
    def test_old_interface_first(self):
        """旧界面就是第 1 步做完的样子：框架的左栏和顶栏、右上角能换模式、小窗照旧。"""
        self.assertEqual("crash", self.window._kibo_mode.old)
        self.assertFalse(hasattr(self.window, "_kibo_shell"))
        self.assertTrue(self.window.run_bar.isVisible() and self.window.navigation.isVisible())
        self.assertEqual(self.advanced, self.hidden())
        self.assertEqual([self.page("MapTab")], self.window._kibo_pages.outside())
        self.assertEqual("上次好像没能正常打开", self.told()[0].title_label.text())

    def test_what_the_hunt_asks_can_be_answered_here_too(self):
        """旧界面的任务卡片上只写得出「等你回答」，没有地方点，人只能停掉。它问什么，就在窗口上面弹一条能点的；没答就一直有，答了就收。"""
        from src.ui import actions
        loop = SimpleNamespace(question=Question("yours", "找到一只特殊奇波，软件停下来等你抓，不是出错。", ("抓到了", "没抓到", "先不管它", "看过了，没有")), _answer=None, port=None)
        given, mine = [], self.window._kibo_mode
        with patch.object(actions, "_task", return_value=SimpleNamespace(hunt=loop, paused=False)), \
                patch.object(actions, "answer_hunt", side_effect=lambda key, choice: given.append((key, choice)) or setattr(loop, "_answer", choice)):
            mine.hear()
            mine.hear()
            told = [toast for toast in self.told() if toast.message_label.text().startswith("找到一只特殊奇波")]
            self.assertEqual((1, ["抓到了", "没抓到", "先不管它", "看过了，没有"]), (len(told), [button.text() for button in told[0].action_buttons]))
            told[0].close()
            env.pump(0.05)
            mine.hear()
            told = [toast for toast in self.told() if toast.message_label.text().startswith("找到一只特殊奇波")]
            self.assertEqual(1, len(told), "不小心叉掉了，还没答，要再摆出来")
            told[0].action_buttons[2].clicked.emit()
            env.pump(0.05)
            self.assertEqual([("yours", "先不管它")], given)
            mine.hear()
            self.assertFalse([toast for toast in self.told() if toast.message_label.text().startswith("找到一只特殊奇波")])

    def test_a_window_put_away_does_not_pile_them_up(self):
        """窗口收到右下角以后，里面的东西一律算看不见：不能当成叉掉了，一秒多摆一条，打开时叠成一堆。收着的时候才问的，打开了再摆。"""
        from ok.ui.qt.kit.feedback import Toast
        from src.ui import actions
        loop = SimpleNamespace(question=Question("yours", "找到一只特殊奇波，软件停下来等你抓，不是出错。", ("抓到了", "没抓到", "先不管它", "看过了，没有")), _answer=None, port=None)
        mine = self.window._kibo_mode
        mine.ear.stop()
        up = lambda: [one for one in self.window.findChildren(Toast) if not one.isHidden() and one.message_label.text().startswith("找到一只特殊奇波")]
        with patch.object(actions, "_task", return_value=SimpleNamespace(hunt=loop, paused=False)), \
                patch.object(actions, "answer_hunt", side_effect=lambda key, choice: setattr(loop, "_answer", choice)):
            for first in ("开着", "收着"):
                with self.subTest(first=first):
                    loop._answer = None
                    if first == "开着":
                        mine.hear()
                        self.assertEqual(1, len(up()))
                    self.window.hide()
                    for _ in range(5):
                        mine.hear()
                        env.pump(0.01)
                    self.assertEqual(int(first == "开着"), len(up()))
                    self.window.show()
                    env.pump(0.02)
                    mine.hear()
                    self.assertEqual(1, len(up()))
                    up()[0].action_buttons[0].clicked.emit()
                    env.pump(0.02)
                    mine.hear()
                    self.assertEqual([], up())

    def test_one_press_brings_the_new_one_back_next_time(self):
        self.told()[0].action_buttons[0].clicked.emit()
        env.pump(0.02)
        self.assertIn("重开软件以后生效。你的记录和设置两边通用。", self.messages())
        prefs = mode.Prefs("configs/failed.json")
        self.assertEqual((False, 0), (prefs.next_old(), prefs.get("boot_fail")))

    def test_language_change_does_not_bring_the_new_one_back_by_itself(self):
        self.window._kibo_mode.prefs.opened()                                 # 旧界面已经好好开了十秒
        self.rebuild()
        self.assertEqual("crash", self.window._kibo_mode.old)
        self.assertFalse(hasattr(self.window, "_kibo_shell"))


class AfterFourFailures(Failed):
    """连旧界面也打不开：什么都不往框架上加，左边全部显示。"""

    fails = 4

    def test_bare_framework(self):
        self.assertIsNone(self.window._kibo_mode.switch)
        self.assertFalse(hasattr(self.window, "_kibo_pages"))
        self.assertEqual(set(), self.hidden())
        self.assertEqual("上次好像没能正常打开", self.told()[0].title_label.text())


class InterfaceRow(Window):
    """设置页「外观」那一组最下面：现在是哪种界面，下次用哪种。"""

    def row(self):
        page = self.window.setting_tab.page()
        self.go(self.window.setting_tab)
        env.pump(0.3)                                                         # 等切页动画播完
        button = self.window._kibo_mode.look_button
        self.assertTrue(page.isAncestorOf(button))
        return next(r for r in page.appearance_section.findChildren(QWidget) if getattr(r, "control", None) is button), button

    def test_from_the_old_interface_back_to_the_new_one(self):
        row, button = self.row()
        self.assertEqual(("现在是旧界面", "换回新界面"), (row.title_label.text(), button.text()))
        self.assertIn("两边通用", row.description_label.text())
        env.press(button)
        env.pump(0.02)
        self.assertEqual(("下次打开是新界面", "换回新界面"), (row.title_label.text(), button.text()))
        self.assertFalse(json.loads(env.PREFS.read_text("utf-8"))["legacy"])
        self.assertIn("重开软件以后生效。你的记录和设置两边通用。", self.messages())


class Counting(Window):
    def setUp(self):
        self.enterContext(patch.object(mode, "ALIVE_MS", 10 ** 7))      # 机器忙的时候，几次重建就超过真的那 10 秒了
        super().setUp()

    def failures(self):
        return json.loads(env.PREFS.read_text("utf-8")).get("boot_fail")

    def test_counts_until_the_window_has_been_fine_for_a_while(self):
        self.assertEqual(1, self.failures())
        env.reopened()
        with patch.object(mode, "ALIVE_MS", 600):
            fresh = env.main_window(self.env, self.tabs)
        self.addCleanup(env.close, fresh)
        self.assertEqual(2, self.failures())
        env.pump(0.8)
        self.assertEqual(0, self.failures())

    def test_language_change_is_not_another_start(self):
        """换语言会重建主窗口。刚打开就连换几次，不能当成连着几次没打开。"""
        for _ in range(3):
            self.rebuild()
        self.assertEqual("legacy", self.window._kibo_mode.old)
        self.assertEqual(1, self.failures())

    def test_closing_it_normally_is_not_a_failure(self):
        """打开看一眼就关，连着两次，不能当成打不开。"""
        self.env.app.app.aboutToQuit.emit()
        self.assertEqual(0, self.failures())


class Words(unittest.TestCase):
    """界面上同一件事只有一个叫法，见界面规格第二节。"""

    BANNED = ("独立窗口", "浮窗", "拖出去", "弹出", "收回", "停靠", "锁定", "编辑模式", "高级", "专家", "子会话", "巡图")

    def test_only_the_agreed_names_are_used(self):
        import ast
        for name in ("floating", "mode", "advanced_nav", "capture_guard", "layout_store"):
            tree = ast.parse((env.REPO / f"src/ui/{name}.py").read_text("utf-8"))
            notes = {id(node.body[0].value) for node in ast.walk(tree)
                     if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and node.body and isinstance(node.body[0], ast.Expr)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in notes:
                    for word in self.BANNED:
                        with self.subTest(file=name, line=node.lineno, word=word):
                            self.assertNotIn(word, node.value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
