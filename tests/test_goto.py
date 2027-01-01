"""去一个地方：听懂要去哪、挑个停得住的地方、写单子、飞过去停下。地点是编的，不连接游戏，不读用户的文件。"""
from contextlib import ExitStack
from functools import lru_cache
import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import goto
from src.kibo.goto import Goal

SCALE = .5
HERE = "xysg", 1000., 1000.


def point(name, category, region, x, y, sub=""):
    return NS(sid=f"{category}.{x}.{y}", name=name, category=category, sub=sub, region=region, x=float(x), y=float(y))


POINTS = [point("唤雷遗迹·传送点", "transfer", "xysg", 1200, 1000, "transfer"), point("晨露丘·节点", "transfer", "xysg", 3000, 3000, "subTransfer"),
          point("弗利斯城邦", "transfer", "xysg", 5000, 5000, "sceneBorderTransfer"),
          point("弗利斯城邦", "transfer", "xysg", 1001, 1001, "transfer"), point("石桥镇·传送点", "transfer", "fls", 2000, 2000, "transfer"),
          point("暴躁石像", "boss", "xysg", 2000, 1000), point("暴躁石像", "kiboHabitat", "xysg", 2010, 1000), point("幻域兽·柯瑞夏", "boss", "fls", 4000, 4000),
          point("菜鸡", "boss", "xysg", 7000, 7000), point("菜鸡", "kiboHabitat", "xysg", 7010, 7000), point("菜鸡", "kiboHabitat", "xysg", 1500, 900), point("水灵仔", "kiboHabitat", "xysg", 1600, 1600), point("水灵仔", "kiboHabitat", "xysg", 1100, 1300),
          point("水灵仔", "kiboHabitat", "fls", 2100, 2100), point("菜鸡", "kiboHabitat", "fls", 2500, 2000), point("星律", "oculus", "xysg", 900, 950), point("委托·弗利斯城邦", "quest", "fls", 2222, 2222),
          point("夏露露村的东西", "chest", "xll", 10, 10)]
AREAS = {"xysg": [("雷鸣高地", [(1100, 900), (1400, 900), (1400, 1200), (1100, 1200)]), ("空荡原野", [(4000, 4000), (4200, 4000), (4200, 4200), (4000, 4200)])]}


