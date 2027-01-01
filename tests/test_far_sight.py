"""远处那只特殊奇波：拿走过的路分远近（src/kibo/far_sight.py）。方向、位置全是造的。最要紧的一条：近的一次都不许说成远。"""
import json
import math
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import bearing, far_sight
from src.kibo.bearing import ICON_PX
from src.kibo.far_sight import FarSight

REGION = "fls"
S = METERS_PER_PIXEL[REGION]


def at(east, north):
    """离 (4000, 4000) 往东、往北几米 → 底图像素。"""
    return 4000. + east / S, 4000. - north / S


def raw(me, it, off=0.):
    """人在 me 看 it（都是往东、往北几米），小地图边上量出来的方向：认图标的模板没裁在正中，带着固定的偏差。off 是再偏几度。"""
    way = math.atan2(it[0] - me[0], it[1] - me[1]) + math.radians(off)
    return math.atan2(math.sin(way) * bearing.RIM_PX + ICON_PX[0], math.cos(way) * bearing.RIM_PX - ICON_PX[1])


class Walk:
    """每秒四拍。离得不到 43 米的图标进到圆里，当近处看准的报。"""

    def __init__(self, seed=3, turn=0., shake=0.):
        self.now, self.random, self.turn, self.shake = 1_800_000_000., random.Random(seed), turn, shake
        self.far = FarSight(lambda: self.now)

    def look(self, me, kibos, region=REGION):
        """返回边上那几只各说没说远，和 kibos 一样长；在圆里的是 None。"""
        self.now += .25
        here = [v + self.random.uniform(-self.shake, self.shake) for v in me]
        rim = [it for it in kibos if math.dist(me, it) > 43.]
        near = [tuple(v + off for v, off in zip(at(*it), ICON_PX)) for it in kibos if it not in rim]
        said = iter(self.far.see([(region, *at(*here), raw(me, it, self.random.uniform(-self.turn, self.turn))) for it in rim], near))
        return [next(said) if it in rim else None for it in kibos]

    def go(self, start, end, *kibos, speed=10., dark=0.):
        """走一段，返回每一拍 (人在哪, 那几只各说没说远)。dark：每十秒里图标灭几秒。"""
        out, steps = [], max(1, round(math.dist(start, end) / speed * 4))
        for k in range(steps + 1):
            me = tuple(a + (b - a) * k / steps for a, b in zip(start, end))
            if self.now % 10. < dark:
                self.now += .25
                continue
            out.append((me, self.look(me, kibos)))
        return out


