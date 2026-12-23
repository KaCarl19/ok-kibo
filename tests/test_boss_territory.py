"""首领领地记忆（主人 2026-12-21：「绕开首领领地，一般进入首领领地上方会提示」）。"""
import json
import os
import tempfile
import unittest

from src.kibo import boss_territory as bt


class PromptTests(unittest.TestCase):
    def test_prompt_text_is_recognised(self):
        # 旧日志里认出过的原文
        self.assertEqual(bt.prompt_name(["已进入菜鸡的领地", "微粒转化(0/1)"]), "菜鸡")
        self.assertEqual(bt.prompt_name(["编队", "已进入雷雷云的领地"]), "雷雷云")

    def test_other_text_is_not_a_prompt(self):
        self.assertIsNone(bt.prompt_name(["已离开菜鸡的领地"]))
        self.assertIsNone(bt.prompt_name(["领地", "敬请期待", ""]))
        self.assertIsNone(bt.prompt_name([]))


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "boss_territory.json")

    def tearDown(self):
        self.folder.cleanup()

    def test_unknown_boss_uses_the_default_radius(self):
        self.assertEqual(bt.radius(bt.load(self.path), "xysg", (10., 20.)), bt.DEFAULT_M)

    def test_recorded_distance_widens_the_radius_with_margin(self):
        self.assertTrue(bt.record(self.path, "xysg", (10., 20.), 80.))
        table = bt.load(self.path)
        self.assertEqual(bt.radius(table, "xysg", (10., 20.)), 80. + bt.MARGIN_M)
        self.assertEqual(bt.radius(table, "fls", (10., 20.)), bt.DEFAULT_M)

    def test_only_the_largest_distance_is_kept(self):
        bt.record(self.path, "xysg", (10., 20.), 80.)
        self.assertFalse(bt.record(self.path, "xysg", (10., 20.), 50.))
        self.assertTrue(bt.record(self.path, "xysg", (10., 20.), 95.))
        self.assertEqual(bt.radius(bt.load(self.path), "xysg", (10., 20.)), 95. + bt.MARGIN_M)

    def test_small_or_absurd_distances_are_ignored(self):
        self.assertFalse(bt.record(self.path, "xysg", (10., 20.), float("nan")))
        self.assertFalse(bt.record(self.path, "xysg", (10., 20.), bt.MAX_M + 1))
        self.assertFalse(os.path.exists(self.path))

    def test_broken_file_reads_as_empty(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{坏了")
        self.assertEqual(bt.load(self.path), {})
        self.assertTrue(bt.record(self.path, "xysg", (10., 20.), 70.))
        self.assertEqual(json.load(open(self.path, encoding="utf-8")), {"xysg": {"10,20": 70.0}})


if __name__ == "__main__":
    unittest.main()
