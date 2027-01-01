"""特殊的宝箱怪：软件开箱开出来、跑开以后它归了位，头上有特殊奇波的图标。玩家 2026-12-30 反馈：一直写着「没看清」，抓到了也去不掉。数是编的，不碰游戏。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from src.kibo import chest_book, mimics, stats_local
from src.kibo.kibo_marks import CROSSED, METERS_PER_PIXEL, MIMIC_FAR_M, KiboMarks, by_eye, is_confirmed, is_over, is_sure
from src.kibo.records import LOOSE, MIMIC, RecordBook
from src.kibo.snap import ICON_PX

T = 1800000000
STEP = 1 / METERS_PER_PIXEL["fls"]
X, Y = 1000. + ICON_PX[0], 1000. + ICON_PX[1]          # 图标认出来的位置偏右、偏下这么多
UNCLEAR = {"id": "没看清", "region": "fls", "x": X + 5 * STEP, "y": Y, "edge": True, "precise_hits": 0, "source": CROSSED, "radius": 8, "hits": 30, "first": T, "last": T + 60}
CLEAR = {**UNCLEAR, "id": "看准了", "edge": False, "precise_hits": 5, "source": "小地图图标推算", "snap": {"why": "太远"}}
CHEST = 102106, 1000., 1000., T


class Marks(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def store(self, *changes, base=UNCLEAR):
        store = KiboMarks(self.folder / "marks.json", lambda: T + 100)
        store.data["marks"] = [{**base, **change} for change in changes]
        return store

    def test_the_one_beside_the_chest_is_the_mimic(self):
        store = self.store({})
        self.assertEqual(([], 1), (store.marks(), len(store.likely())), "以前只是个问号")
        made = store.mimics("fls", [CHEST])
        self.assertEqual([102106], [one["mimic"] for one in made])
        star, = store.marks()
        self.assertEqual((X, Y, False, None), (star["x"], star["y"], star["edge"], star["snap"].get("id")), "标在宝箱那里")
        self.assertEqual(([], True), (store.likely(), is_sure(star)))
        self.assertEqual([], store.mimics("fls", [CHEST]), "认过的不再认")
        self.assertEqual(102106, KiboMarks(self.folder / "marks.json", lambda: T + 100).marks()[0]["mimic"], "存盘了")

    def test_not_just_anything_near_a_chest(self):
        far = X + (MIMIC_FAR_M + 3) * STEP
        for change in ({"x": far}, {"last": T - 60}, {"hits": 1}, {"snap": {"id": "kiboHabitat.1~0"}}, {"region": "xysg"}, {"doubt": "多半看错了"},
                       {"first": T - 3600}, {"radius": 55}, {"snap": {"why": "旁边有 2 个刷新点分不清", "kibo": [["苗鸡", .6]]}}):
            with self.subTest(change):
                self.assertEqual([], self.store(change).mimics("fls", [CHEST]))
        self.assertEqual([], self.store({"x": X + 20 * STEP}, base=CLEAR).mimics("fls", [CHEST]), "看准过的，离得远就是另一只")
        self.assertEqual([], self.store({"first": T - 3600}, base=CLEAR).mimics("fls", [CHEST]), "开箱以前就在那里的")
        self.assertEqual(1, len(self.store({}, base=CLEAR).mimics("fls", [CHEST])))
        with patch("src.kibo.kibo_marks.snap.nearest", return_value=3.):
            self.assertEqual([], self.store({}).mimics("fls", [CHEST]), "没看清的，离一个刷新点比离宝箱还近：说不准，还是问号")
            self.assertEqual(1, len(self.store({}, base=CLEAR).mimics("fls", [CHEST])))

    def test_another_one_next_to_it_gets_its_own_star(self):
        """宝箱旁边 25 米的刷新点上又有一只，看准了：是另一只。以前 40 米里的都并给宝箱怪，那一只就再也没有了。"""
        store = self.store({})
        store.mimics("fls", [CHEST])
        for k in range(5):
            store.observe("fls", X + 25 * STEP, Y, False, T + 60 + k, frame_key=k)
        for k in range(5):
            store.observe("fls", X + 2 * STEP, Y, False, T + 80 + k, frame_key=100 + k)
        self.assertEqual({None: 5, 102106: 5}, {one.get("mimic"): one["precise_hits"] for one in store.marks()})

    def test_he_took_it_off_the_map(self):
        """他说看错了、去掉了的：同一处宝箱不再另找一条来顶。"""
        store = self.store({}, {"id": "另一条", "x": X - 20 * STEP})
        made, = store.mimics("fls", [CHEST])
        self.assertTrue(store.delete(made["id"]))
        self.assertEqual([], store.mimics("fls", [CHEST]))

    def test_the_twin_goes_with_it(self):
        """一只画出两个图标的，图上只有一个问号。他点了「去了没有」，另一个不能马上冒出来。"""
        store = self.store({}, {"id": "另一条", "x": X + 12 * STEP})
        shown, = store.likely()
        store.say(shown["id"], "away")
        self.assertEqual([], store.likely())
        store.say(shown["id"], "")
        self.assertEqual([shown["id"]], [one["id"] for one in store.likely()])

    def test_taken_back_is_struck_out_of_the_long_book(self):
        from src.ui.panels.p_stats import wrong_today
        store = self.store({})
        store.say("没看清", "caught")
        self.assertEqual(set(), set(wrong_today(store)[1]))
        store.say("没看清", "")
        self.assertEqual({"没看清"}, set(wrong_today(store)[1]), "点错了又改回来：写进去的那一条要划掉")
        store.say("没看清", "caught")
        self.assertEqual(set(), set(wrong_today(store)[1]))

    def test_only_todays_mimics_are_asked_about(self):
        spots = [NS(id=102106, x=1000., y=1000., state=chest_book.MIMIC, at=NS(timestamp=lambda: T)), NS(id=1, x=1000., y=1000., state=chest_book.OPENED, at=NS(timestamp=lambda: T))]
        with patch.object(chest_book, "known", Mock(side_effect=lambda region: spots if region == "fls" else self.fail("那张图上没有没认准的，不去读账"))):
            store = self.store({})
            self.assertEqual(["没看清"], [one["id"] for one in mimics.settle(store)])
            self.assertEqual([], mimics.settle(store))
        with patch.object(chest_book, "known", return_value=[NS(id=1, x=1000., y=1000., state=chest_book.OPENED, at=NS(timestamp=lambda: T))]):
            self.assertEqual([], mimics.settle(self.store({})), "真宝箱旁边的不是")

    def test_what_he_says_about_an_unclear_one(self):
        store = self.store({})
        store.say("没看清", "caught")
        star, = store.marks()
        self.assertEqual((True, True, False, []), (is_confirmed(star), is_over(star), by_eye(star), store.likely()), "他抓到了，就是真的")
        store.say("没看清", "")
        self.assertEqual(([], 1), (store.marks(), len(store.likely())), "点错了，变回问号")
        store.say("没看清", "away")
        self.assertEqual(([], []), (store.marks(), store.likely()), "去了没有的，图上不再画问号")
        store.say("没看清", "")
        self.assertEqual(1, len(store.likely()))

    def test_the_long_book_and_the_shared_numbers(self):
        """算进他自己的只数，不算进「大家的概率」：它不是刷新点上刷出来的。先前写过、对到旁边刷新点上去的，改过来。"""
        book = RecordBook(self.folder / "records.jsonl")
        book.add("fls", 1010., 1000., None, "map_minimap", now=T, mark_id="没看清", snap={"id": "kiboHabitat.1~0", "sure": .4}, accuracy_m=8)
        mark, = self.store({}).mimics("fls", [CHEST])
        book.mimic(mark)
        one, = book.all()
        self.assertEqual((MIMIC, X, None), (one.source, one.x, one.snap.get("id")))
        snapper = Mock(return_value={"id": "kiboHabitat.1~0", "version": "这一版"})
        self.assertEqual([None], [one.snap.get("id") for one in RecordBook(self.folder / "records.jsonl", snapper).all()], "读出来的时候也不对刷新点")
        book.bring_back([{**UNCLEAR, "id": "他说抓到了", "x": 3000., "snap": LOOSE}])
        self.assertEqual({None}, {one.snap.get("id") for one in RecordBook(self.folder / "records.jsonl", snapper).all()}, "只凭他一句的，位置靠不住")
        with patch.object(stats_local.swept, "open_day", return_value=NS(spots=NS(ids=NS()), seen=NS(tolist=lambda: []))), patch("builtins.zip", return_value=[]):
            day = stats_local.read(one.time_bj[:10], "fls", [one])
        self.assertEqual(({}, 0), (day.found, day.loose))


if __name__ == "__main__":
    unittest.main()
