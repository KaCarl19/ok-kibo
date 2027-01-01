"""帮助页的五块：引导和第一次用是同一份话；照毛病找办法，和「要你帮忙」共用的那几个一个字不差；打包默认不带截图、不带口令，打出来是一张真图片，记录接在后面，打好了写清怎么发。"""
import os
from pathlib import Path
import shutil
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from tests.test_set_panel import EveryPanel as SettingPanels, Panels, texts_in

load_tests = env.own_process(__name__)


class HelpPanels(Panels):
    def setUp(self):
        super().setUp()
        from src.ui.panels import p_help
        self.h = p_help
        self.task.config.update({"前进键": "w", "切人键": "1,2,3"})
        self.window._kibo_state = env.NS(facts=env.NS(where="back", setup=frozenset({"where", "game"}), risk=False))
        self.window.diagnosis_page = object()


class GuideTests(HelpPanels):
    def test_shows_what_is_done(self):
        body = self.show("guide")
        self.assertEqual([True, True, False], [mark.done for mark in body.marks])
        self.assertIn("没做", texts_in(body))
        self.window._kibo_state.facts.risk = True
        self.beat()
        self.assertEqual([True] * 3, [mark.done for mark in body.marks])
        self.assertNotIn("没做", texts_in(body))

    def test_before_the_state_is_ready(self):
        self.window._kibo_state = None
        body = self.show("guide")
        self.assertIn("选在哪里跑", texts_in(body))

    def test_read_again_is_the_same_words_as_the_first_time(self):
        """只是再看一遍，不动已经选好的、打过的勾。"""
        from src.ui.texts import t
        from src.ui.ui_state import to_set
        body = self.show("guide")
        before = dict(self.task.config), dict(self.window._kibo_mode.prefs.data)
        body.again.clicked.emit()
        env.pump()
        seen = []
        for _ in range(5):
            seen.append(" ".join(texts_in(body)))
            body.next.clicked.emit()
            env.pump()
        for words, keys in zip(seen, (("first.where_title", "first.where_back_note", "first.where_desk_note"),
                                      ("first.game_where", "first.game_ride_note", "first.game_more", "first.game_two", "first.game_points"),
                                      ("first.risk_text", "first.risk_full"),
                                      ("help.guide_run", "start.then_back_1", "start.then_rates", "start.then_back_stop", "start.then_back_done"),
                                      ("help.guide_done", "trouble.where.1", "trouble.where.3", "trouble.none.2")), strict=True):
            for key in keys:
                self.assertIn(t(key, key="F9"), words)
        for line in to_set():
            self.assertIn(line, seen[1])
        self.assertTrue(body.again.isVisible(), "看完回到开头")
        self.assertEqual(before, (dict(self.task.config), dict(self.window._kibo_mode.prefs.data)))

    def test_running_page_says_which_desktop_and_which_key(self):
        from src.ui.texts import t
        body = self.show("guide")
        self.env.devices.capture = "WGC"
        body.open_at("run")
        env.pump()
        self.assertEqual([t("help.guide_run"), *(t(f"start.then_{one}", key="F9") + "；暂停按 F10" * (one == "desk_stop") for one in ("desk_1", "desk_2", "rates", "desk_stop", "desk_done"))], texts_in(body)[:6])
        self.basic()["Start/Stop"] = "None"
        body.open_at("run")
        env.pump()
        self.assertNotIn("想停就按", " ".join(texts_in(body)), "没定停止键的，不叫他按")
        self.env.devices.capture = "ChildSession"
        body.open_at("run")
        env.pump()
        self.assertIn(t("start.then_back_nokey") + "；暂停按 F10", texts_in(body))

    def test_list_again(self):
        body = self.show("guide")
        body.list.clicked.emit()
        self.assertEqual("guide_on", self.shell.do.call_args.args[0].do)

    def test_step_back(self):
        body = self.show("guide")
        body.again.clicked.emit()
        body.next.clicked.emit()
        body.back.clicked.emit()
        env.pump()
        self.assertIn("想让软件在哪里跑？", texts_in(body))
        body.back.clicked.emit()
        env.pump()
        self.assertTrue(body.again.isVisible())


