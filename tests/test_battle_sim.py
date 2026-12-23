"""离线对战模拟。敌人和队伍都是编的；用真实数据的测试在没有本机数据时跳过。"""
from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
from unittest import TestCase, main, skipUnless
from unittest.mock import patch

from src.kibo.battle import profile as pf
from src.kibo.battle import sim
from src.kibo.battle.controller import Controller, Intent, Reading
from src.kibo.battle.policy import Policy, change
from tests.test_battle_controller import hero

M = pf.Move
YELLOW = sim.Strike(2., ((1.1, 60., True),), ((.4, "黄"),), ((.8, 1.1),), 4.)
RED = sim.Strike(2., ((1.1, 60., False),), ((.4, "红"),), ((.8, 1.1),), 4.)
QUIET = sim.Strike(1.5, ((.6, 20., False),), (), (), 3.)
BRUTE = sim.Enemy("编的精英", "精英", 6000., 25., (YELLOW, RED, QUIET), (5,), stance=15., rest_s=(1., 2.))
DUMMY = sim.Enemy("木桩", "小怪", 900., 0., ())


def fighter(name="甲", swap="entry", **kw):
    """在控制器测试的角色上补齐模拟要用的命中、回能和削架势。"""
    p = hero(name, swap, **kw)
    extra = {"attack": dict(steps_s=(0., .5, 1.1), hits_s=(.2, .3, .7, 1.4, 1.5), energy=4.5, kibo_energy=18., stance=1.2, length_s=2.),
             "skill": dict(hits_s=(.4, .8), energy=3., kibo_energy=12., stance=.8), "ultimate": dict(hits_s=(2., 3.), stance=2.),
             "heavy_attack": dict(hits_s=(.5,), energy=2., stance=.5), swap: dict(hits_s=(.6,), energy=3., stance=.9), "coop": dict(hits_s=(.5,))}
    return replace(p, moves={k: replace(m, **extra.get(k, {})) for k, m in p.moves.items()})


TEAM = (fighter("甲", follow={"skill": ("heavy_attack", 350., 1.8)}), fighter("乙", "exit", attack=200.), fighter("丙", "exit", attack=200.))


def ours(team=TEAM, **policy):
    return lambda: Controller(team, change(policy))


def many(brain, enemies=(BRUTE,), team=TEAM, games=12, **kw):
    return [sim.fight(team, enemies, brain(), seed=s, **kw) for s in range(games)]


def mean(rows, name):
    return sum(getattr(r, name) for r in rows) / len(rows)


