"""从旁边开着的那一面飞进盖子底下：对准、看高低、撞住了退、看不见图标就退。用捡蛋那个会动的小世界加上盖子和墙，不碰游戏。"""
import json
import math
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import chest_book, egg_pick, egg_sightings, look_down, side_way
from src.kibo.side_way import Side
from tests.test_egg_pick import SCALE, TOP, World as Open

with patch.object(sys, "path", sys.path[:]):               # 那个脚本会往前面加几个文件夹，别留给别的测试
    from tools.build_side_ways import scan, ways_in


SIDE = Side(20., 22., 0., .4, .2, 2.5)
NEST = NS(id=7, x=1000., y=1000., height=TOP, side=SIDE)


class Cave(Open):
    """盖子在蛋上面 6 米，罩住 15 米；底下三面是墙，只有 SIDE.way 那一面开着，宽 WIDE 米。身子半径 1 米，头比脚高 2 米。"""
    WIDE, LID, REACHES, TILT = 8., 6., 15., 10.
    ICONS = True                                             # 图标出不出得来：换人扫过才有
    HIGHEST = 7.

    def __init__(self, seed=1, side=SIDE, **more):
        super().__init__(seed, **more)
        self.side, self.swept, self.hits, self.deepest, self.off_at = side, not self.ICONS, 0, 99., None
        self.x, self.y = side.at(NEST, SCALE, side.start + self.r.uniform(-8, 12))
        self.z = TOP + self.r.uniform(18, 30)

    def place(self, x=None, y=None):
        """在那条线上离巢几米（往外是正），偏出线几米。"""
        east, north = ((self.x if x is None else x) - 1000) * SCALE, (1000 - (self.y if y is None else y)) * SCALE
        a = math.radians(self.side.way)
        return east * math.sin(a) + north * math.cos(a), east * math.cos(a) - north * math.sin(a)

    def shut(self, x, y, z):
        """人在这里，身子碰不碰得到东西。"""
        out, aside = self.place(x, y)
        roof = TOP + self.LID + self.side.above(max(0., out)) - self.side.high             # 斜着进的，盖子越往外越高
        if math.hypot(out, aside) > self.REACHES or z > roof + 3.:
            return z < roof + 3. and out < 0
        lid, wall = z + 2. > roof, abs(aside) > self.WIDE / 2 - 1. or out < -2.
        return lid or wall

    def floor(self):
        return TOP if self.gap() < 3. else TOP - 4.

    def go(self, metres, drop=0.):
        a = math.radians(self.yaw_true)
        for _ in range(20):
            x, y, z = self.x + math.sin(a) * metres / 20 / SCALE, self.y - math.cos(a) * metres / 20 / SCALE, self.z - drop / 20
            if self.shut(x, y, z):
                self.hits += 1
                return
            self.x, self.y, self.z = x, y, max(self.floor(), z)

    def forward(self, seconds):
        super().forward(seconds)
        self.deepest = min(self.deepest, self.gap())

    def lift(self, way, seconds):
        self.t += seconds
        for _ in range(20):
            z = self.z + way * self.travel(seconds, self.fall) / 20
            if self.shut(self.x, self.y, z) or z < self.floor():
                return True
            self.z = z
        return False

    def marks(self):
        if self.down:
            return super().marks()
        far = [(-.3, -.25, 86)]
        if not self.egg or not self.riding or not self.swept:
            return far
        a = math.radians(self.yaw_true)
        east, south = (1000 - self.x) * SCALE, (1000 - self.y) * SCALE
        ahead, right, low = east * math.sin(a) - south * math.cos(a), east * math.cos(a) + south * math.sin(a), self.z - TOP
        b = math.radians(self.TILT)
        deep = self.behind + low * math.sin(b) + ahead * math.cos(b)
        if deep < .5:
            return far
        u, v = look_down.FOCAL * right / deep, look_down.FOCAL * (low * math.cos(b) - ahead * math.sin(b)) / deep
        size = math.hypot(u / .578, v / .325)
        u, v = (u / size, v / size) if size > 1 else (u, v)
        return [(u, v, int(math.hypot(right, ahead, low)) if self.r.random() > self.blind else None), *far]

    def level(self):
        self.down, self.t = False, self.t + 1.5

    def pitch(self):
        return self.TILT + self.r.uniform(-1., 1.)

    def scan(self):
        self.swept = self.ICONS

    def dismount(self):
        self.off_at = self.gap(), self.z - TOP
        super().dismount()

    def face(self, way):
        self.t, self.steps, self.facing = self.t + .1, self.steps + 1, (self.yaw_true + way) % 360
        a, far = math.radians(self.facing), self.r.uniform(.2, .5) / SCALE
        self.x, self.y = self.x + far * math.sin(a), self.y - far * math.cos(a)


