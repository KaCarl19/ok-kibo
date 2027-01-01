"""看着软件的小程序：假时钟、假 Windows。崩了、卡死了关干净重开；他自己退的、按了停止的、号被退出来的，一下都不动。"""
import inspect
import json
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from src.kibo import chain_save as cs, guardian as g

GAME = 900                              # 后台桌面里的游戏
CRASHED = 0xC0000005                    # 崩溃的退出代码。正常退出是 0，任务管理器结束的是 1


class World:
    """一台假电脑。时间只在 sleep 里走，每一秒：软件的界面报平安，软件的那条线程听小程序的话，后台桌面慢慢注销完。"""

    def __init__(self, folder, back=True):
        self.folder, self.back = folder, back
        self.t, self.epoch, self.jobs = 1000., 5_000_000., []
        self.apps, self.next = {}, 100              # 进程号 → 软件
        self.session, self.inside, self.leaving = (17, {GAME}, None) if back else (None, set(), None)
        self.signed, self.killed, self.started, self.hired, self.gone_at = [], [], [], [], None
        self.codes, self.up = {}, [(self.t, False)]          # 进程号 → 退出代码；几时起拦着不让睡、几时放开
        self.me = os.getpid()                       # 跑测试的这个进程，当小程序
        self.down = False
        self.comes = True                           # 打开以后起不起得来
        self.slow_away = 6.                         # 注销多久才退干净
        self.sticky = False                         # 结束不掉
        self.boot_s = 20.

    # ---- 时间 ----
    def clock(self): return self.t
    def wall(self): return self.epoch + self.t

    def at(self, after, job):
        self.jobs.append((self.t + after, job))

    def sleep(self, seconds):
        end = self.t + seconds
        while self.t < end:
            self.t = min(end, self.t + 1.)
            for job in [one for one in self.jobs if one[0] <= self.t]:
                self.jobs.remove(job)
                job[1]()
            for app in list(self.apps.values()):
                app.tick()
            if self.leaving is not None and self.t >= self.leaving:
                self.session, self.inside, self.leaving, self.gone_at = None, set(), None, self.t

    # ---- Windows ----
    def who(self, pid): return (pid * 10, "pythonw.exe") if pid in self.apps or pid == self.me else (0, "")
    def alive(self, pid, born): return bool(born) and self.who(pid)[0] == born

    def end(self, pid, born, name):
        self.killed.append(pid)
        if self.sticky or self.who(pid) != (born, name):
            return False
        del self.apps[pid]
        self.codes[pid] = 1
        return True

    def hold(self, pid, born): pass
    def code(self, pid, born): return self.codes.get(pid)
    def stay_up(self, on): self.up.append((self.t, on))

    def open_app(self, mutex): return bool(mutex) and any(app.mutex == mutex for app in self.apps.values())
    def child(self): return self.session
    def empty(self, session): return not self.inside

    def sign_off(self, session):
        self.signed.append(session)
        if session == self.session and self.leaving is None:
            self.leaving = self.t + self.slow_away
        return True

    def going_down(self): return self.down
    def in_child(self): return False

    def start(self, argv, cwd, env=None):
        if "src.kibo.guardian" in argv:             # 起小程序。测试自己跑它
            self.hired.append((argv, cwd))
            return 1
        self.started.append((self.t, argv, cwd, env))
        if self.comes:
            self.open(self.boot_s, resume=True)
        return 1

    # ---- 软件 ----
    def open(self, hello=0., resume=False):
        self.next += 1
        self.apps[self.next] = app = App(self, self.next, hello, resume)
        return app


class App:
    def __init__(self, world, pid, hello, resume):
        self.world, self.pid, self.mutex, self.ui, self.ear = world, pid, g.lock_name(os.getcwd()), True, True
        self.link, self.leaving = None, Event()                     # leaving：框架的 exit_event
        self.hello, self.resume = world.t + hello, resume

    def join(self):
        """叫的是真的 Link，只有进程号是假的。"""
        self.link = g.Link(self.world.folder, self.world, self.world.clock, ["py", "main.py", g.FLAG], leave=self.quit, exiting=lambda: self.leaving)
        self.link._listening = True                                 # 不起真线程，tick 里替它听
        with patch.object(g.os, "getpid", return_value=self.pid):
            if not self.resume:
                self.link.begin("甲", self.world.back)
            elif self.link.hello():
                self.link.begin("甲", self.world.back)

    def tick(self):
        if self.link is None and self.world.t >= self.hello:
            self.join()
        if self.link is None:
            return
        if self.ui:
            self.link.beat(None, self.world.session is not None)
        if self.ear and self.world.t % 2 == 0:
            self.link.listen()

    def quit(self):
        """正常退出：框架顺手注销后台桌面，三秒后进程没了。"""
        self.link.leave()
        self.ui = self.ear = False
        if self.world.session is not None:
            self.world.sign_off(self.world.session)
        self.world.at(3., lambda: self.crash(0))

    def crash(self, code=CRASHED):
        if self.world.apps.pop(self.pid, None) is not None:
            self.world.codes[self.pid] = code

    def freeze(self, deaf=True):
        self.ui, self.ear = False, not deaf


class Boot:
    """假的开机登记，看叫没叫。"""
    def __init__(self): self.on = None
    def arm(self): self.on = True; return ""
    def disarm(self): self.on = False; return True


