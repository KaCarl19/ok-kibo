"""自己桌面上，先前进过游戏，后来又看不见。假的定位、窗口和按键。"""
from unittest.mock import patch

from src.kibo import kicked
from src.kibo.chain import RUN, HUNT, EGG
from tests.test_chain_rescue import Night
from tests.test_child_prepare import UNHELD
from tests import test_own_title as film


class Own(Night):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.multiple(kicked, **UNHELD))
        self.enterContext(patch("src.ui.chain_run.touched_s", return_value=300.))
        self.addCleanup(lambda: self.run.cancel())

    def lose(self, item, result):
        self.begin(item)
        self.go(.1, where="desk")
        self.beat(180., phase="run", where="desk", live="covered", located=False)
        self.end(result, where="desk", located=False)
        self.assertEqual("retry", self.run.state)

    def title(self):
        self.clock = self.run.ready
        self.go(.1, where="desk", located=False)
        return film.TitleTests().run_it(film.TITLE)

    def waits(self):
        go, clicks, task = self.title()
        self.assertEqual((False, []), (go, clicks))
        self.assertIn("自己", str(task.info_set.call_args))
        self.assertIsNone(kicked._held)
        self.end("help:other", where="desk", located=False)
        self.assertEqual(("stuck", "title"), (self.run.state, self.run.key))
        self.assertIn("标题", self.run.why)
        self.run.go_on()
        self.assertTrue(self.title()[1])

    def test_left(self):
        self.lose(RUN, "left")
        self.waits()

    def test_farm_stopped_after_three_minutes(self):
        self.lose(HUNT, "done")
        self.waits()

    def test_cover_before_entering(self):
        self.begin(RUN)
        self.go(.1, where="desk", located=False)
        self.end("help:covered", where="desk", located=False)
        self.assertTrue(self.title()[1])
        self.assertIsNone(kicked._held)

    def test_an_earlier_item_reached_the_world(self):
        self.begin(RUN, EGG)
        self.go(.1, where="desk")
        self.end(where="desk")
        self.go(.1, where="desk", located=False, live="covered")
        self.end("help:covered", where="desk", located=False)
        self.waits()

    def test_new_timed_list_after_cancel(self):
        self.lose(RUN, "help:covered")
        self.run.cancel()
        self.run.ok()
        self.begin(RUN, at="04:05")
        self.clock = self.run.alarm.due
        self.go(.1, where="desk", located=False)
        self.assertTrue(film.TitleTests().run_it(film.TITLE)[1])

    def test_lost_sight_survives_restart(self):
        self.lose(RUN, "left")
        self.run = self.reopen(self.run.snapshot())
        self.waits()
