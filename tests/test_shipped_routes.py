"""随包的整图路线（assets/routes/designed）里，专门挪过航点的几处：以后重排、手改，不能又变回看不到。约定见 docs/spec/route-design.md「挪过的航点」。

前一组只看文件里的点，不需要数据包；后一组在真实地形上模拟着飞，没有数据包就跳过。
"""
import math
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import game_data
from src.kibo.planner import flight_edge_check
from src.kibo.route import Route, owner_passed

HOME = Path(__file__).resolve().parents[1] / "assets" / "routes" / "designed"
SCALE = 2500. / 8192            # 弗利斯底图一格多少米
SPEED = 10.24                   # 往前飞每秒几米
FROGS = (2852., 5900.), (2861., 5900.), (2857., 5904.)              # 乐乐蛙那三处，kiboHabitat.6100041
SOUTH = (3300., 2922.), (3305., 2917.), (3304., 2902.)              # kiboHabitat.6500312 那三处


def leg(k):
    return Route.load(HOME / f"full-fls-{k:02d}.json")


def tightest(route):
    """切弯切得最狠的飞法：软件一认为这个航点过了，就立刻对准下一个直飞。12-22、12-23 实飞第 10 段就是这样。每步约 0.3 米。"""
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


class Moved(unittest.TestCase):
    def test_seen_even_when_every_corner_is_cut(self):
        """水平 88 米以内（加上高差，离得还不到 92 米）要看够 1.5 秒。"""
        for k, places in ((7, FROGS), (10, SOUTH)):
            track = tightest(leg(k))
            for place in places:
                with self.subTest(段=k, 站位=place):
                    self.assertGreaterEqual(sum(math.dist(p, place) * SCALE <= 88. for p in track) * SCALE / SPEED, 1.5)

    def test_the_frogs_have_room_to_spare(self):
        """旧的点在一块比旁边高五十多米的石头上，飞到那里要原地升上去，离乐乐蛙就超过 100 米了。平着看要多留余地。"""
        track = tightest(leg(7))
        for place in FROGS:
            self.assertLess(min(math.dist(p, place) for p in track) * SCALE, 70.)

    def test_the_moved_points_stay_out_of_closed_places(self):
        legal = flight_edge_check("fls", SCALE)
        for k, first in ((7, 9), (10, 10)):
            points = [(w.x, w.y) for w in leg(k).waypoints][first:first + 3]
            for a, b in zip(points, points[1:]):
                self.assertTrue(legal(a, b), (k, a, b))


@unittest.skipUnless(game_data.packages(game_data.ROOT), "本机没有数据包")          # 只看展开好的，不在这里展开随包的
class Flown(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch("src.kibo.data_pack.prepare", return_value=False))

    def test_frogs_and_south_are_scanned_every_time(self):
        from tools import compare_routes as cr
        soft = cr.software("fls")
        for k, name, seeds in ((7, "6100041", (1, 2, 4, 5)), (10, "6500312", (1, 2, 3))):
            points = [(w.x, w.y) for w in leg(k).waypoints]
            for seed in seeds:
                flight = cr.fly("fls", soft.ground, points, soft.gate(*points[0]).spot, seed * 1000 + 7, allowed=soft.allowed)
                _, again, _ = cr.ledgers("fls", soft, [flight])
                with self.subTest(段=k, 哪趟=seed):
                    self.assertEqual(([], []), ([s.id for s in again if name in s.id], flight.stuck))


if __name__ == "__main__":
    unittest.main()