class Case(unittest.TestCase):
    BACK = True

    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.folder = Path(room.name) / "user_data" / "unattended"
        self.folder.mkdir(parents=True)
        self.boot = Boot()
        for one in (patch.object(g, "_boot", return_value=self.boot), patch.dict(os.environ)):
            one.start()
            self.addCleanup(one.stop)
        os.environ.pop(g.NEVER, None)
        self.world = World(self.folder, self.BACK)
        self.save()
        self.app = self.world.open()
        self.app.join()

    def save(self, **more):
        self.assertTrue(cs.save({"id": "甲", "list": {}, "index": 1, **more}, folder=self.folder, now=self.world.wall))

    def watch(self, most=3600., root=None):
        """跑到它自己说不看了，或者过了 most 秒。返回为什么停，还在看着的是空的。"""
        w, until = self.world, self.world.t + most

        class Enough(Exception):
            pass

        def sleep(seconds):
            if w.t >= until:
                raise Enough
            w.sleep(seconds)
        self.guard = g.Guardian(self.folder, w, w.clock, sleep, w.wall, root or self.folder)
        try:
            return self.guard.run()
        except Enough:
            return ""

    def check_clean(self):
        """每一次重开以前：旧的软件没了，后台桌面和游戏都退干净了，又歇过 4 秒。被结束的只有软件，被注销的只有后台桌面。"""
        w = self.world
        self.assertTrue({17} >= set(w.signed), w.signed)
        self.assertNotIn(GAME, w.killed)
        if w.back and w.started:
            self.assertIsNotNone(w.gone_at)
            self.assertGreaterEqual(w.started[0][0] - w.gone_at, 4.)


class Rescue(Case):
    def test_all_is_well(self):
        self.assertEqual("", self.watch(2 * 3600.))
        self.assertEqual(([], [], []), (self.world.started, self.world.killed, self.world.signed))

    def test_crashed(self):
        self.world.at(100., self.app.crash)
        self.assertEqual("", self.watch(900.))
        self.check_clean()
        (when, argv, cwd, env), = self.world.started
        self.assertEqual((["py", "main.py", g.FLAG], os.getcwd()), (argv, cwd))
        self.assertLess(when - 1100., 60., "崩了以后一分钟内重新打开")
        self.assertEqual([], self.world.killed)
        self.assertEqual([17], self.world.signed)
        app, = self.world.apps.values()
        self.assertEqual(g.ON, app.link.row["state"])

    def test_frozen_but_a_thread_still_listens(self):
        """界面卡死，听话的那条线程还活着：它自己退，不用结束。"""
        self.world.at(100., lambda: self.app.freeze(deaf=False))
        self.assertEqual("", self.watch(900.))
        self.check_clean()
        self.assertEqual(([], 1), (self.world.killed, len(self.world.started)))

    def test_frozen_for_good(self):
        self.world.at(100., self.app.freeze)
        self.assertEqual("", self.watch(900.))
        self.check_clean()
        self.assertEqual(([self.app.pid], 1), (self.world.killed, len(self.world.started)))
        when = self.world.started[0][0]
        self.assertTrue(180. < when - 1100. < 300., when)

    def jam(self, since, until=float("inf")):
        """界面好好的，做事的那条线程从 since 起不动了。"""
        w, link = self.world, self.app.link
        beat = type(link).beat
        link.beat = lambda *_: beat(link, (True, w.t - since if since <= w.t < until else 0.), True)

    def test_the_thread_that_works_is_stuck(self):
        """界面天天报平安，做事的那条线程十分钟没动：一样关干净重开。"""
        self.jam(1100.)
        self.assertEqual("", self.watch(1500.))
        self.check_clean()
        when = self.world.started[0][0] - 1100.
        self.assertEqual(1, len(self.world.started))
        self.assertTrue(600. < when < 760., when)

    def test_it_was_only_slow(self):
        self.jam(1100., 1100. + 590.)
        self.assertEqual("", self.watch(3000.))
        self.assertEqual(0, len(self.world.started))

    def test_one_odd_look_is_not_enough(self):
        """电脑刚睡醒的那一眼，数会虚高一下。"""
        self.jam(-9000., 1100.)
        self.world.t = 1085.
        self.assertEqual("", self.watch(900.))
        self.assertEqual(0, len(self.world.started))

    def test_stuck_and_no_more_tries_left(self):
        """卡着，可是次数用完了：等到许了再开，中间不刷日志。"""
        for _ in range(g.IN_WINDOW):
            g.add_start(self.folder, "别的", "guard", self.world.wall())
        self.jam(1100.)
        self.assertEqual("", self.watch(3 * 3600.))
        self.assertEqual(0, len(self.world.started))
        self.assertLess(len((self.folder / g.LOG).read_text("utf-8").splitlines()), 12)

    def test_short_silence_is_not_a_freeze(self):
        def thaw():
            self.app.ui = True
        for start in range(100, 3000, 400):
            self.world.at(start, lambda: setattr(self.app, "ui", False))
            self.world.at(start + 150, thaw)
        self.assertEqual("", self.watch())
        self.assertEqual([], self.world.started)

    def test_the_computer_slept(self):
        """电脑睡了三小时，两边一起停：醒来不算卡死。"""
        def nap():
            self.world.t += 3 * 3600
        self.world.at(100., nap)
        self.assertEqual("", self.watch(4 * 3600.))
        self.assertEqual([], self.world.started)

    def test_asked_for_it(self):
        self.world.at(100., lambda: self.assertTrue(self.app.link.fresh_start("游戏冻住了", {"id": "甲", "index": 3})))
        self.assertEqual("", self.watch(900.))
        self.check_clean()
        self.assertEqual(1, len(self.world.started))
        self.assertEqual([], self.world.killed)
        self.assertEqual(3, cs.load(folder=self.folder).state["index"])

    def test_asked_for_it_but_cannot_quit(self):
        self.app.link.leave_app = lambda: self.app.freeze(deaf=True)
        self.world.at(100., lambda: self.app.link.fresh_start("游戏冻住了"))
        self.assertEqual("", self.watch(900.))
        self.check_clean()
        self.assertEqual(([self.app.pid], 1), (self.world.killed, len(self.world.started)))

    def test_waits_for_the_game_to_go(self):
        self.world.slow_away = 200.
        self.world.at(100., self.app.crash)
        self.assertEqual("", self.watch(900.))
        self.check_clean()
        self.assertEqual(1, len(self.world.started))

    def test_the_desktop_never_goes(self):
        """后台桌面一直退不干净：不开，也绝不去结束游戏。"""
        self.world.slow_away = 1e9
        self.world.at(100., self.app.crash)
        self.assertEqual("session", self.watch(3600.))
        self.assertEqual(([], []), (self.world.started, self.world.killed))
        self.assertGreater(len(self.world.signed), 3, "隔一会儿再请一次")

    def test_game_lingers_after_the_desktop(self):
        """桌面说没了，里面还有程序没退：接着等。"""
        w = self.world
        def crash():
            self.app.crash()
            w.session, w.inside = 17, {GAME}
        w.at(100., crash)
        w.sign_off = lambda session: (w.signed.append(session), setattr(w, "session", None), w.at(50., lambda: (w.inside.clear(), setattr(w, "gone_at", w.t))))
        self.assertEqual("", self.watch(900.))
        self.check_clean()

    def test_cannot_end_it(self):
        self.world.sticky = True
        self.world.at(100., self.app.freeze)
        self.assertEqual("stuck", self.watch())
        self.assertEqual(([], []), (self.world.started, self.world.signed))


