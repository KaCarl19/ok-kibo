"""够数以后，锁着一只看不清是谁的：放手以前先弄清楚（play.KEEP_ON）。约定见 docs/spec/fight.md「第六轮」。"""
import math
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import tests.test_battle_play as fields                    # 只借里面的假草地；测试类直接引进来会再跑一遍
from src.kibo.battle import play
from src.kibo.battle.arms import Arms


class Escort(fields.Meadow):
    """带着星云伊欧：人挥一下，SHOT_S 秒以后它朝锁着的那只打一下，三十米以内、头顶上都够得着；那时候已经解开的，打不着。"""
    PET_BLOW, SHOT_S = 40., .5

    def __init__(self, *mobs, **more):
        super().__init__(*mobs, **more)
        self.names = fields.heads.Names({"嘟噜", "菇噜噜"}, {"嘟噜", "菇噜噜"}, anyone=True, first={"嘟噜"})
        self.shots, self.shot_at, self.seat = [], [], 1         # seat：几号位在场。带着它的是 1 号位

    def scene(self, t):
        row, ui = super().scene(t)
        return {**row, "active": self.seat}, ui

    def touch(self, name, t, down):
        super().touch(name, t, down)
        if name.startswith("swap") and down:
            self.seat = int(name[-1])
        if name == "attack" and down and self.seat == 1 and self.lock and self.lock.hp > 0 and math.hypot(math.dist(self.lock.at, self.at), self.up(self.lock)) <= 30.:
            self.shots.append(t + self.SHOT_S)

    def advance(self, t):
        super().advance(t)
        while self.shots and self.shots[0] <= t:
            self.shots.pop(0)
            if (mob := self.lock) and mob.hp > 0:
                mob.hp, mob.bar = max(0., mob.hp - self.PET_BLOW), True
                self.shot_at.append((t, mob))
                if mob.hp <= 0:
                    self.fallen.append((round(t, 1), mob.name))
                    self.lock = None

    def beat(self, **more):
        return self.play(**{**dict(minutes=.6, exact=True, count=1, alone=True, scouted=True, pet=True, loyal=True, clear=lambda way, metres: True, watch=fields.quiet()), **more})


