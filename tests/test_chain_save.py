"""做到哪了随时存一份：写到一半断了读得回来，号被退出来过的绝不接着做。"""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import chain_save as cs, kicked


def state(**more):
    return {"id": "甲", "list": {"items": [{"kind": "hunt"}]}, "index": 1, "progress": {"minutes": 20}, "hours_left": 2.5, "deadline": 1000., "rescues": 1, "restarts": 0, **more}


class Case(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory()
        self.addCleanup(room.cleanup)
        self.folder = Path(room.name) / "user_data" / "unattended"
        self.folder.parent.mkdir()

    def save(self, account="", **more):
        return cs.save(state(**more), account, self.folder, now=lambda: 50.)

    def load(self, account=None):
        return cs.load(account, self.folder)


class RoundTrip(Case):
    def test_comes_back_as_it_was(self):
        self.assertEqual("none", self.load().why)
        self.assertTrue(self.save("号一", more="别的也留着"))
        saved = self.load("号一")
        self.assertEqual(("", "号一", 50., False), (saved.why, saved.account, saved.at, saved.older))
        self.assertEqual({**cs.STATE, **state(more="别的也留着")}, saved.state)

    def test_half_written(self):
        """新的那份断在一半、全是零、空的：读回上一回的。"""
        self.save(index=1)
        self.save(index=2)
        whole = (self.folder / cs.FILE).read_bytes()
        for broken in (whole[:-9], b"\0" * len(whole), b"", b"[]", b'{"version": 1}'):
            (self.folder / cs.FILE).write_bytes(broken)
            saved = self.load()
            self.assertEqual(("", 1, True), (saved.why, saved.state["index"], saved.older), broken[:20])
        (self.folder / cs.OLD).write_bytes(b"{")
        self.assertEqual("broken", self.load().why)

    def test_a_broken_one_does_not_wipe_the_good_one(self):
        self.save(index=1)
        self.save(index=2)
        (self.folder / cs.FILE).write_bytes(b"{")
        with patch.object(cs, "_write", side_effect=self.only_the_first(cs._write)):
            self.assertFalse(self.save(index=3))
        self.assertEqual(1, self.load().state["index"])

    @staticmethod
    def only_the_first(write):
        def wrote(path, text):
            if path.name == cs.FILE:
                raise OSError("磁盘满了")
            write(path, text)
        return wrote

    def test_cut_anywhere_while_saving(self):
        """每一次落盘、每一次换名字的时候断掉：读回来的不是新的就是上一回的，不会没有、不会错成别的。"""
        for name in ("fsync", "replace"):
            for step in range(1, 5):
                with self.subTest(name=name, step=step):
                    cs.clear(self.folder)
                    self.save(index=1)
                    self.save(index=2)
                    calls = iter(range(1, 99))
                    real = getattr(os if name == "fsync" else cs, name)

                    def cut(*args, **more):
                        if next(calls) >= step:
                            raise OSError("断电")
                        return real(*args, **more)
                    with patch.object(cs.os if name == "fsync" else cs, name, cut):
                        self.save(index=3)
                    saved = self.load()
                    self.assertEqual("", saved.why)
                    self.assertIn(saved.state["index"], (2, 3))

    def test_another_list_does_not_come_back(self):
        """换了一张单子，新的那份坏了：不许读回上一张。"""
        self.save(index=5)
        self.save(id="乙", index=0)
        (self.folder / cs.FILE).write_bytes(b"")
        self.assertEqual(("乙", 0), (self.load().state["id"], self.load().state["index"]))

    def test_nonsense_is_not_saved(self):
        self.save(index=1)
        for bad in ({"index": "二"}, {"index": -1}, {"index": True}, {"hours_left": "三"}, {"hours_left": float("nan")}, {"list": []}, {"progress": {"x": object()}}):
            self.assertFalse(self.save(**bad), bad)
        self.assertFalse(cs.save(None, folder=self.folder))
        self.assertEqual(1, self.load().state["index"])
        self.assertEqual([cs.FILE, cs.OLD], sorted(one.name for one in self.folder.iterdir()))

    def test_only_its_own_version(self):
        self.save()
        row = json.loads((self.folder / cs.FILE).read_text("utf-8"))
        for name in (cs.FILE, cs.OLD):
            (self.folder / name).write_text(json.dumps({**row, "version": cs.VERSION + 1}), "utf-8")
        self.assertEqual("version", self.load().why)
        self.assertTrue(self.save(index=0))
        self.assertEqual("", self.load().why)


class WhoMayGoOn(Case):
    def test_only_the_same_game_account(self):
        self.save("号一")
        self.assertEqual(["", "account", "account", ""], [self.load(one).why for one in ("号一", "号二", "", None)])
        self.save("")
        self.assertEqual("", self.load("号二").why, "存的时候没认出号来")

    def test_ended_and_halted(self):
        for key, why in (("ended", "ended"), ("halted", "halted")):
            self.save(index=1)
            self.save(**{key: "他按了停止"})
            self.assertEqual(why, self.load().why)
            (self.folder / cs.FILE).write_bytes(b"")
            self.assertEqual(why, self.load().why, "旧的那份不许说还能接着做")

    def test_kicked_for_good(self):
        """号被退出来过：再存多少次、坏了一份，都不许接着做；换一张新的单子才算。"""
        self.save()
        self.assertTrue(cs.mark_kicked("kicked", self.folder))
        self.assertEqual("kicked", self.load().why)
        self.save(index=2)
        self.save(index=3)
        self.assertEqual("kicked", self.load().why)
        (self.folder / cs.FILE).write_bytes(b"")
        self.assertEqual("kicked", self.load().why)
        self.save(id="乙")
        self.assertEqual("", self.load().why)

    def test_kicked_from_the_state(self):
        for why in cs.OUT:
            self.save(id=why, halted=why)
            self.assertEqual("kicked", self.load().why)
            self.save(id=why)
            self.assertEqual("kicked", self.load().why, "记号留着")

    def test_kicked_without_a_list(self):
        self.assertTrue(cs.mark_kicked("barred", self.folder))
        self.assertEqual("kicked", self.load().why)

    def test_what_kicked_py_wrote_counts_too(self):
        self.save()
        (self.folder.parent / cs.SIGNED_OUT).write_text("坏的也算", "utf-8")
        self.assertEqual("kicked", self.load().why)
        self.assertEqual(kicked.FILE, cs.FOLDER.parent / cs.SIGNED_OUT)
        self.assertEqual(set(cs.OUT), set(kicked.HOLDS))

    def test_clear(self):
        self.assertTrue(cs.clear(self.folder))
        self.save()
        self.save()
        self.assertTrue(cs.clear(self.folder))
        self.assertEqual([], list(self.folder.iterdir()))

    def test_clear_when_a_file_is_held(self):
        """正被占着、删不掉：里面已经写成完了，照样不会接着做。"""
        self.save()
        self.save()
        with patch.object(Path, "unlink", side_effect=PermissionError("占着")):
            self.assertTrue(cs.clear(self.folder))
        self.assertEqual("ended", self.load().why)

    def test_ids_differ(self):
        self.assertNotEqual(cs.new_id(), cs.new_id())


if __name__ == "__main__":
    unittest.main()
