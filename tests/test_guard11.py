"""游戏版本、确认和无人值守。只用假版本和临时文件。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import game_version as gv, guard11 as guard, maintenance
from src.ui import guard11_ui as ui


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.read = gv._seen
        self.lang, self.v = gv.CN, 8888888
        self.cut = maintenance.JAN_UPDATE[0].timestamp()
        self.now = self.seen = self.cut - 1
        self.enterContext(patch.object(guard, "time", side_effect=lambda: self.now))
        self.enterContext(patch.object(gv, "server", lambda: self.lang))
        self.enterContext(patch.object(gv, "_seen", lambda: {self.lang: {"version": self.v, "seen_at": self.seen}}))
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "versions.json"
        self.enterContext(patch.object(guard, "FILE", self.file))
        self.enterContext(patch.object(guard, "_session", set()))
        self.enterContext(patch.object(guard, "_closed_at", {}, create=True))
        self.ask = self.enterContext(patch.object(ui, "_ask", return_value=True))

    def test_checked_and_regular_tasks_do_not_ask(self):
        for key in ("run", "eggs", "lists", "chests"):
            self.assertTrue(ui.permit(None, key))
        self.v = next(iter(gv.CHECKED[gv.CN]))
        self.assertTrue(ui.permit(None, "farm", "catch", "lock"))
        self.ask.assert_not_called()

    def test_one_answer_only_counts_for_this_server_and_version(self):
        self.assertFalse(guard.allowed("farm"))
        self.assertTrue(ui.permit(object(), "catch"))
        self.assertTrue(guard.allowed("lock", "farm", "catch"))
        self.assertTrue(self.file.is_file())
        self.v += 1
        self.assertFalse(guard.allowed("lock"))
        self.v -= 1
        self.lang = gv.JA
        self.assertFalse(guard.allowed("catch"))
        self.lang = gv.CN
        self.assertTrue(guard.allowed("farm"))
        self.ask.assert_called_once()
        self.file.write_text("{", encoding="utf-8")
        self.assertFalse(guard.allowed("catch"))

    def test_pre_update_approval_and_version_expire_at_maintenance(self):
        self.v = None
        self.assertTrue(ui.permit(object(), "catch"))
        self.v, self.now = 36930472, self.cut
        self.assertEqual((gv.CN, None), guard.current())
        self.assertFalse(guard.allowed("farm"))
        self.seen = self.cut + 1
        self.assertIsNone(guard.current()[1])
        self.assertTrue(ui.permit(object(), "catch"))
        self.v = 39000001
        self.seen = self.cut - 1
        self.assertIsNone(guard.current()[1])
        self.seen = self.cut
        self.assertEqual((gv.CN, self.v), guard.current())
        self.assertTrue(guard.allowed("lock"), "维护后刚同意的这一趟，第一回读出资源号就记给它")
        self.v += 1
        self.assertFalse(guard.allowed("lock"))
        self.lang, self.v = gv.JA, next(iter(gv.CHECKED[gv.JA]))
        self.assertTrue(guard.allowed("lock"))

    def test_even_a_larger_previously_seen_number_stays_old_after_a_late_read(self):
        from types import SimpleNamespace
        self.v = 39000002
        self.enterContext(patch.object(gv, "_seen", self.read))
        self.enterContext(patch.object(gv, "STORE", self.file.with_name("game.json")))
        self.enterContext(patch.object(gv, "manifest", lambda _: ("00", self.v)))
        self.enterContext(patch.object(gv.servers, "of_game", lambda _: SimpleNamespace(lang=gv.CN)))
        self.enterContext(patch.object(gv, "foreign", lambda _: False))
        self.enterContext(patch.object(gv.time, "time", side_effect=lambda: self.now))
        self.assertEqual(self.v, gv.note("假游戏"))
        self.now = self.cut + 60000
        for number in (39000002, 39000001, 39000002):
            self.v = number
            self.assertEqual(number, gv.note("假游戏"))
            self.assertEqual((gv.CN, None), guard.current())
        self.assertTrue(ui.permit(object(), "catch"))
        self.assertEqual((gv.CN, self.v), guard.current())
        self.assertTrue(guard.allowed("catch"))
        self.v += 1
        self.assertEqual(self.v, gv.note("假游戏"))
        self.assertEqual((gv.CN, self.v), guard.current())
        self.assertTrue(guard.allowed("catch"), "维护后第一次读到比维护前大的号，也记在这一次同意名下")
        self.v += 1
        self.assertEqual(self.v, gv.note("假游戏"))
        self.assertFalse(guard.allowed("catch"))

    def test_a_previously_confirmed_number_stays_old_even_after_losing_the_cache(self):
        self.v = 39333333
        self.assertTrue(ui.permit(object(), "farm"))
        self.now = self.seen = self.cut + 3600
        self.assertEqual((gv.CN, None), guard.current())
        self.assertFalse(guard.allowed("farm"))
        self.v += 1
        self.assertTrue(ui.permit(object(), "farm"))
        self.assertEqual((gv.CN, self.v), guard.current())
        guard.game_closed()
        self.assertTrue(guard.allowed("catch"))

    def test_only_the_software_relaunch_can_carry_the_pending_answer(self):
        from tests.test_chain_around import World
        from src.kibo import chain
        from src.ui.chain_run import Runner
        real = guard.current
        case = World()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.list(chain.Item(chain.HUNT, hours=1))
        case.run.state = "retry"
        self.v, self.now = None, self.cut + 1
        with patch.object(guard, "current", real):
            self.assertTrue(ui.permit(object(), "farm"))
            case.run.clean = False
            crash = case.run.snapshot()
            case.run.clean = True
            saved = case.run.snapshot()
            guard.game_closed()
            for state, lang, now, ok in ((crash, gv.CN, self.cut + 2, False), (saved, gv.JA, self.cut + 2, False),
                                         (saved, gv.CN, self.cut - 1, False), (saved, gv.CN, self.cut + 86400, False),
                                         (saved, gv.CN, self.cut + 3, True)):
                self.lang, self.now = lang, now
                self.assertIsNotNone(Runner.resume(state, case.wall(), clock=lambda: case.clock, today=case.wall))
                self.assertEqual(ok, guard.allowed("farm"))
                guard.game_closed()
                self.assertFalse(guard.allowed("farm"))

    def test_first_closed_poll_on_automatic_relaunch_is_not_another_game_close(self):
        from src.kibo import game_launcher
        from types import SimpleNamespace
        self.v = None
        self.assertTrue(ui.permit(object(), "farm"))
        left = [True]
        with patch.object(game_launcher, "game_open", return_value=False), patch.object(game_launcher, "look_once", return_value=None), \
                patch.object(game_launcher.game_screen, "back"):
            game_launcher.watch_version(lambda: None, SimpleNamespace(is_set=lambda: not left, wait=lambda _: left.clear()))
        self.assertTrue(guard.allowed("farm"))
        guard.game_closed()
        self.assertFalse(guard.allowed("farm"))

    def test_restored_foreign_answer_never_binds_to_an_old_number(self):
        self.lang, self.v = gv.JA, 39000003
        self.now += 100
        guard.foreign_start()
        self.assertTrue(ui.permit(object(), "farm"))
        saved = guard.pending()
        guard._session.clear()
        guard._closed_at.clear()
        guard.resume_pending(saved)
        self.assertEqual((gv.JA, None), guard.current())
        self.assertFalse(self.file.exists())
        self.v += 1
        self.seen = self.now + 1
        self.assertTrue(guard.allowed("farm"))
        self.v -= 1
        self.assertFalse(guard.allowed("farm"))

    def test_a_new_install_still_rejects_older_unlisted_numbers(self):
        self.now = self.seen = self.cut + 1
        self.v = 36930471
        self.assertEqual((gv.CN, None), guard.current())

    def test_foreign_update_while_launcher_is_closed(self):
        from src.kibo import game_launcher
        from types import SimpleNamespace
        self.lang = gv.TW
        left = [True] * 5
        with patch.object(game_launcher, "game_open", return_value=False), patch.object(game_launcher, "look_once", return_value=123) as look, \
                patch.object(game_launcher.game_screen, "back"):
            game_launcher.watch_version(lambda: None, SimpleNamespace(is_set=lambda: not left, wait=lambda _: left.pop()))
        self.assertGreater(look.call_count, 1)

    def test_opening_after_a_failed_foreign_refresh_cannot_use_the_previous_version(self):
        from src.kibo import game_launcher
        from types import SimpleNamespace
        self.lang = gv.TW
        self.now = self.cut + 1
        self.v, self.seen = next(iter(gv.CHECKED[gv.TW])), self.now
        left = [True] * 5
        def tick(seconds):
            self.now += seconds
            left.pop()
        with patch.object(game_launcher, "game_open", side_effect=lambda: len(left) == 1), \
                patch.object(game_launcher, "look_once", return_value=None), patch.object(game_launcher.game_screen, "back"), \
                patch.object(game_launcher.game_screen, "mind"), patch.object(game_launcher.time, "time", side_effect=lambda: self.now):
            game_launcher.watch_version(lambda: None, SimpleNamespace(is_set=lambda: not left, wait=tick))
        self.assertEqual((gv.TW, None), guard.current())

    def test_foreign_question_and_background_refusal_identify_the_server(self):
        for self.lang, server in ((gv.JA, "日服"), (gv.TW, "繁中服")):
            self.v = None
            self.ask.return_value = False
            self.assertFalse(ui.permit(object(), "farm"))
            self.assertIn(server, self.ask.call_args.args[3])
            self.assertIn(server, guard.waiting("farm"))

    def test_unknown_answer_survives_midnight_in_the_same_game_and_binds_on_close(self):
        self.v, self.now = None, self.cut + 14 * 3600                 # 22:00
        self.assertTrue(ui.permit(object(), "farm"))
        snapshot = guard.pending()
        self.now += 6 * 3600 + 5 * 60                              # 次日 04:05
        self.assertTrue(guard.allowed("farm"))
        self.assertTrue(guard.allowed("catch"))
        self.v, self.seen = 41000001, self.now
        guard.game_closed()
        self.assertTrue(guard.allowed("farm"))
        self.v = None
        guard.resume_pending(snapshot)
        self.assertFalse(guard.allowed("farm"))

    def test_close_after_midnight_still_records_the_pending_number(self):
        self.v, self.now = None, self.cut + 14 * 3600
        self.assertTrue(ui.permit(object(), "catch"))
        self.now += 7 * 3600
        self.v, self.seen = 41000002, self.now
        guard.game_closed()
        self.assertTrue(guard.allowed("catch"))
        self.v += 1
        self.assertFalse(guard.allowed("farm"))

    def test_later_checked_cn_build_is_not_itself_the_floor(self):
        from importlib.util import module_from_spec, spec_from_file_location
        self.v, self.now = 41000003, self.cut + 3600
        self.seen = self.now
        with patch.dict(gv.CHECKED, {gv.CN: gv.CHECKED[gv.CN] | {self.v}}):
            spec = spec_from_file_location("guard_next", guard.__file__)
            next_release = module_from_spec(spec)
            spec.loader.exec_module(next_release)
            with patch.object(next_release, "FILE", self.file), patch.object(next_release, "time", return_value=self.now):
                self.assertEqual((gv.CN, self.v), next_release.current())
                self.assertTrue(next_release.allowed("farm"))
        self.ask.assert_not_called()

    def test_close_with_the_old_resources_keeps_the_answer_until_the_update(self):
        self.now = self.seen = self.cut + 3600
        self.v = 36930472
        self.assertTrue(ui.permit(object(), "farm"))
        guard.game_closed()
        self.v = 41000000
        self.assertTrue(guard.allowed("farm"))
        self.v += 1
        self.assertFalse(guard.allowed("farm"))
        self.ask.assert_called_once()

    def test_small_pre_update_build_does_not_consume_the_first_new_number(self):
        self.now = self.seen = self.cut + 3600
        self.v = 37000000
        with patch.object(gv, "_seen", lambda: {gv.CN: dict(version=self.v, seen_at=self.seen, before_update=37000000)}):
            self.assertTrue(ui.permit(object(), "farm"))
            self.v = 41000000
            guard.game_closed()
            self.assertTrue(guard.allowed("farm"))
            self.ask.assert_called_once()
            self.v += 1
            self.assertFalse(guard.allowed("farm"))

    def test_preloaded_number_needs_a_new_answer_but_only_once(self):
        self.v = 41000000
        self.assertTrue(ui.permit(object(), "farm"))
        self.now = self.seen = self.cut + 100
        with patch.object(gv, "_seen", lambda: {gv.CN: dict(version=self.v, seen_at=self.seen, before_update=41000000)}):
            self.assertFalse(guard.allowed("farm"))
            self.assertTrue(ui.permit(object(), "farm"))
            self.assertIn(f"{gv.CN}:after:{self.v}", self.file.read_text(encoding="utf-8"))
            guard.game_closed()
            self.assertEqual((gv.CN, self.v), guard.current())
            self.assertTrue(ui.permit(object(), "lock"))
            self.assertEqual(2, self.ask.call_count)
            self.v += 1
            self.assertTrue(guard.allowed("catch"))
            self.v += 1
            self.assertFalse(guard.allowed("catch"))

    def test_even_and_odd_closed_polls_keep_a_checked_foreign_read(self):
        from src.kibo import game_launcher as launcher
        from types import SimpleNamespace
        for self.lang in (gv.JA, gv.TW):
            self.v = next(iter(gv.CHECKED[self.lang]))
            for count in (1, 2, 3, 4):
                left = [True] * (count + 1)
                def tick(seconds):
                    self.now += seconds + .4
                    left.pop()
                def read(_):
                    self.seen = self.now
                    return self.v
                with self.subTest(lang=self.lang, count=count), patch.object(launcher, "game_open", side_effect=lambda: len(left) == 1), \
                        patch.object(launcher, "look_once", side_effect=read), patch.object(launcher.time, "time", side_effect=lambda: self.now), \
                        patch.object(launcher.game_screen, "back"), patch.object(launcher.game_screen, "mind"):
                    launcher.watch_version(lambda: None, SimpleNamespace(is_set=lambda: not left, wait=tick))
                    self.assertTrue(guard.allowed("farm"))

    def test_dialog_titles_and_refusal_actions(self):
        for number, title in ((None, "没看出"), (98765, "没核对过")):
            self.v = number
            self.ask.return_value = False
            self.assertFalse(ui.permit(object(), "catch"))
            self.assertIn(title, self.ask.call_args.args[3])
            self.assertIn("继续使用", guard.waiting("catch"))
        with patch("src.kibo.pause_notice.blocked", return_value=True):
            self.assertIn("照样用", guard.waiting("run"))

    def test_cancel_no_prompt_and_change_mid_question(self):
        self.assertFalse(ui.permit(None, "farm"))
        self.ask.assert_not_called()
        self.ask.return_value = False
        self.assertFalse(ui.permit(object(), "catch"))
        self.ask.side_effect = lambda *_: setattr(self, "v", self.v + 1) or True
        self.assertFalse(ui.permit(object(), "lock"))
        self.assertFalse(self.file.exists())

    def test_dialog_cannot_bridge_a_restart_or_update(self):
        self.v = None
        for change in (guard.game_closed, lambda: setattr(self, "now", self.cut)):
            self.ask.side_effect = lambda *_: change() or True
            self.assertFalse(ui.permit(object(), "farm"))
            self.assertFalse(guard.allowed("farm"))

    def test_failed_save_keeps_only_one_version_until_close(self):
        self.v = None
        self.assertTrue(ui.permit(object(), "catch"))
        with patch.object(guard, "replace_json", side_effect=OSError):
            self.v = 999998
            self.assertTrue(guard.allowed("catch"))
            self.v += 1
            self.assertFalse(guard.allowed("catch"))
            self.v -= 1
            guard.game_closed()
            self.assertFalse(guard.allowed("catch"))

    def test_missing_number_is_never_a_permanent_answer(self):
        self.v = None
        self.assertTrue(ui.permit(object(), "farm"))
        self.assertTrue(guard.allowed("farm"))
        self.assertFalse(self.file.exists())
        guard.game_closed()
        self.assertFalse(guard.allowed("farm"))
        self.assertTrue(ui.permit(object(), "catch"))
        self.v = 8888888
        self.assertTrue(guard.allowed("farm"))
        self.v += 1
        self.assertFalse(guard.allowed("farm"))
        self.v = None
        self.assertFalse(guard.allowed("catch"))

    def test_bind_once_on_close_and_reject_stale_foreign_readings(self):
        for lang in (gv.TW, gv.JA):
            self.lang, self.v = lang, next(iter(gv.CHECKED[lang]))
            self.now += 10
            guard.game_closed()
            self.assertEqual((lang, None), guard.current())
            self.assertTrue(ui.permit(object(), "farm"))
            self.seen, self.v = self.now + 10, 999997
            guard.game_closed()
            self.assertTrue(guard.allowed("farm"))
            self.v += 1
            self.assertFalse(guard.allowed("farm"))
            self.seen = 0

    def test_armed_list_warns_and_offers_confirmation_after_update(self):
        from tests.test_chain_run import Walk
        from src.kibo import chain
        from datetime import datetime
        from src.kibo.records import BEIJING
        case = Walk()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.run.now = lambda: datetime(2027, 1, 4, 22, tzinfo=BEIJING)
        case.begin(chain.Item(chain.HUNT, hours=1), at="20:00")
        self.assertIn("跳过", case.run.look(case.f).rows[0].note)
        with patch.object(guard, "current", return_value=(gv.CN, None)):
            self.assertIn("chain_confirm_version", [p.do for p in case.run.look(case.f).presses])

    def test_list_records_fallback_if_launcher_detected_the_update(self):
        from datetime import timedelta
        from types import SimpleNamespace
        from tests.test_chain_around import World
        from src.kibo import chain
        case = World()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with patch("src.ui.actions._task", return_value=SimpleNamespace(guard_mark="version")):
            case.list(chain.RUN, chain.EGG, cards=True, each=3, total=4, cap=4)
            case.until(case.wall() + timedelta(hours=5))
        self.assertTrue(case.log[0][2])
        self.assertIn("只记", case.run.rows[0].why)
        self.assertNotIn("只记", case.run.rows[1].why)

    def test_list_does_not_borrow_a_ticket_for_an_update(self):
        from datetime import timedelta
        from tests.test_chain_around import World
        from src.kibo import chain
        from src.ui import chain_kinds
        case = World()
        self.addCleanup(case.doCleanups)
        case.setUp()
        with patch.object(guard, "current", return_value=(gv.CN, 9999999)), patch.object(chain_kinds, "lend") as lend:
            case.list(chain.RUN, chain.Item(chain.HUNT, hours=2), chain.EGG, cards=True, each=3, total=4, cap=4)
            case.until(case.wall() + timedelta(hours=5))
            self.assertNotEqual("记录并去抓", case.starts[0][3].get("发现后"))
            self.assertEqual([chain.RUN, chain.EGG], [row[0] for row in case.starts])
            self.assertIn("只记", case.run.rows[0].why)
            self.assertEqual(chain.SKIPPED, case.run.rows[1].how)
            lend.assert_not_called()
            self.ask.assert_not_called()
