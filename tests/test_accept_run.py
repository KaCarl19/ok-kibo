import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.accept_run import analyze, main


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "20261213_120000"
        self.run_dir.mkdir()
        self.log = Path(tmp.name) / "ok-script.log"
        self.start = f"跑图记录：user_data\\runs\\{self.run_dir.name}\n"
        self.rows = [{"event": self.start.strip()}, {"frame": 1, "located": True, "t": 0}]

    def report(self):
        (self.run_dir / "log.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in self.rows), encoding="utf8")
        return analyze(self.run_dir, self.log)

    def book(self, status):
        targets = [dict(id="A", x=1, y=2, status="SCANNED"), dict(id="B", x=3, y=4, status=status)]
        (self.run_dir / "coverage.json").write_text(json.dumps({"fls": {"targets": targets}}), encoding="utf8")

    def burst(self, delay):
        name = "probe_0001_burst"
        folder = self.run_dir / name
        folder.mkdir()
        frames = []
        for i in range(3):
            file = f"{i:04d}.jpg"
            (folder / file).write_bytes(b"test")
            frames.append(dict(t=i*delay, file=file))
        self.rows.append(dict(probe_burst=name, frames=frames))

    def test_no_probe_vs_missing_burst(self):
        result = self.report()["连拍频率"]
        self.assertEqual(result["结论"], "无法判定")
        self.assertEqual(result["依据"], "本趟没有下探，连拍未检验")
        self.rows.append(dict(probe_frame="probe_0001.jpg"))
        self.assertEqual(self.report()["连拍频率"]["结论"], "不通过")

    def test_carried_separate(self):
        self.book("CARRIED")
        result = self.report()["群落覆盖 fls"]
        self.assertEqual(result["结论"], "不通过")
        self.assertEqual(result["已扫"], 1)
        self.assertEqual(len(result["漏点"]), 1)
        self.assertEqual([result[k] for k in ("上界确认", "仅估计", "沿用读数估计")], [1, 0, 1])

    def test_complete(self):
        self.rows.append(dict(frame=2, located=True, t=1))
        self.book("ESTIMATED")
        self.burst(.1)
        self.log.write_text("下探密帧处理失败\n" + self.start + "# 跑图总结\n下探密帧处理失败", encoding="utf8")
        self.rows.extend([dict(type="flight", visual_height=42), dict(type="flight", held_seconds=20,
                          probe_result="下探未触地"), dict(type="flight", held_seconds=3, probe_result="下探已触地"),
                          dict(event="整图全部跑完"), dict(event="本轮跳过：无"),
                          dict(event="分段记录：弗利斯城邦 第 1/1 段（到段尾）"), dict(event="特殊奇波记录 2 处。")])
        result = self.report()
        for key in ("正常结束", "整图分段", "群落覆盖 fls", "视觉高度", "连拍频率", "连拍保存", "丢定位"):
            self.assertEqual(result[key]["结论"], "通过", key)
        self.assertEqual(result["群落覆盖 fls"]["仅估计"], 1)
        self.assertEqual(result["下探触地"]["中位"], 3)
        self.assertEqual(result["范围标记"]["总结发现处数"], 2)
        self.assertEqual(result["范围标记"]["结论"], "无法判定")

    def test_failure(self):
        self.book("UNSCANNED")
        self.burst(.3)
        (self.run_dir / "probe_0001_burst/0001.jpg").unlink()
        self.rows.extend([dict(frame=None, located=False, t=1), dict(frame=2, located=False, t=10),
                          dict(frame=3, located=True, t=18),
                          dict(event="跳过弗利斯城邦 第 2/3 段：传送失败"), dict(event="跑图停止：测试"),
                          dict(event="回放：抬升后仍顶住，后退并从左侧绕开（第 1 次）"),
                          dict(event="回放：持续偏高，原地降到落地再重新起飞（回到录制时的高度）"),
                          dict(event="坐骑落地在跑，双击空格起飞"), dict(event="传送出错：测试"),
                          dict(event="被地形困住：传送脱困，从第 2 个点接着跑")])
        self.rows.extend(dict(type="flight", visual_height=h) for h in (59, 60, 80, 81))
        (self.run_dir / "summary.md").write_text(
            "分段记录：弗利斯城邦 第 1/3 段（到段尾）；弗利斯城邦 第 2/3 段（未到段尾）", encoding="utf8")
        result = self.report()
        for key in ("正常结束", "整图分段", "群落覆盖 fls", "丢定位", "连拍保存", "连拍频率", "视觉高度"):
            self.assertEqual(result[key]["结论"], "不通过", key)
        self.assertEqual(result["整图分段"]["分图"]["弗利斯城邦"]["无记录段"], [3])
        self.assertEqual(result["群落覆盖 fls"]["漏点"][0]["id"], "B")
        self.assertEqual(result["视觉高度"]["≥60米"], "75.00%")
        self.assertEqual(result["视觉高度"]["≥80米"], "50.00%")
        for key in ("被困", "传送脱困尝试", "传送失败", "受阻侧绕", "落地重飞尝试", "持续偏高原地降到落地"):
            self.assertEqual(result[key]["次数"], 1)

    def test_side_attempts_do_not_prove_horizontal_motion(self):
        self.rows.extend(dict(event=event) for event in (
            "回放：侧绕前缺少朝向，等待定位恢复",
            "回放：抬升后仍顶住，准备从左侧绕开（第 1 次）",
            "回放：侧绕短退未确认，停止前进并重启定位",
            "回放：抬升后仍顶住，准备从右侧绕开（第 2 次）",
            "回放：侧绕时定位或朝向失效，停止前进并重新定位",
            "整图全部跑完"))
        report = self.report()
        self.assertEqual(report["受阻侧绕"]["次数"], 2)
        self.assertEqual(report["水平侧绕开始"]["次数"], 0)
        self.assertEqual(report["水平侧绕开始"]["结论"], "无法判定")
        for key in ("侧绕失定位", "侧绕短退未确认"):
            self.assertEqual(report[key]["次数"], 1)
            self.assertEqual(report[key]["结论"], "不通过")
        self.assertEqual(report["普通短退未确认"]["次数"], 0)

    def test_side_start_is_not_a_second_attempt_or_proof_of_success(self):
        self.rows.extend(dict(event=event) for event in (
            "回放：抬升后仍顶住，准备从左侧绕开（第 1 次）",
            "回放：短退确认位移，开始水平侧绕"))
        report = self.report()
        for key in ("受阻侧绕", "水平侧绕开始"):
            self.assertEqual(report[key]["次数"], 1)
            self.assertEqual(report[key]["结论"], "无法判定")
            self.assertIn("下限", report[key]["依据"])
        self.assertIsNone(report["普通短退未确认"]["次数"])

    def test_plain_retreat_is_separate_from_side_and_skip(self):
        self.rows.extend(dict(event=event) for event in (
            "回放：短退后位置与朝向恢复，重试原途径点",
            "回放：短退未确认有效位移与朝向，放弃重试",
            "脱困失败，跳过该途径点",
            "跳过测试 第 1/1 段第 2 点：原地脱困失败",
            "整图已跑到末段，部分点段已跳过"))
        report = self.report()
        self.assertEqual(report["受阻侧绕"]["次数"], 0)
        self.assertEqual(report["受阻侧绕"]["结论"], "无法判定")
        self.assertEqual(report["普通短退后重试"]["次数"], 1)
        self.assertEqual(report["普通短退后重试"]["结论"], "无法判定")
        for key in ("普通短退未确认", "脱困失败"):
            self.assertEqual(report[key]["次数"], 1)
            self.assertEqual(report[key]["结论"], "不通过")

    def test_freeze_and_missing_samples_are_distinct(self):
        self.rows.extend([dict(frame=2, located=True, t=30),
                          dict(event="定位冻结与原地不动持续 30 秒，按被困处理"),
                          dict(event="被地形困住：传送脱困"), dict(event="整图全部跑完")])
        report = self.report()
        self.assertEqual(report["冻结判困"]["次数"], 1)
        self.assertEqual(report["定位采样连续性"]["超限间隔数"], 1)
        self.assertEqual(report["丢定位"]["次数"], 0)
        self.assertEqual(report["丢定位"]["结论"], "无法判定")

    def test_no_loss_duration_inferred_across_blind_interval(self):
        self.rows.extend([dict(frame=2, located=False, t=2), dict(frame=3, located=True, t=32),
                          dict(event="整图全部跑完")])
        report = self.report()
        self.assertEqual(report["丢定位"]["最长秒"], 0)
        self.assertEqual(report["丢定位"]["结论"], "无法判定")

    def test_single_sample_boundary_and_time_reversal(self):
        self.rows.append(dict(event="整图全部跑完"))
        self.assertEqual(self.report()["丢定位"]["结论"], "无法判定")
        self.rows.insert(2, dict(frame=2, located=True, t=15))
        self.assertEqual(self.report()["丢定位"]["结论"], "通过")
        self.rows.insert(3, dict(frame=3, located=True, t=14))
        self.assertTrue(self.report()["定位采样连续性"]["时间回退"])
        self.assertEqual(self.report()["丢定位"]["结论"], "无法判定")

    def test_incomplete(self):
        self.rows = [dict(type="flight", height_integral=100), dict(event="本轮跳过：无")]
        result = self.report()
        for key in ("正常结束", "群落覆盖", "丢定位", "视觉高度", "下探触地", "连拍频率", "范围标记"):
            self.assertEqual(result[key]["结论"], "无法判定", key)
        with (self.run_dir / "log.jsonl").open("a") as log:
            log.write("{")
        with redirect_stdout(io.StringIO()) as output:
            main(["--json", str(self.run_dir), str(self.run_dir.parent)])
        reports = json.loads(output.getvalue())
        self.assertEqual(len(reports), 2)
        self.assertEqual(reports[str(self.run_dir)]["运行记录"]["坏行"], 1)

    def test_scoped_warning(self):
        self.log.write_text(self.start + "下探密帧处理失败\n跑图记录：runs/other\n整图全部跑完", encoding="utf8")
        result = self.report()
        self.assertEqual(result["连拍保存"]["结论"], "不通过")
        self.assertEqual(result["正常结束"]["结论"], "无法判定")
