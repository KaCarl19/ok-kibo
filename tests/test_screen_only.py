"""只用合成画面跑内置地图的定位循环。小地图、画面读数和时间可以分别控制。"""
from dataclasses import replace
from datetime import datetime
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import test_manual_region as sim
from src.kibo import screen_marker
from src.kibo.kibo_marks import KiboMarks, is_confirmed, is_likely, judge
from src.kibo.map_service import MapService, load_apmap
from src.kibo.records import BEIJING
from bsm import kibo_screen, special_kibo

SCALE = kibo_screen.METERS_PER_PIXEL["xysg"]
SOURCE = "只有画面标记"
NOON = datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()


def fix(x, y=0):
    return sim.loc.Fix("xysg", 1000 + x / SCALE, 1000 + y / SCALE, 1.74, .9, .2)


def flight(t, below=15):
    """从目标东边 20 米处向北飞，镜头一直看着它。"""
    y = 55 - t * 12
    heading = math.degrees(math.atan2(-20, y))
    return fix(20, y), heading, [(.5, round(math.hypot(20, y, below)))]


def approaching(t):
    return fix(0, 60 - 12*t), 0, [(.5, round(math.hypot(60 - 12*t, 18)))]


class WorkerTests(unittest.TestCase):
    def fly(self, seconds, path=approaching, *, standalone=False, icon=lambda t: False, pause=None,
            frozen=False, cost=0., change=None):
        app = load_apmap()
        screen = kibo_screen if standalone else app.kibo_screen
        self.probes, self.batches = [], []
        self.store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: NOON + self.t)
        self.service = MapService(self.store)
        batch = self.service._kibo_batch

        def collect(*args):
            self.batches.append(args)
            batch(*args)

        def step(tracker, frame, now, **kwargs):
            self.t = now
            self.where, app.estimate_heading.return_value, self.readings = path(now)
            tracker.visible = not (pause == "hidden" and now == .75)
            tracker.matchable = False
            if not tracker.visible or pause == "lost" and now == .75:
                return None, "搜索中", None
            if pause == "region" and now >= .75:
                self.where = replace(self.where, region="fls")
            return self.where, "已定位", None

        def locate(*args, **kwargs):
            if not icon(self.t):
                return False, .2, None
            # 小地图坐标反算到固定的一只。
            x, y = sim.loc.CENTER
            return True, .93, (x + (1000-self.where.x)/1.74, y + (1000-self.where.y)/1.74)

        def read(*args):
            self.probes.append(self.t)
            if pause == "fail" and self.t == 0:
                raise RuntimeError("读取失败")
            if cost:
                clock = app.perf_counter.side_effect

                def after():
                    app.perf_counter.side_effect = clock
                    return self.t + cost
                app.perf_counter.side_effect = after
            return self.readings

        samples = [sim.sample(100+i) for i in range(8)]
        frames = [samples[0 if frozen else i % 8] for i in range(round(8 * seconds))]
        with (patch.object(sim, "MapService", return_value=self.service),
              patch.object(self.service, "_kibo_batch", collect),
              patch.object(app.Tracker, "step", step),
              patch.object(app, "kibo_screen", screen),
              patch.object(app.special_kibo, "load_template", return_value=object()),
              patch.object(app.special_kibo, "detect_location", locate),
              patch.object(app.special_kibo, "detect_score", return_value=(False, .1)),
              patch.object(screen, "clamped", return_value=False),
              patch.object(screen, "rim_candidate", return_value=None),
              patch.object(screen, "markers", read)):
            _, _, events = sim.simulate(frames, alerts=True, hz=8, change_at=change)
        self.assertFalse(self.service.worker.special_kibo_failed)
        self.events = events
        return [t for t, name, _ in events if name == "special_kibo"]

    def setUp(self):
        self.t = 0.
        self.screen = load_apmap().kibo_screen
        self.enterContext(patch.object(self.screen, "quiet", "on", create=True))

    def test_pass_is_a_hint_not_a_record(self):
        for below in (15, 35):
            with self.subTest(below=below):
                self.assertEqual([1.], self.fly(5, lambda t: flight(t, below)))
                mark, = self.store.likely()
                self.assertLess(math.dist((1000, 1000), (mark["x"], mark["y"])) * SCALE, 30)
                self.assertEqual((SOURCE, 30, True), (mark["source"], mark["radius"], mark["edge"]))
                self.assertFalse(self.store.marks())
                self.assertFalse(any(e == "special_kibo_record" for _, e, _ in self.events))
                self.assertIn("画面上看到了它头上的标记，大概在这一带，飞近了才知道在哪", self.service.mark_notice("xysg"))
                self.assertTrue(all(len(edge) == 8 and edge[-1] is None for _, _, edges, _, _ in self.batches for edge in edges))

    def test_pasted_and_stationary(self):
        for speed, seconds in ((12, 5), (0, 30)):
            self.assertFalse(self.fly(seconds, lambda t: (fix(speed*t), 0, [(.5, 34)])))
            self.assertFalse(self.batches)
        self.assertFalse(self.fly(3, lambda t: (fix(0), 0, [(.4+.05*t, 34)])))
        self.assertEqual([1.], self.fly(2, lambda t: approaching(min(t*2, 1))))

    def test_not_enough_evidence(self):
        for readings in ([(.5, None)], [], [screen_marker.Spot(.5, 40, False)]):
            self.assertFalse(self.fly(3, lambda t: (fix(t*12), 0, readings)))
            self.assertEqual([0., 1., 2.], self.probes)
        self.assertFalse(self.fly(1, approaching))
        self.assertFalse(self.fly(1.5, lambda t: (fix(t*12), 0, [(.5, [80, 25, 70][int(2*t)])])))
        self.assertFalse(self.fly(3, frozen=True))
        self.assertEqual([0.], self.probes)

    def test_heading(self):
        for bias in (0, 15, 25, 45, 90, None, "turn"):
            def path(t):
                where, _, readings = approaching(t)
                return where, 90*t if bias == "turn" else bias, readings
            with self.subTest(bias=bias):
                self.assertEqual([1.], self.fly(3, path))
                if bias in (0, 15, 25):
                    mark, = self.store.likely()
                    error = math.dist((1000, 1000), (mark["x"], mark["y"])) * SCALE
                    self.assertLess(error, 30)
                else:
                    self.assertFalse(self.store.marks(include_suspect=True))

    def test_reset_between_looks(self):
        for options in (dict(pause="lost"), dict(pause="hidden"), dict(pause="region"), dict(change=6)):
            with self.subTest(options):
                self.assertFalse(self.fly(1.5, **options))
                self.assertEqual(3, len(self.probes))

    def test_do_not_combine_looks_across_a_fight(self):
        def path(t):
            self.screen.held = int(.75 <= t < 1.)
            return approaching(t)
        with patch.object(self.screen, "held", 0):
            self.assertFalse(self.fly(1.5, path))
        self.assertEqual([0, .5, 1], self.probes)

    def test_rate_and_cost(self):
        self.fly(10)
        self.assertEqual([i / 2 for i in range(20)], self.probes)
        self.fly(10, lambda t: (fix(0), None, []))
        self.assertEqual(list(range(10)), self.probes)
        self.fly(10, cost=.2)
        self.assertEqual([0, 2.5, 5, 7.5], self.probes)  # 2.4 秒后第一拍

    def test_the_log_looks_less_often_until_an_icon_shows_up(self):
        """只写日志的时候，图标一次都没出现过就三秒看一眼；出现过、又灭了，照旧每秒看。提醒的那一档不变。"""
        self.screen.quiet = "log"
        nothing = lambda t: (fix(0), None, [])
        self.fly(10, nothing)
        self.assertEqual([0, 3, 6, 9], self.probes)
        self.fly(5, nothing, icon=lambda t: t < .5)
        self.assertEqual([0, .5, 1.5, 2.5, 3.5, 4.5], self.probes)
        self.fly(2, lambda t: (fix(0), None, [(.5, 40)]))
        self.assertEqual([0, .5, 1, 1.5], self.probes, "看到了就跟上")

    def test_log_only(self):
        self.assertEqual("log", screen_marker.WorkerScreen(kibo_screen).quiet)
        self.screen.quiet = "log"
        with self.assertLogs("ok.apmap", "INFO") as logged:
            self.assertEqual([], self.fly(6))
        self.assertLessEqual(len(logged.output), 2)
        self.assertIn("眼", logged.output[0])
        self.assertIn("米", logged.output[0])
        self.assertNotIn("1000", str(logged.output))
        self.assertFalse(self.batches)
        self.assertFalse(self.store.path.exists())
        self.assertFalse(self.service.special_kibo_at)

    def test_gap_and_icon_cadence(self):
        def path(t):
            return approaching(min(5., t-7.) if t >= 7 else 4.)
        def icon(t):
            return t < 7 or t >= 28
        self.assertEqual([.25], self.fly(29, path, icon=icon))
        self.assertEqual(1, len(self.store.marks(include_suspect=True)))
        self.assertTrue(self.store.marks())
        self.assertFalse(self.store.likely())
        self.screen.quiet = "log"
        with self.assertLogs("ok.apmap", "INFO") as logged:
            self.fly(29, path, icon=icon)
        self.assertTrue(any("图标没亮 21" in row and "看了 42 次浮标，读出米数 42 次" in row for row in logged.output), logged.output)
        self.assertTrue(all(not edges for _, _, edges, _, _ in self.batches))
        self.fly(2, icon=lambda t: True)
        before = self.batches
        self.assertEqual([0, .5, 1, 1.5], self.probes)
        self.screen.quiet = ""
        self.fly(2, icon=lambda t: True)
        self.assertEqual([0, .5, 1, 1.5], self.probes)
        self.assertEqual(before, self.batches)

    def test_off_held_and_standalone(self):
        self.fly(2, standalone=True)
        self.assertFalse(self.probes)
        with MapService.icons_only():
            with MapService.icons_only():
                self.assertEqual(2, self.screen.held)
            self.fly(2)
            self.assertFalse(self.probes)
        self.assertEqual(0, self.screen.held)
        self.screen.quiet = ""
        self.fly(2)
        self.assertFalse(self.probes)

    def test_fault_is_local(self):
        with (patch.object(special_kibo.IconTracks, "on_screen", side_effect=TypeError("bad")) as probe,
              self.assertLogs("ok.apmap", "ERROR") as logged):
            self.assertEqual([3.25], self.fly(4, icon=lambda t: t >= 3))
        self.assertEqual(1, probe.call_count)
        self.assertEqual(1, len(logged.output))
        self.assertEqual([0, 3, 3.5], self.probes)
        self.assertTrue(self.store.marks())

    def test_failed_grab_does_not_disable_the_minimap(self):
        with self.assertLogs("ok.apmap", "ERROR") as logged:
            self.assertEqual([3.25], self.fly(4, icon=lambda t: t >= 3, pause="fail"))
        self.assertEqual(1, len(logged.output))
        self.assertEqual([0, 3, 3.5], self.probes)
        self.assertTrue(self.store.marks())

    def test_quiet_logging_is_bounded_across_many_gaps(self):
        self.screen.quiet = "log"
        with self.assertLogs("ok.apmap", "INFO") as logged:
            self.fly(10, lambda t: approaching(2 + 1.5*math.sin(t)), icon=lambda t: t % 2.5 == 0)
        self.assertEqual(2, len(logged.output))
        self.assertTrue(any("图标没亮" in row for row in logged.output))
        self.assertTrue(any("画面标记" in row for row in logged.output))

    def test_a_flicker_does_not_hide_the_long_gap(self):
        """先闪一拍、再空八秒：要的是那八秒。碎的不写，攒着的写最长的。"""
        self.screen.quiet = "log"
        with self.assertLogs("ok.apmap", "INFO") as logged:
            self.fly(24, approaching, icon=lambda t: t in (0, .5) or 9 <= t < 9.5 or t >= 12.5 and t < 13 or t >= 20)
        gaps = [row.split("图标没亮 ")[1] for row in logged.output if "图标没亮" in row]
        self.assertEqual(["8.25", "7.00"], [row.split()[0] for row in gaps], gaps)
        self.assertIn("攒了 2 段", gaps[1])

    def test_a_gap_goes_on_through_a_lost_fix_and_a_fight(self):
        """丢了几拍定位、正在落地去抓，那一段照样算，写明丢过定位。"""
        self.screen.quiet = "log"
        with MapService.icons_only(), self.assertLogs("ok.apmap", "INFO") as logged:
            self.fly(12, approaching, icon=lambda t: t < .5 or t >= 11, pause="lost")
        self.assertTrue(any("图标没亮 10" in row and "中间丢过定位" in row for row in logged.output), logged.output)

    def test_a_marker_held_back_by_the_cooldown_still_speaks_up(self):
        """甲的图标刚提醒过，飞近乙：乙的图标没亮，浮标一直看得到。冷却一到就该响，不能一直往后推。"""
        alerts = self.fly(68, lambda t: approaching(2 + 2 * math.sin(t)) if t >= 55 else (fix(0), 0., []), icon=lambda t: t < 1)
        self.assertEqual(2, len(alerts), alerts)
        self.assertTrue(60 <= alerts[1] < 62, alerts)

    def test_cooldown_not_extended_by_continuous_readings(self):
        def path(t):
            return approaching(2 + 2 * math.sin(t))
        alerts = self.fly(71, path, icon=lambda t: t >= 70)
        self.assertEqual(2, len(alerts), alerts)
        self.assertGreaterEqual(alerts[-1], 70)


