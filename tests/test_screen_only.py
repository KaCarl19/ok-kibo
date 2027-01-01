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
from src.kibo import look_down, screen_marker
from src.kibo.kibo_marks import KiboMarks, by_eye, is_confirmed, is_likely, is_sure, judge
from src.kibo import snap
from src.kibo.map_service import MapService, load_apmap
from src.kibo.records import BEIJING
from bsm import kibo_screen, special_kibo

SCALE = kibo_screen.METERS_PER_PIXEL["xysg"]
SOURCE, SEEN = "只有画面标记", "照画面标记推的位置"
NOON = datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()


def fix(x, y=0):
    return sim.loc.Fix("xysg", 1000 + x / SCALE, 1000 + y / SCALE, 1.74, .9, .2)


def shown(x, y, view, below=15., tilt=8., metres=None):
    """人在目标东边 x 米、南边 y 米，高出它 below 米，镜头朝 view 度、低着 tilt 度：浮标画在哪，写几米。镜头外面的钉在椭圆边上。"""
    way, down = math.radians(view), math.radians(tilt)
    ahead, right = y * math.cos(way) - x * math.sin(way), -x * math.cos(way) - y * math.sin(way)
    low, deep = below * math.cos(down) - ahead * math.sin(down), 3.87 + below * math.sin(down) + ahead * math.cos(down)
    rim = math.hypot(right / .578, low / .325)
    size = .5 / .586 / deep if deep > 0 and rim * .5 / .586 <= deep else 1 / rim
    u, v = right * size, low * size
    return screen_marker.Spot(.5 + u * 9 / 16, round(math.hypot(x, y, below)) if metres is None else metres, True, look_down.pinned(u, v), (u, v))


def flight(t, below=15):
    """从目标东边 20 米处向北飞过去，镜头朝正北。飞近以后它在脚下、在旁边，浮标钉在画面边上。"""
    y = 55 - t * 12
    return fix(20, y), 0, [shown(20, y, 0, below)]


def approaching(t):
    return fix(0, 60 - 12*t), 0, [shown(0, 60 - 12*t, 0, 18)]


