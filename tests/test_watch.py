"""「帮我盯着」：只看画面。开得起来、关得掉，看不到游戏时说实话，跑图时不另外开。"""
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from src.kibo import swept, watch
from src.kibo.records import BEIJING


class FakeMaps:
    """MapService 的替身：能开、能关，说得出现在看成什么样。"""

    def __init__(self, starts=True):
        self.starts, self.route_region, self.status, self.fix, self.live = starts, None, "已定位", True, False
        self.stop = Mock(side_effect=lambda: setattr(self, "live", False))

    def running(self):
        return self if self.live else None

    def ensure_running(self, timeout=10.):
        self.timeout, self.live = timeout, self.live or self.starts
        return self.running()

    def state(self):
        return SimpleNamespace(fix=self.fix)


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.maps, self.clock, self.child = FakeMaps(), 100., False
        self.enterContext(patch.object(watch, "MapService", self.maps))
        self.enterContext(patch.object(watch, "uses_child_session", lambda: self.child))
        self.hands = []
        self.watch = watch.Watch(clock=lambda: self.clock, now=lambda: datetime(2026, 12, 22, 14, 28, tzinfo=BEIJING),
                                 hand=lambda: self.hands.append(Mock()) or self.hands[-1])

    def later(self, seconds):
        self.clock += seconds
        return self.watch.state()

    def test_on_my_own_desktop(self):
        """以前只认后台桌面，自己玩的人点了只会看到「请先连接原生 PC 子会话」。"""
        self.assertFalse(self.watch.state().on)
        self.assertEqual("", self.watch.start())
        self.assertEqual((True, "14:28", ""), (self.watch.state().on, f"{self.watch.state().since:%H:%M}", self.watch.state().why))
        self.assertEqual(0, self.maps.timeout)                   # 在界面线程里叫的，一秒都不许等
        self.watch.stop()
        self.assertFalse(self.watch.state().on)
        self.maps.stop.assert_called_once_with()

    def test_in_the_back_it_goes_the_old_way(self):
        self.child, self.watch.daily = True, Mock(return_value=(True, "等待识别服务就绪"))
        self.maps.live = True
        self.assertEqual("", self.watch.start())
        self.watch.daily.assert_called_once_with(start=True)
        self.assertTrue(self.watch.state().on)

    def test_back_desktop_is_not_open(self):
        self.child, self.watch.daily = True, Mock(return_value=(False, "请先连接原生 PC 子会话"))
        self.assertEqual("desk", self.watch.start())
        self.assertFalse(self.watch.state().on)

    def test_could_not_start(self):
        self.maps.starts = False
        self.assertEqual("failed", self.watch.start())
        self.assertFalse(self.watch.state().on)

    def test_not_while_a_run_is_flying(self):
        self.maps.route_region = "xysg"
        self.maps.live = True
        self.assertEqual("busy", self.watch.start())
        self.assertFalse(self.watch.state().on)

    def test_starting_twice_changes_nothing(self):
        self.watch.start()
        since = self.watch.state().since
        self.watch._now = lambda: datetime(2026, 12, 22, 15, 0, tzinfo=BEIJING)
        self.assertEqual("", self.watch.start())
        self.assertEqual(since, self.watch.state().since)

    def test_says_so_when_it_cannot_see_the_game(self):
        self.watch.start()
        self.maps.status, self.maps.fix = "抓屏失败", False
        self.assertEqual("", self.watch.state().why)             # 偶尔一帧没截到不算
        self.assertEqual("", self.later(2).why)
        self.assertEqual("blind", self.later(2).why)
        self.maps.status, self.maps.fix = "已定位", True
        self.assertEqual("", self.later(.5).why)

    def test_says_so_when_it_does_not_know_where_you_are(self):
        self.watch.start()
        self.maps.status, self.maps.fix = "小地图不可见", False
        self.watch.state()
        self.assertEqual("", self.later(29).why)                 # 打开菜单看一眼就会这样，先不吵
        self.assertEqual("lost", self.later(2).why)

    def test_locator_gone_means_blind(self):
        self.watch.start()
        self.maps.live = False
        self.watch.state()
        self.assertEqual((True, "blind"), (self.later(4).on, self.watch.state().why))

    def test_turning_it_off_twice(self):
        """关掉以后别人开了定位（地图页、跑图），再关一次不能把人家的关了。"""
        self.watch.start()
        self.watch.stop()
        self.maps.live = True
        self.watch.stop()
        self.maps.stop.assert_called_once_with()

    def test_leaves_the_map_page_alone(self):
        """定位本来就开着，或者地图页正看着：关掉「帮我盯着」不能把地图也关了。"""
        self.maps.live = True
        self.watch.start()
        self.watch.stop()
        self.maps.live = False
        self.watch.start()
        self.watch.in_use = lambda: True
        self.watch.stop()
        self.maps.stop.assert_not_called()

    def test_handing_over_to_a_run_keeps_the_locator(self):
        """开始跑图会先收掉它。定位接着用，不用重新加载地图。"""
        self.watch.start()
        self.watch.stop(handover=True)
        self.assertFalse(self.watch.state().on)
        self.maps.stop.assert_not_called()

    def test_where_you_go_is_painted_while_it_watches(self):
        self.watch.start()
        self.watch.start()
        hand, = self.hands
        hand.start.assert_called_once_with()
        self.watch.stop()
        self.watch.stop()
        hand.stop.assert_called_once_with(wait=False)            # 界面线程里叫的，不等它写盘
        self.watch.start()
        self.watch.stop(handover=True)
        self.hands[1].stop.assert_called_once_with(wait=True)    # 跑图马上要读同一份存档

    def test_nothing_is_painted_when_it_did_not_start(self):
        self.maps.starts = False
        self.watch.start()
        self.assertEqual([], self.hands)

    def test_stopping_when_off_is_nothing(self):
        self.watch.stop()
        self.maps.stop.assert_not_called()

    def test_one_shared_by_everybody(self):
        self.assertIs(watch.shared(), watch.shared())

    def test_only_looks(self):
        """只看不动：源码里连输入模块都不碰。"""
        source = Path(watch.__file__).read_text(encoding="utf-8")
        for word in ("camera", "interaction", "send_key", "AgentClient"):
            self.assertNotIn(word, source)


