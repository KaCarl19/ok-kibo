"""小地图上同时有两只特殊奇波：两只都要记下来，各在各的位置；只有一只的，不能记成两只。全是造出来的画面和方向。"""
import json
import math
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import patch

import test_manual_region as sim
from apmap.bsm import kibo_screen, special_kibo
from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo.kibo_marks import KiboMarks, is_confirmed, is_over
from src.kibo.map_service import MapService, load_apmap
from src.kibo.screen_marker import WorkerScreen

REGION, RIM_M = "fls", 43.                # 离人 43 米以外的图标都夹在小地图边上，只看得出方向
S = METERS_PER_PIXEL[REGION]
HOME = 4000., 4000.


def at(east, south):
    """离 HOME 往东、往南几米 → 底图像素。"""
    return HOME[0] + east / S, HOME[1] + south / S


class Flight:
    """真的 KiboMarks，照真的换算喂：每秒四拍，图标闪没了的那几拍两只一起没有，叠在一起的两个图标只认得出一个。"""

    def __init__(self, test, wobble=1.5, spawns=()):
        folder = TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.now, self.random, self.wobble = 1800000000., random.Random(7), wobble
        points = {number: at(*spot) for number, spot in enumerate(spawns, 1)}              # 刷新点，十米以内的对得上

        def snap(region, spots):
            near = min(points, key=lambda n: math.dist(points[n], spots[0]))
            return {"id": near} if math.dist(points[near], spots[0]) * S <= 10 else {}
        self.store = KiboMarks(Path(folder.name) / "marks.json", lambda: self.now, snap if points else None)
        self.service = MapService(self.store)
        self.beat = 0

    def go(self, path, kibos, speed=15.):
        """沿 path（离 HOME 几米的几个点）飞过去，kibos 是 [(东, 南)]。"""
        for a, b in zip(path, path[1:]):
            steps = max(1, round(math.dist(a, b) / speed * 4))
            for k in range(steps):
                self.look(a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps, kibos)
        return self

    def look(self, east, south, kibos):
        self.now, self.beat = self.now + .25, self.beat + 1
        if self.beat % 6 >= 4:
            return
        fix = NS(region=REGION, **dict(zip("xy", at(east, south))))
        edges, near, drawn = [], [], []
        for e, s in kibos:
            away = math.dist((e, s), (east, south))
            if not 1. < away <= 98.:
                continue
            angle = math.atan2(e - east, south - s) + math.radians(self.random.gauss(0, self.wobble))
            reach = min(away, RIM_M)
            spot = math.sin(angle) * reach, math.cos(angle) * reach
            if any(math.dist(spot, other) < 10. for other in drawn):
                continue
            drawn.append(spot)
            mini = fix.x + math.sin(angle) * reach / S, fix.y - math.cos(angle) * reach / S, away > RIM_M
            x, y, edge, source, radius = kibo_screen.estimate(fix, mini, None, None)
            (edges if edge else near).append((REGION, x, y, edge, .9, source, radius, (fix.x, fix.y, angle) if edge else None))
        self.random.shuffle(edges)
        if edges or near:
            self.service._kibo_batch(self.service.generation, self.beat, tuple(edges), tuple(near), False)

    def seen(self):
        """用户看得到的几条各是什么。"""
        return sorted("星" if is_confirmed(mark) else "可能" for mark in [*self.store.marks(), *self.store.likely()])

    def off(self, kibo):
        """离这一只最近的一条差几米。"""
        return min((math.dist((mark["x"], mark["y"]), at(*kibo)) * S for mark in [*self.store.marks(), *self.store.likely()]), default=math.inf)


