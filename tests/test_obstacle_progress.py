import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.spatial.obstacle_progress import follow, visits


def frame(t, point):
    return dict(frame=t, t=t, target=point-1, located=True, x=2, y=2)


class PointEvidenceTests(unittest.TestCase):
    def test_attempt_does_not_prove_reverse_or_success(self):
        rows = [frame(0,45),dict(event="抬升后仍顶住"),dict(event="侧绕短退未确认"),
                dict(event="重启定位"),frame(2,45),frame(3,46),dict(event="短退确认位移")]
        v, = visits(rows,45)
        self.assertEqual((v["attempts"],v["failed"],v["confirmed"],v["restart"]),(1,1,0,1))
        self.assertEqual((v["frames"],v["last"]-v["first"]),(2,2))

    def test_reverse_rejection_with_or_without_locator_restart(self):
        rows = [frame(1,76),dict(event="抬升后仍顶住"),dict(event="侧绕时定位或朝向失效，停止前进并重新定位"),
                dict(event="抬升后仍顶住"),dict(event="侧绕短退未确认，停止前进并重启定位"),frame(2,77)]
        v, = visits(rows,76)
        self.assertEqual((v["attempts"],v["failed"],v["restart"],v["confirmed"]),(2,2,1,0))

    def test_revisits_and_incomplete_target(self):
        rows = [frame(0,114), frame(1,115),dict(event="按被困处理"),frame(3,114),
                dict(event="顶住不动，往上抬升"),dict(event="判定顶住")]
        a,b = visits(rows,114)
        self.assertEqual(a["end"],"目标变化")
        self.assertEqual(b["end"],"待后帧")
        self.assertEqual((a["stuck"],b["stuck"],b["lifts"]),(0,0,1))

    def test_missing_target_and_invalid_fix(self):
        rows = [frame(1,41),dict(frame(2,44),x=None),dict(event="新芽山谷 第 3/3 段结束")]
        self.assertEqual(list(visits(rows,43)),[])
        v, = visits(rows,44)
        self.assertEqual((v["located"],v["end"]),(0,"航段边界"))

    def test_panel_uses_latest_run_not_previous_marker(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            for i in [1,2]:
                folder = root/f"20261214_12000{i}"
                folder.mkdir()
                rows = [dict(event="弗利斯城邦 第 1/5 段：开始"),frame(1,45)]
                if i==1:
                    rows.append(dict(event="按被困处理"))
                (folder/"log.jsonl").write_text("\n".join(map(json.dumps,rows)),encoding="utf8")
            out = root/"points.html"
            follow(root,out,0)
            text = out.read_text(encoding="utf8")
            self.assertNotIn("判困 1",text)
            self.assertIn("待后帧",text)
            self.assertIn("城邦 5 · 36", text)
            self.assertIn("暂无补降记录", text)
