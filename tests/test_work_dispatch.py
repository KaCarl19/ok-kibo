"""照清单派驻家园这件作业：点过头才做、只有界面给得出凭证、随时叫停都说得清换到哪了。手接在 test_home_dispatch 的假家园上。"""
import json
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from src.kibo.channel import work
from src.kibo.home import dispatch, read
from src.kibo.home.data import NoHomeData
from tests.test_home_dispatch import EYES, FakeGame, layout, small, wood
from tests.test_work import FakeHands


class GameHands(FakeHands):
    """手接在假家园上：点、按、拖都是真的，画面就是假家园自己。stop：第几次等的时候用户点了停止。"""

    def __init__(self, game, stop=None):
        super().__init__(picture=game)
        self.game, self.stop, self.fresh, self.naps = game, stop, True, 0

    def picture(self):
        self.fresh = self.game.tick()
        return self.game

    def key(self, name, hold=.05):
        super().key(name, hold)
        self.game.do(dispatch.Step("按键", key=name))

    def spot(self, x, y, what=""):
        super().spot(x, y, what)
        self.game.do(dispatch.Step("点", at=(x, y)))

    def aside(self):
        super().aside()
        self.game.do(dispatch.Step("让开"))

    def pull(self, start, end, what=""):
        super().pull(start, end, what)
        self.game.do(dispatch.Step("拖", at=start, to=end))

    def sleep(self, seconds):
        super().sleep(seconds)
        self.naps += 1
        if self.stop is not None and self.stop(self):
            raise work.Halted("已经停下了。")


