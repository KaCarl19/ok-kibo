"""群落循环的计划（src/kibo/hunt_plan.py）。数据都是编的；要用本机真数据核对的测试，没有数据时跳过。"""
import json
import math
import os
import random
import tempfile
import unittest
from dataclasses import asdict, replace
from itertools import combinations, permutations
from math import cos, dist, inf, radians, sin
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import hunt_plan as hp
from src.kibo.game_data import NODATA, UNIT_M, WATER, Grid, RegionData
from src.kibo.hunt_plan import Line, Meter, Pace, Rates, Spot, Want

# 编的概率：击杀重生 1%、2%，凌晨 4 点是它的 5 倍
RATES = Rates({"900001": .01, "900002": .02}, {"900001": .05, "900002": .10}, "测试")
ANY = dict(can_fight=lambda code: True)      # 编的编号不在物种表里，「能不能打」单独测
HARVEST = Path("harvest")
SPECIAL_FILE = HARVEST / "world/world/kibo_special.json"
SPAWN_FILE = HARVEST / "gapfill/world/world/spawn_points.json"
LEVEL_FILE = HARVEST / "tables/local/tables/world_difficulty_obj_level.json"


def spot(key, x=0., z=0., members=(("900001", 3),), **more):
    more.setdefault("respawn_s", 600.)
    more.setdefault("levels", ((1, 10), (5, 50)))
    return Spot(key, "xysg", f"群落{key}", x, z, tuple(members), **more)


class ChanceTests(unittest.TestCase):
    def test_hand_worked_row(self):
        # 手算：特殊合计 100+200+30+60+10=400，总和 1,000,000，正好万分之四，平均 2,500 只出一只
        row = {"普通": 999_600, "异色": 100, "闪光": 200, "异色闪光": 30, "星彩": 60, "星彩闪光": 10}
        self.assertAlmostEqual(hp.chance(row), .0004, places=12)
        self.assertAlmostEqual(1 / hp.chance(row), 2500, places=6)
        self.assertIsNone(hp.chance({"普通": 0, "异色": 0}))
        self.assertIsNone(hp.chance({"异色": 5}))

    def test_rates_from_document(self):
        row = {"普通": 990_000, "异色": 10_000}
        daily = {"普通": 950_000, "异色": 50_000}
        doc = {"species": [{"id": 900001, "refresh_once_ppm": row, "refresh_daily_ppm": daily},
                           {"id": 900003, "refresh_once_ppm": None, "refresh_daily_ppm": None},
                           {"id": 900004}]}
        rates = hp.rates_from(doc)
        self.assertAlmostEqual(rates.of("900001"), .01)
        self.assertAlmostEqual(rates.of(900001, daily=True), .05)
        self.assertIsNone(rates.of("900003"))
        self.assertIsNone(rates.of("900004"))
        self.assertIsNone(hp.rates_from({}).of("900001"))

    def test_source_order(self):
        """odds.py 有就用它的；没有才自己算；都没有就说没有。"""
        row = {"普通": 960_000, "闪光": 40_000}
        table = [{"key": "pet:900001", "respawn": json.dumps(row), "daily": json.dumps({"普通": 80, "异色": 20})}]
        with patch("src.kibo.channel.knowledge.base", lambda root=None: SimpleNamespace(rows=lambda sql: table)):
            rates = hp.load_rates("没有这个文件.json")
        self.assertEqual((rates.source, rates.of("900001"), rates.of("900001", daily=True)), ("odds.py", .04, .2))
        for broken in (lambda root=None: None, lambda root=None: SimpleNamespace(rows=lambda sql: [{"键": 1}])):
            with patch("src.kibo.channel.knowledge.base", broken), tempfile.TemporaryDirectory() as folder:
                self.assertIsNone(hp.load_rates(Path(folder) / "没有.json"))
                path = Path(folder) / "概率.json"
                path.write_text(json.dumps({"species": [{"id": 900001, "refresh_once_ppm": row}]}), encoding="utf-8")
                self.assertEqual(hp.load_rates(path).of("900001"), .04)

    def test_same_formula_as_odds(self):
        from src.kibo import odds
        for row in ({"普通": 999_600, "异色": 100, "闪光": 299}, {"普通": 7, "星彩": 3}):
            self.assertAlmostEqual(hp.chance(row), odds.chance(row)[0], places=15)


class ChooseTests(unittest.TestCase):
    def pick(self, *spots, keep_out=(), **want):
        kept, dropped = hp.choose(spots, Want(**want), RATES, keep_out=keep_out, **ANY)
        return [s.key for s in kept], dict(dropped)

    def test_every_reason(self):
        good = spot("好")
        cases = {
            "不出特殊奇波": spot("a", special=False),
            "首领": spot("b", kind="首领"),
            "任务怪": spot("c", kind="任务"),
            "要做完主线「约定的夙愿之星」才出现": spot("d", quest=True),
            "这会儿不出现": spot("e", appear="夜晚"),
            "等级太高": spot("f", levels=((1, 61),)),
            "查不到等级": spot("g", levels=()),
            "在首领领地里": spot("h", x=500.),
            "落点太陡": spot("i", rough=9.),
            "重生规则没认出来": spot("j", respawn_s=None),
            "没有概率数据": spot("k", members=(("900009", 2),)),
        }
        for reason, bad in cases.items():
            with self.subTest(reason):
                keys, dropped = self.pick(good, bad, tier=1, max_level=60, daylight=True, keep_out=[(510., 0., 60.)])
                self.assertEqual(keys, ["好"])
                self.assertEqual(dropped, {reason: 1})

    def test_species_and_family(self):
        near, kin = spot("a"), spot("b", members=(("900002", 3),))
        self.assertEqual(self.pick(near, kin, codes=("900001",)), (["a"], {"不是选的奇波": 1}))
        self.assertEqual(self.pick(near, kin, codes=("900001", "900002")), (["a", "b"], {}))

    def test_groups_with_protected_kibo_are_never_attacked(self):
        kept, dropped = hp.choose([spot("a"), spot("b", members=(("900001", 2), ("900002", 1)))], Want(), RATES,
                                  can_fight=lambda code: code == "900001")
        self.assertEqual(([s.key for s in kept], dropped), (["a"], {"有不能打的奇波": 1}))
        self.assertEqual(hp.choose([spot("a")], Want(), RATES)[1], {"有不能打的奇波": 1}, "不在物种表里的一律不打")

    def test_unknown_time_keeps_only_all_day_spots(self):
        keys, dropped = self.pick(spot("a", appear="白天"), spot("b"))
        self.assertEqual((keys, dropped), (["b"], {"只在白天出现，软件还不会挑时候": 1}))
        self.assertEqual(self.pick(spot("a", appear="白天"), daylight=True)[0], ["a"])

    def test_no_level_limit_means_no_level_filter(self):
        self.assertEqual(self.pick(spot("a", levels=()))[0], ["a"])

    def test_map_without_the_lowest_tier_uses_the_next_one_up(self):
        no_first = spot("a", levels=((2, 45), (3, 60)))
        self.assertEqual(self.pick(no_first, tier=1, max_level=50)[0], ["a"])
        self.assertEqual(self.pick(no_first, tier=3, max_level=50)[1], {"等级太高": 1})
        self.assertEqual(self.pick(no_first, tier=4, max_level=50)[1], {"查不到等级": 1})

    def test_other_forbidden_places(self):
        kept, dropped = hp.choose([spot("a"), spot("b", 500.)], Want(), RATES, avoid=lambda x, z: x > 100, **ANY)
        self.assertEqual(([s.key for s in kept], dropped), (["a"], {"在不能去的地方": 1}))

    def test_boss_circles_use_learned_radius(self):
        rows = [{"category": "boss", "scene": 100, "x": 100., "z": 0., "group": {"domain_range": 20}},
                {"category": "fixed", "scene": 100, "x": 0., "z": 0., "group": {"domain_range": 0}},
                {"category": "boss", "scene": 101, "x": 5., "z": 5., "group": None}]
        self.assertEqual(hp.boss_circles(rows, "xysg"), [(100., 0., 60.)])
        self.assertEqual(hp.boss_circles(rows, "xysg", learned=[(103., 2., 90.)]), [(100., 0., 90.)])
        self.assertEqual(hp.boss_circles(rows, "fls"), [(5., 5., 60.)])


class LineTests(unittest.TestCase):
    """单子上一系一系地记：各带各的进化形态，选重了的合成一系。"""

    def lines(self, *kinds, **more):
        return [(line.text, line.codes) for line in hp.pick(kinds, **more)]

    def test_each_one_says_for_itself_whether_its_other_forms_come_along(self):
        self.assertEqual([("苗鸡一系", ("500023", "500024")), ("木灵苞", ("500046",)), ("嘟噜", ("500132",))],
                         self.lines(("苗鸡", True), ("木灵苞", False), ("嘟噜", True)), "嘟噜没有别的形态，不说「一系」")
        self.assertEqual([("苗鸡", ("500023",)), ("木灵苞一系", ("500046", "500047", "500048"))], self.lines(("500023", False), ["木灵苞", True]))
        self.assertEqual("苗鸡一系（菜鸡）", Line("苗鸡", ("500024",), True).full, "有的形态这一档碰不上，剩下一种也还是这一系，别叫成碰不上的那种")

    def test_names_alone_still_work(self):
        self.assertEqual([("苗鸡", ("500023",)), ("嘟噜", ("500132",))], self.lines("苗鸡", "500132"))
        self.assertEqual([("菜鸡一系", ("500023", "500024")), ("嘟噜", ("500132",))], self.lines("菜鸡", "嘟噜", family=True))
        self.assertEqual(hp.pick(["苗鸡"]), hp.pick("苗鸡"))

    def test_the_same_one_twice_is_one_line(self):
        chickens = "500023", "500024"
        self.assertEqual([("菜鸡一系", chickens)], self.lines(("苗鸡", False), ("菜鸡", True)))
        self.assertEqual([("苗鸡一系", chickens)], self.lines(("苗鸡", True), ("菜鸡", True)))
        self.assertEqual([("木灵苞一系", ("500046", "500047", "500048")), ("嘟噜", ("500132",))],
                         self.lines(("蔓音花", False), ("嘟噜", False), ("木灵朵", False), ("木灵苞", True)))
        self.assertEqual([("苗鸡", chickens[:1]), ("菜鸡", chickens[1:])], self.lines(("苗鸡", False), ("菜鸡", False)), "两样都只要它自己：各算各的")
        for picks in ((("秋日守望者", False), ("跳跳稻草人", True)), (("跳跳稻草人", True), ("秋日守望者", False))):
            (text, codes), = self.lines(*picks)
            self.assertEqual(("跳跳稻草人一系", {"500469", "500470", "500562"}), (text, set(codes)), "一样多的时候，照连同进化形态的那个叫")

    def test_bare_numbers_are_sorted_into_lines(self):
        """老的单子、AI 通道给的是一串编号，没说选的是哪个名字。"""
        flat = "500023", "500046", "500024", "500132", "500048", "没见过的"
        want = [("苗鸡一系", ("500023", "500024")), ("木灵苞、蔓音花", ("500046", "500048")), ("嘟噜", ("500132",)), ("没见过的", ("没见过的",))]
        self.assertEqual(want, [(line.text, line.codes) for line in hp.group(flat)])
        self.assertEqual(want[:-1], self.lines(*flat[:-1]))
        self.assertEqual([("秋日守望者", ("500470", "500562"))], self.lines("秋日守望者"), "一个名字两个编号，是一种，不是两种")
        self.assertEqual([("跳跳稻草人一系", ("500469", "500470", "500562"))], self.lines("跳跳稻草人", "秋日守望者"))

    def test_the_last_order_can_be_filled_in_again(self):
        """界面把上次的单子填回来，名字照原样再交一遍，还是同一张单子。一系里只要几种的，名字用顿号隔开。"""
        for lines in (hp.group(("500046", "500048", "500023", "500024")), hp.pick([("苗鸡", False), ("菜鸡", False)]), hp.pick([("秋日守望者", False)])):
            self.assertEqual(lines, hp.pick([(line.name, line.family) for line in lines]))
        self.assertEqual(self.lines("苗鸡", "嘟噜"), self.lines("苗鸡、嘟噜"))
        self.assertEqual(self.lines(("苗鸡", False), ("嘟噜", False)), self.lines(("苗鸡、嘟噜", False)), "不是一系的，写在一起也还是两系")

    def test_what_cannot_be_written_is_refused_with_the_reason(self):
        for kinds, said in ((["没有这种"], "没有这种"), (["乌尔"], "不能打"), ([("500297", True)], "不能打"), ([("苗鸡", "是")], "要写"), ([("苗鸡",)], "要写"),
                            ([12], "要写"), (("苗鸡", True), "要写")):
            with self.subTest(kinds), self.assertRaisesRegex(ValueError, said):
                hp.pick(kinds)