class KeepOnTests(unittest.TestCase):
    # 站在哪、一下掉几成血、旁边的过多久被惊动
    HERDS = ((((2.9, 9.), (-2.4, 4.1), (-4.5, 10.8)), 34., 0.), (((-2.9, 10.), (2.7, 10.5)), 60., 0.), (((-.2, 10.3), (7.5, 11.2)), 100., 0.),
             (((.3, 6.2), (6.3, 6.)), 60., 0.), (((1.3, 8.8), (-2.3, 4.3), (-.5, 13.7)), 100., 0.), (((-.1, 6.1), (.7, 11.2), (-3.9, 7.8)), 100., 0.))

    def herd(self, spots, blow, wakes, on=True, special=None, **more):
        field = fields.Herd(*spots, blow=blow, bars=False, wakes=wakes)
        if special is not None:
            field.mobs[special].rare = True
        with patch.object(play, "KEEP_ON", on):
            end, port = field.beat(**{**dict(watch=fields.quiet(), minutes=1., scouted=False, pet=True, loyal=True), **more})
        return field, end, port.t - port.start

    def test_the_tall_ones_standing_by_are_not_left(self):
        """20261231_091637：资料说这一处一只叶冠驼，真站着三只。来路没看清，倒了一只就按够数收了：旁边那只好端端站在画面里，名牌高出了画面，读不到。"""
        left = {True: 0, False: 0}
        for on in left:
            for herd in self.HERDS:
                field, end, _ = self.herd(*herd, on=on)
                left[on] += sum(mob.hp > 0 for mob in field.mobs)
                self.assertEqual("won", end.why)
        self.assertEqual(0, left[True])
        self.assertGreater(left[False], 5, "以前就这么漏的")

    def test_a_special_one_among_them_is_never_hit(self):
        """退开几步名牌露出来，写着 SPECIAL 的照特殊的办：一下都不挥。"""
        for spots, blow, wakes in self.HERDS:
            for special in range(len(spots)):
                field, end, _ = self.herd(spots, blow, wakes, special=special)
                with self.subTest(spots=spots, special=special):
                    self.assertNotIn(field.mobs[special], [mob for _, mob in field.hits])

    def test_something_far_away_is_let_go_soon(self):
        """锁定够得着三十米：锁到的那只老远，退开了也没有名牌。放掉，不来回退，也不对着它挥。"""
        spots = ((0., 7.), (2., 30.))
        took = {}
        for on in (True, False):
            field, end, took[on] = self.herd(spots, 100., math.inf, on=on)
            self.assertEqual(("won", 1), (end.why, end.kills))
            self.assertEqual(1, len(field.fallen))
        self.assertLess(took[True], took[False] + 12.)

    def one(self, field=None, **more):
        """锁着一只看不到名牌的，只数已经够了。返回 (打法, 手)。"""
        field = field or Escort(((0., 25.), "嘟噜"))
        one, port = field.beat(run=False, **more)
        port.shot(-math.inf, 1.)
        one.tally.kills, one.struck_at, one.says = 1, port.now(), play.NONE
        return one, port

    def test_the_companion_tries_it_before_it_is_let_go(self):
        """来路看清了、带着星云伊欧：隔空打三秒，没动静的才放。没看清来路的、旁边有不该打的、像有特殊奇波的，马上放。一处最多这样三回。"""
        prey = lambda t: play._Prey(960., 480., t, t, True, since=t - play.SHY_S - .1)
        one, port = self.one()
        now, this = port.now(), prey(port.now())
        self.assertTrue(one._sounds(this, now))
        self.assertTrue(one._sounds(this, now + play.TRY_S - .1))
        self.assertFalse(one._sounds(this, now + play.TRY_S + .1))
        self.assertTrue(all(one._sounds(prey(now), now) for _ in range(play.TRIES - 1)))
        self.assertFalse(one._sounds(prey(now), now), "这一处试够了")
        for name, value in (("scouted", False), ("pet", False), ("wary_at", 1e9), ("company_at", 1e9), ("says", play.MAYBE)):
            one, port = self.one()
            one.seen_t = port.now()
            setattr(one, name, value)
            self.assertFalse(one._sounds(prey(port.now()), port.now()), name)

    def test_one_that_flew_out_of_the_picture_is_shot_first(self):
        """20261230_025029 第 45 场：蝙蝠飞出了画面上边，锁还挂着，解开以后再也没找到。带着星云伊欧的先站着隔空打三秒：打下来的不用找。"""
        for spot, up, pace in ((6., 7., 4.), (9., 5., 2.)):
            got = {}
            for on in (True, False):
                field = Escort(((0., spot), "嘟噜"), blow=0., flies={0: lambda t: min(up, pace * max(0., t - .3))})
                field.PET_BLOW = 34.
                with patch.object(play, "KEEP_ON", on):
                    field.beat(minutes=.4)
                got[on] = field.mobs[0].hp <= 0
            with self.subTest(spot=spot):
                self.assertEqual({True: True, False: False}, got)

    def test_stops_shooting_when_told_to(self):
        """隔空打着的时候像是有特殊奇波：手上的作废，那以后一下不挥。"""
        for at in (2.5, 4., 5.):
            field = Escort(((0., 6.), "嘟噜"), blow=0., flies={0: lambda t: min(7., 4. * max(0., t - .3))})
            field.PET_BLOW = 0.
            end, port = field.beat(minutes=.2, watch=fields.quiet(lambda t: t > at))
            self.assertFalse([t for t in port.strikes() if t > at + .25], at)

    def test_the_plate_of_the_one_beside_it_is_not_taken_for_its_own(self):
        """锁着一只特殊的叶冠驼：十米以内名牌高出画面，十米以外特殊的不显示名牌。往后退，露出来的是旁边那只普通的，偏开两百来像素：认到它头上，星云伊欧就打了特殊的。"""
        one, port = self.herd_of()
        star = (1025., 500.)
        plate = lambda x, y, name="叶冠驼": SimpleNamespace(x=x, y=y, size=.8, name=name)
        for x, y, own in ((804., 379., False), (670., 105., False), (1025., 300., True), (930., 300., True), (1100., 330., True), (1095., 440., True)):          # 头两块是模拟里认错的那两回；头伸出去将近两米的还认
            self.assertEqual(own, one._its_own(plate(x, y), star), (x, y))
        self.assertTrue(one._its_own(plate(1090., 420., "嘟噜"), star), "矮的照原来的")
        for scouted, backed, taken in ((False, True, False), (False, False, True), (True, True, True)):          # 没退过的照原来的：低着头喝水的那只，名牌就挂在一边
            one, port = self.herd_of(scouted=scouted)
            port.shot(-math.inf, 1.)
            t = one.seen_t = port.now()
            beside = fields.heads.Head(0., 804., 379., t, t, size=.8, name="叶冠驼")
            one.prey = play._Prey(*star, t, t - 2., True, since=t - 2.)
            one.prey.backing = t - 1. if backed else None
            with patch.object(one.heads, "under", lambda *a, **k: [beside]):
                one._stalk(star, t, True)
            self.assertEqual(taken, one.prey is not None and one.prey.head is beside)

    def herd_of(self, **more):
        return fields.Herd((0., 12.)).beat(run=False, **{**dict(scouted=False, pet=True, loyal=True, watch=fields.quiet()), **more})

    def test_no_shooting_from_afar_under_a_plate_that_may_be_another_ones(self):
        """已经认到它头上的名牌偏得太多：来路没看清的不隔空打，走近了再认；来路看清了的照打。"""
        for scouted, beside, shoots in ((False, True, False), (False, False, True), (True, True, True)):
            one, port = self.herd_of(scouted=scouted)
            port.shot(-math.inf, 1.)
            t = one.seen_t = port.now()
            one.free, one.pet, one._plain, one._mixed, one._unseen = True, True, lambda t: True, lambda t: False, lambda t: False
            prey = one.prey = play._Prey(1025., 500., t, t - 3., True, since=t - 3.)
            prey.head, prey.looked, prey.beside = fields.heads.Head(0., 804., 379., t - 3., t, size=.8, name="叶冠驼", clean=20), True, beside
            with patch.object(one, "_goad", return_value=False) as goad:
                one._sic(prey, t)
            self.assertEqual(shoots, goad.called, (scouted, beside))

    def test_a_special_tall_one_beyond_ten_metres_is_never_shot(self):
        """整场摆一遍：特殊的十米外没有名牌，普通的站在它斜后面。"""
        for beside in ((-5., 17.), (5., 17.), (-4., 21.), (4.5, 20.)):
            shot = {}
            for on in (True, False):
                field = TallShots((0., 14.), beside)
                field.mobs[0].rare = True
                with patch.object(play, "ASIDE_TALL", play.ASIDE_TALL if on else math.inf):
                    field.beat(watch=fields.quiet(), minutes=.6, scouted=False, pet=True, loyal=True, who=1, count=2)
                shot[on] = field.mobs[0] in [mob for _, mob in (*field.hits, *field.shot_at)]
            self.assertEqual({True: False, False: beside[1] == 17.}, shot, beside)

    def test_does_not_stand_there_once_the_three_seconds_are_over(self):
        """隔空打满了三秒，又有凭据说还有一只在打我们：不放它，也不能一直站在原地干等，照平常退开、还手。"""
        one, port = Escort(((0., 25.), "嘟噜")).beat(run=False)
        port.shot(-math.inf, 1.)
        t = one.seen_t = port.now()
        one.tally.kills, one.struck_at, one.says, one.ready, one.free = 1, t, play.NONE, True, True
        for since, stands in ((1., True), (play.TRY_S + 2., False)):
            one.prey = play._Prey(960., 480., t, t - 6., True, since=t - 6.)
            one.prey.sounded, one.prey.sound_by = t - since, t - since + play.TRY_S
            shots = []
            with patch.object(one, "_on_us", lambda t: "自己还在掉血"), patch.object(one, "_sic", lambda prey, t: shots.append(t)), patch.object(one, "_at_us", side_effect=lambda *a: shots.append("还手")) as back:
                one._stalk((960., 480.), t, True)
            self.assertEqual(stands, not back.called, since)


