"""宣传片时间线、事件和匿名遮挡的离线回归；仅使用合成数据。"""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from tools.video import edl
from tools.video.build import EventClock, HOLD, Source, cover_uid, transition
from tools.video.hud import Telemetry, render_hud


def example():
    shots = []
    for end in edl.SECTION_BEATS[1:]:
        shots.append({
            "end_beat": end, "source": {"kind": "image", "path": "scene.jpg", "in": 0, "out": 12},
            "title": "画面", "caption": "字幕", "layout": "safety" if end == 213 else "end" if end == 256 else "flight",
            "overlays": [], "transition": "cut",
        })
    return {"version": 1, "music": "bgm.wav", "scenes": shots}


class TestEdl(unittest.TestCase):
    def test_schema_load_and_frames(self):
        plan = example()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"edl.json"
            path.write_text(json.dumps(plan), encoding="utf-8-sig")
            self.assertEqual(edl.load(path), plan)
        cuts = [edl.frame_at(b) for b in edl.SECTION_BEATS]
        self.assertEqual(cuts, [0, 900, 1800, 2700, 3600, 4809, 5991, 7200])
        self.assertGreaterEqual(cuts[-2]-cuts[-3], 3*edl.FPS)
        for beat in range(257):
            self.assertLessEqual(abs(edl.frame_at(beat)-beat*60/128*60), .5)

    def test_reject_invalid(self):
        for i, edits in [(0, {"end_beat": 32.5}), (1, {"end_beat": 32}),
                         (2, {"end_beat": 97}), (0, {"title": "零封号风险"}),
                         (0, {"caption": "C:/Users/example"}), (0, {"overlays": ["hud"]}),
                         (0, {"layout": "split"}), (5, {"layout": "flight"}),
                         (6, {"layout": "flight"}), (0, {"unused": 42})]:
            with self.subTest(edits=edits):
                plan = example()
                plan["scenes"][i].update(edits)
                with self.assertRaises(ValueError):
                    edl.validate(plan)
        for value in (0, -1, float("nan"), float("inf"), True):
            plan = example()
            plan["scenes"][0]["source"]["out"] = value
            with self.assertRaises(ValueError):
                edl.validate(plan)

    def test_local_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            folder = base/"video"
            folder.mkdir()
            (base/"outside.jpg").touch()
            (folder/"still.jpg").touch()
            with patch.object(edl, "VIDEO", folder):
                self.assertEqual(edl.asset(folder, "still.jpg", "image"), folder/"still.jpg")
                for name in ("../outside.jpg", "https://example.org/still.jpg", str(folder/"still.jpg")):
                    with self.assertRaises(ValueError):
                        edl.asset(folder, name, "image")

    def test_telemetry_is_causal(self):
        rows = [{"t": 0, "region": "a", "located_fix": True, "x": 1, "y": 1, "type": "flight", "height": 50},
                {"t": 1, "event": "触地实测约 51 米（估算 50 米）"},
                {"t": 2, "event": "前方地形上升或有岩障，调整巡航高度"},
                {"t": 3, "event": "发现特殊奇波 @ (10, 11)，已记录"},
                {"t": 4, "region": "b", "located": True, "x": 31, "y": 32},
                {"t": 5, "region": "a", "located": True, "x": 22, "y": 23}]
        tel = Telemetry(rows, "a")
        self.assertIsNone(tel.data["find"].latest(2.99))
        self.assertEqual(tel.data["find"].latest(3), (10, 11))
        self.assertEqual(tel.data["touch"].latest(2), "触地实测 51 米")
        self.assertIsNotNone(tel.data["terrain"].latest(3))
        self.assertIsNone(tel.data["height"].latest(15, 12))
        self.assertEqual(list(tel.lines(0, 5, lambda x, y: (x, y))), [[(1, 1)], [(22, 23)]])
        layer = render_hud(tel, 3, discovery=True)
        self.assertEqual(layer.shape, (1080, 1920, 4))
        self.assertEqual(layer[0, 0, 3], 0)
        self.assertEqual(layer[130, 75, 3], 255)

    def test_freeze_and_ping_use_same_clock(self):
        timer = EventClock(10, 30, 12, [5, 12, 20, 30])
        for cue, timestamp in timer.holds:
            self.assertEqual(timer.sample(cue), (timestamp, 0))
            t, focus = timer.sample(cue+HOLD/2)
            self.assertEqual(t, timestamp)
            self.assertAlmostEqual(focus, .5)
        self.assertAlmostEqual(timer.sample(12)[0], 30)
        with self.assertRaises(ValueError):
            EventClock(0, 10, 1, [1])

    def test_privacy_before_transform_and_transition(self):
        for shape in ((540, 960), (720, 1280), (1080, 1920)):
            with self.subTest(shape=shape):
                rgb = np.full((*shape, 3), 255, np.uint8)
                covered = cover_uid(rgb)
                self.assertTrue((covered[-5, 30] == [16, 28, 37]).all())
                self.assertTrue((covered[0, 0] == 255).all())
                if shape[-1] == edl.WIDTH:
                    for mode in ("crossfade", "whip"):
                        mixed = transition(covered, covered, 3, mode)
                        self.assertEqual(mixed.shape, covered.shape)

    def test_clip_in_out_and_hold(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            base = Path(tmp).resolve()
            filename = base/"sample.avi"
            writer = cv2.VideoWriter(str(filename), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
            self.assertTrue(writer.isOpened())
            for i in range(10):
                writer.write(np.full((48, 64, 3), 20*i, np.uint8))
            writer.release()
            spec = {"kind": "clip", "path": "sample.avi", "in": .3, "out": .8}
            with patch.object(edl, "VIDEO", base):
                source = Source(spec, base, stack)
                first = source.at(0)
                self.assertAlmostEqual(int(first[0, 0, 0]), 60, delta=3)
                self.assertIs(source.at(0), first)
                self.assertAlmostEqual(int(source.at(.9)[0, 0, 0]), 140, delta=3)
                self.assertTrue((first[-1, 2] == [16, 28, 37]).all())
                with self.assertRaises(ValueError):
                    Source({**spec, "out": 20}, base, stack)
