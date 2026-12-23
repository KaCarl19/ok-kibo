"""早期四页从界面上拿掉以后：左栏没有它们，存过它们的摆法、小窗照样打得开，别处的按钮也不会领人去一个没有的页。"""
import ast
from pathlib import Path
import unittest

from tests import _floating_env as env
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)
GONE = {"DailyPatrolTab": "find", "HabitatCycleTab": "guard", "EggsTab": "eggs", "RoutePlanTab": "routes", "GatherTab": "gather"}
TUCKED = {"tasks", "log", "diagnosis", "childapps"}         # 还在，只是不放左栏，从「帮助」的「更多工具」进去


def listed() -> list:
    """src/config.py 里真的登记了哪几页。"""
    from src.config import config
    return [list(row) for row in config["custom_tabs"]]


class Gone(Shelled):
    tabs = [env.HOME, env.MAP, env.AGENT, env.APPS]

    def test_the_same_pages_as_the_real_software(self):
        self.assertEqual(listed(), self.tabs)

    def test_not_in_the_sidebar_nor_in_the_drawer(self):
        self.assertFalse(set(GONE.values()) & set(self.shell.bench.panels))
        self.assertFalse({"find", "egg", "route"} & set(self.shell.nav.keys()))

    def test_the_seldom_used_ones_show_up_only_while_he_is_there(self):
        """主人 12-22：「把没用的功能页面去掉」。点得进去，人在那儿时左栏露着，走开又收起来。"""
        self.shell.set_mode("advanced") if hasattr(self.shell, "set_mode") else None
        shown = lambda: self.shell._visible_pages()
        self.shell.go("home")
        self.assertFalse(TUCKED & shown())
        for page in sorted(TUCKED):
            with self.subTest(page):
                self.shell.do(env.NS(do="see_page", arg=page))
                self.assertEqual({page}, TUCKED & shown())
        self.shell.go("home")
        self.assertFalse(TUCKED & shown())

    def test_every_button_leads_to_a_page_that_is_there(self):
        """界面里写着 Press("", "see_page", 编号) 的每一处。"""
        found = []
        for path in (Path.cwd() / "src" / "ui").rglob("*.py"):
            for call in ast.walk(ast.parse(path.read_text("utf-8"))):
                if isinstance(call, ast.Call) and len(call.args) > 2 and isinstance(call.args[1], ast.Constant) and call.args[1].value == "see_page" and isinstance(call.args[2], ast.Constant):
                    found.append(call.args[2].value)
        self.assertIn("map", found)
        self.assertFalse(set(found) & {"find", "eggs", "routes", "guard"}, found)
        self.shell.do(env.NS(do="see_page", arg="map"))
        self.assertIs(self.page("MapTab"), self.window.current_page())


    def test_the_check_page_reads_plainly(self):
        page = self.window.diagnosis_page
        self.assertEqual(("认字", True), (page.ocr_button.text(), page.dump_button.isHidden()))


class Kept(Shelled):
    """以前把这几页摆进自己的页、拿出去做成小窗的人，升级以后。"""
    tabs = Gone.tabs
    record = {"version": 2, "advanced": {"current": "默认", "sets": {"默认": {"pages": {"home": [[4, ["start"]], [9, ["routes", "find"]]]}}}},
              "windows": {"panel:eggs": {"open": True, "rect": [1500, 300, 760, 520]}, "panel:routes": {"open": True, "rect": [1400, 200, 760, 520]}}}

    def test_opens_without_them(self):
        self.assertIsNotNone(self.shell, "新外壳没装上")
        self.assertEqual([], self.host.windows())
        for key in self.shell.nav.keys():
            with self.subTest(key):
                self.shell.go(key)
                env.pump(.02)
        self.shell.go("home")
        self.assertIn("start", [slot.rpartition("/")[2] for slot in self.shell.bench.made])


if __name__ == "__main__":
    unittest.main()
