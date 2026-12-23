"""坐标对到刷新点（src/kibo/snap.py）。刷新点、奇波都是这里现编的；要本机资料包的在没有时跳过。"""
import json
import random
import tempfile
import unittest
from hashlib import sha1
from math import cos, dist, pi, sin
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import snap
from src.kibo.channel import knowledge
from tests.test_build_knowledge import VERSION, package, point, species

SCALE = METERS_PER_PIXEL["xysg"]
ROOT = Path(__file__).resolve().parents[1]


def px(east, south=0.):
    """离地图中心往东、往南多少米 → 底图像素。"""
    return 4096 + east / SCALE, 4096 + south / SCALE


def seen(east, south=0.):
    """奇波图标在这里时，软件认出来的坐标：总是偏右、偏下一点。"""
    x, y = px(east, south)
    return x + snap.ICON_PX[0], y + snap.ICON_PX[1]


def spawn(number, east, south=0., stand=(), kibo=(("团团兽", 1.),), site="群落1", expect=.01):
    x, y = px(east, south)
    return {"id": number, "x": x, "y": y, "ground": 50., "site": site, "expect": expect, "kibo": [list(k) for k in kibo],
            "stand": [[*px(*place), 51.] for place in (stand or [(east, south)])]}


def table(*rows):
    return snap.Table(rows, SCALE, "1")


class FixTests(unittest.TestCase):
    def fix(self, spots, *rows):
        return snap.fix("xysg", spots, table(*rows))

    def test_on_the_point(self):
        got = self.fix([seen(0)], spawn(7, 0), spawn(8, 30))
        self.assertEqual((7, "群落1", 50., "1"), (got["id"], got["site"], got["ground"], got["version"]))
        self.assertLess(dist((got["x"], got["y"]), px(0)), .1)
        self.assertGreater(got["sure"], .95)
        self.assertNotIn("why", got)

    def test_constant_offset_is_taken_out_first(self):
        """两个点隔 3.5 米：认出的坐标偏右，直接找最近的会认成右边那个。"""
        spot = seen(0)
        self.assertGreater(dist(spot, px(0)), dist(spot, px(3.5)))
        self.assertEqual(7, self.fix([spot], spawn(7, 0), spawn(8, 3.5))["id"])

    def test_kibo_standing_away_from_its_point(self):
        """奇波加载出来以后图标跟着它走，它站的地方可以离刷新点十来米，离别的刷新点反而更近。"""
        got = self.fix([seen(9)], spawn(7, 0, stand=[(9, 0), (-9, 0)]), spawn(8, 13))
        self.assertEqual(7, got["id"])
        self.assertLess(dist(got["stand"][:2], px(9)), .1)
        self.assertEqual(51., got["stand"][2])

    def test_no_standing_place_until_seen_there(self):
        self.assertNotIn("stand", self.fix([seen(0)], spawn(7, 0, stand=[(9, 0), (-9, 0)])))

    def test_first_look_says_more_than_a_later_one(self):
        """第一眼多半停在刷新点正中，后来那一眼可能是奇波走过去的：同样两处位置，先看到哪处就偏向哪处。"""
        rows = spawn(7, 0, kibo=[("团团兽", 1.)]), spawn(8, 6.5, kibo=[("方方兽", 1.)])
        def leaning(*spots):
            return dict(self.fix(spots, *rows)["kibo"]).get("团团兽", 0)
        self.assertGreater(leaning(seen(.5), seen(6)), .5)
        self.assertLess(leaning(seen(6), seen(.5)), .5)

    def test_every_look_counts(self):
        """后来走到两个点中间，只看这一眼分不清；第一眼停在刷新点正中，合起来就清楚了。"""
        rows = spawn(7, 0), spawn(8, 6)
        self.assertNotIn("id", self.fix([seen(3)], *rows))
        self.assertEqual(7, self.fix([seen(0), seen(3)], *rows)["id"])

    def test_one_wrong_position_does_not_win(self):
        got = self.fix([seen(0), seen(.4), seen(40)], spawn(7, 0), spawn(8, 40))
        self.assertEqual(7, got["id"])

    def test_too_far_from_everything(self):
        got = self.fix([seen(14)], spawn(7, 0), spawn(8, 40))
        self.assertNotIn("id", got)
        self.assertIn("14 米", got["why"])
        self.assertNotIn("kibo", got)

    def test_cannot_tell_two_points_apart(self):
        a, b = (spawn(n, e, kibo=[(name, 1.)]) for n, e, name in ((7, 0, "团团兽"), (8, 2, "方方兽")))
        got = self.fix([seen(1)], a, b, spawn(9, 60))
        self.assertNotIn("id", got)
        self.assertIn("分不清", got["why"])
        self.assertEqual("群落1", got["site"])                      # 在哪一群还是知道的
        self.assertEqual({"团团兽": .5, "方方兽": .5}, dict(got["kibo"]))
        b["site"] = "群落2"
        self.assertNotIn("site", self.fix([seen(1)], a, b))

    def test_likelier_point_wins_a_close_call(self):
        """位置一样说得通时，按刷新表机会大得多的那个更可信。"""
        got = self.fix([seen(1)], spawn(7, 0, expect=.02), spawn(8, 2, expect=.001))
        self.assertEqual(7, got["id"])

    def test_random_places_are_the_same_kibo(self):
        """有的奇波每天换地方，几处是同一个编号。"""
        rows = spawn(7, 0), spawn(7, 300), spawn(8, 150)
        near, far = (self.fix([seen(e)], *rows) for e in (0, 300))
        self.assertEqual((7, 7), (near["id"], far["id"]))
        self.assertLess(dist((far["x"], far["y"]), px(300)), .1)

    def test_at_most_three_species_likeliest_first(self):
        kibo = [("甲", .1), ("乙", .5), ("丙", .3), ("丁", .1)]
        got = self.fix([seen(0)], spawn(7, 0, kibo=kibo))["kibo"]
        self.assertEqual(["乙", "丙"], [name for name, _ in got[:2]])
        self.assertEqual(3, len(got))

    def test_no_data_says_so(self):
        with patch.object(snap, "table_for", return_value=None):
            got = snap.fix("xysg", [seen(0)])
        self.assertEqual({"why"}, set(got))
        self.assertIn("没有刷新点资料", got["why"])

    def test_result_can_be_saved(self):
        got = self.fix([seen(0)], spawn(7, 0))
        self.assertEqual(got, json.loads(json.dumps(got, ensure_ascii=False, allow_nan=False)))


