"""指定用哪种卡的单子（src/kibo/catch_cards.py）：读、存、哪一条算数、说不准的时候。单子一律放临时文件夹，不碰真的 configs。"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import catch_cards, catch_skips
from src.kibo.capture_cards import KINDS, RAINBOW
from src.kibo.catch_cards import MARKS, Pick, Picks, load, save, start_over
from src.kibo.catch_skips import Row, Skips, could_be

DORI, PIG, CHICK, CHICK2 = "500133", "500057", "500023", "500297"       # 加多利、猪古力；苗鸡用着两个编号
WHITE, BLUE, PURPLE, GOLD = "1000001", "1000003", "1000004", "1000009"
RED, STAR, SHINY = could_be("异色"), could_be("星彩"), could_be("闪光")


def pick(mark="", card=PURPLE, code=DORI, name="加多利"):
    return Pick(code, name, mark, card)


def every(mark="", card=PURPLE):
    return Pick("", "", mark, card)


class Filed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "configs" / "kibo_cards.json"
        self.enterContext(patch.object(catch_cards, "PATH", self.path))
        self.enterContext(patch.dict(catch_skips._told, clear=True))

    def write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")


class FileTests(Filed):
    def test_what_is_saved_reads_back(self):
        self.assertEqual(Picks(), load())
        picks = Picks((pick("异色"), pick(), every("闪光", GOLD), every(card=BLUE)))
        self.assertTrue(save(picks))
        self.assertEqual(picks, load())
        self.assertEqual({"schema": 1, "rows": [{"code": DORI, "name": "加多利", "kind": "异色", "card": PURPLE}, {"code": DORI, "name": "加多利", "kind": "", "card": PURPLE},
                                                {"code": "", "name": "", "kind": "闪光", "card": GOLD}, {"code": "", "name": "", "kind": "", "card": BLUE}]}, json.loads(self.path.read_text("utf-8")))
        self.assertEqual([self.path.name], [one.name for one in self.path.parent.iterdir()], "临时文件没留下")

    def test_anything_odd_breaks_the_whole_list(self):
        """幻彩卡、认不得的卡号，怎么写都进不来：整张当坏了，不许只丢那一条。"""
        row = {"code": DORI, "name": "加多利", "kind": "异色", "card": PURPLE}
        with_row = lambda **change: {"schema": 1, "rows": [{**row, "kind": "星彩"}, {**row, **change}]}
        bad = {"半截": '{"schema": 1, "rows"', "空文件": "", "不是一张表": [], "更新的软件写的": {"schema": 2, "rows": []}, "版本写成了真假": {"schema": True, "rows": []}, "少了那几条": {"schema": 1},
               "那几条不是一串": {"schema": 1, "rows": {}}, "一条不是一项": {"schema": 1, "rows": ["加多利"]},
               "幻彩卡": with_row(card=RAINBOW), "幻彩卡写成名字": with_row(card="幻彩的星结卡"), "认不得的卡": with_row(card="1000099"), "卡写成名字": with_row(card="闪耀的星结卡"), "卡写成数字": with_row(card=1000004), "卡是一串": with_row(card=[PURPLE]),
               "头上分不出来的那几种": with_row(kind="闪光异色"), "不认识的叫法": with_row(kind="金色"), "叫法是空的": with_row(kind=None),
               "编号是数字": with_row(code=500133), "有编号没名字": with_row(name=""), "有名字没编号": with_row(code=""), "编号是空格": with_row(code=" ", name=" "),
               "同一种写了两条": with_row(kind="星彩", card=GOLD), "同名两个编号写了两条": {"schema": 1, "rows": [{**row, "code": CHICK, "name": "苗鸡"}, {**row, "code": CHICK2, "name": "苗鸡"}]},
               "所有奇波写了两条": {"schema": 1, "rows": [{"code": "", "name": "", "kind": "", "card": PURPLE}] * 2}, **{f"一条少了 {key}": {"schema": 1, "rows": [{k: v for k, v in row.items() if k != key}]} for key in row}}
        for name, data in bad.items():
            with self.subTest(name):
                self.write(data)
                catch_skips._told.clear()
                with self.assertLogs(catch_skips.logger, "WARNING"):
                    self.assertEqual(Picks(broken=True), load())
        self.write(with_row())
        self.assertFalse(load().broken, "一样都没改坏的那份读得出来")

    def test_the_rainbow_is_not_a_choice(self):
        self.assertNotIn(RAINBOW, KINDS)

    def test_only_the_interface_writes(self):
        caught = []

        def sneak():
            for act in (lambda: save(Picks((every(card=GOLD),))), start_over):
                try:
                    act()
                except PermissionError as error:
                    caught.append(error)
        thread = threading.Thread(target=sneak)
        thread.start()
        thread.join()
        self.assertEqual(2, len(caught))
        self.assertFalse(self.path.exists())

    def test_a_broken_one_is_kept_and_only_started_over_when_told(self):
        self.write("坏的")
        with self.assertLogs(catch_skips.logger, "WARNING"):
            self.assertFalse(save(Picks((pick(),))))
        self.assertEqual("坏的", self.path.read_text("utf-8"))
        self.assertTrue(start_over())
        self.assertEqual(Picks(), load())
        kept, = self.path.parent.glob("kibo_cards.bad_*.json")
        self.assertEqual("坏的", kept.read_text("utf-8"))

    def test_both_lists_broken_are_each_logged_once(self):
        skips = self.path.with_name("kibo_skips.json")
        self.write("{")
        skips.write_text("{", "utf-8")
        with patch.object(catch_skips, "PATH", skips), self.assertLogs(catch_skips.logger, "WARNING") as logs:
            for _ in range(3):
                self.assertTrue(load().broken and catch_skips.load().broken)
        self.assertEqual(2, len(logs.output))


class WhichTests(unittest.TestCase):
    def cards(self, picks, code, kinds=()):
        return {row.card if row else "" for row in picks.rows_for(code, kinds)}

    def test_the_finer_one_counts(self):
        """这种奇波又这种特殊 > 这种奇波 > 所有奇波这种特殊 > 所有奇波。写的先后不算。"""
        rows = every(card=WHITE), every("异色", BLUE), pick(card=PURPLE), pick("异色", GOLD)
        for order in (rows, rows[::-1]):
            for n, want in ((4, GOLD), (3, PURPLE), (2, BLUE), (1, WHITE)):
                self.assertEqual({want}, self.cards(Picks(tuple(row for row in order if row in rows[:n])), DORI, RED))
        picks = Picks(rows)
        self.assertEqual({PURPLE}, self.cards(picks, DORI, STAR))
        self.assertEqual({BLUE}, self.cards(picks, PIG, RED))
        self.assertEqual({WHITE}, self.cards(picks, PIG, SHINY))
        self.assertEqual({""}, self.cards(Picks((pick("异色"),)), DORI, SHINY), "没写到的照原来的规矩")
        self.assertEqual({""}, self.cards(Picks(), DORI))

    def test_not_seen_clearly_every_kind_it_could_be_counts(self):
        self.assertEqual({PURPLE, ""}, self.cards(Picks((pick("异色"),)), DORI))
        self.assertEqual({PURPLE}, self.cards(Picks((pick(),)), DORI), "哪种特殊都是同一种卡的，看不清也照它")
        self.assertEqual({PURPLE}, self.cards(Picks(tuple(pick(mark) for mark in MARKS)), DORI))
        self.assertEqual({""}, self.cards(Picks((pick("异色"),)), PIG), "写的是别的奇波，和它不相干")
        self.assertEqual({PURPLE, ""}, self.cards(Picks((pick("异色"),)), DORI, ("什么怪字",)))

    def test_not_knowing_who_it_is(self):
        self.assertEqual({PURPLE, ""}, self.cards(Picks((pick("异色"),)), "", RED), "名单上的哪一只都可能是它")
        self.assertEqual({PURPLE, ""}, self.cards(Picks((pick("异色"),)), "999", RED))
        self.assertEqual({""}, self.cards(Picks((pick("异色"),)), "", STAR))
        self.assertEqual({GOLD}, self.cards(Picks((every(card=GOLD),)), ""))
        self.assertEqual({""}, self.cards(Picks(), ""))

    def test_names_with_two_codes(self):
        for code in (CHICK, CHICK2):
            for met in (CHICK, CHICK2):
                self.assertEqual({PURPLE}, self.cards(Picks((pick(code=code, name="苗鸡"),)), met))
        self.assertTrue(pick(code=CHICK, name="苗鸡").clash(pick(code=CHICK2, name="苗鸡", card=GOLD)))
        self.assertFalse(pick("异色").clash(pick()))
        self.assertFalse(pick().clash(every()))
        self.assertTrue(every().clash(every(card=GOLD)))

    def test_which_of_them_are_on_the_other_list(self):
        """点了名不抓又指定了卡的，那一条要写明。"""
        rare = Skips(rows=(Row(DORI, "加多利", frozenset({"闪光异色"})),))
        self.assertEqual((("异色",), (), ("异色",)), tuple(row.skipped(rare) for row in (pick("异色"), pick("闪光"), pick())), "头上写着异色的，只点了闪光异色也不抓")
        self.assertEqual((), pick("异色", code=PIG, name="猪古力").skipped(rare))
        self.assertEqual((), every().skipped(rare), "别的奇波照抓")
        self.assertEqual(("星彩",), every().skipped(Skips(frozenset({"星彩"}))))
        self.assertEqual(MARKS, pick().skipped(Skips(frozenset(catch_skips.KINDS))))

    def test_words_on_the_list(self):
        self.assertEqual("", Picks().words())
        self.assertEqual("指定了卡的：加多利的异色用「闪耀的星结卡」；加多利用「珍贵的星结卡」；所有奇波的星彩用「无瑕的星结卡」；所有奇波用「普通的星结卡」。"
                         "这几样只用指定的那种，不看「最高用到」，用完了也不换别的。", Picks((pick("异色"), pick(card=BLUE), every("星彩", GOLD), every(card=WHITE))).words())


if __name__ == "__main__":
    unittest.main()
