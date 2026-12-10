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


if __name__ == "__main__":
    unittest.main()
