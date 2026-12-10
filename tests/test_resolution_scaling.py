from contextlib import redirect_stdout
import io
import json
import math
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from tools import eval_resolution as ev


class ResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict("sys.modules", {"ok": SimpleNamespace(BaseTask=object)}):
            route = runpy.run_path(str(ev.ROOT / "src/tasks/KiboRouteTask.py"))
        cls.target_matches = staticmethod(route["_transfer_target_matches"])
        cls.loading = staticmethod(route["KiboRouteTask"]._loading_screen)

    def test_transfer_tolerance_at_both_possible_targets(self):
        for w, h in ev.SIZES:
            clicked = (.3, .4)
            for x, y in ((w/2, h/2), (w*clicked[0], h*clicked[1])):
                for offset in (39.99, 40.01, 45):
                    with self.subTest(size=(w, h), offset=offset):
                        self.assertEqual(self.target_matches((x+offset*h/1080, y), clicked, w, h),
                                         offset <= 40)

    def test_1080p_transfer_predicate_matches_old_boundary(self):
        click = (.25, .25)
        for x, y in ((0, 0), (960, 540), (480, 270), (480, 310), (984, 572),
                     (984.0001, 572), (520.0001, 270)):
            previous = math.dist((x, y), (960, 540)) <= 40 or math.dist((x, y), (480, 270)) <= 40
            self.assertEqual(self.target_matches((x, y), click, 1920, 1080), previous)

    def test_loading_white_grid_preserves_1080p_and_scales_at_other_sizes(self):
        for w, h in ev.SIZES:
            frame = np.full((h, w, 3), 250, np.uint8)
            self.assertTrue(self.loading(frame))
            stride = round(16*h/1080)
            frame[stride, stride] = 0
            self.assertFalse(self.loading(frame))
            frame[stride, stride] = 250
            frame[stride+1, stride+1] = 0
            self.assertTrue(self.loading(frame))
        self.assertFalse(self.loading(None))

    def test_resize_uses_unmodified_reference_and_requested_interpolation(self):
        frame = np.random.default_rng(0).integers(0, 256, (1080, 1920, 3), np.uint8)
        self.assertIs(ev.resize(frame, ev.BASE), frame)
        for size in ev.SIZES[1:]:
            method = cv2.INTER_AREA if size[0] < 1920 else cv2.INTER_CUBIC
            np.testing.assert_array_equal(ev.resize(frame, size), cv2.resize(frame, size, interpolation=method))

    def test_latest_three_nonempty_recordings_and_uniform_sample(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ev, "RUNS", Path(folder)):
            for run in range(5):
                dest = Path(folder) / f"20261210_00000{run}" / "frames"
                dest.mkdir(parents=True)
                for i in range(11 if run < 4 else 0):
                    (dest / f"{i:06}.jpg").touch()
            selected = ev.select_frames(3)
            self.assertEqual(list(selected), [f"20261210_00000{i}" for i in (3, 2, 1)])
            self.assertEqual(list(selected.values()), [["000000.jpg", "000005.jpg", "000010.jpg"]]*3)
            self.assertEqual(ev.uniform([10, 20, 30], 1), [20])

    def test_cli_report_keeps_native_and_proxy_sources_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = root / "runs/20261210_000000/frames"
            frames.mkdir(parents=True)
            for i, size in enumerate((ev.BASE, (640, 360), (300, 300))):
                w, h = size
                ok, jpg = cv2.imencode(".jpg", np.zeros((h, w, 3), np.uint8))
                self.assertTrue(ok)
                (frames / f"{i:06}.jpg").write_bytes(jpg.tobytes())
            with (patch.object(ev, "RUNS", root/"runs"), patch.object(ev, "OUTPUT", root/"out"),
                  patch.object(ev, "local_atlases", return_value={}),
                  patch.object(ev.susu, "load", return_value=None),
                  patch.object(ev, "load_ocr", side_effect=ImportError("测试")),
                  patch("sys.argv", ["eval_resolution.py", "--max-frames", "3"]),
                  redirect_stdout(io.StringIO()) as output):
                self.assertEqual(ev.main(), 0)
            report = json.loads((root/"out/report.json").read_text(encoding="utf8"))
            self.assertEqual(report["source_counts"], {"1920×1080": 1, "640×360": 1})
            self.assertEqual(report["skipped"], {"非16:9": 1})
            self.assertIn("代理基线", output.getvalue())
            for sizes in report["tables"].values():
                for metrics in sizes.values():
                    self.assertEqual(metrics["小地图定位"]["failure_rate"], 1)
                    self.assertEqual(metrics["地图标题"]["n"], 0)
                    self.assertEqual(metrics["传送点盲查"]["n"], 1)

    def test_no_double_failure_credit_and_cross_region_is_disagreement(self):
        s = ev.Counts()
        for a, b in ((None, None), (("fls", 1, 2), None), (("fls", 1, 2), ("xysg", 1, 2)),
                     (("fls", 1, 2), ("fls", 4, 6))):
            s.add("小地图定位", a, b)
        r = s.summary("小地图定位")
        self.assertEqual((r["n"], r["denominator"], r["agreed"], r["error_pairs"]), (4, 3, 1, 1))
        self.assertEqual(r["failure_rate"], .5)
        self.assertEqual(r["mean_error"], 5*ev.METERS_PER_PIXEL["fls"])
        self.assertEqual(ev.difference("视角偏航", 179, -179), 2)
        self.assertIsNone(ev.Counts().summary("地图标题")["agreement"])

    def test_synthetic_special_icon_across_sizes(self):
        template = ev.special_kibo.load_template()
        frame = np.zeros((1080, 1920, 3), np.uint8)
        circle = ev.prior_circle(*ev.BASE)
        x, y, _, _ = ev.roi_bounds(*circle)
        mini = ev.crop_roi(frame, ev.roi_bounds(*circle))
        side = round(template.shape[0] * mini.shape[0]/290)
        frame[y+100:y+100+side, x+70:x+70+side] = cv2.resize(template, (side, side))
        for size in ev.SIZES:
            mini = ev.crop_roi(ev.resize(frame, size), ev.roi_bounds(*ev.prior_circle(*size)))
            self.assertTrue(ev.special_kibo.detect(mini, template), size)

    def test_worker_and_four_sizes_read_on_screen_icon_outside_minimap(self):
        from PIL import Image, ImageDraw, ImageFont
        from src.kibo.map_service import load_apmap
        detector = load_apmap().kibo_screen
        self.assertIs(detector.marker, ev.screen_marker.marker)
        try:
            font = ImageFont.truetype("arial.ttf", 20)
        except OSError:
            self.skipTest("合成距离字条需要 Arial")
        template = ev.special_kibo.load_template()
        base = np.zeros((1080, 1920, 3), np.uint8)
        base[330:370,940:980] = cv2.resize(template, (40, 40))
        img = Image.fromarray(base)
        ImageDraw.Draw(img).text((938,367), "75m", font=font, fill="white")
        base = np.asarray(img)
        for size in ev.SIZES:
            frame = ev.resize(base, size)
            result, bounds = ev.screen_marker.locate(frame, template, minimap_circle=ev.prior_circle(*size))
            self.assertIsNotNone(result)
            self.assertAlmostEqual(result[0], .5, places=2)
            self.assertTrue(0 < result[1] <= 100)
            if size == ev.BASE:
                self.assertEqual(result, ev.kibo_screen.marker(base, template))
            else:
                self.assertLessEqual(abs((bounds[0]+bounds[2])/2 - size[0]/2), 2)
            scale = size[1]/1080
            self.assertIsNone(detector.marker(frame, template, minimap_circle=(960*scale,350*scale,80*scale)))

    def test_weak_template_peak_requires_corroborating_digits_and_preserves_external_ocr(self):
        strip = np.full((38,75,3), 130, np.uint8)
        dist = ev.screen_marker._distance
        with patch.object(ev.screen_marker.kibo_screen, "read_digits", side_effect=[7, 5, None, None, None]):
            self.assertIsNone(dist(strip, [strip], .51, None))
        with patch.object(ev.screen_marker.kibo_screen, "read_digits", side_effect=[7, 5, 5]):
            self.assertEqual(dist(strip, [strip], .51, None), 5)
        with patch.object(ev.screen_marker.kibo_screen, "read_digits", return_value=None):
            self.assertEqual(dist(strip, [strip], .7, lambda s: " 31 米 "), 31)
            self.assertIsNone(dist(strip, [strip], .7, lambda s: "101m"))

    def test_marker_manifest_snapshot_excludes_thumbnails_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ev, "RUNS", Path(tmp)):
            run = "20261210_111111"
            folder = Path(tmp)/run
            (folder/"frames").mkdir(parents=True)
            for filename, (w,h) in [("frames/1.jpg",(640,360)),("frames/2.jpg",(640,360)),
                                    ("probe_0001.jpg",ev.BASE),("other.png",ev.BASE)]:
                img = np.zeros((h,w,3), np.uint8)
                (folder/filename).write_bytes(cv2.imencode(Path(filename).suffix, img)[1].tobytes())
            frames = ev.marker_paths({"processed": {run: ["1.jpg","1.jpg"]}})
            self.assertEqual({p.relative_to(folder).as_posix() for p in frames},
                             {"frames/1.jpg","probe_0001.jpg","other.png"})
            labels = []
            report = ev.marker_eval(frames, labels)
            self.assertEqual(len(labels), 3)
            self.assertTrue(all(not row["positive_1080p"] for row in labels))
            self.assertEqual(report[ev.dimensions(ev.BASE)], [[2,0,0,0]]*4)

    def test_native_chinese_title_and_takeoff_hint(self):
        from PIL import Image, ImageDraw, ImageFont
        try:
            font = ImageFont.truetype("msyh.ttc", 28)
        except OSError:
            self.skipTest("本机没有合成中文 HUD 使用的微软雅黑字体")
        canvas = Image.new("RGB", ev.BASE, (50, 59, 72))
        draw = ImageDraw.Draw(canvas)
        draw.text((46, 25), "冒险地图", font=font, fill="white")
        draw.text((1460, 675), "双击空格起飞", font=font, fill="white")
        base = cv2.cvtColor(np.asarray(canvas), cv2.COLOR_RGB2BGR)
        with tempfile.TemporaryDirectory() as tmp, patch.object(ev, "OUTPUT", Path(tmp)):
            try:
                engine = ev.load_ocr()
            except ImportError:
                self.skipTest("本机缺少离线 OCR")
            for size in ev.SIZES:
                frame = ev.resize(base, size)
                self.assertEqual(ev.read_text(engine, frame, 0, 0, .25, .085), "冒险地图", size)
                self.assertEqual(ev.read_text(engine, frame, .7, .5, 1, .85), "双击空格起飞", size)

    def test_transfer_projection_of_same_point_on_registered_synthetic_map(self):
        # 由纹理底图生成 1080p 的冒险地图视口，确实调用两级配准和世界坐标投影。
        noise = np.random.default_rng(12).integers(0, 256, (256, 256, 3), dtype=np.uint8)
        atlas_image = cv2.resize(noise, (2048, 2048), interpolation=cv2.INTER_CUBIC)
        atlas = SimpleNamespace(display={8: cv2.resize(atlas_image, (256, 256), interpolation=cv2.INTER_AREA)},
                                original_crop=lambda l, t, r, b: atlas_image[t:b, l:r])
        point = SimpleNamespace(region="fls", x=1054, y=1014, category="transfer", sub="transfer", sid="fixture")
        points = SimpleNamespace(points=[point])
        # scale=.75 是 1920 档的默认搜索比例之一。
        matrix = np.float32([[.75, 0, 960-1024*.75], [0, .75, 540-1024*.75]])
        frame = cv2.warpAffine(atlas_image, matrix, ev.BASE)
        for size in ev.SIZES:
            hit = ev.transfer_icon(ev.resize(frame, size), {"fls": atlas}, points)
            self.assertIsNotNone(hit, size)
            self.assertEqual(hit[0], "fixture")
            self.assertLessEqual(math.dist(hit[1:], (982.5, 532.5)), 3, size)