class TallShots(fields.Herd):
    """一群叶冠驼，带着星云伊欧：按那一下的时候锁着谁，半秒以后它就打谁。特殊的十米以外不显示名牌（docs/spec/unprovoked.md）。"""

    def __init__(self, *spots, **more):
        super().__init__(*spots, bars=False, **more)
        self.shots, self.shot_at = [], []

    def scene(self, t):
        row, ui = super().scene(t)
        far = [spot[0] for mob in self.mobs if mob.rare and not mob.bar and mob.hp > 0 and math.dist(mob.at, self.at) > 10. and (spot := self.seen(mob))]
        return {**row, "tags": tuple(tag for tag in row["tags"] if all(abs(tag[0][0] - x) > 1. for x in far))}, ui

    def touch(self, name, t, down):
        aim = self.lock
        super().touch(name, t, down)
        if name == "attack" and down and aim and aim.hp > 0:
            self.shots.append((t + .5, aim))

    def advance(self, t):
        super().advance(t)
        while self.shots and self.shots[0][0] <= t:
            at, mob = self.shots.pop(0)
            if mob.hp > 0:
                mob.hp, mob.bar = max(0., mob.hp - 34.), True
                self.shot_at.append((at, mob))


class EscortTests(unittest.TestCase):
    """带着星云伊欧的打法，来路看没看清都一样（play.ESCORT）。"""

    def beat(self, field, on=True, **more):
        with patch.object(play, "ESCORT", on):
            end, port = field.beat(**{**dict(minutes=.4, scouted=False, who=1), **more})
        return field.mobs[0].hp <= 0, end, port

    def test_the_one_with_the_companion_stays_for_the_flying_ones(self):
        """20261231_122121 第 21、22 场：1 号位带着星云伊欧，飞高了反倒换 2 号位上来，跟着的变成了别人的奇波，一只没打到就说「近战够不着」。"""
        for on, pet, swaps in ((True, True, False), (True, None, False), (False, True, True), (True, False, True)):          # 它没在外面的，照老规矩换人
            with patch.object(play, "ESCORT", on):
                arms = Arms()
                arms.hits, arms.missed = {2: [9., 9.]}, {1: 4, 3: 4}
                one, port = Escort(((0., 7.), "嘟噜")).beat(run=False, who=1, scouted=False, arms=arms)
                port.shot(-math.inf, 1.)
                t = one.seen_t = port.now()
                one.ready = one.free = True
                one.pet, one.brain.active = pet, 1
                one._able, one._mixed, one._unseen, one._unsure = lambda: [1, 2, 3], lambda t: False, lambda t: False, lambda t: False
                one.prey = play._Prey(960., 150., t, t - 1., True, since=t - 1.)
                one._beneath(one.prey, t)
                due = one.fingers.next
                self.assertEqual(swaps, due is not None and due[1].action == "swap", (on, pet))

    def test_one_across_a_gap_is_shot_from_here(self):
        """20261231_122121 第 39 场：浮蝶在河那边五米，人走不过去，挥了三下就先放下，整处一只没打。它够得着三十米：站在这边打。"""
        for far, before in ((10., (False, "high")), (12., (True, "won")), (14., (True, "won"))):
            got, took = {}, {}
            for on in (True, False):
                field = Escort(((0., far), "嘟噜"), blow=0.)
                field.ditch, field.SHOT_S = 5., 1.4         # 飞过去要一会儿：以前挥完半秒就解开了
                clear = lambda way, metres, field=field: not (abs(way) < 60 and field.at[1] + metres > field.ditch)
                dead, end, port = self.beat(field, on, clear=clear)
                got[on], took[on] = (dead, end.why), port.t - port.start
            with self.subTest(far=far):
                self.assertEqual({True: (True, "won"), False: before}, got)
                self.assertLess(took[True], took[False] - 5.)

    def test_does_not_dance_at_the_edge_while_it_is_bitten(self):
        """来路没看清，顶着血条的那只在沟那边几米、正咬人：以前左一下右一下顶着沟走，四十多秒一刀不挥。锁定它，站着让星云伊欧打。头上写着 SPECIAL 的一样不打。"""
        for rare in (False, True):
            for on in (True, False):
                field = Escort(((0., 7.5), "嘟噜"), blow=0.)
                field.mobs[0].bar, field.mobs[0].rare, field.ditch, field.BADGE = True, rare, 4., play.BADGE
                clear = lambda way, metres, field=field: not (abs(way) < 60 and field.at[1] + metres > field.ditch)
                with patch.object(play.Play, "_foe_here", play.Play._foe_here if on else lambda one: None):
                    dead, end, port = self.beat(field, clear=clear, spot=lambda field=field: field.at, minutes=.6)
                with self.subTest(rare=rare, on=on):
                    self.assertEqual(on and not rare, dead)
                    if rare:
                        self.assertEqual(([], []), (field.hits, field.shot_at))

    def test_never_shoots_what_is_written_special(self):
        """隔着沟的那只头上写着 SPECIAL：一样一下不挥。"""
        for far in (8., 12., 14.):
            field = Escort(((0., far), "嘟噜"), blow=0.)
            field.mobs[0].rare, field.ditch = True, 5.
            self.beat(field, clear=lambda way, metres: not (abs(way) < 60 and field.at[1] + metres > 5.))
            self.assertEqual(([], []), (field.hits, field.shot_at), far)

    def test_someone_else_on_the_field_has_no_companion(self):
        """在场的不是她（倒下了、还没换上来），跟着的就不是它：照老规矩。"""
        one, port = Escort(((0., 7.), "嘟噜")).beat(run=False, who=1)
        for active, pet, loyal, who, said in ((1, True, True, 1, True), (2, True, True, 1, False), (1, False, True, 1, False), (1, None, True, 1, False), (1, True, False, 1, False), (0, True, True, 0, False)):
            one.brain.active, one.pet, one.loyal, one.who = active, pet, loyal, who
            self.assertEqual(said, one._escorted(), (active, pet, loyal, who))