class BothAreKept(unittest.TestCase):
    def check(self, path, kibos, seen, near=12., **more):
        flight = Flight(self, **more).go(path, kibos)
        self.assertEqual(sorted(seen), flight.seen(), (path, kibos))
        for kibo in kibos:
            self.assertLess(flight.off(kibo), near, kibo)
        return flight

    def test_flying_between_two(self):
        """玩家说的那一种：两只相距 150 米，人从正中间飞过，两只从头到尾都只在小地图边上。"""
        self.check([(0, 120), (0, -120)], [(-75, 0), (75, 0)], ["可能", "可能"])
        self.check([(0, 120), (0, -120)], [(-50, 0), (50, 0)], ["可能", "可能"])

    def test_one_close_and_one_far(self):
        for far in ((-90, 0), (90, 0), (75, -60), (-60, 40)):               # 对面、同一边再远一点、前面、斜后面
            with self.subTest(far=far):
                self.check([(0, 120), (0, -120)], [(20, 0), far], ["星", "可能"], 15.)

    def test_the_far_one_right_behind_the_near_one(self):
        """飞到第一只跟前就转走，第二只在它正后面。"""
        self.check([(0, 120), (0, 20), (90, 20)], [(0, 0), (0, -70)], ["星", "可能"], 15., spawns=[(0, 0), (0, -70)])

    def test_two_side_by_side_both_seen_up_close(self):
        self.check([(0, 120), (0, -120)], [(-15, 0), (15, 0)], ["星", "星"])

    def test_one_is_still_one(self):
        """只有一只的，怎么飞都还是一条：路过、飞到跟前再飞远、绕着飞、它自己走开十来米。"""
        paths = [(0, 120), (0, -120)], [(0, 120), (0, 0), (120, 0), (120, 120), (0, 120)], [(-80, 80), (80, 80), (80, -80), (-80, -80), (-80, 80)]
        for number, path in enumerate(paths):
            for kibo in ((20, 0), (60, 0), (-75, 0), (0, 5)):
                with self.subTest(path=number, kibo=kibo):
                    self.assertLessEqual(len(Flight(self, wobble=2.).go(path, [kibo]).seen()), 1)
        flight = Flight(self).go([(0, 120), (0, 20)], [(0, 0)])
        flight.go([(0, 20), (0, 160), (100, 160)], [(-9, -9)])
        self.assertEqual(["星"], flight.seen())

    def test_two_icons_drawn_for_one(self):
        """同一只有时会同时画出两个图标：一个停在刷新点，一个跟着它走。不能多说一只「可能还有」。"""
        for kibo, seen in ((20, "星"), (70, "可能")):
            flight = Flight(self, spawns=[(kibo, 0)]).go([(0, 120), (0, -120)], [(kibo - 5, 4), (kibo + 5, -4)])
            self.assertEqual([seen], flight.seen())

    def test_the_only_one_walked_away_from_where_it_was_seen(self):
        """近处看准以后它走开十几米，远处的方向线在星旁边又交出一处来：从没同时看到过两个图标，还是它。飞过去也还是一颗星。"""
        flight = Flight(self).go([(-9, 60), (-9, -60)], [(-9, 0)])
        flight.go([(-70, -60), (-70, 60), (80, 60), (80, -60), (-70, -60)], [(9, 0)])
        self.assertEqual(["星"], flight.seen())
        flight.now += 60
        flight.go([(9, 60), (9, -60)], [(9, 0)], 10.)
        self.assertEqual(["星"], flight.seen())

    def test_going_up_to_the_second_one_does_not_lose_it(self):
        """第一只看清了，第二只写着「可能还有」。飞到第二只跟前：第一只的星不能被拖过来，第二只要变成自己的星。"""
        for far in (30, 35):
            for way in ([(far, 70), (far, -70)], [(far + 70, 0), (far - 70, 0)]):
                with self.subTest(far=far, way=way):
                    two = [(0, 0), (far, 0)]
                    flight = self.check([(-15, 120), (-15, -120)], two, ["星", "可能"], spawns=two)
                    first, = flight.store.marks()
                    flight.store.say(first["id"], "caught")
                    flight.now += 60
                    flight.go(way, two[1:], 10.)                           # 第一只抓走了，只剩第二只
                    self.assertEqual(["星", "星"], flight.seen())
                    self.assertLess(max(map(flight.off, two)), 10.)
                    self.assertEqual({first["id"]: True}, {mark["id"]: True for mark in flight.store.marks() if is_over(mark)})

    def test_going_up_to_the_second_one_while_both_are_there(self):
        for far in (30, 35):
            with self.subTest(far=far):
                two = [(0, 0), (far, 0)]
                flight = Flight(self, spawns=two).go([(-15, 120), (-15, -120)], two)
                flight.now += 60
                flight.go([(far, 70), (far, -70)], two, 10.)
                self.assertEqual(["星", "星"], flight.seen())
                self.assertLess(max(map(flight.off, two)), 10.)


