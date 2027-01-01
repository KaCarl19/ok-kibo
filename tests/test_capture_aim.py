"""近处的大个子、慢慢走着的、站在旁边的矮个子（2027-01-01 实机的星彩森境鹿：「投了四张都退回来」，其实左键一下都没按）。假世界借 test_capture_hands 的。"""
import json
import math
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import tests.test_capture_hands as world
from src.kibo import capture_plan as plan
from src.tasks import capture_hands as hands
from src.tasks.capture_hands import Tag

DEER, FAWN = "500209", "500207"                     # 森境鹿；旁边那种矮的（棕木鹿）
NAMES = {**world.NAMES, DEER: "森境鹿", FAWN: "棕木鹿"}
FACTS = replace(world.FACTS, species={**world.FACTS.species, DEER: (15000, 500), FAWN: (10000, 500)}, bodies={**world.FACTS.bodies, DEER: [1.8, 2.7], FAWN: [1., .9]})

# 2027-01-01 实机，投之前抬头的那两回，每一眼照真画面认出来的名牌：(SPECIAL 那行, 名字, 等级, 右边几度, 上面几度, 大小)。旁边一直没有高个子，也没有挡着的
LOOKS = {
    112: (("星彩", "森境展", 48, 0.6, 10.8, 0.97),),
    113: (("星彩", "森境鹿", 48, 2.1, 5.9, 0.97),),
    114: (("星彩", "森境鹿", 48, 1.4, 6.6, 0.95),),
    115: (("星彩", "森境鹿", 48, 1.5, 7.3, 0.99),),
    116: (("特殊", "", 48, 1.6, 2.8, 0.87),),
    117: (("星彩", "森", 48, 1.3, -1.2, 1.31),),
    118: (("", "", 48, 1.6, -1.3, 1.14),),
    119: (("星彩", "森境鹿", None, 2.3, -1.5, 0.98),),
    120: (("星彩", "森境鹿", 48, 3.1, -1.6, 0.79),),
    121: (("星彩", "森境鹿", 48, 4.4, -9.8, 0.99),),
    122: (("星彩", "森境鹿", 48, 5.3, -14.4, 1.04),),
    123: (("星彩", "森境鹿", 48, 6.7, -14.1, 1.05),),
    124: (("星彩", "森境鹿", 48, 7.1, -13.8, 1.04),),
    141: (("星彩", "森境鹿", 48, 0.8, 6.9, 1.07), ("", "棕木鹿", 46, 13.6, -5.0, 0.95),),
    142: (("星彩", "森境眉", None, 1.3, 2.7, 0.92), ("", "棕木鹿", 46, 14.0, -9.7, 1.02),),
    143: (("特殊", "", None, 1.2, 2.5, 1.04), ("", "棕木鹿", 46, 14.0, -9.7, 0.98),),
    144: (("星彩", "森境", 48, 1.1, 0.3, 1.14), ("", "棕木鹿", 46, 14.1, -11.7, 1.02),),
    145: (("星彩", "森境鹿", 48, 1.8, -10.2, 1.05),),
    146: (("星彩", "森境鹿", 48, 0.6, -12.8, 1.05),),
    147: (("星彩", "森境鹿", 48, -0.2, -13.2, 1.05),),
    148: (("星彩", "森境鹿", 48, -1.8, -13.6, 1.09),),
    149: (("星彩", "森境鹿", 48, -2.4, -14.0, 1.05),),
    150: (("星彩", "森境鹿", 48, -3.7, -14.3, 1.05),),
    151: (("星彩", "森境鹿", 48, -3.9, -10.1, 1.09),),
}


class Deer(world.Case):
    """平地上，离它五到九米；附近六十米内有叶冠驼，所以投之前要抬头看（low=False）。压住以后推镜头，头十度被游戏吃掉。"""

    def setUp(self):
        super().setUp()
        for name, value in (("NAMES", NAMES), ("FACTS", FACTS)):
            self.enterContext(patch.object(world, name, value))
        self.rows_ = []

    def go(self, field, **more):
        diary = SimpleNamespace(row=lambda **row: self.rows_.append(row), picture=lambda *_: None)
        self.field, purse = field, self.purse(field)
        self.path.unlink(missing_ok=True)
        self.rows_.clear()
        self.port = world.Port(field, self.CARDS)
        self.end = hands.catch(self.port, purse, plan.Target("它", special="星彩"), world.Eyes(field), names=NAMES, facts=FACTS, plus=plan.Plus(survey=0), diary=diary,
                               ways=hands.MANUAL, solo=True, **more)
        self.assertEqual(0, field.outside)
        return self.end

    def deer(self, metres=5., right=0., speed=0., fawns=(), **more):
        field = world.Field(world.Kibo(right, metres, DEER, 48, "星彩", low=.9), *[world.Kibo(way, far, FAWN, 46, low=1.3) for way, far in fawns], grip=10., odds=.65, **{"fate": "caught", **more})
        return world.circling(field, *field.kibos[:1], speed=speed) if speed else field