class EggTests(unittest.TestCase):
    def test_flies_in_under_the_lid_and_picks_it(self):
        got, slow, near = 0, 0., []
        for seed in range(120):
            world = Cave(seed)
            try:
                got += egg_pick.pick(world, NEST, SCALE) == "普通奇波蛋·风"
            except egg_pick.Miss as miss:
                self.assertFalse(miss.gone, seed)
                continue
            near.append(world.off_at)
            slow = max(slow, world.t)
        self.assertGreaterEqual(got, 108)
        self.assertLess(slow, 75)
        self.assertTrue(all(gap < 3. and 1. < high < 4.5 for gap, high in near), near)

    def test_from_any_side_a_little_down_or_narrow(self):
        for side, wide, least in ((Side(212., 22., 0., .4, .2, 2.5), 8., 25), (Side(90., 24., 0., 0., 0., 2.5), 6., 22),
                                  (Side(350., 24., 4., 0., 0., 2.), 8., 24)):
            got, nest = 0, NS(id=7, x=1000., y=1000., height=TOP, side=side)
            for seed in range(30):
                world = Cave(seed, side)
                world.WIDE = wide
                try:
                    got += bool(egg_pick.pick(world, nest, SCALE))
                except egg_pick.Miss:
                    pass
            self.assertGreaterEqual(got, least, side)

    def test_the_icon_puts_a_wrong_height_right(self):
        """推算的高度差了十米，照它飞会撞在盖子上：图标写着几米、在画面多高，说得出真的差多少。"""
        for wrong in (-10., -5., 5., 10.):
            got = 0
            for seed in range(20):
                world = Cave(seed)
                world.WRONG = wrong
                try:
                    got += bool(egg_pick.pick(world, NEST, SCALE))
                except egg_pick.Miss:
                    pass
            self.assertGreaterEqual(got, 15, wrong)

    def test_no_icon_no_going_in(self):
        """换人扫过、左右看过还是没有图标：不进去，也不说没有蛋。"""
        for seed in range(10):
            world = Cave(seed)
            world.egg = None
            with self.assertRaisesRegex(egg_pick.Miss, side_way.UNSEEN) as got:
                egg_pick.pick(world, NEST, SCALE)
            self.assertEqual((False, False, True, []), (got.exception.gone, got.exception.again, world.riding, world.pressed))
            self.assertGreater(world.gap(), 12.)

    def test_something_in_the_way_is_not_pushed_against_for_ever(self):
        """那一面其实堵着：退两回换角度，再从头来一回，还不行就退到外面，不在底下下坐骑。"""
        for seed in range(12):
            world, real = Cave(seed), Cave.shut
            world.shut = lambda x, y, z, world=world: real(world, x, y, z) or world.place(x, y)[0] < 9.
            with self.assertRaises(side_way.Shut) as got:
                egg_pick.pick(world, NEST, SCALE)
            self.assertIn("挡着", str(got.exception), seed)
            self.assertTrue(world.riding)
            self.assertGreater(world.gap(), 14., "照原路退出来了")
            self.assertLess(world.t, 200)

    def test_what_is_left_to_walk_is_what_was_really_flown(self):
        """最后一下没走满就被挂住：还差几米照真的说，下来以后才知道要朝它挪几步。"""
        for wall in (3., 3.6):
            for seed in range(20):
                world, real = Cave(seed), Cave.shut
                world.shut = lambda x, y, z, world=world: real(world, x, y, z) or world.place(x, y)[0] < wall
                left = math.hypot(*side_way.enter(world, NEST, SIDE, SCALE))
                self.assertAlmostEqual(world.gap(), left, delta=1.4, msg=(wall, seed))

    def test_held_up_with_the_icon_out_of_sight(self):
        """差两米被挂住，低头又看不见图标：再挪的那一下也照真走的算，下来以后朝蛋点够步数。"""
        got = 0
        for seed in range(40):
            world, real = Cave(seed), Cave.shut
            world.shut = lambda x, y, z, world=world: real(world, x, y, z) or world.place(x, y)[0] < 2.2
            marks = world.marks
            world.marks = lambda world=world, marks=marks: [] if world.down else marks()
            try:
                got += bool(egg_pick.pick(world, NEST, SCALE))
            except egg_pick.Miss:
                pass
        self.assertGreater(got, 28)

    def test_stops_on_the_right_side_of_it(self):
        """停的地方偏在目标的东边、南边：东西、南北哪一样弄反了都不行。"""
        side = Side(130., 22., 0., 2.2, -1.2, 2.5)
        x, y = side.at(NEST, SCALE, 0.)
        self.assertEqual((2.2, -1.2), (round((x - 1000.) * SCALE, 6), round((1000. - y) * SCALE, 6)))
        for seed in range(20):
            world = Cave(seed, side)
            side_way.enter(world, NEST, side, SCALE)
            self.assertLess(math.dist((world.x, world.y), (x, y)) * SCALE, 1., seed)

    def test_an_icon_that_goes_out_half_way_means_back_out(self):
        for seed in range(12):
            world = Cave(seed)
            real = world.marks
            world.marks = lambda: real() if world.deepest > 14. else []
            with self.assertRaisesRegex(side_way.Shut, side_way.UNSEEN):
                egg_pick.pick(world, NEST, SCALE)
            self.assertTrue(world.riding)
            self.assertGreater(world.gap(), 14., seed)

    def test_the_icon_of_another_nest_is_not_followed(self):
        """后面三十米、旁边十来米还有别的巢：远近、方向和定位对不上的不认。"""
        for seed in range(20):
            world = Cave(seed)
            real = world.marks
            world.marks = lambda: [(.05, -.05, 52), (.5, .02, 21), *(real() or [])][::-1] if not world.down else real()
            world.blind = .6
            try:
                egg_pick.pick(world, NEST, SCALE)
            except egg_pick.Miss as miss:
                self.assertNotIn("挡着", str(miss), seed)

    def test_the_open_ones_still_come_down_from_above(self):
        world = Open(3)
        self.assertEqual("普通奇波蛋·风", egg_pick.pick(world, NS(id=7, x=1000., y=1000., height=TOP, side=None), SCALE))


