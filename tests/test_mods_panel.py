"""只看功能包页。离屏，临时清单，所有请求由这里答。"""
from contextlib import ExitStack
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtWidgets import QAbstractButton, QApplication

from tests import _floating_env as env
from tests.test_home_panels import Board, settle, space, words, clipped
from tests import test_modules as base
from tests.module_catalogue import INDEX, MIRROR, row, setup, signed
from src.kibo import modules as m, module_sign as sign, module_net as net
from src.ui import mods
from src.ui.panels import registry
from src.ui.panels.p_mods import ModsPanel
from src.ui.texts import TEXTS

load_tests = env.own_process(__name__)


class Updates(QObject):
    check_started = Signal()
    versions = ()


class Base(Board):
    swap = base.Modules.swap

    def setUp(self):
        base.Modules.setUp(self)
        setup(self)
        self.swap(m, "CONFIGURED", True)
        self.swap(m, "APP_VERSION", "1.3.0")
        self.swap(m, "SWITCHES", dict.fromkeys(m.NAMES, False))
        self.swap(mods, "SETTINGS", self.tmp/"prefs.json")
        self.desk = mods.Desk()
        self.swap(mods, "_desk", self.desk)
        self.blob = base.archive(code=base.CODE+"\nraise RuntimeError('不准运行')")
        self.one = row(self.blob)
        self.catalogue = signed(self, self.one)
        self.calls = []
        self.thread = threading.get_ident()
        self.swap(net, "fetch", self.fetch)
        self.swap(m, "load", Mock(side_effect=AssertionError("不能执行")))
        self.swap(m, "_Sources", Mock(side_effect=AssertionError("不能导入")))
        self.addCleanup(self.done)

    def fetch(self, url, limit, **kwargs):
        self.assertNotEqual(self.thread, threading.get_ident())
        self.calls.append(url)
        return self.catalogue if url == INDEX else self.blob

    def done(self):
        end = time.monotonic()+10
        while self.desk.worker.busy and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(.005)
        settle()
        self.assertFalse(self.desk.worker.busy)
        m.load.assert_not_called()
        m._Sources.assert_not_called()

    def page(self, width=980, height=570):
        panel = self.put(ModsPanel(), width, height)
        self.done()
        return panel


