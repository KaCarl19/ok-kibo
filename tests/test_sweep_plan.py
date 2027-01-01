"""照扫描范围现排整图路线：一公里见方的假地图，不要本机数据包；真地图的几条没有数据包时跳过。"""
import json
import math
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src.kibo import exact_ground, route_cost, route_optimizer, run_index, scan_range, snap, sweep_plan
from src.kibo.route import Route, Waypoint
from src.kibo.route_design import coast, flown_room, spots_at
from src.kibo.swept import rule_now
from tests.test_route_design import P, SCALE, ground, sky

STATIONS = (100, 512), (900, 512), (512, 100), (512, 900)


def places(count=60, seed=4):
    import random
    rng = random.Random(seed)
    return [snap.Stand(f"kiboHabitat.{k}~0", f"某只{k}", *P(rng.uniform(60, 960), rng.uniform(60, 960)), 100.) for k in range(count)]


def quick():
    """少改几次：看规矩，不看排得多好。"""
    return replace(FULL(), search=800, starts=1, tries=3)


FULL = sweep_plan.live_options


class Plans(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sweep_plan, "live_options", quick))

    def flown(self, made, wanted):
        """照估计飞一遍，每处还富余几米。"""
        s = sky(stations=STATIONS)
        return flown_room(rule_now(), spots_at(s.ground, wanted), SCALE, [coast(s, block.station, block.points).looks for block in made.blocks])

    def test_the_farther_it_sees_the_less_it_flies(self):
        wanted, was = places(), math.inf
        for reach in (100, 200, 500, 1000):
            with self.subTest(reach), scan_range.pretend(reach):
                made, _ = sweep_plan.plan(sky(stations=STATIONS), wanted)
                self.assertEqual((), made.missed)
                self.assertGreaterEqual(self.flown(made, wanted).min(), 0., "每一处都要扫到")
                self.assertLess(made.seconds, was)
                was = made.seconds
        self.assertEqual(1, len(made.blocks), "一千米：站在哪都看得到一大片，飞一段就够")

    def test_same_question_same_answer(self):
        with scan_range.pretend(300):
            one, two = (sweep_plan.plan(sky(stations=STATIONS), places())[0].blocks for _ in range(2))
        self.assertEqual(one, two)

    def test_next_block_starts_well_away(self):
        """上一段的末尾离下一段的起点太近，软件不传送，却照样在空中按一次「退出骑乘」。"""
        with scan_range.pretend(200):
            blocks = sweep_plan.plan(sky(stations=STATIONS), places())[0].blocks
        for a, b in zip(blocks, blocks[1:]):
            self.assertGreater(math.dist(a.points[-1], b.points[0]) * SCALE, 80.)

    def test_only_stations_the_software_would_pick(self):
        with scan_range.pretend(300):
            made, _ = sweep_plan.plan(sky(stations=STATIONS), places(), lambda station, spot: station.name == "传送点2")
        self.assertEqual({"传送点2"}, {block.station.name for block in made.blocks})


