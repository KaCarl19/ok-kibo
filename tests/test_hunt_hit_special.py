"""特殊奇波来咬人（docs/spec/hunt.md「挨打就还手」，主人 2026-12-30：「除了特殊奇波（必须标出然后跑走或者捕捉）」）。
真的端口、真的打法、真的标记簿，假世界里它在每一种时候来咬。不碰游戏。"""
import random
import unittest
import unittest.mock
from dataclasses import replace
from math import dist, inf
from unittest.mock import patch

from apmap.bsm.render import METERS_PER_PIXEL
from src.kibo import hunt_loop
from src.kibo.hunt_loop import SOME
from src.kibo.kibo_marks import KiboMarks, is_confirmed, is_likely
from src.kibo.snap import where
from src.tasks import hunt_hands
from tests import test_hunt_hands as bench
from tests.test_hunt_hit import Bitten, Field
from tests.test_hunt_loop import drive, make_plan, start

EYES = bench.Eyes.special
WALL = 1_790_000_000.                                       # 标记簿的钟：北京时间晚上十点多，几个小时里不跨凌晨四点


class Wild(Field):
    """精英里有一只是特殊奇波。它咬上来以后，小地图图标、画面标记都不亮，只剩头上那行字；没在打的图标照常亮，定位线程照样标进真的标记簿。"""

    def __init__(self, *, covered=False, clear=True, **more):
        self.covered, self.clear, self.book, self.fed = covered, clear, None, -inf          # covered：图标一直让别的图标盖着；clear：那行字看不看得清楚
        super().__init__(**more)

    def signs(self):
        return [] if self.covered else [m for m in super().signs() if not (m.bar and dist(m.at, self.at) <= 5.)]

    def advance(self, seconds):
        super().advance(seconds)
        if self.book is not None and self.t - self.fed >= .3:
            self.fed = self.t
            for mob in self.signs():
                x, y = self.data.pixel(*mob.at)
                self.book.observe("xysg", x + 9., y + 4.7, False, source="小地图图标推算", radius=8., frame_key=self.t)


class WildBench(bench.Bench):
    def begin(self, world=None, **more):
        self.enterContext(patch.object(hunt_hands, "his_turn", lambda own, within: False))
        special = EYES
        self.enterContext(patch.object(bench.Eyes, "special", lambda eyes, frame, one: (got := special(eyes, frame, one)) and bench.hud.Sign(.7 if self.world.clear else .45, got[1], 40, 40, .1, self.world.clear)))
        self.enterContext(patch.object(KiboMarks, "_save", lambda book: None))
        (self.folder / "state.json").unlink(missing_ok=True)
        port, loop = super().begin(world or Wild(), **more)
        self.enterContext(patch.dict(METERS_PER_PIXEL, xysg=self.world.data.scale))          # 假地图小，一个底图像素合几米和真的不一样
        self.world.book = port.marks = KiboMarks(self.folder / "marks.json", clock=lambda: WALL + self.world.t, snapper=lambda *a, **k: {})
        port.known = set()
        return port, loop

    def stars(self):
        """地图上几颗星、各在哪（世界米）。"""
        return [self.world.data.world(*where(m["x"], m["y"], m.get("snap"))) for m in self.world.book.marks("xysg") if is_confirmed(m) and not m.get("same_as")]

    def until(self, phase, world=None, **more):
        """推到这一步，人站在地上。"""
        asked = phase == "ask"
        port, loop = self.begin(world, **({"anyway": False} if asked else {}), **more)
        world = self.world
        if asked:
            world.answers["sweep"] = None
        if phase in ("ask", "read", "lower", "clean"):
            world.mounted, world.z = False, 10.
        if phase == "clean":
            self.go(lambda: loop.phase == "rest")
            loop.stop()
            loop.step()
        if phase == "leave":                                 # 打完了一处正要走，只停一眼就过去了：替它停在这里
            self.go(lambda: loop.phase == "rest")
            loop._leave("done", "")
        self.go(lambda: loop.phase == phase and not world.mounted)
        return port, loop