class CountTests(unittest.TestCase):
    """数打倒几只：旁边别种的混在里头（20261231_102056 第 7 场、20261231_122121 第 29 场）。"""
    WIND, LIGHT, DARK, FIRE = (play.ELEMENTS.index(name) for name in "风光暗火")

    def play_with(self, *badges):
        one, port = Escort(((0., 40.), "嘟噜")).beat(run=False, badges=badges)
        one.tally.helped = True
        return one, port

    def bar(self, hp, *elements, x=960., size=26., locked=True, sure=.9):
        return fields.replace(fields.foe(hp=hp, x=x, size=size, locked=locked, star=(x, 480.) if locked else None), elements=fields.Seen(elements, sure))

    def feed(self, count, rows, blows=()):
        """rows：(第几秒, 几条血条, 白星)。blows 是第几秒挥的刀。"""
        for t, foes, star in rows:
            blow = max((at for at in blows if at <= t), default=-math.inf)
            count.take(foes, t, blow=blow, lock=True, hands=blow, star=star)

    def test_the_last_one_beaten_to_nothing_counts(self):
        """最后一眼锁着的那只只剩一口气、还在挨刀，下一眼血条没了，战斗也断了：算倒下。圆标不在单子上的（那一场打倒的是一只蛙）不算只数，另外记着。"""
        for elements, kills, others in (((self.WIND, self.LIGHT), 1, 0), ((self.DARK,), 0, 1)):
            one, _ = self.play_with((self.WIND, self.LIGHT))
            falling = [(508. + .13 * k, (self.bar(94. - 1.9 * k, *elements),), None) for k in range(48)]
            rows = [*falling, (514.4, (self.bar(3., *elements),), None), (514.6, (), (960., 480.)), *((514.8 + .13 * k, (), None) for k in range(20))]
            self.feed(one.tally, rows[:40], blows=[508.4 + .4 * k for k in range(16)])
            for row in one.tally.rows:
                row.extra = one._strange(rows[0][1][0])
            self.feed(one.tally, rows[40:], blows=[508.4 + .4 * k for k in range(16)])
            self.assertEqual((kills, others), (one.tally.kills, one.tally.others), elements)

    def test_a_beast_of_another_kind_does_not_undo_a_kill(self):
        """三只蝴蝶都倒了，跳过来一只掉过血的蛙：圆标是暗，单子上只有风光的，不能当成「刚才那只没倒」扣掉一只。对得上的、没认准的、只剩一口气的（常认错成火）照旧扣。"""
        for hp, elements, sure, left in ((34.7, (self.DARK,), .9, 1), (34.7, (self.WIND,), .9, 0), (34.7, (self.DARK,), .4, 0), (34.7, (), .9, 0), (34.7, (self.WIND, self.DARK), .9, 0), (12., (self.FIRE,), .9, 0)):
            one, _ = self.play_with((self.WIND, self.LIGHT))
            count = one.tally
            count.kills, count.last = 1, 9.9
            count.gone.append((9., 36., 900., 420.))
            count.take((self.bar(hp, *elements, x=1120., size=12., sure=sure),), 10.2, blow=9.6, hands=9.6)
            self.assertEqual(left, count.kills, (hp, elements, sure))

    def test_only_the_listed_ones_count_as_still_losing_blood(self):
        """流程拿「要打的那只最近掉没掉血」决定多待一会儿：旁边别种的掉血不算。"""
        for elements, counted in (((self.WIND, self.LIGHT), True), ((self.DARK,), False)):
            one, _ = self.play_with((self.WIND, self.LIGHT))
            for k in range(30):
                one.tally.take((self.bar(90. - 2. * k, *elements),), 10. + .1 * k, blow=10., hands=10.)
                one.tally.rows[0].extra = one._strange(self.bar(90., *elements))
            self.assertGreater(one.tally.hurt_at, 10.)
            self.assertEqual(counted, one.tally.worn_at > 10., elements)

    def test_says_what_was_beaten(self):
        """打倒的是旁边别种的：照实说，别写「动过手，可是没看到有哪只倒下」。几只不说：血条闪一下，同一只会数两遍（20261231_102056 第 7 场，倒了一只蛙，数成两只）。"""
        one, port = self.play_with((self.WIND, self.LIGHT))
        port.shot(-math.inf, 1.)
        one.struck_at, one.tally.others = port.now(), 2
        one._conclude()
        self.assertEqual("none", one.end.why)
        self.assertIn("打倒的是旁边别种的", one.end.text)
        self.assertNotRegex(one.end.text, r"\d")


