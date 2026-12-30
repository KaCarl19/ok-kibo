"""3D 地图：镜头、线、块怎么垫、界面什么时候要新的一张。显卡是假的；最后一组有显卡、有小包才跑，用一小块编的地。"""
import math
import os
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import game_data, live_height, map3d_data
from src.ui import map3d_gl, map3d_scene as s3

SIDE = 200


def land(high=10.):
    ground = np.full((SIDE, SIDE), round(high / game_data.UNIT_M), np.int16)
    grid = game_data.Grid(-100., -100., 1., ground)
    return game_data.RegionData("xysg", "1", (0., 0.), 200., grid, grid, np.zeros((SIDE, SIDE), np.uint8), None, None)


def camera(**kw):
    return s3.Camera(**{**dict(target=(0., 10., 0.), metres=.1, yaw=0., pitch=45., size=(800, 600)), **kw})


class CameraTests(unittest.TestCase):
    def test_same_way_up_as_the_flat_map(self):
        middle, east, north = camera().project([(0, 10, 0), (5, 10, 0), (0, 10, 5)])
        self.assertTrue(np.allclose(middle[:2], (400, 300)))
        self.assertGreater(east[0], 440)                      # 东在右边，左右没有反
        self.assertLess(north[1], 290)                        # 北在上边
        self.assertGreater(camera(yaw=90.).project([(0, 10, -5)])[0, 0], 440)      # 朝东看，南在右边

    def test_one_metre_is_as_long_as_it_says(self):
        a, b = camera(pitch=88.).project([(0, 10, 0), (1, 10, 0)])
        self.assertAlmostEqual(b[0] - a[0], 10., delta=.1)

    def test_plane_undoes_project(self):
        for yaw, pitch in ((0, 45), (130, 20), (250, 80)):
            eye = camera(yaw=yaw, pitch=pitch)
            x, y, _ = eye.project([(7, 10, -4)])[0]
            self.assertTrue(np.allclose(eye.plane(x, y, 10.), (7, -4), atol=1e-6))
            self.assertTrue(np.allclose(eye.eye + eye.ray(x, y) * eye.project([(7, 10, -4)])[0, 2], (7, 10, -4)))

    def test_behind_the_camera_is_nowhere(self):
        eye = camera()
        self.assertTrue(np.isnan(eye.project([eye.eye - eye.axes[2] * 5])[0, 0]))

    def test_shader_rays_match(self):
        eye = camera(yaw=33., pitch=50.)
        for x, y in ((0, 0), (800, 600), (123, 456)):
            self.assertTrue(np.allclose(np.array([x / 400 - 1, y / 300 - 1, 1]) @ eye.rays, eye.ray(x, y)))

    def test_lifts_over_a_mountain(self):
        data = land()
        self.assertEqual(s3.Relief(data).clear(camera(pitch=20.)).pitch, 20.)
        data.surface.values[60:80, :] = round(45 / game_data.UNIT_M)               # 南边一道墙，镜头在它后头
        tilted = s3.Relief(data).clear(camera(pitch=20.))
        self.assertGreater(tilted.pitch, 40.)
        self.assertEqual(tilted.target, (0., 10., 0.))