def pasted(t, speed=12, metres=34):
    """粘在屏幕上的一个图案。"""
    return fix(speed * t), 0, [screen_marker.Spot(.5, metres, True, False, (0., 0.))]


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
            self.where, app.estimate_view.return_value, self.readings = path(now)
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
              patch.object(app, "estimate_view", return_value=None),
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

    def test_on_purpose_it_counts(self):
        """专门去看的时候：三眼对得上，提醒一次、标上，写明位置是推的、可能差多少。脚下的、旁边的都一样。"""
        for below in (15, 35):
            with self.subTest(below=below):
                self.assertEqual([1.], self.fly(5, lambda t: flight(t, below)))
                mark, = self.store.marks()
                self.assertLess(math.dist((1000, 1000), snap.where(mark["x"], mark["y"])) * SCALE, 15)
                self.assertEqual((SEEN, True, 0), (mark["source"], mark["edge"], mark["precise_hits"]))
                self.assertGreaterEqual(mark["radius"], 15)
                self.assertFalse(self.store.likely())
                self.assertIn("照它头上的标记标在地图上了", self.service.mark_notice("xysg"))
                self.assertTrue(all(len(edge) == 8 and edge[-1] is None for _, _, edges, _, _ in self.batches for edge in edges))

    def test_passing_by_it_is_only_a_question_mark(self):
        """平常路过：画个「可能还有一只」，不响、不停、不写长期记录。"""
        self.screen.quiet = "hint"
        self.assertEqual([], self.fly(5, flight))
        self.assertFalse(self.store.marks())
        mark, = self.store.likely()
        self.assertLess(math.dist((1000, 1000), snap.where(mark["x"], mark["y"])) * SCALE, 15)
        self.assertEqual(SOURCE, mark["source"])
        self.assertFalse(any(e in ("special_kibo", "special_kibo_record") for _, e, _ in self.events))
        self.assertFalse(self.service.special_kibo_at)
        self.assertIn("画面上看到了它头上的标记，大概在这一带，飞近了才知道在哪", self.service.mark_notice("xysg"))

    def test_an_alert_from_the_marker_is_not_one_beside_him(self):
        """浮标报的那一只可能在几十米外：放哨的（打群落、打眼前这一群）不当成眼前有一只，图标报的照旧。"""
        self.fly(3, flight)
        self.assertTrue(self.service.special_kibo_at)
        self.assertFalse(self.service.beside())
        self.fly(3, flight, icon=lambda t: True)
        self.assertTrue(self.service.beside())

    def test_the_icon_beside_him_is_not_hidden_by_a_marker_after_it(self):
        """图标刚报过眼前有一只，紧接着浮标又报了远处另一只：眼前那只还在，照旧不能当没有。"""
        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: NOON + self.t)
        service = MapService(store)
        service.clock = lambda: NOON + self.t
        with patch.object(service, "_same_day", return_value=True):
            for self.t, edges, near in ((0., (), (("xysg", 1000., 1000., False, .9, "小地图图标推算", 8, None),)), (2., (("xysg", 1400., 1000., True, .4, SEEN, 15, None),), ())):
                service._kibo_batch(service.generation, self.t, edges, near, True)
                self.assertEqual(NOON + self.t, service.special_kibo_at)
                self.assertTrue(service.beside())
            self.t = 11.
            self.assertFalse(service.beside())

    def test_no_popup_for_one_seen_in_passing(self):
        """路过顺眼看到的只画问号，不弹「特殊提示待查看」；专门去看、照标记看到了的照弹。"""
        store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: NOON + self.t)
        service = MapService(store)
        service.special_alerts = alerts = Mock()
        with patch.object(service, "_same_day", return_value=True):
            for self.t, x, source, rang in ((1., 1000., SOURCE, False), (2., 1400., SEEN, True)):
                service._kibo_batch(service.generation, self.t, (("xysg", x, 1000., True, .4, source, 15, None),), (), rang)
        self.assertEqual([0, 1], [len(call.args[2]) for call in alerts.receive.call_args_list])

    def test_pasted_and_stationary(self):
        for speed, seconds in ((12, 5), (0, 30)):
            self.assertFalse(self.fly(seconds, lambda t: pasted(t, speed)))
            self.assertFalse(self.batches)
        self.assertFalse(self.fly(3, lambda t: (fix(0), 0, [screen_marker.Spot(.4+.05*t, 34, True, False, ((.05*t-.1)*16/9, 0.))])))
        self.assertEqual([1.], self.fly(2, lambda t: approaching(min(t*2, 1))))

    def test_not_enough_evidence(self):
        for readings in ([(.5, None)], [], [screen_marker.Spot(.5, 40, False)]):
            self.assertFalse(self.fly(3, lambda t: (fix(t*12), 0, readings)))
            self.assertEqual([0., 1., 2.], self.probes)
        self.assertFalse(self.fly(1, approaching))
        self.assertFalse(self.fly(1.5, lambda t: (fix(t*12), 0, [(.5, [80, 25, 70][int(2*t)])])))
        self.assertFalse(self.fly(3, frozen=True))
        self.assertEqual([0.], self.probes)

    def test_view(self):
        """镜头朝哪边看不出来：左边右边分不清，就不提醒，也不标。量歪一点的照标。"""
        for bias in (0, 8, None):
            def path(t):
                where, view, readings = flight(t)
                return where, None if bias is None else view + bias, readings
            with self.subTest(bias=bias):
                rang = self.fly(3, path)
                self.assertEqual(bias in (0, 8), bool(rang))
                self.assertEqual(bool(rang), bool(self.store.marks(include_suspect=True)))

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

    def test_what_to_do_about_a_marker(self):
        """平常画问号；专门去看的时候当场算数；打着、去抓的时候只写日志，不为它停。"""
        screen = screen_marker.WorkerScreen(kibo_screen)
        self.assertEqual("hint", screen.mode)
        screen.keen = 1
        self.assertEqual("on", screen.mode)
        screen.held = 1
        self.assertEqual("log", screen.mode)
        for quiet, mode in (("log", "log"), ("", "")):
            screen.quiet, screen.held = quiet, 0
            self.assertEqual(mode, screen.mode, "关掉的、只写日志的，专门去看也不变")
        self.screen.quiet = "hint"
        with MapService.looking():
            self.assertEqual("on", self.screen.mode)
            with MapService.icons_only():
                self.fly(3, flight)
                self.assertTrue(self.probes)
                self.assertFalse(self.batches)
        self.assertEqual("hint", self.screen.mode)

    def test_the_marker_he_can_see_right_now(self):
        """到了地方该不该走，要问画面上还看不看得到它的标记。"""
        with patch.object(self.screen, "floating", None, create=True):
            self.assertIsNone(MapService.floating())
            self.fly(3, flight)
            region, metres, spot = MapService.floating(now=self.screen.floating[0] + 1)
            self.assertEqual(("xysg", True), (region, 10 < metres < 60))
            self.assertLess(math.dist((1000, 1000), spot[:2]) * SCALE, 15)
            self.assertIsNone(MapService.floating(now=self.screen.floating[0] + 10))
            self.fly(1, flight)
            _, metres, rough = MapService.floating(now=self.screen.floating[0])
            self.assertLess(math.dist((1000, 1000), rough[:2]) * SCALE, 20, "才两眼：还不算看到，可是知道该朝哪边飞")
            self.assertFalse(self.store.marks(include_suspect=True))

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

    def test_the_cooldown_of_one_does_not_hold_back_the_marker_of_another(self):
        """甲的图标刚提醒过，专门去看乙：乙的图标没亮，浮标看了几眼就飞过去了。照标记看到了就响，等冷却到了它早就不在画面里了。"""
        def path(t):
            if t < 55:
                return fix(0), 0., []
            where, view, readings = approaching(2 + 2 * math.sin(t))
            return replace(where, x=where.x + 200 / SCALE), view, readings             # 乙在甲东边 200 米
        alerts = self.fly(68, path, icon=lambda t: t < 1)
        self.assertEqual(2, len(alerts), alerts)
        self.assertTrue(55 < alerts[1] < 58, alerts)

    def test_a_star_already_seen_up_close_does_not_ring_again(self):
        """旁边那颗星早就看准了，专门去看别处的时候又看到它的标记：不响，也不挪它。"""
        def path(t):
            return (fix(0), 0., []) if t < 65 else approaching(2 + 2 * math.sin(t))
        self.assertEqual([.5], self.fly(75, path, icon=lambda t: t < 1))
        star, = self.store.marks()
        self.assertEqual((1000, 1000), (round(star["x"]), round(star["y"])))

    def test_cooldown_not_extended_by_continuous_readings(self):
        def path(t):
            return approaching(2 + 2 * math.sin(t))
        alerts = self.fly(71, path, icon=lambda t: t >= 70)
        self.assertEqual(2, len(alerts), alerts)
        self.assertGreaterEqual(alerts[-1], 70)


