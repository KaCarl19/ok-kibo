"""随包的整图路线（assets/routes/designed）：段长、起飞、连线都合规矩，以前每趟都漏的几处看得到。换了线要照样过。约定见 docs/spec/route-design.md。

前一组只看文件里的点，不需要数据包；后一组在真实地形上模拟着飞，没有数据包就跳过。
"""
import math
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import game_data
from src.kibo.planner import flight_edge_check
from src.kibo.route import Route, owner_passed
from src.kibo.teleport import METERS_PER_PIXEL

HOME = Path(__file__).resolve().parents[1] / "assets" / "routes" / "designed"
SCALE = 2500. / 8192            # 弗利斯底图一格多少米
SPEED = 10.24                   # 往前飞每秒几米
FROGS = (2852., 5900.), (2861., 5900.), (2857., 5904.)              # 乐乐蛙那三处，kiboHabitat.6100041
SOUTH = (3300., 2922.), (3305., 2917.), (3304., 2902.)              # kiboHabitat.6500312 那三处


def legs(region="fls"):
    return [Route.load(path) for path in sorted(HOME.glob(f"full-{region}-*.json"))]


def tightest(route):
    """切弯切得最狠的飞法：软件一认为这个航点过了，就立刻对准下一个直飞。12-22、12-23 实飞老的第 10 段就是这样。每步约 0.3 米。"""
    points = route.waypoints
    x, y = points[0].x, points[0].y
    out = [(x, y)]
    for k, goal in enumerate(points[1:], 1):
        following = points[k + 1] if k + 1 < len(points) else None
        while not owner_passed(x, y, goal, following, SCALE):
            far = math.hypot(goal.x - x, goal.y - y)
            x, y = x + (goal.x - x) / far, y + (goal.y - y) / far
            out.append((x, y))
    return out


class Shipped(unittest.TestCase):
    def test_seen_even_when_every_corner_is_cut(self):
        """水平 88 米以内（加上高差，离得还不到 92 米）要看够 1.5 秒，有一段看得到就行。"""
        tracks = [tightest(route) for route in legs()]
        for place in FROGS + SOUTH:
            with self.subTest(站位=place):
                self.assertGreaterEqual(max(sum(math.dist(p, place) * SCALE <= 88. for p in track) for track in tracks) * SCALE / SPEED, 1.5)

    def test_no_leg_is_longer_than_what_has_been_flown(self):
        """最长真飞过 2300 米；排线照 2500 米切，切口要在传送点旁边，会多出一点。"""
        for region in METERS_PER_PIXEL:
            for route in legs(region):
                points = [(w.x, w.y) for w in route.waypoints]
                self.assertLess(sum(map(math.dist, points, points[1:])) * METERS_PER_PIXEL[region], 2700., route.name)

    def test_every_line_stays_out_of_closed_places(self):
        for region, scale in METERS_PER_PIXEL.items():
            legal = flight_edge_check(region, scale, rocks=False)              # 山石由真实地形管
            for route in legs(region):
                points = [(w.x, w.y) for w in route.waypoints]
                for k, (a, b) in enumerate(zip(points, points[1:]), 1):
                    self.assertTrue(legal(a, b), (route.name, k, a, b))


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有数据包")          # 只看展开好的，不在这里展开随包的
class Flown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch("src.kibo.data_pack.prepare", return_value=False))

    def test_whole_flights_miss_few(self):
        """整套在模拟里飞三趟，平均漏不到四处（换线时两批 24 趟，新芽平均 2.0、2.5，弗利斯 2.8、2.8；老线 4.9、5.1 和 6.6、6.6）。
        老线每趟都漏的那几处，不能趟趟漏。排回老线那种水平这里要红。"""
        from src.kibo import caves
        from tools import compare_routes as cr
        for region in cr.NAMES:
            soft = cr.software(region)
            lines, missed = cr.as_flown(sorted(HOME.glob(f"full-{region}-*.json"))), []
            for seed in (7000, 7100, 7200):
                flights = [cr.fly(region, soft.ground, points, station.spot, seed + k, allowed=soft.allowed, landings=lambda x, y, s=station: (soft.gate(x, y) or s).spot)
                           for k, (_, points, station, _) in enumerate(lines)]
                missed.append({s.id for s in cr.ledgers(region, soft, flights)[1] if not caves.room(region, s.x, s.y, s.z)})
            with self.subTest(图=region):
                self.assertLessEqual(sum(map(len, missed)) / len(missed), 4., missed)
                self.assertFalse([id for id in set.intersection(*missed) if any(key in id for key in ("6100041", "6500312", "201088", "6500402"))])


if __name__ == "__main__":
    unittest.main()