class LevelTests(unittest.TestCase):
    def test_there_and_back(self):
        for pitch in (0., 10., 73.3):
            for place in ((0., 20., 3.), (-4., 30., -6.), (2., 9., 1.)):
                a, (right, ahead, low) = math.radians(pitch), place
                deep = look_down.BEHIND_M + low * math.sin(a) + ahead * math.cos(a)
                u, v = look_down.FOCAL * right / deep, look_down.FOCAL * (low * math.cos(a) - ahead * math.sin(a)) / deep
                self.assertLess(math.dist(place, look_down.level(u, v, math.hypot(*place), pitch)), 1e-6)

    def test_agrees_with_what_was_flown(self):
        """2026-12-26 主人平着飞进大荷叶底下那一段：图标在画面的哪一行、定位说离巢平着几米。镜头低十度半的话，高低一直差一到三米半，远近也对得上。"""
        for row, metres, flat in ((379, 45, 45.0), (428, 37, 37.8), (454, 29, 29.5), (464, 27, 27.3), (481, 24, 24.6), (500, 22, 22.4), (519, 20, 19.6), (584, 14, 14.4)):
            _, ahead, low = look_down.level(0., (row - 540) / 1080, metres + .5, 10.5)
            self.assertAlmostEqual(flat, ahead, delta=1.)
            self.assertTrue(.8 < low < 3.6, (metres, low))


