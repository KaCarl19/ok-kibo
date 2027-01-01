"""山洞：照走廊飞进去、飞出来，撞住了就停，隔着洞顶不算看过；扫图、去一个地方、群落循环用同一份表。假世界里有墙、有顶，不碰游戏。"""
import math
import random
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import caves, game_data, goto, no_go, route_design, swept
from src.kibo.cave_way import Shut, follow
from src.kibo.caves import Cave
from src.kibo.coverage import Coverage
from src.kibo.snap import Stand
from src.kibo.spot_approach import press_seconds
from src.kibo.swept import MISSED, SURE
from src.tasks import cave_hands
from src.tasks.KiboRouteTask import KiboRouteTask

S = caves.METERS_PER_PIXEL["xysg"]
FLOOR, ROOF = 100., 116.
# 从南口进，往北二十多米，往东拐，再往北出去
NODES = (1000, 1400, 105.), (1000, 1200, 105.), (1160, 1200, 107.), (1160, 1000, 105.)
BENT = Cave("xysg", "试飞的洞", ((960, 1300), (960, 1160), (1200, 1160), (1200, 1100), (1120, 1100), (1040, 1300)), 112., True, True, "", (), 0., NODES, (0, 3), ((0, 1, 4.), (1, 2, 4.), (2, 3, 4.)))


class World:
    """一条拐两个弯的走廊，两头露天，中间有顶。身子半径 1 米、高 3 米；定位偏一点、慢半拍；速度、转向不完全准。"""
    HALF, WRONG, DOOR, LOST = 4., 0., None, None          # 走廊半宽；推算的高度错几米；关着的门在哪（y）；哪一段认不出位置（x 从几到几）

    def __init__(self, seed=1, at=None):
        self.r = random.Random(seed)
        self.x, self.y = at or (1000 + self.r.uniform(-20, 20), 1400 + self.r.uniform(-20, 20))
        self.z, self.true = 130. + self.r.uniform(-3, 8), self.r.uniform(0, 360)
        self.off, self.speed, self.fall = (self.r.uniform(-2, 2), self.r.uniform(-2, 2)), self.r.uniform(6.6, 10.2), self.r.uniform(6., 10.)
        self.t, self.hits, self.said, self.trail, self.known = 0., 0, [], [], True

    def free(self, x, y, z):
        if self.DOOR and y < self.DOOR + 4 and y > self.DOOR - 4:
            return False
        if z < FLOOR:
            return False
        if y > 1310 or y < 1090:
            return True
        near = min(math.dist((x, y), no_go.projection((x, y), a[:2], b[:2])) for a, b in zip(NODES, NODES[1:])) * S
        return near <= self.HALF - 1. and z + 3. < ROOF

    def where(self):
        if self.LOST and self.LOST[0] < self.x < self.LOST[1] and 1090 < self.y < 1310:
            return None
        old = next(((x, y) for t, x, y in reversed(self.trail) if self.t - t >= .4), (self.x, self.y))
        return round(old[0] + self.off[0]), round(old[1] + self.off[1])

    def yaw(self):
        return (self.true + self.r.uniform(-4, 4)) % 360 if self.known else None

    def height(self):
        return self.z + self.WRONG + self.r.uniform(-.5, .5)

    def seconds(self, way, metres):
        return press_seconds(metres, self.fall)

    def turn(self, degrees):
        self.true = (self.true + degrees * self.r.uniform(.97, 1.03)) % 360

    def lift(self, way, seconds):
        ramp = self.fall ** 2 / 20
        far = 20 * seconds ** 2 if seconds < self.fall / 20 else ramp + (seconds - self.fall / 20) * self.fall
        self.t += seconds
        for _ in range(20):
            if not self.free(self.x, self.y, self.z + way * far / 20):
                return True
            self.z += way * far / 20
        return False

    def gave_up(self):
        return False

    def forward(self, seconds, enough=lambda _: False):
        began, a = self.t, math.radians(self.true)
        speed = 0.
        while self.t - began < seconds or speed > 0:
            held = self.t - began < seconds
            speed = min(self.speed, speed + 2.) if held else max(0., speed - 2.)
            x, y = self.x + math.sin(a) * speed * .1 / S, self.y - math.cos(a) * speed * .1 / S
            if self.free(x, y, self.z):
                self.x, self.y = x, y
            else:
                self.hits, speed = self.hits + 1, 0. if not held else speed
            self.t += .1
            self.trail.append((self.t, self.x, self.y))
            if held and enough(self.t - began):
                seconds = 0.

    def sleep(self, seconds):
        self.t += seconds
        self.trail.append((self.t, self.x, self.y))

    def say(self, text):
        self.said.append(text)

    def note(self, **fields):
        pass