class OurDesktop(Case):
    """注销的只有我们自己那一个后台桌面。"""

    def crashing(self, more=lambda: None):
        """一打开 60 秒就崩的，次数很快就满，接着等几个小时。"""
        w, real = self.world, self.world.open

        def opens(hello=0., resume=False):
            w.session, w.inside, w.leaving = 17 + len(w.started), {GAME}, None
            app = real(hello, resume)
            w.at(60., app.crash)
            return app
        w.open = opens
        w.at(100., self.app.crash)
        self.signed_at = []
        sign = w.sign_off
        w.sign_off = lambda session: (self.signed_at.append((w.t, session)), sign(session))[1]

    def test_somebody_elses(self):
        """我们的软件早没了、桌面早注销了，他用别的软件又开了一个：等到许可重开的时候也不碰。"""
        w = self.world
        self.crashing()

        def other():
            self.assertEqual(({}, None), (w.apps, w.session))
            w.session, w.inside, w.leaving = 99, {4242}, None
        w.at(3600., other)
        self.watch(7 * 3600.)
        self.assertGreater(len(w.started), 3, "照样重开")
        self.assertNotIn(99, w.signed)

    def test_the_one_he_just_opened(self):
        """等到许可重开的前后，他自己打开了软件、登录了新的后台桌面：一眼都不能注销它。"""
        for off in (-4, 0, 6, 12, 16, 30, 44):
            with self.subTest(off):
                self.setUp()
                w, first, start = self.world, [], self.world.start
                self.crashing()

                def mine():
                    World.open(w, 1e9)
                    w.session, w.inside, w.leaving = 99, {77}, None

                def note(argv, cwd, env=None):
                    if "src.kibo.guardian" not in argv and not first:
                        first.append(w.t)
                        w.at(g.WINDOW_S + off, mine)
                    return start(argv, cwd, env)
                w.start = note
                self.watch(7 * 3600.)
                self.assertNotIn(99, w.signed)
                self.doCleanups()

    def test_he_opened_it_while_the_old_one_is_still_there(self):
        """软件崩了、桌面还没来得及注销，他自己打开了软件，正要用那一个。"""
        w = self.world
        w.at(100., self.app.crash)
        w.at(100., lambda: w.open(1e9))
        self.assertEqual("opened", self.watch())
        self.assertEqual(([], []), (w.signed, w.started))

    def test_never_seen_one(self):
        """软件从没连上过后台桌面：那时候有的那一个不是我们的。"""
        self.app.link.beat = lambda *_: g.Link.beat(self.app.link, None, False)
        self.app.link.row["desk"] = None
        self.app.link._put()
        self.world.at(100., self.app.crash)
        self.assertEqual("", self.watch(900.))
        self.assertEqual((1, []), (len(self.world.started), self.world.signed))