class WordsTests(unittest.TestCase):
    def test_plain_words(self):
        self.assertEqual("应该是团团兽", snap.words({"kibo": [["团团兽", 1.]]}))
        self.assertEqual("最可能是团团兽（六成），也可能是方方兽（三成）", snap.words({"kibo": [["团团兽", .62], ["方方兽", .29]]}))
        self.assertEqual("最可能是团团兽（九成五以上），也可能是方方兽（不到一成）", snap.words({"kibo": [["团团兽", .97], ["方方兽", .03]]}))
        self.assertEqual("还说不出是哪种", snap.words({"why": "离得太远"}))
        self.assertEqual("还说不出是哪种", snap.words(None))

    def test_where_to_draw_it(self):
        got = {"id": 7, "x": 10., "y": 20., "stand": [11., 21., 50.]}
        self.assertEqual((11., 21.), snap.where(1, 2, got))
        del got["stand"]
        self.assertEqual((10., 20.), snap.where(1, 2, got))
        for nothing in (None, {}, {"why": "太远"}):       # 没对上也要扣掉固定的偏差
            self.assertEqual((100 - snap.ICON_PX[0], 200 - snap.ICON_PX[1]), snap.where(100, 200, nothing))


class PackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, version, text=None, schema=snap.SCHEMA):
        folder = self.root / version
        folder.mkdir()
        data = {"schema": schema, "version": version, "maps": {"xysg": [spawn(int(version), 0)]}}
        (folder / snap.FILE).write_text(text or json.dumps(data), encoding="utf-8")

    def test_newest_good_version_is_used(self):
        self.assertIsNone(snap.table_for("xysg", self.root))
        self.write("9")
        self.write("10")
        self.write("11", text="{坏的")
        self.write("12", schema=99)
        for version, hole in (("13", {"stand": []}), ("14", {"expect": 0})):      # 缺一块的整份不用，免得认图标时才出错
            row = {**spawn(int(version), 0), **hole}
            self.write(version, text=json.dumps({"schema": snap.SCHEMA, "version": version, "maps": {"xysg": [row]}}))
        got = snap.table_for("xysg", self.root)
        self.assertEqual(("10", 10), (got.version, got.rows[0]["id"]))
        self.assertIsNone(snap.table_for("fls", self.root))

    def test_build_keeps_only_what_can_be_special(self):
        """用建资料库的小样本：不出特殊的、平时不在的不要；做完任务以前的那一批不算；站位和随机点的位置都带上。"""
        roaming = point(40, 9, 0, 0, [species(9001, "团团兽")])
        roaming["expand_params"] = {"specialRandomBornPos": "5"}
        root = package(self, lambda files: files["gapfill/world/world/spawn_points.json"].append(roaming))
        source = root.parent / "harvest"
        slots = {"objects": [{"scene": 100, "object": 1, "anchor": {"x": 0}, "slots": [{"world": {"x": 3., "y": 6., "z": 4.}}]},
                             {"scene": 100, "object": 99, "anchor": None, "slots": [{"local_pos": [0, 0, 0]}]}]}
        (source / snap.SLOTS).write_text(json.dumps(slots), encoding="utf-8")
        ground = SimpleNamespace(pixel=lambda x, z: (4096 + x, 4096 - z), world=lambda x, y: (x - 4096, 4096 - y),
                                 surface=SimpleNamespace(at=lambda x, z: 8.))
        places = [SimpleNamespace(sid=f"kiboHabitat.40~9001~{x}~0", region="xysg", x=4096. + x, y=4096.) for x in (200, 500)]
        with (patch.object(snap.game_data, "load", return_value=ground),
              patch.object(snap.susu, "load", return_value=SimpleNamespace(points=places))):
            path = snap.build(source, root)
        self.assertEqual(root / VERSION / snap.FILE, path)
        rows = json.loads(path.read_text(encoding="utf-8"))["maps"]["xysg"]
        source_rows = [p for p in json.loads((source / "gapfill/world/world/spawn_points.json").read_bytes()) if p["scene"] == 100]
        ids = {row["id"] for row in rows}
        self.assertFalse(ids & {p["object"] for p in source_rows if p["no_special"] or p["init_hidden"]})
        first, = (row for row in rows if row["id"] == 1)
        self.assertEqual([[4099., 4092., 6.]], first["stand"])
        self.assertAlmostEqual(1, sum(share for _, share in first["kibo"]), 2)
        self.assertGreater(first["expect"], 0)
        self.assertEqual([4296., 4596.], [row["x"] for row in rows if row["id"] == 40])
        self.assertEqual({8.}, {row["ground"] for row in rows if row["id"] == 40})
        self.assertTrue(snap.table_for("xysg", root))

    def test_which_points_count(self):
        """哪些刷新点要扫只在这里定：有一只、有一组能出特殊奇波的才算。"""
        round_boss = {**species(9002, "圆圆兽"), "enemy": 9002}
        pick = lambda *groups: {"id": 2, "by_time": [{"time": 0, "groups": [{"group": g, "prob": 1 / len(groups)} for g in groups]}], "after_condition": []}
        roamer = point(46, 14, 5, 5, [species(9001, "团团兽")])
        roamer["expand_params"] = {"specialRandomBornPos": "5"}
        extra = [point(41, 10, 1, 0, [species(9004, "扁扁兽")]),                                # 没配特殊权重
                 point(42, 11, 2, 0, [{**species(303, "石头怪"), "pet": None, "name": None}]),      # 不是奇波
                 point(43, 12, 3, 0, [round_boss]),                                              # 首领有自己的概率
                 point(44, 13, 4, 0, [species(9003, "方方兽", 53, 0, True), species(9001, "团团兽", 51, 0)], random=pick(53, 51)),
                 point(45, 13, 4, 9, [species(9003, "方方兽", 53, 0, True)], random=pick(53)),
                 roamer]                                                                       # 每天换地方，可是点位表里没有它：先扫表里写的那处
        root = package(self, lambda files: files["gapfill/world/world/spawn_points.json"].extend(extra))
        source = root.parent / "harvest"
        (source / snap.SLOTS).write_text(json.dumps({"objects": []}), encoding="utf-8")
        ground = SimpleNamespace(pixel=lambda x, z: (4096 + x, 4096 - z), world=lambda x, y: (x - 4096, 4096 - y),
                                 surface=SimpleNamespace(at=lambda x, z: 8.))
        with (patch.object(snap.game_data, "load", return_value=ground), patch.object(snap.susu, "load", return_value=SimpleNamespace(points=[]))):
            rows = json.loads(snap.build(source, root).read_text(encoding="utf-8"))["maps"]["xysg"]
        self.assertEqual({43, 44, 46}, {row["id"] for row in rows if row["id"] > 40})
        self.assertEqual([[4101., 4091., 5.]], next(row["stand"] for row in rows if row["id"] == 46))

    def test_build_needs_the_odds_first(self):
        root = package(self)
        (root / VERSION / knowledge.FILE).unlink()
        with self.assertRaisesRegex(FileNotFoundError, "资料库"):
            snap.build(root.parent / "harvest", root)