class PlaceTests(unittest.TestCase):
    """几眼浮标合起来，它在世界里哪一处（kibo_screen.whereabouts）。目标在 (1000, 1000)。"""

    def rows(self, *looks, below=20., tilt=8.):
        """looks 每眼 (东边几米, 南边几米, 镜头朝哪边)。"""
        return [(fix(x, y), view, shown(x, y, view, below, tilt)) for x, y, view in looks]

    def off(self, rows):
        x, y, spread = kibo_screen.whereabouts(rows, SCALE)
        return math.dist((1000, 1000), (x, y)) * SCALE, spread

    def test_the_same_numbers_as_the_rest_of_the_program(self):
        from src.kibo import camera_pitch
        self.assertEqual(look_down.RIM, kibo_screen.EDGE)
        self.assertEqual(look_down.BEHIND_M, kibo_screen.BEHIND_M)
        self.assertAlmostEqual(.5 / camera_pitch.HALF_TAN, kibo_screen.FOCAL)

    def test_right_below_and_beside(self):
        """跑图时它多半在脚下，浮标钉在画面下边、旁边：以前这种一律说不出在哪，166 回里只标得出 5 回。"""
        for name, looks in (("正前方", ((0, 60, 0), (0, 48, 0), (0, 36, 0))), ("右边路过", ((-25, 30, 0), (-25, 15, 0), (-25, 0, 0))),
                            ("左后方", ((25, 5, 0), (25, -10, 0), (25, -25, 0))), ("斜着飞", ((40, 40, 300), (30, 34, 300), (20, 28, 300)))):
            for below, tilt in ((8., 1.), (20., 8.), (35., 17.)):
                with self.subTest(name, below=below, tilt=tilt):
                    rows = self.rows(*looks, below=below, tilt=tilt)
                    off, spread = self.off(rows)
                    self.assertLess(off, 15.)
                    self.assertLess(off, max(15., 2 * spread))

    def test_a_turn_on_the_spot(self):
        """站着转镜头：人没动，照它在画面上怎么挪也说得出在哪。"""
        off, _ = self.off(self.rows((30, 40, 300), (30, 40, 340), (30, 40, 20)))
        self.assertLess(off, 12.)

    def test_nothing_in_the_world_fits(self):
        """粘在屏幕上的、随便认错的几眼，世界里没有哪一处对得上。"""
        self.assertIsNone(kibo_screen.whereabouts([(fix(0, 24 * t), 40 * t, screen_marker.Spot(.5, 34 + 2 * t, True, False, (0., 0.))) for t in range(3)], SCALE))
        self.assertIsNone(kibo_screen.whereabouts([(fix(0, 60 - 12 * t), 0, screen_marker.Spot(.5, m, True, False, (u, 0.))) for t, (m, u) in enumerate(((60, .4), (71, -.4), (52, .5)))], SCALE))

    def test_no_view_no_side(self):
        """不知道镜头朝哪边：米数只说得出离航线多远，左边右边分不清，差多少要照实说。"""
        rows = [(at, None, reading) for at, _, reading in self.rows((30, 40, 0), (30, 20, 0), (30, 0, 0))]
        self.assertGreater(self.off(rows)[1], 20.)


