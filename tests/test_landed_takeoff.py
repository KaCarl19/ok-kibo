import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from src.tasks.KiboRouteTask import KiboRouteTask


class LandedTakeoffTest(unittest.TestCase):
    def make(self, texts):
        task = Mock()
        task._landed_check = 0
        task._landed_tries = 0
        task._holding = False
        task._mounted.return_value = True
        task._flight = SimpleNamespace(grounded=0, height=40., level=3., last_anchor=1)
        task._landed = KiboRouteTask._landed.__get__(task)
        task._takeoff_if_landed = KiboRouteTask._takeoff_if_landed.__get__(task)
        task.ocr = Mock(side_effect=[[SimpleNamespace(name=t)] for t in texts])
        return task

    def test_double_space_when_landed(self):
        task = self.make(["双击空格起飞", "下降"])
        self.assertTrue(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10))
        self.assertEqual([c.args[0] for c in task.send_key.call_args_list], ["space", "space"])
        self.assertAlmostEqual(task._flight.height, 1.2 * 8.)  # 双击起飞跃起高度

    def test_no_action_in_air(self):
        task = self.make(["唤回奇波Z"])
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10))
        task.send_key.assert_not_called()
        self.assertEqual(task._flight.height, 40.)

    def test_dismount_and_long_press_after_two_failed_double_taps(self):
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        task.config = {"长按空格时长(秒)": 1.2}
        for attempt in range(3):
            task._landed_check = 0
            self.assertEqual(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10), attempt == 2)
            self.assertEqual(task._flight.grounded, int(attempt == 2))
        task._hold_forward.assert_called_with(False)
        self.assertEqual([c.args for c in task._tap.call_args_list], [("t", 0.08), ("s", 1.0), ("space", 1.5)])
        self.assertEqual(task.send_key.call_count, 4)

    def test_takeoff_holds_position_and_rejects_reentry(self):
        task = self.make(["双击空格起飞", "下降"])
        task._holding = True
        sample = SimpleNamespace(mounted=True)
        task.sleep.side_effect = lambda _: self.assertFalse(task._takeoff_if_landed(sample))
        task._level_camera.side_effect = lambda: task._hold_forward.assert_called_with(False)
        self.assertTrue(task._takeoff_if_landed(sample))
        task._hold_forward.assert_called_with(True)
        self.assertEqual(task._flight.grounded, 1)

    def test_throttled_and_needs_mount(self):
        task = self.make(["双击空格起飞"] * 5 + ["下降"])
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=False), now=10))
        task._takeoff_if_landed(SimpleNamespace(mounted=True), now=10)
        self.assertFalse(task._takeoff_if_landed(SimpleNamespace(mounted=True), now=11))
        self.assertEqual(task.ocr.call_count, 2)


if __name__ == "__main__":
    unittest.main()
