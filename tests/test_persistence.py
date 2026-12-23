import unittest

from tools.spatial.audit_windows import classify
from tools.spatial.persistence import MarginComparison, Persistence


class PersistenceTests(unittest.TestCase):
    def test_margin_boundaries(self):
        score = MarginComparison()
        for start in (0, 1000, 2000, 3000):
            dt = (0, 1, 29, 30)[start//1000]
            score(start, start+250, set(), {"a"}, [((start+dt)/1000, "a", 1)])
        self.assertEqual([s.counts["windows"] for s in score.groups.values()], [4, 3, 1])

    def test_excluded_window_still_reserves_time(self):
        score = MarginComparison(True)
        score(0, 250, set(), {"a"}, [(0, "a", 1)])
        score(200, 450, set(), set(), [])
        score(300, 550, set(), set(), [])
        self.assertEqual([s.counts["windows"] for s in score.groups.values()], [2, 1, 1])
        self.assertEqual(score.groups[30].last_stop, 550)

    def score(self, events):
        samples = [dict(t=t, region="A", located=True, flags={"frame":str(t)}) for t in (1,1.25)]
        scorer = Persistence()
        classify(samples, dict(events=events, mouse=[(0,0,0),(2,0,0)]), {"1"}, score=scorer)
        return scorer.counts

    def test_short_press_is_missed_despite_matching_endpoint(self):
        c = self.score([(1.03,"a",1),(1.25,"a",0)])
        self.assertEqual(c["exact"], 1)
        self.assertEqual(c["hidden_press_windows"], 1)
        self.assertEqual(c["release_windows"], 1)
        self.assertEqual(c["hidden_completed_only"], 1)

    def test_repress_is_not_a_completed_press(self):
        c = self.score([(.8,"a",1),(1.1,"a",0),(1.1,"a",1),(1.5,"a",0)])
        self.assertEqual(c["hidden_repress_only"], 1)
        self.assertEqual(c["completed_presses"], 0)

    def test_round_trip_is_counted_once(self):
        c = self.score([(.8,"a",1),(1.04,"a",0),(1.06,"b",1),
                        (1.15,"b",0),(1.25,"a",1),(1.5,"a",0)])
        self.assertEqual(c["hidden_both"], 1)
        self.assertEqual(c["hidden_completed_only"] + c["hidden_repress_only"], 0)

    def test_repeated_taps_and_different_endpoint(self):
        c = self.score([(1.04,"a",1),(1.08,"a",0),(1.1,"a",1),
                        (1.13,"a",0),(1.2,"a",1),(1.5,"a",0)])
        self.assertEqual((c["completed_windows"], c["completed_presses"]), (1, 2))
        self.assertEqual(c["hidden_press_windows"], 0)

    def test_key_swap_is_not_a_match(self):
        c = self.score([(.9,"a",1),(1.1,"a",0),(1.1,"b",1),(1.5,"b",0)])
        self.assertEqual(c["exact"], 0)
        self.assertEqual((c["missing_keys"], c["extra_keys"]), (1,1))

    def test_open_span_masks_other_edges(self):
        self.assertFalse(self.score([(.5,"a",1),(1.1,"b",1),(1.2,"b",0)]))
        self.assertFalse(self.score([(1.25,"a",1)]))

    def test_disjoint_includes_no_shared_endpoint(self):
        scorer = Persistence(True)
        for t in (0, 100, 250, 251):
            scorer(t,t+250,set(),set(),[])
        self.assertEqual(scorer.counts["windows"], 2)