class TrackTests(unittest.TestCase):
    def setUp(self):
        self.tracks = special_kibo.IconTracks()

    def test_three_readings_missing_one_heading(self):
        # 114–116 的朝向、横向和米数。用给出的水平距离构造相对位置。
        scale = kibo_screen.METERS_PER_PIXEL["fls"]
        for t, (distance, heading, x, metres) in enumerate(((33, 251.9, 318, 48), (19, 254.3, 350, 37), (10, None, 361, 33))):
            where = replace(fix(0), region="fls", x=1000 + distance/scale)
            self.assertEqual((t == 2, None), self.tracks.on_screen(where, heading, [(x/640, metres)], t, scale))

    def test_one_per_frame_and_nearest(self):
        for t in (0, 0, 1, 2):
            readings = [(.5, 80-12*t), (.5, 55-12*t)]
            heard, spot = self.tracks.on_screen(fix(0, 50-12*t), 0, readings, t, SCALE)
            self.assertEqual(t == 2, heard)
        self.assertAlmostEqual(1000, spot[0])
        self.assertAlmostEqual(1000 + (26-math.sqrt(31**2-18**2))/SCALE, spot[1])
        self.assertIsNone(kibo_screen.place(fix(0), None, (.5, 33)))
        self.assertEqual((1000, 1000), kibo_screen.place(fix(0), 90, (.5, 12)))

    def test_nearest_must_be_within_sixty_metres(self):
        for nearest in (60, 61):
            self.tracks.reset()
            for t in range(3):
                distance = nearest + 20 - 10*t
                heard, spot = self.tracks.on_screen(fix(0, distance), 0, [(.5, distance)], t, SCALE)
            self.assertTrue(heard)
            self.assertEqual(nearest == 60, spot is not None)

    def test_distance_window_and_change(self):
        for t in (0, 1, 2):
            self.assertEqual((t == 2, None), self.tracks.on_screen(fix(6*t), 0, [(.5+t*.025, 78)], t, SCALE))
        self.assertEqual((False, None), self.tracks.on_screen(fix(50), 0, [(.7, 50)], 7.1, SCALE))
        self.assertEqual(2, len(self.tracks.looks))
        self.tracks.on_screen(replace(fix(50), region="fls"), None, [(.5, 33)], 8, SCALE)
        self.assertEqual(1, len(self.tracks.looks))

    def test_inclusive_change_and_travel_thresholds(self):
        for t, x in enumerate((.46, .48, .50)):
            heard, spot = self.tracks.on_screen(fix(6*t), 0, [(x, 36)], t, SCALE)
            self.assertEqual((t == 2, None), (heard, spot))
        self.tracks.reset()
        for t, x in enumerate((.461, .48, .50)):
            self.assertEqual((False, None), self.tracks.on_screen(fix(6*t), 0, [(x, 36)], t, SCALE))

    def test_outside_oval(self):
        sample = sim.sample()
        sample = sample[:, :sample.shape[0]]
        seen = [screen_marker.Seen(x, y, .9, (), 35) for x, y in ((540, 540), (540, 900), (540, 910), (12, 120))]
        with patch.object(screen_marker, "look", return_value=seen):
            readings = screen_marker.markers(sample)
        self.assertEqual((.5, 35), readings[0])
        self.assertEqual([True, True, False, False], [r.inside for r in readings])
        for t in range(4):
            self.assertEqual((False, None), self.tracks.on_screen(fix(t*12), 0, [screen_marker.Spot(.5, 55-10*t, False)], t, SCALE))
        self.assertFalse(self.tracks.looks)

    def test_day_boundary(self):
        boundary = datetime(2030, 1, 2, 4, tzinfo=BEIJING).timestamp()
        monitor = special_kibo.SpecialKiboMonitor()
        for t in range(3):
            with patch.object(special_kibo.time, "time", return_value=boundary-2+t):
                self.assertEqual((False, None), self.tracks.on_screen(*approaching(t), t, SCALE))
                self.assertEqual(t != 1, monitor.once(t))
        self.assertEqual(1, len(self.tracks.looks))

    def test_once_does_not_vote_or_rearm(self):
        monitor = special_kibo.SpecialKiboMonitor()
        self.assertFalse(monitor.update(True, 1.))
        self.assertTrue(monitor.once(5.))
        self.assertFalse(monitor.once(64.9))
        self.assertEqual(5., monitor.last_hit)
        self.assertTrue(monitor.update(True, 75., confirmed=True))