class HandTests(unittest.TestCase):
    """自己飞过的地方也涂，只涂「可能」。假地形 400 米见方，地面高 100 米；时间、位置都是给的。"""
    START = datetime(2026, 12, 22, 14, 28, tzinfo=BEIJING).timestamp()

    def setUp(self):
        from test_swept import land
        self.land = land()
        self.root = Path(self.enterContext(TemporaryDirectory()))
        cells = {region: swept.Cells.build(region, self.land) for region in ("xysg", "fls")}
        spots = {region: swept.Spots.build(one, [(name, "某只", *self.land.pixel(east, 0.)) for name, east in (("路上", 0.), ("九十八米", 98.))]) for region, one in cells.items()}
        self.enterContext(patch.object(swept, "cells_for", cells.__getitem__))
        self.enterContext(patch.object(swept, "spots_for", spots.__getitem__))
        self.enterContext(patch.object(swept, "ROOT", self.root / "swept"))
        self.addCleanup(swept.set_live, None)
        self.now, self.region, self.keeper, self.seen_at = self.START, "xysg", None, None
        self.at = SimpleNamespace(fix=False, region=None, x=None, y=None, fix_at=None)
        self.enterContext(patch.object(watch, "MapService", SimpleNamespace(running=lambda: SimpleNamespace(state=lambda: self.at))))
        self.enterContext(patch.object(watch.account, "kept", lambda: self.keeper))
        self.hand = self.new()

    def new(self):
        return watch.HandTracker(clock=lambda: self.now)

    def tick(self, east=None, north=0., **more):
        """过半秒看一眼。east 是空的：没认出位置。"""
        self.now += .5
        x, y = self.land.pixel(east, north) if east is not None else (None, None)
        self.at = SimpleNamespace(**{**dict(fix=east is not None, region=self.region if east is not None else None, x=x, y=y, fix_at=self.now if east is not None else None), **more})
        self.hand.tick()

    def stay(self, seconds, *at, **more):
        for _ in range(round(seconds * 2)):
            self.tick(*at, **more)

    def saved(self, region="xysg", day="2026-12-22"):
        return swept.load(day, region)

    def colour(self, east, north=0., book=None):
        from test_swept import state_at
        book = book or swept.live().books["2026-12-22", "xysg"]
        return state_at(book, self.land, east, north)

    def test_a_straight_line_is_painted_but_never_as_certain(self):
        for step in range(40):
            self.tick(-150 + step * 7.5)
        book = swept.live().books["2026-12-22", "xysg"]
        self.assertEqual({swept.MISSED, swept.MAYBE}, set(book.state.ravel().tolist()))
        self.assertEqual([swept.MAYBE] * 3, [self.colour(east) for east in (-150, 0, 140)])
        self.assertEqual(swept.MAYBE, book.seen[0])
        self.assertEqual(swept.MISSED, self.colour(0, 150))

    def test_height_is_guessed_not_taken_as_standing(self):
        """离地多高不知道，照 30 米估：98 米外的不能算。要是当成站在地上，它就算进去了。"""
        self.stay(5, 0.)
        self.assertEqual([swept.MAYBE, swept.MISSED], swept.live().books["2026-12-22", "xysg"].seen.tolist())

    def test_not_knowing_where_you_are_breaks_it(self):
        self.stay(1, 0.)
        self.stay(8)
        self.stay(1, 0.)
        self.assertEqual(swept.MISSED, self.colour(0))

    def test_a_teleport_is_not_joined_up(self):
        self.stay(1, -190., 190.)
        self.stay(1, 190., -190.)
        self.assertEqual([swept.MISSED] * 3, [self.colour(*at) for at in ((-190, 190), (0, 0), (190, -190))])
        self.stay(2, 190., -190.)
        self.assertEqual([swept.MISSED, swept.MAYBE], [self.colour(*at) for at in ((0, 0), (190, -190))])

    def test_the_same_look_twice_is_one_look(self):
        """画面卡住时，定位会把上一眼的位置再给几次。"""
        self.tick(0.)
        self.stay(3, 0., fix_at=self.now)
        self.assertEqual(swept.MISSED, self.colour(0))

    def test_a_place_it_is_not_sure_of_does_not_count(self):
        self.tick(0.)
        self.stay(9, 0., provisional=True)
        self.assertEqual(swept.MISSED, self.colour(0))

    def test_other_maps_are_left_alone(self):
        self.region = "xll"
        self.stay(5, 0.)
        self.assertIsNone(swept.live())

    def test_turned_off_it_is_saved_and_lets_go(self):
        self.stay(5, 0.)
        self.hand.stop()
        self.assertIsNone(swept.live())
        self.assertEqual(swept.MAYBE, self.colour(0, book=self.saved()))
        self.stay(5, 150.)
        self.assertIsNone(swept.live(), "关了就不再记")

    def test_saved_every_half_minute_and_only_when_something_changed(self):
        self.stay(29, 0.)
        self.assertIsNone(self.saved())
        self.stay(2, 0.)
        self.assertEqual(swept.MAYBE, self.colour(0, book=self.saved()))
        with patch.object(swept, "save") as write:
            self.stay(70, 0.)
            write.assert_not_called()

    def run_flies(self, *easts, name="20261222_150000"):
        """自动跑图那本账：离地多高知道，会有「确认」。"""
        run = swept.Tracker(name)
        swept.set_live(run)
        for n, east in enumerate(easts):
            x, y = self.land.pixel(east, 0.)
            for k in range(6):
                run.feed(dict(type="flight", t=n * 60 + k * .5, region="xysg", x=x, y=y, located_fix=True, exact_z=130., exact_sigma=1.))
        return run

    def test_a_run_goes_on_from_what_you_saw(self):
        self.stay(5, -150.)
        self.hand.stop(wait=True)
        self.run_flies(150.).save()
        self.assertEqual([swept.MAYBE, swept.SURE], [self.colour(east, book=self.saved()) for east in (-150, 150)])

    def test_a_run_that_starts_unannounced_is_left_alone(self):
        self.stay(5, -150.)
        run = self.run_flies()
        self.stay(5, 0.)
        self.assertIs(run, swept.live(), "跑图的账还是它的")
        self.assertEqual({}, run.books)
        self.assertEqual(swept.MAYBE, self.colour(-150, book=self.saved()), "自己那本先存好")
        run = self.run_flies(150.)
        run.save()
        swept.set_live(None)
        self.stay(5, 0.)
        self.assertEqual([swept.MAYBE, swept.MAYBE, swept.SURE], [self.colour(east) for east in (-150, 0, 150)], "那一趟收尾了，接着记")

    def test_what_someone_else_saved_meanwhile_is_kept(self):
        self.stay(5, -150.)
        self.run_flies(150.).save()                                # 比如界面从跑图记录补算完存回去的
        swept.set_live(self.hand._tracker)
        self.hand.stop()
        self.assertEqual([swept.MAYBE, swept.SURE], [self.colour(east, book=self.saved()) for east in (-150, 150)])

    def test_cleared_stays_cleared(self):
        self.stay(35, -150.)
        swept.wipe("2026-12-22", "xysg", runs=self.root / "runs")
        self.stay(5, 150.)
        self.hand.stop()
        self.assertEqual([swept.MISSED, swept.MAYBE], [self.colour(east, book=self.saved()) for east in (-150, 150)])

    def test_two_accounts_do_not_mix(self):
        self.stay(5, -150.)
        self.keeper = SimpleNamespace(sure=False, book=SimpleNamespace(now="甲"))
        self.stay(5, 0.)
        self.assertEqual(swept.MISSED, self.colour(40), "说不准是哪个号的时候不记")
        self.hand.leave()                                          # 换号：先存好
        with patch.object(swept, "ROOT", self.root / "乙"):
            self.assertIsNone(swept.live())
            self.keeper.sure = True
            self.stay(5, 150.)
            self.hand.stop()
            self.assertEqual([swept.MISSED, swept.MAYBE], [self.colour(east, book=self.saved()) for east in (-150, 150)])
        self.assertEqual([swept.MAYBE, swept.MISSED], [self.colour(east, book=self.saved()) for east in (-150, 150)])

    def full(self):
        """硬盘满了，写不进去。"""
        return patch.object(swept, "save", side_effect=OSError("硬盘满了"))

    def test_what_could_not_be_saved_is_not_thrown_away(self):
        """换号之前那一下没存成：账还在手上，过一会儿再换时接着存。"""
        self.stay(5, -150.)
        with self.full(), self.assertRaises(OSError):
            self.hand.leave()
        self.assertIsNotNone(swept.live())
        self.hand.leave()
        self.assertIsNone(swept.live())
        self.assertEqual(swept.MAYBE, self.colour(-150, book=self.saved()))

    def test_a_full_disk_does_not_end_it(self):
        """跑图的账来了，要让开的那一下写不进去：不能整条线都停了，也不能往跑图的账里记。腾出地方以后补存，那一趟完了接着涂。"""
        self.stay(5, -150.)
        run = self.run_flies()
        with self.full(), self.assertLogs("src.kibo.watch", "WARNING") as said:
            self.stay(20, 0.)
        self.assertEqual(1, len(said.output), "不要一拍记一句")
        self.assertEqual({}, run.books)
        self.stay(35, 0.)
        self.assertEqual([swept.MAYBE, swept.MISSED], [self.colour(east, book=self.saved()) for east in (-150, 40)])
        swept.set_live(None)
        self.stay(5, 150.)
        self.assertEqual([swept.MAYBE, swept.MAYBE], [self.colour(east) for east in (-150, 150)])

    def test_when_it_is_over_it_lets_go_even_if_it_could_not_save(self):
        """不放手的话，再开「帮我盯着」就登记不上了。"""
        self.stay(5, -150.)
        with self.full(), self.assertLogs("src.kibo.watch", "WARNING"):
            self.hand.stop()
        self.assertIsNone(swept.live())

    def test_ground_that_arrives_halfway_is_used_from_then_on(self):
        """打开软件时地形、刷新点没装上，盯着的时候装好了：先存好，照新的重新开一本，涂过的还在。登记点的个数不一样了也不能停。"""
        cells, new = swept.cells_for, {region: swept.Spots.build(swept.cells_for(region), [(name, "某只", *self.land.pixel(east, 0.)) for name, east in (("新一", -150.), ("新二", 0.), ("新三", 150.))])
                                       for region in ("xysg", "fls")}
        now = [swept.spots_for]

        def spots(region):
            return now[0](region)
        spots.cache_clear = lambda: now.__setitem__(0, new.__getitem__)

        def same(region):
            return cells(region)
        same.cache_clear = lambda: None
        with patch.object(swept, "cells_for", same), patch.object(swept, "spots_for", spots):
            self.stay(5, -150.)
            swept.renew()
            self.assertEqual(2, len(spots("xysg").ids), "手上那本还照旧的记着，这时候换，两边对不上")
            self.stay(5, 0.)
            book = swept.live().books["2026-12-22", "xysg"]
            self.assertEqual([swept.MAYBE, swept.MAYBE, swept.MISSED], book.seen.tolist())
            self.assertEqual([swept.MAYBE, swept.MAYBE], [self.colour(east) for east in (-150, 0)])
            self.hand.stop()
            now[0] = None
            swept.renew()
            self.assertEqual(3, len(spots("xysg").ids), "没有账在记的时候，说换就换")

    def test_a_run_finishes_on_the_ground_it_started_with(self):
        self.run_flies(150.)
        for name in ("cells_for", "spots_for"):
            self.enterContext(patch.object(swept, name, Mock()))
        swept.renew()
        swept.cells_for.cache_clear.assert_not_called()
        swept.set_live(None)
        swept.cells_for.cache_clear.assert_called_once_with()
        swept.spots_for.cache_clear.assert_called_once_with()
        swept.set_live(None)
        swept.cells_for.cache_clear.assert_called_once_with()

    def test_four_in_the_morning_starts_a_new_day(self):
        self.now = datetime(2026, 12, 23, 3, 59, 55, tzinfo=BEIJING).timestamp()
        self.stay(4, -150.)
        self.stay(10, 150.)
        self.hand.stop()
        self.assertEqual([swept.MAYBE, swept.MISSED], [self.colour(east, book=self.saved()) for east in (-150, 150)])
        self.assertEqual([swept.MISSED, swept.MAYBE], [self.colour(east, book=self.saved(day="2026-12-23")) for east in (-150, 150)])

    def test_its_own_thread_ends_when_told(self):
        with patch.object(watch, "BEAT_S", .01), patch.object(swept, "prepare") as ready:
            self.at = SimpleNamespace(fix=True, region="xysg", x=4096., y=4096., fix_at=self.now)
            self.hand.start()
            until = time.monotonic() + 5
            while swept.live() is None and time.monotonic() < until:
                time.sleep(.01)
            self.assertIsNotNone(swept.live())
            self.hand.stop(wait=True)
            self.assertFalse(self.hand._thread.is_alive())
            ready.assert_called_once_with("xysg", "fls")
        self.assertIsNone(swept.live())

    def test_going_wrong_it_stops_quietly(self):
        """涂色坏了不能连累盯着。"""
        with patch.object(watch, "BEAT_S", .01), patch.object(swept, "prepare", side_effect=OSError("读不出来")), self.assertLogs("src.kibo.watch", "ERROR"):
            self.hand.start()
            self.hand._thread.join(5)
        self.assertIsNone(swept.live())


if __name__ == "__main__":
    unittest.main()
