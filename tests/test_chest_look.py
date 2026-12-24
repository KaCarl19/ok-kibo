"""认每天刷新的宝箱：画一张假的低头画面（草地、光圈、箱子、翅膀），看认不认得出、该不该说没有。实拍的只在本机，不进仓库。"""
import math
import unittest

import cv2
import numpy as np

from src.kibo import chest_look
from src.kibo.look_down import BEHIND_M, FOCAL, PITCH, project

GRASS, WING, RING, BOX = (45, 120, 80), (245, 235, 205), (250, 190, 225), (150, 85, 55)       # BGR


def ground(seed=1, color=GRASS):
    noise = np.random.default_rng(seed).normal(0, 9, (270, 480, 3))
    return np.clip(cv2.resize(noise, (1920, 1080)) + color, 0, 255).astype(np.uint8)


def chest(image, right, ahead, below):
    """照真的样子画：直径两米出头的光圈一道一道的，中间一只深蓝箱子。"""
    u, v = project(right, ahead, below)
    deep = BEHIND_M + below * math.sin(PITCH) + ahead * math.cos(PITCH)
    x, y, r = 960 + u * 1080, 540 + v * 1080, FOCAL * chest_look.WIDE_M / deep * 540
    for k, share in enumerate((1., .93, .86)):
        cv2.ellipse(image, (round(x + k), round(y - k)), (round(r * share), round(r * share * .96)), 20 * k, 0, 360, RING, max(1, round(r * .05)), cv2.LINE_AA)
    cv2.ellipse(image, (round(x), round(y)), (round(r * .52), round(r * .40)), 60, 0, 360, (60, 200, 235), -1, cv2.LINE_AA)
    cv2.ellipse(image, (round(x), round(y)), (round(r * .47), round(r * .36)), 60, 0, 360, BOX, -1, cv2.LINE_AA)
    return image


def judge(image, right=0., ahead=0., below=15., sigma=1.5, body=None):
    return chest_look.judge(chest_look.rings(image, body), right, ahead, below, sigma)