class AimTests(Deer):
    def test_standing_there(self):
        """站着不动，左右、后面有几只矮的：很快就投出去，一张中。"""
        for metres in (4., 5., 7., 9.):
            for fawns in ((), ((31., 6.),), ((22., 14.), (-25., 16.))):
                with self.subTest(metres=metres, fawns=fawns):
                    field = self.deer(metres, fawns=fawns)
                    self.assertEqual(("caught", 1), (self.go(field).how, len(field.throws)), self.end.why)
                    self.assertLess(field.throws[0]["t"], 130.)

    def test_walking_slowly_around_us(self):
        """一秒走一米，离得近，画面上就是一秒八到十度：身子两米多宽，照投，碰得到。"""
        for metres, speed in ((5., 8.), (5., -9.), (4., 10.), (7., 6.5)):
            with self.subTest(metres=metres, speed=speed):
                field = self.deer(metres, speed=speed)
                self.assertEqual(("caught", 1), (self.go(field).how, len(field.throws)), self.end.why)

    def test_running(self):
        """真跑起来的还是不投，话也照实说。"""
        field = self.deer(5., speed=20., follow=30.)
        self.go(field)
        self.assertEqual([], field.throws)
        self.assertRegex(self.end.why, "横着跑|没压住|没都压住|没看到|看丢")
        self.assertIn("没有投", self.end.why)

    def test_how_fast_is_too_fast(self):
        """看身子多宽、离多远：大的近的放宽，小的远的照旧一秒五度，再近也不超过十二度。"""
        for code, size, up, fast in ((DEER, 1., 10., 10.6), (DEER, 2.5, 20., 12.), (world.DUDU, 1., 6., 5.), (FAWN, 1., 6., 5.)):
            one = hands._Round(world.Port(world.Field(), ()), None, plan.Target("它", code=code, special="星彩"), None, NAMES, (), FACTS, plan.Plus(), None, ways=hands.MANUAL)
            one.sizes, one.loose = [size], 2.
            spot = one._body(Tag(0., up, size, 48, NAMES[code], "星彩"), "绿")._replace(right=0.)
            for pace, too in ((fast - .2, False), (fast + 1.5, True), (-fast - 1.5, True)):
                one.pace = pace
                with self.subTest(code=NAMES[code], size=size, pace=pace):
                    self.assertEqual(too, one._too_fast(spot))
            one.pace = 5.5
            self.assertTrue(one._too_fast(spot._replace(right=3.)), "准心都偏到身子边上了，还在走的不投")
            one.afar = True
            self.assertTrue(one._too_fast(spot), "十米外照标记认的，不知道多大")


