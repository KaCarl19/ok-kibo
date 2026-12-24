"""大地图上的宝箱（src/ui/chest_layer.py）。画布、点位、随包资料是真的，底图是一块黑的，开过的账在临时文件夹，离屏窗口，不连游戏。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from src.kibo import account, world_chests


class ChestCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from src.ui import MapTab, chest_layer
        self.ui, self.app = chest_layer, QApplication.instance() or QApplication([])
        root = Path(self.enterContext(TemporaryDirectory())) / "user_data"
        root.mkdir()
        self.enterContext(patch.object(world_chests, "FILE", root / "world_chests.json"))
        self.book = account.Accounts(root)
        self.enterContext(patch.object(account, "COST", 2))
        self.enterContext(patch.object(account, "at", lambda _root=None: self.book))
        self.service = MagicMock()
        self.service.maps, self.service.special_kibo_at = {"xysg": 1, "fls": 1, "xll": 1}, 0.
        self.service.no_go.return_value, self.service.kibo_marks.marks.return_value, self.service.kibo_marks.likely.return_value = [], [], []
        self.service.state.return_value.fix = False
        self.service.route_snapshot.return_value = dict(route=[], mountains=[], events=[], target_index=None)
        self.page, self.canvas = QWidget(), MapTab.MapCanvas(self.service, lambda: False)
        black = QPixmap(8, 8)
        black.fill(Qt.GlobalColor.black)
        self.enterContext(patch.object(self.canvas, "_base", return_value=(black, 0, 0)))
        QVBoxLayout(self.page).addWidget(self.canvas)
        self.canvas.region, self.canvas.zoom, self.canvas.follow = "xysg", 1., False
        self.page.resize(760, 560)
        self.layer = self.canvas.chests = chest_layer.ChestLayer(self.canvas, self.page)
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.page.show()
        self.app.processEvents()

    def place(self, id):
        return world_chests._shipped()[0][id]

    def first(self, group, region="xysg"):
        return next(place for place in world_chests.places(region) if place.group == group)

    def look_at(self, place, zoom=1.):
        self.canvas.region, self.canvas.center, self.canvas.zoom = place.point.region, (place.point.x, place.point.y), zoom

    def drawn(self):
        """这一屏上点得到的，编号一个一个列出来，画了两遍的就有两个。"""
        self.canvas.grab()
        return [point.sid for _at, _radius, point in self.canvas._hits]


class DrawTests(ChestCase):
    def test_nothing_changes_until_asked(self):
        place = self.first("walk")
        self.look_at(place)
        self.canvas.enabled = {self.canvas.data.filter_key(place.point)}
        with_layer = self.drawn()
        self.canvas.chests = None
        self.assertEqual(with_layer, self.drawn())
        self.assertIn(place.point.sid, with_layer)
        self.canvas.enabled, self.canvas.chests = set(), self.layer
        self.assertEqual([], self.drawn())

    def test_a_chest_is_never_drawn_twice(self):
        """勾了「固定宝箱」又打开这一层：每处只有一个。不想看的那种也不能从点位那一层冒出来。"""
        for group in ("walk", "lock"):
            place = self.first(group)
            self.look_at(place)
            self.canvas.enabled = set(self.canvas.data.keys)
            self.layer.choose(on=True, groups=frozenset(world_chests.GROUPS))
            self.assertEqual(1, self.drawn().count(place.point.sid))
            self.layer.choose(groups=self.layer.groups - {group})
            self.assertEqual(0, self.drawn().count(place.point.sid))

    def test_a_found_chest_is_not_drawn_again(self):
        """搜出来选中的那一处，点位那一层会另外补画。"""
        place = self.first("lock")
        self.look_at(place)
        self.canvas.enabled, self.canvas.selected_point = {self.canvas.data.filter_key(place.point)}, place.point
        self.layer.choose(on=True)
        self.assertEqual(1, self.drawn().count(place.point.sid))

    def test_none_is_dropped_when_zoomed_out(self):
        """点位那一层 24 像素里只留一个。这里一处都不能省。"""
        for region in ("xysg", "fls", "xll"):
            self.canvas.region, self.canvas.center, self.canvas.zoom, self.canvas.enabled = region, (4096., 4096.), 1 / 16, set()
            self.layer.choose(on=True)
            self.assertEqual(sorted(place.point.sid for place in world_chests.places(region)), sorted(self.drawn()))

    def test_offline_map_draws_them_too(self):
        place = self.first("walk")
        self.look_at(place)
        self.layer.choose(on=True)
        self.canvas.public = True
        self.assertIn(place.point.sid, self.drawn())

    def test_the_nearest_of_a_pile_is_picked(self):
        """整张图缩到最小，大半和别的挤在一起：点哪个就是哪个，不是最上面的那个。"""
        self.canvas.center, self.canvas.zoom = (4096., 4096.), 1 / 16
        self.layer.choose(on=True)
        self.drawn()
        spots = {place.point.sid: self.canvas._screen(place.point.x, place.point.y) for place in self.layer.shown()}
        for place in self.layer.shown():
            at = spots[place.point.sid]
            got = spots[self.layer.at(at).sid]
            self.assertEqual((at.x(), at.y()), (got.x(), got.y()))
        from PySide6.QtCore import QPointF
        self.assertIsNone(self.layer.at(QPointF(-500, -500)))

    def test_a_gate_in_the_open_is_still_its_own(self):
        """传送点、首领也画着：点在它正中间就是它，不是旁边的宝箱。点在宝箱正中间还是宝箱。"""
        self.layer.choose(on=True)
        others = [point for point in self.canvas.data.points if point.region == "xysg" and point.category in ("transfer", "boss")]
        self.canvas.enabled = {self.canvas.data.filter_key(point) for point in others}
        checked = 0
        for zoom in (1 / 16, 1 / 8, 1 / 4, 1 / 2):
            for one in others:
                self.canvas.center, self.canvas.zoom = (one.x, one.y), zoom
                self.canvas.grab()
                hits = {point.sid: at for at, _radius, point in self.canvas._hits}
                if one.sid not in hits:                                  # 点位那一层挤在一起只画一个
                    continue
                got = self.layer.at(hits[one.sid])
                self.assertEqual((hits[one.sid].x(), hits[one.sid].y()), (hits[got.sid].x(), hits[got.sid].y()), (one.name, zoom))
                checked += 1
        self.assertGreater(checked, 60)
        place = self.first("lock")
        self.look_at(place, 1 / 16)
        self.canvas.grab()
        self.assertEqual(place.point.sid, self.layer.at(self.canvas._screen(place.point.x, place.point.y)).sid)

    def test_what_to_see_first_is_drawn_only_when_picked(self):
        """1、2、3 和「台」。没点中不画，不然满图都是线。"""
        place = self.place("100:1500128")
        stop = place.stops[0]
        self.canvas.center, self.canvas.zoom = (stop.x, stop.y), 1.
        self.layer.choose(on=True)

        def colour():
            image = self.canvas.grab().toImage()
            ratio = image.devicePixelRatio()
            at = self.canvas._screen(stop.x, stop.y)
            return image.pixelColor(round((at.x() - 7) * ratio), round(at.y() * ratio)).name().upper()
        self.assertNotEqual(self.ui.WAY, colour())
        self.layer.pick(place)
        self.assertEqual(self.ui.WAY, colour())
        self.layer.choose(on=False)
        self.assertEqual(self.ui.WAY, colour(), "从「固定宝箱」那一层点的，也标出来")
        self.canvas.region = "fls"
        self.assertNotEqual(self.ui.WAY, colour())

    def test_without_the_file_the_map_still_paints(self):
        with patch.object(world_chests, "_shipped", lambda: ({}, {})):
            world_chests.places.cache_clear()
            world_chests.sids.cache_clear()
            self.addCleanup(world_chests.places.cache_clear)
            self.addCleanup(world_chests.sids.cache_clear)
            self.layer.choose(on=True)
            self.assertEqual([], self.drawn())


class MarkTests(ChestCase):
    def test_opened_goes_away_and_comes_back(self):
        place = self.first("walk")
        self.look_at(place)
        self.layer.choose(on=True)
        self.layer.pick(place)
        self.assertTrue(self.layer.mark([place], True))
        self.assertIn(place.point.sid, self.drawn(), "正点着的先画淡，马上没了会找不到")
        self.assertTrue(self.layer.is_open(place))
        self.layer.pick(None)
        self.assertNotIn(place.point.sid, self.drawn())
        self.layer.choose(only=False)
        self.assertIn(place.point.sid, self.drawn())
        self.layer.choose(only=True)
        self.assertTrue(self.layer.mark([place], False))
        self.assertIn(place.point.sid, self.drawn())

    def test_undo_takes_back_only_this_batch(self):
        one, two, *more = world_chests.places("xysg")[:5]
        self.assertFalse(self.layer.undo())
        self.layer.mark([one], True)
        self.layer.mark([one, two, *more], True)
        self.assertTrue(self.layer.undo())
        self.assertEqual({one.id}, set(world_chests.opened()), "以前就标着的不动")
        self.assertFalse(self.layer.undo())

    def test_not_saved_changes_nothing(self):
        place = self.first("walk")
        with patch.object(world_chests, "mark", side_effect=OSError("满了")), self.assertLogs(self.ui.logger, "WARNING"):
            self.assertFalse(self.layer.mark([place], True))
        self.assertFalse(self.layer.is_open(place))
        self.assertEqual((), self.layer.last)

    def test_undo_never_reaches_another_account(self):
        """标了一批，换了号，再点撤销：不能动到新号的账。换回来，标过的还在。"""
        one, two = world_chests.places("xysg")[:2]
        self.book.turn("aaaa")
        self.layer.mark([one, two], True)
        self.book.turn("bbbb")
        self.assertFalse(self.layer.is_open(one))
        self.layer.mark([one], True)
        self.layer.last = ()
        self.book.turn("aaaa")
        self.assertTrue(self.layer.is_open(two))
        self.assertFalse(self.layer.undo())
        self.assertEqual({one.id, two.id}, set(world_chests.opened()))
        self.book.turn("bbbb")
        self.assertEqual({one.id}, set(world_chests.opened()))

    def test_the_batch_is_dropped_the_moment_the_account_changes(self):
        one, two = world_chests.places("xysg")[:2]
        self.book.turn("aaaa")
        self.layer.mark([one, two], True)
        self.assertEqual((one.id, two.id), self.layer.last)
        self.book.turn("bbbb")
        self.assertEqual((), self.layer.last)

    def test_a_busy_book_is_read_again(self):
        """账一时打不开，先当没标过画着，过一会儿自己再读，不用重开软件。"""
        place = self.first("walk")
        world_chests.mark([place.id], True)
        with patch.object(world_chests, "opened", side_effect=PermissionError("占着")), self.assertLogs(self.ui.logger, "WARNING"):
            self.assertFalse(self.layer.is_open(place))
        self.layer._again()
        self.assertTrue(self.layer.is_open(place))

    def test_an_area_belongs_to_its_own_map(self):
        area = self.first("walk").area
        self.layer.choose(area=area)
        self.assertEqual({area}, {place.area for place in self.layer.here()})
        self.canvas.region = "fls"
        self.assertEqual(166, len(self.layer.here()), "换了图还照旧图的地区筛，就一处都没有了")


class BarCase(ChestCase):
    def setUp(self):
        super().setUp()
        from src.kibo import goto
        from src.ui import go_layer
        self.go = go_layer
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: ""))
        self.sent = self.enterContext(patch.object(go_layer.actions, "go_to", return_value=""))
        self.enterContext(patch.object(go_layer.actions, "counting", return_value=0))
        self.enterContext(patch.object(go_layer.actions, "FLIP_S", 0))
        self.bar = self.canvas.go = go_layer.GoBar(self.canvas)
        self.layer.choose(on=True)

    def tap(self, place, zoom=1.):
        """在图上点这一处，真的鼠标一按一松。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        self.look_at(place, zoom)
        self.canvas.grab()
        at = QPointF(self.canvas._screen(place.point.x, place.point.y))
        with patch.object(self.canvas, "map_data", return_value=1), patch("src.ui.MapTab.QToolTip") as tip:
            for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
                self.app.sendEvent(self.canvas, QMouseEvent(kind, at, at, Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))
        tip.showText.assert_not_called()
        self.app.processEvents()

    def lines(self):
        return self.bar.name.text(), self.bar.how.text(), self.bar.care.text() if self.bar.care.isVisibleTo(self.bar) else ""


