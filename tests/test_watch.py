"""「帮我盯着」：只看画面。开得起来、关得掉，看不到游戏时说实话，跑图时不另外开。"""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.kibo import watch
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
        self.watch = watch.Watch(clock=lambda: self.clock, now=lambda: datetime(2026, 12, 22, 14, 28, tzinfo=BEIJING))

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


if __name__ == "__main__":
    unittest.main()
