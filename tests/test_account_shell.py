"""真的外壳上换一次游戏号：提醒条、右下角、设置页、首页的发现，都跟着换。源码拷到临时目录里跑，碰不到主人的记录，也不连游戏。"""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import _floating_env as env

load_tests = env.own_process(__name__)
BIG, SMALL = "10000000001", "20000000002"                   # 编的


class InTheShell(env.Case):
    old = False

    def setUp(self):
        import shutil
        from src.kibo import account, kibo_marks
        from src.ui import account_watch
        self.account = account
        for name in ("accounts", *account.MINE):             # 上一条用例留下的。这里是临时目录
            path = Path("user_data") / name
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
        account._books.clear()
        self.enterContext(patch.object(account, "COST", 2))
        self.enterContext(patch.object(account_watch, "FIRST_S", 10 ** 6))      # 盯着的那条线不动，由用例自己一眼一眼看
        self.enterContext(patch.object(account_watch.Watch, "look", lambda _self: self.uid))
        self.enterContext(patch.object(kibo_marks.KiboMarks, "_shared", None))
        self.enterContext(patch("src.ui.actions.FLIP_S", 0))                    # 问句刚冒出来的那一会儿点了不算
        self.uid = ""
        super().setUp()
        self.shell, self.eye = self.window._kibo_shell, self.window._kibo_account
        self.told = []
        self.window.notification_manager.notify_system = lambda title, text, error, tray: self.told.append(text)

    def use(self, uid):
        """换成这个号，一直看到认准。"""
        self.uid = uid
        self.eye.keeper._doubt()
        for _ in range(self.account.NEW + 1):
            self.eye.keeper.tick(here=True)
        env.pump(.02)
        self.assertTrue(self.eye.keeper.sure)

    def test_everything_follows(self):
        from src.kibo.kibo_marks import KiboMarks
        self.use(BIG)
        self.assertNotIn("account", self.shell.notes)
        marks = KiboMarks.shared()
        marks.observe("xysg", 4000, 4000, False, frame_key=1)
        self.assertEqual(1, len(marks.marks()))
        old = self.shell.state.tracker.old
        self.use(SMALL)
        self.assertEqual([], marks.marks())
        self.assertEqual("换了一个游戏号", self.shell.notes["account"].title)
        self.assertEqual(["换了一个游戏号，记录分开了：这个号从头记"], self.told)
        self.assertIsNot(old, self.shell.state.tracker.old)
        self.shell.go("setting")
        self.shell.refresh()
        env.pump(.02)
        block = self.shell.widgets["setting/about"].accounts
        self.assertTrue(block.isVisible())
        self.assertEqual(2, len(block.rows))
        self.use(BIG)
        self.assertEqual(1, len(marks.marks()))
        self.assertEqual("换回来了，接着上次的", self.told[-1])

    def test_clicking_the_notice_leads_there_too(self):
        """右下角那条换号的通知，点了亮出主窗口，落到「用过的游戏号」。别的通知点了只亮主窗口，不带人乱跑。"""
        self.use(BIG)
        self.shell.on_notice("跑完了")
        self.shell.go("home")
        self.window.hide()
        self.window.tray.messageClicked.emit()
        env.pump(.05)
        self.assertEqual((True, "home"), (self.window.isVisible(), self.shell.bench.current))
        self.use(SMALL)
        self.window.hide()
        self.window.tray.messageClicked.emit()
        env.pump(.05)
        self.assertEqual((True, "setting"), (self.window.isVisible(), self.shell.bench.current))
        self.assertIs(self.shell.widgets["setting/about"].accounts, self.shell._lit, "闪的是那一处，不是整块")
        self.shell.go("home")
        self.window.tray.messageClicked.emit()
        env.pump(.05)
        self.assertEqual("home", self.shell.bench.current, "带过一次就算数，再点只亮窗口")

    def test_the_note_leads_to_the_button(self):
        folder = Path("user_data/accounts/old_20261222")
        folder.mkdir(parents=True)
        (folder / "kibo_marks.json").write_text(json.dumps({"day": "2026-12-22", "marks": [], "deleted": []}), encoding="utf-8")
        self.use(BIG)
        self.use(SMALL)
        press = next(one for one in self.shell.notes["account"].buttons if one.do == "see_accounts")
        self.shell.do(press)
        env.pump(.05)
        self.assertEqual("setting", self.shell.bench.current)
        block = self.shell.widgets["setting/about"].accounts
        self.assertTrue(block.rows[0].claim.isVisible())
        block.rows[0].claim.clicked.emit()
        block.question.yes.clicked.emit()
        env.pump(.02)
        self.assertEqual(2, len(block.rows))
        self.assertTrue((folder / "kibo_marks.json").exists())


if __name__ == "__main__":
    unittest.main()