class HeQuit(Case):
    """他退了软件：不管收尾卡没卡住、那句话说没说出来，都不再打开。"""

    def quiet(self):
        self.boot.on = True
        self.assertEqual(g.QUIT, self.watch(3600.))
        self.assertEqual([], self.world.started)
        self.assertEqual(g.QUIT, g._load(self.folder / g.BEAT)["state"], "电脑重启以后也照它认")
        self.assertIs(False, self.boot.on)

    def test_stuck_on_the_way_out(self):
        """确认退出以后，收尾那一步卡住，框架的看门狗 3 秒后直接结束进程：那句话由听着的那条线程先说了。"""
        w = self.world

        def close():
            self.app.leaving.set()                                  # 框架每条退出的路都先设它
            self.app.ui = False
            w.at(3., lambda: self.app.crash(CRASHED))
        w.at(100., close)
        self.quiet()

    def test_not_a_word_but_a_clean_exit(self):
        """一句都没说，可退出代码是 0：正常退出、看门狗收场都是 0，崩溃不会是。"""
        self.world.at(100., lambda: self.app.crash(0))
        self.quiet()
        self.assertEqual([17], self.world.signed, "没人管的后台桌面收掉")

    def test_ended_from_the_task_manager(self):
        self.world.at(100., lambda: self.app.crash(1))
        self.quiet()

    def test_ended_by_us_and_the_new_one_did_not_come_up(self):
        """卡死了由小程序结束的，退出代码也是 1：打开的那一份没起来，接着再来，不能当成他关的。"""
        w = self.world
        w.comes = False
        w.at(100., self.app.freeze)
        w.at(500., lambda: setattr(w, "comes", True))
        self.assertEqual("", self.watch(1800.))
        self.assertEqual(([self.app.pid], 2), (w.killed, len(w.started)))

    def test_every_crash_still_counts(self):
        for code in (CRASHED, 0xC0000409, 0xC00000FD, 3, 15, None):
            with self.subTest(code):
                self.setUp()
                self.world.at(100., lambda: self.app.crash(code))
                self.assertEqual("", self.watch(900.))
                self.assertEqual(1, len(self.world.started))
                self.doCleanups()

    def test_not_while_it_is_still_opening(self):
        """重新打开的那一份，还没接上单子就自己出错退了（退出代码也是 1）：接着试。"""
        w, real = self.world, self.world.open

        def opens(hello=0., resume=False):
            app = real(hello, resume)
            join = app.join
            app.join = lambda: (join(), app.link.row.update(starting=True), app.link._put(), app.crash(1)) if len(w.started) < 2 else join()
            return app
        w.open = opens
        w.at(100., self.app.crash)
        self.assertEqual("", self.watch(1800.))
        self.assertEqual(2, len(w.started))

    def test_our_own_restart_is_not_his(self):
        """自己要求重开的，框架也设 exit_event、退出代码也是 0：照样重新打开。"""
        link, leave = self.app.link, self.app.quit
        link.leave_app = lambda: (self.app.leaving.set(), link.listen(), leave())
        self.world.at(100., lambda: self.assertTrue(link.fresh_start("游戏冻住了")))
        self.assertEqual("", self.watch(900.))
        self.assertEqual(1, len(self.world.started))


class FullDisk(Case):
    """硬盘满了、那个文件夹一时写不进去：没报平安不等于卡死。"""

    def full(self, since, until):
        w, real = self.world, g._dump
        self.enterContext(patch.object(g, "_dump", lambda path, row, *more: False if since <= w.t - 1000. < until else real(path, row, *more)))

    def test_leaves_a_good_app_alone(self):
        for minutes in (5, 40):
            with self.subTest(minutes):
                self.setUp()
                self.full(100., 100. + minutes * 60)
                self.assertEqual("", self.watch(3600.))
                self.assertEqual(([], [], [], 1), (self.world.killed, self.world.signed, self.world.started, len(self.world.apps)))
                self.doCleanups()

    def test_opens_once_there_is_room(self):
        """软件真没了，账记不下来：先不开，等写得下来再开。"""
        self.full(100., 1900.)
        self.world.at(200., self.app.crash)
        self.assertEqual("", self.watch(3600.))
        (when, *_), = self.world.started
        self.assertTrue(1900. <= when - 1000. < 1980., when)


class Awake(Case):
    def up(self, t):
        return [on for at, on in self.world.up if at <= t][-1]

    def test_nobody_else_keeps_the_computer_up(self):
        """软件没了，原来拦着不让睡的也没了：等着重开的那几个小时由小程序拦着，软件回来、不看了就放开。"""
        w = self.world
        for _ in range(g.IN_WINDOW):
            g.add_start(self.folder, "别的", "guard", w.wall())
        w.at(100., self.app.crash)
        self.assertEqual("", self.watch(8 * 3600.))
        (when, *_), = w.started
        self.assertFalse(self.up(1090.))
        self.assertTrue(all(self.up(t) for t in range(1110, int(when), 600)))
        self.assertFalse(self.up(w.t))
        self.setUp()
        self.save(deadline=self.world.wall() + 50.)
        self.world.at(100., self.app.crash)
        self.assertEqual("late", self.watch())
        self.assertFalse(self.up(self.world.t))


class OwnDesktop(Case):
    BACK = False

    def test_the_game_stays(self):
        """用自己的桌面：游戏是他自己开的，不关它，一个桌面都不注销，不管有没有别的后台桌面。"""
        self.world.session, self.world.inside = 17, {GAME}
        self.world.at(100., self.app.crash)
        self.assertEqual("", self.watch(900.))
        self.assertEqual((1, []), (len(self.world.started), self.world.signed))


