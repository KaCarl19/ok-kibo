"""页面在外面的小窗里时，「找主窗口」的每一处代码都还灵。以前写的是 self.window()，那样找到的是小窗自己。"""
import ast
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, Qt, qInstallMessageHandler
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLineEdit, QWidget

from tests import _floating_env as env
from tests._floating_env import NS

load_tests = env.own_process(__name__)


class ChildPage(QWidget):
    """不用真的子会话页：它一放进主窗口就会去连后台桌面。只要位置和属性一样就行。"""

    def __init__(self):
        super().__init__()
        self.setObjectName("child_session_page")
        self.view = NS(is_connected=False)
        self.close_apps_edit = QLineEdit(self)


class Lookup(env.Case):
    tabs = [env.HOME, env.MAP, env.DAILY, env.ROUTES, env.AGENT, env.APPS]

    def setUp(self):
        super().setUp()
        self.map, self.home = self.page("MapTab"), self.page("HomeTab")
        self.go(self.home)
        warnings = []
        previous = qInstallMessageHandler(lambda _kind, _where, text: warnings.append(text))
        # 拿别的窗口里的控件换算坐标，Qt 只打一句警告，界面上的框就画到了不存在的地方
        self.addCleanup(lambda: self.assertEqual([], [t for t in warnings if "mapTo" in t or "mapFrom" in t]))
        self.addCleanup(lambda: qInstallMessageHandler(previous))

    def child_page(self):
        self.window.child_session_tab = page = ChildPage()
        self.window.add_page(page, "monitor", "子会话", "run")
        return page

    def shown(self, page):
        self.assertIs(self.window.current_page(), page)

    def lit(self, page):
        self.assertTrue(self.host.frame_of(page).outline.flashing(), "小窗没有亮出来")

    # ---- 首页 ----
    def test_home_opens_the_map(self):
        self.out(self.home)
        self.window.switch_to(self.page("AgentPanel"))
        self.home.look.clicked.emit()
        self.shown(self.map)

    def test_home_opens_the_guide(self):
        self.out(self.home)
        self.home.first.clicked.emit()
        self.assertTrue(self.window._kibo_guide.isVisible())

    def test_home_still_names_the_stop_key(self):
        """第 0 步加的一处：小窗里没有顶栏，直接问自己所在的窗口就问不到停止键叫什么。"""
        options = self.window.run_bar.basic_options
        self.addCleanup(options.__setitem__, "Start/Stop", options["Start/Stop"])
        options["Start/Stop"] = "F10"
        self.out(self.home)
        self.home.refresh()
        self.assertIn("F10", self.home.tip.text())

    # ---- AI 接入 ----
    def test_agent_page_reads_the_child_session(self):
        from src.ui import AgentPanel as module
        child, panel = self.child_page(), self.page("AgentPanel")
        self.out(panel)
        with patch.object(module, "inspect_agent_status", wraps=module.inspect_agent_status) as asked:
            panel.refresh()
        self.assertIs(asked.call_args.args[2], child)

    def test_agent_page_opens_its_task(self):
        panel = self.page("AgentPanel")
        self.out(panel)
        panel.task_button.clicked.emit()
        self.shown(self.window.tasks_page)
        self.assertIs(self.window.tasks_page.selected_task, self.ai)

    def test_agent_page_opens_the_route_task(self):
        panel = self.page("AgentPanel")
        self.out(panel)
        panel.route_button.clicked.emit()
        self.shown(self.window.tasks_page)
        self.assertIs(self.window.tasks_page.selected_task, self.task)

    def test_agent_page_opens_the_child_session(self):
        child, panel = self.child_page(), self.page("AgentPanel")
        self.out(panel)
        panel.child_button.clicked.emit()
        self.shown(child)

    def test_child_session_that_is_out_counts_as_opened(self):
        child, panel = self.child_page(), self.page("AgentPanel")
        self.go(panel)
        self.out(child)
        before = panel.status.text()
        panel.child_button.clicked.emit()
        self.assertEqual(before, panel.status.text())                 # 小窗其实亮出来了，不能再说「未能打开」
        self.lit(child)

    # ---- 后台程序清理 ----
    def save_apps(self, page):
        from src.ui import ChildAppsTab as module
        child = self.window.child_session_tab
        page._can_save, page._scan_session, page.rows = True, None, []
        with (patch.object(module, "ChildSessionTab", ChildPage), patch.object(module.host, "sync_agent_config"),
              patch.object(module.host, "settings", return_value={"close_apps": ["a.exe"]}),
              patch.object(module.win_api, "child_session_id", return_value=None)):
            page.save()
        self.assertEqual("a.exe", child.close_apps_edit.text(), page.status.text())

    def test_saving_the_close_list_while_it_is_out(self):
        from src.ui import ChildAppsTab as module
        with patch.object(module.ChildAppsTab, "refresh", lambda _self: None):
            self.child_page()
            page = self.page("ChildAppsTab")
            self.out(page)
            self.save_apps(page)

    def test_saving_the_close_list_while_the_child_session_is_out(self):
        from src.ui import ChildAppsTab as module
        with patch.object(module.ChildAppsTab, "refresh", lambda _self: None):
            self.out(self.child_page())
            self.save_apps(self.page("ChildAppsTab"))

    # ---- 奇波栖息地 ----
    def plan(self):
        from src.kibo.patrol import Route
        return Route("test", "测试路线", "xysg", ((4000., 4000.), (4100., 4000.), (4100., 4100.)))

    def test_habitat_page_finds_the_map(self):
        page = self.page("DailyPatrolTab")
        self.out(page)
        self.assertIs(page.dialog._map_page(), self.map)

    def test_habitat_page_shows_todays_marks(self):
        page = self.page("DailyPatrolTab")
        self.out(page)
        with patch.object(page.dialog, "_today_marks", return_value=NS(total=1)):
            page.dialog.show_marks()
        self.shown(self.map)

    def test_habitat_page_previews_a_route(self):
        page = self.page("DailyPatrolTab")
        self.out(page)
        self.assertTrue(page.show_map(self.plan()), page.dialog.status.text())
        self.shown(self.map)

    # ---- 自定义路线 ----
    def test_route_page_previews_a_route(self):
        page = self.page("RoutePlanTab")
        self.out(page)
        page.show_map(self.plan())
        self.shown(self.map)

    def test_route_page_opens_the_run_settings(self):
        page = self.page("RoutePlanTab")
        self.out(page)
        page.open_auto_run()
        self.shown(self.window.tasks_page)

    def test_route_page_draws_its_focus_frame_by_its_own_window(self):
        """PatrolTab 里画键盘焦点框的那一处要的就是自己所在的窗口，不能改。"""
        page = self.page("RoutePlanTab")
        self.assertIs(self.out(page), page.routes_page.window())

    # ---- 大地图 ----
    def test_map_accepts_drawing(self):
        self.out(self.map)
        self.assertTrue(self.map.begin_sketch("xysg"))
        self.lit(self.map)

    def test_map_accepts_a_preview(self):
        self.out(self.map)
        self.assertTrue(self.page("DailyPatrolTab").show_map(self.plan()))
        self.lit(self.map)

    def test_map_goes_back_to_where_the_preview_came_from(self):
        daily = self.page("DailyPatrolTab")
        self.go(self.map)
        daily.show_map(self.plan())
        self.out(self.map)
        self.map.back_to_patrol()
        self.shown(daily)

    def alerts(self):
        from src.kibo.special_alerts import SpecialAlerts
        value = object.__new__(SpecialAlerts)
        value.view = lambda: NS(review=object(), text="特殊提示待查看 · 测试", places=(), stopped=False)
        self.service.special_alerts = value

    def notice_page(self):
        from src.ui.MapTab import SpecialNotice
        page = QWidget()
        page.special_notice = SpecialNotice()
        page.special_notice.setParent(page)
        self.window.add_page(page, "bell", "提醒页", "game")
        return page

    def test_special_notice_waits_for_the_guide(self):
        self.out(self.map)
        self.alerts()
        self.window._kibo_guide.start()
        self.map._sync_special()
        self.assertTrue(self.map.special_notice.isHidden())

    def test_special_notice_reaches_other_pages(self):
        other = self.notice_page()
        self.out(self.map)
        self.alerts()
        self.map._sync_special()
        self.assertFalse(other.special_notice.isHidden())

    def test_special_notice_is_taken_down_everywhere(self):
        other = self.notice_page()
        self.alerts()
        self.map._sync_special()
        self.out(self.map)
        self.map.dispose()
        self.assertTrue(other.special_notice.isHidden())

    def test_using_the_main_window_counts_as_someone_being_there(self):
        self.out(self.map)
        activity = self.map.task_pill.activity
        activity.poll()
        for at, front, counts in ((QPoint(11, 12), self.window, True), (QPoint(11, 12), self.window, False), (QPoint(50, 60), None, False), (QPoint(50, 60), self.window, True)):
            with self.subTest(at=at, front=front), patch.object(QApplication, "activeWindow", return_value=front), patch("src.ui.mascot.QCursor.pos", return_value=at):
                activity._active_at = 0
                activity.poll()
                self.assertEqual(counts, activity._active_at > 0)

    # ---- 新手引导 ----
    def test_guide_only_points_at_things_in_its_own_window(self):
        self.out(self.map)
        guide = self.window._kibo_guide
        guide.start()
        guide.go(1)
        env.pump(0.02)
        self.assertIs(guide.entry, guide.anchor())
        self.assertTrue(self.window.rect().contains(guide.geometry()))

    def test_escape_in_a_small_window_leaves_the_guide_alone(self):
        frame = self.out(self.map)
        guide = self.window._kibo_guide
        guide.start()
        QApplication.sendEvent(frame, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertTrue(guide.isVisible())


class NoForgottenPlaces(unittest.TestCase):
    ALLOWED = {
        "src/ui/floating.py": 1,       # main_window() 自己
        "src/ui/GuideTab.py": 3,       # 引导是主窗口的子控件，只管自己窗口里的按键和控件
        "src/ui/MapTab.py": 2,         # 「每天刷新」那一块是不是就摆在旁边，看是不是同一个窗口
        "src/ui/PatrolTab.py": 1,      # 画键盘焦点框，要的就是自己所在的窗口
        "src/ui/egg_layer.py": 1,      # 开始之前要问的话，就出在按钮所在的那个窗口上
        "src/ui/go_layer.py": 1,       # 同上
        "src/ui/map3d_view.py": 2,     # 自己所在的窗口缩小了就不画，不在前面就先不跟着人转：拖成小窗以后问的正该是小窗
        "src/ui/panels/bench.py": 2,   # 主窗口里的台面按整个窗口的高度决定怎么摆（整页小窗里的那个另有一套）；键盘是不是在同一个窗口里走
        "src/ui/panels/p_box.py": 1,   # 键盘落在自己所在的窗口的哪个按钮上
    }

    def test_every_other_place_goes_through_main_window(self):
        found = {}
        for path in sorted((env.REPO / "src").rglob("*.py")):
            text = path.read_text("utf-8-sig")
            if "PySide6" not in text:                            # 没用到界面的，叫 window 的是别的东西
                continue
            count = sum(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "window"
                        for node in ast.walk(ast.parse(text)))
            if count:
                found[path.relative_to(env.REPO).as_posix()] = count
        self.assertEqual(self.ALLOWED, found)


if __name__ == "__main__":
    unittest.main(verbosity=2)
