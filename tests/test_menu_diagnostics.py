"""合成星结卡图与替身。行位置、数量和卡种身份分别核实。"""
from contextlib import nullcontext
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import card_menu as cards
from src.kibo.patrol_mesh import apc_session as session

if __package__:
    from .test_card_evidence import _menu, _Recognizer, _VALUES
    from .test_card_menu import distinct
else:
    from test_card_evidence import _menu, _Recognizer, _VALUES
    from test_card_menu import distinct


def reading():
    return cards.MenuRead((True,)*3+(False,)*2, (*_VALUES[:3], None, None), 3,
                          cards.expected_rows(3), diagnostic=True)


class MenuDiagnostics(TestCase):
    def test_geometry_alone_never_promotes_a_reading(self):
        for index in range(1, 6):
            image = _menu(selected=index)
            original = cards.verify_menu(image, _Recognizer())
            self.assertEqual(original.selected, index)
            self.assertEqual(original.counts, _VALUES)
            self.assertTrue(original.diagnostic)
            self.assertIsNone(original.wheel)
            self.assertFalse(original.can_probe(1))
            items = distinct(original, original, original)
            self.assertIsNone(cards.stable_menu(items))
            self.assertNotIn("三帧一致", cards.describe_menu(items))
            self.assertNotIn(str(_VALUES[1]), cards.describe_menu(items))

    def test_obscured_badges_do_not_borrow_visible_quantities(self):
        image = _menu()
        for top in cards.expected_rows(3)[3:]:
            image[top-16:top+17, 26:60] = 44
        original = cards.verify_menu(image, _Recognizer(badges=(1, 2, 3)))
        self.assertEqual(original.slots, reading().slots)
        self.assertEqual(original.counts, reading().counts)
        self.assertIsNone(original.wheel)
        self.assertTrue(original.diagnostic)
        items = distinct(original, original, original)
        result = cards.menu_quality(items)
        self.assertEqual(result["badges"], [3, 3, 3])
        self.assertEqual(result["agreed_badges"], 3)
        self.assertEqual(result["agreed_quantities"], 3)
        self.assertFalse(result["same_selection"] or result["same_counts"])
        message = cards.describe_menu(items)
        self.assertIn("编号 3/5，数量 3/5", message)
        self.assertIn("禁止投掷", message)

    def test_conflict_only_invalidates_the_affected_row(self):
        engine = _Recognizer()
        engine.changes[1, 8] = ("97", .98)
        first = cards.verify_menu(_menu(), engine)
        self.assertIsNone(first.counts[1])
        self.assertTrue(first.conflicts[1])
        other = cards.verify_menu(_menu(), _Recognizer())
        items = distinct(first, other, other)
        self.assertEqual(cards.menu_quality(items)["conflicts"], 1)
        self.assertIn("数量 4/5，1 行读数冲突", cards.describe_menu(items))
        self.assertIsNone(cards.stable_menu(items))

    def test_equal_totals_but_different_rows_use_intersection(self):
        first = reading()
        other = replace(first, slots=(False, True, True, True, False), counts=(None, 5, 7, 1, None))
        items = distinct(first, other, first)
        result = cards.menu_quality(items)
        self.assertEqual(result["badges"], [3]*3)
        self.assertEqual(result["quantities"], [3]*3)
        self.assertEqual((result["agreed_badges"], result["agreed_quantities"], result["conflicts"]), (2, 1, 1))
        self.assertNotIn(str(_VALUES[1]), cards.describe_menu(items))

    def test_missing_all_selections_and_inventories_never_counts_as_agreement(self):
        first = cards.MenuRead((True,)*5, (None,)*5)
        result = cards.menu_quality(distinct(first, first, first))
        self.assertFalse(result["same_selection"] or result["same_counts"])
        complete = replace(first, selected=2, rows=cards.expected_rows(2))
        items = distinct(complete, complete, complete)
        self.assertFalse(cards.menu_quality(items)["same_counts"])
        self.assertNotIn("三帧一致", cards.describe_menu(items))
        real_zeros = replace(complete, counts=(0,)*5)
        self.assertIn("三帧一致", cards.describe_menu(distinct(real_zeros, real_zeros, real_zeros)))

    def test_cannot_join_frames_across_menus_or_duplicates(self):
        item = reading()
        alternate = replace(item, selected=2, rows=cards.expected_rows(2))
        all_three = distinct(item, item, item)
        for items in (all_three[:2], [all_three[0]]*3, distinct(item, item, alternate),
                      distinct(item, item, replace(item, rows=())), distinct(item, item, replace(item, selected=True))):
            self.assertEqual(cards.menu_quality(items)["agreed_badges"], 0)
            with self.assertRaisesRegex(cards.MenuProblem, "禁止投掷"):
                cards.describe_menu(items)

    def test_bad_title_and_ambiguous_geometry_keep_separate_messages(self):
        image = _menu()
        for title in ("切换星结卡切换星结卡", "冒险地图", "切换星结卡购买", "切换星结卡确认使用",
                      "切换星结卡骑乘轮盘", "切换星结卡冒险地图"):
            with self.subTest(title=title), self.assertRaises(cards.MenuProblem):
                cards.verify_menu(image, _Recognizer(title=title))
        image[:] = 0
        with self.assertRaisesRegex(cards.MenuProblem, "唯一展开行"):
            cards.verify_menu(image, _Recognizer())

    def test_session_reports_partial_and_guarded_messages_without_printing_values(self):
        item = reading()
        frames = Mock()
        frames.clock.return_value = 9.
        frames.read.return_value = (object(),)
        with patch.object(session, "connected", return_value=nullcontext((frames, Mock()))), \
                patch.object(session, "verify_menu", side_effect=distinct(item, item, item)) as verify:
            progress = Mock()
            message = session.check_menu(None, progress=progress)
            self.assertIn("编号 3/5，数量 3/5", message)
            self.assertEqual(progress.call_count, 4)
            verify.side_effect = cards.MenuProblem("选卡行位置有冲突，禁止投掷。")
            with self.assertRaisesRegex(ValueError, "有冲突"):
                session.check_menu(None)
            verify.side_effect = ValueError("不得转出的文字")
            with self.assertRaisesRegex(ValueError, "完整菜单") as raised:
                session.check_menu(None)
            self.assertNotIn("不得转出", str(raised.exception))

