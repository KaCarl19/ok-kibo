"""功能包装上以后：卡住、断在半路、文件被占着、主程序换版、缺资料。造包的办法和 test_modules 共用。"""
from concurrent.futures import ThreadPoolExecutor
import errno
from pathlib import Path
import shutil
from threading import Event
import unittest
from unittest.mock import patch

from src.kibo import data_pack
from src.kibo import modules as m
from tests import test_modules as base

CODE = base.CODE
WAITS = CODE.replace("answer + self.value", "answer + (self.value() if callable(self.value) else self.value)")
RAISES = CODE.replace("self.value = setup.value", "raise ERROR")


class Life(unittest.TestCase):
    swap, package = base.Modules.swap, base.Modules.package
    install, value = base.Modules.install, base.Modules.value

    def setUp(self):
        base.Modules.setUp(self)
        self.swap(m, "_disabled", set())

    def restart(self):
        """软件重开一次：内存里记着的都没了，盘上的还在。"""
        m.release_all()
        m._disabled.clear()

    def hang(self, call, during):
        """让一次调用停在半路，趁这时做 during。"""
        entered, finish = Event(), Event()

        def wait():
            entered.set()
            finish.wait(20)
            return 0

        with ThreadPoolExecutor(max_workers=2) as pool:
            task = pool.submit(call, wait)
            try:
                self.assertTrue(entered.wait(5))
                return pool.submit(during).result(8), task
            finally:
                finish.set()

    # ---- 卡住、太慢 ----

    def test_a_hung_module_does_not_hold_up_the_rest(self):
        self.install(code=WAITS)
        handle = m.load("daily")

        def during():
            self.assertEqual(m.state("daily")["current"], "1.0.0")
            self.assertEqual(m.state("battle")["current"], "")
            self.install("2.0.0")
            m.release_all()                     # 退出软件时也走这一句
            return True

        self.assertTrue(self.hang(lambda wait: handle.make({"value": wait}).report(), during)[0])

    def test_giving_up_on_a_hung_version_goes_back_and_ignores_the_late_answer(self):
        self.install()
        self.install("2.0.0", WAITS)
        handle = m.load("daily")
        self.assertEqual(m.give_up("daily"), "")            # 没有卡住就什么也不做

        def during():
            words = m.give_up("daily")
            with self.assertRaisesRegex(m.Trouble, "重开"):  # 那一下还没回来，别让人干等
                m.load("daily")
            return words

        words, late = self.hang(lambda wait: handle.make({"value": wait}).report(), during)
        self.assertRegex(words, "没有反应.*退回")
        with self.assertRaises(m.Trouble):
            late.result(5)
        self.assertEqual(m.state("daily")["current"], "1.0.0")
        self.assertEqual(self.value(), 1)

    def test_late_answer_is_still_ignored_after_reinstalling(self):
        """卡住、作废、他马上又装了一遍，这时先前那一下才回来：不收，也不连累刚装好的。"""
        for i, late in enumerate((WAITS, WAITS.replace("return dict(rows", "if self.value:\n            self.value()\n            raise ERROR\n        return dict(rows"),
                                  WAITS.replace("return (Intent(),)", "self.value and self.value()\n        return (Intent(),)"))):
            with self.subTest(i=i):
                self.swap(m, "ROOT", self.tmp / f"r{i}")
                self.root = m.ROOT
                self.install()
                self.install("2.0.0", late)
                handle = m.load("daily")
                call = (lambda s: s.see(None)) if i == 2 else (lambda s: s.report())

                def during():
                    m.give_up("daily")
                    self.install("2.0.0", late)

                task = self.hang(lambda wait: call(handle.make({"value": wait})), during)[1]
                with self.assertRaises(m.Trouble):
                    task.result(5)
                self.assertEqual(m.state("daily")["current"], "2.0.0")
                self.assertEqual(self.value(), 2)

    def test_closing_the_software_midway_does_not_blame_the_new_version(self):
        self.install()
        self.install("2.0.0", CODE.replace("self.value = setup.value", "self.value = setup.value() if setup.value else 0"))
        handle = m.load("daily")

        def during():
            self.assertTrue((self.root / "daily/opening").exists())
            m.release_all()
            self.assertFalse((self.root / "daily/opening").exists())    # 留着的话，下次就当成它把软件带倒了

        task = self.hang(lambda wait: handle.make({"value": wait}), during)[1]
        with self.assertRaises(m.Trouble):
            task.result(5)
        self.restart()
        self.assertEqual(m.state("daily"), {"current": "2.0.0", "previous": "1.0.0"})
        self.assertEqual(self.value(), 2)

    def test_installing_does_not_hold_up_a_running_session(self):
        self.install()
        session = m.load("daily").make({})
        entered, finish = Event(), Event()

        def slow(label):
            entered.set()
            finish.wait(20)

        with ThreadPoolExecutor(max_workers=2) as pool, patch.object(m, "_checkpoint", slow):
            task = pool.submit(self.install, "2.0.0")
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(len(pool.submit(session.see, None).result(4)), 1)
            finally:
                finish.set()
            task.result(20)
        session.close()
        self.assertEqual(self.value(), 2)

    def test_a_version_that_took_the_software_down_is_not_opened_again(self):
        self.install()
        self.install("2.0.0")
        for where in ("load", "make"):
            handle = m.load("daily") if where == "make" else None
            # 真的闪退时，后面的收尾一句都不会走
            with patch.object(m, "_opened", lambda key: None):
                handle.make({}) if handle else m.load("daily")
            self.restart()
            with self.assertRaisesRegex(m.Trouble, "上次.*退回"):
                m.load("daily")
            self.assertEqual(self.value(), 1)
            self.restart()
            self.install("2.0.0")
        self.assertEqual(self.value(), 2)
        self.restart()
        self.assertEqual(self.value(), 2)       # 正常退出的不算

    def test_slow_start_is_not_counted_as_slow_answers(self):
        self.install()
        handle = m.load("daily")
        with patch.object(m, "_clock", side_effect=[0, 12, 20, 32, 40, 52, 60, 72]):
            for _ in range(4):
                handle.make({})
        self.assertEqual(self.value(), 1)

    # ---- 断在半路、被占着、坏了 ----

    def test_reinstalling_mends_a_damaged_version(self):
        self.install()
        where = self.root / "daily/1.0.0/ok_kibo_daily/answer.py"
        for damage in (lambda: where.write_bytes(bytes(where.stat().st_size)), where.unlink,
                       lambda: shutil.rmtree(where.parent), lambda: shutil.rmtree(where.parents[1])):
            damage()
            self.restart()
            with self.assertRaisesRegex(m.Trouble, "损坏.*重新安装"):
                m.load("daily")
            self.install()                      # 不用重开软件，装完就能用
            self.assertEqual(self.value(), 1)

    def test_reinstalling_works_after_both_records_are_damaged(self):
        self.install()
        for name in ("state.json", "state.bak"):
            (self.root / name).write_bytes(b"\0" * 40)
        with self.assertRaisesRegex(m.Trouble, "重新安装"):
            m.load("daily")
        self.install()
        self.assertEqual(self.value(), 1)

    def test_a_file_in_use_never_changes_the_version(self):
        self.install()
        self.install("2.0.0")
        opened = Path.open
        self.swap(data_pack.time, "sleep", lambda seconds: None)
        for name in ("state.json", "answer.py"):
            for times, works in ((2, True), (99, False)):
                left = [times]

                def held(path, *args, **kwargs):
                    if path.name == name and left[0]:
                        left[0] -= 1
                        raise PermissionError(errno.EACCES, "占着")
                    return opened(path, *args, **kwargs)

                with self.subTest(name=name, times=times):
                    with patch.object(Path, "open", held):
                        if works:
                            m.load("daily")
                        else:
                            with self.assertRaisesRegex(m.Trouble, "占用"):
                                m.load("daily")
                    self.assertEqual(m.state("daily"), {"current": "2.0.0", "previous": "1.0.0"})
                    self.restart()
        self.assertEqual(self.value(), 2)

    def test_goes_back_to_the_version_that_worked(self):
        self.install()
        m.load("daily").make({}).close()
        self.install("2.0.0")                   # 装了没跑过就又来了新的
        self.install("3.0.0", CODE + "\nraise ValueError")
        with self.assertRaisesRegex(m.Trouble, "退回"):
            m.load("daily")
        self.assertEqual(self.value(), 1)

    def test_leftovers_of_a_cut_install_are_cleared(self):
        old, new = self.root / ".install-old", self.root / ".install-new"
        for folder in (old, new):
            folder.mkdir(parents=True)
            (folder / "x").write_bytes(b"x")
        base.os.utime(old, (1, 1))
        self.install()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())           # 可能是另一个软件正在装的，先不动

    def test_says_when_the_disk_or_memory_is_full(self):
        for error, words in ((OSError(errno.ENOSPC, ""), "硬盘"), (MemoryError(), "内存")):
            with patch.object(m, "_put", side_effect=error), self.assertRaisesRegex(m.Trouble, words):
                self.install()

    # ---- 主程序或资料换版 ----

    def test_not_matching_the_software_is_said_and_keeps_the_version(self):
        self.install()
        self.install("2.0.0", amend=lambda c, f: c.update(
            min_app="1.9.0", needs_game_data=True, game_version="game"))
        for change, words in (({"APP_VERSION": "1.8.0"}, "软件版本太旧"), ({"GAME_VERSION": ""}, "资料"),
                              ({"GAME_VERSION": "other"}, "资料"), ({"API": 2}, "更新这项功能"),
                              ({"API": 0}, "更新软件")):
            with self.subTest(change=change):
                with patch.multiple(m, **change), self.assertRaisesRegex(m.Trouble, words):
                    m.load("daily")
                self.assertEqual(m.state("daily"), {"current": "2.0.0", "previous": "1.0.0"})
                self.assertEqual(self.value(), 2)       # 对上了马上就能用，不用重开

    def test_download_says_when_the_software_is_too_old(self):
        from tests.module_catalogue import setup, signed
        setup(self)
        raw = base.archive(amend=lambda c, f: c.update(min_app="9.0.0"))
        offer = dict(name="daily", version="1.0.0", notes="", size=len(raw), sha256=base.digest(raw),
                     urls=["https://example.invalid/v1"])
        m.look(lambda *_: signed(self, dict(offer, min_app="9.0.0")))
        with self.assertRaisesRegex(m.Trouble, "软件版本太旧"):
            m.get(lambda *_: raw, "daily")

    def test_beta_software_has_a_version(self):
        for name in ("APP_VERSION", "GAME_VERSION"):
            self.swap(m, name, "")
        for told, version in (("v1.3.0-beta.2", "1.3.0"), ("v1.3.0", "1.3.0"), ("1.3.0", "1.3.0"), ("dev", "0.0.0")):
            m.configure(told, "game")
            self.assertEqual((m.APP_VERSION, m.GAME_VERSION), (version, "game"))

    # ---- 缺资料 ----

    def test_missing_data_is_not_the_modules_fault(self):
        self.install()
        for version, error in (("2.0.0", "FileNotFoundError(2, 'x')"), ("3.0.0", "ValueError('不是同一版')")):
            self.install(version, RAISES.replace("ERROR", error))
            handle = m.load("daily")
            for _ in range(2):                  # 补上资料就能接着用，所以不停用、不退版
                with self.assertRaisesRegex(m.Trouble, "资料"):
                    handle.make({})
            self.assertEqual(m.state("daily")["current"], version)

    # ---- 四个仓库里现在写着的 ----

    def test_battle_may_answer_with_its_own_kind_of_tuple(self):
        code = CODE.replace("class Step:", "class Answer(tuple):\n    frame_t = 5.\n\nclass Step:")
        self.install(code=code.replace("return (Intent(),)", "return Answer(view)"))
        handle = m.load("daily")
        plan = handle.part("Intent")()
        answer = handle.make({}).see((plan,))
        self.assertEqual((answer, answer.frame_t), ((m.Intent(),), 5.))     # 抄成主程序自己的，画面时刻还在
        for view in ((1,), (plan, "x")):        # 里面装的不对照样不收
            with self.assertRaisesRegex(m.Trouble, "结果不对|出了问题|结束"):
                handle.make({}).see(view)

    def test_only_plain_data_kinds_are_handed_out(self):
        self.install()
        handle = m.load("daily")
        view = handle.part("View")("画面", 1.)
        self.assertEqual((view.frame, view.words), ("画面", ()))
        for word in ("Job", "Setup", "answer", "没有", "Wish"):
            with self.assertRaises(m.Trouble):
                handle.part(word)
        m.release_all()
        with self.assertRaises(m.Trouble):
            handle.part("View")

    def test_harmless_forms_the_real_modules_use(self):
        for name, file, source in (
                ("events", "a.py", "from numpy import ndarray, uint8\nfrom cv2 import connectedComponentsWithStats"),
                ("events", "__init__.py", "API = 1\nqueue.remove(first)"),
                ("daily", "fusion.py", "text.replace('分钱', '钱')"),
                ("daily", "journal.py", "class J:\n def __init__(self, write): self.write = write\n def go(self): return self.write(1, {})")):
            with self.subTest(source=source):
                m.check_code(name, file, source, set())
        for source in ("from numpy import load", "from cv2 import imwrite as w", "from numpy import _x", "from cv2 import *",
                       "p.replace(q)", "p.replace(*q)", "p.replace(target=q)", "import random\nrandom._os.replace('a', 'b')",
                       "f = p.replace", "f = p.remove", "file.write('x')", "self.write = 1"):
            with self.subTest(source=source), self.assertRaises(m.Trouble):
                m.check_code("daily", "fusion.py", source, set())


if __name__ == "__main__":
    unittest.main()