class Backwards(World):
    """刚传送进来、刚骑上：读到的是身子朝哪，镜头正好反着（2026-12-31 实机，差 176 度）。"""

    def yaw(self):
        return (super().yaw() + 180.) % 360


class Sliding(World):
    """飞到口外的时候还没停稳，头一下按下去滑过了头。"""
    slide = 8.

    def forward(self, seconds, enough=lambda _: False):
        super().forward(seconds, enough)
        a, self.slide, far = math.radians(self.true), 0., self.slide
        self.x, self.y = self.x + math.sin(a) * far / S, self.y - math.cos(a) * far / S
        self.trail.append((self.t, self.x, self.y))


class Numb(World):
    """推鼠标没反应：朝着反方向一直飞。"""

    def turn(self, degrees):
        pass


class Flying(unittest.TestCase):
    def fly(self, world, path=NODES, **more):
        follow(world, path, S, BENT.lid, **more)

    def test_the_heading_was_read_backwards(self):
        """头一下朝反方向飞出去了：不是撞住，是方向认反了。照飞出去的方向改准，掉头接着飞，不越飞越远。"""
        for seed in range(40):
            world = Backwards(seed, at=(1000, 1330))
            world.z = 105.
            self.fly(world, inside=True)
            with self.subTest(seed):
                self.assertLess(math.dist((world.x, world.y), NODES[-1][:2]) * S, 5.)
                self.assertEqual(0, world.hits)
                self.assertLess(max(y for _, x, y in world.trail), 1400 + 20. / S)

    def test_going_past_the_first_point_is_not_a_bump(self):
        """滑过了口外那一点，再飞回来就是，不能说「洞里有东西挡着」（2026-12-31 实机，两回都是这么放弃的）。"""
        for seed in range(40):
            world = Sliding(seed, at=(1000, 1424))
            self.fly(world)
            with self.subTest(seed):
                self.assertEqual([], world.said)
                self.assertLess(math.dist((world.x, world.y), NODES[-1][:2]) * S, 5.)

    def test_it_never_wanders_off(self):
        """怎么转都不对、离走廊越来越远：偏出二十米当场停。"""
        for seed in range(20):
            world = Numb(seed, at=(1000, 1390))
            world.true = 160. + seed
            with self.subTest(seed), self.assertRaises(Shut):
                self.fly(world)
            self.assertLess(math.dist((world.x, world.y), (1000, 1390)) * S, 35.)

    def test_in_one_mouth_and_out_of_the_other(self):
        slow = []
        for seed in range(80):
            world = World(seed)
            self.fly(world)
            self.assertLess(math.dist((world.x, world.y), NODES[-1][:2]) * S, 5., seed)
            self.assertEqual(0, world.hits, seed)
            slow.append(world.t)
        guess = BENT.seconds((0, 1, 2, 3))
        self.assertLess(sum(slow) / len(slow), 1.7 * guess)
        self.assertLess(max(slow), 75.)

    def test_a_height_two_metres_off_still_fits(self):
        for wrong in (-2., 2.):
            for seed in range(20):
                world = World(seed)
                world.WRONG = wrong
                self.fly(world)
                self.assertEqual(0, world.hits)

    def test_losing_the_fix_on_a_straight_goes_on_straight(self):
        """怯影之翼的洞里有一段底图没花纹，两圈录像三次都断在那里，一两秒。"""
        done = 0
        for seed in range(30):
            world = World(seed)
            world.LOST = 1040, 1100
            try:
                self.fly(world)
                done += 1
            except Shut:
                pass
        self.assertGreaterEqual(done, 27)

    def test_not_knowing_which_way_the_camera_looks(self):
        for seed in range(20):
            world = World(seed)
            world.known = False
            self.fly(world)
            self.assertLess(math.dist((world.x, world.y), NODES[-1][:2]) * S, 5.)

    def test_a_shut_door_is_tried_twice_and_no_more(self):
        """新号任务没做完、门没开：撞住退一点再试一回，还不行就算了，不来回磨。"""
        for seed in range(20):
            world = World(seed)
            world.DOOR = 1240
            with self.assertRaisesRegex(Shut, "挡着"):
                self.fly(world)
            self.assertEqual(1, len(world.said))
            self.assertLess(world.t, 40.)

    def test_no_fix_at_all_gives_up(self):
        world = World()
        world.where = lambda: None
        with self.assertRaisesRegex(Shut, "认不出自己在哪"):
            self.fly(world)
        self.assertLess(world.t, 10.)

    def test_from_the_floor_inside_it_rises_before_it_moves(self):
        """打完一群从洞底出发：先升到走廊那么高，不贴着地去撞石头。从口外面上空来的照旧先飞过去。"""
        for inside, first in ((True, "升"), (False, "飞")):
            world, done = World(3, NODES[1][:2]), []
            world.z = FLOOR + 1.
            lift, forward = world.lift, world.forward
            world.lift = lambda *a: done.append("升") or lift(*a)
            world.forward = lambda *a: done.append("飞") or forward(*a)
            self.fly(world, NODES[2:], inside=inside)
            self.assertEqual(first, done[0])

    def test_told_to_stop_stops_before_the_next_step(self):
        world, left = World(), [4]

        def going():
            left[0] -= 1
            if not left[0]:
                raise KeyError("停")
        with self.assertRaises(KeyError):
            self.fly(world, going=going)


