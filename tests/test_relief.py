"""纯合成地形、底图和相机参数。不读取本机地形文件、地图缓存或用户记录。"""

from concurrent.futures import CancelledError
import gc
import math
import unittest
from unittest.mock import patch
import weakref

import cv2
import numpy as np

from src.kibo.patrol_mesh.terrain import Surface
from src.kibo.relief import MAP_SIZE, VERTICAL_SCALE, Relief, Rendered


def _surface(*rectangles):
    """在非零世界原点构造单分区网格。矩形按地图像素和南北两端米制高度指定。"""
    mesh = Surface.__new__(Surface)
    mesh.map_params = np.array((45.0, -37.0, 2048.0))
    mesh.grid = np.array((1, 1, 2050, 2050))
    mesh.rot = np.eye(3)
    mesh.origin = np.array((-980, 0, -1062))
    vertices = []
    triangles = []
    for left, top, right, bottom, north, south in rectangles:
        start = len(vertices)
        for column, row, altitude in (
            (left, top, north), (right, top, north), (right, bottom, south), (left, bottom, south)
        ):
            vertices.append((45 + (column - 4096) / 4, altitude, -37 + (4096 - row) / 4))
        # 故意混用两种绕向，栅格化不能丢失其中一半。
        triangles.extend(((start, start + 1, start + 2), (start, start + 3, start + 2)))
    mesh.vertices = np.asarray(vertices, np.float64)
    mesh.triangles = np.asarray(triangles, np.int32)
    mesh.tags = np.zeros(len(triangles), np.uint8)
    mesh.first = np.array((0, len(triangles)))
    return mesh


