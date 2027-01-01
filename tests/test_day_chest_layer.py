"""大地图上「每日宝箱在哪」（src/ui/day_chest_layer.py）：每种情况画成什么、点到哪处说什么、什么时候重新读。
画布、随包位置是真的，底图是一块黑的，今天的账在临时文件夹，离屏窗口，不连游戏。"""
from datetime import datetime, timedelta
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.kibo import chest_book, side_way
from src.kibo.chest_book import FAILED, MAYBE, MIMIC, MIMIC_ONLY, NONE, OPENED, SEEN, UNSURE
from src.kibo.records import BEIJING
from src.ui.texts import t
from tests.test_chest_layer import BarCase

NOW = datetime(2026, 12, 24, 9, 30, tzinfo=BEIJING)
STATES = SEEN, OPENED, NONE, MIMIC, UNSURE, FAILED


class DayCase(BarCase):
    def setUp(self):
        from src.ui import MapTab, day_chest_layer
        self.day, self.now, self.mimic = day_chest_layer, NOW, "leave"
        self.enterContext(patch.object(MapTab.MapCanvas, "day_chests", None, create=True))
        super().setUp()
        self.enterContext(patch.object(chest_book, "READY", True))
        self.enterContext(patch.object(chest_book, "now", lambda: self.now))
        self.enterContext(patch.object(day_chest_layer.actions, "mimic", lambda: self.mimic))
        self.file = self.home() / "chests.json"
        self.enterContext(patch.object(chest_book, "FILE", self.file))
        self.enterContext(patch.object(self.canvas, "map_data", return_value=1))
        self.days = self.canvas.day_chests = day_chest_layer.DayChestLayer(self.canvas, self.page)
        self.addCleanup(self.days.timer.stop)
        self.bar = self.canvas.go = self.go.GoBar(self.canvas)
        self.days.draw(True)

    def home(self) -> Path:
        from src.kibo import world_chests
        return world_chests.FILE.parent

    def spots(self, region="xysg", **like):
        """随包的里头符合的几处。没写 closed 的就是去得了的。"""
        like = {"closed": "", "flee": True} | like
        return [spot for spot in chest_book.spots(region) if all(getattr(spot, key) == value for key, value in like.items())]

    def note(self, spot, state, minutes=5, why=""):
        chest_book.note(spot.region, spot.id, state, self.now - timedelta(minutes=minutes), why)

    def sign(self, spot):
        return self.days.rows[spot.id][1]

    def tap(self, spot):
        """在图上点这一处，真的鼠标一按一松。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        self.canvas.center, self.canvas.zoom = (spot.x, spot.y), 1.
        self.canvas.grab()
        at = QPointF(self.canvas._screen(spot.x, spot.y))
        with patch("src.ui.MapTab.QToolTip") as tip:
            for kind, held in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
                self.app.sendEvent(self.canvas, QMouseEvent(kind, at, at, Qt.MouseButton.LeftButton, held, Qt.KeyboardModifier.NoModifier))
        tip.showText.assert_not_called()
        self.app.processEvents()


class SignTests(DayCase):
    def test_each_case_has_its_own_sign(self):
        """六种记下来的、没看过的、去不了的、这一片够数的：各画各的。每一种的字都不一样，不光靠颜色分。"""
        rows = self.spots(kind=MAYBE)
        for spot, state in zip(rows, STATES):
            self.note(spot, state)
        self.assertEqual(["there", "opened", "none", "mimic", "unclear", "unclear"], [self.sign(spot) for spot in rows[:6]])
        self.assertEqual("left", self.sign(rows[-1]))
        self.assertEqual("shut", self.sign(next(spot for spot in chest_book.spots("xysg") if spot.closed)))
        words = [mark[0] for mark in self.day.MARKS.values()]
        self.assertEqual(len(words), len(set(words)))
        self.assertLessEqual({sign for _spot, sign, _why in self.days.rows.values()}, set(self.day.MARKS))
        strong = lambda sign: self.day.MARKS[sign][3:]
        self.assertGreater(strong("there"), strong("left"), "真看见了的最醒目")
        self.assertTrue(all(strong("shut") < strong(sign) for sign in self.day.MARKS if sign != "shut"), "去不了的最淡")

    def test_the_bright_ones_are_exactly_what_is_left(self):
        """图上醒目的几处，就是「每天刷新」那一页数的还没看的几处；去得了的也数得一样。"""
        for region in ("xysg", "fls"):
            self.canvas.region = region
            for spot in self.spots(region)[:9]:
                self.note(spot, OPENED)
            for self.mimic in ("leave", "hit"):
                rows, count = self.days.rows.values(), chest_book.tally(region, leave=self.mimic == "leave")
                self.assertEqual(count.left, sum(sign in ("left", "there") for _spot, sign, _why in rows))
                self.assertEqual(count.reach, sum(not why for _spot, _sign, why in rows))
                self.assertEqual(len(chest_book.spots(region)), len(rows))

    def test_a_full_group_is_not_worth_going(self):
        """这一组今天该出的都找到了：剩下的不再画成还没看。"""
        group = [spot for spot in self.spots() if spot.group == self.spots()[0].group]
        quota = chest_book._shipped("xysg")[0][group[0].group]
        self.assertGreater(len(group), quota)
        for spot in group[:quota]:
            self.note(spot, OPENED)
        self.assertEqual("over", self.sign(group[quota]))
        self.assertEqual(t("daily.spot_over"), self.days.words(group[quota].id))

    def test_every_one_is_drawn_even_when_zoomed_out(self):
        self.canvas.center, self.canvas.zoom = (4096., 4096.), 1 / 16
        drawn = []
        with patch.object(self.days, "_stamp", side_effect=lambda *args, real=self.days._stamp: drawn.append(args[0]) or real(*args)):
            self.canvas.grab()
        self.assertEqual(len(chest_book.spots("xysg")), len(drawn))
        self.assertEqual(sorted(drawn, key=lambda sign: self.day.MARKS[sign][3]), drawn, "醒目的后画，不被淡的压住")

    def test_signs_look_different_on_the_map(self):
        """真画出来的图也各不相同：灰度下也分得开，看不清颜色的人一样能认。"""
        from PySide6.QtGui import QFontDatabase, QImage
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyhbd.ttc")          # 离屏平台没有字体，字全是方框
        seen = [self.days._stamp(sign, 2.).toImage().convertToFormat(QImage.Format.Format_Grayscale8) for sign in self.day.MARKS]
        self.assertEqual(len(seen), len({bytes(one.scaled(40, 40).constBits()) for one in seen}))


class SayTests(DayCase):
    def said(self, spot):
        self.tap(spot)
        self.assertTrue(self.bar.isVisible())
        return self.bar.how.text()

    def test_what_a_tap_says(self):
        """今天有没有、看过没有、几点看的。没看过的只说可能。"""
        rows = self.spots(kind=MAYBE)
        self.assertEqual("今天可能有宝箱，也可能没有。今天还没去看过。", self.said(rows[-1]))
        for spot, state in zip(rows, STATES):
            self.note(spot, state)
        for spot, words in zip(rows, ("今天 09:25 路过时看见这里有宝箱，还没去开。", "今天 09:25 开过了。", "今天 09:25 去看过，没有宝箱。", "今天 09:25 去看过，是宝箱怪，不是宝箱。",
                                      "今天 09:25 去看过，没看清有没有。", "今天 09:25 去过，这里有宝箱，没打开。")):
            self.assertEqual(words, self.said(spot))
            self.assertEqual(spot.id, self.days.picked)

    def test_a_mimic_nobody_could_look_at(self):
        """开出来的宝箱怪没看成是不是特殊的，写明为什么：想知道的人自己去看一眼。"""
        spot = self.spots(kind=MAYBE)[0]
        self.note(spot, MIMIC, why="在里面，看不了是不是特殊的")
        self.assertEqual("今天 09:25 去看过，是宝箱怪，不是宝箱。在里面，看不了是不是特殊的。", self.said(spot))
        marks = self.service.kibo_marks.marks
        for number, words in ((spot.id + 1, "今天 09:25 去看过，是宝箱怪，不是宝箱。在里面，看不了是不是特殊的。"), (spot.id, "今天 09:25 去看过，是宝箱怪，不是宝箱。")):
            marks.return_value = [{"mimic": None}, {"mimic": number}]          # 他自己走过去才认准的：图上已经标着特殊的，这里不能还说看不了
            self.assertEqual(words, self.days.words(spot.id))
        marks.assert_called_with(spot.region)

    def test_one_with_a_special_kibo_beside_it(self):
        """旁边有特殊奇波没去开的：画的、说的都和没看清分开，要拿的人自己去得了。"""
        spot = self.spots(kind=MAYBE)[0]
        self.note(spot, UNSURE, why="旁边有特殊奇波")
        self.assertEqual("special", self.sign(spot))
        self.assertEqual("今天 09:25 去过，旁边有特殊奇波，没去开。", self.said(spot))

    def test_why_it_will_not_go(self):
        """随包文件里写的每一种缘故都换成了人看得懂的话。选「不管它」时，每天固定是宝箱怪的也说；没路跑的照去。
        从旁边进得去的那些，没有那张表（删了、换了一版地形）就又都去不了，一样要说得出。"""
        self.enterContext(patch.object(side_way, "sides", return_value={}))
        self.enterContext(patch("src.kibo.no_go.enters", return_value=False))             # 进不去城的（外服、没有地形），城里那几处写着禁飞区
        chest_book._shipped.cache_clear()
        self.days._key = None
        self.addCleanup(chest_book._shipped.cache_clear)
        spots = [spot for region in ("xysg", "fls") for spot in chest_book.spots(region)]
        self.assertEqual({spot.closed for spot in spots} - {""}, set(self.day.WHYS))
        for reason, key in self.day.WHYS.items():
            spot = next(spot for spot in spots if spot.closed == reason and spot.kind != MIMIC_ONLY)
            self.canvas.region = spot.region
            self.assertEqual(f"今天可能有宝箱，也可能没有。软件捡宝箱时不去这里：{t(key)}", self.said(spot))
        always = next(spot for spot in spots if spot.kind == MIMIC_ONLY and not spot.closed)
        narrow = next(spot for spot in spots if spot.kind == MAYBE and not spot.flee and not spot.closed)
        for spot, words in ((always, "这里每天都是一只宝箱怪。软件捡宝箱时不去这里：这里是宝箱怪，软件不去惹它。"),
                            (narrow, "今天可能有宝箱，也可能没有。今天还没去看过。")):
            self.canvas.region = spot.region
            self.assertEqual(words, self.said(spot))
        self.mimic = "hit"
        self.assertEqual("今天可能有宝箱，也可能没有。今天还没去看过。", self.said(narrow))
        self.canvas.region = always.region
        self.assertEqual("这里每天都是一只宝箱怪。今天还没去看过。", self.said(always))

    def test_seen_where_it_cannot_go(self):
        """路过看见了、软件又去不了的：两样都说，他自己能去。"""
        spot = next(spot for spot in chest_book.spots("xysg") if spot.closed == "在首领的领地里")
        self.note(spot, SEEN)
        self.assertEqual("there", self.sign(spot))
        self.assertEqual("今天 09:25 路过时看见这里有宝箱，还没去开。软件捡宝箱时不去这里：在首领的领地里。", self.said(spot))

    def test_goes_with_the_button_already_there(self):
        """「去这里」还是原来那一条，去的就是这一处；它停在上空，不替他开。"""
        spot = self.spots()[0]
        self.tap(spot)
        self.assertEqual((self.go.STAY, False), (self.bar.note.text(), self.bar.did.isVisible()))
        self.bar.go.clicked.emit()
        goal = self.sent.call_args.args[0]
        self.assertEqual((spot.region, spot.x, spot.y), (goal.region, goal.x, goal.y))

    def test_says_it_offline_too(self):
        self.canvas.public = True
        self.assertIn("可能", self.said(self.spots()[0]))
        self.assertEqual((t("chest.no_offline"), False), (self.bar.note.text(), self.bar.go.isVisible()))
        self.canvas.public = False
        self.bar.keep()
        self.assertTrue(self.bar.go.isVisible() and self.bar.how.isVisible())

    def test_follows_what_just_happened(self):
        """点着的时候软件正好去开了，这一条跟着变；不画了、换了图就收掉。"""
        spot = self.spots()[0]
        self.tap(spot)
        self.note(spot, OPENED)
        self.days.look()
        self.assertEqual("今天 09:25 开过了。", self.bar.how.text())
        self.days.draw(True)
        self.assertEqual((spot.id, True), (self.days.picked, self.bar.isVisible()), "又点了一次「看在哪」，点着的那一处还圈着")
        self.days.draw(False)
        self.assertFalse(self.bar.isVisible())
        self.days.draw(True)
        self.tap(spot)
        self.canvas.region = "fls"
        self.days.look()
        self.assertFalse(self.bar.isVisible())
        self.assertIsNone(self.days.picked)

    def test_an_empty_place_is_still_an_empty_place(self):
        """没点中的，照旧。再点别处，上一处的话不留着。"""
        from PySide6.QtCore import QPointF
        self.tap(self.spots()[0])
        self.assertFalse(self.days.tap(QPointF(-500, -500)))
        self.bar.pick("xysg", 4096., 4096.)
        self.assertFalse(self.bar.how.isVisible())
        self.assertIsNone(self.days.picked)
        self.days.draw(False)
        self.assertIsNone(self.days.at(QPointF(self.canvas._screen(self.spots()[0].x, self.spots()[0].y))))

    def test_the_words_fit(self):
        for spot in chest_book.spots("xysg"):
            for wide in (760, 340):
                self.page.resize(wide, 560)
                self.app.processEvents()
                self.tap(spot)
                for _ in range(3):
                    self.app.processEvents()
                self.assertTrue(self.canvas.rect().contains(self.bar.geometry()))
                for label in (self.bar.name, self.bar.how, self.bar.note):
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))


class FreshTests(DayCase):
    def test_reads_only_when_something_changed(self):
        """画多少遍都不读盘。文件变了、换图、改了「碰到宝箱怪」，才读一回。"""
        reads = []
        with patch.object(chest_book, "_read", side_effect=lambda real=chest_book._read: reads.append(1) or real()):
            for _ in range(20):
                self.canvas.grab()
                self.days.look()
            self.assertEqual([], reads)
            for change in (lambda: self.note(self.spots()[0], OPENED), lambda: setattr(self.canvas, "region", "fls"), lambda: setattr(self, "mimic", "hit")):
                change()
                reads.clear()
                for _ in range(20):
                    self.canvas.grab()
                    self.days.look()
                self.assertLessEqual(1, len(reads))
                self.assertLessEqual(len(reads), 4)

    def test_could_not_read_for_a_moment(self):
        """账正被别的程序占着：先照旧画，过一会儿自己再读，不能变成今天都没看过。占着的时候也不一直读。"""
        rows, clock = self.spots(), [100.]
        self.enterContext(patch.object(self.day, "monotonic", lambda: clock[0]))
        self.note(rows[0], OPENED)
        self.days.look()
        left, real = self.days.tally.left, chest_book._read
        self.note(rows[1], NONE)
        with patch.object(chest_book, "_read", side_effect=PermissionError("占着")) as read, self.assertLogs(self.day.logger, "WARNING"):
            for _ in range(20):
                self.canvas.grab()
                self.days.look()
            self.assertEqual(1, read.call_count)
        self.assertEqual(("opened", "left", left), (self.sign(rows[0]), self.sign(rows[1]), self.days.tally.left))
        clock[0] += 1
        self.days.look()
        self.assertEqual(("opened", "none"), (self.sign(rows[0]), self.sign(rows[1])))

    def test_could_not_read_and_the_old_ones_are_no_use(self):
        """头一回就读不出来、换了图、过了凌晨 4 点：旧的不能用，先当都没看过，读得出来了再换上。"""
        here, there, clock = self.spots()[0], self.spots("fls")[0], [100.]
        self.enterContext(patch.object(self.day, "monotonic", lambda: clock[0]))
        self.note(here, OPENED)
        self.note(there, OPENED)
        self.days.look()
        fresh = self.day.DayChestLayer(self.canvas, self.page)
        for name, layer, change, spot, after in (("头一回", fresh, lambda: None, here, "opened"), ("换了图", self.days, lambda: setattr(self.canvas, "region", "fls"), there, "opened"),
                                                 ("过了 4 点", self.days, lambda: setattr(self, "now", NOW + timedelta(days=1)), there, "left")):
            with self.subTest(name):
                told = Mock()
                layer.changed.connect(told)
                change()
                with patch.object(chest_book, "_read", side_effect=PermissionError("占着")), self.assertLogs(self.day.logger, "WARNING"):
                    self.assertEqual("left", layer.rows[spot.id][1])
                    self.assertEqual({one.id for one in chest_book.spots(self.canvas.region)}, set(layer.rows))
                clock[0] += 1
                self.assertEqual(after, layer.rows[spot.id][1])
        self.days.look()
        told.assert_called()

    def test_past_four_it_is_a_blank_sheet(self):
        spot, told = self.spots()[0], Mock()
        self.note(spot, OPENED)
        self.days.look()
        self.days.changed.connect(told)
        self.now = datetime(2026, 12, 25, 3, 59, tzinfo=BEIJING)
        self.days.look()
        self.assertEqual(("opened", 0), (self.sign(spot), told.call_count))
        self.now += timedelta(minutes=2)
        self.days.look()
        self.assertEqual(("left", 1), (self.sign(spot), told.call_count), "没人动地图，自己也要变")

    def test_another_account_has_its_own_day(self):
        spot = self.spots()[0]
        self.note(spot, OPENED)
        self.assertEqual("opened", self.sign(spot))
        self.file.rename(self.file.with_name("旧号.json"))
        self.assertEqual("left", self.sign(spot))
        self.file.with_name("旧号.json").rename(self.file)
        self.assertEqual("opened", self.sign(spot))

    def test_not_a_trace_before_it_opens(self):
        with patch.object(chest_book, "READY", False):
            self.days.draw(True)
            self.assertFalse(self.days.on or self.days.timer.isActive())
            with patch.object(self.days, "_stamp") as stamp:
                self.canvas.grab()
            stamp.assert_not_called()


class StripTests(DayCase):
    def setUp(self):
        super().setUp()
        self.strip = self.day.DayChestBar(self.days)
        self.strip.setParent(self.page)
        self.strip.resize(700, 60)

    def test_what_the_strip_says(self):
        self.days.draw(True)
        self.assertTrue(self.strip.isVisible())
        count = chest_book.tally("xysg")
        there = chest_book.tally("fls").left
        self.assertEqual(f"新芽山谷的每日宝箱：软件飞得到的，今天大约出 {round(count.daily)} 个，还有 {count.left} 处没看。每天凌晨 4 点换地方。弗利斯城邦还有 {there} 处没看，在左上角换图。",
                         self.strip.line.text())
        self.note(self.spots()[0], NONE)
        self.days.look()
        self.assertIn(f"还有 {count.left - 1} 处没看", self.strip.line.text())
        for region in ("xysg", "fls"):
            for spot in chest_book.todo(region):
                self.note(spot, NONE)
        self.days.look()
        self.assertEqual("新芽山谷的每日宝箱：软件飞得到的，今天没有要再去的了。每天凌晨 4 点换地方。", self.strip.line.text(), "另一张图也看完了的不提")
        self.canvas.region = "xll"
        self.days.look()
        self.assertEqual("夏露露村没有每天换地方的宝箱。", self.strip.line.text())
        self.assertFalse(self.strip.key.isVisible())

    def test_it_never_says_seen_when_some_were_not(self):
        """一组够数了，剩下的画成「齐」，点开写着「今天没去看过」：上面不能说都看过了。没看清的还能再去，也不能说没有了。"""
        self.days.draw(True)
        while left := chest_book.todo("xysg"):
            self.note(left[0], OPENED)
        self.days.look()
        self.assertEqual(0, self.days.tally.left)
        over = [id for id, (_spot, sign, _why) in self.days.rows.items() if sign == "over"]
        self.assertTrue(over)
        self.assertIn("没去看过", self.days.words(over[0]))
        self.assertNotIn("看过", self.strip.line.text())
        self.note(next(spot for spot, sign, _why in self.days.rows.values() if sign == "opened"), FAILED, 1)
        self.days.look()
        self.assertEqual((0, 1), (self.days.tally.left, self.days.tally.odd))
        self.assertIn("有 1 处没看清或者没打开。能在", self.strip.line.text())
        self.assertNotIn("没有要再去的", self.strip.line.text())
        beside = [spot for spot, sign, _why in self.days.rows.values() if sign == "opened"]
        self.note(beside[0], FAILED, 1, "旁边有特殊奇波")
        self.days.look()
        self.assertIn("有 1 处没看清或者没打开。有 1 处旁边有特殊奇波，没去开。能在", self.strip.line.text())
        self.note(next(spot for spot, sign, _why in self.days.rows.values() if sign == "unclear"), OPENED, 0)
        self.days.look()
        self.assertIn("没有新的地方要去了。有 1 处旁边有特殊奇波，没去开。能在", self.strip.line.text())

    def test_two_buttons(self):
        back = Mock()
        self.days.draw(True)
        self.strip.back.connect(back)
        self.strip.home.clicked.emit()
        back.assert_called_once()
        self.assertTrue(self.days.on, "回去看一眼，图上照样画着")
        self.strip.off.clicked.emit()
        self.assertFalse(self.days.on or self.strip.isVisible() or self.days.timer.isActive())


class PageTests(unittest.TestCase):
    """接在大地图页上。"""

    def setUp(self):
        from tempfile import TemporaryDirectory
        from tests.test_map_tab_ui import SweptAndMarkTests
        self.page = SweptAndMarkTests("test_layer_is_on_by_default_and_the_switch_hides_it")
        self.addCleanup(self.page.doCleanups)
        self.page.setUp()
        self.tab, self.app, self.canvas = self.page.tab, self.page.app, self.page.tab.canvas
        root = Path(self.enterContext(TemporaryDirectory()))
        for name, value in (("FILE", root / "chests.json"), ("READY", True)):
            self.enterContext(patch.object(chest_book, name, value))
        from src.kibo import goto
        self.enterContext(patch.object(goto, "shut", lambda region, allowed=None: lambda x, y: ""))

    def seen(self):
        for _ in range(4):
            self.app.processEvents()
        return all(self.canvas.rect().contains(self.canvas._screen(spot.x, spot.y).toPoint()) for spot in chest_book.spots(self.canvas.region))

    def test_goes_to_that_map_and_shows_all_of_them(self):
        tab = self.tab
        for name, before in (("平常", lambda: None), ("在画线", lambda: tab.draw_route.setChecked(True)), ("看着别处", lambda: setattr(self.canvas, "center", (100., 100.)))):
            for region in ("fls", "xysg"):
                with self.subTest(name, region=region):
                    before()
                    tab.show_day_chests(region)
                    self.assertTrue(self.seen())
                    self.assertEqual((region, region, True, True), (self.canvas.region, tab.region_box.currentData(), tab.day_chests.on, tab.day_bar.isVisible()))
                    self.assertFalse(tab.draw_route.isChecked() or self.canvas.follow)

    def test_looking_never_tells_the_locator_another_map(self):
        """正在跑新芽，去看弗利斯的：定位还认新芽，不然这一趟就认不出自己在哪了。"""
        self.page.tab.service.set_region.reset_mock()
        self.tab.show_day_chests("fls")
        self.seen()
        self.tab.service.set_region.assert_not_called()

    def stand(self, region="xysg"):
        """区域框是「自动」，人在这张图。"""
        from types import SimpleNamespace as NS
        self.tab.region_box.setCurrentIndex(0)
        self.tab.service.state.return_value = NS(fix=True, region=region, x=4000., y=4100.)
        self.enterContext(patch.object(self.tab, "_preview_location"))
        self.enterContext(patch.object(self.canvas, "paintEvent", lambda _event: None))
        self.tab._on_event("frame", None)
        self.assertEqual((region, None), (self.canvas.region, self.tab.region_box.currentData()))

    def test_back_to_himself_after_looking_elsewhere(self):
        """他选的是「自动」，看一眼另一张图，再要回到自己那里：图翻回来，以后照样跟着人换图。看几回都一样。"""
        self.stand()
        for name, home in (("回到我的位置", self.tab.follow_button.click), ("双击地图", lambda: self.canvas.mouseDoubleClickEvent(None))):
            for looks in (("fls",), ("fls", "xysg", "fls")):
                with self.subTest(name, looks=looks):
                    self.tab.service.set_region.reset_mock()
                    for region in looks:
                        self.tab.show_day_chests(region)
                    self.seen()
                    self.tab._on_event("frame", None)
                    self.assertEqual("fls", self.canvas.region, "没要回去就一直看着那一张")
                    home()
                    self.assertEqual(("xysg", None, (4000., 4100.), True), (self.canvas.region, self.tab.region_box.currentData(), self.canvas.center, self.canvas.follow))
                    self.tab.service.set_region.assert_not_called()

    def test_back_to_himself_after_a_special_one_elsewhere(self):
        """点「今日特殊奇波」跳到另一张图的也一样：看完要回到自己那里，图翻得回来。"""
        self.stand()
        self.tab._focus_mark({"id": "a", "region": "fls", "x": 3000., "y": 3000., "kind": "闪光", "status": "here", "first": 0})
        self.assertEqual("fls", self.canvas.region)
        self.tab.follow_button.clicked.emit()
        self.assertEqual(("xysg", None), (self.canvas.region, self.tab.region_box.currentData()))

    def test_back_to_the_map_he_had_picked(self):
        self.stand()
        self.tab.region_box.setCurrentIndex(1)
        self.tab.show_day_chests("fls")
        self.canvas.recenter()
        self.assertEqual(("xysg", "xysg"), (self.canvas.region, self.tab.region_box.currentData()))

    def test_what_he_picks_afterwards_counts(self):
        """看着弗利斯，自己又在框里选了一张：那就是他要的，不再替他翻回去。"""
        self.stand()
        self.tab.show_day_chests("fls")
        self.tab.region_box.setCurrentIndex(1)
        self.tab.region_box.setCurrentIndex(2)
        self.canvas.recenter()
        self.assertEqual(("fls", "fls"), (self.canvas.region, self.tab.region_box.currentData()))

    def test_put_away_on_the_relief_map(self):
        """立体地图上不画每日宝箱，说它们的那一条也不留着。换回平面再露出来。"""
        self.tab.show_day_chests("xysg")
        with patch.object(self.canvas, "set_relief"):
            for relief in (True, False):
                self.tab.relief_button.setChecked(relief)
                self.assertEqual(not relief, self.tab.day_bar.isVisible())
            self.tab.relief_button.setChecked(True)
            self.tab.day_chests.changed.emit()
            self.assertFalse(self.tab.day_bar.isVisible())

    def test_only_these_are_drawn(self):
        """先看着「找宝箱」的，再点「看在哪」：只剩每日的，点着的那一处也收掉。"""
        from src.kibo import world_chests
        self.tab.open_chests("xysg", ("walk",))
        self.seen()
        self.tab.go_bar.pick("xysg", 4096., 4096., world_chests.places("xysg")[0].point)
        self.assertIsNotNone(self.tab.go_bar.chest)
        self.tab.show_day_chests("xysg")
        self.assertEqual((True, False, None, None), (self.tab.day_chests.on, self.tab.chests.on, self.tab.go_bar.chest, self.tab.chests.picked))
        self.assertTrue(self.seen())

    def test_changing_the_map_by_hand(self):
        self.tab.show_day_chests("fls")
        self.tab.region_box.setCurrentIndex(1)
        self.seen()
        self.assertIn(f"还有 {chest_book.tally('xysg').left} 处没看", self.tab.day_bar.line.text())

    def test_nothing_is_cut_off(self):
        from PySide6.QtWidgets import QAbstractButton
        for wide, high in ((984, 720), (984, 560), (500, 720), (420, 720)):
            self.tab.resize(wide, high)
            self.tab.show_day_chests("xysg")
            self.assertTrue(self.seen(), (wide, high))
            bar = self.tab.day_bar
            for label in (bar.line, bar.key):
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), wide)
            for button in bar.findChildren(QAbstractButton):
                self.assertGreaterEqual(button.width(), button.sizeHint().width())
            self.assertEqual(0, self.tab.horizontalScrollBar().maximum(), wide)


if __name__ == "__main__":
    unittest.main()