class HowTests(BarCase):
    def test_every_kind_says_something(self):
        from src.ui.texts import t
        self.assertEqual(set(world_chests.KINDS), set(self.ui.HOW))
        self.assertEqual(set(world_chests.GROUPS), set(self.ui.MARKS))
        for region in ("xysg", "fls", "xll"):
            for place in world_chests.places(region):
                how, care = self.ui.words(place)
                self.assertTrue(how.endswith("。"))
                self.assertEqual(len(place.boxes) == 3, how.endswith(t("chest.three")), place.id)

    def test_tapping_says_how_to_open(self):
        """照编号挑的真东西。要留意的那几句，用得着才说。"""
        cases = {"100:1500128": ("锁芯校准", "钥匙来回滑", ("先点开图上标的 3 处晶石", "「台」")),
                 "100:1500127": ("锁芯校准", "钥匙来回滑", ("先去点图上「台」那里",)),
                 "100:2610107": ("锁链宝箱", "图上标着 1、2、3", ("在高处，比地面高大约 27 米",)),
                 "100:300309": ("坐骑挑战", "最多 3 个", ("箱子在图上标「箱」的地方", "要先星识等级到 20 级、做到任务「迫近的阴影」，这里才有", "在高处")),
                 "100:300384": ("指路草引路", "那株特别的草", ("箱子在图上标「箱」的地方",)),
                 "100:400352": (None, "", ("多半在山洞里，从上面下不去",))}
        for layer_on in (True, False):                                   # 图层关着，从「固定宝箱」那一层点的也一样
            self.layer.choose(on=layer_on)
            self.canvas.enabled = set(self.canvas.data.keys)
            for id, (name, how, cares) in cases.items():
                with self.subTest(id, layer_on=layer_on):
                    place = self.place(id)
                    if layer_on:
                        self.tap(place)
                    else:
                        self.look_at(place)
                        self.bar.pick("xysg", place.point.x, place.point.y, place.point)
                    said = self.lines()
                    self.assertEqual(name or place.point.sub, said[0])
                    self.assertIn(how, said[1])
                    for care in cares:
                        self.assertIn(care, said[2])
                    self.assertTrue(self.bar.did.isVisible() and self.bar.go.isVisible())
                    self.assertEqual(place, self.layer.picked)
        plain = next(place for place in world_chests.places("xysg") if place.group == "walk" and not (place.high or place.needs or place.stops))
        self.tap(plain)
        self.assertEqual(("木质宝箱" if plain.boxes == "木" else plain.point.sub, "走到跟前打开就行。", ""), self.lines())

    def test_the_one_under_the_mouse_not_the_one_on_top(self):
        """缩到最小点一处：旁边那处后画、压在它上面，说的还是点着的这处。"""
        places = world_chests.places("xysg")
        near = lambda one, two: ((one.point.x - two.point.x) ** 2 + (one.point.y - two.point.y) ** 2) ** .5 / 16
        below = next(one for i, one in enumerate(places) if any(2 < near(one, two) < 8 for two in places[i + 1:]) and all(near(one, two) > 2 for two in places if two is not one))
        self.tap(below, 1 / 16)
        self.assertEqual(below, self.bar.chest)

    def test_done_and_back(self):
        from src.ui.texts import t
        place = self.first("walk")
        self.layer.choose(on=True)
        self.tap(place)
        self.assertEqual(t("chest.done"), self.bar.did.text())
        self.bar.did.clicked.emit()
        self.assertEqual({place.id}, set(world_chests.opened()))
        self.assertEqual(t("chest.undone"), self.bar.did.text())
        self.assertIn(place.point.sid, self.drawn())
        self.layer.undo()
        self.assertEqual(t("chest.done"), self.bar.did.text(), "在别处撤销的，这里也跟着变")
        self.bar.did.clicked.emit()
        self.bar.shut.clicked.emit()
        self.assertNotIn(place.point.sid, self.drawn(), "收起来了，图上才没")
        self.assertIsNone(self.layer.picked)

    def test_not_saved_is_told(self):
        from src.ui.texts import t
        place = self.first("walk")
        self.layer.choose(on=True)
        self.tap(place)
        with patch.object(world_chests, "mark", side_effect=OSError("满了")), self.assertLogs(self.ui.logger, "WARNING"):
            self.bar.did.clicked.emit()
        self.assertEqual((t("chest.unsaved"), t("chest.done")), (self.lines()[2], self.bar.did.text()))
        self.assertIn(place.point.sid, self.drawn())
        self.bar.did.clicked.emit()
        self.assertEqual("", self.lines()[2], "存下来了，那句就不用留着")

    def test_double_tap_never_marks(self):
        """双击地图是回到自己那里，第二下会落在刚冒出来的这一条上。飞不了的图没有「去这里」，也一样要等一会儿。"""
        now = [100.]
        with patch.object(self.go.actions, "_now", lambda: now[0]), patch.object(self.go.actions, "FLIP_S", .8):
            for region in ("xysg", "xll"):
                place = self.first("walk", region)
                self.tap(place)
                self.bar.did.clicked.emit()
                self.assertEqual({}, world_chests.opened())
                now[0] += .81
                self.bar.did.clicked.emit()
                self.bar.did.clicked.emit()                              # 刚换成「改回没开」，手快多点的一下不算
                self.assertEqual({place.id}, set(world_chests.opened()))
                world_chests.mark([place.id], False)
                self.layer.reload()
                now[0] += .81

    def test_it_stays_after_leaving(self):
        """点了「去这里」过 5 秒，别的地方照旧收掉；宝箱留着，飞到了正要看怎么开。"""
        place = self.first("walk")
        self.tap(place)
        how = self.lines()[1]
        self.bar.go.clicked.emit()
        self.sent.assert_called_once()
        self.assertFalse(self.bar.go.isVisible() or self.bar.shut.isVisible())
        self.assertTrue(self.bar.did.isVisible())
        self.bar._left.timeout.emit()
        self.assertEqual(how, self.lines()[1])
        self.assertTrue(self.bar.isVisible() and self.bar.did.isVisible() and self.bar.go.isVisible() and self.bar.shut.isVisible())
        self.bar.pick("xysg", 4096., 4096.)
        self.assertFalse(self.bar.did.isVisible() or self.bar.how.isVisible() or self.bar.care.isVisible())
        self.assertIsNone(self.layer.picked)
        self.bar.go.clicked.emit()
        self.bar._left.timeout.emit()
        self.assertFalse(self.bar.isVisible())

    def test_the_village_and_offline_map_still_tell(self):
        from src.ui.texts import t
        village = self.first("walk", "xll")
        self.tap(village)
        self.assertEqual("走到跟前打开就行。", self.lines()[1])
        self.assertEqual(t("chest.no_village"), self.bar.note.text())
        self.assertTrue(self.bar.did.isVisible())
        self.assertFalse(self.bar.go.isVisible())
        self.canvas.public = True
        for region in ("xysg", "fls"):
            self.tap(self.first("walk", region))
            self.assertEqual((t("chest.no_offline"), False, True), (self.bar.note.text(), self.bar.go.isVisible(), self.bar.did.isVisible()))
        self.bar.pick("fls", 4096., 4096.)
        self.assertFalse(self.bar.isVisible(), "不是宝箱的，离线看图照旧不出来")

    def test_connecting_brings_the_button_and_leaving_takes_it_away(self):
        """点着一处的时候连上了游戏、断开了：怎么开留着，「去这里」跟着有没有。"""
        self.canvas.public = True
        self.tap(self.first("walk"))
        for public in (False, True):
            self.canvas.public = public
            self.bar.keep()
            self.assertEqual((True, not public), (self.bar.did.isVisible(), self.bar.go.isVisible()))
        for name, value in (("drawing", True), ("previewing", True), ("region", "fls")):
            with self.subTest(name):
                self.canvas.region = "xysg"
                self.tap(self.first("walk"))
                with patch.object(self.canvas, name, value):
                    self.bar.keep()
                    self.assertFalse(self.bar.isVisible())

    def test_the_long_words_fit(self):
        from PySide6.QtCore import QPoint, QRect
        place = max((place for region in ("xysg", "fls") for place in world_chests.places(region)), key=lambda place: len("".join(self.ui.words(place))))
        for wide in (760, 420, 340):
            self.page.resize(wide, 560)
            self.app.processEvents()
            self.tap(place)
            for _ in range(4):
                self.app.processEvents()
            with self.subTest(wide):
                self.assertTrue(self.canvas.rect().contains(self.bar.geometry()), self.bar.geometry())
                labels = [self.bar.name, self.bar.how, self.bar.care, self.bar.note]
                for label in labels:
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                rects = [QRect(one.mapTo(self.bar, QPoint()), one.size()) for one in (*labels, self.bar.did, self.bar.go, self.bar.shut)]
                for i, one in enumerate(rects):
                    self.assertTrue(self.bar.rect().contains(one))
                    self.assertFalse(any(one.intersects(other) for other in rects[:i]))