class Kept(unittest.TestCase):
    """存着的那一套：条件一样就接着用，有一样变了就重排。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.wanted, self.bosses, self.ground, self.made, self.avoid = places(), [], ground(), 0, None
        real = sweep_plan.plan

        def plan(*args, **more):
            self.made += 1
            return real(*args, **more)
        for target, name, value in ((snap, "places", lambda region: self.wanted), (exact_ground, "ground_for", lambda region, clearance=15.: self.ground),
                                    (route_cost, "open_sky", self.open), (sweep_plan, "chooser", lambda s: None),
                                    (sweep_plan, "plan", plan)):
            self.enterContext(patch.object(target, name, value))
        self.enterContext(patch("src.kibo.goto._grounds", lambda region: self.bosses))
        self.enterContext(patch.object(sweep_plan, "live_options", quick))
        self.enterContext(scan_range.pretend(300))

    def open(self, region, clearance=15., avoid=()):
        self.avoid = avoid
        return sky(stations=STATIONS)

    def test_keeps_further_from_bosses_than_the_bundled_ones(self):
        """现排的没在模拟里修过，转弯会切角：离首领的领地多留十五米。"""
        self.bosses = [((1., 2.), 60.)]
        sweep_plan.make("xysg", root=self.root)
        self.assertEqual([(1., 2., 75.)], self.avoid)

    def test_the_bundled_ones_when_they_are_faster(self):
        """范围只大一点点时，随包那套磨得更好，常常更快：照它的航点飞；它慢的时候飞现排的。"""
        home, gate = self.root / "随包", sky(stations=STATIONS).stations[0]
        folder = home / "assets" / "routes" / "designed"
        folder.mkdir(parents=True)

        def ship(points, station):
            Route("full-test-01", "test", [Waypoint(x, y) for x, y in points], arrive_m=10., replay=True,
                  mesh_metadata={"planner": "route_design", "station": station}).save(folder / "full-test-01.json")
        x, y = gate.spot
        with patch.object(route_optimizer, "ROOT", home):
            for points, station, used in (([(x + 30., y), (x + 60., y)], gate.name, True), ([(x + 2400. * (k % 2), y) for k in range(60)], gate.name, False),
                                          ([(x + 30., y), (x + 60., y)], "没有这个传送点", False)):
                with self.subTest(station=station, points=len(points)):
                    ship(points, station)
                    kept = sweep_plan.make("xysg", 15. + len(points) + len(station), root=self.root)
                    flown = [[(w.x, w.y) for w in Route.load(path).waypoints] for path in kept.files]
                    self.assertEqual(used, flown == [[(round(a, 1), round(b, 1)) for a, b in points]])

    def test_the_bundled_ones_are_not_flown_high(self):
        """离地拉到八十米，平着看得到的就近了，随包那套会漏一片：再快也不用它。"""
        with scan_range.pretend(110), patch.object(sweep_plan, "bundled", side_effect=AssertionError("不该去比")):
            self.assertIsNotNone(sweep_plan.make("xysg", 80., root=self.root))

    def test_new_bundled_routes_are_compared_again(self):
        first = sweep_plan.make("xysg", root=self.root)
        with patch.object(route_optimizer, "_stamp", return_value="换了一套"):
            self.assertNotEqual(first.tag, sweep_plan.make("xysg", root=self.root).tag)

    def test_kept_until_something_changes(self):
        first = sweep_plan.make("xysg", root=self.root)
        self.assertEqual(first, sweep_plan.make("xysg", root=self.root))
        self.assertEqual(1, self.made)
        self.bosses = [((1., 2.), 75.)]                                   # 学到的领地变大了
        self.assertNotEqual(first.tag, sweep_plan.make("xysg", root=self.root).tag)
        self.wanted = self.wanted[:40]
        sweep_plan.make("xysg", root=self.root)
        sweep_plan.make("xysg", 25., root=self.root)
        with scan_range.pretend(500):
            self.assertIsNone(sweep_plan.current("xysg", self.root), "照三百米排的，五百米时不能算数")
            sweep_plan.make("xysg", root=self.root)
        self.assertEqual(5, self.made)

    def test_the_files_fly_like_the_bundled_ones(self):
        kept = sweep_plan.make("xysg", root=self.root)
        self.assertEqual(sorted(kept.files), sorted((self.root / "xysg").glob("full-*.json")))
        for k, path in enumerate(kept.files, 1):
            route = Route.load(path)
            self.assertTrue(route.designed and route.replay)
            self.assertEqual((f"full-xysg-{kept.tag}-{k:02d}", "test", 300.), (route.name, route.region, route.mesh_metadata["scan_m"]))
            self.assertGreaterEqual(len(route.waypoints), 2)

    def test_another_plan_never_takes_files_from_under_a_flight(self):
        """正飞着一套，后台又排好另一套：飞着的那几个文件还得在。放旧了的才清。"""
        flying = sweep_plan.make("xysg", root=self.root)
        other = sweep_plan.make("xysg", 25., root=self.root)
        self.assertNotEqual(flying.tag, other.tag)
        self.assertTrue(all(path.is_file() for path in (*flying.files, *other.files)))
        for path in flying.files:
            os.utime(path, (1., 1.))
        self.wanted = self.wanted[:40]
        sweep_plan.make("xysg", root=self.root)
        self.assertFalse(any(path.is_file() for path in flying.files))
        self.assertTrue(all(path.is_file() for path in other.files))

    def test_changed_while_planning(self):
        """排到一半又改了：照旧的数排的不能存成新的，存着的几米、判据、记号是同一个数。"""
        real, asked = sweep_plan.plan, []

        def plan(sky, places, legal=None, options=None):
            asked.append(options.rule.ball)
            if len(asked) == 1:
                self.enterContext(scan_range.pretend(500))
            return real(sky, places, legal, options)
        with patch.object(sweep_plan, "plan", plan):
            kept = sweep_plan.make("xysg", root=self.root)
        self.assertEqual(([300., 500.], 500.), (asked, kept.reach))
        self.assertTrue(kept.tag.startswith("r500"))

    def test_a_file_in_use_for_a_moment(self):
        """刚写好的文件被杀毒软件占一下：等一等再换，不能整套作废。"""
        real, failed = os.replace, []

        def busy(a, b):
            if len(failed) < 3:
                failed.append(b)
                raise PermissionError("别人正在读")
            return real(a, b)
        with patch.object(sweep_plan.os, "replace", busy):
            self.assertIsNotNone(sweep_plan.make("xysg", 25., root=self.root))
        self.assertEqual(25., sweep_plan.current("xysg", self.root).clearance)

    def test_damaged_or_half_written_is_made_again(self):
        kept = sweep_plan.make("xysg", root=self.root)
        note = self.root / "xysg" / "plan.json"
        good = note.read_text(encoding="utf-8")
        for text in ("{", "[]", json.dumps({**json.loads(good), "files": []}), json.dumps({**json.loads(good), "files": ["没有.json"]})):
            note.write_text(text, encoding="utf-8")
            self.assertIsNone(sweep_plan.ready("xysg", root=self.root))
        self.assertEqual(kept.tag, sweep_plan.make("xysg", root=self.root).tag)
        self.assertEqual(2, self.made)

    def test_the_run_gets_files_or_falls_back(self):
        said = []
        got = sweep_plan.files("xysg", log=said.append, root=self.root)
        self.assertTrue(got and all(path.is_file() for path in got))
        self.assertIn("300 米", said[0])
        again = []
        self.assertEqual(got, sweep_plan.files("xysg", log=again.append, root=self.root))
        self.assertEqual(1, len(again), "排好的直接用，不说正在排")
        with scan_range.pretend(100):
            self.assertEqual([], sweep_plan.files("xysg", log=self.fail, root=self.root), "一百米照旧飞随包那套，一句话都不多说")
        self.ground, said = None, []
        self.assertEqual([], sweep_plan.files("xysg", log=said.append, root=self.root))
        self.assertIn("默认路线", said[-1])

    def test_an_error_never_stops_the_run(self):
        said = []
        with patch.object(sweep_plan, "plan", side_effect=ValueError("这张图没有能起飞的传送点")), self.assertLogs(sweep_plan.logger, "WARNING"):
            self.assertEqual([], sweep_plan.files("xysg", log=said.append, root=self.root))
        self.assertIn("默认路线", said[-1])


class Left(Kept):
    """「让软件规划」：只排今天没看过的，排多久算多久，每一趟重排。"""
    for _name in [name for name in dir(Kept) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.todo, self.said = {spot.id for spot in self.wanted[:12]}, []
        self.enterContext(patch.object(sweep_plan, "unseen", lambda region: self.todo))

    def left(self, minutes=20.):
        self.said.clear()
        return sweep_plan.left_files("xysg", 15., minutes, self.said.append, self.root / "auto")

    def seen(self, files):
        s = sky(stations=STATIONS)
        gates = {gate.name: gate for gate in s.stations}
        looks = []
        for path in files:
            route = Route.load(path)
            looks.append(coast(s, gates[route.mesh_metadata["station"]], [(w.x, w.y) for w in route.waypoints]).looks)
        return flown_room(rule_now(), spots_at(s.ground, self.wanted), SCALE, looks) >= 0.

    def test_only_what_is_left_is_flown(self):
        got = self.left()
        self.assertTrue(got)
        self.assertTrue(self.seen(got)[:12].all())
        self.assertTrue(all(path.name.startswith("left-xysg-") for path in got), "不叫 full-，跑图记录里不会当成飞整张图")
        self.assertIn("12 处没看过", self.said[0])
        self.assertNotIn("时间不够", self.said[-1])

    def test_planned_again_every_time(self):
        first = self.left()
        self.todo = {spot.id for spot in self.wanted[:2]}
        second = self.left()
        self.assertFalse(set(first) & set(second))
        self.assertTrue(all(path.is_file() for path in first), "上一趟的不马上删：可能正在飞")

    def test_no_time_goes_where_it_sees_most(self):
        self.todo = {spot.id for spot in self.wanted}
        with scan_range.pretend(100):
            short, long = self.left(3.), self.left(60.)
            self.assertLess(self.seen(short).sum(), self.seen(long).sum())
        self.left(1.)
        with scan_range.pretend(100):
            self.left(3.)
        self.assertIn("时间不够", self.said[-1])

    def test_nothing_left(self):
        self.todo = set()
        self.assertEqual([], self.left())
        self.assertEqual([], self.said)

    def test_no_terrain_or_an_error_flies_the_usual_route(self):
        self.ground = None
        self.assertIsNone(self.left())
        self.assertIn("默认路线", self.said[-1])
        self.ground = ground()
        with patch.object(sweep_plan, "unseen", side_effect=OSError("账本读不出来")), self.assertLogs(sweep_plan.logger, "WARNING"):
            self.assertIsNone(self.left())
        self.assertIn("默认路线", self.said[-1])


class Choosing(unittest.TestCase):
    """这一趟飞哪一套：范围是一百米飞随包的，别的现排；用户自己放的听他的；没有真实地形的飞录制的。"""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for kind, text in (("designed", '{"replay": true, "n": %d}'), ("full", '{"actions": [%d]}')):
            folder = self.root / "assets" / "routes" / kind
            folder.mkdir(parents=True)
            for k in (1, 2):
                (folder / f"full-fls-{k:02d}.json").write_text(text % k, encoding="utf-8")
        self.asked = []

        def files(region, clearance, log):
            self.asked.append((region, clearance))
            return self.ours
        self.ours = [Path("现排的")]
        self.enterContext(patch.object(sweep_plan, "files", files))

    def choose(self, exact=True, clearance=15.):
        return [path.name for path in route_optimizer.choose(self.root, "fls", exact, lambda text: None, clearance)]

    def test_each_case(self):
        bundled = ["full-fls-01.json", "full-fls-02.json"]
        self.assertEqual((bundled, []), (self.choose(), self.asked))
        with scan_range.pretend(300):
            self.assertEqual(["现排的"], self.choose(clearance=200))
            self.assertEqual([("fls", 80.)], self.asked, "离地几米和任务里一样，最多八十")
            self.ours = []
            self.assertEqual(bundled, self.choose(clearance=None), "没排成的飞随包那套")
            self.ours, self.asked = [Path("现排的")], []
            self.assertEqual((bundled, []), (self.choose(exact=False), self.asked))
            self.choose()
            (self.root / "user_data" / "routes" / bundled[0]).write_text('{"actions": [9]}', encoding="utf-8")
            self.asked = []
            self.assertEqual((bundled, []), (self.choose(), self.asked), "他自己放的听他的")


class Resuming(unittest.TestCase):
    """接着上次跑：换了扫描范围，段号就对不上了，从头跑，不能照老的段号漏一大片。"""

    def run_of(self, *names, region="fls"):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "20261229_120000"
        folder.mkdir()
        (folder / "log.jsonl").write_text("".join(json.dumps({"event": f"弗利斯城邦 第 {k}/6 段：{name}，9 个点"}, ensure_ascii=False) + "\n" for k, name in enumerate(names, 1)), encoding="utf-8")
        index = run_index.RunIndex(root)
        return index, run_index.Run("20261229_120000", regions=(region,), seg=len(names), total=6, ended="stopped")

    def other(self, plan, *names):
        index, run = self.run_of(*names)
        with patch.object(index, "_plan_now", return_value=plan):
            return index._other_order(replace(run, scan=self.scan))

    scan = None

    def test_only_the_same_plan_goes_on(self):
        ours = [f"full-fls-r300ab12cd-{k:02d}.json" for k in (1, 2, 3)]
        self.assertFalse(self.other("r300ab12cd", *ours))
        self.assertTrue(self.other("r300ffffff", *ours), "领地变大了、地形换了，重排过")
        self.assertTrue(self.other("", *ours), "范围改回一百米了")
        bundled = [f"full-fls-{k:02d}.json" for k in (1, 2, 3)]
        self.assertFalse(self.other("", *bundled))
        with scan_range.pretend(300):
            self.assertTrue(self.other("r300ab12cd", *bundled), "上次照一百米飞的随包那套")

    def test_flying_his_own_routes_goes_on(self):
        """范围改成三百米，可是飞的一直是他自己放的那套：和现在是同一个范围，段号照用。"""
        self.scan = 300
        with scan_range.pretend(300):
            self.assertFalse(self.other("r300ab12cd", "full-fls-01.json", "full-fls-02.json"))
            self.assertTrue(self.other("r300ab12cd", "full-fls-r300ffffff-01.json", "full-fls-r300ffffff-02.json"))

    def test_done_in_two_goes_stays_done(self):
        """上午分两次飞齐的，下午范围改大、路线重排：还是飞齐了，不叫他整张再飞。"""
        index, run = self.run_of("full-fls-01.json", "full-fls-02.json")
        half = replace(run, day="2026-12-29", who="", start="2026-12-29 12:00:00")
        index.append(half, replace(half, id="20261229_130000", start="2026-12-29 13:00:00", first=2, seg=6, ended="done"))
        for reach in (100, 300):
            with self.subTest(reach), scan_range.pretend(reach), patch.object(index, "_plan_now", return_value="" if reach == 100 else "r300ab12cd"):
                self.assertTrue(index.flown("fls", "2026-12-29").done)

    def test_the_same_files_over_a_changed_range_join_up(self):
        """两趟飞的都是他自己那套：上午一百米停在第二段，下午改成一百五从第二段接着飞到头，就是飞齐了，不能说停在第无穷大段。"""
        index, run = self.run_of("full-fls-01.json", "full-fls-02.json")
        half = replace(run, day="2026-12-29", who="", start="2026-12-29 12:00:00")
        index.append(half, replace(half, id="20261229_130000", start="2026-12-29 13:00:00", first=2, seg=6, ended="done", scan=150))
        with scan_range.pretend(150), patch.object(index, "_plan_now", return_value=""):
            self.assertEqual(run_index.Flown(True), index.flown("fls", "2026-12-29"))

    def test_two_sets_with_as_many_legs_do_not_join(self):
        """同一天先飞录制那套停在第四段，再飞现排的停在第二段，两套都是六段：下一次从第二段起，不是第四段。"""
        index, run = self.run_of(*(f"full-fls-{k:02d}.json" for k in (1, 2, 3, 4)))
        early = replace(run, day="2026-12-29", who="", start="2026-12-29 12:00:00", scan=200)
        folder = index.root / "20261229_130000"
        folder.mkdir()
        (folder / "log.jsonl").write_text(json.dumps({"event": "弗利斯城邦 第 2/6 段：full-fls-r200ab12cd-02.json，9 个点"}, ensure_ascii=False) + "\n", encoding="utf-8")
        index.append(early, replace(early, id=folder.name, start="2026-12-29 13:00:00", seg=2))
        with scan_range.pretend(200), patch.object(index, "_plan_now", return_value="r200ab12cd"):
            self.assertEqual(run_index.Flown(False, 2), index.flown("fls", "2026-12-29"))

    def test_the_task_asks_again_before_skipping(self):
        """界面说接着第三段，任务飞的却是刚重排的另一套：段号不能用。"""
        ours, theirs = ([Path(f"full-fls-{tag}{k:02d}.json") for k in (1, 2, 3)] for tag in ("r300ab12cd-", ""))
        index, _ = self.run_of(*(path.name for path in ours))
        same = lambda files, region="fls": run_index.same_set(region, files, index.root)
        self.assertEqual((True, False, False), (same(ours), same(theirs), same([Path("full-fls-r300ffffff-01.json")])))
        self.assertTrue(same(theirs, "xysg"), "这张图没飞过，看不出来的照他说的")
        self.assertTrue(run_index.same_set("fls", ours, index.root / "没有"))

    def test_a_wider_run_does_not_count_for_a_narrower_range(self):
        """填成三百米飞完，又改回一百米：今天这张图不能算飞齐了。"""
        index, run = self.run_of("full-fls-r300ab12cd-01.json")
        index.append(replace(run, day="2026-12-29", ended="done", scan=300, who="", start="2026-12-29 12:00:00"))
        with scan_range.pretend(300):
            self.assertTrue(index.flown("fls", "2026-12-29").done)
        self.assertFalse(index.flown("fls", "2026-12-29").done)

    def test_the_mark_now(self):
        index = run_index.RunIndex(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertEqual("", index._plan_now("fls"))
        with scan_range.pretend(300), patch.object(sweep_plan, "current", return_value=None) as asked:
            for _ in range(3):
                self.assertEqual("", index._plan_now("fls"), "没排成，飞的是随包那套")
            asked.assert_called_once()


if __name__ == "__main__":
    unittest.main()
