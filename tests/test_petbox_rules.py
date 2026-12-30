"""留、派、放的规则（petbox.rules）：永远不放的几类逐条试，五条规则逐条试，每只都要有理由，2000 只要快。"""
import inspect
import time
import unittest

from src.kibo.petbox import data, rules
from src.kibo.petbox.data import NOTHING
from src.kibo.petbox.rules import CHECK, HOME, KEEP, RELEASE, Needs
from src.kibo.petbox.store import DUTIES

try:
    from .test_petbox_kit import GRID, NOW, PLAIN, anyone, facts, pet, raw, rng, snapshot, species
except ImportError:
    from test_petbox_kit import GRID, NOW, PLAIN, anyone, facts, pet, raw, rng, snapshot, species

BOOK = facts()
OFF = {name: {"on": False} for name in rules.RULES}


def sort(*pets, settings=None, needs=Needs(), book=BOOK, now=NOW + 60, **more):
    return {v.pet.id: v for v in rules.sort_out(snapshot(*pets, **more), book, settings, needs, now)}


def only(name, **numbers):
    return OFF | {name: {"on": True} | numbers}


class NeverReleased(unittest.TestCase):
    """写死的排除项。规则全关是最容易放掉的情形，所以都在这种情形下试。"""

    def test_an_ordinary_one_can_be_released(self):
        """先确认普通的真能放，下面的排除才不是空话。"""
        self.assertEqual(RELEASE, sort(pet(1), settings=OFF)[1].group)

    def refuse(self, one, group, word, *others, book=BOOK, **more):
        for name, settings in {"全关": OFF, **rules.PRESETS}.items():
            with self.subTest(settings=name):
                verdict = sort(one, *others, settings=settings, book=book, **more)[one.id]
                self.assertNotEqual(RELEASE, verdict.group)
                if name == "全关":
                    self.assertEqual(group, verdict.group)
                    self.assertIn(word, "；".join(verdict.reasons))

    def test_special_ones(self):
        for special in range(1, 6):
            self.refuse(pet(1, special=special), KEEP, "特殊")
        self.refuse(pet(1, species=31), KEEP, "特殊")                      # 剧情给的特殊个体

    def test_locked_pinned_and_in_use(self):
        self.refuse(pet(1, locked=True), KEEP, "锁")
        self.refuse(pet(1, mine={"pinned": True}), KEEP, "别动")
        for duty, word in (("team", "队伍"), ("wheel", "轮盘"), ("ride", "骑"), ("puzzle", "解谜"), ("show", "展示"), ("home", "家园"),
                           ("tour", "旅行")):
            self.refuse(pet(1, duty=duty), KEEP, word)
        self.assertEqual({"idle", "team", "wheel", "ride", "puzzle", "show", "home", "tour"}, set(DUTIES))      # 加了新的就要加进上面

    def test_cared_for(self):
        self.refuse(pet(1, trained=True), KEEP, "养过")
        self.refuse(pet(1, nickname="团团"), KEEP, "名字")

    def test_one_letter_of_the_six_is_enough(self):
        """六维里有一项 S、SS、SSS 就留，总评再低也一样。"""
        for letter, word in ((7, "六维里有 S"), (8, "六维里有 SS"), (9, "六维里有 SSS")):
            for place in range(6):
                six = [1] * 6
                six[place] = letter
                self.refuse(pet(1, grade=1, potentials=six), KEEP, word)
        self.assertEqual(RELEASE, sort(pet(1, potentials=[6] * 6), settings=OFF)[1].group)
        self.refuse(pet(1, potentials=[1] * 6, mine={"potentials": [7, 1, 1, 1, 1, 1]}), KEEP, "六维里有 S")

    def test_only_from_an_egg(self):
        self.refuse(pet(1), KEEP, "只能孵蛋", book=facts(wild=[21]))
        self.refuse(pet(1, species=13), KEEP, "只能孵蛋", book=facts(wild=[21]))
        self.refuse(pet(1), KEEP, "看不出是不是只能孵蛋得到", book=data.Book(raw()))             # 没有资料库，当成要留
        self.assertEqual(RELEASE, sort(pet(1, species=13), settings=OFF, book=facts(wild=[11]))[1].group)      # 野外抓得到小的，养得出来

    def test_the_game_does_not_allow_it(self):
        self.refuse(pet(1, species=32), KEEP, "不让放")

    def hazy(self, name):
        """这一项没看清的两种样子：没读到，读到了把握不够。"""
        weak = pet(1)
        weak.cells[name] = type(weak.cells[name])(PLAIN[name], .89, NOW)
        return {"没读到": pet(1, blank=(name,)), "把握不够": weak}

    def test_anything_that_matters_unclear(self):
        """要紧的有一样没看清就不放。哪几样要紧在这里另写一遍，不借用规则模块。"""
        for name in ("species", "special", "nickname", "level", "grade", "aptitude", "potentials", "factors", "locked", "duty"):
            for how, one in self.hazy(name).items():
                with self.subTest(name=name, how=how):
                    self.refuse(one, CHECK, rules.FIELDS[name].label)
                    self.assertEqual((name,), sort(one, settings=OFF)[1].look)

    def test_what_nobody_can_read_yet_is_said_out_loud(self):
        """爱好、工分、家园天赋、养没养过，现在的画面上读不到：不拦着放，可是要写明白，让用户自己看一眼。"""
        names = {"hobby": "爱好", "labour": "在家园的工分", "talents": "家园天赋", "trained": "养没养过"}
        self.assertEqual(set(PLAIN), {"species", "special", "nickname", "level", "grade", "aptitude", "potentials", "factors", "locked", "duty"} | set(names))
        for name, words in names.items():
            for how, one in (*self.hazy(name).items(), ("读得太久", pet(1))):
                if how == "读得太久":
                    one.cells[name] = type(one.cells[name])(PLAIN[name], .99, NOW - 2 * rules.FRESH_S)
                with self.subTest(name=name, how=how):
                    got = sort(one, settings=OFF)[1]
                    self.assertEqual((RELEASE, f"没看它{words}，放之前自己看一眼", (name,)), (got.group, got.reasons[-1], got.look))
        got = sort(pet(1, blank=tuple(names)), settings=OFF)[1]
        self.assertEqual("没看它在家园的工分、家园天赋、爱好、养没养过，放之前自己看一眼", got.reasons[-1])
        self.assertEqual(1, len(sort(pet(1), settings=OFF)[1].reasons))             # 都看过的不啰嗦

    def test_old_readings(self):
        self.refuse(pet(1, at=NOW - rules.FRESH_S), CHECK, "超过一天")
        self.refuse(pet(1, at=NOW + 3600), CHECK, "超过一天")               # 电脑时间往回拨过：说不准是什么时候读的
        self.assertEqual(RELEASE, sort(pet(1, at=NOW - rules.FRESH_S + 61), settings=OFF)[1].group)

    def test_not_sure_which_one_it_is(self):
        self.refuse(pet(1, doubt="换过位置，请看一眼"), CHECK, "请看一眼")

    def test_looks_just_like_the_pinned_one(self):
        """标了别动的那只可能被长得一样的顶替过：分不开的都先别放。"""
        pinned = pet(2, mine={"pinned": True}, blank=set(PLAIN) - set(GRID))
        self.refuse(pet(1), CHECK, "第 1 屋第 2 格", pinned)
        self.refuse(pet(1), CHECK, "分不清", lost=(pet(9, mine={"pinned": True}),))
        for difference in ({"hobby": 2}, {"factors": [71]}, {"potentials": [9, 3, 3, 3, 3, 3]}, {"species": 21}, {"level": 11}):
            with self.subTest(difference=difference):
                told_apart = pet(2, mine={"pinned": True}, **difference)
                self.assertEqual(RELEASE, sort(pet(1), told_apart, settings=OFF)[1].group)

    def test_user_and_software_disagree(self):
        """用户改成了「普通」，软件却清清楚楚看到是特殊的：两边说法不一样就不放。"""
        for name, seen, fixed in (("special", 1, 0), ("locked", True, False), ("duty", "team", "idle"), ("trained", True, False),
                                  ("nickname", "团团", ""), ("species", 31, 11), ("species", 32, 11)):
            with self.subTest(name=name):
                self.refuse(pet(1, mine={name: fixed}, **{name: seen}), KEEP, "")
                self.refuse(pet(1, mine={name: seen}, **{name: fixed}), KEEP, "")

    def test_species_we_know_nothing_about(self):
        self.refuse(pet(1, species=999), CHECK, "没有这一种的资料")
        self.refuse(pet(1), CHECK, "没有奇波资料", book=NOTHING)

    def test_switches_cannot_reach_them(self):
        for check in (rules.forbidden, rules.unclear):
            self.assertFalse({"settings", "rules", "switches"} & set(inspect.signature(check).parameters))