class Prefs:
    def __init__(self, **data):
        self.data = data

    def put(self, **values):
        self.data.update(values)


class PanelCase(ChestCase):
    def setUp(self):
        super().setUp()
        from src.ui.texts import t
        self.t, self.at, self.prefs = t, None, Prefs()
        self.enterContext(patch.object(self.ui.ChestPanel, "_prefs", lambda _panel: self.prefs))
        self.panel = self.open()

    def open(self):
        from PySide6.QtWidgets import QWidget
        panel = self.ui.ChestPanel(self.layer, lambda: self.at)
        host = QWidget()
        panel.setParent(host)
        host.resize(330, 620)
        panel.setGeometry(host.rect())
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        host.show()
        self.app.processEvents()
        panel.host = host
        return panel

    def left(self, group):
        return int(self.panel.kinds[group].text().rsplit(" ", 1)[1])

    def head(self):
        return int(self.panel.head.text().split("还有 ")[1].split(" ")[0])

    def tick(self, row, on=True):
        from PySide6.QtCore import Qt
        self.panel.list.item(row).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)


class PanelTests(PanelCase):
    def test_counts_follow_what_is_ticked(self):
        panel = self.panel
        self.assertEqual("新芽山谷还有 187 处没开", panel.head.text())
        self.assertEqual([58, 6, 8, 13, 43, 28, 31], [self.left(group) for group in world_chests.GROUPS])
        group = panel.rows[0].group
        before = self.left(group)
        self.tick(0)
        self.assertEqual((186, before - 1), (self.head(), self.left(group)))
        self.assertEqual({panel.rows[0].id}, set(world_chests.opened()))
        area = panel.areas.itemData(1)
        panel.areas.setCurrentIndex(1)
        panel.areas.activated.emit(1)
        self.assertIn(area, panel.head.text())
        self.assertLess(self.head(), 186)
        self.assertEqual({area}, {place.area for place in panel.rows})
        self.canvas.region = "xll"
        panel.refresh()
        self.assertEqual("夏露露村还有 9 处没开", panel.head.text())
        self.assertFalse(panel.kinds["lock"].isVisible(), "这张图没有的那种不摆")
        self.assertFalse(panel.areas.isVisible())
        self.layer.mark(world_chests.places("xll"), True)
        self.assertEqual("夏露露村的都开过了", panel.head.text())

    def test_nearest_first_and_still_until_asked(self):
        """人走动、打勾，别的行一行不挪：挪了，正要点的那行就跑了。点刷新才重排。"""
        far = lambda place: (place.point.x - self.at[1]) ** 2 + (place.point.y - self.at[2]) ** 2
        self.at = "xysg", 3000., 5000.
        self.panel.again.clicked.emit()
        rows = self.panel.rows
        self.assertEqual(sorted(rows, key=far), list(rows))
        self.assertRegex(self.panel.list.item(0).text(), r"· 约 [\d.]+ (米|公里)\n")
        self.at = "xysg", 5000., 3000.
        self.tick(0)
        self.assertEqual(rows, self.panel.rows)
        self.assertEqual(len(rows), self.panel.list.count())
        self.assertIn("186", self.panel.all.text())
        self.panel.again.clicked.emit()
        self.assertNotIn(rows[0], self.panel.rows)
        self.assertEqual(sorted(self.panel.rows, key=far), list(self.panel.rows))

    def test_no_position_no_metres(self):
        for self.at in (None, ("fls", 4000., 4000.)):
            self.panel.refresh()
            self.assertFalse([i for i in range(self.panel.list.count()) if "约" in self.panel.list.item(i).text()])
            self.assertEqual(self.t("chest.nowhere"), self.panel.order.text())
            areas = [place.area for place in self.panel.rows]
            self.assertEqual(len(set(areas)), 1 + sum(a != b for a, b in zip(areas, areas[1:])), "同一带的挨着")

    def test_mark_all_asks_and_can_be_undone(self):
        yes, no = self.ui.QMessageBox.StandardButton.Yes, self.ui.QMessageBox.StandardButton.No
        early = next(place for place in world_chests.places("xysg") if place.group == "lock")
        other = self.first("walk")
        self.layer.mark([early, other], True)
        for group in world_chests.GROUPS[1:]:
            self.panel.kinds[group].clicked.emit()
        self.panel.kinds["lock"].clicked.emit()                       # 只看走过去就能开的、开锁的
        self.layer.choose(only=False)
        self.panel.refresh()
        self.assertEqual(64, len(self.panel.rows))
        self.assertEqual("这 62 处都开过了", self.panel.all.text())
        for answer, count in ((no, 2), (yes, 64)):
            with patch.object(self.ui.QMessageBox, "question", return_value=answer) as asked:
                self.panel.all.clicked.emit()
            self.assertIn("62", asked.call_args.args[2])
            self.assertEqual(count, len(world_chests.opened()))
        self.assertEqual(({"walk", "lock"}, False), ({world_chests._shipped()[0][id].group for id in world_chests.opened()}, self.panel.all.isVisible()))
        self.assertEqual("记下了，62 处", self.panel.said.text())
        self.panel.back.clicked.emit()
        self.assertEqual({early.id, other.id}, set(world_chests.opened()), "以前标的不动")
        self.assertFalse(self.panel.back.isVisible())

    def test_mark_all_never_reaches_another_account(self):
        """正问着的时候换了游戏号：问的是上一个号的清单，答了「是」也不标到新号的账上。"""
        self.book.turn("aaaa")
        self.panel.refresh()

        def changed(*_):
            self.book.turn("bbbb")
            return self.ui.QMessageBox.StandardButton.Yes
        with patch.object(self.ui.QMessageBox, "question", side_effect=changed):
            self.panel.all.clicked.emit()
        self.assertEqual({}, world_chests.opened())
        self.assertEqual((187, 187), (self.head(), self.panel.list.count()))
        self.assertEqual((self.t("chest.unsaved"), True), (self.panel.said.text(), self.panel.said.isVisible()), "点了「是」却什么都没变，要说一声")

    def test_ticking_does_not_move_the_map(self):
        """真的鼠标点在勾上：只打勾，不当成点了这一行。点在字上才跳过去。"""
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

        def click(at):
            for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
                self.app.sendEvent(rows.viewport(), QMouseEvent(kind, QPointF(at), QPointF(rows.viewport().mapToGlobal(at)), Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))
        jumped, rows = [], self.panel.list
        self.panel.picked.connect(jumped.append)
        option = QStyleOptionViewItem()
        rows.itemDelegate().initStyleOption(option, rows.indexFromItem(rows.item(0)))
        option.rect = rows.visualItemRect(rows.item(0))
        option.widget = rows
        box = rows.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, rows)
        click(box.center())
        self.assertEqual({self.panel.rows[0].id}, set(world_chests.opened()))
        self.assertEqual([], jumped)
        self.app.processEvents()
        click(QPoint(option.rect.right() - 20, option.rect.center().y()))
        self.assertEqual(self.panel.rows[0], jumped[0])
        self.assertEqual(1, len(world_chests.opened()))

    def test_not_saved_puts_the_tick_back(self):
        from PySide6.QtCore import Qt
        with patch.object(world_chests, "mark", side_effect=OSError("满了")), self.assertLogs(self.ui.logger, "WARNING"):
            self.tick(0)
        self.assertEqual(Qt.CheckState.Unchecked, self.panel.list.item(0).checkState())
        self.assertEqual((self.t("chest.unsaved"), True), (self.panel.said.text(), self.panel.said.isVisible()))
        self.assertEqual(187, self.head())

    def test_the_boxes_to_tick_can_be_seen(self):
        """深色下框线和底色一样黑，就找不到在哪打勾。两种主题都看得见，勾上了也分得出。"""
        from ok.ui.qt.kit.theme import Theme, theme
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

        def light(colour):
            return sum(share * (one / 12.92 if one <= .03928 else ((one + .055) / 1.055) ** 2.4)
                       for share, one in zip((.2126, .7152, .0722), (colour.redF(), colour.greenF(), colour.blueF())))
        rows, before = self.panel.list, theme.mode
        theme.install(self.panel.host)
        self.addCleanup(theme.set_theme, before)
        for name in (Theme.DARK, Theme.LIGHT):
            theme.set_theme(name)
            self.panel.refresh()
            looks = []
            for ticked in (False, True):
                self.tick(0, ticked)
                self.app.processEvents()
                option = QStyleOptionViewItem()
                rows.itemDelegate().initStyleOption(option, rows.indexFromItem(rows.item(0)))
                option.rect, option.widget = rows.visualItemRect(rows.item(0)), rows
                box = rows.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, rows)
                image = rows.viewport().grab().toImage()
                edge, paper = QColor(image.pixel(box.left(), box.center().y())), QColor(image.pixel(box.left() - 2, box.center().y()))
                low, high = sorted((light(edge), light(paper)))
                self.assertGreaterEqual((high + .05) / (low + .05), 3, (name, ticked, edge.name(), paper.name()))
                looks.append(image.copy(box))
            self.assertNotEqual(*looks)
            self.tick(0, False)
        for key in ("chest.nearest", "chest.nowhere"):
            self.assertIn("方框打勾", self.t(key))

    def test_all_open_still_shows_them(self):
        """这一种都开过了，从「小工具」进来：开过的照样画、照样列，标错的才改得回来。他定的「只看没开过的」不跟着改。"""
        locks = [place for place in world_chests.places("xysg") if place.group == "lock"]
        self.layer.mark(locks, True)
        self.panel.show_only(("lock",))
        self.assertEqual((set(locks), set(locks)), (set(self.layer.shown()), set(self.panel.rows)))
        self.assertNotIn("chests", self.prefs.data)
        self.panel.kinds["walk"].clicked.emit()
        self.assertTrue(self.prefs.data["chests"]["only"], "他没动过这一样")
        self.panel.show_only(("walk",))
        self.assertTrue(self.layer.only)
        self.panel.only.setChecked(False)
        self.panel.only.clicked.emit()
        self.panel.show_only(("walk",))
        self.assertFalse(self.layer.only, "他自己关掉的")

    def test_choices_are_remembered(self):
        self.panel.kinds["fight"].clicked.emit()
        self.panel.only.setChecked(False)
        self.panel.only.clicked.emit()
        kept = self.prefs.data["chests"]
        self.assertEqual((["walk", "lock", "gate", "follow", "puzzle", "game"], False), (kept["groups"], kept["only"]))
        for saved, groups, only in ((kept, set(world_chests.GROUPS) - {"fight"}, False), ({"groups": []}, set(), True), ("坏了", set(world_chests.GROUPS), True),
                                    ({"groups": "walk", "only": 3}, set(world_chests.GROUPS), True), ({"groups": [3, ["x"], "以后的种类"]}, set(world_chests.GROUPS), True),
                                    ({"groups": ["walk", "以后的种类"], "only": True}, {"walk"}, True)):
            with self.subTest(saved):
                self.panel.host.close()
                self.prefs = Prefs(chests=saved)
                self.layer = self.canvas.chests = self.ui.ChestLayer(self.canvas, self.page)
                self.panel = self.open()
                self.assertEqual((groups, only, False), (set(self.layer.groups), self.layer.only, self.layer.on), "画不画在图上，重开回到关")
                self.assertEqual(only, self.panel.only.isChecked())
        self.prefs = None
        self.assertEqual({"groups": list(world_chests.GROUPS), "only": True}, self.panel.saved())

    def test_nothing_to_list_is_told(self):
        for group in world_chests.GROUPS:
            self.panel.kinds[group].clicked.emit()
        self.assertEqual((self.t("chest.none_picked"), True, False), (self.panel.none.text(), self.panel.none.isVisible(), self.panel.list.isVisible()))
        self.panel.kinds["lock"].clicked.emit()
        self.layer.mark([place for place in self.layer.here() if place.group == "lock"], True)
        self.panel.refresh()
        self.assertEqual("选的这几种，这里都开过了。", self.panel.none.text())
        self.layer.choose(groups=frozenset(world_chests.GROUPS))
        self.layer.mark(self.layer.here(), True)
        self.panel.refresh()
        self.assertEqual("这里的都开过了。", self.panel.none.text())
        self.canvas.region = "xll"                                    # 夏露露村没有要开锁的：不能说都开过了
        self.layer.choose(groups=frozenset(("lock",)))
        self.panel.refresh()
        self.assertEqual("这里没有选的这几种。", self.panel.none.text())
        self.canvas.region = None
        self.panel.refresh()
        self.assertEqual(self.t("chest.no_map"), self.panel.head.text())

    def test_daily_chests_are_not_mentioned_before_they_open(self):
        """开通了才提，点一下就带过去。旧界面左边没有那一页，也不提。"""
        from types import SimpleNamespace as NS
        from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget
        went = []
        self.panel.leave.connect(went.append)
        for ready, shell in ((False, None), (False, 1), (True, None), (True, 1)):
            with patch.object(self.ui.chest_book, "READY", ready), patch.object(self.ui, "main_window", return_value=NS(_kibo_shell=shell)):
                self.panel.refresh()
                seen = [widget for widget in self.panel.findChildren(QWidget) if widget.isVisible()]
                words = "".join([*(label.text() for label in seen if isinstance(label, (QLabel, QAbstractButton))), *(widget.toolTip() for widget in seen)])
                self.assertEqual(bool(ready and shell), "每天" in words)
        self.panel.daily.clicked.emit()
        self.assertEqual(["daily"], went)
        self.assertEqual("link", self.panel.daily.objectName(), "看得出点得了：蓝字，和「看在哪」一样")
        self.assertIn(self.ui.look.color("accent_text"), self.panel.styleSheet())

    def test_another_account_is_listed_afresh(self):
        self.book.turn("aaaa")
        self.layer.mark(world_chests.places("xysg"), True)
        self.panel.refresh()
        self.assertEqual(0, self.panel.list.count())
        self.book.turn("bbbb")
        self.assertEqual((187, 187), (self.head(), self.panel.list.count()))
        self.assertFalse(self.panel.back.isVisible())

    def test_drawing_can_be_turned_off(self):
        self.layer.choose(on=True)
        self.panel.off.clicked.emit()
        self.assertFalse(self.layer.on)

    def test_back_to_where_he_came_from(self):
        """旧界面左边没有「小工具」，那个按钮就不摆。"""
        from types import SimpleNamespace as NS
        went = []
        self.panel.leave.connect(went.append)
        self.assertFalse(self.panel.home.isVisible())
        with patch.object(self.ui, "main_window", return_value=NS(_kibo_shell=1)):
            self.panel.refresh()
            self.assertTrue(self.panel.home.isVisible())
        self.panel.home.clicked.emit()
        self.assertEqual(["finder"], went)

    def test_nothing_is_cut_off(self):
        from PySide6.QtCore import QPoint, QRect
        self.at = "xysg", 3000., 5000.
        self.panel.refresh()
        self.layer.mark(world_chests.places("xysg")[:3], True)
        for high in (620, 420):
            self.panel.host.resize(312, high)
            self.panel.setGeometry(self.panel.host.rect())
            for _ in range(4):
                self.app.processEvents()
            self.assertLessEqual(self.panel.widget().width(), self.panel.viewport().width())
            self.assertGreaterEqual(self.panel.list.height(), 100)
            inner = self.panel.widget()
            for button in inner.findChildren(self.ui.Button):
                if button.isVisible():
                    self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                    self.assertTrue(inner.rect().contains(QRect(button.mapTo(inner, QPoint()), button.size())), button.text())


