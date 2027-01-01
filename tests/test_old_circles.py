"""以前撞过墙就画的圈：有真实地形的照地形飞，不再理会；没有的照旧。约定见 docs/spec/exact-terrain-flight.md「以前手画的圈」。"""
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import game_data, game_version, no_go
from src.kibo.planner import flight_edge_check
from src.kibo.route import route_transfer

ROOT = Path(__file__).resolve().parents[1]
CAMEL, ROCK, NEST = (3600, 1645), (3576, 1696), (3692, 1740)          # 12-27 圈里的叶冠驼；两个圈的正中
CITY, EDGE = (3009, 3523), (2646, 3482)                               # 城里；城外 22 米的飞信雀
HIT = ("fls", (1908, 2506)), ("fls", (5034, 2004)), ("fls", (4843, 2064))      # 照真实地形模拟还会撞、会困住的四处，最后一点也在第四处里
SIDES = {"xysg": (100., -100.), "fls": (350., 400.)}


def land(region, hole=None):
    """平地，一米一格，盖住整张图。hole 是底图上没有数据的一块：(x, y, 半径米)。"""
    scale = METERS_PER_PIXEL[region]
    side = scale * game_data.MAP_PX
    n, (cx, cz) = math.ceil(side), SIDES[region]
    grid = game_data.Grid(cx - side / 2, cz - side / 2, 1., np.full((n, n), 5000, np.int16))
    data = game_data.RegionData(region, "1", (cx, cz), side, grid, grid, np.zeros((n, n), np.uint8), None, None)
    if hole:
        (x, z), r = data.world(*hole[:2]), hole[2]
        i, j = int(x - grid.x0), int(z - grid.z0)
        grid.values[j - r:j + r, i - r:i + r] = game_data.NODATA
    return data