class KeepRules(unittest.TestCase):
    def test_same_species_keeps_the_best_few(self):
        pets = [pet(n, grade=g, aptitude=a, factors=f, level=20) for n, (g, a, f) in enumerate(
            ((2, 1, [81]), (4, 1, [81]), (2, 3, [81]), (2, 1, [71]), (4, 2, [81])), 1)]
        result = sort(*pets, settings=only("same", keep=3))
        self.assertEqual({5, 2, 3}, {n for n, v in result.items() if v.group == KEEP})
        self.assertIn("同种", result[5].reasons[0])
        self.assertIn("同种", result[1].reasons[0])

    def test_special_and_unclear_ones_do_not_use_up_places(self):
        result = sort(pet(1, special=1, grade=9), pet(2, grade=9, sure=.5), pet(3, grade=3), pet(4), settings=only("same", keep=1))
        self.assertEqual([KEEP, CHECK, KEEP, RELEASE], [result[n].group for n in (1, 2, 3, 4)])

    def test_good_ones_stay(self):
        on = only("good", grade=6, aptitude=4, factors=2)
        result = sort(pet(1, grade=6), pet(2, aptitude=4), pet(3, factors=[71, 73, 81]), pet(4, grade=5, aptitude=3, factors=[71]), settings=on)
        self.assertEqual([KEEP, KEEP, KEEP, RELEASE], [result[n].group for n in (1, 2, 3, 4)])
        self.assertEqual(("评分 A", "资质 第4档", "有 2 个推荐因子"), tuple(result[n].reasons[0] for n in (1, 2, 3)))
        ignore = sort(pet(1, grade=9, aptitude=5, factors=[71, 72, 73]), settings=only("good", grade=0, aptitude=0, factors=0))
        self.assertEqual(RELEASE, ignore[1].group)

    def test_home_takes_the_best_workers(self):
        pets = [pet(1, labour=[[1, 50, 60]]), pet(2, labour=[[1, 40, 90]]), pet(3, labour=[[1, 40, 80]]), pet(4, labour=[[2, 5, 6]]),
                pet(5, labour=[[1, 99, 99]], duty="team"), pet(6, labour=[[1, 98, 99]], mine={"pinned": True}, hobby=2)]
        result = sort(*pets, settings=only("home", keep=4))
        self.assertEqual([HOME, HOME, RELEASE, HOME, KEEP, KEEP], [result[n].group for n in range(1, 7)])
        self.assertEqual("搬石头 50 分，排第 3", result[1].reasons[0])

    def test_home_guesses_from_the_species_and_says_so(self):
        """没看过工分的，当它能到这一种最高的：宁可多留。"""
        result = sort(pet(1, species=13, blank=("labour",)), pet(2, species=11, blank=("labour",)), pet(3, species=21, blank=("labour",)), settings=only("home", keep=1))
        self.assertEqual((HOME, "搬石头最高能到 78 分（没看过它自己的，按世界等级开到第 4 档以后得到的算），排第 1"), (result[1].group, result[1].reasons[0]))
        self.assertEqual([HOME, RELEASE, HOME], [result[n].group for n in (1, 2, 3)])          # 石一最高 58，排不进；布团是编篮子最高的

    def test_a_guess_grows_with_the_world_level_but_a_fixed_score_does_not(self):
        """资料里的 60 是世界 1 的，世界 4 以后能到 78；固定 65 分的还是 65。以前把前一只当成 60 分，会劝人放掉它。看过的照它自己的，不加。"""
        kinds = species(1, "会长", labour=[[1, 40, 60]]), species(2, "固定", labour=[[1, 65, 65]])
        result = sort(pet(1, species=1, blank=("labour",)), pet(2, species=2, blank=("labour",)), settings=only("home", keep=1), book=facts(kinds))
        self.assertEqual([HOME, RELEASE], [result[n].group for n in (1, 2)])
        self.assertEqual("搬石头 70 分，排第 1", sort(pet(1, labour=[[1, 70, 80]]), pet(2, labour=[[1, 60, 80]]), settings=only("home", keep=1))[1].reasons[0])

    def test_the_unread_do_not_push_out_those_we_have_seen(self):
        """看过的 39 分是真的，没看过的 60 分是猜的：猜的不能把真的挤出去。"""
        result = sort(pet(1, species=13, blank=("labour",)), pet(2, labour=[[1, 39, 60]]), pet(3, labour=[[1, 38, 60]]), settings=only("home", keep=1))
        self.assertEqual([HOME, HOME, RELEASE], [result[n].group for n in (1, 2, 3)])
        self.assertEqual("搬石头 39 分，看过的里面排第 1", result[2].reasons[0])

    def test_a_home_plan_decides_who_goes(self):
        """家园分配那边排好了，就按它点名的派；自己排名靠前的只是先留着。"""
        needs = Needs(home={2: "去看炉子"})
        result = sort(pet(1, labour=[[1, 50, 60]]), pet(2, labour=[[1, 10, 20]]), pet(3), settings=only("home", keep=1), needs=needs)
        self.assertEqual([KEEP, HOME, RELEASE], [result[n].group for n in (1, 2, 3)])
        self.assertIn("去看炉子", result[2].reasons)
        self.assertEqual(HOME, sort(pet(2), settings=OFF, needs=needs)[2].group)          # 方案点了名的，关了这条规则也留

    def test_team_covers_every_element_and_role(self):
        """评分字母要换成分数才能跨物种比：1 号字母低一档，可它阶别高，分数反而高。"""
        pets = [pet(1, species=102, grade=4), pet(2, species=100, grade=5), pet(3, species=21, grade=1), pet(4, species=101, grade=2)]
        result = sort(*pets, settings=only("team", keep=1))
        self.assertEqual([KEEP, RELEASE, RELEASE, KEEP], [result[n].group for n in (1, 2, 3, 4)])
        self.assertIn("沙打手", result[1].reasons[0])
        named = sort(*pets, settings=only("team", keep=1), needs=Needs(team={21: "雾队要用"}))
        self.assertEqual((KEEP, ("雾队要用",)), (named[3].group, named[3].reasons))

    def test_what_the_codex_lacks(self):
        pets = [pet(1, grade=5), pet(2, grade=2), pet(3, species=12, grade=1), pet(4, species=12, grade=2), pet(5, species=21)]
        unread = sort(*pets, settings=only("codex"))
        self.assertEqual([RELEASE, RELEASE, RELEASE, KEEP, RELEASE], [unread[n].group for n in range(1, 6)])
        self.assertIn("石三", unread[4].reasons[0])
        self.assertIn("没读过图鉴", unread[4].reasons[0])
        have = frozenset(s.id for s in BOOK.everyone()) - {12, 21}
        read = sort(*pets, settings=only("codex"), needs=Needs(codex=have))
        self.assertEqual([RELEASE, RELEASE, RELEASE, KEEP, KEEP], [read[n].group for n in range(1, 6)])
        self.assertEqual("图鉴里还缺「布团」", read[5].reasons[0])

    def test_every_one_gets_a_reason(self):
        dice = rng(3)
        ids = [s.id for s in BOOK.everyone()]
        pets = [pet(n, **anyone(dice, ids)) for n in range(1, 400)]
        for settings in (OFF, None, *rules.PRESETS.values()):
            for verdict in sort(*pets, settings=settings).values():
                self.assertTrue(verdict.reasons and all(verdict.reasons), verdict)
                self.assertIn(verdict.group, rules.GROUPS)

    def test_brief(self):
        text = rules.brief(rules.sort_out(snapshot(pet(1), pet(2, locked=True), pet(3, blank=("grade",))), BOOK, OFF, now=NOW))
        self.assertEqual("留着 1 只，派去家园 0 只，可以放生 1 只，待核对 1 只", text)


