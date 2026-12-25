"""战斗控制器：给一次界面读数，出一个意图。全部用编出来的角色和读数，不碰画面和按键。"""
import random
import time
from dataclasses import replace
from unittest import TestCase, main

from src.kibo.battle import controller as ct
from src.kibo.battle import policy as po
from src.kibo.battle import profile as pf
from src.kibo.battle.controller import Alert, Controller, Foe, Reading

FREE = {"counter": 0., "dodge_forward": 0., "ultimate": 0., "skill": 1.4, "heavy_attack": 1.4, "attack": 1.4}
LOCKED = dict.fromkeys(FREE, 3.)


def hero(name="甲", swap="entry", element=1, attack=300., order=("coop", "ultimate", "skill", "command_kibo"), follow=None, versus=None):
    M = pf.Move
    moves = {"attack": M("attack", length_s=3., power=attack, free_s={**FREE, "skill": 0., "heavy_attack": 0., "attack": .5}),
             "heavy_attack": M("heavy_attack", hold_s=.25, full_s=1.2, length_s=3., power=80., free_s={**FREE, "skill": 0.}),
             "skill": M("skill", cooldown_s=16., length_s=4., power=300., safe_s=1., swap_s=1.3, free_s=FREE),
             "ultimate": M("ultimate", cost=100, length_s=6., power=900., safe_s=6., free_s={**LOCKED, "swap": 3.}),
             "counter": M("counter", length_s=2.5, power=90., free_s={**FREE, "counter": .4, "attack": .4}),
             "dodge_forward": M("dodge_forward", cooldown_s=1., charges=3, length_s=.5, free_s=dict.fromkeys(FREE, .02)),
             "limit_evade": M("limit_evade", length_s=2.8, safe_s=1., free_s=FREE),
             "coop": M("coop", length_s=3., safe_s=1., power=40., free_s=dict.fromkeys(FREE, .8)),
             "command_kibo": M("command_kibo", cooldown_s=18., length_s=2.5, free_s={**FREE, "attack": .6, "skill": .6, "heavy_attack": .6}),
             swap: M(swap, cooldown_s=24., length_s=4., power=200., safe_s=1.7 if swap == "entry" else 0., free_s=dict.fromkeys(FREE, 1.8))}
    return pf.Profile(1, name, element, moves=moves, swap=swap, order=order, follow=follow or {}, versus=versus or {})


FULL = dict(in_battle=True, active=1, hp=(100, 100, 100), skill=False, ultimate=False, kibo=False, coop=False, swap=False,
            alerts=(), foes=(Foe(hp=80, locked=True),), special=False)


def read(t, **change):
    return Reading(t, **{**FULL, **change})


def ask(c, t, **change):
    """同样的画面连看三次，取最后一次的意图。控制器不信只出现一次的读数。"""
    return [c.decide(read(round(t - .1 + k * .05, 3), **change)) for k in range(3)][-1]


def team(*heroes, **policy):
    return Controller(heroes or (hero("甲"), hero("乙"), hero("丙")), po.change({"lag_ms": 200, **policy}))


class MashTests(TestCase):
    """连点：普攻还没收招也接着点。"""
    def test_only_between_blows_and_only_when_there_is_nothing_else_to_cast(self):
        for order, mash, says in (((), True, "attack"), ((), False, "wait"), (("skill",), True, "wait")):
            c = Controller((hero(order=order),), po.change({"lag_ms": 200}))
            c.pressed(ask(c, 10.), 10.2)
            c.mash = mash
            with self.subTest(order=order, mash=mash):
                self.assertEqual(says, ask(c, 10.22).action)
        c.doing, c.team = "counter", [hero(order=())]          # 上一下是反制：等它做完
        self.assertEqual("wait", ask(c, 10.23).action)

    def test_says_whether_the_game_takes_it(self):
        """上一刀还早着，这一下游戏不理：不算又挥了一刀，也不往后推下一刀的时候。"""
        c = Controller((hero(order=()),), po.change({"lag_ms": 200}))
        blow = ask(c, 10.)
        self.assertEqual([True, False, True], [c.pressed(blow, t) is not False for t in (10.2, 10.3, 10.4)])
        self.assertEqual("attack", c.doing)


