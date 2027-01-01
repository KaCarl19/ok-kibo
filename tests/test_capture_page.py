"""投出去以后画面停住（2027-01-01 实机 20270101_070108，闪光萤萤 31 级）：写着 STARLINK、放着过场、介绍页正打开，这时候六秒多没有一张新画面。
其实抓到了，软件却说「还没看到结果」，账上记成没看清。假世界借 test_capture_hands 的。"""
import unittest
from unittest.mock import patch

import tests.test_capture_hands as world
from src.tasks import capture_hands as hands
from tests.test_capture_hands import Field, Kibo

STILL = getattr(hands, "STILL_S", 30.)
GAME, FEED = True, False                            # 停的是整个游戏（里面的时间也不走）；只是没有新画面，游戏照走
LIVE = (.7, 1.4, GAME), (3.8, 1.5, GAME), (8.2, 2.4, GAME), (11.4, 6.2, GAME)         # 照存下来的图的时刻：第七秒半写 STARLINK，第十一秒半起停了六秒多


class Still(world.Case):
    def still(self, field, *stops, **more):
        """投出去几秒以后停几秒：(几秒以后, 停几秒, GAME 还是 FEED)。停着的时候要画面，要不到。"""
        port, stops, real = world.Port(field, self.CARDS, **more), [*stops], None
        real = port.shot

        def rest(seconds, game):
            if not game:
                return field.run(field.t + seconds)
            field.t += seconds
            field.words = tuple((start + seconds, end + seconds, text) for start, end, text in field.words)
            if field.card:
                field.card["at"] += seconds

        def shot(after, wait):
            if stops and field.throws and after < 1e9 and field.t >= (start := field.throws[0]["t"] + stops[0][0]):
                if after < start and stops[0][2] is FEED:          # 真快手一直在取画面：停住以前最后那一张还没看过的，要了就给
                    return world.play.Shot(frame := field.frame(), start, port.gate(frame))
                left = max(0., start + stops[0][1] - field.t)
                rest(min(wait, left), stops[0][2])
                if wait < left:
                    return None
                stops.pop(0)
                wait -= left
            return real(after, wait)
        port.shot = shot
        return port

    def results(self):
        return [row["result"] for row in self.rows("result")]

    def go(self, field, *stops, ways=None, halt=lambda: "", **more):
        self.path.unlink(missing_ok=True)
        end = self.catch(field, port=self.still(field, *stops, **more), ways=ways or hands.MANUAL, halt=halt, low=True, solo=True)
        self.assertEqual((1, 1, 1), (end.thrown, len(field.throws), self.mine.book.used()), end.why)
        self.assertEqual(1, self.port.names().count("throw"))
        return end


