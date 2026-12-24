"""同意过的事：只有界面写得进，收回马上生效，说明改了要重新问，文件坏了当没同意过。风险勾以任务设置为准，两边不会不一致。"""
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.kibo import consent

ROOT = Path(__file__).resolve().parents[1]
WRITERS = ("agree", "withdraw", "set_risk")


def in_thread(call):
    """在别的线程里叫一次，返回抛出来的错误，没出错是 None。"""
    out = []

    def run():
        try:
            call()
        except BaseException as error:
            out.append(error)
    thread = Thread(target=run)
    thread.start()
    thread.join()
    return out[0] if out else None


class Case(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "configs" / "kibo_consent.json"
        self.enterContext(patch.object(consent, "PATH", self.path))
        self.enterContext(patch.object(consent.logger, "disabled", True))
        consent.reload()
        self.addCleanup(consent.reload)

    def saved(self) -> dict:
        return json.loads(self.path.read_text("utf-8"))

    def reopened(self):
        """当作软件关掉又打开。"""
        consent.reload()


class RecordTests(Case):
    def test_nothing_agreed_at_first_and_nothing_written(self):
        self.assertFalse(consent.given("send_ai_text", "DeepSeek"))
        self.assertEqual([], consent.standing())
        self.assertFalse(self.path.exists(), "只是看一眼，不该写文件")

    def test_agree_is_for_one_thing_and_one_receiver(self):
        consent.agree("send_ai_text", "DeepSeek")
        self.assertTrue(consent.given("send_ai_text", "DeepSeek"))
        self.assertFalse(consent.given("send_ai_text", "别家"))
        self.assertFalse(consent.given("send_ai_text"))
        self.assertFalse(consent.given("send_ai_image", "DeepSeek"))
        self.reopened()
        self.assertTrue(consent.given("send_ai_text", "DeepSeek"))

    def test_take_back_works_at_once_and_keeps_the_history(self):
        consent.agree("act_ai", "配队伍")
        self.assertTrue(consent.withdraw("act_ai", "配队伍"))
        self.assertFalse(consent.given("act_ai", "配队伍"))
        self.assertEqual([], consent.standing())
        self.assertFalse(consent.withdraw("act_ai", "配队伍"), "没有可收回的")
        self.reopened()
        self.assertFalse(consent.given("act_ai", "配队伍"))
        row, = self.saved()["items"]
        self.assertEqual(("act_ai", "配队伍", 1), (row["id"], row["who"], row["text"]))
        self.assertTrue(row["at"] and row["off"], "哪天同意、哪天收回都要留着")

    def test_said_yes_before(self):
        """以前点过头没有。收回了的、说明后来改了的都算点过：不拿同一件事再去问他。"""
        self.assertFalse(consent.ever("upload_found"))
        consent.agree("upload_found")
        self.assertTrue(consent.ever("upload_found"))
        consent.withdraw("upload_found")
        self.assertTrue(consent.ever("upload_found"))
        self.assertFalse(consent.ever("send_phone"))
        self.reopened()
        self.assertTrue(consent.ever("upload_found"))

    def test_agree_again_after_taking_back(self):
        consent.agree("upload_found")
        consent.withdraw("upload_found")
        consent.agree("upload_found")
        self.assertTrue(consent.given("upload_found"))
        self.assertEqual(1, len(consent.standing()))

    def test_agreeing_twice_is_one_consent(self):
        consent.agree("upload_found")
        consent.agree("upload_found")
        self.assertEqual(1, len(consent.standing()))
        consent.withdraw("upload_found")
        self.assertFalse(consent.given("upload_found"), "收回一次就要全收回")

    def test_changed_wording_must_be_asked_again(self):
        """会发的东西变多了，版本号加一，以前的同意不算数，也不再列出来。"""
        consent.agree("send_ai_text", "DeepSeek")
        with patch.dict(consent.KINDS, send_ai_text=2):
            self.assertFalse(consent.given("send_ai_text", "DeepSeek"))
            self.assertEqual([], consent.standing())
            self.assertTrue(consent.outdated("send_ai_text", "DeepSeek"), "要说得出「说明改过」")
            consent.agree("send_ai_text", "DeepSeek")
            self.assertTrue(consent.given("send_ai_text", "DeepSeek"))
            self.assertFalse(consent.outdated("send_ai_text", "DeepSeek"))

    def test_unknown_kind_is_a_mistake(self):
        for call in (consent.given, consent.agree, consent.withdraw):
            with self.subTest(call.__name__), self.assertRaises(KeyError):
                call("free_money")

    def test_newest_first_with_beijing_time(self):
        with patch.object(consent, "now", side_effect=["2026-12-21 09:00", "2026-12-22 10:31"]):
            consent.agree("upload_found")
            consent.agree("send_phone", "Bark")
        self.assertEqual([("send_phone", "2026-12-22 10:31"), ("upload_found", "2026-12-21 09:00")],
                         [(item.id, item.at) for item in consent.standing()])
        self.assertRegex(consent.now(), r"^\d{4}-\d\d-\d\d \d\d:\d\d$")

    def test_file_is_plain_utf8(self):
        consent.agree("send_ai_text", "深度求索")
        raw = self.path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf") or b"\r" in raw)
        self.assertIn("深度求索".encode(), raw)
        self.assertEqual(1, self.saved()["version"])


class BrokenFileTests(Case):
    def test_broken_file_means_nothing_is_agreed(self):
        for text in ("", "{", "[]", '{"version": 1}', '{"version": 1, "items": {}}', '{"version": 1, "items": [{"id": "send_ai_text"}]}',
                     '{"version": 1, "items": [{"id": "send_ai_text", "who": "DeepSeek", "text": true, "at": "2026-12-22 10:31", "off": null}]}',
                     '{"version": "1", "items": []}'):
            with self.subTest(text):
                self.path.parent.mkdir(exist_ok=True)
                self.path.write_text(text, "utf-8")
                self.reopened()
                self.assertFalse(consent.given("send_ai_text", "DeepSeek"))
                self.assertEqual([], consent.standing())

    def test_broken_file_is_kept_and_the_next_one_works(self):
        self.path.parent.mkdir()
        self.path.write_text("{坏的", "utf-8")
        self.reopened()
        consent.agree("upload_found")
        self.assertTrue(consent.given("upload_found"))
        self.assertEqual("{坏的", next(self.path.parent.glob("kibo_consent.broken-*.json")).read_text("utf-8"))
        self.reopened()
        self.assertTrue(consent.given("upload_found"))

    def test_no_older_copy_is_ever_used(self):
        """旧的那份里可能是已经收回的。文件坏了宁可重新问。"""
        consent.agree("send_ai_text", "DeepSeek")
        consent.withdraw("send_ai_text", "DeepSeek")
        consent.agree("upload_found")
        self.path.write_text("{", "utf-8")
        self.reopened()
        self.assertFalse(consent.given("send_ai_text", "DeepSeek") or consent.given("upload_found"))
        self.assertEqual([], [p.name for p in self.path.parent.iterdir() if p.suffix == ".bak"])

    def test_written_by_newer_software(self):
        self.path.parent.mkdir()
        self.path.write_text('{"version": 9, "items": [{"id": "upload_found", "who": "", "text": 1, "at": "2026-12-22 10:31", "off": null}]}', "utf-8")
        self.reopened()
        self.assertFalse(consent.given("upload_found"))
        consent.agree("send_phone", "Bark")
        self.assertEqual(1, len(list(self.path.parent.glob("kibo_consent.broken-*.json"))), "新版本写的那份要留着")

    def test_disk_full_still_takes_back_now(self):
        """写不进去也要当场收回；同意写不进去就不算，免得重开以后说没同意过、这次却已经发了。"""
        consent.agree("send_phone", "Bark")
        with patch.object(consent.os, "replace", side_effect=OSError("满了")):
            self.assertFalse(consent.agree("upload_found"))
            self.assertFalse(consent.given("upload_found"))
            self.assertTrue(consent.withdraw("send_phone", "Bark"))
            self.assertFalse(consent.given("send_phone", "Bark"))


class WhoMayWriteTests(Case):
    def test_only_the_interface_thread_can_write(self):
        """任务、AI 通道、MCP 都不在界面线程里跑。"""
        task = SimpleNamespace(config={consent.RISK: False})
        self.assertIsInstance(in_thread(lambda: consent.agree("upload_found")), PermissionError)
        self.assertIsInstance(in_thread(lambda: consent.withdraw("upload_found")), PermissionError)
        self.assertIsInstance(in_thread(lambda: consent.set_risk(task, True)), PermissionError)
        self.assertFalse(consent.given("upload_found"))
        self.assertFalse(task.config[consent.RISK])

    def test_anyone_can_read(self):
        consent.agree("upload_found")
        seen = []
        self.assertIsNone(in_thread(lambda: seen.append(consent.given("upload_found"))))
        self.assertEqual([True], seen)

    def test_nothing_outside_the_interface_calls_the_writers(self):
        """命令行、AI 通道、任务都不能替人同意，也不能替人收回。"""
        called = re.compile(r"\bconsent\s*\.\s*(%s)\b" % "|".join(WRITERS))
        taken = re.compile(r"from\s+src\.kibo\.consent\s+import\s+[^\n]*\b(%s|\*)" % "|".join(WRITERS))
        for folder in ("src", "tools"):
            for path in (ROOT / folder).rglob("*.py"):
                name = path.relative_to(ROOT).as_posix()
                if name.startswith("src/ui/") or name == "src/kibo/consent.py":
                    continue
                text = path.read_text("utf-8", errors="replace")
                with self.subTest(name):
                    self.assertIsNone(called.search(text) or taken.search(text))


class RiskTests(Case):
    """自动跑图、AI 操控的风险勾一直存在任务设置里。这里只记哪天打的勾。"""

    def setUp(self):
        super().setUp()
        self.task = type("KiboRouteTask", (), {})()
        self.task.config = {consent.RISK: False}

    def test_setting_is_the_only_truth(self):
        self.assertFalse(consent.risk(self.task))
        self.task.config[consent.RISK] = True                      # 在首页或者旧的任务页打的勾
        self.assertTrue(consent.risk(self.task))
        self.assertEqual("", consent.risk_since(self.task), "不知道哪天打的就空着，不能编一个")
        self.assertFalse(self.path.exists())

    def test_only_a_real_true_counts(self):
        for value in ("true", 1, None, "False"):
            self.task.config[consent.RISK] = value
            self.assertFalse(consent.risk(self.task), value)

    def test_ticking_here_writes_the_old_key_and_the_day(self):
        with patch.object(consent, "now", return_value="2026-12-22 10:31"):
            consent.set_risk(self.task, True)
        self.assertIs(self.task.config[consent.RISK], True)
        self.assertEqual("2026-12-22 10:31", consent.risk_since(self.task))
        self.reopened()
        self.assertEqual("2026-12-22 10:31", consent.risk_since(self.task))
        self.assertEqual([], consent.standing(), "它不是这里管的同意，不能混进来")

    def test_taking_back_writes_the_old_key(self):
        consent.set_risk(self.task, True)
        consent.set_risk(self.task, False)
        self.assertIs(self.task.config[consent.RISK], False)
        self.assertEqual("", consent.risk_since(self.task))

    def test_day_does_not_survive_being_untick_elsewhere(self):
        with patch.object(consent, "now", return_value="2026-12-01 08:00"):
            consent.set_risk(self.task, True)
        self.task.config[consent.RISK] = False
        self.assertEqual("", consent.risk_since(self.task))
        self.task.config[consent.RISK] = True
        self.assertEqual("", consent.risk_since(self.task), "取消过又在别处打的勾，日子不能是老的那个")

    def test_the_two_risks_are_apart(self):
        ai = type("AIControlTask", (), {})()
        ai.config = {consent.RISK: False}
        consent.set_risk(self.task, True)
        self.assertFalse(consent.risk(ai))
        self.assertEqual("", consent.risk_since(ai))

    def test_no_task_yet(self):
        self.assertFalse(consent.risk(None))
        self.assertEqual("", consent.risk_since(None))


if __name__ == "__main__":
    unittest.main()