class LineTests(unittest.TestCase):
    def test_breaks_and_curtain(self):
        line = s3.polyline([(0, 20, 0), (5, 20, 0), (90, 20, 0), (95, 20, 0)], "#FFFFFF", breaks=[False, True, False], ground=[10, 10, 10, 30])
        self.assertEqual(len(line.rows), 2)
        self.assertEqual(line.wall.shape, (12, 7))
        self.assertEqual((line.wall[:, 1].min(), line.wall[:, 1].max()), (10., 20.))   # 地面比人高的那一处，帘子不往上翻
        self.assertIsNone(s3.polyline([(0, 0, 0)], "#FFFFFF"))
        self.assertIsNone(s3.polyline([(1, 1, 1), (1, 1, 1)], "#FFFFFF"))

    def test_drape_follows_the_ground_over_a_hole(self):
        data = land()
        data.surface.values[100, 105] = game_data.NODATA
        data.surface.values[:, 120:] = round(30 / game_data.UNIT_M)
        line = s3.drape(data, [data.pixel(0, .5), data.pixel(40, .5)])
        self.assertAlmostEqual(line[0, 1], 10 + s3.DRAPE_M[1], places=3)
        self.assertAlmostEqual(line[-1, 1], 30 + s3.DRAPE_M[1], places=3)
        self.assertFalse(np.isnan(line).any())
        self.assertEqual(len(s3.drape(data, [])), 0)

    def test_seen_and_pick(self):
        eye = camera()
        depth = np.full((150, 200), eye.distance, np.float32)
        depth[:, 150:] = eye.far
        frame = s3.Frame(None, depth, s3.Scene(eye), True)
        _, behind = frame.seen([(0, 10, 0), (0, -10, 20), (500, 10, 0)])
        self.assertEqual(behind[0], 0.)
        self.assertGreater(behind[1], 10.)
        self.assertTrue(math.isinf(behind[2]))
        self.assertTrue(np.allclose(frame.pick(400, 300), (0, 10, 0), atol=1e-6))
        self.assertIsNone(frame.pick(700, 300))               # 天上
        self.assertIsNone(frame.pick(900, 300))


class CoverTests(unittest.TestCase):
    def test_coarse_one_stands_in_and_nothing_is_drawn_twice(self):
        wanted = [(1, 0, 0), (1, 1, 0), (2, 1, 0)]
        self.assertEqual(map3d_gl.cover(wanted, {*wanted}), (wanted, []))
        show, missing = map3d_gl.cover(wanted, {(1, 0, 0), (2, 1, 0), (3, 0, 0)})
        self.assertEqual((show, missing), ([(3, 0, 0)], [(1, 1, 0)]))
        show, _ = map3d_gl.cover(wanted, {(1, 0, 0), (2, 0, 0), (2, 1, 0)})
        self.assertEqual(sorted(show), [(2, 0, 0), (2, 1, 0)])

    def test_finer_ones_stand_in_when_zooming_out(self):
        show, missing = map3d_gl.cover([(1, 0, 0)], {(0, 0, 0), (0, 1, 1), (0, 5, 5)})
        self.assertEqual((sorted(show), missing), ([(0, 0, 0), (0, 1, 1)], [(1, 0, 0)]))


