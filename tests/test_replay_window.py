"""合成切片，不接触真实存档或画面。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from tools.replay_window import analyze, HEADER, motion


def tick(t, target=63, region="fls"):
    return dict(t=t, region=region, seg="合成 第 2/5 段", target=target)


def packet(t, level, x=10):
    image = np.full((90, 160), level, np.uint8)
    ok, data = cv2.imencode(".jpg", image)
    assert ok
    return HEADER.pack(t, x, 2, 1, 0, 1, 1, data.size)+data.tobytes()


class ReplayWindowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.wall = self.folder / "wall.bin"

    def run_rows(self, rows):
        (self.folder / "log.jsonl").write_text(
            "\n".join(json.dumps(v) if not isinstance(v, str) else v for v in rows), encoding="utf-8-sig")
        return list(analyze(self.folder, "fls", 2, 63, 65))

    def test_point_numbers_change_region_and_repeat(self):
        results = self.run_rows([tick(0, 61), tick(1, 62), tick(2, 64),
                                 tick(3, 65), tick(4, region="xysg"), tick(5), tick(7)])
        self.assertEqual([v["观察秒"] for v in results], [1., 2.])
        self.assertIsNone(results[0]["画面对照"])
        self.assertIsNone(results[0]["定位不可用"])

    def test_bad_row_gap_and_reverse_time_split_visits(self):
        results = self.run_rows([tick(0), "{", {"event": "忽略", "t": 1},
                                 tick(2), tick(35), tick(32), tick(33)])
        self.assertEqual([v["观察秒"] for v in results], [0., 0., 0., 1.])

    def test_unusable_samples_with_motion_are_not_wall_proof(self):
        self.wall.write_bytes(packet(0, 10)+packet(1, 80)+packet(1.5, 110)+packet(2, 160)+packet(3, 40))
        rows = [tick(1), dict(t=1.2, located_fix=False, position_present=True),
                dict(t=1.4, event="定位结果卡住，模拟内容"),
                dict(t=1.6, located_fix=False, position_present=False),
                dict(t=1.7, event="定位输出冻结，重启定位"),
                dict(t=2., located_fix=True, position_present=True), tick(2.5, 65)]
        result, = self.run_rows(rows)
        self.assertEqual((result["控制拍"], result["定位不可用"], result["位置缺失"]), (3, 2, 1))
        self.assertEqual(result["事件"], {"定位结果卡住": 1, "定位输出冻结": 1, "重启定位": 1})
        self.assertEqual(result["画面对照"], {"有效帧": 3, "坏包": 0, "可比对": 2,
                                            "坐标慢": 2, "慢且画面变化": 2, "墙体算法信号": 0})
        self.assertNotIn("模拟内容", str(result))

    def test_bad_or_missing_pose_and_truncated_tail(self):
        self.wall.write_bytes(packet(1, 40)+packet(1.5, 50, float("nan"))+packet(2, 60)+b"broken")
        result = motion(self.wall, 0, 5)
        self.assertEqual((result["有效帧"], result["可比对"], result["坏包"]), (3, 0, 1))
        self.assertIsNone(result["墙体算法信号"])

    def test_invalid_packet_size_never_decodes(self):
        self.wall.write_bytes(HEADER.pack(1., 0, 0, 1, 0, 1, 1, 99999999))
        self.assertEqual(motion(self.wall, 0, 5)["坏包"], 1)