class AwayTests(unittest.TestCase):
    """顶着血条的别的种类（play.FAR_KIN）：离得远、没在咬人的不走过去；咬人的照旧还手。"""
    WIND, LIGHT, BOLT = (play.ELEMENTS.index(name) for name in "风光雷")

    def beat(self, mine, other, on=True, bites=False, badge=None):
        field = Escort((mine, "嘟噜"), (other, "菇噜噜"), blow=34., badges={"嘟噜": (self.WIND, self.LIGHT), "菇噜噜": badge or (self.BOLT,)})
        field.BADGE_M, field.BADGE = 30., play.BADGE
        beast = field.mobs[1]
        beast.bar, beast.hp = True, 90.
        scene = field.port.scene
        bitten = lambda t: t if bites and beast.hp > 0 else -math.inf
        field.port.scene = lambda t: (dict(scene(t)[0], bitten=bitten(t + 100.)), True)
        with patch.object(play, "FAR_KIN", 6 if on else math.inf):
            end, port = field.beat(minutes=.6, badges=[(self.WIND, self.LIGHT)], who=1)
        return next((t for t, name in field.fallen if name == "嘟噜"), None), beast.hp <= 0, end

    def test_goes_for_the_listed_one_first(self):
        """20261230_025029 第 53 场：62 秒里一大半在打两只雷系小怪，蝶只打到一只。眼前有一条别的种类的血条，以前就先走过去打它，单子上的名牌都不看。"""
        for mine, other in (((8., -9.), (0., 14.)), ((0., -12.), (1., 13.)), ((-9., 9.), (3., 12.)), ((0., 10.), (4., 14.))):
            new, beast, end = self.beat(mine, other)
            old, *_ = self.beat(mine, other, on=False)
            with self.subTest(mine=mine, other=other):
                self.assertEqual(("won", 1), (end.why, end.kills), "别种的走近了顺手打掉，不算只数")
                self.assertLess(new, old - 2.)

    def test_the_one_that_bites_is_hit_back(self):
        """正在咬人的照旧还手（主人 2026-12-30：「挨打了就要还击不然会死」），不分是不是单子上的。"""
        _, beast, end = self.beat((0., -12.), (1., 9.), bites=True)
        self.assertTrue(beast)
        one, port = Escort(((0., 40.), "嘟噜")).beat(run=False)
        port.shot(-math.inf, 1.)
        one.seen_t = t = port.now()
        self.assertFalse(one._harried(t))
        one.rile()
        self.assertTrue(one._harried(t + 1.))
        self.assertFalse(one._harried(t + play.BITES + 1.))

    def test_a_badge_that_ever_matched_is_ours(self):
        """远处的小圆标会认错：读到过一眼对得上的，以后读成什么都照打。"""
        one, _ = Escort(((0., 40.), "嘟噜")).beat(run=False, badges=[(self.WIND, self.LIGHT)])
        row = SimpleNamespace(foreign=-math.inf)
        one.tally.bar = lambda foe: row
        small = fields.foe(size=10.5)
        self.assertFalse(one._elsewise(small))
        row.foreign = 5
        self.assertFalse(one._elsewise(small))
        row.foreign = 6
        self.assertTrue(one._elsewise(small))
        self.assertFalse(one._elsewise(fields.foe(size=12.)), "六七米以内的顺手打掉")
        self.assertFalse(one._elsewise(fields.foe(size=10.5, kind="精英")))