class OldDirections(unittest.TestCase):
    """12-25 弗利斯真的记下来的 27 条方向线：都指着两颗老早看准了的星，以前全算到了旁边猜出来的假标记上，多出一颗星、一个问号。编号是假的。"""
    STARS = {"甲": (3392.92, 5959.07), "乙": (5752.84, 2088.32)}
    TO_A = [(3632, 6116, -1.0821), (3650, 6116, -1.1177), (3660, 6118, -1.1177), (3670, 6120, -1.1388), (3680, 6122, -1.1388), (3694, 6128, -1.1388),
            (3702, 6132, -1.1533), (3556, 6216, -.6201), (3560, 6238, -.5857), (3560, 6246, -.5857), (3562, 6268, -.5429), (3562, 6276, -.5296),
            (3610, 6168, -.8629), (3616, 6186, -.8408), (3620, 6202, -.7964), (3622, 6210, -.7852), (3618, 6148, -.9413), (3620, 6156, -.9193),
            (3624, 6168, -.8972), (3628, 6176, -.8849), (3630, 6184, -.8629)]
    TO_B = [(5732, 1758, -3.1063), (5746, 1736, -3.0771), (5732, 1742, -3.1063), (5746, 1728, -3.0771), (5750, 1722, -3.0628), (5756, 1718, -3.0628)]

    def store(self, *extra):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.now, path = 1800000000., Path(folder.name) / "marks.json"
        seen = dict(region=REGION, first=self.now - 900, last=self.now - 600, near_at=self.now - 600, hits=9, best_radius=8, radius=8)
        marks = [dict(seen, id=name, x=x, y=y, edge=False, precise_hits=9, verified_frames=True, source="小地图图标推算", snap={"id": name})
                 for name, (x, y) in self.STARS.items()]
        path.write_text(json.dumps(dict(day=KiboMarks._day(self.now), marks=marks + [dict(seen, **one) for one in extra], deleted=[])), encoding="utf-8")
        return KiboMarks(path, lambda: self.now, lambda region, spots: {"why": "离最近的刷新点还有 30 米，太远"})

    def other(self, east, north=0.):
        """甲东边这么多米，记过一只没看清的。"""
        x, y = self.STARS["甲"]
        return dict(id="另一只", x=x + east / S, y=y - north / S, edge=True, precise_hits=0, source="小地图边缘方向")

    def feed(self, store, rays, frame=None):
        """照真的换算：没有米数的，猜它在 71 米远。返回各算到了谁头上。"""
        got = []
        for x, y, angle in rays:
            self.now += 1
            away = (RIM_M + 100) / 2 / S
            got.append(store.observe(REGION, x + math.sin(angle) * away, y - math.cos(angle) * away, True, self.now, source="小地图边缘方向",
                                     radius=36, ray=(x, y, angle), frame_key=frame or self.now)["id"])
        return got

    def test_they_all_go_to_the_star_they_point_at(self):
        store = self.store(dict(id="一眼", x=3479.61, y=6048.05, edge=False, precise_hits=1, verified_frames=True, source="小地图图标推算"),
                           dict(id="猜的", x=5731.16, y=1895.87, edge=True, precise_hits=0, source="小地图边缘方向"))
        self.assertEqual(["甲"] * 21, self.feed(store, self.TO_A))
        self.assertEqual(["乙"] * 6, self.feed(store, self.TO_B))
        self.assertEqual({"甲", "乙"}, {mark["id"] for mark in store.marks()})
        self.assertEqual([], store.likely())
        self.assertEqual(4, len(store.data["marks"]))

    def test_the_star_already_seen_this_beat_does_not_take_it(self):
        """同一拍里那颗星已经认出来了，另一个方向就是别的一只。"""
        store, ray = self.store(), self.TO_A[0]
        first, second = self.feed(store, [ray, ray], frame=7)
        self.assertEqual("甲", first)
        self.assertNotIn(second, self.STARS)

    def test_a_star_out_of_sight_does_not_take_it(self):
        """一百米开外的图标不画：指着一百三十米外那颗星的方向线，是中间记过的另一只的。"""
        x, y = self.STARS["甲"]
        self.assertEqual(["另一只"], self.feed(self.store(self.other(60)), [(x + 130 / S, y, -math.pi / 2)]))

    def test_a_star_that_is_gone_does_not_take_it(self):
        """那颗星抓走了，图标不会是它的。"""
        x, y = self.STARS["甲"]
        store = self.store(self.other(30))
        store.say("甲", "caught")
        self.assertEqual(["另一只"], self.feed(store, [(x + 100 / S, y, -math.pi / 2)]))

    def test_the_metres_on_the_screen_say_it_is_nearer(self):
        """量到了米数，差着四十米以上：是星前面记过的另一只。"""
        x, y = self.STARS["甲"]
        store = self.store(self.other(45))
        self.now += 1
        got = store.observe(REGION, x + 45 / S, y, True, self.now, source="画面测距＋小地图", radius=12, ray=(x + 95 / S, y, -math.pi / 2), frame_key=1)
        self.assertEqual("另一只", got["id"])

    def test_of_two_directions_the_better_one_goes_to_the_star(self):
        """一拍两个方向，都从星旁边过：准的那个是星，另一个是另一只，哪个先来都一样。另一只记过，离它的方向线更近，也不能先认，不然把星占了。"""
        x, y = self.STARS["甲"]
        good, other = (x + 90 / S, y, -math.pi / 2 + .02), (x + 90 / S, y, -math.pi / 2 + .15)
        for pair in ((good, other), (other, good)):
            store = self.store(self.other(20, 10.5))
            guess = [(REGION, *(one[:2]), True, .9, "小地图边缘方向", 36, one) for one in pair]
            self.assertEqual(pair.index(good), store.next_edge(guess, 1))