class LookUpTests(Deer):
    def test_its_own_plate_after_the_camera_was_held(self):
        """压着它抬头，头十度被吃掉，名牌离算的地方远：写着它的名字、等级一样、没见过第二只的，头一眼就认，不白看几眼、不当成没看清。"""
        one = hands._Round(world.Port(world.Field(), ()), None, plan.Target("它", code=DEER, name="森境鹿", special="星彩"), None, NAMES, (), FACTS, plan.Plus(), None)
        one.level, mine, fawn = 48, Tag(1., 12., 1., 48, "森境鹿", "星彩"), Tag(30., 0., 1., 46, "棕木鹿", "")
        self.assertIs(mine, one._slid([fawn, mine]))
        for change in (dict(level=33), dict(name=""), dict(special="")):
            with self.subTest(change):
                self.assertIsNone(one._slid([mine._replace(**change)]))
        self.assertIsNone(one._slid([mine, mine._replace(right=20.)]), "有两只")
        one.many = True
        self.assertIsNone(one._slid([mine]))

    def test_as_it_was_read_that_morning(self):
        """抬头那几眼，画面正在转，名字、等级常常只认出半截：那是它自己，不是挨着的另一只。旧的写法把它当成别的，十六种看法（从哪一眼看起、一眼隔多久）里十二种说挡着。"""
        for start, step in [(start, step) for start in (111, 112, 140, 141) for step in (1.2, 1.5, 1.8, 2.)]:
            clock = SimpleNamespace(n=start, t=10.)
            port = SimpleNamespace(now=lambda: clock.t, stopped=lambda: "", shot=lambda *_: None, turn=lambda right, up: setattr(clock, "t", clock.t + .1) or 1.)
            one = hands._Round(port, None, plan.Target("它", code=DEER, name="森境鹿", special="星彩"), SimpleNamespace(tags=lambda frame, around=None: frame), NAMES, (), FACTS, plan.Plus(), None, ways=hands.MANUAL, solo=True)
            one.level, one.at, one.tagged, one.seen, one.sizes, one.tilt = 48, ((.6, 10.8) if start < 140 else (-.2, 13.3)), 10., 10., [1.], -5.

            def glance(one=one, clock=clock, step=step, top=124 if start < 140 else 150):
                clock.n, clock.t = clock.n + step, clock.t + .25
                one.seen = clock.t
                return [Tag(right, up, size, level, name, special) for special, name, level, right, up, size in LOOKS[min(int(clock.n), top)]], None          # 后面那几眼当时已经把镜头放下来了：照最高那一眼算
            one._glance = glance
            with self.subTest(start=start, step=step):
                self.assertFalse(one._towered(), one.why)
                self.assertFalse(one.tower, "以后不用每隔几秒抬一次头")

    def test_half_a_plate_is_not_always_its_own(self):
        """写着别的名字、等级差得多、偏到一边、高出一大截的，照旧当别的；见过第二只特殊的，什么半截都不认。"""
        one = hands._Round(world.Port(world.Field(), ()), None, plan.Target("它", code=DEER, name="森境鹿", special="星彩"), None, NAMES, (), FACTS, plan.Plus(), None)
        one.level, one.at, one.asked, half = 48, (0., -5.), 10., Tag(1., 2., 1., 48, "", "特殊")
        self.assertTrue(one._half_read(half))
        for change in (dict(name="叶冠驼"), dict(level=30), dict(right=9.), dict(up=12.), dict(up=-12.), dict(special="", name="森境鹿")):
            with self.subTest(change):
                self.assertFalse(one._half_read(half._replace(**change)))
        one.many = True
        self.assertFalse(one._half_read(half))

    def test_a_low_one_is_no_reason_to_keep_looking_up(self):
        """挡过一下的是矮个子，走开了以后就不用每隔几秒抬一次头。"""
        field = self.deer(6., fawns=((3., 4.),))
        field.on_tick = lambda: setattr(field.kibos[1], "x", 60. if field.t > 112. else field.kibos[1].x)
        self.assertEqual(("caught", 1), (self.go(field).how, len(field.throws)), self.end.why)
        self.assertLess(field.throws[0]["t"], 135.)
        self.assertIs(field.kibos[0], field.throws[0]["hit"])


class BookTests(Deer):
    def test_not_pressed_is_written_down(self):
        """记了账、左键没按的，账上写明没按；真飞出去、退回来的不写这一句。张数怎么算和以前一样，都不占。"""
        field = self.deer()
        spend, purse = plan.Purse.spend, []

        def and_then_it_leaves(one, *args, **more):
            if not purse:
                field.kibos[0].walk = (30., 0.)
                field.on_tick = lambda: setattr(field.kibos[0], "walk", (30. if field.t < purse[0] + 1. else 0., 0.))
            purse.append(field.t)
            return spend(one, *args, **more)
        with patch.object(plan.Purse, "spend", and_then_it_leaves):
            self.go(field)
        rows = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([("back", False)], [(row["result"], row.get("pressed")) for row in rows if row["event"] == "result"][:1])
        self.assertTrue(any("held" in row for row in self.rows_))
        field = self.deer(refund=0.)
        field.on_tick = lambda: setattr(field, "slippery", len(field.throws) == 1 and field.t < field.throws[0]["t"] + 4.)
        self.assertEqual("caught", self.go(field).how, self.end.why)
        first = next(row for row in map(json.loads, self.path.read_text(encoding="utf-8").splitlines()) if row["event"] == "result")
        self.assertEqual(("back", None), (first["result"], first.get("pressed")))


