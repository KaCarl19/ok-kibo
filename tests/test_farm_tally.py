"""群落这一本只拿临时目录和编的趟来试。"""
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as Obj
import json
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import account, farm_tally as farm, hunt_loop, hunt_plan as hp
from src.kibo.battle.play import Tally
from src.kibo.records import BEIJING
from tests.test_hunt_loop import PACE, World, drive, start

DAY, A, B = "2026-01-01", "500043", "500002"


class LedgerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "farm_tally.json"

    def at(self, bout=1, **more):
        return farm.Entry(self.path, DAY, "run", str(bout), "xysg:1", **more)

    def rows(self, **more):
        return farm.day_rows(DAY, self.path, **more)

    def test_replace_correct_restart(self):
        self.assertTrue(account.belongs(self.path.name))
        e = self.at()
        for n in [1, 3, 3]:
            farm.note_kills(e, A, n, "first")
        farm.undo(e, 1)
        farm.clear(e)
        self.assertEqual("again", farm.batch(self.at(2)))
        farm.note_kills(self.at(2), A, 7, "again")
        self.assertEqual([[A, 7, 2, []]], self.rows())
        self.assertEqual("first", farm.batch(farm.Entry(self.path, "2026-01-02", "run", "3", e.site)))

    def test_specials(self):
        for i, how in enumerate(("caught", "gone", "lost", "left", "killed", "nobody", "blur", "escaped", "unknown")):
            for _ in range(2):
                farm.note_special(self.at(i), A, "闪光异色", "again", how)
        self.assertEqual([[A, 0, 0, [[0, "异色闪光", int(i == 0), "again"] for i in range(5)]]], self.rows())

    def test_replay_after_wrong_and_undo(self):
        farm.note_kills(self.at(), A, 15, "again")
        farm.note_special(self.at(2, mark="a"), A, "特殊", "again", "left")
        farm.note_special(self.at(3), A, "闪光", "first", "caught")
        farm.note_kills(self.at(4), A, 7, "again")
        farm.note_special(self.at(5), A, "闪光", "again", "lost")
        farm.undo(self.at(), 3)
        self.assertEqual([12, 7], farm.streaks(A, self.path))
        self.assertEqual([[A, 19, 0, [[0, "闪光", 0, "first"], [19, "闪光", 1, "again"]]]], self.rows(wrong={"a"}))

    def test_separate_and_skip(self):
        farm.note_kills(self.at(), A, 3, "again")
        farm.note_kills(self.at(2, share=False), A, 10, "again")
        farm.note_special(self.at(3, share=False), A, "闪光", "again", "caught")
        farm.note_special(self.at(4), None, "特殊", "again", "caught")
        farm.note_special(self.at(5), A, "闪光", "again", "caught")
        self.assertEqual([[A, 3, 0, [[3, "闪光", 1, "again"]]]], self.rows(upload=True))
        self.assertEqual({"没认出": 1}, farm.read(self.path).unknown)

    def test_only_a_way_is_not_one_from_here(self):
        """没人答、先不管它的那只，从头到尾只在小地图边上露过方向：可能在几百米外，不记成这一处刷出来的。近处看准过的、头上写着 SPECIAL 的、投过卡的、他自己答的照记。"""
        far = dict(brink=True, guess=True, place=[1., 2.], rough=False, used=0)
        self.assertTrue(farm.only_a_way(far, "left"))
        for change, how in ((dict(brink=False), "left"), (dict(guess=False), "left"), (dict(rough=True), "left"), (dict(used=1), "left"), ({}, "caught"), ({}, "lost")):
            with self.subTest(change=change, how=how):
                self.assertFalse(farm.only_a_way({**far, **change}, how))
        self.assertFalse(farm.only_a_way({"place": None, "guess": True}, "left"), "以前的检查点里没有这一样：照旧记")

    def test_corrupt(self):
        self.path.write_text('{"days":null}', encoding="utf-8")
        with self.assertLogs(farm.logger, "WARNING"):
            farm.note_kills(self.at(), A, 1, "first")
        self.assertTrue(list(self.path.parent.glob("farm_tally.broken-*.json")))
        self.assertTrue(farm.read(self.path).notice)
        self.assertEqual([[A, 0, 1, []]], self.rows())

    def test_history(self):
        folder = self.path.parent / "runs" / "20260101_140000"
        folder.mkdir(parents=True)
        row = {"fight": 1, "t": 5, "farm": {"site": "xysg:1", "family": A, "batch": "first", "kills": 3, "cleared": True}}
        (folder / "hunt.jsonl").write_text("\n".join(map(json.dumps, (row, row, {"end": "ok", "kills": 22}))), "utf-8")
        for _ in range(2):
            farm.import_once(self.path)
        self.assertEqual([[A, 0, 3, []]], self.rows())
        self.assertFalse(self.rows(upload=True))

    def test_old_single_site(self):
        folder = self.path.parent / "runs" / "20260101_140000"
        folder.mkdir(parents=True)
        rows = [{"say": "单子：打小浮蝶一系，在新芽山谷，出了特殊奇波叫你来。1 处：群落甲「小浮蝶（小路）」2 只。"},
                *({"t": i * 800, "say": f"第 {i} 场「小浮蝶（小路）」：一共看到 2 只，数出来打倒 2 只，按了几下。"} for i in (1, 2))]
        (folder / "hunt.jsonl").write_text("\n".join(map(json.dumps, rows)), "utf-8")
        farm.import_once(self.path)
        self.assertEqual([[A, 2, 2, []]], self.rows())

    def test_tool_and_player_orders(self):
        from src.tasks.hunt_hands import Order
        for panel, expected in [(True, True), (False, False)]:
            order = Order("xysg", (), anyway=True)
            self.assertEqual(not expected, farm.tool_order(order, order if panel else None))
        prepared = Order("xysg", (), anyway=True, dress=True, squads=True, who=-1)
        self.assertFalse(farm.tool_order(replace(prepared, dress=False, squads=False), prepared), "「谁在场谁打」的，开跑前改成了不换编队")
        self.assertTrue(farm.tool_order(replace(prepared, hours=9.), prepared))

    def test_flag_in_record(self):
        folder = self.path.parent / "runs" / "run"
        folder.mkdir(parents=True)
        farm.note_kills(self.at(), A, 3, "again")
        for flag in ("test", "anyway", "simulated", "foreign"):
            (folder / "hunt.jsonl").write_text(json.dumps({"flags": {flag: True}}), "utf-8")
            self.assertFalse(farm.history(self.path, upload=True).days)
        self.assertEqual([[A, 3, 0, []]], self.rows())

    def test_stable_mark(self):
        pos = Obj(key="xysg:1", members=[(A, 1)], respawn_s=600.)
        s = dict(place=[2, 3], old=False, spot=pos.key, here=True, used=0, kind="闪光")
        port = Obj(farm_run="run", farm_path=self.path, order=Obj(anyway=False), _today=lambda: [dict(id="a", x=2, z=3)],
                   now=lambda: datetime(2026, 1, 1, 10, tzinfo=BEIJING).timestamp())
        loop = Obj(port=port, spot=pos, plan=Obj(want=Obj(codes=[A], late=[]), others=[]), run={"special": s, "stood": {}},
                   rules=Obj(hands_off=False), phase="watch", _beside=lambda s: (0, pos), _left_before=lambda s: False)
        farm.spotted(loop)
        farm.identified(s, {"code": A, "how": "caught"})
        pos.members.append((B, 1))
        for _ in range(2):
            farm.resolved(loop, s, "caught")
        self.assertEqual([[A, 0, 0, [[0, "闪光", 0, "first"]]]], self.rows())
        self.assertFalse(self.rows(wrong={"a"}))
        self.assertFalse(self.rows(upload=True, wrong={"a"}))

    def test_mixed_bout(self):
        port = Obj(now=lambda: datetime(2026, 1, 1, 12, tzinfo=BEIJING).timestamp(), farm_run="run", farm_path=self.path,
                   order=Obj(anyway=False), fending=False)
        spot = Obj(key="xysg:1", members=[(A, 2), (B, 2)], respawn_s=600.)
        loop = Obj(port=port, spot=spot, plan=Obj(want=Obj(codes=[A, B], late=[])), _bout=1, run={"stood": {}}, _falls=[], _redo=False,
                   _room=lambda: 4, rules=Obj(hands_off=False), phase="fight")
        tally = Tally()
        port.fight = Obj(tally=tally)
        for i, code in enumerate((A, B, None), 1):
            loop._got = loop._felled = i
            tally.gone.append((i, 0, 0, 0))
            tally.remember(Obj(named=farm.NAMES.get(code)))
            farm.fell(loop, 1)
        self.assertEqual([[B, 0, 1, []], [A, 0, 1, []]], self.rows())
        loop._got = loop._felled = 1
        del tally.gone[1:]
        farm.fell(loop, -2)
        self.assertEqual([[A, 0, 1, []]], self.rows())

    def test_shared(self):
        members = [(A, 1), (B, 1)]
        self.assertIsNone(farm.family_of(members))
        self.assertEqual(B, farm.family_of(members, B))
        self.assertIsNone(farm.family_of(members, "500005"))
        self.assertEqual(A, farm.family_of([(A, 1), ("500044", 1)]))

    def test_one_bout_spans_reset(self):
        when = datetime(2026, 1, 2, 3, 59, tzinfo=BEIJING).timestamp()
        port = Obj(now=lambda: when, farm_run="run", farm_path=self.path, fending=False)
        spot = Obj(key="xysg:1", members=[(A, 2)], respawn_s=600.)
        loop = Obj(port=port, spot=spot, plan=Obj(want=Obj(codes=[A], late=[])), _bout=1, _felled=1, run={"stood": {}}, _falls=[], _redo=False,
                   _got=1, _room=lambda: 2, rules=Obj(hands_off=False), phase="fight")
        farm.fell(loop, 1)
        when += 60
        loop._got = loop._felled = 2
        farm.fell(loop, 1)
        farm.cleared(loop, when)
        self.assertEqual([[A, 0, 2, []]], self.rows())
        self.assertFalse(farm.day_rows("2026-01-02", self.path))
        self.assertEqual("first", farm.batch(farm.Entry(self.path, "2026-01-02", "run", "2", spot.key)))

    def test_live_hooks(self):
        when = datetime(2026, 1, 2, 3, 59, tzinfo=BEIJING).timestamp()
        port = Obj(now=lambda: when, farm_run="run", farm_path=self.path, order=Obj(anyway=False), fending=True)
        spot = Obj(key="xysg:1", members=[(A, 2)], respawn_s=600.)
        loop = Obj(port=port, spot=spot, plan=Obj(want=Obj(codes=[A], late=[]), others=[]), _bout=1, _felled=2, run={"stood": {}}, _falls=[], _redo=False,
                   _got=2, _room=lambda: 2, rules=Obj(hands_off=False), phase="fight")
        farm.fell(loop, 2)
        self.assertFalse(self.path.exists())
        port.fending = False
        farm.fell(loop, 2)
        farm.fell(loop, 2)
        farm.cleared(loop, when)
        loop._bout = 2
        farm.fell(loop, 2)
        loop._bout = 3
        when += 60
        farm.fell(loop, 2)
        self.assertEqual([[A, 2, 2, []]], self.rows())
        self.assertEqual([[A, 0, 2, []]], farm.day_rows("2026-01-02", self.path))


