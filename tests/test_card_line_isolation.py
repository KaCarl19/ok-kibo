"""纯合成字形。模拟跨行错序、单行异常和补读，不调用实际识别器。"""
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from src.kibo import card_evidence as cards
from src.kibo.card_menu import expected_rows

if __package__:
    from .test_card_evidence import _menu, _VALUES
else:
    from test_card_evidence import _menu, _VALUES


def glyph(value):
    gray = np.zeros((18, 14), np.uint8)
    cv2.putText(gray, str(value), (1, 15), cv2.FONT_HERSHEY_SIMPLEX, .55, 255, 1, cv2.LINE_AA)
    return cards._Line((28, 9, 42, 27), 1, cv2.threshold(gray, 120, 255, cv2.THRESH_BINARY)[1], gray)


def votes(value):
    return [[(str(value), .99)] * 8]


class CardLineIsolationTests(TestCase):
    def test_batch_reordering_cannot_move_a_digit_to_another_row(self):
        for badge, digits in ((True, (1, 2, 3, 4, 5)), (False, (8, 6, 9, 3, 0))):
            lines = [glyph(n) for n in digits]
            # 用输入视图本身辨认合成字形，不按调用先后给出答案。
            known = {tuple(view.tobytes() for view in cards._views(line)): n
                     for line, n in zip(lines, digits)}
            self.assertEqual(len(known), 5)
            for reverse in (False, True):
                sizes = []

                def recognize(images, *, cls, det):
                    self.assertFalse(cls or det)
                    sizes.append(len(images))
                    blocks = [known[tuple(view.tobytes() for view in images[i:i+8])]
                              for i in range(0, len(images), 8)]
                    if reverse:
                        blocks.reverse()
                    elif len(blocks) > 1:
                        blocks[0], blocks[1] = blocks[1], blocks[0]
                    return [[pair for n in blocks for pair in votes(n)[0]]]

                with self.subTest(badge=badge, reverse=reverse):
                    result = cards._numbers(lines, recognize, badge)
                    self.assertEqual(tuple(n.value for n in result), digits)
                    self.assertEqual(sizes, [8] * 5)
                    self.assertTrue(all(n.support == 8 and not n.conflict for n in result))

    def test_empty_lines_do_not_call_ocr_or_renumber_badges(self):
        reader = Mock(side_effect=[votes(2), votes(4)])
        empty = cards.NumberEvidence()
        self.assertEqual(cards._numbers([None] * 5, reader, True), (empty,) * 5)
        reader.assert_not_called()
        lines = (None, glyph(2), None, glyph(4), None)
        self.assertEqual(cards._numbers(lines, reader, True),
                         (empty, cards.NumberEvidence(2, 8), empty, cards.NumberEvidence(4, 8), empty))
        self.assertEqual(reader.call_count, 2)

    def test_bad_response_only_invalidates_its_own_row(self):
        class BackendError(Exception):
            pass

        lines = [glyph(n) for n in (1, 2, 3)]
        for bad in (None, [], [None], [dict()], [[("2", .99)] * 7], [[("2", .99)] * 9],
                    [[None] * 8], [[("2", float("nan"))] * 8], RuntimeError(), cv2.error(),
                    ValueError(), TypeError(), IndexError(), OSError(), BackendError()):
            for badge in (False, True):
                with self.subTest(bad=bad, badge=badge):
                    reader = Mock(side_effect=[votes(1), bad, votes(3)])
                    result = cards._numbers(lines, reader, badge)
                    self.assertEqual(result, (cards.NumberEvidence(1, 8), cards.NumberEvidence(conflict=True),
                                              cards.NumberEvidence(3, 8)))
                    self.assertEqual(reader.call_count, 3)

    def test_interruption_is_not_a_bad_reading(self):
        reader = Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            cards._numbers([glyph(1), glyph(2)], reader, True)
        reader.assert_called_once()

    def test_one_contradiction_survives_seven_agreeing_views(self):
        mixed = votes(6)
        mixed[0][-1] = ("8", .99)
        reader = Mock(side_effect=[votes(6), mixed, votes(6)])
        a, b, c = cards._numbers([glyph(6)] * 3, reader, False)
        self.assertEqual(a, cards.NumberEvidence(6, 8))
        self.assertEqual(a, c)
        self.assertEqual(b, cards.NumberEvidence(conflict=True))

    def test_badge_retry_uses_actual_position_and_never_retries_a_conflict(self):
        rows = expected_rows(3)
        absent = [[("", 0.)] * 8]
        reader = Mock(side_effect=[votes(1), votes(5), votes(3), absent, votes(5), votes(4)])
        result = cards._read_lines(_menu(), rows, 3, reader, True)
        self.assertEqual(tuple(n.value for n in result), (1, None, 3, 4, 5))
        self.assertEqual(tuple(n.conflict for n in result), (False, True, False, False, False))
        self.assertEqual([len(call.args[0]) for call in reader.call_args_list], [8] * 6)

    def test_amount_retry_preserves_single_digit_guards_and_weak_evidence(self):
        absent = [[("", 0.)] * 8]
        weak = [[("82", .99)] * 4 + [("", 0.)] * 4]
        guard = [[(tag[2] + "7" + tag[3], .99) for tag, _ in cards._guard_views(glyph(7))]]
        reader = Mock(side_effect=[weak, absent, absent, votes(1), votes(0), votes(326), absent, guard])
        result = cards._read_lines(_menu(), expected_rows(3), 3, reader, False)
        self.assertEqual(tuple(n.value for n in result), (None,) + _VALUES[1:])
        self.assertEqual(result[0], cards.NumberEvidence(support=4))
        self.assertEqual(result[2], cards.NumberEvidence(7, 48, guarded=True))
        self.assertEqual([len(call.args[0]) for call in reader.call_args_list], [8] * 7 + [48])
