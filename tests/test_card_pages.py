"""合成滚轮前后的独立画面，只用内存中的虚拟星结卡。"""
from contextlib import nullcontext
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import card_pages as pages
from src.kibo.capture_cards import Card, CardWheel
from src.kibo.card_menu import MenuProblem, MenuRead, expected_rows
from src.kibo.patrol_mesh import apc_session

if __package__:
    from .card_fixtures import inventory
else:
    from card_fixtures import inventory


class InventoryTests(TestCase):
    def setUp(self):
        self.cards = (Card("甲", "standard", 2, 20), Card("乙", "standard", 2, 16),
                      Card("丙", "standard", 2, 6), Card("金", "gold", 4, 200),
                      Card("彩", "rainbow", 5, 800), Card("丁", "standard", 1, 3),
                      Card("戊", "standard", 1, 9))
        self.wheel = inventory(self.cards, "戊")

    def test_best_is_on_last_page_never_add_overlapping_counts(self):
        self.assertEqual(self.wheel.cards, self.cards)
        self.assertEqual(self.wheel.preferred(), self.cards[-1])
        self.assertTrue(self.wheel.ready_for_capture(9))
        for key in ("甲", "丁", "彩"):
            self.assertFalse(inventory(self.cards, key).ready_for_capture(9))
        first = CardWheel(self.cards[:5], "甲", True)
        self.assertTrue(first.ready())
        self.assertFalse(first.ready_for_capture(20))
        self.assertIsNone(CardWheel.from_pages(self.wheel.pages[:1]))

    def test_missing_edges_replays_wrong_equipment_and_mixed_revisions(self):
        a, b, c = self.wheel.pages
        for attempt in ((), None, [a,b,c], (b,c), (a,b), (a,c,b), (a,b,b,c),
                        (replace(a, first=False), b, c), (a,b,replace(c, last=1)),
                        (a,b,replace(c, offset=6)), (a,b,replace(c, last=False))):
            self.assertIsNone(CardWheel.from_pages(attempt))
        for field in (dict(offset=True), dict(offset=0), dict(offset=5), dict(batch=True),
                      dict(batch=2), dict(verified=1), dict(verified=False), dict(unfiltered=False),
                      dict(revision="变更"), dict(sample=1), dict(equipped="甲"), dict(last=True),
                      dict(cards=b.cards[:-1]), dict(cards=b.cards[::-1])):
            with self.subTest(field=field):
                self.assertIsNone(CardWheel.from_pages((a,replace(b, **field),c)))

    def test_reject_stale_identity_and_inventory(self):
        a, b, c = self.wheel.pages
        for change in (dict(key="另一个"), dict(kind="gold"), dict(count=2), dict(rarity=1),
                       dict(rarity=2.), dict(count=True)):
            changed = replace(b, cards=(replace(b.cards[0], **change), *b.cards[1:]))
            self.assertIsNone(CardWheel.from_pages((a,changed,c)))
        self.assertIsNone(inventory((*self.cards[:-1], self.cards[0]), "甲"))
        self.assertFalse(replace(self.wheel, cards=self.cards[::-1]).ready_for_capture(9))
        self.assertFalse(replace(self.wheel, pages=()).ready_for_capture(9))

    def test_shortcut_ids_must_independently_match_even_for_equal_counts(self):
        group = (self.cards[0], replace(self.cards[1], count=20), *self.cards[2:5])
        menu = MenuRead((True,)*5, tuple(c.count for c in group), 1, expected_rows(1),
                        wheel=inventory(group, "甲"), identities=tuple(c.key for c in group), verified_counts=(True,)*5)
        self.assertTrue(menu.can_probe(1))
        self.assertFalse(replace(menu, verified_counts=()).can_probe(1))
        self.assertFalse(replace(menu, verified_counts=(True,False,True,True,True)).can_probe(1))
        self.assertFalse(replace(menu, identities=("乙","甲","丙","金","彩")).can_probe(1))
        self.assertFalse(replace(menu, identities=()).can_probe(1))
        self.assertFalse(replace(menu, wheel=CardWheel(group, "甲", True)).can_probe(1))