# ---- 真的流程在假世界里跑，账和世界里真倒下的比 ----
C = "500005"                    # 混在一起、单子上没有的
FOUR = datetime(2030, 1, 2, 4, tzinfo=BEIJING).timestamp()


def _homes(*homes, gap=60.):
    lines = hp.Line("甲", (A,)), hp.Line("乙", (B,))
    spots = [hp.Spot(f"xysg:{i}", "xysg", f"演示群{i}", gap * i, 0., members, 600.) for i, members in enumerate(homes)]
    return hp.build(spots, hp.Want((A, B), lines=lines), hp.Rates({A: .01, B: .01, C: .01}, {A: .05, B: .05, C: .05}, "测试"), region="xysg",
                    can_fight=lambda code: True, swept=True, pace=PACE, most=len(homes))


class Counting(World):
    """和真端口一样自己数、认名牌。truth 是真倒下的：(哪天, 哪一系, 哪一批)。"""

    def __init__(self, plan, path, **more):
        self.truth, self.batch, self.fight, self.number, self.fending, self.pins = Counter(), "first", None, 0, False, []
        super().__init__(plan, **{"unsure": 0., "blink": 0., **more})
        self.batch, self.farm_run, self.farm_path = "again", "run1", path

    def _spawn(self, spot, rate, daily=False):
        return [self._member(0.) | {"code": code, "batch": "first" if daily else self.batch} for code, n in spot.members for _ in range(n)]

    def put(self, index, kind="闪光", shown=0., old=False, code=None):
        super().put(index, kind, shown, old)
        self.groups[self.plan.spots[index].key][-1].update(code=code or self.plan.spots[index].members[0][0], batch="again")

    def _today(self):
        return self.pins

    def look(self):
        look = super().look()
        if self.loop.phase not in ("watch", "fight"):
            self.fight = None
            return look
        if self.fight is None:
            self.number, self.fight, self.seen = self.number + 1, Obj(tally=Tally()), 0
        self.seen = max(self.seen, self.fight.tally.kills + look.targets)
        return replace(look, counted=(self.number, self.fight.tally.kills, self.seen))

    def strike(self):
        up = [one for one in self.groups.get(self._at(), ()) if one["alive"]]
        super().strike()
        for one in up:
            if not one["alive"]:
                self.truth[farm._date(self.t), one["code"], one["batch"]] += 1
                tally = self.fight.tally
                tally.kills += 1
                tally.gone.append((self.t, 0., 0., tally.kills))
                tally.remember(Obj(named=farm.NAMES[one["code"]]))


