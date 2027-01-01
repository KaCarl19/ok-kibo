"""发现页的四块：以前的和今天的合起来一只算一只，和地图、首页数的一样多；能筛；看错了能说、能找回来；
上千条也不卡；清旧画面只在用户点了以后，清的就是列出来的那几趟，和 run_recorder.prune 一条规矩。全用合成数据。"""
from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QAccessible, QColor, QImage, QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox

from tests import _floating_env as env
from tests.test_home_panels import Board, Home, clipped, inside, settle, words
from tests.test_ui_state import NOW, facts, last

load_tests = env.own_process(__name__)
TODAY = "2026-12-22"                         # NOW 那一刻的游戏日


def at(day, hour, minute=0):
    from src.kibo.records import BEIJING
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def find(id, when=None, **more):
    from src.kibo.run_index import day_of
    from src.ui.panels.p_found import Find
    when = when or at(22, 10)
    return Find(**{**dict(id=id, region="xysg", x=4100., y=4090., at=when, day=day_of(when), place=f"唤雷遗迹传送点东边 {id}0 米", guess="可能是 库库",
                          kinds="最可能是库库（六成），也可能是雪绒（三成）", how="看小地图上的图标认出来的，大约差 8 米。", raw="图上的位置 4100, 4090"), **more})


def mark(id, first, **more):
    return {**dict(id=id, region="xysg", x=4100., y=4090., edge=False, first=first, last=first, hits=5, precise_hits=3, radius=8., source="小地图图标推算",
                   verified_frames=True), **more}


def record(when, **more):
    from src.kibo.records import KiboRecord
    return KiboRecord(**{**dict(time_bj=f"{when:%Y-%m-%d %H:%M:%S}", region="xysg", x=4100., y=4090., route=None, source="apmap_notice", accuracy_m=8.), **more})