class TableTests(unittest.TestCase):
    """随包那张表。"""

    def test_two_ways_out_and_far_from_the_boss(self):
        cave, = [cave for cave in caves.on("xysg") if cave.open]
        self.assertEqual(("怯影之翼的洞", 126, True, "怯影之翼"), (cave.name, cave.lid, cave.walled, cave.boss_port.name))
        way = cave.path(*cave.mouths)
        self.assertTrue(20. < cave.seconds(way) < 60., cave.seconds(way))
        for a, b, side in cave.links:
            self.assertGreaterEqual(side, 3.)
            for share in np.linspace(0, 1, 30):
                x, y, z = (np.array(cave.nodes[a]) * (1 - share) + np.array(cave.nodes[b]) * share).tolist()
                self.assertTrue(cave.off_boss(x, y))
                self.assertLess(z, cave.lid - 4.)
        self.assertGreaterEqual(cave.boss_m, 25.)
        self.assertLess(math.dist(cave.boss_port.land, cave.nodes[cave.nearest(*cave.boss_port.land)][:2]) * S, 5.)

    def test_the_whole_cave_is_seen_from_every_door(self):
        cave = next(cave for cave in caves.on("xysg") if cave.open)
        spots = [(1163, 3048, 101.8), (1202, 2999, 102.6), (1537, 3104, 101.5), (1420, 3332, 105.7), (1322, 3160, 101.6)]
        for start in (*cave.mouths, cave.nearest(*cave.boss_port.land)):
            way, seen = cave.tour(start, spots)
            self.assertEqual((5, True, start), (len(seen), way[-1] in cave.mouths, way[0]))
            self.assertLess(cave.seconds(way), 60.)

    @unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有数据包")
    def test_the_lane_keeps_room_for_a_wrong_height(self):
        """推算的高度错五米也要过得去（cave_hands.SIGMA_M 的两倍）：扫图走的那几条，脚离地至少这么多。"""
        data, cave = game_data.load("xysg"), next(cave for cave in caves.on("xysg") if cave.open)
        for start in (*cave.mouths, cave.nearest(*cave.boss_port.land)):
            way = [cave.nodes[k] for k in cave.tour(start, cave_hands.spots(cave))[0]]
            for a, b in zip(way, way[1:]):
                for share in np.linspace(0, 1, 40):
                    x, y, z = (np.array(a) * (1 - share) + np.array(b) * share).tolist()
                    self.assertGreaterEqual(z - data.surface.at(*data.world(x, y)), 2 * cave_hands.SIGMA_M, (round(x), round(y)))

    def test_the_first_point_is_one_it_can_fly_straight_to(self):
        cave = next(cave for cave in caves.on("xysg") if cave.open)
        near = cave.nearest(1292., 3362.)
        data = NS(world=lambda x, y: (x, y))
        with patch.object(caves, "free", lambda data, a, b, feet: b != cave.nodes[near][:2]):
            self.assertNotEqual(near, cave.nearest(1292., 3362., data=data))
        with patch.object(caves, "free", return_value=False):
            self.assertEqual(near, cave.nearest(1292., 3362., data=data), "都过不去，照最近的")

    def test_nobody_flew_the_others_so_they_stay_shut(self):
        self.assertEqual({"缘岩山地底下的大洞": False, "啵啵丁的洞": False}, {cave.name: cave.open for region in ("xysg", "fls") for cave in caves.on(region) if cave.name != "怯影之翼的洞"})
        self.assertIsNone(caves.way_in("xysg", 6349., 4188., 103.8))
        self.assertIsNotNone(caves.at("xysg", 6349., 4188., 103.8))

    def test_another_version_of_the_terrain_is_not_flown(self):
        self.assertIsNotNone(caves.way_in("xysg", 1203., 3147., version="35614636"))
        self.assertIsNone(caves.way_in("xysg", 1203., 3147., version="99999999"))

    def test_a_broken_table_is_no_caves(self):
        with patch.object(caves, "SHIPPED", Path("没有这个文件")), self.assertLogs("src.kibo.caves"):
            self.assertEqual(((), None), (caves.on("xysg"), caves.at("xysg", 1203., 3147.)))


