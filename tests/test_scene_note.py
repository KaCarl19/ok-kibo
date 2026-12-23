"""新旧两套认屏幕并排记日志：只看不动，出错也不影响开游戏。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.tasks.KiboRouteTask import KiboRouteTask

SHAPE = (1080, 1920, 3)


def box(name, x=900, y=900):
    return SimpleNamespace(name=name, x=x, y=y, width=100, height=30)


class NoteTests(unittest.TestCase):
    def setUp(self):
        self.task = SimpleNamespace(log_info=Mock(), logger=Mock(), _game_lang="zh-CN")

    def note(self, old, *boxes, circle=False):
        KiboRouteTask._note_scene(self.task, boxes, SHAPE, circle, old)

    def test_each_change_is_written_once(self):
        for _ in range(3):
            self.note("点击", box("开始旅程", y=950))
        self.assertEqual(1, self.task.log_info.call_count)
        text = self.task.log_info.call_args.args[0]
        self.assertIn("旧判断「点击」", text)
        self.assertIn("标题页", text)
        self.note("等待")
        self.assertEqual(2, self.task.log_info.call_count)

    def test_failure_does_not_stop_the_start(self):
        with patch("src.kibo.channel.pages.recognise", side_effect=ValueError("坏了")):
            self.note("等待", box("加载中"))
        self.task.logger.warning.assert_called_once()
        self.task.log_info.assert_not_called()


if __name__ == "__main__":
    unittest.main()