class OneBeat(unittest.TestCase):
    """从一张小地图到存档，走真的线程、真的认图标。"""

    def run_beats(self, spots, count=12, readings=None):
        from apmap.tests.test_round36 import synthetic_icon
        app, icon = load_apmap(), synthetic_icon()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = KiboMarks(Path(folder.name) / "marks.json")
        service = MapService(store)
        frames = []
        for k in range(count):
            frame = sim.sample(100 + k)
            for way, reach in spots:
                x = round(sim.loc.CENTER[0] + math.sin(math.radians(way)) * reach * sim.loc.RADIUS)
                y = round(sim.loc.CENTER[1] - math.cos(math.radians(way)) * reach * sim.loc.RADIUS)
                frame[y - 19:y + 19, x - 19:x + 19] = icon
            frames.append(frame)
        with patch.object(sim, "MapService", return_value=service), patch.object(app.special_kibo, "load_template", return_value=icon):
            service, _, events = sim.simulate(frames, home=sim.loc.Fix("xysg", 4000, 4000, 1.74, .8, .2), alerts=True, hz=4)
        self.assertFalse(service.worker.special_kibo_failed)
        return store, events

    def ways(self, store):
        return sorted(round(math.degrees(math.atan2(mark["x"] - 4000, 4000 - mark["y"])) / 10) * 10 % 360 for mark in store.marks(include_suspect=True))

    def test_two_on_the_rim_both_come_out(self):
        store, _ = self.run_beats([(270, .75), (90, .75)])
        self.assertEqual([90, 270], self.ways(store))
        self.assertGreaterEqual(min(mark["hits"] for mark in store.marks(include_suspect=True)), 6, "每一拍两只都算，不是轮流")

    def test_one_near_one_on_the_rim(self):
        store, _ = self.run_beats([(270, .35), (90, .75)])
        self.assertEqual([90, 270], self.ways(store))
        self.assertEqual(1, len(store.marks()))

    def test_alone_is_one(self):
        self.assertEqual([90], self.ways(self.run_beats([(90, .75)])[0]))


class Directions(unittest.TestCase):
    def test_each_direction_is_remembered_on_its_own(self):
        monitor = special_kibo.SpecialKiboMonitor()
        west, east = math.radians(270), math.radians(90)
        self.assertEqual([False, False], monitor.stable_edges("fls", [west, east]))
        self.assertEqual([True, True], monitor.stable_edges("fls", [east, west + .02]))
        self.assertEqual([True], monitor.stable_edges("fls", [east]))
        self.assertEqual([False, True], monitor.stable_edges("fls", [west, east]), "上一拍没有它，要重新连着两拍")
        self.assertEqual([True, False], monitor.stable_edges("fls", [east, east + .03]), "上一拍的一个方向只能证明一个")
        self.assertEqual([False], monitor.stable_edges("xysg", [east]))