BIG = 6349., 4188., 103.8                # 缘岩山地底下大洞里的一只红宝虫


class Seeing(unittest.TestCase):
    def looked(self, z):
        book = Coverage([Stand("洞里", "红宝虫", *BIG), Stand("山上", "某只", 6349., 4300., 170.)], lambda x, y: 170., region="xysg")
        for k in range(8):
            book.observe_exact(k * .5, BIG[:2], S, z, 1., 20., lambda x, y: 170.)
        return book.covered()

    def test_flying_over_the_mountain_is_not_seeing_the_cave(self):
        """资料里三趟整图每趟都有十二只这样算看过了，其实隔着十几到四十九米的洞顶。"""
        self.assertEqual({"山上"}, self.looked(190.))
        self.assertIn("洞里", self.looked(112.))

    def test_the_big_map_counts_the_same_way(self):
        from tests.test_swept import land
        cells = swept.Cells.build("xysg", land(side=2104))
        cells.scale = S
        for z, want in ((160., MISSED), (112., SURE)):
            book = swept.Book("xysg", "2026-12-26", cells, swept.Spots.build(cells, [("1", "红宝虫", *BIG)]))
            for k in range(8):
                book.observe(k * .5, *BIG[:2], z=z, sigma=1.)
            self.assertEqual([want], book.seen.tolist(), z)
            self.assertGreater((book.state > MISSED).sum(), 0, "地面照旧涂")

    def test_routes_do_not_count_on_it_and_say_why(self):
        sky = NS(region="xysg", scale=S, x=np.array([BIG[0] * S]), y=np.array([BIG[1] * S]))
        self.assertIn("山洞", route_design.why_not(sky, route_design.Spot("1", *BIG, "红宝虫"), np.array([True])))


