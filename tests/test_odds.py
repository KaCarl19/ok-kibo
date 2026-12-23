"""特殊奇波概率（odds）和计算工具入口（channel/calc）。样本里的权重是编的；最后一组拿真库和源文件逐种核对，没有就跳过。"""
import json
import math
import statistics
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from src.kibo import odds
from src.kibo.channel import calc
from src.kibo.channel import knowledge as K
from tests.test_build_knowledge import builder, harvest


class MathTests(unittest.TestCase):
    def test_chance_divides_by_the_real_total(self):
        p, kinds = odds.chance({"普通": 98, "异色": 1, "闪光": 2})       # 合计 101，不是整数也照实除
        self.assertAlmostEqual(3 / 101, p)
        self.assertAlmostEqual(2 / 101, kinds["闪光"])

    def test_heads_needed_for_a_given_confidence(self):
        self.assertEqual(1, odds.heads_for(.5, .5))
        self.assertEqual(4, odds.heads_for(.5, .9))
        n = odds.heads_for(.001, .9)
        self.assertLess(.999 ** n, .1 + 1e-9)
        self.assertGreater(.999 ** (n - 1), .1)

    def test_batch_of_mixed_kibo(self):
        got = odds.batch([(3, {"普通": 90, "异色": 10}), (1, {"普通": 80, "闪光": 20})], per_hour=10, seen=5)
        self.assertAlmostEqual(.5, got["expect"])
        self.assertAlmostEqual(.125, got["chance"])
        self.assertAlmostEqual(8, got["one_in"])
        self.assertAlmostEqual(1 - .9 ** 3 * .8, got["any"])
        self.assertAlmostEqual(.8, got["hours"])
        self.assertAlmostEqual(odds.heads_for(.125, .9) / 10, got["hours_90"])
        self.assertAlmostEqual(.875 ** 5, got["none_yet"])
        self.assertAlmostEqual(got["chance"], sum(got["by_kind"].values()))

    def test_batch_that_never_turns_special(self):
        got = odds.batch([(2, {"普通": 100, "异色": 0})], per_hour=10, seen=5)
        self.assertEqual((0, None, None, 1), (got["chance"], got["one_in"], got["hours"], got["none_yet"]))


class SpecialOddsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        builder.build(harvest(Path(folder.name) / "harvest"), Path(folder.name) / "data", log=lambda *_: None)
        cls.root = Path(folder.name) / "data"

    def ask(self, *args, **kwargs):
        with patch.object(K.game_version, "outdated", return_value=None):
            got = odds.special_odds(*args, root=self.root, **kwargs)
        self.assertEqual({"ok", "summary", "data", "next"}, set(got))
        self.assertLessEqual(len(got["summary"]), K.CARD)
        json.dumps(got, ensure_ascii=False)
        return got

    def test_numbers_may_come_as_text(self):
        self.assertEqual(self.ask("团团兽", 240, 10), self.ask("团团兽", "240", "10"))
        self.assertEqual(self.ask("团团兽"), self.ask("团团兽", None, None))
        for wrong in ("很多", "inf", -1):
            self.assertEqual("bad_number", self.ask("团团兽", wrong)["data"]["status"])
        for long in ("群落" + "9" * 900, "团团兽" + "啊" * 900):
            self.ask(long)                       # 字数在 ask 里查

    def test_one_kind_of_kibo(self):
        got = self.ask("团团兽", per_hour=100, seen=100)
        daily, again = got["data"]["daily"], got["data"]["respawn"]
        self.assertAlmostEqual(.01, daily["chance"])
        self.assertAlmostEqual(.002, again["chance"])
        self.assertAlmostEqual(500, again["one_in"])
        self.assertAlmostEqual(5, again["hours"])
        self.assertAlmostEqual(.99 ** 100, daily["none_yet"])
        self.assertAlmostEqual(.005, daily["by_kind"]["异色"])
        self.assertEqual(4, got["data"]["heads"])                    # 不出特殊的群落和站着不动的不算
        self.assertAlmostEqual(.04, daily["expect"])
        for part in ("4 点整图刷新：1%，100 只出一只；野外 4 只，平均每天出 0.04 只特殊", "打掉再重生：0.2%，500 只出一只",
                     "按每小时 100 只：打重生平均 5 小时，九成把握 11.51 小时", "100 只全没有的机会：4 点那批 36.6%，打重生 81.9%"):
            self.assertIn(part, got["summary"])

    def test_loose_name_and_whole_line(self):
        self.assertIn("按最像的「团团兽」", self.ask("团兽兽")["summary"])
        got = self.ask("圆圆兽", family=True)
        self.assertEqual(["团团兽", "圆圆兽"], [m["name"] for m in got["data"]["line"]])
        self.assertAlmostEqual(.01, got["data"]["daily"]["chance"])

    def test_one_group(self):
        got = self.ask("群落0")
        self.assertAlmostEqual(.04, got["data"]["daily"]["expect"])
        self.assertAlmostEqual(1 - .99 ** 4, got["data"]["daily"]["any"])
        self.assertAlmostEqual(.008, got["data"]["respawn"]["expect"])
        self.assertIn("4 只", got["summary"])
        never = self.ask("群落1")
        self.assertTrue(never["ok"])
        self.assertIn("这一群不会出特殊", never["summary"])
        half = self.ask("群落2")                                      # 两组各一半，其中一组不出特殊
        self.assertAlmostEqual(.5, half["data"]["heads"])
        self.assertFalse(self.ask("群落99")["ok"])

    def test_whole_map(self):
        got = self.ask("新芽山谷")
        self.assertAlmostEqual(5.5, got["data"]["heads"])              # 群落0 四只，群落2 半只，群落5 一只
        self.assertAlmostEqual(.055, got["data"]["daily"]["expect"])
        self.assertAlmostEqual(.011, got["data"]["respawn"]["expect"])
        self.assertEqual({"heads": 3, "hidden": 1, "expect_if_counted": .03, "verified": False},
                         {k: round(v, 6) if type(v) is float else v for k, v in got["data"]["standing"].items()})
        self.assertAlmostEqual(.055, self.ask("xysg")["data"]["daily"]["expect"])

    def test_overview_without_a_name(self):
        got = self.ask()
        self.assertEqual(3, got["data"]["species"])
        self.assertAlmostEqual(.01, got["data"]["daily"]["median"])
        self.assertAlmostEqual(.002, got["data"]["respawn"]["highest"])

    def test_unverified_rules_are_named_not_used(self):
        for name in ("团团兽", "群落0", "新芽山谷", ""):
            got = self.ask(name)
            self.assertIn("没核实", got["summary"], name)
            self.assertTrue(all("没核实" in text for text in got["data"]["not_counted"]), name)

    def test_long_answers_still_keep_every_line(self):
        for name in ("团兽兽", "群落0", "新芽山谷"):
            text = self.ask(name, per_hour=12345, seen=98765)["summary"]
            self.assertIn("没核实", text)
            self.assertIn("全没有的机会", text)
            self.assertNotIn("more", text)              # 这个工具没有「更多」可加
        with patch.object(K.game_version, "outdated", return_value=35700001):
            text = odds.special_odds("团兽兽", 12345, 98765, root=self.root)["summary"]
        self.assertIn("没核实", text)
        self.assertIn("游戏已是", text)
        self.assertLessEqual(len(text), K.CARD)

    def test_nothing_is_guessed(self):
        flat = self.ask("扁扁兽")
        self.assertFalse(flat["ok"])
        self.assertEqual("no_odds", flat["data"]["status"])
        self.assertEqual("not_found", self.ask("没有这种东西")["data"]["status"])
        self.assertFalse(self.ask("团团兽", per_hour=-3)["ok"])
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual("no_data", odds.special_odds("团团兽", root=folder)["data"]["status"])


