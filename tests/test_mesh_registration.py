"""模拟地图纹理、变焦和拖动，不访问安装版和用户数据。"""
from dataclasses import replace
from math import dist, nextafter
from types import SimpleNamespace
from unittest import TestCase

import cv2
import numpy as np

from src.kibo import mesh_station as station
from src.kibo.patrol_mesh.apc_flight import Hold


class Geometry(TestCase):
    def test_signed_progress_and_cross_track(self):
        for expected, actual, accepted in (
                ((100., 0.), (75., 0.), True), ((100., 0.), (125., 6.25), True),
                ((100., 0.), (74.99, 0.), False), ((100., 0.), (125.01, 0.), False),
                ((100., 0.), (75., 6.01), False), ((0., -100.), (6., -100.), True),
                ((333.4, 0.), (26., 100.), False), ((333.4, 0.), (600., 0.), False),
                ((333.4, 0.), (3., 11.), False), ((333.4, 0.), (10., 0.), False),
                ((100., 0.), (-100., 0.), False), ((0., 0.), (0., 0.), False),
                ((100., 0.), (float("nan"), 0.), False), (None, None, False),
                ((0.,), (0., 0.), False), ((10., 0.), (10., 1.), False)):
            with self.subTest(expected=expected, actual=actual):
                self.assertEqual(station.pan_progress(expected, actual), accepted)

    def test_both_frames_and_unchanged_zoom_are_required(self):
        target = (2040., 2000.)
        for scale in (.375, .75, 1., 1.5):
            prev = station.Placement(scale, (2000., 2000.), .88)
            end = replace(prev, center=target)
            low, high = .995*scale, 1.005*scale
            for zoom in (low, high):
                station.verify_pan(prev, target, end, replace(end, scale=zoom))
            for bad in (replace(end, center=(None, None)), replace(end, center=(2020., 2000.)),
                        replace(end, scale=True), replace(end, scale=nextafter(low, 0.)),
                        replace(end, scale=nextafter(high, 2.))):
                for a, b in ((end, bad), (bad, end)):
                    with self.subTest(scale=scale, a=a, b=b), self.assertRaises(Hold):
                        station.verify_pan(prev, target, a, b)
            with self.assertRaises(Hold):
                station.verify_pan(prev, target, replace(end, scale=low), replace(end, scale=high))


class RemotePeaks(TestCase):
    def test_exact_circle_clipped_edges_and_corrupt_scores(self):
        scores = np.zeros((45, 50), np.float32)
        scores[0, 0], scores[16, 0], scores[16, 1] = .25, 1., .75
        self.assertEqual(station._partition_peaks(scores.copy(), 0., 0.), (1., .75))
        self.assertEqual(station._partition_peaks(scores.copy(), 0., -.01), (.25, 1.))
        self.assertEqual(station._partition_peaks(scores[::-1, ::-1].copy(), 49., 44.), (1., .75))
        self.assertEqual(station._partition_peaks(scores.copy(), 200., -10.), (-1., 1.))
        for value in (float("nan"), float("inf"), 1.1, -2.):
            scores[1, 1] = value
            with self.assertRaises(Hold):
                station._partition_peaks(scores.copy(), 20., 25.)

    def fixture(self):
        rng = np.random.default_rng(763)
        atlas = rng.integers(10, 230, (318, 560, 3), dtype=np.uint8)
        image = np.zeros((721, 1281, 3), np.uint8)
        # 该画面在中档尺寸对应 125 x 100 的 8 倍图块。
        tile = atlas[60:160, 40:165]
        image[160:560, 390:890] = cv2.resize(tile, (500, 400), interpolation=cv2.INTER_NEAREST)
        return image, SimpleNamespace(display={8:atlas}), tile

    def test_odd_frame_same_and_different_scale_remote_copies(self):
        image, atlas, tile = self.fixture()
        center = (821., 881.)
        station.verify_distant(image, atlas, center, lambda: None)
        for width, height in ((125, 100), (104, 83)):
            with self.subTest(width=width):
                image, atlas, tile = self.fixture()
                # 用相同的插值核从观察图生成另一档，避免两次缩放引入噪声。
                copy = cv2.resize(image[160:560, 390:890], (width, height), interpolation=cv2.INTER_AREA)
                atlas.display[8][110:110+height, 400:400+width] = copy
                with self.assertRaisesRegex(Hold, "远处"):
                    station.verify_distant(image, atlas, center, lambda: None)

    def test_all_scales_guarded_and_flat_image_denied(self):
        image, atlas, _ = self.fixture()
        calls = []
        def stop():
            calls.append(1)
            if len(calls) == 16:
                raise Hold("已取消")
        with self.assertRaisesRegex(Hold, "已取消"):
            station.verify_distant(image, atlas, (821., 881.), stop)
        with self.assertRaises(Hold):
            station.verify_distant(image*0, atlas, (821., 881.), lambda: None)


