"""中文说明换行用实际字宽，不能拆开数字和单位，也别让最后一个字落单。"""
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextLayout
from PySide6.QtWidgets import QLabel

from tests import _floating_env as env

load_tests = env.own_process(__name__)


def lines(text, font, width):
    """按 Qt 真的会画出的分行来查，不只看字符串里加了什么。"""
    result = []
    for paragraph in text.split("\n"):
        layout = QTextLayout(paragraph, font)
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(width)
            row = paragraph[line.textStart():line.textStart() + line.textLength()]
            result.append(row.replace("\u2060", "").replace("\xa0", " ").strip())
        layout.endLayout()
    return result


class Breaks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env.app()

    def label(self, source, size=14):
        from src.ui.panels import Text
        label = Text(source)
        font = label.font()
        font.setPixelSize(size)
        label.setFont(font)
        self.addCleanup(label.deleteLater)
        return label

    def test_numbers_travel_with_units(self):
        for size in (13, 20):
            for value in ("43 分钟", "1.5 小时", "120米", "27 只", "5 次", "12 段"):
                with self.subTest(size=size, value=value):
                    source = "大约还要" + value + "才能到达"
                    label = self.label(source, size)
                    width = label.fontMetrics().horizontalAdvance("大约还要" + value[:-1]) + 1
                    self.assertFalse(any(value in line for line in lines(source, label.font(), width)))
                    shown = label.display_text(width)
                    self.assertTrue(any(value in line for line in lines(shown, label.font(), width)), shown)
                    self.assertEqual(source, label.text())
                    self.assertEqual(source, QLabel.text(label))

    def test_last_character_and_punctuation(self):
        for ending in ("", "。", "！」"):
            label = self.label("发现了新的奇波" + ending)
            width = label.fontMetrics().horizontalAdvance("发现了新的奇" + ending) + 1
            shown = label.display_text(width)
            self.assertEqual(["发现了新的", "奇波" + ending], lines(shown, label.font(), width))
            self.assertEqual(label.text(), label.display_text(1200))

    def test_uses_current_text_and_font(self):
        label = self.label("先自己打开游戏")
        width = label.fontMetrics().horizontalAdvance("先自己打开游") + 1
        self.assertEqual(["先自己打开", "游戏"], lines(label.display_text(width), label.font(), width))
        font = label.font()
        font.setPixelSize(10)
        label.setFont(font)
        self.assertEqual(label.text(), label.display_text(width))
        label.setText("首页\n下一步")
        self.assertEqual("首页\n下一步", label.display_text(width))

    def test_stop_key_stays_with_the_verb(self):
        for key in (" F9", "F10"):
            label = self.label("也可以随时按" + key + "。")
            width = label.fontMetrics().horizontalAdvance("也可以随时按") + 1
            self.assertEqual(["也可以随时", "按" + key + "。"], lines(label.display_text(width), label.font(), width))

    def test_long_word_in_one_paragraph_does_not_spoil_the_next(self):
        label = self.label("WindowsUpdate\n\n先自己打开游戏")
        width = label.fontMetrics().horizontalAdvance("先自己打开游") + 1
        shown = label.display_text(width)
        self.assertTrue(shown.startswith("WindowsUpdate\n\n"))
        self.assertEqual(["先自己打开", "游戏"], lines(shown.split("\n")[-1], label.font(), width))

    def test_quantity_wider_than_a_column_can_still_wrap(self):
        label = self.label("43 分钟")
        width = label.fontMetrics().horizontalAdvance("分钟") + 1
        self.assertEqual(label.text(), label.display_text(width))

    def test_native_selection_and_rich_text_unchanged(self):
        label = self.label("大概还要 32 分钟，先估的")
        width = label.fontMetrics().horizontalAdvance("大概还要 32 分") + 1
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.assertEqual(label.text(), label.display_text(width))
        label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        label.setTextFormat(Qt.TextFormat.RichText)
        self.assertEqual(label.text(), label.display_text(width))
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(False)
        self.assertEqual(label.text(), label.display_text(width))

    def test_height_fits_extra_line(self):
        label = self.label("大约还要43 分钟才能到达")
        width = label.fontMetrics().horizontalAdvance("大约还要43 分") + 1
        rows = lines(label.display_text(width), label.font(), width)
        self.assertGreater(len(rows), len(lines(label.text(), label.font(), width)))
        self.assertGreaterEqual(label.heightForWidth(width), len(rows) * label.fontMetrics().lineSpacing() - 1)
        label.resize(width, label.heightForWidth(width))
        self.assertFalse(label.grab().isNull())