def image(seq, selected=1, start=0, height=1080, order=None):
    frame = np.full((1080,1920,3), 34, np.uint8)
    frame[:5, -5:] = seq
    for i, row in enumerate(expected_rows(selected), 1):
        col, r = (141,34) if i == selected else (127,27)
        number = start+i if order is None else order[i-1]
        pattern = np.random.default_rng(number).integers(18, 185, (9,9,3), dtype=np.uint8)
        frame[row-6-r:row-6+r, col-r:col+r] = cv2.resize(pattern, (2*r, 2*r))
        if i == selected:
            frame[row-39:row+28, 97:102] = 252
            frame[row-39:row+28, 168:173] = 252
    return cv2.resize(frame, (height*16//9, height))


def sample(frame, offset=0):
    view = pages.snapshot(frame)
    item = MenuRead((True,)*5, tuple(range(30+offset,35+offset)), view.selected,
                    expected_rows(view.selected), view.fingerprint, verified_counts=(True,)*5)
    return view, item


def group(seq, selected=1, start=0, height=1080, order=None):
    return pages.page(*zip(*(sample(image(i, selected, start, height, order), start)
                             for i in range(seq, seq+3))))


class ReadOnlyTests(TestCase):
    def test_exclusions_and_identity_cannot_disappear_during_diagnosis(self):
        images = [image(i) for i in range(3)]
        views, readings = zip(*(sample(pic) for pic in images))
        first = group(5)
        for changes in (dict(excluded_rows=(False, True, False, False, True)),
                        dict(identities=("甲", "乙", "丙", "丁", "戊"))):
            changed = replace(readings[1], **changes)
            with self.assertRaises(MenuProblem):
                pages.page(views, (readings[0], changed, readings[2]))
            other = pages.page(views, tuple(replace(r, **changes) for r in readings))
            self.assertEqual(pages.compare(first, other), "unknown")
            if "excluded_rows" in changes:
                self.assertFalse(pages.can_probe(other))
        self.assertFalse(pages.can_probe(group(6, 4)))
        self.assertFalse(pages.can_probe(group(7, 5), reverse=True))
        self.assertFalse(pages.can_probe(replace(first, views=(first.views[0],) * 3)))

    def test_concentrated_changes_are_not_just_highlight_motion(self):
        # 低于单点的形态学阈值，但同一个局部发生多点变化。
        rng = np.random.default_rng(303)
        base = rng.uniform(-1., 1., (40, 40, 3)).astype(np.float32)
        self.assertTrue(pages._consistent(base, base+.01))
        for x,y in ((7,8),(19,25),(30,12)):
            modified = base.copy()
            modified[y:y+2, x:x+2] += .7
            for a,b in ((base,modified), (modified,base)):
                self.assertTrue(pages._local_change(a,b))
                self.assertFalse(pages._consistent(a,b))
        # 相同残差能量若由全图轻微亮度变化造成则不能判为换图案。
        self.assertFalse(pages._local_change(base, base*1.07+.02))

    def test_stationary_pointer_and_similar_color_are_not_identity(self):
        overlay = image(1)
        y = expected_rows(1)[1]-6
        cv2.rectangle(overlay, (123,y-6), (131,y+6), (4,)*3,-1)
        cv2.rectangle(overlay, (125,y-4), (129,y+4), (254,)*3,-1)
        with self.assertRaisesRegex(MenuProblem, "遮挡"):
            pages.snapshot(overlay)
        original = pages.snapshot(image(2))
        recolored = image(3, 2)
        y = expected_rows(2)[2]-6
        area = recolored[y-27:y+27,100:154]
        area[:] = np.clip(area.astype(float)+[12, 0, -5],0,255)
        self.assertEqual(pages.difference(original,pages.snapshot(recolored)), "unknown")

    def test_highlight_vs_scroll_and_full_page_change(self):
        for height in (720, 1080, 1440):
            a = group(1, height=height)
            self.assertTrue(pages.can_probe(a))
            for selection, offset, expected, reverse in (
                    (1,0,"same","same"), (2,0,"down","up"), (1,1,"forward","backward"),
                    (3,0,"unknown","unknown"), (1,5,"unknown","unknown")):
                b = group(5, selection, offset, height)
                self.assertEqual(pages.compare(a, b), expected)
                self.assertEqual(pages.compare(b, a), reverse)
                self.assertFalse(b.executable)

    def test_repeats_conflicts_stale_views_and_edge(self):
        a = group(1)
        self.assertEqual(pages.compare(a, group(3)), "unknown")
        self.assertEqual(pages.compare(a, group(5, 2, order=(1,3,2,4,5))), "unknown")
        self.assertFalse(pages.can_probe(group(5, 5)))
        self.assertFalse(pages.can_probe(group(5, order=(1,1,3,4,5))))
        self.assertFalse(pages.can_probe(replace(a, counts=(None,*a.counts[1:]))))
        self.assertEqual(pages.compare(a, replace(group(5,2), counts=(90,*a.counts[1:]))), "unknown")
        for seq in ((1,1,2), (1,2,3)):
            views, items = zip(*(sample(image(i, 2 if i==3 else 1)) for i in seq))
            with self.assertRaises(MenuProblem):
                pages.page(views,items)

    def test_same_connection_six_verified_frames_no_input(self):
        for selected, offset, message in ((1, 0, "本屏"), (2, 0, "高亮下移"), (1, 1, "列表向上滚动")):
            frames = Mock()
            frames.clock.return_value = 10.
            images = [image(i) for i in range(1,4)]+[image(i, selected, offset) for i in range(4,7)]
            frames.read.side_effect = ((img,) for img in images)
            readings = [sample(img, 0 if i<3 else offset)[1] for i,img in enumerate(images)]
            events = []
            with patch.object(apc_session, "connected", return_value=nullcontext((frames, Mock()))) as connect, \
                    patch.object(apc_session, "verify_menu", side_effect=readings), patch.object(apc_session.time, "sleep"):
                result = apc_session.check_menu(None, compare=True, progress=events.append)
            self.assertEqual(connect.call_count, 1)
            self.assertEqual(frames.read.call_count, 6)
            self.assertTrue(any("左侧" in event for event in events))
            self.assertIn(message, result)
            self.assertIn("禁止投掷", result)
            self.assertNotIn("31",result)

    def test_cancel_during_scroll_drops_first_page(self):
        frames = Mock()
        frames.clock.return_value = 3.
        frames.read.side_effect = ((image(i),) for i in (1,2,3))
        with patch.object(apc_session, "connected", return_value=nullcontext((frames, Mock()))), \
                patch.object(apc_session, "verify_menu", side_effect=lambda img, ocr: sample(img)[1]), \
                patch.object(apc_session.time, "sleep"), self.assertRaisesRegex(ValueError, "停止"):
            apc_session.check_menu(None, compare=True, stopped=lambda: frames.read.call_count >= 3)
        self.assertEqual(frames.read.call_count, 3)
