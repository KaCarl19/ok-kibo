"""帮助页的四块：引导和第一次用是同一份话；打包默认不带截图、不带口令、不自己发出去；常见的几件事就是「要你帮忙」里的三步。"""
from pathlib import Path
import shutil
import threading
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
        body = self.show("guide")
        before = dict(self.task.config), dict(self.window._kibo_mode.prefs.data)
        body.again.clicked.emit()
        env.pump()
        seen = []
        for _ in range(3):
            seen.append(" ".join(texts_in(body)))
            body.next.clicked.emit()
            env.pump()
        for words, keys in zip(seen, (("first.where_title", "first.where_back_note", "first.where_desk_note"),
                                      ("first.game_map", "first.game_view", "first.game_snap", "first.game_power", "first.game_two"),
                                      ("first.risk_text", "first.risk_full"))):
            for key in keys:
                self.assertIn(t(key), words)
        self.assertTrue(body.again.isVisible(), "看完回到开头")
        self.assertEqual(before, (dict(self.task.config), dict(self.window._kibo_mode.prefs.data)))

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
        path, = self.down.glob("*.zip")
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
        self.assertIn("打好了，已经打开它在的文件夹。它不会自己发出去，要你发给作者。", texts_in(body))

    def test_filled_in_secrets_never_leave(self):
        body = self.show("trouble")
        body.pack.clicked.emit()
        body.without.clicked.emit()
        self.wait(body)
        log = self.inside()["logs/ok-script.log"].decode("utf-8")
        self.assertNotIn("botABCDEF123", log)
        self.assertIn("跑图记录", log)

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

    def test_common_things_are_the_same_three_steps(self):
        from src.ui.texts import t
        body = self.show("trouble")
        self.assertEqual(["lost", "stuck", "hungry", "desk", "over"], list(self.h.COMMON))
        for case, where in self.h.COMMON.items():
            with self.subTest(case):
                button = body.heads[case]
                self.flick(button, True)
                env.pump()
                shown = " ".join(texts_in(body))
                for n in "123":
                    words = t(f"{where}.{n}", go=t("state.help.go_back"), fix="", who="")
                    self.assertIn(f"{n}. " + words.replace("下面的大按钮", "首页的大按钮"), shown)
                self.assertNotIn("下面的大按钮", shown, "这一页下面没有大按钮")
        self.flick(body.heads["desk"], False)
        env.pump()
        self.assertNotIn(t("case.desk.2"), " ".join(texts_in(body)))
        self.env.devices.capture = "WGC"                           # 用自己的桌面跑，去的地方不一样
        self.flick(body.heads["hungry"], True)
        env.pump()
        self.assertIn("1. " + t("state.help.go_desk"), texts_in(body))

    def test_folder_button_only_in_advanced(self):
        body = self.show("trouble")
        with patch.object(self.h.diagnostics, "open_install_folder") as open_it:
            body.folder.clicked.emit()
        open_it.assert_called_once_with()
        self.window._kibo_mode.choose("simple")
        self.beat()                                                # 换模式时外壳会马上喂一拍
        self.assertFalse(body.folder.isVisible())


class KeysTests(HelpPanels):
    def pairs(self, body):
        return [(name.text(), keys.text()) for name, keys in body.rows]

    def test_shows_the_keys_that_are_really_used(self):
        body = self.show("keys")
        self.assertEqual([("往前走、骑上坐骑", "W、长按空格"), ("往上飞、往下飞", "空格、Ctrl"), ("下坐骑、换坐骑", "T、长按 T"),
                          ("换角色", "1、2、3"), ("停止", "F9")], self.pairs(body))
        self.task.config.update({"前进键": "e", "切人键": "7, 8"})
        self.basic()["Start/Stop"] = "None"
        self.beat()
        self.assertEqual(("往前走、骑上坐骑", "E、长按空格"), self.pairs(body)[0])
        self.assertEqual([("换角色", "7、8"), ("停止", "还没定")], self.pairs(body)[3:])


class CheckTests(HelpPanels):
    def test_opens_the_pages_that_are_not_in_the_sidebar(self):
        body = self.show("check")
        for button in body.doors.values():
            button.clicked.emit()
        self.assertEqual([("see_page", page) for page in ("tasks", "log", "diagnosis", "childapps")],
                         [(call.args[0].do, call.args[0].arg) for call in self.shell.do.call_args_list])


class EveryPanel(HelpPanels):
    MINE = ("guide", "trouble", "keys", "check")
    assert_fits = SettingPanels.assert_fits
    test_fits_when_narrowest_in_both_modes = SettingPanels.test_fits_when_narrowest_in_both_modes
    test_every_control_has_a_name_for_the_screen_reader = SettingPanels.test_every_control_has_a_name_for_the_screen_reader

    def test_open_answers_still_fit(self):
        body = self.show("trouble")
        for case in self.h.COMMON:
            self.flick(body.heads[case], True)
            env.pump()
            self.frame.resize(300, self.frame.tall(300))
            env.pump()
            self.assert_fits(self.frame)
        body = self.show("guide")
        body.again.clicked.emit()
        for _ in range(3):
            env.pump()
            self.frame.resize(300, self.frame.tall(300))
            env.pump()
            self.assert_fits(self.frame)
            body.next.clicked.emit()

    def test_only_one_answer_is_open(self):
        body = self.show("trouble")
        for case in list(self.h.COMMON)[:2]:
            self.flick(body.heads[case], True)
        self.assertEqual([False, True], [body.heads[case].isChecked() for case in list(self.h.COMMON)[:2]])


if __name__ == "__main__":
    unittest.main()