class BittenBySpecialTests(WildBench):
    def test_the_mark_is_where_we_stand(self):
        """标的是人站的地方：别处取用的时候都会扣掉认图标的固定偏差（snap.ICON_PX），写的时候要先加上，不然一律偏出去两三米。"""
        port, loop = self.until("rest", Wild(covered=True))
        self.world.answers["yours"], here = None, self.world.at
        self.world.elite(2., kind="闪光", name=bench.NAME)
        self.go(lambda: loop.run["special"] is not None, 60.)
        port.look()
        self.assertEqual(1, len(self.stars()))
        self.assertLess(dist(self.stars()[0], here), 3. * self.world.data.scale, "差不了三个底图像素；固定偏差有九个")

    def test_one_mark_only(self):
        """标过一条，跑开、传走、又看一眼，都不再写第二条：以前那行字早就看不到了，还照人现在站的地方再标一颗，那里什么都没有。"""
        port, loop = self.until("rest", Wild(covered=True))
        world = self.world
        world.answers["yours"] = None
        mob = world.elite(2., kind="闪光", name=bench.NAME)
        self.go(lambda: loop.run["special"] is not None, 60.)
        port.look()
        at = world.at
        self.assertEqual(1, len(self.stars()))
        mob.hp = 0.                                          # 它回家了；追着跑的是一只普通的
        world.advance(6.)
        world.at = at[0] + 60., at[1]
        port.look()
        self.assertEqual(1, len(self.stars()), "人跑出去六十米，不能在那里又标一颗")

    def test_seen_on_the_run_is_marked_where_it_was(self):
        """跑开的半路上才看清那行字：跑完了才回来说，标的是看到它那时候的地方，不是跑到的地方。"""
        port, loop = self.until("rest", Wild(covered=True))
        world, began = self.world, self.world.t
        loop.phase = "leave"
        port._take_up()
        fight, here = port.fight, world.at

        def run(seconds):
            fight.lookout.written(world.t + .5, ("SPECIAL", .7, (900, 300), None), (True, 0., -.38), True)
            world.advance(10.)
            world.at = here[0] + 50., here[1]
            fight.lookout.glance(world.frame(), world.t)
            return False
        fight.retreat = run
        got = port._retreat()
        self.assertTrue(got.seen)
        self.assertEqual(1, len(self.stars()))
        self.assertLess(dist(self.stars()[0], here), 6.)

    def test_while_cleaning_up(self):
        """收尾的时候它来咬：平常那一眼不看头上的字，以前当成普通的传送走，一句不提。要标上，结束那句里说清楚。"""
        port, loop = self.until("clean", Wild(covered=True))
        world, here = self.world, self.world.at
        world.elite(2., kind="闪光", name=bench.NAME)
        self.go(lambda: loop.phase == "done", 300.)
        self.assertEqual([], world.violations)
        self.assertEqual(1, len(self.stars()))
        self.assertLess(dist(self.stars()[0], here), 15.)
        self.assertIn("特殊奇波没处理", loop.message)
        self.assertGreater(min(dist(world.at, mob.at) for mob in world.specials()), 20., "不停在它跟前")

    def test_the_question_is_asked_far_away(self):
        """传送走了才问他：答了「先不管它」，人站在下一处上空，不能把那里以后新出的一只当成先不管的那只。"""
        port, loop = self.until("rest", Wild(covered=True, gap=90.), after="continue")
        world = self.world
        world.answers["yours"] = None
        mob = world.elite(2., kind="闪光", name=bench.NAME)
        self.go(lambda: loop.question is not None, 200.)
        self.assertGreater(dist(world.at, mob.home), 50.)
        world.answers["yours"] = "先不管它"
        self.go(lambda: loop.question is None, 30.)
        port.look()
        self.assertFalse(port.stand and any(dist(at, world.at) <= hunt_hands.LEFT_M for at in port.stand[1]))

    def test_called_for_one_that_was_never_clear(self):
        """那行字一直没看清，可是跑不开、传送走了叫他：地图上标成「可能还有一只」，不能话里说找到了、图上什么都没有。不叫他的不标。"""
        port, loop = self.until("rest", Wild(covered=True, clear=False))
        world, here = self.world, self.world.at
        world.answers["yours"] = None
        world.elite(2., kind="闪光", name=bench.NAME)
        self.go(lambda: loop.run["special"] is not None, 60.)
        self.assertEqual([], world.book.marks("xysg", include_suspect=True))
        self.go(lambda: loop.question is not None, 200.)
        self.assertEqual([], self.stars())
        mark, = world.book.marks("xysg", include_suspect=True)
        self.assertTrue(is_likely(mark))
        self.assertLess(dist(world.data.world(*where(mark["x"], mark["y"], None)), here), 15.)

    def test_on_foot_to_the_next_spot(self):
        """跑去下一处的半路上它来咬：停下来，标在半路上，走开，叫他。"""
        for covered in (True, False):
            self.enterContext(patch.object(hunt_hands, "ON_FOOT", True))
            port, loop = self.begin(Wild(gap=50., covered=covered))
            world = self.world
            world.answers["yours"], world.mounted, world.z, world.yaw, world.face, world.at = None, False, 10., 0., 0., (-50., 0.)
            self.task._hold_forward = lambda on: setattr(world, "walking", 0. if on else None)
            self.wings.turn = lambda degrees: setattr(world, "yaw", (world.yaw + degrees) % 360)
            world.harm, world.every = 4, .8
            for mobs in world.mobs.values():
                mobs[:] = [mob for mob in mobs if mob.at[0] > 0.]
            mob = world.elite(3., kind="闪光", name=bench.NAME)
            loop._checked, loop.phase, loop.run["index"] = True, "travel", 1
            loop.tier = loop.low = loop.high = 1
            self.go(lambda: loop.question is not None, 300.)
            with self.subTest(covered=covered):
                self.assertEqual(("yours", 100., []), (loop.question.key, mob.hp, world.violations))
                self.assertEqual(1, len(self.stars()))
                self.assertLess(min(dist(self.stars()[0], at) for at in (mob.home, mob.at)), 20.)

    def test_every_moment(self):
        """每一种时候：一下没碰它，地图上正好一颗星、离它几米，跑开了再叫他。"""
        for phase in ("rest", "watch", "leave", "read", "lower", "ask", "clean", "fight"):
            for covered in (False, True):
                with self.subTest(phase=phase, covered=covered):
                    self.check(self.case(phase, covered=covered))

    def test_a_common_one_bites_too(self):
        for phase in ("rest", "leave", "fight", "ask"):
            with self.subTest(phase=phase):
                self.check(self.case(phase, covered=True, common=True))

    def case(self, phase, seed=0, covered=False, common=False, clear=True, away=3., way=0., faint_s=0., **more):
        rng = random.Random(seed)
        port, loop = self.until(phase, Wild(covered=covered, clear=clear), **more)
        world, off, observe = self.world, [], self.world.book.observe
        world.answers["yours"] = None
        world.yaw += way
        mob, before = world.elite(away, kind="闪光", name=bench.NAME), len(world.violations)
        world.yaw -= way
        if common:
            world.yaw += rng.choice((-40., 40.))
            world.elite(away + 1.)
        self.enterContext(patch.object(world.book, "observe", lambda region, x, y, *a, **k: off.append(round(dist(world.data.world(x, y), mob.at), 1)) or observe(region, x, y, *a, **k)))
        at, ends = world.t, world.t + 400.
        self.go(lambda: loop.question is not None and loop.question.key == "yours" or loop.phase == "done" or world.t > ends, 500.)
        return dict(phase=phase, seed=seed, seconds=round(world.t - at, 1), violations=len(world.violations) - before, hp=mob.hp, stars=len(self.stars()), off=max(off, default=0.),
                    asked=loop.question.key if loop.question else loop.phase, said=loop.question.text if loop.question else loop.message, blood=world.hp[world.who - 1],
                    bitten=len(world.bitten), away=round(dist(world.at, mob.at)), kind=(loop.run["special"] or {}).get("kind"), safe=port.safe())

    def check(self, got):
        self.assertEqual((0, 100.), (got["violations"], got["hp"]), got)
        self.assertEqual(1, got["stars"], got)
        self.assertLess(got["off"], 12., "标的时候离它几米")
        self.assertIn(got["asked"], ("yours", "done"), got)
        self.assertIn("特殊奇波", got["said"], got)


