"""挂机单子用卡整张点一次头（src/kibo/list_cards.py、docs/spec/list-cards.md）：管多久、管几张、什么时候作废。账写在临时文件里，不碰游戏。"""
import json
import re
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from src.kibo import capture_plan as plan, catch_cards, catch_skips, list_cards as cards
from src.kibo.capture_cards import BLUE, GOLD, PURPLE, RAINBOW, WHITE
from src.kibo.capture_plan import Book, Purse, Refused, Rules, Target
from src.kibo.catch_cards import Pick, Picks
from src.kibo.catch_skips import Row, Skips, could_be
from tests.test_capture_plan import EASY, FINE, FLAWLESS, GREAT, MINE, PLAIN, PRECIOUS, at

LIST = "单子甲"


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.now = Path(folder.name) / "capture_log.jsonl", at("2027-01-01 23:00")
        self.who = Mock(tag="甲号")
        for what in (patch.object(catch_skips, "PATH", Path(folder.name) / "kibo_skips.json"), patch.object(catch_cards, "PATH", Path(folder.name) / "kibo_cards.json"),
                     patch.object(plan, "PATH", self.path), patch.object(plan.account, "at", return_value=self.who), patch.dict(catch_skips._told, clear=True),
                     patch.dict(cards._ended, clear=True), patch.dict(plan._tickets, clear=True)):
            self.enterContext(what)
        self.faces = self.enterContext(patch.object(plan, "faces", return_value={}))
        self.settings = Rules()

    def clock(self):
        return self.now

    def book(self):
        return Book(self.path, clock=self.clock)

    def draft(self, **change):
        return cards.draft(**{**dict(list=LIST, where=("跑图", "反复打奇波"), cap=PURPLE, each=3, total=6, rules=self.settings), **change})

    def give(self, **change):
        return cards.give(self.draft(**change), self.book(), self.clock)

    def lend(self, nod, of=LIST, **change):
        return cards.lend(nod, of, self.settings, self.book(), self.clock, who="这一趟路上碰到的特殊奇波", **change)

    def purse(self, nod, **change):
        return Purse(self.lend(nod, **change), lambda: self.settings, self.book(), clock=self.clock)

    def throw(self, purse, id="甲", key=PLAIN, result="escaped", special="异色", code=EASY, **more):
        one = purse.spend(key, Target(id, code, special=special), .5, **more)
        if result:
            purse.settle(one, result)
        return one

    def left(self, nod):
        return nod.look(self.book(), self.clock)

    def lines(self):
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def restart(self):
        """软件重开：内存里的都没了，单子和账本还在。"""
        plan._tickets.clear()
        cards._ended.clear()


class WordsTests(Case):
    def test_says_everything_he_agrees_to(self):
        catch_skips.save(MINE)
        catch_cards.save(Picks((Pick(EASY, "猪古力", "异色", FLAWLESS),)))
        text = self.draft(marks=("捡蛋", "捡宝箱"), until=at("2027-01-03 08:00")).text(10)
        for word in ("打算抓：做这张单子的时候（跑图、反复打奇波）碰到的特殊奇波", "普通的一张都不投", "捡蛋、捡宝箱的时候碰到的，只记下位置", "「普通的星结卡」", "「卓然的星结卡」",
                     "每只最多 3 张，整张单子一共最多 6 张", "重复做几遍也一共这么多", "一天最多 10 张", "不停下来问你", "猪古力的闪光异色", "无瑕的星结卡",
                     "北京时间 1 月 3 日 08:00", "换了号马上作废", "随时能收回", "不能撤回", "幻彩卡不会用"):
            self.assertIn(word, text)
        self.assertIsNone(re.search("[A-Za-z_]|None|  ", text))

    def test_a_list_done_once_says_nothing_about_repeating(self):
        text = self.draft().text(10)
        for word in ("重复", "北京时间", "只记下位置，不去抓"):
            self.assertNotIn(word, text)
        self.assertNotIn("鎏光", text, "最高只许用到紫卡")

    def test_why_there_is_nothing_to_agree_to(self):
        for change, word in ((dict(cap=GOLD + 1), "最高用到"), (dict(cap=-1), "最高用到"), (dict(cap=True), "最高用到"), (dict(each=0), "每只"), (dict(each=plan.MOST_EACH + 1), "每只"),
                             (dict(total=0), "整张单子"), (dict(total=cards.MOST + 1), "整张单子"), (dict(total=2.), "整张单子"), (dict(where=()), "没有会去抓"),
                             (dict(until=float("nan")), "时间"), (dict(rules=Rules(per_day=0)), "每天")):
            with self.subTest(change), self.assertRaisesRegex(Refused, word):
                self.draft(**change)
        self.assertEqual(2, self.draft(each=5, total=2).each, "一只的不会比整张的还多")
        self.faces.return_value = None
        with self.assertRaisesRegex(Refused, "图样"):
            self.draft()

    def test_today_used_up_does_not_stop_him_planning_for_tonight(self):
        """单子多半是排给过了 4 点的：今天的卡用完了照样能点头。"""
        for _ in range(10):
            self.book().begin(PLAIN, target="别的")
        self.assertEqual(6, self.left(self.give())[0])

    def test_unreadable_lists_are_not_guessed(self):
        for path, word in ((catch_skips.PATH, "不抓的名单"), (catch_cards.PATH, "指定用哪种卡")):
            path.write_text("坏的", encoding="utf-8")
            with self.subTest(word), self.assertLogs(catch_skips.logger, "WARNING"), self.assertRaisesRegex(Refused, word):
                self.draft()
            path.unlink()