class TrackTests(unittest.TestCase):
    def setUp(self):
        self.tracks = special_kibo.IconTracks()

    def look(self, t, where, view, *readings, still=False):
        return self.tracks.on_screen(where, view, list(readings), t, SCALE, still=still)

    def test_three_looks_on_the_way_past(self):
        for t in range(3):
            heard, spot = self.look(t, *flight(t)[:2], *flight(t)[2])
            self.assertEqual(t == 2, heard)
        x, y, radius = spot
        self.assertLess(math.dist((1000, 1000), (x, y)) * SCALE, radius)
        self.assertGreaterEqual(radius, special_kibo.SCREEN_R)

    def test_one_per_frame_and_nearest(self):
        for t in (0, 0, 1, 2):
            far = shown(0, 50 - 12*t, 0, 18)
            heard, spot = self.look(t, fix(0, 50 - 12*t), 0, shown(0, 90 - 12*t, 0, 18), far)
            self.assertEqual(t == 2, heard)
        self.assertLess(math.dist((1000, 1000), spot[:2]) * SCALE, 15)

    def test_heard_but_nowhere(self):
        """米数对得上、可是不知道镜头朝哪边：不说在哪。"""
        for t in range(3):
            heard, spot = self.look(t, fix(30, 40 - 20*t), None, shown(30, 40 - 20*t, 0))
        self.assertEqual((True, None), (heard, spot))

    def test_standing_still_only_when_looking_on_purpose(self):
        """站着转一圈看的时候人不动：镜头转过去了、照样说得通是世界里的一处，就算。镜头没转的不算。平常不这么算。"""
        for still, turn, result in ((True, 40, True), (False, 40, False), (True, 0, False)):
            with self.subTest(still=still, turn=turn):
                self.tracks.reset()
                for t in range(3):
                    heard, spot = self.look(t, fix(30, 40), 300 + turn*t, shown(30, 40, 300 + turn*t), still=still)
                self.assertEqual(result, heard)
                if result:
                    self.assertLess(math.dist((1000, 1000), spot[:2]) * SCALE, 15)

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

    def observe(self, offset=0, source=SOURCE, radius=30, by=1):
        self.now += by
        return self.store.observe("xysg", 1000+offset/SCALE, 1000., True, source=source, radius=radius, frame_key=self.now)

    def suspect(self, x, y, looks=((-60, 0), (-50, 10), (-40, 20))):
        """小地图边上看到过几眼方向的一条，记在离 (1000, 1000) 东边 x 米、南边 y 米；方向都是对着 (1000, 1000) 的。"""
        for east, south in looks:
            self.now += 1
            mark = self.store.observe("xysg", 1000 + x/SCALE, 1000 + y/SCALE, True, source="小地图边缘方向", radius=55,
                                      ray=(1000 + east/SCALE, 1000 + south/SCALE, math.atan2(-east, south)), frame_key=self.now)
        return mark

    def test_one_group_of_three_looks_is_a_question_mark(self):
        """一回就是对得上的三眼。以前要两回才画问号，日志里多半只凑得出一回，等于没画。"""
        one = self.observe()
        self.assertEqual([one], self.store.likely())
        self.assertEqual(0, one["precise_hits"])
        self.assertNotIn("near_at", one)
        self.assertNotIn("arrivals", one)
        self.assertFalse(is_confirmed(one))
        self.now += 1
        star = self.store.observe("xysg", 1050., 1010., False, frame_key=self.now)
        self.assertEqual(one["id"], star["id"])
        self.assertEqual((1050., 1010.), (star["x"], star["y"]))
        self.assertEqual([star], self.store.marks(include_suspect=True))
        self.assertFalse(self.store.likely())

    def test_seen_on_purpose(self):
        """专门去看、三眼对得上的：算看到了，标上，位置写差多少；近处还没看准，打群落、对刷新点都不当它是准的。"""
        mark = self.observe(source=SEEN, radius=18)
        self.assertEqual([mark], self.store.marks())
        self.assertTrue(is_confirmed(mark) and is_sure(mark))
        self.assertFalse(by_eye(mark) or is_likely(mark))
        self.assertEqual((18, SEEN), (mark["radius"], mark["source"]))
        self.assertFalse((mark.get("snap") or {}).get("id"))
        better = self.observe(5, source=SEEN, radius=15)
        self.assertEqual((mark["id"], 15), (better["id"], better["radius"]), "越看越准")
        self.now += 1
        star = self.store.observe("xysg", 1030., 1010., False, frame_key=self.now)
        self.assertEqual((mark["id"], 1030., 1010.), (star["id"], star["x"], star["y"]), "近处看准了就用看准的")
        self.assertTrue(by_eye(star))

    def test_it_is_the_one_he_came_for(self):
        """先前只看到方向，猜错了几十米：方向线都指着这里的，就是它，编号不变，不再剩一个问号。"""
        for source in (SEEN, SOURCE):
            with self.subTest(source):
                self.setUp()
                old = self.suspect(60, 0, looks=((-60, 0), (-50, 2), (-40, 3)))
                self.assertGreater(math.dist((old["x"], old["y"]), (1000, 1000)) * SCALE, 45)
                mark = self.observe(source=source, radius=15)
                self.assertEqual(old["id"], mark["id"])
                self.assertLess(math.dist((1000, 1000), snap.where(mark["x"], mark["y"])) * SCALE, 1)
                self.assertEqual([mark], self.store.marks(include_suspect=True))

    def test_the_spawn_it_was_tied_to_must_agree(self):
        """先前照方向对上的刷新点，离看到的地方太远就不要了；挨着的留着，那个更准。"""
        for source in (SEEN, SOURCE):
            for away, kept in ((40, False), (6, True)):
                with self.subTest(source, away=away):
                    self.setUp()
                    self.suspect(20, 0)
                    self.store.data["marks"][0].update(snap={"id": 7, "x": 1000 + away/SCALE, "y": 1000.}, radius=8, best_radius=8)
                    mark = self.observe(source=source, radius=15)
                    self.assertEqual(kept, bool((mark.get("snap") or {}).get("id")))
                    self.assertLess(math.dist((1000, 1000), snap.where(mark["x"], mark["y"], mark.get("snap"))) * SCALE, 7)

    def test_first_counted_when(self):
        """记的是头一回照标记看到的时刻：后来又看到它，不能让人以为是这一回才看到的。"""
        first = self.observe(source=SEEN)["spotted"]
        self.assertEqual(first, self.observe(source=SEEN, by=300)["spotted"])

    def test_what_he_said_still_counts(self):
        """说过看错了的那一处不再标；说去了没有的，又看到两回就改回还在。"""
        gone = self.observe(source=SEEN)
        self.store.delete(gone["id"])
        self.assertIsNone(self.observe(10, source=SEEN))
        self.setUp()
        away = self.observe(source=SEEN)
        self.store.say(away["id"], "away")
        self.observe(source=SEEN, by=30)
        self.assertNotIn("mine", self.observe(source=SEEN))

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
        self.assertIsNone(self.observe(36))

    def test_a_rough_one_beside_a_star_is_the_star(self):
        """推得不准的那一眼落在星旁边五十米：还是那颗星，不多画一个问号。推得准的才是另一只。"""
        star = self.store.observe("xysg", 1000., 1000., False)
        self.assertEqual(star["id"], self.observe(50, radius=30)["id"])
        self.assertFalse(self.store.likely())
        self.assertNotEqual(star["id"], self.observe(50, radius=15)["id"])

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

    def test_not_taken_back_by_the_same_flight(self):
        """玩家 2026-12-30：飞到跟前，图标给别的图标盖住了，画面上 28 米看得清清楚楚，跑完倒说多半看错了。
        这一趟在画面上看到过的，不拿这一趟说它看错；下一趟专门飞过没看到，才算。"""
        for name, look in (("路过看到的", dict()), ("专门去看的", dict(source=SEEN))):
            with self.subTest(name):
                self.setUp()
                self.observe(**look)
                flight = [(self.now - 60 + t, "xysg", 1000, 1000, True) for t in range(120)]
                self.assertEqual(0, self.store.recheck([flight]))
        self.setUp()
        self.suspect(20, 0)
        self.assertEqual(1, self.store.recheck([[(self.now - 60 + t, "xysg", 1000, 1000, True) for t in range(120)]]), "只有方向的照旧")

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