class Far(Bitten):
    """正等着处理的那只在几十米外，小地图边上看得到它的图标（真的小地图看得到一百来米）。"""
    seen_m = 120.

    def look(self):
        look, special = super().look(), self.loop.run["special"]
        if special and special["place"] and 50. < dist(self.here, special["place"]) <= self.seen_m and not look.found:
            look = replace(look, minimap=SOME, place=tuple(special["place"]))
        return look


class FlowTests(unittest.TestCase):
    """流程这一半：模拟端口。"""

    def jobs(self, world, since=0):
        return [row[0] for row in world.log[since:] if isinstance(row, tuple)]

    def test_bitten_on_the_way_back_with_its_icon_in_sight(self):
        """走回它那里，半路挨打，小地图边上看得到它：以前什么都不做，这一程从头走、又挨打、又从头走，一直到倒下。"""
        for mode in ("remind", "capture"):
            world = Far(make_plan(n=2, gap=300.), catch=1.)
            world.answers["yours"] = None
            loop = world.loop = start(world.plan, world, dict(on_special=mode, tiers=False))
            drive(loop, world, until=lambda: loop.phase == "rest")
            world.put(loop.run["index"], "星彩")
            drive(loop, world, until=lambda: loop.phase == "return")
            place = loop.run["special"]["place"]
            world.here, world.road = (place[0] + 80., place[1]), True
            world.bite(1e9)
            at, hp = world.t, world.hp
            drive(loop, world, until=lambda: world.biter is None or world.t - at > 60.)
            with self.subTest(mode=mode):
                self.assertIsNone(world.biter, "一分钟了还站在那里挨打")
                self.assertEqual(([], []), (world.fended, world.violations))
                drive(loop, world, until=lambda: loop.question is not None or loop.run["caught"])
                self.assertEqual("星彩", loop.run["special"]["kind"] if loop.run["special"] else "星彩")

    def asking(self, key, **more):
        world = Bitten(make_plan(n=2), answers={key: None}, catch=1.)
        loop = world.loop = start(world.plan, world, dict(**more))
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertEqual(key, loop.question.key)
        return world, loop

    def test_before_he_agreed_to_start(self):
        """还没点「知道了，开始」：挨了打也不替他动手，只说一声。"""
        world, loop = self.asking("explain", explained=False)
        world.bite(1e9)
        for _ in range(30):
            world.advance(loop.step())
        self.assertEqual(("ask", [], []), (loop.phase, world.fended, self.jobs(world)))
        self.assertIn("角色在挨打", loop.alarm)

    def test_a_special_one_while_the_first_question_is_open(self):
        """「先扫图吗」还没答，一只特殊的来咬：走开、叫他。他说处理完了，那一问还要问，不能当他同意了就开打；答之前不调等级、不用卡。"""
        world, loop = self.asking("sweep", swept=None, on_special="capture", after="continue")
        world.answers["yours"] = "没抓到"
        world.bite(1e9, kind="闪光")
        drive(loop, world, until=lambda: loop.run["special"] is not None)
        drive(loop, world, until=lambda: loop.run["special"] is None)
        drive(loop, world, until=lambda: loop.question is not None or loop.meter.visits or world.strikes)
        self.assertEqual("sweep", loop.question.key if loop.question else None)
        self.assertEqual(([], [], []), (world.strikes, world.fended, world.rounds))
        self.assertNotIn("set_tier", self.jobs(world))

    def test_handled_before_the_level_was_read(self):
        """刚开始、等级还没读，它就来咬，传送走叫了他；处理完接着读等级，不能报错收摊（模拟第 303 号）。"""
        world = Bitten(make_plan(n=2), answers={"yours": "看过了，没有"})
        loop = world.loop = start(world.plan, world, dict(after="continue"))
        drive(loop, world, until=lambda: loop.phase == "read")
        world.harm = .001
        world.bite(1e9, kind="闪光")
        drive(loop, world, until=lambda: loop.meter.visits)
        self.assertEqual(1, world.asked.count("yours"))
        self.assertEqual(1, world.tier)

    def test_the_kind_is_put_right(self):
        """头一眼只看得出「特殊」，走开以前看清了是哪一种：叫他的时候说得出。"""
        world = Bitten(make_plan(n=2))
        world.answers["yours"] = None
        loop = world.loop = start(world.plan, world, dict(tiers=False))
        drive(loop, world, until=lambda: loop.phase == "rest")
        world.bite(1e9, kind=SOME)
        drive(loop, world, until=lambda: loop.run["special"] is not None)
        world.biter["kind"] = "异色"
        drive(loop, world, until=lambda: loop.question is not None)
        self.assertIn("异色", loop.question.text)

    def test_cleaning_up_with_it_biting(self):
        """收尾的时候才看到它、它正咬着：记下来，马上走，不先在它跟前跑一回。"""
        world = Bitten(make_plan(n=2))
        loop = world.loop = start(world.plan, world)
        drive(loop, world, until=lambda: loop.phase == "rest")
        world.bite(1e9, kind="闪光")
        loop.stop()
        since, at = len(world.log), world.t
        drive(loop, world, until=lambda: world.biter is None)
        self.assertNotIn("retreat", self.jobs(world, since))
        self.assertLess(world.t - at, 50.)
        world.answers["keep"] = "调回去"
        drive(loop, world)
        self.assertIn("闪光奇波没处理", world.told[-1])


if __name__ == "__main__":
    unittest.main()
