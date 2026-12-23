"""路线对比（tools/compare_routes.py）：在假地图里飞，看用时、传送、扫到、擦碰怎么数。最后一组拿真实地图和软件自己的函数核对，没有数据包就跳过。"""
import math
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import game_data, snap, swept
from src.kibo.route import Route, Stuck, Waypoint
from src.kibo.route_cost import Station
from src.kibo.route_design import Spot
from tests.test_route_design import P, SCALE, ground, sky
from tools import compare_routes as cr


def stop(name, x, y):
    return Station(name, P(x, y), P(x, y), 100.)


def software(stops=(("甲", 100, 512),), **more):
    """假的「软件」：传送点按离得近选，哪里都让去。"""
    gates = [stop(*s) for s in stops]

    def gate(x, y, recorded=False, near=False):
        best = min(gates, key=lambda g: math.dist(g.icon, (x, y)))
        return best if math.dist(best.icon, (x, y)) * SCALE <= (150. if near else 3000.) else None
    return SimpleNamespace(**{**dict(ground=ground(), scale=SCALE, data=None, gate=gate, legal=lambda a, b: True, allowed=None,
                                     trespass=lambda x, y: "", bosses=[], colonies=[]), **more})


def line(*points, step=60.):
    """拐点之间每隔 step 米补一个航点。"""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, round(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return [P(*p) for p in out]


def files(folder, *routes):
    """把几条线存成路线文件。"""
    paths = []
    for k, points in enumerate(routes, 1):
        paths.append(Path(folder) / f"full-test-{k:02d}.json")
        Route(paths[-1].stem, "test", [Waypoint(*p) for p in points], arrive_m=10., replay=True).save(paths[-1])
    return paths


class Fly(unittest.TestCase):
    def test_a_straight_flight(self):
        points = line((140, 512), (640, 512))
        flight = cr.fly("test", ground(), points, P(100, 512), 1, lost=0.)
        self.assertAlmostEqual(flight.seconds, 540 / 9.8 + 3., delta=6.)
        self.assertAlmostEqual(flight.metres, 530., delta=25.)
        self.assertEqual((flight.transfers, flight.hits, flight.stuck), (1, [], []))
        self.assertTrue((np.diff(flight.passed) >= 0).all())
        self.assertAlmostEqual(flight.passed[-1], flight.seconds, delta=.6)
        self.assertGreater(len(flight.looks), flight.seconds)                # 软件每秒看不止一眼
        self.assertLess(flight.looks[-1, 0], flight.passed[-1] + .6)         # 到了最后一个点马上传送，后面不看了
        x = np.interp(flight.passed[3], flight.track[:, 0], flight.track[:, 1]) * SCALE
        self.assertAlmostEqual(x, 140 + 500 * 3 / 8, delta=16.)              # 离航点 10 米内就算到

    def test_same_flight_as_the_simulator_everyone_uses(self):
        """模拟器改了接法，这里没跟着改，排线用的飞行就和验收用的不一样了。"""
        points = line((140, 512), (340, 512), (340, 700))
        world = cr.sim.World(ground(), points[0], np.random.default_rng(7), region="test", lost_per_min=2., hang_per_min=2.)
        there = cr.sim.navigate(Route("一", "test", [Waypoint(*p) for p in points], arrive_m=10., replay=True), ground(), None, block_m=math.inf, world=world)
        here = cr.fly("test", ground(), points, points[0], 7, lost=2., hang=2.)
        self.assertAlmostEqual(here.seconds + cr.MOUNT_S, there["seconds"], places=6)
        self.assertAlmostEqual(here.metres, there["metres"], places=6)

    def test_the_software_keeps_looking_while_it_climbs(self):
        """边飞边升要按住键几秒，主循环停着，软件拿导航读到的位置照样记账（KiboRouteTask._book_while_holding）；少了这些拍，坡上的站位会算漏。"""
        flight = cr.fly("test", ground(lambda x, y: 100. + np.clip(x - 300., 0., 200.) * .4), line((140, 512), (700, 512)), P(100, 512), 1, lost=0.)
        t, x = flight.looks[:, 0], flight.looks[:, 1] * SCALE
        slope = (x[1:] > 250.) & (x[1:] < 500.)
        self.assertLess(np.diff(t)[slope].max(), swept.GAP_S)
        self.assertGreater(np.interp(500., x, flight.looks[:, 3]), 190.)                                           # 真的在边飞边升

    def test_blocked_flight_teleports_and_gives_up_the_point(self):
        """同一个点被困两次就跳过它，每次都传送到断点附近接着飞。"""
        starts = []

        class Stubborn:
            """假的导航：第二个点怎么也飞不过去。"""
            flight, owner_alt = SimpleNamespace(height=0., teleport_pending=False), None

            def __init__(self, world):
                self.world = world

            def walk(self, route, laps, progress, teleported):
                starts.append((round(self.world.x * SCALE), len(route.waypoints)))
                for index in range(len(route.waypoints)):
                    progress(0, index)
                    self.world.sleep(5.)
                    if route.waypoints[index].x == points[1][0]:
                        raise Stuck(index + 1)
        points = [P(200, 512), P(300, 512), P(400, 512)]
        with patch.object(cr.sim, "navigator", lambda world, ground: Stubborn(world)):
            flight = cr.fly("test", ground(), points, P(100, 512), 1, lost=0., landings=lambda x, y: (x, y))
        self.assertEqual(starts, [(100, 3), (300, 2), (400, 1)])
        self.assertEqual((flight.transfers, len(flight.stuck)), (3, 2))
        self.assertAlmostEqual(flight.seconds, 4 * 5. + 2 * cr.TRANSFER_S, delta=.2)
        self.assertAlmostEqual(flight.passed[0], 5., delta=.1)


    def test_a_cut_teleports_and_flies_on(self):
        points = line((140, 512), (340, 512)) + line((640, 512), (840, 512))
        flight = cr.fly("test", ground(), points, P(100, 512), 1, lost=0., landings=lambda x, y: P(600, 512), cuts=(len(points) // 2,))
        self.assertEqual((flight.transfers, flight.stuck, len(flight.jumps)), (2, [], 1))
        self.assertAlmostEqual(flight.seconds, 2 * (240 / 9.2 + 3.) + cr.TRANSFER_S, delta=9.)
        self.assertAlmostEqual(flight.passed[-1] + flight.jumps[0][1], flight.seconds, delta=.6)      # 航点时刻按模拟的钟，少算的那几秒记在 jumps 里
        self.assertLess(flight.metres, 520.)
        half = flight.passed[len(points) // 2 - 1]                          # 切口前最后一个点，是飞到那里的时刻，不是传送以后
        x = np.interp(half - .3, flight.track[:, 0], flight.track[:, 1]) * SCALE
        self.assertAlmostEqual(x, 330., delta=12.)


    def test_flying_into_a_wall_is_counted(self):
        """不管高度一直往前按，撞上 80 米高的直壁：哪一刻、在哪里撞的都要记下来，对比表和排线都靠它。"""
        world = cr._World(ground(lambda x, y: np.where(x > 400., 180., 100.)), P(300, 512), np.random.default_rng(1), region="test")
        world.bumps, world.yaw, world.heading, world.z = [], 90., 90., world.z + 20.
        world.forward(True)
        world.sleep(14.)
        self.assertEqual(len(world.bumps), 1)
        t, x, y = world.bumps[0]
        self.assertAlmostEqual(x * SCALE, 400., delta=2.)
        self.assertAlmostEqual(t, 100. / 9.4, delta=2.)


class Quick(unittest.TestCase):
    def test_quick_tables_give_the_same_numbers(self):
        slow = ground(solids=((480, 400, 540, 600, 150., 160.), (200, 200, 230, 215, 100., 130.)))
        fast, rng = cr.quick(slow), np.random.default_rng(3)
        for x, z in np.vstack([rng.uniform(-530, 530, (400, 2)), [(-33, 111.5), (-31.6, 112.4), (-290, 305), (-511.9, -511.9), (511.9, 511.9)]]):
            self.assertEqual(slow.data.surface.at(x, z), fast.data.surface.at(x, z))
            self.assertEqual(slow.data.solids.intervals(x, z), fast.data.solids.intervals(x, z))
        self.assertTrue(any(slow.data.solids.intervals(x, z) for x, z in ((-33, 111.5), (-290, 305))))


class AsFlown(unittest.TestCase):
    def cut(self, soft, *routes):
        with tempfile.TemporaryDirectory() as folder, patch.object(cr, "software", lambda region: soft):
            return cr.as_flown(files(folder, *routes), shift=False)

    def test_long_route_is_cut_where_the_software_cuts_it(self):
        soft = software(stops=(("甲", 100, 512), ("乙", 600, 540)))
        whole = line((130, 512), (900, 512), (900, 900))
        blocks = self.cut(soft, whole)
        self.assertEqual([b[2].name for b in blocks], ["甲", "乙"])
        self.assertEqual(sum(len(b[1]) for b in blocks), len(whole))
        self.assertLess(math.dist(blocks[1][1][0], P(600, 540)) * SCALE, 60.)

    def test_short_routes_are_flown_whole(self):
        soft = software(stops=(("甲", 100, 512), ("乙", 600, 540)))
        self.assertEqual(len(self.cut(soft, line((130, 512), (900, 512)))), 1)

    def test_planned_routes_are_flown_as_written(self):
        """软件认得出自动排的路线，开飞前不挪点、不切块；同一条线要是录制的就会切。"""
        soft, whole = software(stops=(("甲", 100, 512), ("乙", 600, 540))), line((130, 512), (900, 512), (900, 900))
        with tempfile.TemporaryDirectory() as folder, patch.object(cr, "software", lambda region: soft), patch.object(cr, "_off_hills") as moved:
            path, = files(folder, whole)
            replace(Route.load(path), mesh_metadata={"planner": "route_design"}).save(path)
            (_, points, station, _), = cr.as_flown([path])
            moved.assert_not_called()
            files(folder, whole)
            self.assertEqual(len(cr.as_flown([path])), 2)
            moved.assert_called_once()
        self.assertEqual((len(points), station.name), (len(whole), "甲"))

    def test_next_file_starting_nearby_is_flown_on_without_teleport(self):
        soft = software(stops=(("甲", 100, 512), ("乙", 600, 100)))
        first, near, far = line((130, 512), (500, 512)), line((540, 512), (900, 512)), line((600, 140), (900, 140))
        blocks = self.cut(soft, first, near, far)
        self.assertEqual([(b[0], b[2].name) for b in blocks], [("full-test-01", "甲"), ("full-test-03", "乙")])
        self.assertEqual(len(blocks[0][1]), len(first) + len(near))


class Judge(unittest.TestCase):
    def test_numbers_of_one_run(self):
        soft = software(stops=(("甲", 100, 512), ("乙", 800, 200)), trespass=lambda x, y: "禁飞区" if x * SCALE > 860 else "")
        blocks = [("a", line((140, 512), (400, 512)), stop("甲", 100, 512), False), ("b", line((800, 240), (900, 240)), stop("乙", 800, 200), False)]
        spots = [Spot("一", *P(300, 560), 100.), Spot("一", *P(300, 700), 100.), Spot("二", *P(900, 250), 100.)]
        # 登记点：半路上的、离得远的，和离终点 92 米、刚进范围就传送走的
        rows = [("甲", "某只", *P(300, 560)), ("乙", "某只", *P(300, 700)), ("丙", "某只", *P(482, 512))]
        places = swept.Spots.build(SimpleNamespace(data=soft.ground.data, scale=SCALE), rows)
        asked = []
        with (patch.object(cr, "software", lambda region: soft), patch.object(swept, "spots_for", lambda region: places),
              patch.object(cr, "flown_again", lambda region, left: asked.append(left) or 90.)):
            result = cr.judge("test", blocks, spots, 1, lost=0.)
        self.assertEqual((result["unseen"], result["again"], result["places"]), (2, 2, 3))
        self.assertEqual([[(p.id, round(p.x * SCALE), round(p.y * SCALE), p.z) for p in left] for left in asked], [[("乙", 300, 700, 100.), ("丙", 482, 512, 100.)]])
        self.assertAlmostEqual(result["total"], result["minutes"] + 1.5)                                           # 加上补飞
        self.assertEqual((result["seen"], result["spots"], result["points"], result["all_points"]), (2, 3, 1, 2))   # 有一个站位没扫到，那个刷新点就不算扫全
        self.assertEqual((result["transfers"], result["blocks"], result["hits"], result["stuck"]), (2, 2, 0, 0))
        self.assertAlmostEqual(result["minutes"] * 60, sum(f.seconds for f in result["flights"]) + 2 * cr.TRANSFER_S)
        self.assertGreater(result["wrong"]["禁飞区"], 1.)
        text = cr.row("甲路线", [result, result])
        self.assertEqual(text.count("|"), cr.HEAD.count("|"))
        self.assertIn("2、2 / 3", text)
        self.assertIn(f"| {result['minutes'] + 1.5:.1f} |", text)


class ShutIn(unittest.TestCase):
    """怯影之翼的洞四面是空气墙，跑完由软件传送进去看（teleport.BOSS_PORTS）：不归路线扫，也不算路线漏的。"""

    def spots(self, *stands):
        cr.spots_of.cache_clear()
        self.addCleanup(cr.spots_of.cache_clear)
        with patch.object(snap, "stands", lambda region: stands), patch.object(cr, "software", lambda region: software()):
            return cr.spots_of("xysg")

    def test_what_a_route_must_scan_is_the_official_list_without_the_cave(self):
        found = self.spots(snap.Stand("kiboHabitat.7~0", "某只", 1322., 3160., 101.6), snap.Stand("kiboHabitat.8~0", "另一只", 4000., 4000., 120.),
                           snap.Stand("kiboHabitat.8~1", "另一只", 4010., 4000., 121.))
        self.assertEqual([(s.key, s.name, s.x, s.y, s.z) for s in found], [("8", "另一只", 4000., 4000., 120.), ("8", "另一只", 4010., 4000., 121.)])

    def test_without_the_official_list_it_says_so(self):
        with self.assertRaisesRegex(SystemExit, "刷新点资料"):
            self.spots()

    def test_they_are_not_counted_as_missed(self):
        soft, looks = software(), np.array([(t, *P(300 + 10 * t, 512), 119., 1.) for t in np.arange(0., 20., .5)])
        places = swept.Spots.build(SimpleNamespace(data=soft.ground.data, scale=SCALE), [("甲", "某只", *P(400, 520)), ("乙", "某只", *P(800, 520)), ("丙", "某只", *P(900, 520))])
        with patch.object(swept, "spots_for", lambda region: places), patch.object(cr, "in_caves", lambda region, at: {2}):
            unseen, again, total = cr.ledgers("test", soft, [SimpleNamespace(looks=looks)])
        self.assertEqual((unseen, [(p.id, round(p.x * SCALE)) for p in again], total), (1, [("乙", 800)], 2))

    def test_what_is_left_is_planned_like_the_app_does(self):
        """补飞时间照软件自己的排法估，起飞的传送点也照它挑。"""
        world, left = sky(stations=((100, 512), (800, 200))), [snap.Stand("kiboHabitat.1~0", "某只", *P(800, 260), 100.)]
        soft = SimpleNamespace(gate=lambda x, y: min(world.stations, key=lambda g: math.dist(g.icon, (x, y))))
        cr.open_map.cache_clear()
        self.addCleanup(cr.open_map.cache_clear)
        with patch.object(cr, "software", lambda region: soft), patch.object(cr, "open_sky", lambda region: world):
            self.assertTrue(28. < cr.flown_again("test", left) < 45.)                                       # 从旁边那个传送点过去，几秒就看到
            self.assertEqual(cr.flown_again("test", []), 0.)


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有数据包")          # 只看展开好的。不写在哪找，会把随软件带的包展开到项目自己的 user_data 里
class SameAsTheApp(unittest.TestCase):
    """选传送点、哪里不让去是照抄软件的规矩：软件改了，这里要跟着改。"""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch("src.kibo.data_pack.prepare", return_value=False))

    def test_same_station_and_same_places_to_avoid(self):
        from src.tasks import KiboRouteTask as app
        rng = random.Random(3)
        for region in cr.NAMES:
            soft, task = cr.software(region), app.KiboRouteTask.__new__(app.KiboRouteTask)
            nav = SimpleNamespace(owner_route=SimpleNamespace(region=region), owner_scale=soft.scale)
            for _ in range(40):
                a = rng.uniform(300, 7900), rng.uniform(300, 7900)
                b = a[0] + rng.uniform(-80, 80), a[1] + rng.uniform(-80, 80)
                for recorded in (True, False):
                    theirs, _ = app._select_transfer(task, region, SimpleNamespace(x=a[0], y=a[1]), soft.scale, next_legal=False, into_obstacle=recorded)
                    ours = soft.gate(*a, recorded)
                    self.assertEqual(ours and ours.icon, theirs and (theirs.x, theirs.y))
                self.assertEqual(soft.allowed(a, b), task._exact_allowed(nav, a, b))


if __name__ == "__main__":
    unittest.main()
