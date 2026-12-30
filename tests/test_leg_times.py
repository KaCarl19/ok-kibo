"""群落循环每一程真花了几秒（src/kibo/leg_times.py），排路线照它排。"""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src.kibo import hunt_plan, leg_times


class LegTimesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        for name in ("SHIPPED", "FILE"):
            one = patch.object(leg_times, name, self.home / f"{name}.json")
            one.start()
            self.addCleanup(one.stop)

    def test_the_middle_of_the_last_three_counts(self):
        book = leg_times.Book("xysg")
        for seconds in (90., 10., 30., 12.):
            book.add("甲", "乙", seconds)
        self.assertEqual({("甲", "乙"): 12.}, book.known())
        self.assertEqual({}, leg_times.Book("fls").known())

    def test_odd_ones_are_not_kept(self):
        book = leg_times.Book("xysg")
        book.add("甲", "甲", 5.)
        book.add("甲", "乙", 400.)
        self.assertEqual({}, book.known())

    def test_own_times_win_over_the_shipped_ones(self):
        leg_times.SHIPPED.write_text(json.dumps({"xysg": {"甲>乙": [20.], "乙>丙": [7.]}}), encoding="utf-8")
        book = leg_times.Book("xysg")
        book.add("甲", "乙", 9.)
        self.assertEqual({("甲", "乙"): 9., ("乙", "丙"): 7.}, book.known())

    def test_a_broken_file_is_as_good_as_none(self):
        for text in ("{", "[]", '{"xysg": {"甲>乙": "快"}}'):
            leg_times.FILE.write_text(text, encoding="utf-8")
            self.assertEqual({}, leg_times.Book("xysg").known())

    def test_the_plan_goes_by_real_times(self):
        """估十几秒的一程，真走了四十秒：照四十秒排。"""
        spot = hunt_plan.Spot("乙", "xysg", "乙", 100., 0., (("1", 1.),), 600., (), True)
        before = replace(spot, key="甲", x=0.)
        self.assertLess(hunt_plan.leg(before, spot, hunt_plan.Pace()), 40.)
        self.assertEqual(40., hunt_plan.leg(before, replace(spot, timed=(("甲", 40.),)), hunt_plan.Pace()))


if __name__ == "__main__":
    unittest.main()