class ReactTests(TestCase):
    """快循环。预警亮起 0.7 秒后挨打；反制按下后 0.5 秒内有效，完美闪避只认最后 0.3 秒。"""
    def respond(self, c, alert, seen=10., **change):
        """从预警亮起开始每 50 毫秒读一次，返回第一个意图和它是哪一帧给的。"""
        for k in range(1, 40):
            t = round(seen + k * .05, 3)
            got = c.react(read(t, alerts=(alert,), **change))
            if got:
                return got, t
        return None, None

    def test_yellow_is_countered_inside_the_window(self):
        got, t = self.respond(team(), Alert("黄", 10.))
        self.assertEqual(got.action, "counter")
        self.assertTrue(10.2 <= got.at <= 10.7 and got.at <= got.until <= 10.7)
        self.assertAlmostEqual(got.at, 10.45, places=2)
        self.assertGreaterEqual(t + .2, got.at - .1, "太早给出来会占着手")
        self.assertIn("反制", got.reason)

    def test_red_is_dodged_in_the_last_moment(self):
        got, _ = self.respond(team(), Alert("红", 10.))
        self.assertEqual(got.action, "dodge")
        self.assertTrue(10.4 < got.at < 10.7)

    def test_red_with_a_ready_skill_uses_its_invincibility(self):
        got, t = self.respond(team(), Alert("红", 10.), skill=True)
        self.assertEqual((got.action, t), ("skill", 10.15), "无敌有 1 秒，看清就能按，不用等")
        self.assertIn("无敌", got.reason)
        got, _ = self.respond(team(evade_with_skill=False), Alert("红", 10.), skill=True)
        self.assertEqual(got.action, "dodge")

    def test_the_combined_strike_and_ultimate_also_cover_a_hit(self):
        self.assertEqual(self.respond(team(), Alert("红", 10.), coop=True, skill=True)[0].action, "coop")
        self.assertEqual(self.respond(team(), Alert("红", 10.), ultimate=True)[0].action, "ultimate")
        self.assertEqual(self.respond(team(ultimate="不放"), Alert("红", 10.), ultimate=True)[0].action, "dodge")

    def test_unknown_colour_is_dodged(self):
        self.assertEqual(self.respond(team(), Alert(None, 10.))[0].action, "dodge")

    def test_a_known_hit_time_beats_the_usual_one(self):
        got, _ = self.respond(team(), Alert("红", 10., hit_at=11.4))
        self.assertAlmostEqual(got.at, 11.25, places=2)

    def test_an_enemy_we_know_uses_its_own_timing(self):
        """有的敌人红圈亮起一秒才打到。照通用的 0.7 秒去闪，每次都闪早。"""
        c = Controller((hero(),), po.change({"lag_ms": 200}), {"红": (1.,)})
        got, _ = self.respond(c, Alert("红", 10.), hp=(100,))
        self.assertAlmostEqual(got.at, 10.85, places=2)
        got, _ = self.respond(Controller((hero(),), po.change({"lag_ms": 200}), {"红": (1.,)}), Alert("黄", 10.), hp=(100,))
        self.assertAlmostEqual(got.at, 10.45, places=2, msg="没写的颜色还用通用值")

    def test_two_possible_timings_are_both_covered(self):
        c, pressed = Controller((hero(),), po.change({"lag_ms": 200}), {"红": (.7, 1.6)}), []
        for k in range(1, 40):
            t = round(10. + k * .05, 3)
            if got := c.react(read(t, hp=(100,), alerts=(Alert("红", 10.),) if t < 11. else ())):
                pressed.append((got.action, got.at))
                c.pressed(replace(got, hit=got.hit), got.at + .2)       # 闪早了，不算完美闪避
        self.assertEqual([name for name, _ in pressed], ["dodge", "dodge"], "圈灭了，晚的那一下还是会来")
        self.assertAlmostEqual(pressed[1][1], 11.45, delta=.06)

    def test_a_dodge_is_not_assumed_to_have_worked(self):
        """闪成了才有一秒无敌，而闪没闪成从按键上看不出来。紧跟着的下一击照样要应付。"""
        c = team()
        c.pressed(ct.Intent("dodge", "闪", hit=10.7), 10.55)
        got = [c.react(read(round(10.6 + k * .05, 2), alerts=(Alert("红", 10.5),))) for k in range(1, 12)]
        self.assertIn("dodge", [g.action for g in got if g])

    def test_switches_are_respected(self):
        self.assertEqual(self.respond(team(counter=False), Alert("黄", 10.))[0].action, "dodge")
        self.assertEqual(self.respond(team(counter=False, dodge=False), Alert("黄", 10.))[0], None)

    def test_too_late_means_no_flailing(self):
        self.assertIsNone(team().react(read(10.65, alerts=(Alert("黄", 10.),))))

    def test_locked_in_an_entry_skill_cannot_answer_early(self):
        c = team()
        c.decide(read(9.))
        c.pressed(ct.Intent("swap", "换人", slot=2), 9.8)      # 入场技锁 1.8 秒，前 1.7 秒无敌
        self.assertIsNone(self.respond(c, Alert("红", 10.), active=2)[0], "无敌盖得住，不用动")
        c = team(hero(), replace(hero(), moves={**hero().moves, "entry": replace(hero().moves["entry"], safe_s=0.)}))
        c.decide(read(9.))
        c.pressed(ct.Intent("swap", "换人", slot=2), 9.8)
        self.assertIsNone(self.respond(c, Alert("红", 10.), active=2, hp=(100, 100))[0], "动不了就别乱按")

    def test_when_a_dodge_is_impossible_guard_instead(self):
        stuck = replace(hero(), moves={**hero().moves, "skill": replace(hero().moves["skill"], safe_s=.2, free_s={**FREE, "dodge_forward": 1.4})})
        c = team(stuck)
        c.decide(read(9.9, active=1, hp=(100,)))
        c.pressed(ct.Intent("skill", "放技能"), 10.)
        got, _ = self.respond(c, Alert("红", 10.), hp=(100,))
        self.assertEqual(got.action, "counter")
        self.assertIn("挡", got.reason)

    def test_a_warning_seen_once_is_remembered_through_a_blind_moment(self):
        c = team()
        c.react(read(10.05, alerts=(Alert("黄", 10.),)))
        got = [c.react(Reading(10. + k * .05)) for k in range(2, 12)]
        self.assertIn("counter", [g.action for g in got if g])

    def test_each_warning_gets_exactly_one_answer(self):
        c, pressed = team(), []
        for k in range(60):
            t = round(10. + k * .05, 3)
            alerts = tuple(a for a in (Alert("黄", 10.), Alert("黄", 11.)) if a.seen_at <= t < a.seen_at + 1.)
            if got := c.react(read(t, alerts=alerts)):
                c.pressed(got, max(t + .14, got.at))
                pressed.append(got)
        self.assertEqual([g.action for g in pressed], ["counter", "counter"])
        for got, hit in zip(pressed, (10.7, 11.7)):
            self.assertAlmostEqual(got.at, hit - .25, delta=.06)

    def test_a_warning_that_goes_away_is_forgotten(self):
        c = team()
        c.react(read(10., alerts=(Alert("红", 10., hit_at=12.),)))
        for k in range(1, 6):
            self.assertIsNone(c.react(read(10. + k * .05)))
        self.assertIsNone(c.react(read(11.7)))

    def test_a_warning_is_answered_even_when_nothing_else_is_readable(self):
        c = team()
        got = [c.react(Reading(round(10. + k * .05, 2), alerts=(Alert("红", 10.),))) for k in range(1, 14)]
        self.assertIn("dodge", [g.action for g in got if g])

    def test_nothing_coming_means_nothing_to_do(self):
        self.assertIsNone(team().react(read(10.)))
        self.assertIsNone(team().react(Reading(10.)))

    def test_it_is_fast_enough(self):
        c, worst = team(), 0.
        for k in range(3000):
            t = k * .05
            r = read(t, alerts=(Alert(("黄", "红", "地面", None)[k // 20 % 4], t - t % 1),), skill=k % 7 == 0)
            start = time.perf_counter()
            got = c.react(r)
            worst = max(worst, time.perf_counter() - start)
            if got:
                c.pressed(got, t + .1)
        self.assertLess(worst, .030)


class DecideTests(TestCase):
    def test_priority(self):
        everything = dict(coop=True, ultimate=True, skill=True, kibo=True)
        seen = []
        for name in ("coop", "ultimate", "skill", "kibo", None):
            seen.append(ask(team(), 10., **everything).action)
            everything[name] = False
        self.assertEqual(seen, ["coop", "ultimate", "skill", "command_kibo", "attack"])

    def test_the_profile_decides_which_comes_first(self):
        c = team(hero(order=("coop", "skill", "ultimate")))
        self.assertEqual(ask(c, 10., hp=(100,), ultimate=True, skill=True).action, "skill")

    def test_ultimate_rules(self):
        weak, strong = (Foe(hp=80, stance=60, locked=True),), (Foe(hp=80, stance=0, broken=True, locked=True),)
        self.assertEqual(ask(team(ultimate="不放"), 10., ultimate=True).action, "attack")
        self.assertEqual(ask(team(ultimate="留给破绽"), 10., ultimate=True, foes=weak).action, "attack")
        self.assertEqual(ask(team(ultimate="留给破绽"), 10., ultimate=True, foes=strong).action, "ultimate")
        self.assertEqual(ask(team(ultimate="留给破绽"), 10., ultimate=True).action, "ultimate", "没有架势槽的敌人不用留")
        c = team(ultimate="留给破绽")
        got = [c.decide(read(10. + k, ultimate=True, foes=weak)).action for k in range(40)]
        self.assertIn("ultimate", got, "一直等不到破绽也不能永远攒着")
        self.assertEqual(ask(team(), 10., ultimate=True, foes=(Foe(hp=3, locked=True),)).action, "attack", "快死的敌人不值得")

    def test_follow_up_after_the_skill_is_held_to_full_charge(self):
        c = team(hero(follow={"skill": ("heavy_attack", 400., 1.8)}))
        first = ask(c, 10., hp=(100,), skill=True)
        c.pressed(first, 10.2)
        self.assertEqual(c.decide(read(10.5, hp=(100,))).action, "wait", "技能还没打完，接不上，也别空按")
        got = c.decide(read(11.4, hp=(100,)))
        self.assertEqual((got.action, got.hold_s), ("heavy_attack", 1.2))
        c.pressed(got, 11.6)
        self.assertEqual(c.decide(read(13.2, hp=(100,))).action, "attack", "只接一次")

    def test_does_not_cut_its_own_skill_short(self):
        """星决技随时能打断星鸣技，可一打断，星鸣技后面几下就没了。防守除外。"""
        c = team(hero(order=("skill", "ultimate")))
        c.pressed(ask(c, 10., hp=(100,), skill=True, ultimate=True), 10.2)
        self.assertEqual(ask(c, 10.7, hp=(100,), ultimate=True).action, "wait")
        self.assertEqual(ask(c, 11.5, hp=(100,), ultimate=True).action, "ultimate")
        c = team(hero(order=("skill", "ultimate")))
        c.pressed(ask(c, 10., hp=(100,), skill=True, ultimate=True), 10.2)
        got = [c.react(read(round(10.6 + k * .05, 2), hp=(100,), ultimate=True, alerts=(Alert("红", 10.6),))) for k in range(8)]
        self.assertIn("ultimate", [g.action for g in got if g])

    def test_a_key_the_game_ignored_changes_nothing(self):
        """上一招没做完时按的键游戏不理。当它生效了，就会以为自己早能动了。"""
        c = team(hero(follow={"skill": ("heavy_attack", 400., 1.8)}))
        c.pressed(ask(c, 10., hp=(100,), skill=True), 10.2)
        c.pressed(ct.Intent("attack", "空按"), 10.4)
        self.assertEqual(c.decide(read(10.5, hp=(100,))).action, "wait")
        self.assertEqual(c.decide(read(11.4, hp=(100,))).action, "heavy_attack")

    def test_one_stray_ready_light_is_not_believed(self):
        """星决技其实没亮、读错了一次：按下去游戏不理，自己却以为有六秒无敌，就会站着挨打。"""
        c = team()
        got = [c.decide(read(10. + k * .05, ultimate=k in (3, 4), coop=k == 5, skill=k in (7, 8), kibo=k == 9, swap=k == 11)).action
               for k in range(14)]
        self.assertEqual(set(got), {"attack"})

    def test_a_press_that_did_not_take_is_noticed(self):
        """按了星鸣技，画面却一直说它还好着：没按成。不能当自己还在无敌。"""
        c = team()
        c.pressed(ask(c, 10., skill=True), 10.2)
        alert = (Alert("红", 10.4),)
        got = [c.react(read(round(10.45 + k * .05, 2), skill=True, alerts=alert)) for k in range(12)]
        self.assertTrue({g.action for g in got if g} & {"skill", "dodge"}, got)
        c = team()
        c.pressed(ask(c, 10., skill=True), 10.2)
        got = [c.react(read(round(10.45 + k * .05, 2), skill=False, alerts=alert)) for k in range(12)]
        self.assertEqual([g for g in got if g], [], "按成了就有一秒无敌，不用再躲")

    def test_a_poor_follow_up_is_skipped(self):
        """蓄力 1.2 秒才 100 倍率，不如接着普攻。"""
        c = team(hero(follow={"skill": ("heavy_attack", 100., 1.8)}))
        c.pressed(ask(c, 10., hp=(100,), skill=True), 10.2)
        self.assertEqual(c.decide(read(11.5, hp=(100,))).action, "attack")

    def test_the_screen_catching_up_does_not_cause_a_second_press(self):
        c = team()
        c.pressed(ask(c, 10., skill=True), 10.2)
        self.assertNotEqual(c.decide(read(10.25, skill=True)).action, "skill")
        self.assertEqual(ask(c, 12.5, skill=True).action, "skill", "两秒后画面还说好了，就是刚才没按上")

    def test_unreadable_cooldown_falls_back_to_counting(self):
        c = team()
        c.decide(read(10., skill=True))
        c.pressed(ct.Intent("skill", "放技能"), 10.2)
        self.assertNotEqual(c.decide(read(20., skill=None)).action, "skill")
        self.assertEqual(ask(c, 27.5, skill=None).action, "skill")
        self.assertEqual(ask(team(), 10., skill=None, ultimate=None, kibo=None, coop=None).action, "attack", "没看清又没数过，不乱放")

    def test_does_not_start_something_long_when_a_hit_is_coming(self):
        slow = replace(hero(), moves={**hero().moves, "ultimate": replace(hero().moves["ultimate"], safe_s=0.)})
        c = team(slow, evade_with_skill=False)
        coming = (Alert("红", 10., hit_at=11.5),)
        self.assertEqual(c.decide(read(10., hp=(100,), ultimate=True, alerts=coming)).action, "attack")
        self.assertEqual(ask(c, 13., hp=(100,), ultimate=True).action, "ultimate")

    def test_target_choice(self):
        two = (Foe(hp=90, kind="首领", locked=True), Foe(hp=20, kind="小怪"))
        self.assertEqual(ask(team(), 10., foes=two).action, "attack")
        for want in ("血少的", "小怪"):
            self.assertEqual(ask(team(target=want), 10., foes=two).action, "target")
        self.assertEqual(ask(team(target="首领"), 10., foes=two).action, "attack")
        c = team(target="小怪")
        c.pressed(ask(c, 10., foes=two), 10.2)
        self.assertEqual(c.decide(read(10.4, foes=two)).action, "attack", "换一次要等画面反应，不能连着换")


class SwapTests(TestCase):
    def test_goes_to_the_healthy_one_when_hurt(self):
        got = ask(team(), 10., hp=(30, 60, 90), swap=True)
        self.assertEqual((got.action, got.slot), ("swap", 3))
        self.assertIn("血", got.reason)

    def test_never_to_someone_down_or_unseen(self):
        self.assertEqual(ask(team(), 10., hp=(40, 0, None), swap=True).action, "attack")
        self.assertEqual(ask(team(), 10., hp=(30, 60, 90), swap=False).action, "attack")
        self.assertEqual(ask(team(swap=False), 10., hp=(90, 90, 90), swap=True).action, "attack")

    def test_leaves_right_after_the_skill_because_it_finishes_on_its_own(self):
        c = team()
        c.pressed(ask(c, 10., skill=True, swap=True), 10.2)
        got = ask(c, 10.6, swap=True)
        self.assertEqual(got.action, "swap")
        self.assertIn(got.slot, (2, 3))
        c.pressed(got, 10.8)
        self.assertNotEqual(c.decide(read(11., active=got.slot, swap=True)).action, "swap", "刚换过，隔几秒再说")

    def test_stays_until_a_skill_that_would_be_cut_short_is_done(self):
        short = replace(hero(), moves={**hero().moves, "skill": replace(hero().moves["skill"], swap_s=0.)})
        c = team(short, hero("乙"))
        c.pressed(ask(c, 10., hp=(100, 100), skill=True, swap=True), 10.2)
        self.assertEqual(c.decide(read(10.6, hp=(100, 100), swap=True)).action, "wait")
        self.assertEqual(ask(c, 11.6, hp=(100, 100), swap=True).action, "swap")

    def test_finishes_the_charged_hit_before_leaving(self):
        c = team(hero(follow={"skill": ("heavy_attack", 400., 2.5)}), hero("乙"))
        c.pressed(ask(c, 10., hp=(100, 100), skill=True, swap=True), 10.2)
        c.pressed(ask(c, 11.5, hp=(100, 100), swap=True), 11.7)
        self.assertEqual(ask(c, 13.5, hp=(100, 100), swap=True).action, "attack", "强化重击还有几下没打完")
        self.assertEqual(ask(c, 14.1, hp=(100, 100), swap=True).action, "swap")

    def test_prefers_the_element_that_hurts_more(self):
        c = team(hero("甲"), hero("乙", versus={5: -.25}), hero("丙", versus={5: .25}))
        c.pressed(ask(c, 10., skill=True), 10.2)
        self.assertEqual(ask(c, 12., swap=True, foes=(Foe(hp=80, elements=(5,), locked=True),)).slot, 3)

    def test_alone_never_swaps(self):
        c = team(hero())
        got = {c.decide(read(10. + k, hp=(60,), swap=True, skill=k % 5 == 0)).action for k in range(40)}
        self.assertNotIn("swap", got)
        self.assertNotIn("retreat", got)

    def test_someone_swapped_by_hand_or_by_the_game(self):
        c = team(hero("甲", order=("ultimate",)), hero("乙", order=("skill",)))
        c.decide(read(10., hp=(100, 100)))
        for k in range(4):      # 看两次才认换了人，他的灯再连亮三次才信
            got = c.decide(read(11. + k * .1, hp=(0, 100), active=2, skill=True, ultimate=True))
        self.assertEqual(got.action, "skill")


class StopTests(TestCase):
    def test_retreat_line_needs_more_than_one_bad_reading(self):
        c = team(hero(), retreat_hp=25)
        self.assertEqual(c.decide(read(9.8, hp=(4,))).action, "attack", "开打第一眼就读错也不能掉头就跑")
        self.assertEqual(c.decide(read(9.9, hp=(80,))).action, "attack")
        self.assertEqual(c.decide(read(10., hp=(80,))).action, "attack")
        self.assertEqual(c.decide(read(10.1, hp=(3,))).action, "attack", "单独跳一次多半是读错")
        self.assertEqual(c.decide(read(10.2, hp=(80,))).action, "attack")
        got = [c.decide(read(10.3 + k * .1, hp=(20,))).action for k in range(4)]
        self.assertEqual(got[-1], "retreat")
        self.assertEqual(c.decide(read(11., hp=(90,))).action, "retreat", "说了撤就不反悔")

    def test_retreats_only_when_nobody_can_take_over(self):
        c = team(retreat_hp=25)
        self.assertEqual([c.decide(read(10. + k * .1, hp=(20, 20, 90), swap=True)).action for k in range(5)][-1], "swap")
        c = team(retreat_hp=25)
        got = [c.decide(read(10. + k * .1, hp=(20, 20, None), swap=True)).action for k in range(5)]
        self.assertEqual(got[-1], "retreat", "剩下那个从没看清过，不能指望")

    def test_two_down_is_enough(self):
        c = team(stop_downs=2)
        got = [c.decide(read(10. + k * .1, hp=(0, 0, 100), active=3)) for k in range(5)][-1]
        self.assertEqual(got.action, "retreat")
        self.assertIn("倒下", got.reason)
        c = team(stop_downs=3, retreat_hp=0)
        self.assertEqual([c.decide(read(10. + k * .1, hp=(0, 0, 100), active=3)).action for k in range(5)][-1], "attack")

    def test_a_fight_that_never_ends_is_given_up(self):
        c = team(max_s=30)
        self.assertEqual(c.decide(read(10.)).action, "attack")
        self.assertEqual(c.decide(read(41.)).action, "retreat")

    def test_special_kibo_stops_everything_at_once(self):
        for ask in ("react", "decide"):
            c = team()
            c.decide(read(9.))
            got = getattr(c, ask)(read(10., special=True, skill=True, ultimate=True, alerts=(Alert("黄", 9.9),)))
            self.assertEqual(got.action, "stop")
            self.assertIn("特殊", got.reason)
            later = [f(read(10.1 + k * .1, special=None, skill=True, alerts=(Alert("红", 10.),))).action
                     for k in range(20) for f in (c.react, c.decide)]
            self.assertEqual(set(later), {"stop"}, "一旦认出就再也不出手")

    def test_while_retreating_it_only_dodges(self):
        c = team(stop_downs=1)
        for k in range(4):
            c.decide(read(10. + k * .1, hp=(100, 0, 100)))
        got = [c.react(read(11. + k * .05, hp=(100, 0, 100), skill=True, coop=True, alerts=(Alert("黄", 11.),))) for k in range(1, 12)]
        self.assertEqual({g.action for g in got if g}, {"dodge"})


class BlindTests(TestCase):
    def test_before_anything_is_seen_do_nothing(self):
        c = team()
        self.assertEqual({c.decide(Reading(10. + k * .1)).action for k in range(10)}, {"wait"})
        self.assertEqual(c.decide(Reading(18.5)).action, "stop", "从头到尾都看不清，也要有个了结")

    def test_short_then_long_then_too_long(self):
        c = team()
        c.decide(read(10., skill=True))
        acts = [(round(k * .1, 1), c.decide(Reading(10. + k * .1)).action) for k in range(1, 120)]
        early, middle, late = {a for t, a in acts if t < .9}, {a for t, a in acts if 1.2 < t < 7.8}, {a for t, a in acts if t > 8.2}
        self.assertEqual((early, middle, late), ({"attack"}, {"wait"}, {"stop"}))
        self.assertEqual(ask(c, 23., skill=True).action, "skill", "看清了就接着打")

    def test_not_in_battle(self):
        c = team()
        c.decide(read(10.))
        self.assertEqual([c.decide(read(10.1 + k * .1, in_battle=False)).action for k in range(3)][-1], "wait")
        self.assertEqual(c.decide(read(11.)).action, "attack")

    def test_strangers_and_missing_enemy_data(self):
        c = Controller([None, None], po.Policy())
        self.assertEqual(ask(c, 10., hp=(100, 100), skill=True, foes=None).action, "skill")
        self.assertEqual(ask(c, 10.1, hp=(100, 100), active=None, skill=True, foes=None, alerts=None).action, "skill")
        for bad in ([], [None] * 4):
            with self.assertRaises(ValueError):
                Controller(bad)

    def test_any_mix_of_readings_gets_a_sane_answer(self):
        """乱读一万次：不报错、不停摆，换人只换活着的，认出特殊以后只剩停手。"""
        rnd = random.Random(20261222)
        pick = lambda *values: rnd.choice(values)
        for size in (1, 2, 3):
            c = Controller([hero("甲"), None, hero("丙", "exit")][:size], po.change({"stop_downs": 3, "retreat_hp": 0, "max_s": 1800}))
            t, special = 0., False
            for step in range(3400):
                t += rnd.uniform(.02, .2)
                special = special or step == 3300
                r = Reading(t, pick(True, True, None), pick(None, *range(1, size + 1)),
                            tuple(pick(None, rnd.randint(1, 100)) for _ in range(size)), pick(True, False, None), pick(True, False, None),
                            pick(True, False, None), pick(True, False, None), pick(True, False, None),
                            pick(None, (), (Alert(pick("黄", "红", "地面", None), t - rnd.random()),)),
                            pick(None, (), (Foe(pick(None, 50), pick((), (5,)), pick(None, 40), pick(None, True, False)),)), special or None)
                fast, slow = c.react(r), c.decide(r)
                self.assertIn(slow.action, ct.ACTIONS)
                for got in filter(None, (fast, slow)):
                    self.assertTrue(got.reason)
                    if got.action == "swap":
                        self.assertTrue(1 <= got.slot <= size and got.slot != c.active)
                    if special:
                        self.assertEqual(got.action, "stop")
                    if rnd.random() < .7:
                        c.pressed(got, t + rnd.uniform(.05, .25))

    def test_a_warning_outside_a_battle_is_ignored(self):
        """菜单、过场里把别的圈认成预警，也不能乱按。"""
        c = team()
        got = [c.react(read(round(10. + k * .05, 2), in_battle=False, skill=True, alerts=(Alert("黄", 10.),))) for k in range(14)]
        self.assertEqual([g for g in got if g], [])

    def test_the_two_loops_may_read_different_parts_of_one_frame(self):
        """快循环只读预警，慢循环读其余的，时刻一样。谁读到的都不能丢，认出特殊奇波更不能丢。"""
        c = team()
        for k in range(3):
            c.react(Reading(10. + k * .05, alerts=()))
            got = c.decide(read(10. + k * .05, alerts=None, skill=True))
        self.assertEqual(got.action, "skill")
        c.react(Reading(10.2, alerts=()))
        self.assertEqual(c.decide(read(10.2, alerts=None, special=True)).action, "stop")

    def test_the_fast_loop_uses_what_the_slow_loop_just_saw(self):
        c, got = team(), []
        for k in range(12):
            t = round(10. + k * .05, 2)
            c.decide(read(t, alerts=None, skill=True))
            got.append(c.react(Reading(t, alerts=(Alert("红", 10.),))))
        self.assertIn("skill", [g.action for g in got if g], "星鸣技刚确认过是好的，躲攻击时该用上")

    def test_an_interrupted_attack_is_forgotten_even_with_gaps(self):
        c = team()
        c.react(read(10., alerts=(Alert("红", 10., hit_at=12.),)))
        for k in range(1, 10):
            c.react(read(10. + k * .05, alerts=() if k % 2 else None))
        self.assertIsNone(c.react(read(11.7, alerts=None)))

    def test_none_is_fine_for_every_field_and_so_are_lists(self):
        c = team()
        self.assertEqual(ask(c, 9., hp=None).action, "attack")
        c.pressed(ask(c, 10., skill=True), 10.2)
        self.assertEqual(ask(c, 12., swap=True, foes=[Foe(hp=80, elements=None, locked=True)]).action, "swap")
        c = team()
        c.react(read(11., alerts=[Alert("红", 11., hit_at=13.)]))
        for k in range(1, 6):
            c.react(read(11. + k * .05, alerts=[]))
        self.assertIsNone(c.react(read(12.7, alerts=[])))

    def test_zero_and_one_mean_no_and_yes(self):
        """识别代码算出来的常常是 numpy 布尔或 0、1，不是 Python 的 False。「没好」不能被当成「看不清」去猜。"""
        dark = dict(in_battle=1, skill=0, ultimate=0, kibo=0, coop=0, swap=0, special=0)
        c = team()
        self.assertEqual({c.decide(read(10. + k * .2, **dark)).action for k in range(200)}, {"attack"})
        c = team()
        c.pressed(ask(c, 10., skill=1), 10.2)
        got = [c.react(read(round(10.45 + k * .05, 2), **dark, alerts=(Alert("红", 10.4),))) for k in range(12)]
        self.assertEqual([g for g in got if g], [], "灯灭了就是按成了，有一秒无敌")


class StuckLightTests(TestCase):
    """界面识别最常见的毛病：某盏灯从此看不清了，或者一直说「好了」。都不能耽误普攻。"""
    def fight(self, first, later, seconds=20):
        c, pressed = team(hero()), []
        ask(c, 10., hp=(100,), **first)
        for k in range(int(seconds / .05)):
            t = round(10.05 + k * .05, 2)
            got = c.decide(read(t, hp=(100,), **later))
            if got.action != "wait":
                pressed.append(got.action)
                c.pressed(got, t + .1)
        return pressed

    def test_a_light_that_can_no_longer_be_read(self):
        for name in ("coop", "ultimate", "skill"):
            pressed = self.fight({name: True}, {name: None})
            self.assertLessEqual(len([x for x in pressed if x == name]), 2, name)
            self.assertGreater(pressed.count("attack"), 20, name)

    def test_a_light_that_is_always_on(self):
        for name in ("coop", "ultimate", "skill"):
            pressed = self.fight({name: True}, {name: True})
            self.assertGreater(pressed.count("attack"), 20, name)
            self.assertGreater(pressed.count(name), 2, "也不能从此再也不试")

    def test_one_stray_break_is_not_believed(self):
        """破绽读错一次：不能把攒着的星决技放掉，也不能把还没落下来的攻击忘掉。"""
        c = team(ultimate="留给破绽")
        got = [c.decide(read(10. + k * .05, ultimate=True, foes=(Foe(hp=80, stance=60, broken=k % 10 == 9, locked=True),))).action
               for k in range(60)]
        self.assertNotIn("ultimate", got)
        c, got = Controller((hero(),), po.change({"lag_ms": 200}), {"红": (1.6,)}), []
        for k in range(1, 32):
            t = round(10. + k * .05, 2)
            foe = Foe(hp=80, broken=k == 25, locked=True)
            got.append(c.react(read(t, hp=(100,), foes=(foe,), alerts=(Alert("红", 10.),) if t < 11. else ())))
        self.assertIn("dodge", [g.action for g in got if g])

    def test_an_unreadable_stance_bar_is_not_the_same_as_none(self):
        c = team(ultimate="留给破绽")
        got = [c.decide(read(10. + k * .05, ultimate=True, foes=(Foe(hp=80, stance=60 if k % 5 else None, broken=False, locked=True),))).action
               for k in range(1, 60)]
        self.assertNotIn("ultimate", got)

    def test_lights_belong_to_whoever_is_on_the_field(self):
        """刚换上来的人灯还看不清：不能把上一个人的「好了」算在他头上。"""
        c = team(hero("甲"), hero("乙", "exit"))
        ask(c, 10., hp=(100, 100), skill=True, ultimate=True)
        c.pressed(ct.Intent("swap", "换人", slot=2), 10.1)
        got = {c.decide(read(round(10.15 + k * .05, 2), hp=(100, 100), active=2, skill=None, ultimate=None)).action for k in range(20)}
        self.assertEqual(got & {"skill", "ultimate"}, set())

    def test_one_stray_health_bar_does_not_change_the_target(self):
        c = team(target="血少的")
        got = [c.decide(read(10. + k * .05, foes=(Foe(hp=80, locked=True), Foe(hp=5 if k % 10 == 9 else 85)))).action for k in range(60)]
        self.assertNotIn("target", got)


class WordTests(TestCase):
    def test_words_for_people(self):
        text = str(ct.Intent("swap", "血量 20%，换血多的上", slot=3))
        self.assertEqual(text, "换到 3 号位：血量 20%，换血多的上")
        self.assertEqual(str(ct.Intent("attack", "没有别的可放")), "普攻：没有别的可放")


if __name__ == "__main__":
    main()
