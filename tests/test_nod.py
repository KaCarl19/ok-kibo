"""点头换凭证（src/kibo/nod.py）：只有本人在界面上点得出来，只管那一张清单，只能用一次。"""
import ast
from dataclasses import dataclass, replace
from pathlib import Path
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from src.kibo import nod

SRC = Path(nod.__file__).resolve().parents[1]


@dataclass(frozen=True)
class Sheet:
    digest: str = "一张清单"
    count: int = 2
    items: tuple = ("甲", "乙")


class NodTests(unittest.TestCase):
    def setUp(self):
        self.tag, self.now = "一号", 1000.
        self.enterContext(mock.patch.object(nod.account, "at", lambda: SimpleNamespace(tag=self.tag)))

    def agree(self, sheet=Sheet()):
        return nod.agree(sheet, lambda: self.now)

    def redeem(self, ticket):
        return nod.redeem(ticket, lambda: self.now)

    def refused(self, ticket, words):
        with self.assertRaisesRegex(nod.Refused, words):
            self.redeem(ticket)

    def test_works_once(self):
        ticket = self.agree()
        self.now += nod.LASTS
        sheet, one = self.redeem(ticket)
        self.assertEqual((Sheet(), "一张清单", 2, 1000., ticket), (sheet, one.plan, one.count, one.at, one.nonce))
        self.assertTrue(nod.genuine(one))
        self.refused(ticket, "没有给你点过头")

    def test_too_old_or_from_the_future(self):
        for later in (nod.LASTS + 1, -1):
            ticket, self.now = self.agree(), self.now + later
            self.refused(ticket, "好几分钟以前")
            self.refused(ticket, "没有给你点过头")               # 过期的也作废，改回时钟也没用

    def test_another_account(self):
        ticket, self.tag = self.agree(), "二号"
        self.refused(ticket, "另一个游戏号")

    def test_taken_back(self):
        ticket = self.agree()
        nod.withdraw(ticket)
        nod.withdraw("没有这一张")
        self.refused(ticket, "没有给你点过头")

    def test_an_empty_list(self):
        with self.assertRaisesRegex(nod.Refused, "一只都没有"):
            self.agree(Sheet(items=()))

    def test_each_ticket_has_its_own_list(self):
        first, second = self.agree(), self.agree(Sheet("另一张", 1, ("丙",)))
        self.assertNotEqual(first, second)
        self.assertEqual("另一张", self.redeem(second)[0].digest)
        self.assertEqual("一张清单", self.redeem(first)[0].digest)

    def test_one_changed_word_is_noticed(self):
        _, one = self.redeem(self.agree())
        for change in (dict(plan="别的清单"), dict(count=20), dict(at=2000.), dict(nonce="再用一次"), dict(seal="0" * 64)):
            self.assertFalse(nod.genuine(replace(one, **change)), change)
        for fake in (None, "", SimpleNamespace(**vars(one))):
            self.assertFalse(nod.genuine(fake))

    def test_only_the_person_can_nod(self):
        """AI 通道、作业都不在界面线程里。"""
        got = []

        def other():
            for ask in (self.agree, lambda: nod.withdraw("随便")):
                try:
                    got.append(ask())
                except PermissionError as error:
                    got.append(str(error))
        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        self.assertEqual(["只有本人在界面上点了，才能照清单动仓库"] * 2, got)

    def test_only_the_interface_asks_for_one(self):
        """能点头的 agree() 只许在 src/ui/ 里叫；任务、作业、AI 通道里只有 redeem()、genuine()。"""
        for path in SRC.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            brought = {(node.module, one.name) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for one in node.names}
            used = {name for module, name in brought if module == "src.kibo.nod"}
            if ("src.kibo", "nod") in brought:
                used |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and getattr(node.value, "id", "") == "nod"}
            if "ui" not in path.relative_to(SRC).parts:
                self.assertLessEqual(used, {"redeem", "genuine", "Refused"}, path)


if __name__ == "__main__":
    unittest.main()