class MapTexture(TestCase):
    center = (1600., 1600.)

    def setUp(self):
        raw = np.random.default_rng(1228).integers(25, 155, (330, 330), dtype=np.uint8)
        self.image = cv2.resize(raw, (3300, 3300), interpolation=cv2.INTER_CUBIC)
        self.base = station.Placement(1., self.center, .95)

    def original_crop(self, left, top, right, bottom):
        self.assertTrue(0 <= left < right <= 3300 and 0 <= top < bottom <= 3300)
        return cv2.cvtColor(self.image[top:bottom, left:right], cv2.COLOR_GRAY2BGR)

    def view(self, scale=1., dx=0., dy=0.):
        x, y = self.center
        mat = np.array([[scale, 0., 639.5-(x-.5)*scale-dx],
                        [0., scale, 359.5-(y-.5)*scale-dy]])
        return cv2.cvtColor(cv2.warpAffine(self.image, mat, (1280, 720)), cv2.COLOR_GRAY2BGR)

    def test_subpixel_and_zoom_refinement_with_occlusion(self):
        for zoom in (1., 1.024, .976):
            image = self.view(zoom, .55, -1.1)
            image[40:165, 170:510] = 80
            rough = station.Placement.resolve(image, self, self.center, scale=1.)
            aligned = rough.refine(image, self, self.center)
            self.assertLess(dist(aligned.center, (1600.+.55/zoom, 1600.-1.1/zoom)), .45)
            self.assertLess(abs(aligned.scale/zoom-1.), .001)
            self.assertEqual(station.stable_pair(self.base, aligned), zoom == 1.)
            point = SimpleNamespace(x=1510., y=1570.)
            self.assertEqual(aligned.action(image, point)[0], "select")

    def test_center_only_does_not_authorize_and_torn_frames_fail(self):
        full = self.view()
        center_only = np.zeros_like(full)
        center_only[160:560, 390:890] = full[160:560, 390:890]
        with self.assertRaisesRegex(Hold, "外围"):
            self.base.refine(center_only, self, self.center)
        torn = full.copy()
        torn[:360] = self.view(dx=20.)[:360]
        with self.assertRaises(Hold):
            station._fit_landmarks(torn, self, self.base, lambda *_: None)

    def test_periodic_central_patch_can_give_a_wrong_perfect_score(self):
        values = np.random.default_rng(2).integers(32, 140, (400, 40), dtype=np.uint8)
        repeated = np.tile(values, (1, 14))[:, :540]
        self.image[1400:1800, 1350:1890] = repeated
        self.image[1400:1800, 1350:1370] = 90
        image = self.view()
        image[160:560, 390:410] = repeated[:, :20, None]
        rough = station.Placement.resolve(image, self, self.center, scale=1.)
        self.assertGreater(rough.score, .999)
        self.assertEqual(rough.center, (1640., 1600.))
        with self.assertRaisesRegex(Hold, "主峰不唯一"):
            rough.refine(image, self, self.center)

    def test_outer_region_can_veto_isolated_wrong_center(self):
        full = self.view()
        outer = self.view(dx=12.)
        outer[160:560, 390:890] = full[160:560, 390:890]
        with self.assertRaisesRegex(Hold, "主峰矛盾"):
            self.base.refine(outer, self, self.center)
