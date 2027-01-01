"""大地图上「扫过的地方」（src/ui/swept_layer.py）。假地形、假记录、临时目录、离屏窗口，不碰主人的记录，也不连游戏。"""
import json
import math
import os
import random
import threading
import time
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import scan_range, swept
from src.kibo.swept import MAYBE, MISSED, SURE, Cells, Rule, Spots, Tracker
from tests.test_swept import DAY, land, px

RUN = "20261222_103841"
SPOTS = [("a", 0, 0), ("b", 30, 0), ("c", -170, 170), ("d", -170, 150), ("e", 180, -180), ("f", 150, 150)]


def ticks(data, path, start=0., step=.5, agl=30., region="xysg"):
    """跑图记录里的几行：每 step 秒在 path 的下一处（世界米），离地 agl 米。"""
    out = []
    for i, (east, north) in enumerate(path):
        x, y = px(data, east, north)
        out.append({"t": round(start + i * step, 2), "type": "flight", "region": region, "located_fix": True, "x": x, "y": y,
                    "exact_z": 100. + agl, "exact_sigma": 1., "height_integral": 1., "space": False, "ctrl": False})
    return out


class LayerCase(unittest.TestCase):
    """一块 400 米见方的平地，新芽和弗利斯都用它；画布和页面是真的，底图是黑的。"""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QColor, QPixmap
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from src.ui import MapTab, swept_layer
        self.ui, self.app = swept_layer, QApplication.instance() or QApplication([])
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(chdir(self.folder))
        self.data = land()
        cells = Cells.build("xysg", self.data)
        spots = Spots.build(cells, [(sid, "某只", *px(self.data, e, n)) for sid, e, n in SPOTS])
        for name, value in (("cells_for", lambda region: cells), ("spots_for", lambda region: spots), ("_areas", lambda: {})):
            self.enterContext(patch.object(swept, name, value))
        self.enterContext(patch.object(swept.place_text, "near", lambda region, x, y: "唤雷遗迹传送点东边 120 米"))
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("没有")))
        self.day = DAY
        self.enterContext(patch.object(swept_layer, "today", lambda: self.day))
        self.addCleanup(swept.set_live, None)
        self.fix = NS(fix=False, region=None, x=None, y=None)
        service = NS(maps={"xysg": 1, "fls": 1}, loading="", status="", state=lambda: self.fix)
        self.page, self.canvas = QWidget(), MapTab.MapCanvas(service, lambda: False)
        back = QPixmap(2, 2)
        back.fill(QColor("black"))
        self.enterContext(patch.object(self.canvas, "_paint_map", lambda painter: None))
        QVBoxLayout(self.page).addWidget(self.canvas)
        self.canvas.region, self.canvas.zoom, self.canvas.follow = "xysg", .08, False
        self.canvas.setFixedSize(640, 400)
        self.layer = swept_layer.SweptLayer(self.canvas, self.page)
        self.told = []
        self.layer.changed.connect(lambda: self.told.append(1))
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.addCleanup(self.layer.timer.stop)
        self.page.show()
        self.app.processEvents()

    def until(self, ready, seconds=5.):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(ready())

    def write(self, name, rows):
        run = self.folder / "user_data" / "runs" / name
        run.mkdir(parents=True)
        (run / "log.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def show_map(self, region):
        """换到另一张图，等它读好。"""
        self.canvas.region = region
        self.layer.refresh()
        self.until(lambda: self.layer.book is not None and self.layer.book.region == region)

    def ready(self):
        """叫醒图层，等后台读完。之后一秒一次的定时器停掉，由测试自己叫 refresh。"""
        self.layer.wake()
        self.until(lambda: self.layer.book is not None)
        self.layer.timer.stop()
        self.told.clear()

    def fly(self, path=((0, 0),) * 5, start=0., region="xysg"):
        """登记一趟正在跑的，喂几拍。"""
        tracker = swept.live()
        if tracker is None:
            tracker = Tracker(RUN, root=self.folder / "live", resume=False)
            swept.set_live(tracker)
        for row in ticks(self.data, path, start, region=region):
            tracker.feed(row)
        return tracker

    def shot(self, layer=None):
        """图层画出来的样子（透明底）。"""
        from PySide6.QtGui import QImage, QPainter
        image = QImage(self.canvas.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        with QPainter(image) as painter:
            (layer or self.layer).paint(painter)
        return image

    def blank(self, image):
        return not np.frombuffer(image.constBits(), np.uint8).any()

    def anew(self):
        """不用旧图，从头画一张，拿来对照。"""
        other = self.ui.SweptLayer(self.canvas, self.page)
        self.addCleanup(other.timer.stop)
        for name in ("book", "points", "patches"):
            setattr(other, name, getattr(self.layer, name))
        return self.shot(other)


class DataTests(LayerCase):
    def test_the_day_is_read_in_the_background(self):
        """读存档、从记录补算要一两秒：界面线程一刻也不等，读好了自己画上。"""
        gate, threads = threading.Event(), []
        real = swept.open_day

        def slow(*args):
            threads.append(threading.current_thread())
            gate.wait(5)
            return real(*args)
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        with patch.object(swept, "open_day", slow):
            begin = time.monotonic()
            self.layer.wake()
            self.assertLess(time.monotonic() - begin, 1.)
            self.assertIsNone(self.layer.book)
            self.assertIn("正在算", self.layer.words())
            self.assertTrue(self.blank(self.shot()))
            self.layer.refresh()                        # 还没读完又过了一秒：不再开第二个
            gate.set()
            self.until(lambda: self.layer.book is not None)
        self.assertEqual(1, len(threads))
        self.assertIsNot(threading.main_thread(), threads[0])
        self.assertTrue(self.told)
        self.assertFalse(self.blank(self.shot()))
        self.assertEqual(SURE, int(self.layer.book.seen[0]))

    def test_a_broken_archive_is_rebuilt_from_the_logs(self):
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        archive = self.folder / "user_data" / "swept" / f"{DAY}-xysg.npz"
        archive.parent.mkdir(parents=True)
        archive.write_bytes(b"\x00" * 50)
        with self.assertLogs(swept.logger, "WARNING"):
            self.ready()
        self.assertEqual({RUN}, set(self.layer.book.runs))
        self.assertEqual(SURE, int(self.layer.book.seen[0]))
        self.assertGreater(archive.stat().st_size, 200)

    def test_the_scan_range_is_changed_while_the_map_is_open(self):
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        self.ready()
        with scan_range.pretend(300):
            self.layer.refresh()
            self.until(lambda: self.layer.book is not None and self.layer.book.rule.ball == 300.)
            self.layer.refresh()
            self.assertIsNone(self.layer._busy, "读过一次就不再读")

    def test_new_ground_arrives_while_the_map_is_open(self):
        """登记点中途换了一套：地图上那份丢掉，照新的重读，不能一直报错、一直停在旧的上。"""
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        self.ready()
        self.assertEqual(6, len(self.layer.book.spots.ids))
        cells = swept.cells_for("xysg")
        spots = Spots.build(cells, [(f"新{i}", "某只", *px(self.data, east, 0)) for i, east in enumerate((0, 150, -170))])
        for live in (False, True):
            with self.subTest(live=live), patch.object(swept, "spots_for", lambda region: spots):
                if live:
                    self.fly([(150, 0)] * 6)
                    self.layer.refresh()
                else:
                    self.layer.wake()
                self.until(lambda: self.layer.book is not None and self.layer.book.spots is spots)
                self.layer.timer.stop()
                self.layer.refresh()
                self.assertEqual([SURE, SURE if live else MISSED, MISSED], self.layer.book.seen.tolist())
                self.assertFalse(self.blank(self.shot()))

    def test_failure_is_said_and_tried_again_next_time(self):
        with patch.object(swept, "open_day", side_effect=OSError("读不了")) as read, self.assertLogs(self.ui.logger, "ERROR"):
            self.layer.wake()
            self.until(lambda: "没算出来" in self.layer.words())
            self.layer.refresh()
            self.assertEqual(1, read.call_count)        # 不会每秒重试
        self.assertTrue(self.blank(self.shot()))
        self.ready()                                    # 翻走再翻回来
        self.assertIn("还没跑过", self.layer.words())

    def test_a_day_without_runs_draws_nothing(self):
        """今天一趟没跑：不铺满红圈，只说一句。"""
        self.ready()
        self.assertIn("今天还没跑过", self.layer.words())
        self.assertTrue(self.blank(self.shot()))
        self.assertFalse((self.folder / "user_data" / "swept").exists())

    def test_grows_with_the_run_and_only_when_it_changed(self):
        self.ready()
        self.assertEqual(1000, self.layer.timer.interval())
        tracker = self.fly()
        self.assertEqual([], self.told)                 # 喂多少行都不会自己重画，要等每秒那一次
        self.layer.refresh()
        self.assertEqual([1], self.told)
        self.assertEqual(SURE, int(self.layer.book.seen[0]))
        self.assertFalse(self.blank(self.shot()))
        changes = tracker.books[DAY, "xysg"].changes
        self.fly([(0, 0)] * 3, start=2.5)               # 在原地又待了一会儿，没有新扫到的
        self.assertEqual(changes, tracker.books[DAY, "xysg"].changes)
        self.layer.refresh()
        self.assertEqual([1], self.told)

    def test_never_writes_into_the_running_book(self):
        self.write("20261222_090000", ticks(self.data, [(-170, 170)] * 6))
        self.ready()
        tracker = self.fly()
        self.layer.refresh()
        theirs = tracker.books[DAY, "xysg"]
        self.assertIsNot(theirs, self.layer.book)
        self.assertEqual({RUN}, set(theirs.runs))
        self.assertEqual(MISSED, int(theirs.seen[2]))
        self.assertEqual([SURE, SURE], [int(self.layer.book.seen[i]) for i in (0, 2)])     # 早上那趟和这趟合起来

    def test_the_last_moments_of_a_run_are_kept(self):
        """跑完存好、登记撤掉以后，最后不到一秒扫到的也在；不用再读一遍。"""
        self.ready()
        self.fly()
        self.layer.refresh()
        self.fly([(150, 150)] * 5, start=10.)
        swept.set_live(None)
        with patch.object(self.layer, "_load") as load:
            self.layer.refresh()
        load.assert_not_called()
        self.assertEqual(SURE, int(self.layer.book.seen[5]))
        self.assertEqual(SURE, int(self.layer.book.seen[0]))

    def test_a_run_missed_while_the_page_was_hidden(self):
        self.ready()
        self.page.hide()
        self.layer.timer.start()
        self.layer.refresh()
        self.assertFalse(self.layer.timer.isActive())   # 没人看就停
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        self.page.show()
        self.layer.wake()
        self.until(lambda: self.layer.points.get(SURE))
        self.assertTrue(self.layer.timer.isActive())

    def test_not_read_again_while_flying(self):
        """正在跑图时翻来翻去：这趟的数从账本来，不去反复重算还在写的记录。"""
        self.ready()
        self.fly()
        with patch.object(self.layer, "_load") as load:
            for _ in range(3):
                self.layer.wake()
        load.assert_not_called()
        self.assertEqual(SURE, int(self.layer.book.seen[0]))

    def test_an_earlier_run_on_the_other_map_is_not_forgotten(self):
        """早上看过新芽（还没扫），然后没翻过来：跑完新芽，又接着跑弗利斯。这时来看新芽，要有第一趟的结果。"""
        self.ready()
        self.assertIn("今天还没跑过", self.layer.words())
        self.page.hide()
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        self.fly(region="fls")
        self.page.show()
        self.layer.wake()
        self.until(lambda: self.layer.points.get(SURE))
        with patch.object(self.layer, "_load") as load:     # 同一趟里再翻来翻去就不重读了
            self.layer.wake()
        load.assert_not_called()

    def test_a_failure_while_flying_is_tried_again_too(self):
        """跑图时第一次没读成：翻走再翻回来真的会重算，正在跑的这趟也跟着显示。"""
        self.fly()
        with patch.object(swept, "open_day", side_effect=OSError("被占着")), self.assertLogs(self.ui.logger, "ERROR"):
            self.layer.wake()
            self.until(lambda: "没算出来" in self.layer.words())
        self.layer.wake()
        self.until(lambda: self.layer.points.get(SURE))

    def test_each_map_has_its_own(self):
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        self.ready()
        self.assertFalse(self.blank(self.shot()))
        self.canvas.region = "fls"
        self.assertTrue(self.blank(self.shot()))        # 弗利斯的还没读好，不能拿新芽的顶上
        self.layer.refresh()
        self.until(lambda: self.layer.book is not None and self.layer.book.region == "fls")
        self.assertIn("今天还没跑过", self.layer.words())
        self.canvas.region = "xysg"
        with patch.object(self.layer, "_load") as load:
            self.layer.refresh()
        load.assert_not_called()
        self.assertEqual("xysg", self.layer.book.region)
        self.assertFalse(self.blank(self.shot()))

    def test_four_in_the_morning_starts_a_new_day(self):
        self.write(RUN, ticks(self.data, [(0, 0)] * 6))
        self.ready()
        self.day = "2026-12-23"
        self.layer.refresh()
        self.until(lambda: self.layer.book is not None and self.layer.book.day == "2026-12-23")
        self.assertIn("今天还没跑过", self.layer.words())
        self.assertTrue(self.blank(self.shot()))

    def test_waits_while_the_map_is_being_dragged(self):
        """正拖着图、画着线时不更新：字数一变，下面那条可能换行，画布大小会跟着变。松手以后一样不少。"""
        self.ready()
        self.fly()
        self.canvas._drag = object()
        self.layer.refresh()
        self.assertEqual([], self.told)
        self.canvas._drag, self.canvas._stroke = None, [(1., 1.)]
        self.layer.refresh()
        self.assertEqual([], self.told)
        self.canvas._stroke = []
        self.layer.refresh()
        self.assertEqual([1], self.told)
        self.assertEqual(SURE, int(self.layer.book.seen[0]))

    def test_offline_and_other_maps_are_left_alone(self):
        with patch.object(self.layer, "_load") as load:
            self.canvas.public = True
            self.layer.wake()
            self.assertIsNone(self.layer.book)
            self.canvas.public, self.canvas.region = False, "xll"
            self.layer.refresh()
            self.assertIsNone(self.layer.book)
            self.assertIn("不能自动跑", self.layer.words())
            self.canvas.region = None
            self.layer.refresh()
        load.assert_not_called()
        self.assertIsNone(self.layer.book)

    def test_bar_catches_up_when_the_village_shows_first(self):
        """一开始没有图，后来直接是夏露露村：两边都没有记录，下面那句也要从「等地图出来」换过来。"""
        self.canvas.region = None
        bar = self.ui.SweptBar(self.layer)
        self.layer.wake()
        self.assertIn("等地图出来", bar.sum.text())
        self.canvas.region = "xll"
        self.layer.refresh()
        self.assertIn("不能自动跑", bar.sum.text())


class PictureTests(LayerCase):
    def setUp(self):
        super().setUp()
        self.ready()
        self.fly([(0, 0)] * 5)
        self.layer.refresh()
        self.sizes = []
        real = swept.render

        def counted(book, view, width, height):
            self.sizes.append((width, height))
            return real(book, view, width, height)
        self.enterContext(patch.object(swept, "render", counted))

    def ink(self):
        """这次重新算了多少个像素。"""
        total = sum(w * h for w, h in self.sizes)
        self.sizes.clear()
        return total

    def shift(self, dx, dy):
        """像用鼠标拖那样，把地图拖过去几个像素。"""
        x, y = self.canvas.center
        self.canvas.center = x - dx / self.canvas.zoom, y - dy / self.canvas.zoom

    def test_still_picture_is_not_computed_again(self):
        self.shot()
        self.assertEqual(640 * 400, self.ink())
        self.shot()
        self.assertEqual(0, self.ink())

    def test_dragging_only_fills_the_new_edges(self):
        self.shot()
        self.ink()
        self.shift(17, 11)
        picture = self.shot()
        self.assertLessEqual(self.ink(), 17 * 400 + 640 * 11)
        self.assertEqual(picture, self.anew())
        self.ink()
        self.shift(-3, 0)
        self.shot()
        self.assertEqual(3 * 400, self.ink())

    def test_any_mix_of_drags_and_new_ground_matches_a_fresh_picture(self):
        """拖来拖去、边拖边扫到新地方、偶尔跳到远处，挪旧图补出来的和从头画的一个像素都不差。"""
        dice, t = random.Random(5), 10.
        for i in range(40):
            if i % 13 == 12:
                self.canvas.center = dice.uniform(1500, 6500), dice.uniform(1500, 6500)
            else:
                self.shift(dice.randint(-90, 90), dice.randint(-60, 60))
            if i % 4 == 0:
                self.fly([(dice.uniform(-180, 180), dice.uniform(-180, 180))] * 5, start=t)
                t += 10
                self.layer.refresh()
            with self.subTest(step=i):
                self.assertEqual(self.shot(), self.anew())

    def test_ground_swept_while_another_map_is_shown(self):
        """跑着新芽，切去看弗利斯，再切回来：切走时扫到的地方一样要涂上。"""
        self.shot()
        self.show_map("fls")
        self.shot()
        self.fly([(150, 150)] * 5, start=10.)
        self.layer.refresh()
        self.canvas.region = "xysg"
        self.layer.refresh()
        self.assertEqual(self.shot(), self.anew())

    def test_new_ground_repaints_only_that_part(self):
        self.canvas.zoom = .5                           # 一格约 82 个屏幕像素，整屏只看得到几格
        self.canvas.center = px(self.data, -150, 150)
        self.shot()
        self.ink()
        self.fly([(150, -150)] * 5, start=10.)          # 在屏幕外面很远的地方扫到
        self.layer.refresh()
        self.assertEqual(self.shot(), self.anew())
        self.assertEqual(640 * 400, self.ink())         # 只有对照那张是重新算的
        self.fly([(-60, 60)] * 5, start=20.)
        self.layer.refresh()
        picture = self.shot()
        self.assertTrue(0 < self.ink() < 640 * 400)
        self.assertEqual(picture, self.anew())

    def test_wheel_stretches_the_old_picture_until_it_stops(self):
        self.shot()
        self.ink()
        for zoom in (.1, .125, .156):
            self.canvas.zoom = zoom
            self.assertFalse(self.blank(self.shot()))
        self.assertEqual(0, self.ink())                 # 滚轮还在转，一次都没重算
        self.assertTrue(self.layer._settle.isActive())
        for _ in range(3):                              # 定位每秒来几次也会重画，不能让它一直等下去
            left = self.layer._settle.remainingTime()
            self.shot()
            self.assertLessEqual(self.layer._settle.remainingTime(), left)
        self.until(lambda: not self.layer._settle.isActive())
        self.assertEqual(self.shot(), self.anew())
        self.assertEqual(2 * 640 * 400, self.ink())

    def test_a_far_jump_is_drawn_at_once(self):
        """点清单跳到远处，缩放也变了：旧图拉伸了也盖不住，不等滚轮那一下，马上画。"""
        self.canvas.zoom, self.canvas.center = .5, px(self.data, -150, 150)
        self.shot()
        self.ink()
        self.canvas.zoom, self.canvas.center = .4, px(self.data, 100, -100)
        picture = self.shot()
        self.assertEqual(640 * 400, self.ink())
        self.assertEqual(picture, self.anew())

    def test_resizing_draws_the_new_size(self):
        self.shot()
        self.canvas.setFixedSize(500, 300)
        self.assertEqual(self.shot(), self.anew())

    def test_switched_off_costs_nothing(self):
        self.shot()
        self.ink()
        self.layer.on = False
        self.shift(40, 40)
        self.assertTrue(self.blank(self.shot()))
        self.assertEqual(0, self.ink())
        self.layer.on = True
        self.assertEqual(self.shot(), self.anew())

    def colour_at(self, image, east, north):
        """那个地方画的圈是什么颜色。圈的半径是固定的几个像素，正中间空着。"""
        spot = self.canvas._screen(*px(self.data, east, north))
        return image.pixelColor(round(spot.x()) + self.ui.RING, round(spot.y()))

    def test_places_not_seen_yet_get_a_red_ring_and_bare_ground_gets_nothing(self):
        self.canvas.zoom = .045                         # 整块地都在屏幕里
        picture = self.shot()
        i = self.layer.book.spots.ids.index("c")
        x, y = self.data.world(float(self.layer.book.spots.x[i]), float(self.layer.book.spots.y[i]))
        red = self.colour_at(picture, x, y)
        self.assertGreater(red.red(), red.green() + 60)
        self.assertGreater(red.alpha(), 150)
        self.assertEqual(0, picture.pixelColor(3, 3).alpha())               # 这块空地没扫到，也不标
        self.fly([(x, y)] * 5, start=10.)
        self.layer.refresh()
        after = self.colour_at(self.shot(), x, y)
        self.assertLessEqual(after.red(), after.green())                   # 看过了，圈没了，只剩绿的范围

    def test_picked_place_is_circled_until_it_is_swept(self):
        self.layer.on = False                           # 关了涂色，点清单照样圈得出来
        patch_ = next(p for p in self.layer.patches if set(p.spots) == {"c", "d"})
        self.canvas.center = patch_.centre
        self.assertTrue(self.blank(self.shot()))
        self.layer.pick(patch_)
        self.assertFalse(self.blank(self.shot()))
        self.fly([(-170, 160)] * 5, start=10.)
        self.layer.refresh()
        self.assertTrue(self.blank(self.shot()))


class WordsTests(LayerCase):
    def setUp(self):
        super().setUp()
        self.ready()

    def blank_rings(self):
        """一个红圈都没有。"""
        self.layer.book.state[:] = 0
        try:
            return self.blank(self.shot())
        finally:
            self.layer.book.state[:] = SURE

    def test_bar_counts_places_not_percent(self):
        """用户 2026-12-22：只要看过所有会刷新奇波的地方就行，「扫了 99%」会误导。写一共几个、看过几个、还差几个。"""
        from PySide6.QtWidgets import QLabel
        bar = self.ui.SweptBar(self.layer)
        self.page.layout().addWidget(bar)
        self.app.processEvents()
        self.assertIn("今天还没跑过", bar.sum.text())
        self.assertEqual(["看过的范围", "可能看到的范围", "还没看的刷新点"],
                         [key.findChildren(QLabel)[-1].text() for key in bar.keys.values()])
        self.fly()
        self.layer.refresh()
        self.assertEqual("会刷新奇波的 6 个地方，看过 2 个，还差 4 个", bar.sum.text())
        self.assertNotIn("%", bar.sum.text() + bar.sum.toolTip())
        self.assertTrue(all(key.toolTip() for key in bar.keys.values()))
        opened = []
        bar.opened.connect(lambda: opened.append(1))
        bar.sum.clicked.emit()
        self.assertEqual([1], opened)

    def test_the_range_is_whatever_the_rule_says(self):
        self.assertIn("按离角色 100 米以内算", self.ui.rule_words())
        self.fly()
        self.layer.refresh()
        panel = self.panel()
        self.assertIn("高度差", panel.note.toolTip())
        with patch.object(swept, "rule_now", return_value=Rule(ball=math.inf, flat=70., tall=100.)):
            self.assertIn("按离角色 70 米以内算", self.ui.rule_words())
            panel.refresh()
            self.assertIn("水平距离不超过 70 米、高度差不超过 100 米", panel.note.toolTip())

    def panel(self):
        panel = self.ui.SweptPanel(self.layer)
        self.page.layout().addWidget(panel)
        self.app.processEvents()
        return panel

    def rows(self, panel):
        return [panel.list.item(i).text() for i in range(panel.list.count())]

    def test_panel_counts_by_area_and_lists_what_is_left(self):
        from PySide6.QtGui import QTextDocument
        half = {"xysg": [("西边", np.float32([(0, 0), (4096, 0), (4096, 8192), (0, 8192)]))]}
        with patch.object(swept, "_areas", lambda: half):
            self.fly()
            self.layer.refresh()
            panel = self.panel()
        self.assertEqual("会刷新奇波的 6 个地方，看过 2 个，还差 4 个", panel.head.text())
        self.assertIn("按离角色 100 米以内算", panel.note.text())
        self.assertNotIn("估计", panel.note.text())
        self.assertIn("1.5 秒", panel.note.toolTip())
        plain = QTextDocument()
        plain.setHtml(panel.areas.text())
        # a 压在分界线上，算西边；第一行是整张图的总数
        self.assertEqual("地区 一共 看过 还差 全图 6 2 4 西边 3 1 2 其他地方 3 1 2", " ".join(plain.toPlainText().split()))
        self.assertEqual(3, len(self.rows(panel)))
        self.assertIn("还没看的 4 个分在 3 处", panel.title.text())
        self.assertTrue(any("2 个" in row and "唤雷遗迹传送点东边 120 米" in row for row in self.rows(panel)))
        self.assertIn("估计", panel.left.text())
        self.assertIn("特殊奇波", panel.left.text())
        self.assertIn("没核实", panel.left.toolTip())

    def test_picking_a_row_tells_which_place(self):
        self.fly()
        self.layer.refresh()
        panel, got = self.panel(), []
        panel.picked.connect(got.append)
        panel.list.itemClicked.emit(panel.list.item(1))
        panel.list.itemActivated.emit(panel.list.item(0))
        self.assertEqual([self.layer.patches[1], self.layer.patches[0]], got)

    def test_nearest_first_and_the_order_stays_put(self):
        """按打开清单那一刻的远近排；边飞边重排的话，正要点的那行会跑掉。"""
        self.fly()
        self.layer.refresh()
        x, y = px(self.data, 170, -170)
        self.fix = NS(fix=True, region="xysg", x=x, y=y)
        panel = self.panel()
        self.assertIn("离你近的", panel.title.text())
        first = lambda: panel.list.item(0).data(256).spots
        self.assertEqual(("e",), first())
        self.fix = NS(fix=True, region="xysg", x=0., y=0.)
        self.fly([(150, 150)] * 5, start=10.)           # 又扫到一处，清单要变短
        self.layer.refresh()
        self.assertEqual(2, panel.list.count())
        self.assertEqual(("e",), first())
        panel.hide()
        panel.show()
        self.assertEqual({"c", "d"}, set(first()))

    def test_another_map_is_not_sorted_by_the_old_position(self):
        """清单开着时换了图：旧图上的位置在新图上没有意义。人不在新图上，就按点多的排。"""
        self.fly()
        self.layer.refresh()
        x, y = px(self.data, 170, -170)
        self.fix = NS(fix=True, region="xysg", x=x, y=y)
        panel = self.panel()
        self.assertIn("离你近的", panel.title.text())
        self.fly([(0, 0)] * 5, start=10., region="fls")
        self.show_map("fls")
        self.assertIn("个数多的", panel.title.text())
        self.assertEqual({"c", "d"}, set(panel.list.item(0).data(256).spots))
        self.fix = NS(fix=True, region="xysg", x=x, y=y)
        self.show_map("xysg")
        self.assertIn("离你近的", panel.title.text())

    def test_unchanged_list_is_not_rebuilt(self):
        """清单没变就别动它：正在看的位置、选中的那行都留着。"""
        self.fly()
        self.layer.refresh()
        panel = self.panel()
        row = panel.list.item(2)
        panel.list.setCurrentRow(2)
        self.fly([(-10, 0)] * 5, start=10.)             # 扫到的格子多了，没扫到的点没变
        self.layer.refresh()
        self.assertIs(row, panel.list.item(2))
        self.assertEqual(2, panel.list.currentRow())

    def test_hidden_panel_does_no_work(self):
        panel = self.panel()
        panel.hide()
        with patch.object(swept, "by_area") as count:
            self.fly()
            self.layer.refresh()
        self.assertTrue(self.told)
        count.assert_not_called()

    def test_panel_says_the_whole_sentence_when_there_is_nothing_to_show(self):
        """窄窗口里清单盖住地图，下面那条看不见，怎么办那半句要在这里写全。"""
        self.layer._failed.add(self.layer._key)
        self.layer._books.clear()
        self.layer._tell()
        self.assertEqual(self.layer.words(), self.panel().head.text())
        self.assertIn("再回来会重算", self.layer.words())

    def test_everything_swept(self):
        self.layer.book.seen[:] = SURE
        self.layer.book.state[:] = SURE
        self.layer._tell()
        panel = self.panel()
        self.assertEqual("会刷新奇波的 6 个地方，都看过了", self.layer.words())
        self.assertFalse(panel.list.isVisibleTo(panel))
        self.assertFalse(panel.title.isVisibleTo(panel))
        self.assertTrue(self.blank_rings())
        self.layer.book.seen[:2] = MAYBE                # 有两个只是估计：照算看过，另外说一句
        self.layer._tell()
        self.assertEqual("会刷新奇波的 6 个地方，都看过了", self.layer.words())
        self.assertIn("其中 2 个是估计看到的", panel.note.text())

    def test_no_jargon(self):
        """这些字简易模式也看得到。"""
        self.fly()
        self.layer.refresh()
        panel, bar = self.panel(), self.ui.SweptBar(self.layer)
        text = "".join([panel.head.text(), panel.note.text(), panel.note.toolTip(), panel.title.text(), *self.rows(panel), panel.left.text(),
                        panel.left.toolTip(), bar.sum.text(), bar.sum.toolTip(), *(key.toolTip() for key in bar.keys.values()), self.ui.rule_words()])
        for word in ("登记点", "覆盖", "未扫", "网格", "像素", "坐标", "群落", "整图", "误差"):
            self.assertNotIn(word, text)


class MarkTests(unittest.TestCase):
    """特殊奇波画在哪、点开写什么。"""

    def setUp(self):
        from src.ui import swept_layer
        self.ui = swept_layer
        self.enterContext(patch.object(swept.place_text, "near", lambda region, x, y: f"某传送点旁边 {x:.0f}"))
        self.mark = dict(id="m", region="xysg", x=1000., y=2000., edge=False, precise_hits=3, first=1766372580., last=1766372590.,
                         source="小地图图标推算", radius=8)

    def test_snapped_mark_uses_the_exact_place(self):
        self.mark["snap"] = dict(id=7, x=990., y=1996., ground=50., sure=.97, kibo=[["铃兰兔", .62], ["团团", .31]])
        self.assertEqual((990., 1996.), self.ui.spot(self.mark))
        self.mark["snap"]["stand"] = [985., 1990., 50.]
        self.assertEqual((985., 1990.), self.ui.spot(self.mark))
        text = "\n".join(self.ui.mark_lines(self.mark))
        self.assertIn("新芽山谷，某传送点旁边 985", text)
        self.assertIn("最可能是铃兰兔（六成），也可能是团团（三成）", text)
        self.assertIn("1000, 2000", text)               # 原始位置还看得到
        self.assertIn("985, 1990", text)
        self.assertNotIn("大约差", text)

    def test_unsnapped_mark_says_why_and_how_far(self):
        self.mark["snap"] = dict(why="离最近的刷新点还有 14 米，太远")
        self.assertEqual((991., 1995.3), self.ui.spot(self.mark))
        text = "\n".join(self.ui.mark_lines(self.mark))
        for words in ("大约差 8 米", "太远", "还说不出是哪种", "1000, 2000", "北京时间"):
            self.assertIn(words, text)

    def test_what_became_of_it_and_when_it_was_last_seen(self):
        self.assertFalse(any("最后一次" in line or "抓到" in line for line in self.ui.mark_lines(self.mark)))
        self.mark.update(last=self.mark["first"] + 7200, mine={"how": "away", "at": 0.})
        text = "\n".join(self.ui.mark_lines(self.mark))
        self.assertIn("你标的去了没有", text)
        self.assertRegex(text, r"看到的，最后一次 \d\d:\d\d（北京时间）")

    def test_only_a_direction_stays_where_it_was_seen(self):
        """只看到个方向的本来就差几十米，照认出来的位置画；对到了刷新点的用刷新点。"""
        self.mark.update(edge=True, precise_hits=0, radius=55)
        self.assertEqual((1000., 2000.), self.ui.spot(self.mark))
        self.mark["snap"] = dict(id=7, x=990., y=1996., sure=.9)
        self.assertEqual((990., 1996.), self.ui.spot(self.mark))


if __name__ == "__main__":
    unittest.main()
