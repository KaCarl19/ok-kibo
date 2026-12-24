"""大地图上画线、框一片（src/ui/line_layer.py）。假地图、假跑图任务、临时目录、离屏窗口，不碰主人存的东西，也不连游戏。"""
import gc
import json
import os
import threading
import time
import unittest
from contextlib import chdir
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import line_route, line_store
from src.kibo.mesh_sketch import Drafts
from src.kibo.route import Route
from tests.test_line_route import P, line
from tests.test_line_store import WALL, named, older

SPOTS = ((300, 520), (600, 500), (420, 300), (430, 320), (700, 640))


class LayerCase(unittest.TestCase):
    """1 公里见方的假地图，新芽和弗利斯都用它。画布和页面是真的，底图是黑的。"""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from src.ui import MapTab, line_layer
        self.ui, self.app, self.real_places = line_layer, QApplication.instance() or QApplication([]), line_layer.LineLayer.places
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(chdir(self.folder))
        self.lines = self.folder.resolve() / "user_data" / "line_routes"
        self.options, self.opened = dict(targets=SPOTS), []
        self.enterContext(patch.object(line_route, "open_map", self.open_map))
        for name in ("ROUGH", "CAREFUL"):                    # 排一片少试几次：这里要看的是界面，不是走法有多省
            self.enterContext(patch.object(line_route._Tour, name, (120, 4)))
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("没有")))
        self.enterContext(patch.object(line_layer.LineLayer, "places", lambda layer, region: {t.id: NS(x=t.x, y=t.y, id=t.id, name="铃兰兔") for t in named(region, **self.options).targets}))
        self.enterContext(patch.object(line_layer.place_text, "near", lambda region, x, y: "唤雷遗迹传送点东边 120 米"))
        self.task = NS(enabled=False, running=False, config={"我已了解键鼠模拟的封号风险": False})
        self.enterContext(patch("ok.og.executor", NS(get_task_by_class_name=lambda name: self.task, onetime_tasks=[]), create=True))
        self.enterContext(patch("ok.og.app", NS(start_controller=NS(is_task_pending=lambda task: False)), create=True))
        self.fly = self.enterContext(patch.object(line_layer.actions, "fly_line", return_value=""))
        self.running = []
        service = NS(maps={"xysg": 1, "fls": 1}, loading="", status="", state=lambda: NS(fix=False), route_snapshot=lambda region: dict(route=self.running))
        self.page, self.canvas, self.drafts = QWidget(), MapTab.MapCanvas(service, lambda: False), Drafts()
        self.enterContext(patch.object(MapTab, "drafts", self.drafts))
        self.enterContext(patch.object(self.canvas, "_paint_map", lambda painter: None))
        self.enterContext(patch.object(self.canvas, "map_data", lambda: 1))
        QVBoxLayout(self.page).addWidget(self.canvas)
        self.canvas.region, self.canvas.zoom, self.canvas.follow = "xysg", .08, False
        self.canvas.setFixedSize(700, 660)
        self.layer = self.make()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.addCleanup(self.quit)
        self.page.show()
        self.app.processEvents()

    def quit(self):
        """关掉，等后台线程都收了尾再撤替身：晚一步的话，它会真的去读本机的地形。"""
        self.layer.dispose()
        for thread in threading.enumerate():
            if thread.name.startswith("draw-line"):
                thread.join(10)

    def make(self):
        layer = self.canvas.line = self.ui.LineLayer(self.canvas, self.page, self.drafts)
        self.told = []
        layer.changed.connect(lambda: self.told.append(layer.words()))
        return layer

    def open_map(self, region, clearance=15.):
        self.opened.append((region, threading.current_thread()))
        return named(region, clearance=clearance, **self.options)

    def until(self, ready, seconds=20.):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.003)
        self.assertTrue(ready())

    def rest(self, seconds=.1):
        """过一会儿，让该来的都来。"""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.003)

    def mouse(self, kind, x, y, button=None):
        """x、y 是假地图上的米。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        event = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove, "release": QEvent.MouseButtonRelease}[kind]
        at, button = QPointF(self.canvas._screen(*P(x, y))), button or Qt.LeftButton
        self.app.sendEvent(self.canvas, QMouseEvent(event, at, at, Qt.NoButton if kind == "move" else button,
                                                    Qt.NoButton if kind == "release" else button, Qt.NoModifier))

    def draw(self, *points):
        """像用鼠标那样画一笔。"""
        if not self.canvas.drawing:
            self.canvas.edit_sketch(True)
            self.layer.wake()
        dense = [(x * .125, y * .125) for x, y in line(*points, step=12.)]
        self.mouse("press", *dense[0])
        for point in dense[1:-1]:
            self.mouse("move", *point)
        self.mouse("release", *dense[-1])

    def drawn(self, *points):
        """画一笔，等算好。"""
        self.draw(*points)
        self.until(lambda: self.layer.line is not None)
        return self.layer.line.route

    def frame(self, a, b):
        self.layer.use("box")
        self.canvas.edit_sketch(True)
        self.layer.wake()
        self.mouse("press", *a)
        self.mouse("move", (a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        self.mouse("release", *b)


class PlacesTests(LayerCase):
    def test_the_same_places_a_run_looks_at(self):
        """框里有没有、有几个，数的是跑图要扫的那一批，和「看过的地方」的红圈是同一处。换了别的点位，框得小时会说这里没有。"""
        from src.kibo import snap
        stands = (snap.Stand("xysg-1-1", "铃兰兔", 4000., 4100., 31.), snap.Stand("xysg-1-2", "铃兰兔", 4012., 4100.))
        with patch.object(self.ui.LineLayer, "places", self.real_places), patch.object(snap, "places", lambda region: stands if region == "xysg" else ()):
            layer = self.make()
            self.addCleanup(layer.dispose)
            self.assertEqual({"xysg-1-1": (4000., 4100.), "xysg-1-2": (4012., 4100.)}, {key: (p.x, p.y) for key, p in layer.places("xysg").items()})
            self.assertEqual("", layer._doubt(("box", "xysg", (3995., 4095., 4005., 4105.))), "红圈就在框里")
            self.assertEqual("empty", layer._doubt(("box", "xysg", (3960., 4060., 3980., 4080.))))


class ComputeTests(LayerCase):
    def test_the_answer_comes_by_itself_after_the_button_is_let_go(self):
        """读地形要几秒：界面一刻也不等，等的时候说在干什么，好了自己画上。"""
        gate, real = threading.Event(), self.open_map

        def slow(region, *how):
            gate.wait(10)
            return real(region, *how)
        with patch.object(line_route, "open_map", slow):
            begin = time.monotonic()
            self.draw((150, 512), (650, 512))
            self.assertLess(time.monotonic() - begin, 1.)
            self.assertIsNone(self.layer.line)
            self.until(lambda: "正在读地形，第一次要几秒" in self.layer.words())
            gate.set()
            self.until(lambda: self.layer.line is not None)
        self.assertTrue(all(thread is not threading.main_thread() for _, thread in self.opened))
        self.assertEqual(self.drafts.snapshot("xysg").points, self.layer.line.drawn)
        self.assertRegex(self.layer.words(), r"^能飞，约 5\d0 米，约 1 分钟，传送 1 次，能看到 \d 个奇波刷新点$")

    def test_terrain_is_read_as_soon_as_drawing_starts(self):
        """画第一笔的时候就先读着，松手时多半已经好了。"""
        self.canvas.edit_sketch(True)
        self.layer.wake()
        self.until(lambda: self.opened)
        self.assertIsNone(self.layer.line)
        self.assertFalse(self.layer.working)

    def test_drawing_on_cancels_the_last_answer(self):
        """接着画下一笔：上一次马上停，最后只留整条线的结果。"""
        real, asked, stopped = line_route.from_line, [], []

        def stubborn(world, points, stopped_=None, progress=None, **more):
            check = more["stopped"]
            asked.append(points)
            if len(asked) == 1:
                while not check():
                    time.sleep(.002)
                stopped.append(True)
                raise line_route.Cancelled("已取消")
            return real(world, points, **more)
        with patch.object(line_route, "from_line", stubborn):
            self.draw((150, 512), (400, 512))
            self.until(lambda: asked)
            self.mouse("press", 420, 520)                    # 按下去的时候就停，不等这一笔画完
            self.until(lambda: stopped)
            self.mouse("move", 500, 600)
            self.mouse("release", 600, 640)
            self.until(lambda: self.layer.line is not None)
        self.assertEqual(self.drafts.snapshot("xysg").points, self.layer.line.drawn)
        self.assertEqual(2, len(asked))

    def test_a_late_answer_for_another_map_is_thrown_away(self):
        gate, real, done = threading.Event(), line_route.from_line, []

        def late(world, points, **_):
            gate.wait(10)
            done.append(1)
            return real(world, points)                       # 装作没听见取消，照样交结果
        with patch.object(line_route, "from_line", late):
            self.draw((150, 512), (650, 512))
            self.canvas.region = "fls"
            self.layer.refresh()
            gate.set()
            self.until(lambda: done)
            self.rest()
        self.assertIsNone(self.layer.line)
        self.assertIsNone(self.layer.shown)

    def test_undone_and_cleared_lines_take_their_answer_along(self):
        from PySide6.QtCore import Qt
        self.drawn((150, 512), (400, 512))
        whole = self.drawn((400, 512), (650, 512)).metres
        self.mouse("press", 600, 600, Qt.RightButton)         # 右键撤销一笔
        self.mouse("release", 600, 600, Qt.RightButton)
        self.until(lambda: self.layer.line is not None)
        self.assertLess(self.layer.line.route.metres, whole - 100)
        self.drafts.undo("xysg", True)
        self.layer.sketched()
        self.assertIsNone(self.layer.line)
        self.assertIsNone(self.layer.shown)
        self.assertFalse(self.layer.working)

    def test_the_map_is_never_opened_twice_at_once(self):
        """第一次要几秒，这几秒里又画了好几笔：排着队等，不能几个线程一起读。"""
        inside, most, real = [], [], self.open_map

        def slow(region, *how):
            inside.append(1)
            most.append(len(inside))
            time.sleep(.05)
            inside.pop()
            return real(region, *how)
        with patch.object(line_route, "open_map", slow):
            for k in range(4):
                self.draw((150 + 100 * k, 512), (240 + 100 * k, 512))
            self.until(lambda: self.layer.line is not None)
        self.assertEqual({1}, set(most))
        self.assertEqual(self.drafts.snapshot("xysg").points, self.layer.line.drawn)

    def test_garbage_is_never_collected_in_the_background(self):
        """Python 收垃圾时会把刚关掉的窗口当场销毁。正好轮到后台线程来收，Qt 直接崩：跑测试时真的崩过。"""
        where, was = [], gc.isenabled()
        note = lambda phase, info: phase == "start" and where.append(threading.current_thread().name)
        gc.callbacks.append(note)
        self.addCleanup(gc.callbacks.remove, note)
        for k in range(4):
            self.drawn((150 + 100 * k, 512), (250 + 100 * k, 512 + 40 * k))
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        with patch.object(line_route, "open_map", side_effect=OSError("读不了")), self.assertLogs(self.ui.logger, "ERROR"):
            self.frame((250, 250), (750, 700))
            self.until(lambda: self.layer.failed)
        self.assertEqual(set(), {name for name in where if name.startswith("draw-line")})
        self.assertEqual(was, gc.isenabled())                # 出错了也要放开
        gc.disable()                                         # 整个软件要是定了只在界面线程收，不能给它又打开
        self.addCleanup(gc.enable)
        self.layer.use("line")
        self.drawn((150, 700), (600, 700))
        self.assertFalse(gc.isenabled())

    def test_a_quick_answer_does_not_make_the_words_blink(self):
        """算一次几十毫秒：旧路线留在图上，字也不换成「正在算」再换回来。这一小会儿不能拿旧的去飞。"""
        self.drawn((150, 512), (400, 512))
        old = self.layer.shown
        self.told.clear()
        self.draw((400, 512), (650, 512))
        self.assertIs(old, self.layer.shown)
        self.assertIsNone(self.layer.line)
        self.layer.fly()
        self.until(lambda: self.layer.line is not None)
        self.assertFalse([words for words in self.told if "正在" in words])
        self.fly.assert_not_called()

    def test_a_slow_answer_does_not_leave_the_old_route_standing(self):
        """要重新读地形的话得等好几秒：这么久还挂着上一笔的路线，会被当成新的。"""
        self.drawn((150, 512), (400, 512))
        gate, real = threading.Event(), self.open_map

        def slow(region, *how):
            gate.wait(10)
            return real(region, *how)
        with patch.object(line_route, "open_map", slow):
            self.draw((400, 512), (650, 512))
            self.assertIsNotNone(self.layer.shown)
            self.until(lambda: self.layer.shown is None)
            self.assertIn("正在读地形", self.layer.words())
            gate.set()
            self.until(lambda: self.layer.line is not None)

    def test_a_failure_is_said_and_the_next_line_tries_again(self):
        with patch.object(line_route, "open_map", side_effect=OSError("读不了")), self.assertLogs(self.ui.logger, "ERROR"):
            self.draw((150, 512), (400, 512))
            self.until(lambda: "没算出来" in self.layer.words())
            self.layer.refresh()                             # 不会自己一遍遍重试
            self.assertFalse(self.layer.working)
        self.assertTrue(self.drawn((400, 512), (650, 512)).flyable)

    def test_one_click_is_only_the_beginning(self):
        self.mouse_only((150, 512))
        self.assertFalse(self.layer.working)
        self.assertNotIn("太短", self.layer.words())
        self.mouse_only((650, 512))                          # 点一下、再点一下也是一条线
        self.until(lambda: self.layer.line is not None)
        self.assertTrue(self.layer.line.route.flyable)

    def mouse_only(self, at):
        if not self.canvas.drawing:
            self.canvas.edit_sketch(True)
            self.layer.wake()
        self.mouse("press", *at)
        self.mouse("release", *at)

    def test_running_off_the_window_keeps_what_was_drawn(self):
        """画过头出了窗口再回来、在窗口外面松手：出去的那一截不算，前面画的不能整笔没了。"""
        self.canvas.edit_sketch(True)
        self.layer.wake()
        self.mouse("press", 150, 512)
        for x, y in ((300, 512), (450, 512), (450, 3000), (-900, 512), (600, 512), (600, -4000)):
            self.mouse("move", x, y)
        self.mouse("release", 600, -4000)
        self.assertEqual([(150, 512), (300, 512), (450, 512), (600, 512)], [(round(x / 8), round(y / 8)) for x, y in self.drafts.snapshot("xysg").points])

    def test_a_line_that_cannot_be_flown_says_why_and_what_to_do(self):
        self.options = dict(zones=((120, 60, 960, 960),))
        self.assertFalse(self.drawn((300, 512), (700, 512)).flyable)
        words = self.layer.words()
        self.assertTrue(words.startswith("飞不了："), words)
        self.assertIn("禁飞区「城区」", words)
        self.assertIn("把线画到禁飞区外面", words)

    def test_the_edge_of_the_map_is_not_called_a_red_line(self):
        """图上的边界是米白色的，红的是「飞不了」：说「画到红线里面」，他会照着我们的红虚线去画。"""
        for edge, flyable, words in (((20, 20, 500, 1004), True, "地图边界外面"), ((20, 20, 200, 1004), False, "把线画到地图边界里面")):
            with self.subTest(words):
                self.options = dict(edge=edge)
                self.layer.undo(True)
                self.assertEqual(flyable, self.drawn((300, 512), (800, 512)).flyable)
                texts = [self.layer.words(), *(spot.why for spot in self.layer.shown.spots)]
                self.assertTrue([text for text in texts if words in text], texts)
                self.assertFalse([text for text in texts if "红线" in text], texts)

    def test_a_stub_that_is_left_names_what_is_in_the_way(self):
        """整条画在禁飞区里，只绕得出来一小截：光说「太短」没用，也不能一边说飞不了一边写「绕开」。"""
        self.options = dict(zones=((380, 420, 640, 640),))
        blocked = line_route.Change("zone", "画线 0–93 米处是禁飞区「城区」，绕开，最远偏 22 米", (P(400, 500), P(480, 500)), (P(400, 400), P(410, 400)), 22.)
        short = line_route.LineRoute("xysg", .125, changes=(blocked,), troubles=(line_route.Trouble("short", "整理完以后，能飞的部分不到 20 米", "画长一点", (P(400, 500), P(480, 500))),))
        with patch.object(line_route, "from_line", return_value=short):
            self.draw((400, 500), (480, 500))
            self.until(lambda: self.layer.line is not None)
        self.assertEqual("飞不了：画线 0–93 米处是禁飞区「城区」，剩下能飞的太短。画长一点", self.layer.words())
        self.assertEqual(["!"], [spot.mark for spot in self.layer.shown.spots])

    def test_villages_cannot_be_drawn_on(self):
        self.canvas.region = "xll"
        self.layer.refresh()
        self.assertIn("画不了线", self.layer.words())
        self.canvas.region = None
        self.layer.refresh()
        self.assertIn("等地图出来", self.layer.words())
        self.assertFalse(self.opened)


class DraftTests(LayerCase):
    def test_the_draft_is_still_there_next_time(self):
        self.drawn((150, 512), (400, 512))
        self.until((self.lines / line_store.DRAFT).exists)   # 画完一会儿就记下来，软件被强行关掉也还在
        self.draw((400, 512), (650, 512))
        points = self.drafts.snapshot("xysg").points
        self.layer.dispose()                                 # 刚画完就关：来不及等那一会儿
        self.canvas.edit_sketch(False)
        self.drafts, self.opened[:] = Drafts(), []
        self.layer = self.make()
        self.layer.refresh()
        back = self.drafts.snapshot("xysg").points
        self.assertEqual(len(points), len(back))
        self.assertAlmostEqual(points[-1][0], back[-1][0], delta=.01)
        self.rest()
        self.assertEqual([], self.opened)                    # 只是打开地图看看，不为一条旧草稿去读几秒地形
        self.assertIn("上次画的线还在", self.layer.words())
        self.layer.wake()
        self.until(lambda: self.layer.line is not None)

    def test_clearing_it_is_remembered_too(self):
        self.drawn((150, 512), (400, 512))
        self.until((self.lines / line_store.DRAFT).exists)
        self.drafts.undo("xysg", True)
        self.layer.sketched()
        self.layer.dispose()
        self.assertFalse((self.lines / line_store.DRAFT).exists())

    def test_a_full_disk_does_not_stop_the_drawing(self):
        with patch.object(line_store, "keep_draft", side_effect=OSError("磁盘满了")), self.assertLogs(self.ui.logger, "WARNING"):
            self.drawn((150, 512), (400, 512))
            self.layer.dispose()


class BoxTests(LayerCase):
    def test_a_framed_area_is_planned(self):
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        kept = self.layer.line
        self.assertEqual(({"t0", "t1", "t4"}, ()), (set(kept.route.seen), kept.drawn))
        self.assertAlmostEqual(P(250, 450)[0], kept.box[0], delta=20)
        self.assertEqual({"xysg"}, set(self.layer._planned))             # 一张图只留最近排好的那片
        self.assertRegex(self.layer.words(), r"^能飞，约 .+，约 \d 分钟，传送 \d 次，框里 3 个奇波刷新点能看到 3 个$")
        self.assertEqual((), self.drafts.snapshot("xysg").points)       # 框和线是两样东西，互不影响

    def test_any_corner_first_and_past_the_edge_is_fine(self):
        self.frame((750, 700), (250, 450))
        box = self.layer.boxes["xysg"]
        self.assertTrue(box[0] < box[2] and box[1] < box[3])
        self.canvas.center = P(900, 512)
        self.frame((700, 300), (1300, 1300))                  # 拖出地图、拖出窗口：按边上算
        box = self.layer.boxes["xysg"]
        self.assertLessEqual(max(box), line_route.MAP_PX)
        self.assertGreater(box[2], P(1000, 0)[0])

    def test_a_slip_of_the_hand_is_not_an_area(self):
        self.frame((250, 450), (253, 452))
        self.assertEqual({}, self.layer.boxes)
        self.assertFalse(self.layer.working)

    def test_progress_and_cancel(self):
        halfway, real = threading.Event(), line_route.over_targets

        def slow(world, targets, **more):
            more["progress"](.4, "排路线：目前约 12 分钟")
            halfway.set()
            while not more["stopped"]():
                time.sleep(.002)
            raise line_route.Cancelled("已取消")
        with patch.object(line_route, "over_targets", slow):
            self.frame((250, 450), (750, 700))
            self.until(lambda: "目前约 12 分钟" in self.layer.words())
            self.assertIn("40%", self.layer.words())
            self.assertTrue(self.layer.working)
            self.layer.stop()
            self.assertFalse(self.layer.working)
            self.assertIn("取消了", self.layer.words())
            self.layer.refresh()
            self.rest()
            self.assertFalse(self.layer.working)              # 取消以后不会自己又排起来
        self.assertIsNone(self.layer.line)
        with patch.object(line_route, "over_targets", real):
            self.layer.go()
            self.until(lambda: self.layer.line is not None)

    def test_the_progress_keeps_moving(self):
        """第一次写上去的那句不能一直挂着：排一分钟都写「正在读地形」，看着像卡死了。"""
        more_done = threading.Event()

        def slow(world, targets, **more):
            more["progress"](.1, "看哪些地方能扫到登记点")
            more_done.wait(10)
            more["progress"](.6, "排路线：目前约 12 分钟")
            while not more["stopped"]():
                time.sleep(.002)
            raise line_route.Cancelled("已取消")
        with patch.object(line_route, "over_targets", slow):
            self.frame((250, 450), (750, 700))
            self.until(lambda: self.told[-1] == "看哪些地方能看到奇波刷新点（10%）")
            more_done.set()
            self.until(lambda: self.told[-1] == "排路线：目前约 12 分钟（60%）", 3.)
            shown = len(self.told)
            self.rest(.5)
            self.assertEqual(shown, len(self.told))           # 没有新进展就不用一直重画
            self.layer.stop()

    def test_a_huge_area_asks_first(self):
        with patch.object(self.ui, "minutes_for", return_value=25.):
            self.frame((250, 450), (750, 700))
            self.rest(.05)
            self.assertFalse(self.layer.working)
            self.assertEqual("long", self.layer.ask)
            self.assertIn("25 分钟", self.layer.words())
            self.layer.go()
            self.until(lambda: self.layer.line is not None)
            self.canvas.region = "fls"
            self.layer.refresh()
            self.canvas.region = "xysg"
            self.layer.refresh()
            self.assertIsNotNone(self.layer.line)             # 排好的留着，换图再换回来不用重排，也不再问

    def test_nothing_to_see_in_the_frame(self):
        self.frame((800, 60), (950, 200))
        self.assertIn("没有会刷新奇波的地方", self.layer.words())
        self.assertFalse(self.layer.working)

    def test_switching_the_way_of_drawing_keeps_both(self):
        self.drawn((150, 512), (650, 512))
        drawn = self.layer.line
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        framed = self.layer.line
        with patch.object(line_route, "over_targets") as again:
            self.layer.use("line")
            self.until(lambda: self.layer.line is not None)
            self.assertEqual(drawn, self.layer.line)
            self.layer.use("box")
            self.assertEqual(framed, self.layer.line)
            again.assert_not_called()

    def test_what_cannot_be_seen_is_listed(self):
        self.options = dict(targets=SPOTS, bosses=((700, 640, 130, "巨兽"),))
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        lost, = self.layer.shown.spots
        self.assertEqual(("×", P(700, 640)), (lost.mark, lost.at))
        self.assertIn("铃兰兔，唤雷遗迹传送点东边 120 米", lost.why)
        self.assertIn("首领「巨兽」的领地", lost.why)
        self.assertNotIn("扫", lost.why)                      # 地图上一律叫「看到」「刷新点」
        self.assertIn("框里 3 个奇波刷新点能看到 2 个", self.layer.words())

    def test_a_long_plan_leaves_room_for_the_window(self):
        """排一片要几十秒，全是一直占着解释器的计算：每一小步都要歇一下，不然拖地图会一卡一卡。"""
        naps = []
        with patch.object(self.ui, "sleep", naps.append):
            self.frame((250, 450), (750, 700))
            self.until(lambda: self.layer.line is not None)
            self.assertEqual({self.ui.NAP_S}, set(naps))
            naps.clear()
            self.task.enabled = True                          # 正在跑图：多歇一会儿，别拖慢飞行
            self.frame((250, 250), (750, 700))
            self.until(lambda: self.layer.line is not None)
            self.assertEqual({self.ui.NAP_RUN_S}, set(naps))

    def test_the_guess_matches_what_was_planned_for_real(self):
        """拿两张图 16 块试排过的数对一遍（docs/spec/line-route.md）。"""
        cells = lambda n: [NS(x=600. * (k % 12) + 50, y=600. * (k // 12) + 50) for k in range(n)]
        for region, count, real in (("xysg", 32, 6.1), ("xysg", 84, 17.), ("xysg", 105, 20.1), ("fls", 50, 7.6), ("fls", 100, 15.7), ("fls", 151, 24.6)):
            self.assertAlmostEqual(real, self.ui.minutes_for(region, cells(count)), delta=.2 * real)
        self.assertEqual(0, self.ui.minutes_for("xysg", []))


class HeightTests(LayerCase):
    """路线照用户选的「离地多高」算。以前一律当 15 米：选了 50 米的，写着看得到的飞过去看不到。"""
    HIGH = "贴地离地高度(米)"

    def test_everything_uses_the_height_you_chose(self):
        self.task.config[self.HIGH] = 50.
        self.assertEqual(50., self.drawn((150, 512), (650, 512)).clearance)
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None and self.layer.line.box is not None)
        self.assertEqual(50., self.layer.line.route.clearance)

    def test_the_same_limits_as_the_run(self):
        """任务只收 5 到 80 米，超出的它会收回来，这里也一样。"""
        for asked, used in ((200., 80.), (1., 5.)):
            with self.subTest(asked):
                self.task.config[self.HIGH] = asked
                self.layer.undo(True)
                self.assertEqual(used, self.drawn((150, 512), (650, 512)).clearance)

    def test_changing_the_height_works_it_out_again(self):
        """改完高度翻回大地图：画的、框的都重新算，不用动手再画一遍。"""
        self.drawn((150, 512), (650, 512))
        self.task.config[self.HIGH] = 60.
        self.layer.wake()
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(60., self.layer.line.route.clearance)
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None and self.layer.line.box is not None)
        self.task.config[self.HIGH] = 15.
        self.layer.wake()
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(15., self.layer.line.route.clearance)

    def test_a_changed_height_is_noticed_before_flying(self):
        self.drawn((150, 512), (650, 512))
        self.task.config[self.HIGH] = 50.
        self.layer.fly()                                                # 一直没翻回来过，直接点了飞
        self.until(lambda: self.layer.said)
        self.fly.assert_not_called()
        self.assertIn("离地的高度", self.layer.said[0])
        self.assertEqual(50., self.layer.line.route.clearance)

    def test_a_framed_plan_at_another_height_asks_first(self):
        """框好的一片排一遍要很久：高度改过直接点飞，先问要不要重新排，排好的是新高度，能飞。"""
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        self.task.config[self.HIGH] = 50.
        self.layer.fly()
        self.until(lambda: self.layer.ask == "old")
        self.fly.assert_not_called()
        self.assertIn("离地的高度", self.layer.words())
        self.layer.go()
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(50., self.layer.line.route.clearance)
        self.layer.fly()
        self.until(lambda: self.fly.called)

    def test_a_saved_line_is_worked_out_again(self):
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, "去山顶")
        self.task.config[self.HIGH] = 50.
        self.layer.show(self.layer.kept[0][0])
        self.until(lambda: self.layer.line is not None)
        self.assertEqual((50., "去山顶"), (self.layer.line.route.clearance, self.layer.line.name))
        self.assertIn("离地的高度", self.layer.said[0])

    def test_a_line_from_an_older_version_is_worked_out_again(self):
        """1.1.1 存的，看到几处会多报；高度没动过也要重新算，还要说清是旧版算的，不能赖用户改过什么。"""
        self.drawn((150, 512), (650, 512))
        kept, right = self.layer.save(self.layer.line, "去山顶"), self.layer.line.route.seen
        older(line_store.path_of(self.lines, kept), seen=[*right, "t3"])
        self.layer.reload()
        self.layer.show(self.layer.kept[0][0])
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(right, self.layer.line.route.seen)
        self.assertIn("旧版软件算的", self.layer.said[0])

    def test_a_framed_plan_from_an_older_version_asks_first(self):
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        older(line_store.path_of(self.lines, self.layer.save(self.layer.line, "一片")))
        self.layer.reload()
        self.layer.show(self.layer.kept[0][0])
        self.until(lambda: self.layer.ask == "old")
        self.assertIn("旧版软件算的", self.layer.words())
        self.layer.go()
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(15., self.layer.line.route.clearance)

    def test_without_terrain_the_height_changes_nothing(self):
        """没有地形数据，多高都按平面算：框好的一片不能因此没完没了地重排。"""
        self.options = dict(self.options, bare=True)
        self.task.config[self.HIGH] = 50.
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        opened = len(self.opened)
        self.layer.use("line")
        self.layer.use("box")
        self.assertIsNotNone(self.layer.line)
        self.assertEqual(opened, len(self.opened))


class FlyTests(LayerCase):
    def test_flying_saves_the_line_and_hands_it_over(self):
        route = self.drawn((150, 512), (650, 512))
        flown = []
        self.layer.flown.connect(lambda: flown.append(1))
        self.layer.fly()
        self.until(lambda: self.fly.called)
        path = Path(self.fly.call_args.args[0])
        self.assertTrue(path.is_absolute() and path.is_relative_to(self.lines))
        self.assertEqual([tuple(p) for p in route.blocks[0].points], [(p.x, p.y) for p in Route.load(path).waypoints])
        self.assertIn("马上开始", self.layer.said[0])
        self.assertEqual([1], flown)
        self.assertEqual([], line_store.lines(self.lines, "xysg")[0])

    def test_starting_is_not_claimed_forever(self):
        """框架第一次跑会问一句，他点了不要：fly_line 照样说成了。过几秒没跑起来，那句「马上开始」要收掉。"""
        self.drawn((150, 512), (650, 512))
        with patch.object(self.ui, "GO_MS", 80):
            self.layer.fly()
            self.until(lambda: self.layer.said is self.ui.GO)
            self.until(lambda: self.layer.said is None)
            self.fly.return_value = "risk"                       # 别的话不收：那是要他去做的事
            self.layer.fly()
            self.until(lambda: self.layer.said)
            self.rest(.2)
        self.assertIn("还没打勾", self.layer.said[0])

    def test_every_refusal_is_explained(self):
        self.drawn((150, 512), (650, 512))
        for refused, words, door in (("risk", "软件不会替你打", "risk"), ("hotkey", "停止键", "hotkey"), ("soon", "慢一点", ""), ("busy", "软件正忙着", ""),
                                     ("owner", "别的程序", ""), ("none", "还没准备好", "")):
            with self.subTest(refused):
                self.fly.reset_mock()
                self.fly.return_value = refused
                self.layer.fly()
                self.until(lambda: self.fly.called)
                self.assertIn(words, self.layer.said[0])
                self.assertEqual(door, self.layer.said[1])
        self.assertIs(False, self.task.config["我已了解键鼠模拟的封号风险"])      # 绝不替人打勾

    def test_an_unknown_answer_is_not_taken_for_a_start(self):
        self.drawn((150, 512), (650, 512))
        self.fly.return_value = "以后新加的"
        self.layer.fly()
        self.until(lambda: self.fly.called)
        self.assertNotIn("马上开始", self.layer.said[0])

    def test_the_map_is_checked_once_more_before_flying(self):
        """画好以后跑了一趟，学到首领领地更大了：不照旧的飞，重新算一条给人看，再点一次才飞。"""
        self.drawn((150, 512), (650, 512))
        self.options = dict(self.options, bosses=((400, 512, 60, "巨兽"),))
        self.layer.fly()
        self.until(lambda: self.layer.said)
        self.fly.assert_not_called()
        self.assertIn("变过", self.layer.said[0])
        self.assertTrue(any("巨兽" in spot.why for spot in self.layer.shown.spots))
        self.layer.fly()
        self.until(lambda: self.fly.called)
        self.assertGreater(len(Route.load(self.fly.call_args.args[0]).waypoints), 4)

    def test_the_ring_stays_unless_the_route_changed(self):
        """核对没问题就飞：图上圈着的那一处不动。重新算过的话，旧的圈对不上了，收掉。"""
        self.options = dict(self.options, bosses=((400, 512, 40, "巨兽"),))
        self.drawn((150, 512), (650, 512))
        self.layer.pick(self.layer.shown.spots[0])
        self.layer.fly()
        self.until(lambda: self.fly.called)
        self.assertIsNotNone(self.layer.picked)
        self.options = dict(self.options, bosses=((400, 512, 80, "巨兽"),))
        self.layer.fly()
        self.until(lambda: self.layer.said and "变过" in self.layer.said[0])
        self.assertIsNone(self.layer.picked)

    def test_a_framed_plan_that_no_longer_works_offers_a_new_one(self):
        self.frame((250, 450), (750, 700))
        self.until(lambda: self.layer.line is not None)
        self.options = dict(self.options, zones=((110, 100, 560, 900),))
        self.layer.fly()
        self.until(lambda: self.layer.ask == "old")
        self.fly.assert_not_called()
        self.assertIn("变过", self.layer.words())
        self.layer.go()
        self.until(lambda: self.layer.line is not None)
        self.assertTrue(line_store.still_flies(named(**self.options), self.layer.line.route))

    def test_drawing_on_calls_the_flight_off(self):
        """点了「飞这条」，核对还没完又动手接着画：不能画到一半突然飞起来。"""
        self.drawn((150, 512), (400, 512))
        gate, real = threading.Event(), self.open_map

        def slow(region, *how):
            gate.wait(10)
            return real(region, *how)
        with patch.object(line_route, "open_map", slow):
            self.layer.fly()
            self.assertTrue(self.layer.working)
            self.mouse("press", 420, 520)
            gate.set()
            self.rest()
            self.mouse("release", 600, 640)
            self.until(lambda: self.layer.line is not None)
        self.fly.assert_not_called()

    def test_nothing_is_touched_while_a_run_is_going(self):
        """正在跑的可能就是这个文件，换掉它后面几段就读不到了。"""
        self.drawn((150, 512), (650, 512))
        for name in ("enabled", "running"):
            with self.subTest(name), patch.object(self.task, name, True):
                self.assertIn("软件正忙着，先停下", self.layer.cannot())
                self.layer.fly()
                self.rest(.05)
        with patch.object(self.ui.actions, "waiting", return_value=True):
            self.assertIn("软件正忙着，先停下", self.layer.cannot())
        with patch.object(self.ui.actions, "counting", return_value=4):
            self.assertEqual("4 秒后开始，先别碰鼠标键盘", self.layer.cannot())
        self.assertEqual("", self.layer.cannot())
        self.fly.assert_not_called()
        self.assertFalse((self.lines / line_store.UNNAMED).exists())

    def test_the_offline_window_never_flies(self):
        self.drawn((150, 512), (650, 512))
        self.page._public_sketch = True
        self.assertIn("离线", self.layer.cannot())
        self.layer.fly()
        self.rest(.05)
        self.fly.assert_not_called()

    def test_a_line_that_could_not_be_written_is_not_flown(self):
        self.drawn((150, 512), (650, 512))
        with patch.object(line_store, "to_fly", side_effect=PermissionError("占着")):
            self.layer.fly()
            self.until(lambda: self.layer.said)
        self.assertIn("没存下来", self.layer.said[0])
        self.fly.assert_not_called()


class SavedTests(LayerCase):
    def saved(self, name="去山顶"):
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, name)
        return self.layer.kept[0][0]

    def test_saved_lines_are_listed_shown_and_flown(self):
        kept = self.saved()
        self.assertEqual("去山顶", kept.name)
        self.layer.undo(True)
        self.assertIsNone(self.layer.line)
        self.layer.show(kept)
        self.assertEqual(kept, self.layer.shown.line)         # 马上就画出来，不等核对
        self.assertIsNone(self.layer.line)
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(kept, self.layer.line)
        self.layer.fly()
        self.until(lambda: self.fly.called)
        self.assertEqual(line_store.path_of(self.lines, kept), Path(self.fly.call_args.args[0]))

    def test_an_outdated_line_is_worked_out_again(self):
        kept = self.saved()
        self.options = dict(self.options, zones=((300, 480, 340, 600),))
        self.layer.show(kept)
        self.until(lambda: self.layer.line is not None)
        self.assertNotEqual(kept.route, self.layer.line.route)
        self.assertEqual("去山顶", self.layer.line.name)
        self.assertIn("变过", self.layer.said[0])
        self.assertEqual([kept], line_store.lines(self.lines, "xysg")[0])      # 没去飞之前，存的那份不动
        self.layer.fly()
        self.until(lambda: self.fly.called)
        self.assertEqual([self.layer.line], line_store.lines(self.lines, "xysg")[0])
        self.assertEqual(self.layer.kept[0][0], self.layer.saved)               # 清单里选中的还是它

    def test_an_outdated_line_that_can_no_longer_fly_says_so(self):
        """重新算过、现在整条都飞不了：不能还叫他「没问题再点飞这条」。"""
        kept = self.saved()
        self.options = dict(self.options, zones=((140, 60, 960, 960),))
        self.layer.show(kept)
        self.until(lambda: self.layer.line is not None)
        self.assertFalse(self.layer.line.route.flyable)
        self.assertIn("飞不了了", self.layer.said[0])
        self.assertNotIn("再点", self.layer.said[0])
        self.assertEqual([kept], line_store.lines(self.lines, "xysg")[0])

    def test_the_draft_waits_behind_a_saved_line(self):
        kept = self.saved()
        self.drawn((650, 512), (700, 640))
        mine = self.layer.line
        self.layer.show(kept)
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(kept, self.layer.line)
        self.layer.show(None)
        self.until(lambda: self.layer.line is not None)
        self.assertEqual(mine, self.layer.line)
        self.layer.show(kept)
        self.canvas.edit_sketch(True)
        self.layer.wake()                                     # 又要画了：先回到自己画的那条
        self.assertIsNone(self.layer.saved)

    def test_rename_and_remove(self):
        kept = self.saved()
        self.layer.show(kept)
        self.layer.rename("新名字")
        self.assertEqual((["新名字"], "新名字"), ([each.name for each in self.layer.kept[0]], self.layer.saved.name))
        self.until(lambda: self.layer.line is not None)
        self.layer.remove()
        self.assertEqual(([], None), (self.layer.kept[0], self.layer.saved))
        self.assertEqual([], line_store.lines(self.lines, "xysg")[0])

    def test_changes_wait_until_the_run_is_over(self):
        """正在跑的就是这一条的话，删掉、改名会让后面几段读不到。"""
        kept = self.saved()
        self.layer.show(kept)
        self.task.enabled = True
        for change in (self.layer.remove, lambda: self.layer.rename("新名字"), lambda: self.layer.save(kept, "去山顶")):
            change()
            self.assertIn("软件正忙着，先停下", self.layer.said[0])
        self.assertEqual([kept], line_store.lines(self.lines, "xysg")[0])

    def test_trouble_with_the_file_is_said(self):
        kept = self.saved()
        self.layer.show(kept)
        for name, change in (("save", lambda: self.layer.save(kept, "又一条")), ("rename", lambda: self.layer.rename("新名字")), ("remove", self.layer.remove)):
            with self.subTest(name), patch.object(line_store, name, side_effect=PermissionError("占着")):
                self.layer.said = None
                change()
                self.assertIn("占着", self.layer.said[0])

    def test_each_map_lists_its_own(self):
        self.saved()
        self.canvas.region = "fls"
        self.layer.refresh()
        self.assertEqual([], self.layer.kept[0])
        self.canvas.region = "xysg"
        self.layer.refresh()
        self.assertEqual(1, len(self.layer.kept[0]))

    def test_a_saved_line_stays_on_its_own_map(self):
        kept = self.saved()
        self.layer.show(kept)
        self.canvas.region = "fls"
        self.layer.refresh()
        self.assertEqual((None, None, None), (self.layer.saved, self.layer.shown, self.layer.line))


class PictureTests(LayerCase):
    """画在图上的样子。底是黑的，逐点看颜色。"""

    def shot(self):
        from PySide6.QtGui import QImage, QPainter
        image = QImage(self.canvas.size(), QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        with QPainter(image) as painter:
            self.layer.paint(painter)
        return image

    def colour(self, image, x, y):
        """假地图上 (x, y) 米那里：蓝、橙、红、别的、没有。"""
        at = self.canvas._screen(*P(x, y))
        pixel = image.pixelColor(round(at.x()), round(at.y()))
        if pixel.alpha() < 40:
            return "没有"
        near = lambda name: max(abs(a - b) for a, b in zip(pixel.getRgb()[:3], self.ui.QColor(name).getRgb()[:3])) < 40
        return next((word for word, name in (("蓝", self.ui.ROUTE), ("橙", self.ui.OTHER), ("红", self.ui.BAD)) if near(name)), "别的")

    def test_the_route_stands_out_and_the_drawing_steps_back(self):
        self.canvas.zoom, self.canvas.center = .16, P(400, 440)
        self.draw((150, 512), (400, 330), (650, 512))
        before = self.shot()
        self.until(lambda: self.layer.line is not None)
        self.canvas.edit_sketch(False)
        self.drafts.strokes["xysg"] = [tuple((x, y + 400) for x, y in self.drafts.snapshot("xysg").points)]      # 挪开，两条分开看
        after = self.shot()
        thick = lambda image, dy: sum(image.pixelColor(round(self.canvas._screen(*P(275, 0)).x()), y).alpha() > 40
                                      for y in range(round(self.canvas._screen(*P(0, 421 + dy)).y()) - 14, round(self.canvas._screen(*P(0, 421 + dy)).y()) + 14))
        self.assertGreater(thick(after, 0), thick(before, 0))        # 算出来的比画的粗
        self.assertLess(thick(after, 50), thick(before, 0))          # 画的那条变细了
        self.assertGreater(thick(after, 50), 0)

    def test_changed_places_are_orange_and_numbered(self):
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.drawn((150, 512), (650, 512))
        self.canvas.edit_sketch(False)
        one, = self.layer.shown.spots
        self.assertEqual("1", one.mark)
        self.assertIn("首领「巨兽」", one.why)
        image = self.shot()
        self.assertEqual("蓝", self.colour(image, 190, 512))
        way = [p for p in self.layer.shown.ways if p[0] == 0]
        self.assertTrue(way)
        middle = way[0][1][len(way[0][1]) // 4]
        self.assertEqual("橙", self.colour(image, middle.x() * .125, middle.y() * .125))
        self.assertGreater(max(abs(p.y() * .125 - 512) for p in way[0][1]), 40)

    def test_teleports_are_marked_and_never_joined_up(self):
        self.options = WALL
        route = self.drawn((150, 512), (950, 512))
        self.canvas.edit_sketch(False)
        self.assertEqual(2, route.transfers)
        image = self.shot()
        end, start = route.blocks[0].points[-1], route.blocks[1].station.spot
        for share in (.3, .5, .7):                                   # 两块中间：只有淡淡的画线，没有飞行线
            x, y = (a + (b - a) * share for a, b in zip(end, start))
            self.assertNotIn(self.colour(image, x * .125, y * .125), ("蓝", "橙", "红"))
        at = self.canvas._screen(*start)
        self.assertNotEqual(0, image.pixelColor(round(at.x()) - 8, round(at.y())).alpha())
        self.assertEqual([b.station.spot for b in route.blocks], self.layer.shown.gates)

    def test_what_cannot_be_flown_is_red(self):
        self.options = dict(zones=((120, 60, 960, 960),))
        self.drawn((300, 512), (700, 512))
        self.canvas.edit_sketch(False)
        self.assertEqual(["!"], [spot.mark for spot in self.layer.shown.spots])
        image = self.shot()
        colours = {self.colour(image, x, 512) for x in range(320, 460, 3)}
        self.assertIn("红", colours)
        self.assertIn("别的", colours)                                # 是虚线，不光靠颜色分
        self.assertNotIn("蓝", colours)

    def test_marks_are_told_apart_by_shape_too(self):
        """红圈是「看过的地方」用来标还没看的刷新点的，这里一个红色的圆也不能有：飞不了的是三角，看不到的是灰的。"""
        from PySide6.QtGui import QImage, QPainter
        side, corner = {}, {}
        for mark in "1!×":
            image = QImage(24, 24, QImage.Format_ARGB32_Premultiplied)
            image.fill(0)
            with QPainter(image) as painter:
                self.ui._mark(painter, self.ui.QPointF(12, 12), mark)
            side[mark], corner[mark] = image.pixelColor(6, 17), image.pixelColor(5, 6).alpha() > 0
        self.assertEqual({"1": True, "!": False, "×": True}, corner)
        self.assertLess(side["×"].hsvSaturation(), 100)
        self.assertGreater(side["!"].hsvSaturation(), 150)

    def test_the_other_map_shows_nothing_of_it(self):
        self.drawn((150, 512), (650, 512))
        self.canvas.edit_sketch(False)
        self.canvas.region = "fls"                                   # 图已经换了，刷新还没轮到
        image = self.shot()
        self.assertFalse(np.frombuffer(image.constBits(), np.uint8).any())

    def test_a_block_that_goes_nowhere_breaks_nothing(self):
        """就停在落脚处、一步也不飞的一块画不出线，别的照画。"""
        route = self.drawn((150, 512), (650, 512))
        still = replace(route.blocks[0], points=(route.blocks[0].station.spot,))
        picture = self.ui._Picture(line_store.Line(replace(route, blocks=(still, *route.blocks))), {})
        self.assertEqual(2, len(picture.gates))
        self.assertEqual(len(self.layer.shown.ways), len(picture.ways))
        self.layer.shown = picture
        self.shot()

    def test_picking_a_place_rings_it(self):
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.drawn((150, 512), (650, 512))
        plain = self.shot()
        self.layer.pick(self.layer.shown.spots[0])
        self.assertNotEqual(plain, self.shot())
        self.drawn((650, 512), (700, 640))                           # 又画了一笔，圈跟着旧的一起收掉
        self.assertIsNone(self.layer.picked)

    def test_the_run_under_way_comes_first(self):
        """正在跑图时，图上要看清楚跑到哪了：算好的那条淡下去，记号和箭头都收起来。"""
        self.options = WALL
        route = self.drawn((150, 512), (950, 512))
        self.canvas.edit_sketch(False)
        line, gate = (self.canvas._screen(*p).toPoint() for p in (P(190, 512), route.blocks[1].station.spot))
        gate += self.ui.QPointF(-9, 0).toPoint()                     # 记号的左边，线不从这里过
        strong = self.shot()
        self.assertEqual([255, 255], [strong.pixelColor(p).alpha() for p in (line, gate)])
        self.running.append((1., 1.))
        weak = self.shot()
        self.assertEqual("别的", self.colour(weak, 190, 512))        # 和画的那条叠在一起，不再是醒目的蓝
        self.assertEqual(0, weak.pixelColor(gate).alpha())

    def test_the_frame_is_drawn_while_dragging(self):
        self.layer.use("box")
        self.canvas.edit_sketch(True)
        self.mouse("press", 300, 300)
        self.mouse("move", 500, 500)
        image = self.shot()
        self.assertNotEqual("没有", self.colour(image, 400, 300))
        self.assertNotEqual("没有", self.colour(image, 300, 400))
        self.mouse("release", 500, 500)

    def test_still_frames_and_short_drags_only_paste_the_picture(self):
        """跟着角色走、边画边看，一秒要重画好多次：没变就不从头画。挪来挪去贴出来的，和从头画的一样。"""
        self.options = WALL
        self.drawn((150, 512), (950, 512))
        self.canvas.edit_sketch(False)
        real, times = self.ui._route, []
        with patch.object(self.ui, "_route", lambda *args: (times.append(1), real(*args))):
            self.shot()
            times.clear()
            self.shot()
            self.mouse_drag(90, -60)
            moved = self.shot()
            self.assertEqual([], times)
            self.layer._seen = None
            fresh = self.shot()
            self.assertEqual([1], times)
            self.assertEqual(fresh, moved)
            for change in (lambda: self.mouse_drag(230, 0), lambda: setattr(self.canvas, "zoom", .1), lambda: self.layer.pick(self.layer.shown.spots[0]), lambda: self.canvas.setFixedSize(600, 500)):
                times.clear()
                change()                                             # 拖出留的那一圈、缩放、点了清单、窗口变大小：都要重画
                self.shot()
                self.assertEqual([1], times)

    def mouse_drag(self, dx, dy):
        x, y = self.canvas.center
        self.canvas.center = x - dx / self.canvas.zoom, y - dy / self.canvas.zoom

    def test_a_saved_line_shows_its_own_drawing(self):
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, "去山顶")
        self.layer.undo(True)
        self.drawn((200, 800), (600, 800))
        self.canvas.edit_sketch(False)
        self.assertNotEqual("没有", self.colour(self.shot(), 400, 800))
        self.layer.show(self.layer.kept[0][0])
        image = self.shot()
        self.assertEqual(("没有", "蓝"), (self.colour(image, 400, 800), self.colour(image, 300, 512)))


class PanelTests(LayerCase):
    def setUp(self):
        super().setUp()
        self.panel = self.ui.LinePanel(self.layer)
        self.panel.setFixedSize(276, 560)
        self.page.layout().addWidget(self.panel)
        self.bar = self.ui.LineBar(self.layer)
        self.page.layout().addWidget(self.bar)
        self.app.processEvents()

    def rows(self, which="spots"):
        shown = getattr(self.panel, which)
        return [shown.item(i).text() for i in range(shown.count())]

    def dialog(self):
        found = [d for d in self.page.findChildren(self.ui.Dialog) if d.isVisible()]
        self.assertEqual(1, len(found))
        edit = found[0].findChild(self.ui.QLineEdit)
        return found[0], edit

    def said(self, dialog):
        return "\n".join(label.text() for label in dialog.findChildren(self.ui.Label) if label.isVisibleTo(dialog))

    def test_before_anything_is_drawn(self):
        self.assertIn("还没画线", self.panel.head.text())
        self.assertIn("松手", self.panel.note.text())
        for button in (self.panel.fly, self.panel.keep, self.panel.undo, self.panel.clear):
            self.assertFalse(button.isEnabled())
        self.assertFalse(self.panel.spots.isVisible())

    def test_the_answer_in_one_sentence_and_every_change_with_its_reason(self):
        self.options = dict(targets=SPOTS, bosses=((400, 512, 40, "巨兽"),))
        self.drawn((150, 512), (650, 512))
        self.assertEqual(self.layer.words(), self.panel.head.text())
        self.assertIn("用时是估的", self.panel.note.text())
        self.assertFalse(self.panel.warn.isVisible())
        self.assertEqual(1, len(self.rows()))
        self.assertIn("首领「巨兽」的领地，绕开", self.rows()[0])
        self.assertTrue(all(b.isEnabled() for b in (self.panel.fly, self.panel.keep, self.panel.undo, self.panel.clear)))
        self.assertEqual("会动鼠标键盘", self.panel.tag.text())
        self.assertTrue(self.panel.tag.isVisible())
        picked = []
        self.panel.picked.connect(picked.append)
        self.panel.spots.itemClicked.emit(self.panel.spots.item(0))
        self.panel.spots.itemActivated.emit(self.panel.spots.item(0))
        self.assertEqual([self.layer.shown.spots[0]] * 2, picked)
        self.assertTrue(self.bar.sum.text().startswith("能飞，约"))
        self.assertLess(len(self.bar.sum.text()), 25)

    def test_long_reasons_are_never_cut_off(self):
        """第一次出来的时候也不能切：那时清单还藏着，它自己的宽度不作数。"""
        self.options = dict(bosses=((400, 512, 40, "名字特别特别长" * 6),), stations=((100, 900),))
        self.drawn((150, 512), (650, 512))
        spots = self.panel.spots
        self.assertEqual(2, spots.count())
        for i in range(spots.count()):
            item = spots.item(i)
            need = spots.fontMetrics().boundingRect(self.ui.QRect(0, 0, spots.viewport().width() - 34, 9999), self.ui.Qt.TextWordWrap, item.text()).height()
            self.assertGreaterEqual(spots.visualItemRect(item).height(), need)
        self.assertGreater(spots.visualItemRect(spots.item(1)).height(), 3 * spots.fontMetrics().height())

    def test_flying_high_is_named_as_a_reason(self):
        """飞得高，框里看不到的就多。只说「在山洞里」「离得太远」，他不知道把高度调低就行。"""
        open_air = patch("src.kibo.line_route.walled_off", return_value=False)      # 图是编的，不能拿真图的空气墙去量
        open_air.start()
        self.addCleanup(open_air.stop)
        self.options = dict(targets=((420, 512), (430, 512, 10.)))      # 后一个在洞里，怎么飞都看不到
        for high, told in ((15., False), (60., True)):
            with self.subTest(high):
                self.task.config["贴地离地高度(米)"] = high
                self.frame((250, 450), (750, 700))
                self.until(lambda: self.layer.line is not None and self.layer.line.route.clearance == high)
                self.assertTrue(self.layer.line.route.missed)
                self.assertEqual(told, "离地 60 米" in self.panel.note.text())
        self.options = dict(targets=((420, 512),))
        self.frame((250, 460), (750, 700))
        self.until(lambda: self.layer.line is not None and not self.layer.line.route.missed)
        self.assertNotIn("离地 60 米", self.panel.note.text(), "全看得到就不提")

    def test_without_terrain_data_it_warns(self):
        self.options = dict(bare=True)
        self.drawn((150, 512), (650, 512))
        self.assertTrue(self.panel.warn.isVisible())
        for words in ("没有地形数据", "撞山", "更不准"):
            self.assertIn(words, self.panel.warn.text())

    def test_smoothing_is_mentioned_but_not_numbered(self):
        dice = __import__("random").Random(3)
        self.drafts.commit("xysg", [P(x, 512 + dice.uniform(-9, 9)) for x in range(150, 700, 4)])
        self.layer.wake()
        self.layer.sketched()
        self.until(lambda: self.layer.line is not None)
        self.assertIn("手抖", self.panel.note.text())
        self.assertEqual([], self.rows())

    def test_a_run_greys_the_button_and_says_why(self):
        self.drawn((150, 512), (650, 512))
        self.task.enabled = True
        self.panel.look()
        self.assertFalse(self.panel.fly.isEnabled())
        self.assertIn("软件正忙着，先停下", self.panel.said.text())
        self.assertTrue(self.panel.said.isVisible())
        self.task.enabled = False
        self.panel.look()
        self.assertTrue(self.panel.fly.isEnabled())
        self.assertFalse(self.panel.said.isVisible())

    def test_it_only_looks_while_open(self):
        self.assertTrue(self.panel.timer.isActive())
        self.assertEqual(1000, self.panel.timer.interval())
        self.panel.hide()
        self.assertFalse(self.panel.timer.isActive())

    def test_the_risk_door_leads_to_the_box_and_never_ticks_it(self):
        self.fly.return_value = "risk"
        self.drawn((150, 512), (650, 512))
        self.panel.fly.clicked.emit()
        self.until(lambda: self.fly.called)
        self.assertIn("软件不会替你打", self.panel.said.text())
        self.assertEqual("去首页打勾", self.panel.door.text())
        shell = NS(do=Mock(), open_main=Mock())
        self.page._kibo_shell = shell
        with patch.object(self.page, "isActiveWindow", lambda: True):
            self.panel.door.clicked.emit()
        shell.open_main.assert_not_called()
        self.assertEqual("show_risk", shell.do.call_args.args[0].do)
        self.fly.return_value = "hotkey"
        self.fly.reset_mock()
        self.panel.fly.clicked.emit()
        self.until(lambda: self.fly.called)
        with patch.object(self.page, "isActiveWindow", lambda: False):      # 地图在外面的小窗里：主窗口要先亮出来，不然点了像没反应
            self.panel.door.clicked.emit()
        shell.open_main.assert_called_once_with()
        self.assertEqual("pick_hotkey", shell.do.call_args.args[0].do)
        self.assertIs(False, self.task.config["我已了解键鼠模拟的封号风险"])

    def test_the_old_look_has_the_same_doors(self):
        from PySide6.QtWidgets import QCheckBox, QWidget
        HomeTab = type("HomeTab", (QWidget,), {})
        home = HomeTab()
        home.agree = QCheckBox(home)
        self.addCleanup(home.deleteLater)
        self.page._pages, self.page.switch_to, self.page.goto_global_config = {"home": home}, Mock(), Mock()
        self.layer.said = "没打勾", "risk"
        self.panel.refresh()
        self.panel.door.clicked.emit()
        self.page.switch_to.assert_called_once_with(home)
        self.assertFalse(home.agree.isChecked())
        self.layer.said = "没停止键", "hotkey"
        self.panel.refresh()
        self.panel.door.clicked.emit()
        self.page.goto_global_config.assert_called_once_with("Start/Stop")

    def test_naming_a_line(self):
        self.drawn((150, 512), (650, 512))
        self.panel.keep.clicked.emit()
        dialog, edit = self.dialog()
        self.assertEqual("传送点1出发", edit.text())             # 先给一个名字，懒得起的直接点就行
        edit.setText("a/b")
        dialog.ok_button.clicked.emit()
        self.assertTrue(dialog.isVisible())
        self.assertIn("存不了", self.said(dialog))
        edit.setText("  去山顶 ")
        dialog.ok_button.clicked.emit()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(["去山顶"], [each.name for each in self.layer.kept[0]])
        self.assertIn("存下来的 1 条", self.panel.which[1].text())
        self.assertIn("去山顶", self.rows("saved")[0])

    def test_the_same_name_asks_before_replacing(self):
        self.drawn((150, 512), (400, 512))
        self.layer.save(self.layer.line, "去山顶")
        first = self.layer.kept[0][0]
        self.drawn((400, 512), (650, 512))
        self.panel.keep.clicked.emit()
        dialog, edit = self.dialog()
        self.assertEqual("传送点1出发", edit.text())
        edit.setText("去山顶")
        dialog.ok_button.clicked.emit()
        self.assertTrue(dialog.isVisible())
        self.assertIn("已经有一条叫「去山顶」的", self.said(dialog))
        self.assertEqual("换掉它", dialog.ok_button.text())
        self.assertEqual([first], line_store.lines(self.lines, "xysg")[0])
        edit.setText("去山顶二")                                 # 改个名字：不用再问，按钮也变回来
        self.assertNotEqual("换掉它", dialog.ok_button.text())
        edit.setText("去山顶")
        dialog.ok_button.clicked.emit()
        self.assertTrue(dialog.isVisible())
        dialog.ok_button.clicked.emit()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(1, len(self.layer.kept[0]))
        self.assertGreater(self.layer.kept[0][0].route.metres, first.route.metres + 100)

    def test_saved_ones_can_be_opened_renamed_and_removed(self):
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, "去山顶")
        self.panel.which[1].clicked.emit()
        self.assertTrue(self.panel.saved.isVisible())
        chosen = []
        self.panel.chosen.connect(chosen.append)
        self.panel.saved.itemClicked.emit(self.panel.saved.item(0))
        self.assertEqual(self.layer.kept[0], chosen)
        self.layer.show(chosen[0])
        self.assertIn("「去山顶」", self.panel.head.text())
        self.assertFalse(self.panel.keep.isVisible() or self.panel.undo.isVisible())
        self.assertTrue(self.panel.rename.isVisible() and self.panel.remove.isVisible() and self.panel.back.isVisible())
        self.assertTrue(self.panel.saved.isVisible())             # 正翻着列表，别自己跳走
        self.panel.rename.clicked.emit()
        dialog, edit = self.dialog()
        self.assertEqual("去山顶", edit.text())
        edit.setText("去山脚")
        dialog.ok_button.clicked.emit()
        self.assertIn("「去山脚」", self.panel.head.text())
        with patch.object(self.ui.QMessageBox, "question", return_value=self.ui.QMessageBox.No) as ask:
            self.panel.remove.clicked.emit()
            self.assertIn("去山脚", ask.call_args.args[2])
            self.assertEqual(1, len(self.layer.kept[0]))
            ask.return_value = self.ui.QMessageBox.Yes
            self.panel.remove.clicked.emit()
        self.assertEqual([], self.layer.kept[0])
        self.assertTrue(self.panel.keep.isVisible())
        self.assertEqual(self.drafts.snapshot("xysg").points, self.layer._key[2])      # 回到自己画的那条

    def test_back_to_my_own_line(self):
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, "去山顶")
        self.layer.show(self.layer.kept[0][0])
        self.panel.back.clicked.emit()
        self.assertIsNone(self.layer.saved)

    def test_broken_files_are_mentioned(self):
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, "好的")
        (self.lines / "xysg" / "坏的.json").write_text("坏", encoding="utf-8")
        self.layer.reload()
        self.assertEqual(1, len(self.rows("saved")))
        self.panel.which[1].clicked.emit()
        self.assertTrue(self.panel.broken.isVisible())
        self.assertIn("1 个文件读不出来", self.panel.broken.text())

    def test_the_frame_shows_progress_and_a_way_out(self):
        def slow(world, targets, **more):
            more["progress"](.4, "排路线：目前约 12 分钟")
            while not more["stopped"]():
                time.sleep(.002)
            raise line_route.Cancelled("已取消")
        with patch.object(line_route, "over_targets", slow):
            self.frame((250, 450), (750, 700))
            self.until(lambda: "40%" in self.panel.head.text())
            self.assertTrue(self.panel.halt.isVisible())
            self.assertFalse(self.panel.fly.isEnabled())
            self.panel.halt.clicked.emit()
        self.assertFalse(self.panel.halt.isVisible())
        self.assertTrue(self.panel.go.isVisible())
        self.assertEqual("重新排", self.panel.go.text())
        self.panel.go.clicked.emit()
        self.until(lambda: self.layer.line is not None)
        self.assertFalse(self.panel.go.isVisible())
        self.assertTrue(self.panel.fly.isEnabled())

    def test_the_two_ways_of_drawing(self):
        asked = []
        self.panel.drawing.connect(asked.append)
        self.panel.tools["box"].clicked.emit()
        self.panel.tools["line"].clicked.emit()
        self.assertEqual(["box", "line"], asked)
        self.layer.use("box")
        self.canvas.edit_sketch(True)
        self.layer.wake()
        self.assertEqual((False, True), (self.panel.tools["line"].isChecked(), self.panel.tools["box"].isChecked()))
        self.canvas.edit_sketch(False)
        self.layer.refresh()
        self.assertFalse(self.panel.tools["box"].isChecked())

    def test_undo_and_clear_go_to_the_page(self):
        asked = []
        self.panel.undone.connect(asked.append)
        self.drawn((150, 512), (650, 512))
        self.panel.undo.clicked.emit()
        self.panel.clear.clicked.emit()
        self.assertEqual([False, True], asked)

    def test_a_short_window_scrolls_instead_of_growing(self):
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.drawn((150, 512), (650, 512))
        self.panel.setFixedSize(276, 180)
        self.app.processEvents()
        self.assertLessEqual(self.panel.minimumSizeHint().height(), 180)
        self.assertGreater(self.panel.verticalScrollBar().maximum(), 0)
        self.assertEqual(0, self.panel.horizontalScrollBar().maximum())

    def test_hidden_panel_does_no_work(self):
        self.panel.hide()
        with patch.object(self.panel.head, "setText") as write:
            self.drawn((150, 512), (650, 512))
        write.assert_not_called()
        self.panel.show()
        self.assertEqual(self.layer.words(), self.panel.head.text())

    def test_the_line_under_the_map_stays_short(self):
        """图下面地方窄：长的一句在右边写全，这里只说一半，叫他点开。"""
        self.drawn((150, 512), (650, 512))
        self.layer.failed = True
        self.assertIn("点开", self.layer.short())
        self.layer.failed, self.layer._minutes = False, 25.
        for ask in ("empty", "long", "stopped", "old"):
            self.layer.ask = ask
            self.assertLessEqual(len(self.layer.short()), 24)
            self.assertLessEqual(len(self.layer.short()), len(self.layer.words()))

    def test_a_long_name_does_not_stretch_anything(self):
        """名字最长四十个字，中间可能没有能断开的地方：右边一页、图下面那一条都不能被它撑宽。"""
        self.drawn((150, 512), (650, 512))
        self.layer.show(self.layer.save(self.layer.line, "W" * 40))
        for late in (False, True):
            self.layer._late = late
            self.layer.shown = None if late else self.layer.shown
            self.panel.refresh()
            self.bar.refresh()
            self.app.processEvents()
            self.assertLessEqual(self.panel.widget().minimumSizeHint().width(), self.panel.viewport().width())
            self.assertIn("「WW", self.panel.head.text())
            self.assertNotIn("W", self.bar.sum.text())

    def test_coming_back_from_the_home_page_drops_the_old_reminder(self):
        self.layer.said = "没打勾", "risk"
        self.panel.hide()
        self.panel.show()
        self.assertFalse(self.panel.said.isVisible() or self.panel.door.isVisible())

    def test_words_are_plain(self):
        """用户看得到的字里没有行话、没有坐标。"""
        self.options = dict(targets=SPOTS, bosses=((400, 512, 40, "巨兽"),))
        self.drawn((150, 512), (650, 512))
        texts = [self.panel.head.text(), self.panel.note.text(), self.bar.sum.text(), *self.rows(), *[text for text, _ in self.ui.REFUSED.values()]]
        for word in ("扫", "登记点", "航点", "像素", "坐标", "子会话", "回放", "网格", "标定", "净空", "JSON", "json", "None"):
            self.assertFalse([text for text in texts if word in text], word)


if __name__ == "__main__":
    unittest.main()