class Page(Base):
    def test_both_modes_and_no_config_never_fetch(self):
        self.assertEqual(registry.PAGES["mods"].modes, registry.BOTH)
        self.assertEqual(registry.PAGES["mods"].group, "main")
        self.assertEqual(registry.PAGES["mods"].icon, "layers")
        self.swap(m, "INDEX_URL", "")
        panel = self.page()
        self.desk.automatic()
        space(panel.check)
        self.done()
        self.assertEqual(words(panel).count("还没做好"), 4)
        self.assertFalse(self.calls)
        self.assertFalse(any("文件" in s or "打开" == s for s in words(panel)))
        self.assertFalse(clipped(panel))

    def test_manual_install_update_and_recovery_no_code(self):
        panel = self.page()
        self.assertFalse(self.calls)
        space(panel.check)
        space(panel.check)
        self.done()
        self.assertEqual(self.calls, [INDEX])
        self.assertIn("可以安装", words(panel))
        card = panel.cards["daily"]
        space(card.take)
        space(card.take)
        self.done()
        self.assertEqual(self.calls, [INDEX, MIRROR])
        self.assertIn("已装", words(panel))
        self.assertIn("1.0.0 版，占", "".join(words(panel)))
        self.blob = base.archive("2.0.0")
        self.catalogue = signed(self, row(self.blob, "2.0.0"))
        space(panel.check)
        self.done()
        self.assertIn("有新版", words(panel))
        space(card.take)
        self.done()
        self.assertIn("退回上一版", words(panel))
        (self.root/"daily/2.0.0/models/test.bin").unlink()
        self.desk.start("read")
        self.done()
        self.assertIn("出错，已退回上一版", words(panel))
        self.assertFalse(any(m.SWITCHES.values()))
        self.assertIn("卸掉", words(panel))
        self.desk.start("read")
        self.done()
        self.assertIn("出错，已退回上一版", words(panel))
        space(card.ok)
        self.assertNotIn("出错，已退回上一版", words(panel))
        self.assertIn("有新版", words(panel))

    def test_higher_min_app_and_plain_notes(self):
        self.catalogue = signed(self, dict(self.one, min_app="2.0.0"))
        panel = self.page(348, 500)
        space(panel.check)
        self.done()
        card = panel.cards["daily"]
        self.assertIn("先把软件更新到 2.0.0，才能装这个。", words(card))
        self.assertFalse(card.take.isVisible())
        self.desk.start("install", "daily")
        self.done()
        self.assertEqual(self.calls, [INDEX])
        self.catalogue = signed(self, dict(self.one, notes="<a>看这里</a>"))
        space(panel.check)
        self.done()
        self.assertIn("<a>看这里</a>", words(panel))
        self.assertEqual(card.notes.textFormat(), Qt.TextFormat.PlainText)
        self.assertFalse(clipped(panel))
        self.assertEqual(panel.area.horizontalScrollBar().maximum(), 0)

    def test_automatic_only_with_software_and_off_and_delayed_attachment(self):
        panel = self.page()
        card = Updates()
        detach = mods.listen(card)
        self.assertFalse(self.calls)
        card.check_started.emit()
        self.done()
        card.check_started.emit()
        self.done()
        self.assertEqual(self.calls, [INDEX])
        space(panel.auto)
        self.done()
        self.assertFalse(self.desk.auto)
        detach()
        self.desk = mods.Desk()
        mods._desk = self.desk
        card.versions = [1]
        detach = mods.listen(card)
        self.done()
        self.assertFalse(self.desk.auto)
        self.assertEqual(self.calls, [INDEX])
        detach()
        mods.SETTINGS.unlink()
        mods.listen(card)
        self.done()
        self.assertEqual(self.calls, [INDEX, INDEX])

    def test_busy_and_a_task_starting_during_download(self):
        panel = self.page()
        self.desk.beat(True)
        space(panel.check)
        self.desk.automatic()
        self.done()
        self.assertFalse(self.calls)
        self.desk.beat(False)
        space(panel.check)
        self.done()
        self.desk.beat(True)
        self.desk.start("install", "daily")
        self.done()
        self.assertEqual(self.calls, [INDEX])
        self.desk.beat(False)
        self.done()
        go = threading.Event()
        def hold(*args, **kwargs):
            go.wait(3)
            return self.blob
        with patch.object(net, "fetch", hold):
            space(panel.cards["daily"].take)
            self.assertIn("正在下载", "".join(words(panel)))
            self.desk.beat(True)
            go.set()
            self.done()
        self.assertFalse(m.state("daily")["current"])

    def test_offline_and_404_keep_the_last_list(self):
        panel = self.page()
        space(panel.check)
        self.done()
        for err, text in ((net.Bad(), "没连上"), (net.Missing(), "还没有能装的"), (sign.Bad("错"), "收到的内容不对"),
                          (sign.Old("旧"), "比上次的还旧")):
            with patch.object(net, "fetch", side_effect=err):
                space(panel.check)
                self.done()
                self.assertIn(text, "".join(words(panel)))
                self.assertIn("可以安装", words(panel))

    def test_startup_only_configures_and_releases(self):
        m.look(lambda *_: self.catalogue)
        m.install(m.get(lambda *_: self.blob, "daily"))
        self.assertTrue(m.state("daily")["current"])
        import main
        from src.kibo import data_pack, game_data
        app = Mock()
        app.start.side_effect = RuntimeError("退出")
        ran = []
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, {"ok": SimpleNamespace(OK=lambda _: app),
                "src.config": SimpleNamespace(config={"version": "v1.3.0"})}))
            stack.enter_context(patch.object(sys, "argv", ["main.py"]))
            for target in ("mirror_swap.resume", "kicked.remember", "launcher_version.fill", "mirror_git.settle",
                           "startup_apps.restore", "mirror.arm", "update_fit.arm", "game_screen.arm", "launcher_off.arm"):
                stack.enter_context(patch("src.kibo."+target, return_value=False))
            stack.enter_context(patch.object(data_pack, "prepare", side_effect=lambda: ran.append("prepared")))
            stack.enter_context(patch.object(game_data, "packages", return_value=[(123, None, None)]))
            stack.enter_context(patch("threading.Thread", side_effect=lambda **kw: SimpleNamespace(start=kw["target"])))
            release = stack.enter_context(patch.object(m, "release_all"))
            with self.assertRaisesRegex(RuntimeError, "退出"):
                main.main()
            self.assertEqual(ran, ["prepared"])
            self.assertEqual((m.APP_VERSION, m.GAME_VERSION), ("1.3.0", "123"))
            release.assert_called_once()
            self.assertFalse(self.calls)

    def test_corrupt_settings_and_switch_recovery(self):
        mods.SETTINGS.write_bytes(b"!")
        self.desk.automatic()
        self.done()
        self.assertFalse(self.calls)
        self.assertFalse(self.desk.auto)
        panel = self.page()
        space(panel.auto)
        self.done()
        self.assertTrue(self.desk.auto)
        self.assertFalse(self.calls)
        self.desk.automatic()
        self.done()
        self.assertEqual(self.calls, [INDEX])

    def test_missing_checker_is_said_and_nothing_is_fetched(self):
        self.swap(sign, "Ed25519PublicKey", None)
        panel = self.page(320, 460)
        self.assertIn(sign.MISSING, words(panel))
        self.assertFalse(panel.check.isVisible())
        self.assertNotIn("还没做好", words(panel))        # 做没做好要查了才知道，这时查不了
        self.assertNotIn("什么都不用点", "".join(words(panel)))
        self.desk.automatic()
        self.desk.start("check")
        self.done()
        self.assertFalse(self.calls)
        self.assertFalse(clipped(panel))

    def test_a_clock_that_once_ran_ahead_does_not_stop_the_checks(self):
        mods.SETTINGS.write_bytes(m.encode(dict(auto=True, attempt=int(time.time())+10**8)))
        self.desk.automatic()
        self.done()
        self.assertEqual(self.calls, [INDEX])
        self.desk.automatic()
        self.done()
        self.assertEqual(self.calls, [INDEX])

    def test_undo_uninstall_and_disabled_at_narrow_width(self):
        panel = self.page(320, 460)
        card = panel.cards["daily"]
        space(panel.check)
        self.done()
        space(card.take)
        self.done()
        self.blob = base.archive("2.0.0")
        self.catalogue = signed(self, row(self.blob, "2.0.0"))
        space(panel.check)
        self.done()
        space(card.take)
        self.done()
        space(card.back)
        settle()
        self.assertIn("换回 1.0.0 版", "".join(words(card)))
        self.assertFalse(clipped(panel))
        with patch.object(card.ask, "settled", True):
            space(card.ask.yes)
        self.done()
        self.assertEqual(m.state("daily")["current"], "1.0.0")
        self.catalogue = signed(self, revoked=[dict(name="daily", version=v, why="不能用。")
                                                for v in ("1.0.0", "2.0.0")])
        space(panel.check)
        self.done()
        self.assertIn("停用", words(card))
        self.assertFalse(card.back.isVisible())
        space(card.remove)
        settle()
        self.assertIn("卸掉「日常」", "".join(words(card)))
        with patch.object(card.ask, "settled", True):
            space(card.ask.yes)
        self.done()
        self.assertFalse(m.state("daily")["current"])
        self.assertEqual(panel.area.horizontalScrollBar().maximum(), 0)
        self.assertFalse(clipped(panel))

    def test_refresh_game_version_when_data_comes_and_cancelled_download(self):
        panel = self.page()
        with patch.object(mods.data_pack, "changes", return_value=77), patch.object(
                mods.game_data, "packages", return_value=[(789, None, None)]):
            self.desk.beat(False)
            self.done()
            self.assertEqual(m.GAME_VERSION, "789")
        space(panel.check)
        self.done()
        card = panel.cards["daily"]
        with patch.object(net, "fetch", side_effect=net.Cancelled()):
            space(card.take)
            self.done()
        self.assertEqual(self.calls, [INDEX])
        self.assertFalse(m.state("daily")["current"])

    def test_deferred_check_and_empty_software_list(self):
        self.swap(m, "CONFIGURED", False)
        updates = Updates()
        updates.status_label = SimpleNamespace(text=lambda: "已查过，没有更新。")
        updates.tr = lambda x: x
        mods.listen(updates)
        self.assertFalse(self.calls)
        m.CONFIGURED = True
        self.desk.beat(False)
        self.done()
        self.assertEqual(self.calls, [INDEX])