class Plain(unittest.TestCase):
    """不碰界面的那一半。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")
        env.app()                                                # 列表那几个类要用到，先建好

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))


class Data(Plain):
    def store(self, *marks, deleted=()):
        """真的标记本。now 是今天 21 点。"""
        from src.kibo.kibo_marks import KiboMarks
        store = KiboMarks(self.folder / "marks.json", clock=lambda: at(22, 21).timestamp())
        store.data["marks"] += marks
        store.data["deleted"] += deleted
        store.version += 1
        return store

    def test_old_records(self):
        from src.ui.panels.p_found import old_of
        snap = {"id": "p1", "x": 4000., "y": 4001., "sure": .9, "kibo": [["库库", .6], ["雪绒", .3]], "version": "1"}
        got = old_of([record(at(20, 21, 5), mark_id="k1", screenshot="a.jpg", snap=snap), record(at(21, 3, 59), kind="异色"),
                      record(at(21, 4), x=None, y=None), record(at(21, 5), region="别处"), replace(record(at(21, 6)), time_bj="坏的")])
        self.assertEqual(["k1", "r1"], [one.id for one in got], "没有位置、不认识的图、坏掉的时间都不进来")
        first, second = got
        self.assertEqual((4000., 4001., "a.jpg", "可能是 库库"), (first.x, first.y, first.shot, first.guess), "标在对准过的位置，和图上的星一样")
        self.assertEqual("最可能是库库（六成），也可能是雪绒（三成）", first.kinds)
        self.assertEqual("位置对准了，就在它平时站的地方。", first.how)
        self.assertEqual("图上的位置 4100, 4090", first.raw)
        self.assertEqual(("2026-12-20", "异色"), (second.day, second.guess), "凌晨 4 点以前算前一天")
        self.assertIn("异色", second.kinds)
        self.assertFalse(first.mark or second.mark, "以前的没有今天的标记，不能说看错了")

    def test_old_ones_said_to_be_wrong(self):
        """以前哪天标成看错了的还在列表里，划掉，不算进只数。"""
        from src.ui.panels.p_found import old_of
        self.assertEqual(["", "old"], [one.wrong for one in old_of([record(at(20, 21)), record(at(20, 22), wrong=True)])])

    def test_today_counts_like_the_old_home(self):
        """今天几只，和旧首页、大地图是同一个算法。"""
        from src.kibo.kibo_marks import is_confirmed
        from src.ui.panels.p_found import today_of, twins_of
        t0 = at(22, 9).timestamp()
        store = self.store(mark("a", t0), mark("b", t0 + 60, x=5000.), mark("c", t0, x=6000., precise_hits=0, edge=True), mark("d", t0, x=7000., doubt="多半看错了"),
                           mark("e", t0, x=4101., same_as="a"), mark("f", t0, x=8000., precise_hits=0, restored=True),
                           deleted=(mark("g", t0 + 5, x=9000.), mark("h", t0, x=9001., same_as="g"), {"region": "xysg", "x": 1., "y": 1.}))
        finds = today_of(store)
        counted = [one.id for one in finds if not one.wrong]
        self.assertEqual(["b", "a", "f"], counted)
        self.assertEqual(sum(is_confirmed(m) for m in store.marks(include_suspect=True)), len(counted))
        self.assertEqual({"g": "you", "d": "auto"}, {one.id: one.wrong for one in finds if one.wrong}, "说过看错了的也在，才找得回来；同一只只列一行")
        self.assertEqual(frozenset({"e"}), twins_of(store))

    def test_which_are_still_there_comes_first(self):
        """还在的在前，最后看到的最前；标过的收到后面，看错了的最后。只数一只都不少。"""
        from src.ui.panels.p_found import old_of, today_of, together
        t0, hour = at(22, 9).timestamp(), 3600
        store = self.store(mark("a", t0, last=t0 + 9 * hour), mark("b", t0 + hour, x=5000.), mark("c", t0 + 2 * hour, x=6000., last=t0 + 3 * hour), mark("d", t0 + 4 * hour, x=7000.),
                           mark("e", t0 + 5 * hour, x=7100., near_at=t0 + 6 * hour, last=t0 + 11 * hour), mark("f", t0, x=8000., same_as="b", near_at=t0 + 10 * hour),
                           deleted=(mark("g", t0 + 5, x=9000.),))
        store.say("d", "away")
        store.say("c", "caught")
        finds = {one.id: one for one in today_of(store)}
        self.assertEqual(["b", "a", "e", "d", "c", "g"], list(finds))
        self.assertEqual(at(22, 15), finds["e"].last, "只在边上闪过的，不算看到它")
        self.assertEqual(at(22, 19), finds["b"].last, "同一只的另一条后来看到过，照最晚的")
        self.assertEqual([("away", True), ("caught", True), ("", False)], [(finds[id].caught, finds[id].over) for id in "dcb"])
        self.assertIn("改回还在", finds["d"].told)
        self.assertIn("最后看到 18:00", finds["a"].said)
        old = old_of([record(at(21, 20), mark_id="z"), record(at(21, 22), mark_id="y", over="caught")])
        self.assertEqual(["b", "a", "e", "d", "c", "g", "z", "y"], [one.id for one in together(old, tuple(finds.values()))])
        self.assertEqual(["", "caught"], [one.caught for one in old], "昨天抓到了哪几只还看得出来，没写过的照样读")

    def test_when_the_next_ones_come(self):
        from src.ui.panels.p_found import renew_left, today_words
        self.assertEqual(["13 小时 28 分", "24 小时", "1 分钟", "59 分钟", "1 小时"],
                         [renew_left(now) for now in (NOW, at(22, 4), at(22, 3, 59), at(22, 3, 1), at(22, 3))])
        self.assertEqual(["13 小时", "28 分钟"], [renew_left(now, short=True) for now in (NOW, at(23, 3, 32))])
        some = (find("1"), find("2", caught="caught"), find("3", caught="away"), find("4", caught="left"), find("5", wrong="you"), find("6", at(21, 9)))
        self.assertEqual("今天 4 只，还在 2 只，已经抓到了 1 只，去了没有 1 只。北京时间凌晨 4 点换新的一批，还有 13 小时 28 分。", today_words(some, NOW))
        self.assertEqual("北京时间凌晨 4 点换新的一批，还有 23 小时 59 分。", today_words(some, at(23, 4, 1)), "过了 4 点，昨天的不再当成还在")

    def test_one_kibo_is_one_row(self):
        """今天的照地图上的标记（它越看越准），以前的照记录。同一只按标记的编号认，不重复算。"""
        from src.ui.panels.p_found import old_of, together
        old = old_of([record(at(20, 21), mark_id="z"), record(at(22, 9), mark_id="a", screenshot="a.jpg"), record(at(22, 9), mark_id="e")])
        today = (find("b", at(22, 11), mark=True), find("a", at(22, 9), mark=True, wrong="you"))
        rows = together(old, today, frozenset({"e"}))
        self.assertEqual([("b", ""), ("a", "a.jpg"), ("z", "")], [(one.id, one.shot) for one in rows])
        self.assertEqual("you", rows[1].wrong)

    def test_how_the_place_is_known(self):
        from src.ui.panels.p_found import old_of
        said = [old_of([record(at(22, 9), note=note, accuracy_m=off)])[0].how for note, off in
                (("小地图图标推算", 7.6), ("小地图边缘方向", 55), ("小地图多方位交会", 11), ("照画面标记推的位置", 18), ("小地图位置＋画面标记", 8), ("", None))]
        self.assertEqual(["看小地图上的图标认出来的，大约差 8 米。", "只在小地图边上看到过，位置是估的，大约差 55 米。",
                          "从几个方向都看到过，算出来的位置，大约差 11 米。", "照它头上的标记推出来的位置，大约差 18 米。飞近了会对得更准。",
                          "看小地图上的图标认出来的，大约差 8 米。", "位置是认出来的，可能差一点。"], said)

    def test_days_and_sizes(self):
        from src.ui.panels.p_found import day_words, run_when, size_words
        self.assertEqual(["今天", "昨天", "12 月 20 日", "2025 年 12 月 31 日", "?"],
                         [day_words(day, TODAY) for day in (TODAY, "2026-12-21", "2026-12-20", "2025-12-31", "?")])
        self.assertEqual(["1 MB", "40 MB", "0.1 GB", "3.2 GB"], [size_words(n) for n in (0, 40 << 20, 110 << 20, int(3.2 * 2 ** 30))])
        self.assertEqual(["今天 04:10", "昨天 03:50", "别的"], [run_when(name, TODAY) for name in ("20261222_041000", "20261222_035000", "别的")])


class Disk(Plain):
    """占多少、清哪几趟，和真的清法一条规矩。"""

    def runs(self):
        root = self.folder / "runs"
        for i in range(9):                                       # 九趟，中间一趟没有画面、一趟要一直留着
            run = root / f"202612{10 + i}_101010"
            (run / "frames").mkdir(parents=True)
            for name in ("log.jsonl", "summary.md", "coverage.json"):
                (run / name).write_text("留着", "utf-8")
            if i != 6:
                for k in range(3):
                    (run / "frames" / f"{k}.jpg").write_bytes(b"x" * (1000 + i))
                (run / "evidence.PNG").write_bytes(b"y" * 500)
                (run / "probe_0001_burst").mkdir()
                (run / "probe_0001_burst" / "0000.jpg").write_bytes(b"p" * 70)
        (root / "20261211_101010" / "keep.txt").write_text("", "utf-8")
        (root / "我的备份" / "frames").mkdir(parents=True)
        (root / "我的备份" / "frames" / "a.jpg").write_bytes(b"z")
        return root

    def test_what_is_listed_is_what_goes(self):
        from src.kibo.run_recorder import prune
        from src.ui.panels.p_found import disk_use
        root, rested = self.runs(), []
        before = disk_use(root, rest=lambda: rested.append(1))
        self.assertEqual((7, 1, 9), (before.runs, before.kept, len(rested)))
        self.assertEqual(["20261212_101010", "20261210_101010"], [name for name, _size in before.old])
        pictures = lambda: {p.relative_to(root).as_posix(): p.stat().st_size for p in root.rglob("*") if p.suffix.lower() in (".jpg", ".png")}
        was = pictures()
        self.assertEqual(sum(size for name, size in was.items() if not name.startswith("我的备份")), before.size)
        count, freed = prune(root)
        gone = was.keys() - pictures().keys()
        self.assertEqual({name for name, _size in before.old}, {name.partition("/")[0] for name in gone})
        self.assertEqual((sum(size for _name, size in before.old), 10), (freed, count))
        self.assertTrue(all((root / f"202612{10 + i}_101010" / name).is_file() for i in range(9) for name in ("log.jsonl", "summary.md", "coverage.json")))
        after = disk_use(root)
        self.assertEqual((5, 1, ()), (after.runs, after.kept, after.old))

    def test_nothing_there(self):
        from src.ui.panels.p_found import Disk, disk_use
        self.assertEqual(Disk(), disk_use(self.folder / "没有这个文件夹"))


class History(Board):
    """发现记录。"""

    def setUp(self):
        from src.ui.panels.p_found import HistoryPanel
        self.panel = self.put(HistoryPanel(), 604, 560)
        self.rows = (find("5", at(22, 14)), find("4", at(22, 9), wrong="you"), find("3", at(21, 20), region="fls"), find("2", at(21, 9)), find("1", at(19, 9)))

    def shown(self):
        return [one[0] if isinstance(one, tuple) else one.id for one in self.panel.list.rows.rows]

    def tick(self, box):
        """勾一下，和点它一样。"""
        box.toggle()
        box.clicked.emit()

    def pick(self, box, value):
        box.setCurrentIndex(box.findData(value))
        box.activated.emit(box.currentIndex())
        settle()

    def test_by_day_newest_first(self):
        panel = self.feed(self.panel, facts(), finds=self.rows)
        self.assertEqual(["今天", "5", "今天标过的", "4", "昨天", "3", "2", "12 月 19 日", "1"], self.shown())
        self.assertEqual("一共 4 只。新芽山谷最多，3 只。", panel.total.text())
        self.assertEqual(("今天", "还在 1 只"), panel.list.rows.rows[0], "看错了的还列着，不算只数")
        self.assertEqual("今天 1 只，还在 1 只。北京时间凌晨 4 点换新的一批，还有 13 小时 28 分。", panel.now.text())
        self.assertEqual([], clipped(panel))
        self.feed(panel, facts(), finds=self.rows[:1])
        self.assertEqual("一共 1 只，都在新芽山谷。", panel.total.text())

    def test_the_chart_everyone_made(self):
        """没参加、一只都没有的也能看。点了由外壳去打开网页；网址空着就没有这一处。"""
        from src.kibo import stats_cloud
        for rows in ((), self.rows):
            panel, asked = self.feed(self.panel, facts(), finds=rows), []
            panel.pressed.connect(asked.append)
            self.assertTrue(panel.chart.isVisible())
            panel.chart.clicked.emit()
            self.assertEqual(["see_chart"], [one.do for one in asked])
            self.assertEqual([], clipped(panel))
            panel.pressed.disconnect(asked.append)
        with patch.object(stats_cloud, "ADDRESS", ""):
            self.assertFalse(self.feed(self.panel, facts(), finds=self.rows[:1]).chart.isVisible())

    def test_told_ones_go_behind(self):
        """标过的收到后面单独一段。勾一下只看还在的；过了 4 点，昨天的一只都不算还在。最窄最矮时不切字。"""
        rows = (find("a", last=at(22, 14, 5)), find("b"), find("c", caught="caught"), find("d", caught="away"), find("e", wrong="you"), find("f", at(21, 9), caught="caught"))
        self.panel.setGeometry(0, 0, 480, 300)
        panel = self.feed(self.panel, facts(), finds=rows)
        self.assertEqual(["今天", "a", "b", "今天标过的", "c", "d", "e", "昨天", "f"], self.shown())
        self.assertEqual([("今天", "还在 2 只"), ("今天标过的", "3 只"), ("昨天", "1 只")], [one for one in panel.list.rows.rows if isinstance(one, tuple)])
        self.assertEqual("今天（4 只）", panel.days.itemText(1), "标过的照样算一只")
        self.assertEqual([], clipped(panel))
        self.assertTrue(inside(panel, panel.still) and panel.list.height() >= 80, panel.list.height())
        self.tick(panel.still)
        settle()
        self.assertEqual(["今天", "a", "b"], self.shown())
        self.feed(panel, replace(facts(), now=at(23, 4, 1)), finds=rows)
        self.assertEqual([], self.shown())
        self.assertEqual("还在的一只都没有。", panel.empty.text())
        self.tick(panel.still)
        settle()
        self.assertEqual("昨天", self.shown()[0])

    def test_three_ways_to_narrow_it_down(self):
        panel = self.feed(self.panel, facts(), finds=self.rows)
        names = lambda box: [box.itemText(i) for i in range(box.count())]
        self.assertEqual(["两张图都看", "新芽山谷（3 只）", "弗利斯城邦（1 只）"], names(panel.maps))
        self.assertEqual(["哪天的都看", "今天（1 只）", "昨天（2 只）", "12 月 19 日（1 只）"], names(panel.days))
        self.pick(panel.maps, "fls")
        self.assertEqual(["昨天", "3"], self.shown())
        self.pick(panel.maps, "")
        self.pick(panel.days, "2026-12-21")
        self.assertEqual(["昨天", "3", "2"], self.shown())
        self.pick(panel.days, "")
        self.tick(panel.still)
        settle()
        self.assertEqual(["今天", "5"], self.shown(), "每天凌晨 4 点换一批，今天的才还在")
        self.tick(panel.still)
        settle()
        self.assertEqual(9, len(self.shown()))
        self.pick(panel.days, TODAY)
        self.pick(panel.maps, "fls")
        self.assertEqual("这样筛一只都没有，换一种看看。", panel.empty.text())
        self.feed(panel, facts(), finds=self.rows + (find("0", at(18, 9)),))            # 又多了一只，选过的还选着
        self.assertEqual((TODAY, "fls"), (panel.days.currentData(), panel.maps.currentData()))

    def test_before_there_is_anything(self):
        self.feed(self.panel, facts(), finds=None)
        self.assertEqual(["正在翻以前的记录…"], words(self.panel))
        self.feed(self.panel, facts(), finds=())
        self.assertEqual(["还没有记录。去首页点「开始跑图」，或者打开首页的「帮我盯着」，发现了就会记到这里。"], words(self.panel))

    def test_picking_with_mouse_and_keys(self):
        panel = self.feed(self.panel, facts(), finds=self.rows)
        index = panel.list.rows.index
        panel.list.clicked.emit(index(0, 0))
        self.assertEqual([], self.did(), "那一天的标题不是一只，点了不算")
        panel.list.clicked.emit(index(1, 0))
        self.assertEqual([("pick_find", "5")], self.did())
        self.feed(panel, facts(), finds=self.rows, find=self.rows[0])
        self.assertEqual(1, panel.list.currentIndex().row())
        panel.window().activateWindow()
        panel.list.setFocus()
        for _ in range(2):                                       # 中间隔着「今天标过的」那一行标题
            QApplication.sendEvent(panel.list, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(("pick_find", "4"), self.did()[-1])

    def test_two_thousand_rows(self):
        """列表只画看得见的那几行，换一批、挑一只都不能卡住界面。"""
        from src.ui.panels.p_found import FindPaint
        many = tuple(find(str(i), at(22, 14) - timedelta(minutes=40 * i), region=("xysg", "fls")[i % 2]) for i in range(2000))
        spent, painted = {}, []
        under = FindPaint.under                                  # 每画一行叫一次。不能换 paint：框架会记着换上去的那个，拆了以后还去叫它

        def cpu(name, call):
            began = time.process_time()
            call()
            spent[name] = time.process_time() - began
        with patch.object(FindPaint, "under", lambda *args: (painted.append(1), under(*args))):
            cpu("first", lambda: self.feed(self.panel, facts(), finds=many))
            cpu("same", lambda: self.feed(self.panel, facts(), finds=many))
            cpu("pick", lambda: self.feed(self.panel, facts(), finds=many, find=many[1500]))
            painted.clear()
            self.panel.list.viewport().grab()
        self.assertTrue(5 < len(painted) < 30, len(painted))
        self.assertLess(spent["same"], .02)
        self.assertLess(max(spent.values()), .25, spent)         # 换一批要排一遍，只在打开这一页和多了一只时才有


class One(Board):
    """这一只。"""

    def setUp(self):
        from src.ui.panels.p_found import OnePanel
        self.panel = self.put(OnePanel(), 480, 260)
        self.every = [getattr(self.panel, name) for name in ("see", "got", "none", "here", "bad", "back")]
        self.buttons = lambda: [button.text() for button in self.every if button.isVisible()]

    def test_nothing_to_pick_yet(self):
        """一只都还没有的，不叫他去点一只。"""
        self.feed(self.panel, facts(), finds=())
        self.assertEqual(["以后这里放它的截图、在哪、几点看到的。"], words(self.panel))
        self.feed(self.panel, facts(), finds=(find("1", at(22, 14)),))
        self.assertEqual(["在「发现记录」里点一只，这里就写它的详细情况。"], words(self.panel))

    def test_what_it_says(self):
        panel = self.feed(self.panel, facts())
        self.assertEqual((["在「发现记录」里点一只，这里就写它的详细情况。"], []), ([text for text in words(panel)], self.buttons()))
        one = find("1", at(22, 14, 5), mark=True)
        self.feed(panel, facts(), find=one)
        said = words(panel)
        for text in (one.kinds, "今天 14:05 看到的", one.how):
            self.assertIn(text, said)
        self.assertNotIn(one.raw, said, "核对用的数字只在进阶里")
        self.assertEqual(["在地图上看", "抓到了", "去了没有", "看错了"], self.buttons())
        self.assertIn(one.raw, words(self.feed(panel, facts(), find=one, advanced=True)))
        self.assertEqual([], clipped(panel))
        panel.see.clicked.emit()
        panel.bad.clicked.emit()
        self.assertEqual([("see_find", "1"), ("wrong_find", "1")], self.did())

    def test_caught_and_not_there_can_be_taken_back(self):
        panel = self.feed(self.panel, facts(), find=find("1", mark=True))
        panel.got.clicked.emit()
        panel.none.clicked.emit()
        self.assertEqual([("caught_find", "1"), ("away_find", "1")], self.did())
        for how in ("caught", "away", "gone"):
            self.feed(panel, facts(), find=find("1", mark=True, caught=how, told="那一句。", last=at(22, 14, 5)))
            self.assertEqual(["在地图上看", "改回还在"], self.buttons())
            self.assertIn("那一句。", words(panel))
            self.assertIn("今天 10:00 头一次看到，最后看到 14:05", words(panel))
        panel.here.clicked.emit()
        self.assertEqual(("here_find", "1"), self.did()[-1])
        for one in (find("1", mark=True, caught="left"), find("1", mark=True, wrong="you"), find("1", at(21, 9), caught="caught")):
            self.feed(panel, facts(), find=one)
            self.assertEqual({"left": 4, "": 2, "caught": 1}[one.caught], len(self.buttons()), "留给他的还在；以前的标不了")

    def test_buttons_stay_when_it_is_narrow_and_low(self):
        """最窄 300、最矮 210：按钮自己折行，先收起不要紧的字，一个按钮都不能掉到外面。"""
        self.panel.setGeometry(0, 0, 300, 210)
        for more in ({}, dict(caught="away", told="你标的去了没有。以后路过又看到它，软件会自己改回还在。", last=at(22, 14, 5)), dict(wrong="auto")):
            for advanced in (False, True):
                with self.subTest(more, advanced=advanced):
                    panel = self.feed(self.panel, facts(), find=find("1", mark=True, **more), advanced=advanced)
                    self.assertEqual([], [button.text() for button in self.every if button.isVisible() and not inside(panel, button)])
                    self.assertEqual([], clipped(panel))
        self.panel.setGeometry(0, 0, 480, 420)
        settle()
        self.assertTrue(self.panel.kinds.isVisible() and self.panel.how.isVisible(), "地方够了，收起来的字要回来")

    def test_said_wrong_can_be_taken_back(self):
        for why, said in (("you", "你说过这只看错了，没算进只数。"), ("auto", "软件后来从旁边飞过，没再看到，多半看错了，没算进只数。亲眼见过就点「找回来」。")):
            self.feed(self.panel, facts(), find=find("1", mark=True, wrong=why))
            self.assertIn(said, words(self.panel))
            self.assertEqual(["在地图上看", "找回来"], self.buttons())
        self.panel.back.clicked.emit()
        self.assertEqual([("back_find", "1")], self.did())
        self.feed(self.panel, facts(), find=find("9", at(19, 9)))
        self.assertEqual(["在地图上看"], self.buttons(), "以前的没有标记了，说不了看错")

    def test_picture_only_when_there_is_room(self):
        shot = QImage(960, 540, QImage.Format.Format_RGB32)
        shot.fill(QColor("green"))
        self.panel.resize(480, 190)
        self.feed(self.panel, facts(), find=find("1", mark=True), shot=shot)
        self.assertFalse(self.panel.image.isVisible(), "地方不够，先保证字和按钮")
        self.assertTrue(inside(self.panel, self.panel.see))
        self.panel.resize(480, 420)
        settle()
        self.assertTrue(inside(self.panel, self.panel.image) and inside(self.panel, self.panel.see))
        self.assertEqual([], clipped(self.panel))


class Runs(Board):
    """每趟结果。"""

    def test_lines(self):
        """飞自己的线那趟，不写第几段：它的段和整张图的对不上。"""
        from src.ui.panels.p_found import run_lines, run_title
        self.assertEqual("新芽山谷，跑完了，没有新的", run_title(last(ended="done", found=0)))
        for run, title, lines in (
                (last(id="20261222_135000", ended="done", missed=0, total=3, blocked=2, height=(20.4, 31.), frames=True), "新芽山谷，跑完了，发现 2 只",
                 ["3 段都到了终点。", "没有漏掉的点。", "被挡住 2 次，都自己绕开了。", "多半时候离地 20 到 31 米。", "画面还存着。"]),
                (last(ended="help", why="hungry", missed=4), "新芽山谷，没跑完，发现 2 只",
                 ["停在第 2 段，共 3 段。", "停下来是因为：坐骑饿了。", "漏了 4 个点。", "画面已经清掉了，日志和小结还在。"]),
                (last(ended="stopped", why="found", reopened=1), "新芽山谷，没跑完，发现 2 只",
                 ["停在第 2 段，共 3 段。", "停下来是因为：发现了一只，按你选的停下来。", "掉线重开过 1 次。", "画面已经清掉了，日志和小结还在。"]),
                (last(whole=False, ended="done", missed=None), "新芽山谷，飞了一条自己的线，发现 2 只", ["画面已经清掉了，日志和小结还在。"]),
                (last(whole=False, route="auto", ended="done", missed=None), "新芽山谷，飞了今天还没看过的地方，发现 2 只", ["画面已经清掉了，日志和小结还在。"]),
                (last(whole=False, route="goto", regions=("fls",), ended="done", found=0, missed=None), "弗利斯城邦，去一个地方，没有新的",
                 ["画面已经清掉了，日志和小结还在。"]),
                (last(whole=False, route="eggs", regions=("fls",), ended="done", found=0, missed=None), "弗利斯城邦，去捡蛋了，没有新的",
                 ["画面已经清掉了，日志和小结还在。"]),
                (last(whole=False, regions=(), found=None), "飞了一条自己的线", ["停下来是因为：你点了停止。", "画面已经清掉了，日志和小结还在。"])):
            with self.subTest(title):
                got = run_lines(run)
                self.assertEqual(title, run_title(run))
                if "发现了一只" in "".join(lines):               # 原话在 texts.py，这里只认意思
                    lines[1] = got[1]
                    self.assertIn("发现", got[1])
                self.assertEqual([line.rstrip("。") for line in lines], [line.rstrip("。") for line in got])
                if not run.whole:
                    self.assertNotIn("段", title + "".join(got))

    def test_open_one(self):
        from src.ui.panels.p_found import RunsPanel
        panel = self.put(RunsPanel(), 480, 300)
        self.feed(panel, facts())
        self.assertEqual(["还没跑过。跑完一趟，这里就多一行。"], words(panel))
        runs = tuple(last(id=f"202612{22 - i}_1{i}0000") for i in range(8))
        self.feed(panel, facts(), runs=runs)
        height = panel.list.sizeHintForRow(1)
        panel.list.clicked.emit(panel.list.rows.index(1, 0))
        self.assertEqual([("pick_run", "20261221_110000")], self.did())
        self.feed(panel, facts(), runs=runs, run="20261221_110000")
        self.assertGreater(panel.list.sizeHintForRow(1), height + 30, "点开以后要长高，字才放得下")
        self.assertIn("昨天 11:00", panel.list.rows.data(panel.list.rows.index(1, 0)))
        self.assertIn("停在第 2 段", panel.list.rows.data(panel.list.rows.index(1, 0)))
        self.assertTrue(panel.folder.isVisible())
        panel.folder.clicked.emit()
        panel.list.clicked.emit(panel.list.rows.index(1, 0))
        self.assertEqual([("open_run", "20261221_110000"), ("pick_run", "")], self.did()[1:])


class Space(Board):
    """占了多少地方。"""

    def setUp(self):
        from src.ui.panels.p_found import Disk, DiskPanel
        self.panel = self.put(DiskPanel(), 480, 150)
        self.disk = Disk(3 << 30, 7, (("20261212_101010", 40 << 20), ("20261210_101010", 60 << 20)), 1)

    def test_what_it_says(self):
        from src.ui.panels.p_found import Disk
        self.assertIn("正在数跑图画面占了多少…", words(self.feed(self.panel, facts())))
        self.assertIn("现在没有存着的跑图画面。", words(self.feed(self.panel, facts(), disk=Disk())))
        self.assertFalse(self.panel.now.isVisible())
        said = "".join(words(self.feed(self.panel, facts(), disk=self.disk)))
        self.assertIn("跑图画面占了 3.0 GB，存着最近 7 趟。", said)
        self.assertIn("放了 keep.txt 的 1 趟一直留着，不算在里面，也不删。", said)
        self.assertTrue(self.panel.now.isEnabled())
        self.feed(self.panel, facts(), disk=replace(self.disk, old=()))
        self.assertFalse(self.panel.now.isEnabled())
        self.assertIn("只留最近 5 趟的画面，更早的自动删。", "".join(words(self.feed(self.panel, facts(), disk=self.disk, clean=True))))

    def test_lists_first_and_asks_again(self):
        """先列出要清哪几趟，再点一次才清；清单刚出来的那一下点了不算，回车落在「算了」上。"""
        from src.ui import actions
        panel = self.feed(self.panel, facts(), disk=self.disk)
        panel.window().activateWindow()
        panel.now.setFocus()
        panel.now.clicked.emit()
        clock = [50.]
        with patch.object(actions, "_now", lambda: clock[0]):
            self.feed(panel, facts(), disk=self.disk, asking=self.disk.old)
            said = "".join(words(panel))
            for part in ("要清掉这 2 趟的画面，确认吗？", "12 月 12 日 10:10、12 月 10 日 10:10", "能腾出 100 MB", "日志和小结不删"):
                self.assertIn(part, said)
            self.assertEqual([], clipped(panel))
            self.assertTrue(inside(panel, panel.yes) and inside(panel, panel.no), "清单出来，按钮得点得到")
            self.assertIs(panel.no, QApplication.focusWidget())
            panel.yes.clicked.emit()
            self.assertEqual([("clean_ask", None)], self.did())
            clock[0] += 1
            panel.yes.clicked.emit()
        self.assertEqual(("clean_yes", self.disk.old), self.did()[-1], "清的就是列出来的那几趟")
        self.assertIn("正在清…", words(self.feed(panel, facts(), disk=self.disk, cleaning=True)))


class Page(Home):
    """真的主窗口，真的标记本和记录本，都在临时目录里。"""
    mode = "advanced"

    def setUp(self):
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.records import DEFAULT_PATH
        shutil.rmtree("user_data/runs", ignore_errors=True)
        for path in (Path("user_data/marks.json"), Path(DEFAULT_PATH)):
            path.unlink(missing_ok=True)
        super().setUp()
        self.set_up()
        self.store = self.service.kibo_marks = KiboMarks("user_data/marks.json")

    def seen_today(self, id, **more):
        """今天看到一只。刚过 4 点时往回数会跑到昨天，所以就用现在。"""
        self.store.data["marks"].append(mark(id, time.time(), **more))
        self.store.version += 1

    def write(self, *records):
        from src.kibo.records import DEFAULT_PATH, record_fields
        Path(DEFAULT_PATH).write_text("".join(json.dumps(record_fields(one), ensure_ascii=False) + "\n" for one in records), "utf-8")

    def wait(self, ready, seconds=5.):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            env.pump(.02)
        self.assertTrue(ready())

    def body(self, name):
        return self.shell.widgets[f"found/{name}"]

    def old_run(self, i, size=1000):
        """第 i 天的一趟，有画面。"""
        run = Path("user_data/runs") / f"202611{10 + i}_101010"
        (run / "frames").mkdir(parents=True)
        (run / "log.jsonl").write_text("", "utf-8")
        (run / "frames" / "a.jpg").write_bytes(b"x" * size)
        return run

    def pictures(self):
        return sorted(p.parts[-3] for p in Path("user_data/runs").rglob("*.jpg"))


class Browsing(Page):
    def test_what_each_mode_shows(self):
        shell = self.shell
        shell.go("found")
        self.assertEqual([["history"], ["one", "runs", "disk"]], shell.bench.shape)
        self.window._kibo_mode.choose("simple")
        self.assertEqual([["history"], ["one"]], shell.bench.shape)
        self.assertTrue(self.body("history").isVisible())
        self.assertFalse(self.body("disk").isVisible())
        self.assertIn("found", self.shown_nav())

    def test_said_wrong_stays_wrong_tomorrow(self):
        """说过看错了的写进长期记录：凌晨 4 点标记清空以后还是划掉的，不会又算进只数。找回来的去掉，软件自己认定的也写。"""
        from src.kibo.records import BEIJING, RecordBook
        self.seen_today("k1")
        self.seen_today("k2", x=6000.)
        self.write(*(record(datetime.now(BEIJING), mark_id=id) for id in ("k1", "k2")))
        wrong = lambda: [one.mark_id for one in RecordBook().all() if one.wrong]
        self.shell.do(SimpleNamespace(do="wrong_find", arg="k1"))
        self.wait(lambda: wrong() == ["k1"])
        self.shell.do(SimpleNamespace(do="back_find", arg="k1"))
        self.wait(lambda: wrong() == [])
        next(one for one in self.store.data["marks"] if one["id"] == "k2")["doubt"] = "多半看错了"         # 跑完一趟，软件自己认定的
        self.store.version += 1
        self.shell.beat()
        self.wait(lambda: wrong() == ["k2"])
        self.wait(lambda: "wrong" not in self.shell._busy)          # 文件先写完，这一次才算做完
        with patch.object(RecordBook, "mark_wrong", side_effect=OSError("正被占着")), patch("src.ui.panels.shell.logger"):
            self.shell.do(SimpleNamespace(do="wrong_find", arg="k1"))
            self.shell.beat()
            self.assertIn("wrong", self.shell._busy)
            self.wait(lambda: "wrong" not in self.shell._busy)
        self.shell.beat()
        self.assertNotIn("wrong", self.shell._busy, "刚没写成，不要一拍一拍地去撞")
        self.assertEqual(["k2"], wrong())
        self.shell._wrong_at -= 30                                 # 过了半分钟，标记没再变过，也自己补上
        self.shell.beat()
        self.wait(lambda: wrong() == ["k1", "k2"])

    def test_a_special_mimic_the_trip_found_first(self):
        """捡宝箱的那条线先认准的，界面照样写进长期记录：不写的话凌晨 4 点一清空就没了。没写成的过一阵再写。"""
        from src.kibo.records import MIMIC, RecordBook
        self.seen_today("它")
        kept = lambda: [(one.mark_id, one.source) for one in RecordBook().all()]
        next(one for one in self.store.data["marks"] if one["id"] == "它").update(mimic=102106, snap={"why": "宝箱怪不住在刷新点上"})
        with patch.object(RecordBook, "mimic", side_effect=OSError("正被占着")), patch("src.ui.panels.shell.logger"):
            self.store.version += 1
            self.shell.beat()
            self.wait(lambda: "wrong" not in self.shell._busy)
        self.assertNotIn(("它", MIMIC), kept())
        self.shell._wrong_at -= 30
        self.shell.beat()
        self.wait(lambda: kept() == [("它", MIMIC)])

    def test_what_he_ticked_shows_and_stays(self):
        """点「抓到了」：列表收到后面，地图跟着变，长期记录写上一笔，过了 4 点还看得出来。点错改得回来，只数一只不少。"""
        from src.kibo.records import BEIJING, RecordBook
        self.seen_today("k1")
        self.seen_today("k2", x=6000.)
        self.write(*(record(datetime.now(BEIJING), mark_id=id) for id in ("k1", "k2")))
        self.shell.go("found")
        self.wait(lambda: self.body("history").finds is not None)
        over = lambda: {one.mark_id: one.over for one in RecordBook().all() if one.over}
        listed = lambda: [one[0] if isinstance(one, tuple) else one.id for one in self.body("history").list.rows.rows]
        self.shell.do(SimpleNamespace(do="caught_find", arg="k1"))
        self.shell.do(SimpleNamespace(do="away_find", arg="k2"))
        self.wait(lambda: over() == {"k1": "caught", "k2": "away"})
        self.shell.do(SimpleNamespace(do="here_find", arg="k2"))
        self.wait(lambda: over() == {"k1": "caught"})
        self.shell.beat()
        self.assertEqual(["今天", "k2", "今天标过的", "k1"], listed())
        self.assertEqual("今日特殊奇波 2 只，还在 1 只", self.page("MapTab").summary.text())
        with patch.object(type(self.page("MapTab")), "_focus_mark") as focus:
            for id in ("k1", "k2"):
                self.shell.do(SimpleNamespace(do="see_find", arg=id))
        self.assertEqual([2, 1], [len(call.args) for call in focus.call_args_list], "不在了的，地图上不能说那里有一只")
        self.assertEqual(2, len(self.store.marks()))
        before = self.store.version
        self.shell.do(SimpleNamespace(do="caught_find", arg="没有这一只"))
        self.assertEqual(before, self.store.version)

    def test_caught_is_written_even_if_it_was_only_glimpsed(self):
        """只看准过一眼、长期记录里还没有的，他点了「抓到了」：它不会再被看到第二眼，这时候就补上，不然过了凌晨 4 点就没了。去了没有的不补。"""
        from src.kibo.records import RecordBook
        self.seen_today("k1", precise_hits=1)
        self.seen_today("k2", x=6000., precise_hits=1)
        self.shell.do(SimpleNamespace(do="away_find", arg="k2"))
        self.shell.do(SimpleNamespace(do="caught_find", arg="k1"))
        self.wait(lambda: [(one.mark_id, one.over) for one in RecordBook().all()] == [("k1", "caught")])

    def test_brought_back_is_kept_for_good(self):
        """软件认定看错、他说亲眼见过的：以前只在今天的标记里，长期记录从来没有。找回来就补上一条，过了凌晨 4 点还在。从哪里找回来的都一样。"""
        from src.kibo.records import RecordBook
        self.write()
        ids = lambda: [one.mark_id for one in RecordBook().all()]
        self.seen_today("k1", doubt="多半看错了", precise_hits=0)
        self.seen_today("k2", x=6000., doubt="多半看错了", precise_hits=0)
        self.shell.beat()
        self.wait(lambda: "wrong" not in self.shell._busy)
        self.assertEqual([], ids())
        self.shell.do(SimpleNamespace(do="back_find", arg="k1"))
        self.wait(lambda: ids() == ["k1"])
        self.assertTrue(self.store.restore("k2"))                  # 「可能看错的特殊奇波」那个框里点的
        self.shell.beat()
        self.wait(lambda: ids() == ["k1", "k2"])
        self.assertEqual([False, False], [one.wrong for one in RecordBook().all()])
        self.store.version += 1
        self.shell.beat()
        self.wait(lambda: "wrong" not in self.shell._busy)
        self.assertEqual(["k1", "k2"], ids(), "不会越写越多")

    def test_old_records_are_read_behind_the_scenes(self):
        """上千条要几百毫秒，读的时候界面照样动。"""
        from src.ui.panels import shell as module
        gate, asked = Event(), []

        class Slow:
            def all(self):
                asked.append(1)
                gate.wait(5)
                return [record(at(19, 9))]
        self.write(record(at(19, 9)))
        self.addCleanup(gate.set)
        with patch.object(module, "RecordBook", Slow):
            began = time.monotonic()
            self.shell.go("found")
            self.shell.beat()
            env.pump()
            self.assertLess(time.monotonic() - began, 3)
            self.assertEqual("正在翻以前的记录…", self.body("history").empty.text())
            self.assertEqual(1, len(asked), "正在读就不再开一份")
            gate.set()
            self.wait(lambda: self.body("history").list.isVisible())
            self.shell.beat()
            self.assertEqual(1, len(asked), "文件没变就不重读")
        self.assertEqual("一共 1 只，都在新芽山谷。", self.body("history").total.text())
        self.write(record(at(19, 9)), record(at(20, 9), x=5000.))                       # 又记了一只
        self.shell.beat()
        self.wait(lambda: "一共 2 只" in self.body("history").total.text())

    def test_wrong_then_back(self):
        """说看错了，首页、发现页、地图一起变；找回来也一样。"""
        self.seen_today("k1", snap={"id": "p1", "x": 4000., "y": 4001., "sure": .9, "kibo": [["库库", .9]], "version": "1"})
        shell, page = self.shell, self.page("MapTab")
        shell.beat()
        self.assertEqual("1 只", shell.widgets["home/today"].count.text())
        shell.go("found")
        self.wait(lambda: self.body("history").list.isVisible())
        self.body("history").list.clicked.emit(self.body("history").list.rows.index(1, 0))
        env.pump()
        one = self.body("one")
        self.assertEqual("k1", one.one.id)
        with patch.object(type(page), "_focus_mark") as focus:
            one.see.clicked.emit()
        focus.assert_called_once_with({"region": "xysg", "x": 4000., "y": 4001.})       # 跳到图上那颗星，不是认出来的原始位置
        self.assertIs(page, self.window.current_page())
        shell.go("found")
        one.bad.clicked.emit()
        env.pump()
        self.assertEqual([], self.store.marks())
        with patch.object(type(page), "_focus_mark") as focus:
            one.see.clicked.emit()
        self.assertEqual("", focus.call_args.args[1], "看错了的，地图上不能说那里有一只")
        shell.go("found")
        self.assertTrue(one.back.isVisible() and not one.bad.isVisible())
        shell.go("home")
        self.assertEqual("0 只", shell.widgets["home/today"].count.text())
        shell.go("found")
        one.back.clicked.emit()
        env.pump()
        self.assertEqual(["k1"], [m["id"] for m in self.store.marks()])
        self.assertEqual("还在 1 只", self.body("history").list.rows.rows[0][1])
        self.assertIn("找回来了。", self.says())

    def test_the_doubtful_ones(self):
        """像真的、没看清的，一下看一只；看错了收起来的，能翻出来看为什么。对话框上的按钮都报得出名字。"""
        from src.kibo.kibo_marks import CROSSED, LIKELY
        shell, page = self.shell, self.page("MapTab")
        self.seen_today("a", x=5000., doubt="多半看错了：飞过去没再看到")
        self.seen_today("b", x=6000., precise_hits=0, source=CROSSED, radius=9., hits=LIKELY)
        self.seen_today("c", x=7000., precise_hits=0, source=CROSSED, radius=9., hits=2)          # 只闪过两眼的不提
        shell.go("home")
        self.tick()
        today = shell.widgets["home/today"]
        self.assertEqual(("可能还有 1 只", "可能看错的 1 只", "0 只"), (today.likely.text(), today.doubted.text(), today.count.text()))
        with patch.object(type(page), "_focus_mark") as focus:
            today.likely.clicked.emit()
        self.assertEqual("b", focus.call_args.args[0]["id"])
        self.assertIs(page, self.window.current_page())
        shell.do(SimpleNamespace(do="see_doubted", arg=None))
        from ok.ui.qt.kit.dialogs import Dialog
        dialog = next(one for one in self.window.findChildren(Dialog) if one.isVisible())
        buttons = [button for button in dialog.findChildren(QAbstractButton) if button.isVisible()]
        self.assertEqual({"找回来", "关闭"}, {QAccessible.queryAccessibleInterface(button).text(QAccessible.Text.Name) for button in buttons})
        next(button for button in buttons if button.text() == "找回来").clicked.emit()
        env.pump()
        shell.go("home")
        self.assertEqual("1 只", today.count.text())

    def test_seen_only_from_afar_is_listed_too(self):
        """只看到方向、没近看过的那只：发现记录里照实写「可能还有」，不算进只数，简易里也有。点了去地图上看，不能说那里就有一只。"""
        from src.kibo.kibo_marks import CROSSED, LIKELY
        shell, page = self.shell, self.page("MapTab")
        far = dict(precise_hits=0, edge=True, source=CROSSED, radius=9., hits=LIKELY)
        self.seen_today("a", x=5000.)
        self.seen_today("b", x=6000., **far)
        self.seen_today("c", x=7000., **(far | dict(hits=2)))
        self.seen_today("d", x=7500., mine={"how": "caught", "at": time.time()})
        for mode in ("advanced", "simple"):
            self.window._kibo_mode.choose(mode)
            shell.go("found")
            self.wait(lambda: self.body("history").list.isVisible())
            history = self.body("history")
            rows = history.list.rows.rows
            self.assertEqual([("今天", "还在 1 只"), "a", ("可能还有", "1 只"), "b", ("今天标过的", "1 只"), "d"], [one if isinstance(one, tuple) else one.id for one in rows], mode)
            self.assertEqual("一共 2 只，都在新芽山谷。", history.total.text())
            self.assertIn("今天 2 只，还在 1 只", history.now.text())
            self.assertIn("没看清", history.list.rows.said(rows[3]))
        shell.do(SimpleNamespace(do="pick_find", arg="b"))
        one = self.body("one")
        self.assertEqual("没飞近看清过，位置大约差 25 米。跑图的最后，软件会自己飞过去看一眼。", one.how.text())
        self.assertEqual((True,) * 4 + (False,), tuple(button.isVisible() for button in (one.see, one.got, one.none, one.bad, one.here)), "没看清的也说得出抓到了没有（玩家 2026-12-30）")
        for button, tag, group, total in ((one.none, "去了没有", "今天标过的", 2), (one.got, "已经抓到了", "今天标过的", 3)):
            button.clicked.emit()
            env.pump()
            self.tick()
            rows = self.body("history").list.rows
            self.assertEqual(["a", "d", "b"] if tag == "去了没有" else ["a", "b", "d"], [row.id for row in rows.rows if not isinstance(row, tuple)])
            self.assertIn(tag, rows.said(next(row for row in rows.rows if getattr(row, "id", "") == "b")))
            self.assertIn(f"一共 {total} 只", self.body("history").total.text(), "抓到了的算一只，去了没有的不算")
            self.assertEqual((False, True), (one.got.isVisible(), one.here.isVisible()))
            one.here.clicked.emit()
            env.pump()
            self.tick()
            self.assertTrue(one.got.isVisible(), "点错了改得回来")
        with patch.object(type(page), "_focus_mark") as focus:
            one.see.clicked.emit()
        self.assertEqual("那只没看清的奇波", focus.call_args.args[1])
        shell.go("home")
        self.assertEqual("2 只", shell.widgets["home/today"].count.text())
        self.store.data["marks"][1].update(precise_hits=3, edge=False, hits=20)              # 飞过去看清了
        self.store.version += 1
        shell.go("found")
        self.assertEqual({"a", "b", "d"}, {one.id for one in history.list.rows.rows if not isinstance(one, tuple)})
        self.assertEqual("一共 3 只，都在新芽山谷。", history.total.text())

    def test_already_gone(self):
        self.seen_today("k1")
        self.shell.go("found")
        self.wait(lambda: self.body("history").list.isVisible())
        self.shell.do(SimpleNamespace(do="pick_find", arg="k1"))
        self.store.data["marks"].clear()
        self.shell.do(SimpleNamespace(do="wrong_find", arg="k1"))
        self.assertIn("这一只今天的标记已经不在了。", self.says())

    def test_the_picture_comes_later(self):
        from src.ui.panels import p_found
        for name, colour in (("a", "red"), ("b", "blue")):
            image = QImage(1920, 1080, QImage.Format.Format_RGB32)
            image.fill(QColor(colour))
            image.save(f"user_data/{name}.png")
        self.write(record(at(19, 9), mark_id="a", screenshot="user_data/a.png"), record(at(19, 8), x=5000., mark_id="b", screenshot="user_data/b.png"),
                   record(at(19, 7), x=6000., mark_id="c", screenshot="user_data/没有了.png"))
        self.window.resize(1920, 1040)
        self.shell.go("found")
        self.wait(lambda: self.body("history").list.isVisible())
        read, load = [], p_found.load_shot
        with patch.object(p_found, "load_shot", lambda path: (read.append(path), load(path))[1]):
            for id in ("a", "b"):                                # 第一张还没读完就换了一只
                self.shell.do(SimpleNamespace(do="pick_find", arg=id))
            self.wait(lambda: self.body("one").image.isVisible())
        self.assertEqual("#0000ff", self.body("one").source.toImage().pixelColor(5, 5).name())
        self.assertEqual("user_data/b.png", read[-1])
        self.shell.do(SimpleNamespace(do="pick_find", arg="c"))
        env.pump(.1)
        self.assertFalse(self.body("one").image.isVisible())

    def test_the_last_run_opens_where_the_details_are(self):
        run = self.flown(ended="done")
        self.shell.widgets["home/last"].see.clicked.emit()
        env.pump()
        self.assertEqual(("found", run.id), (self.shell.bench.current, self.body("runs").paint.open))
        self.window._kibo_mode.choose("simple")
        self.shell.go("home")
        self.shell.widgets["home/last"].see.clicked.emit()
        self.assertEqual("found", self.shell.bench.current)

    def test_a_beat_with_two_thousand_finds(self):
        base = at(21, 12)
        self.write(*(record(base - timedelta(minutes=30 * i), x=4100. + i % 900, mark_id=f"m{i}") for i in range(2000)))
        for i in range(30):
            self.seen_today(f"t{i}", x=4100. + 60 * i)
        self.shell.go("found")
        self.wait(lambda: self.body("history").list.isVisible(), 20)
        spent = []
        for _ in range(9):
            began = time.process_time()
            self.shell.beat()
            env.pump()
            spent.append(time.process_time() - began)
        self.assertLess(sorted(spent)[4], .05, spent)

    def test_everything_has_a_name(self):
        """外壳里每个按钮、每个下拉框、每张列表都叫得出名字，只有图标的也一样。"""
        self.seen_today("k1")
        shell, nameless = self.shell, []
        self.ai.enabled = True
        type(self.task).KEYS_UP_ON_PAUSE = True
        self.addCleanup(lambda: setattr(type(self.task), "KEYS_UP_ON_PAUSE", False))
        frame = self.out(self.page("MapTab"))
        for editing in (False, True):
            self.host.set_unlocked(editing)
            for page in ("home", "found"):
                shell.go(page)
                shell.do(SimpleNamespace(do="pick_find", arg="k1"))
                for f in (self.RUN | dict(fresh=self.finds(3)), self.HELP, {}):
                    self.now(**f)
                    tops = [shell.top, shell.nav, self.host.strip, frame.title_bar, frame.stop_strip, frame.alerts,
                            *(panel for panel in shell.bench.shells.values() if not panel.plain)]
                    for top in tops:
                        for widget in (*top.findChildren(QAbstractButton), *top.findChildren(QComboBox)):
                            if widget.isVisible() and not QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name):
                                nameless.append((page, type(top).__name__, type(widget).__name__, widget.objectName(), widget.toolTip()))
        self.assertEqual([], sorted(set(nameless)))
        self.assertEqual(["发现记录"], [QAccessible.queryAccessibleInterface(self.body("history").list).text(QAccessible.Text.Name)])


class Cleaning(Page):
    """旧画面：没人点过就绝不删。"""

    def runs(self, count):
        return [self.old_run(i) for i in range(count)]

    def finish_a_run(self):
        self.now(**self.RUN)
        self.now(ending="done", maps=("xysg",), minutes=30)
        self.wait(lambda: "disk" not in self.shell._busy and "clean" not in self.shell._busy)
        settle()

    def notes(self):
        return [row.title.full for row in self.shell.stack.rows]

    def button(self, text):
        return next(b for row in self.shell.stack.rows for b in row.buttons if b.text() == text)

    def test_asked_once_and_only_a_yes_cleans(self):
        from src.kibo import run_recorder
        self.runs(7)
        with patch.object(run_recorder, "prune", wraps=run_recorder.prune) as prune:
            self.finish_a_run()
            self.assertEqual(1, len(self.notes()))
            self.assertEqual(["好", "先留着"], [b.text() for b in self.shell.stack.rows[0].buttons])
            prune.assert_not_called()
            self.button("先留着").clicked.emit()
            self.assertEqual([], self.notes())
            self.assertIs(False, self.shell.prefs.data["clean"])
            self.finish_a_run()
            self.assertEqual([], self.notes(), "只问一次")
            prune.assert_not_called()
        self.assertEqual(7, len(self.pictures()))

    def test_not_asked_while_someone_is_needed(self):
        """坐骑饿了正要人去喂，这时候不问清不清画面。等他处理完、点了「今天不跑了」再问。"""
        self.runs(7)
        self.now(**self.RUN)
        self.now(**self.HELP)
        env.pump(.1)
        self.assertEqual({}, {key: note for key, note in self.shell.notes.items() if key == "clean"})
        self.now()
        self.wait(lambda: "clean" in self.shell.notes)

    def test_yes_is_remembered(self):
        self.runs(6)
        self.finish_a_run()
        self.button("好").clicked.emit()
        self.wait(lambda: len(self.pictures()) == 5)
        self.assertIs(True, self.shell.prefs.data["clean"])
        self.old_run(7)
        self.finish_a_run()                                      # 以后每跑完一趟自己清，不再问
        self.wait(lambda: len(self.pictures()) == 5)
        self.assertNotIn("20261111_101010", self.pictures())
        self.assertEqual([], self.notes())
        self.assertTrue(all((run / "log.jsonl").is_file() for run in Path("user_data/runs").iterdir() if run.is_dir()))

    def test_unanswered_is_not_a_yes(self):
        """问了没答、软件重开，也不能当成答应了。"""
        self.runs(6)
        self.finish_a_run()
        self.assertIsNone(self.shell._clean_answer())
        self.finish_a_run()
        self.assertEqual(6, len(self.pictures()))

    def ask_ages_ago(self, asked):
        """没答就关了软件，再打开：那句话没了，只剩存下来的那一笔。"""
        self.shell.notes.pop("clean", None)
        self.shell.prefs.put(seen={**self.shell._seen(), "clean_ask": asked})
        self.finish_a_run()

    def test_unanswered_is_asked_again_later(self):
        self.runs(7)
        self.finish_a_run()
        at, size = self.shell._seen()["clean_ask"]
        self.assertEqual(2000, size, "当时要清的那两趟")
        self.assertLess(abs(time.time() - at), 60)
        gb, day = 1 << 30, 86400
        for asked, again in (([at - 6 * day, size], False), ([at - 8 * day, size], True), ([at, size - gb], True), ([at, size - gb + 1], False),
                             ([at + 30 * day, size], True), (True, True), ("?", True)):                # 电脑的钟往回拨过；1.2.2 以前只记着问过
            with self.subTest(asked=asked):
                self.ask_ages_ago(asked)
                if again:
                    self.wait(lambda: "clean" in self.shell.notes)          # 数大小和问是后台前后两件，电脑忙的时候中间有空档
                self.assertEqual(again, "clean" in self.shell.notes)
        self.assertEqual(7, len(self.pictures()), "再问几次也绝不替他点头")

    def test_asked_at_the_end_of_a_second(self):
        """后半秒问的，马上再看：刚问过，不再问。以前四舍五入记到了后一秒，像是钟往回拨了。"""
        self.runs(7)
        with patch("src.ui.panels.shell.time.time", return_value=time.time() // 1 + .9):
            self.finish_a_run()
            self.assertFalse(self.shell._ask_clean(self.shell._seen()["clean_ask"][1]))

    def test_no_means_never_again(self):
        self.runs(7)
        self.finish_a_run()
        self.button("先留着").clicked.emit()
        self.ask_ages_ago([0, 0])
        self.assertNotIn("clean", self.shell.notes)

    def test_by_hand(self):
        from src.ui import actions
        self.enterContext(patch.object(actions, "FLIP_S", 0))
        self.runs(7)
        self.shell.go("found")
        disk = self.body("disk")
        self.wait(lambda: disk.now.isVisible() and disk.now.isEnabled())
        disk.now.clicked.emit()
        env.pump()
        self.assertEqual(7, len(self.pictures()), "先列出来，还没点第二下")
        self.old_run(8)                                          # 清单出来以后又多了一趟，要清的就不是列出来的那几趟了
        disk.yes.clicked.emit()
        self.wait(lambda: "clean" not in self.shell._busy)
        settle()
        self.assertEqual(8, len(self.pictures()))
        self.assertIn("要清掉这 3 趟的画面，确认吗？", words(disk))
        disk.yes.clicked.emit()
        self.wait(lambda: len(self.pictures()) == 5)
        self.wait(lambda: not disk.now.isEnabled() and disk.now.isVisible())
        self.assertIsNone(self.shell._clean_answer(), "手动清一次不等于答应以后自动清")

    def test_not_while_running(self):
        self.runs(7)
        self.shell.go("found")
        self.wait(lambda: self.body("disk").now.isEnabled())
        self.now(**self.RUN)
        self.body("disk").now.clicked.emit()
        self.assertIn("先停下正在做的事，才能清。", self.says())
        self.assertFalse(self.body("disk").yes.isVisible())

    def test_run_started_with_the_list_out(self):
        """清单列出来以后才开跑的，点「清掉」也不清：一下删几万个文件，游戏会卡。停下来再点才清。"""
        from src.ui import actions
        self.enterContext(patch.object(actions, "FLIP_S", 0))
        self.runs(7)
        self.shell.go("found")
        disk = self.body("disk")
        self.wait(lambda: disk.now.isVisible() and disk.now.isEnabled())
        disk.now.clicked.emit()
        env.pump()
        self.now(**self.RUN)
        disk.yes.clicked.emit()
        self.wait(lambda: "clean" not in self.shell._busy)
        settle()
        self.assertEqual(7, len(self.pictures()))
        self.assertIn("先停下正在做的事，才能清。", self.says())
        self.now()
        disk.yes.clicked.emit()
        self.wait(lambda: len(self.pictures()) == 5)


if __name__ == "__main__":
    unittest.main()