class WorldTests(TestCase):
    def test_same_seed_same_fight(self):
        a, b, c = (sim.fight(TEAM, (BRUTE,), ours()(), seed=s) for s in (5, 5, 6))
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_time_to_kill_follows_the_numbers(self):
        """木桩 900 份血，普攻每轮 300、2 秒一轮。"""
        got = sim.fight(TEAM, (DUMMY,), sim.AttackOnly(), seed=1, eyes=sim.PERFECT, hands=sim.INSTANT)
        self.assertEqual((got.outcome, got.hurt, got.downs), ("赢", 0., 0))
        self.assertTrue(5. <= got.seconds <= 7.5, got.seconds)

    def test_element_edge_changes_damage(self):
        good, bad = ((fighter(versus={5: v}),) for v in (.25, -.25))
        target = replace(DUMMY, elements=(5,), hp=3000.)
        fast, slow = (sim.fight(t, (target,), sim.AttackOnly(), seed=1, eyes=sim.PERFECT, hands=sim.INSTANT).seconds for t in (good, bad))
        self.assertLess(fast, slow * .8)

    def test_warning_comes_first_and_standing_still_hurts(self):
        rows = many(sim.AttackOnly, games=4)
        self.assertTrue(all(r.hurt > 0 for r in rows))

    def test_skills_obey_cooldown_and_energy(self):
        class Masher:
            """每样都乱按。"""
            def __init__(self): self.n = 0
            def pressed(self, intent, t): pass
            def step(self, r):
                self.n += 1
                return Intent(("skill", "ultimate", "command_kibo", "attack", "coop")[self.n % 5], "乱按")
        got = sim.fight((fighter(),), (replace(DUMMY, hp=1e9),), Masher(), seed=1, eyes=sim.PERFECT, hands=sim.INSTANT, limit_s=60.)
        self.assertEqual(got.outcome, "超时")
        self.assertLessEqual(got.casts["skill"], 4)
        self.assertLessEqual(got.casts["ultimate"], 3)
        self.assertGreaterEqual(got.casts["ultimate"], 1)
        self.assertEqual(got.casts.get("coop", 0), 0, "木桩没有架势槽")

    def test_swaps_cost_points(self):
        class Dancer:
            def pressed(self, intent, t): pass
            def step(self, r): return Intent("swap", "一直换", slot=r.active % 3 + 1)
        got = sim.fight(TEAM, (replace(DUMMY, hp=1e9),), Dancer(), seed=1, eyes=sim.PERFECT, hands=sim.INSTANT, limit_s=60.)
        self.assertTrue(5 <= got.casts["swap"] <= 60 / 8)

    def test_a_counter_stops_the_strike_and_chips_the_stance(self):
        only = replace(BRUTE, strikes=(YELLOW,), hp=1e9, stance=1e9)
        got = sim.fight(TEAM, (only,), ours(swap=False)(), seed=3, eyes=sim.PERFECT, hands=sim.INSTANT, limit_s=60.)
        self.assertGreaterEqual(got.parried[0], 5)
        self.assertEqual(got.parried[0], got.parried[1], "眼睛准、手也准时，黄圈一个都不该漏")
        self.assertEqual(got.hurt, 0.)

    def test_a_broken_enemy_does_not_fight_back(self):
        """架势破了以后，之前排好的出招也要作废。"""
        only = replace(BRUTE, strikes=(QUIET,), hp=1e9, stance=.5, coop_at=0.)
        got = sim.fight(TEAM[:1], (only,), sim.AttackOnly(), seed=2, limit_s=11.)
        self.assertEqual((got.breaks, got.hurt), (1, 0.))

    def test_a_dodge_in_the_window_costs_nothing(self):
        only = replace(BRUTE, strikes=(RED,), hp=1e9, stance=0.)
        got = sim.fight(TEAM, (only,), ours(swap=False, evade_with_skill=False)(), seed=3, eyes=sim.PERFECT, hands=sim.INSTANT, limit_s=60.)
        self.assertGreaterEqual(got.dodged[0], 5)
        self.assertEqual((got.dodged[0], got.hurt), (got.dodged[1], 0.))

    def test_the_combined_strike_breaks_the_stance(self):
        tough = replace(BRUTE, hp=1e9, stance=6., strikes=(QUIET,))
        got = sim.fight(TEAM, (tough,), ours()(), seed=1, limit_s=60.)
        self.assertGreaterEqual(got.casts["coop"], 2)
        self.assertGreaterEqual(got.breaks, got.casts["coop"])

    def test_several_enemies(self):
        got = sim.fight(TEAM, (replace(DUMMY, name="一"), replace(DUMMY, name="二")), ours(target="血少的")(), seed=1)
        self.assertEqual(got.outcome, "赢")


class EndTests(TestCase):
    """什么情况都要有个了结，不会卡住，也不会乱按。"""
    def test_nothing_readable(self):
        got = sim.fight(TEAM, (BRUTE,), ours()(), seed=1, eyes=replace(sim.Eyes(), blank=1.))
        self.assertEqual((got.casts, got.outcome in ("停", "倒光", "超时")), ({}, True))

    def test_goes_dark_in_the_middle(self):
        got = sim.fight(TEAM, (replace(BRUTE, hurt=1.),), ours()(), seed=1, eyes=replace(sim.Eyes(), dark_from=10.))
        self.assertEqual(got.outcome, "停")
        self.assertLess(got.seconds, 20.)
        self.assertGreater(got.casts["attack"], 0)

    def test_special_kibo_is_never_hit_again(self):
        got = sim.fight(TEAM, (replace(BRUTE, hp=1e6),), ours()(), seed=1, eyes=replace(sim.Eyes(), special_from=8.))
        self.assertEqual(got.outcome, "停")
        self.assertLess(got.seconds, 8.6)
        self.assertLess(got.last_cast, 8.3)

    def test_alone_and_losing_means_retreat(self):
        rows = many(ours(TEAM[:1]), (replace(BRUTE, hp=1e6, hurt=40.),), TEAM[:1], games=6, limit_s=400.)
        self.assertTrue(all(r.outcome in ("撤", "倒光") for r in rows), rows)
        self.assertGreaterEqual(sum(r.outcome == "撤" for r in rows), 4)
        self.assertGreater(min(r.seconds for r in rows), 10., "不能一开打就跑")

    def test_everyone_down_and_running_out_of_time(self):
        killer = replace(BRUTE, hp=1e9, hurt=500.)
        self.assertEqual(sim.fight(TEAM, (killer,), sim.AttackOnly(), seed=1).outcome, "倒光")
        self.assertEqual(sim.fight(TEAM, (replace(DUMMY, hp=1e9),), sim.AttackOnly(), seed=1, limit_s=20.).outcome, "超时")

    def test_an_enemy_we_know_nothing_about(self):
        got = sim.fight(TEAM, (DUMMY,), ours()(), seed=1, eyes=replace(sim.Eyes(), foes=False))
        self.assertEqual(got.outcome, "赢")


