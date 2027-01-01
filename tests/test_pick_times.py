"""把一趟捡蛋、捡宝箱拆成一段一段的（tools/pick_times.py）。全是编的行，没有真的位置和编号。"""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools import pick_times as pt

MOVED = "分步计时（秒）已骑乘 开图=1.00 选点=3.00 确认=2.00 加载=3.00 等技能栏=1.00 召唤=4.00"


def said(t, text):
    return {"t": t, "event": text}


def tick(t):
    return {"t": t, "frame": 1, "seg": "第 1/2 处宝箱", "target": 0, "located": True, "mounted": True}


def opened(t=0., label="第 1/2 处宝箱"):
    """顺顺当当的一处：0 秒动身，传送 10 秒，叫坐骑 4 秒，起飞 2 秒，路上 10 秒，46 秒记完账。"""
    return [said(t, f"测试的图 {label}"), said(t + 10., "长按空格召唤坐骑"), said(t + 14., MOVED), tick(t + 14.2),
            said(t + 14.5, "起飞爬升开始"), said(t + 16., "分步计时（秒）独立爬升 起飞=1.50"), said(t + 16., "起飞爬升结束"), tick(t + 16.2), tick(t + 25.),
            {"t": t + 26.7, "chest_step": "turn"}, {"t": t + 28., "chest_step": "there"},
            {"t": t + 29.5, "chest_says": "有"}, {"t": t + 30., "chest_says": "有"}, {"t": t + 32., "chest_foot": [0., 1.]},
            {"t": t + 33., "chest_says": "有"}, {"t": t + 33., "chest_aim": [0., 0.]}, {"t": t + 36., "chest_says": "有"},
            {"t": t + 44., "still": "chest_7_f1"}, {"t": t + 44.5, "ground_bound": True, "ground_start": True},
            {"t": t + 45., "ground_bound": True, "ground_start": False}, {"t": t + 46., "chest_done": 7, "chest_state": "开了"},
            said(t + 46., "捡宝箱：" + label.removesuffix("宝箱") + "，开了")]


class SplitTests(unittest.TestCase):
    def one(self, log):
        spots, _whole = pt.split(log)
        self.assertEqual(len(spots), 1)
        return spots[0]

    def near(self, spot, **want):
        self.assertEqual({k: round(v, 1) for k, v in spot.spent.items()}, want)

    def test_every_second_lands_in_one_phase(self):
        spot = self.one(opened())
        self.near(spot, 传送=10., 叫坐骑=4., 起飞=2.0, 路上=10., 停到上空=2., 看有没有=2., 看旁边=2., 下降对准=4., 下来到按完=8., 等结果=.5, 记账=1.5)
        self.assertAlmostEqual(sum(spot.spent.values()), 46.)
        self.assertEqual((spot.result, spot.tries, spot.seen), ("开了", 1, 4))
        self.assertEqual(spot.transfers[0]["选点"], 3.)

    def test_already_riding_is_not_a_summon(self):
        """看完没有、接着飞下一处的，人一直骑着：放平镜头那两秒不能算成叫坐骑，也不能说传送过。"""
        spot = self.one([said(0., "测试的图 第 1/2 处宝箱"), tick(2.), tick(9.), {"t": 10., "chest_step": "there"}, {"t": 12., "chest_says": "没有"},
                         {"t": 20., "chest_done": 7}, said(20., "捡宝箱：第 1/2 处，今天没有")])
        self.near(spot, 起飞=2., 路上=7.3, 停到上空=.7, 看有没有=10.)
        self.assertEqual(spot.result, "今天没有")

    def test_second_go_is_all_waste(self):
        """头一回没看清，传送走再来：再来的那一回里不管做到哪一步，都算没成重来；传送的次数照记。"""
        log = [row for row in opened() if row["t"] <= 30.] + [said(31., "捡宝箱：先看到有，再看又没有了"), said(31., "测试的图 第 1/2 处宝箱，再试一次")]
        spot = self.one(log + [row for row in opened(31.)[1:-1]] + [said(77., "捡宝箱：第 1/2 处，没看清，先看到有，再看又没有了")])
        self.assertAlmostEqual(spot.spent["没成重来"], 46.)
        self.assertAlmostEqual(sum(spot.spent.values()), 77.)
        self.assertEqual((spot.tries, spot.result, len(spot.transfers)), (2, "没看清", 2))

    def test_mimic_after_the_book(self):
        """记完账还在跑开、回头看宝箱怪：不能算进记账。路上起的名字不带第几处，不是新的一处。"""
        log = opened()[:-1] + [said(46.1, "测试的图 离宝箱怪远一点"), {"t": 50., "event": "长按空格召唤坐骑"}, said(60., "捡宝箱：第 1/2 处，是宝箱怪")]
        spot = self.one(log)
        self.assertAlmostEqual(spot.spent["宝箱怪"], 14.)
        self.assertAlmostEqual(spot.spent["记账"], 1.5)

    def test_egg(self):
        spot = self.one([said(0., "测试的图 第 2/4 个蛋"), said(1., "长按空格召唤坐骑"), tick(5.), tick(20.), {"t": 21., "egg_step": "forward"}, {"t": 23., "egg_step": "there"},
                         {"t": 24., "egg_aim": [0., 0.]}, {"t": 27., "egg_aim": [0., 0.]}, {"t": 31., "still": "egg_9_f1"}, {"t": 36., "ground_bound": True, "ground_start": True},
                         {"t": 37.5, "egg_done": 9}, said(37.5, "捡蛋：第 2/4 个，捡到「普通奇波蛋」")])
        self.near(spot, 叫坐骑=5., 路上=15.3, 停到上空=2.7, 看有没有=1., 下降对准=3., 下来到按完=4., 等结果=5., 记账=1.5)
        self.assertEqual(spot.result, "捡到")

    def test_cut_short_spot_is_dropped(self):
        """最后一处走到一半停下的不算一处，时间归到「别的」。"""
        spots, whole = pt.split(opened() + opened(50., "第 2/2 处宝箱")[:6])
        self.assertEqual((len(spots), whole), (1, 66.))
        lines = pt.table(spots, whole)
        self.assertEqual(lines[-1][0], "别的")
        self.assertAlmostEqual(lines[-1][3], 20.)
        self.assertAlmostEqual(sum(line[3] for line in lines), whole)
        self.assertEqual([line[3] for line in lines[:-1]], sorted((line[3] for line in lines[:-1]), reverse=True))
        self.assertEqual(pt.table([], 0.), [])


class FileTests(unittest.TestCase):
    def test_reads_only_and_says_no_place(self):
        """坏行跳过；印出来的没有编号、没有坐标；文件夹里不多出东西。"""
        with TemporaryDirectory() as root:
            log = Path(root) / "log.jsonl"
            log.write_text("".join(json.dumps(row | {"x": 4321., "y": 1234.}, ensure_ascii=False) + "\n" for row in opened()) + "坏行\n[1]\n{\"t\": 4", encoding="utf8")
            before = log.read_bytes()
            with redirect_stdout(StringIO()) as out:
                pt.main([root, root, "--each"])
            self.assertEqual([path.name for path in Path(root).iterdir()], ["log.jsonl"])
            self.assertEqual(log.read_bytes(), before)
        for word in ("4321", "1234", "chest_7"):
            self.assertNotIn(word, out.getvalue())
        self.assertIn("合起来", out.getvalue())
        self.assertIn("下来到按完", out.getvalue())


if __name__ == "__main__":
    unittest.main()