class PageTests(Still):
    def test_the_first_of_january(self):
        """照那一回的时刻。游戏自己停了六秒多，介绍页才打开：抓到了。闪光的、异色的都一样。"""
        for ways in (hands.SLOW, hands.Ways(), hands.MANUAL):
            for special in ("闪光", "异色"):
                with self.subTest(ways=ways, special=special):
                    end = self.go(Field(Kibo(special=special, metres=7.), fate="caught", new=True), *LIVE, ways=ways)
                    self.assertEqual(("caught", True, False), (end.how, end.page, end.unsure), end.why)
                    self.assertEqual("抓到了，是头一次抓到的奇波。", end.why)
                    self.assertEqual(["caught"], self.results())

    def test_the_list_may_not_throw_any_more(self):
        """卡还在飞的时候，整张单子点的头到时候了、他点了「先别抓了」：只是不许再投，这一张照样看到底、记账。他叫停的才早点走。"""
        why = "到了你定的时间，这张单子不再用卡。"
        for stops in (LIVE, [(4., 10., GAME)]):
            with self.subTest(stops):
                field = Field(Kibo(special="异色", metres=7.), fate="caught", new=True)
                with patch.object(world.plan.Purse, "off", lambda _purse: why if field.throws else ""):
                    end = self.go(field, *stops, halt=lambda: why if field.throws else "")
                self.assertEqual(("caught", True, False, ["caught"]), (end.how, end.page, end.unsure, self.results()), end.why)

    def test_the_page_stands_still(self):
        """介绍页停稳以后一动不动，十秒、二十几秒才有一张新画面，或者再也没有：停稳以前那一张上写着，就是抓到了。"""
        for long in (10., 25., 1e6):
            for stops in (((7.6, long, FEED),), ((.7, 2., GAME), (4., 2., GAME), (11.6, long, FEED))):
                with self.subTest(long=long, stops=stops):
                    field = Field(Kibo(special="异色"), fate="caught", new=True)
                    end = self.go(field, *stops)
                    self.assertEqual(("caught", True, ["caught"]), (end.how, end.page, self.results()), end.why)
                    self.assertLess(field.t - field.throws[0]["t"], 60.)

    def test_the_page_came_after_it_had_given_up(self):
        """停得太久，结果先记成没看清；收尾的时候看到它停在介绍页上，就照页上写的改过来。"""
        long = STILL + 3.
        end = self.go(Field(Kibo(special="异色"), fate="caught", new=True), (6., long, GAME))
        self.assertEqual(("caught", True, False, "抓到了，是头一次抓到的奇波。"), (end.how, end.page, end.unsure, end.why))
        self.assertEqual(["unknown", "caught"], self.results())
        self.assertEqual("caught", self.mine.book.today()[0]["result"])

    def test_the_late_page_says_it_was_somebody_else(self):
        """那一页上写的是别的奇波：不能因为停在介绍页上就说抓到了它。"""
        for text, how in ((lambda text: text.replace("异色", ""), "escaped"), (lambda text: text.replace("异色嘟噜", "猪古力"), "escaped"), (lambda text: text.replace("异色嘟噜", ""), "left")):
            field = Field(Kibo(special="异色"), fate="caught", new=True)
            field.spoil["text"] = text
            with self.subTest(how=how):
                end = self.go(field, (6., STILL + 3., GAME))
                self.assertEqual((how, True), (end.how, end.page), end.why)
                self.assertNotIn("caught", [row["result"] for row in self.rows("result") if not row.get("wrong")])

    def test_a_shiny_one_next_to_a_plain_one(self):
        """旁边挨过同一种普通的，页上又不写是不是闪光的：照旧说没看清是哪只，不因为画面停过就当抓到了。"""
        field = Field(Kibo(special="闪光", metres=7.), Kibo(right=20., metres=9.), fate="caught", new=True)
        end = self.go(field, *LIVE)
        self.assertEqual(("left", True), (end.how, end.page), end.why)
        self.assertIn("没看清是不是特殊的那只", end.why)

    def test_the_plain_one_took_the_card(self):
        """旁边同一种普通的挡了卡，闪光的还好好站在那里：画面停过几回、最后停在介绍页上，也不能说抓到了它。"""
        for right, stops in ((20., LIVE), (40., LIVE), (40., ((6., STILL + 3., GAME),)), (20., ((.7, 2., GAME), (4., 2., GAME), (11.6, 1e6, FEED)))):
            field = Field(Kibo(special="闪光", metres=7.), Kibo(right=right, metres=9.), fate="caught", new=True)
            left_button = field.left_button
            field.left_button = lambda field=field, left_button=left_button: left_button() or field.card.update(who=field.kibos[1])
            with self.subTest(right=right, stops=stops):
                self.path.unlink(missing_ok=True)
                end = self.catch(field, purse=self.purse(field, each=1, most=1), port=self.still(field, *stops), ways=hands.MANUAL, low=True, solo=True)
                self.assertTrue(field.kibos[0].here)
                self.assertNotEqual("caught", end.how, end.why)


