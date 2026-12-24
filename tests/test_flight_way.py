"""软件规划的、自己画的路线也贴着真实地形飞；每一趟开头写明这趟怎么飞，没贴着的首页一直写着。
起因：用户说弗利斯每次都飞到高度上限（2026-12-24）。这两种路线以前从来不用真实地形，看见前面有崖就往上升。"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo.plain_words import classify
from src.kibo.route import Route, Waypoint
from src.tasks.KiboRouteTask import AUTO_PLAN, FOLLOW_SWITCH, FULL_MAP, KiboRouteTask

MESH = dict(plan_schema=1, mesh_version="1", mesh_digest="a", executable=True)


def bare(**config):
    task = KiboRouteTask.__new__(KiboRouteTask)
    task.config = {"路线来源": FULL_MAP, "骑乘方式": "长按空格", FOLLOW_SWITCH: True, "地形提前爬升": True, "贴地离地高度(米)": 15.,
                   "规划包含首领": False, "规划最长(分钟)": 5, "自动传送到起点": False, **config}
    task.log_info, task.info_set, task.sleep = Mock(), Mock(), Mock()
    return task


@contextmanager
def ground(version="100", regions=("fls",)):
    """这台电脑上有哪一版的地形数据、哪几张图的。用真的清单，None 是没有。"""
    with tempfile.TemporaryDirectory() as folder, patch("src.kibo.game_data.ROOT", Path(folder)):
        if version:
            home = Path(folder) / version
            home.mkdir()
            (home / "manifest.json").write_text(json.dumps({"schema": 1, "version": version, "files": {}, "regions": {region: {} for region in regions}}), "utf-8")
        yield


def pilot(ready=True, follow=True, flight=True):
    """接好了的导航。ready：这张图的真实地形真的用得上。"""
    return NS(flight=object() if flight else None, floor_follow=follow, exact_source=lambda region: NS(clearance=15.) if ready else None,
              _exact=lambda: NS(clearance=15.))


def game(newer=None):
    return patch("src.kibo.game_version.outdated", return_value=newer)


class PlannedRouteTests(unittest.TestCase):
    def plan(self):
        """真的叫一遍 _auto_route。返回 (规划出来的路线, 存下来的文件里写的)。"""
        fix = NS(located=True, region="fls", m_per_px=.5, x=2000., y=4000.)
        planned = NS(waypoints=[Waypoint(2010., 4000.), Waypoint(2100., 4100.)], covered_ids={1}, est_seconds=60, risky_segments=0)
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as folder, patch("src.kibo.planner.plan", return_value=planned), patch("src.kibo.no_go.zones", return_value=[]), \
                patch("src.kibo.sweep_store.SweepStore.shared", return_value=NS(uncovered=lambda region, points: points)), \
                patch("src.kibo.sweep_store.region_index", return_value=NS(points=[NS(x=2010., y=4000., category="可捕捉奇波", id=1)])):
            os.chdir(folder)
            try:
                route = bare(**{"路线来源": AUTO_PLAN})._auto_route(lambda: fix, None)
                saved, = Path("user_data/routes").glob("auto-*.json")
                return route, json.loads(saved.read_text("utf-8"))
            finally:
                os.chdir(here)

    def test_flies_by_the_terrain_when_there_is_one(self):
        route, _ = self.plan()
        self.assertTrue(KiboRouteTask._on_terrain(pilot(), route).replay)
        self.assertFalse(KiboRouteTask._on_terrain(pilot(ready=False), route).replay, "没有地形又带着 replay，一次都不会升")

    def test_the_saved_file_does_not_say_so(self):
        """存下来的文件以后可能在没有地形数据的时候拿来飞。"""
        route, saved = self.plan()
        self.assertFalse(saved.get("replay", False))
        self.assertEqual(len(route.waypoints), len(saved["waypoints"]))


class RouteFileTests(unittest.TestCase):
    def on(self, nav=None, **kind):
        route = Route("线", "fls", [Waypoint(1., 1.), Waypoint(9., 9.)], **kind)
        return route, KiboRouteTask._on_terrain(nav or pilot(), route)

    def test_drawn_and_planned_files_fly_by_the_terrain(self):
        for source in ("drawn", "planned"):
            route, got = self.on(source=source)
            self.assertTrue(got.replay)
            self.assertFalse(route.replay, "原来那份不动")
            self.assertEqual((route.source, route.waypoints, route.arrive_m), (got.source, got.waypoints, got.arrive_m))

    def test_left_as_it_is(self):
        for kind in (dict(nav=pilot(ready=False)), dict(nav=pilot(follow=False)), dict(nav=NS(flight=None, floor_follow=True)),        # 最后一种是「不骑乘」：没有接上真实地形
                     dict(replay=True), dict(actions=[{"t": 0}]), dict(source="mesh", mesh_metadata=MESH)):
            with self.subTest(kind):
                route, got = self.on(**kind)
                self.assertIs(route, got)


class SaysHowItFliesTests(unittest.TestCase):
    def say(self, low=False, nav=None, version="100", newer=None, regions=("fls",), lang=None, **kind):
        task, nav = bare(), nav or pilot()
        task._game_lang = lang
        nav._exact = lambda: NS(clearance=15.) if low else None
        with ground(version, regions), game(newer):
            task._say_flight_way(nav, Route("线", "fls", [Waypoint(1., 1.)], **kind), "弗利斯城邦 第 1/11 段")
        line, = (call.args[0] for call in task.log_info.call_args_list)
        self.assertEqual("other", classify(line), "不能被当成出了事")
        for words in ("软件", FULL_MAP, "弗利斯城邦 第 1/11 段"):
            self.assertIn(words, line)
        self.assertEqual("fls", task.flies_over)
        return task.flies_high, line

    def test_each_way_is_told_right(self):
        off, mesh = pilot(follow=False), dict(source="mesh", mesh_metadata=MESH)
        for want, words, how in (("", "贴着真实地形飞，离地 15 米", dict(low=True)),
                                 ("off", "没开", dict(nav=off)),
                                 ("none", "没有这张图的地形数据", dict(nav=pilot(ready=False), version=None)),
                                 ("none", "没有这张图的地形数据", dict(nav=pilot(ready=False), regions=("xysg",))),
                                 ("none", "读不出来", dict(nav=pilot(ready=False))),
                                 ("none", "读不出来", dict(nav=pilot(ready=False), newer=101)),
                                 ("foot", "不骑坐骑", dict(nav=pilot(ready=False, flight=False))),
                                 ("route", "这条路线", dict()), ("route", "这条路线", mesh)):
            with self.subTest(want, how=how):
                high, line = self.say(**how)
                self.assertEqual(want, high)
                self.assertIn(words, line)
                self.assertEqual(bool(want), "没贴着真实地形飞" in line)

    def test_off_is_only_said_when_turning_it_on_would_help(self):
        """「选贴着地面飞，下一趟就贴着飞」：数据没有、路线本来就不看地形的，打开了也还是飞得高。"""
        for want, how in (("none", dict(version=None)), ("route", dict(source="mesh", mesh_metadata=MESH)),
                          ("off", dict(newer=101)), ("off", dict(newer=99)), ("route", dict(newer=101, source="mesh", mesh_metadata=MESH))):
            with self.subTest(want, how=how):
                self.assertEqual(want, self.say(nav=pilot(follow=False), **how)[0])

    def test_the_navigator_is_asked_not_the_settings(self):
        """半路上在「任务列表」把贴地打开：设置已经是开的，这一趟的导航却没接上。不能说成这条路线不看地形、换默认路线。"""
        self.assertIs(True, bare().config[FOLLOW_SWITCH])
        self.assertEqual("off", self.say(nav=pilot(follow=False))[0])
        self.assertEqual("", self.say(low=True, version=None)[0])

    def test_asking_why_does_not_open_the_data(self):
        """关着贴地的人，飞在半路上问这一句，不能去展开、去读那几百兆。"""
        with patch("src.kibo.data_pack.prepare") as unpack, patch("src.kibo.exact_ground.ground_for") as read:
            self.assertEqual("off", self.say(nav=pilot(follow=False))[0])
        unpack.assert_not_called()
        read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
