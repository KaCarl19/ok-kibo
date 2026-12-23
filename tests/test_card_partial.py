"""全程在内存核对人工画面，不读取实机画面或库存。"""
from contextlib import nullcontext
from dataclasses import replace
from itertools import product
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import card_menu as menu, card_pages as pages
from src.kibo.patrol_mesh import apc_session

if __package__:
    from .test_card_pages import image, sample
else:
    from test_card_pages import image, sample


def group(start, offset=0):
    return tuple(zip(*(sample(image(n, start=offset), offset) for n in range(start, start+3))))


def change(items, index, value):
    return items[:index] + (value,) + items[index+1:]


def partial(data, index, mask, value):
    views, items = data
    rows = tuple(replace(item, counts=change(item.counts, index, value if (mask >> i) & 1 else None))
                 for i, item in enumerate(items))
    return pages.page(views, rows)


class PartialQuantities(TestCase):
    def test_no_hidden_disagreement_even_when_both_screens_drop_a_digit(self):
        before = group(1)
        for offset in (0, 1):
            after = group(4, offset)
            left = [partial(before, 4, mask, 7) for mask in range(1, 8)]
            right = [partial(after, 4-offset, mask, 8) for mask in range(1, 8)]
            for a, b in product(left, right):
                self.assertEqual(pages.compare(a, b), "unknown")
                self.assertEqual(pages.compare(b, a), "unknown")

    def test_missing_badges_and_partial_counts_can_only_veto(self):
        views, items = group(1)
        first = replace(items[0], slots=change(items[0].slots, 4, False),
                        counts=change(items[0].counts, 4, None), veto_counts=(None,)*4+(7224,))
        for change_value in (None, 7224):
            other = replace(items[1], counts=change(items[1].counts, 4, change_value))
            last = replace(other, fingerprint=items[2].fingerprint)
            result = pages.page(views, (first, other, last))
            self.assertIsNone(result.counts[4])
            self.assertFalse(result.badges[4] or result.verified_counts[4])
            self.assertEqual(menu.menu_quality((first, other, last))["verified_quantities"], 4)
            self.assertNotIn("7224", menu.describe_menu((first, other, last)))
        with self.assertRaises(menu.MenuProblem):
            pages.page(views, (first, *items[1:]))

    def test_bad_values_cannot_be_compared_as_missing(self):
        views, items = group(1)
        for value in (True, 0., -1, "1", 100000, float("nan")):
            rows = (replace(items[0], veto_counts=(value,)+(None,)*4), *items[1:])
            self.assertIsNone(menu.stable_menu(rows))
            self.assertEqual(menu.menu_quality(rows)["conflicts"], 1)
            with self.assertRaises(menu.MenuProblem):
                pages.page(views, rows)

    def test_verified_zero_is_distinct_from_an_unread_digit(self):
        views, items = group(1)
        a = partial((views, items), 0, 7, 0)
        b = partial(group(4), 0, 6, 1)
        self.assertTrue(a.verified_counts[0])
        self.assertFalse(pages.can_probe(a))
        self.assertEqual(pages.compare(a, b), "unknown")

    def session(self, *, obstruction=0, incomplete=False):
        frames = Mock()
        frames.clock.return_value = 10.
        images = [image(i) for i in range(1, 7)]
        frames.read.side_effect = ((img,) for img in images)
        readings = [sample(img)[1] for img in images]
        if incomplete:
            readings[0] = replace(readings[0], verified_counts=(True,)*4+(False,))
        results = [pages.snapshot(img) for img in images]
        if obstruction:
            results[obstruction-1] = menu.CardObstruction("遮挡")
        events = []
        with patch.object(apc_session, "connected", return_value=nullcontext((frames, Mock()))), \
                patch.object(apc_session, "verify_menu", side_effect=readings), \
                patch.object(pages, "snapshot", side_effect=results), patch.object(apc_session.time, "sleep"):
            message = apc_session.check_menu(None, compare=True, progress=events.append)
        self.assertIn("禁止投掷", message)
        self.assertNotIn("31", message)
        return message, frames.read.call_count, any("滚动一格" in event for event in events)

    def test_obstruction_keeps_readable_rows_but_ends_comparison(self):
        for n in (1, 2, 3, 4, 6):
            message, count, prompted = self.session(obstruction=n)
            self.assertIn("遮挡", message)
            self.assertIn("双重核实", message)
            self.assertNotIn("本屏五行", message)
            self.assertEqual((count, prompted), (3, False) if n <= 3 else (6, True))

    def test_weak_rows_do_not_prove_the_same_inventory(self):
        text, count, prompted = self.session(incomplete=True)
        self.assertTrue(prompted)
        self.assertEqual(count, 6)
        self.assertIn("核实不全", text)
        self.assertNotIn("本屏五行", text)