class TroubleTests(HelpPanels):
    def setUp(self):
        super().setUp()
        self.box = Path.cwd() / "pack"
        shutil.rmtree(self.box, ignore_errors=True)
        logs, shots, self.down = self.box / "logs", self.box / "screenshots", self.box / "down"
        for folder in (logs / "deep", shots, self.down):
            folder.mkdir(parents=True)
        (logs / "ok-script.log").write_text("跑图记录\n发送失败 https://api.telegram.org/botABCDEF123/sendMessage\n", "utf-8")
        (logs / "deep" / "agent.log").write_text("助手\n", "utf-8")
        (shots / "看得到名字.png").write_bytes(b"\x89PNG fake")
        env.LAYOUT.write_text('{"version": 1}', "utf-8")
        from ok.ui.qt.shell import diagnostics
        self.shown = []
        self.enterContext(patch.object(diagnostics, "_export_sources", lambda: ([(logs, "logs")], [(shots, "screenshots")])))
        self.enterContext(patch.object(self.h, "reveal_in_explorer", self.shown.append))
        self.enterContext(patch.object(self.h, "get_downloads_folder", lambda: str(self.down)))
        self.env.global_config.get_config("Notification")["Telegram Bot Token"] = "botABCDEF123"

    def wait(self, body):
        for _ in range(200):
            env.pump(0.02)
            if not body.busy:
                return
        self.fail("打包一直没完")

    def inside(self):
        path, = self.down.iterdir()
        self.assertRegex(path.name, r"^ok-kibo-log-\d{8}-\d{6}\.png$")
        self.assertEqual([path], self.shown, "打好了自己打开文件夹")
        with zipfile.ZipFile(path) as pack:
            return {name: pack.read(name) for name in pack.namelist()}

    def test_asks_first_and_leaves_the_pictures_out_by_default(self):
        body = self.show("trouble")
        body.pack.clicked.emit()
        env.pump()
        self.assertEqual([], list(self.down.iterdir()))
        self.assertIn("带上游戏截图吗？", texts_in(body))
        self.assertIn("UID", " ".join(texts_in(body)), "要写明截图里看得到什么")
        self.assertIs(body.without, self.window.focusWidget())
        body.without.clicked.emit()
        self.wait(body)
        files = self.inside()
        self.assertFalse([name for name in files if name.endswith(".png")])
        self.assertTrue({"logs/ok-script.log", "logs/deep/agent.log", "界面/kibo_layout.json"} <= set(files))
        self.assertIn("打好了，是一张图片，放在「下载」文件夹里，已经替你打开。", texts_in(body))
        self.assertTrue(body.sent_card.isVisible())
        self.assertFalse(body.sent_card.less.isVisible(), "没少带东西，不多说")

    def test_it_is_a_real_picture_with_everything_behind_it(self):
        """QQ 不加好友发不了别的文件，只发得了图。坏图它不收，所以真能打开；记录接在图后面，一样不少，一个字不差。"""
        import cv2
        import numpy as np
        from PySide6.QtGui import QImage
        raw = os.urandom(5000)
        (self.box / "logs" / "raw.bin").write_bytes(raw)
        shot = (self.box / "screenshots" / "看得到名字.png").read_bytes()
        done = self.h.pack(True)
        self.assertEqual("", done.less)
        picture = QImage(str(done.path))
        self.assertEqual((1080, 720), (picture.width(), picture.height()))
        seen = cv2.imdecode(np.fromfile(done.path, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual((720, 1080, 3), seen.shape)
        self.assertGreater(seen.std(), 10, "上面有字，不是一张白纸")
        self.assertLess(len(self.h.cover(self.h.datetime.now(self.h.BEIJING))), 150_000)
        files = self.inside()
        self.assertEqual({"logs/ok-script.log", "logs/deep/agent.log", "logs/raw.bin", "界面/kibo_layout.json", "screenshots/看得到名字.png", "export_info.txt"}, set(files))
        self.assertEqual((raw, shot), (files["logs/raw.bin"], files["screenshots/看得到名字.png"]))
        with zipfile.ZipFile(done.path) as pack:
            self.assertIsNone(pack.testzip())

    def test_too_big_to_send_leaves_pictures_out_first(self):
        """太大的发不出去：先少带截图，记录一样不少；记录自己就太大的，只留最近的。都照实说。"""
        for i in range(5):
            (self.box / "screenshots" / f"{i}.png").write_bytes(os.urandom(100_000))
        with patch.object(self.h, "SEND_MOST", 400_000):
            body = self.show("trouble")
            body._go(True)
            self.wait(body)
            path, = self.down.iterdir()
            self.assertLessEqual(path.stat().st_size, 400_000)
            files = self.inside()
            kept = [name for name in files if name.startswith("screenshots/")]
            self.assertTrue({"logs/ok-script.log", "logs/deep/agent.log"} <= set(files))
            self.assertTrue(0 < len(kept) < 6)
            self.assertIn(f"截图少带了 {6 - len(kept)} 张", body.sent_card.less.text())
            self.assertTrue(body.sent_card.less.isVisible())
            self.assertNotIn("记录太多", body.sent_card.less.text())
            path.unlink()
            lines = "".join(f"{i} {os.urandom(40).hex()}\n" for i in range(12_000))
            (self.box / "logs" / "ok-script.log").write_text(lines, "utf-8")
            self.shown.clear()
            body._go(True)
            self.wait(body)
            path, = self.down.iterdir()
            self.assertLessEqual(path.stat().st_size, 400_000)
            log = self.inside()["logs/ok-script.log"].decode("utf-8")
            self.assertTrue(log.endswith(lines[-80:].replace("\n", os.linesep)) and len(log) < len(lines))
            self.assertIn("记录太多", body.sent_card.less.text())

    def test_half_a_picture_is_never_left_behind(self):
        with patch.object(self.h.shutil, "copyfileobj", side_effect=OSError("满了")), self.assertRaises(OSError):
            self.h.pack(False)
        self.assertEqual([], list(self.down.iterdir()))

    def test_filled_in_secrets_never_leave(self):
        body = self.show("trouble")
        body.pack.clicked.emit()
        body.without.clicked.emit()
        self.wait(body)
        log = self.inside()["logs/ok-script.log"].decode("utf-8")
        self.assertNotIn("botABCDEF123", log)
        self.assertIn("跑图记录", log)

    def test_your_name_on_this_computer_and_your_number_never_leave(self):
        """不带截图的包里也不能有：电脑用户名在各种写法的路径里，UID 在认出来的字里。别的数字、别的路径一个不动。"""
        gone = ["C:\\Users\\小明\\AppData\\a.lnk", "'C:\\\\Users\\\\小明\\\\Desktop'", "c:/users/小明/Desktop/b", "主目录 C:\\Users\\小明", "C:\\Users\\XIAOMI~1\\AppData\\Local\\Temp",
                "[夏露露村_0.99, UID:12345678901_0.98]", "UID：123456789", "uid 123456", "[UlD:_0.91, 23456789012_0.97]", "[36msUID:34567890123_0.95]", "[Caps_0.99, JID:45678901234_0.96, 56789012345_0.97]"]
        kept = ["D:\\ok-kibo\\logs\\a.log", "UID:123", "guid: 9876543210", "2026-12-24 05:06:07,890 坐标 (1234567, 7654321)", "没有 UID 的一行，用了 1234567 毫秒", "[金币 1234567_0.99]"]
        (self.box / "logs" / "ok-script.log").write_text("\n".join(gone + kept) + "\n", "utf-8")
        for home in ("C:\\Users\\小明", "E:\\小明"):                # 用户文件夹不一定在 Users 底下
            with self.subTest(home), patch.dict(os.environ, USERPROFILE=home):
                (self.box / "logs" / "deep" / "agent.log").write_text(f"{home}\\Desktop {home.replace(chr(92), '/').lower()}/x\n", "utf-8")
                self.h.pack(False)
                files = self.inside()
                log = files["logs/ok-script.log"].decode("utf-8")
                for word in ("12345678901", "123456789", "UID 123456", "uid 123456", "23456789012", "34567890123", "45678901234", "56789012345", "XIAOMI~1"):
                    self.assertNotIn(word, log)
                if home.startswith("C"):
                    self.assertNotIn("小明", log)
                self.assertNotIn("小明", files["logs/deep/agent.log"].decode("utf-8"))
                self.assertIn("%USERPROFILE%\\AppData\\a.lnk", log, "是哪个文件还看得出来")
                for line in kept:
                    self.assertIn(line, log)
                next(self.down.iterdir()).unlink()
                self.shown.clear()

    def test_what_the_hunt_saw_goes_along(self):
        """12-30 玩家打包来的只有日志：说找到了特殊奇波、过去一看没有，认错了什么查不出来。反复打奇波最近三趟的记录、「像特殊奇波」的那几小块画面都带上，不带截图的也带；
        UID、用户名照样抹掉，整张的画面、一天以前的不带。"""
        runs, now = Path("user_data") / "runs", time.time()
        self.addCleanup(shutil.rmtree, runs, True)
        for n in range(5):
            frames = runs / f"2030010{n}_120000" / "frames"
            frames.mkdir(parents=True)
            for name, data in (("hunt_像特殊奇波_01_头上.png", b"clip%d" % n), ("hunt_像特殊奇波_02_小地图.png", b"ring%d" % n), ("hunt_000001.jpg", b"whole"), ("hunt_没打_01_名字.png", b"other")):
                (frames / name).write_bytes(data)
            (frames.parent / "hunt.jsonl").write_text('{"t": 1, "special": "像有", "by": "SPECIAL", "score": 0.44, "red": 37}\n[UID:12345678901_0.98] C:\\Users\\小明\\a\n', "utf-8")
            for path in (frames.parent / "hunt.jsonl", *frames.iterdir()):
                os.utime(path, (now - 100 * n - 90_000 * (n == 1),) * 2)
        self.h.pack(False)
        files = self.inside()
        self.assertEqual({f"群落循环/2030010{n}_120000/hunt.jsonl" for n in (0, 2, 3)}, {name for name in files if name.endswith("hunt.jsonl")}, "最近三趟")
        text = files["群落循环/20300100_120000/hunt.jsonl"].decode("utf-8")
        self.assertIn('"score": 0.44, "red": 37', text)
        for word in ("12345678901", "小明"):
            self.assertNotIn(word, text)
        clips = {name: data for name, data in files.items() if name.endswith(".png")}
        self.assertEqual({f"群落循环/2030010{n}_120000/hunt_像特殊奇波_{what}.png" for n in (0, 2, 3, 4) for what in ("01_头上", "02_小地图")}, set(clips), "昨天以前的不带")
        self.assertEqual(b"clip3", clips["群落循环/20300103_120000/hunt_像特殊奇波_01_头上.png"])
        self.assertFalse([name for name in files if name.endswith(".jpg")])
        with patch.object(self.h, "CLIPS", 3), patch.object(self.h, "HUNTS", 1):
            next(self.down.iterdir()).unlink()
            self.shown.clear()
            self.h.pack(False)
            self.assertEqual((1, 3), tuple(sum(name.startswith("群落循环/") and name.endswith(end) for name in self.inside()) for end in (".jsonl", ".png")))

    def test_pictures_only_when_asked(self):
        body = self.show("trouble")
        body.pack.clicked.emit()
        body.with_shots.clicked.emit()
        self.wait(body)
        self.assertIn("screenshots/看得到名字.png", self.inside())

    def test_can_change_your_mind(self):
        body = self.show("trouble")
        body.pack.clicked.emit()
        body.never.clicked.emit()
        env.pump()
        self.assertEqual([], list(self.down.iterdir()))
        self.assertTrue(body.pack.isVisible())

    def test_works_off_the_interface_thread_and_says_when_it_fails(self):
        from ok.util import log_export
        body, threads = self.show("trouble"), []

        def fail(*_args, **_kwargs):
            threads.append(threading.current_thread())
            raise OSError("满了")
        with patch.object(self.h, "build_log_archive", fail):
            body.pack.clicked.emit()
            body.without.clicked.emit()
            self.assertIn("正在打包，打好了会自己打开文件夹。", texts_in(body))
            self.wait(body)
        self.assertIsNot(threading.main_thread(), threads[0])
        self.assertIn("没打成。看看硬盘满没满，再试一次。", texts_in(body))
        self.assertEqual([], self.shown)
        self.assertTrue(callable(log_export.build_log_archive))

    def test_every_trouble_has_steps(self):
        """分四组。每个毛病两三步，没有空的；和「要你帮忙」共用的那几个，字一样。登录那两条要写的情况多，步数不限。"""
        from src.ui.texts import t
        body, groups = self.show("trouble"), []
        for one in self.h.TROUBLES:
            groups += [one.group] * (one.group not in groups[-1:])
            with self.subTest(one.id):
                self.flick(body.heads[one.id], True)
                shown, steps = " ".join(texts_in(body)), body.steps[one.id]
                self.assertIn(len(steps), (2, 3) if one.id not in ("pass", "login") else (4, 9))
                for key, line in steps:
                    self.assertTrue(line.text().strip() and line.isVisible())
                    self.assertIn(t(key, go=t("state.help.go_back"), key="F9", pause="F10").replace("下面的大按钮", "首页的大按钮"), shown)
                self.assertNotIn("下面的大按钮", shown, "这一页下面没有大按钮")
                self.assertNotIn("{", shown)
                self.assertEqual(one.go is not None, one.id in body.doors)
                if one.go is not None:
                    self.shell.do.reset_mock()
                    body.doors[one.id].clicked.emit()
                    self.assertEqual((one.go.do, one.go.arg), (self.shell.do.call_args.args[0].do, self.shell.do.call_args.args[0].arg))
        self.assertEqual(["start", "run", "after", "soft"], groups)
        self.assertEqual({"lost": "case.lost", "stuck": "case.stuck", "hungry": "case.hungry", "pad": "help.pad", "over": "help.over", "share": "help.share"},
                         {one.id: one.words for one in self.h.TROUBLES if not one.words.startswith("trouble.")})
        self.env.devices.capture = "WGC"                           # 用自己的桌面跑，去的地方不一样
        self.flick(body.heads["hungry"], True)
        self.assertIn(t("state.help.go_desk"), texts_in(body))

    def test_cannot_sign_in(self):
        """后台桌面登录不进去：没密码、说不对、忘了、用 PIN 或者微软账号、登录失败、一直停着，每一种都写着怎么办。没试过的写「多半」，都不行还有退路。"""
        body = self.show("trouble")
        self.flick(body.heads["pass"], True)
        shown = " ".join(texts_in(body))
        for word in ("先重启一次电脑", "先不填", "多半", "「忘掉」", "没设过密码", "忘了", "PIN", "指纹", "微软账号", "无密码", "别一直试", "用你现在的桌面"):
            self.assertIn(word, shown)
        self.flick(body.heads["login"], True)
        shown = " ".join(texts_in(body))
        for word in ("2055", "3079", "3335", "516、264、1796、2308", "3847、4615", "2823、3591", "一直停着", "都不行", "services.msc", "Remote Desktop Services", "等十几分钟", "先重启一次电脑"):
            self.assertIn(word, shown)
        self.assertIn("「忘掉」", shown, "一次只开一条，在哪忘掉这里也要写")
        wrong, locked = (body.steps["login"][i][1].text() for i in (0, 2))
        for text in (wrong, locked):                               # 存着的密码不忘掉，点「启动」又是拿它去登，不会再问
            self.assertIn("先让软件忘掉存着的", text)
        for one in ("pass", "login"):
            self.assertEqual("see_desk", next(each for each in self.h.TROUBLES if each.id == one).go.do)

    def test_it_may_have_been_the_pause_key(self):
        from src.ui import hotkeys
        body = self.show("trouble")
        self.flick(body.heads["paused"], True)
        self.assertIn("碰到了暂停键，再按一下 F10 就接着跑", " ".join(texts_in(body)))
        hotkeys.book().put(self.basic(), "pause", "")
        self.flick(body.heads["paused"], True)
        shown = " ".join(texts_in(body))
        self.assertIn("写着「暂停了」的，点「接着跑」", shown)
        self.assertNotIn("暂停键", shown)

    def test_stop_key_not_set(self):
        body = self.show("trouble")
        self.flick(body.heads["stop"], True)
        self.assertIn("现在是 F9", " ".join(texts_in(body)))
        self.basic()["Start/Stop"] = "None"
        self.flick(body.heads["stop"], True)
        shown = " ".join(texts_in(body))
        self.assertIn("还没定停止键", shown)
        self.assertNotIn("现在是", shown)

    def test_what_is_sent_along(self):
        """拼出来那段话：版本、在哪里跑、首页的标题、几点。没有号、名字、位置、路径、英文报错。"""
        from src.ui.ui_state import view
        from tests.test_ui_state import facts, over
        bad = over("help:other", ending_text="list index out of range C:\\Users\\小明", reason="PermissionError", maps=("xysg",), seg=3)
        words = self.h.report(bad, view(bad), "v1.1.2")
        self.assertRegex(words, r"^ok-kibo v1\.1\.2，(在后台跑|用我现在的桌面)。\d\d:\d\d 首页写着：停下来了，要你帮个忙：.+。我刚才点了：$")
        for leak in ("list index", "Users", "小明", "Permission", "新芽山谷", "第 3 段"):
            self.assertNotIn(leak, words)
        lost = over("help:lost", where="desk")
        self.assertIn("用我现在的桌面。", self.h.report(lost, view(lost), "v1.1.2"))
        self.assertIn("认不出你在哪", self.h.report(lost, view(lost), "v1.1.2"))
        self.assertIn("出了什么事：", self.h.report(facts(), view(facts()), "v1.1.2"))
        self.assertIn("还没选在哪里跑", self.h.report(None, None, ""))

    def test_the_card_after_packing(self):
        """三步怎么发，都点得动。主人还没答应写群号以前，先叫他打开说明书。"""
        from PySide6.QtGui import QGuiApplication
        body = self.show("trouble")
        self.assertFalse(body.sent_card.isVisible())
        body._go(False)
        self.wait(body)
        env.pump()
        card = body.sent_card
        path, = self.down.glob("*.png")
        self.assertEqual("打好了，还没发出去", texts_in(card)[0])
        self.assertIn("「原图」", card.steps.lines[1].text())
        self.assertIn("别截图", card.steps.lines[1].text())
        self.assertIn("出了问题怎么说", card.steps.lines[0].text())
        self.assertNotIn("QQ", " ".join(texts_in(card)))
        card.find.clicked.emit()
        self.assertEqual("see_readme", self.shell.do.call_args.args[0].do)
        card.copy.clicked.emit()
        self.assertEqual(card.words.text(), QGuiApplication.clipboard().text())
        self.assertIn("复制好了", self.said)
        self.shown.clear()
        card.open.clicked.emit()
        self.assertEqual([path], self.shown)
        card.ok.clicked.emit()
        self.assertFalse(card.isVisible(), "发完了收得起来")
        body.sent(self.h.Packed(path), "上一回的")
        with patch.object(self.h, "pack", side_effect=OSError("满了")):
            body._go(False)
            self.wait(body)
        self.assertFalse(card.isVisible(), "这一回没打成，不留着上一回的")
        with patch.object(self.h, "GROUP", "123456"), patch.object(self.h, "AUTHOR", "某某"):
            card = self.show("trouble").sent_card
            self.assertEqual("加 QQ 群 123456，在群成员里找作者「某某」", card.steps.lines[0].text())
            card.find.clicked.emit()
            self.assertEqual("123456", QGuiApplication.clipboard().text())

    def test_moving_by_itself_is_about_the_pad(self):
        """「后台的角色自己乱动」：三步写全，先断开手柄，还不行再打包。点的按钮这一页上真有。"""
        from src.ui.texts import t
        body = self.show("trouble")
        self.assertEqual("后台的角色自己乱动", body.heads["pad"].text())
        self.flick(body.heads["pad"], True)
        env.pump()
        one, two, three = (step.text() for _key, step in body.steps["pad"])
        self.assertIn("断开", one)
        self.assertIn("手柄", one)
        self.assertIn("键盘鼠标", two)
        self.assertIn(f"「{t('help.pack_do')}」", three)
        self.assertEqual(t("help.pack_do"), body.pack.text())

    def test_what_leaves_is_told_here_too(self):
        """会传什么、怎么停、怎么删，和「参加大家的统计」那一块说的一样。没有这件事的那一版，不提它。"""
        from src.kibo import stats_cloud
        from src.ui.texts import t
        body = self.show("trouble")
        self.flick(body.heads["share"], True)
        shown = " ".join(texts_in(body))
        for word in ("默认什么都不传", "一串随机编号", "没有名字、UID、截图", "网络地址", "我同意过的事", t("stats.sent"), t("stats.erase")):
            self.assertIn(word, shown)
        with patch.object(stats_cloud, "ADDRESS", ""):
            body = self.show("trouble")
            self.assertFalse(body.heads["share"].isVisible() or body.heads["share"].card.isVisible())
            self.assertTrue(body.heads["over"].isVisible())

    def test_folder_button_only_in_advanced(self):
        body = self.show("trouble")
        with patch.object(self.h.diagnostics, "open_install_folder") as open_it:
            body.folder.clicked.emit()
        open_it.assert_called_once_with()
        self.window._kibo_mode.choose("simple")
        self.beat()                                                # 换模式时外壳会马上喂一拍
        self.assertFalse(body.folder.isVisible())


class MoreTests(HelpPanels):
    def test_one_row_each(self):
        """九个功能：会不会动鼠标键盘都挂着牌子，按钮只说去哪一页。在进阶里的，简易里写明点了会换。"""
        from src.ui.texts import t
        body = self.show("more")
        self.assertNotIn(t("more.adv"), " ".join(texts_in(body)), "已经在进阶里了")
        self.window._kibo_mode.choose("simple")
        self.beat()
        self.assertEqual(4, sum(t("more.adv") in one for one in texts_in(body)))
        self.assertEqual([1, 3, 3, 2], [texts_in(body).count(t(f"label.{one}")) for one in ("send", "move", "tap", "look")])
        for id, door in body.doors.items():
            door.clicked.emit()
            self.assertEqual(("open_page", id), (self.shell.do.call_args.args[0].do, self.shell.do.call_args.args[0].arg))
            self.assertIn(t(f"more.{id}"), door.accessibleName())
        self.assertEqual("daily", next(iter(body.doors)), "每天都用得着的排头一个")
        said = body.notes["daily"].text()
        for words in ("跑图", "捡宝箱", "捡蛋", "还在试"):
            self.assertIn(words, said)


class KeysTests(HelpPanels):
    def pairs(self, body):
        return [(name.text(), keys.text()) for name, keys in body.rows]

    def test_shows_the_keys_that_are_really_used(self):
        body = self.show("keys")
        self.assertEqual([("往前走、骑上坐骑", "W、长按空格"), ("往上飞、往下飞", "空格、Ctrl"), ("下坐骑、换坐骑", "T、长按 T"),
                          ("换角色", "1、2、3"), ("暂停、接着跑", "F10"), ("停止", "F9")], self.pairs(body))
        self.task.config.update({"前进键": "e", "切人键": "7, 8"})
        self.basic()["Start/Stop"] = "None"
        self.beat()
        self.assertEqual(("往前走、骑上坐骑", "E、长按空格"), self.pairs(body)[0])
        self.assertEqual([("换角色", "7、8"), ("暂停、接着跑", "F10"), ("停止", "还没定")], self.pairs(body)[3:])


class CheckTests(HelpPanels):
    def test_opens_the_pages_that_are_not_in_the_sidebar(self):
        body = self.show("check")
        for button in body.doors.values():
            button.clicked.emit()
        self.assertEqual([("see_page", page) for page in ("tasks", "log", "diagnosis", "childapps")],
                         [(call.args[0].do, call.args[0].arg) for call in self.shell.do.call_args_list])


class EveryPanel(HelpPanels):
    MINE = ("guide", "more", "trouble", "keys", "check")
    assert_fits = SettingPanels.assert_fits
    test_fits_when_narrowest_in_both_modes = SettingPanels.test_fits_when_narrowest_in_both_modes
    test_every_control_has_a_name_for_the_screen_reader = SettingPanels.test_every_control_has_a_name_for_the_screen_reader

    def test_open_answers_still_fit(self):
        from src.ui.texts import t
        body = self.show("trouble", 0, 1500)                       # 高到不用滚：滚动区边上露半句是平常的，量不出切没切字
        for one in self.h.TROUBLES:
            self.flick(body.heads[one.id], True)
            env.pump(0.03)                                         # 在滚动的里面，字折了行要一层一层往外排
            self.assert_fits(self.frame)
        body.sent_card.show_sent(self.h.Packed(Path("x.png"), t("help.less_logs") + t("help.less_shots", n=120)), self.h.report(None, None, "v1.1.2"))
        env.pump(0.03)
        self.assert_fits(self.frame)
        body = self.show("guide")
        body.again.clicked.emit()
        for _ in range(5):
            env.pump(0.03)
            self.frame.resize(300, self.frame.tall(300))
            env.pump(0.03)
            self.assert_fits(self.frame)
            body.next.clicked.emit()

    def test_only_one_answer_is_open(self):
        body = self.show("trouble")
        first, second = (one.id for one in self.h.TROUBLES[:2])
        for case in (first, second):
            self.flick(body.heads[case], True)
        self.assertEqual([False, True], [body.heads[case].isChecked() for case in (first, second)])

    def test_opened_answer_scrolls_into_view(self):
        """最下面的那几个，点开以后那几步要看得见。"""
        body = self.show("trouble", 420, 460)
        self.flick(body.heads["over"], True)
        env.pump(0.02)
        self.assertTrue(body.heads["over"].visibleRegion().boundingRect().height() > 20 and body.heads["over"].card.visibleRegion().boundingRect().height() > 60)


if __name__ == "__main__":
    unittest.main()
