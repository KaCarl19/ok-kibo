"""不抓的名单（src/kibo/catch_skips.py）：读、存、比对、归一，一只处理完了怎么说。名单一律放临时文件夹，不碰真的 configs。"""
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import catch_skips, hunt_loop, place_text, records
from src.kibo.catch_skips import KINDS, Catch, Row, Skips, called, could_be, kind_of, load, save, start_over, tell

DORI, PIG, CHICK, CHICK2 = "500133", "500057", "500023", "500297"       # 加多利、猪古力；苗鸡用着两个编号
OWNER = Skips(rows=(Row(DORI, "加多利", frozenset({"闪光异色", "闪光", "闪光星彩"})),))         # 主人举的例子


def only(*kinds, code=DORI, name="加多利"):
    return Skips(rows=(Row(code, name, frozenset(kinds)),))


class Filed(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "configs" / "kibo_skips.json"
        self.enterContext(patch.object(catch_skips, "PATH", self.path))

    def write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def broken(self, path=None):
        catch_skips._told.clear()
        with self.assertLogs(catch_skips.logger, "WARNING"):
            return load(path)


class FileTests(Filed):
    def test_no_file_is_an_empty_list(self):
        self.assertEqual(Skips(), load())
        self.assertFalse(load().broken)
        self.assertEqual("", load().why(DORI, ("异色",)))

    def test_what_is_saved_reads_back(self):
        skips = Skips(frozenset({"闪光星彩"}), (Row(DORI, "加多利", frozenset({"闪光", "闪光异色"})), Row(PIG, "猪古力", frozenset())))
        self.assertTrue(save(skips))
        self.assertEqual(skips, load())
        self.assertEqual({"schema": 1, "every": ["闪光星彩"], "rows": [{"code": DORI, "name": "加多利", "kinds": ["闪光", "闪光异色"]},
                                                                  {"code": PIG, "name": "猪古力", "kinds": []}]}, json.loads(self.path.read_text("utf-8")))
        self.assertEqual([self.path.name], [one.name for one in self.path.parent.iterdir()], "临时文件没留下")

    def test_anything_odd_breaks_the_whole_list(self):
        """丢掉的那一行正好可能是他点过名的，所以不许只丢一行。"""
        good = {"schema": 1, "every": [], "rows": [{"code": DORI, "name": "加多利", "kinds": ["闪光"]}]}
        row = good["rows"][0]
        bad = {"半截": '{"schema": 1, "every"', "空文件": "", "不是一张表": [], "没写版本": {**good, "schema": None}, "更新的软件写的": {**good, "schema": 2}, "版本写成了真假": {**good, "schema": True},
               "少了所有奇波": {"schema": 1, "rows": []}, "少了那几行": {"schema": 1, "every": []}, "不认识的叫法": {**good, "every": ["金色"]}, "只写特殊": {**good, "every": ["特殊"]},
               "叫法不是一串": {**good, "every": "闪光"}, "那几行不是一串": {**good, "rows": {}}, "一行不是一项": {**good, "rows": ["加多利"]},
               "一行里有不认识的": {**good, "rows": [{**row, "kinds": ["闪光", "金色"]}]}, "叫法是数字": {**good, "rows": [{**row, "kinds": [1]}]},
               "编号是数字": {**good, "rows": [{**row, "code": 500133}]}, "没有名字": {**good, "rows": [{**row, "name": ""}]}, "同一种写了两行": {**good, "rows": [row, {**row, "kinds": []}]},
               "同名两个编号写了两行": {**good, "rows": [{"code": CHICK, "name": "苗鸡", "kinds": []}, {"code": CHICK2, "name": "苗鸡", "kinds": []}]},
               **{f"一行少了 {key}": {**good, "rows": [row, {k: v for k, v in {**row, "code": PIG, "name": "猪古力"}.items() if k != key}]} for key in row}}
        for name, data in bad.items():
            with self.subTest(name):
                self.write(data)
                got = self.broken()
                self.assertEqual(Skips(broken=True), got)
                for code in (DORI, PIG, "", "999"):
                    self.assertIn("读不出来", got.why(code, ("异色",)))
                self.assertFalse(got.surely(["加多利"]))
                self.assertIn("一只都不抓", got.words())

    def test_the_same_trouble_is_logged_once(self):
        self.write("{")
        self.assertTrue(self.broken().broken)
        with self.assertNoLogs(catch_skips.logger, "WARNING"):
            self.assertTrue(load().broken)

    def test_unreadable_is_broken_not_empty(self):
        self.path.mkdir(parents=True)
        with patch.object(catch_skips.time, "sleep"):
            self.assertTrue(self.broken().broken)

    def test_the_moment_it_is_being_replaced_is_not_a_broken_list(self):
        """界面正在存的那一眨眼，任务来读会被挡一下。"""
        save(OWNER)
        real, turns = Path.read_bytes, []

        def busy(path):
            turns.append(path)
            if len(turns) < 3:
                raise PermissionError("正被占着")
            return real(path)
        with patch.object(Path, "read_bytes", busy), patch.object(catch_skips.time, "sleep"):
            self.assertEqual(OWNER, load())

    def test_only_the_interface_writes(self):
        caught = []

        def sneak():
            for act in (lambda: save(Skips()), start_over):
                try:
                    act()
                except PermissionError as error:
                    caught.append(error)
            caught.append(load())
        save(OWNER)
        thread = threading.Thread(target=sneak)
        thread.start()
        thread.join()
        self.assertEqual((PermissionError, PermissionError, OWNER), (type(caught[0]), type(caught[1]), caught[2]))
        self.assertEqual(OWNER, load())

    def test_not_kept_says_so_and_the_old_one_stays(self):
        save(OWNER)
        with patch.object(catch_skips.os, "fsync", side_effect=OSError("盘满了")), self.assertLogs(catch_skips.logger, "WARNING"):
            self.assertFalse(save(Skips()))
        self.assertEqual(OWNER, load())

    def test_a_broken_one_is_never_written_over(self):
        self.write("{")
        with self.assertLogs(catch_skips.logger, "WARNING"):
            self.assertFalse(save(OWNER))
        self.assertEqual("{", self.path.read_text("utf-8"))
        self.assertFalse(save(Skips(broken=True)))

    def test_starting_over_keeps_the_broken_one(self):
        self.write("坏的")
        with self.assertLogs(catch_skips.logger, "WARNING"):
            self.assertTrue(start_over())
        self.assertEqual(Skips(), load())
        kept, = self.path.parent.glob("kibo_skips.bad_*.json")
        self.assertRegex(kept.name, r"^kibo_skips\.bad_\d{8}_\d{6}\.json$")
        self.assertEqual("坏的", kept.read_text("utf-8"))

    def test_starting_over_leaves_a_good_one_alone(self):
        save(OWNER)
        self.assertTrue(start_over())
        self.assertEqual(OWNER, load())

    def test_starting_over_that_fails_is_still_broken(self):
        self.write("坏的")
        with patch.object(catch_skips.os, "fsync", side_effect=OSError("盘满了")), self.assertLogs(catch_skips.logger, "WARNING"):
            self.assertFalse(start_over())
            self.assertTrue(load().broken)


class MatchTests(unittest.TestCase):
    def test_the_owners_example(self):
        """加多利点了闪光异色、闪光、闪光星彩：头上写「异色」「星彩」、什么都不写的，三种都不抓。"""
        self.assertEqual("它头上写着异色加多利，也可能是你点过名的闪光异色，没有抓。", OWNER.why(DORI, could_be("异色")))
        self.assertEqual("它头上写着星彩加多利，也可能是你点过名的闪光星彩，没有抓。", OWNER.why(DORI, could_be("星彩")))
        self.assertEqual("它是闪光加多利，你点过名不抓。", OWNER.why(DORI, could_be("闪光")))
        self.assertEqual("没看清它是哪一种特殊奇波，你点过名的里头有加多利，没有抓。", OWNER.why(DORI))
        self.assertEqual("", OWNER.why(PIG, could_be("异色")), "别的奇波照抓")
        self.assertFalse(OWNER.surely(["加多利"]), "还有普通的异色、星彩没点，要过去看清")

    def test_only_what_it_could_be_counts(self):
        skips = only("异色")
        self.assertEqual("", skips.why(DORI, could_be("星彩")))
        self.assertEqual("", skips.why(DORI, could_be("闪光")))
        self.assertEqual("它是异色加多利，你点过名不抓。", skips.why(DORI, could_be("异色")))
        self.assertTrue(skips.why(DORI), "说不准是哪种的，当点过")
        self.assertTrue(skips.why(DORI, ("什么怪字",)), "认不出的叫法也是说不准")

    def test_every_kibo(self):
        skips = Skips(frozenset({"闪光星彩"}))
        for code, name in ((DORI, "加多利"), (PIG, "猪古力")):
            self.assertIn(f"星彩{name}", skips.why(code, could_be("星彩")))
            self.assertEqual("", skips.why(code, could_be("异色")))
            self.assertIn("所有奇波的闪光星彩", skips.why(code))

    def test_names_with_two_codes(self):
        """有 7 个名字用着两个编号，点了哪个都算。"""
        for code in (CHICK, CHICK2):
            skips = only("闪光", code=code, name="苗鸡")
            for met in (CHICK, CHICK2):
                self.assertTrue(skips.why(met, ("闪光",)), (code, met))
        self.assertTrue(only("闪光", code="999", name="苗鸡").why(CHICK, ("闪光",)), "编号换过，名字还对得上")

    def test_not_knowing_who_it_is(self):
        self.assertTrue(OWNER.why("", could_be("异色")))
        self.assertTrue(OWNER.why("999", could_be("异色")), "资料里没有的编号，也说不出是谁")
        self.assertTrue(Skips(frozenset({"闪光"})).why(""))
        self.assertEqual("", Skips().why(""))
        self.assertEqual("", only().why(""), "一样都没点的那一行不算")

    def test_all_five(self):
        skips = only(*KINDS)
        self.assertTrue(skips.surely(["加多利"]))
        self.assertFalse(skips.surely(["加多利", "猪古力"]), "住在那里的不全点过名，照样过去看")
        self.assertFalse(skips.surely([]))
        self.assertTrue(Skips(frozenset(KINDS)).surely([]), "「所有奇波」五样全点了：不知道住着哪几种，结果也早定了")
        self.assertFalse(Skips(frozenset(KINDS[1:])).surely([]))
        self.assertFalse(Skips(broken=True).surely(["加多利"]))
        self.assertTrue(Skips(frozenset({"异色", "星彩"}), only("闪光", "闪光异色", "闪光星彩").rows).surely(["加多利"]), "两行合起来够五样")
        self.assertTrue(only(*KINDS, code=CHICK2, name="苗鸡").surely(["苗鸡"]))
        self.assertEqual("它是特殊的加多利，你点过名不抓。", skips.why(DORI))

    def test_two_lists_together(self):
        """点头的时候看到的那张，和现在的合起来。"""
        both = only("闪光") | Skips(frozenset({"星彩"}), (Row(DORI, "加多利", frozenset({"异色"})), Row(PIG, "猪古力", frozenset({"闪光"}))))
        self.assertEqual(Skips(frozenset({"星彩"}), (Row(DORI, "加多利", frozenset({"闪光", "异色"})), Row(PIG, "猪古力", frozenset({"闪光"})))), both)
        self.assertTrue((only("闪光") | Skips(broken=True)).broken)
        self.assertTrue((Skips(broken=True) | only("闪光")).broken)
        self.assertEqual(1, len((only("闪光", code=CHICK, name="苗鸡") | only("异色", code=CHICK2, name="苗鸡")).rows))

    def test_words_on_the_list(self):
        self.assertEqual("没有点名不抓的，哪种特殊的都抓。", Skips().words())
        self.assertEqual("没有点名不抓的，哪种特殊的都抓。", only().words())
        skips = Skips(frozenset({"闪光星彩"}), only("闪光异色", "闪光").rows)
        self.assertEqual("不抓、只叫你来的：加多利的闪光、闪光异色；所有奇波的闪光星彩。", skips.words())
        self.assertIn("加多利（五种都算）", only(*KINDS).words())


class NameTests(unittest.TestCase):
    def test_one_set_of_names(self):
        self.assertEqual(set(hunt_loop.KINDS), set(KINDS))
        for kind in KINDS:
            self.assertEqual(kind, kind_of(kind))
        self.assertEqual(set(KINDS), {kind_of(kind) for kind in records.KINDS}, "记录里的写法也认得全")
        self.assertEqual(("闪光异色", "闪光星彩"), (kind_of("异色闪光"), kind_of("星彩闪光")))
        for odd in ("特殊", "", None, "SPECIAL", "金色", "闪光闪光"):
            self.assertEqual("", kind_of(odd))

    def test_what_the_plate_leaves_open(self):
        self.assertEqual(("异色", "闪光异色"), could_be("异色"))
        self.assertEqual(("星彩", "闪光星彩"), could_be("星彩"))
        self.assertEqual(("闪光",), could_be("闪光"))
        self.assertEqual((), could_be(""))
        self.assertEqual((), could_be("特殊"))

    def test_what_it_is_called(self):
        self.assertEqual(["异色加多利", "星彩加多利", "闪光加多利", "特殊的加多利"], [called("加多利", could_be(word)) for word in ("异色", "星彩", "闪光", "")])
        self.assertEqual("特殊奇波", called("", ()))
        self.assertEqual("异色奇波", called("", could_be("异色")))
        self.assertEqual("特殊的加多利", called("加多利", ("闪光", "星彩")))
        self.assertEqual("闪光异色加多利", called("加多利", ("闪光异色",)))


class TellTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(place_text, "portals", return_value={"xysg": (("唤雷遗迹", 0., 0.),)}))

    def one(self, how, **more):
        given = dict(mark="甲", region="xysg", x=120 / place_text.METERS_PER_PIXEL["xysg"], y=0., how=how, name="加多利", kinds=could_be("异色"))
        return Catch(**{**given, **more})

    WHERE = "它在新芽山谷，唤雷遗迹传送点东边 120 米。"

    def test_each_ending(self):
        maybe = OWNER.why(DORI, could_be("异色"))
        for told, one in (
                ("抓到了异色加多利，用掉 1 张卡。接着跑图。", self.one("caught", thrown=1)),
                ("异色加多利跑了，用掉 2 张卡，没抓到。接着跑图。", self.one("gone", thrown=2)),
                (f"碰到异色加多利，你点过名不抓，留给你。{self.WHERE}", self.one("spared")),
                (f"碰到异色加多利，你点过名不抓，留给你。{self.WHERE}", self.one("spared", why=only("异色").why(DORI, could_be("异色")))),
                (f"碰到异色加多利，也可能是你点过名的闪光异色，没有抓，留给你。{self.WHERE}", self.one("spared", why=maybe)),
                (f"碰到特殊的加多利，没看清是哪一种，说不定你点过名，没有抓，留给你。{self.WHERE}", self.one("spared", kinds=(), why=OWNER.why(DORI))),
                (f"碰到特殊的加多利。不抓的名单读不出来，没有抓，留给你。{self.WHERE}", self.one("spared", kinds=(), why=Skips(broken=True).why(DORI))),
                (f"有一只特殊的加多利没抓成，留给你：飞过去没再看到它。{self.WHERE}", self.one("left", kinds=(), why="飞过去没再看到它。")),
                (f"有一只特殊的加多利没抓成，留给你：飞过去没再看到它。{self.WHERE}用掉 1 张卡。", self.one("left", kinds=(), why="飞过去没再看到它", thrown=1)),
                (f"有一只特殊奇波没抓成，留给你。{self.WHERE}", self.one("left", name="", kinds=())),
                (f"投出去一张，没看清抓没抓到，请到奇波小屋里看一眼。{self.WHERE}", self.one("unsure", thrown=1)),
                (f"抓到了一只小岩蹄，用掉 1 张卡。游戏里不写它是不是闪光的，请到奇波小屋里看一眼是不是那只特殊的。{self.WHERE}",
                 self.one("unsure", thrown=1, why="抓到了一只小岩蹄，是头一次抓到的，可是没看清是不是特殊的那只。先停下，请到奇波小屋里看一眼。"))):
            with self.subTest(told):
                self.assertEqual(told, tell(one))

    def test_what_comes_next(self):
        """捡宝箱的路上抓的，后面接着捡宝箱，不是跑图。"""
        self.assertEqual("抓到了异色加多利，用掉 1 张卡。接着捡宝箱。", tell(self.one("caught", thrown=1), "接着捡宝箱"))
        self.assertEqual("异色加多利跑了，用掉 1 张卡，没抓到。接着捡宝箱。", tell(self.one("gone", thrown=1), "接着捡宝箱"))

    def test_no_cards_no_word_about_cards(self):
        for how in ("caught", "gone", "spared", "left"):
            self.assertNotIn("张", tell(self.one(how)))

    def test_plain_words_everywhere(self):
        """不写编号、不写坐标；一句话末尾只有一个句号；说不出地名就不说。"""
        for how in ("caught", "gone", "spared", "left", "unsure", "什么都不是"):
            for region in ("xysg", "nowhere"):
                for why in ("", "没走过去。", "没走过去", maybe := OWNER.why(DORI, could_be("异色"))):
                    said = tell(self.one(how, why=why, region=region))
                    with self.subTest(how=how, region=region, why=why):
                        self.assertIsNone(re.search(r"[A-Za-z_]|None|500133|。。|，，|：。|它在。|还说不出", said), said)
                        self.assertTrue(said.endswith("。"), said)
        self.assertTrue(maybe)


if __name__ == "__main__":
    unittest.main()