class Central(Escort):
    """真游戏的锁定挑靠正中的，不挑近的。飞着的离镜头近，名牌比站在地上的大。"""
    PLATE = 10.

    def touch(self, name, t, down):
        if name == "target" and down and not (self.lock and self.lock.hp > 0):
            near = [mob for mob in self.mobs if mob.hp > 0 and math.dist(mob.at, self.at) <= self.LOCK_M and self.seen(mob)]
            super().touch(name, t, down)
            self.lock = min(near, key=lambda mob: abs(self.seen(mob)[0] - 960), default=None)
        else:
            super().touch(name, t, down)


class NearerTests(unittest.TestCase):
    def first(self, near, far, on=True, **more):
        field = Central((near, "嘟噜"), (far, "嘟噜"), blow=100., **more)
        with patch.object(play, "NEARBY", 1.3 if on else math.inf):
            end, port = field.beat(count=2, minutes=.6, who=1)
        return field.fallen and field.mobs.index(field.hits[0][1] if field.hits else field.shot_at[0][1]), end, port

    def test_the_near_one_goes_first(self):
        """20261230_025029 第 8、45 场：落地一近一远，先锁了靠正中的远的。"""
        for near, far in (((2.6, 1.6), (-1.5, 13.)), ((-2.8, 2.), (1., 12.)), ((2.4, 1.4), (0., 9.))):
            with self.subTest(near=near, far=far):
                self.assertEqual(0, self.first(near, far)[0])
                self.assertEqual(1, self.first(near, far, on=False)[0], "以前先打远的")
                _, end, port = self.first(near, far)
                self.assertEqual(("won", 2), (end.why, end.kills))

    def test_two_at_about_the_same_distance_are_left_as_they_were(self):
        for near, far in (((3., 9.), (-1.5, 11.)), ((2., 12.), (-1., 13.))):
            new, old = self.first(near, far), self.first(near, far, on=False)
            self.assertEqual((old[0], round(old[2].t, 3)), (new[0], round(new[2].t, 3)))


if __name__ == "__main__":
    unittest.main()
