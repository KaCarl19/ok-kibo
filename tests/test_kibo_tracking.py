"""合成小地图及临时存档。不读玩家记录。"""
import json
import math
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from apmap.bsm.render import METERS_PER_PIXEL
from apmap.bsm.special_kibo import (
    CENTER, FRAME_SIZE, IconTracks, SpecialKiboMonitor, detect_location, icon_to_map, load_template,
)
from src.kibo.kibo_marks import KiboMarks
from src.kibo.map_service import MapService


SCALE = METERS_PER_PIXEL["xysg"]


def icon(metres, source="小地图图标推算", edge=False):
    return ("xysg", metres / SCALE, 200., edge, .8, source, 8, None)


class TrackTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "marks.json"
        self.now = 1800000000.
        self.store = KiboMarks(self.path, lambda: self.now)
        self.service = MapService(self.store)
        self.tracks = IconTracks()

    def send(self, t, candidates, frame=None):
        im = np.full((10, 10, 3), round(t*10) if frame is None else frame, np.uint8)
        ready = self.tracks.confirmed(candidates, im, t, SCALE)
        self.service.apply_sightings(ready, t)
        return ready

    def test_scattered_frozen_and_edge_samples_never_make_a_star(self):
        for t in (0, 5, 10):
            self.send(t, [icon(10)])
        self.tracks.reset()
        for t in (11, 11.3, 11.6, 12):
            self.send(t, [icon(10)], frame=1)
            self.send(t, [icon(10, edge=True)])
        self.assertFalse(self.store.marks())
        self.assertFalse(self.path.exists())

    def test_short_track_with_screen_support_alerts_once(self):
        alert = SpecialKiboMonitor()
        self.assertFalse(self.send(1, [icon(10)]))
        self.assertTrue(self.send(1.3, [icon(12, "小地图位置＋画面标记")]))
        self.assertTrue(alert.update(True, 1.3, confirmed=True))
        self.assertFalse(alert.update(True, 1.6, confirmed=True))
        self.assertEqual(len(self.store.marks()), 1)

    def test_isolated_jump_cannot_borrow_votes_to_refresh_an_old_neighbour(self):
        for region in ("xysg", "fls"):
            scale = METERS_PER_PIXEL[region]
            for gap in (5., 5.0001, 8., 12., 15.):
                with self.subTest(region=region, gap=gap):
                    path = self.path.with_name(f"jump-{region}-{gap}.json")
                    store = KiboMarks(path, lambda: self.now)
                    service, tracks = MapService(store), IconTracks()

                    def point(m):
                        return 4021 + .5*m/scale, 3031 + math.sqrt(.75)*m/scale

                    def observe(i, *positions):
                        self.now = 1800000000. + .3*i
                        candidates = [(region, *point(m), False, .8, "小地图图标推算", 8, None)
                                      for m in positions]
                        frame = np.full((10, 10, 3), i, np.uint8)
                        ready = tracks.confirmed(candidates, frame, .3*i, scale)
                        service.apply_sightings(ready, .3*i)
                        return len(ready)

                    def seed(m):
                        return store.observe(region, *point(m), False, now=1799999700., frame_key=-1)

                    live, old = seed(0), seed(gap)
                    for i in range(3):
                        observe(i, 0)
                    self.assertEqual(observe(3, gap), int(gap == 5.))
                    self.assertEqual(observe(4, 0), 1)
                    self.assertIn(old, store.marks())
                    self.assertIn(old, KiboMarks(path, store.clock).marks())
                    if gap >= 12:
                        # 孤立帧过期后，邻居持续出现仍能独立通过确认。
                        self.assertEqual([observe(i, gap, 0) for i in (10, 11, 12)], [0, 0, 2])
                        marks = {m["id"]: m for m in store.marks()}
                        self.assertEqual(set(marks), {live["id"], old["id"]})
                        self.assertEqual(marks[old["id"]]["precise_hits"], old["precise_hits"] + 1)

    def test_alternating_single_peaks_cannot_accumulate_votes_on_an_old_mark(self):
        for gap in (8, 12, 15):
            for paired in (False, True):
                with self.subTest(gap=gap, paired=paired):
                    path = self.path.with_name(f"isolated-{gap}-{paired}.json")
                    self.store = KiboMarks(path, lambda: self.now)
                    self.service = MapService(self.store)
                    self.tracks.reset()
                    self.now = 1800000000.
                    for x in (0, gap):
                        old = self.store.observe("xysg", x/SCALE, 200, False,
                                                 now=self.now-300, frame_key=-1)
                    b = icon(gap, "小地图位置＋画面标记") if paired else icon(gap)
                    for i, label in enumerate("AAABABABA"):
                        self.now += .3
                        ready = self.send(i*.3, [icon(0) if label == "A" else b])
                        self.assertEqual(len(ready), int(i >= 2 and label == "A"))
                    self.assertIn(old, self.store.marks())
                    self.assertIn(old, KiboMarks(path, self.store.clock).marks())
                    # 跳点结束后，持续出现的邻居仍能独立确认。
                    sizes = [len(self.send(i*.3, [b])) for i in (9, 10, 11)]
                    self.assertEqual(sizes, [0, int(paired), 1])

    def test_co_visible_neighbours_can_survive_intermittent_occlusion(self):
        original = None
        for i, label in enumerate("AAAXAXAXABABA"):
            candidates = {"A": [icon(0)], "B": [icon(12)], "X": [icon(12), icon(0)]}
            ready = self.send(i*.3, candidates[label])
            if i == 2:
                original = self.store.marks()[0]["id"]
            if i < 2:
                self.assertFalse(ready)
                continue
            expected = [0, 12] if i == 7 else [12] if label == "B" else [0]
            self.assertEqual([round(e[1]*SCALE) for e in ready], expected, i)
            for mark in self.store.marks():
                x = 0 if mark["id"] == original else 12
                self.assertAlmostEqual(mark["samples"][0][0]*SCALE, x)
                self.assertAlmostEqual(mark["x"]*SCALE, x)
        self.assertEqual(sorted(round(m["x"]*SCALE) for m in self.store.marks()), [0, 12])

    def test_missing_frames_do_not_count_as_a_competing_peak(self):
        sizes = [len(self.send(i*.3, [] if i%2 else [icon(0)])) for i in range(5)]
        self.assertEqual(sizes, [0, 0, 0, 0, 1])

    def test_simultaneous_reentry_after_track_expiry_keeps_original_id(self):
        for region in ("xysg", "fls"):
            scale = METERS_PER_PIXEL[region]
            for gap in (12, 15):
                for reverse in (False, True):
                    with self.subTest(region=region, gap=gap, reverse=reverse):
                        path = self.path.with_name(f"reentry-{region}-{gap}-{reverse}.json")
                        store = KiboMarks(path, lambda: self.now)
                        service, tracks = MapService(store), IconTracks()
                        for i in range(6):
                            old = store.observe(region, 4010, 3010, False, frame_key=i)
                        self.now += 10
                        for i in range(3):
                            observations = [(region, 4010 + m/scale, 3010, False, score,
                                             "小地图图标推算", 8, None)
                                            for m, score in ((1, .65), (1 + gap, .96))]
                            if reverse:
                                observations.reverse()
                            ready = tracks.confirmed(observations, np.full((8, 8), i, np.uint8),
                                                     10 + i*.3, scale)
                        self.assertEqual(len(ready), 2)
                        payload = (service.generation, 10.6, tuple(ready))
                        service.worker = SimpleNamespace(drain=lambda: [("special_kibo_frame", payload)])
                        service.poll()
                        records = {m["id"]: m for m in KiboMarks(path, store.clock).marks()}
                        self.assertEqual(len(records), 2)
                        prior = records.pop(old["id"])
                        self.assertEqual(prior["precise_hits"], old["precise_hits"] + 1)
                        self.assertAlmostEqual((prior["samples"][0][0]-4010)*scale, 1)
                        self.assertAlmostEqual((records.popitem()[1]["x"]-4010)*scale, 1 + gap)

    def test_grouped_observation_rejects_stale_worker_generation(self):
        payload = (self.service.generation - 1, 42., (icon(0), icon(12)))
        self.service.worker = SimpleNamespace(drain=lambda: [("special_kibo_frame", payload)])
        self.service.poll()
        self.assertFalse(self.store.marks())

    def test_moving_animal_does_not_promote_a_nearer_edge_guess(self):
        for t in (1, 1.3, 1.6):
            self.send(t, [icon(0)])
        original, = self.store.marks()
        self.store.observe("xysg", 48/SCALE, 200, True)
        for t in (4, 4.3, 4.6, 5):
            self.send(t, [icon(28)])
        visible, = self.store.marks()
        self.assertEqual(visible["id"], original["id"])
        self.assertEqual(self.store.suspect_count(), 1)

    def test_two_neighbours_can_both_be_visible_across_peak_order_changes(self):
        for i in range(6):
            pair = [icon(0), icon(22)]
            self.send(i*.3, pair[::-1] if i % 2 else pair)
        shown = self.store.marks()
        self.assertEqual(len(shown), 2)
        self.assertEqual(sorted(round(m["x"]*SCALE) for m in shown), [0, 22])
        self.assertEqual(len(KiboMarks(self.path, self.store.clock).marks()), 2)

    def test_old_neighbour_never_steals_short_reconnection(self):
        for region, scale in ((r, METERS_PER_PIXEL[r]) for r in ("xysg", "fls")):
            for gap in (12, 15):
                for order in permutations("ABO"):
                    for sequence in ("AB", "BA"):
                        for shift in (1, 2, 3):
                            with self.subTest(region=region, gap=gap, order=order, seq=sequence, dx=shift):
                                store = KiboMarks(self.path, lambda: self.now)
                                store._save = lambda: None

                                def see(x, t):
                                    return store.observe(region, x/scale, 200, False,
                                                         now=self.now+t, frame_key=t)["id"]

                                ids = {k: see(dict(A=0, B=gap, O=4)[k], -300) for k in order}
                                old = next(m for m in store.marks() if m["id"] == ids["O"])
                                for t in (1, 2, 3, 4):
                                    if t <= 2:
                                        self.assertEqual(see(0, t), ids["A"])
                                    self.assertEqual(see(gap, t), ids["B"])
                                for k in sequence:
                                    self.assertEqual(see(shift if k == "A" else gap, 5), ids[k])
                                self.assertEqual(len(store.marks()), 3)
                                self.assertIn(old, store.marks())

    def test_five_metre_reconnect_is_independent_of_map_and_direction(self):
        for region in ("xysg", "fls"):
            scale = METERS_PER_PIXEL[region]
            for angle in range(0, 360, 30):
                dx = math.cos(math.radians(angle)) / scale
                dy = math.sin(math.radians(angle)) / scale
                for step in (4.9999, 5., 5.0001):
                    with self.subTest(region=region, angle=angle, step=step):
                        store = KiboMarks(self.path, lambda: self.now)
                        store._save = lambda: None

                        def see(m, t):
                            return store.observe(region, 4021 + m*dx, 3031 + m*dy, False,
                                                 now=self.now+t, frame_key=t)["id"]

                        live, old = see(0, -300), see(4, -300)
                        self.assertEqual(see(0, 0), live)
                        self.assertEqual(see(step, 3), live if step <= 5 else old)

    def test_edge_does_not_extend_protection_or_reactivate_old_point(self):
        def see(x, t, edge=False):
            return self.store.observe("xysg", x/SCALE, 200, edge, now=self.now+t, frame_key=t)["id"]

        a, old = see(0, -40), see(4, -40)
        self.assertEqual(see(0, 0), a)
        self.assertEqual(see(4, 1, True), old)
        self.assertEqual(see(3, 2), a)
        self.assertEqual(see(0, 4, True), a)
        self.assertEqual(see(4, 6), old)

    def test_short_reconnection_stays_local_and_does_not_survive_reload(self):
        def see(x, t):
            return self.store.observe("xysg", x/SCALE, 200, False, now=self.now+t, frame_key=t)["id"]

        a, old = see(0, -40), see(8, -40)
        self.assertEqual(see(0, 0), a)
        self.assertEqual(see(7, 1), old)
        self.assertEqual(see(4.5, 2), old)
        self.store = KiboMarks(self.path, lambda: self.now)
        self.assertEqual(see(2, 3), a)

    def test_identity_and_last_observation_after_two_frame_occlusion(self):
        """分别检查每个标记收到的坐标、次数与 ID，不能只检查星标总数。"""
        for gap in (None, 12, 15):
            with self.subTest(separation_m=gap):
                self.store = KiboMarks(self.path.with_name(f"gap-{gap}.json"), lambda: self.now)
                self.service = MapService(self.store)
                self.tracks.reset()
                ids, seen, last = {}, {}, {}
                for frame, shift in enumerate((0, 1, 2, 3, 4, 3, 2, 1, 0, -1, 0)):
                    visible = {"A": shift}
                    if gap is not None:
                        visible["B"] = gap + shift
                    if frame in (4, 5):
                        del visible["A"]
                    candidates = [icon(m) for m in visible.values()]
                    self.send(frame*.3, candidates[::-1] if frame % 2 else candidates)
                    marks = self.store.marks()
                    if frame < 2:
                        self.assertFalse(marks)
                        continue
                    if frame == 2:
                        self.assertEqual(len(marks), len(visible))
                        for key, m in zip(visible, sorted(marks, key=lambda item: item["x"])):
                            ids[key] = m["id"]
                            seen[key] = 0
                    for key, position in visible.items():
                        seen[key] += 1
                        last[key] = position
                    by_id = {m["id"]: m for m in marks}
                    self.assertEqual(set(by_id), set(ids.values()), frame)
                    for key, uid in ids.items():
                        record = by_id[uid]
                        self.assertEqual(record["precise_hits"], seen[key], (frame, key))
                        self.assertAlmostEqual(record["samples"][0][0]*SCALE, last[key],
                                               msg=f"帧 {frame} 目标 {key} 的身份对应错误")
                restored = KiboMarks(self.store.path, self.store.clock).marks()
                self.assertEqual({m["id"] for m in restored}, set(ids.values()))

    def test_return_trip_preserves_both_ids_and_untouched_old_mark(self):
        """经过旧点再折返，两次短遮挡，第二次重现时移动恰好五米。"""
        for region in ("xysg", "fls"):
            scale = METERS_PER_PIXEL[region]
            for gap in (12, 15):
                for reverse in (False, True):
                    with self.subTest(region=region, gap=gap, reverse=reverse):
                        path = self.path.with_name(f"{region}-{gap}-{reverse}.json")
                        self.now = 1800000000.
                        store = KiboMarks(path, lambda: self.now)
                        service = MapService(store)
                        tracks = IconTracks()
                        def point(m):
                            return 4021 + m * .5 / scale, 3031 + m * math.sqrt(.75) / scale

                        def seed(m):
                            return store.observe(region, *point(m), False, now=self.now-300, frame_key=-1)

                        old, a, b = seed(4), seed(0), seed(gap)
                        last = {a["id"]: 0, b["id"]: gap}
                        for frame, shift in enumerate((0, 0, 0, 1, 2, None, None, 5, 6, 7,
                                                       6, 5, 4, 3, 2, 1, 0, None, None, 5, 0)):
                            t = frame * .35
                            self.now = 1800000000. + t
                            visible = {b["id"]: gap + (shift or 0)}
                            if shift is not None:
                                visible[a["id"]] = shift
                            candidates = [(region, *point(m), False, .8, "小地图图标推算", 8, None)
                                          for m in visible.values()]
                            if bool(frame % 2) != reverse:
                                candidates.reverse()
                            image = np.full((10, 10, 3), frame, np.uint8)
                            ready = tracks.confirmed(candidates, image, t, scale)
                            self.assertEqual(len(ready), len(visible) if frame >= 2 else 0)
                            service.apply_sightings(ready, t)
                            if frame >= 2:
                                last.update(visible)
                            records = {m["id"]: m for m in store.marks()}
                            self.assertEqual(set(records), {old["id"], *last})
                            self.assertEqual(records[old["id"]], old)
                            for uid, m in last.items():
                                self.assertLess(math.dist(records[uid]["samples"][0], point(m)), 1e-8)
                        self.assertIn(old, KiboMarks(path, store.clock).marks())

    def test_two_template_peaks_and_no_duplicate_from_one(self):
        template = load_template()
        h, w = template.shape[:2]
        image = np.zeros((*FRAME_SIZE[::-1], 3), np.uint8)
        for i, x in enumerate((100, 170)):
            image[110:110+h, x:x+w] = template
            extra = []
            hit, score, center = detect_location(image, template, extra=extra)
            self.assertTrue(hit)
            self.assertEqual(len(extra), i)
            self.assertEqual(detect_location(image, template), (hit, score, center))

    def test_distinct_close_peaks_survive_horizontal_and_diagonal_overlap(self):
        template = load_template()
        for ratio in (.75, 1., 4/3):
            width, height = (round(v*ratio) for v in FRAME_SIZE)
            side = round(template.shape[0]*height/FRAME_SIZE[1])
            patch = cv2.resize(template, (side, side),
                               interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_LINEAR)
            for dx, dy in ((24, 24), (26, 0), (0, 29), (20, 20), (23, 0)):
                with self.subTest(ratio=ratio, dx=dx, dy=dy):
                    image = np.full((height, width, 3), (25, 60, 18), np.uint8)
                    expected = []
                    for u, v in ((0, 0), (dx, dy)):
                        x, y = round((99+u)*ratio), round((90+v)*ratio)
                        image[y:y+side, x:x+side] = patch
                        expected.append((x+side/2, y+side/2))
                    extra = []
                    hit, score, center = detect_location(image, template, extra=extra)
                    self.assertTrue(hit)
                    self.assertEqual(len(extra), 1)
                    self.assertEqual(detect_location(image, template), (hit, score, center))
                    for xy in expected:
                        self.assertLessEqual(min(np.linalg.norm(np.subtract(p, xy))
                                                 for p in (center, extra[0][1])), 1.5)

    def test_shared_colors_cannot_validate_two_correlation_peaks(self):
        # 人工给出两个高分峰，唯一一块紫色与橙色像素刚好处于重叠部分。
        template = load_template()
        width, height = FRAME_SIZE
        image = np.zeros((height, width, 3), np.uint8)
        hsv = np.zeros_like(image)
        hsv[100:105, 126:137] = (130, 220, 230)
        hsv[105:106, 126:137] = (20, 220, 230)
        image[:] = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        scores = np.zeros((height-37, width-37), np.float32)
        scores[90, 100], scores[90, 126] = .92, .87
        with patch.object(cv2, "matchTemplate", return_value=scores):
            extra = []
            self.assertTrue(detect_location(image, template, extra=extra)[0])
            self.assertEqual(extra, [])

    def test_diagonal_overlap_recovers_only_independently_supported_neighbour(self):
        template = load_template()
        for ratio in (.75, 1., 4/3):
            width, height = (round(n*ratio) for n in FRAME_SIZE)
            side = round(template.shape[0]*height/FRAME_SIZE[1])
            tile = cv2.resize(template, (side, side),
                              interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_LINEAR)
            a, d = round(90*ratio), round(16*ratio)
            image = np.full((height, width, 3), (25, 60, 18), np.uint8)
            image[a:a+side, a:a+side] = tile
            image[a+d:a+d+side, a+d:a+d+side] = tile
            raw = cv2.matchTemplate(image, tile, cv2.TM_CCOEFF_NORMED)
            self.assertLess(raw[a, a], .50)
            extra = []
            primary = detect_location(image, template, extra=extra)
            self.assertEqual(primary, detect_location(image, template))
            self.assertEqual(len(extra), 1)
            self.assertEqual(extra[0][1], (a+side/2, a+side/2))
            self.assertGreaterEqual(extra[0][0], .80)

    def test_weak_peak_needs_both_colors_at_template_locations(self):
        # 总色量和得分一样，仅交换两块颜色的位置。
        hsv = np.zeros((38, 38, 3), np.uint8)
        hsv[6:15, 5:14] = (130, 220, 230)
        hsv[23:32, 24:33] = (20, 220, 240)
        template = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        width, height = FRAME_SIZE
        image = np.zeros((height, width, 3), np.uint8)
        for tile, expected in ((template[::-1, ::-1], False), (template, True)):
            image[90:128, 100:138] = tile
            scores = np.zeros((height-37, width-37), np.float32)
            scores[90, 100] = .56
            with patch.object(cv2, "matchTemplate", return_value=scores):
                self.assertEqual(detect_location(image, template, extra=[])[0], expected)

    def test_faded_peak_needs_both_colors_and_surrounding_chroma(self):
        from apmap.bsm import special_kibo as sk
        tile = load_template()
        hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
        purple = cv2.inRange(hsv, sk.PURPLE_LOWER, sk.PURPLE_UPPER) > 0
        warm = cv2.inRange(hsv, sk.WARM_LOWER, sk.WARM_UPPER) > 0
        for label, mask, expected in (
                ("完整褪色", np.ones_like(warm), True), ("全灰", np.zeros_like(warm), False),
                ("仅紫", purple, False), ("仅橙", warm, False), ("灰底双色碎片", purple | warm, False)):
            with self.subTest(label=label):
                changed = hsv.copy()
                changed[:, :, 1] = np.where(mask, hsv[:, :, 1]*.6, 0).astype(np.uint8)
                image = np.zeros((*FRAME_SIZE[::-1], 3), np.uint8)
                image[80:118, 90:128] = cv2.cvtColor(changed, cv2.COLOR_HSV2BGR)
                extra = []
                hit, score, center = detect_location(image, tile, extra=extra)
                self.assertEqual(hit, expected)
                self.assertFalse(extra)
                if expected:
                    self.assertGreaterEqual(score, .80)
                    self.assertEqual(center, (109., 99.))
                    # 不能越过原有的三张不同画面确认要求。
                    for i in range(3):
                        self.send(i*.3, [icon(0)], frame=1)
                    self.assertFalse(self.store.marks())

    def test_faded_recovery_never_turns_into_second_mark_or_weak_match(self):
        tile = load_template()
        hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
        hsv[:, :, 1] = hsv[:, :, 1]*.6
        image = np.zeros((*FRAME_SIZE[::-1], 3), np.uint8)
        image[80:118, 90:128] = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        image[80:118, 155:193] = tile
        extra = []
        self.assertEqual(detect_location(image, tile, extra=extra)[2], (174., 99.))
        self.assertEqual(extra, [])
        scores = np.zeros((image.shape[0]-37, image.shape[1]-37), np.float32)
        scores[80, 90] = .76
        with patch.object(cv2, "matchTemplate", return_value=scores):
            self.assertFalse(detect_location(image, tile, extra=[])[0])

    def test_weak_peak_with_only_shared_colors_or_wrong_shape_is_rejected(self):
        # 固定提议位置，颜色和可见部分的匹配仍走真实判断。
        from apmap.bsm.special_kibo import _visible_neighbour
        tile = load_template()
        for background in ("empty", "shuffled"):
            image = np.zeros((110, 110, 3), np.uint8)
            if background == "shuffled":
                image[20:58, 20:58] = np.random.default_rng(12).integers(
                    0, 255, tile.shape, dtype=np.uint8)
                # 保留彩色图案中的紫、橙像素，打乱其余结构。
                hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
                keep = ((cv2.inRange(hsv, (115, 71, 121), (150, 255, 255)) |
                         cv2.inRange(hsv, (5, 121, 151), (28, 255, 255))) > 0)
                image[20:58, 20:58][keep] = tile[keep]
            image[36:74, 36:74] = tile
            scores = np.zeros((73, 73), np.float32)
            scores[20, 20] = .45
            self.assertIsNone(_visible_neighbour(image, tile, scores, (36, 36), 1.))

    def test_blurred_single_icon_on_colorful_background_never_splits(self):
        template = load_template()
        rng = np.random.default_rng(130)
        for ratio in (.75, 1., 4/3):
            width, height = (round(v*ratio) for v in FRAME_SIZE)
            size = round(template.shape[0]*height/FRAME_SIZE[1])
            tile = cv2.resize(template, (size, size), interpolation=cv2.INTER_AREA)
            for i in range(8):
                image = rng.integers(0, 240, size=(height, width, 3), dtype=np.uint8)
                x, y = 55+3*i, 62+i
                image[y:y+size, x:x+size] = tile
                if i % 2:
                    image = cv2.GaussianBlur(image, (3, 3), .65)
                extra = []
                self.assertTrue(detect_location(image, template, extra=extra)[0])
                self.assertFalse(extra)

    def test_close_vertical_pair_separates_after_partial_occlusion(self):
        # 低分辨率下，第二张图标覆盖第一张的橙色带，随后错开。
        template = load_template()
        width, height = (round(v*.75) for v in FRAME_SIZE)
        size = round(template.shape[0]*height/FRAME_SIZE[1])
        tile = cv2.resize(template, (size, size), interpolation=cv2.INTER_AREA)
        for i, dy in enumerate((28, 28, 28, 29, 30, 31, 28, 28, 31)):
            image = np.full((height, width, 3), (25, 60+i, 18), np.uint8)
            for y in (round(90*.75), round((90+dy)*.75)):
                image[y:y+size, 74:74+size] = tile
            extra = []
            hit, score, center = detect_location(image, template, extra=extra)
            self.assertTrue(hit)
            candidates = []
            for score, xy in [(score, center), *extra]:
                x, y, edge = icon_to_map(1000, 2000, 1.74, xy, height)
                candidates.append(("fls", x, y, edge, score, "小地图图标推算", 8, None))
            ready = self.tracks.confirmed(candidates, image, i*.3, METERS_PER_PIXEL["fls"])
            self.service.apply_sightings(ready, i*.3)
            self.assertEqual(len(self.store.marks()), 0 if i < 2 else 1 if i < 5 else 2)

    def test_neighbour_reappearing_after_track_expires_keeps_both_ids(self):
        # 两只曾同时出现，随后一只被遮挡超过短时跟踪窗口，重现时峰值顺序改变。
        for i in range(3):
            self.send(i*.3, [icon(0), icon(22)])
        ids = {m["id"] for m in self.store.marks()}
        self.assertEqual(len(ids), 2)
        for i in range(3, 11):
            self.send(i*.3, [icon(i-2)])
        for i in range(11, 16):
            self.send(i*.3, [icon(26), icon(6)])
            self.assertEqual({m["id"] for m in self.store.marks()}, ids)
        self.assertEqual(sorted(m["precise_hits"] for m in self.store.marks()), [4, 14])

    def test_moving_icons_from_minimap_through_visible_marks(self):
        """同一位置附近，先一只来回走，再出现第二只。两个可分辨图标间隔约 22 米。"""
        template = load_template()
        for ratio in (.75, 1.):
            with self.subTest(ratio=ratio):
                width, height = [round(v*ratio) for v in FRAME_SIZE]
                size = round(template.shape[0]*height/FRAME_SIZE[1])
                patch = cv2.resize(template, (size, size), interpolation=cv2.INTER_AREA)
                scale = METERS_PER_PIXEL["fls"]
                store = KiboMarks(self.path.with_name(str(ratio)), lambda: self.now)
                service, tracks = MapService(store), IconTracks()
                first_id = None
                for i, offset in enumerate((-20, -14, -8, -2, -8, -14, -20, -22, -24, -26, -28, -30)):
                    image = np.full((height, width, 3), (15, 64+i, 18), np.uint8)
                    for dx in ([offset] if i < 7 else [offset, offset+42]):
                        x = round((CENTER[0]+dx)*ratio-size/2)
                        y = round((CENTER[1]-35)*ratio-size/2)
                        image[y:y+size, x:x+size] = patch
                    extra = []
                    hit, score, center = detect_location(image, template, extra=extra)
                    self.assertTrue(hit)
                    items = []
                    for score, xy in [(score, center), *extra]:
                        x, y, edge = icon_to_map(1000, 2000, 1.74, xy, height)
                        items.append(("fls", x, y, edge, score, "小地图图标推算", 8, None))
                    service.apply_sightings(tracks.confirmed(items, image, i*.3, scale), i*.3)
                    marks = store.marks()
                    self.assertEqual(len(marks), 0 if i < 2 else 1 if i < 9 else 2)
                    if i == 2:
                        first_id = marks[0]["id"]
                    if first_id:
                        self.assertIn(first_id, [m["id"] for m in marks])

    def test_old_sparse_and_weak_pair_are_reviewable_and_reversible(self):
        first = self.store.observe("xysg", 0, 200, False)
        pair = self.store.observe("xysg", 70/SCALE, 200, False)
        sparse = self.store.observe("xysg", 120/SCALE, 200, False)
        first.update(rays=[[0, 1, 0]], precise_hits=100, last=self.now+30)
        pair.update(x=22/SCALE, rays=[[2, 1, 0]], precise_hits=8, last=self.now+15)
        sparse.update(precise_hits=3, last=self.now+600)
        self.store.data["marks"] = [first, pair, sparse]
        self.store._save()
        before = self.path.read_bytes()
        store = KiboMarks(self.path, self.store.clock)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([m["id"] for m in store.marks()], [first["id"]])
        self.assertEqual(store.suspect_count(), 2)
        self.assertEqual(len(store.marks(include_suspect=True)), 3)
        store.observe("xysg", 120/SCALE, 200, False, frame_key=1)
        self.assertEqual(len(store.marks()), 2)
        self.assertEqual(len(json.loads(self.path.read_bytes())["marks"]), 3)

    def test_no_votes_across_region_reset_or_unrelated_tracks(self):
        for i in range(3):
            self.send(i*.3, [icon(i*20)])
        self.tracks.reset()
        self.send(1, [icon(40)])
        self.send(1.3, [("fls", *icon(40)[1:])])
        self.send(1.6, [icon(40)])
        self.assertFalse(self.store.marks())
