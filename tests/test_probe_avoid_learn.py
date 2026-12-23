import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.tasks import KiboRouteTask as K


class ProbeAvoidLearnTests(unittest.TestCase):
    def test_calibration_then_stall(self):
        task = Mock(_owner_replay=True, _transfer_pending=False, _debug=None)
        task._in_combat.return_value = False
        sample = Mock(located=True, mounted=True, region="fls", x=3930, y=2088, m_per_px=.5)
        nav = Mock(owner_calibrating=True, owner_progress=0, owner_cal_count=0, record_flight=None)
        nav.state.return_value = sample
        nav.flight.down, nav.flight.grounded = 8, 0
        task._descend_probe.return_value = ("下探已触地", 2, sample)
        with patch.object(K, "probe_avoided", return_value=False), patch.object(
                K, "over_water", return_value=False), patch.object(K.time, "monotonic", return_value=100):
            self.assertTrue(K.KiboRouteTask._owner_touch(task, nav))
        with patch.object(K, "add_probe_avoid") as add, patch.object(K.time, "monotonic", return_value=190):
            for _ in range(2):
                K.KiboRouteTask._learn_replay_stuck(task, ("fls", 4050, 2088))
            add.assert_called_once_with("fls", 3930, 2088)
            self.assertIsNone(task._last_touch_spot)

    def test_unrelated_stall(self):
        with patch.object(K, "add_probe_avoid") as add, patch.object(K.time, "monotonic", return_value=100):
            for replay, region, x, t in [(True, "fls", 121, 50), (True, "fls", 1, 9),
                                         (True, "xysg", 1, 50), (False, "fls", 1, 50)]:
                task = Mock(_owner_replay=replay, _last_touch_spot=("fls", 0, 0, t), _last_touch_scale=.5)
                K.KiboRouteTask._learn_replay_stuck(task, (region, x, 0))
            add.assert_not_called()

    def test_union_and_local_writes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(K, "PROBE_AVOID_FILE", Path(tmp)/"local"), \
                patch.object(K, "PROBE_AVOID_BUNDLED", Path(tmp)/"bundle"):
            a, b, c = [dict(region="fls", x=i, y=0) for i in range(3)]
            K.PROBE_AVOID_BUNDLED.write_text(json.dumps([a, b]))
            K.PROBE_AVOID_FILE.write_text(json.dumps([b]))
            for x in (0, 2, 2):
                K.add_probe_avoid("fls", x, 0)
            self.assertCountEqual(K._probe_avoid_spots(), [a, b, c])
            self.assertEqual(json.loads(K.PROBE_AVOID_FILE.read_text()), [b, c])
