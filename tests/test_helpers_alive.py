"""截图助手断了自己接上（src/kibo/helpers_alive.py）。假助手占一个真的本机端口，登记写在临时目录，不碰真的后台桌面。"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil
from ok.child_session import host, launcher, protocol, win_api

from src.kibo import helpers_alive as ha

SESSION = 7


class Helper:
    """假的截图助手：真的听一个端口，照框架的格式回话。mute 是还有几条连接接了不说话。"""

    def __init__(self, room, pid, session=SESSION, mute=0):
        self.room, self.pid, self.mute, self.asked, self.conns = room, pid, mute, [], []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        room.procs[pid] = SimpleNamespace(pid=pid, create_time=lambda: 5., children=lambda: [], kill=Mock(), wait=Mock())
        room.file.write_text(json.dumps(dict(pid=pid, port=self.port, token="口令", session=session, elevated=True,
                                             started=time.time())), encoding="utf-8")
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.conns.append(conn)
            if self.mute:
                self.mute -= 1
            else:
                threading.Thread(target=self.talk, args=(conn,), daemon=True).start()

    def talk(self, conn):
        try:
            with conn.makefile("rb") as lines:
                for line in lines:
                    self.asked.append(json.loads(line))
                    protocol.send_message(conn, dict(ok=True, session=SESSION, elevated=True))
        except (OSError, ValueError):
            pass

    def refuse(self):
        """端口不听了，连着的也断掉。"""
        self.sock.close()
        for conn in self.conns:
            conn.close()

    def crash(self):
        """进程没了；登记还留在那里，和真的崩掉一样。"""
        self.room.procs.pop(self.pid)
        self.refuse()


class Room(unittest.TestCase):
    """一块假的后台桌面。时间是假的：等 1 秒只真的歇一小会儿，免得用例跑好几分钟。"""

    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "agent.json"
        self.enterContext(patch.object(protocol, "agent_file", lambda project: str(self.file)))
        self.enterContext(patch.object(ha, "ASK_S", .1))
        self.procs, self.now, self.session, self.starts = {}, 1000., SESSION, []
        self.enterContext(patch.object(ha, "process", lambda info: self.procs.get(info["pid"])))
        self.keeper = ha.Keeper(relaunch=self.relaunch, sleep=self.sleep, clock=lambda: self.now)
        self.inside = False             # Windows 说后台桌面里有没有人登录好了
        self.keeper.allow("X:/假的检出", lambda: self.session, lambda: self.inside)
        self.enterContext(patch.object(ha.helper_trail, "clues", return_value="线索在这里"))
        self.helper = Helper(self, 41)
        self.addCleanup(lambda: self.helper.refuse())
        self.plan = []                  # 每次重新起会怎样：真是起来一个新的，假是没起来
        self.addCleanup(self.settle)    # 还在看的那条线读着登记文件，先等它看完再删目录

    def sleep(self, seconds):
        self.now += seconds
        time.sleep(.002)

    def idle(self, seconds):
        """等的那一边：接的那条线还在忙，就只真的歇一会儿、不拨钟，免得电脑一忙，假的时间先走完了。"""
        if not self.keeper.busy:
            self.now += seconds
        time.sleep(.002)

    def relaunch(self, project, session, corpse):
        self.starts.append((self.now, project, session, corpse))
        if self.plan.pop(0) if self.plan else True:
            self.helper = Helper(self, 50 + len(self.starts))
        return True, "launched"

    def settle(self):
        """等它看完、接完。"""
        until = time.monotonic() + 20
        while self.keeper.busy and time.monotonic() < until:
            time.sleep(.005)
        self.assertFalse(self.keeper.busy, "一直没有看完")

    def doubt(self, now=True):
        self.keeper.doubt("用例", now=now)
        self.settle()


class VerdictTests(Room):
    def test_a_helper_that_answers_is_left_alone(self):
        self.doubt()
        self.assertEqual((self.keeper.broken, self.starts, self.keeper.news), (False, [], ""))

    def test_nobody_asks_twice_in_a_row(self):
        """取不到画面时一秒会来问好多次，刚看过就不再看。"""
        self.doubt()
        asked = len(self.helper.asked)
        self.doubt(now=False)
        self.assertEqual(len(self.helper.asked), asked)

    def test_slow_answers_are_not_a_break(self):
        """截一张图最多会占住十几秒，C 盘停住过二十七秒：接了连接不说话，等。"""
        self.helper.mute = 8
        self.doubt()
        self.assertEqual((self.keeper.broken, self.starts, self.keeper.news), (False, [], ""))

    def test_a_dead_process_is_a_break_at_once(self):
        self.helper.crash()
        with self.assertLogs("ok.kibo.helpers", "WARNING") as log:
            self.doubt()
        self.assertEqual(len(self.starts), 1)
        self.assertIsNone(self.starts[0][3], "没有尸体要收")
        self.assertFalse(self.keeper.broken)
        self.assertEqual(self.keeper.news, "后台桌面的助手断了一下，已经自己接上")
        text = "\n".join(log.output)
        for part in ("截图助手", "进程没了", "41", "第 1 次", "接上了"):
            self.assertIn(part, text)

    def test_the_number_given_to_another_program_is_a_dead_process(self):
        me = psutil.Process()
        info = dict(pid=me.pid, started=me.create_time() + 3)
        with patch.object(ha, "process", ha_process):
            self.assertEqual(ha.process(info).pid, me.pid)
            self.assertIsNone(ha.process(dict(info, started=me.create_time() - 60)), "登记之后才有的进程，不是它")
            self.assertIsNone(ha.process(dict(info, pid=2 ** 31 - 3)))

    def test_refusing_while_the_process_lives_is_waited_out(self):
        """它停住的时候，排队的地方只有 4 个，占满了新来的就被拒绝：不是没了，是还没缓过来。"""
        port, looks = self.helper.port, []
        self.helper.refuse()

        def sleep(seconds):
            looks.append(seconds)
            if len(looks) == 7:                                    # 二十八秒
                self.helper.sock = socket.create_server(("127.0.0.1", port))
                threading.Thread(target=self.helper.serve, daemon=True).start()
            self.sleep(seconds * 4)
        self.keeper._sleep = sleep
        self.doubt()
        self.assertEqual((self.keeper.broken, self.starts), (False, []))

    def test_refusing_on_and_on_is_a_break_and_the_body_is_handed_over(self):
        self.helper.refuse()
        body, begun = self.procs[41], self.now
        self.keeper._sleep = lambda seconds: self.sleep(seconds * 4)
        self.doubt()
        self.assertEqual([start[3] for start in self.starts], [body])
        self.assertGreaterEqual(self.starts[0][0] - begun, ha.STUCK_S)
        self.assertFalse(self.keeper.broken)

    def test_waking_the_computer_up_is_not_half_a_minute_of_silence(self):
        """电脑睡了一觉，钟跳过去一大截，其实只问过它一次。"""
        self.helper.mute = 2
        self.keeper._sleep = lambda seconds: self.sleep(seconds * 4000)
        self.doubt()
        self.assertEqual((self.keeper.broken, self.starts), (False, []))

    def test_a_crash_report_running_on_it_is_a_break(self):
        """2026-12-22 05:21：崩了以后 Windows 的报错程序拉着它不放，端口还接连接，只是没人回话。"""
        self.helper.mute = 99
        body = self.procs[41]
        body.children = lambda: [SimpleNamespace(name=lambda: "WerFault.exe")]
        self.doubt()
        self.assertEqual([start[3] for start in self.starts], [body])

    def test_silent_for_most_of_a_minute_is_a_break(self):
        self.helper.mute = 99
        begun = self.now
        self.keeper._sleep = lambda seconds: self.sleep(seconds * 4)
        self.doubt()
        self.assertEqual(len(self.starts), 1)
        self.assertGreater(self.starts[0][0] - begun, 27.6 * 1.5, "比量到过的最长一次停顿长")

    def test_talking_to_itself_is_not_an_answer(self):
        """没人听的端口，本机偶尔会自己连上自己，说什么就回什么（2026-12-22 05:28 的日志里有一次）。"""
        def itself(address, timeout):
            sock = socket.socket()
            sock.settimeout(timeout)
            sock.bind(("127.0.0.1", 0))
            sock.connect(sock.getsockname())
            return sock
        with patch.object(ha.socket, "create_connection", itself):
            self.assertEqual(ha.look("X:/假的检出", SESSION)[0], ha.REFUSES)

    def test_not_registered_yet_is_still_starting(self):
        self.file.unlink()
        self.doubt()
        self.assertEqual((self.keeper.broken, self.starts), (False, []))

    def test_signed_in_and_never_came_up_is_started_again(self):
        """12-24 玩家截图：桌面都看到了，助手一次都没登记过。以前当成「还没起来」一直等，没有人再起它。"""
        self.file.unlink()
        self.inside, begun = True, self.now
        with self.assertLogs("ok.kibo.helpers", "WARNING") as log:
            self.doubt()
        self.assertEqual(1, len(self.starts))
        self.assertGreaterEqual(self.starts[0][0] - begun, ha.ABSENT - 1, "先等等它自己登记")
        self.assertEqual((False, ha.UP), (self.keeper.broken, self.keeper.news))
        self.assertIn("线索在这里", "".join(log.output))
        self.assertNotIn("断", self.keeper.news, "从来没起来过，不说断了")

    def test_never_came_up_twice_says_so(self):
        self.file.unlink()
        self.inside, self.plan = True, [False, False]
        self.doubt()
        self.assertEqual((2, True, ha.NEVER_UP), (len(self.starts), self.keeper.never, self.keeper.failed))
        for said in ("登录好了", "和密码没关系", "点「再试一次」"):
            self.assertIn(said, ha.NEVER_UP)
        self.keeper.again()
        self.settle()
        self.assertEqual((3, False, ""), (len(self.starts), self.keeper.broken, self.keeper.failed))

    def test_the_button_works_when_nobody_can_tell_if_he_is_in(self):
        """说不准登没登录进去的，不自己动手；他看着画面点了「再试一次」，就照他的。只管这一次。"""
        self.file.unlink()
        self.plan = [False, False]
        self.doubt()
        self.assertEqual([], self.starts)
        self.keeper.again()
        self.settle()
        self.assertEqual(2, len(self.starts))
        self.keeper.failed, self.keeper.broken = "", False
        self.doubt()
        self.assertEqual(2, len(self.starts))

    def test_no_to_windows_the_first_time_is_not_asked_again(self):
        """登录那一次归框架起，Windows 问要不要允许、他点了「否」：不能过一会儿又自己弹一个。"""
        self.file.unlink()
        self.inside = True
        self.keeper.declined()
        self.doubt()
        self.assertEqual(([], ha.NOT_ALLOWED), (self.starts, self.keeper.failed))
        self.assertIn("点「是」", self.keeper.failed)
        self.keeper.again()
        self.settle()
        self.assertEqual((1, ""), (len(self.starts), self.keeper.failed))

    def test_a_look_before_signing_in_does_not_count_against_it(self):
        """还没连后台桌面，定位先取了一回画面，记下「断了」。以后登录进去、一次都没登记过的，是没起来，不能说断了（玩家截图里那句）。"""
        self.file.unlink()
        self.session = None
        self.doubt()
        self.assertTrue(self.keeper.broken)
        self.session = SESSION
        self.doubt()
        self.assertEqual(([], True, ""), (self.starts, self.keeper.never, self.keeper.failed))
        self.keeper.never, self.inside, seen = False, True, []          # 登录好了：数那 10 次的时候也不说断了
        pause = self.sleep
        self.keeper._sleep = lambda seconds: (seen.append(self.keeper.never), pause(seconds))
        self.doubt()
        self.assertEqual((1, {True}), (len(self.starts), set(seen)))

    def test_a_new_sign_in_starts_from_nothing(self):
        """两次没起来，页面叫他点「停止」再登录一次，他照做了：上一次的结果不能带过来。"""
        self.file.unlink()
        self.inside, self.plan = True, [False] * 4
        self.doubt()
        self.assertEqual((2, ha.NEVER_UP), (len(self.starts), self.keeper.failed))
        self.keeper.login()
        self.assertEqual(("", False, False), (self.keeper.failed, self.keeper.denied, self.keeper.starting))
        self.session = 9
        self.doubt()
        self.assertEqual((4, ha.NEVER_UP), (len(self.starts), self.keeper.failed))

    def test_no_to_windows_while_a_look_is_waiting(self):
        """有一条线正在等框架那一回起完，他这时点了「否」：等完了不能又弹一次。"""
        for inside in (True, False):
            with self.subTest(inside=inside):
                self.file.unlink(missing_ok=True)
                self.keeper.login()
                self.session, self.inside, self.starts, began = 0, inside, [], self.now
                pause = self.sleep

                def sleep(seconds):
                    pause(seconds)
                    if self.now - began >= 8 and not self.keeper.denied:
                        self.keeper.declined()
                    if self.now - began >= 25:
                        self.session = SESSION
                self.keeper._sleep = sleep
                self.doubt()
                self.assertEqual(([], True), (self.starts, self.keeper.denied))
                self.assertEqual(ha.NOT_ALLOWED if inside else "", self.keeper.failed)

    def test_no_to_windows_at_the_password_is_said_once_he_is_in(self):
        """停在输密码时弹的询问，他点了「否」：不许说登录好了。等他真的登录进去，才说助手没起来、给「再试一次」，也不自己再弹。"""
        self.file.unlink()
        self.keeper.declined()
        self.doubt()
        self.assertEqual(([], "", True), (self.starts, self.keeper.failed, self.keeper.denied))
        self.inside = True
        self.doubt()
        self.assertEqual(([], ha.NOT_ALLOWED), (self.starts, self.keeper.failed))
        self.keeper.again()
        self.settle()
        self.assertEqual((1, "", False), (len(self.starts), self.keeper.failed, self.keeper.denied))

    def test_tried_without_knowing_never_says_signed_in(self):
        """说不准的时候他点了「再试一次」，其实停在输密码：两次没成，不许说登录好了。以后真的登录进去了，软件自己再起。"""
        self.file.unlink()
        self.plan = [False, False]
        self.keeper.again()
        self.settle()
        self.assertEqual((2, ha.NOT_SURE), (len(self.starts), self.keeper.failed))
        for never in ("登录好了", "和密码没关系", "断"):
            self.assertNotIn(never, ha.NOT_SURE + ha.NOT_SURE_ALLOWED)
        self.doubt()
        self.assertEqual(2, len(self.starts), "还不知道登没登录进去，不自己动手")
        self.inside = True
        self.doubt()
        self.assertEqual((3, "", ha.UP), (len(self.starts), self.keeper.failed, self.keeper.news))

    def test_no_to_windows_without_knowing(self):
        self.file.unlink()
        self.keeper._relaunch = Mock(return_value=(False, "host UAC cancelled"))
        self.keeper.again()
        self.settle()
        self.assertEqual((ha.NOT_SURE_ALLOWED, True), (self.keeper.failed, self.keeper.denied))
        self.inside = True
        self.doubt()
        self.assertEqual(ha.NOT_ALLOWED, self.keeper.failed)
        self.keeper._relaunch.assert_called_once()

    def test_the_page_can_tell_it_is_being_started(self):
        self.file.unlink()
        self.inside, seen = True, []
        self.keeper._relaunch = lambda *_: (seen.append(self.keeper.starting), (False, "没成"))[1]
        self.doubt()
        self.assertEqual(([True, True], False), (seen, self.keeper.starting))
        with patch.object(self.keeper, "doubt"):
            self.keeper.again()
            self.assertTrue(self.keeper.starting, "点下去马上就变，不等那条线")

    def test_one_left_from_before_the_computer_was_started_does_not_count(self):
        """会话号每次开机从头数，会碰上一样的。"""
        self.helper.crash()
        info = json.loads(self.file.read_text(encoding="utf-8"))
        self.file.write_text(json.dumps(dict(info, started=psutil.boot_time() - 600)), encoding="utf-8")
        self.doubt()
        self.assertEqual((self.keeper.broken, self.starts), (False, []))

    def test_registration_gone_after_it_was_known_is_a_break(self):
        self.keeper.fine(SESSION)
        self.file.unlink()
        self.doubt()
        self.assertEqual(len(self.starts), 1)

    def test_nothing_registered_by_the_window_means_nothing_happens(self):
        """离线测试、没走后台桌面：一条线都不起，一次都不看。"""
        self.helper.crash()
        keeper = ha.Keeper(relaunch=self.relaunch)
        self.assertFalse(keeper.doubt("用例", now=True))
        self.assertFalse(keeper.wait())
        self.assertEqual((keeper.broken, self.starts), (False, []))


ha_process = ha.process


class MendTests(Room):
    def test_the_second_start_works(self):
        self.plan = [False, True]
        self.helper.crash()
        self.doubt()
        self.assertEqual(len(self.starts), 2)
        self.assertGreaterEqual(self.starts[1][0] - self.starts[0][0], ha.GAP_S, "中间隔开")
        self.assertEqual((self.keeper.broken, self.keeper.failed), (False, ""))

    def test_two_failures_stop_and_say_which_button(self):
        self.plan = [False, False]
        self.helper.crash()
        self.doubt()
        self.assertEqual(len(self.starts), 2)
        self.assertTrue(self.keeper.broken)
        self.assertIn("「后台桌面」页点「再试一次」", self.keeper.failed)
        self.doubt()
        self.assertEqual(len(self.starts), 2, "没点之前不再起")
        self.keeper.again()
        self.settle()
        self.assertEqual((len(self.starts), self.keeper.broken, self.keeper.failed), (3, False, ""))

    def test_an_error_while_starting_counts_as_one_try(self):
        self.helper.crash()
        self.keeper._relaunch = lambda *args: (self.starts.append(args), 1 / 0)
        self.doubt()
        self.doubt()
        self.assertEqual((len(self.starts), self.keeper.broken), (2, True))
        self.assertIn("再试一次", self.keeper.failed)

    def test_saying_no_to_windows_is_not_asked_again(self):
        self.helper.crash()
        self.keeper._relaunch = lambda *args: (self.starts.append(args), (False, "host UAC cancelled while starting"))[1]
        self.doubt()
        self.assertEqual(len(self.starts), 1)
        self.assertIn("点「是」", self.keeper.failed)

    def test_somebody_else_brought_it_back(self):
        """用户自己重新登录、框架自己起好了：看见有回话就不起。"""
        self.plan = [False]
        self.helper.crash()
        first = self.keeper._relaunch

        def late(*args):
            answer = first(*args)
            self.now += ha.UP_S * 2                     # 等的那段时间里没好，隔开的那几秒里好了
            self.helper = Helper(self, 60)
            return answer
        self.keeper._relaunch = late
        self.doubt()
        self.assertEqual((len(self.starts), self.keeper.broken), (1, False))

    def test_breaking_again_right_after_counts_as_the_same_time(self):
        """一起来就崩的，不能没完没了地起。好好地过了几分钟再断，才重新数。"""
        self.helper.crash()
        self.doubt()
        self.now += 30
        self.helper.crash()
        self.doubt()
        self.now += 30
        self.helper.crash()
        self.doubt()
        self.assertEqual((len(self.starts), self.keeper.broken), (2, True))
        self.keeper.again()
        self.settle()
        self.now += ha.AGAIN_S + 1
        self.helper.crash()
        self.plan = [False, True]
        self.doubt()
        self.assertEqual((len(self.starts), self.keeper.broken), (5, False))

    def test_the_same_words_are_written_once_a_minute(self):
        """用户的日志里，后台桌面还没登录的一小时，同一句写了两百多遍。"""
        self.file.unlink()
        self.session, asked = None, lambda: self.keeper._tend("定位取不到画面")
        with self.assertLogs("ok.kibo.helpers", "WARNING") as log:
            for _ in range(20):
                asked()
                self.now += 2.9
            self.assertEqual(1, len(log.output))
            self.now += 5
            asked()
            self.assertEqual(2, len(log.output))
            self.keeper._tend("换了一个起因")
            self.assertEqual(3, len(log.output))

    def test_a_desktop_that_is_gone_is_never_signed_in_again(self):
        self.helper.crash()
        self.session = None
        self.doubt()
        self.assertEqual(self.starts, [])
        with self.assertRaisesRegex(ha.HelperGone, "后台桌面断开了.*点「启动」"):
            self.keeper.wait(sleep=self.idle)

    def test_a_desktop_that_is_just_closing_does_not_get_a_new_helper(self):
        """点了停止：里面的程序先没了，过一会儿后台桌面才算断开。这时补起一个，等于把它又拉起来。"""
        self.helper.crash()

        def sleep(seconds):
            self.sleep(seconds)
            self.session = None
        self.keeper._sleep = sleep
        with self.assertRaisesRegex(ha.HelperGone, "后台桌面断开了"):
            self.keeper.wait(sleep=self.idle)
        self.assertEqual(self.starts, [])

    def test_a_desktop_that_goes_away_while_mending_stops_it(self):
        self.helper.crash()
        self.plan = [False, True]
        first = self.keeper._relaunch

        def stopped(*args):
            self.session = None
            return first(*args)
        self.keeper._relaunch = stopped
        self.doubt()
        self.assertEqual(len(self.starts), 1, "用户点了停止，不再起")
        self.assertEqual(self.keeper.failed, "")

    def test_another_sign_in_is_left_to_the_framework(self):
        """换了一次登录：那一次的助手归框架起，这边只管看。"""
        self.helper.crash()
        self.plan = [False, True]
        first = self.keeper._relaunch

        def signed_in_again(*args):
            self.session = SESSION + 1
            return first(*args)
        self.keeper._relaunch = signed_in_again
        self.doubt()
        self.assertEqual(len(self.starts), 1)

    def test_a_new_sign_in_is_not_told_as_mended_and_starts_counting_afresh(self):
        self.helper.crash()
        self.session, self.plan = None, [False, True]
        self.doubt()
        self.assertTrue(self.keeper.broken)
        self.session = SESSION
        self.helper = Helper(self, 44)
        self.doubt()
        self.assertEqual((self.keeper.broken, self.keeper.news), (False, ""))
        self.helper.crash()
        self.doubt()
        self.assertEqual((len(self.starts), self.keeper.broken, self.keeper.news), (2, False, ha.BACK))

    def test_it_waits_while_the_framework_is_starting_its_own(self):
        self.helper.crash()
        self.session, begun = 0, self.now

        def sleep(seconds):
            self.sleep(seconds)
            if self.now - begun > 10:
                self.session = SESSION
        self.keeper._sleep = sleep
        self.doubt()
        self.assertEqual(len(self.starts), 1)
        self.assertGreater(self.starts[0][0] - begun, 10)

    def test_a_good_answer_seen_by_the_window_clears_a_failure(self):
        self.plan = [False, False]
        self.helper.crash()
        self.doubt()
        self.keeper.fine(SESSION + 1)
        self.assertEqual((self.keeper.broken, self.keeper.failed), (False, ""))

    def test_the_new_one_is_asked_to_be_lifted(self):
        """计划任务起出来的比普通程序低一档，电脑一忙就取不到画面。新起的这个要和平时一样调高。"""
        self.helper.crash()
        self.doubt()
        launched = [asked for asked in self.helper.asked if asked.get("cmd") == "launch"]
        self.assertEqual(len(launched), 1)
        self.assertIn("--raise", launched[0]["args"])
        self.assertIn("helpers_alive.py", launched[0]["args"])


class WaitTests(Room):
    def test_waits_until_it_is_back(self):
        self.helper.crash()
        checks = Mock()
        self.assertTrue(self.keeper.wait(checks, self.idle))
        self.assertGreater(checks.call_count, 0)
        self.assertFalse(self.keeper.broken)

    def test_nothing_wrong_means_no_waiting(self):
        self.assertFalse(self.keeper.wait(sleep=self.idle))

    def test_stopping_the_task_stops_the_wait(self):
        self.helper.crash()
        with self.assertRaises(KeyboardInterrupt):
            self.keeper.wait(Mock(side_effect=KeyboardInterrupt), self.idle)

    def test_too_long_says_which_button(self):
        self.plan = [False, False]
        self.helper.crash()
        with self.assertRaisesRegex(ha.HelperGone, "再试一次"):
            self.keeper.wait(sleep=self.idle, limit=150)

    def test_the_button_pressed_while_a_run_is_waiting_lets_it_go_on(self):
        self.plan = [False, False]
        self.helper.crash()

        def check():
            if self.keeper.failed:
                self.keeper.again()
        self.assertTrue(self.keeper.wait(check, self.idle, limit=600))


class MapTests(unittest.TestCase):
    """定位线程取不到画面时怎么办（src/kibo/map_service.py）。"""

    def setUp(self):
        self.keeper = self.enterContext(patch.object(ha, "KEEPER", Mock(broken=False)))

    def test_my_own_desktop_does_not_wait_for_a_helper(self):
        """换成用自己的桌面以后，后台那个助手没起来，不关这边定位的事。"""
        from src.kibo.map_service import MapService
        service = MapService(Mock())
        service.worker, service.frame_at, service.status, service._child_session = Mock(drain=lambda: ()), time.time() - 60, "定位中", False
        self.keeper.broken = True
        with patch.object(service, "_restart_worker") as restart, patch.object(service, "_check_day"):
            service.poll()
        restart.assert_called_once_with()

    def test_a_failed_picture_asks_for_a_look(self):
        from src.kibo import map_service
        client = Mock()
        client.frame.side_effect = protocol.AgentError("cannot reach")
        with patch("ok.child_session.client.AgentClient", return_value=client), \
                patch.object(map_service, "_child_project_dir", return_value="x"):
            eye = map_service.child_capture()
        with self.assertRaises(protocol.AgentError):
            eye.read_frame()
        self.keeper.doubt.assert_called_once()

    def test_the_locator_is_not_restarted_for_want_of_a_helper(self):
        """没有助手就没有画面，重启定位要重新加载整张地图，只会更慢。接上以后也从头等满十秒。"""
        from src.kibo.map_service import MapService
        service = MapService(Mock())
        service.worker, service.frame_at, service.status = Mock(drain=lambda: ()), time.time() - 60, "定位中"
        with patch.object(service, "_restart_worker") as restart, patch.object(service, "_check_day"):
            self.keeper.broken = True
            service.poll()
            self.keeper.broken = False
            service.poll()
            restart.assert_not_called()
            service._no_helper_at -= 30
            service.poll()
            restart.assert_called_once_with()

    def _slow_pc(self, *events, alive=True):
        """地图读好以后，头一张画面还没来。"""
        from src.kibo.map_service import MapService
        service = MapService(Mock())
        with patch("src.kibo.map_service.load_apmap") as app, patch("src.kibo.map_service.uses_child_session", return_value=False):
            service.start()
        worker = app.return_value.LiveWorker.return_value
        worker.thread.is_alive.return_value = alive
        worker.drain = lambda: iter(events)
        service.status = "定位中"
        return service

    def test_a_slow_pc_is_given_time_for_its_first_picture(self):
        """玩家的电脑慢，头一张画面十秒出不来，每十一秒重来一次，一个多小时一次也没认出来（2026-12-26）。"""
        service = self._slow_pc()
        with patch.object(service, "_restart_worker") as restart:
            service.frame_at = time.time() - 40
            service.poll()
            restart.assert_not_called()
            service.frame_at = time.time() - 70
            service.poll()
            restart.assert_called_once_with()

    def test_a_dead_locator_does_not_get_the_extra_time(self):
        service = self._slow_pc(alive=False)
        with patch.object(service, "_restart_worker") as restart:
            service.frame_at = time.time() - 11
            service.poll()
        restart.assert_called_once_with()

    def test_silent_exit_while_loading_does_not_wait_forever(self):
        """还没发过状态就退了才重启。读得慢的、还有失败消息没收的都不抢跑。"""
        for alive, events, age, expected in (
                (False, (), 11, 1), (False, (), 5, 0), (True, (), 120, 0),
                (False, (("worker_failed", "运行错误，请查看日志"),), 70, 0)):
            with self.subTest(alive=alive, events=events, age=age):
                service = self._slow_pc(*events, alive=alive)
                service.status, service.frame_at = "正在加载地图", time.time() - age
                with patch.object(service, "_restart_worker") as restart:
                    service.poll()
                self.assertEqual(expected, restart.call_count)
                if events:
                    self.assertEqual(events[0][1], service.status)

    def test_silent_exit_waits_for_helper_and_the_window_to_resume(self):
        service = self._slow_pc(alive=False)
        service.status, service.frame_at = "正在加载地图", time.time() - 70
        service._child_session = True
        self.keeper.broken = True
        with patch("src.kibo.map_service.uses_child_session", return_value=True), \
                patch.object(service, "_restart_worker") as restart:
            service.poll()
            self.keeper.broken = False
            service.poll()
            service._no_helper_at -= 20
            service._polled_at -= 20
            service.poll()
            restart.assert_not_called()
            service.poll()
            restart.assert_called_once_with()

    def test_late_pictures_still_show_the_locator_is_working(self):
        """画面送到时已经旧了，位置不能用，可线程没卡住，重来只会更慢。"""
        service = self._slow_pc()
        late = ("frame", (service.generation, None, "搜索中", 3000., .3, None, service.clock() - 3, False))
        service.worker.drain = lambda: iter([late])
        with patch.object(service, "_restart_worker") as restart:
            service.poll()
            service.frame_at = time.time() - 40
            service.poll()
            restart.assert_not_called()
            self.assertIsNone(service.fix)
            service.worker.drain = lambda: iter(())
            service._beat_at = time.time() - 11
            service.poll()
            restart.assert_called_once_with()

    def test_late_pictures_are_written_down_once_a_minute(self):
        service = self._slow_pc()
        late = ("frame", (service.generation, None, "搜索中", 3000., .3, None, service.clock() - 3, False))
        service.worker.drain = lambda: iter([late, late])
        with self.assertLogs("src.kibo.map_service", "WARNING") as logs:
            service.poll()
            service.poll()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("3000 毫秒", logs.output[0])

    def test_no_picture_is_not_called_a_late_one(self):
        """游戏最小化时等几秒才报「抓屏失败」，这拍也旧了：照实说没画面，别赖电脑慢，也别还挂着「已定位」。"""
        service = self._slow_pc()
        service.status, service.fix = "已定位", object()
        service.worker.drain = lambda: iter([("frame", (service.generation, None, "抓屏失败", 4000., .2, None, service.clock() - 4, True))])
        with self.assertNoLogs("src.kibo.map_service", "WARNING"):
            service.poll()
        self.assertEqual((service.status, service.fix), ("抓屏失败", None))
        self.assertNotIn("来得太晚", service.locator_facts())

    def test_any_beat_from_this_locator_counts(self):
        """界面停久了，收的头一批里可能只有路过的点，画面还排在后面。"""
        service = self._slow_pc()
        service._framed, service.frame_at = True, time.time() - 11
        service._beat_at = time.time() - 9.9
        point = ("sweep_fix", (service.generation, None, None, time.perf_counter()))
        service.worker.drain = lambda: iter([point])
        with patch.object(service, "_notify"):
            service.poll()
        self.assertGreater(service._beat_at, time.time() - 1)

    def test_a_frozen_window_does_not_blame_the_locator(self):
        """界面自己停了十几秒，队里排着的画面还没来得及收，不能当成定位线程卡住。"""
        service = self._slow_pc()
        service._framed = True
        with patch.object(service, "_restart_worker") as restart:
            service.poll()
            service.frame_at, service._polled_at = time.time() - 11, time.perf_counter() - 11
            service.poll()
            restart.assert_not_called()
            service.poll()
            restart.assert_called_once_with()

    def test_a_map_that_failed_to_load_does_not_eat_into_the_first_wait(self):
        service = self._slow_pc()
        service.status, service.frame_at = "正在加载地图", time.time() - 70
        service.worker.drain = lambda: iter([("status", "地图读取失败：弗利斯城邦")])
        with patch.object(service, "_restart_worker") as restart:
            service.poll()
            service.poll()
        restart.assert_not_called()


class PageTests(unittest.TestCase):
    """「后台桌面」页每两秒看一眼（src/ui/ok_patches.py）。页面是假的，管事的那一个也是假的。"""

    def setUp(self):
        from src.ui import ok_patches
        self.ui = ok_patches
        self.keeper = self.enterContext(patch.object(ha, "KEEPER", Mock(broken=False, failed="", news="", never=False, starting=False, denied=False)))
        self.enterContext(patch("src.kibo.child_apps.has_user", side_effect=lambda _session: self.user))
        self.user = True
        self.enterContext(patch.object(win_api, "child_session_id", side_effect=lambda: self.child))
        self.enterContext(patch.object(win_api, "current_session_id", return_value=1))
        self.note = self.enterContext(patch.object(ok_patches, "_child_notice"))
        self.child, self.now = SESSION, 100.
        self.enterContext(patch.object(ok_patches.time, "monotonic", lambda: self.now))
        self.tab = SimpleNamespace(
            project="X:/假的检出", view=SimpleNamespace(is_connected=True), _disposed=False, _starting=False, _launching_agent=False,
            _launch_generation=3, _kibo_agent_generation=3, _kibo_agent_started=True, _agent_ready=True, _refreshing=False,
            _status=dict(session=SESSION, agent=dict(session=SESSION, elevated=True)), window=lambda: None)

    def tick(self, asking=False):
        self.now += 2
        with patch.object(self.ui, "_toast") as self.toast:
            self.ui._watch_helpers(self.tab, asking)

    def test_a_good_answer_is_passed_on(self):
        self.tick()
        self.keeper.fine.assert_called_once_with(SESSION)
        self.keeper.doubt.assert_not_called()

    def test_no_answer_asks_for_a_look(self):
        self.tab._status, self.tab._agent_ready = dict(session=SESSION, agent=None), False
        self.tick()
        self.keeper.doubt.assert_called_once()
        self.keeper.fine.assert_not_called()

    def test_an_answer_that_does_not_come_back_asks_for_a_look(self):
        """崩了的助手接了连接不说话：界面那一问要等三十秒才回来，这期间记着的还是上一次的好消息。"""
        self.tick()
        self.keeper.fine.reset_mock()
        self.tick(asking=True)
        self.tick(asking=True)
        self.keeper.doubt.assert_not_called()
        self.tick(asking=True)
        self.keeper.doubt.assert_called_once()
        self.keeper.fine.assert_not_called()

    def test_which_desktop_may_get_a_new_helper(self):
        """登录那一次归框架起，一次登录只起一回；这边只往已经登录好、起过一次的这一块里补。"""
        self.assertEqual(self.ui._desk(self.tab), SESSION)
        for change, answer in ((dict(_kibo_agent_started=False), 0), (dict(_kibo_agent_generation=2), 0),
                               (dict(_disposed=True), None), (dict(view=SimpleNamespace(is_connected=False)), None),
                               (dict(view=SimpleNamespace(is_connected=False), _starting=True), 0)):
            with self.subTest(change=change), patch.multiple(self.tab, **change):
                self.assertIs(self.ui._desk(self.tab), answer)
        for self.child in (None, 1):                # 没有后台桌面；说的是用户自己的桌面
            self.assertIsNone(self.ui._desk(self.tab))
        self.child = SESSION
        for leaving, answer in ((False, SESSION), (True, None)):                # 软件正在退
            self.tab.device_manager = SimpleNamespace(executor=SimpleNamespace(exit_event=Mock(is_set=Mock(return_value=leaving))))
            self.assertEqual(self.ui._desk(self.tab), answer)

    def test_the_framework_gets_time_to_bring_up_its_own(self):
        """框架起完到登记好还要几秒，这时登记文件里是上一个，进程早没了：看着像断了，其实正在起。"""
        self.tab._launching_agent, self.tab._agent_ready = True, False
        self.assertEqual(self.ui._desk(self.tab), 0)
        self.tab._launching_agent = False
        self.now += ha.UP_S - 1
        self.assertEqual(self.ui._desk(self.tab), 0)
        self.now += 2
        self.assertEqual(self.ui._desk(self.tab), SESSION)
        self.now, self.tab._agent_ready = self.now - 10, True
        self.assertEqual(self.ui._desk(self.tab), SESSION, "已经登记好了，不用再等")

    def test_the_window_hands_over_its_desktop_once(self):
        self.tick()
        project, desk, inside = self.keeper.allow.call_args.args
        self.assertEqual((project, desk()), ("X:/假的检出", SESSION))
        for user, told, want in ((True, False, True), (False, False, False), (None, False, False), (None, True, True), (False, True, False)):
            self.user, self.tab._logged_in = user, told
            self.assertIs(want, inside(), (user, told))
        self.tick()
        self.keeper.allow.assert_called_once()

    def test_what_the_page_says(self):
        self.assertFalse(self.ui._helper_notice(self.tab))
        self.note.assert_not_called()
        self.keeper.broken = True
        self.assertTrue(self.ui._helper_notice(self.tab))
        self.assertIn("正在重新接上", self.note.call_args.args[1])
        self.assertFalse(self.note.call_args.args[2])
        self.keeper.failed = ha.FAILED
        self.assertTrue(self.ui._helper_notice(self.tab))
        self.assertIn("重新起了两次都没起来。请点「再试一次」", self.note.call_args.args[1], "人就在这一页上，不叫他到这一页去")
        self.assertTrue(self.note.call_args.args[2])
        self.tab.view.is_connected = False
        self.assertFalse(self.ui._helper_notice(self.tab), "后台桌面没连着，说的是另一件事")

    def late(self, **more):
        """连上好一会儿了，助手从来没回过话。"""
        self.tab.__dict__.update(dict(_status=dict(enabled=True, session=SESSION, agent=None), _agent_ready=False, _kibo_began=0., _logged_in=False, view_only_switch=Mock()) | more)
        self.enterContext(patch("src.ui.desk._now", lambda: self.now))
        self.ui._note_user(self.tab)

    def test_signed_in_without_a_helper_never_mentions_a_break(self):
        self.late()
        self.assertTrue(self.ui._helper_notice(self.tab))
        self.assertIn("登录好了", self.note.call_args.args[1])
        self.assertFalse(self.note.call_args.args[2], "还会自己再起，先不给按钮")
        self.keeper.broken = self.keeper.never = self.keeper.starting = True
        self.assertTrue(self.ui._helper_notice(self.tab))
        self.assertIn("登录好了", self.note.call_args.args[1])
        self.assertNotIn("断", self.note.call_args.args[1])
        self.assertFalse(self.note.call_args.args[2], "正在起，再点也没用")
        self.keeper.starting, self.keeper.failed = False, ha.NEVER_UP
        self.assertTrue(self.ui._helper_notice(self.tab))
        for said in ("登录好了", "又起了两次", "红色的「停止」", "不支持该请求", "用我现在的桌面", "打包"):
            self.assertIn(said, self.note.call_args.args[1])
        self.assertNotIn("请到「后台桌面」页", self.note.call_args.args[1])
        self.assertTrue(self.note.call_args.args[2])
        self.keeper.denied = True
        self.ui._helper_notice(self.tab)
        self.assertIn("没点「是」", self.note.call_args.args[1])
        self.assertNotIn("两次", self.note.call_args.args[1])

    def test_an_old_break_is_not_told_as_a_break_after_signing_in(self):
        """没连着时记下的「断了」，登录以后照停在哪一步说。"""
        for user, said, button in ((False, "", False), (None, "说不准", True), (True, "登录好了", False)):
            with self.subTest(user=user):
                self.note.reset_mock()
                self.user, self.keeper.broken, self.keeper.never = user, True, True
                self.late()
                self.assertEqual(bool(said), self.ui._helper_notice(self.tab))
                if said:
                    self.assertIn(said, self.note.call_args.args[1])
                    self.assertNotIn("断", self.note.call_args.args[1])
                    self.assertEqual(button, self.note.call_args.args[2])

    def test_playing_on_my_own_desktop_it_is_left_alone(self):
        """换成用自己的桌面、后台还没关：助手没起来就算了，不在他玩的时候弹 Windows 的询问。"""
        self.late(device_manager=SimpleNamespace(executor=None, uses_child_session=lambda: False))
        self.tick()
        self.keeper.doubt.assert_not_called()
        self.assertFalse(self.ui._helper_notice(self.tab))
        self.tab.device_manager.uses_child_session = lambda: True
        self.tick()
        self.keeper.doubt.assert_called_once()

    def test_steps_above_already_say_it(self):
        self.late(_kibo_steps=True)
        self.assertTrue(self.ui._helper_notice(self.tab))
        self.note.assert_called_once_with(self.tab)

    def test_still_at_the_password_says_nothing_here(self):
        self.user = False
        self.late()
        self.assertFalse(self.ui._helper_notice(self.tab))

    def test_not_sure_gives_the_button(self):
        self.user = None
        self.late()
        self.assertTrue(self.ui._helper_notice(self.tab))
        self.assertIn("说不准", self.note.call_args.args[1])
        self.assertTrue(self.note.call_args.args[2])
        with patch.object(self.ui, "_world_first") as world:
            self.ui._try_again(self.tab)
        self.keeper.again.assert_called_once_with()
        world.assert_not_called()

    def test_the_first_start_failing_is_told_in_our_words(self):
        """框架弹的是一整句英文的内部说法。原话进日志，给人看的说中文。"""
        with patch.object(self.ui, "_toast") as toast:
            self.ui._helper_not_in(self.tab, "schtasks /Create failed (code 1): ERROR: Access is denied.")
            self.assertNotIn("schtasks", toast.call_args.args[1])
            self.keeper.declined.assert_not_called()
            toast.reset_mock()
            self.ui._helper_not_in(self.tab, "host UAC cancelled while starting child-session agent")
        self.keeper.declined.assert_called_once_with()
        toast.assert_not_called()

    def test_the_first_start_failing_at_the_password_never_says_signed_in(self):
        """停在输密码、说不准的时候没起起来：不许说登录好了、和密码没关系，软件这时也不会自己再试。"""
        for self.user in (False, None):
            for why in ("schtasks /Create failed (code 1)", "host UAC cancelled while starting child-session agent"):
                with self.subTest(user=self.user, why=why), patch.object(self.ui, "_toast") as toast:
                    self.ui._helper_not_in(self.tab, why)
                    self.assertIn("停在哪一步", toast.call_args.args[1])
                    for never in ("登录好了", "和密码没关系", "自己再试"):
                        self.assertNotIn(never, toast.call_args.args[1])

    def test_other_words_wait_until_it_is_back(self):
        self.keeper.broken = True
        self.ui._world_first(self.tab)
        self.assertIn("正在重新接上", self.note.call_args.args[1])

    def test_the_button_tries_again(self):
        self.keeper.broken, self.keeper.failed = True, ha.FAILED
        with patch.object(self.ui, "_ai_hold", True), patch.object(self.ui, "_world_first") as world:
            self.ui._try_again(self.tab)
            self.assertTrue(self.ui._ai_hold, "只是接助手，按过的停止照旧算数")
        self.keeper.again.assert_called_once_with()
        world.assert_not_called()

    def test_one_short_word_when_it_is_back(self):
        self.keeper.news = ha.BACK
        self.tick()
        self.toast.assert_called_once_with(self.tab, ha.BACK, "success")
        self.tick()
        self.toast.assert_not_called()
        self.keeper.news, self.keeper.failed = "", ha.FAILED
        self.tick()
        self.toast.assert_called_once_with(self.tab, ha.FAILED, "warning")

    def test_the_page_looks_every_time_it_refreshes(self):
        from ok.ui.qt.child_session.child_session_tab import ChildSessionTab
        self.ui.install_child_login_items()
        with patch.object(self.ui, "_watch_helpers", side_effect=RuntimeError("坏了")) as look, \
                patch.object(ChildSessionTab, "_maybe_auto_start"), patch.object(ha.threading, "Thread") as thread, \
                self.assertLogs("ok.kibo.ok_patches", "ERROR"):
            tab = SimpleNamespace(_refreshing=False, _maybe_auto_start=Mock(), _collect_status=Mock())
            ChildSessionTab.refresh(tab)
            ChildSessionTab.refresh(tab)
        self.assertEqual([call.args for call in look.call_args_list], [(tab, False), (tab, True)])
        thread.assert_called_once()                 # 这边出了错，页面照样自己刷新


class ComeBackTests(unittest.TestCase):
    """开游戏、回大世界走到一半助手断了（camera.enter_world）：等接上，从头再走，不开第二个。假的后台桌面借用 test_child_prepare 的。"""

    def setUp(self):
        from src.kibo import game_launcher
        from tests import test_child_prepare as stage
        self.stage, self.launch = stage, game_launcher
        self.enterContext(patch.object(ha, "KEEPER", Mock(watching=True, broken=False)))

    def desk(self, *views, on, error, opened=False, before=True):
        """on 这一下断一次。before：还没做成就断了；不然是做成了、回话没等到。"""
        desk, left = self.stage.Desk(self, *views, opened=opened), [error]
        desk.helper.regain = Mock()

        def breaks(inner):
            def call(cmd, **args):
                if cmd == on and left:
                    if not before:
                        inner(cmd, **args)
                    raise left.pop()
                return inner(cmd, **args)
            return call
        window = desk.call
        desk.call = desk.try_call = breaks(lambda cmd, **args: dict(ok=True) if cmd == "ping" else window(cmd, **args))
        desk.helper.call.side_effect = breaks(desk.press)
        return desk

    def unclear(self):
        error = self.launch.LaunchPaused(self.launch.LAUNCH_UNCLEAR)
        error.__cause__ = protocol.AgentError("read timed out")
        return error

    def test_the_launcher_that_did_open_is_not_opened_twice(self):
        desk = self.desk(self.stage.WORLD, on="launch", error=self.unclear(), before=False)
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), self.stage.LAUNCHER_CLICK], desk.sent)
        desk.helper.regain.assert_called_once()
        self.assertIn("从头再看一遍", desk.logs)
        self.assertFalse(self.launch.LOCK.locked())

    def test_the_launcher_that_did_not_open_is_opened_after_a_while(self):
        desk = self.desk(self.stage.WORLD, on="launch", error=self.unclear())
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), self.stage.LAUNCHER_CLICK], desk.sent)
        self.assertGreater(desk.now, 40)

    def test_the_button_that_was_pressed_is_not_pressed_twice(self):
        """「启动游戏」点下去了，回话没等到：游戏窗口过一会儿才出来，这期间再点一次就开出两个。"""
        from src.kibo.camera_agent import ChildInputLost
        desk = self.desk(self.stage.WORLD, on="launcher_click", error=ChildInputLost("回执丢失"), before=False)
        later = desk.game

        def regain(*_):
            later["exists"], seen = False, []           # 刚点完，窗口还没出来

            def info(cmd, inner=desk.call, **args):
                if cmd == "window_info" and desk.target is self.launch.GAME_WINDOW:
                    seen.append(1)
                    later["exists"] = len(seen) > 6
                return inner(cmd, **args)
            desk.call = info
        desk.helper.regain.side_effect = regain
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), self.stage.LAUNCHER_CLICK], desk.sent)

    def test_a_break_at_the_title_page_starts_over_and_gets_in(self):
        from src.kibo.camera_agent import ChildInputLost
        desk = self.desk(self.stage.TITLE, self.stage.ON_TITLE, self.stage.LOADING, self.stage.WORLD, on="click",
                         error=ChildInputLost("断开了"), opened=True)
        desk.enter()
        self.assertEqual([self.stage.TITLE_CLICK], desk.sent)

    def test_what_the_user_reads_when_it_does_not_come_back(self):
        desk = self.desk(self.stage.WORLD, on="window_info", error=protocol.AgentError("cannot reach"), opened=True)
        desk.helper.regain.side_effect = ha.HelperGone(ha.FAILED)
        with self.assertRaisesRegex(self.launch.LaunchPaused, "再试一次"):
            desk.enter()
        self.assertFalse(self.launch.LOCK.locked())

    def test_one_that_breaks_every_time_has_an_end(self):
        desk = self.stage.Desk(self, self.stage.WORLD, opened=True)
        desk.helper.regain = Mock()
        desk.call = desk.try_call = Mock(side_effect=protocol.AgentError("cannot reach"))
        with self.assertRaisesRegex(self.launch.LaunchPaused, "启动助手连接已中断"):
            desk.enter()
        self.assertEqual(desk.helper.regain.call_count, 2)

    def test_stop_while_waiting_is_immediate(self):
        desk = self.desk(self.stage.WORLD, on="window_info", error=protocol.AgentError("cannot reach"), opened=True)
        desk.helper.regain.side_effect = lambda check, sleep: (setattr(desk, "stopped", True), check())
        with self.assertRaises(self.stage.Stopped):
            desk.enter()

    def test_other_reasons_and_nobody_watching_stop_as_before(self):
        desk = self.desk(self.stage.WORLD, on="window_info", error=self.launch.LaunchPaused("需要更新"), opened=True)
        with self.assertRaisesRegex(self.launch.LaunchPaused, "需要更新"):
            desk.enter()
        desk.helper.regain.assert_not_called()
        ha.KEEPER.watching = False
        desk = self.desk(self.stage.WORLD, on="window_info", error=protocol.AgentError("cannot reach"), opened=True)
        with self.assertRaisesRegex(self.launch.LaunchPaused, "启动助手连接已中断"):
            desk.enter()
        desk.helper.regain.assert_not_called()


class Hands:
    """假的输入助手客户端，按键落在模拟世界里。die()：它那边的进程没了，按着的键也有人替它松了。"""

    def __init__(self, world):
        self.world, self.lost, self.cut, self.sent, self.waits, self.answer = world, False, set(), [], [], None

    def call(self, cmd, **args):
        from src.kibo.camera_agent import ChildInputLost
        if self.lost:
            raise ChildInputLost("断开了")
        self.sent.append((cmd, args.get("key")))
        if cmd in ("key_down", "key_up", "release_all"):
            self.world.forward(cmd == "key_down")
        return {"ok": True}

    def die(self, cut=("w",)):
        self.lost, self.cut = True, set(cut)
        self.world.forward(False)

    def regain(self, check, sleep, limit):
        self.waits.append((self.world.x, self.world.y, self.world.holding))
        if self.answer is not None:
            raise self.answer
        for _ in range(40):
            check()
            sleep(1.)
        self.lost = ha.KEEPER.broken = False


class RunTests(unittest.TestCase):
    """跑图半路上助手断了（KiboRouteTask._helpers_back）。真的导航在模拟世界里飞，时间是模拟世界的。"""

    def setUp(self):
        from src.kibo.route import Navigator, Route, Waypoint
        from src.kibo.route_sim import SimWorld
        from src.tasks import KiboRouteTask as module
        self.module, self.world = module, SimWorld()
        self.world.mounted = True
        world, hands = self.world, Hands(self.world)
        self.hands = hands
        self.keeper = self.enterContext(patch.object(ha, "KEEPER", SimpleNamespace(broken=False, breaks=0, busy=False, doubt=Mock())))
        self.enterContext(patch.object(module, "time", SimpleNamespace(monotonic=lambda: world.time, sleep=world.sleep, time=time.time)))
        self.enterContext(patch.object(module.KiboRouteTask, "_keep_forward", lambda task: None))
        self.enterContext(patch("src.kibo.map_service.MapService", Mock()))
        self.enterContext(patch.object(module, "HELPER_LOOK_S", 0))
        task = self.task = module.KiboRouteTask.__new__(module.KiboRouteTask)
        task.config = {"前进键": "w", "从第几段开始": 1, "我已了解键鼠模拟的封号风险": True}
        task.log_info, task.info_set, task._restore_game, task._refresh_guard = Mock(), Mock(), Mock(), Mock()
        task._executor = SimpleNamespace(check_enabled=Mock())
        task._child, task._pressed, task._holding, task._skipped, task._refresh_paused = hands, set(), False, [], 0.
        task._breaks_seen = 0                            # 开跑时记下的（_start_child）
        self.reached, self.fault = [], lambda: None

        def state():
            task._require_front()
            self.fault()
            return world.state()
        task._state = state
        self.nav = Navigator(state, Mock(), lambda on: task._hold_forward(on), self.fail, world.sleep, task._nav_clock, Mock())
        self.route = Route("测试", "模拟", [Waypoint(0, -y) for y in (60, 120, 180, 240)])

    def once(self, do, at=20.):
        """飞到第 at 秒时出一次事。"""
        left = [do]

        def fault():
            if left and self.world.time >= at:
                left.pop()()
        self.fault = fault

    def walk(self):
        self.task._walk(self.nav, self.route, 1, lambda sample: False, lambda lap, i: self.reached.append(i), False, "测试段")

    def arrived(self):
        """一个点都没落下，停在最后一个点上，没有当成被困。"""
        self.assertEqual(sorted(set(self.reached)), [0, 1, 2, 3])
        self.assertLessEqual(abs(self.world.y + 240), self.route.arrive_m)
        self.assertEqual(self.task._skipped, [])
        self.assertEqual(self.world.recoveries, 0)
        self.task._restore_game.assert_not_called()
        self.assertFalse(self.world.holding)

    def test_nothing_wrong_costs_three_reads(self):
        self.walk()
        self.arrived()
        self.assertEqual(self.hands.waits, [])
        self.keeper.doubt.assert_not_called()

    def test_the_input_helper_dies_in_the_middle_of_a_flight(self):
        self.once(self.hands.die)
        self.walk()
        self.arrived()
        (x, y, holding), = self.hands.waits
        self.assertFalse(holding, "等的时候 W 不能还按着")
        self.assertLess(y, -60)
        said = "\n".join(str(one.args[0]) for one in self.task.log_info.call_args_list)
        self.assertIn("停在原地", said)
        self.assertIn("后台桌面的助手断了一下，已经自己接上", said)
        self.assertAlmostEqual(self.task._refresh_paused, 40, delta=1)         # 等的这会儿不算进导航的时钟

    def test_a_press_that_got_no_answer_goes_on_from_the_same_point(self):
        from src.kibo.camera_agent import ChildInputLost

        def lost():
            self.hands.die()
            raise ChildInputLost("输入回执丢失，执行情况未知，禁止重放")
        self.once(lost)
        self.walk()
        self.arrived()
        self.assertEqual(len(self.hands.waits), 1)

    def test_getting_back_on_when_it_fell_off_meanwhile(self):
        def lost():
            self.hands.die()
            self.world.mounted = False
            raise ChildInputLost("断开了")
        from src.kibo.camera_agent import ChildInputLost
        self.once(lost)
        with patch.object(self.module.KiboRouteTask, "_mount_up", side_effect=lambda task: setattr(self.world, "mounted", True), autospec=True) as up:
            self.walk()
        up.assert_called_once()
        self.arrived()

    def test_only_the_picture_helper_breaks(self):
        """键还松得开：先松键，再等。飞了几秒以后，游戏自己在往前走，要再点一下 W 才停。"""
        self.once(lambda: setattr(self.keeper, "broken", True))
        self.walk()
        self.arrived()
        at = self.hands.sent.index(("release_all", None))
        self.assertEqual(self.hands.sent[at + 1], ("tap", "w"))
        self.assertFalse(self.hands.waits[0][2])

    def test_a_picture_that_cannot_be_read_is_asked_about_first(self):
        from ok.task.exceptions import CaptureException

        def blind():
            self.keeper.doubt.side_effect = lambda *args, **kwargs: setattr(self.keeper, "broken", True)
            raise CaptureException("取不到画面")
        self.once(blind)
        self.walk()
        self.arrived()

    def test_a_break_that_was_mended_before_anyone_looked_still_counts(self):
        """主线程卡在取画面那里十几秒，出来时助手已经接好了：人停没停、在哪，照样要重新看。"""
        from ok.task.exceptions import CaptureException

        def blind():
            self.keeper.breaks += 1
            raise CaptureException("取不到画面")
        self.once(blind)
        self.walk()
        self.arrived()
        self.assertEqual(len(self.hands.waits), 1)

    def test_height_is_not_trusted_when_space_was_down(self):
        book = Mock()
        self.task._debug = SimpleNamespace(nav=SimpleNamespace(owner_alt=book))
        for cut, lost in ((("w",), 0), (("w", "space"), 1)):
            with self.subTest(cut=cut):
                book.reset_mock()
                self.hands.die(cut)
                self.assertTrue(self.task._helpers_back())
                self.assertEqual(book.lose.call_count, lost)
                self.assertEqual(self.hands.cut, set())

    def full(self, *faults):
        """整图两段；faults 是每次跑一段时出的事。返回跑过哪几段。"""
        ran, faults = [], list(faults)

        def segment(region, k, total, path):
            ran.append(k)
            if faults and (fault := faults.pop(0)):
                fault()
        self.task._full_segments = lambda region: [Path("1"), Path("2")]
        self.task._transfer_failures = 0
        self.assertTrue(self.task._run_full(["fls"], segment, Mock(apply=Mock(return_value=False))))
        return ran

    def test_a_segment_that_failed_because_of_it_is_flown_again(self):
        def fail():
            self.hands.die()
            raise RuntimeError("起点传送失败")
        self.assertEqual(self.full(fail), [1, 1, 2])
        self.assertEqual(self.task._skipped, [])

    def test_a_break_already_waited_for_inside_the_segment(self):
        def fail():
            self.hands.die()
            self.task._require_front()
            raise RuntimeError("落地后认不出位置")
        self.assertEqual(self.full(fail), [1, 1, 2])
        self.assertEqual(self.task._skipped, [])

    def test_a_segment_that_failed_by_itself_is_skipped_as_before(self):
        def fail():
            raise RuntimeError("起点传送失败")
        with patch.object(self.module.KiboRouteTask, "_recover_game", return_value=False):
            self.assertEqual(self.full(fail), [1, 2])
        self.assertEqual(len(self.task._skipped), 1)

    def test_when_it_does_not_come_back_the_run_ends_there_and_says_where(self):
        """2026-12-20 22:41 那趟：后台桌面停了，后面两段 132 个点一个一个地跳了过去。"""
        from src.kibo import plain_words
        self.task._run_summary = SimpleNamespace(check=Mock(), maps={"fls": SimpleNamespace(segments={
            "霏露斯 第 1/12 段": "到段尾", "霏露斯 第 2/12 段": "未到段尾"})})
        for text in (ha.DESK_GONE, ha.FAILED, ha.REFUSED_BY_USER, ha.TOO_LONG):
            with self.subTest(text=text):
                self.hands.answer, ran = ha.HelperGone(text), []

                def segment(region, k, total, path):
                    ran.append(k)
                    self.hands.die()
                    self.task._require_front()
                self.task._full_segments = lambda region: [Path("1"), Path("2"), Path("3")]
                with self.assertRaises(self.module.LaunchPaused) as stopped:
                    self.task._run_full(["fls"], segment, Mock(apply=Mock(return_value=False)))
                self.assertEqual(ran, [1])
                said = str(stopped.exception)
                self.assertIn(text, said)
                self.assertIn("第 2/12 段", said)
                self.assertEqual(plain_words.classify(said), "desk", "首页要给「重新打开后台桌面」那张卡片")
                self.assertEqual(plain_words.plain(said), said, "这句话不能被换成别的")
        self.assertEqual(self.task._skipped, [])

    def test_stopping_the_run_while_it_waits(self):
        from ok.task.exceptions import TaskDisabledException
        self.hands.die()
        self.task.executor.check_enabled.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            self.task._require_front()
        self.assertFalse(self.task._mending)

    def test_clients_that_know_nothing_of_this_are_left_alone(self):
        for child in (None, Mock(), SimpleNamespace(call=Mock())):
            self.task._child = child
            self.assertFalse(self.task._helpers_back())

    def test_a_point_flown_again_after_the_run(self):
        """跑完以后单独去的一处，没飞到是用返回值说的。"""
        answers = [(False, "断开了"), (True, "已到达")]

        def fly():
            if len(answers) == 2:
                self.hands.die()
            return answers.pop(0)
        self.assertEqual(self.task._through_break(fly, lambda done: done[0]), (True, "已到达"))
        answers[:] = [(False, "附近群落补飞受阻，跳过")]
        self.world.sleep(300)
        self.assertEqual(self.task._through_break(fly, lambda done: done[0]), (False, "附近群落补飞受阻，跳过"))


class ChannelTests(unittest.TestCase):
    """AI 通道开着的时候输入助手断了：等它接上，通道接着开着（AIControlTask._serve_channel）。"""

    def setUp(self):
        from src.kibo import camera_agent
        from src.tasks import AIControlTask as module
        self.module, self.lost = module, camera_agent.ChildInputLost
        task = self.task = module.AIControlTask.__new__(module.AIControlTask)
        task.config = {module.RISK: True, module.IDLE: 30, module.DIR: "x", module.PAID: False, module.AUTO: False}
        task._enabled, task.log_info, task.ai_open, task.ai_close = True, Mock(), Mock(), Mock()
        task.held, task._ai_last, task.errand = {"w"}, time.monotonic(), None
        self.owner = self.enterContext(patch.object(module.AIControlTask, "_check_owner"))
        self.enterContext(patch.object(module.AIControlTask, "exit_is_set", return_value=False, create=True))
        self.enterContext(patch.object(module.AIControlTask, "_yield_control", return_value=False))
        self.enterContext(patch.object(module.AIControlTask, "enabled", True))
        self.enterContext(patch("src.kibo.map_service.uses_child_session", return_value=True))
        self.client = Mock(lost=False, ensure=Mock(return_value={"session": SESSION}))
        self.client.regain.side_effect = lambda check: (check(), setattr(self.client, "lost", False))
        self.enterContext(patch.object(camera_agent, "ChildInputClient", return_value=self.client))

    def serve(self, *turns):
        """一轮一轮地收命令：turns 是每一轮里出的事，做完就关。"""
        turns = [*turns, lambda: "stop"]
        self.task.ai_serve = Mock(side_effect=lambda: turns.pop(0)())
        self.task._serve_channel()

    def said(self):
        return "\n".join(str(one.args[0]) for one in self.task.log_info.call_args_list)

    def test_it_stays_open(self):
        def breaks():
            self.client.lost = True
            return "key"
        self.serve(breaks, lambda: "key")
        self.client.regain.assert_called_once()
        self.assertEqual(self.task.ai_serve.call_count, 3)
        self.assertEqual(self.task.held, set(), "断的时候都松掉了")
        self.assertIn("已经自己接上", self.said())

    def test_the_hello_that_keeps_a_key_down_finds_it(self):
        def call(cmd):
            if cmd == "ping" and not self.client.regain.called:
                self.client.lost = True
                raise self.lost("断开了")
        self.client.call.side_effect = call
        self.serve(lambda: "key", lambda: "key")
        self.client.regain.assert_called_once()
        self.assertEqual(self.task.ai_serve.call_count, 3)

    def test_it_says_why_when_it_does_not_come_back(self):
        self.client.regain.side_effect = ha.HelperGone(ha.FAILED)
        self.serve(lambda: setattr(self.client, "lost", True))
        self.assertEqual(self.task.ai_serve.call_count, 1)
        self.assertIn("再试一次", self.said())
        self.task.ai_close.assert_called_once()

    def test_the_user_may_close_it_while_it_waits(self):
        self.owner.side_effect = ValueError("任务已停止")

        def closed(check):
            with patch.object(self.module.AIControlTask, "enabled", False):
                check()
        self.client.regain.side_effect = closed
        self.serve(lambda: setattr(self.client, "lost", True), lambda: setattr(self.client, "lost", False))
        self.assertNotIn("助手断开了", self.said())

    def test_a_piece_of_work_stops_with_words_people_understand(self):
        from src.kibo.channel.work import Halted
        hands = self.module._Hands.__new__(self.module._Hands)
        hands.task, hands.errand = Mock(_execute=Mock(side_effect=self.lost("输入回执丢失，执行情况未知，禁止重放")), _stopped_by=None), Mock(halt=False)
        with self.assertRaisesRegex(Halted, "助手断了一下.*再点一次"):
            hands._do("click", x=1, y=1)


class RelaunchTests(unittest.TestCase):
    """真的去起的那一段：起助手都走框架自己的办法，这里只看交给它的是什么。"""

    def setUp(self):
        self.enterContext(patch.object(host, "settings", return_value={"elevate": True}))
        self.launch = self.enterContext(patch.object(launcher, "launch_agent_in_session", return_value=(True, "好")))
        self.asked = self.enterContext(patch.object(ha, "_as_admin", return_value=(True, "好")))
        self.elevated = self.enterContext(patch.object(win_api, "is_elevated", return_value=False))
        self.body = SimpleNamespace(pid=41, create_time=lambda: 5.25, kill=Mock(), wait=Mock())

    def test_nothing_left_behind(self):
        self.assertEqual(ha.relaunch("X:/a", 7, None), (True, "好"))
        self.launch.assert_called_once_with(7, "X:/a", elevate=True)
        self.asked.assert_not_called()

    def test_a_body_we_may_end_is_ended_first(self):
        self.launch.side_effect = lambda *args, **kwargs: (self.body.kill.assert_called_once_with(), (True, "好"))[1]
        self.assertTrue(ha.relaunch("X:/a", 7, self.body)[0])
        self.asked.assert_not_called()

    def test_a_body_that_went_away_by_itself(self):
        self.body.kill.side_effect = psutil.NoSuchProcess(41)
        self.assertTrue(ha.relaunch("X:/a", 7, self.body)[0])
        self.launch.assert_called_once()

    def test_without_the_right_both_things_go_into_one_question(self):
        """助手是管理员身份，软件不是。收尸和重新起放在同一次提权里，别的电脑上只弹一次询问。"""
        self.body.kill.side_effect = psutil.AccessDenied(41)
        self.assertTrue(ha.relaunch("X:/a b", 7, self.body)[0])
        self.launch.assert_not_called()
        command, folder = self.asked.call_args.args
        self.assertEqual(folder, "X:/a b")
        self.assertEqual(command[1:6], [ha.__file__, "--bury", "41", "5.25", "--"])
        self.assertEqual(command[6:], [host.agent_script(), "--launch-helper", "7", "--project", "X:/a b"])

    def test_already_admin_and_still_cannot_end_it(self):
        self.body.kill.side_effect = psutil.AccessDenied(41)
        self.elevated.return_value = True
        self.assertFalse(ha.relaunch("X:/a", 7, self.body)[0])
        self.asked.assert_not_called()


class BuryTests(unittest.TestCase):
    """直接当脚本跑的那两件小事。拿自己起的一个小进程试。"""

    def setUp(self):
        self.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=0x08000000)
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.kill)
        self.born = psutil.Process(self.proc.pid).create_time()

    def test_only_that_very_process_is_ended_and_then_the_rest_runs(self):
        with patch.object(ha.subprocess, "call", return_value=3) as then:
            self.assertEqual(ha.main(["--bury", str(self.proc.pid), str(self.born - 9), "--", "后面的", "命令"]), 3)
            self.assertIsNone(self.proc.poll(), "号码对、时间不对，是别的程序，不能动")
            self.assertEqual(ha.main(["--bury", str(self.proc.pid), str(self.born), "--", "后面的", "命令"]), 3)
            self.proc.wait(5)
        self.assertEqual(then.call_args.args[0], [sys.executable, "后面的", "命令"])

    def test_nothing_is_started_when_nothing_follows(self):
        """清掉崩了的输入助手，后面不接命令：不带参数起一个 python 会一直停在那里。"""
        with patch.object(ha.subprocess, "call") as then:
            self.assertEqual(ha.main(["--bury", str(self.proc.pid), str(self.born), "--"]), 0)
        then.assert_not_called()
        self.proc.wait(5)

    def test_the_error_box_goes_with_it(self):
        """Windows 的报错程序会弹一个框，挡在游戏前面。它自己起的别的程序（启动器、输入助手）不能动。"""
        box, launcher_exe = (SimpleNamespace(name=lambda name=name: name, kill=Mock()) for name in ("WerFault.exe", "launcher.exe"))
        fake = SimpleNamespace(create_time=lambda: 5., name=lambda: "pythonw.exe", children=lambda: [box, launcher_exe], kill=Mock(), wait=Mock())
        with patch.object(ha.psutil, "Process", return_value=fake), patch.object(ha.subprocess, "call", return_value=0):
            ha.main(["--bury", "9", "5.0", "--", "后面的"])
        box.kill.assert_called_once_with()
        fake.kill.assert_called_once_with()
        launcher_exe.kill.assert_not_called()

    def test_a_program_that_is_not_python_is_never_ended(self):
        fake = SimpleNamespace(create_time=lambda: 5., name=lambda: "AzurPromilia.exe", kill=Mock())
        with patch.object(ha.psutil, "Process", return_value=fake), patch.object(ha.subprocess, "call", return_value=0):
            ha.main(["--bury", "9", "5.0", "--", "后面的"])
        fake.kill.assert_not_called()

    def test_raise_calls_the_same_thing_the_input_helper_does(self):
        from src.kibo import camera_agent
        with patch.object(camera_agent, "raise_priority", return_value=2) as lift:
            self.assertEqual(ha.main(["--raise"]), 0)
        lift.assert_called_once_with()

    def test_it_really_starts_as_a_script(self):
        """换一个目录、不带项目路径也起得来：在后台桌面里就是这样被叫起来的。"""
        done = subprocess.run([sys.executable, ha.__file__, "--bury", str(self.proc.pid), str(self.born), "--",
                               "-c", "raise SystemExit(4)"], cwd=os.environ["SYSTEMROOT"], creationflags=0x08000000, timeout=30)
        self.assertEqual(done.returncode, 4)
        self.proc.wait(5)


if __name__ == "__main__":
    unittest.main()