class OtherSideTests(Deer):
    """卡从上面、下面飞过去了：下一张往另一边改。"""

    def test_the_next_one_goes_to_the_other_side(self):
        for low in (2., -2.):
            one = hands._Round(world.Port(world.Field(), ()), None, plan.Target("它", code=DEER, special="星彩"), None, NAMES, (), FACTS, plan.Plus(), None, ways=hands.MANUAL)
            one.sizes, one.loose, one.bounced, one.seen = [1.], 2., True, 100.
            tag = Tag(0., 11., 1., 48, "森境鹿", "星彩")
            one._body(tag, "绿")
            middle = one.middle
            was = tag._replace(up=middle + low)
            self.assertTrue(one._body(was, "绿").on)
            one.miss = low, None
            with self.subTest(low=low):
                self.assertFalse(one._body(was, "绿").on, "还停在刚才飞空的那一边")
                self.assertTrue(one._body(tag._replace(up=middle - math.copysign(2., low)), "绿").on)
                one.seen += hands.OTHER_S + 1.
                self.assertTrue(one._body(was, "绿").on, "那一边老压不到，照能压住的地方投")

    def test_the_sheet_is_wrong_about_its_body(self):
        """资料上的身子高低和真的差半米多：头一张飞空了，后面几张会换到另一边，投得中。"""
        for lift in (1.1, 2.5):
            field = self.deer(7.)
            it = field.kibos[0]
            it.lift, it.low = lift, .9 + (lift - 1.8)          # 名牌还在原来那么高，身子低了、高了
            it.half = .75
            with self.subTest(lift=lift):
                self.assertEqual("caught", self.go(field).how, self.end.why)


class SelfTests(Deer):
    """它自己的名字先认错了几眼，后来认对了：那还是它，不是「旁边另有一只特殊的」。2027-01-01 实机（20270101_065336）：照片里从头到尾只有一只特殊的，
    记录里头四眼以后换过一次目标，收场说「旁边还看到过别的特殊奇波」。多记了这一只，_slid、_half_read 就什么都不认，等于没改。"""

    def test_its_name_was_misread_at_first(self):
        field = self.deer(6.)
        field.spoil["plates"] = lambda plates: [tag._replace(name="叶冠驼") if tag.special and tag.name and field.t < 109. else tag for tag in plates]
        self.assertEqual(("caught", 1), (self.go(field).how, len(field.throws)), self.end.why)
        self.assertEqual((0, False), (self.end.others, self.end.paired))
        self.assertNotIn("别的特殊奇波", self.end.why)

    def swap(self, tag, tags=(), **state):
        """原来认成叶冠驼、48 级，连着几眼看到的都是 tag。返回换过去以后，记着几只别的。"""
        one = hands._Round(world.Port(world.Field(), ()), None, plan.Target("它", code=world.CAMEL, name="叶冠驼", special="星彩"), None, NAMES, (), FACTS, plan.Plus(), None, ways=hands.MANUAL)
        one.level, one.at, one.seen, one.tagged = 48, (0., 8.), 100., 100.
        for key, value in state.items():
            setattr(one, key, value)
        for _ in range(hands.SWITCH):
            mine = one._mine([tag, *tags], one.at)
        self.assertIs(tag, mine)
        return len(one.others)

    def test_another_one_is_still_another_one(self):
        """离得远的、等级差得多的、惹过以后才换的、眼前还有第二块 SPECIAL 的，照旧记成另一只。"""
        deer = Tag(1., 8., 1., 48, "森境鹿", "星彩")
        self.assertEqual(0, self.swap(deer))
        self.assertEqual(0, self.swap(deer._replace(level=None)))
        for change in (dict(right=25.), dict(level=33)):
            with self.subTest(change):
                self.assertEqual(1, self.swap(deer._replace(**change)))
        self.assertEqual(1, self.swap(deer, [Tag(20., 5., 1., 46, "", "特殊")]))
        self.assertEqual(1, self.swap(deer, stirred=True))


class WhyTests(Deer):
    def test_the_reason_that_took_longest(self):
        """收场说耽误得最久的那个缘故，照时间算：抬一次头两秒多，不能只算一眼。"""
        field = self.deer(8., fawns=())
        field.spoil["plates"] = lambda plates: [] if field.up > 6. else plates          # 一抬头就什么都看不到
        self.go(field)
        self.assertEqual([], field.throws)
        self.assertIn("抬头", self.end.why)
        self.assertIn("没有投", self.end.why)

    def test_out_of_time_says_why(self):
        """一直在眼前、一直没投成，拖到总时限的：不能只说「花了太久」，要接着说耽误得最久的是什么。"""
        for seed in range(6):
            field = self.deer(5., speed=14., seed=seed, fuzz=1.)
            self.go(field)
            if not field.throws:
                with self.subTest(seed=seed):
                    self.assertRegex(self.end.why, "横着跑|没都压住|没压住|挨着它|看丢")
                    self.assertIn("没有投", self.end.why)


if __name__ == "__main__":
    unittest.main()