class Going(unittest.TestCase):
    """从哪里进、没进去怎么办。"""

    def setUp(self):
        self.cave = next(cave for cave in caves.on("xysg") if cave.open)
        self.fix, self.done = NS(located=True, region="xysg", x=1000., y=4000., mounted=True, m_per_px=S), []
        self.task = NS(log_info=lambda text, notify=False: self.done.append(text))
        self.nav = NS(_exact=lambda: 1, _exact_book=lambda: NS(sigma=1.))
        self.fails = {}
        for name in ("through", "port_in"):
            self.enterContext(patch.object(cave_hands, name, side_effect=lambda *a, name=name: self.act(name, a)))

    def act(self, name, args):
        self.done.append((name, args[4] if name == "through" else None))
        why = self.fails.get(name, "")
        if isinstance(why, Exception):
            raise why
        return why

    def outside(self, door):
        self.done.append(("外面", (door.x, door.y)))
        return self.fails.get("外面", "")

    def go(self, goal=(1203, 3147), **more):
        k = self.cave.nearest(*goal)
        return cave_hands.go_in(self.task, self.nav, lambda: self.fix, self.cave, k, self.outside, **more), k

    def what(self):
        return [row[0] for row in self.done if isinstance(row, tuple)]

    def test_the_icon_of_the_boss_first(self):
        why, k = self.go()
        self.assertEqual(("", ["port_in", "through"], False), (why, self.what(), self.task._backfill_relocate))
        path = self.done[-1][1]
        self.assertEqual((self.cave.nearest(*self.cave.boss_port.land), k), (path[0], path[-1]))

    def test_an_icon_that_does_not_open_flies_in_at_the_mouth(self):
        """新号还没打过它，图标点不开：从口上飞进去，这一趟不再点它。"""
        self.fails["port_in"] = RuntimeError("没认出传送面板")
        why, k = self.go()
        self.assertEqual(("", ["port_in", "外面", "through"]), (why, self.what()))
        self.assertIn(self.done[-1][1][0], self.cave.mouths)
        self.done.clear()
        self.go()
        self.assertEqual(["外面", "through"], self.what())

    def test_blocked_inside_is_not_ground_again(self):
        self.fails["through"] = "洞里有东西挡着，过不去"
        why, _ = self.go()
        self.assertEqual((self.fails["through"], ["port_in", "through"], True), (why, self.what(), self.task._backfill_relocate))

    def test_not_even_to_the_mouth(self):
        self.fails.update(port_in="在洞里没骑上坐骑", 外面="补飞受阻")
        why, _ = self.go()
        self.assertEqual(("补飞受阻", True), (why, self.task._backfill_relocate))
        self.assertNotIn("through", self.what())

    def test_a_height_nobody_is_sure_of_does_not_go_in(self):
        self.fails["port_in"] = "没骑上"
        self.nav._exact_book = lambda: NS(sigma=6.)
        self.assertIn("多高", self.go()[0])
        self.assertNotIn("through", self.what())

    def test_already_inside_goes_straight_there(self):
        self.fix.x, self.fix.y = 1292., 3362.
        why, k = self.go((1552, 3069))
        self.assertEqual(("", ["through"]), (why, self.what()))
        self.task._backfill_relocate = True                    # 刚卡住过：先传送走再说
        self.done.clear()
        self.go()
        self.assertEqual("port_in", self.what()[0])

    def test_two_failures_in_a_row_and_it_is_not_tried_again(self):
        """新号真有门的话：不能每群、每圈都来撞一遍。中间成过一回的从头数。"""
        self.fails["through"] = "洞里有东西挡着，过不去"
        self.go()
        self.fails.clear()
        self.go()
        self.fails["through"] = "洞里有东西挡着，过不去"
        for _ in range(2):
            self.assertEqual("", cave_hands.given_up(self.task, self.cave))
            self.go()
        self.assertEqual(self.fails["through"], cave_hands.given_up(self.task, self.cave))
        self.done.clear()
        self.assertEqual((self.fails["through"], []), (self.go()[0], self.done))

    def test_being_called_off_is_not_the_caves_fault(self):
        self.fails["through"] = RuntimeError("你按了暂停")
        for _ in range(3):
            self.assertEqual("你按了暂停", self.go()[0])
        self.assertEqual("", cave_hands.given_up(self.task, self.cave))

    def test_a_fight_inside_teleports_out_right_then(self):
        """后面没有下一程的（补漏最后一程、去一个地方），不能把人留在首领跟前。传送不走的跑开。"""
        self.fails["through"] = cave_hands.FOUGHT
        self.task._hold_forward = Mock()
        for error in (None, RuntimeError("没认出地图")):
            with patch.object(KiboRouteTask, "_transfer", side_effect=error) as transfer, patch.object(KiboRouteTask, "_finish_transfer_timing"), \
                    patch.object(KiboRouteTask, "_combat_tick") as run, patch.object(KiboRouteTask, "_view"):
                self.assertEqual(cave_hands.FOUGHT, self.go()[0])
            self.assertTrue(transfer.call_args.kwargs["force"])
            self.assertEqual(error is not None, run.called)
            self.task._cave_stuck.clear()

    def test_near_the_mouth_flying_in_is_quicker(self):
        self.fix.x, self.fix.y = here = 1210., 3600.
        why, _ = self.go((1292, 3401), here=here)
        self.assertEqual(["外面", "through"], self.what())

    def test_out_by_the_mouth_on_the_way(self):
        self.fix.x, self.fix.y = 1518., 3096.
        self.assertEqual("", cave_hands.go_out(self.task, self.nav, lambda: self.fix, self.cave, (2000., 3000.)))
        self.assertEqual(self.cave.mouths[1], self.done[-1][1][-1])

    def test_the_map_moved_on_since(self):
        self.nav.exact_source = lambda region: NS(data=NS(version="99999999"))
        self.assertIn("更新", self.go()[0])
        self.assertEqual([], self.done)


