"""照清单整理仓库这件作业：点过头才做、只有界面给得出凭证、名额先占上再还回来、随时叫停都说得清做到哪了。手接在 test_petbox_hands 的假小屋上。"""
import json
from pathlib import Path
import random
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from src.kibo import nod
from src.kibo.channel import work
from src.kibo.petbox import data, hands as moves, plan, read, rules, store
from tests import test_petbox_hands as fake
from tests.test_work import FakeHands


class GameHands(FakeHands):
    """手接在假小屋上，画面就是假小屋自己。stop：每等一次问一遍，是真的就当用户点了停止。"""

    def __init__(self, game, stop=None):
        super().__init__(picture=game)
        self.game, self.stop, self.fresh = game, stop, True

    def picture(self):
        self.fresh = self.game.tick()
        return self.game

    def key(self, name, hold=.05):
        super().key(name, hold)
        self.game.do(moves.Step("按键", key=name))

    def spot(self, x, y, what=""):
        super().spot(x, y, what)
        act = "点" if what else moves.LOCK if (x, y) == moves._at(moves.BIG_LOCK) else moves.LET_GO         # 会改仓库的两下没有说明
        self.game.do(moves.Step(act, what, (x, y)))

    def aside(self):
        super().aside()
        self.game.do(moves.ASIDE)

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.stop is not None and self.stop():
            raise work.Halted("已经停下了。")