class FakeRenderer:
    """不碰显卡：要一张就马上给一张平地。"""
    made = []

    def __init__(self, region, texture, ready):
        self.region, self.ready, self.asked, self.closed = region, ready, [], False
        self.world, self.relief = NS(data=land()), s3.Relief(land())
        self.failed, self.empty, self.frame, self.floors = False, False, None, (None, [])
        FakeRenderer.made.append(self)

    def ask(self, scene):
        self.asked.append(scene)
        w, h = scene.camera.size
        depth = np.full(((h + 3) // 4, (w + 3) // 4), scene.camera.distance, np.float32)
        self.frame = s3.Frame(np.zeros((h, w, 4), np.uint8), depth, scene, True)
        self.ready()

    def close(self):
        self.closed = True


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        from pathlib import Path
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from src.ui import MapTab, map3d_view
        self.app, self.view3d = QApplication.instance() or QApplication([]), map3d_view
        FakeRenderer.made, self.route, self.running = [], (), False
        self.enterContext(patch.object(MapTab, "MAP_FILE", Path("没有")))
        self.enterContext(patch.object(map3d_view, "usable", lambda region: region == "xysg"))
        self.enterContext(patch.object(map3d_gl, "Renderer", FakeRenderer))
        self.at = NS(fix=False, region=None, x=0, y=0, heading=None)
        self.live = live_height.LiveHeight(clock=lambda: 0.)
        self.marks = NS(version=1, marks=lambda region: [], likely=lambda region: [])
        service = NS(maps={"xysg": NS(display={2: "底图"}), "fls": NS(display={2: "底图"})}, loading="", status="", state=lambda: self.at, kibo_marks=self.marks, marks_version=1,
                     route_snapshot=lambda region: dict(route=self.route, target_index=1 if self.route else None, events=[], mountains=(), progress="", running=self.running), no_go=lambda region: [],
                     special_kibo_at=0, clock=time.time, height=self.live)
        self.canvas = MapTab.MapCanvas(service, lambda: False)
        self.enterContext(patch.object(self.canvas, "_paint_map", lambda painter: None))
        self.canvas.region, self.canvas.zoom, self.canvas.follow = "xysg", .05, False
        self.canvas.resize(800, 600)
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.canvas.deleteLater)
        self.addCleanup(self.canvas.dispose)
        self.canvas.show()
        self.canvas.set_relief(True)
        self.settle()
        self.draw = FakeRenderer.made[-1]

    def settle(self):
        for _ in range(12):
            self.app.processEvents()
            time.sleep(.01)

    def mouse(self, kind, x, y, button=None):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        button = button or Qt.LeftButton
        event = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove, "release": QEvent.MouseButtonRelease}[kind]
        self.app.sendEvent(self.canvas.relief, QMouseEvent(event, QPointF(x, y), QPointF(x, y), Qt.NoButton if kind == "move" else button,
                                                           Qt.NoButton if kind == "release" else button, Qt.NoModifier))

    def fly(self, z=35.):
        px = land().pixel(0, 0)
        self.at = NS(fix=True, region="xysg", x=px[0], y=px[1], heading=0.)
        s = np.arange(0., 401., 2.)
        terrain = NS(scale=land().scale, ahead=lambda path, reach: NS(s=s, surface=np.full(len(s), 10.), need=np.full(len(s), 30.)))
        self.live.put(live_height.Flight("xysg", *px, z, 10., 2., (px, (px[0] + 4000, px[1])), terrain, 0.))

    def test_nothing_changes_nothing_is_drawn(self):
        first = len(self.draw.asked)
        self.assertEqual(first, 1)
        self.at = NS(fix=True, region="xysg", x=4096, y=4096, heading=0.)
        self.canvas.on_frame()
        self.settle()
        with patch.object(self.view3d.Map3DView, "update") as paint:
            for _ in range(20):
                self.canvas.on_frame()                        # 人站着不动，定位一直在来
            self.settle()
            paint.assert_not_called()
            self.canvas.update()                              # 开关图层、插针这些照样重画
            paint.assert_called()
        self.assertEqual(len(self.draw.asked), first)
        self.assertFalse(self.canvas.relief._timer.isActive())

    def test_hidden_asks_for_nothing(self):
        first = len(self.draw.asked)
        self.canvas.set_relief(False)
        self.canvas.center = 1000., 1000.
        self.canvas.relief.sync()
        self.settle()
        self.assertEqual(len(self.draw.asked), first)
        self.assertFalse(self.draw.closed)                    # 刚收起来先留着
        self.canvas.relief._let_go()
        self.assertTrue(self.draw.closed)

    def test_drag_keeps_the_spot_under_the_mouse(self):
        from PySide6.QtCore import Qt
        view = self.canvas.relief
        eye = view._asked.camera
        before = eye.plane(300, 400, eye.target[1])
        self.mouse("press", 300, 400)
        self.mouse("move", 420, 330)
        self.settle()
        now = view._asked.camera
        self.assertTrue(np.allclose(now.plane(420, 330, now.target[1]), before, atol=.5))
        self.assertFalse(self.canvas.follow)
        self.mouse("release", 420, 330)
        yaw, pitch = view.yaw, view.pitch
        self.mouse("press", 300, 300, Qt.RightButton)
        self.mouse("move", 400, 320, Qt.RightButton)
        self.assertNotEqual((view.yaw, view.pitch), (yaw, pitch))
        self.mouse("release", 400, 320, Qt.RightButton)

    def test_tap_picks_the_same_place_as_the_flat_map(self):
        go = self.canvas.go = Mock(goal=None, up=None)
        go.isVisible.return_value = False
        self.mouse("press", 400, 300)
        self.mouse("release", 400, 300)
        region, x, y, point = go.pick.call_args.args
        self.assertEqual((region, point), ("xysg", None))
        self.assertTrue(np.allclose((x, y), self.canvas.center, atol=30))
        go.pick.reset_mock()
        self.mouse("press", 400, 300)
        self.mouse("move", 460, 300)
        self.mouse("release", 460, 300)
        go.pick.assert_not_called()                           # 拖过的不算点

    def test_layers_of_the_flat_map_find_their_place(self):
        spot = self.canvas._screen(*self.canvas.center)
        self.assertTrue(np.allclose((spot.x(), spot.y()), (400, 300), atol=1))
        self.canvas.set_relief(False)
        self.assertTrue(np.allclose((self.canvas._screen(*self.canvas.center).x()), 400, atol=1))

    def test_go_there_works_here_but_not_on_the_old_one(self):
        from src.ui.go_layer import GoBar
        bar = GoBar(self.canvas)
        self.assertTrue(bar.readable())
        self.canvas._drop_3d()
        self.assertFalse(bar.readable())

    def test_height_is_shown_only_when_the_software_knows_it(self):
        view = self.canvas.relief
        self.at = NS(fix=True, region="xysg", x=4096, y=4096, heading=0.)
        words = []
        with patch.object(type(view), "_pill", lambda self, painter, text, *args, **kw: words.append(text)):
            self.canvas.update()
            view.grab()
            self.assertIn(self.view3d.NO_HEIGHT, words)
            self.assertFalse(any("离地" in one for one in words))
            words.clear()
            self.running = True                               # 任务在跑，只是这会儿没有高度：不能还说「自动飞的时候才有」
            self.canvas.on_frame()
            view.grab()
            self.assertIn(self.view3d.LOST_HEIGHT, words)
            words.clear()
            self.fly()
            self.canvas.follow = True
            self.canvas.on_frame()
            self.settle()
            view.grab()
        self.assertIn("离地 25 米", words)
        self.assertNotIn(self.view3d.NO_HEIGHT, words)
        self.assertFalse(view._strip_box.isEmpty())
        scene = view._asked
        self.assertEqual(scene.level[1], 35.)
        self.assertAlmostEqual(scene.camera.target[1], 35., delta=.5)     # 跟着人，看的是人，不是脚下
        self.assertTrue(scene.lines)

    def test_line_colours_change_at_the_marks(self):
        self.assertEqual(np.searchsorted(self.view3d.HEIGHTS, [-1, 9.9, 10, 39, 80, 500], side="right").tolist(), [0, 0, 1, 2, 4, 4])

    def test_next_stop_sits_on_the_line_and_the_rest_joins_it(self):
        view, px = self.canvas.relief, land().pixel(0, 0)
        self.route = (px, (px[0] + 1000, px[1]), (px[0] + 4000, px[1]), (px[0] + 4000, px[1] + 4000))
        self.fly()
        self.canvas.follow = True
        self.canvas.on_frame()
        self.settle()
        view.grab()
        low = view.screen(*self.route[1])
        self.assertLess(view._next.y(), low.y() - 1)          # 圈在空中的线上，不在地上
        self.assertAlmostEqual(view._next.x(), low.x(), delta=4)      # 高的离镜头近，偏一点点
        later = view._lines[-1].rows
        self.assertTrue(np.allclose(later["a"][0], view._air[-1, :3], atol=.1))        # 后面那段从空中那段的头上接着画
        self.assertAlmostEqual(float(later["b"][-1, 1]), 10 + s3.DRAPE_M[1], delta=.1)
        self.assertFalse(view._ahead_left)            # 往右飞，字写在左边

    def test_small_window_folds_the_card(self):
        view = self.canvas.relief
        self.fly()
        self.canvas.on_frame()
        self.settle()
        view.grab()
        self.assertGreater(view._strip_box.height(), 100)
        self.mouse("press", *view._strip_box.center().toTuple())
        view.grab()
        self.assertLess(view._strip_box.height(), 40)         # 点一下收起
        view._strip_open = None
        self.canvas.resize(700, 460)
        self.settle()
        view.grab()
        self.assertLess(view._strip_box.height(), 40)
        self.mouse("press", *view._strip_box.center().toTuple())
        view.grab()
        self.assertGreater(view._strip_box.height(), 100)

    def test_hidden_player_is_said_so(self):
        view, words = self.canvas.relief, []
        self.at = NS(fix=True, region="xysg", x=4096, y=4096, heading=0.)
        self.canvas.center = 4096., 4096.
        self.canvas.update()
        self.settle()
        with patch.object(type(view), "_pill", lambda self, painter, text, *args, **kw: words.append(text)):
            view.grab()
            self.assertFalse(any("可能在" in one for one in words))
            view._frame.depth[:] -= 40
            view.grab()
            self.assertIn("人可能在这后面", words)
            view._below = [(2., 5.)]
            view.grab()
        self.assertIn("人可能在里面，点「看里面」", words)
        self.assertTrue(view._covered)

    def test_other_screen_scale_draws_again(self):
        from PySide6.QtCore import QEvent
        view = self.canvas.relief
        with patch.object(view, "devicePixelRatioF", lambda: 1.5):
            self.app.sendEvent(view, QEvent(QEvent.DevicePixelRatioChange))
            self.settle()
            self.assertEqual(view._asked.camera.size, (1200, 900))

    def test_flat_map_says_it_too(self):
        from PySide6.QtCore import QPointF
        painter = Mock()
        painter.fontMetrics().horizontalAdvance.return_value = 50
        self.canvas.set_relief(False)
        self.canvas._draw_height(painter, QPointF(1, 1))
        painter.drawText.assert_not_called()
        self.fly()
        self.canvas._draw_height(painter, QPointF(1, 1))
        self.assertEqual(painter.drawText.call_args.args[-1], "离地 25 米")

    def test_look_inside_goes_down_one_floor_at_a_time(self):
        view = self.canvas.relief
        self.assertTrue(view.inside.isHidden())
        x, z = view._asked.camera.target[0], view._asked.camera.target[2]
        self.draw.floors = (round(x / 2), round(z / 2)), [(8., 20.), (2., 5.)]
        view.sync()
        self.settle()
        self.assertEqual((view.inside.isHidden(), view.inside.text()), (False, "看里面"))
        view._cut_down()
        self.settle()
        self.assertEqual(view._asked.cut[3], 14.)
        self.assertEqual(view.inside.text(), "再往下")
        view._cut_down()
        self.settle()
        self.assertEqual(view._asked.cut[3], 4.5)
        self.assertEqual(view.inside.text(), "盖回去")
        view._cut_down()
        self.settle()
        self.assertIsNone(view._asked.cut)

    def test_card_that_cannot_falls_back(self):
        from src.ui.ReliefView import ReliefView
        self.canvas.relief.yaw = 30.
        self.canvas.relief._frame = None                      # 一张都没画出来过
        self.draw.failed = True
        self.draw.ready()
        self.settle()
        self.assertIs(type(self.canvas.relief), ReliefView)
        self.assertEqual(self.canvas.relief.yaw, 30.)
        self.assertTrue(self.canvas.relief.isVisible() and self.draw.closed)
        self.canvas.set_relief(False)
        self.canvas.set_relief(True)
        self.assertIs(type(self.canvas.relief), ReliefView)   # 这一回开着软件都不再试
        self.assertIn("显卡", self.canvas.why_no_3d())

    def test_driver_restart_opens_it_again_but_not_forever(self):
        from src.ui.ReliefView import ReliefView
        with patch.object(self.view3d, "REOPEN_S", .02):
            self.draw.failed = True
            self.draw.ready()
            self.settle()
            again = FakeRenderer.made[-1]
            self.assertIsNot(again, self.draw)
            self.assertTrue(self.draw.closed and again.asked and self.canvas.relief._frame is not None)
            again.failed = True
            again.ready()
            self.settle()
        self.assertIs(type(self.canvas.relief), ReliefView)

    def test_no_data_is_not_the_cards_fault(self):
        from src.ui.ReliefView import ReliefView
        self.canvas.relief._frame, self.draw.failed, self.draw.empty = None, True, True
        self.draw.ready()
        self.settle()
        self.assertIs(type(self.canvas.relief), ReliefView)
        self.assertIn("数据", self.canvas.why_no_3d())
        self.canvas.set_relief(False)
        self.canvas.set_relief(True)
        self.assertIs(type(self.canvas.relief), self.view3d.Map3DView)       # 下次点开再试

    def test_other_map_switches_by_itself(self):
        from src.ui.ReliefView import ReliefView
        self.canvas.region = "fls"
        self.canvas.update()
        self.assertIs(type(self.canvas.relief), ReliefView)
        self.canvas.region = "xysg"
        self.canvas.update()
        self.assertIs(type(self.canvas.relief), self.view3d.Map3DView)

    def test_closer_zoom_stays_in_3d(self):
        self.canvas.zoom = 8.
        self.canvas.set_relief(False)
        self.assertEqual(self.canvas.zoom, 2.)


