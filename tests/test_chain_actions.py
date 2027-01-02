"""挂机单子借用的那几个开始：只跑写着的图、停在半路从那一段接、另外借的设置还得回去、不算他亲手点的、数秒时反悔。"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch
import unittest

from src.kibo import kicked
from src.ui import actions
from src.ui.ui_state import Button
from tests.test_ui_actions import Running

ALSO = {actions.ON_FOUND: "记录并继续", actions.EGGS_AFTER: False}


class Starts(Running):
    def setUp(self):
        super().setUp()
        self.task.config |= {actions.ON_FOUND: "记录并停止", actions.EGGS_AFTER: True, actions.SOURCE: "回放我的录制"}
        self.mine, self.his = dict(self.task.config), []
        self.start_task.side_effect = lambda task, parent: (self.his.append(not kicked._not_him), self.launch(task, parent))

    def test_restore_borrows_no_permission_to_farm(self):
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)), patch("src.kibo.pause_notice.blocked", side_effect=lambda *jobs: "farm" in jobs):
            with actions.lending(ALSO, auto=True, restore=True):
                self.assertEqual("", actions._start(None, 1, {actions.SOURCE: actions.HUNT}))
            self.assertTrue(self.task.guard_restore)
            self.assertFalse(actions._run.restore)

    def test_only_the_map_on_the_list_from_the_start(self):
        with actions.lending(ALSO, auto=True):
            self.assertEqual("", actions.fly_maps("弗利斯城邦"))
        self.assertEqual(("整图全覆盖", "弗利斯城邦", 1, "记录并继续", False), tuple(self.used[key] for key in (actions.SOURCE, actions.MAP, actions.FIRST, actions.ON_FOUND, actions.EGGS_AFTER)))
        self.assertEqual((), self.order)

    def test_the_ticket_goes_with_it(self):
        """整张单子点过用卡的头：凭证交给这一趟；没开始成的当场收回，不留给下一趟。"""
        from src.kibo import capture_plan
        seen = []
        start = self.start_task.side_effect
        self.start_task.side_effect = lambda task, parent: (seen.append(task.cards), start(task, parent))
        actions.fly_maps("弗利斯城邦", ticket="凭证")
        self.assertEqual(["凭证"], seen)
        with patch.object(capture_plan, "withdraw") as back:
            self.assertTrue(actions.fly_maps("弗利斯城邦", ticket="第二张"), "刚开始过，这一下不算")
        back.assert_called_once_with("第二张")

    def test_goes_on_from_the_part_it_stood_on(self):
        actions.fly_maps("两图都跑", ("fls", "xysg"), 4)
        self.assertEqual(("两图都跑", 4, ("fls", "xysg")), (self.used[actions.MAP], self.used[actions.FIRST], self.order))

    def test_only_one_left(self):
        actions.fly_maps("两图都跑", ("fls",), 4)
        self.assertEqual(("弗利斯城邦", 4, ()), (self.used[actions.MAP], self.used[actions.FIRST], self.order))

    def test_everything_lent_comes_back(self):
        with actions.lending(ALSO, auto=True):
            actions.fly_maps("新芽山谷")
        self.task.enabled = False
        self.step(1)
        for key in (actions.SOURCE, actions.MAP, actions.ON_FOUND, actions.EGGS_AFTER):
            self.assertEqual(self.mine[key], self.task.config[key], key)

    def test_the_next_one_he_starts_himself_is_plain(self):
        with actions.lending(ALSO, auto=True):
            pass
        actions.start_run(asked=True)
        self.assertEqual(("记录并停止", True), (self.used[actions.ON_FOUND], self.his[-1]))

    def test_starting_by_itself_does_not_count_as_his_press(self):
        """号被顶下线以后，放行的只能是他亲手点的开始（kicked.go_on）。用自己的桌面要数 5 秒才真开始，那时候也得记着。"""
        for back in (True, False):
            for auto in (True, False):
                with self.subTest(back=back, auto=auto):
                    self.back, self.task.enabled = back, False
                    self.now += 10
                    with actions.lending({}, auto):
                        self.assertEqual("", actions.fly_maps("新芽山谷"))
                    if not back:
                        self.step(actions.COUNT_S + 1)
                    self.assertEqual(not auto, self.his[-1])
        self.assertFalse(kicked._not_him)

    def test_backing_out_of_the_count(self):
        self.back = False
        self.assertIsNone(actions.backed_out())
        actions.fly_maps("新芽山谷")
        self.now += 2
        actions.press(Button("算了", "cancel_count"))
        self.assertEqual((self.now, None), (actions.backed_out(), actions.stopped_at()), "不能记成停止：暂停着、数秒接着跑时反悔，那一趟还在")
        self.start_task.assert_not_called()

    def test_who_stopped_it(self):
        with patch("ok.og.executor", None, create=True):
            actions.stop_all()
        self.assertFalse(actions.nobody())
        actions.nobody_came()
        self.assertTrue(actions.nobody())
        with patch("ok.og.executor", None, create=True):
            actions.stop_all()
        self.assertFalse(actions.nobody(), "后来他自己又按了一次")


if __name__ == "__main__":
    unittest.main()
