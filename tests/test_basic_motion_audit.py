import unittest
from tools.audit_basic_motion import audit


def cmd(t, w=True, space=False):
    return dict(type="flight", t=t, region="xysg", located_fix=True, w=w, space=space, ctrl=False)


def window(w=True, x=0):
    rows = []
    for t in range(3):
        rows += [cmd(t+1, w), dict(frame=t, t=t+1.1, region="xysg", seg="s", mounted=True,
                                   located=True, x=x if t == 1 else 0, y=0)]
    return rows


class BasicMotionTests(unittest.TestCase):
    def test_stationary_and_return(self):
        self.assertEqual(audit(window())["前进偏移不足1米"], 1)
        self.assertEqual(audit(window(x=100))["前进偏移不足1米"], 0)

    def test_require_release_edge(self):
        self.assertEqual(audit(window(False))["松键窗"], 0)
        counts = audit([cmd(.5)] + window(False, 100))
        self.assertEqual((counts["松键窗"], counts["松键后偏移超过3米"]), (1, 1))

    def test_breaks(self):
        for mutation in (dict(seg="b"), dict(region="fls"), dict(mounted=False),
                         dict(located=False), dict(x=float("nan")), dict(t=0)):
            rows = window()
            rows[3].update(mutation)
            self.assertFalse(audit(rows)["前进窗"])
        for item in (cmd(1.5, space=True), None, dict(event="加载")):
            rows = window()
            rows.insert(2, item)
            self.assertFalse(audit(rows)["前进窗"])

    def test_gap_and_missing_motion(self):
        rows = window()
        del rows[2]
        self.assertFalse(audit(rows)["前进窗"])
        self.assertFalse(audit([cmd(t) for t in range(20)])["前进窗"])
