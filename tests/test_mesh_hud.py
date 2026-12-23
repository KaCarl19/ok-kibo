from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.patrol_mesh import apc_hud as hud
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold


class HudTests(TestCase):
    def setUp(self):
        self.anchor = Capture(2, 10.01, 10., "xysg", (50., 55.), 1., True, False)
        self.info = dict(hwnd=12, session=4, exists=True, foreground=True, width=640, height=360)
        self.window = (12, 640, 360)
        self.client = Mock(spec=["call", "frame"])
        self.client.call.return_value = self.info
        self.client.frame.return_value = np.zeros((360, 640, 3), np.uint8)

    def test_hint_requires_consistent_evidence(self):
        cases = [("开启骑乘轮盘 长按", False, False, "步行提示"), ("双击 起飞 退出骑乘", True, False, "起飞提示"),
                 ("降低高度", True, True, "下降提示"), ("提升高度 降低高度", True, True, "升降提示"),
                 ("退出骑乘", True, False, "仅退出骑乘")]
        for text, mounted, keys, expected in cases:
            self.assertEqual(hud.classify(text, mounted, keys), expected)
            for invalid in ((text, not mounted, keys), (text, mounted, not keys),
                            ("设置" + text, mounted, keys), (text, mounted, None)):
                with self.assertRaises(Hold):
                    hud.classify(*invalid)

    def test_read_hint_uses_same_frame(self):
        frame = self.client.frame()
        recognize = Mock(return_value="骑乘轮盘")
        with patch.object(hud, "detect_mount_state", return_value=SimpleNamespace(mounted=False)), \
                patch.object(hud, "detect_flight_keycaps", return_value=False):
            self.assertEqual(hud.read_hint(frame, self.window, recognize), ("步行提示", False))
            self.assertTrue(np.shares_memory(recognize.call_args.args[0], frame))
        for invalid in (None, frame[:, :-1], frame.astype(float), frame):
            with self.assertRaises(Hold):
                hud.read_hint(invalid, self.window, recognize)
        recognize.assert_called_once()

    def sample(self, fixes, labels=None, started=None):
        moments = started or [fix.frame+.02 for fix in fixes]
        clock = Mock(side_effect=[value for moment in moments for value in (moment, moment+.01)])
        with patch.object(hud, "snapshot", side_effect=fixes), \
                patch.object(hud, "read_hint", side_effect=labels or [("步行提示", False)]*len(fixes)):
            return hud.sample_hud(Mock(), self.anchor, self.client, 4, self.window, lambda: False, Mock(), Mock(), clock)

    def test_repeated_location_not_counted(self):
        fixes = [replace(self.anchor, frame=10.+index*.2, received=10.01+index*.2) for index in range(1, 9)]
        self.assertEqual(self.sample([fixes[0], *fixes], started=[10.2, *[fix.frame+.02 for fix in fixes]]), "步行提示")
        self.assertEqual(self.client.frame.call_count, 9)
        self.assertTrue(all(call.args == ("window_info",) for call in self.client.call.call_args_list))
        with self.assertRaisesRegex(Hold, "同帧"):
            self.sample([fixes[0], replace(fixes[0], xy=(50.1, 55.))], started=[10.22, 10.24])
        with self.assertRaisesRegex(Hold, "时钟"):
            self.sample([fixes[0], fixes[0]])
        with self.assertRaisesRegex(Hold, "八次"):
            self.sample([self.anchor]*24, started=[10.02+index*.01 for index in range(24)])

    def test_session_window_or_focus_changes_discard_result(self):
        for field, value in (("session", 5), ("foreground", False), ("exists", False), ("hwnd", 14), ("width", 600)):
            self.client.call.side_effect = [self.info, self.info, dict(self.info, **{field: value})]
            with self.assertRaisesRegex(Hold, "窗口"):
                self.sample([self.anchor])

    def test_stale_motion_or_mount_change_rejected(self):
        for delta in (dict(valid=False), dict(region="fls"), dict(generation=3), dict(mounted=True),
                      dict(xy=(52., 55.)), dict(received=11.5), dict(scale=2.)):
            with self.assertRaises(Hold):
                self.sample([replace(self.anchor, **delta)])
        with self.assertRaises(Hold):
            self.sample([self.anchor], started=[10.7])
        with self.assertRaises(Hold):
            self.sample([self.anchor], [("起飞提示", True)])