class UnclearTests(Still):
    def test_it_never_moves_again(self):
        """一直没有新画面：有个头，到头就停；写过 STARLINK 的说多半抓到了，账上还是没看清，不说抓到了。"""
        for stops, word in (((5.2, 1e6, GAME), "写着星结成功"), ((6.1, 1e6, GAME), "写着星结成功")):
            with self.subTest(stops=stops):
                field = Field(Kibo(special="异色"), fate="caught", new=True)
                end = self.go(field, stops)
                self.assertEqual(("left", True, ["unknown"]), (end.how, end.unsure, self.results()), end.why)
                self.assertIn(word, end.why)
                self.assertIn("多半是抓到了", end.why)
                self.assertIn("奇波小屋", end.why)
                self.assertLess(field.t - field.throws[0]["t"], STILL + 20.)

    def test_one_card_less_and_it_is_gone(self):
        """什么字都没认到，只知道卡少了一张、它不见了：说多半，账上没看清。停住的、没停的都一样。"""
        for stops in ((), ((9.5, 1e6, GAME),)):
            field = Field(Kibo(special="异色"), fate="caught")
            field.spoil["text"] = ""
            with self.subTest(stops=stops):
                end = self.go(field, *stops)
                self.assertEqual(("left", ["unknown"]), (end.how, self.results()))
                self.assertIn("卡少了一张，它也不见了，多半是抓到了", end.why)
                self.assertIn("也可能是跑掉了", end.why)

    def test_two_special_ones(self):
        """旁边还有另一只特殊的：写着星结成功也分不清是哪只，不说多半。"""
        field = Field(Kibo(special="异色", metres=7.), Kibo(right=25., metres=9., special="星彩"), fate="caught")
        end = self.go(field, (5.2, 1e6, GAME))
        self.assertEqual(("left", ["unknown"]), (end.how, self.results()))
        self.assertIn("分不清抓到的是哪只", end.why)
        self.assertNotIn("多半", end.why)

    def test_too_early_to_say(self):
        """才三秒：它还在卡里，会不会挣脱不知道，不说多半。"""
        end = self.go(Field(Kibo(special="异色"), fate="calm"), (3., 1e6, GAME))
        self.assertEqual(("left", ["unknown"]), (end.how, self.results()))
        self.assertNotIn("多半", end.why)
        self.assertIn("还没看到结果", end.why)

    def test_it_ran_away_just_before(self):
        """停住以前写着它跑了：不能说多半抓到了。"""
        end = self.go(Field(Kibo(special="异色"), fate="fled"), (5.2, 1e6, GAME))
        self.assertEqual(("left", ["unknown"]), (end.how, self.results()))
        self.assertIn("写着它跑了", end.why)
        self.assertNotIn("多半是抓到了", end.why)

    def test_he_stops_it_while_it_stands_still(self):
        """等着的时候他点了停止：马上停，不等满。"""
        field = Field(Kibo(special="异色"), fate="caught", new=True)
        field.on_tick = lambda: field.throws and setattr(self.port_of(), "stop_at", field.throws[0]["t"] + 9.)
        self.port_of = lambda: self.port
        self.path.unlink(missing_ok=True)
        self.port = self.still(field, (5.2, 1e6, FEED))
        end = self.catch(field, port=self.port, ways=hands.MANUAL, low=True, solo=True)
        self.assertTrue(end.why.startswith("你点了停止。刚投出去一张，还没看到结果"), end.why)
        self.assertLess(field.t - field.throws[0]["t"], 9. + hands.WAIT_S)

    def test_standing_still_before_the_throw_is_as_it_was(self):
        """没投的时候画面停住，还是等几秒就收场：宽限只给投出去以后看结果的那一阵。"""
        field = Field(Kibo(special="异色"))
        port = world.Port(field, self.CARDS)
        port.dark_at = 100.8
        end = self.catch(field, port=port)
        self.assertEqual([], field.throws)
        self.assertIn("停住", end.why)
        self.assertLess(field.t, 100.8 + 2 * (hands.FROZEN_S + hands.THAW_S) + 2.)


if __name__ == "__main__":
    unittest.main()