class GiveTests(Case):
    def elsewhere(self, do):
        caught = []

        def sneak():
            try:
                do()
            except PermissionError as error:
                caught.append(error)
        thread = threading.Thread(target=sneak)
        thread.start()
        thread.join()
        return len(caught)

    def test_only_the_user_can_agree_and_only_the_interface_lends(self):
        draft, nod = self.draft(), self.give()
        self.assertEqual(1, self.elsewhere(lambda: cards.give(draft, self.book(), self.clock)))
        self.assertEqual(1, self.elsewhere(lambda: self.lend(nod)))
        self.assertEqual(0, self.elsewhere(lambda: cards.end(nod, cards.BACK, self.book())), "收回只会少用，哪里都行")

    def test_a_draft_is_not_a_nod(self):
        with self.assertRaisesRegex(Refused, "没点过头"):
            self.lend(self.draft())

    def test_nobody_known_yet(self):
        """只管现在这个号，所以没认出过号的点不了。"""
        self.who.tag = ""
        with self.assertRaisesRegex(Refused, "哪个游戏号"):
            self.give()

    def test_the_account_that_was_on_when_he_read_it(self):
        """清单摊着的时候换了游戏号：他看的是甲号的，不能把头给到乙号上，花乙号的卡。"""
        shown = self.draft()
        self.who.tag = "乙号"
        self.assertNotEqual(shown, self.draft(), "重列一遍就对不上")
        with self.assertRaisesRegex(Refused, "另一个游戏号"):
            cards.give(shown, self.book(), self.clock)
        self.assertFalse(self.path.exists(), "账上没有记")
        self.who.tag = "甲号"
        self.assertEqual("甲号", cards.give(shown, self.book(), self.clock).who)

    def test_read_before_anyone_was_known(self):
        """摊开的时候还没认出是哪个号，点的时候认出来了：说不准是不是他看的时候那个，请他重看。"""
        self.who.tag = ""
        shown = self.draft()
        self.who.tag = "甲号"
        with self.assertRaises(Refused):
            cards.give(shown, self.book(), self.clock)

    def test_too_late_to_agree(self):
        with self.assertRaisesRegex(Refused, "已经过了"):
            self.give(until=self.now)

    def test_cannot_be_written_down(self):
        with patch.object(Book, "_add", side_effect=OSError("盘满了")), self.assertLogs("src.kibo.list_cards", "WARNING"), self.assertRaisesRegex(Refused, "记不上"):
            self.give()

    def test_agreeing_is_not_a_card(self):
        self.give()
        self.assertEqual(0, self.book().used())
        self.assertEqual(0, self.book().used(""))


