"""每天刷新的三样：还剩什么、这一趟做什么、按钮写什么。不碰界面、不碰游戏。"""
from itertools import product
import unittest

from src.kibo import day_plan, servers
from src.kibo.servers import OPEN, SHUT, TRY
from src.kibo.chest_book import Tally
from src.kibo.day_plan import ALL, Day, Left, asks, barred, big, left_of, plan
from src.kibo.run_index import BOTH, Flown


def chests(left=0, looked=0, odd=0):
    return Tally(opened=0, mimics=0, odd=odd, looked=looked, left=left, reach=20, daily=8.7)


NEW, HALF, DONE = Flown(), Flown(seg=5), Flown(done=True)


class LeftTests(unittest.TestCase):
    def test_what_is_left_and_what_was_begun(self):
        left = left_of({"xysg": DONE, "fls": Flown(seg=8)}, {"xysg": chests(3, 17), "fls": chests(0, 29)}, {"xysg": (0, 4), "fls": (2, 0)}, BOTH)
        self.assertEqual(Left(run=(("fls", 8),), chest=("xysg",), egg=("fls",), began=ALL), left)

    def test_the_stopped_map_comes_first(self):
        self.assertEqual((("fls", 8), ("xysg", 1)), left_of({"fls": Flown(seg=8)}, {}, {}, BOTH).run)
        self.assertEqual((("fls", 8), ("xysg", 3)), left_of({"fls": Flown(seg=8), "xysg": Flown(seg=3)}, {}, {}, BOTH).run)

    def test_a_map_stopped_past_the_first_part_was_begun(self):
        self.assertEqual(("run",), left_of({"xysg": Flown(seg=2)}, {"xysg": chests(20)}, {"xysg": (3, 0)}, "新芽山谷").began)
        self.assertEqual((), left_of({"xysg": Flown(seg=1)}, {}, {}, "新芽山谷").began)

    def test_only_the_chosen_map_counts(self):
        left = left_of({"fls": Flown(seg=8)}, {"fls": chests(5, 2)}, {"fls": (3, 1)}, "新芽山谷")
        self.assertEqual(Left(run=(("xysg", 1),)), left)

    def test_nothing_known_is_nothing_done(self):
        self.assertEqual(Left(run=(("xysg", 1), ("fls", 1))), left_of({}, {}, {}, BOTH))

    def test_unclear_chests_are_not_left(self):
        left = left_of({"xysg": DONE}, {"xysg": chests(0, 20, odd=3)}, {}, "新芽山谷")
        self.assertEqual((), left.chest)
        self.assertEqual("done", big(left, ALL))


class PlanTests(unittest.TestCase):
    def test_every_mix_on_one_map(self):
        """三样乘「没做、做了一半、做完」。"""
        for run, chest, egg in product((NEW, HALF, DONE), (chests(20), chests(9, 11), chests(0, 20)), ((6, 0), (3, 3), (0, 6))):
            with self.subTest(run=run, chest=chest.left, egg=egg):
                day = plan(left_of({"xysg": run}, {"xysg": chest}, {"xysg": egg}, "新芽山谷"), "新芽山谷", ALL, "xysg")
                if run.done and not chest.left and not egg[0]:
                    self.assertIsNone(day)
                    continue
                self.assertEqual(Day("新芽山谷", ALL, runs=() if run.done else ("xysg",), seg=1 if run.done else run.seg, chest=("xysg",) if chest.left else (),
                                     egg=("xysg",) if egg[0] or not run.done else ()), day)

    def test_a_finished_map_still_gets_its_chests_and_eggs(self):
        """新芽早上跑完了，下午只剩弗利斯：跑一张，捡四样。"""
        left = left_of({"xysg": DONE}, {"xysg": chests(9, 11), "fls": chests(29)}, {"xysg": (4, 2), "fls": (5, 0)}, BOTH)
        day = plan(left, BOTH, ALL, "xysg")
        self.assertEqual((("fls",), 1, {"xysg", "fls"}, {"xysg", "fls"}), (day.runs, day.seg, set(day.chest), set(day.egg)))
        self.assertEqual(("fls", "fls"), (day.chest[0], day.egg[0]), "跑完人在弗利斯，先捡那里的")

    def test_stopped_on_the_other_map(self):
        day = plan(left_of({"fls": Flown(seg=8)}, {}, {}, BOTH), BOTH, ALL, "xysg")
        self.assertEqual((("fls", "xysg"), 8), (day.runs, day.seg))

    def test_from_scratch_starts_where_you_stand(self):
        left = left_of({}, {}, {}, BOTH)
        self.assertEqual(("fls", "xysg"), plan(left, BOTH, ALL, "fls").runs)
        self.assertEqual(("xysg", "fls"), plan(left, BOTH, ALL, "").runs)

    def test_eggs_come_along_before_any_is_known(self):
        left = left_of({}, {}, {}, BOTH)
        self.assertEqual({"xysg", "fls"}, set(plan(left, BOTH, ("run", "egg"), "xysg").egg))
        self.assertIsNone(plan(left, BOTH, ("egg",), "xysg"), "不跑图就认不出新的")

    def test_no_run_left_goes_to_the_map_you_are_on_first(self):
        left = left_of({"xysg": DONE, "fls": DONE}, {"xysg": chests(3), "fls": chests(3)}, {"xysg": (1, 0)}, BOTH)
        self.assertEqual(Day(BOTH, ALL, chest=("fls", "xysg"), egg=("xysg",)), plan(left, BOTH, ALL, "fls"))

    def test_only_what_is_ticked_and_possible(self):
        left = left_of({}, {"xysg": chests(20)}, {"xysg": (3, 0)}, "新芽山谷")
        self.assertEqual(Day("新芽山谷", ("chest",), chest=("xysg",)), plan(left, "新芽山谷", ("chest",), "xysg"))
        day = plan(left, "新芽山谷", ALL, "xysg", kinds=("run", "egg"))
        self.assertEqual((("run", "egg"), ()), (day.want, day.chest), "做不了的不带进去")
        self.assertIsNone(plan(left, "新芽山谷", (), "xysg"))
        self.assertEqual(("run", "egg"), plan(left, "新芽山谷", ("egg", "run"), "xysg").want, "先后是定死的")