class Circles(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(no_go, "CONFIG", self.folder / "no_go.json"))
        self.enterContext(mock.patch.object(game_version, "server", return_value=None))
        self.have = {region: land(region) for region in SIDES}
        self.light = self.enterContext(mock.patch.object(game_data, "light", side_effect=lambda region, root=None: self.have.get(region)))
        no_go.forget()
        self.addCleanup(no_go.forget)

    def shut(self, region, at, by_land=True):
        return any(zone.contains(at) for zone in no_go.zones(region, METERS_PER_PIXEL[region], by_land))

    def test_with_real_ground_the_old_circles_are_gone(self):
        for region, at in (("xysg", CAMEL), ("xysg", ROCK), ("xysg", NEST), ("xysg", (2844, 2638)), ("fls", (1470, 5902)), ("fls", (4400, 2800)),
                           ("fls", (788, 6654)), ("fls", (4068, 6436)), ("fls", (2627, 3148)), ("fls", (2862, 1661)), ("fls", (3512, 2864)), ("xysg", (5136, 5702))):          # 最后两个 12-30 重飞过才放开
                       
            with self.subTest(region=region, at=at):
                self.assertTrue(self.shut(region, at, False), "没说照真实地形飞的，照旧不进")
                self.assertFalse(self.shut(region, at))

    def test_without_real_ground_nothing_changes(self):
        before = {region: no_go.definitions(region) for region in SIDES}
        self.have = {}
        for region in SIDES:
            self.assertEqual(before[region], no_go.definitions(region, True))
        self.have = {region: land(region) for region in SIDES}
        self.assertFalse(self.shut("xysg", CAMEL), "数据后来才装好的，马上就算数")

    def test_a_hole_in_the_data_keeps_that_circle_only(self):
        self.have["xysg"] = land("xysg", (*ROCK, 3))
        self.assertTrue(self.shut("xysg", CAMEL))
        self.assertFalse(self.shut("xysg", (3028, 6280)))

    def test_the_data_is_looked_at_again_when_it_changes(self):
        """记着的是那一份数据的：换成缺一块的新版、没了，圈马上回来，不用重开软件。"""
        root = self.folder / "game_data"
        (root / "1").mkdir(parents=True)
        file = root / "1" / "xysg-surface.npy"
        file.write_bytes(b"1")
        with mock.patch.object(game_data, "ROOT", root):
            self.assertFalse(self.shut("xysg", CAMEL))
            (root / "2").mkdir()
            (root / "2" / "xysg-surface.npy").write_bytes(b"2")
            self.have["xysg"] = land("xysg", (*ROCK, 3))
            self.assertTrue(self.shut("xysg", CAMEL), "新版在这里缺一块")
            self.have["xysg"] = land("xysg")
            (root / "2" / "xysg-surface.npy").write_bytes(b"22")
            self.assertFalse(self.shut("xysg", CAMEL), "修好了，马上放开")
            self.have = {}
            for one in root.glob("*/*.npy"):
                one.unlink()
            self.assertTrue(self.shut("xysg", CAMEL), "数据没了")

    def test_it_is_not_looked_at_every_time(self):
        """跑图一拍要问好多回：数据没变，看过一次就不再去翻。"""
        self.shut("xysg", CAMEL)
        self.light.reset_mock()
        for _ in range(5):
            self.shut("xysg", CAMEL)
        self.light.assert_not_called()

    def test_putting_the_data_back_starts_over(self):
        from src.kibo import data_pack, exact_ground, swept
        self.assertFalse(self.shut("xysg", CAMEL))
        self.have["xysg"] = land("xysg", (*ROCK, 3))
        with mock.patch.object(exact_ground, "forget"), mock.patch.object(swept, "renew"):
            data_pack._fresh()
        self.assertTrue(self.shut("xysg", CAMEL))

    def test_the_ones_a_drawn_line_still_goes_round(self):
        """画的线照旧绕开旧圈，大地图上红的又没有它们：画线的时候另外淡淡地画上，不然不知道该把线挪到哪。"""
        gone = {region: no_go.left_out(region) for region in SIDES}
        self.assertEqual((7, 9), (len(gone["xysg"]), len(gone["fls"])))
        for region, at in (("xysg", ROCK), ("fls", (4430, 2787)), ("fls", EDGE)):
            self.assertTrue(any(no_go.Zone(row, METERS_PER_PIXEL[region]).contains(at) for row in gone[region]), at)
        for region, rows in gone.items():
            self.assertFalse([row for row in rows if row in no_go.definitions(region, True) or "with_land" in row])
        self.have = {}
        no_go.forget()
        self.assertEqual(([], []), tuple(map(no_go.left_out, SIDES)), "没有真实地形的，本来就画着")

    def test_other_servers_keep_them(self):
        for lang in ("ja", "zh-TW"):
            with mock.patch.object(game_version, "server", return_value=lang):
                self.assertTrue(self.shut("xysg", CAMEL), lang)
        with mock.patch.object(game_version, "server", return_value="zh-CN"):
            self.assertFalse(self.shut("xysg", CAMEL))

    def test_the_city_itself_stays_shut(self):
        """进了城坐骑会被收走，和撞不撞墙没有关系。圈换成游戏自己画的城界，外面留 15 米。"""
        for by_land in (False, True):
            self.assertTrue(self.shut("fls", CITY, by_land))
        self.assertTrue(self.shut("fls", EDGE, False))
        self.assertFalse(self.shut("fls", EDGE))
        self.assertTrue(self.shut("fls", (2690, 3482)), "离城界 15 米以内的还是不去")

    def test_the_ones_that_still_get_hit_stay_shut(self):
        for region, at in HIT:
            self.assertTrue(self.shut(region, at), at)

    def test_air_walls_stay_shut(self):
        for region in SIDES:
            walls = [d for d in no_go.definitions(region) if d.get("air_wall")]
            self.assertTrue(walls)
            self.assertEqual(walls, [d for d in no_go.definitions(region, True) if d.get("air_wall")])

    def test_the_users_own_circles_stay_shut(self):
        """他那份多半是以前拷出来的同一批，外加自己画的：同一批的照样放开，自己画的一个都不动，挪过一点的也算他自己的。"""
        own = json.loads(no_go.BUNDLED.read_text(encoding="utf-8"))
        for rows in own.values():
            for row in rows:
                row.pop("with_land", None)                        # 以前拷的没有这一项
        mine = {"name": "我自己画的", "polygon": [[2000, 2000], [2100, 2000], [2100, 2100]], "margin_m": 5}
        own["xysg"].append(mine)
        moved = next(row for row in own["xysg"] if "3028" in row["name"])
        moved["polygon"][0][0] -= 40
        no_go.CONFIG.write_text(json.dumps(own, ensure_ascii=False), encoding="utf-8")
        self.assertFalse(self.shut("xysg", CAMEL))
        self.assertFalse(self.shut("fls", EDGE))
        self.assertTrue(self.shut("xysg", (2080, 2020)))
        self.assertTrue(self.shut("xysg", (3028, 6280)))

    def test_what_is_told_outside_has_not_changed(self):
        """老路线的优化记着用的是哪几个圈（route_optimizer），多出一项就全白算了。"""
        self.assertFalse([d for region in SIDES for d in no_go.definitions(region) if "with_land" in d])
        self.assertFalse([d for region in SIDES for d in no_go.definitions(region, True) if "with_land" in d])

    def test_flying_by_the_real_ground_goes_straight_through(self):
        scale = METERS_PER_PIXEL["xysg"]
        a, b = (CAMEL[0], CAMEL[1] + 20), (3576, 1660)
        self.assertTrue(flight_edge_check("xysg", scale, rocks=False)(a, b))
        self.have = {}
        no_go.forget()
        self.assertFalse(flight_edge_check("xysg", scale, rocks=False)(a, b))

    def test_the_transfer_point_is_picked_by_the_same_rule(self):
        """选传送点自己先筛一遍禁飞区：它还照旧圈筛的话，最近的那个传送点就用不上。"""
        gate = SimpleNamespace(region="xysg", category="transfer", sub="transfer", x=3500, y=1696, name="近的", id="a")
        far = SimpleNamespace(region="xysg", category="transfer", sub="transfer", x=3600, y=1400, name="远的", id="b")
        data, scale = SimpleNamespace(points=[gate, far]), METERS_PER_PIXEL["xysg"]
        self.enterContext(mock.patch("src.kibo.boundary.inside", return_value=True))
        allowed = flight_edge_check("xysg", scale, rocks=False)
        self.assertIs(gate, route_transfer(data, "xysg", *CAMEL, max_m=150, allowed=allowed))
        self.assertIsNot(gate, route_transfer(data, "xysg", *CAMEL, max_m=150, allowed=lambda a, b: True), "没说照地形飞的，照旧筛")

    def test_everyone_who_flies_by_the_ground_goes_in(self):
        """去这里、打群落和路上去抓、捡蛋还剩几个、大地图上画的、跑着往旁边绕、能不能降到地面，都照同一批。"""
        from src.kibo import egg_sightings, goto
        from src.kibo.map_service import MapService
        from src.tasks import KiboRouteTask as module
        from src.tasks import hunt_hands
        task, scale, data = SimpleNamespace(_boss_points=lambda region: []), METERS_PER_PIXEL["xysg"], self.have["xysg"]
        self.enterContext(mock.patch.object(module, "TERRITORY_FILE", self.folder / "none.json"))
        self.enterContext(mock.patch.object(egg_sightings, "TERRITORY", self.folder / "none.json"))
        self.enterContext(mock.patch.object(egg_sightings, "_shipped", lambda: {"data": "1", "xysg": {"shut": {}, "bosses": {}}}))
        nests = [dict(zip("xz", data.world(*NEST)), id=1)]
        nav = SimpleNamespace(owner_route=SimpleNamespace(region="xysg"), owner_scale=scale, _exact=lambda: SimpleNamespace(wet=lambda *a: False))
        runner = SimpleNamespace(_bosses={"xysg": []}, _in_combat=lambda: False)

        def answers():
            with mock.patch.object(goto, "_grounds", return_value=[]), mock.patch.object(module.KiboRouteTask, "_boss_points", lambda self, region: []), \
                    mock.patch.object(module.KiboRouteTask, "_nearest_boss", lambda self, *a: None):
                return dict(goto=not goto.shut("xysg")(*CAMEL), hunt=not hunt_hands.no_landing(task, "xysg", data)(*data.world(*CAMEL)),
                            egg=not egg_sightings._shut("xysg", data, nests), map=not any(no_go.Zone(row, scale).contains(CAMEL) for row in MapService.no_go("xysg")),
                            side=module.KiboRouteTask._exact_allowed(runner, nav, CAMEL, (3602, 1645)),
                            touch=module.KiboRouteTask._exact_touch_ok(runner, nav, *CAMEL))
        self.assertEqual(set(), {name for name, fine in answers().items() if not fine})
        self.have = {}
        no_go.forget()
        self.assertEqual(set(), {name for name, fine in answers().items() if fine}, "没有真实地形的照旧")

    def test_no_walk_out_of_an_old_circle_before_riding(self):
        """落在旧圈里打完一只，要再骑上：以前会先步行走出圈去，村子里一走就是一分钟。贴地飞没开的照旧先走。"""
        from src.tasks.KiboRouteTask import FOLLOW_SWITCH, KiboRouteTask
        fix = SimpleNamespace(located=True, region="fls", x=4400, y=2800, m_per_px=METERS_PER_PIXEL["fls"], heading=0.)
        walked = []
        task = SimpleNamespace(config={FOLLOW_SWITCH: True}, log_info=lambda *a, **k: walked.append(a), _hold_forward=mock.Mock(side_effect=InterruptedError))
        self.assertFalse(KiboRouteTask._leave_city(task, fix))
        self.assertEqual([], walked)
        task.config[FOLLOW_SWITCH] = False
        with self.assertRaises(InterruptedError):
            KiboRouteTask._leave_city(task, fix)

    def test_the_new_circle_never_reaches_past_the_old_one(self):
        """现成的整图路线都是绕着旧圈排的：新的只许变小，不许伸到外面去。"""
        for region in SIDES:
            scale = METERS_PER_PIXEL[region]
            old, new = no_go.zones(region, scale), no_go.zones(region, scale, True)
            for zone in new:
                for a, b in zone.edges:
                    for t in np.linspace(0, 1, 9):
                        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                        for k in range(24):
                            at = x + zone.radius * .99 * math.cos(k * math.tau / 24), y + zone.radius * .99 * math.sin(k * math.tau / 24)
                            self.assertTrue(any(one.contains(at) for one in old), (region, at))


if __name__ == "__main__":
    unittest.main()
