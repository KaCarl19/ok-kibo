"""「让软件规划」在任务里：一趟只排一次、过了 4 点重排、没得飞的怎么说。不连接游戏，不排真路线。"""
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import route_optimizer, sweep_plan
from src.tasks.KiboRouteTask import LEFT_ONLY, KiboRouteTask

USUAL = [Path(f"full-fls-{k:02d}.json") for k in range(1, 9)]


class LeftRun(unittest.TestCase):
    def setUp(self):
        self.run, self.said, self.day = NS(planned=("xysg", "fls")), [], "2026-12-30"
        self.task = NS(config={LEFT_ONLY: True}, _run_summary=self.run, log_info=lambda text, notify=False: self.said.append((text, notify)))
        self.exact, self.plans = True, []
        self.enterContext(patch.object(KiboRouteTask, "_will_fly_exact", lambda task, region: self.exact))
        self.enterContext(patch.object(KiboRouteTask, "_game_day", staticmethod(lambda: self.day)))
        self.enterContext(patch.object(route_optimizer, "choose", lambda *a: list(USUAL)))
        self.enterContext(patch.object(sweep_plan, "wanted", lambda: False))
        self.left = self.enterContext(patch.object(sweep_plan, "left_files", side_effect=self.plan))

    def plan(self, region, clearance, minutes, log, about):
        files, about.ids, about.unseen, about.late = self.plans.pop(0)
        return files

    def files(self, region="fls"):
        return KiboRouteTask._full_segments(self.task, region)

    def test_planned_once_a_run(self):
        self.plans = [([Path("left-1.json")], {"甲"}, 1, 0)]
        self.assertEqual(([Path("left-1.json")],) * 2, (self.files(), self.files()))
        self.assertEqual({"甲"}, KiboRouteTask._to_see(self.task, "fls").ids)
        self.task.config[LEFT_ONLY] = False
        self.assertIsNone(KiboRouteTask._to_see(self.task, "fls"))

    def test_says_so_when_it_flies_the_usual_route(self):
        """一张图都没排成，飞的是默认路线：首页、记录都得照整张图的说。有一张排成了就不算；没得飞的也是排成了。"""
        for plans, want in (([(None, set(), 0, 0)] * 2, True), ([(None, set(), 0, 0), ([], set(), 0, 0)], False)):
            self.plans, self.task._full_sets = list(plans), None
            for region in ("xysg", "fls"):
                self.files(region)
            self.assertIs(want, all(KiboRouteTask._to_see(self.task, region) is None for region in ("xysg", "fls")))

    def test_a_plan_that_failed_is_not_tried_again(self):
        """段数开跑时数好了。再问一回排成了，飞的就和数的对不上，最后一段会出错停下。"""
        self.plans = [(None, set(), 0, 0), ([Path("left-1.json")], {"甲"}, 1, 0)]
        self.assertEqual((USUAL, USUAL), (self.files(), self.files()))
        self.assertIsNone(KiboRouteTask._to_see(self.task, "fls"), "飞的是默认路线，补漏照整张图")
        self.assertEqual([True], [notify for _text, notify in self.said])

    def test_no_terrain_is_said_once(self):
        self.exact = False
        self.assertEqual((USUAL, USUAL), (self.files(), self.files()))
        self.left.assert_not_called()
        self.assertEqual(1, len(self.said))
        self.assertIn("飞默认路线", self.said[0][0])

    def test_planned_again_after_four(self):
        """飞第一张图的时候过了凌晨 4 点：第二张昨天都看过，今天又是新的一批。"""
        self.plans = [([], set(), 0, 0), ([Path("left-2.json")], {"甲"}, 1, 0)]
        self.assertEqual([], self.files())
        KiboRouteTask._new_day(self.task, "fls")
        self.assertEqual([], self.files(), "还是同一天，不重排")
        self.day = "2026-12-31"
        KiboRouteTask._new_day(self.task, "fls")
        self.assertEqual([Path("left-2.json")], self.files())

    def test_what_is_said_when_nothing_can_be_flown(self):
        for unseen, late, want in ((0, 0, "弗利斯城邦今天都看过了，没有要补的"),
                                   (11, 0, "弗利斯城邦还有 11 处没看过，这一趟去不了：11 处在山洞里、首领旁边，从天上看不到"),
                                   (5, 2, "弗利斯城邦还有 5 处没看过，这一趟去不了：3 处在山洞里、首领旁边，从天上看不到，2 处这点时间来不及去")):
            with self.subTest(want):
                self.said.clear()
                self.task._full_sets, self.run.planned = None, ("xysg", "fls")
                self.plans = [([], set(), unseen, late)]
                self.files()
                KiboRouteTask._nothing_left(self.task, "fls")
                self.assertEqual([(want, True)], self.said)
                self.assertEqual(("xysg",), self.run.planned, "不算没跑成")


if __name__ == "__main__":
    unittest.main()