class ScanTests(unittest.TestCase):
    """算表：哪里停得了。一块平地，离地两米搭一块板，目标就在板底下。"""

    def stops(self, *slab):
        full = np.zeros((184, 184, 40), np.uint8)
        full[:, :, :10] = 1
        full[slab] = 1
        return {(round(92 + row["stop"][0] * 2), round(92 + row["stop"][1] * 2)) for row in scan(full, np.zeros(3), (46.25, 5., 46.25), 0., lambda *at: False)}

    def test_does_not_stop_above_an_awning(self):
        """停在棚子上头，人就落在棚顶上，够不着底下的箱子（100704 真出过）。"""
        self.assertEqual(set(), self.stops(slice(80, 105), slice(80, 105), 14))
        beside = self.stops(slice(88, 93), slice(80, 105), 14)
        self.assertTrue(beside and all(a >= 94 or a < 87 for a, _ in beside), beside)

    def test_only_stops_where_it_lands_steadily(self):
        """宝箱停的地方，落得稳的才要；问的是真要停的那一点、那么高。一面都不剩的照旧用不看这一条的：不能变回「去不了」（100704）。"""
        full = np.zeros((184, 184, 40), np.uint8)
        full[:, :, :10] = 1
        place, asked = (full, np.zeros(3), (46.25, 5., 46.25), 1.4, lambda *at: False), []
        plain = scan(*place)
        picked = {row["stop"] for row in plain}
        rows, steady = ways_in(*place, lambda *stop: asked.append(stop) or stop not in picked and stop[2] >= 2.)
        self.assertTrue(steady and rows)
        for east, north, high in (row["stop"] for row in rows):
            self.assertTrue((east, north, high) in asked and (east, north, high) not in picked and high >= 2., rows)
        self.assertEqual((plain, False), ways_in(*place, lambda *stop: False))
        self.assertEqual((plain, True), ways_in(*place, None), "蛋不看这一条")

    def test_comes_in_high_enough_to_be_a_metre_low(self):
        """目标四周 3 米外一圈栏杆，高一米半。平着进、贴着栏杆顶过去的，低一点就撞在栏杆上、在外头下了坐骑（101001、102011）：宝箱要高出一米来。蛋的照旧。"""
        full = np.zeros((184, 184, 40), np.uint8)
        full[:, :, :10] = 1
        full[86:99, 86:99, 10:13] = 1
        full[87:98, 87:98, 10:13] = 0
        place = full, np.zeros(3), (46.25, 5., 46.25), 1.4, lambda *at: False
        high = lambda steady: {row["stop"][2] for row in ways_in(*place, steady)[0]}
        self.assertEqual({1.5}, high(None))
        self.assertEqual({2.5}, high(lambda *stop: True))


class TableTests(unittest.TestCase):
    def test_only_for_the_terrain_it_was_worked_out_on(self):
        version = json.loads(side_way.SHIPPED.read_text(encoding="utf-8"))["data"]
        self.assertTrue(side_way.sides("xysg", version))
        self.assertEqual({}, side_way.sides("xysg", "0"))
        self.assertEqual({}, side_way.sides("xll", version))

    def test_another_server_does_not_go_in(self):
        """外服关着：那几处蛋、宝箱照旧算去不了，换回国服马上又去得了。"""
        from src.kibo import game_version
        version = json.loads(side_way.SHIPPED.read_text(encoding="utf-8"))["data"]
        ways = lambda: (side_way.sides("xysg", version), [spot for spot in chest_book.spots("xysg") if spot.side])
        for lang in (None, "zh-TW", "ja", "zh-CN"):
            with self.subTest(lang=lang), patch.object(game_version, "server", return_value=lang):
                self.assertEqual([lang in (None, "zh-CN")] * 2, [bool(one) for one in ways()])
                self.assertTrue(all(spot.side or spot.closed for spot in chest_book.spots("xysg") if spot.id == 100702))

    def test_goes_with_the_other_tables(self):
        """只收从上面下不去的；起点头上空着，离得够远；停的地方就在目标旁边、比它高。"""
        table = json.loads(side_way.SHIPPED.read_text(encoding="utf-8"))
        eggs, boxes = (json.loads(one.SHIPPED.read_text(encoding="utf-8")) for one in (egg_sightings, chest_book))
        self.assertEqual({table["data"]}, {eggs["data"], boxes["data"]}, "重跑 tools/build_side_ways.py")
        for region in ("xysg", "fls"):
            shut = {int(id) for id in eggs[region]["shut"]} | {row[0] for row in boxes[region]["spots"] if row[6]}
            sides = side_way.sides(region, table["data"])
            self.assertLessEqual(set(sides), shut)
            for id, side in sides.items():
                self.assertTrue(16. <= side.start <= 40. and 0. <= side.rise <= 4. and math.hypot(side.east, side.north) <= 2.6 and 0. <= side.high <= 4., (id, side))
        self.assertTrue(all(spot.side and not spot.closed for region in ("xysg", "fls") for spot in chest_book.spots(region) if spot.id in side_way.sides(region, table["data"])))

    def test_where_it_starts(self):
        """方向是站在目标上往外看：东边 20 米开始，起点就在图上右边。"""
        side = Side(90., 20., 8., 0., 1., 2.)
        x, y = side.at(NEST, SCALE)
        self.assertAlmostEqual(20., (x - 1000.) * SCALE)
        self.assertAlmostEqual(1., (1000. - y) * SCALE)
        self.assertEqual([2., 6., 10., 10.], [side.above(metres) for metres in (0., 10., 20., 35.)])
        self.assertEqual(side.at(NEST, SCALE, 0.), side.path(NEST, SCALE)[0])
        self.assertEqual((x, y), side.path(NEST, SCALE)[-1], "从停的地方一直到起点")


if __name__ == "__main__":
    unittest.main()