class Bench(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "kibo_far.json"
        self.enterContext(patch.object(far_sight, "PATH", self.path))             # 不读这台电脑上的开关
        self.enterContext(patch.object(far_sight, "_switch", (-math.inf, True, True)))


class ProofTests(Bench):
    def test_by_hand(self):
        """手算的一个：往东走了 60 米，400 米外正北那只，方向只变八度半；130 米外的要变二十五度。两样差得开，说远；
        正负号、像素换米要是写反了，这一条过不去。"""
        self.assertAlmostEqual(0., far_sight.true_way(raw((0., 0.), (0., 100.))), places=2)
        self.assertAlmostEqual(math.pi / 2, far_sight.true_way(raw((0., 0.), (100., 0.))), places=2)
        walk = Walk()
        walk.go((0., 0.), (60., 0.), (0., 400.))
        (one,) = walk.far._known
        self.assertAlmostEqual(-math.degrees(math.atan2(60., 400.)), math.degrees(one.way), delta=4.)
        self.assertTrue(140. <= one.low <= 400. <= one.high, one)

    def test_far_ones_are_told_by_the_end(self):
        """横着飞 60 米、斜着飞一百来米，图标的方向抖着：飞完以前要说远。"""
        for metres in (400., 700., 1000.):
            for seed in range(4):
                with self.subTest(metres=metres, seed=seed):
                    self.assertTrue(Walk(seed, 2., 1.).go((-35., 0.), (35., 0.), (0., metres))[-1][1][0])
        for slant, metres, length in ((60., 400., 110.), (45., 400., 140.), (45., 1000., 120.), (30., 700., 180.), (30., 1000., 180.)):
            way = math.radians(slant)
            with self.subTest(slant=slant, metres=metres):
                self.assertTrue(Walk(1, .6, .5).go((0., 0.), (length * math.sin(way), length * math.cos(way)), (0., metres))[-1][1][0])

    def test_two_hundred_metres_takes_a_longer_way(self):
        self.assertTrue(Walk(1, .6, .5).go((-70., 0.), (70., 0.), (0., 200.))[-1][1][0])

    def test_a_teleport_is_not_a_walk(self):
        """传送前正北四百米有一只，传送到二百五十米外，那边八十米处另有一只：以前走过的那几眼和后来这几眼会连成一条视线，一秒就当成远的。朝哪边都不许。"""
        for turn in range(0, 360, 10):
            way, walk = math.radians(turn), Walk(1, .6, .5)
            walk.go((-60., 0.), (0., 0.), (0., 400.))
            with self.subTest(turn=turn):
                for _ in range(16):
                    self.assertEqual([False], walk.look((250., 0.), [(250. + 80. * math.sin(way), 80. * math.cos(way))]))

    def test_near_ones_never_are(self):
        """130 米以内的，朝哪边飞、方向怎么抖、图标灭几秒、旁边同时还有一只，一次都不许说远。"""
        for metres in (50., 70., 90., 110., 125.):
            for turn in range(0, 360, 45):
                for dark, others in ((0., ()), (4., ()), (0., ((-90., -80.),))):
                    way, walk = math.radians(turn), Walk(turn, 3., 2.)
                    with self.subTest(metres=metres, turn=turn, dark=dark, others=len(others)):
                        for me, said in walk.go((0., 0.), (100. * math.sin(way), 100. * math.cos(way)), (0., metres), *others, dark=dark):
                            self.assertFalse(said[0] and math.dist(me, (0., metres)) < far_sight.FAR_M, me)

    def test_blinking_all_the_while(self):
        self.assertTrue(any(said[0] for _, said in Walk(2, 1., .5).go((-100., 0.), (100., 0.), (0., 700.), dark=4.)))

    def test_cannot_tell(self):
        """正对着飞、背着飞、站着不动、只挪了十来米：说不准，不算。"""
        for start, end in (((0., 0.), (0., 120.)), ((0., 0.), (0., -120.)), ((0., 0.), (12., 0.))):
            with self.subTest(end=end):
                self.assertFalse(any(said[0] for _, said in Walk(1, .6, .5).go(start, end, (0., 700.))))
        walk = Walk(1, .6, .5)
        self.assertFalse(any(walk.look((0., 0.), [(0., 700.)])[0] for _ in range(200)))

    def test_a_new_one_close_by(self):
        """远的那只早证明过了，别的方向上又冒出来一只八十米的：不许跟着算远。"""
        walk = Walk(1, .6, .5)
        self.assertTrue(walk.go((-60., 0.), (60., 0.), (0., 700.))[-1][1][0])
        for _ in range(40):
            self.assertEqual([True, False], walk.look((60., 0.), [(0., 700.), (140., 0.)]))

    def test_one_that_walks_about(self):
        """六十米外的一只自己走了八米，和人走的是同一个方向：也不许说远。"""
        walk = Walk(1, .6, .5)
        for k in range(21):
            self.assertEqual([False], walk.look((2.5 * k, 0.), [(-4. + .4 * k, 60.)]))

    def test_too_close_together(self):
        """两个图标挨着，分不清谁是谁；那个方向上有一只近处看准了的：都不算。"""
        self.assertFalse(any(any(said) for _, said in Walk().go((-40., 0.), (40., 0.), (0., 700.), (70., 900.))))
        walk = Walk()
        walk.go((-60., 0.), (60., 0.), (0., 700.))
        self.assertEqual([False, None], walk.look((60., 0.), [(0., 700.), (58., 40.)]))

    def test_ready_for_the_wide_range(self):
        """画面上量出来就在近处的、只凭浮标的、没有方向的，都不拿来说远。"""
        here, there = at(0., 0.), at(0., 80.)
        edge = lambda source, ray=(*here, 0.), where=there: (REGION, *where, True, .9, source, 20., ray)
        self.assertEqual((REGION, *here, 0.), far_sight.looked(edge("小地图边缘方向")))
        self.assertEqual((REGION, *here, 0.), far_sight.looked(edge("画面测距＋小地图", where=at(0., 412.))))
        for one in (edge("画面测距＋小地图"), edge("只有画面标记"), edge("小地图边缘方向", None), (REGION, *there, True, .9)):
            self.assertIsNone(far_sight.looked(one))


class KeptTests(Bench):
    def proved(self, metres=700., half=60.):
        walk = Walk(1, .6, .5)
        self.assertTrue(walk.go((-half, 0.), (half, 0.), (0., metres))[-1][1][0])
        return walk

    def test_still_known_a_little_further_on(self):
        """证明以后又横着挪了几十米：不管它真的是两百米还是七百米，都还认得。别的方向上的不认。"""
        for metres, half in ((200., 75.), (400., 60.), (700., 60.)):
            for more in (30., 50., 80.):
                with self.subTest(metres=metres, more=more):
                    walk, me = self.proved(metres, half), (half + more, 0.)
                    self.assertTrue(walk.far.still(REGION, *at(*me), far_sight.true_way(raw(me, (0., metres)))))
                    self.assertEqual((True,), walk.far.beyond(REGION, *at(*me), [raw(me, (0., metres))]))
        walk, me = self.proved(), (60., 0.)
        self.assertEqual((False,), walk.far.beyond(REGION, *at(*me), [raw(me, (0., 700.), 20.)]))
        self.assertEqual((False, False), walk.far.beyond(REGION, *at(*me), [raw(me, (0., 700.)), raw(me, (0., 700.), 5.)]), "两个图标只有一只，分不清")
        self.assertEqual((False,), walk.far.beyond("xysg", *at(*me), [raw(me, (0., 700.))]), "不是同一张图")
        self.assertEqual((False,), walk.far.beyond(REGION, *at(200., 0.), [raw((200., 0.), (0., 700.))]), "走远了，重新证明")

    def test_walking_up_to_it(self):
        """三百米外证明过的一只，朝它飞到九十米，再横着飞一段：方向变得多了，不能再当它远。"""
        walk = Walk(1, .6, .5)
        self.assertTrue(walk.go((-60., 0.), (60., 0.), (0., 300.))[-1][1][0])
        walk.go((60., 0.), (40., 220.), (0., 300.))
        self.assertFalse(walk.go((40., 220.), (-40., 210.), (0., 300.))[-1][1][0])
        self.assertFalse(walk.far.covers(REGION, *at(-40., 210.), raw((-40., 210.), (0., 300.))))

    def test_flying_straight_at_it(self):
        """正对着它飞，方向一直不变：先前证明过的也不能管到跟前。两处之间隔一百来米，落地的时候它可能就在五十米外。真离得不到一百三十米，一次都不许说远。"""
        for metres in (150., 200., 300.):
            walk, me, it = Walk(1), (0., 0.), (0., metres)
            if metres == 150.:                      # 走路证明不了这么近的，照画面上的米数
                for _ in range(2):
                    walk.now += 1.
                    walk.far.told(REGION, *at(*me), raw(me, it), metres)
            else:
                me = 75., 0.
                walk.go((-75., 0.), me, it)
            with self.subTest(metres=metres):
                self.assertEqual((True,), walk.far.beyond(REGION, *at(*me), [raw(me, it)]))
                share = 1. - 60. / math.dist(me, it)
                for here, said in walk.go(me, tuple(a + (b - a) * share for a, b in zip(me, it)), it):
                    if math.dist(here, it) < far_sight.FAR_M:
                        self.assertEqual(([False], (False,), False), (said, walk.far.beyond(REGION, *at(*here), [raw(here, it)]), walk.far.covers(REGION, *at(*here), raw(here, it))), here)

    def test_one_record_is_one_kibo(self):
        """远的那只证明过以后又横着挪开，说得通的方向是一个扇面：旁边十六到二十度、八十米外另有一只的，不许两个都说远。远的图标正好灭着，近的那个也不许顶替它。"""
        for more in (30., 50., 80.):
            for off in (-20., -18., -16., 16., 18., 20.):
                walk, me = self.proved(400.), (60. + more, 0.)
                way = math.atan2(-me[0], 400.) + math.radians(off)
                near = me[0] + 80. * math.sin(way), 80. * math.cos(way)
                with self.subTest(more=more, off=off):
                    self.assertFalse(all(walk.far.beyond(REGION, *at(*me), [raw(me, (0., 400.)), raw(me, near)])))
                    self.assertFalse(all(walk.look(me, [(0., 400.), near])))
                    self.assertEqual([False], walk.look(me, [near]))

    def test_two_that_fit_the_same_record(self):
        """两个图标都对得上同一条、又都没有当场证明的：说不准哪个才是，两个都不算。"""
        walk = Walk()
        walk.far._known = (far_sight.Far(REGION, *at(0., 0.), 0., 200., 1000., walk.now, walk.now, walk.now),)
        me = 50., 0.                                # 两百米的那种朝左十四度，一千米的那种朝左三度
        ways = [math.radians(-16.), math.radians(-1.)]
        self.assertEqual([True, True], [walk.far.marked(REGION, *at(*me), [way])[0] for way in ways], "单看哪个都像")
        self.assertEqual((False, False), walk.far.marked(REGION, *at(*me), ways))
        self.assertEqual((False, False), walk.far.beyond(REGION, *at(*me), [raw(me, (me[0] + 90. * math.sin(way), 90. * math.cos(way))) for way in ways]))

    def test_only_older_looks_are_taken_loosely(self):
        """离证明它的地方两百米，扇面里有一只八十米的：眼前这一眼不算远。证明以前、一路看着它过来的那几眼才放宽到三百米。"""
        walk, me = self.proved(400.), (260., 0.)
        (one,) = walk.far._known
        walk.now += 20.
        for _, way, _ in walk.far._from(one, *at(*me)):
            look = REGION, *at(*me), raw(me, (me[0] + 80. * math.sin(way), 80. * math.cos(way)))
            self.assertEqual((False, False), (walk.far.covers(*look), walk.far.covers(*look, at=walk.now)))
            edge = REGION, *at(*me), True, .9, "小地图边缘方向", 36., look[1:]
            self.assertFalse(walk.far.all_far([edge], walk.now))
        self.assertTrue(walk.far.covers(REGION, *at(-60., 0.), raw((-60., 0.), (0., 400.)), at=one.first - 5.))
        self.assertFalse(walk.far.covers(REGION, *at(-60., 0.), raw((-60., 0.), (0., 400.))), "同一个地方，眼前这一眼就不行")

    def test_remembered_for_a_whole_lap(self):
        """转一圈二十分钟，传送回同一处：还认得，不用每圈重新停一回。隔久了方向收紧；半小时以后忘掉。"""
        walk, me = self.proved(), (60., 0.)
        walk.now += 1200.
        self.assertEqual((False,), walk.far.beyond(REGION, *at(*me), [raw(me, (0., 700.), 9.)]))
        self.assertEqual((True,), walk.far.beyond(REGION, *at(*me), [raw(me, (0., 700.))]))
        walk.now += 601.
        self.assertEqual((False,), walk.far.beyond(REGION, *at(*me), [raw(me, (0., 700.))]))

    def test_moved_keeps_what_was_proved(self):
        walk = self.proved()
        known = walk.far._known
        walk.far.moved()
        self.assertEqual((known, 0, 0), (walk.far._known, len(walk.far._beats), len(walk.far._hits)))

    def test_standing_and_waiting_for_them_to_come_back(self):
        """打两分钟、站着等重生十二分钟，图标一直亮：一直认得。半小时没看到的忘掉；一直亮着的也最多管半小时。"""
        walk = self.proved()
        walk.now += 120.
        for _ in range(12 * 60):
            walk.now += .75
            self.assertEqual([True], walk.look((60., 0.), [(0., 700.)]))
        walk.now += 301.
        self.assertEqual([True], walk.look((60., 0.), [(0., 700.)]))
        walk.now += 1801.
        self.assertEqual([False], walk.look((60., 0.), [(0., 700.)]))
        walk = self.proved()
        for _ in range(40):
            walk.now += 50.
            said = walk.look((60., 0.), [(0., 700.)])
        self.assertEqual([False], said)

    def test_forgotten(self):
        for name, change in (("换了号", lambda walk: walk.far.reset()), ("电脑时间往回调", lambda walk: setattr(walk, "now", walk.now - 3600.))):
            with self.subTest(name):
                walk = self.proved()
                change(walk)
                self.assertEqual([False], walk.look((60., 0.), [(0., 700.)]))

    def test_metres_on_the_screen(self):
        """画面上写着 412：隔开一秒、读到两回差不多的才信。不到一百五十米的、读不出来的、两回差得多的、挨着的两张、两回之间镜头转过的都不算。"""
        def ask(*reads, off=0., gap=1., turn=0.):
            walk, said = Walk(), []
            for k, one in enumerate(reads):
                walk.now += gap
                said.append(walk.far.told(REGION, *at(0., 0.), raw((0., 0.), (0., 400.), off), one, math.radians(k * turn)))
            return said, walk.far.beyond(REGION, *at(0., 0.), [raw((0., 0.), (0., 400.))])

        self.assertEqual((False,), ask(412, 409, gap=.3)[1], "挨着的两张会一起错")
        self.assertEqual((False,), ask(412, 409, turn=40.)[1], "镜头转过，那个方向靠不住")
        self.assertEqual(([False, True], (True,)), ask(412, 409))
        for reads in ((412,), (98, 98), (120, 120), (None, None), (412, 712)):
            with self.subTest(reads):
                self.assertEqual((False,), ask(*reads)[1])
        self.assertEqual((False,), ask(412, 409, off=30.)[1], "别的方向上的")

    def test_marks_without_an_icon(self):
        """只有浮标、没有图标的：同一个方向隔开一秒读到两回，记住这个方向，读不出来的那几眼也认得。不拿它说图标远；两个浮标朝着同一边的都不算；两分钟没再读到就忘。"""
        walk, here = Walk(), (REGION, *at(0., 0.))
        said = []
        for wait, metres in ((0., 412), (.2, 412), (1., 409)):
            walk.now += wait
            said.append(walk.far.read(*here, 0., metres, 0.))
        self.assertEqual(([False, False, True], True), (said, walk.far.met))
        self.assertEqual([True, False, False], [walk.far.marked(*here, [way])[0] for way in (math.radians(6.), math.radians(14.), None)])
        self.assertEqual((False, False), walk.far.marked(*here, [0., math.radians(5.)]))
        self.assertEqual(((), (False,)), (walk.far._known, walk.far.beyond(*here, [raw((0., 0.), (0., 400.))])))
        self.assertEqual(1, walk.far.lately(*here))
        walk.now += 100.
        self.assertEqual(0, walk.far.lately(*here))
        self.assertTrue(walk.far.read(*here, None, 415), "钉在画面边上的也续上")
        self.assertFalse(walk.far.read(*here, None, 700))
        walk.now += 100.
        self.assertEqual((True,), walk.far.marked(*here, [0.]))
        walk.now += 30.
        self.assertEqual((False,), walk.far.marked(*here, [0.]))

    def test_marks_held_at_the_edge_of_the_screen(self):
        """浮标一直钉在画面边上，说不出朝哪边：两回读到 412 的，这一分钟里算见过一只远的。只读到一回、传送走了的不算。"""
        walk, here = Walk(), (REGION, *at(0., 0.))
        walk.far.read(*here, None, 412)
        self.assertEqual(0, walk.far.lately(*here))
        walk.now += 1.
        walk.far.read(*here, None, 405)
        self.assertEqual((1, ()), (walk.far.lately(*here), walk.far._floats))
        walk.far.moved()
        self.assertEqual(0, walk.far.lately(*here))

    def test_the_icon_and_the_mark_are_the_same_one(self):
        """同一只，图标那份记着、浮标那份也记着：只算一只。"""
        walk, here = self.proved(400.), (60., 0.)
        way = far_sight.true_way(raw(here, (0., 400.)))
        for _ in range(2):
            walk.now += 1.
            walk.far.read(REGION, *at(*here), way, 410)
        self.assertEqual((1, 1, 1), (len(walk.far._known), len(walk.far._floats), walk.far.lately(REGION, *at(*here))))

    def test_what_is_written_down(self):
        """每证明一只，记下人在哪、朝哪边、几米到几米：第二天拿看准的位置去核对。同一只半分钟里不重复记。"""
        walk = self.proved()
        walk.go((60., 0.), (-60., 0.), (0., 700.))
        (n, note), *more = walk.far.news(0)
        self.assertEqual((1, True, REGION, "方向"), (n, note["new"], note["region"], note["by"]))
        self.assertTrue(140 <= note["low"] <= 700 <= note["high"], note)
        self.assertLessEqual(len(more), 1)
        self.assertEqual([], walk.far.news(walk.far.count))

    def test_the_switch(self):
        """没有文件是开着；写 false 关掉，读不懂当关着。关了就和以前一样，谁都不算远。"""
        for text, want in ((None, True), ('{"on": true}', True), ('\ufeff{"on": true}', True), ('{"on": false}', False), ("半截{", False), ("[]", False), ('{"on": 1}', False)):
            self.path.unlink(missing_ok=True)
            if text is not None:
                self.path.write_text(text, encoding="utf-8")
            with self.subTest(text), patch.object(far_sight, "_switch", (-math.inf, True, True)):
                self.assertIs(want, far_sight.on())
                walk = Walk()
                self.assertEqual([want], walk.go((-60., 0.), (60., 0.), (0., 700.))[-1][1])
                self.assertEqual((want,), walk.far.beyond(REGION, *at(60., 0.), [raw((60., 0.), (0., 700.))]))
        with patch.object(far_sight, "ON", False):
            self.path.write_text(json.dumps({"on": True}), encoding="utf-8")
            self.assertEqual((False, False), (far_sight.on(), far_sight.side()))

    def test_the_switch_for_the_side_look(self):
        """往旁边飞那一段单独关得掉，别的照旧。整套关了它也关。"""
        for text, want in ((None, (True, True)), ('{"on": true}', (True, True)), ('{"on": true, "side": false}', (True, False)), ('{"on": false, "side": true}', (False, False)), ("半截{", (False, False))):
            self.path.unlink(missing_ok=True)
            if text is not None:
                self.path.write_text(text, encoding="utf-8")
            with self.subTest(text), patch.object(far_sight, "_switch", (-math.inf, True, True)):
                self.assertEqual(want, (far_sight.on(), far_sight.side()))


if __name__ == "__main__":
    unittest.main()