class Player(Base):
    """头一次翻到这一页的人看到什么、点了以后知不知道怎么回事。"""

    def buttons(self, panel):
        return [b for b in panel.findChildren(QAbstractButton) if b.isVisible()]

    def installed(self, panel):
        space(panel.check)
        self.done()
        space(panel.cards["daily"].take)
        self.done()
        self.assertIn("已装", words(panel.cards["daily"]))

    def test_with_nothing_to_offer_it_is_short_and_has_no_dead_buttons(self):
        self.swap(m, "INDEX_URL", "")
        for width in (320, 980):
            panel = self.page(width)
            said = "".join(words(panel))
            self.assertIn("还在做，现在什么都不用点", said)
            self.assertNotIn("还不能用", said)
            self.assertEqual([], self.buttons(panel))
            self.assertEqual({3}, {len(words(card)) for card in panel.cards.values()})     # 名字、还没做好、做什么用的
            self.assertFalse(clipped(panel))

    def test_connected_but_nothing_is_ready_yet(self):
        self.catalogue = signed(self)
        panel = self.page()
        self.assertTrue(panel.check.isEnabled())
        space(panel.check)
        self.done()
        said = "".join(words(panel))
        self.assertIn("看过，还没有能装的", said)
        self.assertIn("现在什么都不用点", said)
        self.assertEqual(4, words(panel).count("还没做好"))
        self.assertEqual([], [b for b in self.buttons(panel) if not b.isEnabled()])

    def test_what_can_be_installed_does_not_run_yet_and_the_page_says_so(self):
        panel = self.page()
        space(panel.check)
        self.done()
        self.assertIn("现在只能先装好", "".join(words(panel)))
        self.assertNotIn("什么都不用点", "".join(words(panel)))
        m.SWITCHES["daily"] = True
        self.desk.changed.emit()
        self.assertNotIn("现在只能先装好", "".join(words(panel)))

    def test_when_all_that_is_ready_needs_a_newer_app_it_says_where_to_update(self):
        """头几个包都要下一版软件才装得上，1.3.0 的人先看到的就是这一种。"""
        self.catalogue = signed(self, dict(self.one, min_app="1.4.0"))
        panel = self.page()
        space(panel.check)
        self.done()
        said = "".join(words(panel))
        self.assertIn(TEXTS["mods.app_first"], said)
        self.assertNotIn("想用哪样", said)
        self.assertNotIn("现在只能先装好", said)
        for name in ("nav.setting", "set.about", "set.check"):
            self.assertIn(f"「{TEXTS[name]}」", said)

    def test_an_open_ai_channel_with_no_errand_is_not_a_task(self):
        """勾了「程序打开时自动打开 AI 通道」的，通道一直开着。照任务算的话，这一页永远是灰的，也永远不查。"""
        from ok import og
        channel = SimpleNamespace(errand=None, enabled=True)
        run = SimpleNamespace(errand=None, enabled=False)
        executor = SimpleNamespace(current_task=channel, exclusive_owner=None, onetime_tasks=[channel, run],
                                   get_task_by_class_name=lambda name: channel if name == "AIControlTask" else run)
        with patch.object(og, "executor", executor, create=True):
            self.assertFalse(mods.running())
            channel.errand = SimpleNamespace(report=None)
            self.assertTrue(mods.running())
            channel.errand.report = object()
            self.assertFalse(mods.running())
            run.enabled = True
            self.assertTrue(mods.running())
            run.enabled, executor.current_task = False, run
            self.assertTrue(mods.running())
            executor.current_task, executor.exclusive_owner = None, "mcp:1"
            self.assertTrue(mods.running())

    def test_opened_during_a_task_it_does_not_claim_an_installed_one_is_not_made(self):
        m.look(lambda *_: self.catalogue)
        m.install(m.get(lambda *_: self.blob, "daily"))
        self.desk.beat(True)
        panel = self.page()
        self.assertNotIn("还没做好", words(panel))
        self.assertIn("正在跑任务", "".join(words(panel)))
        self.desk.beat(False)
        self.done()
        self.assertIn("已装", words(panel.cards["daily"]))
        self.assertEqual(3, words(panel).count("还没做好"))

    def test_a_download_cut_by_a_task_says_so_on_the_card(self):
        panel = self.page()
        space(panel.check)
        self.done()
        go = threading.Event()
        self.addCleanup(go.set)
        with patch.object(net, "fetch", lambda *a, **k: go.wait(5) and self.blob):
            space(panel.cards["daily"].take)
            self.desk.beat(True)
            go.set()
            self.done()
        self.desk.beat(False)
        self.done()
        card = panel.cards["daily"]
        self.assertIn("没装完就去跑任务了", "".join(words(card)))
        self.assertTrue(card.take.isEnabled())
        space(card.take)
        self.done()
        self.assertNotIn("没装完就去跑任务了", "".join(words(card)))
        self.assertIn("已装", words(card))

    def test_a_task_seen_by_the_worker_first_is_still_a_cut_not_an_error(self):
        """任务刚开始，外壳那一拍还没到，后台那条线先看见了。"""
        panel = self.page()
        space(panel.check)
        self.done()
        busy = [False]
        self.swap(mods, "running", lambda: busy[0])

        def cut(*_args, **_how):
            busy[0] = True
            raise net.Cancelled()
        with patch.object(net, "fetch", cut):
            space(panel.cards["daily"].take)
            self.done()
        self.assertNotIn(TEXTS["mods.cannot"], words(panel))
        busy[0] = False
        self.desk.beat(False)
        self.done()
        self.assertIn(TEXTS["mods.cut"], words(panel.cards["daily"]))

    def test_the_busy_line_goes_away_by_itself(self):
        panel = self.page()
        self.swap(mods, "running", lambda: True)
        self.desk.start("check")
        self.assertIn(TEXTS["mods.busy"], words(panel))
        mods.running = lambda: False
        self.desk.beat(False)
        self.done()
        self.assertNotIn(TEXTS["mods.busy"], words(panel))

    def test_the_app_still_finds_its_own_update_when_this_check_breaks_or_hangs(self):
        from ok.ui.qt.about.UpdateCard import UpdateCard
        go = threading.Event()
        self.addCleanup(go.set)
        for broken in (Mock(side_effect=RuntimeError("坏了")), lambda *_a, **_k: go.wait(5) and self.catalogue):
            versions = Mock(return_value=[{"version": "v1.4.0", "relation": "newer"}])
            card = UpdateCard("v1.3.0", SimpleNamespace(get_version_list=versions, app_version="v1.3.0"))
            self.addCleanup(card.deleteLater)
            self.swap(mods, "_desk", mods.Desk())
            mods.SETTINGS.unlink(missing_ok=True)
            detach = mods.listen(card)
            with patch.object(net, "fetch", broken):
                card.check_for_updates(automatic=True)
                end = time.monotonic() + 5
                while not card.versions and time.monotonic() < end:
                    QApplication.processEvents()
                    time.sleep(.005)
                self.assertEqual(["v1.4.0"], [one["version"] for one in card.versions])
                go.set()
                while mods._desk.worker.busy and time.monotonic() < end:
                    QApplication.processEvents()
                    time.sleep(.005)
            detach()

    def test_a_full_disk_is_said_where_he_clicked_and_does_not_stop_the_check(self):
        panel = self.page(320, 460)
        full = OSError(28, "满了")
        with patch.object(mods, "_keep", side_effect=m.Trouble(m._FULL)):
            space(panel.check)
            self.done()
        self.assertEqual([INDEX], self.calls)
        card = panel.cards["daily"]
        self.assertIn("可以安装", words(card))
        with patch.object(m, "_put", side_effect=full):
            space(card.take)
            self.done()
            self.assertIn(m._FULL, "".join(words(card)))
            space(panel.check)
            self.done()
            self.assertIn(m._FULL, "".join(words(panel)))
            self.assertNotIn("没连上", "".join(words(panel)))
            space(panel.auto)
            self.done()
            self.assertIn(m._FULL, "".join(words(panel)))
            self.assertTrue(panel.auto.isChecked())
        self.assertFalse(clipped(panel))

    def test_a_slow_site_lets_go_of_the_check_soon(self):
        asked = []
        panel = self.page()
        with patch.object(net, "fetch", lambda url, limit, **how: asked.append(how.get("total")) or self.catalogue):
            space(panel.check)
            self.done()
            with patch.object(net, "fetch", lambda url, limit, **how: asked.append(how.get("total")) or self.blob):
                space(panel.cards["daily"].take)
                self.done()
        self.assertLessEqual(asked[0], 40)
        self.assertIsNone(asked[1])

    def test_while_one_installs_the_grey_buttons_have_a_reason(self):
        self.catalogue = signed(self, self.one, dict(self.one, name="events"))
        panel = self.page()
        space(panel.check)
        self.done()
        go = threading.Event()
        self.addCleanup(go.set)
        with patch.object(net, "fetch", lambda *a, **k: go.wait(5) and self.blob):
            space(panel.cards["daily"].take)
            self.assertFalse(panel.cards["events"].take.isEnabled())
            self.assertIn("正在弄「日常」", "".join(words(panel)))
            space(panel.cards["daily"].cancel)
            go.set()
            self.done()
        self.desk.beat(False)
        self.done()
        self.assertNotIn("去跑任务", "".join(words(panel)))
        self.assertTrue(panel.cards["events"].take.isEnabled())

    def test_a_newer_one_for_a_newer_app_does_not_hide_that_his_is_installed(self):
        panel = self.page()
        self.installed(panel)
        self.catalogue = signed(self, row(base.archive("2.0.0"), "2.0.0", min_app="1.4.0"))
        space(panel.check)
        self.done()
        card = panel.cards["daily"]
        self.assertIn("已装", words(card))
        self.assertIn("1.4.0", "".join(words(card)))
        self.assertFalse(card.take.isVisible())

    def test_questions_give_the_keyboard_back_and_buttons_say_whose_they_are(self):
        panel = self.page()
        self.installed(panel)
        card = panel.cards["daily"]
        self.assertEqual("卸掉「日常」", card.remove.accessibleName())
        space(card.remove)
        settle()
        self.assertIs(card.ask.back, card.remove)

    def test_words_are_for_players(self):
        for key, text in TEXTS.items():
            if key.startswith("mods.") or key == "says.mods":
                self.assertNotRegex(text, "清单|镜像|签名|公钥|索引|校验", key)
        self.assertIn("says.mods", TEXTS)
        self.assertIn("自动战斗", registry.PANELS["mods"].words)