class Never(Case):
    """这几种时候一次都不许重开。"""
    def quiet(self, why, most=3600.):
        self.assertEqual(why, self.watch(most))
        self.assertEqual(([], [], []), (self.world.started, self.world.killed, [one for one in self.world.signed if one != 17]))
        self.assertEqual("ended", g._load(self.folder / g.GUARD)["doing"])

    def test_he_quit(self):
        self.world.at(100., self.app.quit)
        self.quiet(g.QUIT)
        self.assertIs(False, self.boot.on)

    def test_list_over(self):
        self.world.at(100., self.app.link.over)
        self.quiet(g.OVER)

    def test_he_stopped(self):
        self.world.at(100., self.app.link.stopped)
        self.world.at(101., self.app.crash)
        self.quiet(g.STOPPED)

    def test_he_stopped_in_every_moment_of_a_rescue(self):
        """自救到哪一步按的停止都算数：从崩掉那一刻到打开以前，一秒一秒地试。"""
        seen = set()
        for after in range(0, 24):
            with self.subTest(after=after):
                self.setUp()
                self.world.at(100., self.app.crash)
                self.world.at(100. + after, self.app.link.stopped)
                why = self.watch(400.)
                if self.world.started:
                    self.assertLessEqual(self.world.started[0][0], 1100. + after, "说了停止以后又打开了")
                else:
                    self.assertEqual(g.STOPPED, why)
                seen.add(bool(self.world.started))
        self.assertEqual({True, False}, seen, "打开以前、以后都要试到")

    def test_he_stopped_while_it_was_quitting(self):
        def go():
            self.app.link.fresh_start("游戏冻住了")
            self.app.link.stopped()
        self.world.at(100., go)
        self.quiet(g.STOPPED)

    def test_updating(self):
        self.world.at(100., self.app.link.updating)
        self.world.at(101., self.app.crash)
        self.quiet(g.UPDATING)

    def test_updater_ended_it(self):
        """软件没来得及说，被更新程序结束了：看得到更新程序的活儿。"""
        for name, text in (("pyappify-update/update-job.json", "{}"), ("pyappify-update/swap.json", "{}"), (".update/package-job.json", "{}"), ("app.json", '{"update_state": "updating"}')):
            with self.subTest(name):
                self.setUp()
                root = self.folder.parent / "working"
                job = root.parent / name
                job.parent.mkdir(exist_ok=True)
                job.write_text(text, "utf-8")
                os.utime(job, (self.world.wall(), self.world.wall()))
                self.world.at(100., self.app.crash)
                self.assertEqual(g.UPDATING, self.watch(root=root))
                self.assertEqual([], self.world.started)

    def test_old_update_leftovers_do_not_count(self):
        root = self.folder.parent / "working"
        for name, text in (("pyappify-update/update-job.json", "{}"), ("app.json", '{"update_state": "idle"}')):
            job = root.parent / name
            job.parent.mkdir(exist_ok=True)
            job.write_text(text, "utf-8")
            os.utime(job, (self.world.wall() - 2 * g.FRESH_S * (text == "{}"),) * 2)
        self.world.at(100., self.app.crash)
        self.watch(900., root)
        self.assertEqual(1, len(self.world.started))

    def test_kicked(self):
        self.world.at(100., self.app.link.kicked)
        self.world.at(101., self.app.crash)
        self.quiet(g.KICKED)
        self.assertEqual("kicked", cs.load(folder=self.folder).why)

    def test_kicked_only_kicked_py_knows(self):
        """软件记下被顶、还没来得及说就崩了。"""
        self.world.at(100., lambda: (self.folder.parent / cs.SIGNED_OUT).write_text("{}", "utf-8"))
        self.world.at(100., self.app.crash)
        self.quiet(g.KICKED)

    def test_kicked_only_the_saved_list_knows(self):
        self.world.at(100., lambda: cs.mark_kicked(folder=self.folder))
        self.world.at(100., self.app.freeze)
        self.quiet(g.KICKED)

    def test_kicked_while_waiting_for_the_desktop(self):
        self.world.slow_away = 60.
        self.world.at(100., self.app.crash)
        self.world.at(130., lambda: (self.folder.parent / cs.SIGNED_OUT).write_text("{}", "utf-8"))
        self.quiet(g.KICKED)

    def test_windows_is_going_down(self):
        def down():
            self.world.down = True
            self.app.quit()
        self.boot.on = "没动过"
        self.world.at(100., down)
        self.quiet(g.SHUTDOWN)
        self.assertEqual("没动过", self.boot.on, "登录以后还要接着做")

    def test_nothing_to_go_on_with(self):
        for more, why in (({"ended": "做完了"}, "ended"), ({"halted": "他按了停止"}, "halted")):
            with self.subTest(why):
                self.setUp()
                self.save(**more)
                self.world.at(100., self.app.crash)
                self.quiet(why)

    def test_too_late(self):
        """单子的时间用完了：不再开，没人管的后台桌面收掉。"""
        self.save(deadline=self.world.wall() + 50.)
        self.world.at(100., self.app.crash)
        self.quiet("late")
        self.assertEqual([17], self.world.signed)

    def test_he_opened_it_himself(self):
        """正等着重开，他自己打开了一份：不再开第二份，框架会把先开的那份结束掉。"""
        self.world.slow_away = 60.
        self.world.at(100., self.app.crash)
        self.world.at(120., lambda: self.world.open(1e9))
        self.assertEqual("opened", self.watch())
        self.assertEqual(([], []), (self.world.started, self.world.killed))

    def test_nothing_was_ever_written(self):
        self.app.crash()
        (self.folder / g.BEAT).unlink()
        self.assertEqual("nothing", self.watch())


