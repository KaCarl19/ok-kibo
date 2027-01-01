"""「小工具」里的「手机上看」：开关、二维码认得出来、对数点头、配过的手机。服务用假的，不听任何端口。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_home_panels import Board, clipped, settle, space, words

load_tests = env.own_process(__name__)


class Panel(Board):
    def setUp(self):
        super().setUp()
        from src.kibo.phone.book import Book
        from src.ui import actions, phone_link
        from src.ui.panels import p_phone
        from src.ui.texts import t
        self.t, self.ui, self.actions, self.clock = t, p_phone, actions, 1000.
        self.link = phone_link.PhoneLink(Book(Path(self.enterContext(TemporaryDirectory())) / "phones.json"))
        self.enterContext(patch.object(phone_link, "_link", self.link))
        self.enterContext(patch.object(self.link, "_start", lambda: setattr(self.link, "state", "opening")))
        self.enterContext(patch.object(actions, "_now", lambda: self.clock))
        self.enterContext(patch.object(p_phone, "tell", lambda _widget, text: self.told.append(text)))
        self.told = []
        self.panel = self.put(p_phone.PhonePanel(), 420, 620)
        self.look()

    def look(self):
        self.panel.sync()
        settle()

    def on(self, address="192.168.100.105", choices=None):
        self.link.state, self.link.service, self.link.choices = "on", NS(url=f"http://{address}:8791/", address=address, close=lambda: None, cut=lambda: None), choices or (address,)
        self.look()

    def tap(self, button):
        self.clock += 1
        button.clicked.emit()
        settle()


class Says(Panel):
    def test_off_at_first(self):
        said = words(self.panel)
        self.assertFalse(self.panel.switch.isChecked())
        self.assertIn(self.t("phone.first"), said, "Windows 会弹框，打开以前就要说")
        self.assertIn(self.t("phone.plain"), said, "没有加密，打开以前就要说")
        self.assertFalse(self.panel.open.isVisible())

    def test_warning_about_no_lock_is_always_there(self):
        for state in ("off", "opening", "on", "no_net", "failed"):
            self.link.state = state
            self.look()
            self.assertIn(self.t("phone.plain"), words(self.panel), state)

    def test_each_state(self):
        for state in ("opening", "no_net", "failed"):
            self.link.state = state
            self.look()
            self.assertIn(self.t(f"phone.{state}"), words(self.panel))
            self.assertTrue(self.panel.switch.isChecked())
            self.assertFalse(self.panel.open.isVisible())
        self.on()
        said = words(self.panel)
        self.assertIn("http://192.168.100.105:8791/", said)
        for n in (1, 2, 3):
            self.assertIn(self.t(f"phone.why_{n}"), said)
        self.assertFalse(self.panel.pick_line.isVisible(), "只有一个地址，不用挑")

    def test_the_code_can_be_read(self):
        """真的拿认二维码的来认一遍，深浅界面都行。"""
        import cv2
        import numpy as np
        for address in ("192.168.1.5", "192.168.100.105", "10.0.0.2", "172.16.254.199"):
            self.on(address)
            picture = self.panel.code.grab().toImage().convertToFormat(__import__("PySide6.QtGui", fromlist=["QImage"]).QImage.Format.Format_RGB888)
            pixels = np.frombuffer(picture.constBits(), np.uint8).reshape(picture.height(), picture.bytesPerLine())[:, :picture.width() * 3].reshape(picture.height(), picture.width(), 3)
            pixels = cv2.copyMakeBorder(pixels, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=(23, 23, 30))
            text, *_ = cv2.QRCodeDetector().detectAndDecode(cv2.resize(pixels, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST))
            self.assertEqual(f"http://{address}:8791/", text)

    def test_nothing_is_cut_off(self):
        for _ in range(3):
            self.link.book.add("安卓手机")
        for size in ((640, 620), (420, 500), (360, 420), (320, 400)):
            for asks in (0, 3):
                with self.subTest(size=size, asks=asks):
                    self.panel.setGeometry(0, 0, *size)
                    self.link.pairing.clear()
                    for n in range(asks):
                        self.link.pairing.ask("安卓手机", f"192.168.1.{n}")
                    self.on("192.168.100.105", ("192.168.100.105", "10.0.0.2"))
                    self.assertEqual([], clipped(self.panel))
                    self.assertEqual(0, self.panel.area.horizontalScrollBar().maximum())


class Does(Panel):
    def test_switch(self):
        space(self.panel.switch)
        settle()
        self.assertEqual(("opening", True), (self.link.state, self.link.book.on))
        space(self.panel.switch)
        settle()
        self.assertEqual(("off", False), (self.link.state, self.link.book.on))

    def test_this_is_the_one(self):
        self.on()
        one = self.link.pairing.ask("iPhone", "192.168.1.9")
        two = self.link.pairing.ask("安卓手机", "192.168.1.10")
        self.look()
        said = words(self.panel)
        self.assertIn(f"{one.code[:3]} {one.code[3:]}", said)
        self.assertIn(f"{two.code[:3]} {two.code[3:]}", said)
        self.panel.knocks[1].yes.clicked.emit()
        self.assertEqual("wait", self.link.pairing.collect(two.ticket)[0], "刚露出来就点到的不算")
        self.tap(self.panel.knocks[1].yes)
        self.assertEqual("wait", self.link.pairing.collect(one.ticket)[0])
        self.assertEqual("yes", self.link.pairing.collect(two.ticket)[0])
        self.tap(self.panel.knocks[0].no)
        self.assertEqual("no", self.link.pairing.collect(one.ticket)[0])
        self.assertEqual(["安卓手机"], [phone.name for phone in self.link.book.phones])

    def test_another_one_slides_into_its_place(self):
        """上面那台刚没了，下一台补到同一个位置：手冲着上一台去的那一下不能算在它头上。"""
        self.on()
        one, two = self.link.pairing.ask("iPhone", "192.168.1.9"), self.link.pairing.ask("安卓手机", "192.168.1.10")
        self.look()
        self.tap(self.panel.knocks[0].no)
        self.assertEqual(two.id, self.panel.knocks[0].id)
        self.panel.knocks[0].yes.clicked.emit()
        self.assertEqual("wait", self.link.pairing.collect(two.ticket)[0])

    def test_too_late(self):
        self.on()
        self.link.pairing.ask("iPhone", "192.168.1.9")
        self.look()
        self.link.pairing.clear()
        self.tap(self.panel.knocks[0].yes)
        self.assertEqual([self.t("phone.late")], self.told)
        self.assertFalse(self.panel.knocks[0].isVisible())

    def test_paired_ones(self):
        self.on()
        self.assertIn(self.t("phone.none"), words(self.panel))
        keys = [self.link.book.add("iPhone"), self.link.book.add("iPhone")]
        self.link.book.touch(self.link.book.phones[0].id)
        self.look()
        rows = list(self.panel.rows.values())
        self.assertEqual(["iPhone", "iPhone 2"], [row.name.text() for row in rows])
        self.assertEqual(self.t("phone.watching"), rows[0].note.text())
        self.assertNotIn(self.t("phone.none"), words(self.panel))
        self.tap(rows[0].drop)
        self.assertEqual([self.t("phone.dropped")], self.told)
        self.assertIsNone(self.link.book.find(keys[0]))
        self.assertIsNotNone(self.link.book.find(keys[1]))
        self.assertEqual(1, len(self.panel.rows))

    def test_not_saved_is_said_and_can_be_tried_again(self):
        """删了、关了没写进盘，旧的那份也去不掉：照样马上断开，可是不能说一句「删掉了」就完。"""
        self.on()
        key = self.link.book.add("iPhone")
        self.link.book.put(on=True)
        self.look()
        self.assertFalse(self.panel.owed.isVisible())
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")), patch.object(self.link.book, "_wipe"):
            self.tap(next(iter(self.panel.rows.values())).drop)
            self.assertIsNone(self.link.book.find(key))
            self.assertEqual([self.t("phone.unsaved_drop")], self.told)
            self.assertIn(self.t("phone.unsaved_drop"), words(self.panel))
            space(self.panel.switch)
            settle()
            self.assertEqual("off", self.link.state)
            self.assertIn(self.t("phone.unsaved_off"), " ".join(words(self.panel)))
            self.tap(self.panel.again)
            self.assertTrue(self.panel.owed.isVisible())
            self.assertNotIn(self.t("phone.saved"), self.told)
            self.assertEqual([], clipped(self.panel))
        self.tap(self.panel.again)
        self.assertEqual(self.t("phone.saved"), self.told[-1])
        self.assertFalse(self.panel.owed.isVisible())
        from src.kibo.phone.book import Book
        again = Book(self.link.book.path)
        self.assertEqual((False, None), (again.on, again.find(key)))

    def test_the_old_file_was_taken_away(self):
        """写不进去、旧的那份删掉了：说清楚别的手机下次要重新配，还能再试；试成了就不用。"""
        self.on()
        lost, other = self.link.book.add("iPhone"), self.link.book.add("iPad")
        self.link.book.put(on=True)
        self.look()
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.tap(self.panel.rows[self.link.book.find(lost).id].drop)
            self.assertEqual([self.t("phone.unsaved_gone")], self.told)
            self.assertIn("重新配", self.told[0])
            self.assertTrue(self.panel.owed.isVisible())
            self.assertIn(self.told[0], words(self.panel))
            self.assertEqual([], clipped(self.panel))
            self.assertFalse(self.link.book.path.exists())
        self.tap(self.panel.again)
        self.assertEqual(self.t("phone.saved"), self.told[-1])
        self.assertFalse(self.panel.owed.isVisible())
        from src.kibo.phone.book import Book
        again = Book(self.link.book.path)
        self.assertIsNone(again.find(lost))
        self.assertIsNotNone(again.find(other))

    def test_other_addresses(self):
        self.on("192.168.1.5", ("192.168.1.5", "10.0.0.2"))
        self.assertTrue(self.panel.pick_line.isVisible())
        self.panel.pick.activated.emit(1)
        self.assertEqual(("10.0.0.2", True), (self.link.book.address, self.link._again))

    def test_resting(self):
        self.on()
        for _ in range(5):
            self.link.pairing.refuse(self.link.pairing.ask("iPhone", "192.168.1.9").id)
        self.look()
        self.assertIn(self.t("phone.rest", n=5), words(self.panel))


if __name__ == "__main__":
    unittest.main()