def _texture(side=1024):
    texture = np.empty((side, side, 3), np.uint8)
    texture[:, :] = (61, 126, 85)
    texture[:side // 2, :side // 2] = (216, 37, 32)
    texture[:side // 2, side // 2:] = (22, 179, 50)
    texture[side // 2:, side // 2:] = (24, 75, 203)
    texture.flags.writeable = False
    return texture


def _cancel_after(limit):
    count = 0

    def stopped():
        nonlocal count
        count += 1
        return count >= limit

    return stopped


class ReliefTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh = _surface(
            (1800, 1700, 6260, 6100, 100, 100),
            (2050, 2010, 2520, 2390, 142.125, 142.125),
            (2760, 6160, 5020, 7360, 120, 150),
        )
        cls.texture = _texture()
        cls.terrain = Relief.from_mesh(cls.mesh)

    def render(self, **changes):
        options = dict(texture=self.texture, center=(4096, 4096), zoom=0.5, yaw=0, pitch=55,
                       size=(640, 410))
        options.update(changes)
        return self.terrain.render(**options)

    def assert_point(self, actual, expected, tolerance=0.06):
        self.assertIsNotNone(actual)
        self.assertAlmostEqual(actual[0], expected[0], delta=tolerance)
        self.assertAlmostEqual(actual[1], expected[1], delta=tolerance)

    def test_type_center_scale_and_full_size_for_both_qualities(self):
        for quality in (0.5, 1.0):
            for zoom in (0.0625, 0.5, 2.0):
                with self.subTest(quality=quality, zoom=zoom):
                    result = self.render(zoom=zoom, quality=quality, size=(641, 411))
                    self.assertIsInstance(result, Rendered)
                    self.assertEqual(result.image.shape, (411, 641, 3))
                    self.assertEqual(result.image.dtype, np.uint8)
                    self.assertTrue(result.image.flags.c_contiguous)
                    self.assert_point(result.project(4096, 4096), (320.5, 205.5))
                    self.assert_point(result.pick(320.5, 205.5), (4096, 4096))
                    self.assert_point(result.project(4196, 4096), (320.5 + 100 * zoom, 205.5))

    def test_yaw_directions_and_pitch(self):
        for yaw, north, east in (
            (0, (0, -1), (1, 0)), (90, (1, 0), (0, 1)),
            (180, (0, 1), (-1, 0)), (270, (-1, 0), (0, -1)),
            (-90, (-1, 0), (0, -1)), (450, (1, 0), (0, 1))
        ):
            for pitch in (25, 80):
                result = self.render(yaw=yaw, pitch=pitch)
                forward = (4096 + north[0] * 100, 4096 + north[1] * 100)
                right = (4096 + east[0] * 100, 4096 + east[1] * 100)
                with self.subTest(yaw=yaw, pitch=pitch):
                    self.assert_point(result.project(*forward), (320, 205 - 50 * math.sin(math.radians(pitch))))
                    self.assert_point(result.project(*right), (370, 205))
                    self.assert_point(result.pick(370, 205), right)

    def test_round_trip_non_axis_aligned_in_original_canvas(self):
        for quality in (0.5, 1.0):
            result = self.render(center=(3881.75, 4120.875), yaw=37.2, pitch=39, quality=quality)
            for point in ((3970, 4040), (4000.57, 4100.41), (3850, 4170), (3600.2, 4201.9)):
                projected = result.project(*point)
                self.assertIsNotNone(projected)
                self.assert_point(result.pick(*projected), point)
            for screen in ((309, 200), (508.38, 210.1), (319.85, 160.77)):
                picked = result.pick(*screen)
                self.assertIsNotNone(picked)
                self.assert_point(result.project(*picked), screen)

    def test_real_triangles_missing_area_and_separate_levels(self):
        result = self.render()
        self.assertEqual(result.levels(2200, 2200), (100.0, 142.125))
        self.assertEqual(result.elevation(2200, 2200), 142.125)
        self.assertEqual(result.elevation(4096, 4096), 100.0)
        self.assertEqual(result.elevation(3020, 6160.5), 120.0125)
        self.assertEqual(result.elevation(4096, 6760), 135.0)
        self.assertIsNone(result.elevation(1000, 800))
        self.assertEqual(result.levels(1000, 800), ())
        gap = self.render(center=(1000, 800))
        self.assertIsNone(gap.elevation(1000, 800))
        self.assert_point(gap.project(1000, 800), (320, 205))
        self.assert_point(gap.pick(320, 205), (1000, 800))

    def test_true_elevation_and_display_exaggeration_are_separate(self):
        result = self.render(center=(3750, 6720), pitch=60, yaw=0)
        self.assertEqual(result.elevation(3750, 6720), 134)
        self.assertEqual(result.elevation(3750, 6920), 139)
        angle = math.radians(60)
        rise = 5 * (MAP_SIZE / 2048) * VERTICAL_SCALE * math.cos(angle)
        projected = result.project(3750, 6920)
        self.assert_point(projected, (320, 205 + (200 * math.sin(angle) - rise) * 0.5))
        self.assert_point(result.pick(*projected), (3750, 6920))

    def test_ridge_hides_distant_ground_and_exposes_it_when_rotated(self):
        terrain = Relief.from_mesh(_surface(
            (2400, 2600, 5700, 4000, 0, 0),
            (2400, 4000, 5700, 4300, 0, 130),
            (2400, 4300, 5700, 4650, 130, 0),
            (2400, 4650, 5700, 5900, 0, 0),
        ))
        for quality in (0.5, 1.0):
            result = terrain.render(self.texture, (4096, 3640), 0.34, 0, 32, (640, 460), quality=quality)
            self.assertIsNone(result.project(4096, 3640))
            self.assertEqual(result.elevation(4096, 3640), 0.0)
            front = result.pick(320, 230)
            self.assertIsNotNone(front)
            self.assertGreater(front[1], 4300)
            self.assertLess(front[1], 4650)
            self.assert_point(result.project(*front), (320, 230))
            self.assertGreater(int(result.image[230, 320, 2]), int(result.image[230, 320, 1]))
            reversed_view = terrain.render(self.texture, (4096, 3640), 0.34, 180, 32, (640, 460),
                                           quality=quality)
            self.assert_point(reversed_view.project(4096, 3640), (320, 230))
            self.assert_point(reversed_view.pick(320, 230), (4096, 3640))

    def test_texture_registration_and_channel_order(self):
        for side in (1024, 4096):
            texture = _texture(side)
            result = self.render(texture=texture, yaw=25, pitch=45)
            for location, channel in (((3880, 3800), 0), ((4350, 3820), 1), ((4250, 4350), 2)):
                column, row = result.project(*location)
                pixel = result.image[round(row), round(column)]
                self.assertEqual(int(np.argmax(pixel)), channel)
            self.assertFalse(texture.flags.writeable)

    def test_canvas_background_and_cut_faces_are_not_pickable(self):
        result = self.render(zoom=0.0625, pitch=30, size=(800, 600))
        for screen in ((0, 0), (400, 30), (400, 435), (400, 550), (770, 320)):
            self.assertIsNone(result.pick(*screen))
        self.assertIsNone(result.project(-1, 320))
        self.assertIsNone(self.render().project(7200, 4096))
        self.assertIsNone(self.render().project(4096, 7100))
        self.assertIsNone(result.elevation(8192, 300))

    def test_images_are_independent_and_reduction_cache_is_invalidated(self):
        first = self.render(zoom=0.0625)
        before = first.image.copy()
        with patch("src.kibo.relief._rasterize", side_effect=AssertionError("重复构建")):
            second = self.render(zoom=0.0625)
            rotated = self.render(zoom=0.0625, yaw=98)
            other = self.render(texture=np.full_like(self.texture, 245), zoom=0.0625)
        self.assertFalse(np.shares_memory(first.image, second.image))
        np.testing.assert_array_equal(before, second.image)
        np.testing.assert_array_equal(before, first.image)
        self.assertFalse(np.array_equal(first.image, rotated.image))
        self.assertFalse(np.array_equal(first.image, other.image))
        self.assert_point(first.project(4096, 4096), (320, 205))

    def test_cached_texture_has_bounded_lifetime_and_no_repeat_resize(self):
        source = _texture(4096)
        reference = weakref.ref(source)
        with patch("src.kibo.relief.cv2.resize", wraps=cv2.resize) as resized:
            first = self.render(texture=source, zoom=0.0625)
            count = resized.call_count
            self.assertGreater(count, 0)
            self.render(texture=source, zoom=0.0625, yaw=28)
            self.assertEqual(resized.call_count, count)
        del source, resized
        gc.collect()
        self.assertIsNone(reference())
        self.assert_point(first.pick(320, 205), (4096, 4096))

    def test_switching_texture_mid_render_does_not_mix_reduced_levels(self):
        expected = self.render(zoom=0.0625)
        other = np.full_like(self.texture, (140, 41, 52))
        self.render(texture=other, zoom=0.0625)
        calls = []

        def switch_once():
            calls.append(True)
            if len(calls) == 2:
                self.render(texture=other, zoom=0.0625)
            return False

        result = self.render(zoom=0.0625, stopped=switch_once)
        np.testing.assert_array_equal(expected.image, result.image)

    def test_oblique_horizon_and_map_corners_are_stable(self):
        random = np.random.default_rng(124)
        for center, yaw in (((0, 0), 0), ((8191.999, 8191.999), 179.999999),
                            ((0, 8191.999), 90.000001), ((4210, 2840), 328.7)):
            result = self.render(zoom=0.0625, quality=0.5, center=center, yaw=yaw, pitch=25)
            round_trips = 0
            for screen in random.uniform((0, 0), (640, 410), (300, 2)):
                location = result.pick(*screen)
                if location is None:
                    continue
                round_trips += 1
                self.assert_point(result.project(*location), screen, tolerance=2)
            self.assertGreater(round_trips, 5)

    def test_shading_responds_to_terrain_with_uniform_texture(self):
        texture = np.full_like(self.texture, 123)
        result = self.render(texture=texture, zoom=0.28, pitch=65, center=(2290, 2230))
        self.assertGreater(np.ptp(result.image[110:290, 220:420, 1]), 35)
        self.assertGreater(int(result.image[15, 320, 0]), int(result.image[-15, 320, 0]))

    def test_cancel_before_and_during_work_then_reuse(self):
        for limit in (1, 4, 8):
            with self.assertRaises(CancelledError):
                Relief.from_mesh(self.mesh, stopped=_cancel_after(limit))
            with self.assertRaises(CancelledError):
                self.render(stopped=_cancel_after(limit), size=(1250, 750), zoom=0.25)
        result = self.render()
        self.assert_point(result.project(4096, 4096), (320, 205))

    def test_invalid_query_coordinates(self):
        result = self.render()
        for invalid in (True, None, -1, float("nan"), float("inf"), "4", 10**500, [55], np.array([7])):
            self.assertIsNone(result.project(invalid, 50))
            self.assertIsNone(result.pick(50, invalid))
            self.assertIsNone(result.elevation(invalid, 50))
        self.assertIsNone(result.pick(640, 60))
        self.assertIsNone(result.pick(250, 410))
        self.assertIsNone(result.project(800, MAP_SIZE))

    def test_invalid_render_input(self):
        for name, values in (
            ("texture", (None, np.zeros((1024, 1024), np.uint8), np.zeros((1024, 1024, 4), np.uint8),
                         np.zeros((1024, 1024, 3), np.float32), np.zeros((100, 100, 3), np.uint8))),
            ("center", (None, (10,), (0, -1), (8200, 10), (None, 12), (True, 30))),
            ("size", (None, (1, 0), (50.5, 12), (-1, -1), (8192, 8192), (9000, 1))),
            ("quality", (float("nan"), 0, 0.2, 1.1, False)),
            ("pitch", (24.99, 90, None, float("inf"))),
            ("yaw", (float("nan"), "方向", True)),
            ("zoom", (0, -1, 0.0624, 2.01, float("nan"), np.array([1]))),
        ):
            for value in values:
                with self.subTest(name=name, kind=type(value)), self.assertRaises(ValueError):
                    self.render(**{name: value})

    def test_invalid_mesh_and_degenerate_faces(self):
        for field, value in (
            ("vertices", np.zeros((5, 2))), ("vertices", np.full((5, 3), np.nan)),
            ("triangles", np.array([[0, -1, 2]])), ("triangles", np.array([[0, 0, 0]])),
            ("triangles", np.array([[0, 1, 4]])), ("triangles", np.zeros((2, 3), np.float32)),
            ("map_params", (0, 0, 0)), ("map_params", (0, float("inf"), 2048)),
            ("at_pixel", None)
        ):
            mesh = _surface((1800, 1700, 6260, 6100, 100, 100))
            setattr(mesh, field, value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                Relief.from_mesh(mesh)
        with self.assertRaises(ValueError):
            Relief.from_mesh(None)
        overlapped = _surface((0, 0, 8192, 8192, 0, 10))
        overlapped.triangles = np.tile(overlapped.triangles, (16, 1))
        with self.assertRaisesRegex(ValueError, "重叠"):
            Relief.from_mesh(overlapped)

    def test_single_pixel_and_high_aspect_canvas(self):
        for size in ((1, 1), (1, 233), (279, 1), (2, 2)):
            result = self.render(size=size, quality=0.5)
            self.assertEqual(result.image.shape, (size[1], size[0], 3))
            self.assertTrue(np.isfinite(result.image).all())