class Limits(Case):
    def test_three_in_six_hours_then_it_waits(self):
        """一打开就崩的：6 小时里最多三回，过了再开；一张单子满六回以后两小时一回，到单子的时间用完为止。"""
        real = self.world.open

        def opens(hello=0., resume=False):
            app = real(hello, resume)
            self.world.at(60., app.crash)
            return app
        self.world.open = opens
        self.save(deadline=self.world.wall() + 24 * 3600.)
        self.world.at(100., self.app.crash)
        self.assertEqual("late", self.watch(30 * 3600.))
        times = [one[0] for one in self.world.started]
        self.assertGreater(len(times), 9, "满了六回也不是从此不开")
        for i in range(3, len(times)):
            self.assertGreaterEqual(times[i] - times[i - 3], g.WINDOW_S)
        for i in range(6, len(times)):
            self.assertGreaterEqual(times[i] - times[i - 1], g.SLOW_S)
        self.assertIsNone(self.world.session)

    def test_never_comes_up(self):
        self.world.comes = False
        self.save(deadline=self.world.wall() + 24 * 3600.)
        self.world.at(100., self.app.crash)
        self.assertEqual("late", self.watch(30 * 3600.))
        self.assertTrue(9 < len(self.world.started) < 15, len(self.world.started))

    def test_what_it_asked_for_is_counted_apart(self):
        """断网的时候软件自己要求重开，把那几回用完了：软件真崩了，照样一分钟里重新打开。"""
        link, w = self.app.link, self.world
        for _ in range(g.ASK_MOST):
            g.add_start(self.folder, "甲", "asked", w.wall())
        with patch.object(g.time, "time", w.wall):               # 软件那头看的是电脑的钟，和假电脑对上
            self.assertFalse(link.fresh_start("掉线"), "自己要求的，次数用完了")
        w.at(100., self.app.crash)
        self.assertEqual("", self.watch(900.))
        (when, *_), = w.started
        self.assertLess(when - 1100., 60.)
        self.assertEqual("guard", g._starts(self.folder)[-1][2])

    def test_asked_and_did_not_come_up(self):
        """自己要求重开，打开以后没动静的：不能没完没了地开。"""
        self.world.comes = False
        self.save(deadline=self.world.wall() + 12 * 3600.)
        self.world.at(100., lambda: self.app.link.fresh_start("掉线"))
        self.assertEqual("late", self.watch(20 * 3600.))
        kinds = [one[2] for one in g._starts(self.folder)]
        self.assertEqual(g.ASK_FEW, kinds[:3].count("asked"))
        self.assertLessEqual(len(kinds), 12)

    def test_hangs_while_opening(self):
        """打开以后卡在装东西那里：多等一会儿，再关掉重来。"""
        real = self.world.open

        def opens(hello=0., resume=False):
            app = real(hello, resume)
            join = app.join
            app.join = lambda: (join(), app.link.row.update(starting=True), app.link._put(), app.freeze())
            return app
        self.world.open = opens
        self.world.at(100., self.app.crash)
        self.watch(3000.)
        first, second = [one[0] for one in self.world.started][:2]
        self.assertGreater(second - first, g.BOOT_S)
        self.assertEqual([102], self.world.killed[:1])

    def test_comes_back_to_life_while_waiting(self):
        for i in range(3):
            g.add_start(self.folder, "乙", "guard", self.world.wall())
        self.world.at(100., self.app.freeze)
        self.world.at(600., lambda: setattr(self.app, "ui", True))
        self.assertEqual("", self.watch(3000.))
        self.assertEqual(([], []), (self.world.started, self.world.killed))

    def test_the_count(self):
        room = lambda who, wall: g.room(who, self.folder, wall)
        self.assertEqual("", room("甲", 0.))
        for i in range(3):
            g.add_start(self.folder, "甲", "guard", 1000. + i)
        self.assertEqual(["soon", "soon", ""], [room("乙", one) for one in (1010., 0., 1010. + g.WINDOW_S)])
        for i in range(3):
            g.add_start(self.folder, "甲", "boot", 100_000. + i * g.WINDOW_S)
        last = 100_000. + 2 * g.WINDOW_S
        self.assertEqual(["soon", ""], [room("甲", last + one) for one in (g.SLOW_S - 1, g.SLOW_S)], "满六回以后，隔两小时一回")
        self.assertEqual("", room("乙", last + 10))
        self.assertEqual("", g.room("甲", self.folder, 9e9, asked=True), "自己要求的另外数")
        for i in range(g.ASK_MOST):
            g.add_start(self.folder, "甲", "asked", 5e9 + i * g.WINDOW_S)
        last = 5e9 + 2 * g.WINDOW_S
        self.assertEqual(["often", "often", ""], [g.room("甲", self.folder, last + one, asked=True) for one in (1., g.WINDOW_S, g.DAY_S)], "一天三回；循环好几天的，第二天接着有")
        self.assertEqual("", room("甲", 9e9))
        (self.folder / g.STARTS).write_text("坏的", "utf-8")
        self.assertEqual("", room("甲", 0.))

    def test_no_ledger_no_start(self):
        """记不下来就不开，一直等着：数不清的话会一直开下去。他这时候按的停止照样算。"""
        self.world.at(100., self.app.crash)
        self.world.at(3000., self.app.link.stopped)
        with patch.object(g, "add_start", return_value=False):
            self.assertEqual(g.STOPPED, self.watch())
        self.assertEqual([], self.world.started)