class SavedTests(Case):
    def test_comes_back_with_the_saved_list(self):
        catch_skips.save(MINE)
        catch_cards.save(Picks((Pick(EASY, "猪古力", "异色", FLAWLESS),)))
        nod = self.give(until=at("2027-01-03 08:00"))
        saved = json.loads(json.dumps(nod.row(), ensure_ascii=False))
        self.restart()
        again = cards.Nod.of(saved)
        self.assertEqual(nod, again)
        self.assertEqual((6, ""), self.left(again)[:2])

    def test_anything_odd_is_no_nod(self):
        row = self.give().row()
        for bad in (None, [], "甲", {}, {**row, "cap": "紫卡"}, {**row, "cap": GOLD + 1}, {**row, "total": True}, {**row, "each": 99}, {**row, "total": -1}, {**row, "id": ""}, {**row, "who": ""},
                    {**row, "until": "明天"}, {**row, "skips": {"schema": 9}}, {**row, "picks": {**row["picks"], "rows": [{"code": "", "name": "", "kind": "", "card": RAINBOW}]}},
                    {**row, "had": []}, {**row, "多": 1}, {name: row[name] for name in row if name != "skips"}):
            self.assertIsNone(cards.Nod.of(bad), bad)
        self.assertIsNotNone(cards.Nod.of(row))

    def test_a_changed_file_gets_nothing(self):
        """点头时的条件在账本里另有一份：存着的单子改了，就不算他点过的那一个。"""
        nod = self.give()
        for change in (dict(total=60), dict(cap=GOLD), dict(until=self.now + 9e6), dict(id="别的"), dict(list="单子乙")):
            more = cards.Nod.of({**nod.row(), **change})
            with self.subTest(change), self.assertRaises(Refused):
                self.lend(more, more.list)
        self.lend(nod)

    def test_the_ledger_is_gone(self):
        nod = self.give()
        self.path.unlink()
        with self.assertRaisesRegex(Refused, "账上找不到"):
            self.lend(nod)


class EndTests(Case):
    def stopped(self, nod, purse, words):
        """已经在做的那一样也马上不投，一行都不多记。新的凭证也换不到。"""
        before = len(self.lines())
        self.assertEqual(0, purse.left("甲")[0])
        with self.assertRaisesRegex(Refused, words):
            self.throw(purse)
        with self.assertRaisesRegex(Refused, words):
            self.lend(nod)
        self.assertEqual(before, len(self.lines()))

    def test_taken_back_counts_at_once_even_while_aiming(self):
        nod = self.give()
        purse, waiting = self.purse(nod), self.lend(nod)
        flying = self.throw(purse, result="")
        cards.end(nod, cards.BACK, self.book())
        self.stopped(nod, purse, "收回")
        with self.assertRaisesRegex(Refused, "收回"):
            plan.peek(waiting, self.clock)
        with self.assertRaisesRegex(Refused, "收回"):
            Purse(waiting, Rules, self.book(), clock=self.clock)
        purse.settle(flying, "caught")                      # 已经投出去的照样记结果
        self.assertEqual("caught", self.lines()[-1]["result"])
        self.restart()                                      # 单子没来得及存：账上写着，重开也不算
        with self.assertRaisesRegex(Refused, "收回"):
            self.lend(nod)

    def test_taken_back_while_the_disk_is_full(self):
        nod = self.give()
        purse = self.purse(nod)
        with patch.object(Book, "_add", side_effect=OSError("盘满了")), self.assertLogs("src.kibo.list_cards", "WARNING"):
            cards.end(nod, cards.BACK, self.book())
        self.stopped(nod, purse, "收回")

    def test_done(self):
        nod = self.give()
        purse = self.purse(nod)
        cards.end(nod, cards.DONE, self.book())
        self.stopped(nod, purse, "做完")
        cards.end(nod, cards.BACK, self.book())             # 头一个缘故算数
        self.restart()
        self.stopped(nod, purse, "做完")

    def test_the_time_he_chose(self):
        nod = self.give(until=at("2027-01-03 08:00"))
        purse = self.purse(nod)
        self.now = at("2027-01-03 08:00") - 1
        purse = self.purse(nod)
        self.throw(purse)
        self.now += 1
        self.stopped(nod, purse, "定的时间")

    def test_another_account_and_back(self):
        nod = self.give()
        purse = self.purse(nod)
        self.who.tag = "乙号"
        self.stopped(nod, purse, "游戏号")
        self.who.tag = "甲号"
        self.stopped(nod, purse, "游戏号")

    def test_cannot_tell_who_for_a_moment(self):
        """眼下认不出的先不投，认出来了还算。"""
        nod = self.give()
        purse = self.purse(nod)
        self.who.tag = ""
        self.assertEqual(0, purse.left("甲")[0])
        self.who.tag = "甲号"
        self.assertEqual(3, purse.left("甲")[0])

    def test_unreadable_ledger(self):
        nod = self.give()
        purse = self.purse(nod)
        with patch.object(Path, "read_bytes", side_effect=PermissionError("占着")), self.assertLogs("src.kibo", "WARNING"):
            self.assertEqual((0, True), (purse.left("甲")[0], "读不出来" in purse.left("甲")[1]))
            with self.assertRaisesRegex(Refused, "读不出来"):
                self.lend(nod)

    def test_another_list(self):
        with self.assertRaisesRegex(Refused, "另一张单子"):
            self.lend(self.give(), "单子乙")


