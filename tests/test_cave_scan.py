"""整图跑完以后进山洞看：真的飞进去看一遍，没飞成的照旧传送到首领旁边看。不碰游戏。"""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from src.kibo import teleport
from src.kibo.route import Route, Waypoint
from src.kibo.run_summary import RunSummary
from src.tasks import cave_hands
from src.tasks.KiboRouteTask import KiboRouteTask


class ScanTests(unittest.TestCase):
    def go(self, why):
        port = teleport.BOSS_PORTS["xysg"][4]
        me = NS(_run_summary=RunSummary(), _boss_looks={port}, _coverage_break=Mock(), _reset_wall=Mock(), log_info=Mock(), _boss_seen={}, _cave_swept=set())
        me._verify_backfill_screen, me._look_from_boss = Mock(), Mock()
        nav = NS(on_skip=None, flight=NS(target=0.), touch_probe=None, floor_follow=True, exact_source=lambda region: NS(data=NS(version="35614636")))
        with patch.object(cave_hands, "sweep", side_effect=lambda *a: a[0]._cave_swept.add(a[4].name) or why) as sweep, patch.object(KiboRouteTask, "_stand"):
            got = KiboRouteTask._backfill_point(me, nav, Route("补飞", "xysg", [Waypoint(*port.land)]), Mock(), Mock(), terrain=True)
        return got, sweep.call_count, me._look_from_boss.call_count, me

    def test_flown_through_needs_no_look_beside_the_boss(self):
        got, flown, looked, me = self.go("")
        self.assertEqual(((True, "已到达"), 1, 0), (got, flown, looked))
        self.assertEqual([(True, "已到达")], list(me._boss_seen.values()))

    def test_not_flown_through_looks_beside_the_boss(self):
        got, flown, looked, me = self.go("洞里有东西挡着，过不去")
        self.assertEqual(((True, "已到达"), 1, 1, True), (got, flown, looked, me._backfill_relocate))

    def test_a_fight_inside_does_not_go_back(self):
        got, flown, looked, me = self.go(cave_hands.FOUGHT)
        self.assertEqual(((False, cave_hands.FOUGHT), 0), (got, looked))
        self.assertEqual([(False, cave_hands.FOUGHT)], list(me._boss_seen.values()))


if __name__ == "__main__":
    unittest.main()