class AppSide(Case):
    def guard(self, doing="watch", alive=True):
        """假装小程序在。"""
        self.world.apps[7] = App(self.world, 7, 1e9, False) if alive else None
        if not alive:
            del self.world.apps[7]
        g._dump(self.folder / g.GUARD, {"pid": 7, "born": 70, "exe": "pythonw.exe", "doing": doing})

    def test_no_guardian_no_fresh_start(self):
        link = self.app.link
        self.assertFalse(link.there())
        self.assertFalse(link.fresh_start("冻住了"))
        self.assertEqual(g.ON, link.row["state"])
        self.guard("ended")
        self.assertFalse(link.fresh_start("冻住了"))
        self.guard()
        self.assertTrue(link.there())
        self.assertTrue(link.fresh_start("冻住了"))
        self.assertFalse(link.fresh_start("冻住了"), "已经在退了")

    def test_no_fresh_start_when_it_may_not(self):
        self.guard()
        link = self.app.link
        with patch.object(cs, "save", return_value=False):
            self.assertFalse(link.fresh_start("冻住了", {"id": "甲"}))
        for i in range(g.ASK_FEW):
            g.add_start(self.folder, "甲", "asked", 9e12)
        self.assertFalse(link.fresh_start("冻住了"))
        (self.folder / g.STARTS).unlink()
        cs.mark_kicked(folder=self.folder)
        self.assertFalse(link.fresh_start("冻住了"))
        self.assertEqual(g.ON, link.row["state"])

    def test_a_bad_quit_still_counts(self):
        self.guard()
        self.assertTrue(self.app.link.fresh_start("冻住了", leave=lambda: 1 / 0))
        self.assertEqual(g.AGAIN, g._load(self.folder / g.BEAT)["state"])

    def test_beats(self):
        link, n = self.app.link, lambda: g._load(self.folder / g.BEAT)["n"]
        first = n()
        for _ in range(101):
            self.world.t += .1
            link.beat()
        self.assertEqual(2, n() - first)

    def test_keeps_the_guardian(self):
        """小程序被人结束了：再起一个，起不来的不会没完没了。"""
        for _ in range(400):
            self.world.t += 5.
            self.app.link.beat()
        self.assertEqual(g.HIRES, len(self.world.hired))
        self.guard()
        self.app.link._hires = 0
        self.world.t += 60.
        self.app.link.beat()
        self.assertEqual(g.HIRES, len(self.world.hired))

    def test_last_word_cannot_be_written(self):
        """不用看了，可是磁盘满了写不下来：直接把小程序收掉，不然它会当软件崩了。"""
        self.guard()
        with patch.object(g, "_dump", return_value=False):
            self.app.link.stopped()
        self.assertEqual([7], self.world.killed)

    def test_the_last_word_stands(self):
        link = self.app.link
        link.stopped()
        self.app.leaving.set()
        self.assertTrue(link.listen())
        link.over()
        link.leave()
        link.beat()
        self.assertEqual(g.STOPPED, g._load(self.folder / g.BEAT)["state"])

    def test_nothing_before_begin(self):
        """没开始过单子的，说什么都不写，开机那一条也不碰。"""
        (self.folder / g.BEAT).unlink()
        self.boot.on = "没动过"
        link = g.Link(self.folder, self.world, self.world.clock)
        for call in (link.beat, link.over, link.stopped, link.updating, link.leave):
            call()
        self.assertFalse((self.folder / g.BEAT).exists())
        self.assertEqual("没动过", self.boot.on)

    def test_which_desktop_is_ours(self):
        """连着后台桌面的时候才记是几号；后来没了、别人又开了一个，还是原来那个号。"""
        link, desk = self.app.link, lambda: g._load(self.folder / g.BEAT)["desk"]
        for live, session, want in ((False, 17, None), (True, 17, 17), (True, None, 17), (False, 23, 17), (True, 24, 24)):
            self.world.session = session
            self.world.t += 10
            link.beat(None, live)
            self.assertEqual(want, desk())

    def test_only_waits_a_moment_for_a_busy_file(self):
        """平安写不下来的，在界面那条线程里最多等几十毫秒。"""
        with patch.object(g, "replace", side_effect=PermissionError) as swap:
            self.world.t += 10
            self.app.link.beat()
            self.assertEqual([2], [call.args[2] for call in swap.call_args_list])

    def test_boot_entry_follows_the_list(self):
        link = self.app.link
        link.begin("甲", True, boot=True)
        self.assertIs(True, self.boot.on)
        link.over()
        self.assertIs(False, self.boot.on)
        link.begin("乙", True)
        self.assertIs(False, self.boot.on)

    def test_never_in_tests(self):
        os.environ[g.NEVER] = "1"
        link = g.Link(self.folder, self.world, self.world.clock)
        self.assertFalse(link.begin("甲", True))
        self.assertFalse(link.hello())
        self.assertEqual(1, len(self.world.hired), "只有准备的时候那一个")

    def test_starts_the_guardian_quietly(self):
        (argv, cwd), = self.world.hired
        self.assertEqual(["-B", "-m", "src.kibo.guardian", str(self.folder.resolve())], argv[1:])
        self.assertEqual(str(g.ROOT), cwd)
        with patch.dict(os.environ, {"PYAPPIFY_PID": "4321"}):
            self.assertNotIn("PYAPPIFY_PID", g.environ())