class WorldTests(unittest.TestCase):
    PLAN = ((A, 3),), ((A, 3),), ((A, 2), (B, 2)), ((B, 2),)

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "farm_tally.json"
        self.enterContext(patch.object(hunt_loop, "KEPT_PROVEN", True))

    def begin(self, *homes, rules=None, saved=None, gap=60., world=None, **more):
        world = world or Counting(_homes(*(homes or self.PLAN), gap=gap), self.path, **more)
        world.loop = start(world.plan, world, dict(low=5, high=5, on_special="remind", after="continue", hours=12.) | (rules or {}), saved=saved)
        return world

    def until(self, world, when):
        drive(world.loop, world, until=when)
        self.assertNotEqual("done", world.loop.phase)

    def at(self, world, phase, i=0, rounds=1):
        self.until(world, lambda: world.loop.run["rounds"] >= rounds and world.loop.run["index"] == i and world.loop.phase == phase)

    def ledger(self):
        return {(day, row[0], batch): n for day, rows in farm.read(self.path).days.items() for row in rows for batch, n in zip(("again", "first"), row[1:3]) if n}

    def specials(self):
        return [(row[0], *one[1:]) for rows in farm.read(self.path).days.values() for row in rows for one in row[3]]

    def same(self, world):
        self.assertEqual({key: n for key, n in world.truth.items() if key[1] != C}, self.ledger())

    def answered(self, world, n=1):
        self.until(world, lambda: world.asked.count("yours") >= n and world.loop.run["special"] is None and world.loop.phase == "travel")

    def test_laps(self):
        world = self.begin()
        self.until(world, lambda: world.loop.run["rounds"] == 3)
        self.same(world)
        self.assertEqual({"first", "again"}, {key[2] for key in self.ledger()})

    def test_killed_and_started_again(self):
        """打到一半软件没了，再开接着打：不少一只，不多一只，也不变回头一批。"""
        for visits in (1, 5, 6):
            self.path.unlink(missing_ok=True)
            world = self.begin()
            self.until(world, lambda: world.loop.phase == "fight" and world.loop._got == 1 and world.loop.meter.visits == visits)
            world.job, world.fight, world.farm_run = None, None, "run2"
            self.begin(world=world, saved=world.saved)
            self.until(world, lambda: world.loop.meter.visits == 11)
            with self.subTest(visits=visits):
                self.same(world)

    def test_four_in_the_morning(self):
        for minutes in (20, 33, 47):
            self.path.unlink(missing_ok=True)
            world = self.begin()
            world.t = FOUR - 60. * minutes
            self.until(world, lambda: world.t > FOUR + 1500. and world.loop.phase == "travel")
            truth, book = world.truth, self.ledger()
            with self.subTest(minutes=minutes):
                self.assertEqual({"2030-01-01", "2030-01-02"}, {key[0] for key in book})
                self.assertEqual(sum(truth.values()), sum(book.values()))
                self.assertLessEqual(sum(abs(truth[key] - book.get(key, 0)) for key in {*truth, *book}), 8, "只有正跨着四点的那一场归前一天")

    def hide(self, world, i, n):
        """第 i 处有 n 只躲着：看见过，就是打不着。"""
        key, settle = world.plan.spots[i].key, world._settle
        world.hidden = [world.groups[key].pop() for _ in range(n)]

        def wait(at):
            if at == key and world.hidden and not any(one["alive"] for one in world.groups[key]):
                world.fighting = False
                return
            settle(at)
        world._settle = wait
        return lambda: (world.groups[key].extend(world.hidden), world.hidden.clear())

    def test_going_back_for_the_rest(self):
        """圈末回去补的那两只，还是凌晨那一批的。"""
        world = self.begin()
        world.makes_up = True
        out = self.hide(world, 0, 2)
        self.until(world, lambda: world.loop.meter.visits == 1)
        out()
        self.until(world, lambda: world.loop.run["rounds"] == 2)
        self.assertTrue(any("再去一回" in text for text in world.told))
        self.same(world)

    def test_left_over_or_early(self):
        """站着等重生：先下来的是上回剩的，算凌晨那批；上回一只没剩的，是早出来了，算重新出现的。"""
        for left in (True, False):
            self.path.unlink(missing_ok=True)
            world = self.begin(((A, 3),), ((B, 2),))
            key = world.plan.spots[0].key
            if left:
                out = self.hide(world, 0, 1)
                self.until(world, lambda: world.loop.phase == "fight")
                world.seen += 1                              # 看见过三只，只打着两只
            self.at(world, "rest")
            self.assertGreater(world.loop.run["due"][key] - world.t, 100.)
            if left:
                out()
            else:
                world.t = world.loop.run["due"][key] - 40.
                world.empty_at.pop(key, None)
                world.groups[key] = world._spawn(world.plan.spots[0], 0.)
            self.until(world, lambda: world.loop.run["rounds"] == 1 and world.loop.run["index"] == 1)
            with self.subTest(left=left):
                self.same(world)

    def test_never_quite_cleared(self):
        """每回都有一只够不着、只能跳过的那一处：没打成的那只隔五分钟就直接去打，它还是头一批的；过了十分钟再去，打的才是重新出现的。"""
        world = self.begin(((A, 3),), ((B, 2),))
        look = world.look

        def flees():
            got = look()
            return replace(got, targets=None, why="它一直躲着") if world.loop.phase == "fight" and world._at() == world.plan.spots[0].key and world.fight.tally.kills == 2 else got
        world.look = flees
        self.until(world, lambda: world.loop.run["rounds"] == 2)
        self.assertNotIn(world.plan.spots[0].key, world.loop.run["visited"])
        book = self.ledger()
        for batch in ("first", "again"):
            self.assertEqual(world.truth["2030-01-01", A, batch], book["2030-01-01", A, batch], batch)

    def test_counted_wrong_and_put_right(self):
        """以为倒了，其实没倒：往回改，改到一只都没有也行，那一处还算没打过。"""
        world = self.begin(((A, 3),), ((B, 2),))
        self.at(world, "fight", rounds=0)
        tally = Tally()
        world.fight.tally = tally
        world.look, look, world.strike = (lambda: replace(look(), targets=1)), world.look, lambda: None
        for kills in (1, 3, 1, 0):
            tally.kills = kills
            tally.gone = [(i, 0., 0., i) for i in range(kills)]
            for _ in range(3):
                world.loop.step()
                world.advance(.2)
            self.assertEqual({("2030-01-01", A, "first"): kills} if kills else {}, self.ledger())
        self.assertNotIn("xysg:0", world.loop.run["farm"])

    def test_guard_kills_are_not_counted(self):
        from tests.test_hunt_hit import Bitten

        class Both(Counting, Bitten):
            def strike(self):
                (Bitten if self.loop.phase == "guard" else Counting).strike(self)
        world = self.begin(world=Both(_homes(*self.PLAN), self.path))
        for phase in ("rest", "travel"):
            self.at(world, phase)
            world.bite()
            self.until(world, lambda: world.biter is None and world.loop.phase != "guard")
        self.until(world, lambda: world.loop.run["rounds"] == 2)
        self.assertTrue(world.fended)
        self.same(world)

    def test_every_way_a_special_ends(self):
        """走到哪一步看见的都算，在它站的那一处头上；没有的、看错了的不算。"""
        for phase in ("watch", "fight", "rest", "travel"):
            for says, n in (("抓到了", 1), ("没抓到", 1), ("先不管它", 1), ("看过了，没有", 0)):
                self.path.unlink(missing_ok=True)
                world = self.begin(((A, 3),), ((B, 2),))
                world.answers["yours"] = lambda: (world.user_catches(), says)[1]
                self.at(world, phase, rounds=2)
                there = 1 if phase == "travel" else 0        # 刚要走，身后那一处冒出来一只
                self.assertEqual(world.plan.spots[there].key, world._at()) if phase == "travel" else None
                world.put(there)
                self.answered(world)
                with self.subTest(phase=phase, says=says):
                    self.assertEqual([("闪光", 1, "again")] * n, [row[1:] for row in self.specials()])
                    self.assertEqual([world.plan.spots[there].members[0][0]] * n, [row[0] for row in self.specials()])
                    self.assertEqual(len(world.loop.run["found"]), len(self.specials()), "和流程自己的账对得上")
                    self.same(world)

    def test_next_door(self):
        """在这一处看见了隔壁那一处的一只。"""
        world = self.begin(((A, 3),), ((B, 2),), gap=40.)
        self.at(world, "watch")
        world.put(1)
        self.answered(world)
        self.assertEqual([B], [row[0] for row in self.specials()])

    def test_seen_right_after_the_first_clearing(self):
        """凌晨那一批刚打完，走开时才看见旁边一只：是凌晨那一批的，不是重新出现的。"""
        world = self.begin(((A, 3),), ((B, 2),))
        self.until(world, lambda: world.loop.meter.visits == 1 and world.loop.phase == "travel")
        world.put(0)
        self.answered(world)
        self.assertEqual([(A, "闪光", 0, "first")], self.specials())

    def test_two_at_one_site(self):
        """一只标记，两只特殊奇波：一前一后抓了两只。下一批同一个地方又出一只，也算。"""
        world = self.begin(((A, 3),), ((B, 2),))
        world.pins = [dict(id="m", x=world.plan.spots[0].x, z=0.)]

        def one():
            next(m for _, m in world.specials()).update(alive=False)
            return "抓到了"
        world.answers["yours"], world.user_catches = one, lambda: None
        self.at(world, "watch")
        world.put(0)
        world.put(0, "异色")
        self.answered(world, 2)
        self.assertEqual(["闪光", "异色"], [row[1] for row in self.specials()])
        self.at(world, "watch", rounds=world.loop.run["rounds"] + 1)
        world.put(0, "星彩")
        self.answered(world, 3)
        self.assertEqual(["闪光", "异色", "星彩"], [row[1] for row in self.specials()])
        self.assertEqual(3, len(world.loop.run["found"]))
        self.assertFalse(farm.read(self.path, wrong={"m"}).families[A].hits, "说那个标记看错了，就都不算")

    def test_gone_after_raising_the_level(self):
        world = self.begin(((A, 3),), ((B, 2),), rules=dict(low=1, high=5, on_special="capture"), keeps=False)
        self.at(world, "watch")
        world.put(0)
        self.until(world, lambda: "vanished" in world.asked and world.loop.phase == "travel")
        self.assertEqual([(A, "闪光", 1, "again")], self.specials())

    def test_caught_in_a_shared_site(self):
        """共栖的那一处：认出是哪一种的记给它那一系，认不出的只记类型，单子上没有的那种一样都不记。"""
        for code, want, unknown in ((B, [B], {}), (None, [], {"闪光": 1}), (C, [], {})):
            self.path.unlink(missing_ok=True)
            world = self.begin(((A, 2), (B, 2), (C, 1)), ((B, 2),), rules=dict(on_special="capture"), catch=1.)
            end = world.end
            world.end = lambda how, *a, **k: (row := end(how, *a, **k), row.value.update(code=code))[0]
            self.at(world, "watch")
            world.put(0, code=code or A)
            self.until(world, lambda: world.loop.run["caught"] == 1 and world.loop.phase == "travel")
            with self.subTest(code=code):
                self.assertEqual((want, unknown), ([row[0] for row in self.specials()], dict(farm.read(self.path).unknown)))
                self.same(world)

    def test_another_account_half_way(self):
        """换了号，后面的记到那个号的账上，前面的不跟过去。"""
        world = self.begin()
        self.until(world, lambda: world.loop.run["rounds"] == 1 and world.loop.phase == "travel")
        first, there = +world.truth, self.path.with_name("accounts")
        there.mkdir()
        self.path.rename(there / self.path.name)
        world.truth.clear()
        self.until(world, lambda: world.loop.run["rounds"] == 2)
        self.assertEqual(sum(world.truth.values()), sum(self.ledger().values()))
        self.path.unlink()
        self.path = there / self.path.name
        self.assertEqual(first, self.ledger())

    def test_a_ledger_that_cannot_be_written(self):
        """硬盘满了、文件坏了又挪不开：照样打，和不记账时一步不差。"""
        def trip(break_):
            world = self.begin()
            with self.assertNoLogs("src.kibo.hunt_loop", "ERROR"), patch.object(farm.logger, "warning"), break_:
                self.at(world, "watch")
                world.put(0)
                self.answered(world)
                self.until(world, lambda: world.loop.run["rounds"] == 2)
            self.assertFalse(world.loop.errors)
            return round(world.t, 3), world.killed, len(world.strikes), world.loop.run["found"], world.told
        usual = trip(patch.object(farm, "NEAR", farm.NEAR))
        for break_ in (patch.object(farm, "write_json", side_effect=OSError("满了")), patch.object(farm, "_load", side_effect=PermissionError("占着")),
                       patch.object(farm, "_load", side_effect=KeyError("怪"))):
            self.assertEqual(usual, trip(break_))

    def test_same_numbers_as_the_loop(self):
        self.assertEqual((hunt_loop.NEAR_M, hunt_loop.SOON_S), (farm.NEAR, farm.SOON))