class GoneTests(Case):
    def test_not_knowing_who_just_now_is_not_the_end(self):
        """重新打开软件、还没认出号的那一会儿：先不投，可是头还在；换了号、到时候了才是真的没了。"""
        nod = self.give(until=self.now + 3600)
        self.assertEqual("", nod.gone(self.clock))
        self.who.tag = ""
        self.assertEqual(("", cards.UNSEEN), (nod.gone(self.clock), nod.off(self.clock)))
        self.who.tag = "乙号"
        self.assertEqual(cards.OTHER, nod.gone(self.clock))
        later = self.give()
        self.assertEqual("", later.gone(self.clock))
        cards.end(later, cards.BACK, self.book())
        self.assertEqual(cards.BACK, later.gone(self.clock))


class CountTests(Case):
    def test_one_nod_many_tickets_one_total(self):
        nod = self.give(each=2, total=5)
        first = self.purse(nod)
        for id in "甲甲乙":
            self.throw(first, id)
        second = self.purse(nod)
        self.assertEqual(2, second.offer.most)
        self.assertEqual((0, 1, 2), tuple(second.left(id)[0] for id in "甲乙丙"), "换了一样，一只用过几张接着数")
        self.throw(second, "丙")
        self.throw(second, "丙")
        for purse in (first, second):                       # 先拿到的那个卡包也得知道别处用掉了
            self.assertRegex(purse.left("丁")[1], "整张单子")
            with self.assertRaisesRegex(Refused, "整张单子"):
                self.throw(purse, "丁")
        with self.assertRaisesRegex(Refused, "整张单子"):
            self.lend(nod)
        self.assertEqual([nod.id] * 5, [row["nod"] for row in self.lines() if row["event"] == "throw"])

    def test_a_ticket_still_works_once_for_half_an_hour(self):
        nod = self.give()
        ticket = self.lend(nod)
        Purse(ticket, Rules, self.book(), clock=self.clock)
        with self.assertRaisesRegex(Refused, "已经用掉"):
            Purse(ticket, Rules, self.book(), clock=self.clock)
        ticket = self.lend(nod)
        self.now += 31 * 60
        with self.assertRaisesRegex(Refused, "太久"):
            plan.peek(ticket, self.clock)
        self.lend(nod)                                      # 头还在，再换一张就是

    def test_a_crash_gives_no_extra_cards(self):
        nod = self.give(each=3, total=4)
        purse = self.purse(nod)
        self.throw(purse, "甲", result="")                   # 投出去就崩了，没有结果
        self.throw(purse, "甲", result="back")               # 退回来的不算
        with self.path.open("ab") as stream:
            stream.write(b'{"id": "1-a", "at": "2027-01-01 23:0')        # 断电写坏的半行，多半也是一张
        self.restart()
        again = cards.Nod.of(nod.row())
        self.assertEqual(2, self.left(again)[0])
        self.assertEqual(2, self.purse(again).left("甲")[0])

    def test_half_a_line_from_before_is_not_his(self):
        self.path.write_bytes(b'{"id": "1-a", "at": "2027\n')
        self.assertEqual(6, self.left(self.give())[0])

    def test_over_four_in_the_morning(self):
        """一天几张过了 4 点重新算，整张单子的、一只身上的不重新算，软件重开也一样。"""
        self.settings = Rules(per_day=3)
        nod = self.give(each=2, total=5)
        purse = self.purse(nod)
        for id in "甲甲乙":
            self.throw(purse, id)
        self.assertRegex(purse.left("丙")[1], "每天")
        self.now = at("2027-01-02 04:01")
        self.restart()
        purse = self.purse(nod)
        self.assertEqual((0, 1, 2), tuple(purse.left(id)[0] for id in "甲乙丙"))
        self.assertEqual(2, self.left(nod)[0])

    def test_a_new_one_in_the_same_place_starts_over(self):
        nod = self.give(each=2)
        self.throw(self.purse(nod))
        self.throw(self.purse(nod), result="caught")
        self.assertEqual(2, self.purse(nod).left("甲")[0])
        self.assertEqual(4, self.left(nod)[0])

    def test_other_catches_do_not_use_his_list_up(self):
        """单子等着的时候他自己点「抓眼前这一只」：算今天的，不算单子的。"""
        nod = self.give()
        offer = plan.offer("眼前这只", None, self.settings, self.book())
        own = Purse(plan.agree(offer, self.clock), lambda: self.settings, self.book(), clock=self.clock)
        self.throw(own)
        self.assertEqual((6, 1), (self.left(nod)[0], self.book().used()))
        self.assertNotIn("nod", self.lines()[-2])


