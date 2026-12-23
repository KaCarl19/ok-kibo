"""跑图时怎么知道进了首领战：只认画面顶部那条红血条。读法在 src/kibo/battle/hud.py。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np

from src.kibo.battle import hud
from src.tasks.KiboRouteTask import KiboRouteTask
from tests.test_battle_hud import Screen


def small(screen):
    """跑图时存的小图。"""
    return cv2.resize(screen.img, (640, 360), interpolation=cv2.INTER_AREA)


class BossBarTest(unittest.TestCase):
    def test_a_boss_bar_is_seen_big_and_small(self):
        for life in (100, 60, 12):
            screen = Screen().menu(battle=True).team().boss(hp=life)
            for frame in (screen.img, small(screen)):
                with self.subTest(life=life, width=frame.shape[1]):
                    self.assertTrue(hud.boss_bar(frame))
                    self.assertTrue(KiboRouteTask._boss_bar(frame))

    def test_red_leaves_and_an_empty_screen_are_not_a_boss(self):
        """以前只看那一带红不红，飞过红叶林就当成打起来了，掉头跑开。"""
        screen = Screen().menu().team()
        self.assertFalse(hud.boss_bar(screen.img))
        screen.img[80:128, 540:1340] = (60, 70, 220)
        for frame in (screen.img, small(screen), np.full((360, 640, 3), 200, np.uint8), np.zeros((360, 640, 3), np.uint8), None, np.zeros((0, 0, 3), np.uint8)):
            self.assertFalse(hud.boss_bar(frame))

    def test_a_name_tag_near_the_top_is_not_a_boss(self):
        """路过的野生奇波头顶写着「Lv.12」，飞低时会跑到画面顶上。跑图日志里 49 次「进入首领战」，前后的画面一次都没有血条。"""
        task = SimpleNamespace(frame=Screen().menu().team().img, ocr=Mock(return_value=[SimpleNamespace(name="Lv.12 奇波", x=800, y=60, width=200, height=30)]))
        task._boss_bar = KiboRouteTask._boss_bar
        self.assertFalse(KiboRouteTask._in_combat(task))
        self.assertEqual((False, None), KiboRouteTask._combat_scan(task))


if __name__ == "__main__":
    unittest.main()
