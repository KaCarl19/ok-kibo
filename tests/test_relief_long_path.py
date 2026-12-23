"""只用合成网格和内存 QImage，不创建窗口、不访问定位服务。"""
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import replace
import math
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage, QPainter

from src.kibo.patrol_mesh.terrain import Surface
from src.kibo.relief import Relief
from src.ui import ReliefView as ui
from tests.test_relief import _surface, _texture


def _grid(side=128, holes=False):
    """独立分块、两种三角形绕向，按需整块留空。"""
    mesh = Surface.__new__(Surface)
    mesh.map_params = np.array((0., 0., 2048.))
    mesh.origin = np.array((-1024., 0., -1024.))
    mesh.rot = np.eye(3)
    mesh.grid = np.array((side, side, 2048./side, 2048./side))
    axis = np.linspace(-1024., 1024., side+1)
    xx, zz = np.meshgrid(axis, axis)
    mesh.vertices = np.stack((xx.ravel(), np.zeros(xx.size), zz.ravel()), axis=1)
    start = np.arange(xx.size).reshape(xx.shape)[:-1, :-1].ravel()
    triangles = np.array([[0, 1, side+1], [side+1, side+2, 1]]) + start[:, None, None]
    keep = start % 17 != 3 if holes else np.ones(len(start), dtype=bool)
    mesh.triangles = triangles[keep].reshape(-1, 3)
    mesh.first = np.r_[0, keep.cumsum()*2]
    mesh.tags = np.zeros(len(mesh.triangles), np.uint8)
    return mesh


def _crossings(count):
    return tuple((1. if i % 2 == 0 else 8191., 3700.+i*800/count) for i in range(count))


def _moves(path):
    return [i for i in range(path.elementCount()) if path.elementAt(i).isMoveTo()]


class LongPathTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = ui.Camera((4096., 4096.), 1., 0., 40., (1280, 720))
        surface = Relief(_grid(), np.zeros((2048, 2048), np.float32), np.full((2048, 2048), 128, np.uint8), .25)
        cls.frame = surface.render(_texture(), cls.view.center, 1., 0., 40., cls.view.size)
        # 一条 1 地图像素宽的裂缝，缩小后远窄于采样间距。山脊遮住北侧平地。
        cls.ridge = Relief.from_mesh(_surface(*[
            (left, y0, right, y1, low, high)
            for left, right in ((2400, 3990), (3991, 5700))
            for y0, y1, low, high in ((2600, 4000, 0, 0), (4000, 4300, 0, 130),
                                     (4300, 4650, 130, 0), (4650, 5900, 0, 0))]))

    def test_offscreen_prefix_and_both_endpoints_outside(self):
        prefix = tuple((8191. if i % 2 else 1., 100.+i/10) for i in range(4093))
        points = prefix + ((3000., 4096.), (5300., 4096.), (4360., 4240.))
        count = 0

        def project(x, y):
            nonlocal count
            count += 1
            return self.frame.project(x, y)

        frame = NS(project=project, _view=self.frame._view, _relief=self.frame._relief)
        path = ui._projected_path(frame, points, 1.)
        self.assertLess(count, 1800)
        self.assertAlmostEqual(path.boundingRect().width(), 1280., places=4)
        self.assertEqual(len(_moves(path)), 2)
        self.assertEqual(path.currentPosition(), QPointF(*frame.project(*points[-1])))

    def test_long_visible_route_draws_last_stroke_and_never_joins_across_viewport(self):
        points = _crossings(36) + ((4450., 4580.),)
        path = ui._projected_path(self.frame, points, self.view.zoom)
        self.assertEqual(len(_moves(path)), 36)
        self.assertEqual(path.currentPosition(), QPointF(*self.frame.project(*points[-1])))
        pixels = ui._path_pixels(self.view, (self.frame, [(points, "#79e9ff")]), Event())
        image = QImage(pixels.data, *self.view.size, pixels.strides[0], QImage.Format_RGBA8888_Premultiplied)
        for i in (0, 14, 27, 34):
            x, y = self.frame.project(4096., (points[i][1]+points[i+1][1])/2)
            self.assertGreater(image.pixelColor(round(x), round(y)).alpha(), 200)
        x, y = self.frame.project(*points[-1])
        self.assertGreater(image.pixelColor(round(x), round(y)).alpha(), 200)
        self.assertEqual(image.pixelColor(640, 360).alpha(), 0)

    def test_bad_coordinates_and_repeated_segments_across_batch_boundaries(self):
        a, b = (3900., 4050.), (4250., 4070.)
        points = (a, b)*9000 + ((float("inf"), 0.), None, (1.e50, 2.), (3999., 4180.), (4550., 4380.))
        path = ui._projected_path(self.frame, points, 1.)
        self.assertLess(path.elementCount(), 32)
        self.assertEqual(path.currentPosition(), QPointF(*self.frame.project(*points[-1])))
        self.assertGreaterEqual(len(_moves(path)), 2)

    def test_narrow_depth_occlusion_and_missing_background_cut_visible_run(self):
        depth = self.frame._depth.copy()
        depth[:, 500] += 100
        depth[:, 710:712] = -1e7
        frame = replace(self.frame, _depth=depth)
        points = ((3600., 4096.), (4500., 4096.))
        path = ui._projected_path(frame, points, 1.)
        self.assertEqual(len(_moves(path)), 3)
        for i in range(1, path.elementCount()):
            if not path.elementAt(i).isMoveTo():
                a, b = path.elementAt(i-1).x, path.elementAt(i).x
                self.assertFalse(any(a < gap < b for gap in (500, 710)))
        pixels = ui._path_pixels(self.view, (frame, [(points, "#79e9ff")]), Event())
        for gap in (500, 710):
            self.assertEqual(pixels[360, gap, 3], 0)
            self.assertGreater(pixels[360, gap-8, 3], 200)
            self.assertGreater(pixels[360, gap+8, 3], 200)

    def test_raised_terrain_enters_rotated_view_across_narrow_hole(self):
        for quality in (.5, 1.):
            frame = self.ridge.render(_texture(), (4096, 3640), .34, 20, 32, (640, 200), quality=quality)
            v = frame._view
            self.assertGreater((4400-v.south)*v.cosine*v.tilt*v.zoom, v.height/2)
            self.assertIsNotNone(frame.project(4096, 4400))
            self.assertIsNotNone(frame.project(3990.5, 4400))
            self.assertFalse(frame.levels(3990.5, 4400))
            path = ui._projected_path(frame, ((2200., 4400.), (5750., 4400.)), .34)
            self.assertAlmostEqual(path.boundingRect().width(), 640., places=4)
            first, second = _moves(path)
            self.assertEqual(first, 0)
            self.assertAlmostEqual(path.elementAt(second-1).x, frame.project(3990., 4400.)[0], places=4)
            self.assertAlmostEqual(path.elementAt(second).x, frame.project(3991., 4400.)[0], places=4)

    def test_ridge_occludes_route_and_reverse_camera_reveals_it(self):
        pts = ((4096., 3500.), (4096., 3750.))
        for yaw in (0, 180):
            frame = self.ridge.render(_texture(), (4096, 3640), .34, yaw, 32, (640, 200))
            self.assertTrue(frame.levels(*pts[0]))
            path = ui._projected_path(frame, pts, .34)
            self.assertEqual(path.isEmpty(), yaw == 0)

    def test_batch_depth_and_projection_agree_with_rendered(self):
        rng = np.random.default_rng(42)
        points = rng.uniform((2700, 2700), (5600, 4900), (1200, 2))
        for quality in (.5, 1.):
            for yaw in (0., 20., 180., 250.123):
                frame = self.ridge.render(_texture(), (4096, 3640), .34, yaw, 32, (641, 401), quality=quality)
                screen, visible = ui._screen_samples(frame, points)
                expected = [frame.project(*point) for point in points]
                np.testing.assert_array_equal(visible, [point is not None for point in expected])
                np.testing.assert_allclose(screen[visible], [p for p in expected if p], rtol=0, atol=1e-8)

    def test_quality_upgrade_cancels_the_old_overlay_before_render(self):
        texture, cancel, old = object(), Event(), Future()
        canvas = NS(region="xysg", ensure_region=lambda: None,
                    service=NS(maps={"xysg": NS(display={2: texture})}))
        submitted = []

        def enqueue(render, camera, quality, superseded):
            self.assertTrue(cancel.is_set() and old.cancelled())
            submitted.append((camera, quality))
            return Future()

        obj = NS(canvas=canvas, _layer=NS(region="xysg", texture=texture, render=None), _view=self.view,
                 _path_pending=(old, cancel), _pending=None, _snapshot=(self.frame, self.view, .5),
                 _drag=None, _quality_after=0., _camera=lambda: self.view, _pool=NS(submit=enqueue),
                 _disposed=False, _failed=False, isVisible=lambda: True, width=lambda: 1280, height=lambda: 720)
        obj._clear_paths = lambda: ui.ReliefView._clear_paths(obj)
        ui.ReliefView.sync(obj)
        self.assertEqual(submitted, [(self.view, 1.)])
        self.assertIsNone(obj._path_pending)

    def test_triangle_intervals_match_independent_point_queries(self):
        mesh = _grid(32, holes=True)
        angle = math.radians(17)
        c, s = math.cos(angle), math.sin(angle)
        mesh.rot = np.array(((c, 0., s), (0., 1., 0.), (-s, 0., c)))
        mesh.origin = mesh.origin @ mesh.rot.T
        mesh.vertices = mesh.vertices @ mesh.rot.T
        rng = np.random.default_rng(19)
        edges = [(index, tuple(a), tuple(b)) for index, (a, b) in enumerate(rng.uniform(0, 8192, (32, 2, 2)))]
        spans = [[] for _ in edges]
        for i, start, end in ui._covered_segments(mesh, edges, lambda: False):
            a = edges[i][1]
            spans[i].append((math.dist(a, start), math.dist(a, end)))
        seen = set()
        for i, a, b in edges:
            for ratio in np.linspace(.01, .99, 27):
                point = tuple(x+(y-x)*ratio for x, y in zip(a, b))
                hit = bool(mesh.at_pixel(*point))
                seen.add(hit)
                self.assertEqual(any(lo <= math.dist(a, point) <= hi for lo, hi in spans[i]), hit)
        self.assertEqual(seen, {False, True})

    def test_project_only_and_gap_on_either_side_of_repeated_waypoint(self):
        frame = NS(project=lambda x, y: None if 40 <= x <= 60 else (x, y),
                   levels=lambda x, y: () if 80 <= x <= 90 else (0.,))
        points = ((0., 4.), (50., 4.), (50., 4.), (120., 4.), (float("nan"), 5.), (130., 4.), (138., 4.))
        path = ui._projected_path(frame, points, 1.)
        self.assertEqual(len(_moves(path)), 4)
        self.assertEqual(path.currentPosition(), QPointF(138., 4.))

    def test_hover_collapses_millimetres_only_without_chaining(self):
        for values, expected in (((), "高度未知"), ((12., 12.001, 12.005), "地表 12.0 米"),
                                 ((12., 12.004, 12.008, 13., 13.001), "3 层")):
            frame = NS(pick=lambda *_: (1., 2.), levels=lambda *_: values)
            view = NS(_hover=QPointF(1., 2.), _drag=None, _hits=[], _view=self.view,
                      _snapshot=(frame, self.view, 1.))
            ui.ReliefView._measure(view)
            self.assertIn(expected, view._hover_text)

    def test_cancellation_cannot_publish_an_old_path_or_block_paint(self):
        empty = NS(points=())
        canvas = NS(preview_route=None, service=NS(no_go=lambda _: (), route_snapshot=lambda _: route))
        route = dict(route=_crossings(4096))
        started, release = Event(), Event()
        image = QImage(*self.view.size, QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        pool = self.enterContext(ThreadPoolExecutor(1))
        view = NS(_layer=NS(region="xysg"), _view=self.view, _pool=pool, canvas=canvas,
                  _path_key=None, _path_pending=None, _overlay=None, _pending=None)
        view._clear_paths = lambda: ui.ReliefView._clear_paths(view)
        render = ui._path_pixels

        def stall(camera, content, cancel):
            started.set()
            if not release.wait(2):
                self.fail("界面线程等待后台绘制")
            return render(camera, content, cancel)

        def paint():
            ui.ReliefView._paths(view, painter, self.frame, self.view)

        with QPainter(image) as painter, patch.object(ui.drafts, "snapshot", return_value=empty):
            with patch.object(ui, "_path_pixels", stall):
                paint()
                self.assertTrue(started.wait(1))
                old, cancel = view._path_pending
            try:
                route["route"] = ((4000., 4096.), (4200., 4096.))
                paint()
                self.assertTrue(cancel.is_set())
                self.assertIsNone(view._overlay)
            finally:
                release.set()
            with self.assertRaises(CancelledError):
                old.result(2)
            new = view._path_pending[0].result(2)
            paint()
            self.assertIs(view._overlay, new)
            self.assertGreater(image.pixelColor(640, 360).alpha(), 200)
            self.assertEqual(image.pixelColor(640, 360).name(), "#79e9ff")
            paint()
            self.assertIsNone(view._path_pending)
            view._clear_paths()
            self.assertIsNone(view._overlay)