class PlacesTests(unittest.TestCase):
    """记账、补漏、排整图路线要扫哪些地方，都从这里拿。"""
    community = [SimpleNamespace(sid=f"kiboHabitat.{n}~9001~{n}.0~0.0", name="团团兽", region=region, category=category, x=float(n), y=2.)
                 for n, region, category in ((7, "xysg", "kiboHabitat"), (8, "fls", "kiboHabitat"), (9, "xysg", "eggNest"))]

    def places(self, *rows, region="xysg"):
        with (patch.object(snap, "table_for", return_value=table(*rows) if rows else None),
              patch.object(snap.susu, "load", return_value=SimpleNamespace(points=self.community))):
            return snap.places(region)

    def test_every_kibo_stands_somewhere_of_its_own(self):
        got = self.places(spawn(7, 0, stand=[(9, 0), (-9, 0)], kibo=[("方方兽", .3), ("团团兽", .7)]), spawn(8, 40))
        self.assertEqual(["kiboHabitat.7~0", "kiboHabitat.7~1", "kiboHabitat.8~0"], [s.id for s in got])
        self.assertEqual([51., 51., 51.], [s.z for s in got])
        self.assertLess(dist((got[1].x, got[1].y), px(-9)), .1)
        self.assertEqual("团团兽", got[0].name)                       # 最可能是谁

    def test_a_kibo_that_moves_every_day_has_one_entry_per_place(self):
        """每天换地方的几处编号相同，记账时要分得开。"""
        self.assertEqual(["kiboHabitat.7~0", "kiboHabitat.8~0", "kiboHabitat.7~1"], [s.id for s in self.places(spawn(7, 0), spawn(8, 40), spawn(7, 300))])

    def test_without_the_official_table_the_community_map_is_used(self):
        """别的电脑没有这份资料：照旧用社区地图的点，高度不知道。"""
        got, = self.places()
        self.assertEqual(("kiboHabitat.7~9001~7.0~0.0", "团团兽", 7., 2., None), (got.id, got.name, got.x, got.y, got.z))
        self.assertEqual((), snap.stands("xll"))