class Hello(Case):
    def link(self):
        one = g.Link(self.folder, self.world, self.world.clock)
        one._listening = True
        return one

    def test_goes_on_after_a_crash_or_a_restart(self):
        for state in (g.ON, g.AGAIN, g.SHUTDOWN):
            g._dump(self.folder / g.BEAT, {**self.app.link.row, "state": state})
            link = self.link()
            self.assertTrue(link.hello(), state)
            self.assertTrue(link.resume)
            row = g._load(self.folder / g.BEAT)
            self.assertEqual((g.ON, True, True, "甲"), (row["state"], row["starting"], row["back"], row["id"]))

    def test_does_not(self):
        for state in (g.OVER, g.STOPPED, g.QUIT, g.KICKED):
            g._dump(self.folder / g.BEAT, {**self.app.link.row, "state": state})
            self.assertFalse(self.link().hello(), state)
        g._dump(self.folder / g.BEAT, self.app.link.row)
        cs.mark_kicked(folder=self.folder)
        self.assertFalse(self.link().hello())
        cs.clear(self.folder)
        self.assertFalse(self.link().hello())

    def test_the_one_asked(self):
        with patch.object(g, "_link", self.link()):
            self.assertFalse(g.resuming())
            self.assertTrue(g.hello())
            self.assertTrue(g.resuming())
            g.over("换了号")
            self.assertFalse(g.resuming())


class Main(unittest.TestCase):
    """main.py 收到「接着做」的记号。框架、设置都是假的，不真的打开。"""
    def start(self, *argv, swapping=False):
        import sys
        from types import SimpleNamespace as NS
        import main
        from src.kibo import mirror_swap
        said = []

        def opened(_config):
            said.append(list(sys.argv[1:]))
            raise KeyboardInterrupt
        with patch.dict(sys.modules, {"ok": NS(OK=opened), "src.config": NS(config={})}), patch.object(sys, "argv", ["main.py", *argv]), \
                patch.object(mirror_swap, "resume", return_value=swapping), patch.object(g, "hello", side_effect=lambda: said.append("hello")):
            try:
                main.main()
            except KeyboardInterrupt:
                pass
        return said

    def test_only_with_the_flag(self):
        self.assertEqual([[]], self.start())
        self.assertEqual([["-t", "KiboRouteTask"]], self.start("-t", "KiboRouteTask"))
        self.assertEqual(["hello", []], self.start(g.FLAG))
        self.assertEqual(["hello", ["-t", "1"]], self.start("-t", "1", g.FLAG))

    def test_not_while_the_new_version_goes_in(self):
        self.assertEqual([], self.start(g.FLAG, swapping=True))


class SameAsTheFramework(unittest.TestCase):
    def test_lock_name(self):
        from ok.util import process
        source = inspect.getsource(process.check_mutex)
        self.assertIn("path = os.getcwd()", source)
        self.assertIn("mutex_name = hashlib.md5(path.encode()).hexdigest()", source)
        self.assertEqual(32, len(g.lock_name("D:\\软件 一")))

    def test_resume_flag_is_what_main_looks_for(self):
        text = (g.ROOT / "main.py").read_text("utf-8")
        self.assertIn(f'if "{g.FLAG}" in sys.argv[1:]:', text)
        self.assertLess(text.index("mirror_swap.resume"), text.index("guardian.hello()"))
        self.assertLess(text.index("guardian.hello()"), text.index("import ok\n"))

    def test_the_process_stays_small(self):
        """小程序不带界面、不认字：装它的时候只许装 Python 自带的和自己那几份。"""
        import subprocess
        import sys
        code = "import sys; import src.kibo.guardian; print([n for n in sys.modules if n.split('.')[0] in ('PySide6','ok','numpy','cv2','psutil','win32api')])"
        said = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code], cwd=g.ROOT, capture_output=True, text=True, timeout=50, creationflags=0x08000000)
        self.assertEqual("[]", said.stdout.strip(), said.stderr)

    def test_nobody_else_can_be_ended(self):
        """结束进程只有一处，而且三样都要对得上。"""
        found = [name for name in ("guardian", "guard_os", "boot_start", "chain_save") for line in (g.ROOT / f"src/kibo/{name}.py").read_text("utf-8").splitlines()
                 if any(word in line for word in ("TerminateProcess(", "taskkill", ".kill()", "NtSuspend", "SuspendThread", "os.kill"))]
        self.assertEqual(["guard_os"], found)
        for name in ("guardian", "guard_os", "boot_start"):
            self.assertNotIn("AzurPromilia", (g.ROOT / f"src/kibo/{name}.py").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