class ButtonTests(unittest.TestCase):
    def test_three_words(self):
        fresh = Left(run=(("xysg", 1),), chest=("xysg",))
        self.assertEqual("go", big(fresh, ALL))
        self.assertEqual("on", big(Left(chest=("xysg",), began=("run",)), ALL), "跑完了一样，宝箱还没去")
        self.assertEqual("on", big(Left(run=(("xysg", 5),), began=("run",)), ALL))
        self.assertEqual("done", big(Left(began=ALL), ALL))

    def test_only_the_ticked_ones_count(self):
        left = Left(run=(("xysg", 1),), chest=("xysg",), began=("chest",))
        self.assertEqual("go", big(left, ("run",)))
        self.assertEqual("on", big(left, ("chest",)))
        self.assertEqual("done", big(left, ("egg",)))


class GateTests(unittest.TestCase):
    def test_why_one_cannot_be_done(self):
        gate = lambda lang, kind: {"egg": SHUT, "chest": TRY}.get(kind, OPEN)
        fine = dict(ground=True, lang=None, ready=True, may=gate)
        self.assertEqual(["", "", ""], [barred(kind, **fine) for kind in ALL])
        self.assertEqual(["", "ground", "ground"], [barred(kind, **{**fine, "ground": False}) for kind in ALL])
        away = {**fine, "lang": "ja"}
        self.assertEqual(["", "", "abroad"], [barred(kind, **away) for kind in ALL], "先试一个的不灰，按下去再问")
        self.assertEqual(["", "ground", "abroad"], [barred(kind, **{**away, "ground": False}) for kind in ALL])
        self.assertEqual(["", "ready", "abroad"], [barred(kind, **{**away, "ready": False}) for kind in ALL])
        self.assertEqual(["", "", ""], [barred(kind, **{**fine, "lang": "zh-CN", "may": servers.gate}) for kind in ALL])
        self.assertEqual(["", "ready", ""], [barred(kind, **{**fine, "ready": False}) for kind in ALL])

    def test_what_must_be_asked_first(self):
        day = Day(BOTH, ALL, runs=("xysg",), chest=("xysg",), egg=("xysg",))
        self.assertEqual(("chest", "egg"), asks(day, ()))
        self.assertEqual(("egg",), asks(day, {"chest"}))
        self.assertEqual((), asks(day, ("chest", "egg")))
        self.assertEqual((), asks(Day("新芽山谷", ALL, runs=("xysg",)), ()), "这一趟用不着的不问")

    def test_no_window_needed(self):
        import subprocess
        import sys
        from pathlib import Path
        code = "import sys; from src.kibo import day_plan; sys.exit(any(name.startswith('PySide6') for name in sys.modules))"
        self.assertEqual(0, subprocess.run([sys.executable, "-c", code], cwd=Path(day_plan.__file__).parents[2], creationflags=0x08000000).returncode)


if __name__ == "__main__":
    unittest.main()
