import unittest

from tools.spatial.audit_holds import inspect_holds


class HoldTests(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(t=i/10, region="A", located=True, flags={"frame":str(i)})
                     for i in range(11)]

    def check_events(self, events):
        return inspect_holds(self.rows, events, {str(i) for i in range(11)}, 10)

    def test_half_open_and_simultaneous(self):
        c,d = self.check_events([(.2,"A",1),(.2,"B",1),(.4,"A",0),(.4,"B",0),
                                  (.4,"C",1),(.6,"C",0)])
        self.assertEqual(d, [200]*3)
        self.assertEqual(c["overlap_at_start"], 2)
        self.assertEqual(c["overlap"], 2)

    def test_unclosed_does_not_supply_duration(self):
        c,d = self.check_events([(.1,"A",1),(.2,"B",1),(.4,"B",0)])
        self.assertEqual(d, [200])
        self.assertEqual(c["unclosed"], 1)
        self.assertEqual(c["overlap_at_start"], 1)
        self.assertEqual(c["closed_overlap_at_start"], 0)

    def test_poll_uncertainty(self):
        c,d = self.check_events([(.2,"A",1),(.3,"A",0),(.31,"A",1),(.4,"A",0),
                                  (.5,"B",1),(.501,"B",0)])
        self.assertFalse(d)
        self.assertEqual(c["ambiguous"], 3)

    def test_loading_and_end(self):
        self.rows[4]["loading"] = True
        c,d = self.check_events([(.2,"A",1),(.6,"A",0),(.8,"B",1),(1.2,"B",0)])
        self.assertFalse(d)
        self.assertEqual(c["boundary"], 1)
        self.assertEqual(c["truncated_track"], 1)