class HandsTests(unittest.TestCase):
    """一边按着前进一边看：掉下来了、打起来了就松手。"""

    def setUp(self):
        self.now, self.keys, self.seen = [0.], [], []
        self.fix = NS(located=True, region="xysg", x=1300., y=3300., mounted=True)
        self.task = Mock(_in_combat=Mock(return_value=False))
        self.task.sleep.side_effect = lambda s: self.now.__setitem__(0, self.now[0] + s)
        self.task._hold_forward.side_effect = self.keys.append
        self.nav = Mock()
        self.enterContext(patch.object(cave_hands.Hands, "clock", lambda _: self.now[0]))
        self.hands = cave_hands.Hands(self.task, self.nav, lambda: self.fix, "xysg", self.seen.append)

    def test_looks_all_the_way_so_the_books_see_a_second_and_a_half(self):
        self.hands.forward(2.)
        self.assertEqual([True, False], self.keys)
        self.assertGreaterEqual(len(self.seen), 9)
        self.assertEqual(len(self.seen), self.nav.observe.call_count)

    def test_says_which_way_it_flies_before_the_first_look(self):
        """2026-12-27 实机：「去一个地方」直接传进洞里，一起飞就报错停了：记账那边还不知道眼前是哪条路线。从弗利斯回来进洞的，会记到弗利斯那本账上。"""
        cave, order = next(cave for cave in caves.on("xysg") if cave.open), []
        self.task._now_flying = lambda way: order.append(way)
        self.nav.observe.side_effect = lambda *a: order.append("看了一眼")
        with patch.object(cave_hands.Hands, "height", return_value=110.), patch.object(cave_hands, "follow", side_effect=lambda hands, *a, **k: hands.look()):
            self.assertEqual("", cave_hands.through(self.task, self.nav, lambda: self.fix, cave, [0, 1, 2]))
        self.assertEqual("看了一眼", order[1])
        self.assertEqual(("xysg", 3), (order[0].region, len(order[0].waypoints)))

    def test_bookkeeping_finds_all_it_reads_before_any_normal_flight(self):
        """2026-12-27 实机：一开跑就传送进洞的，导航还没飞过一段，记账那边要读的几样还没有，报错停下。"""
        import ast, inspect, textwrap
        from src.kibo.route import Navigator
        tree = ast.parse(textwrap.dedent(inspect.getsource(KiboRouteTask._run_route)))
        observe = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "observe" and len(node.args.args) == 3)
        reads = {node.attr for node in ast.walk(observe) if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "nav"}
        self.assertIn("vmg", reads)
        nav = Navigator(*[Mock()] * 7)
        self.assertEqual([], [name for name in reads if not hasattr(nav, name)])

    def test_lets_go_when_told_enough(self):
        self.hands.forward(5., lambda held: held > 1.)
        self.assertLess(self.now[0], 1.5)
        self.assertEqual([True, False], self.keys)

    def test_a_fight_or_a_fall_lets_go_at_once(self):
        for change, said in ((lambda: self.task._in_combat.configure_mock(return_value=True), "打起来"), (lambda: setattr(self.fix, "mounted", False), "掉下来")):
            self.keys.clear()
            change()
            with self.assertRaisesRegex(Shut, said):
                self.hands.forward(3.)
            self.assertEqual([True, False], self.keys)
            self.task._in_combat.return_value = False


