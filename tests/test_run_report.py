"""单趟报告：只用合成的小记录，不读真实跑图。"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unicodedata
import unittest
from unittest.mock import patch

from tools import run_report as rr


def cells(text):
    """终端里实际占的格数。单独算一遍，不借用被测的 width。"""
    return sum(1 + (unicodedata.east_asian_width(c) in ("W", "F")) for c in text)


def event(t, text):
    return {"t": t, "event": text}


def reading(t, meters, gated=None):
    return {"t": t, "type": "flight", "visual_height": meters, "visual_confidence": .9, "visual_gated": gated}


def flight(t, x=0., y=0., agl=None, region="xysg", fix=True):
    return {"t": t, "type": "flight", "region": region, "located_fix": fix, "x": x, "y": y,
            "floor_agl_m": agl, "w": True, "space": False, "ctrl": False}


COVER = ("全图 {} 个目标，估计覆盖 {} 个（上界确认 0，仅估计 {}）。沿用读数估计 5 个。"
         "假定离地 30 米的航迹覆盖 {} 个（不代表实际扫到）。有可用视觉高度的飞行时间占比 24.2%。")

FINISHED = [
    event(0, "跑图记录：user_data\\runs\\20300101_010101"),
    event(5, "新芽山谷 第 1/2 段：3 个航点往旁边挪开了山体和首领领地，最远挪 60 米"),
    event(5, "新芽山谷 第 1/2 段：full-xysg-01.json，51 个点"),
    event(30, "段首到确认骑乘耗时 21.00 秒，传送失败 0 次"),
    event(30, "传送至确认骑乘耗时 20.00 秒"),
    event(60, "三维地形：蹭到地面，按这里的地面 147 米重新定准高度"),
    event(60, "回放：顶住不动，往上抬升 2 秒再继续（第 1 次）"),
    event(62, "回放：定位不动 6 秒，判定顶住，已往上抬升"),
    event(70, "回放：前方受阻，准备从左侧绕开（第 1 次）"),
    event(75, "三维地形：已比前方所需高度高 30 米，跳过录制爬升 1.0 秒"),
    event(80, "被地形困住：传送脱困，从第 22 个点接着跑"),
    event(95, "脱困到确认骑乘耗时 13.55 秒，传送失败 0 次"),
    event(95, "脱困单次至确认骑乘耗时 13.17 秒"),
    event(200, "新芽山谷 第 1/2 段结束，检测到「当前无法切换角色」2 次"),
    event(200, COVER.format(100, 20, 20, 40)),
    event(205, "新芽山谷 第 2/2 段：full-xysg-02.json，80 个点"),
    event(210, "传送出错：加载后仍未取得同区定位"),
    event(230, "传送至确认骑乘耗时 40.00 秒"),
    event(255, "发现特殊奇波 @ (4351, 1160)，已记录"),
    event(260, "回放：顶住不动，往上抬升 2 秒再继续（第 1 次）"),
    event(300, "新芽山谷 第 2/2 段结束，检测到「当前无法切换角色」0 次"),
    event(300, COVER.format(100, 45, 45, 90)),
    event(300, "贴地绕山：没扫到的群落传送过去补飞，最多 20 分钟"),
    event(300, "新芽山谷 补飞 扫描目标 kiboHabitat.1~2~3"),
    event(320, "L1 受阻，沿来路退出"),
    event(340, "L2 受阻，沿来路退出"),
    event(350, "脱困失败，跳过该途径点"),
    event(420, "整图全部跑完"),
    event(420, "本轮跳过：无"),
    event(420, "跑完了：新芽山谷，用时 7 分钟，2/2 段到了终点，发现特殊奇波 2 只。去「大地图」看位置。"),
    event(420, "# 跑图总结"),
    event(420, "已完成一轮补飞"),
    event(420, "## 新芽山谷"),
    event(420, "执行 2 段，跑到段尾 2 段。"),
    event(420, "分段记录：新芽山谷 第 1/2 段（到段尾）；新芽山谷 第 2/2 段（到段尾）"),
    event(420, "跳点：补飞前 0，补飞后剩余 0。"),
    event(420, COVER.format(100, 50, 50, 98)),
    event(420, "- 扫描目标 kiboHabitat.1~2~3：补飞受阻"),
    event(420, "- 扫描目标 kiboHabitat.4~5~6：已到达，上界仍未确认"),
    event(420, "特殊奇波记录 2 处。"),
    event(420, "- 地图坐标（4351, 1160），精确命中或手动确认，小地图图标推算"),
    event(420, "- 地图坐标（5107, 6050），精确命中或手动确认，小地图图标推算"),
    event(420, "本轮无触地配对，未计算中位数和平均绝对误差。"),
]


class CountTests(unittest.TestCase):
    def test_finished_run(self):
        run = rr.summarize(FINISHED)
        self.assertEqual((run.seconds, run.refly_seconds), (420, 120))
        self.assertEqual(run.ending, "整图全部跑完")
        self.assertEqual(run.segments, {"新芽山谷": {1: "到", 2: "到"}})
        self.assertEqual(run.totals, {"新芽山谷": 2})
        # 「判定顶住」是同一次顶住的补充说明，不能数成两次
        self.assertEqual(dict(run.contacts), {"新芽1段": 1, "新芽2段": 1})
        self.assertEqual((run.sides, run.retreats), (1, 2))
        # 「传送脱困」一行算一次尝试；后面两行计时说的是同一次
        self.assertEqual((run.rescues, run.rescued), (1, 1))
        self.assertEqual((run.teleports, run.teleport_errors), ([20., 40.], 1))
        self.assertEqual((run.skipped, run.skipped_left), (0, 0))
        self.assertEqual(run.dropped, [])
        self.assertEqual(dict(run.refly), {"补飞受阻": 1, "已到达，上界仍未确认": 1})
        self.assertEqual(run.kibo, [(4351, 1160), (5107, 6050)])
        self.assertEqual((run.kibo_seen, run.kibo_new), (2, 1))
        cover = run.coverage["新芽山谷"]
        self.assertEqual((cover.targets, cover.estimated, cover.flown), (100, 50, 98))
        self.assertEqual(cover.readable, "24.2%")

    def test_broken_off_run_reports_unknown_instead_of_zero(self):
        run = rr.summarize(FINISHED[:16])
        self.assertIsNone(run.ending)
        self.assertEqual(run.segments, {"新芽山谷": {1: "结束", 2: "开始"}})
        self.assertIsNone(run.skipped)
        self.assertIsNone(run.kibo_seen)
        # 段末那行覆盖还在，照样能看
        self.assertEqual(run.coverage["新芽山谷"].estimated, 20)
        text = rr.render([("半趟", run, 0)])
        self.assertIn("没有跑完的记录", text)
        self.assertIn("没有总结", text)
        self.assertNotIn("None", text)

    def test_empty_log_does_not_crash(self):
        text = rr.render([("空的", rr.summarize([]), 0)])
        self.assertIn("空的", text)
        self.assertNotIn("None", text)

    def test_abandoned_segment_and_skipped_points(self):
        lost = "加载后仍未取得同区定位"
        run = rr.summarize([
            event(1, "新芽山谷 第 1/3 段：full-xysg-01.json，51 个点"),
            event(2, "跳过新芽山谷 第 1/3 段第 8 点：断点重试后仍被困"),
            event(3, "跳过新芽山谷 第 2/3 段：" + lost),
            event(9, "整图已跑到末段，部分点段已跳过"),
            event(9, f"本轮跳过：新芽山谷 第 2/3 段（{lost}）"),
            event(9, "跑完了，但有路段没到终点：新芽山谷，用时 1 分钟，1/3 段到了终点。"),
            event(9, "# 跑图总结"), event(9, "已关闭补飞"), event(9, "## 新芽山谷"),
            event(9, "分段记录：新芽山谷 第 1/3 段（到段尾）；新芽山谷 第 2/3 段（未到段尾）"),
            event(9, "跳点：补飞前 3，补飞后剩余 2。"),
            event(9, "- 新芽山谷 第 1/3 段第 8 点（6404, 4618）：断点重试后仍被困；未尝试"),
            event(9, f"- 新芽山谷 第 2/3 段第 41 点（4266, 6357）：{lost}；回放不补点"),
        ])
        self.assertEqual(run.segments, {"新芽山谷": {1: "到", 2: "没到"}})
        self.assertEqual((run.skipped, run.skipped_left), (3, 2))
        self.assertEqual(dict(run.skip_reasons), {"断点重试后仍被困": 1, lost: 1})
        self.assertEqual(run.dropped, ["新芽2段：" + lost])
        text = rr.render([("一趟", run, 0)])
        self.assertIn("新芽山谷 1/3 段", text)
        self.assertIn("第 2 段没到终点", text)
        self.assertIn("第 3 段没跑", text)

    def test_flying_by_real_terrain_uses_other_words(self):
        """按真实地形飞时日志换了说法。顶住照样要数，不能印成 0 次；补飞里的不算进每 10 分钟几次。"""
        run = rr.summarize([
            event(0, "新芽山谷 第 1/1 段：full-xysg-01.json，5 个点"),
            event(100, "真实地形：头顶和身前都有东西，退开几米再升"),  # 和下一行说的是同一次
            event(100, "真实地形：顶住了，原地升 1.5 秒（第 1 次）"),
            event(200, "真实地形：顶住了，前面的东西还要升 35 米才过得去，退开从旁边绕"),
            event(600, "新芽山谷 补飞 扫描目标 kiboHabitat.1~2~3"),
            event(700, "真实地形：顶住了，原地升 0.8 秒（第 1 次）"),
        ])
        self.assertEqual(dict(run.contacts), {"新芽1段": 2, "补飞": 1})
        self.assertIn("3 次（补飞以外每 10 分钟 2.0 次）", rr.render([("一趟", run, 0)]))

    def test_low_ways_round_are_counted_apart_from_bumps(self):
        run = rr.summarize([event(0, "新芽山谷 第 1/3 段：洛洛路亚跑图，163 个点"),
                            event(50, "真实地形：走右边低处绕过去，最多偏 11 米"), event(90, "真实地形：走左边低处绕过去，最多偏 6 米")])
        self.assertEqual((2, 0), (run.detours, sum(run.contacts.values())))
        self.assertIn("走旁边低处绕过 2 次", rr.render([("一趟", run, 0)]))

    def test_known_words_are_still_in_the_flight_code(self):
        """报告靠认日志里的话来数数。飞行代码改了说法，这里会先报，免得以后一直印 0 次。"""
        folder = Path(__file__).resolve().parents[1] / "src" / "kibo"
        source = "".join((folder / name).read_text(encoding="utf-8") for name in ("route.py", "exact_follow.py"))
        for words in (*rr.CONTACT, *rr.ANCHORS, *rr.LOST, rr.DETOUR):
            with self.subTest(words=words):
                self.assertIn(words, source)

    def test_two_maps_are_kept_apart(self):
        run = rr.summarize([
            event(1, "弗利斯城邦 第 1/1 段：full-fls-01.json，5 个点"),
            event(2, "回放：顶住不动，往上抬升 2 秒再继续（第 1 次）"),
            event(3, "弗利斯城邦 第 1/1 段结束，检测到「当前无法切换角色」0 次"),
            event(3, COVER.format(815, 684, 684, 800)),
            event(4, "新芽山谷 第 1/1 段：full-xysg-01.json，5 个点"),
            event(5, "回放：顶住不动，往上抬升 2 秒再继续（第 1 次）"),
            event(6, "新芽山谷 第 1/1 段结束，检测到「当前无法切换角色」0 次"),
            event(6, COVER.format(767, 413, 413, 755)),
        ])
        self.assertEqual(dict(run.contacts), {"城邦1段": 1, "新芽1段": 1})
        self.assertEqual({k: v.estimated for k, v in run.coverage.items()}, {"弗利斯城邦": 684, "新芽山谷": 413})

    def test_two_maps_in_the_summary(self):
        run = rr.summarize([
            event(1, "# 跑图总结"), event(1, "已关闭补飞"),
            event(1, "## 弗利斯城邦"), event(1, "分段记录：弗利斯城邦 第 1/1 段（到段尾）"),
            event(1, "跳点：补飞前 2，补飞后剩余 1。"), event(1, COVER.format(815, 684, 684, 800)),
            event(1, "特殊奇波记录 1 处。"), event(1, "- 地图坐标（3613, 6038），精确命中或手动确认，小地图图标推算"),
            event(1, "## 新芽山谷"), event(1, "分段记录：新芽山谷 第 1/2 段（未到段尾）"),
            event(1, "跳点：补飞前 3，补飞后剩余 3。"), event(1, COVER.format(767, 413, 413, 755)),
            event(1, "特殊奇波记录 2 处。"),
        ])
        self.assertEqual(run.segments, {"弗利斯城邦": {1: "到"}, "新芽山谷": {1: "没到"}})
        self.assertEqual({k: v.targets for k, v in run.coverage.items()}, {"弗利斯城邦": 815, "新芽山谷": 767})
        self.assertEqual((run.skipped, run.skipped_left, run.kibo_seen), (5, 4, 3))
        self.assertEqual(run.refly_note, "已关闭补飞")

    def test_stop_reason_and_manual_stop(self):
        stopped = rr.summarize([event(1, "跑图停止：和子会话输入助手的连接断开了")])
        self.assertEqual(stopped.ending, "停了：和子会话输入助手的连接断开了")
        manual = rr.summarize([event(1, "没跑完（中途停止了）：新芽山谷，用时 1 分钟，0/1 段到了终点。")])
        self.assertEqual(manual.ending, "中途停止了")

    def test_upper_bound_style_coverage_of_normal_runs(self):
        run = rr.summarize([event(1, "# 跑图总结"), event(1, "## 新芽山谷"),
                            event(1, "全图 767 个目标，按高度上界确认 15，按估计高度含已确认 300。")])
        cover = run.coverage["新芽山谷"]
        self.assertEqual((cover.targets, cover.estimated, cover.confirmed, cover.flown), (767, 300, 15, None))


class HeightTests(unittest.TestCase):
    def test_two_minute_bins(self):
        rows = [event(1, "新芽山谷 第 1/2 段：full-xysg-01.json，5 个点"),
                *(reading(t, h) for t, h in ((10, 10), (20, 20), (30, 30), (40, 40))),
                event(119, "新芽山谷 第 2/2 段：full-xysg-02.json，5 个点"), reading(130, 80)]
        bins = rr.summarize(rows).bins()
        self.assertEqual(sorted(bins), [0, 1])
        self.assertEqual((bins[0].place, bins[0].count, bins[0].reading, bins[0].low), ("新芽1段", 4, 25, 20))
        self.assertEqual((bins[1].place, bins[1].count, bins[1].reading), ("新芽2段", 1, 80))
        self.assertIsNone(bins[1].estimate)

    def test_reading_is_paired_with_nearest_estimate_only(self):
        rows = [event(0, "三维地形：落地处地面 110 米，从这里开始推算高度"),
                flight(10., agl=30.), reading(10.4, 26.),       # 0.4 秒内：配上
                flight(20., agl=None), reading(20.1, 50.),      # 这一拍没有推算：不配
                flight(45., agl=40.), reading(45.5, 25.),
                flight(60., agl=40.), reading(60.7, 99.)]       # 差了 0.7 秒：不配
        run = rr.summarize(rows)
        self.assertEqual([(t, h, e) for t, h, e, _ in run.pairs()], [(10.4, 26., 30.), (45.5, 25., 40.)])
        self.assertEqual([gap for _, gap in rr.gap_by_age(run.pairs())], [(1, -4.), (1, -15.)])
        self.assertEqual([label for label, _ in rr.gap_by_age(run.pairs())], ["0-30 秒", "30-60 秒"])

    def test_age_counts_from_the_last_anchor(self):
        rows = [event(0, "三维地形：落地处地面 110 米，从这里开始推算高度"), flight(50., agl=30.), reading(50., 20.),
                event(60, "三维地形：蹭到地面，按这里的地面 147 米重新定准高度"), flight(70., agl=30.), reading(70., 20.),
                event(80, "三维地形：画面测高连续 4 次比推算低约 22 米，推算高度校正 -11 米"),
                flight(95., agl=30.), reading(95., 20.)]
        self.assertEqual([age for *_, age in rr.summarize(rows).pairs()], [50., 10., 15.])

    def test_age_restarts_when_a_lost_estimate_comes_back(self):
        """推算作废后又被画面读数定准时，日志没有专门写一行，按推算重新有值的时刻算。"""
        for lost in ("三维地形：落地处没有网格面，本次起飞后高度未知，升降照录制",
                     "三维地形：蹭到障碍或丢了定位，推算的高度不再可信，升降先照录制，等画面测高或下次落地再定准"):
            rows = [event(0, "三维地形：落地处地面 110 米，从这里开始推算高度"), flight(5., agl=30.), event(10, lost),
                    flight(20., agl=None), flight(200., agl=25.), flight(210., agl=25.), reading(210., 20.),
                    flight(220., agl=None), flight(230., agl=25.), reading(230., 20.)]  # 只是丢了一拍定位，不算重新定准
            with self.subTest(lost=lost):
                self.assertEqual([age for *_, age in rr.summarize(rows).pairs()], [10., 30.])

    def test_age_counts_when_flying_by_real_terrain(self):
        rows = [event(0, "真实地形：从传送点 110 米开始"), flight(12., agl=30.), reading(12., 20.),
                event(20, "真实地形：碰到地面 95 米，推算差 -2.0 米，已校准"), flight(35., agl=30.), reading(35., 20.),
                event(40, "真实地形：没碰到地面，飞过去再试"),  # 没碰到，不算定准
                event(43, "真实地形：走右边低处绕过去，最多偏 11 米"), flight(45., agl=30.), reading(45., 20.),  # 绕路不算
                event(50, "真实地形：从脚下地面 80 米开始"), flight(57., agl=30.), reading(57., 20.),
                event(60, "真实地形：高度未知，先按画面测高离地约 25 米算"), flight(63., agl=30.), reading(63., 20.),
                event(70, "真实地形：这里没有地面数据，起飞后找平地再定高度"), flight(80., agl=None),
                flight(90., agl=25.), reading(94., 20.), flight(94., agl=25.)]
        self.assertEqual([age for *_, age in rr.summarize(rows).pairs()], [12., 15., 25., 7., 3., 4.])

    def test_unreliable_readings_are_counted_and_declared(self):
        run = rr.summarize([reading(1, 20.), reading(2, 40., gated="置信度低")])
        self.assertEqual((len(run.readings), run.doubtful), (2, 1))
        self.assertIn("1 次标了不可靠", rr.render([("一趟", run, 0)]))


class SpeedTests(unittest.TestCase):
    PX = 8192 / 2100  # 新芽山谷 1 米是多少地图像素

    def line(self, start, seconds, mps, **kwargs):
        return [flight(start + i * .5, x=1000 + i * .5 * mps * self.PX, y=2000., **kwargs)
                for i in range(int(seconds * 2) + 1)]

    def test_straight_flight(self):
        speeds = rr.summarize(self.line(0, 10, 10.)).speeds()
        self.assertTrue(speeds)
        for v in speeds:
            self.assertAlmostEqual(v, 10., places=3)

    def test_windows_near_stops_are_left_out(self):
        track = self.line(0, 10, 10.)
        stops = [event(t, "三维地形：比前方所需高度高出 9 米，停下垂直下降 1.0 秒") for t in range(0, 11, 2)]
        self.assertEqual(rr.summarize(sorted(track + stops, key=lambda r: r["t"])).speeds(), [])

    def test_turns_are_left_out(self):
        """先往东飞 10 秒，再往北飞 10 秒：跨过拐角的窗口净位移偏小，不能当成飞慢了。"""
        step = 5 * self.PX
        east = [flight(i * .5, x=1000 + i * step, y=5000.) for i in range(21)]
        north = [flight(10 + i * .5, x=1000 + 20 * step, y=5000 - i * step) for i in range(1, 21)]
        speeds = rr.summarize(east + north).speeds()
        self.assertGreater(len(speeds), 20)
        self.assertAlmostEqual(min(speeds), 10., places=3)

    def test_gaps_lost_fix_and_other_maps_are_left_out(self):
        self.assertEqual(rr.summarize([flight(0, x=0), flight(10, x=900)]).speeds(), [])
        self.assertEqual(rr.summarize(self.line(0, 10, 10., fix=False)).speeds(), [])
        self.assertEqual(rr.summarize(self.line(0, 10, 10., region="unknown")).speeds(), [])


class CommandTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runs = Path(temp.name)
        patcher = patch.object(rr, "RUNS", self.runs)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, name, rows, tail=""):
        folder = self.runs / name
        folder.mkdir()
        (folder / "log.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + tail, encoding="utf-8")
        return folder

    def call(self, *args):
        out = StringIO()
        with redirect_stdout(out):
            code = rr.main([str(a) for a in args])
        self.assertIn(code, (0, None))
        return out.getvalue()

    def test_name_folder_and_log_path_all_work(self):
        folder = self.save("20300101_010101", FINISHED)
        by_name = self.call("20300101_010101")
        self.assertIn("整图全部跑完", by_name)
        self.assertEqual(by_name, self.call(folder))
        self.assertEqual(by_name, self.call(folder / "log.jsonl"))

    def test_without_arguments_shows_the_latest_run(self):
        self.save("20300101_010101", FINISHED)
        self.save("20300102_010101", FINISHED[:16])
        (self.runs / "20300103_010101").mkdir()  # 没有记录的空文件夹不算
        self.assertIn("20300102_010101", self.call())

    def test_two_runs_side_by_side(self):
        self.save("20300101_010101", FINISHED + [reading(425, 31.)])
        self.save("20300102_020202", FINISHED[:16] + [reading(130, 64.)])
        lines = self.call("20300101_010101", "20300102_020202").splitlines()
        heads = [line for line in lines if "20300101_010101" in line and "20300102_020202" in line]
        self.assertTrue(heads)
        column = cells(heads[0][:heads[0].index("20300102_020202")])
        row = next(line for line in lines if line.startswith("怎么结束"))
        self.assertIn("整图全部跑完", row)
        self.assertEqual(cells(row[:row.index("没有跑完的记录")]), column)
        contact = next(line for line in lines if line.startswith("顶住"))
        self.assertEqual(cells(contact[:contact.rindex("1 次")]), column)
        # 每 2 分钟一行，哪一趟没有数据就留空，不能串到另一趟
        self.assertTrue(any("新芽2段" in line and "64!" in line for line in lines))  # 60 米以上标出来
        self.assertTrue(any(line.startswith("6-8 分") and " 31 " in line for line in lines))

    def test_long_reasons_are_folded_without_losing_words(self):
        reason = "当前位置到第 1 个航点之间存在障碍，停止直飞，请先传送到附近再开始，或者换一条路线"
        folded = rr.fold(reason, 44)
        self.assertLessEqual(max(map(cells, folded)), 44)
        self.assertTrue(folded[0].endswith("，"))
        self.assertEqual("".join(folded).replace(" ", ""), reason.replace(" ", ""))
        self.save("20300101_010101", [event(1, "# 跑图总结"), event(1, "已完成一轮补飞"), event(1, "## 新芽山谷"),
                                      event(1, "- 扫描目标 kiboHabitat.1~2~3：" + reason)])
        self.save("20300102_020202", FINISHED)
        lines = self.call("20300101_010101", "20300102_020202").splitlines()
        self.assertLess(max(map(cells, lines)), 120)

    def test_half_written_last_line_is_declared(self):
        self.save("20300101_010101", FINISHED[:16], tail='{"t": 206, "eve')
        text = self.call("20300101_010101")
        self.assertIn("1 行读不出来", text)

    def test_never_writes_into_the_run_folder(self):
        folder = self.save("20300101_010101", FINISHED)
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        self.call(folder)
        self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})

    def test_bad_arguments_are_refused(self):
        self.save("20300101_010101", FINISHED)
        for args in (["没有这一趟"], ["20300101_010101"] * 3):
            err = StringIO()
            with self.subTest(args=args), redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                rr.main(args)
            self.assertEqual(stop.exception.code, 2)
        self.assertIn("一趟或两趟", err.getvalue())


if __name__ == "__main__":
    unittest.main()
