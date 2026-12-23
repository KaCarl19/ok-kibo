"""只用临时目录与合成行验证跑图指标。"""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools import run_kpi as kpi


class RunKpiTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "20300101_010101"
        self.folder.mkdir()

    def write(self, rows, *, done=True):
        data = [{"event": "跑图记录：测试", "t": 0}, *rows]
        if done:
            data.append({"event": "整图全部跑完", "t": 60})
        (self.folder / "log.jsonl").write_text(
            "".join(json.dumps(item) + "\n" for item in data), encoding="utf-8-sig")
        return kpi.analyze(self.folder)[0]

    def test_windows_are_separate_and_missing_is_unknown(self):
        old = self.write([dict(t=1, event="传送至确认骑乘耗时 90.40 秒")])
        for key in ("段首到确认骑乘", "脱困到确认骑乘"):
            self.assertIsNone(old[key])
        info = self.write([dict(t=1, event="段首到确认骑乘耗时 544.90 秒，传送失败 4 次"),
                           dict(t=2, event="脱困到确认骑乘耗时 29.20 秒，传送失败 0 次"),
                           dict(t=3, event="传送至确认骑乘耗时 90.40 秒")])
        self.assertEqual(info["段首到确认骑乘"]["合计秒"], 544.9)
        self.assertEqual(info["段首到确认骑乘"]["失败次数"], 4)
        self.assertEqual(info["脱困到确认骑乘"]["失败次数"], 0)
        self.assertEqual(info["传送"]["合计秒"], 90.4)
        output = StringIO()
        with redirect_stdout(output):
            kpi.main([str(self.root)])
        group = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(group["合并段首到确认骑乘"], info["段首到确认骑乘"])

    def test_escape_single_excluded_from_normal_and_pooled(self):
        events = ["传送至确认骑乘耗时 14.50 秒", "被地形困住：传送脱困，从第 3 个点接着跑",
                  "脱困到确认骑乘耗时 40.00 秒，传送失败 1 次", "脱困单次至确认骑乘耗时 17.25 秒"]
        info = self.write([dict(t=i, event=e) for i, e in enumerate(events)])
        self.assertEqual(info["传送"]["合计秒"], 14.5)
        self.assertEqual(info["脱困传送"]["合计秒"], 17.25)
        self.assertEqual(info["脱困到确认骑乘"]["合计秒"], 40.)
        self.assertEqual(info["传送脱困尝试"], 1)
        output = StringIO()
        with redirect_stdout(output):
            kpi.main([str(self.root)])
        group = json.loads(output.getvalue().splitlines()[-1])
        for key in ("传送", "脱困传送", "脱困到确认骑乘"):
            self.assertEqual(group["合并" + key], info[key])

    def test_previous_escape_window_and_adjacent_single(self):
        info = self.write([dict(t=1, event="传送脱困到确认骑乘耗时 40.00 秒，传送失败 1 次"),
                           dict(t=2, event="传送至确认骑乘耗时 17.25 秒"),
                           dict(t=3, event="传送至确认骑乘耗时 14.50 秒")])
        self.assertEqual(info["脱困到确认骑乘"]["合计秒"], 40.)
        self.assertEqual(info["脱困传送"]["合计秒"], 17.25)
        self.assertEqual(info["传送"]["合计秒"], 14.5)

    def test_unconfirmed_does_not_count_as_mounted(self):
        info = self.write([dict(t=1, event="段首未确认骑乘耗时 80.00 秒，传送失败 2 次"),
                           dict(t=2, event="段首到确认骑乘耗时 15.00 秒，传送失败 0 次")])
        self.assertEqual(info["段首到确认骑乘"]["合计秒"], 15)
        self.assertEqual(info["段首到确认骑乘"]["未确认合计秒"], 80)
        self.assertEqual(info["段首到确认骑乘"]["未确认失败次数"], 2)

    def test_event_definitions(self):
        events = ["L2 受阻", "被地形困住：传送脱困，从第 3 个点接着跑",
                  "跳过第 1 段：断点重试后仍被困", "定位结果卡住不动", "定位丢失 5 秒，重启定位",
                  "传送至确认骑乘耗时 12.45 秒", "下探：按住下降键 0.7 秒", "传送出错：未确认"]
        r = self.write([{"t": i, "event": e} for i, e in enumerate(events)])
        self.assertTrue(r["完整"])
        self.assertEqual((r["判困"], r["传送脱困尝试"], r["受阻事件"]), (2, 1, 1))
        self.assertEqual((r["定位卡住提示"], r["重启定位"], r["定位失效段"]), (1, 1, None))
        self.assertEqual(r["传送"]["合计秒"], 12.45)
        self.assertEqual(r["下探"]["合计秒"], .7)

    def test_restart_includes_frozen_output_without_fabricating_loss(self):
        r = self.write([{"t": 4, "event": "定位输出冻结 5.2 秒，重启定位"},
                        {"t": 6, "event": "定位结果卡住不动，暂停转向，等定位恢复"}])
        self.assertEqual((r["重启定位"], r["丢定位重启"], r["定位卡住提示"]), (1, 0, 1))

    def test_missing_samples_incomplete(self):
        r = self.write([{"t": 2, "event": "L1 受阻"}], done=False)
        self.assertFalse(r["完整"])
        self.assertIsNone(r["判困"])
        self.assertIsNone(r["传送"]["p90秒"])
        self.assertIsNone(r["前进占比"])

    def test_distinct_losses_and_gap(self):
        r = self.write([dict(t=t, frame=1, located=ok)
                        for t, ok in [(1, False), (2, False), (3, True), (30, False)]])
        self.assertEqual((r["定位失效段"], r["采样空白"]), (2, 1))

    def test_w_excludes_gaps_unlocated_and_region_changes(self):
        def point(t, **kwargs):
            return {**dict(type="flight", x=1, y=2, w=True, region="a", t=t), **kwargs}
        r = self.write([point(1), dict(type="flight", t=1.1, flight_up=True),
                        dict(type="flight", x=1, y=2, probe=True, t=1.2), point(1.5),
                        point(2, x=None), point(2.2), point(2.5, region="b"), point(3),
                        point(6, w=False), point(7)])
        self.assertEqual((r["按住前进秒"], r["有效前进采样秒"]), (.5, 1.5))
        self.assertEqual(r["旧稿前进秒"], 1.7)

    def test_position_can_be_present_but_unusable_for_control(self):
        rows = [dict(t=t, type="flight", located_fix=ok, position_present=True)
                for t, ok in ((0, False), (.4, False), (1, True), (1.5, False), (5, False))]
        r = self.write(rows + [dict(t=6, frame=2, located=True)])
        self.assertEqual(r["定位失效段"], 0)
        self.assertEqual(r["控制定位"], {"样本数": 5, "无效采样段": 3, "有位置但无效拍数": 4})
        self.assertIsNone(self.write([])["控制定位"]["无效采样段"])

    def test_cover_and_skips(self):
        (self.folder / "coverage.json").write_text(json.dumps({
            "xysg": {"targets": [{"status": s} for s in ("SCANNED", "ESTIMATED", "CARRIED", "UNSCANNED")]}}))
        (self.folder / "summary.md").write_text(
            "## 新芽山谷\n跳点：补飞前 3，补飞后剩余 1。\n假定离地 30 米的航迹覆盖 4 个\n"
            "## 弗利斯城邦\n跳点：补飞前 0，补飞后剩余 0。", encoding="utf8")
        r = self.write([])["分图"]
        self.assertEqual([r["xysg"][k] for k in ("总数", "估计含确认", "上界确认", "仅估计",
                                                     "沿用读数估计", "假定30米", "跳点", "剩余跳点")],
                         [4, 2, 1, 1, 1, 4, 3, 1])
        self.assertIsNone(r["fls"]["假定30米"])
        self.assertIsNone(r["fls"]["总数"])

    def test_invalid_rows_and_private_input_excluded(self):
        self.write([{}, [], {"t": -1}, {"t": 3, "event": "内部内容"},
                    {"t": 4, "event": "传送至确认骑乘耗时 9 秒"}])
        with (self.folder / "log.jsonl").open("a") as out:
            out.write("{")
        output = StringIO()
        with redirect_stdout(output):
            kpi.main([str(self.root)])
        self.assertNotIn("内部内容", output.getvalue())
        run, group = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(run["坏行"], 4)
        self.assertEqual(group["完整趟数"], 0)
        self.assertEqual(group["合并传送"]["次数"], 0)

    def test_pooled_percentiles_and_filter(self):
        for label, values in [("010101", [9, 10]), ("020202", range(1, 9)), ("030303", [130])]:
            self.folder = self.root / ("20300101_" + label)
            self.folder.mkdir(exist_ok=True)
            self.write([{"t": i, "event": f"传送至确认骑乘耗时 {v} 秒"} for i, v in enumerate(values)])
        output = StringIO()
        with redirect_stdout(output):
            kpi.main([str(self.root), "--since", "20300101_01", "--until", "20300101_02"])
        group = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(group["完整趟数"], 2)
        self.assertEqual(group["合并传送"], {"次数": 10, "合计秒": 55, "p50秒": 5.5, "p90秒": 9, "最长秒": 10})
