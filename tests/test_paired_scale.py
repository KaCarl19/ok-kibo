"""150 合成透视、遮挡、统计和 149 关闭路径。无需本地记录。"""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo.route_sim import SimWorld
from tools.spatial import paired_scale as ps


def simulate(module, missing=0, delay=0, tick=.25):
    """仅模拟器。可额外传入本机安装版纯逻辑模块做差分。"""
    world = SimWorld(missing=missing, obstacle=lambda w: w.time < delay)
    world.mounted = True
    trace = []

    def event(name, value):
        trace.append((world.time, name, value))

    def forward(on):
        event("前进", on)
        world.forward(on)

    def vertical(name, seconds):
        event(name, seconds)
        world.sleep(seconds)
        return seconds

    route = module.Route("回放", "模拟", [module.Waypoint(0, y, mount=True) for y in (0, -90, -180)],
                         actions=[dict(x=0, y=-80, key="up", dur=1.)])
    nav = module.Navigator(world.state, lambda angle: event("转", angle), forward, world.recover,
                           world.sleep, lambda: world.time, lambda msg: event("日志", msg), tick=tick,
                           flight=module.FlightHeight(), climb=lambda s: vertical("升", s),
                           descend=lambda s: vertical("降", s))
    nav._profile_tick = Mock(side_effect=AssertionError("关闭时进入修剪"))
    nav.forward_held = lambda: world.holding
    nav.walk(route)
    nav._profile_tick.assert_not_called()
    return trace, world.y, world.time, world.holding


class ProfileOff(unittest.TestCase):
    def test_no_runtime_switch_or_resource(self):
        for file in ("src/tasks/KiboRouteTask.py", "src/kibo/route.py"):
            source = (ps.ROOT / file).read_text("utf8")
            for key in ("主人高度剖面修剪", "owner_profile", "profile_trim", "profile_safe"):
                self.assertNotIn(key, source)

    def test_replay_without_profile(self):
        trace, y, _, held = simulate(ps.r)
        self.assertLess(y, -170)
        self.assertFalse(held)
        self.assertTrue(any(name == "升" for _, name, _ in trace))