class LookTests(unittest.TestCase):
    def test_sees_it_from_any_height_and_says_how_far(self):
        for below in (5., 8., 12., 17., 21.):
            says, ring = judge(chest(ground(), .5, -.4, below), below=below)
            self.assertEqual("有", says, below)
            self.assertLess(abs(chest_look.depth(ring) - below), .16 * below + .6, below)

    def test_a_wrong_ledger_is_put_right_by_the_ring(self):
        """账上说 12 米，其实 21 米：照样认得出，还说得出真有多高。"""
        says, ring = judge(chest(ground(), 0, 0, 21.), below=12., sigma=5.)
        self.assertEqual("有", says)
        self.assertGreater(chest_look.depth(ring), 17.)

    def test_works_at_night_and_on_stone(self):
        self.assertEqual("有", judge(chest(ground(color=(50, 55, 45)), 0, 0, 17.), below=17.)[0])
        self.assertEqual("有", judge(chest(ground(color=(120, 120, 115)), 0, 0, 17.), below=17.)[0])

    def test_bare_ground_is_empty_even_at_night(self):
        for color in (GRASS, (40, 45, 35), (120, 170, 200)):
            self.assertEqual(("没有", None), judge(ground(color=color)), color)

    def test_under_a_wing_nobody_knows(self):
        """整个盖住、盖掉一半，都不能说没有。"""
        u, v = project(0, 0, 15.)
        x, y = round(960 + u * 1080), round(540 + v * 1080)
        for left in (x - 200, x):
            image = ground()
            cv2.rectangle(image, (left, y - 250), (left + 400, y + 250), WING, -1)
            self.assertEqual("没看清", judge(image)[0], left)

    def test_from_the_front_ground_that_is_white_or_black_all_over_is_still_ground(self):
        """从蝴蝶正面看，身子下面没有翅膀：整片晒得发白的石板、夜里发黑的草，都是地，看不见宝箱就是没有。别的方向照旧不敢说。"""
        for color in ((250, 240, 215), (30, 38, 26)):
            image = ground()
            cv2.rectangle(image, (500, 540), (1420, 1080), color, -1)
            for body in (180., -170., 165.):
                self.assertEqual("没有", judge(image, body=body)[0], (color, body))
            for body in (None, 0., 90., -60.):
                self.assertEqual("没看清", judge(image, body=body)[0], (color, body))
            self.assertEqual("有", judge(chest(image, 0, 0, 15.), body=180.)[0], color)

    def test_from_the_front_something_over_the_spot_still_hides_it(self):
        """翅膀盖不到，树叶、自己的奇波盖得到：宝箱上头一团比四周黑、比四周白的，不能说没有。箱子真在底下也一样。"""
        u, v = project(0, 0, 15.)
        x, y, r = round(960 + u * 1080), round(540 + v * 1080), FOCAL * chest_look.WIDE_M / (BEHIND_M + 15.) * 540
        for floor, blobs in ((GRASS, ((18, 18, 18), (22, 48, 26), (245, 245, 245), (245, 235, 205))), ((30, 38, 26), ((10, 12, 8), (245, 245, 245), (245, 235, 205))),
                             ((250, 240, 215), ((18, 18, 18), (22, 48, 26)))):
            for blob in blobs:
                for wide in (1.1, 1.6):
                    for image in (ground(color=floor), chest(ground(color=floor), 0, 0, 15.)):
                        leaves, dice = np.zeros(image.shape[:2], np.uint8), np.random.default_rng(3)
                        for turn, far, size in zip(dice.uniform(0, 6.3, 160), dice.uniform(0, 1, 160) ** .5, dice.uniform(.2, .4, 160)):        # 一片一片叠起来的，边上不齐
                            cv2.ellipse(leaves, (round(x + far * r * wide * math.cos(turn)), round(y + far * r * wide * math.sin(turn))), (round(size * r), round(size * r * .5)), math.degrees(turn), 0, 360, 255, -1)
                        image[leaves > 0] = blob
                        self.assertNotEqual("没有", judge(image, body=180.)[0], (floor, blob, wide))

    def test_a_wing_beside_the_open_part_still_covers(self):
        """偏开正面 40 度，一边的翅膀压下来：盖着的那一边不能说没有。"""
        u, v = project(3., 0, 15.)
        image = ground()
        cv2.rectangle(image, (round(960 + u * 1080) - 130, 560), (1500, 1000), WING, -1)
        self.assertEqual("没看清", judge(image, right=3., body=-140.)[0])

    def test_a_height_that_is_off_by_dozens_of_metres(self):
        """2026-12-24 实机（100905）：碰到树顶当成碰到地面，账差了三十多米。画面上好好一圈光、正中是箱子，照它的大小改账。"""
        for below, told in ((34., 5.), (30., 12.), (8., 32.)):
            says, ring = judge(chest(ground(), 0, 0, below), below=told, body=180.)
            self.assertEqual("有", says, (below, told))
            self.assertLess(abs(chest_look.depth(ring) - below), .2 * below, (below, told))

    def test_something_like_a_ring_only_matters_at_the_right_size(self):
        """只是像光圈的：大小对得上的拦着不说没有，差得远的不拦。"""
        for below, says in ((15., "没看清"), (8., "没有")):
            seen = chest_look.rings(ground(), 180.)
            u, v = project(0, 0, below)
            like = chest_look.Ring(u, v, FOCAL * chest_look.WIDE_M / (BEHIND_M + below * math.sin(PITCH)), .5)
            again = chest_look.Rings((like,))
            again.bare, again.purple = seen.bare, seen.purple
            self.assertEqual(says, chest_look.judge(again, 0, 0, 15., 1.5)[0], below)

    def test_a_ring_over_the_buttons_does_not_overrule_the_height(self):
        """2026-12-24 照片（101101，空地）：蓝花加「G」键的图标凑出一个亮八成的整圈，大小和账上差得远。"""
        bare = chest_look.rings(ground(), 180.)
        for at, says in (((.21, .46), False), ((.05, .35), True)):
            self.assertEqual(says, chest_look.clear(*at))
            ring = chest_look.Ring(*at, FOCAL * chest_look.WIDE_M / (BEHIND_M + 26. * math.sin(PITCH)), .81)
            seen = chest_look.Rings((ring,))
            seen.bare, seen.purple = bare.bare, bare.purple
            right, ahead = chest_look.offset(*at, chest_look.depth(ring))
            self.assertEqual(says, chest_look.judge(seen, right, ahead + 1., 12., 1.5)[0] == "有", at)

    def test_half_a_ring_does_not_overrule_the_height(self):
        """只剩一半的圈、没有箱子的圈，和账上差得远的不信。"""
        image = chest(ground(), 0, 0, 34.)
        u, v = project(0, 0, 34.)
        cv2.rectangle(image, (0, 0), (1920, round(540 + v * 1080)), GRASS, -1)
        self.assertNotEqual("有", judge(image, below=12., body=180.)[0])

    def test_the_wrong_place_is_not_ours(self):
        """远处另一只：不当成这一处的，也不挡着说没有。"""
        self.assertNotEqual("有", judge(chest(ground(), 6., 0, 15.))[0])

    def test_flowers_and_blue_rocks_are_not_chests(self):
        image, dice = ground(), np.random.default_rng(5)
        for x, y in zip(dice.integers(600, 1300, 90), dice.integers(500, 1000, 90)):
            cv2.circle(image, (int(x), int(y)), 6, (230, 120, 150), -1)
        cv2.circle(image, (980, 800), 40, BOX, -1)
        self.assertNotEqual("有", judge(image)[0])

    def test_places_under_the_buttons(self):
        self.assertTrue(chest_look.clear(*project(0, 0, 15.)))
        self.assertFalse(chest_look.clear(.18, .25), "体力条")
        self.assertFalse(chest_look.clear(-.8, -.4), "小地图")


class WordTests(unittest.TestCase):
    def test_only_the_silver_one(self):
        for rows, says in ((["银质宝箱", "灌木"], "box"), (["灌木", "银质宝箱"], "other"), (["开启宝箱"], "other"), (["木质宝箱"], "other"), (["铁质宝箱"], "other"),
                           (["金质宝箱"], "other"), (["领取奖励"], "other"), ([], ""), ([" "], ""), (None, "")):
            self.assertEqual(says, chest_look.named(rows), rows)

    def test_what_comes_out_of_a_box(self):
        for rows, before, says in ((["尤尼 x200"], (), True), (["火元素微粒x1", "暗元素微粒×1"], (), True), (["灌木 x1", "薄荷 x2"], (), False),
                                   (["甲 x1", "乙 x1", "丙 x3"], (), True), (["尤尼 x200"], ["尤尼 x200"], False), (["尤尼"], (), False), ([], (), False), (None, (), False)):
            self.assertEqual(says, chest_look.loot(rows, before), rows)

    def test_anything_that_costs(self):
        self.assertTrue(chest_look.costs(["是否消耗", "60"]))
        self.assertTrue(chest_look.costs(["原初之流"]))
        self.assertFalse(chest_look.costs(["银质宝箱"]))
        self.assertFalse(chest_look.costs(None))


if __name__ == "__main__":
    unittest.main()