class OwnFileTests(unittest.TestCase):
    """测试里打倒的是假的，不许记进这台电脑自己那一份：它会画成统计，还可能传出去。"""

    def test_a_pretended_run_never_reaches_the_real_book(self):
        """真的走 hunt_hands.run 的那几套各挑一条：都打倒过、都记了账，可没有一笔落在真的那一份上。以前全落在那里（2026-12-31）。"""
        from tests import test_foreign_hunt as abroad, test_hunt_hands as hands
        real, save, wrote = farm.PATH, farm._save, []
        before = real.read_bytes() if real.exists() else None

        def watched(path, book):
            wrote.append(Path(path))
            if wrote[-1] != real:                           # 没隔开的只记下来，不真写
                save(path, book)
        for case in (hands.DriverTests("test_every_round_leaves_a_line_in_the_record"), hands.CrashTests("test_a_progress_line_that_cannot_be_written"),
                     abroad.TrialTests("test_one_lap_and_the_level_goes_back_first"), abroad.PlainTrialTests("test_one_lap_and_the_level_goes_back_first")):
            wrote.clear()
            with self.subTest(case.id()), patch.object(farm, "_save", watched):
                result = case.run()
                self.assertEqual(([], []), (result.errors, result.failures))
                self.assertTrue(wrote, "真的打倒了、记了账")
                self.assertNotIn(real, wrote)
        self.assertEqual(before, real.read_bytes() if real.exists() else None)


