import unittest
from types import SimpleNamespace
from unittest.mock import Mock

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
        task = self.make_owner(["退出骑乘T", "骑乘T唤回奇波Z", "骑乘T唤回奇波Z", "唤回奇波Z",
                                "召出奇波Z", "退出骑乘T"])
        task._owner_recall_kibo()
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t", "z", "t"])

    def test_owner_replay_no_kibo_just_remounts(self):
        task = self.make_owner(["退出骑乘T", "骑乘T召出奇波Z", "骑乘T召出奇波Z", "退出骑乘T"])
        task._owner_recall_kibo()
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t", "t"])

    def test_owner_replay_cannot_dismount_does_nothing_more(self):
        task = self.make_owner(["退出骑乘T", "退出骑乘T"])
        task._owner_recall_kibo()
        self.assertEqual([c.args[0] for c in task._tap.call_args_list], ["t"])


if __name__ == "__main__":
    unittest.main()
