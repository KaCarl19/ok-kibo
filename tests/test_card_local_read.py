"""合成局部框和三张独立画面。补读只能显示，不能给滚动或切卡提供数量。"""
from dataclasses import replace
from itertools import combinations
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from src.kibo import card_menu as menu, card_pages as pages

if __package__:
    from .test_card_menu import box
    from .test_card_pages import image, sample
else:
    from test_card_menu import box
    from test_card_pages import image, sample


class LocalCardTests(TestCase):
    def setUp(self):
        self.frame = image(1, selected=2)
        self.values = (30,31,32,33,34)

    def read(self, change=None, secondary=None):
        local = []

        def recognize(pixels, *, cls, det=True):
            if not det:
                return [[("", .2)] * len(pixels)]
            if pixels.shape[0] == 1080:
                return [[box(55, 22, "切换星结卡")]]
            index = len(local) // 2
            scale = pixels.shape[0] // 163
            local.append(scale)
            boxes = [box(23,80,str(index+1),scale=scale), box(105,116,str(self.values[index]),scale=scale)]
            if change:
                change(index, scale, boxes)
            return [boxes]

        other = SimpleNamespace(conflict=False, counts=self.values if secondary is None else secondary)
        with patch.object(menu,"badges",return_value=menu.expected_rows(2)), \
                patch.object(menu,"expanded_row",return_value=2), \
                patch("src.kibo.card_evidence.inspect_card_evidence",return_value=other):
            reading = menu.verify_menu(self.frame, recognize)
        self.assertEqual(local,[3,5]*5)
        return reading

    def test_require_two_scales_and_an_independent_quantity(self):
        result = self.read()
        self.assertEqual(result.verified_counts, (True,)*5)
        self.assertFalse(any(result.conflicts))
        self.assertIsNone(result.wheel)
        self.assertFalse(self.read(secondary=(30,None,32,33,34)).verified(1))
        for field in ("number","badge"):
            for scale in (3,5):
                def missing(i, k, row):
                    if i == 1 and k == scale:
                        row.pop(1 if field == "number" else 0)
                self.assertFalse(self.read(missing).verified(1))

    def test_two_missing_rows_never_authorize_from_secondary_alone(self):
        # 逐行重复同样的互换，即使三张全都读出相同数字，仍不能确认被影响的行。
        frames = [image(i, selected=2) for i in range(1,4)]
        for pair in combinations(range(5), 2):
            a, b = pair
            alternate = list(self.values)
            alternate[a], alternate[b] = alternate[b], alternate[a]
            def missing(i, k, row):
                if i in pair:
                    row.pop()
            items = []
            views = []
            for frame in frames:
                self.frame = frame
                items.append(self.read(missing,tuple(alternate)))
                views.append(pages.snapshot(frame))
            page = pages.page(views, items)
            self.assertEqual(page.verified_counts,tuple(i not in pair for i in range(5)))
            self.assertEqual(pages.can_probe(page), not {1,2}.intersection(pair))
            self.assertEqual(pages.can_probe(page, reverse=True), not {0,1}.intersection(pair))
            self.assertFalse(page.executable)

    def test_conflicts_cannot_hide_behind_selected_row(self):
        for defect in ("duplicate", "wrong", "mixed", "clipped", "collapsed", "invalid", "nan", "empty"):
            def change(i, k, row):
                if i != 1 or k != 5:
                    return
                if defect == "duplicate":
                    row.append(row[1])
                elif defect == "wrong":
                    row[0] = box(23,80,"3",scale=k)
                elif defect == "mixed":
                    row[1] = box(105,116,"88",scale=k)
                elif defect == "clipped":
                    row[0][0][0][0] = 0
                elif defect == "collapsed":
                    row[1] = ([[105*k,116*k]]*4, ("31",.99))
                elif defect == "invalid":
                    row[1] = box(105,116,"3O",scale=k)
                elif defect == "nan":
                    row[1] = box(105,116,"31", np.nan,scale=k)
                else:
                    row[0] = ()
            with self.subTest(defect=defect), self.assertRaises(menu.MenuProblem):
                self.read(change)

    def test_one_unverified_frame_removes_authority(self):
        views, rows = zip(*(sample(image(i)) for i in range(1,4)))
        for field in ((), (True,)*4, (True,1,True,True,True), (False,True,True,True,True)):
            partial = (rows[0],replace(rows[1],verified_counts=field), rows[2])
            self.assertFalse(pages.can_probe(pages.page(views,partial)))
            self.assertIsNone(menu.stable_menu(partial))
