"""大地图上点一处，出来「去这里」（src/ui/go_layer.py）。画布是真的，底图、点位、去不去得了都是编的，离屏窗口，不连游戏。"""
from dataclasses import replace
from json import JSONDecodeError
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

BOSS, KIBO = NS(name="风啸狼", category="boss", sub="boss", region="xysg", x=4300., y=4100., prereq=""), NS(
    name="水灵仔", category="kiboHabitat", sub="", region="xysg", x=4000., y=4000., prereq="")
PORTAL = NS(name="唤雷遗迹·上层", category="transfer", sub="transfer", region="xysg", x=4096., y=4096., prereq="")
EXIT = NS(name="弗利斯城邦", category="transfer", sub="sceneBorderTransfer", region="xysg", x=3900., y=4096., prereq="")


class GoCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from src.kibo import goto
        from src.ui import MapTab, go_layer
        self.ui, self.goto, self.app = go_layer, goto, QApplication.instance() or QApplication([])
        self.shut, self.at = {}, NS(fix=False)
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: next(
            (why for (cx, cy, far), why in self.shut.items() if abs(x - cx) <= far and abs(y - cy) <= far), "")))
        self.enterContext(patch.object(go_layer, "near", lambda region, x, y: "唤雷遗迹传送点东边 120 米"))
        self.sent = self.enterContext(patch.object(go_layer.actions, "go_to", return_value=""))
        self.enterContext(patch.object(go_layer.actions, "FLIP_S", 0))               # 刚冒出来的那一会儿点了不算，见 test_a_double_tap_never_sets_off
        self.count = self.enterContext(patch.object(go_layer.actions, "counting", return_value=0))
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("没有")))
        self.marks = []
        service = NS(maps={"xysg": 1, "fls": 1, "xll": 1}, loading="", status="", state=lambda: self.at, kibo_marks=NS(marks=lambda region: self.marks))
        self.page, self.canvas = QWidget(), MapTab.MapCanvas(service, lambda: False)
        self.canvas.categories = {name: NS(name=name) for name in ("boss", "kiboHabitat", "transfer")}
        self.enterContext(patch.object(self.canvas, "_paint_map", lambda painter: None))
        QVBoxLayout(self.page).addWidget(self.canvas)
        self.canvas.region, self.canvas.zoom, self.canvas.follow = "xysg", 1., False
        self.page.resize(760, 560)
        self.doors = []
        self.bar = self.canvas.go = go_layer.GoBar(self.canvas, self.doors.append)
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.page.show()
        self.app.processEvents()

    def event(self, kind, at, button=None):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        button = button or Qt.LeftButton
        event = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove, "release": QEvent.MouseButtonRelease, "twice": QEvent.MouseButtonDblClick}[kind]
        return QMouseEvent(event, QPointF(at), QPointF(at), Qt.NoButton if kind == "move" else button, Qt.NoButton if kind == "release" else button, Qt.NoModifier)

    def mouse(self, kind, at, button=None, widget=None):
        self.app.sendEvent(widget or self.canvas, self.event(kind, at, button))

    def tap_map(self, x, y, point=None):
        """在图上点一下。x、y 是底图上的位置。"""
        at = self.canvas._screen(x, y)
        self.canvas._hits = [(at, 12, point)] if point is not None else []
        self.mouse("press", at)
        self.mouse("release", at)
        self.app.processEvents()

    def words(self):
        return self.bar.name.text(), self.bar.note.text()

    def press(self, button):
        self.assertTrue(button.isVisibleTo(self.page) and button.isEnabled())
        button.clicked.emit()
        self.app.processEvents()


