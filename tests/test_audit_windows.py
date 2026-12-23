import unittest

from tools.spatial.audit_windows import classify


class WindowTests(unittest.TestCase):
    def check_label(self, expected, events, mouse=(0, 2), loading=False):
        rows = [dict(t=1, located=True, region="A", flags={"frame":"f"}),
                dict(t=1.25, located=True, region="A", loading=loading)]
        keys = dict(events=events, mouse=[(t, 0, 0) for t in mouse])
        self.assertEqual(dict(classify(rows, keys, {"f"})), {"frames":1, expected:1})

    def test_hold_vs_silence(self):
        self.check_label("held", [(.1,"a",1),(1.5,"a",0),(1.8,"a",1)])
        self.check_label("unclosed_hold", [(.1,"a",1)])
        self.check_label("no_change_observed", [(.1,"a",1),(.8,"a",0)])
        self.check_label("mouse_only", [(.1,"a",1),(.8,"a",0)], (0,1.1,2))

    def test_edge_limits(self):
        self.check_label("near_edge", [(1.029,"a",1)])
        self.check_label("press", [(1.03,"a",1)])
        self.check_label("press", [(1.25,"a",1)])
        self.check_label("release_only", [(.2,"a",1),(1.25,"a",0)])

    def test_invalid_windows(self):
        self.check_label("outside", [(.2,"a",1)], (0,1.24))
        self.check_label("boundary", [(1.1,"a",1)], loading=True)
        with self.assertRaises(ValueError):
            self.check_label("held", [(1.1,"a",0)])
