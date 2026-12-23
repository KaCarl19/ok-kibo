"""只读同帧匿名核对，库存和标题不进入说明。"""
from contextlib import nullcontext
from dataclasses import replace
from itertools import product
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import card_menu as menu, card_pages as pages
from src.kibo.patrol_mesh import apc_session as session
if __package__:
    from .test_card_pages import sample, image
else:
    from test_card_pages import sample, image

YES, NO = (True,)*5, (False,)*5


def edited(values, index, value):
    return values[:index]+(value,)+values[index+1:]


class Reports(TestCase):
    def setUp(self):
        self.items = tuple(menu.MenuRead(YES, (49873,)*5, 2, menu.expected_rows(2),
                                        bytes([k])*16, missing=NO, conflicts=NO,
                                        direct_counts=YES, verified_counts=YES) for k in (1,2,3))

    def test_missing_primary_with_secondary_does_not_become_an_item(self):
        for i in range(5):
            flag = edited(NO, i, True)
            value = replace(self.items[1], missing=flag, verified_counts=edited(YES,i,False))
            readings = edited(self.items,1,value)
            message = menu.describe_menu(readings)
            self.assertIn(f"第{i+1}行主读缺字",message)
            self.assertIn("双重核实 4/5",message)
            self.assertNotIn("49873",message)
            self.assertIsNone(menu.stable_menu(readings))
            self.assertIn("禁止投掷",message)

    def test_missing_layout_and_duplicate_frames(self):
        for change in (dict(fingerprint=self.items[0].fingerprint), dict(selected=True),
                       dict(rows=menu.expected_rows(1)), dict(fingerprint=b"")):
            values = edited(self.items, 1, replace(self.items[1], **change))
            self.assertEqual("",menu.reading_detail(values))
            with self.assertRaises(menu.MenuProblem):
                menu.describe_menu(values)
        self.assertEqual("",menu.reading_detail(self.items[:2]))

    def test_anonymous_conflicts_outrank_missing(self):
        for i, j in product(range(5),range(3)):
            for value in (True, -1, 49874, 49873., float("nan"), 100000):
                item = replace(self.items[j], veto_counts=edited((None,)*5,i,value))
                readings = edited(self.items,j,item)
                message = menu.describe_menu(readings)
                self.assertIn(f"第{i+1}行读数冲突",message)
                self.assertNotIn("4987",message)
                self.assertIsNone(menu.stable_menu(readings))

    def test_evidence_for_different_rows_cannot_be_combined(self):
        values = tuple(replace(v, direct_counts=edited(YES,i,False),
                               verified_counts=edited(YES,i,False)) for i,v in enumerate(self.items))
        self.assertIn("第1、2、3行主读未双重确认", menu.reading_detail(values))
        self.assertIn("双重核实 2/5", menu.describe_menu(values))

    def test_weak_secondary_does_not_blame_primary(self):
        readings = edited(self.items, 1, replace(self.items[1], verified_counts=edited(YES,4,False)))
        self.assertEqual(menu.reading_detail(readings),"第5行独立复读不足。")

    def test_first_row_conflict_despite_diagnostic_layout_and_obstruction(self):
        values = tuple(replace(r,diagnostic=True, conflicts=(True,False,False,False,False),
                               counts=(None,49873,49873,49873,49873),
                               direct_counts=(),verified_counts=()) for r in self.items)
        summary = session._obstructed(values,[2])
        for expected in ("第2行卡图疑似被遮挡","主读未稳定确认展开行","第1行读数冲突","双重核实 0/5","禁止投掷"):
            self.assertIn(expected, summary)
        self.assertNotIn("49873",summary)
        self.assertIsNone(menu.stable_menu(values))

    def test_real_compare_entry_never_reads_again_on_obstruction(self):
        for first in (True, False):
            images = [image(i) for i in range(1,7)]
            views, readings = map(list,zip(*(sample(pic) for pic in images)))
            readings[0] = replace(readings[0], direct_counts=YES,verified_counts=(True,False,True,True,True))
            if first:
                views[0] = menu.CardObstruction("不要转发", row=3)
            frames = Mock()
            frames.clock.return_value=10.
            frames.read.side_effect=[(pic,) for pic in images]
            engine = Mock()
            progress=[]
            with (patch.object(session,"connected",return_value=nullcontext((frames,engine))),
                  patch.object(session,"verify_menu",side_effect=readings) as verify,
                  patch.object(pages,"snapshot",side_effect=views) as capture,
                  patch.object(session.time,"sleep")):
                value=session.check_menu(None,progress=progress.append,compare=True)
            self.assertEqual(frames.read.call_count,3 if first else 6)
            self.assertEqual(verify.call_count,frames.read.call_count)
            self.assertEqual(capture.call_count,1 if first else 6)
            self.assertIn("第2行独立复读不足",value)
            self.assertNotIn("不要转发",value)
            self.assertNotIn("31",value)
            self.assertIn("禁止投掷",value)
            if first:
                self.assertFalse(any("滚动" in text for text in progress))
                self.assertIn("第3行",value)
            else:
                self.assertIn("首屏",value)
                self.assertIn("复核屏",value)
                self.assertIn("双重核实 4/5",value)
                self.assertIn("双重核实 5/5",value)

    def test_obstruction_never_leaks_value_as_row(self):
        for bad in (True, 0, -1, 6, "49873", 49873, float("inf")):
            self.assertIsNone(menu.CardObstruction("test",row=bad).row)
            self.assertNotIn("49873",session._obstructed(self.items,[bad]))

    def test_secondary_conflict_retains_failure_when_report_not_available(self):
        for detail in (True, False, None):
            secondary = NS(conflict=True)
            if detail:
                clean, bad=NS(conflict=False),NS(conflict=True)
                secondary.badges=secondary.identities=(clean,)*5
                secondary.quantities=(clean,clean,bad,clean,clean)
            elif detail is None:
                secondary.badges = secondary.quantities = secondary.identities = (None,)*5
            with (patch.object(menu, "inspect_menu",return_value=self.items[0]),
                  patch("src.kibo.card_evidence.inspect_card_evidence",return_value=secondary),
                  self.assertRaises(menu.MenuProblem) as err):
                menu.verify_menu(None,None)
            if detail:
                self.assertIn("第3行",str(err.exception))
            self.assertIn("禁止投掷",str(err.exception))

    def test_advice_does_not_hide_hard_failure(self):
        with patch.object(menu,"_reading_detail",side_effect=RuntimeError("private")):
            self.assertEqual("", menu.reading_detail(self.items))
            values=edited(self.items, 1, self.items[0])
            with self.assertRaises(menu.MenuProblem):
                menu.describe_menu(values)