class SettingTests(unittest.TestCase):
    def test_presets_are_already_tidy_and_get_looser(self):
        for preset in rules.PRESETS.values():
            self.assertEqual(preset, rules.tidy(preset))
        self.assertEqual(rules.PRESETS["保守"], rules.tidy(None))
        dice = rng(5)
        pets = [pet(n, **anyone(dice, (11, 12, 21, 100, 101))) for n in range(1, 600)]
        released = [sum(v.group == RELEASE for v in sort(*pets, settings=rules.PRESETS[name]).values()) for name in ("保守", "均衡", "激进")]
        self.assertEqual(sorted(released), released)
        self.assertLess(released[0], released[2])

    def test_strange_settings_fall_back(self):
        for strange in ("乱写", [], {"same": 3}, {"same": {"on": "是", "keep": "三"}}, {"没有这条": {"on": False}}):
            self.assertEqual(rules.tidy(None), rules.tidy(strange))
        tidy = rules.tidy({"same": {"on": False, "keep": -5}, "good": {"grade": 99}})
        self.assertEqual(({"on": False, "keep": 1}, 9), (tidy["same"], tidy["good"]["grade"]))

    def test_the_daily_limit_only_goes_down(self):
        self.assertEqual([20, 20, 5, 0, 0], [rules.tidy({"daily": n})["daily"] for n in (20, 500, 5, -3, "很多")])


class SpeedTest(unittest.TestCase):
    def test_two_thousand_in_two_seconds(self):
        dice, ids = rng(1), [s.id for s in BOOK.everyone()]
        pets = [pet(n, box=1 + n // 30, slot=1 + n % 30, mine={"pinned": True} if n % 10 == 0 else None, **anyone(dice, ids))
                for n in range(1, 2001)]
        started = time.perf_counter()
        result = sort(*pets)
        self.assertLess(time.perf_counter() - started, 2)
        self.assertEqual(2000, len(result))


if __name__ == "__main__":
    unittest.main()
