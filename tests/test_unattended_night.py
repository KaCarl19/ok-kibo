"""一整晚没人：12 小时的单子，半路软件崩了、做事的线程卡死、掉线、冒出不认识的窗口、血太少停手、提前收工，早上回来都做完了；
同一张单子半路号在别处登录，从此一下都不再开始。
钟、Windows、游戏、任务都是假的；单子（Runner）、接线（Keep）、存盘（chain_save）、看着软件的小程序（Guardian、Link）是真的，走的是同一份代码。"""
import os

os.environ["KIBO_NEVER_SHUT_DOWN"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from src.kibo import boot_start, chain_save as cs, guardian as g, kicked, power
from src.kibo.chain import CHEST, EGG, HUNT, RUN, Item, Plan
from src.kibo.records import BEIJING
from src.ui import actions, chain_guard, chain_kinds as kinds, chain_run, hunting
from src.ui.hunting import Hunting
from src.ui.desk import Desk
from tests.test_chain_run import Host, facts as plain
from tests.test_guardian import App, Boot, World

HOUR = 3600.
FULL = "到了你设的时长，打了 3 小时。这次用了 3 小时"
FIRST, SECOND = Item(HUNT, "新芽山谷", 3), Item(HUNT, "弗利斯城邦", 4)
LIST = Item(RUN), Item(EGG), FIRST, Item(CHEST), SECOND
PARTS = 9                               # 跑图一共几段，一段十分钟


def facts(**more):
    """在后台跑，正连着后台桌面。"""
    return plain(**(dict(desk=Desk(live=True)) | more))


class Job:
    """任务线程上正做着的一样。step 给出这一眼的 Facts 里的几格；ending 有字就是停了。"""

    def __init__(self, world, item, rest):
        self.world, self.item, self.began, self.rest = world, item, world.t, rest
        self.stop = None                # 被叫停了，为什么

    def minutes(self):
        return (self.world.t - self.began) / 60

    def step(self) -> dict:
        w, item, m = self.world, self.item, self.minutes()
        if self.stop is not None:
            return self.end("stopped")
        if item.kind == RUN:
            seg = self.rest.seg + int(m // 10)
            return self.end("done") if seg > PARTS else dict(phase="run", maps=("xysg",), seg=seg, total=PARTS, pct=int(m % 10 * 10))
        if item.kind != HUNT:
            left = 20 - int(m)
            return self.end("done") if left <= 0 else dict(phase="run", at=(20 - left, 20), egg=(left, 20) if item.kind == EGG else ())
        w.low = True                    # 打的时候世界等级调低着
        return self.end("done", FULL) if self.rest.minutes + m >= item.hours * 60 else dict(phase="run", hunt=self.hunt())

    def hunt(self, **more):
        return Hunting(kills=int(self.minutes()), **more)

    def end(self, ending, told="", **more):
        if self.item.kind == HUNT:
            self.world.low = False      # 好好收尾的，流程自己把等级调回去
            more["hunt"] = self.hunt()
        return dict(ending=ending, told=told, **more)


class Soft(App):
    """软件打开一次。单子、接线都是新的，和真的一样什么都不记得。"""

    def join(self):
        w = self.world
        self.link = g.Link(w.folder, w, w.clock, ["py", "main.py", g.FLAG], leave=self.quit)
        self.link._listening = True
        self.job, self.jam, self.f = None, None, facts()
        keep = self.keep = chain_guard.Keep(w.folder, self.link, w.clock, w.wall, lambda: "号一")
        keep.boot = lambda: w.boots                   # 他勾了「开机自动打开」没有
        keep._task = lambda: None if self.job is None else (True, 0. if self.jam is None else w.t - self.jam)
        made = None
        if self.resume:
            self.link.hello()
            made, w.cut = keep.take_up({"at": "", "names": []})
        self.runner = made or chain_run.Runner(w.clock, w.now)
        self.runner.host, self.runner.restart = w.host, lambda why: keep.fresh(self.runner, self.f, why)
        if not self.resume:
            self.runner.begin(w.list, self.f, w.host)
        keep.look(self.runner, self.f)

    def tick(self):
        w = self.world
        with patch.object(g.os, "getpid", return_value=self.pid):
            if self.link is None:
                return self.join() if w.t >= self.hello else None
            if self.ear:
                self.link.asked()
            if not self.ui:
                return
            w.app = self
            if self.job is not None and self.jam is None:
                seen = w.trouble(self, self.job)
                if not self.ui or self.jam is not None:
                    return
                seen = seen or self.job.step()
                self.f = facts(**seen)
                if "ending" in seen:
                    self.job = None
            if self.job is not None and self.jam is None:
                w.busy = w.t
            self.runner.beat(self.f)
            self.keep.look(self.runner, self.f)


class Night(World):
    boots = True

    def __init__(self, folder, rows=LIST):
        super().__init__(folder, True)
        self.list, self.host, self.cut = Plan("", rows), Host(), None
        self.starts, self.done, self.low, self.busy, self.worst = [], [], False, self.t, 0.
        self.told = {}                  # 出过的事 → 几回
        self.trouble = lambda app, job: None

    def now(self):
        return datetime.fromtimestamp(self.wall(), BEIJING)

    def sleep(self, seconds):
        """一步五秒：一晚上一万步。"""
        end = self.t + seconds
        while self.t < end:
            self.t = min(end, self.t + 5.)
            for job in [one for one in self.jobs if one[0] <= self.t]:
                self.jobs.remove(job)
                job[1]()
            for app in list(self.apps.values()):
                app.tick()
            if not self.host.kept.get("chain_last"):
                self.worst = max(self.worst, self.t - self.busy)
            if self.leaving is not None and self.t >= self.leaving:
                self.session, self.inside, self.leaving, self.gone_at = None, set(), None, self.t

    def open(self, hello=0., resume=False):
        self.next += 1
        self.apps[self.next] = app = Soft(self, self.next, hello, resume)
        return app

    def start(self, argv, cwd, env=None):
        if "src.kibo.guardian" not in argv:
            self.session, self.inside = 17, {900}            # 重新打开以后又登录了后台桌面
        return super().start(argv, cwd, env)

    def count(self, name):
        self.told[name] = self.told.get(name, 0) + 1
        return self.told[name]


class Case(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.folder = Path(room.name) / "user_data" / "unattended"
        self.folder.mkdir(parents=True)
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))  # 和单子测试一样，用核对过的假版本
        self.w = w = Night(self.folder)
        self.held = None
        self.boot = Boot()
        for one in (patch.object(g, "_boot", return_value=self.boot), patch.dict(os.environ), patch.object(g, "POLL_S", 10.), patch.object(boot_start, "Tasks", Registry), patch.object(g, "BEAT_S", 20.), patch.object(cs.os, "fsync"),
                    patch.object(actions, "_run", actions._Run()), patch.object(actions, "_now", w.clock), patch.object(actions, "updating", lambda: False), patch.object(actions, "hunting", lambda: NS(question=None, _answer=None, run={"special": None}, port=NS(order=NS(anyway=True)))),
                    patch.object(actions, "stop_all", self.stop_all), patch.object(kinds, "troubles", lambda plan, f, timed=False: ()), patch.object(kinds, "owes", lambda item: w.low),
                    patch.object(kinds, "called", lambda item: f"{item.kind}·{item.map}"), patch.object(power, "stay_up"), patch.object(kicked, "held", lambda: self.held),
                    patch.object(chain_guard.health, "note"),
                    patch.dict(kinds.KINDS, {id: replace(kind, start=self.start, told=lambda f: f.told or "做完了") for id, kind in kinds.KINDS.items()})):
            one.start()
            self.addCleanup(one.stop)
        os.environ.pop(g.NEVER, None)
        self.addCleanup(hunting.answers.clear)

    def start(self, item, plan, rest, window):
        self.w.starts.append((self.w.t, item, rest, actions._run.auto))
        self.w.app.job = Job(self.w, item, rest)
        return ""

    def stop_all(self, at_once=False, why=""):
        actions._run.stopped_at, actions._run.nobody = self.w.t, False
        if (app := self.w.app) is not None and app.job is not None and app.jam is None:
            app.job.stop = why or "他按的"
        return []

    def night(self, hours):
        """过这么多小时。小程序没被叫起来、或者它自己说不看了以后，日子照过。"""
        w, until = self.w, self.w.t + hours * HOUR
        w.app = None
        if not w.apps and not w.starts:
            w.open()
        seen = len(w.hired)

        class Enough(Exception):
            pass

        def sleep(seconds):
            if w.t >= until:
                raise Enough
            w.sleep(seconds)
        self.ends = []
        while w.t < until:
            w.sleep(5.)
            if len(w.hired) > seen:
                seen = len(w.hired)
                try:
                    self.ends.append(g.Guardian(w.folder, w, w.clock, sleep, w.wall, w.folder).run())
                except Enough:
                    return

    def rows(self):
        return [(row["name"], row["how"]) for row in self.w.host.kept["chain_last"]["rows"]]


class Whole(Case):
    def test_everything_goes_wrong_and_everything_gets_done(self):
        w = self.w

        def trouble(app, job):
            kind, m = job.item.kind, job.minutes()
            if kind == RUN and m >= 35 and "崩了" not in w.told:
                w.count("崩了")
                app.ui = app.ear = False
                return app.crash()                               # 跑图跑到第 4 段，软件崩了
            if kind == EGG and m >= 8 and "卡死" not in w.told:
                w.count("卡死")
                app.jam = w.t                                    # 做事的线程卡死，界面还好好的
            if job.item == FIRST and m >= (1 if w.told.get("掉线") else 30) and w.told.get("掉线", 0) < 2:
                w.count("掉线")                                  # 打了半小时掉线；网还没好，再进去一回也不成
                return job.end("help:dropped")
            if kind == CHEST and m >= 1 and len(w.started) < 3:
                w.count("窗口")                                  # 不认识的窗口，只有整个重开才没有
                return job.end("help:popup", ending_text="需要人工确认弹窗")
            if job.item == SECOND and m >= 50 and w.told.get("血少", 0) < 1:
                if job.stop is not None:
                    w.count("血少")
                    return job.end("stopped", "停了")
                return dict(phase="pause", hunt=job.hunt(held="血不多了，等你来"))
            if job.item == SECOND and m >= 20 and w.told.get("血少") and "早停" not in w.told:
                w.count("早停")
                return job.end("done", "连续 3 处都没打成（找不到要打的）。这次用了 20 分")
            return None
        w.trouble = trouble
        self.night(13.5)
        self.assertEqual({"掉线": 2, "卡死": 1, "血少": 1, "早停": 1}, {name: w.told.get(name) for name in ("掉线", "卡死", "血少", "早停")})
        self.assertGreaterEqual(w.told.get("窗口", 0), 3)
        self.assertEqual([(kinds.called(one), "done") for one in LIST], self.rows(), w.host.kept["chain_last"]["rescues"])
        self.assertEqual("done", w.host.kept["chain_last"]["how"])
        self.assertEqual(["over"], self.ends, "做完了，看着软件的小程序就退")
        self.assertEqual("none", cs.load(folder=w.folder).why, "存着的也删了")
        self.assertFalse(w.low, "世界等级调回去了")
        # 中间最多停多久：从一回停下到下一回动起来
        self.assertLessEqual(w.worst, 1800. + 60)
        # 做过的不再做：一样做完以后，再没有开始过它；开始的先后就是单子的先后
        order = [LIST.index(item) for _t, item, _rest, _auto in w.starts]
        self.assertEqual(sorted(order), order)
        self.assertEqual(3, len(w.started), "崩了一回、线程卡死一回、不认识的窗口整个重开一回")
        self.assertEqual([False] + [True] * (len(w.starts) - 1), [auto for *_, auto in w.starts], "只有头一样是他亲手点的")
        self.assertEqual(4, w.starts[1][2].seg, "跑图从断的那一段接着")
        for item in (FIRST, SECOND):
            spent = self.spent(item)
            self.assertAlmostEqual(item.hours * 60, spent, delta=8, msg="打的时间不少也不多")
        self.assertNotIn(900, w.killed, "游戏不由我们结束")
        self.assertEqual({17}, set(w.signed))

    def spent(self, item):
        rows = self.w.host.kept["chain_last"]["rows"]
        return sum(row["minutes"] for row in rows if row["name"] == kinds.called(item))


class NoNet(Case):
    """断网好几个小时，自己要求的整套重开用光了，之后软件又真崩了一回：照样马上重新打开，不用等上几个小时。"""

    def night_without(self, since, until, crash):
        w, began, gone = self.w, self.w.t, []
        hours = lambda: (w.t - began) / HOUR

        def trouble(app, job):
            if since <= hours() < until and job.minutes() >= 3:
                return job.end("help:dropped")
            if hours() >= crash and not gone:
                gone.append(w.t)
                app.ui = app.ear = False
                app.crash()
        w.trouble = trouble
        self.night(crash + .5)
        self.assertLess(next(one[0] for one in w.started if one[0] >= gone[0]) - gone[0], 90.)
        self.assertLess(next(one[0] for one in w.starts if one[0] > gone[0]) - gone[0], 300.)
        self.assertEqual(g.ASK_FEW, sum(one[2] == "asked" for one in g._starts(w.folder) if one[0] - w.epoch < began + 6 * HOUR))

    def test_then_it_crashed(self):
        self.night_without(.5, 3.5, 4.)


class SignedIn(Case):
    """同一张单子，打第一回奇波打到一半，号在别处登录了。从那一刻起：一次都不开始、软件不重开、电脑重启也不接。"""

    def kick(self, job=None):
        """和真的 kicked.stop 一样：先记下来（内存里、盘上各一份），再让任务停。"""
        self.held = kicked.Out(kicked.KICKED)
        (self.folder.parent / cs.SIGNED_OUT).write_text("{}", "utf-8")
        return job.end("help:kicked") if job is not None else None

    def quiet(self, starts, opened):
        """后面整整一天一点动静都没有。软件自己没了、他重新打开、电脑重启，都一样。"""
        w = self.w
        self.night(10)
        self.assertEqual((starts, opened), (len(w.starts), len(w.started)))
        self.assertEqual("kicked", cs.load(folder=w.folder).why)
        for app in list(w.apps.values()):
            self.assertEqual("stuck", app.runner.state)
            app.crash()                                          # 停着等他的时候软件又没了
        self.night(2)
        self.assertEqual("kicked", boot_start.go(w.folder, w.folder, w, Registry(), w.wall, lambda s: None))          # 电脑重启，登录以后
        w.open(resume=True)                                      # 就算带着「接着做」打开，也不接
        self.night(3)
        w.apps.clear()
        (self.folder.parent / cs.SIGNED_OUT).unlink()            # 连那个小文件都没了，单子上的记号还在
        self.assertEqual("kicked", boot_start.go(w.folder, w.folder, w, Registry(), w.wall, lambda s: None))
        w.open(resume=True)
        self.held = None
        self.night(3)
        self.assertEqual((starts, opened), (len(w.starts), len(w.started)))
        self.assertIn("没有自己登回去", w.cut.why)
        self.assertEqual([("run·两图都跑", "done"), ("egg·两图都跑", "done")], [(row.name, row.how) for row in w.cut.rows], "做过哪几样还说得出来")

    def test_while_it_farms(self):
        w = self.w
        w.trouble = lambda app, job: self.kick(job) if job.item == FIRST and job.minutes() >= 40 and self.held is None else None
        self.night(4)
        self.assertEqual(3, len(w.starts))
        self.quiet(3, 0)

    def test_and_the_app_died_in_the_same_breath(self):
        """软件记下来以后，界面一眼都没来得及看就没了：小程序只看到盘上那份，也不许重开。"""
        w = self.w

        def trouble(app, job):
            if job.item == FIRST and job.minutes() >= 40 and self.held is None:
                self.kick()
                app.ui = app.ear = False
                app.crash()
        w.trouble = trouble
        self.night(4)
        self.assertEqual((3, 0), (len(w.starts), len(w.started)))
        self.assertEqual(["kicked"], self.ends)
        self.quiet(3, 0)


class Stopped(Case):
    """他自己按了停止：什么时候按的都算数。"""

    def test_while_the_app_is_being_reopened(self):
        """正在整个关掉重开，他按了停止：不再打开。"""
        w = self.w

        def trouble(app, job):
            return job.end("help:deaf") if job.minutes() >= 1 else None
        w.trouble = trouble
        quit = Soft.quit

        def leave(app):
            self.stop_all()                                      # 软件正在退，他按了停止
            app.keep.look(app.runner, app.f)
            quit(app)
        with patch.object(Soft, "quit", leave):
            self.night(3)
        self.assertEqual((0, ["stopped"]), (len(w.started), self.ends))
        self.assertNotEqual("", cs.load(folder=w.folder).why)
        self.assertNotEqual("", boot_start.go(w.folder, w.folder, w, Registry(), w.wall, lambda s: None))

    def test_the_window_is_dead_but_the_key_is_heard(self):
        """界面卡死了，他按停止键：界面听不到，听键的那条线程听得到。软件不会被关掉重开、接着做他叫停的事。"""
        w = self.w

        def trouble(app, job):
            if job.minutes() >= 10 and app.ui:
                app.freeze()
                w.at(60., lambda: app.keep.heard(app.runner))
        w.trouble = trouble
        self.night(2)
        self.assertEqual((0, ["stopped"]), (len(w.started), self.ends))

    def test_he_closed_the_app(self):
        w = self.w
        w.at(1800., lambda: next(iter(w.apps.values())).quit())
        self.night(2)
        self.assertEqual((0, ["quit"]), (len(w.started), self.ends))
        self.assertEqual("quit", boot_start.go(w.folder, w.folder, w, Registry(), w.wall, lambda s: None), "电脑重启以后也不接")


class Restarted(Case):
    """电脑自己重启了（蓝屏、更新）：登录以后接着做。"""

    def blue(self, after):
        """蓝屏：软件、小程序、后台桌面一下全没了。after 秒以后登录 Windows。返回启动项说的。"""
        w = self.w
        w.apps.clear()
        w.session, w.inside, w.leaving = None, set(), None
        w.t += after
        return boot_start.go(w.folder, w.folder, w, Registry(), w.wall, lambda s: None)

    def test_he_never_asked_for_it(self):
        """没勾「开机自动打开」的单子：就算上一张登记的那条还在，登录以后也不开。"""
        self.w.boots = False
        self.night(2)
        self.assertEqual("notasked", self.blue(600))

    def test_goes_on_with_the_same_one(self):
        w = self.w
        self.night(3)                                            # 跑图、捡蛋做完了，第一回奇波打了一阵
        hunted = (w.t - w.starts[-1][0]) / 60
        self.assertEqual(FIRST, w.starts[-1][1])
        self.assertEqual("", self.blue(600.))
        w.sleep(30.)
        app, = w.apps.values()
        self.assertTrue(app.runner.back)
        now = app.runner.look(app.f)
        self.assertRegex(now.title, r"软件重新打开了，\d+ 秒以后接着做")
        self.assertEqual(["chain_cancel", "chain_go_on"], [press.do for press in now.presses])
        self.assertEqual("算了", now.presses[0].text)
        self.assertEqual(3, len(w.starts), "先倒数，不马上动手")
        self.night(.2)
        _t, item, rest, auto = w.starts[-1]
        self.assertEqual((4, FIRST, True), (len(w.starts), item, auto))
        self.assertAlmostEqual(hunted, rest.minutes, delta=2, msg="剩下的时间对得上")
        self.night(10)
        self.assertEqual([(kinds.called(one), "done") for one in LIST], self.rows())
        self.assertFalse(w.low, "世界等级最后调回去了")

    def test_he_pressed_never_mind(self):
        w = self.w
        self.night(3)
        self.blue(600.)
        w.sleep(30.)
        app, = w.apps.values()
        app.runner.cancel()
        self.night(3)
        self.assertEqual((3, "over"), (len(w.starts), app.runner.state))
        self.assertEqual("none", cs.load(folder=w.folder).why)
        self.assertFalse(self.boot.on)

    def test_twice_on_the_same_one(self):
        """一做这一样电脑就死：两回以后放下它，做下一样，走到头再回来补一回。"""
        w = self.w
        w.list = Plan("", (Item(EGG), Item(CHEST)))
        for _ in range(2):
            w.app = None
            if not w.apps:
                w.open()
            w.sleep(200.)
            self.assertEqual(EGG, w.starts[-1][1].kind)
            self.w.app.runner.part.marks.clear()
            self.assertEqual("", self.blue(300.))
        self.night(2)
        self.assertEqual(["chest", "egg"], [one[1].kind for one in w.starts[-2:]])
        self.assertEqual([("chest·两图都跑", "done"), ("egg·两图都跑", "done")], self.rows())

    def test_too_long_ago(self):
        w = self.w
        self.night(3)
        self.assertEqual("late", self.blue(13 * HOUR))
        self.assertEqual(0, len(w.started))
        w.open(resume=True)                                      # 就算打开了，也只说一声
        self.night(.5)
        self.assertEqual(3, len(w.starts))
        self.assertIn("断了太久", w.cut.why)
        self.assertEqual(2, w.cut.good)


class Registry:
    """启动项、计划任务两样都当它。"""
    def get(self, path=None): return None
    def put(self, *_): raise AssertionError("测试不碰注册表")
    def drop(self): raise AssertionError("测试不碰注册表")


if __name__ == "__main__":
    unittest.main()