class Scale(unittest.TestCase):
    def test_pitch_translation_and_outliers(self):
        rng = np.random.default_rng(150)
        a = rng.uniform([60, 210], [560, 305], (100, 2))
        for ratio in (.78, 1., 1.45):
            left, right = 145, 161
            ray = ps.ground(a, left)
            b = ps.project(ray*np.exp(1j*math.radians(7))/ratio + .05+.1j, right)
            q = np.column_stack([b.real, b.imag])
            q[:35] = rng.uniform([60, 180], [560, 305], (35, 2))
            z = ps.fit(a, q, left, right, 7)
            self.assertAlmostEqual(z.height, ratio, delta=.01)
            self.assertGreaterEqual(z.zones, 2)
            self.assertLess(z.error, 1.)

    def test_synthetic_image_pair(self):
        rng = np.random.default_rng(151)
        gray = cv2.GaussianBlur(rng.integers(0, 256, (360, 640), dtype=np.uint8), (5, 5), 1.)
        a = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        # 同俯角水平地面。以单位地面模型生成相机升高 20% 后的逆映射。
        y, x = np.indices(gray.shape)
        rays = ps.ground(np.column_stack([x.ravel(), y.ravel()]), 104)
        uv = ps.project(1.2*rays, 104).reshape(gray.shape)
        b = cv2.remap(a, uv.real.astype("f"), uv.imag.astype("f"), cv2.INTER_LINEAR)
        result = ps.estimate(ps.features(a), ps.features(b), 104, 104, 0)
        self.assertAlmostEqual(result.height, 1.2, delta=.03)

    def test_hud_and_mount_excluded(self):
        a = np.random.default_rng(3).integers(0, 256, (360, 640, 3), dtype=np.uint8)
        for x1, x2 in ((52, 249), (391, 563)):
            a[180:310, x1:x2] = 90
        self.assertEqual(ps.features(a), "弱纹理")

    def test_scene_vetoes_and_unknown_pitch(self):
        a = np.full((360, 640, 3), (220, 90, 10), np.uint8)
        self.assertEqual(ps.features(a), "疑水")
        a[:] = 0
        a[:, :, 1] = np.random.default_rng(3).integers(40, 240, a.shape[:2])
        self.assertEqual(ps.features(a), "疑树")
        self.assertIsNone(ps.estimate(None, None, 104, None, 0).height)
        self.assertIsNone(ps.estimate(None, None, 104, 0, 0).height)

    def test_collinear_or_single_patch(self):
        a = np.array([(x, 230.) for x in range(60, 535, 10)])
        self.assertIsNone(ps.fit(a, a, 104, 104, 0).s)
        a = np.random.default_rng(5).uniform([100, 205], [180, 250], (50, 2))
        self.assertIsNone(ps.fit(a, a, 104, 104, 0).s)

    def test_unrelated_images(self):
        rng = np.random.default_rng(19)
        a, b = [ps.features(rng.integers(0, 255, (360, 640, 3), dtype=np.uint8)) for _ in range(2)]
        self.assertIsNone(ps.estimate(a, b, 104, 104, 0).s)

    def test_ties_rejections_and_bins(self):
        self.assertIsNone(ps.spearman([0, 0], [1, 2]))
        self.assertAlmostEqual(ps.spearman([1, 2, 2], [3, 0, 0]), -1)
        self.assertEqual([ps.direction(v) for v in (.8, 1/1.15, 1.15, 1.2, None)], [-1, 0, 0, 1, None])
        self.assertEqual(ps.coverage([None, 0, 0, 9, 8], 10), 3)
        self.assertEqual(ps.coverage([None, 0, 0, 9, 8], 10, 2), 7)

    def test_missing_or_stale_pitch(self):
        with TemporaryDirectory() as name:
            run = Path(name)
            (run/"frames").mkdir()
            (run/"frames/000001.jpg").touch()
            frame = dict(t=1., region="fls", seg="第 1/5 段", located=True, frame=1)
            for dt, region, expected in ((.4, "fls", 104), (.6, "fls", None), (.2, "xysg", None)):
                pose = dict(t=1.-dt, region=region, owner_pitch_px=104)
                (run/"log.jsonl").write_bytes((json.dumps(pose)+"\n"+json.dumps(frame)).encode())
                self.assertEqual(ps.frames(run)[0]["pitch"], expected)
            (run/"log.jsonl").write_bytes(json.dumps(frame).encode())
            self.assertIsNone(ps.frames(run)[0]["pitch"])

    def test_judgement_by_sheet_and_row_not_order(self):
        with TemporaryDirectory() as name, patch("builtins.print"):
            pairs, rows, summary = [], [], []
            for i, label in enumerate(("replay_much_higher", "similar", "cannot_judge"), 1):
                pairs.append((dict(key="fls1", frame=i), dict(path=Path("test/f.jpg"), frame=str(i))))
                rows.append(dict(sheet="a", row=i, verdict=label))
                summary.append(dict(sheet="a", row=i, segment="第 1/5 段", replay=dict(frame=i),
                                    owner=dict(folder="test", frame=str(i))))
            (Path(name)/"summary.json").write_text(json.dumps(dict(run="A", pairs=summary)), "utf8")
            judge = dict(compare_dir=name, run="A", rows=rows[::-1])
            estimates = [ps.Result("可判", s=.5), ps.Result("共识"), ps.Result("可判", s=1.)]
            with patch.object(ps, "compare", wraps=ps.compare) as check:
                ps.human(judge, pairs, estimates, False)
            matrix = ps.compare(check.call_args.args[0])
            self.assertEqual(matrix.tolist(), [[0, 0, 0, 0], [0, 0, 0, 1], [0, 0, 1, 0]])
            pairs[0][1]["frame"] = "0"
            with self.assertRaises(KeyError):
                ps.human(judge, pairs, estimates, False)