class SizeTests(unittest.TestCase):
    setUp = LedgerTests.setUp

    def big(self, days):
        first = datetime(2025, 1, 1, 12, tzinfo=BEIJING).timestamp()
        for d in range(days):
            day = farm._date(first + 86400. * d)
            book = farm._load(self.path) if d else farm._empty()
            data = farm._day(book, day)
            data["cleared"] = [f"xysg:{i}" for i in range(20)]
            for i in range(200):
                data["events"][f"k/run{d}/{i}"] = [A if i % 3 else B, 4, "", "first" if i < 20 else "again", d % 5 > 0, ""]
                if i == 90:
                    data["events"][f"s/run{d}/x"] = [A, 0, "闪光", "again", True, f"m{d}"]
            farm._save(self.path, book) if d in (0, days - 1) else farm.write_json(self.path, book)

    def test_old_days_are_folded_without_changing_a_number(self):
        """每打倒一只都要整本写一遍：前天以前的合起来，数一个不变，标错了照样能改。"""
        with patch.object(farm, "_pack"):
            self.big(6)
            wrong, options = {"m1"}, ({}, {"upload": True}, {"wrong": {"m1", "m4"}}, {"since": "2025-01-03"})
            before = [farm.read(self.path, **one) for one in options]
        self.big(6)
        self.assertEqual(before, [farm.read(self.path, **one) for one in options])
        book = json.loads(self.path.read_text("utf-8"))
        self.assertEqual([7, 7, 7, 7, 201, 201], [len(day["events"]) for day in book["days"].values()])

    def test_half_a_year_does_not_slow_it_down(self):
        self.big(180)
        self.assertLess(self.path.stat().st_size, 400_000)