class Metres(unittest.TestCase):
    """画面上的米数配给哪个图标。镜头朝北，画面横向 90 度。"""
    FIX = NS(region=REGION, x=0., y=0.)

    @staticmethod
    def icon(way, metres=RIM_M, edge=True):
        return math.sin(math.radians(way)) * metres / S, -math.cos(math.radians(way)) * metres / S, edge

    @staticmethod
    def spot(way, metres):
        return .5 + math.tan(math.radians(way)) / 2, metres

    def pair(self, icons, spots, heading=0.):
        return [found and found[1] for found in kibo_screen.pair(self.FIX, icons, heading, spots)]

    def test_each_gets_its_own(self):
        for turned in (0, 12, -12):                                          # 镜头没有正对着人朝的方向，两处一起偏
            icons, spots = [self.icon(-15), self.icon(15)], [self.spot(15 + turned, 60), self.spot(-15 + turned, 90)]
            self.assertEqual([90, 60], self.pair(icons, spots), turned)
            self.assertEqual([60, 90], self.pair(icons[::-1], spots), turned)

    def test_one_spot_goes_to_one_icon_only(self):
        self.assertEqual([None, 60], self.pair([self.icon(-35), self.icon(15)], [self.spot(14, 60)]))

    def test_when_it_cannot_be_told_there_are_no_metres(self):
        self.assertEqual([None, None], self.pair([self.icon(-10), self.icon(10)], [self.spot(1, 60)]))
        self.assertEqual([None], self.pair([self.icon(0)], [self.spot(8, 60), self.spot(-8, 90)]))
        self.assertEqual([None, None], self.pair([self.icon(-20), self.icon(20)], [self.spot(-20, 60), self.spot(20, 90)], None))

    def test_a_spot_that_cannot_be_read_still_belongs_to_someone(self):
        self.assertEqual([None, 90], self.pair([self.icon(-10), self.icon(20)], [self.spot(20, 90), self.spot(-10, None)]))
        self.assertEqual([None], self.pair([self.icon(-10)], [self.spot(-10, None), self.spot(25, 90)]))

    def test_alone_nothing_changes(self):
        self.assertEqual([60], self.pair([self.icon(0)], [self.spot(40, 60)]))
        self.assertEqual([None], self.pair([self.icon(100)], [self.spot(40, 60)]))
        self.assertEqual([None], self.pair([self.icon(0)], [self.spot(0, 20)]), "图标在边上，它不可能只有二十米")
        self.assertEqual([60], self.pair([self.icon(100)], [self.spot(0, 60)], None))
        self.assertEqual([], self.pair([], [self.spot(0, 60)]))

    def test_the_camera_direction_is_used_when_it_is_known(self):
        screen = WorkerScreen(kibo_screen)
        screen.facing = 270.
        self.assertEqual([(.5, 80)], screen.pair(self.FIX, [self.icon(270)], 90., [(.5, 80)]))


class Batch(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = KiboMarks(Path(folder.name) / "marks.json")
        self.service, self.stamp = MapService(self.store), 0.

    def edge(self, east, south=0.):
        x, y = at(east, south)
        return REGION, x, y, True, .9, "小地图边缘方向", 35., (*HOME, math.atan2(east, -south))

    def near(self, east, south=0.):
        return REGION, *at(east, south), False, .9, "小地图图标推算", 8, None

    def send(self, edge, precise=()):
        self.stamp += .25
        event = "special_kibo_batch", (self.service.generation, self.stamp, edge, precise, False)
        self.service.worker = NS(drain=lambda: [event])
        with patch("src.kibo.map_service.time.perf_counter", return_value=self.stamp):
            self.service.poll()

    def test_a_string_of_directions_or_the_old_single_one(self):
        self.send((self.edge(-71), self.edge(71)))
        self.assertEqual(2, self.store.suspect_count())
        self.send(self.edge(0, 71))                                              # 以前存下来的一拍只有一个，不是一串
        self.assertEqual(3, self.store.suspect_count())
        self.send(None)
        self.send((self.edge(0, -71), self.near(5)))                              # 串里混了不是方向的，整拍不要
        self.assertEqual(3, len(self.store.marks(include_suspect=True)))


if __name__ == "__main__":
    unittest.main()