class UsableTests(unittest.TestCase):
    def test_needs_both_the_card_and_the_file(self):
        from src.ui import map3d_view
        map3d_view._has.cache_clear()
        self.addCleanup(map3d_view._has.cache_clear)
        with patch.object(map3d_data, "find", lambda region: "x" if region == "fls" else None), patch.object(map3d_gl, "available", lambda: True):
            self.assertTrue(map3d_view.usable("fls"))
            self.assertFalse(map3d_view.usable("xysg") or map3d_view.usable("xll") or map3d_view.usable(None))
            with patch.object(map3d_gl, "available", lambda: False):
                self.assertFalse(map3d_view.usable("fls"))


class FakeWorld:
    """一块平地，正中间一个 10 米见方、30 米高的方块。"""

    def __init__(self):
        self.data, n = land(), 1
        self.bounds = [np.array([[-100., 0., -100., 100., 40., 100.]])] * map3d_data.LEVELS

    def count(self, level):
        return 1

    def visible(self, eye, view, near=1.5):
        return [(3, 0, 0)]

    def floors(self, x, z):
        return []

    @staticmethod
    def sheet(corners, normal, kind):
        points = np.zeros(4, map3d_data.VERTEX)
        points["at"], points["normal"], points["kind"] = corners, normal, kind
        return map3d_data.Mesh(points, np.array([[0, 1, 2], [2, 1, 3]], np.uint32))

    def ground(self, *key):
        return self.sheet([(-100, 10, -100), (-100, 10, 100), (100, 10, -100), (100, 10, 100)], (0, 127, 0), map3d_data.GROUND)

    def water(self, *key):
        return map3d_data.EMPTY

    def solids(self, *key):
        return self.sheet([(-5, 40, -5), (-5, 40, 5), (5, 40, -5), (5, 40, 5)], (0, 127, 0), map3d_data.BUILDING)