class WarehouseErrandTests(unittest.TestCase):
    def setUp(self):
        self.version = self.enterContext(mock.patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))
        self.folder, self.went, self.tag, self.sieve = Path(self.enterContext(tempfile.TemporaryDirectory())), [], "一号", read.HOUSE
        real, self.path = store.Store, self.folder / "petbox.sqlite"
        self.real = real
        for patch in (mock.patch.object(work, "go", lambda hands, need: self.went.append(need)),
                      mock.patch.object(work, "_unsift", lambda hands: self.sieve),
                      mock.patch.object(plan, "home_first", return_value=fake.kit.ready()), mock.patch.object(work, "saved_home", return_value=None),
                      mock.patch.object(moves, "NOTES", self.folder / "hands.json"), mock.patch.object(moves, "PROVEN", True),
                      mock.patch.object(data, "load", lambda: fake.BOOK), mock.patch.object(read, "load_icons", lambda: fake.ICONS),
                      mock.patch.object(store, "Store", lambda facts=None: real(self.path, facts)),
                      mock.patch.object(nod.account, "at", lambda: SimpleNamespace(tag=self.tag)),
                      mock.patch.multiple(moves, **fake.EYES), mock.patch.object(read, "read_detail", lambda game, *_, **__: game.detail())):
            self.enterContext(patch)

    def house(self, op, homes):
        """仓库读过一遍，出好了清单。"""
        homes = {place: fake.Beast(n, **looks) for n, (place, looks) in enumerate(homes.items(), 1)}
        now, box = time.time(), store.Store(facts=fake.BOOK)
        self.addCleanup(box.close)
        box.wipe()
        fake.kit.fill(box, *(fake.kit.sight(*place, duty=one.duty or "idle", **one.cells()) for place, one in homes.items()), at=now)
        self.box, self.sheet = box, plan.make(box.snapshot(), fake.BOOK, fake.OFF if op == "release" else fake.GOOD, fake.kit.ready())[op]
        self.game = fake.FakeBox(homes, random.Random(3))
        self.game.box, self.game.quirk = 1, SimpleNamespace(**fake.CALM)
        return self.game

    def go(self, ticket=None, **more):
        hands = GameHands(self.game, **more)
        return hands, work.begin("warehouse_do", hands, {"ticket": nod.agree(self.sheet) if ticket is None else ticket})

    def untouched(self, hands, report, went=()):
        """游戏里一下都没点，名额也没占着。"""
        self.assertEqual((False, list(went), 0), (report.ok, self.went, self.box.released_today()))
        self.assertFalse([one for one in hands.sent if isinstance(one, tuple)])
        return report.text

    RARE = {(1, 2): {"special": 1}, (2, 9): {"special": 2, "level": 5}, (1, 3): {}}
    PLAIN = {(1, 2): {}, (2, 9): {"level": 5}, (1, 3): {"locked": True}}

    def test_new_version_after_entering_house_does_not_lock(self):
        self.house("lock", self.RARE)
        self.version.side_effect = lambda: ("zh-CN", None if self.went else 36930472)
        self.assertIn("版本", self.untouched(*self.go(), went=("kibo_house",)))

    def test_locks_everyone_on_the_list_and_goes_back(self):
        game = self.house("lock", self.RARE)
        hands, report = self.go()
        self.assertEqual((True, "锁好 2 只。", ()), (report.ok, report.text, report.missing))
        self.assertEqual((["kibo_house", "world"], "", [], 2), (self.went, hands.ends, game.bad, game.sent["大锁"]))
        self.assertEqual([(1, 2), (2, 9)], [place for place, one in game.homes.items() if one.locked])
        self.assertEqual([True, True], [self.box.pet(item.pet).known("locked") for item in self.sheet.items])
        self.assertTrue([line for line in hands.said if line.startswith("第 2 只，共 2 只：点开")])
        self.assertIn("锁好 2 只。", moves.story())
        self.assertEqual((True, ("ticket",)), (work.KINDS["warehouse_do"].changes, work.KINDS["warehouse_do"].options))

    def test_lets_go_of_the_list_and_keeps_the_books(self):
        game = self.house("release", self.PLAIN)
        hands, report = self.go()
        self.assertEqual((True, [(1, 3)], []), (report.ok, list(game.homes), game.bad))
        self.assertIn("放掉 2 只", report.text)
        self.assertEqual((2, [(1, 3)]), (self.box.released_today(), [(pet.box, pet.slot) for pet in self.box.pets()]))
        self.assertIn("数量对不上", plan.make(self.box.snapshot(), fake.BOOK, fake.OFF, fake.kit.ready())["release"].note)          # 重新看过仓库，才出得了下一张

    def test_not_yet_past_the_last_sheet(self):
        """最后那张单子还没核对过的时候：走到那里退出来，名额还回去。"""
        self.house("release", self.PLAIN)
        with mock.patch.object(moves, "PROVEN", False):
            hands, report = self.go()
        self.assertEqual((False, 3, 0, ["kibo_house", "world"]), (report.ok, len(self.game.homes), self.box.released_today(), self.went))
        self.assertIn("放生还没开放", report.text)

    def test_the_home_is_looked_up_again_before_going(self):
        """点头以后又看过一遍家园，还有更好的没换：不进游戏，名额也不占。"""
        self.house("release", self.PLAIN)
        with mock.patch.object(plan, "home_first", return_value=rules.Needs(first="家园还有 3 只换上去更好")):
            self.assertIn("家园还有 3 只换上去更好", self.untouched(*self.go()))

    def test_nothing_moves_without_a_nod(self):
        self.house("lock", self.RARE)
        ticket = nod.agree(self.sheet)
        self.assertTrue(self.go(ticket)[1].ok)
        for used in (ticket, "随便写的", ""):
            self.went.clear()
            self.assertIn("没有给你点过头", self.untouched(*self.go(used)))
        self.assertIn("没有给你点过头", work.begin("warehouse_do", GameHands(self.game), {}).text)
        self.assertIn("好几分钟以前", self.untouched(*self.go(nod.agree(self.sheet, lambda: time.time() - 301))))
        old = nod.agree(self.sheet)
        nod.withdraw(old)
        self.assertIn("没有给你点过头", self.untouched(*self.go(old)))

    def test_the_gate_before_letting_go(self):
        """点了头以后，又把其中一只标了「别动」；清单后来改过一个字。"""
        self.house("release", self.PLAIN)
        ticket = nod.agree(self.sheet)
        self.box.pin(self.sheet.items[0].pet)
        text = self.untouched(*self.go(ticket))
        self.assertIn("你标了别动", text)
        self.assertRegex(text, "第 1 间第 2 格")
        self.assertNotIn("屋第", text)

    def test_today_is_full(self):
        self.house("release", self.PLAIN)
        self.box.save_settings({"daily": 1})
        self.assertIn("超过今天的名额", self.untouched(*self.go()))

    def test_lists_it_cannot_do_yet(self):
        self.house("lock", self.RARE)
        self.sheet = moves.replace(self.sheet, op="relocate")
        self.assertIn("还不会替你做", self.untouched(*self.go()))

    def test_no_icons_stop_before_the_game(self):
        self.house("lock", self.RARE)
        ticket = nod.agree(self.sheet)
        with mock.patch.object(read, "load_icons", lambda: None):
            self.assertIn("没有认奇波用的资料或者小图", self.untouched(*self.go(ticket)))
        self.assertTrue(self.go(ticket)[1].ok)                          # 没动过游戏的，凭证还能用

    def test_another_account_once_the_game_is_up(self):
        for op, homes in (("release", self.PLAIN), ("lock", self.RARE)):
            with self.subTest(op):
                self.house(op, homes)
                self.tag = "一号"
                self.went.clear()
                with mock.patch.object(work, "go", lambda hands, need: (self.went.append(need), setattr(self, "tag", "二号"))):
                    self.assertIn("另一个游戏号", self.untouched(*self.go(), went=["kibo_house"]))

    def test_the_list_file_is_closed_while_the_game_starts(self):
        """换了游戏号要把整个文件夹挪走，这个文件开着就挪不动。"""
        self.house("release", self.PLAIN)
        self.box.close()
        moved = self.path.with_name("挪走了.sqlite")

        def go(hands, need):
            self.path.rename(moved).rename(self.path)
            raise work.Halted("到这里就够了")
        with mock.patch.object(work, "go", go):
            self.assertEqual("到这里就够了", self.go()[1].text)

    def test_a_small_window_is_told_so(self):
        self.house("release", self.PLAIN)
        self.game.shape = 900, 1600, 3
        self.assertIn("1920×1080", self.untouched(*self.go(), went=["kibo_house"]))

    def test_a_filter_that_stays_on(self):
        self.house("release", self.PLAIN)
        self.sieve = read.SIFTED
        self.assertIn("开着筛选", self.untouched(*self.go(), went=["kibo_house"]))

    def test_the_game_never_came_up(self):
        """没走到奇波小屋：先占的名额还回去。"""
        self.house("release", self.PLAIN)
        with mock.patch.object(work, "go", mock.Mock(side_effect=work.Halted("走不到奇波小屋"))):
            self.assertEqual("走不到奇波小屋", self.untouched(*self.go()))

    def test_stopped_while_choosing(self):
        self.house("release", self.PLAIN)
        hands, report = self.go(stop=lambda: len(self.game.picked) == 2)
        self.assertEqual((False, "一只都没放。游戏里还选着 2 只，不想放就点右下角的叉退出来。", ["kibo_house"]), (report.ok, hands.ends, self.went))
        self.assertEqual((0, 3), (self.box.released_today(), len(self.box.pets())))

    def test_stopped_right_after_the_last_click(self):
        """点下去了还没看到结果就叫停：说不准放没放掉，名额先占着，本机清单也不划掉。"""
        self.house("release", self.PLAIN)
        hands, report = self.go(stop=lambda: self.game.freed)
        self.assertEqual((False, 2, 3), (report.ok, self.box.released_today(), len(self.box.pets())))
        self.assertIn("有 2 只没看清放没放成，请重新看一遍奇波仓库", hands.ends)
        self.assertEqual({moves.HOT}, {row["state"] for row in json.loads(moves.NOTES.read_text(encoding="utf-8"))["rows"]})

    def test_a_strange_box_is_left_for_the_user(self):
        self.house("lock", self.RARE)
        hands, report = self.go(stop=lambda: self.game.sent["大锁"] == 1 and setattr(self.game, "ask", fake.STRANGE))
        self.assertEqual((False, ["kibo_house"], fake.STRANGE, ""), (report.ok, self.went, self.game.ask, hands.ends))
        self.assertIn("没见过的框", report.text)

    def test_books_that_cannot_be_kept_do_not_hide_the_real_reason(self):
        self.house("release", self.PLAIN)
        with mock.patch.object(work, "go", mock.Mock(side_effect=work.Halted("走不到奇波小屋"))), \
                mock.patch.object(self.real, "close_release", side_effect=OSError("盘满了")), self.assertLogs(work.logger, "ERROR"):
            self.assertEqual("走不到奇波小屋", self.go()[1].text)


if __name__ == "__main__":
    unittest.main()