class OffsetTests(unittest.TestCase):
    def test_measured_with_this_template(self):
        """固定偏差来自模板图怎么裁。换了模板就要拿真实记录重新量 ICON_PX，再改这里的指纹。"""
        raw = (ROOT / "apmap/assets/special_kibo_minimap.png").read_bytes()
        self.assertEqual("2e70710aa95d735b84fb290f967115643de2d1a5", sha1(raw).hexdigest())


def trial(rows, scale, count, seed, on_point=.7, on_stand=.05):
    """造 count 次只看了一眼的观测，返回 (对, 错, 不吸附)。误差照真实记录的样子，和 snap 里用的公式分开写：
    七成停在刷新点正中，少数停在站位，其余在站位 6 米内走动；定位本身有半米多误差。"""
    dice, book = random.Random(seed), snap.Table(rows, scale, "1")
    right = wrong = none = 0
    for row in dice.choices(rows, weights=[r["expect"] for r in rows], k=count):
        x, y = row["x"], row["y"]
        kind = dice.random()
        if kind > on_point:
            x, y = dice.choice(row["stand"])[:2]
        if kind > on_point + on_stand:
            way, far = dice.uniform(0, 2 * pi), 6 * dice.random() ** .5 / scale
            x, y = x + far * cos(way), y + far * sin(way)
        spot = [v + off + dice.gauss(0, .6) / scale for v, off in zip((x, y), snap.ICON_PX)]
        got = snap.fix("", [spot], book).get("id")
        right, wrong, none = right + (got == row["id"]), wrong + (got not in (None, row["id"])), none + (got is None)
    return right, wrong, none


class ThousandTests(unittest.TestCase):
    def test_on_a_made_up_map(self):
        """300 群，每群 1 到 3 个点，挨得近的占不少；每点站 1 到 3 只。"""
        dice, rows = random.Random(5), []
        for group in range(300):
            east, south = dice.uniform(-900, 900), dice.uniform(-900, 900)
            for _ in range(dice.randint(1, 3)):
                a, b = east + dice.gauss(0, 6), south + dice.gauss(0, 6)
                stand = [(a + dice.gauss(0, 4), b + dice.gauss(0, 4)) for _ in range(dice.randint(1, 3))]
                rows.append(spawn(len(rows) + 1, a, b, stand=stand, site=f"群落{group}", expect=dice.uniform(.002, .02)))
        right, wrong, none = trial(rows, SCALE, 1000, 1)
        self.assertEqual(1000, right + wrong + none)
        self.assertGreater(right, 750)
        self.assertLess(wrong, .05 * (right + wrong))

    def test_on_the_real_maps(self):
        found = [(region, t) for region in ("xysg", "fls") if (t := snap.table_for(region))]
        if not found:
            self.skipTest("本机没有刷新点资料")
        for region, real in found:
            with self.subTest(region):
                right, wrong, none = trial(real.rows, real.scale, 1000, 2)
                self.assertGreater(right, 900)
                self.assertLess(wrong, .03 * (right + wrong))


if __name__ == "__main__":
    unittest.main()
