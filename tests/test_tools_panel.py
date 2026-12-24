"""「小工具」那一页，现在只有一块「找宝箱」：每一种怎么开、三张图还剩几处，点了去大地图上看。真的随包资料，账在临时文件夹。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QAbstractButton

from tests import _floating_env as env
from tests.test_home_panels import Board, clipped, settle, words
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)
FIRST = "lock", "game"


def with_chests(case, real) -> None:
    """拷来的那一份不带地图资料，指到仓库里的；real 是没被换成假的 susu.load。开过的账放进临时文件夹。"""
    from src.kibo import susu, swept, world_chests
    case.enterContext(patch.object(susu, "load", lambda: real(env.REPO / "apmap/maps/susu/map.json")))
    case.enterContext(patch.object(swept, "_areas", dict))
    case.enterContext(patch.object(world_chests, "FILE", Path(case.enterContext(TemporaryDirectory())) / "world_chests.json"))

    def forget():
        for one in (world_chests._shipped, world_chests.places, world_chests.sids):
            one.cache_clear()
    forget()
    case.addCleanup(forget)


class Panel(Board):
    def setUp(self):
        super().setUp()
        from src.kibo import susu, world_chests
        from src.ui.panels import p_tools
        self.book, self.ui = world_chests, p_tools
        with_chests(self, susu.load)
        self.panel = self.put(p_tools.ChestFinder(), 640, 560)
        self.look()

    def look(self):
        self.panel.sync()
        settle()

    def mark(self, region="xysg", group=None, count=None, on=True):
        self.book.mark([place.id for place in self.book.places(region) if group in (None, place.group)][:count], on)
        self.look()

    def left(self, group):
        return self.panel.rows[group].left.text()

    def sent(self, button):
        self.asked.clear()
        button.clicked.emit()
        return [(press.do, press.arg) for press in self.asked]


class Says(Panel):
    def test_small_games_come_first(self):
        """主人点名要的开锁小游戏在最上面，别的小游戏第二。七种一种不少，字和地图上的一样。"""
        from src.ui.texts import t
        self.assertEqual(FIRST, tuple(self.panel.rows)[:2])
        self.assertEqual(set(self.book.GROUPS), set(self.panel.rows))
        tops = [row.mapToGlobal(row.rect().topLeft()).y() for row in self.panel.rows.values()]
        self.assertEqual(sorted(tops), tops)
        for group, row in self.panel.rows.items():
            self.assertEqual(t(f"chest.kind_{group}"), row.name.text())
            self.assertTrue(row.how.text().endswith("。"))

    def test_counts_every_map(self):
        self.assertEqual("一共 362 处，还没标过开过的。", self.panel.total.text())
        self.assertEqual("还剩：新芽山谷 6，弗利斯城邦 6", self.left("lock"))
        self.assertEqual("还剩：新芽山谷 8", self.left("gate"), "没有这一种的图不提")
        self.assertEqual("还剩：新芽山谷 58，弗利斯城邦 9，夏露露村 8", self.left("walk"))
        self.mark("xysg", "lock")
        self.assertEqual(("一共 362 处，开过 6 处。", "还剩：新芽山谷 0，弗利斯城邦 6"), (self.panel.total.text(), self.left("lock")))
        self.mark("fls", "lock")
        self.assertEqual("都开过了", self.left("lock"))

    def test_goes_to_the_map_with_the_most_left(self):
        rows = self.panel.rows
        self.assertEqual([("see_chests", ("fls", ("game",)))], self.sent(rows["game"].go))
        self.assertEqual([("see_chests", ("xysg", ("walk",)))], self.sent(rows["walk"].go))
        self.mark("xysg", "walk", 51)
        self.assertEqual([("see_chests", ("fls", ("walk",)))], self.sent(rows["walk"].go))
        self.assertEqual([("see_chests", ("fls", self.book.GROUPS))], self.sent(self.panel.every), "新芽标了 51 处，弗利斯剩得多")
        for region in ("xysg", "fls", "xll"):
            self.mark(region)
        self.assertEqual([("see_chests", ("xysg", ("walk",)))], self.sent(rows["walk"].go), "都开过了，照样能去看，标错的才改得回来")

    def test_daily_chests_are_not_mentioned_before_they_open(self):
        from src.ui.texts import t
        for ready in (False, True):
            with self.subTest(ready=ready), patch.object(self.ui.chest_book, "READY", ready):
                self.look()
                spoken = "".join([*words(self.panel), *(one.toolTip() + one.accessibleName() for one in self.panel.findChildren(QAbstractButton))])
                self.assertEqual((ready, ready), ("每天" in spoken, t("tools.about_daily") in spoken))

    def test_reads_only_when_the_file_changed(self):
        with patch.object(self.book, "opened", wraps=self.book.opened) as read:
            for _ in range(10):
                self.look()
            read.assert_not_called()
            self.mark(count=1)
            self.assertEqual(1, read.call_count)
        self.assertIn("开过 1 处", self.panel.total.text())

    def test_could_not_read_for_a_moment(self):
        """账正被别的程序占着：先照旧，下一拍再读。"""
        self.mark(count=2)
        with patch.object(self.book, "opened", side_effect=OSError("占着")):
            self.mark(count=3)
        self.assertIn("开过 2 处", self.panel.total.text())
        self.look()
        self.assertIn("开过 3 处", self.panel.total.text())

    def test_another_account(self):
        self.mark(count=5)
        self.book.FILE.unlink()
        self.look()
        self.assertEqual("一共 362 处，还没标过开过的。", self.panel.total.text())

    def test_the_data_is_broken(self):
        from src.ui.texts import t
        with patch.object(self.book, "places", lambda region: ()):
            panel = self.put(self.ui.ChestFinder(), 640, 560)
            settle()
            self.assertIn(t("chest.broken"), words(panel))
            self.assertFalse([one for one in panel.findChildren(QAbstractButton) if one.isVisible()])


class Fits(Panel):
    def test_nothing_is_cut_off(self):
        for size in ((900, 640), (640, 420), (420, 500), (320, 400)):
            for opened in (False, True):
                with self.subTest(size=size, opened=opened):
                    self.panel.setGeometry(0, 0, *size)
                    self.mark(on=opened)
                    self.assertEqual([], clipped(self.panel))
                    self.assertEqual(0, self.panel.area.horizontalScrollBar().maximum())
                    self.assertFalse([one.accessibleName() for one in self.panel.findChildren(QAbstractButton) if one.isVisible() and one.width() < one.minimumSizeHint().width()])

    def test_buttons_say_which_one(self):
        """一排「在地图上看」，读屏的人要听得出是哪一种。"""
        names = [row.go.accessibleName() for row in self.panel.rows.values()]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("开锁小游戏", names[0])


class OnThePage(Shelled):
    """真的主窗口：左栏里在哪、点了去大地图、关掉画那一页就收回去。"""
    tabs = [env.HOME, env.MAP]
    mode = "simple"

    def setUp(self):
        from src.kibo import susu
        real = susu.load
        super().setUp()
        with_chests(self, real)
        self.window.resize(1280, 800)
        self.shell.go("tools")
        settle()
        self.panel, self.map = self.shell.widgets["tools/finder"], self.shell.widgets["map"]

    def tabs_shown(self):
        return [button.text() for button in self.map.panel_tabs.buttons() if not button.isHidden()]

    def press(self, button):
        button.clicked.emit()
        settle()

    def test_where_it_is_on_the_left(self):
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            with self.game_data(True):
                self.shell.show_nav(again=True)
                shown = self.shown_nav()
            self.assertEqual("raise", shown[shown.index("tools") - 1])
            self.assertLess(shown.index("tools"), shown.index("help"))

    def test_someone_who_arranged_his_own_pages_still_sees_it(self):
        """他排过先后、藏过别的页，存的那一份里没有这一页：更新以后照样在，他排好的不动。"""
        self.window._kibo_mode.choose("advanced")
        board = self.shell.store.boards["advanced"]
        old = [key for key in self.shell.pages.usual() if key != "tools"]
        board.order, board.away = [*reversed(old)], ["stats"]
        self.shell.pages.sync()
        shown = self.shown_nav()
        self.assertIn("tools", shown)
        self.assertEqual([key for key in board.order if key in shown], [key for key in shown if key in old])
        self.assertLess(shown.index("tools"), shown.index("help"))

    def test_only_that_kind_on_the_map(self):
        self.assertNotIn("宝箱", self.tabs_shown(), "平时不露")
        for group, region in (("lock", "xysg"), ("game", "fls")):
            self.press(self.panel.rows[group].go)
            self.assertEqual(("map", region, {group}, True, ""), (self.shell.bench.current, self.map.canvas.region, set(self.map.chests.groups), self.map.chests.on, self.map.chests.area))
            self.assertTrue(self.map.chest_panel.isVisible())
            self.assertIn("宝箱", self.tabs_shown())
            self.assertEqual({group}, {place.group for place in self.map.chest_panel.rows})
            self.press(self.map.chest_panel.home)
            self.assertEqual("tools", self.shell.bench.current)
            self.assertTrue(self.map.chests.on, "回去看一眼，图上照样画着")
        self.press(self.panel.every)
        self.assertEqual(("xysg", 7), (self.map.canvas.region, len(self.map.chests.groups)))

    def test_what_he_ticked_last_time_does_not_hide_it(self):
        """上回只看「解谜」，这回点的是「开锁小游戏」。"""
        self.window._kibo_mode.prefs.put(chests={"groups": ["puzzle"], "only": False})
        self.press(self.panel.rows["lock"].go)
        self.assertEqual({"lock"}, set(self.map.chests.groups))
        self.assertFalse(self.map.chests.only, "「只看没开过的」照他上回定的")

    def test_in_a_narrow_window_the_map_is_there(self):
        """头一回打开大地图就在窄窗口里，也看得到图；回得去，关得掉。"""
        self.window.resize(700, 640)
        settle()
        self.press(self.panel.rows["lock"].go)
        self.assertEqual((True, True, False), (self.map.canvas.isVisible(), self.map.chest_bar.isVisible(), self.map.chest_panel.isVisible()))
        self.assertTrue(self.map.chest_bar.home.isVisible())
        self.press(self.map.chest_bar.home)
        self.assertEqual("tools", self.shell.bench.current)

    def test_not_drawing_puts_the_page_away(self):
        for off in (lambda: self.press(self.map.chest_panel.off), lambda: self.map.chests.choose(on=False)):
            self.shell.go("tools")
            self.press(self.panel.rows["lock"].go)
            off()
            settle()
            self.assertFalse(self.map.chests.on or self.map.chest_panel.isVisible() or self.map.layers.isVisible())
            self.assertNotIn("宝箱", self.tabs_shown())
            self.map._open_search()
            settle()
            self.assertEqual(0, self.map.panel_pages.currentIndex())

    def test_the_toolbar_no_longer_has_it(self):
        self.shell.go("map")
        settle()
        self.assertFalse([one.text() for one in self.map.findChildren(QAbstractButton) if "找宝箱" in one.text()])

    def test_as_a_small_window(self):
        host = self.shell.host
        host.detach(self.panel, user=True)
        settle()
        self.assertTrue(host.is_out(self.panel))
        self.assertEqual([], clipped(self.panel))
        self.press(self.panel.rows["lock"].go)
        self.assertTrue(self.map.chests.on and self.map.chest_panel.isVisible())


if __name__ == "__main__":
    unittest.main()