class PickTests(GoCase):
    def test_a_place_on_the_map_can_be_gone_to(self):
        self.assertFalse(self.bar.isVisible(), "没点过就不出来")
        for point, name in ((PORTAL, "唤雷遗迹传送点"), (KIBO, "水灵仔的刷新点"), (BOSS, "首领风啸狼")):
            with self.subTest(name):
                self.tap_map(point.x, point.y, point)
                self.assertEqual((name, self.ui.STAY), self.words())
                self.press(self.bar.go)
                goal, window = self.sent.call_args.args
                self.assertEqual((name, "xysg", point.x, point.y, ""), (goal.name, goal.region, goal.x, goal.y, goal.note))
                self.assertIs(self.page.window(), window)

    def test_a_boss_is_called_a_boss_wherever_it_is_listed(self):
        """首领在群落表里也登记了一份，点到那一份也叫首领。名字里带点的首领不截：截了就分不清是哪一只。"""
        same = NS(name=BOSS.name, category="kiboHabitat", sub="", region="xysg", x=BOSS.x + 5, y=BOSS.y, prereq="")
        far = NS(name=BOSS.name, category="kiboHabitat", sub="", region="xysg", x=BOSS.x + 900, y=BOSS.y, prereq="")
        self.canvas.data = NS(points=(BOSS, same, far))
        for point, name in ((same, "首领风啸狼"), (far, "风啸狼的刷新点"),
                            (NS(name="幻域兽·柯瑞夏", category="boss", sub="boss", region="xysg", x=4100., y=4100., prereq=""), "首领幻域兽·柯瑞夏")):
            with self.subTest(name):
                self.tap_map(point.x, point.y, point)
                self.assertEqual(name, self.words()[0])

    def test_empty_ground_is_told_by_the_nearest_portal(self):
        self.tap_map(4210., 4050.)
        self.assertEqual("唤雷遗迹传送点东边 120 米", self.words()[0], "坐标数字不给人看")
        self.assertEqual((4210, 4050), (round(self.bar.goal.x), round(self.bar.goal.y)))
        for said, name in (("就在唤雷遗迹传送点旁边", "唤雷遗迹传送点旁边"), (self.ui.UNKNOWN, "你点的那一处")):
            with patch.object(self.ui, "near", lambda region, x, y: said):
                self.tap_map(4100., 4100.)
                self.assertEqual(name, self.words()[0])

    def test_beside_a_boss_it_says_where_it_will_stop(self):
        self.shut = {(BOSS.x, BOSS.y, 30.): "首领的领地里"}
        self.at = NS(fix=True, region="xysg", x=4000., y=4100.)
        self.tap_map(BOSS.x, BOSS.y, BOSS)
        self.assertRegex(self.words()[1], r"^停在它的领地外面，离它 \d+ 米。$")
        self.assertLess(self.bar.goal.x, BOSS.x, "停在人过来的那一侧")
        self.press(self.bar.go)
        self.assertEqual((BOSS.x, BOSS.y), self.sent.call_args.args[0].aim)

    def test_nowhere_to_stop_says_why_and_gives_no_button(self):
        self.shut = {(4096., 4096., 9000.): "地图边界外面"}
        self.tap_map(4200., 4200.)
        self.assertIn("去不了", self.words()[1])
        self.assertFalse(self.bar.go.isVisible())
        self.assertTrue(self.bar.shut.isVisible())
        self.shut = {}
        self.tap_map(EXIT.x, EXIT.y, EXIT)
        self.assertIn("去弗利斯城邦的出口，靠近了会被送走", self.words()[1])
        self.assertFalse(self.bar.go.isVisible())
        self.bar.press()
        self.sent.assert_not_called()

    def test_moving_the_map_or_going_back_is_not_picking(self):
        from PySide6.QtCore import QPointF
        start = QPointF(300, 200)
        self.mouse("press", start)
        self.mouse("move", start + QPointF(40, 0))
        self.mouse("release", start + QPointF(40, 0))
        self.assertIsNone(self.bar.goal)
        self.tap_map(4096., 4096.)
        self.assertIsNotNone(self.bar.goal)
        self.mouse("twice", start)
        self.mouse("release", start)
        self.assertIsNone(self.bar.goal, "双击是回到自己那里")
        self.assertFalse(self.bar.isVisible())

    def test_not_where_it_cannot_be_used(self):
        """画线、看立体地图、预览路线、离线看图、去不了的那张图。"""
        for name, value in (("public", True), ("drawing", True), ("previewing", True), ("region", "xll"), ("relief", NS(isVisible=lambda: True, isHidden=lambda: True))):
            with self.subTest(name):
                self.tap_map(4096., 4096.)
                self.assertTrue(self.bar.isVisible())
                with patch.object(self.canvas, name, value):
                    self.bar.keep()
                    self.assertFalse(self.bar.isVisible(), "点好的也收掉")
                    self.bar.pick(self.canvas.region, 4096., 4096.)
                    self.assertFalse(self.bar.isVisible())

    def test_another_map_drops_it(self):
        self.tap_map(4096., 4096.)
        self.bar.keep()
        self.assertTrue(self.bar.isVisible())
        self.canvas.region = "fls"
        self.bar.keep()
        self.assertFalse(self.bar.isVisible())

    def test_a_star_can_be_gone_to(self):
        """特殊奇波的标记，点它出来的菜单里有一条。"""
        self.marks = [{"id": "a", "region": "xysg", "x": 4120., "y": 4080., "edge": False, "time": "03:00", "radius": 8}]
        rows = {}
        with patch("src.ui.MapTab.QMenu") as menu, patch("src.ui.MapTab.mark_lines", return_value=["闪光，03:00"]):
            menu.return_value.addAction.side_effect = lambda text: rows.setdefault(text, Mock())
            menu.return_value.exec.side_effect = lambda _at: rows["让软件飞过去"]
            self.mouse("press", self.canvas._screen(4120., 4080.))
        self.assertEqual(["闪光，03:00", "让软件飞过去", "删除这个特殊奇波标点"], list(rows))
        self.assertEqual("唤雷遗迹传送点东边 120 米的特殊奇波", self.words()[0])
        self.press(self.bar.go)
        self.assertEqual((4120, 4080), (round(self.sent.call_args.args[0].x), round(self.sent.call_args.args[0].y)))
        self.canvas.region = self.marks[0]["region"] = "xll"
        rows.clear()
        with patch("src.ui.MapTab.QMenu") as menu, patch("src.ui.MapTab.mark_lines", return_value=[]):
            menu.return_value.addAction.side_effect = lambda text: rows.setdefault(text, Mock())
            self.mouse("press", self.canvas._screen(4120., 4080.))
        self.assertEqual(["删除这个特殊奇波标点"], list(rows), "那张图飞不过去，就不给这一条")

    def test_not_sure_there_is_one_is_not_called_one(self):
        """没看清的、早就没了的，不能说那里有一只。"""
        mark = {"id": "a", "region": "xysg", "x": 4120., "y": 4080., "edge": True}
        self.bar.pick_mark(mark, "那只没看清的奇波")
        self.assertEqual("唤雷遗迹传送点东边 120 米那只没看清的奇波", self.words()[0])
        self.bar.pick_mark(mark, "")
        self.assertEqual("唤雷遗迹传送点东边 120 米", self.words()[0])

    def test_near_the_way_out_to_another_map(self):
        """出口的图标放大以后只占几米，点在它旁边和点中它是一回事。离得远的照样能去。"""
        from src.ui.go_layer import METERS_PER_PIXEL, NEAR_OUT_M
        self.canvas.data = NS(points=(EXIT, PORTAL))
        away = NEAR_OUT_M / METERS_PER_PIXEL["xysg"]
        self.tap_map(EXIT.x + away - 5, EXIT.y)
        self.assertIn("这里挨着去弗利斯城邦的出口，靠近了会被送走", self.words()[1])
        self.assertFalse(self.bar.go.isVisible())
        self.tap_map(EXIT.x + away + 5, EXIT.y)
        self.assertTrue(self.bar.go.isVisible())
        with patch.object(self.ui, "near", lambda region, x, y: "弗利斯城邦传送点北边 80 米"):
            self.tap_map(EXIT.x + away + 50, EXIT.y)
        self.assertEqual("通往弗利斯城邦的出口北边 80 米", self.words()[0], "不说清楚，像是要去那张图")

    def test_a_map_he_chose_himself_stays(self):
        """图是他自己选的，点了一处以后，定位认出人在另一张图也不能把图跳回去。没选过的照样跟着人走。"""
        for chosen, follow in ((True, False), (False, True)):
            with self.subTest(chosen=chosen), patch.object(self.canvas, "auto_region", lambda: not chosen):
                self.canvas.follow = True
                self.tap_map(4096., 4096.)
                self.assertEqual(follow, self.canvas.follow)

    def test_the_points_cannot_be_read(self):
        """资料缺了：说一声，地图别粘在鼠标上。"""
        for error in (FileNotFoundError(), KeyError("points"), JSONDecodeError("x", "", 0)):
            with self.subTest(type(error)), patch.object(self.goto, "settle", side_effect=error):
                self.tap_map(4096., 4096.)
                self.assertEqual("点位资料读不出来，不知道哪里能停，去不了。", self.words()[1])
                self.assertFalse(self.bar.go.isVisible())
        at = self.canvas._screen(4200., 4096.)
        self.mouse("press", at)
        with patch.object(self.bar, "pick", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.canvas.mouseReleaseEvent(self.event("release", at))
        self.assertIsNone(self.canvas._drag)


class GoTests(GoCase):
    def test_every_refusal_is_explained(self):
        from src.kibo.channel.orders import WHY
        self.assertLessEqual({*WHY, "busy"} - {"first"}, set(self.ui.REFUSED), "软件会说的缘故，这里都要有话")
        for refused, (words, door) in self.ui.REFUSED.items():
            with self.subTest(refused):
                self.sent.return_value = refused
                self.tap_map(4096., 4096.)
                self.press(self.bar.go)
                self.assertEqual(words, self.words()[1])
                if door:
                    self.assertEqual((self.ui.DOORS[door][0], ""), (self.bar.go.text(), self.bar.go.toolTip()), "这时点下去只是带路，不能还写着会动鼠标键盘")
                    self.sent.reset_mock()
                    self.press(self.bar.go)
                    self.assertEqual(door, self.doors.pop())
                    self.sent.assert_not_called()
                self.assertEqual(("去这里", self.ui.TIP), (self.bar.go.text(), self.bar.go.toolTip()), "办好了回来，直接就能点")
                self.sent.return_value = "没见过的缘故"
                self.press(self.bar.go)
                self.assertEqual(self.ui.REFUSED["none"][0], self.words()[1])

    def test_a_double_tap_never_sets_off(self):
        """双击地图是回到自己那里。头一下这一条就冒出来了，第二下正好落在「去这里」上：不满 0.8 秒点了不算。换到上边去的那一下也一样。"""
        now = [100.]
        with patch.object(self.ui.actions, "_now", lambda: now[0]), patch.object(self.ui.actions, "FLIP_S", .8):
            self.tap_map(4096., 4096.)
            self.press(self.bar.go)
            self.sent.assert_not_called()
            now[0] += .81
            self.tap_map(4096., 4096.)
            self.press(self.bar.go)
            self.sent.assert_not_called()                                    # 还是那一处，也重新计时
            now[0] += .81
            low = self.canvas.height() / 2 - 30                              # 点在下边，这一条换到上边去了
            self.tap_map(4096., 4096. + low)
            self.press(self.bar.go)
            self.sent.assert_not_called()
            now[0] += .81
            self.sent.return_value = "risk"
            self.press(self.bar.go)
            self.press(self.bar.go)
            self.assertEqual((1, []), (self.sent.call_count, self.doors), "刚换成「去首页打勾」，那句话还没看过")
            now[0] += .81
            self.press(self.bar.go)
            self.assertEqual(["risk"], self.doors)

    def test_the_tick_is_seen_without_pressing(self):
        """他自己去把勾打上了，没点带路的按钮：那句「还没打勾」要自己收掉。"""
        self.bar.look()                                                     # 什么都没点也不能出错
        self.sent.return_value = "risk"
        self.tap_map(4096., 4096.)
        self.press(self.bar.go)
        for refused, words in (("risk", "去首页打勾"), ("busy", "去这里")):
            with patch.object(self.ui.actions, "_task", return_value=None), patch.object(self.ui.actions, "_refusal", return_value=refused):
                self.bar.look()
            self.assertEqual(words, self.bar.go.text())
        self.press(self.bar.go)
        self.bar.shut.clicked.emit()
        with patch.object(self.ui.actions, "_refusal", side_effect=AssertionError("收掉了就不用再问")):
            self.bar.look()

    def test_not_written_down_is_told(self):
        self.sent.side_effect = PermissionError
        self.tap_map(4096., 4096.)
        self.press(self.bar.go)
        self.assertEqual(self.ui.UNSAVED, self.words()[1])
        self.assertTrue(self.bar.go.isVisible(), "还能再点一次")

    def test_on_his_own_desktop_it_counts_first(self):
        """用自己的桌面要先数几秒。这时叫他用鼠标去点停止，和状态条写的「先别碰」正好相反。"""
        self.count.return_value = 5
        self.tap_map(4096., 4096.)
        self.press(self.bar.go)
        self.assertEqual(self.ui.COUNT, self.words()[1])
        self.assertIn("先别碰鼠标键盘", self.ui.COUNT)

    def test_once_it_is_off_it_cannot_be_pressed_twice(self):
        self.tap_map(4096., 4096.)
        self.press(self.bar.go)
        self.assertEqual(self.ui.GO, self.words()[1])
        self.assertFalse(self.bar.go.isVisible() or self.bar.shut.isVisible(), "已经出发了，叉停不了它")
        self.bar.press()
        self.sent.assert_called_once()
        self.bar._left.timeout.emit()
        self.assertFalse(self.bar.isVisible(), "飞到哪了首页和状态条会说")
        self.tap_map(4200., 4096.)
        self.assertTrue(self.bar.go.isVisible() and self.bar.shut.isVisible())

    def test_picking_again_right_after_leaving_is_not_wiped(self):
        self.tap_map(4096., 4096.)
        self.press(self.bar.go)
        self.tap_map(4200., 4096.)
        self.assertFalse(self.bar._left.isActive())
        self.assertTrue(self.bar.isVisible())


class LookTests(GoCase):
    def test_the_map_does_not_move_and_the_bar_is_not_the_map(self):
        from PySide6.QtCore import QPointF
        size, center = self.canvas.size(), self.canvas.center
        self.tap_map(4096., 4096.)
        self.assertEqual((size, center), (self.canvas.size(), self.canvas.center))
        goal = self.bar.goal
        spot = QPointF(6, 6)
        self.mouse("press", spot, widget=self.bar)
        self.mouse("release", spot, widget=self.bar)
        self.assertIsNone(self.canvas._drag)
        self.assertIs(goal, self.bar.goal, "点在这一条上，不算又点了地图")

    def test_fits_at_every_width(self):
        from PySide6.QtCore import QPoint, QRect
        long = "停在它旁边 130 米的地方：它在飞不进去的地方"
        for wide in (1200, 760, 452, 420, 390, 360, 340, 320):
            self.page.resize(wide, 480)
            self.app.processEvents()
            self.tap_map(4096., 4096.)
            for text, door in ((self.ui.STAY, ""), (long, ""), self.ui.REFUSED["risk"]):
                with self.subTest(wide=wide, text=text[:12]):
                    self.bar._say(text, door)
                    for _ in range(4):
                        self.app.processEvents()                            # 换了字要一层一层往外重排，只转一圈量到的还是旧的
                    self.assertTrue(self.canvas.rect().contains(self.bar.geometry()), self.bar.geometry())
                    for label in (self.bar.name, self.bar.note):
                        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    rects = [QRect(widget.mapTo(self.bar, QPoint()), widget.size()) for widget in (self.bar.note, self.bar.go, self.bar.shut)]
                    self.assertTrue(all(self.bar.rect().contains(rect) for rect in rects))
                    self.assertFalse(rects[0].intersects(rects[1]) or rects[1].intersects(rects[2]))

    def test_the_bar_stays_at_the_bottom_when_the_window_changes(self):
        self.tap_map(4096., 4096.)
        for wide, high in ((900, 700), (500, 420)):
            self.page.resize(wide, high)
            self.app.processEvents()
            self.assertEqual(self.canvas.height() - self.ui.EDGE, self.bar.geometry().bottom() + 1)
            self.assertAlmostEqual(self.canvas.width() / 2, self.bar.geometry().center().x(), delta=1)

    def test_it_never_covers_the_place(self):
        """点在地图下边，这一条就贴到上边去，之后换字也不来回跳。"""
        for wide in (760, 420):
            self.page.resize(wide, 480)
            self.app.processEvents()
            for high, up in ((self.canvas.height() - 20, True), (self.canvas.height() / 2, False), (40, False)):
                with self.subTest(wide=wide, high=high):
                    self.tap_map(4096., 4096. + high - self.canvas.height() / 2)
                    at = self.bar._at().toPoint()
                    self.assertFalse(self.bar.geometry().contains(at))
                    self.assertEqual(up, self.bar.y() == self.ui.EDGE)
                    self.bar._say(*self.ui.REFUSED["risk"])
                    self.assertEqual(up, self.bar.y() == self.ui.EDGE)

    def test_it_never_covers_the_place_on_the_shortest_map(self):
        """地图最矮只有 200 高，话长的时候这一条占掉一小半：点在哪都不压住。压住了，双击的第二下就落在它上面。"""
        self.page.resize(420, 200)
        self.app.processEvents()
        self.assertEqual(200, self.canvas.height())
        for note in ("", "停在它旁边 128 米的地方：它在首领雷冠牦的领地里"):
            with patch.object(self.goto, "settle", lambda goal, here, note=note: replace(goal, note=note)):
                for high in range(0, 201, 5):
                    with self.subTest(note=note, high=high):
                        self.tap_map(4096., 4096. + high - self.canvas.height() / 2)
                        self.assertFalse(self.bar.geometry().contains(self.bar._at().toPoint()), self.bar.geometry())

    def test_a_pin_marks_the_place(self):
        from PySide6.QtGui import QImage, QPainter
        self.shut = {(4096., 4096., 20.): "首领的领地里"}

        def painted(x, y):
            image = QImage(self.canvas.size(), QImage.Format_RGB32)
            image.fill("#000000")
            with QPainter(image) as painter:
                self.bar.paint(painter)
            at = self.canvas._screen(x, y).toPoint()
            return image.pixelColor(at.x(), at.y() - 12).name()
        self.assertEqual("#000000", painted(4096., 4096.))
        self.tap_map(4096., 4096.)
        self.assertEqual(self.ui.PIN.lower(), painted(4096., 4096.), "停在旁边的，针也插在点的地方")
        self.shut = {(4096., 4096., 9000.): "飞不进去的地方"}
        self.tap_map(4096., 4096.)
        self.assertEqual(self.ui.DULL.lower(), painted(4096., 4096.))
        self.canvas.region = "fls"
        self.assertEqual("#000000", painted(4096., 4096.))


class PageTests(unittest.TestCase):
    """接在大地图页上。"""

    def setUp(self):
        from tests.test_map_tab_ui import SweptAndMarkTests
        self.page = SweptAndMarkTests("test_layer_is_on_by_default_and_the_switch_hides_it")
        self.addCleanup(self.page.doCleanups)
        self.page.setUp()
        self.tab, self.app = self.page.tab, self.page.app
        from src.kibo import goto
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: ""))

    def test_the_found_one_and_the_searched_one_offer_it(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        bar = self.tab.go_bar
        self.assertFalse(bar.isVisible())
        mark = self.page.see(4200., 4100., times=3)
        self.tab._focus_mark(mark)
        self.assertTrue(bar.isVisible())
        self.assertTrue(bar.name.text().endswith("的特殊奇波"), bar.name.text())
        self.tab.layers_button.setChecked(True)
        item = QListWidgetItem("水灵仔")
        item.setData(Qt.UserRole, KIBO)
        self.tab._jump(item)
        self.app.processEvents()
        self.assertEqual("水灵仔的刷新点", bar.name.text())
        self.assertIsNot(None, bar.goal)

    def test_put_away_by_drawing_and_another_map(self):
        bar = self.tab.go_bar
        for name, act, back in (("画线", lambda: self.tab.draw_route.setChecked(True), lambda: self.tab.draw_route.setChecked(False)),
                                ("换图", lambda: self.tab.region_box.setCurrentIndex(2), lambda: self.tab.region_box.setCurrentIndex(1))):
            with self.subTest(name):
                bar.pick("xysg", 4096., 4096.)
                self.assertTrue(bar.isVisible())
                act()
                self.app.processEvents()
                self.assertFalse(bar.isVisible())
                back()
                self.app.processEvents()

    def test_the_line_under_the_map_says_it_can_be_done(self):
        self.tab._sync_view()
        self.assertIn("点一处，能让软件飞过去", self.tab.legend.toolTip())
        with patch.object(self.tab.canvas, "public", True), patch.object(self.tab, "_public_sketch", True, create=True):
            self.tab._sync_view()
            self.assertIn("这页只看画面，不会操作游戏", self.tab.legend.toolTip(), "离线看图时点了没有反应，就别这么写")
        self.tab._sync_view()

    def test_the_ones_not_seen_clearly(self):
        """「可能还有」的那几只，从「看看在哪」跳过去，不说成已经确认的。"""
        self.page.see(4200., 4100., times=1)
        likely = [{"id": "q", "region": "xysg", "x": 4300., "y": 4100., "edge": True, "first": 1.}]
        with patch.object(self.tab, "_likely", lambda region=None: likely):
            self.tab._next_hint()
        self.assertTrue(self.tab.go_bar.name.text().endswith("那只没看清的奇波"), self.tab.go_bar.name.text())




if __name__ == "__main__":
    unittest.main()