class CalcTests(unittest.TestCase):
    def test_special_odds_is_listed_with_units(self):
        tool = next(t for t in calc.listing() if t["name"] == "special_odds")
        self.assertTrue(tool["about"])
        units = {p["name"]: p["unit"] for p in tool["params"]}
        self.assertEqual("只/小时", units["per_hour"])
        self.assertEqual("只", units["seen"])
        json.dumps(tool, ensure_ascii=False)

    def test_call_fixes_simple_mistakes_and_says_so(self):
        seen = {}
        tool = calc.Tool("试算", "测试用", (calc.Param("count", "number", "几只", "只"), calc.Param("deep", "boolean", "细算", default=False)),
                         lambda **given: seen.update(given) or K.reply(True, "好"))
        with patch.dict(calc.TOOLS, {}, clear=True):
            calc.register(tool)
            got = calc.call("试算", count="12", deep="true", colour="红")
            self.assertEqual({"count": 12., "deep": True}, seen)
            self.assertEqual(["colour"], got["data"]["ignored"])
            for wrong in ("很多", "nan", "inf", float("nan"), True):
                self.assertIn("要填数字，单位：只", calc.call("试算", count=wrong)["summary"], wrong)
            self.assertIn("还缺 count", calc.call("试算")["summary"])
            self.assertIn("能用的有：试算", calc.call("没有的工具")["summary"])
            with self.assertRaises(ValueError):
                calc.register(tool)                                   # 重名
            with self.assertRaises(ValueError):
                calc.register(calc.Tool("太多", "", tuple(calc.Param(f"p{i}", "number", "") for i in range(5)), print))

    def test_call_reaches_special_odds(self):
        with patch.object(K, "base", return_value=None):
            self.assertEqual("no_data", calc.call("special_odds", name="团团兽")["data"]["status"])


def raw():
    """真库是拿哪个目录建的；目录还在就能拿源文件核对。"""
    try:
        note = json.loads((K.game_data.ROOT / K.base().version / "knowledge.json").read_text(encoding="utf-8"))
        root = Path(note["harvest"])
        return root if (root / "world/world/kibo_special.json").is_file() else None
    except (OSError, ValueError, KeyError, AttributeError):
        return None


@unittest.skipUnless(raw(), "本机没有资料库或源文件")
class RealOddsTests(unittest.TestCase):
    """数字全从源文件现算，测试里不写游戏里的数。"""

    @classmethod
    def setUpClass(cls):
        cls.weights = {s["id"]: (s["refresh_daily_ppm"], s["refresh_once_ppm"])
                       for s in json.loads((raw() / "world/world/kibo_special.json").read_bytes())["species"] if s["refresh_daily_ppm"]}

    @staticmethod
    def special(weights):
        return 1 - weights["普通"] / sum(weights.values())

    def test_every_species_matches_the_source(self):
        for code, pair in self.weights.items():
            got = odds.special_odds(str(code))["data"]
            for key, weights in zip(("daily", "respawn"), pair):
                self.assertAlmostEqual(self.special(weights), got[key]["chance"], 12, code)

    def test_overview_matches_the_source(self):
        got = odds.special_odds()["data"]
        self.assertEqual(len(self.weights), got["species"])
        for i, key in enumerate(("daily", "respawn")):
            values = [self.special(pair[i]) for pair in self.weights.values()]
            self.assertAlmostEqual(statistics.median(values), got[key]["median"], 12)
            self.assertAlmostEqual(min(values), got[key]["lowest"], 12)
            self.assertAlmostEqual(max(values), got[key]["highest"], 12)

    def test_map_totals_match_a_plain_count_of_the_spawn_points(self):
        totals = defaultdict(lambda: [0., 0.])
        for p in json.loads((raw() / "gapfill/world/world/spawn_points.json").read_bytes()):
            if p["random"]:
                lists = p["random"].get("after_condition") or p["random"]["by_time"]
                share = {(g["group"], part["time"]): g["prob"] / len(lists) for part in lists for g in part["groups"]}
                rows = [(share[s["group"], s["time"]], s) for s in p["species"] if (s["group"], s["time"]) in share and not s["group_no_special"]]
            else:
                rows = [(1., s) for s in p["species"]] if not p["no_special"] else []
            for count, s in rows:
                for i, weights in enumerate(self.weights.get(s["pet"], ())):
                    totals[p["scene"]][i] += count * self.special(weights)
        for scene, (code, _) in K.MAPS.items():
            got = odds.special_odds(code)["data"]
            for i, key in enumerate(("daily", "respawn")):             # 首领另有一套权重，差得很少
                self.assertTrue(math.isclose(totals[scene][i], got[key]["expect"], rel_tol=.005), (code, key))


if __name__ == "__main__":
    unittest.main()
