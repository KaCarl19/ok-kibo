"""地名写成人话：最近的传送点加方向和距离，坐标数字不给用户看。"""
import re
import unittest
from unittest.mock import patch

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import place_text

PORTAL = {"xysg": (("唤雷遗迹", 4000., 4000.), ("灰石遗迹", 8000., 8000.))}
SCALE = METERS_PER_PIXEL["xysg"]


def at(east, south, scale=SCALE):
    """唤雷遗迹往东 east 米、往南 south 米的地方。"""
    return 4000. + east / scale, 4000. + south / scale


class NearTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(place_text, "portals", lambda: PORTAL))

    def near(self, east, south):
        return place_text.near("xysg", *at(east, south))

    def test_eight_ways(self):
        """x 往东变大，y 往南变大。"""
        far = 120 / 2 ** .5
        for (east, south), way in {(120, 0): "东边", (far, far): "东南边", (0, 120): "南边", (-far, far): "西南边",
                                   (-120, 0): "西边", (-far, -far): "西北边", (0, -120): "北边", (far, -far): "东北边"}.items():
            with self.subTest(way=way):
                self.assertEqual(f"唤雷遗迹传送点{way} 120 米", self.near(east, south))

    def test_way_changes_halfway_between_two(self):
        self.assertIn("传送点东边", self.near(120, 120 * .41))       # 22.3 度
        self.assertIn("传送点东南边", self.near(120, 120 * .42))     # 22.8 度

    def test_right_beside_it(self):
        self.assertEqual("就在唤雷遗迹传送点旁边", self.near(0, 0))
        self.assertEqual("就在唤雷遗迹传送点旁边", self.near(19.9, 0))
        self.assertEqual("唤雷遗迹传送点东边 20 米", self.near(20.1, 0))

    def test_whole_tens_until_a_kilometre(self):
        for metres, words in ((94, "90 米"), (96, "100 米"), (125, "130 米"), (994, "990 米"), (996, "1 公里"),
                              (1000.1, "1 公里"), (1234, "1.2 公里")):
            with self.subTest(metres=metres):
                self.assertEqual("唤雷遗迹传送点西边 " + words, self.near(-metres, 0))

    def test_closest_portal_wins(self):
        self.assertIn("灰石遗迹", place_text.near("xysg", 7900, 7900))
        self.assertEqual("灰石遗迹", place_text.beside("xysg", 7900, 7900))
        self.assertEqual("", place_text.beside("fls", 7900, 7900))

    def test_full_name_says_which_map(self):
        self.assertEqual("新芽山谷，唤雷遗迹传送点东边 120 米", place_text.full("xysg", *at(120, 0)))

    def test_no_portal_never_shows_numbers(self):
        self.assertEqual("新芽山谷，还说不出地名", place_text.full("xysg", None, None))
        self.assertEqual("弗利斯城邦，还说不出地名", place_text.full("fls", 1234, 5678))
        self.assertEqual("还说不出地名", place_text.near("fls", 1234, 5678))
        self.assertEqual("还说不出地名", place_text.full(None, 1234, 5678))
        self.assertEqual("还说不出地名", place_text.full("别的图", 1234, float("nan")))


class RealPortalTests(unittest.TestCase):
    """随包的点位表：28 个传送点，同一张图里没有重名。"""

    def test_names_are_clean_and_unique(self):
        portals = place_text.portals()
        self.assertEqual({"xysg": 14, "fls": 13, "xll": 1}, {region: len(rows) for region, rows in portals.items()})
        for region, rows in portals.items():
            names = [name for name, _x, _y in rows]
            self.assertEqual(len(names), len(set(names)), region)
            for name in names:
                self.assertNotRegex(name, "节点|·")

    def test_any_spot_reads_like_a_sentence(self):
        shape = re.compile(r"(新芽山谷|弗利斯城邦|夏露露村)，(就在\S+传送点旁边|\S+传送点[东南西北]{1,2}边 [\d.]+ (米|公里))")
        for region in METERS_PER_PIXEL:
            for x in range(200, 8192, 900):
                for y in range(200, 8192, 900):
                    self.assertRegex(place_text.full(region, x, y), shape)

    def test_missing_point_file_is_not_an_error(self):
        place_text.portals.cache_clear()
        self.addCleanup(place_text.portals.cache_clear)
        with patch("src.kibo.susu.load", side_effect=FileNotFoundError), self.assertLogs("src.kibo.place_text", "WARNING"):
            self.assertEqual("新芽山谷，还说不出地名", place_text.full("xysg", 4533, 1915))


if __name__ == "__main__":
    unittest.main()
