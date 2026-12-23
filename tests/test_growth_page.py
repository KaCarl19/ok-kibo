"""配队养成那一页一次要算的全部：读到的文件和本机资料有没有、好不好，都得给得出一份；换一关不用把养成也重算一遍。名字和数字全是编的。"""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.kibo.battle import roster as rosters
from src.kibo.growth import mine as M, page as P
from src.kibo.petbox import store as boxes
from src.kibo.records import BEIJING
from tests import test_battle_roster as battle_sample
from tests.test_growth_data import GOLD, RED1, SAMPLE

NOW = datetime(2026, 12, 22, 17, tzinfo=BEIJING)
KIBOS = {str(i): {"name": name, "next": None, "line": "1", "echo": "3:52", "factors": ["62", "61"], "attrs": ["攻"]} for i, name in ((901, "风团子"), (902, "亮团子"))}


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.packs = P.Packs(self.root / "packs", self.root / "now.json", self.root / "roster.json", self.root / "petbox.sqlite")

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), "utf-8")

    def growth(self):
        factors = {"61": {"name": "勇气·优良", "text": "加一。", "fruit": "3:54"}, "62": {"name": "勇气·卓越", "text": "加二。", "fruit": "3:55"}}
        stages = [*SAMPLE["stages"], {**SAMPLE["stages"][2], "id": "boss:9", "name": "材料·木桩大会 一", "recommend": 60}]
        heroes = {"1": {**SAMPLE["heroes"]["1"], "name": "阿扇"}, "2": {**SAMPLE["heroes"]["2"], "name": "小旗"}, "3": {**SAMPLE["heroes"]["3"], "name": "灯灯"}}
        self.write("packs/7/growth.json", {**SAMPLE, "meta": {"schema": 1, "version": "7"}, "heroes": heroes, "kibos": KIBOS, "factors": factors, "stages": stages})

    def battle(self):
        self.write("packs/7/battle.json", battle_sample.sample())

    def seen(self, **more):
        rows = {"阿扇": [{"kind": "角色", "name": "阿扇", "now": {"level": 4, "rank": 1, "filled": []}}, {"kind": "奇波", "name": "风团子", "now": {"level": 3}}]}
        self.write("now.json", {"at": "2026-12-22 16:00:00", "goals": rows, "stock": {GOLD: 10 ** 7, RED1: 2}, "kibo": [], "missing": [], **more})
        self.write("roster.json", {"characters": [{"id": 1, "level": 60}, {"id": 2, "level": 60}, {"id": 3, "level": 60}], "kibo": None})

    def work(self, **more):
        return self.packs.work(M.Mine(**more), NOW)


class PageTests(Base):
    def test_nothing_on_this_computer(self):
        made = self.work()
        self.assertEqual((False, False, None, None, ()), (made.growth, made.battle, made.sheet, made.answer, made.fights))

    def test_only_one_of_the_two_packs(self):
        self.growth()
        self.seen()
        made = self.work(wishes=[{"hero": "1", "goal": "cap", "own": {}}])
        self.assertTrue(made.growth and made.sheet.ok and not made.battle)
        self.assertEqual((), made.fights)

    def test_never_read(self):
        self.growth()
        self.battle()
        made = self.work()
        self.assertEqual("", made.sheet.seen.at)
        self.assertEqual(["1", "2", "3"], [key for key, _name in made.heroes], "没读过也能选人，自己填")

    def test_broken_reading_is_like_never_read(self):
        self.growth()
        for broken in ("{", '{"at": 5}'):
            (self.root / "now.json").write_text(broken, "utf-8")
            with self.assertLogs("src.kibo.growth.page", "WARNING"):
                self.assertEqual("", self.work().sheet.seen.at)

    def test_todays_stages_come_with_the_team(self):
        """今天要刷的那一关，配队那边直接就是它，不用再找一遍。"""
        self.growth()
        self.battle()
        self.seen()
        stages = {**json.loads((self.root / "packs/7/growth.json").read_text("utf-8")), "recipes": []}
        stages["stages"] = [row for row in stages["stages"] if row["id"] in ("boss:9", "daily:1")]
        self.write("packs/7/growth.json", stages)
        made = self.work(wishes=[{"hero": "1", "goal": "own", "own": {"filled": 4}}], set={"reach": 60})
        self.assertEqual([("材料·木桩大会 一", 501)], [tuple(one) for one in made.near])
        self.assertEqual(501, made.answer.id)
        self.assertEqual(503, self.work(fight={"id": 503, "tier": None}).answer.id, "自己选过的听自己的")

    def test_changing_the_fight_does_not_work_out_the_plan_again(self):
        self.growth()
        self.battle()
        self.seen()
        mine = M.Mine(wishes=[{"hero": "1", "goal": "cap", "own": {}}])
        first = self.packs.work(mine, NOW)
        with patch.object(P.today, "work_out", side_effect=AssertionError("又算了一遍")):
            mine.fight = {"id": 503, "tier": None}
            again = self.packs.work(mine, NOW)
        self.assertIs(first.sheet, again.sheet)
        self.assertEqual(503, again.answer.id)

    def test_a_new_pack_is_noticed(self):
        """资料后来才放好：重新找一遍就有了，不用重开软件。"""
        self.assertFalse(self.work().growth)
        self.growth()
        self.assertTrue(self.work().growth)


class PetTests(Base):
    """奇波带谁、因子怎么搭：照游戏自带的推荐；读过仓库的写在第几间。"""

    def card(self, **more):
        self.growth()
        self.battle()
        self.seen()
        return self.work(wishes=[{"hero": "1", "goal": "own", "own": {"level": 9}, **more}]).pets[0]

    def test_what_the_game_says(self):
        card = self.card()
        self.assertEqual(("阿扇", ("风团子", 3), ("风团子", "亮团子"), 6), (card.hero, card.has, card.wish, card.gap))
        self.assertEqual((("卓越", ("勇气",)), ("优良", ("勇气",))), card.factors)
        self.assertEqual("风团子", card.of)
        self.assertEqual(("家园果树",), card.fruit)

    def test_where_it_is(self):
        with patch.object(P, "_boxed", lambda _path, _facts: {"风团子": (3, 4, 48), "没用的": (1, 1, 1)}):
            self.assertEqual((("风团子", 3, 4, 48),), self.card().boxed)

    def test_the_users_list_is_only_read(self):
        """只看，不建表，也不动用户的文件。"""
        self.assertEqual({}, P._boxed(self.root / "没有.sqlite", None))
        self.assertFalse((self.root / "没有.sqlite").exists())
        broken = self.root / "petbox.sqlite"
        broken.write_bytes(b"not a database")
        with self.assertLogs("src.kibo.growth.page", "WARNING"):
            self.assertEqual({}, P._boxed(broken, None))
        self.assertEqual(b"not a database", broken.read_bytes())

    def test_a_real_list(self):
        from src.kibo.petbox.data import Book
        facts = Book({"version": "7", "per_box": 30, "species": [{"id": 5, "name": "风团子"}]})
        with patch.object(rosters, "PATH", self.root / "x"):
            book = boxes.Store(self.root / "petbox.sqlite", facts)
        book.take({3: [boxes.Sight(3, 4, {"species": (5, 1.), "level": (20, 1.)}), boxes.Sight(3, 9, {"species": (5, 1.), "level": (48, 1.)})]})
        book.close()
        self.assertEqual({"风团子": (3, 9, 48)}, P._boxed(self.root / "petbox.sqlite", facts), "好几只的写等级最高的")


if __name__ == "__main__":
    unittest.main()