class Fake(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.folder = Path(stack.enter_context(TemporaryDirectory()))
        goto.places.cache_clear()
        self.addCleanup(goto.places.cache_clear)
        self.shut, self.walls, self.edge = [], [], 0.
        for name, value in (("ORDER", self.folder / "goto_order.json"), ("TERRITORY", self.folder / "没有.json")):
            stack.enter_context(patch.object(goto, name, value))
        for name, value in ((f"{goto.__name__}.susu.load", lambda: NS(points=POINTS)), (f"{goto.__name__}._areas", lambda: AREAS),
                            (f"{goto.__name__}._sites", lambda: {"群落12": ("xysg", 1550., 1650.)}),
                            (f"{goto.__name__}.no_go.zones", lambda region, scale, by_land=False, enter=False: self.shut), (f"{goto.__name__}.no_go.walled_off", lambda region, x, y: any(dist((x, y), at) < far for at, far in self.walls)),
                            (f"{goto.__name__}.inside", lambda region, x, y, scale: x >= self.edge)):
            stack.enter_context(patch(name, value))
        stack.enter_context(patch.dict(goto.METERS_PER_PIXEL, {"xysg": SCALE, "fls": SCALE}))


class IntoTownTests(Fake):
    """去弗利斯城里：先换成单人模式。传送那一下没成的再来一回，不能当成出了错整趟停下。"""

    def go(self, *solo):
        from src.tasks import city_hands, goto_hands
        from src.tasks.KiboRouteTask import KiboRouteTask
        here, fly = NS(located=True, region="fls", x=1., y=1., mounted=True, m_per_px=SCALE), Mock(return_value=(False, "不飞"))
        task = NS(info_set=Mock(), log_info=Mock(), _hold_forward=Mock())
        with (patch.object(goto_hands.no_go, "in_city", return_value=True), patch.object(KiboRouteTask, "_exact_ready", return_value=True),
              patch.object(goto_hands, "_standing", return_value=here), patch.object(goto_hands.goto, "den", return_value=None),
              patch.object(goto_hands, "_plan", return_value=(Goal("fls", 900., 900., "城里"), None, ())),
              patch.object(KiboRouteTask, "_through_break", lambda task, do, good: do()), patch.object(city_hands, "solo", side_effect=solo) as asked):
            return goto_hands._travel(task, Goal("fls", 900., 900., "城里"), Mock(), lambda: here, fly, None), asked.call_count, fly.call_count

    def test_a_teleport_that_failed_is_tried_again(self):
        got, asked, flown = self.go(RuntimeError("未确认地图标题，停止传送"), "")
        self.assertEqual((2, 1), (asked, flown))
        got, asked, flown = self.go(RuntimeError("未确认地图标题，停止传送"), RuntimeError("未确认地图标题，停止传送"))
        self.assertEqual(("未确认地图标题，停止传送", 2, 0), (got[1], asked, flown))

    def test_signed_out_goes_straight_up(self):
        from src.kibo.game_launcher import SignedOut
        self.assertRaises(SignedOut, self.go, SignedOut("号在别处登录了"))


class FindTests(Fake):
    def at(self, text, here=HERE):
        goal = goto.find(text, here)
        return goal.name, goal.region, goal.x, goal.y

    def test_portals_bosses_and_groups_by_name(self):
        for said, want in {"唤雷遗迹": ("唤雷遗迹传送点", "xysg", 1200, 1000), "唤雷遗迹传送点": ("唤雷遗迹传送点", "xysg", 1200, 1000), " 「唤雷遗迹」附近 ": ("唤雷遗迹传送点", "xysg", 1200, 1000),
                           "首领暴躁石像旁边": ("首领暴躁石像", "xysg", 2000, 1000), "群落12": ("群落12", "xysg", 1550, 1650), "星律": ("星律", "xysg", 900, 950)}.items():
            with self.subTest(said):
                self.assertEqual(want, self.at(said))

    def test_kibo_means_its_nearest_group_on_this_map(self):
        self.assertEqual(("水灵仔的刷新点", "xysg", 1100, 1300), self.at("水灵仔"))
        self.assertEqual(("水灵仔的刷新点", "xysg", 1600, 1600), self.at("水灵仔的刷新点", ("xysg", 1700., 1700.)))
        self.assertEqual("fls", self.at("柯瑞夏")[1])                            # 这张图没有的，去有的那张
        self.assertEqual("fls", self.at("弗利斯城邦的水灵仔")[1])                  # 说了哪张图就去哪张
        self.assertEqual("fls", self.at("水灵仔", ("fls", 2000., 2000.))[1])
        self.assertIn(self.at("水灵仔", None)[1], ("xysg", "fls"))                 # 不知道人在哪也行

    def test_a_boss_that_shares_its_name_with_ordinary_ones(self):
        """首领在群落表里也登记了一份。野外还有普通的，说名字就是去普通的那里；说了「首领」，或者只有首领，才去首领那里。"""
        self.assertEqual(("菜鸡的刷新点", "xysg", 1500, 900), self.at("菜鸡"))
        self.assertEqual(("首领菜鸡", "xysg", 7000, 7000), self.at("首领菜鸡"))
        self.assertEqual(("首领暴躁石像", "xysg", 2000, 1000), self.at("暴躁石像"))
        self.assertEqual(("菜鸡的刷新点", "fls", 2500, 2000), self.at("弗利斯的菜鸡"))
        for text, said in (("弗利斯城邦的首领菜鸡", "弗利斯城邦没有.*菜鸡.*新芽山谷有"), ("首领水灵仔", "没有叫「水灵仔」的首领.*水灵仔")):      # 说了首领，就不带到普通的那里去
            with self.assertRaisesRegex(ValueError, said):
                goto.find(text, HERE)

    def test_part_of_a_name_is_enough_when_only_one_fits(self):
        self.assertEqual("首领幻域兽·柯瑞夏", self.at("柯瑞夏")[0])
        self.assertEqual("唤雷遗迹传送点", self.at("唤雷")[0])
        with self.assertRaisesRegex(ValueError, "没有「石」|哪一个"):
            goto.find("石", HERE)

    def test_an_area_means_the_portal_inside_it_or_its_middle(self):
        self.assertEqual(("雷鸣高地", "xysg", 1200, 1000), self.at("雷鸣高地"))
        self.assertEqual(("空荡原野", "xysg", 4100, 4100), self.at("空荡原野"))

    def test_a_whole_map(self):
        """「去弗利斯城邦」：到那张图的一个传送点。写着图名的那个出口不算，它会把人送到别处。"""
        self.assertEqual(("石桥镇传送点", "fls", 2000, 2000), self.at("弗利斯城邦"))
        self.assertEqual("xysg", self.at("新芽", ("fls", 1., 1.))[1])
        with self.assertRaisesRegex(ValueError, "夏露露村.*只会飞新芽山谷和弗利斯城邦"):
            goto.find("夏露露村", HERE)

    def test_coordinates_are_the_ones_get_state_tells(self):
        from src.kibo.channel.state import Atlas
        with patch.dict("src.kibo.channel.state.METERS_PER_PIXEL", {"xysg": SCALE, "fls": SCALE}):
            for region, name in (("xysg", "新芽山谷"), ("fls", "弗利斯城邦")):
                east, north = Atlas.world(region, 1234., 4321.)
                for text in (f"{name} {east:.0f}, {north:.0f}", f"{name}坐标({east:.0f}，{north:.0f})", f"x={east:.0f} z={north:.0f}，{name}"):
                    goal = goto.find(text, HERE)
                    self.assertEqual(region, goal.region)
                    self.assertLess(dist((goal.x, goal.y), (1234., 4321.)), 2, text)
            east, north = Atlas.world("xysg", 1234., 4321.)
            self.assertEqual("xysg", goto.find(f"{east:.0f},{north:.0f}", HERE).region)            # 没说哪张图，就是现在这张
        with self.assertRaisesRegex(ValueError, "哪张图"):
            goto.find("120, -340", None)
        with self.assertRaisesRegex(ValueError, "地图外面"):
            goto.find("新芽山谷 99999, 5", HERE)
        for text, said in (("夏露露村 120, -340", "夏露露村.*去不了"), ("月球基地 120, -340", "月球基地")):       # 不能不吭声就去了现在这张图上的同一个坐标
            with self.assertRaisesRegex(ValueError, said):
                goto.find(text, HERE)
        self.assertEqual("xysg", goto.find("去坐标 120, -340 那里", HERE).region)

    def test_names_nobody_knows(self):
        for text, said in (("唤雷遗址", "唤雷遗迹"), ("水灵子", "水灵仔")):
            with self.assertRaisesRegex(ValueError, f"没有「{text}」.*{said}"):
                goto.find(text, HERE)
        with self.assertRaisesRegex(ValueError, "弗利斯城邦没有「星律」，新芽山谷有"):       # 说错了图，不能不吭声就带到另一张去
            goto.find("弗利斯城邦的星律", HERE)
        for text in ("月球基地", "", "   ", "那里", "传送点"):
            with self.subTest(text), self.assertRaises(ValueError) as caught:
                goto.find(text, HERE)
            self.assertIn("群落编号", str(caught.exception))                      # 说清能写什么


class SettleTests(Fake):
    """落点别进首领领地、禁飞区、空气墙，也别出边界。"""

    def test_a_good_place_is_left_as_it_is(self):
        goal = goto.find("唤雷遗迹", HERE)
        self.assertEqual(goal, goto.settle(goal, HERE))

    def test_beside_a_boss_means_just_outside_its_ground(self):
        goal = goto.settle(goto.find("暴躁石像", HERE), HERE)
        far = dist((goal.x, goal.y), (2000., 1000.)) * SCALE
        self.assertTrue(goto.boss_territory.DEFAULT_M + goto.SPARE_M <= far <= goto.boss_territory.DEFAULT_M + goto.SPARE_M + 15, far)
        self.assertLess(goal.x, 2000)                                           # 停在自己来的那一边
        self.assertIn("领地外面", goal.note)
        goto.TERRITORY.write_text(json.dumps({"xysg": {"2000,1000": 120.}}), encoding="utf-8")        # 实测过它的领地更大
        goal = goto.settle(goto.find("暴躁石像", HERE), HERE)
        self.assertGreater(dist((goal.x, goal.y), (2000., 1000.)) * SCALE, 120 + 15)

    def test_a_farther_boss_with_a_bigger_ground_counts_too(self):
        with patch.object(goto.susu, "load", lambda: NS(points=[*POINTS, point("大个子", "boss", "xysg", 2400, 1000)])):
            goto.TERRITORY.write_text(json.dumps({"xysg": {"2400,1000": 150.}}), encoding="utf-8")
            self.assertEqual("首领的领地里", goto.shut("xysg")(2190., 1000.))          # 离小的 95 米，离大的 105 米

    def test_a_group_inside_a_bosses_ground_is_not_entered(self):
        goal = goto.settle(Goal("xysg", 1960., 1000., "水灵仔的刷新点"), HERE)
        self.assertGreater(dist((goal.x, goal.y), (2000., 1000.)) * SCALE, goto.boss_territory.DEFAULT_M + goto.SPARE_M - .1)
        self.assertRegex(goal.note, r"^停在它旁边 \d+ 米的地方：它在首领的领地里$")           # 开始那句前面要加「会」，两种写法都得接得上

    def test_closed_places_walls_and_the_edge(self):
        for close in (lambda: self.shut.append(NS(contains=lambda at: dist(at, (900., 950.)) < 60)), lambda: self.walls.append(((900., 950.), 60)),
                      lambda: setattr(self, "edge", 940.)):
            close()
            goal = goto.settle(goto.find("星律", HERE), HERE)
            self.assertNotEqual((900., 950.), (goal.x, goal.y))
            self.assertEqual("", goto.shut(goal.region)(goal.x, goal.y))
            self.assertTrue(goal.note)
            self.shut.clear(), self.walls.clear(), setattr(self, "edge", 0.)

    def test_nowhere_to_stop(self):
        self.walls.append(((900., 950.), 5000))
        with self.assertRaisesRegex(ValueError, "飞不进去"):
            goto.settle(goto.find("星律", HERE), HERE)

    def test_notes_are_plain_words(self):
        goal = goto.settle(goto.find("暴躁石像", HERE), HERE)
        self.assertNotRegex(goal.note + goal.name, "[A-Za-z]")


def nearest(a, b, at):
    """从 a 照直到 b，离 at 最近的时候有多远。"""
    t = max(0., min(1., ((at[0] - a[0]) * (b[0] - a[0]) + (at[1] - a[1]) * (b[1] - a[1])) / (dist(a, b) ** 2 or 1.)))
    return dist((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), at)


def pick(*doors, allowed=None):
    """飞的那边会选哪个传送点：最近的、照它的规矩飞得过去的那一个。"""
    return lambda spot: min((door for door in doors if allowed is None or allowed(door, spot)), key=lambda door: dist(door, spot), default=None)


class WayTests(Fake):
    """要飞的时候再定停在哪一侧：先传送再飞的，从传送点过去的直线不能从首领头顶穿过去。"""

    def test_it_stops_on_the_side_it_comes_from(self):
        """2026-12-22 照随包的点位算过一例：人在西边，算出来先传送到东边更快，停的点却还挑在西边，一路从首领头顶 4 米外飞过去。"""
        asked = goto.settle(goto.find("暴躁石像", ("xysg", 100., 1000.)), ("xysg", 100., 1000.))
        self.assertLess(asked.x, 2000)
        for here, doors, east, door in (((100., 1000.), [(2400., 1000.)], True, (2400., 1000.)), ((1700., 1000.), [(2400., 1000.)], False, None),
                                        (None, [(2400., 1000.)], True, (2400., 1000.)), (None, [(2000., 1500.), (100., 100.)], None, (2000., 1500.))):
            goal, first = goto.way(asked, here, pick(*doors))
            with self.subTest(here=here, doors=doors):
                self.assertEqual(door, first)
                self.assertTrue(east is None or (goal.x > 2000) == east, goal)
                self.assertGreater(nearest(first or here, (goal.x, goal.y), (2000., 1000.)) * SCALE, goto.boss_territory.DEFAULT_M)
                self.assertRegex(goal.note, "停在它的领地外面，离它 \\d+ 米")

    def test_not_through_the_ground_of_another_boss(self):
        """照直飞会穿过别的首领的，宁可慢一点先传送。绕不开的才照直飞；出发时就站在里面的那个不算。"""
        goal = goto.Goal("xysg", 2400., 1000., "对面")
        self.assertEqual((goal, None), goto.way(goal, (1700., 1000.), pick()))
        far = 2400., 2600.                                                      # 照直飞快得多，也不走：那条线从首领头顶过
        self.assertEqual((goal, far), goto.way(goal, (1700., 1000.), pick(far)))
        self.assertEqual((goal, None), goto.way(goal, (2400., 400.), pick(far)))      # 不挡路的，照直飞
        self.assertEqual((goal, None), goto.way(goal, (1700., 1600.), pick((100., 100.))))
        self.assertEqual((goal, None), goto.way(goal, (2010., 1000.), pick((100., 100.))))

    def test_around_a_boss_that_stands_in_between(self):
        """只有一条线、又要穿过首领领地的，先拐到旁边再过去。2026-12-22 抽着量过：新芽百分之一、弗利斯百分之六的地点是这样。"""
        goal, boss = goto.Goal("xysg", 2400., 1000., "对面"), (2000., 1000.)
        for here, doors, first in ((None, [(1200., 1000.)], (1200., 1000.)), ((1600., 1000.), [], None), ((1600., 1000.), [(1300., 1010.)], None)):
            bend, start = goto.around(goal, here, pick(*doors))
            with self.subTest(here=here, doors=doors):
                self.assertEqual(first, start)
                for a, b in ((start or here, bend), (bend, (goal.x, goal.y))):
                    self.assertGreater(nearest(a, b, boss) * SCALE, goto.boss_territory.DEFAULT_M + 7)         # 坐骑转弯会甩出去一点
                self.assertEqual("", goto.shut("xysg")(*bend))
        near = goto.Goal("xysg", 2300., 1000., "对面近一点")                       # 最快的那个拐法离领地只有 3 米，换一个多留几米的
        bend, _ = goto.around(near, (1200., 1000.), pick())
        self.assertGreater(nearest(bend, (near.x, near.y), boss) * SCALE, goto.boss_territory.DEFAULT_M + 7)
        self.assertIsNone(goto.around(goto.Goal("xysg", 1300., 1600., "那里"), (1200., 1600.), pick((100., 100.))))        # 不穿过谁的，不用拐
        self.assertIsNone(goto.around(goal, (1700., 1000.), pick((2400., 2600.))))                          # 另一条路不穿过的，way() 会走那一条
        self.assertIsNone(goto.around(goal, None, pick()))
        self.walls.append((boss, 1500))                                         # 旁边都是空气墙，拐不开
        self.assertIsNone(goto.around(goal, (1700., 1000.), pick()))
        self.walls.clear()
        south = lambda a, b: max(a[1], b[1]) < 1050.                            # 飞的那边自己的规矩也要算
        bend, _ = goto.around(goal, (1600., 1000.), pick(), south)
        self.assertLess(bend[1], 1000.)

    def test_starting_right_beside_the_ground_of_a_boss(self):
        """人就停在领地边上，离它只有几米：还在外面，照样要绕。原来把多留的那几米也算成领地，当他本来就站在里面，拐弯点挑到了首领正对面。"""
        goal, boss = goto.Goal("xysg", 2400., 1000., "对面"), (2000., 1000.)
        for off in (62., 65., 67., 70., 75.):                                   # 离首领几米，领地 60 米
            here = 2000. - off / SCALE, 1000.
            for start, doors in ((here, []), (None, [here])):
                bend, first = goto.around(goal, start, pick(*doors))
                with self.subTest(off=off, door=bool(doors)):
                    away = min(nearest(here, bend, boss), nearest(bend, (goal.x, goal.y), boss)) * SCALE
                    self.assertGreater(away, goto.boss_territory.DEFAULT_M - (goto.SPARE_M / 2 if off < 65 else 0))        # 只差两米的，擦着边过

    def test_a_place_that_is_fine_is_only_a_matter_of_time(self):
        goal = goto.Goal("xysg", 1300., 1600., "那里")
        self.assertEqual((goal, None), goto.way(goal, (1200., 1600.), pick((1300., 1600.))))
        self.assertEqual((goal, (1310., 1600.)), goto.way(goal, (6000., 1600.), pick((1310., 1600.), (5900., 1600.))))
        self.assertEqual((goal, None), goto.way(goal, None, pick()))

    def test_what_the_flight_itself_refuses_is_known_before_it_leaves(self):
        """真实地形用不上的时候，飞的那边还看一张老的障碍图：落在里面的要往旁边挪，不能刚出发就说飞不进去。"""
        goal = goto.Goal("xysg", 1300., 1600., "那里")
        rock = lambda a, b: min(dist(at, (1300., 1600.)) for at in (a, b)) * SCALE > 25
        moved, _ = goto.way(goal, (1200., 1600.), pick(), rock)
        self.assertGreater(dist((moved.x, moved.y), (1300., 1600.)) * SCALE, 25)
        self.assertIn("停在它旁边", moved.note)

    def test_on_the_ground_of_a_boss_or_not(self):
        self.assertTrue(goto.on_ground("xysg", 2000. + 55 / SCALE, 1000.))
        self.assertFalse(goto.on_ground("xysg", 2000. + 65 / SCALE, 1000.))        # 领地外面、多留的那 15 米里：不算闯进去了


class RealMapTests(unittest.TestCase):
    def test_no_boss_is_flown_over(self):
        """随包的点位和禁飞区：两张图上每个首领，从四面八方过去、不知道人在哪的时候过去，直线都不穿过它的领地。"""
        from src.kibo import susu
        from src.kibo.planner import flight_edge_check
        from src.tasks.KiboRouteTask import _select_transfer
        data, task = susu.load(), NS(log_info=Mock())
        with patch.object(goto, "TERRITORY", Path("没有这个文件")), patch(f"{goto.__name__}.susu.load", lambda: data):
            for region in goto.REGIONS:
                scale = goto.METERS_PER_PIXEL[region]
                allowed = flight_edge_check(region, scale, rocks=False)

                @lru_cache(maxsize=None)
                def door(spot):
                    """真去飞的时候会选的那一个。挨着出口的传送点会把人送进另一张图，它从来不用。"""
                    point, _ = _select_transfer(task, region, NS(x=spot[0], y=spot[1]), scale, allowed=allowed)
                    return point and (point.x, point.y)
                bosses = [p for p in data.points if p.category == "boss" and p.region == region]
                self.assertTrue(bosses)
                for boss in bosses:
                    asked, around = goto.Goal(region, boss.x, boss.y, f"首领{boss.name}"), 900 / scale
                    if (cave := goto.den(asked)) is not None:               # 洞里的停在走廊上，和点图标传送进来差不多远
                        goal = goto.settle(asked)
                        self.assertGreaterEqual(dist((goal.x, goal.y), (boss.x, boss.y)) * scale, 44., cave.name)
                        continue
                    for here in (None, *[(boss.x + around * dx, boss.y + around * dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]):
                        goal, first = goto.way(asked, here, door, allowed)
                        self.assertGreaterEqual(nearest(first or here, (goal.x, goal.y), (boss.x, boss.y)) * scale, goto.boss_territory.DEFAULT_M, (boss.name, here))


class OrderTests(Fake):
    def test_written_and_read_back(self):
        goal = goto.settle(goto.find("暴躁石像", HERE), HERE)
        self.assertEqual((2000., 1000.), goal.aim)                              # 原来要去的那一处也记着：要飞的时候还得重新挑停在哪
        goto.write_order(goal)
        self.assertEqual(goal, goto.read_order())

    def test_missing_or_broken(self):
        with self.assertRaisesRegex(ValueError, "没说要去哪"):
            goto.read_order()
        for text in ("{坏的", "[]", json.dumps({"region": "月球", "x": 1, "y": 2, "name": "甲"}), json.dumps({"region": "xysg", "x": "一", "y": 2, "name": "甲"}),
                     json.dumps({"region": "xysg", "x": float("nan"), "y": 2, "name": "甲"})):
            goto.ORDER.write_text(text, encoding="utf-8")
            with self.subTest(text), self.assertRaisesRegex(ValueError, "读不出来"):
                goto.read_order()


if __name__ == "__main__":
    unittest.main()