class ComparisonTests(TestCase):
    def test_beats_both_yardsticks_on_a_made_up_elite(self):
        mine, plain, masher = many(ours()), many(sim.AttackOnly), many(sim.PressWhenReady)
        for other in (plain, masher):
            self.assertLess(mean(mine, "hurt"), mean(other, "hurt") * .8)
        self.assertLess(mean(mine, "seconds"), mean(plain, "seconds") * .9)
        self.assertTrue(all(r.outcome == "赢" for r in mine), [r.outcome for r in mine])

    def test_table(self):
        rows = sim.compare(TEAM, {"木桩": (DUMMY,)}, games=3, seed=1)
        self.assertEqual({r["打法"] for r in rows}, set(sim.brains(TEAM)))
        text = sim.table(rows)
        self.assertIn("木桩", text)
        self.assertIn("只会普攻", text)

    def test_the_official_replica_follows_its_tree(self):
        got = many(sim.Official, games=4, eyes=sim.PERFECT, hands=sim.INSTANT)
        self.assertTrue(all(r.casts.get("coop", 0) == 0 and r.casts.get("command_kibo", 0) == 0 for r in got), "官方托管不放合击和奇波技")
        self.assertTrue(all(r.casts.get("heavy_attack", 0) == 0 for r in got))
        charged = sim.fight(TEAM, (BRUTE,), sim.Official({1: 1.2}), 0, sim.PERFECT, sim.INSTANT)
        self.assertGreater(charged.casts["heavy_attack"], 0, "行为树里点了名的角色才接强化重击")

    def test_the_official_replica_does_not_cancel_its_own_counter(self):
        """按了反制又去闪同一次攻击，反制就断了，等于把官方往低里估。"""
        only = replace(BRUTE, strikes=(YELLOW,), rest_s=(3., 4.))      # 两次之间够它歇满 3 秒
        got = many(sim.Official, (only,), games=4, eyes=sim.PERFECT, hands=sim.INSTANT)
        came = sum(r.parried[1] for r in got)
        self.assertGreater(came, 5)
        self.assertGreater(sum(r.parried[0] for r in got), came * .8)


class CommandTests(TestCase):
    def test_a_wrong_name_or_number_is_explained(self):
        made_up = dict(read_sources=lambda root: 1, build=lambda src: {1: fighter("甲")}, read_enemies=lambda root: {1: DUMMY})
        for team, enemy, words in (("没这个人", "1", "没有这些角色：没这个人"), ("甲", "1,9,x,1*y,1*0", "没有这些敌人：9、x、1*y、1*0")):
            with patch.multiple(sim, **made_up), patch("sys.argv", ["sim", "--team", team, "--enemy", enemy]), \
                    redirect_stderr(StringIO()) as said, self.assertRaises(SystemExit):
                sim.main()
            self.assertIn(words, said.getvalue())


@skipUnless((pf.HARVEST / "gapfill/tables/combat/combat_ext.json").is_file(), "这台电脑没有解包出来的战斗数据")
class RealDataTests(TestCase):
    def test_real_enemies_load_and_can_be_fought(self):
        enemies = sim.read_enemies(pf.HARVEST)
        self.assertGreater(len(enemies), 300)
        kinds = {e.kind for e in enemies.values()}
        self.assertEqual(kinds, {"首领", "精英", "小怪"})
        for e in enemies.values():
            self.assertGreater(e.hp, 0)
            for s in e.strikes:
                self.assertTrue(s.hits)
                self.assertTrue(all(0 <= t <= s.length_s + 2 for t, *_ in s.hits), (e.name, s))
        team = tuple(pf.build(pf.read_sources()).values())[:3]
        one = next(e for e in enemies.values() if e.kind == "小怪" and e.strikes)
        self.assertIn(sim.fight(team, (one,), Controller(team, Policy()), seed=1).outcome, ("赢", "撤", "超时"))

    def test_missing_data_is_empty_not_an_error(self):
        self.assertEqual((sim.read_enemies("没有这个目录"), sim.read_official("没有这个目录")), ({}, set()))

    def test_the_official_tree_names_someone(self):
        self.assertTrue(sim.read_official(pf.HARVEST) & set(pf.build(pf.read_sources())))


if __name__ == "__main__":
    main()