class RiseTests(unittest.TestCase):
    """传送进来站在地上的，飞起来了才照走廊飞。"""

    def rise(self, *hints, off=True, **more):
        """右下的提示一眼一眼是什么（真：在地上；假：在飞；None：没认出来），双击以后飞没飞起来。"""
        hints, task = iter(hints), NS(sleep=Mock(), next_frame=Mock(), **more)
        with patch.object(KiboRouteTask, "_landed", lambda _: next(hints)), patch.object(KiboRouteTask, "_takeoff_if_landed", return_value=off) as tap:
            return cave_hands._rise(task, Mock()), tap.call_count

    def test_already_flying_presses_nothing(self):
        self.assertEqual((True, 0), self.rise(False))
        self.assertEqual((True, 0), self.rise(None, None, False), "提示慢半拍")

    def test_standing_takes_off(self):
        self.assertEqual((True, 1), self.rise(True))
        self.assertEqual((True, 1), self.rise(None, True, False, off=False), "飞起来了，当拍没认出来")

    def test_never_off_the_ground_is_not_flown(self):
        self.assertEqual((False, 2), self.rise(*[True] * 6, off=False))
        self.assertEqual((False, 1), self.rise(True, *[None] * 5, off=False))

    def test_a_hint_nobody_can_read(self):
        """只能飞的坐骑从来不落地，提示认不出来也照飞；会跑的就不敢。"""
        self.assertEqual((True, 0), self.rise(*[None] * 6))
        self.assertEqual((False, 0), self.rise(*[None] * 6, _fly_only=False))

    def test_goes_no_further_when_it_did_not_rise(self):
        cave = next(cave for cave in caves.on("xysg") if cave.open)
        nav, fix = Mock(), NS(located=True, region="xysg", x=1292., y=3362., mounted=True)
        with patch.object(cave_hands, "_rise", return_value=False):
            self.assertIn("没飞起来", cave_hands.aboard(NS(), nav, lambda: fix, cave, landed=True))
        nav.exact_begin.assert_not_called()


class MountTests(unittest.TestCase):
    def test_does_not_walk_at_the_wall_before_it_mounts_inside(self):
        """召坐骑以前会先「走出城区」。空气墙围着的也在禁区那份表里，洞里照着走就是对着石壁走半分钟。"""
        me = Mock()
        me._owner_replay = False
        inside, city = (NS(located=True, m_per_px=S, region=region, x=x, y=y) for region, x, y in (("xysg", 1298., 3360.), ("fls", 3100., 3400.)))
        self.assertFalse(KiboRouteTask._leave_city(me, inside))
        me._hold_forward.assert_not_called()
        with patch("src.kibo.no_go.exit_target", return_value=None) as asked:
            KiboRouteTask._leave_city(me, city)
        asked.assert_called_once()


class PlaceTests(unittest.TestCase):
    def test_going_to_one_inside_stops_on_the_lane(self):
        goal = goto.settle(goto.Goal("xysg", 1163.2, 3047.7, "小夜蝠的刷新点"))
        cave = goto.den(goal)
        self.assertEqual("怯影之翼的洞", cave.name)
        self.assertIn((goal.x, goal.y), [node[:2] for node in cave.nodes])
        self.assertIn("停在怯影之翼的洞里，离它", goal.note)
        self.assertIsNone(goto.den(goto.Goal("xysg", *BIG[:2], "红宝虫的刷新点")))


if __name__ == "__main__":
    unittest.main()
