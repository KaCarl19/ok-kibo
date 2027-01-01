"""够数以后，凭据都齐了的马上走，不转那一圈（play.LEAVE_FULL、Play._all_down）。约定见 docs/spec/fight.md「第七轮」。"""
import math
import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import tests.test_battle_play as fields                    # 只借里面的假草地；测试类直接引进来会再跑一遍
from src.kibo.battle import play


class LeaveFullTests(unittest.TestCase):
    def beat(self, *spots, on=True, kind="小浮蝶", tall=.75, blow=100., lost=(), change=None, **more):
        """资料写 count 只（不写是 1），真站着 spots 那几只；倒下半秒多左边冒出一行掉落，lost 里的那几行漏认。返回 (草地, 结果, 几秒, 记录)。"""
        field, rows, eyes = fields.Herd(*spots, kind=kind, tall=tall, blow=blow, bars=False), [], fields.Eyes()
        port = field.port
        eyes.spoils = lambda frame: [708. + 41 * k for k in range(sum(t + .6 <= port.t - port.start < t + 2.2 for k, (t, _) in enumerate(field.fallen) if k not in lost))]
        if change:
            change(field)
        with patch.object(play, "LEAVE_FULL", on), patch.object(fields, "Eyes", lambda: eyes), patch.object(play, "keep_signal"):
            end, port = field.beat(**{**dict(watch=fields.quiet(), pet=True, loyal=True, diary=SimpleNamespace(
                row=lambda **row: rows.append(row), picture=lambda *_: None, clip=lambda *_: None, folder=None, close=lambda: None)), **more})
        return field, end, port.t - port.start, rows

    def early(self, rows):
        return [row for row in rows if "left_full" in row]

    def test_it_leaves_at_once_when_everything_agrees(self):
        """一只就是一只、掉落也冒了一行：不转那一圈。倒下以后还是等够掉落冒出来的工夫。"""
        for spot in ((0., 8.), (2., 9.), (-2.5, 7.)):
            (_, end, took, rows), (_, was, before, _) = self.beat(spot), self.beat(spot, on=False)
            with self.subTest(spot=spot):
                self.assertEqual([("won", 1)] * 2, [(end.why, end.kills), (was.why, was.kills)])
                self.assertEqual(1, len(self.early(rows)))
                self.assertGreaterEqual(self.early(rows)[0]["after"], play.DROPS_S)
                self.assertLess(took, before - .4)

    def test_the_tall_ones_always_get_the_whole_circle(self):
        """叶冠驼资料写 1、真站 3，名牌又高出画面：一回也不早走，一只不少打。"""
        for spots in (((0., 7.), (3., 10.), (-4., 9.)), ((0., 7.),)):
            for scouted in (True, False):
                field, end, took, rows = self.beat(*spots, kind="叶冠驼", tall=4.01, scouted=scouted)
                old = self.beat(*spots, kind="叶冠驼", tall=4.01, scouted=scouted, on=False)
                with self.subTest(spots=spots, scouted=scouted):
                    self.assertEqual([], self.early(rows))
                    self.assertEqual((len(old[0].fallen), old[2]), (len(field.fallen), took))

    def test_one_seen_close_by_is_not_left(self):
        """资料写 1，旁边还站着一只：看到过、没倒的就在近处，不走。后两种摆法旧的条件会丢下。"""
        for spots in (((0., 8.), (3., 9.)), ((0., 7.), (-3.5, 8.)), ((1., 8.), (-2., 10.), (4., 9.)), ((-2.8, 9.3), (4., 1.2)), ((2.4, 9.6), (-5.1, 1.5))):
            field, end, _, _ = self.beat(*spots)
            with self.subTest(spots=spots):
                self.assertEqual(("won", len(spots)), (end.why, len(field.fallen)))

    def test_loot_that_does_not_agree_keeps_it(self):
        """左边漏认了一行，数不对：照旧转满一圈，和关着的时候一眼不差。"""
        for spots, count, lost in ((((0., 8.),), 1, (0,)), (((0., 8.), (2.5, 9.)), 2, (1,))):
            new, old = self.beat(*spots, count=count, lost=lost), self.beat(*spots, count=count, lost=lost, on=False)
            with self.subTest(count=count):
                self.assertEqual([], self.early(new[3]))
                self.assertEqual((old[1].kills, old[2]), (new[1].kills, new[2]))

    def ready(self, t=200.):
        """样样都齐了的那一刻：打倒两只、掉落两行、刚好该走。"""
        with patch.object(play, "LEAVE_FULL", True):
            one, port = fields.Herd((0., 7.), kind="小浮蝶", tall=.75).beat(run=False, count=2, watch=fields.quiet())
        one.seen_t, one.struck_at, one.fell_at, one.tally.kills = t, t - 9., t - play.DROPS_S - .1, 2
        for k in range(12):
            one.purse.looks.append((t - .1 * k, True))
        one.purse.count = 2
        return one, t

    def test_each_doubt_alone_keeps_it(self):
        one, t = self.ready()
        self.assertTrue(one._all_down(t))
        head = lambda **more: fields.heads.Head(**{**dict(way=0., x=960., y=300., born=t - 8., seen=t - .2, size=1.12, yes=4, name="小浮蝶"), **more})
        doubts = {
            "个子高": lambda one: one.tall.update({"小浮蝶": 4.}), "技能栏还是在打的样子": lambda one: setattr(one.reader, "engaged", True),
            "倒了以后又挨了一口": lambda one: setattr(one.reader, "bitten_at", one.fell_at + .2), "流程说挨打了": lambda one: setattr(one, "riled_at", one.fell_at + .2),
            "有一只伤着没倒": lambda one: setattr(one.tally, "owing", t - 2.), "不该打的在追": lambda one: setattr(one, "company_at", t - 1.),
            "放过了飞得高的": lambda one: setattr(one, "lofty", 1), "放过了够不着的": lambda one: setattr(one, "beyond", 1), "先放下、走以前再看": lambda one: one.later.append(30.),
            "倒了以后又看到近处一只": lambda one: one.heads.all.append(head()), "近处一只没认清": lambda one: one.heads.all.append(head(yes=0, name="")),
            "同一眼里看到过三只": lambda one: setattr(one, "crowd", 3), "还顶着血条": lambda one: one.tally.rows.append(SimpleNamespace(skip=False, extra=False)),
            "掉落少一行": lambda one: setattr(one.purse, "count", 1), "掉落多一行": lambda one: setattr(one.purse, "count", 3), "掉落看不清": lambda one: one.purse.looks.clear(),
            "放哨说像有特殊的": lambda one: setattr(one, "says", play.MAYBE), "放哨说看不清": lambda one: setattr(one, "says", play.UNSURE), "碰都不能碰的刚在旁边": lambda one: setattr(one, "wary_at", t - 1.),
            "刚倒下": lambda one: setattr(one, "fell_at", t - .5), "只数是估的": lambda one: setattr(one, "exact", False), "点了打眼前这一群": lambda one: setattr(one, "peace", True)}
        for name, doubt in doubts.items():
            one, t = self.ready()
            doubt(one)
            with self.subTest(name):
                self.assertFalse(one._all_down(t))
        for name, far in (("远处的", dict(size=.8)), ("倒下以前看到的，多半就是它", dict(seen=t - 2.)), ("说过不去管的", dict(out=True))):
            one, t = self.ready()
            one.heads.all.append(head(**far))
            with self.subTest(name):
                self.assertTrue(one._all_down(t))

    def test_a_special_one_just_showing_is_waited_for(self):
        """最后一只刚倒，小地图上就冒出特殊奇波的图标：看满一秒才说「有」，这一秒里不许走，不然就当打完了、把它丢在那里。"""
        for later in (.3, .5, .8):
            ends = {}
            for on in (True, False):
                felled = []
                def watch(field, later=later, felled=felled):
                    felled.append(field)
                look = fields.quiet(lambda t, felled=felled, later=later: bool(felled and felled[0].fallen) and t >= felled[0].fallen[-1][0] + later)
                ends[on] = self.beat((0., 8.), on=on, change=watch, watch=look)[1].why
            with self.subTest(later=later):
                self.assertEqual({True: "special", False: "special"}, ends)

    def test_a_corner_not_looked_at_yet_is_still_looked_at(self):
        """刷新点散得开、互相挡着的（山洞）：数够了也要一个个看过才走（主人 12-29：「刚刚洞里角落漏了一只」），早走不能把这一条跳过去。都看过了的、散不开的照走。"""
        there = (0., 27.)

        def unseen(field):
            def ask(stood, felled, by=None):
                if any(math.dist(at[:2], there) < 9. for at in (*stood, *felled)):
                    return None
                return lambda: (math.dist(there, field.at), (math.degrees(math.atan2(there[0] - field.at[0], there[1] - field.at[1])) - field.yaw + 180) % 360 - 180)
            return ask
        for scattered, left in ((True, 0), (False, 1)):
            for on in (True, False):
                kept = []
                field, end, _, rows = self.beat((0., 7.), there, on=on, change=kept.append, scattered=scattered, unseen=lambda *a, **k: unseen(kept[0])(*a, **k))
                with self.subTest(scattered=scattered, on=on):
                    self.assertEqual(("won", left), (end.why, sum(mob.hp > 0 for mob in field.mobs)))
                    self.assertEqual(on and not scattered, bool(self.early(rows)) and len(field.fallen) == 1)

    def test_goals_gone_while_still_heading_there(self):
        """正往站位走着，数够了、停下来转一圈；转着的时候只数照掉落改回没够，拖久了的站位又都划掉了：不能还照「正往那边走」去问第一个站位，那时候一个都没有，整场报错。关着开着都一样。"""
        for on in (True, False):
            one, port = fields.Herd((0., 7.), kind="小浮蝶", tall=.75).beat(run=False, count=2, watch=fields.quiet())
            port.shot(-math.inf, 1.)
            one.seen_t = t = port.now()
            one.struck_at, one.fell_at, one.tally.kills, one.goals, one.heading, one.search = t - 9., t - 9., 1, [], True, None
            with self.subTest(on=on), patch.object(play, "LEAVE_FULL", on):
                one._search(t, True)
                self.assertIsNotNone(one.search, "接着从头转一圈")

    def test_a_special_one_is_hit_no_more_than_before(self):
        hit = {True: 0, False: 0}
        for seed in range(12):
            r = random.Random(seed)
            spots = [(r.uniform(-3., 3.), r.uniform(6., 10.)), (r.uniform(-9., 9.), r.uniform(2., 16.))]
            if math.dist(*spots) < 3.:
                continue
            shown = r.choice((-math.inf, 2., 5.))

            def rare(field, shown=shown):
                field.mobs[1].rare, field.mobs[1].shown = True, shown
            for on in hit:
                field = self.beat(*spots, on=on, change=rare)[0]
                hit[on] += any(mob.rare for _, mob in field.hits)
        self.assertLessEqual(hit[True], hit[False])


if __name__ == "__main__":
    unittest.main()