class DispatchErrandTests(unittest.TestCase):
    def setUp(self):
        self.folder, self.went, self.nod, self.tag = Path(self.enterContext(tempfile.TemporaryDirectory())), [], True, "一号"
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {})], [wood(1, 30), wood(2, 20), wood(3, 50), wood(4, 40)])
        self.card, self.game = dispatch.offer(layout(home, n1="中枢第 3 只", n2="中枢第 4 只"), home), FakeGame(home, random.Random(5))
        for patch in (mock.patch.object(work, "go", lambda hands, need: self.went.append(need)), mock.patch.object(work, "HOME_FILE", self.folder / "now.json"),
                      mock.patch.object(dispatch, "MOVES", self.folder / "moves.json"), mock.patch.object(read, "load_icons", lambda: None),
                      mock.patch.object(dispatch.account, "at", lambda: SimpleNamespace(tag=self.tag)), mock.patch("src.kibo.consent.given", lambda *what: self.nod and what == dispatch.FIRST),
                      mock.patch.multiple(dispatch, **EYES), mock.patch.multiple(read, page=lambda game, *_: game.where(), STILL={}),
                      mock.patch.dict(read.READERS, {"read_buildings": lambda game, *_: game.tiles()})):
            self.enterContext(patch)
        raw = {"level": 3, "buildings": [{"id": f"砍树点（第 {n} 座）", "name": 2, "pets": f"中枢第 {n} 只"} for n in (1, 2)],
               "pets": [wood(1, 30), wood(2, 20), wood(3, 50), wood(4, 40)]}
        (self.folder / "now.json").write_text(json.dumps({"at": "那时候", "home": raw, "missing": []}, ensure_ascii=False), encoding="utf-8")

    def go(self, ticket=None, **more):
        hands = GameHands(self.game, **more)
        report = work.begin("home_dispatch", hands, {"ticket": dispatch.agree(self.card) if ticket is None else ticket})
        return hands, report

    def saved(self):
        return [one["pets"] for one in json.loads((self.folder / "now.json").read_text(encoding="utf-8"))["home"]["buildings"]]

    def test_does_the_list_and_goes_back(self):
        hands, report = self.go()
        self.assertTrue(report.ok, report.text)
        self.assertEqual((self.went, [house.pet.id for house in self.game.houses.values()]), (["home", "world"], ["中枢第 3 只", "中枢第 4 只"]))
        self.assertEqual((self.saved(), report.missing, hands.ends), (["中枢第 3 只", "中枢第 4 只"], (), ""))
        self.assertEqual((hands.sent.count(("spot", *dispatch.YELLOW)), self.game.sent["精确派驻"], self.game.bad), (2, 2, []))
        self.assertIn("已经换好 2 处", report.text)
        self.assertTrue([line for line in hands.said if line.startswith("第 2 处，共 2 处：")])
        self.assertTrue(work.KINDS["home_dispatch"].changes)
        self.assertEqual(work.KINDS["home_dispatch"].options, ("ticket",))

    def test_nothing_moves_without_a_nod(self):
        ticket, self.nod = dispatch.agree(self.card), False
        hands, report = self.go(ticket)
        self.assertEqual((report.ok, hands.sent, self.went), (False, ["release"], []))
        self.assertIn("点头", report.text)
        self.nod = True                                     # 没用掉的凭证还在
        self.assertTrue(self.go(ticket)[1].ok)
        for used in (ticket, "随便写的"):
            hands, report = self.go(used)
            self.assertEqual((report.ok, hands.sent), (False, ["release"]))
            self.assertIn("没有给你点过头", report.text)

    def test_another_account_once_the_game_is_up(self):
        """游戏没开的时候点的：进去了才认得出是哪个号，这时候凭证早就验过了。"""
        with mock.patch.object(work, "go", lambda hands, need: (self.went.append(need), setattr(self, "tag", "二号"))):
            hands, report = self.go()
        self.assertEqual((report.ok, hands.sent, self.went, self.saved()), (False, ["release"], ["home"], ["中枢第 1 只", "中枢第 2 只"]))
        self.assertIn("另一个游戏号", report.text)

    def test_no_ticket_and_no_icons_stop_before_the_game(self):
        self.assertIn("没有给你点过头", work.begin("home_dispatch", GameHands(self.game), {}).text)
        ticket = dispatch.agree(self.card)
        with mock.patch.object(read, "load_icons", side_effect=NoHomeData("要先跑 tools/build_home_icons.py")):
            hands, report = self.go(ticket)
        self.assertEqual((report.ok, hands.sent, self.went), (False, ["release"], []))
        self.assertIn("没有认家园用的小图", report.text)
        self.assertNotIn("tools", report.text)
        self.assertTrue(self.go(ticket)[1].ok)                # 没动过游戏的，凭证还能用

    def test_a_small_window_is_told_so(self):
        """不到 1080 高，派驻页上的奇波认不出：别一处一处白跑，也别让他猜。"""
        self.game.shape = 900, 1600, 3
        hands, report = self.go()
        self.assertEqual((report.ok, hands.sent, self.went), (False, ["release"], ["home"]))
        self.assertIn("1920×1080", report.text)

    def test_a_newer_look_at_home_is_not_written_over(self):
        """点了头以后又看过一遍家园，「中枢第 3 只」已经是另一只了。"""
        ticket, path = dispatch.agree(self.card), self.folder / "now.json"
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["home"]["pets"][2]["species"] += 1
        path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
        self.assertTrue(self.go(ticket)[1].ok)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), saved)

    def test_stopped_halfway_says_how_far(self):
        """第一处换好、第二处还没点的时候叫停；刚点下去还没看到结果的时候叫停。"""
        hands, report = self.go(stop=lambda hands: self.game.sent["精确派驻"] == 1 and self.game.sent["一格奇波"] == 2)
        self.assertEqual((report.ok, hands.ends, self.saved()), (False, "已经换好 1 处。", ["中枢第 3 只", "中枢第 2 只"]))
        self.assertIn("没换的：砍树点（第 2 座）", dispatch.story())
        self.assertEqual(self.went, ["home"])                # 停下时人在哪就留在哪

    def test_stopped_right_after_the_click(self):
        hands, report = self.go(stop=lambda hands: self.game.sent["精确派驻"] == 1)
        self.assertFalse(report.ok)
        self.assertIn("「砍树点（第 1 座）」点过「精确派驻」，没看到成没成", hands.ends)
        self.assertEqual((self.saved(), [move.number for move in dispatch.undo().moves]), (["中枢第 1 只", "中枢第 2 只"], [1]))

    def test_a_strange_box_is_left_for_the_user(self):
        real = self.game.put
        self.game.put = lambda: (real(), setattr(self.game, "asked", "是否消耗星石？"), self.game.later.clear(), self.game.go(dispatch.ASKING))
        hands, report = self.go()
        self.assertEqual((report.ok, self.went, self.game.page, hands.ends), (False, ["home"], dispatch.ASKING, ""))
        self.assertIn("是否消耗星石", report.text)

    def test_taking_back_the_nod_stops_the_next_one(self):
        hands, report = self.go(stop=lambda hands: self.game.sent["精确派驻"] == 1 and setattr(self, "nod", False))
        self.assertEqual((report.ok, self.game.sent["精确派驻"], self.went), (False, 1, ["home", "world"]))
        self.assertIn("收回", report.text)


if __name__ == "__main__":
    unittest.main()