class PageTests(unittest.TestCase):
    """接在大地图页上。"""

    def setUp(self):
        world_chests._shipped()                                       # 那边把地区划分换成了假的，先照真的读好，别把假的记住
        from tests.test_map_tab_ui import SweptAndMarkTests
        self.page = SweptAndMarkTests("test_layer_is_on_by_default_and_the_switch_hides_it")
        self.addCleanup(self.page.doCleanups)
        self.page.setUp()
        self.tab, self.app, self.canvas = self.page.tab, self.page.app, self.page.tab.canvas
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(world_chests, "FILE", root / "world_chests.json"))
        from src.kibo import goto, susu
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: ""))
        self.canvas.data = susu.load()
        self.canvas.categories = {category.key: category for category in self.canvas.data.categories}

    def show_chests(self, region="xysg", groups=world_chests.GROUPS):
        """「小工具」里点了「在地图上看」。"""
        self.tab.open_chests(region, groups)
        self.app.processEvents()

    def ready(self):
        self.app.processEvents()
        return self.tab.chest_panel.isVisible(), self.tab.chests.on, self.canvas.isVisible()

    def test_one_press_shows_them(self):
        tab = self.tab
        self.assertFalse(tab.chests.on)
        for name, before in (("平常", lambda: None), ("关了右边再点", lambda: tab.layers_button.setChecked(False)), ("在看别的一页", lambda: tab._open_page(1)),
                             ("画线", lambda: tab.draw_route.setChecked(True)), ("画完不画了", lambda: tab.chests.choose(on=False))):
            with self.subTest(name):
                before()
                self.show_chests()
                self.assertEqual((True, True, True), self.ready())
                self.assertFalse(tab.draw_route.isChecked())
                self.assertEqual("宝箱", tab.panel_tabs.checkedButton().text())
                self.assertEqual(187, tab.chest_panel.list.count())
        with patch.object(self.canvas, "set_relief") as relief:
            tab.relief_button.setChecked(True)
            self.show_chests()
            relief.assert_called_with(False)
        with patch.object(tab, "finish_preview", wraps=tab.finish_preview) as end:
            self.show_chests()
            end.assert_called()
        tab.layers_button.setChecked(False)
        self.app.processEvents()
        self.assertTrue(tab.chests.on, "关掉右边，图上照样画着")
        self.canvas.grab()
        self.assertTrue(any(world_chests.of(point) for _at, _radius, point in self.canvas._hits))

    def test_only_what_was_asked_for_and_all_of_it_in_sight(self):
        """翻到那张图，只看那一种，一处不落都看得见。只换看的，不碰定位。"""
        self.tab.service.set_region.reset_mock()
        for region, group in (("fls", "lock"), ("xll", "walk"), ("xysg", "gate")):
            with self.subTest(region):
                self.tab.chests.choose(area="哪一带")
                self.show_chests(region, (group,))
                shown = self.tab.chests.shown()
                self.assertEqual({place for place in world_chests.places(region) if place.group == group}, set(shown))
                self.assertTrue(all(self.canvas.rect().contains(self.canvas._screen(place.point.x, place.point.y).toPoint()) for place in shown))
                self.assertEqual((region, len(shown)), (self.tab.region_box.currentData(), self.tab.chest_panel.list.count()))
        self.tab.service.set_region.assert_not_called()

    def test_the_page_is_there_only_while_drawing(self):
        """平时不露。画上了才有，不画了就收回去，右边也跟着收起来；正看着别的一页，右边不动。"""
        tab, shown = self.tab, lambda: not self.tab.panel_tabs.button(4).isHidden()
        tab._open_page(1)
        self.assertFalse(shown())
        self.show_chests()
        self.assertTrue(shown())
        tab.chest_panel.off.clicked.emit()
        self.assertEqual((False, False, False), (shown(), tab.chests.on, tab.layers_button.isChecked()))
        self.assertEqual(0, tab.panel_pages.currentIndex())
        self.show_chests()
        tab._open_page(1)
        tab.chests.choose(on=False)
        self.assertEqual((False, True, 1), (shown(), tab.layers_button.isChecked(), tab.panel_pages.currentIndex()))

    def test_a_narrow_window_shows_the_map(self):
        """窄窗口里右边那一页会盖住地图，进来先看图。地图上面那一条说还有几处，带他去看清单、关得掉。"""
        tab = self.tab
        for wide in (700, 640, 420):
            with self.subTest(wide):
                tab.resize(wide, 720)
                self.app.processEvents()
                for before in (lambda: tab.layers_button.setChecked(False), lambda: tab._open_page(1)):
                    before()
                    self.show_chests("xysg", ("lock",))
                    for _ in range(3):
                        self.app.processEvents()
                    self.assertEqual((False, True, True), self.ready())
                    shown = tab.chests.shown()
                    self.assertEqual(6, len(shown))
                    self.assertTrue(all(self.canvas.rect().contains(self.canvas._screen(place.point.x, place.point.y).toPoint()) for place in shown))
                bar = tab.chest_bar
                self.assertEqual((True, "新芽山谷：「开锁小游戏」还有 6 处没开"), (bar.isVisible(), bar.line.text()))
                for button in (bar.home, bar.rows, bar.off):
                    self.assertGreaterEqual(button.width(), button.sizeHint().width() if button.isVisible() else 0)
                self.assertEqual(0, tab.horizontalScrollBar().maximum())
                bar.rows.clicked.emit()
                self.assertEqual((True, True, False), self.ready())
                tab.layers_button.setChecked(False)
                self.assertTrue(bar.isVisible())
                bar.off.clicked.emit()
                self.assertFalse(tab.chests.on or bar.isVisible())
        tab.resize(984, 720)
        self.show_chests()
        self.assertEqual((True, False), (tab.chest_panel.isVisible(), tab.chest_bar.isVisible()), "宽的时候右边那一页上都有")

    def test_the_list_is_in_sight_in_a_low_window(self):
        """窗口又窄又矮，清单在种类按钮下面：点了「看清单」就要看得见清单。"""
        self.tab.resize(530, 440)
        self.app.processEvents()
        self.show_chests("xysg", ("lock",))
        self.tab.chest_bar.rows.clicked.emit()
        for _ in range(4):
            self.app.processEvents()
        self.assertGreaterEqual(self.tab.chest_panel.list.visibleRegion().boundingRect().height(), 90)

    def test_what_the_strip_says(self):
        tab, bar = self.tab, self.tab.chest_bar
        tab.resize(700, 720)
        self.app.processEvents()
        self.show_chests()
        self.assertEqual("新芽山谷：宝箱还有 187 处没开", bar.line.text())
        gates = [place for place in world_chests.places("xysg") if place.group == "gate"]
        self.show_chests("xysg", ("gate",))
        tab.chests.mark(gates, True)
        self.assertEqual("新芽山谷：「先点开机关」都开过了", bar.line.text())
        tab.region_box.setCurrentIndex(2)
        for _ in range(3):
            self.app.processEvents()
        self.assertEqual("弗利斯城邦没有「先点开机关」", bar.line.text())
        tab.chests.choose(groups=frozenset())
        self.assertIn("一种都没选", bar.line.text())
        tab.chests.choose(groups=frozenset(("walk", "lock")))
        self.assertEqual("弗利斯城邦：选着的几种还有 15 处没开", bar.line.text())
        with patch.object(self.canvas, "set_relief"):
            tab.relief_button.setChecked(True)
            self.assertFalse(bar.isVisible())

    def test_all_open_is_still_on_the_map(self):
        locks = {place for place in world_chests.places("xysg") if place.group == "lock"}
        world_chests.mark([place.id for place in locks], True)
        self.show_chests("xysg", ("lock",))
        self.canvas.grab()
        self.assertEqual({place.point.sid for place in locks}, {point.sid for _at, _radius, point in self.canvas._hits if world_chests.of(point)})
        self.assertEqual(6, self.tab.chest_panel.list.count())

    def test_the_daily_ones_step_aside(self):
        from src.kibo import chest_book
        with patch.object(chest_book, "READY", True), patch.object(chest_book, "FILE", self.page.folder / "chests.json"):
            self.tab.show_day_chests("xysg")
            self.assertTrue(self.tab.day_chests.on)
            self.show_chests("xysg", ("lock",))
            self.assertEqual((False, False, True), (self.tab.day_chests.on, self.tab.day_bar.isVisible(), self.tab.chests.on))

    def test_a_row_takes_the_map_there(self):
        tab = self.tab
        self.show_chests()
        place = world_chests._shipped()[0]["100:1500128"]
        tab.chest_panel.picked.emit(place)
        self.app.processEvents()
        self.assertEqual((place, "锁芯校准"), (tab.chests.picked, tab.go_bar.name.text()))
        for x, y in ((place.point.x, place.point.y), *((stop.x, stop.y) for stop in place.stops)):
            at = self.canvas._screen(x, y).toPoint()
            self.assertTrue(self.canvas.rect().contains(at), "要先去的几处也框进来")
            self.assertFalse(tab.go_bar.geometry().contains(at), "也别被说怎么开的那一条压住")
        self.assertFalse(self.canvas.follow)
        center = self.canvas.center
        tab._see_chest(world_chests.places("fls")[0])
        self.assertEqual(center, self.canvas.center, "图已经换了，旧清单上的不算")

    def test_a_row_is_never_under_the_words(self):
        """窗口小、地图矮：点一行跳过去，那一处也不能被说怎么开的那一条压住，整个图标都要露出来。"""
        from PySide6.QtCore import QRectF
        tab = self.tab
        for wide, high in ((420, 560), (760, 600), (984, 560), (984, 720)):
            tab.resize(wide, high)
            self.show_chests()
            for _ in range(4):
                self.app.processEvents()
            hidden = []
            for i, place in enumerate(world_chests.places("xysg")):
                if i < 5:                                            # 窄窗口里清单盖着地图，点了才露出来：头几处照真的走
                    tab._open_chest_list()
                    self.app.processEvents()
                tab.chest_panel.picked.emit(place)
                self.app.processEvents()
                at = self.canvas._screen(place.point.x, place.point.y)
                icon = QRectF(at.x() - 14, at.y() - 14, 28, 28)
                if not QRectF(self.canvas.rect()).contains(icon) or QRectF(tab.go_bar.geometry()).intersects(icon):
                    hidden.append((place.id, at.y(), tab.go_bar.y(), self.canvas.height()))
            self.assertEqual([], hidden, f"{wide}×{high} 有 {len(hidden)} 处看不见")

    def test_changing_the_map_changes_the_list(self):
        self.show_chests()
        self.tab.region_box.setCurrentIndex(2)
        self.app.processEvents()
        self.assertEqual(166, self.tab.chest_panel.list.count())

    def test_finding_a_chest_does_not_light_the_whole_class(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        tab = self.tab
        whole = QListWidgetItem("探索挑战", tab.filters)
        whole.setData(Qt.ItemDataRole.UserRole, "exploreChallenge")
        whole.setCheckState(Qt.CheckState.Unchecked)
        tab._open_search()
        before = set(self.canvas.enabled)
        for words, count in (("锁芯", 6), ("小游戏", 37), ("开锁", 6), ("解谜", None), ("宝箱", None)):
            tab.search.setText(words)
            sids = {point.sid for point in tab._matching}
            self.assertEqual(len(sids), len(tab._matching))
            if count:
                self.assertEqual(count, len(sids))
        self.assertLessEqual(world_chests.sids("xysg"), sids, "搜「宝箱」，这张图的一处不少")
        tab.chests.choose(groups=frozenset())
        tab.search.setText("锁芯")
        tab._jump(tab.results.item(0))
        point = tab.results.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual((before, True, {"lock"}), (self.canvas.enabled, tab.chests.on, set(tab.chests.groups)))
        self.canvas.grab()
        self.assertEqual(1, [one.sid for _at, _radius, one in self.canvas._hits].count(point.sid))
        self.assertTrue(tab.go_bar.did.isVisible())
        self.assertFalse(tab.panel_tabs.button(4).isHidden(), "搜出来的也画上了，得有地方关")

    def test_the_page_never_grows_past_the_window(self):
        for wide, high in ((984, 720), (984, 560), (500, 720)):
            self.tab.resize(wide, high)
            self.show_chests()
            for _ in range(4):
                self.app.processEvents()
            self.assertEqual(0, self.tab.horizontalScrollBar().maximum())
            self.assertEqual(0, self.tab.verticalScrollBar().maximum(), "清单在自己里面滚，不把整页撑出滚动条")
            self.assertLessEqual(self.tab.chest_panel.widget().width(), self.tab.chest_panel.viewport().width())


if __name__ == "__main__":
    unittest.main()