class RuleTests(Case):
    def test_his_list_says_which_cards_not_the_page(self):
        """那一页写着最高蓝卡、每只 1 张；单子上点的是紫卡、每只 3 张，照单子的。"""
        self.settings = Rules(cap=BLUE, each=1)
        purse = self.purse(self.give())
        self.assertEqual((PURPLE, 3), (purse.rules().cap, purse.rules().each))
        self.throw(purse, key=GREAT)                        # 紫卡
        with self.assertRaisesRegex(Refused, "清单"):
            self.throw(purse, key=FLAWLESS)
        self.assertEqual(2, purse.left("甲")[0])

    def test_lowering_the_page_afterwards_counts_raising_does_not(self):
        purse = self.purse(self.give(each=2))
        self.settings = Rules(cap=WHITE)
        with self.assertRaisesRegex(Refused, "白卡"):
            self.throw(purse, key=PRECIOUS)
        self.settings = Rules(each=1)
        self.throw(purse)
        self.assertEqual(0, purse.left("甲")[0])
        self.settings = Rules(cap=GOLD, each=9)
        self.assertEqual(1, purse.left("甲")[0])
        with self.assertRaisesRegex(Refused, "清单"):
            self.throw(purse, key=FLAWLESS)
        self.settings = Rules(per_day=1)
        self.assertRegex(purse.left("甲")[1], "每天")

    def test_lowered_before_the_next_ticket(self):
        nod = self.give()
        self.settings = Rules(cap=WHITE, each=0)
        with self.assertRaisesRegex(Refused, "每只"):
            self.lend(nod)
        self.settings = Rules(cap=WHITE)
        self.assertEqual((PLAIN,), self.purse(nod).offer.cards)

    def test_never_the_rainbow_never_an_ordinary_one(self):
        purse = self.purse(self.give(cap=GOLD))
        with self.assertRaisesRegex(Refused, "幻彩"):
            self.throw(purse, key=RAINBOW)
        with self.assertRaisesRegex(Refused, "普通"):
            self.throw(purse, special="")
        self.assertEqual(1, len(self.lines()), "只有点头那一行")

    def test_what_he_named_stays_left_alone(self):
        catch_skips.save(MINE)
        nod = self.give()
        catch_skips.save(Skips(rows=(Row(EASY, "猪古力", frozenset({"星彩"})),)))
        self.restart()
        purse = self.purse(cards.Nod.of(nod.row()))
        for kinds in ("异色", "星彩"):                        # 点头时的、后来加的，都不抓
            with self.subTest(kinds), self.assertRaisesRegex(Refused, "点过名"):
                self.throw(purse, kinds=could_be(kinds))
        self.throw(purse, kinds=("闪光",))

    def test_the_card_he_picked(self):
        catch_cards.save(Picks((Pick(EASY, "猪古力", "异色", FLAWLESS),)))
        nod = self.give(cap=WHITE)
        self.restart()
        purse = self.purse(cards.Nod.of(nod.row()))
        with self.assertRaisesRegex(Refused, "清单"):
            self.throw(purse, kinds=("异色",))
        self.throw(purse, key=FLAWLESS, kinds=("异色",))
        catch_cards.save(Picks())
        with self.assertRaisesRegex(Refused, "刚去掉"):
            self.throw(purse, key=FLAWLESS, kinds=("异色",))

    def test_only_the_mimics(self):
        offer = plan.peek(self.lend(self.give(), codes=(EASY,), mimics=True), self.clock)
        self.assertEqual(((EASY,), True), (offer.codes, offer.mimics))

    def test_the_old_kind_of_nod_is_untouched(self):
        offer = plan.offer("眼前这只", None, self.settings, self.book())
        self.assertIsNone(offer.nod)
        purse = Purse(plan.agree(offer, self.clock), lambda: self.settings, self.book(), clock=self.clock)
        purse.spend(FINE, Target("甲", EASY), .5)             # 当面点的，普通的照旧能抓
        self.assertEqual(replace(offer, nod=None), purse.offer)


if __name__ == "__main__":
    unittest.main()