class FourBlocks(FakeWorld):
    """看得见四块细的，外加垫底的那一块粗的；石头是一个 25 米高的实心盒子。"""

    def visible(self, eye, view, near=1.5):
        return [(2, 0, 0), (2, 1, 0), (2, 0, 1), (2, 1, 1)]

    def solids(self, *key):
        top, low = (self.sheet([(-5, y, -5), (-5, y, 5), (5, y, -5), (5, y, 5)], (0, way, 0), map3d_data.BUILDING) for y, way in ((40, 127), (15, -127)))
        return map3d_data.Mesh(np.r_[top.vertices, low.vertices], np.r_[top.triangles, low.triangles[:, ::-1] + 4])


@unittest.skipUnless(map3d_gl.available(), "没装 moderngl")
class CardTests(unittest.TestCase):
    """真的画一张。开不出显卡环境的电脑跳过。"""

    def wait(self, draw, done):
        end = time.time() + 20
        while time.time() < end and not done():
            if draw.failed and draw.world is None:
                self.skipTest("这台电脑开不出 OpenGL 3.3：" + draw.why)
            self.assertFalse(draw.failed, draw.why)
            time.sleep(.005)
        self.assertTrue(done())

    def test_draws_what_is_there(self):
        texture = np.full((1024, 1024, 3), (30, 160, 40), np.uint8)
        draw = map3d_gl.Renderer("xysg", texture, opened=lambda region: FakeWorld())
        self.addCleanup(draw.join, 5)
        self.addCleanup(draw.close)
        self.wait(draw, lambda: draw.world is not None)
        eye = camera(pitch=88.)
        white = s3.polyline([(-20, 45, -15), (20, 45, -15)], "#FFFFFF", 6.)
        self.wait(draw, lambda: draw.frame is not None and draw.frame.ready or draw.ask(s3.Scene(eye, lines=(white,))))
        frame = draw.frame
        self.assertEqual(frame.image.shape, (600, 800, 4))
        blue, green, red = frame.image[80, 80, :3].astype(int)
        self.assertGreater(green, red + 40)                   # 地上是底图的绿色
        self.assertAlmostEqual(float(frame.pick(400, 300)[1]), 40., delta=.5)      # 正中间是方块的顶
        self.assertAlmostEqual(float(frame.pick(80, 80)[1]), 10., delta=.5)
        x, y, _ = eye.project([(0, 45, -15)])[0]
        self.assertGreater(frame.image[round(y), round(x), :3].min(), 225)
        scene = s3.Scene(eye, cut=(0., 0., 30., 20.))
        draw.ask(scene)
        self.wait(draw, lambda: draw.frame.scene is scene)
        self.assertAlmostEqual(float(draw.frame.pick(400, 300)[1]), 10., delta=.5)  # 切开以后看得到地

    def open(self, world):
        draw = map3d_gl.Renderer("xysg", np.full((256, 256, 3), 120, np.uint8), opened=lambda region: world)
        self.addCleanup(draw.join, 5)
        self.addCleanup(draw.close)
        self.wait(draw, lambda: draw.world is not None)
        return draw

    def test_full_card_still_finishes_and_then_rests(self):
        self.enterContext(patch.multiple(map3d_gl, KEEP_MB=0, TILES_AT_ONCE=1))
        draw = self.open(FourBlocks())
        draw.ask(s3.Scene(camera()))
        self.wait(draw, lambda: draw.frame is not None and draw.frame.ready)
        done = draw.frame
        time.sleep(.4)
        self.assertIs(draw.frame, done)

    def test_cut_rock_is_solid(self):
        draw = self.open(FourBlocks())
        draw.ask(scene := s3.Scene(camera(pitch=88.), cut=(0., 0., 30., 20.)))
        self.wait(draw, lambda: draw.frame is not None and draw.frame.scene is scene and draw.frame.ready)
        self.assertLess(np.ptp(draw.frame.image[280:320, 380:420, :3], axis=(0, 1)).max(), 3)      # 平平的一片，不是黑碎片
        self.assertGreater(draw.frame.image[300, 400, :3].min(), 80)
        self.assertGreater(np.abs(draw.frame.image[300, 400, :3].astype(int) - draw.frame.image[80, 80, :3]).max(), 10)

    def test_big_picture_uses_less_smoothing(self):
        draw = self.open(FakeWorld())
        for size, most in (((800, 600), 4), ((2400, 1700), 2), ((640, 480), 4)):       # 大小来回换也不许报错
            draw.ask(scene := s3.Scene(camera(size=size)))
            self.wait(draw, lambda: draw.frame is not None and draw.frame.scene is scene)
            self.assertEqual(draw.targets["key"], (size, most))

    def test_card_gone_midway_is_noticed(self):
        import ctypes
        draw, whole = self.open(FakeWorld()), map3d_gl.Renderer._paint
        draw.ask(s3.Scene(camera()))
        self.wait(draw, lambda: draw.frame is not None and draw.frame.ready)
        last, drop = draw.frame, ctypes.WinDLL("opengl32").wglMakeCurrent

        def gone(renderer, *args):
            drop(None, None)
            return whole(renderer, *args)
        with patch.object(map3d_gl.Renderer, "_paint", gone), self.assertLogs(map3d_gl.logger, "WARNING"):
            draw.ask(s3.Scene(camera(yaw=20.)))
            draw.join(20)
        self.assertTrue(draw.failed and not draw.empty)
        self.assertIs(draw.frame, last)                       # 全黑的那张没交出来
        self.assertIsNotNone(draw.world.data)                 # 界面可能正照着画，不能先清掉

    def test_missing_file_says_failed(self):
        self.open(FakeWorld())                                # 开不出显卡环境的，缘故是那个，不是缺文件：跳过
        with self.assertLogs(map3d_gl.logger, "WARNING"):          # 一开就查，等它开起来再听就晚了
            draw = map3d_gl.Renderer("xysg", np.zeros((256, 256, 3), np.uint8), opened=lambda region: None)
            draw.join(20)
        self.assertTrue(draw.failed and draw.empty)
