"""指定群落的一轮合成遭遇。只用内存替身和随包公开目录。"""
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import call, patch

from src.kibo import habitat_patrol as patrol, habitat_round as rounds, susu
from src.kibo.patrol import Hold


BASE = susu.SusuPoint("one", "浮蝶", "kiboHabitat", "500044", None, "xysg", 10., 20., None)
YOUNG = replace(BASE, name="小浮蝶", sub="500043", sid="two", x=40.)
OTHER = replace(BASE, region="fls")
FAMILY = patrol.Targets("500044", True)
EXACT = patrol.Targets("500044")
EXPECTED = ("attack", "capture", None, None, None)


class RehearseRound(TestCase):
    def setUp(self):
        self.catalog = SimpleNamespace(points=[BASE, YOUNG, OTHER])
        loader = patch.object(susu, "load", return_value=self.catalog)
        self.load = loader.start()
        self.addCleanup(loader.stop)

    def test_visible_order_and_same_sid_in_distinct_regions(self):
        selection = (replace(OTHER), replace(BASE))
        messages = []
        with patch.object(patrol, "rehearse", wraps=patrol.rehearse) as rehearsal:
            rows = rounds.rehearse_round(selection, EXACT, progress=messages.append)
        self.assertEqual(rehearsal.call_args_list, [call(EXACT, p) for p in selection])
        self.assertIs(type(rows), tuple)
        self.assertEqual(len(messages), 2)
        for row, point in zip(rows, selection, strict=True):
            self.assertIs(row.point, point)
            self.assertIs(row.attack, True)
            self.assertIs(row.capture, True)
            self.assertIs(row.executable, False)
            self.assertEqual((row.defeated, row.caught), (0, 0))
            with self.assertRaises(FrozenInstanceError):
                row.defeated = 1
            with self.assertRaises(ValueError):
                replace(row, executable=True)

    def test_family_and_exact_site_intersect(self):
        selected = replace(FAMILY, site=(YOUNG.region, YOUNG.sid))
        row, = rounds.rehearse_round((YOUNG,), selected)
        self.assertIs(row.point, YOUNG)
        for points, targets in (((YOUNG,), EXACT), ((BASE,), selected), ((BASE, YOUNG), selected),
                                ((OTHER,), replace(EXACT, site=(BASE.region, BASE.sid))),
                                ((BASE,), patrol.Targets()), ((BASE,), None)):
            with self.subTest(points=points, targets=targets), self.assertRaises(Hold):
                rounds.rehearse_round(points, targets)

    def test_invalid_selection_never_starts_or_substitutes(self):
        with patch.object(patrol, "rehearse") as rehearsal:
            for points in ((), [BASE], (BASE,)*1583, (BASE, replace(BASE)), (BASE, None),
                           (BASE, replace(OTHER, sid="missing")), (replace(BASE, region="xll"),),
                           (replace(BASE, category="transfer"),), (replace(BASE, x=10.001),),
                           (replace(BASE, icon_path="other"),), (replace(BASE, sid="one "),)):
                with self.assertRaises(Hold):
                    rounds.rehearse_round(points, FAMILY)
            rehearsal.assert_not_called()

    def test_unknown_unrelated_or_forbidden_in_catalog(self):
        for change in (dict(name="浮蝶", sub="unknown"), dict(name="未知"), dict(x=True),
                       dict(y=float("nan")), dict(x=8192), dict(sid=" "),
                       dict(name="木兜兜", sub="500516"), dict(name="塔娜", sub="500071")):
            point = replace(BASE, **change)
            self.catalog.points = [point]
            with self.subTest(change=change), self.assertRaises(Hold):
                rounds.rehearse_round((point,), FAMILY)

    def test_collision_in_catalog_including_hidden_row(self):
        for copy in (BASE, replace(BASE, name="小浮蝶", sub=YOUNG.sub), replace(BASE, category="transfer")):
            self.catalog.points = [BASE, copy]
            with self.assertRaises(Hold):
                rounds.rehearse_round((BASE,), FAMILY)

    def test_unknown_special_transition_or_missing_cards_must_stop(self):
        for bad in (None, EXPECTED[:2], list(EXPECTED), (None, *EXPECTED[1:]),
                    ("attack", "attack", None, None, None), ("attack", None, None, None, None),
                    ("attack", "capture", "attack", None, None),
                    ("attack", "capture", None, "capture", None),
                    ("attack", "capture", None, None, "attack")):
            with self.subTest(result=bad), patch.object(patrol, "rehearse", side_effect=[EXPECTED, bad]), \
                    self.assertRaises(Hold):
                rounds.rehearse_round((BASE, OTHER), EXACT)

    def test_cancel_before_loading_on_progress_and_after_last(self):
        with self.assertRaises(Hold):
            rounds.rehearse_round((BASE,), EXACT, stopped=lambda: True)
        self.load.assert_not_called()
        messages = []
        with patch.object(patrol, "rehearse") as rehearsal, self.assertRaisesRegex(Hold, "取消"):
            rounds.rehearse_round((BASE,), EXACT, stopped=lambda: bool(messages), progress=messages.append)
        rehearsal.assert_not_called()
        with patch.object(patrol, "rehearse", return_value=EXPECTED) as rehearsal, self.assertRaisesRegex(Hold, "取消"):
            rounds.rehearse_round((BASE, OTHER), EXACT, stopped=lambda: rehearsal.call_count == 2)
        self.assertEqual(rehearsal.call_count, 2)

    def test_final_directory_or_target_change_discards_whole_round(self):
        policy = replace(FAMILY)
        with self.assertRaisesRegex(Hold, "范围"):
            rounds.rehearse_round((BASE,), policy, progress=lambda _: object.__setattr__(policy, "family", False))
        with self.assertRaisesRegex(Hold, "目录"):
            rounds.rehearse_round((BASE,), FAMILY, progress=lambda _: self.catalog.points.pop())
        self.load.side_effect = [self.catalog, SimpleNamespace(points=[replace(BASE, x=11.), YOUNG])]
        with self.assertRaisesRegex(Hold, "目录"):
            rounds.rehearse_round((BASE,), FAMILY)

    def test_timeout_clock_rollback_and_nonfinite_clock(self):
        for value in (3. + rounds.ROUND_SECONDS, 2., float("nan"), float("inf")):
            clock = SimpleNamespace(monotonic=lambda: clock.now, now=3.)
            with patch.object(rounds, "time", clock), self.assertRaisesRegex(Hold, "时钟"):
                rounds.rehearse_round((BASE,), FAMILY, progress=lambda _: setattr(clock, "now", value))


class PublicGroups(TestCase):
    @skipUnless(susu.MAP_FILE.is_file(), "缺少随包公开群落目录")
    def test_butterfly_family_and_exact_species_from_public_catalog(self):
        groups = tuple(p for p in susu.load().points if p.region in ("xysg", "fls") and p.category == "kiboHabitat")
        self.assertEqual(len(groups), 1582)
        for targets, names, count in ((EXACT, {"浮蝶"}, 9),
                                      (FAMILY, {"小浮蝶", "浮蝶", "幻蝶", "森彩灵蝶"}, 23)):
            visible = tuple(p for p in groups if p.name in names)
            rows = rounds.rehearse_round(visible, targets)
            self.assertEqual(len(rows), count)
            self.assertEqual(tuple(row.point for row in rows), visible)
            self.assertEqual({row.point.name for row in rows}, names)
            self.assertTrue(all(r.attack and r.capture and not (r.executable or r.defeated or r.caught)
                                for r in rows))