class BuildTests(unittest.TestCase):
    PACE = Pace(fly_mps=10., hop_s=10., station_s=30., look_s=2., kill_s=8., rough_s=10.)

    def build(self, spots, **more):
        more.setdefault("pace", self.PACE)
        return hp.build(spots, Want(), RATES, region="xysg", **ANY, **more)

    def test_near_cluster_beats_far_spots(self):
        cluster = [spot(f"近{i}", 80. * i, 40. * (i % 2)) for i in range(12)]
        far = [spot(f"远{i}", 5000. + 900. * i, 5000.) for i in range(6)]
        plan = self.build(far + cluster)
        self.assertTrue(all(s.key.startswith("近") for s in plan.spots), [s.key for s in plan.spots])
        self.assertGreaterEqual(plan.forecast.loop_s, 600.)

    def test_a_wall_in_between_costs_time(self):
        """12-23 实飞：四面都是八十米大树的那一处，直线 180 米飞了一分多钟，先升十七秒，再降二十秒。隔着高的，时间要算上；宁可先传送，或者先去好飞的那处。"""
        from types import SimpleNamespace as NS
        wall = lambda high: NS(data=NS(surface=NS(at=lambda x, z: 100.)), need_near=lambda xs, zs: np.where(abs(xs - 90.) < 10., 115. + high, 115.))
        self.assertEqual(0., hp.climb(wall(0.), (0., 0.), (180., 0.)), "平地上召坐骑带上去的那一截，加上边飞边升，不用另外停")
        self.assertEqual(0., hp.climb(wall(20.), (0., 0.), (180., 0.)), "矮的边飞边升就过去了")
        self.assertAlmostEqual(2 * 60. / hp.CLIMB_MPS, hp.climb(wall(100.), (0., 0.), (180., 0.)), delta=4.)
        self.assertEqual(0., hp.climb(NS(data=NS(surface=NS(at=lambda x, z: None)), need_near=wall(9.).need_near), (0., 0.), (180., 0.)), "看不出多高的当平地")
        for high, start in ((0., 15.), (20., 15.), (100., 75.)):
            self.assertAlmostEqual(start, hp.rise(wall(high), (0., 0.), (180., 0.)), delta=4., msg="起飞原地升多高：够平时的净空，又越得过前面")
        self.assertAlmostEqual(15., hp.rise(wall(100.), (180., 0.), (110., 0.)), delta=.1, msg="墙在目标后面，不用管")
        near, open_ = spot("墙后"), spot("开阔")
        near = replace(near, x=180., climbs=(("起", 24.),), station=2000.)
        here = spot("起")
        self.assertAlmostEqual(24., hp.leg(here, near, self.PACE) - hp.leg(here, replace(near, climbs=()), self.PACE))
        self.assertAlmostEqual(hp.leg(here.where, near, self.PACE), hp.leg(here, replace(near, climbs=()), self.PACE), msg="只知道一个点的，当平地")
        self.assertLess(hp.leg(here, replace(near, station=20.), self.PACE), hp.leg(here, near, self.PACE), "旁边有传送点的，传送过去不用翻")

    def test_leaves_a_cave_by_teleport(self):
        """洞里召不出坐骑，出来都是传送走：不能照直着飞出来估（估 34 秒，真走了 74 秒，排出来的次序就绕了远路）。"""
        inside, near = replace(spot("b", 0., 0.), den="甲洞"), spot("a", 80., 0., station=300.)
        self.assertAlmostEqual(hp.leg(inside, near, self.PACE), self.PACE.station_s + 300. / self.PACE.fly_mps + self.PACE.hop_s)
        self.assertLess(hp.leg(spot("b", 0., 0.), near, self.PACE), hp.leg(inside, near, self.PACE))
        self.assertLess(hp.leg(inside, replace(near, den="甲洞"), self.PACE), hp.leg(inside, near, self.PACE), "还在同一个洞里的不用出来")

    def test_nearest_station_shortens_the_leg(self):
        here = (0., 0.)
        far = spot("a", 3000., 0.)
        self.assertAlmostEqual(hp.leg(here, far, self.PACE), 310.)
        self.assertAlmostEqual(hp.leg(here, spot("a", 3000., 0., station=100.), self.PACE), 50.)
        self.assertAlmostEqual(hp.leg(here, spot("a", 3000., 0., station=100., rough=1.5), self.PACE), 60.)

    def test_richer_species_is_preferred(self):
        rich = [spot(f"富{i}", 100. * i, 0., (("900002", 3),)) for i in range(10)]
        poor = [spot(f"穷{i}", 100. * i, 3000., (("900001", 3),)) for i in range(10)]
        self.assertTrue(all(s.key.startswith("富") for s in self.build(poor + rich).spots))

    def test_order_is_a_short_tour(self):
        ring = [spot(str(i), 500 * math.cos(math.tau * i / 10), 500 * math.sin(math.tau * i / 10)) for i in range(10)]
        random.Random(3).shuffle(ring)
        order = [int(s.key) for s in self.build(ring, lap=math.inf).spots]
        self.assertEqual(len(order), 10)
        gaps = {(order[i] - order[i - 1]) % 10 for i in range(10)}
        self.assertTrue(gaps in ({1}, {9}), order)

    def test_deterministic_capped_and_signed(self):
        many = [spot(str(i), 60. * (i % 20), 60. * (i // 20)) for i in range(200)]
        first, second = self.build(many, most=9), self.build(list(reversed(many)), most=9)
        self.assertEqual([s.key for s in first.spots], [s.key for s in second.spots])
        self.assertLessEqual(len(first.spots), 9)
        self.assertEqual(first.signature, second.signature)
        self.assertNotEqual(first.signature, self.build(many, most=8).signature)

    def test_nothing_left_says_why(self):
        with self.assertRaises(ValueError) as caught:
            self.build([spot("a", special=False), spot("b", special=False)])
        self.assertIn("不出特殊奇波 2 处", str(caught.exception))

    def test_low_tier_never_goes_below_what_the_species_needs(self):
        plan = self.build([spot("a"), spot("b", 100.)], gates={"900001": 2})
        self.assertEqual((plan.min_tier, plan.want.tier), (2, 2))
        self.assertEqual(self.build([spot("a")], gates={"900002": 3}).min_tier, 1)
        self.assertEqual((2, 1), (plan.first_tier, self.build([spot("a")], gates={"900002": 3}).first_tier))
        strong = [spot("a", levels=((1, 10), (2, 90)))]          # 要到第 2 档才出现，那就得按第 2 档的等级看打不打得过
        with self.assertRaisesRegex(ValueError, "等级太高 1 处"):
            hp.build(strong, Want(("900001",), max_level=50), RATES, region="xysg", gates={"900001": 2}, **ANY)


class LapTests(unittest.TestCase):
    """一圈不超过十分钟：它们打完十分钟就重生，转得再慢，先打的那几处就白站着。"""
    PACE, A, B = BuildTests.PACE, Line("甲", ("900001",)), Line("乙", ("900002",))

    def build(self, spots, lines=(), **more):
        want = Want(tuple(code for line in lines for code in line.codes), lines=tuple(lines))
        return hp.build(spots, want, RATES, region="xysg", **{"pace": self.PACE, **ANY, **more})

    def test_hand_worked_lap(self):
        """路上加打，不算等重生的：两处隔 500 米，来回各 50 秒，起落各 10 秒，看一眼各 2 秒，三只各 8 秒。"""
        plan = self.build([spot("a"), spot("b", 500.)])
        self.assertAlmostEqual(2 * (50 + 10 + 2 + 24), plan.busy_s)
        self.assertGreater(plan.forecast.loop_s, 600., "预计一圈多久，照旧算上等重生的")
        self.assertEqual("一圈 2 处 6 只，大约 2 分 52 秒，在 10 分钟以内", plan.lap_text())
        self.assertEqual("一圈 2 处 6 只，上一圈实测 11 分 5 秒，超过了 10 分钟", plan.lap_text(665.))
        self.assertEqual(["45 秒", "3 分钟", "9 分 21 秒"], [hp.clock(seconds) for seconds in (45., 180., 561.)])

    def test_places_that_do_not_fit_are_left_out_and_named(self):
        """二十处排成一长条，去不完：能进多少进多少，一圈在十分钟以内；带不进去的是哪几处，说出来。时间放宽了就多去几处。"""
        row = [spot(str(i), 400. * i, site=f"群落{i}") for i in range(20)]
        plan, longer, free = self.build(row), self.build(row, lap=1200.), self.build(row, lap=math.inf)
        self.assertTrue(450. < plan.busy_s <= 600., plan.busy_s)
        self.assertTrue(plan.busy_s < longer.busy_s <= 1200., longer.busy_s)
        self.assertLess(len(plan.spots), len(longer.spots))
        self.assertGreater(free.busy_s, 600.)
        self.assertEqual({s.key for s in row}, {s.key for s in (*plan.spots, *plan.left)})
        self.assertRegex(plan.lap_text(), rf"^一圈 {len(plan.spots)} 处 {3 * len(plan.spots)} 只，大约 .+，在 10 分钟以内。另外 {len(plan.left)} 处也去得了，10 分钟里带不进去：(群落\d+「群落\d+」、?){{5}}等$")
        self.assertIn("一圈最多去 3 处，带不进去", self.build(row, most=3).lap_text())

    def test_every_line_still_goes_somewhere(self):
        """有一系只住在老远：一圈非超不可，也得去，只是别的都往短里减，话里说清超过了。它有两处的，去省时间的那处。"""
        near, far = [spot(f"甲{i}", 300. * i) for i in range(6)], spot("乙远", 9000., members=(("900002", 3),))
        plan = self.build([*near, far, spot("乙近", 6000., members=(("900002", 1),))], (self.A, self.B))
        self.assertEqual(["乙近"], [s.key for s in plan.spots if s.key[0] == "乙"])
        self.assertEqual(1, sum(s.key[0] == "甲" for s in plan.spots))
        self.assertIn("超过了 10 分钟", plan.lap_text())

    def test_a_place_can_be_put_aside(self):
        """先不去的那处不在一圈里，预计照剩下的算，还记得它去得了。"""
        plan = self.build([spot("a", site="群落1"), spot("b", 500.), spot("c", 900.)])
        less = plan.without({"a"})
        self.assertEqual(({"b", "c"}, ["a"]), ({s.key for s in less.spots}, [s.key for s in less.left]))
        self.assertLess(less.forecast.kills_per_hour, plan.forecast.kills_per_hour)
        self.assertLess(less.busy_s, plan.busy_s)
        self.assertIs(plan, plan.without(()))


class SeveralLinesTests(unittest.TestCase):
    """一张单子上好几系：每一系都要去到，剩下的名额给最划算的。"""
    PACE = BuildTests.PACE
    RATES = Rates({"900001": .01, "900002": .02, "900003": .0001, "900004": .0001}, {"900001": .05, "900002": .10, "900003": .0005}, "测试")
    LINES = A, B, C = tuple(Line(name, (code,)) for name, code in (("甲", "900001"), ("乙", "900002"), ("丙", "900003")))

    def build(self, spots, lines=LINES, want=None, **more):
        want = Want(tuple(code for line in lines for code in line.codes), lines=tuple(lines), **want or {})
        return hp.build(spots, want, self.RATES, region="xysg", **{"pace": self.PACE, "lap": math.inf, **ANY, **more})         # 一圈多久先不管，那一条在 LapTests

    @staticmethod
    def home(key, x, z, code, n=3, **more):
        return spot(key, x, z, ((code, n),), **more)

    def test_even_the_poorest_line_gets_a_place(self):
        near = [self.home(f"{name}{i}", 80. * i, 80. * k, code) for i in range(8) for k, (name, code) in enumerate((("甲", "900001"), ("乙", "900002")))]
        poor = [self.home("丙远", 9000., 0., "900003", 1), self.home("丙近", 3000., 0., "900003", 1)]
        keys = [s.key for s in self.build(near + poor, most=6).spots]
        first, second, third = ([key for key in keys if key[0] == name] for name in "甲乙丙")
        self.assertEqual((6, ["丙近"], True), (len(keys), third, bool(first)))
        self.assertGreater(len(second), len(first), "剩下的名额给最划算的")
        self.assertFalse([s.key for s in self.build(near + poor, (self.A, self.B), most=6).spots if s.key[0] == "丙"], "没选它就不去")

    def rate(self, tour):
        """一圈每秒换来的期望，另写一遍来对：重生从打完那一刻算起，所以一圈至少是看清、打完、再加重生那么久。"""
        stay = [self.PACE.look_s + self.PACE.kill_s * s.count for s in tour]
        return sum(n * self.RATES.of(code) for s in tour for code, n in s.members) / max(self.busy(tour), *(s.respawn_s + more for s, more in zip(tour, stay)))

    def busy(self, tour):
        return sum(self.PACE.look_s + self.PACE.kill_s * s.count + hp.leg(tour[i - 1].where, s, self.PACE) for i, s in enumerate(tour))

    def test_the_rest_go_where_the_total_is_best(self):
        """去哪几处、按什么顺序，一种一种全试过去，最好的也好不过它多少。一圈有上限的，在上限以内的里面挑；一种都不在上限以内的，挑最短的。"""
        for lap, seed, least in ((math.inf, 5, .97), (600., 5, .97), (450., 7, .97)):
            with self.subTest(lap=lap):
                self.assertGreater(self.compare(random.Random(seed), lap), least)

    def compare(self, rng, lap):
        worst = 1.
        for _ in range(12):
            spots = [self.home(str(i), rng.uniform(0., 4000.), rng.uniform(0., 4000.), rng.choice(("900001", "900002", "900003")), rng.choice((2, 3, 4))) for i in range(7)]
            lines = [line for line in self.LINES if any(map(line.at, spots))]
            tours = [(some[0], *rest) for n in range(1, 5) for some in combinations(spots, n) if all(any(map(line.at, some)) for line in lines) for rest in permutations(some[1:])]
            plan = self.build(spots, lines, most=4, lap=lap)
            self.assertTrue(all(any(map(line.at, plan.spots)) for line in lines))
            self.assertAlmostEqual(self.busy(plan.spots), plan.busy_s)
            if not (fits := [tour for tour in tours if self.busy(tour) <= lap]):
                worst = min(worst, min(map(self.busy, tours)) / plan.busy_s)
                continue
            self.assertLessEqual(plan.busy_s, lap + 1e-6)
            best = max(map(self.rate, fits))
            self.assertAlmostEqual(1., plan.forecast.per_hour / 3600. / self.rate(plan.spots), places=6, msg="挑的时候和预计的时候，一圈多久是同一个算法")
            worst = min(worst, self.rate(plan.spots) / best)
        return worst

    def test_a_single_place_is_the_best_one(self):
        """只去一处的，去最划算的那一处，不管它旁边热不热闹。"""
        dull = [self.home(f"{k}{i}", 3000. * k + 60. * i, 0., "900001", 2) for k in range(7) for i in range(5)]
        rich = self.home("独一处", 0., 5000., "900002", 5)
        self.assertEqual(["独一处"], [s.key for s in self.build([*dull, rich], (Line("甲乙", ("900001", "900002")),), most=1).spots])

    def test_a_crowd_that_holds_everybody_up_is_not_worth_it(self):
        """重生从打完那一刻算起：打一大群要很久，整圈都跟着变长，别的几处也都少去了。"""
        small = [self.home(str(i), 60. * i, 0., "900002", 1) for i in range(8)]
        crowd = self.home("一大群", 240., 60., "900003", 12)
        plan = self.build([*small, crowd], (Line("乙丙", ("900002", "900003")),))
        self.assertEqual({s.key for s in small}, {s.key for s in plan.spots})

    def test_too_few_places_for_the_lines(self):
        spots = [self.home(line.name, 100. * i, 0., *line.codes) for i, line in enumerate(self.LINES)]
        with self.assertRaisesRegex(ValueError, "^最多去 2 处，放不下 3 种：处数调到 3 以上，或者少选几种$"):
            self.build(spots, most=2)
        with self.assertRaisesRegex(ValueError, "^一张单子最多放 24 种，现在有 25 种：少选几种$"):       # 处数最多也就能调到 24
            hp.check_room([self.A] * 25, 8)
        self.assertEqual({"甲", "乙"}, {s.key for s in self.build(spots[:2], most=2).spots}, "有一种这张图上没有，那就放得下")

    def test_a_line_that_cannot_be_had_is_said_and_the_others_go_on(self):
        spots = [spot("甲"), self.home("丙", 100., 0., "900003", levels=((1, 80),))]
        elsewhere = {line: {"xysg": (9, {}), "fls": (2 * (line is self.B), {})} for line in self.LINES}       # 另外问来的，别的图上有几处
        plan = self.build(spots, want=dict(max_level=50), elsewhere=elsewhere)
        self.assertEqual((["甲"], (self.A,), ("900001",)), ([s.key for s in plan.spots], plan.lines, plan.want.codes))
        self.assertEqual((self.B, self.C), tuple(line for line, _ in plan.absent))
        said = "乙：新芽山谷没有，弗利斯城邦有 2 处能去；丙：新芽山谷有 1 处，去不了（等级太高 1 处），弗利斯城邦没有"
        self.assertEqual(said, hp.said(dict(plan.absent)))
        self.assertEqual((), self.build(spots[:1], (self.A,)).absent)
        with self.assertRaises(ValueError) as caught:
            self.build(spots, (self.B, self.C), want=dict(max_level=50), elsewhere=elsewhere)
        self.assertEqual(f"没有能去打的地方。{said}", str(caught.exception))
        with self.assertRaisesRegex(ValueError, "乙：新芽山谷没有$"):        # 没问过别的图，就不说别的图
            self.build(spots, (self.B,))

    def test_only_the_lines_that_go_say_how_low_the_tier_can_be(self):
        """有一种要到高档才出现、这次又去不了它：别的几种还在低档刷。"""
        gates, high = {"900003": 5}, ((1, 10), (5, 90))
        for more in (dict(quest=True), dict(levels=high)):
            plan = self.build([spot("甲", levels=high), self.home("丙", 100., 0., "900003", **more)], (self.A, self.C), want=dict(max_level=50), gates=gates)
            self.assertEqual((1, 1, ["甲"], 1), (plan.min_tier, plan.want.tier, [s.key for s in plan.spots], len(plan.absent)))
        plan = self.build([spot("甲"), self.home("丙", 100., 0., "900003")], (self.A, self.C), gates=gates)
        self.assertEqual((5, 5, 2), (plan.min_tier, plan.want.tier, len(plan.spots)))

    def test_an_evolved_form_never_costs_another_line_its_place(self):
        """丙的一种进化形态要第 2 档才出现，可调到第 2 档，甲、乙就打不过了：留在第 1 档，丙照样打它别的形态。"""
        up, gates = dict(levels=((1, 10), (2, 60))), {"900004": 2}
        family = Line("丙", ("900003", "900004"), True)
        spots = [spot("甲", **up), self.home("乙", 100., 0., "900002", levels=((1, 10), (2, 39))), spot("丙", 200., 0., (("900003", 2), ("900004", 1)), **up),
                 self.home("丙高", 300., 0., "900004", **up)]
        for lines in ((self.A, self.B, family), (self.A, family), (family,)):
            plan = self.build(spots, lines, want=dict(max_level=39), gates=gates)
            self.assertEqual((1, 1, ()), (plan.min_tier, plan.want.tier, plan.absent), "第 2 档只剩乙打得过，不能为了它丢下别的")
            self.assertEqual({line.name for line in lines}, {s.key for s in plan.spots}, "这一档它还不出现的那一处不去")
        self.assertEqual((2, 2, .0002), (plan.wanted(plan.spots[0]), plan.lines[0].at(plan.spots[0]), plan.due(0)), "这一档不出现的不算在内")
        plan = self.build(spots, (self.A, self.B, family), gates=gates, easy=60)
        self.assertEqual((2, 2, 4), (plan.min_tier, plan.want.tier, len(plan.spots)), "都打得过，就调到各种形态都碰得上的那一档")
        self.assertEqual((1, 3), (self.build(spots, (self.A, self.B, family), gates=gates, climb=False, easy=60).want.tier, len(plan.lines)), "不能调档的号，就在最低那一档")

    def test_a_richer_tier_is_not_worth_losing_a_line(self):
        """高一档划算得多，可甲在那一档打不过：不能为了划算丢下一系。"""
        fair, family = dict(levels=((1, 10), (2, 39))), Line("丙", ("900003", "900002"), True)
        spots = [spot("甲", levels=((1, 10), (2, 60))), self.home("丙", 100., 0., "900003", **fair), *(self.home(f"丙富{i}", 200. + 100. * i, 0., "900002", **fair) for i in range(3))]
        plan = self.build(spots, (self.A, family), want=dict(max_level=39), gates={"900002": 2})
        self.assertEqual((1, {"甲", "丙"}), (plan.want.tier, {s.key for s in plan.spots}))
        self.assertEqual((2, 4), ((plan := self.build(spots, (family,), want=dict(max_level=39), gates={"900002": 2}, easy=39)).want.tier, len(plan.spots)), "只有它一系的，就调到划算的那一档")

    def test_the_tier_goes_up_only_when_it_pays(self):
        """要高一档才出现的那一处本来就不划算、排不进去：不为它调高。"""
        spots = [self.home("乙", 0., 0., "900002"), self.home("乙高", 5000., 0., "900004", 1)]
        plan = self.build(spots, (Line("乙", ("900002", "900004"), True),), gates={"900004": 2}, easy=99)
        self.assertEqual((1, 1, ["乙"]), (plan.min_tier, plan.want.tier, [s.key for s in plan.spots]))

    def test_the_tier_goes_up_only_when_the_team_can_take_it(self):
        """高一档的怪高出几十级。只为多出几只就调高，要知道队伍几级、那一档的怪不比队伍高；低档一处都没有的，才不管这个。"""
        up = dict(levels=((1, 10), (2, 45)))
        spots = [self.home("乙", 0., 0., "900002", **up), *(self.home(f"乙高{i}", 100. * i, 0., "900001", 5, **up) for i in (1, 2, 3))]
        for easy, codes, want in ((None, ("900002", "900001"), (1, 1)), (44, ("900002", "900001"), (1, 1)), (45, ("900002", "900001"), (2, 4)), (None, ("900001",), (2, 3))):
            plan = self.build(spots, (Line("乙", codes, True),), gates={"900001": 2}, easy=easy)
            self.assertEqual(want, (plan.want.tier, len(plan.spots)), (easy, codes))

    def test_two_lines_that_never_share_a_tier(self):
        """甲在低档才打得过，乙要高一档才出现：凑不到一起，先顾排在前面的那一系。填单子的时候和开跑的时候说的一样，另一系说清楚单独开一单就行。"""
        spots = [self.home("甲", 0., 0., "900001", levels=((1, 10), (2, 60))), *(self.home(f"乙{i}", 100. * i, 0., "900002", levels=((1, 10), (2, 39))) for i in (1, 2, 3))]
        plan = self.build([*spots, self.home("丙", 500., 0., "900003", levels=((1, 90), (2, 20)))], want=dict(max_level=39), gates={"900002": 2})
        self.assertEqual((2, (self.B, self.C)), (plan.want.tier, plan.lines), "去得了的系多，比排在前面要紧")
        for lines, tier, n in (((self.A, self.B), 1, 3), ((self.B, self.A), 2, 1)):
            plan = self.build(spots, lines, want=dict(max_level=39), gates={"900002": 2}, easy=39)
            asked = hp.places(lines, spots, self.RATES, max_level=39, gates={"900002": 2}, **ANY)
            self.assertEqual((tier, lines[:1]), (plan.want.tier, plan.lines))
            self.assertEqual({lines[0]: (4 - n, {}), lines[1]: (0, {"和别的凑不到同一个世界等级，单独开一单能去": n})}, asked)
            self.assertEqual(((lines[1], {"xysg": asked[lines[1]]}),), plan.absent)
            self.assertEqual(f"{lines[1].name}：新芽山谷有 {n} 处，去不了（和别的凑不到同一个世界等级，单独开一单能去 {n} 处）", hp.said(dict(plan.absent)))

    def test_the_reason_given_is_the_one_that_really_stops_it(self):
        """调高了也去不了的，别只说「要到更高的世界等级才出现」：照着去调高了，又换一句说去不了。"""
        for more, why in ((dict(appear="夜晚"), "只在夜晚出现，软件还不会挑时候"), (dict(levels=((1, 10), (2, 90))), "等级太高"), (dict(quest=True), "要做完主线「约定的夙愿之星」才出现")):
            spots = [spot("甲"), self.home("丙", 100., 0., "900003", **more)]
            plan = self.build(spots, (self.A, self.C), want=dict(max_level=50, past=False), gates={"900003": 2})
            self.assertEqual(((self.C, {"xysg": (0, {why: 1})}),), plan.absent)
            self.assertEqual((0, {why: 1}), hp.places((self.A, self.C), spots, self.RATES, max_level=50, gates={"900003": 2}, past=False, **ANY)[self.C])

    def test_no_line_left_is_not_everything_on_the_map(self):
        """单子写岔了，一系都没对上：说没有，不能当成「什么都行」，满地图打起来。"""
        with self.assertRaisesRegex(ValueError, "没有能去打的地方。甲：新芽山谷没有"):
            hp.build([self.home("乙", 0., 0., "900002"), self.home("别的", 100., 0., "900003")], Want(("900001", "900002"), lines=(self.A,)), self.RATES, region="xysg", **ANY)

    def test_a_line_that_was_not_counted_in_does_not_hang_it(self):
        """单子写岔了，有一系的编号没列进要打的里：当没有它，不能一直转下去。"""
        plan = hp.build([spot("甲"), self.home("乙", 100., 0., "900002")], Want(("900001",), lines=(self.A,)), self.RATES, region="xysg", **ANY)
        self.assertEqual(["甲"], [s.key for s in hp._best(list(plan.spots), {"甲": 1.}, self.PACE, 3, (self.A, self.B))[1]])

    def test_one_place_can_serve_two_lines(self):
        """两系住在一起的那一处，两边都算去到了，不为它再跑一处，也不去两次。"""
        shared = spot("同", 0., 0., (("900001", 2), ("900002", 1)))
        plan = self.build([shared, self.home("甲远", 9000., 0., "900001")], (self.A, self.B))
        self.assertEqual(["同"], [s.key for s in plan.spots])
        self.assertEqual([2 / 3, 1 / 3], plan.shares(plan.spots[0]))
        self.assertEqual((.02, .02), (plan.due(0, line=self.A), plan.due(0, line=self.B)))
        plan = self.build([shared, self.home("甲", 100., 0., "900001"), self.home("乙", 200., 0., "900002")], (self.A, self.B))
        self.assertEqual(["乙", "同", "甲"], sorted(s.key for s in plan.spots))

    def test_strangers_are_kept_out_line_by_line(self):
        """混着单子上没有的那几处打不光：有不混的就只去不混的。一系一系地看，只能去混着的那一系照样去。"""
        mixed = [spot(f"{name}混", 100. * i, 0., ((code, 5), ("别的", 1))) for i, (name, code) in enumerate((("甲", "900001"), ("乙", "900002")))]
        spots = [spot("甲", 300.), *mixed]
        self.assertEqual({"甲", "乙混"}, {s.key for s in self.build(spots, (self.A, self.B), pure=True).spots})
        self.assertEqual({"甲", "甲混", "乙混"}, {s.key for s in self.build(spots, (self.A, self.B)).spots})
        both = [spot("同", 400., 0., (("900001", 1), ("900002", 1))), *mixed]
        self.assertEqual({"同"}, {s.key for s in self.build(both, (self.A, self.B), pure=True).spots}, "两系都在单子上，不算混着别的")

    def test_each_line_has_its_own_forecast(self):
        plan = self.build([spot("甲"), self.home("乙", 100., 0., "900002"), spot("同", 200., 0., (("900001", 2), ("900002", 1)))], (self.A, self.B))
        one, two = map(plan.part, plan.lines)
        self.assertAlmostEqual(plan.forecast.per_hour, one.per_hour + two.per_hour)
        self.assertAlmostEqual(plan.forecast.kills_per_hour, one.kills_per_hour + two.kills_per_hour)
        self.assertAlmostEqual(5 / plan.forecast.loop_s * 3600, one.kills_per_hour)
        self.assertAlmostEqual(3600. / (5 * .01 / plan.forecast.loop_s * 3600), one.mean_s)

    def test_progress_of_another_split_is_not_carried_on(self):
        """各系分开记账：分法不一样的单子不能接着上一趟的。只有一系的和以前一样，升级以前的进度还能接着。"""
        spots = [spot("甲"), self.home("乙", 100., 0., "900002")]
        codes, apart, whole = ("900001", "900002"), (self.A, self.B), (Line("甲", ("900001", "900002"), True),)
        signs = [hp.build(spots, Want(codes, lines=lines), self.RATES, region="xysg", **ANY).signature for lines in ((), whole, apart)]
        self.assertEqual((signs[0], 2), (signs[1], len(set(signs))))


class PlacesTests(unittest.TestCase):
    """填单子的时候，选中一种当场问：这张图上有几处能去、哪张图有。"""

    A, B = Line("甲", ("900001",)), Line("乙", ("900002",))

    def places(self, *spots, lines=(A, B), **more):
        return hp.places(lines, spots, RATES, **ANY, **more)

    def test_how_many_and_why_not(self):
        got = self.places(spot("a"), spot("b", 500., special=False), spot("c", members=(("别的", 1),)), spot("d", quest=True), spot("e", levels=((1, 90),)), max_level=50)
        self.assertEqual({self.A: (1, {"不出特殊奇波": 1, "要做完主线「约定的夙愿之星」才出现": 1, "等级太高": 1}), self.B: (0, {})}, got)
        self.assertEqual("新芽山谷有 1 处能去，弗利斯城邦有 3 处，去不了（等级太高 2 处、不出特殊奇波 1 处）",
                         hp.told({"xysg": got[self.A], "fls": (0, {"不出特殊奇波": 1, "等级太高": 2})}))
        self.assertEqual("新芽山谷没有", hp.told({"xysg": got[self.B]}))

    def test_what_only_shows_after_the_main_quest_can_be_chosen(self):
        """他选了只在做完主线以后才有的，就当他做完了：整张单子带任务条件的地方都去。没选到这种的，照旧只去不带条件的。"""
        two = spot("a"), spot("b", 300., quest=True), spot("c", 600., members=(("900002", 2),), quest=True), spot("d", 900., members=(("900002", 2),), special=False)
        self.assertEqual({self.A: (1, {"要做完主线「约定的夙愿之星」才出现": 1})}, self.places(*two, lines=(self.A,)))
        self.assertEqual({self.B: (1, {"不出特殊奇波": 1})}, self.places(*two, lines=(self.B,)), "不出特殊奇波的那一处不算别处也有")
        self.assertEqual({self.A: (2, {}), self.B: (1, {"不出特殊奇波": 1})}, self.places(*two))
        family = Line("甲一系", ("900001", "900002"))
        self.assertEqual((1, {"要做完主线「约定的夙愿之星」才出现": 2, "不出特殊奇波": 1}), self.places(*two, lines=(family,))[family], "它的形态别处就有，不能替他认")
        self.assertEqual({self.A: (2, {})}, self.places(*two, lines=(self.A,), past=True), "他说做完了")
        self.assertEqual({self.B: (0, {"要做完主线「约定的夙愿之星」才出现": 1, "不出特殊奇波": 1})}, self.places(*two, lines=(self.B,), past=False), "他说没做完")
        for lines, past, keys in (((self.A,), None, {"a"}), ((self.A,), True, {"a", "b"}), ((self.B,), None, {"c"}), ((self.A, self.B), None, {"a", "b", "c"}), ((self.A, self.B), False, {"a"})):
            plan = hp.build(two, Want(tuple(code for line in lines for code in line.codes), lines=lines, past=past), RATES, region="xysg", **ANY)
            self.assertEqual(keys, {one.key for one in plan.spots}, "列表里说几处，开跑就去几处")

    def test_a_group_behind_the_quest_named_by_the_user(self):
        """他点名要去的那一群全在主线后面：它别处也有，照样算他见得到。"""
        spots = spot("a", site="群落1"), spot("b", 300., quest=True, site="群落2")
        self.assertEqual({self.A: (1, {"不在选的那几群里": 1})}, self.places(*spots, lines=(self.A,), sites=("群落2",)))

    def test_what_never_gets_visited_needs_no_ground(self):
        self.assertEqual([False, True, True, True, True, False], [hp.never(one, past) for one, past in (
            (spot("a"), None), (spot("b", kind="首领"), True), (spot("c", special=False), True), (spot("d", quest=True), False), (spot("e", appear="夜晚"), True), (spot("f", quest=True), True))])

    def test_close_ones_behind_the_quest_are_one_stop(self):
        """挨着的几处并成一处；做完主线才有的，不和一直都有的并。"""
        near = [spot("a", site="群落1"), spot("b", 10., site="群落1", quest=True), spot("c", 20., site="群落1", quest=True)]
        self.assertEqual([(False, 1), (True, 2)], sorted((one.quest, len(one.stands) or 1) for one in hp.merge([replace(one, stands=((one.x, 0., None),)) for one in near])))

    def test_only_the_chosen_groups(self):
        self.assertEqual((1, {"不在选的那几群里": 1}), self.places(spot("a", site="群落1"), spot("b", 500., site="群落2"), sites=("群落2",))[self.A])

    def test_a_neighbour_that_is_there_does_not_count_for_one_that_is_not(self):
        """甲、乙住在一处，甲要到高一档才出现：那一处是乙的，不能也算成甲去得了。"""
        got = self.places(spot("a", members=(("900001", 1), ("900002", 1))), gates={"900001": 2}, climb=False)
        self.assertEqual({self.A: (0, {"要到更高的世界等级才出现": 1}), self.B: (1, {})}, got)

    def test_the_same_tier_as_the_plan(self):
        """挑档位的办法和排计划的时候一样：说能去几处，开跑了就真去得了。"""
        up, family = dict(levels=((1, 10), (2, 60))), Line("甲", ("900001", "900002"), True)
        spots = [spot("a", **up), spot("b", 300., members=(("900002", 2),), **up)]
        for line, cap, climb, tier, want in ((family, 39, True, 1, (1, {"要到更高的世界等级才出现": 1})), (family, 99, True, 1, (1, {"要到更高的世界等级才出现": 1})),
                                             (self.B, 99, True, 2, (1, {})), (family, 99, False, 1, (1, {"要到更高的世界等级才出现": 1}))):
            self.assertEqual({line: want}, self.places(*spots, lines=(line,), max_level=cap, gates={"900002": 2}, climb=climb))
            plan = hp.build(spots, Want(line.codes, max_level=cap, lines=(line,)), RATES, region="xysg", gates={"900002": 2}, climb=climb, **ANY)
            self.assertEqual((tier, want[0]), (plan.want.tier, len(plan.spots)))


class FixedLevelTests(unittest.TestCase):
    """他自己选了打第几级的：就照那一级看，不为进化形态、也不为多出几只往上调。"""

    def test_each_map_has_its_own_lowest(self):
        """弗利斯城邦没有第 1 档：选 1 的，在那里算第 2 档。别的照选的来。"""
        self.assertEqual([1, 2, 5, 7], [hp.step("xysg", n) for n in (1, 2, 5, 7)])
        self.assertEqual([2, 2, 5, 7], [hp.step("fls", n) for n in (1, 2, 5, 7)])

    def test_the_real_levels_agree(self):
        """hp.FLOOR 是照本机资料写的：游戏更新以后变了，这里先知道。"""
        for region, name in hp.MAPS.items():
            if (book := hp.load(region)) is None:
                self.skipTest("本机没有群落资料")
            first = [min(dict(one.levels)) for one in book.spots if one.kind == "群落" and one.special and one.levels]
            self.assertGreater(first.count(hp.step(region, 1)), .99 * len(first), name)

    def test_the_plan_and_the_list_stay_on_it(self):
        """乙要第 2 档才出现。选 1 的碰不上它；选 2、选 5 的带着它。几处能去，填单子的时候和开跑时一样多。"""
        up, family = dict(levels=((1, 10), (2, 20), (5, 50))), Line("甲", ("900001", "900002"), True)
        spots = [spot("a", **up), spot("b", 300., members=(("900002", 2),), **up)]
        more = dict(gates={"900002": 2}, climb=False)
        for tier, late, n in ((1, ("900002",), 1), (2, (), 2), (5, (), 2)):
            with self.subTest(tier=tier):
                plan = hp.build(spots, Want(family.codes, tier=tier, lines=(family,)), RATES, region="xysg", easy=None, **more, **ANY)
                self.assertEqual((tier, late, n), (plan.want.tier, plan.want.late, len(plan.spots)))
                self.assertLessEqual(plan.min_tier, tier, "不会说这一单非得更高一档不可")
                (count, why), = hp.places((family,), spots, RATES, tier=tier, **more, **ANY).values()
                self.assertEqual((n, 2 - n), (count, sum(why.values())))


class ForecastTests(unittest.TestCase):
    PACE = Pace(fly_mps=10., hop_s=0., station_s=0., look_s=2., kill_s=10., rough_s=0.)

    @staticmethod
    def brute(spots, pace, first, runs, seed):
        """不借用被测代码的算法，逐轮掷骰子算平均时间。"""
        rng, total = random.Random(seed), 0.
        for _ in range(runs):
            due, t, k, here = [0.] * len(spots), 0., 0, spots[-1]
            while True:
                i = k % len(spots)
                s = spots[i]
                t = max(t + math.dist((here.x, here.z), (s.x, s.z)) / pace.fly_mps, due[i]) + pace.look_s
                p = (first if k < len(spots) else RATES.respawn)[s.members[0][0]]
                if any(rng.random() < p for _ in range(s.members[0][1])):
                    total += t
                    break
                t += pace.kill_s * s.members[0][1]
                due[i], here, k = t + s.respawn_s, s, k + 1
        return total / runs

    def test_matches_dice(self):
        spots = [spot("a", 0.), spot("b", 300., members=(("900002", 2),)), spot("c", 300., 400., (("900001", 4),))]
        for name, first in (("没扫过", RATES.daily), ("扫过", {"900001": 0., "900002": 0.})):
            with self.subTest(name):
                got = hp.forecast(spots, RATES, self.PACE, swept=name == "扫过")
                want = self.brute(spots, self.PACE, first, 6000, 11)
                self.assertAlmostEqual(got.mean_s / want, 1., delta=.05)

    def test_hand_worked_single_spot(self):
        # 手算：一处 3 只、每只 1%，每轮看到特殊的机会 q=1-0.99³=2.9701%。
        # 一轮 = 打 30 秒 + 等重生 600 秒 + 看 2 秒 = 632 秒，第一次在第 2 秒就看。已扫过，第一轮不算机会。
        q = 1 - .99 ** 3
        got = hp.forecast([spot("a")], RATES, self.PACE, swept=True)
        self.assertAlmostEqual(got.loop_s, 632., delta=1.)
        self.assertAlmostEqual(got.mean_s, 2 + 632 / q, delta=30.)
        rounds = math.ceil(math.log(.1) / math.log(1 - q))
        self.assertAlmostEqual(got.p90_s, 2 + 632 * rounds, delta=2.)
        self.assertAlmostEqual(got.per_hour, 3 * .01 / 632 * 3600, places=6)
        self.assertAlmostEqual(got.kills_per_hour, 3 / 632 * 3600, places=6)

    def test_the_ones_left_alone_give_no_new_chances(self):
        """单子上没有的不打，它们就不重生：混着别的种类的一处，预计多久出一只、能打几只，都和只有要打的那几只一样。"""
        want = hp.Want(("900001",))
        mixed, alone = (hp.build([spot("a", members=members)], want, RATES, region="xysg", swept=True, **ANY)
                        for members in ((("900001", 1), ("900002", 3)), (("900001", 1),)))
        self.assertEqual(alone.forecast, mixed.forecast)
        self.assertEqual((("900001", 1), ("900002", 3)), mixed.spots[0].members, "计划里照样写着混了哪几种")
        self.assertEqual((1, .01), (mixed.wanted(mixed.spots[0]), mixed.due(0)))
        self.assertAlmostEqual(.05 + 3 * .1, mixed.due(0, first=True), msg="今天头一回去，别的种类也是新刷出来的")

    def test_text_is_plain(self):
        text = hp.forecast([spot("a")], RATES, self.PACE, swept=True).text()
        self.assertRegex(text, r"^预计.*出一只，九成把握要.*$")
        self.assertEqual(hp.span(40 * 60), "40 分钟")
        self.assertEqual(hp.span(5400), "1.5 小时")
        self.assertEqual(hp.span(36_000), "10 小时")
        self.assertEqual(hp.span(80 * 3600), "3.3 天")

    def test_never_special_is_said_plainly(self):
        never = hp.forecast([spot("a")], Rates({"900001": 0.}, {}), self.PACE)
        self.assertEqual(never.text(), "按概率表，这几处出不了特殊奇波")
        self.assertAlmostEqual(never.kills_per_hour, 3 / 632 * 3600, delta=.2)

    def test_live_update_follows_measured_speed(self):
        before = hp.forecast([spot("a"), spot("b", 100.)], RATES, self.PACE, swept=True)
        meter = Meter(seconds=20 * 3600., visits=200, seen=600, kills=600, due=before.per_hour / 2 * 20)
        after = before.updated(meter)
        self.assertAlmostEqual(after.per_hour / (before.per_hour / 2), 1., delta=.05)
        self.assertAlmostEqual(after.mean_s, 3600 / after.per_hour, places=3)
        self.assertAlmostEqual(after.p90_s, math.log(10) * after.mean_s, places=3)
        early = before.updated(Meter(seconds=60., visits=1, seen=0, kills=0, due=0.))
        self.assertGreater(early.per_hour, before.per_hour * .9)   # 刚跑一分钟，不能一下子改得离谱
        self.assertEqual(before.updated(Meter()), before)

    def test_chance_so_far(self):
        self.assertAlmostEqual(Meter(due=.5).so_far, 1 - math.exp(-.5))


class AdapterTests(unittest.TestCase):
    LEVELS = [{"groupid": 11, "difficultLv": t, "monsterLevel": 10 * t, "mapid": 100} for t in (1, 2, 3)] + [
        {"groupid": 12, "difficultLv": t, "monsterLevel": 10 * t + 5, "mapid": 100} for t in (1, 2, 3)]

    @staticmethod
    def row(**more):
        base = dict(scene=100, object=7, x=1., y=2., z=3., category="fixed", area_name="演示地", areas=[100, 555],
                    display_count=2, no_special=False, refresh={"seconds": 600, "raw": "甲"}, init_hidden=False,
                    task_related=False, appear={"raw": "", "decoded": []}, disappear={"raw": "", "decoded": []},
                    group={"appear_time": "不限", "domain_range": 0}, random=None,
                    species=[{"pack": 1, "pet": 900001, "name": "甲", "level_policy": {"type": 1, "param": 11, "area_param": ""}}])
        return {**base, **more}

    def one(self, **more):
        spots = hp.spots_from([self.row(**more)], self.LEVELS)
        self.assertEqual(len(spots), 1)
        return spots[0]

    def test_fixed_group(self):
        s = self.one()
        self.assertEqual((s.key, s.region, s.x, s.z, s.respawn_s, s.kind, s.special), ("xysg:7", "xysg", 1., 3., 600., "群落", True))
        self.assertEqual(s.members, (("900001", 2.),))
        self.assertEqual((s.level(1), s.level(3), s.level(7)), (10, 30, None))
        self.assertEqual(s.name, "甲（演示地）")

    def test_more_packs_than_places_are_shared_out(self):
        packs = [{"pack": i, "pet": pet, "name": "甲", "level_policy": None} for i, pet in enumerate((900001, 900001, 900002, 900002))]
        self.assertEqual(self.one(species=packs, display_count=2).members, (("900001", 1.), ("900002", 1.)))

    def test_area_override_of_level(self):
        policy = {"type": 1, "param": 11, "area_param": "999#11|555#12"}
        s = self.one(species=[{"pack": 1, "pet": 900001, "name": "甲", "level_policy": policy}])
        self.assertEqual(s.level(2), 25)

    def test_random_group_uses_the_later_list_and_day_night(self):
        def group(code, group_id, time):
            return {"pack": code, "pet": code, "name": "甲", "group": group_id, "time": time, "level_policy": None}
        random_part = {"by_time": [{"time": 0, "groups": [{"group": 1, "prob": 1.}]}],
                       "after_condition": [{"time": 1, "groups": [{"group": 2, "prob": 1.}]},
                                           {"time": 2, "groups": [{"group": 3, "prob": .5}, {"group": 2, "prob": .5}]}]}
        rows = [group(900001, 1, 0), group(900002, 2, 1), group(900001, 3, 2), group(900002, 2, 2)]
        s = self.one(category="random", group=None, random=random_part, species=rows, display_count=4)
        self.assertEqual(dict(s.members), {"900002": 4 * .5 + 4 * .5 * .5, "900001": 4 * .5 * .5})
        self.assertEqual(s.appear, "")
        night = {"by_time": [{"time": 2, "groups": [{"group": 1, "prob": 1.}]}], "after_condition": []}
        s = self.one(category="random", group=None, random=night, species=[group(900001, 1, 2)], display_count=1)
        self.assertEqual((s.members, s.appear), ((("900001", 1.),), "夜晚"))

    def test_flags(self):
        self.assertFalse(self.one(no_special=True).special)
        self.assertEqual(self.one(category="boss").kind, "首领")
        self.assertEqual(self.one(category="quest").kind, "任务")
        self.assertEqual(self.one(group={"appear_time": "夜晚"}).appear, "夜晚")
        self.assertTrue(self.one(appear={"raw": "条件一", "decoded": [{"code": 1}]}).quest)
        self.assertTrue(self.one(init_hidden=True).quest)
        self.assertIsNone(self.one(refresh={"seconds": None, "raw": "乙"}).respawn_s)
        self.assertTrue(self.one(disappear={"raw": "条件二", "decoded": []}).quest)

    def test_tier_gates(self):
        rows = [{"mapid": 100, "difficultLv": t, "addPet": "900001|900002" if t >= 2 else ""} for t in (1, 2, 3)]
        self.assertEqual(hp.tier_gates(rows, "xysg"), {"900001": 2, "900002": 2})
        self.assertEqual(hp.tier_gates(rows, "fls"), {})


class MergeTests(unittest.TestCase):
    """隔得近的几个刷新点当一处打：人站在旁边，它们本来就会一起围上来。"""

    def test_points_side_by_side_are_one_stop(self):
        a = spot("xysg:1", 0., members=(("900001", 2),), site="群落3", stands=((0., 0., 5.),), levels=((1, 10), (2, 20)))
        b = spot("xysg:2", 20., members=(("900001", 1), ("900002", 1)), site="群落3", stands=((20., 0., 6.), (22., 0., 6.)),
                 levels=((1, 12), (3, 30)), respawn_s=700.)
        got = {s.key: s for s in hp.merge([b, spot("xysg:3", 200., site="群落3"), spot("xysg:4", 5., site="群落4"), a])}
        self.assertEqual(set(got), {"xysg:1", "xysg:3", "xysg:4"}, "离得远的、不是同一群的，各算各的")
        one = got["xysg:1"]
        self.assertEqual((one.members, one.count), ((("900001", 3), ("900002", 1)), 4))
        self.assertEqual((one.x, one.z, one.stands), (10., 0., ((0., 0., 5.), (20., 0., 6.), (22., 0., 6.))))
        self.assertEqual((one.levels, one.respawn_s), (((1, 12),), 700.), "等级按高的算，有一处查不到的那一档就当查不到；重生按慢的算")

    def test_a_long_line_of_points_is_not_one_stop(self):
        """一个挨一个排出去很远的，不能首尾相连并成一处：站在一头打不到另一头。"""
        got = hp.merge([spot(f"xysg:{i}", 20. * i, site="群落3") for i in range(5)])
        self.assertTrue(all(max(x for x, *_ in s.stands or ((s.x,),)) - s.x <= hp.GROUP_M for s in got))
        self.assertEqual(sum(s.count for s in got), 15)
        self.assertGreater(len(got), 1)

    def test_one_whose_return_is_unknown_does_not_spoil_its_neighbours(self):
        """旁边二十米那只多久重生没认出来：各是各的，好好的那一处照样去。"""
        spots = [spot("a", site="群落1"), spot("b", 20., site="群落1", respawn_s=None), spot("c", 10., site="群落1")]
        self.assertEqual({("a", 600.), ("b", None)}, {(s.key, s.respawn_s) for s in hp.merge(spots)})

    def test_what_is_not_worth_hunting_stays_on_its_own(self):
        """不出特殊的、任务的、首领、只在夜里出现的：并进去会把好的那一处也带坏。"""
        good = spot("xysg:1", site="群落3")
        for more in (dict(special=False), dict(quest=True), dict(kind="首领"), dict(appear="夜晚")):
            with self.subTest(more):
                got = hp.merge([good, spot("xysg:2", 5., site="群落3", **more)])
                self.assertEqual([s.count for s in got], [3, 3])

    def test_no_site_means_no_merging(self):
        self.assertEqual(len(hp.merge([spot("a"), spot("b", 1.)])), 2)

    def test_stands_come_from_the_official_table(self):
        data = GroundTests.land(lambda x, z: x * 0.)
        table = SimpleNamespace(rows=[{"id": 1, "stand": [[4096., 4096., 7.], [4096. + 40.96, 4096., None]]}])
        a, b = hp.with_stands([spot("xysg:1", 9.), spot("xysg:2", 50.)], table, data)
        self.assertEqual([(round(x, 6), round(z, 6), y) for x, z, y in a.stands], [(0., 0., 7.), (1., 0., None)], "底图像素换成世界米")
        self.assertEqual(b.stands, (), "表里没有的不编")
        self.assertEqual(hp.with_stands([spot("xysg:1")], None, data)[0].stands, ())


class GroundTests(unittest.TestCase):
    @staticmethod
    def land(height, water=None, solids=None):
        c = np.arange(200) - 99.5
        zz, xx = np.meshgrid(c, c, indexing="ij")
        values = np.round(np.broadcast_to(height(xx, zz), xx.shape) / UNIT_M).astype(np.int16)
        flags = np.zeros(xx.shape, np.uint8)
        if water is not None:
            flags[water(xx, zz)] = WATER
        grid = Grid(-100., -100., 1., values)
        places = (SimpleNamespace(x=60., y=0., z=0., name="站"),)
        return RegionData("xysg", "1", (0., 0.), 200., grid, grid, flags, solids and SimpleNamespace(intervals=solids), None, places)

    def test_lands_on_the_flat_side_and_away_from_water(self):
        data = self.land(lambda x, z: np.where(x > 0, 0., -x * .8), water=lambda x, z: z > 4)
        s = hp.with_ground([spot("a", 0., 0.)], data)[0]
        self.assertGreater(s.land[0], 0.)
        self.assertLess(s.land[1], 4.)
        self.assertLess(s.rough, .1)
        self.assertGreaterEqual(math.dist(s.land, (0., 0.)), hp.LAND_NEAR_M - 1e-9)
        self.assertAlmostEqual(s.station, math.dist(s.land, (60., 0.)))

    def test_a_wall_counts_no_matter_how_crowded_it_is_nearby(self):
        """12-23 查出来的：每一处只算最近的 20 处要爬多高，近处一挤，隔着高墙的那一处就当成平地。直着飞可能更快的都算，隔多远都一样，从哪头过去也一样；太多了从近的算起，出发前不能干等。"""
        flat = self.land(lambda x, z: x * 0.)
        ground = SimpleNamespace(data=SimpleNamespace(surface=SimpleNamespace(at=lambda x, z: 100.)), need_near=lambda xs, zs: np.where(abs(xs - 290.) < 10., 215., 115.))
        spots = [*(spot(f"挤{i}", 200. + 2 * i) for i in range(30)), spot("墙后", 380.), spot("太远", 1100.)]
        climbs = lambda *ports: {s.key: dict(s.climbs) for s in hp.with_ground(spots, flat, ground=ground, ports=ports)}
        done = climbs((60., 0.), (1090., 0.))
        for i in range(30):
            self.assertGreater(done["墙后"].get(f"挤{i}", 0.), 15., i)
            self.assertEqual(done["墙后"][f"挤{i}"], done[f"挤{i}"]["墙后"])
            self.assertNotIn("太远", done[f"挤{i}"], "那边有传送点，不会直着飞过去，不用算")
        self.assertNotIn("挤1", done["挤0"], "中间没有高的，不用写")
        self.assertGreater(climbs((60., 0.))["太远"].get("挤0", 0.), 5., "那边没有传送点，八九百米也是直着飞过去快")
        with patch.object(hp, "PAIRS", 40), patch.object(hp, "climb", return_value=3.) as climb:
            hp.with_ground(spots, flat, ground=ground)
        between = [math.dist(*call.args[1:]) for call in climb.call_args_list if call.args[1] != (60., 0.)]        # 另外每一处还从最近的传送点算一回
        self.assertEqual((40, 4.), (len(between), max(between)), "先算挨得近的")

    def test_never_lands_on_their_heads(self):
        """官方站位有好几处：离哪一只都不能太近，也不能离最近的那只太远。"""
        stands = ((0., 0., 0.), (20., 0., 0.), (8., 14., 0.))
        place, rough = hp.landing(self.land(lambda x, z: x * 0.), stands)
        gaps = [math.dist(place, s[:2]) for s in stands]
        self.assertTrue(12. <= min(gaps) <= 25., gaps)
        self.assertEqual(rough, 0.)
        s = hp.with_ground([spot("a", 500., stands=stands)], self.land(lambda x, z: x * 0.))[0]
        self.assertEqual(s.land, place, "有官方站位就照站位，不看刷新点写的坐标")

    def test_walks_straight_so_a_cliff_in_between_means_the_other_side(self):
        """上面是一块平台，下面也平：两边落脚都平，可只有一边走得过去。"""
        for edge in (-7., 7.):
            with self.subTest(edge):
                data = self.land(lambda x, z: np.where((x - edge) * edge > 0, 6., 0.))
                place, rough = hp.landing(data, ((0., 0., 0.),))
                self.assertLess(place[0] * edge, edge * edge, place)
                self.assertLess(rough, .1)

    def test_water_or_a_wall_in_between_is_also_another_side(self):
        moat = self.land(lambda x, z: x * 0., water=lambda x, z: (x > 4) & (x < 9))
        self.assertLess(hp.landing(moat, ((0., 0., 0.),))[0][0], 9.)
        wall = self.land(lambda x, z: x * 0., solids=lambda x, z: [(0., 3.)] if z > -10. else [])     # 只有一边是空的
        place, _ = hp.landing(wall, ((0., -11., 0.),))
        self.assertLess(place[1], -10.)

    def test_nothing_may_hang_over_the_landing(self):
        """从天上直着降下去，头顶不能有东西；窄的东西地形图上看不出来。"""
        data = self.land(lambda x, z: x * 0., solids=lambda x, z: [(8., 9.)] if x > -8. else [])
        place, _ = hp.landing(data, ((0., 0., 0.),))
        self.assertLess(place[0], -8.)

    def test_a_low_stone_is_no_obstacle(self):
        data = self.land(lambda x, z: x * 0., solids=lambda x, z: [(-1., .3)])
        self.assertIsNotNone(hp.landing(data, ((0., 0., 0.),))[0])

    def test_where_to_stand_to_see_them_all(self):
        """名牌只有十几米内看得到：先去离正中最近的站位，站开的再走过去看。中间过不去的不去。"""
        flat = self.land(lambda x, z: x * 0.)
        close = ((0., 0., 0.), (3., 0., 0.), (9., 0., 0.))
        self.assertEqual([(3., 0.)], hp.posts(flat, (-13., 0.), close))
        apart = ((0., 0., 0.), (4., 0., 0.), (30., 0., 0.), (32., 0., 0.))
        self.assertEqual([(4., 0.), (30., 0.)], hp.posts(flat, (-13., 0.), apart))
        moat = self.land(lambda x, z: x * 0., water=lambda x, z: (x > 14) & (x < 18))
        self.assertEqual([(4., 0.)], hp.posts(moat, (-13., 0.), apart))
        wall = self.land(lambda x, z: x * 0., solids=lambda x, z: [(0., 3.)] if 14 < x < 18 else [])
        self.assertEqual([(4., 0.)], hp.posts(wall, (-13., 0.), apart))
        self.assertEqual([(4., 0.)], hp.posts(flat, (-13., 0.), apart, shut=lambda x, z: x > 20., edge=False))
        self.assertEqual([], hp.posts(moat, (24., 0.), close, edge=False), "一个都走不过去，就在原地看")

    def test_goes_round_to_the_ones_it_cannot_walk_straight_to(self):
        """20261229_160449：洞里四只，中间隔着一道水，只在头一个站位转了一圈就走，另外三只没去看。绕几步走得到的也去；绕不过去的还是不去。"""
        apart, start = ((0., 0., 0.), (30., 0., 0.)), (-13., 0.)
        pond = self.land(lambda x, z: x * 0., water=lambda x, z: (x > 14) & (x < 18) & (abs(z) < 8))
        self.assertEqual([(0., 0.)], hp.posts(pond, start, apart))
        self.assertEqual([(0., 0.), (30., 0.)], hp.posts(pond, start, apart, around=45.))
        moat = self.land(lambda x, z: x * 0., water=lambda x, z: (x > 14) & (x < 18))
        self.assertEqual([(0., 0.)], hp.posts(moat, start, apart, around=45.))

    def test_goes_as_far_as_the_dry_ground(self):
        """群落140：三个刷新点都在水里，五趟都是一步没走就说没有重生。走到离它最近、看得到名牌的干地；够不着那么近的还是不去。"""
        stand, start = ((0., 0., 0.),), (-20., 0.)
        for wide in (4., 9.):                            # 它四周这么宽的水
            (at,), = [hp.posts(self.land(lambda x, z: x * 0., water=lambda x, z: abs(x) < wide), start, stand)]
            self.assertTrue(-hp.SIGHT_M < at[0] <= -wide + .5, (wide, at))
            self.assertAlmostEqual(0., at[1])
        self.assertEqual([], hp.posts(self.land(lambda x, z: x * 0., water=lambda x, z: abs(x) < 15.), start, stand), "干地离它太远，看不到")
        self.assertEqual([(0., 0.)], hp.posts(self.land(lambda x, z: x * 0.), start, stand), "走得到的不变")
        cliff = self.land(lambda x, z: np.where(x > -5., 8., 0.))
        (at,), = [hp.posts(cliff, start, stand)]
        self.assertTrue(-hp.SIGHT_M < at[0] < -5., at)

    def test_what_is_under_your_own_feet_does_not_count(self):
        """人站在浅水边、贴着树干：往外走得开就行，脚下那两米不查。"""
        close = ((3., 0., 0.), (9., 0., 0.))
        for land in (self.land(lambda x, z: x * 0., water=lambda x, z: x < -12.), self.land(lambda x, z: x * 0., solids=lambda x, z: [(0., 3.)] if x < -11.6 else [])):
            self.assertEqual([(9., 0.)], hp.posts(land, (-13., 0.), close[1:]))

    def test_they_are_in_a_cave(self):
        """地面比它们脚下高一截：在洞里、屋檐下，从天上下不去。"""
        place, rough = hp.landing(self.land(lambda x, z: x * 0. + 20.), ((0., 0., 5.),))
        self.assertEqual((place, rough), (None, math.inf))
        place, _ = hp.landing(self.land(lambda x, z: np.where(x > 30, 20., 5.)), ((0., 0., 5.), (60., 0., 5.)))
        self.assertLess(place[0], 30., "有一只在外面，就去外面那只旁边")

    def test_forbidden_ground_is_left_out(self):
        place, _ = hp.landing(self.land(lambda x, z: x * 0.), ((0., 0., 0.),), shut=lambda x, z: z > -15.)
        self.assertLessEqual(place[1], -15.)
        self.assertEqual(hp.landing(self.land(lambda x, z: x * 0.), ((0., 0., 0.),), shut=lambda x, z: True), (None, math.inf))

    def test_a_step_from_the_edge_is_not_flat(self):
        """起飞前要点一下前进、挪半米：崖边、水边的不点。"""
        cliff = self.land(lambda x, z: np.where(x > 0., 20., 10.))
        self.assertTrue(hp.flat(cliff, (6., 0.)))
        self.assertFalse(hp.flat(cliff, (.6, 0.)))

    def test_is_it_fine_right_here(self):
        """飞到以后停下来的地方，照挑落点一样的规矩看能不能就地落。"""
        flat, stands = self.land(lambda x, z: x * 0. + 20.), ((0., 0., 20.),)
        self.assertEqual(((15., 3.), 0.), hp.landing(flat, stands, here=(15., 3.)))
        self.assertIsNotNone(hp.landing(flat, stands, here=(10.5, 0.))[0], "挑好的落点贴着十二米的边，滑进来一点也算")
        for here, why in (((5., 0.), "离它们太近"), ((40., 0.), "太远")):
            self.assertIsNone(hp.landing(flat, stands, here=here)[0], why)
        self.assertIsNone(hp.landing(flat, stands, here=(15., 3.), others=((16., 6.),))[0], "落在别的奇波头上")
        self.assertIsNone(hp.landing(flat, stands, here=(15., 3.), shut=lambda x, z: True)[0])
        self.assertIsNone(hp.landing(self.land(lambda x, z: np.where(x > 8., 30., 20.)), stands, here=(15., 3.))[0], "隔着坎")

    def test_closer_than_usual(self):
        """抓特殊奇波要落得近：二十一米外看不清它旁边挨没挨着别的。不说多近的，和原来一样。"""
        flat, stands = self.land(lambda x, z: x * 0. + 10.), ((0., 0., 10.),)
        self.assertEqual(hp.landing(flat, stands), hp.landing(flat, stands, near=hp.LAND_NEAR_M, far=hp.LAND_FAR_M))
        others = [(14. * math.sin(math.radians(a)), 14. * math.cos(math.radians(a)), 10.) for a in range(0, 360, 60)]
        for near, far in ((12., 20.), (16., 20.), (22., 25.)):
            for rest in ((), others):
                place, _ = hp.landing(flat, stands, near=near, far=far, others=rest)
                with self.subTest(near=near, far=far, others=len(rest)):
                    self.assertTrue(near <= math.dist(place, (0., 0.)) <= far, place)
        self.assertEqual((None, math.inf), hp.landing(flat, stands, near=12., far=20., shut=lambda x, z: math.hypot(x, z) < 21.), "近处都不许落，不会放宽到远处")

    def test_keeps_away_from_the_others(self):
        flat = self.land(lambda x, z: x * 0. + 10.)
        rest = [(8., 0., 10.), (0., 8., 10.)]
        for keep in (18., 22.):
            place, _ = hp.landing(flat, ((0., 0., 10.),), near=12., far=20., others=rest, keep=keep)
            with self.subTest(keep=keep):
                self.assertGreaterEqual(min(math.dist(place, one[:2]) for one in rest), keep)
        self.assertIsNone(hp.landing(flat, ((0., 0., 10.),), near=12., far=20., others=rest, keep=40.)[0])
        self.assertGreaterEqual(math.dist(hp.landing(flat, ((0., 0., None),), near=1., far=70., others=((60., 0., 10.),), keep=40., walk=False)[0], (60., 0.)), 40., "五十米外的也算在内")

    def perch(self, height=lambda x, z: x * 0. + 10., solids=lambda x, z: [], feet=10., **more):
        """返回 [(平着离它几米, 比它高几米, 在它哪边)]。每一处都再另外查一遍：俯角、脚下、头顶、中间那条线。"""
        data, out = self.land(height, solids=solids), []
        for x, z, high in hp.perches(data, (0., 0., feet), **more):
            flat, up = math.hypot(x, z), high - 10.
            self.assertTrue(12. - 1e-6 <= flat <= 16. + 1e-6 and 3. <= up <= 6., (flat, up))
            self.assertLessEqual(math.degrees(math.atan2(up, flat)), 25.)
            for n in range(20, int(20 * flat) - 40):
                a = n / 20. / flat
                line = high + 1.2 + (10.8 - high - 1.2) * a
                self.assertLess(data.surface.at(x * (1 - a), z * (1 - a)), line)
                self.assertFalse(any(low < line < top for low, top in solids(x * (1 - a), z * (1 - a))))
            out.append((flat, up, math.degrees(math.atan2(x, z)) % 360.))
        return out

    def test_where_to_hang_to_throw_from(self):
        """2026-12-27 实机四次都中的站位：平着十几米、高三到六米、看下去不到二十五度。"""
        flat = self.perch()
        self.assertEqual(12, len(flat), "一个方向一处")
        self.assertEqual({14.}, {round(one[0], 3) for one in flat})
        east = self.perch(others=((14., 0., 10.), (1., 0., 10.)))
        self.assertGreater(math.cos(math.radians(east[0][2] - 270.)), .8, "离旁边那只最远的排头一个；它自己住的那个站位不算")
        self.assertNotIn(90., [round(one[2]) for one in east], "不停在别的头顶上")

    def test_no_hanging_where_it_cannot_be_seen(self):
        for name, more, good in (("墙", dict(solids=lambda x, z: [(0., 40.)] if 4. < x < 5. else []), lambda side: math.sin(math.radians(side)) < .5),
                                 ("坡", dict(height=lambda x, z: np.where(x > 6., 30., 10.)), lambda side: math.sin(math.radians(side)) < .5),
                                 ("头顶有东西", dict(solids=lambda x, z: [(16., 20.)] if z > 5. else []), lambda side: math.cos(math.radians(side)) < .5),
                                 ("不许去", dict(shut=lambda x, z: "首领" if x < 0. else ""), lambda side: math.sin(math.radians(side)) > -1e-6)):
            got = self.perch(**more)
            with self.subTest(name):
                self.assertTrue(got and all(good(side) for _, _, side in got), got)
        self.assertEqual([], self.perch(shut=lambda x, z: "不行"))
        self.assertTrue(self.perch(height=lambda x, z: np.where(x > 6., -20., 10.)), "旁边是崖也停得住：照它的高低算，不照脚下的")

    def test_nothing_above_it_all_the_way_up(self):
        """人是从上面降下来的：站位上面隔着老高盖着树冠、石头的停不进去，不去；处处都有盖的只给一处试试，不成就早点落地，不一处处白飞。
        以前只查头顶四米：两张图各抽 400 处，头一处上面有盖的弗利斯 26 处、新芽 67 处。"""
        got = self.perch(solids=lambda x, z: [(40., 45.)] if x < 0. else [], others=((14., 0., 10.),))
        self.assertEqual({30, 60, 120, 150}, {round(side) for _, _, side in got}, "离旁边那只再远，有盖的也不去")
        self.assertEqual(1, len(self.perch(solids=lambda x, z: [(40., 45.)])))

    def test_a_little_off_is_still_fine(self):
        """停下来会差两三米：差一点就被挡住的排在后面。"""
        got = [round(side) for _, _, side in self.perch(solids=lambda x, z: [(0., 40.)] if 3. < x < 9. and 1. < z < 2. else [])]
        self.assertGreater(len(got), 6)
        self.assertEqual(90, got[-1], "东边正对着看得见，往北偏三米就被柱子挡住")

    def test_cannot_tell_what_is_in_between(self):
        self.assertIsNone(hp.perches(self.land(lambda x, z: x * 0.), (0., 0., 0.)), "没有碰撞体")
        self.assertIsNone(hp.perches(self.land(lambda x, z: x * 0., solids=lambda x, z: []), (900., 0., None)), "没有地面")

    def test_steep_everywhere_is_reported_not_hidden(self):
        s = hp.with_ground([spot("a")], self.land(lambda x, z: x * 1.2))[0]
        self.assertTrue(hp.ROUGH_M < s.rough < math.inf, "有落点，只是陡：不能说成没有能落脚的地方")
        self.assertEqual(hp.choose([s], Want(), RATES, **ANY)[1], {"落点太陡": 1})

    def test_says_when_they_live_in_a_cave(self):
        """挑不出落点的，以前都说「落点太陡」。头顶和四周全盖着的是在洞里；头上只有一棵树、四周全是水的，是旁边没有能落脚的地方。"""
        flat = lambda x, z: x * 0.
        cave = self.land(flat, solids=lambda x, z: [(20., 25.)])
        tree = self.land(flat, water=lambda x, z: np.hypot(x, z) > 3., solids=lambda x, z: [(5., 9.)] if math.hypot(x, z) < 2. else [])
        for data, why in ((cave, hp.CAVE), (tree, hp.NO_LAND), (self.land(lambda x, z: x * 0. + 20.), hp.CAVE)):
            s, = hp.with_ground([spot("a", stands=((0., 0., 5. if data is not cave and data is not tree else 0.),))], data)
            with self.subTest(why):
                self.assertEqual({why: 1}, hp.choose([s], Want(), RATES, **ANY)[1])
        s, = hp.with_ground([spot("a", stands=((0., 0., 0.),))], cave)
        self.assertEqual({hp.CAVE: 1}, hp.choose([s], Want(), RATES, keep_out=[(0., 0., 50.)], **ANY)[1], "洞上面正好是首领领地，也说在洞里")

    def test_why_not_the_others_in_a_few_words(self):
        self.assertEqual("", hp.rest({}))
        self.assertEqual("", hp.rest({hp.LATER: 2, "不在选的那几群里": 5, hp.CLASH: 1}), "这几样别处另有话说，或者是他自己选的")
        self.assertEqual("另外 2 处不出特殊奇波", hp.rest({"不出特殊奇波": 2, "首领": 0}))
        self.assertEqual("另外 5 处等级太高；3 处在洞里，头顶盖着，骑着坐骑落不下去；2 处不出特殊奇波；还有 2 处也去不了",
                         hp.rest({"等级太高": 5, hp.CAVE: 3, "不出特殊奇波": 2, "首领": 1, "任务怪": 1}), "缘故再多也只说三种，别撑乱界面")

    def test_hole_or_missing_package_leaves_it_unknown(self):
        hole = self.land(lambda x, z: x * 0.)
        hole.surface.values[:] = NODATA
        self.assertEqual(hp.with_ground([spot("a")], hole)[0].rough, math.inf)
        self.assertIsNone(hp.with_ground([spot("a")], None)[0].rough)


class NameTests(unittest.TestCase):
    def test_no_inside_numbers_in_names(self):
        """资料里的地名常带编号和等级，有的干脆只有编号：给用户看的只留地方叫什么。"""
        row = dict(scene=100, object=7, species=[{"pet": 900001, "name": "演示"}], category="fixed", group=None, random=None, display_count=1, areas=[],
                   appear={"raw": None}, disappear={"raw": None}, init_hidden=False, task_related=False, refresh={"seconds": 600}, x=0, z=0,
                   no_special=False, cluster=3)
        for area, want in (("丰饶谷地2-3(50-55)", "演示（丰饶谷地）"), ("5-2", "演示"), ("演示地", "演示（演示地）"), (None, "演示")):
            self.assertEqual(want, hp.spots_from([{**row, "area_name": area}])[0].name)


class OtherKiboTests(unittest.TestCase):
    """落点旁边常有别种奇波：一千多个刷新点里四百多个，十到三十米外就站着别的。"""

    def test_never_lands_on_their_heads(self):
        data = GroundTests.land(lambda x, z: x * 0. + 10., solids=lambda x, z: [])
        stands = ((0., 0., 10.),)
        first, _ = hp.landing(data, stands)
        others = [(*first, 10.), (0., 0., 10.), (400., 400., 10.)]
        place, _ = hp.landing(data, stands, others=others)
        self.assertGreaterEqual(dist(place, first), 12.)
        self.assertTrue(12. <= dist(place, (0., 0.)) <= 25.)

    def test_a_tight_place_still_keeps_some_distance(self):
        """四周都站着别的：找不到离得远的，也至少隔开几米。整圈都站满了，这一处就不去。"""
        data = GroundTests.land(lambda x, z: x * 0. + 10., solids=lambda x, z: [])
        ring = lambda step: [(18. * sin(radians(a)), 18. * cos(radians(a)), 10.) for a in range(0, 360, step)]
        place, _ = hp.landing(data, ((0., 0., 10.),), others=ring(60))
        self.assertGreaterEqual(min(dist(place, at[:2]) for at in ring(60)), 7.)
        full = [(k * x, k * z, y) for x, z, y in ring(15) for k in (.75, 1.25)]
        self.assertEqual((None, inf), hp.landing(data, ((0., 0., 10.),), others=full))


class BookTests(unittest.TestCase):
    """群落资料存进本机数据包，跑的时候从那里读，不读解包目录。"""

    def harvest(self, folder):
        from tests.test_build_knowledge import harvest

        def change(files):
            files["gapfill/world/world/spawn_points.json"] = [
                AdapterTests.row(cluster=9), AdapterTests.row(object=8, scene=101, cluster=2, x=50.),
                AdapterTests.row(object=9, cluster=9, category="boss")]
            files["tables/local/tables/world_difficulty_obj_level.json"] = {"rows": AdapterTests.LEVELS}
            files["tables/local/tables/world_difficulty_city.json"] = {"rows": [{"mapid": 100, "difficultLv": 2, "addPet": "900001"}]}
        return harvest(folder / "harvest", change)

    def test_written_once_and_read_back_the_same(self):
        from tests.test_build_knowledge import VERSION
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = hp.write(self.harvest(folder), folder / "game_data")
        self.assertEqual(path, folder / "game_data" / VERSION / hp.FILE)
        self.assertNotIn(b"\r", path.read_bytes())
        book = hp.load("xysg", folder / "game_data")
        self.assertEqual((book.version, book.gates), (VERSION, {"900001": 2}))
        self.assertEqual([s.key for s in book.spots], ["xysg:7", "xysg:9"])
        self.assertEqual(book.spots[0], hp.spots_from([AdapterTests.row(cluster=9)], AdapterTests.LEVELS)[0])
        self.assertEqual(book.spots[0].site, "群落9")
        self.assertEqual([s.key for s in hp.load("fls", folder / "game_data").spots], ["fls:8"])

    def test_a_new_file_is_read_again(self):
        """读过的记着，不用每次都解一遍；换了新的数据包要看得出来。"""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "1" / hp.FILE
        path.parent.mkdir()
        for stamp, keys in ((1, ["a"]), (2, ["a", "b"])):
            path.write_text(json.dumps({"schema": hp.SCHEMA, "version": 1, "spots": [asdict(spot(key)) for key in keys], "gates": {}}), encoding="utf-8")
            os.utime(path, ns=(stamp * 10 ** 9,) * 2)
            self.assertEqual(keys, [s.key for s in hp.load("xysg", folder).spots])
            self.assertIs(hp.load("xysg", folder), hp.load("xysg", folder))

    def test_missing_or_broken_is_said_plainly(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertIsNone(hp.load("xysg", folder / "没有"))
        self.assertIsNone(hp.load("xysg", folder))
        for n, text in enumerate(("{半截", "[]", '{"schema": 99}')):
            (folder / str(n + 1)).mkdir()
            (folder / str(n + 1) / hp.FILE).write_text(text, encoding="utf-8")
        self.assertIsNone(hp.load("xysg", folder))


@unittest.skipUnless(SPECIAL_FILE.is_file() and SPAWN_FILE.is_file() and LEVEL_FILE.is_file(), "本机没有解包数据")
class RealDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = json.loads(SPECIAL_FILE.read_text(encoding="utf-8"))
        cls.rows = json.loads(SPAWN_FILE.read_text(encoding="utf-8"))
        cls.levels = json.loads(LEVEL_FILE.read_text(encoding="utf-8"))["rows"]
        cls.rates = hp.rates_from(cls.doc)

    def test_agrees_with_the_official_library(self):
        official = hp.official_rates()
        if official is None:
            self.skipTest("本机还没有资料库")
        self.assertEqual(official.respawn.keys(), self.rates.respawn.keys())
        for code, p in official.respawn.items():
            self.assertAlmostEqual(p, self.rates.of(code), places=12)
            self.assertAlmostEqual(official.of(code, daily=True), self.rates.of(code, daily=True), places=12)

    def test_one_species_by_hand(self):
        row = next(r for r in self.doc["species"] if (r.get("refresh_once_ppm") or {}).get("普通"))
        weights = list(row["refresh_once_ppm"].items())
        special = sum(value for name, value in weights if name != "普通")      # 五种特殊的权重一个个加
        by_hand = special / (special + dict(weights)["普通"])
        self.assertAlmostEqual(self.rates.of(row["id"]), by_hand, places=12)
        self.assertAlmostEqual(self.rates.of(row["id"], daily=True) / by_hand, 5., delta=.1)

    def test_members_and_chances_add_up(self):
        """和一份另写的、逐条相加的算法对：一整轮重生期望几只特殊奇波。"""
        spots = [s for s in hp.spots_from(self.rows, self.levels) if s.special and s.kind == "群落" and s.respawn_s]
        for region, scene in (("xysg", 100), ("fls", 101)):
            got = sum(n * (self.rates.of(code) or 0.) for s in spots if s.region == region for code, n in s.members)
            other = 0.
            for r in self.rows:
                if r["scene"] != scene or r["category"] != "fixed" or r["no_special"] or not r["refresh"].get("seconds"):
                    continue
                for sp in r["species"]:
                    other += r["display_count"] / len(r["species"]) * (self.rates.of(sp.get("pet")) or 0.)
            for r in self.rows:
                if r["scene"] != scene or r["category"] != "random" or r["no_special"] or not r["refresh"].get("seconds"):
                    continue
                for part in r["random"]["after_condition"] or r["random"]["by_time"]:
                    for g in part["groups"]:
                        packs = {sp["pack"]: sp for sp in r["species"] if sp["group"] == g["group"]}.values()
                        whole = len(r["random"]["after_condition"] or r["random"]["by_time"]) == 1
                        for sp in packs:
                            other += (g["prob"] * (1 if whole or not part["time"] else .5) * r["display_count"]
                                      / len(packs) * (self.rates.of(sp.get("pet")) or 0.))
            with self.subTest(region):
                self.assertAlmostEqual(got / other, 1., delta=.02)

    def test_a_real_plan_is_quick_and_sane(self):
        spots = [s for s in hp.spots_from(self.rows, self.levels) if s.region == "xysg"]
        code = max((c for s in spots for c, _ in s.members if self.rates.of(c)), key=lambda c: sum(
            n for s in spots if s.special and s.kind == "群落" for k, n in s.members if k == c))
        plan = hp.build(spots, Want((code,), tier=1, max_level=100, daylight=True), self.rates, region="xysg",
                        keep_out=hp.boss_circles(self.rows, "xysg"))
        self.assertGreaterEqual(len(plan.spots), 1)
        self.assertGreater(plan.forecast.p90_s, plan.forecast.mean_s)
        self.assertGreater(plan.forecast.mean_s, 600.)


if __name__ == "__main__":
    unittest.main()