class MarksTests(unittest.TestCase):
    def setUp(self):
        self.now = NOON
        self.store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: self.now)

    def observe(self, offset=0):
        self.now += 1
        return self.store.observe("xysg", 1000+offset/SCALE, 1000., True, source=SOURCE, radius=30, frame_key=self.now)

    def test_likely_then_promoted(self):
        one = self.observe()
        self.assertFalse(is_likely(one))
        two = self.observe()
        self.assertEqual([two], self.store.likely())
        self.assertEqual(0, two["precise_hits"])
        self.assertNotIn("near_at", two)
        self.assertNotIn("arrivals", two)
        self.assertFalse(is_confirmed(two))
        self.now += 1
        star = self.store.observe("xysg", 1050., 1010., False, frame_key=self.now)
        self.assertEqual(one["id"], star["id"])
        self.assertEqual((1050., 1010.), (star["x"], star["y"]))
        self.assertEqual([star], self.store.marks(include_suspect=True))
        self.assertFalse(self.store.likely())

    def test_star_unchanged(self):
        star = self.store.observe("xysg", 1000., 1000., False)
        self.store.say(star["id"], "caught")
        old, = self.store.marks()
        self.now += 20
        version = self.store.version
        with patch.object(self.store, "_save") as save:
            for _ in range(2):
                mark = self.observe(25)
                self.assertEqual(dict(old, float_at=self.now), mark)
                self.assertEqual([mark], self.store.marks())
            save.assert_not_called()
        self.assertEqual(version, self.store.version)
        self.store.delete(star["id"])
        self.assertIsNone(self.observe(39))

    def test_release_and_judge(self):
        self.store.hold()
        self.observe()
        self.observe()
        self.assertFalse(self.store.marks(include_suspect=True))
        self.assertFalse(self.store.release())
        mark, = self.store.likely()
        passes = [[(self.now+20+t, "xysg", 1000, 1000, True) for t in range(5)]]
        self.assertIn("只远远看到过它头上的标记", judge(mark, passes))
        self.store.recheck(passes)
        self.assertFalse(self.store.likely())
        self.assertTrue(self.store.doubted())

    def test_no_stop_or_record_on_the_way_to_eggs_or_chests(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.observe()
        self.observe()
        state = SimpleNamespace(region="xysg", located=True, fix=True, m_per_px=SCALE, x=1000, y=1000, special_kibo=True)
        with patch.object(KiboMarks, "shared", return_value=self.store):
            for name in ("捡蛋", "捡宝箱"):
                task = SimpleNamespace(book=Mock(), log_info=Mock(), config={"发现后": "记录并停止"})
                self.assertFalse(KiboRouteTask._check_kibo(task, state, SimpleNamespace(name=name)))
                task.book.add.assert_not_called()
                task.log_info.assert_not_called()
