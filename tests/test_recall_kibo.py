import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.tasks import KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask


class RecallKiboTest(unittest.TestCase):
    def make(self, texts):
        task = Mock()
        task._kibo_summoned = KiboRouteTask._kibo_summoned.__get__(task)
        task._recall_kibo = KiboRouteTask._recall_kibo.__get__(task)
        task.ocr = Mock(side_effect=[[SimpleNamespace(name=t)] for t in texts])
        return task

    def test_recalls_when_summoned(self):
        task = self.make(["唤回奇波Z", "动作表情U"])
        task._recall_kibo()
        task._tap.assert_called_once_with("z", 0.08)

    def test_no_key_when_not_summoned(self):
        task = self.make(["动作表情U"])
        task._recall_kibo()
        task._tap.assert_not_called()

    def test_gives_up_after_two_tries(self):
        task = self.make(["唤回奇波"] * 3)
        task._recall_kibo()
        self.assertEqual(task._tap.call_count, 2)

    def make_owner(self, texts):
        task = self.make(texts)
        task._hint_text = KiboRouteTask._hint_text.__get__(task)
        task._owner_recall_kibo = KiboRouteTask._owner_recall_kibo.__get__(task)
        return task

    def test_owner_replay_dismounts_recalls_and_remounts(self):
        # 骑着 → T 下来 → 看到唤回 → Z → 确认已召回 → T 骑回 → 确认骑上
        task = self.make_owner(["退出骑乘T", "骑乘T唤回奇波Z", "骑乘T唤回奇波Z", "召出奇波Z", "退出骑乘T"])
        task._owner_recall_kibo()
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t", "z", "t"])

    def test_owner_replay_no_kibo_just_remounts(self):
        task = self.make_owner(["退出骑乘T", "骑乘T召出奇波Z", "骑乘T召出奇波Z", "退出骑乘T"])
        task._owner_recall_kibo()
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t", "t"])

    def test_once_it_is_away_later_teleports_do_not_check_again(self):
        """59 趟、335 次检查里，没有一趟要按第二次 Z；每查一次上下坐骑要花 6 到 12 秒。"""
        for texts, keys in ((["退出骑乘T", "骑乘T唤回奇波Z", "骑乘T唤回奇波Z", "召出奇波Z", "退出骑乘T"], ["t", "z", "t"]),
                            (["退出骑乘T", "骑乘T召出奇波Z", "骑乘T召出奇波Z", "退出骑乘T"], ["t", "t"])):
            task = self.make_owner([*texts, *["退出骑乘T"] * 9])
            task._kibo_away = False
            task._owner_recall_kibo()
            self.assertEqual(keys, [c.args[0] for c in task._tap.call_args_list])
            task._owner_recall_kibo()
            self.assertEqual(len(keys), task._tap.call_count)
            task._owner_recall_kibo(force=True)                 # 落地认不出位置：可能就是它挡着，再查一次
            self.assertGreater(task._tap.call_count, len(keys))

    def test_not_sure_it_is_away_checks_again_next_time(self):
        task = self.make_owner(["退出骑乘T", "退出骑乘T", "退出骑乘T", "退出骑乘T"])      # 下不来，没看成
        task._kibo_away = False
        task._owner_recall_kibo()
        task._owner_recall_kibo()
        self.assertEqual(2, task._tap.call_count)

    def test_owner_replay_cannot_dismount_does_nothing_more(self):
        task = self.make_owner(["退出骑乘T", "退出骑乘T"])
        task._owner_recall_kibo()
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t"])

    def stand(self, still, mounted=False, pending=False, flight=True, texts=("退出骑乘T", "骑乘T召出奇波Z", "骑乘T召出奇波Z", "退出骑乘T")):
        """从头到尾走一遍：画面停住多少秒由 still(看了几眼) 给。返回 (按了哪些键、登记落地排在第几下, 任务)。"""
        task, looks = self.make_owner(list(texts)), []
        task._flight = SimpleNamespace(teleport_pending=pending) if flight else None
        fix = SimpleNamespace(mounted=mounted, located=True)
        task._state, order = Mock(return_value=fix), []
        task._tap.side_effect = lambda key, *a: order.append(key)
        task._mark_teleport_ground.side_effect = lambda sample: order.append(sample)

        class Scene:
            def feed(self, frame, now):
                looks.append(now)
                return still(len(looks))
        with patch("src.kibo.still_watch.StillWatch", Scene):
            task._owner_recall_kibo()
        return ["落地" if step is fix else step for step in order], looks

    def test_standing_on_the_ground_before_getting_back_on_gives_the_height(self):
        """没传送、骑着就开跑：下来再上去的这一下，人已经站在地上，高度从脚下定，不用再垂直降十几秒。"""
        order, looks = self.stand(lambda n: .1 * n)
        self.assertEqual(["t", "落地", "t"], order)
        self.assertEqual(4, len(looks))

    def test_still_falling_is_not_standing(self):
        """还在往下掉就骑回去了：不知道有多高，照旧由后面垂直降下去定。等也有个头。"""
        clock = iter(range(10 ** 6))
        with patch.object(module.time, "monotonic", lambda: next(clock) * .05):
            order, looks = self.stand(lambda n: 0.)
        self.assertEqual(["t", "t"], order)
        self.assertGreater(len(looks), 3)

    def test_not_sure_he_is_off_the_mount(self):
        for mounted in (True, None):
            with self.subTest(mounted=mounted):
                clock = iter(range(10 ** 6))
                with patch.object(module.time, "monotonic", lambda: next(clock) * .05):
                    self.assertEqual(["t", "t"], self.stand(lambda n: 1., mounted=mounted)[0])

    def test_after_a_teleport_the_height_is_already_settled(self):
        for more in (dict(pending=True), dict(flight=False)):
            with self.subTest(more):
                order, looks = self.stand(lambda n: 1., **more)
                self.assertEqual((["t", "t"], []), (order, looks))


if __name__ == "__main__":
    unittest.main()
