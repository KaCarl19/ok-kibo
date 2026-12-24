"""统计页的两块。上面：每个地方看过几次、出过几只、和该出的比，看得太少就说数据不足，跑图时不数。
下面：参加大家的统计默认关；会传什么一条一条写清，自己打勾才开始；传到哪天、为什么没传上、怎么停、怎么删，都说得清。
网址空着时这件事不存在。刷新点、记录、那边的回话全是编的，不联网。"""
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from string import Formatter
import sys
from threading import Event, RLock, current_thread, main_thread
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QScrollArea
from shiboken6 import isValid
from tests.test_home_panels import clipped, settle, space, words
from tests.test_set_panel import Panels
from tests.test_ui_texts import JARGON, OTHER_NAMES

load_tests = env.own_process(__name__)
SPLIT = {"团团兽": {"异色": .5, "闪光": .5}, "墩墩兽": {"异色": .2, "闪光": .8}}


def day(back: int) -> str:
    """几天前的游戏日。"""
    from src.kibo.records import BEIJING
    from src.kibo.run_index import day_of
    return day_of(datetime.now(BEIJING) - timedelta(days=back))


def table(region, count=3, expect=.01):
    """编一张图的刷新点：编号 101 起，隔 40 米一个，双数的点会出两种。"""
    from src.kibo import snap
    rows = [{"id": 101 + n, "x": 4096. + n * 160 % 3000, "y": 4096. + n // 19 * 160, "ground": 50., "site": f"群落{n}", "expect": expect * (1 + n % 3),
             "kibo": [["团团兽", .75], ["墩墩兽", .25]] if n % 2 else [["团团兽", 1.]], "stand": [[4096. + n * 160 % 3000, 4096. + n // 19 * 160, 50.]]} for n in range(count)]
    return snap.Table(rows, .25 if region == "xysg" else .3, "1")


def specs() -> dict:
    """登记表里要加的那一行。登记好以后就用登记表里的。"""
    from src.kibo import stats_cloud
    from src.ui.panels import p_stats, registry
    if hasattr(registry, "STATS"):
        return {spec.id: spec for spec in registry.STATS if isinstance(spec, registry.PanelSpec)}
    page, panel, only = registry.PageSpec, registry.PanelSpec, registry.ADVANCED
    row = registry._new(
        page("stats", "stats.page", "grid", modes=only, group="look", wide=((1, ("tally", "share")),)),
        panel("tally", "stats.tally", p_stats.TallyPanel, modes=only, min_w=360, min_h=250, grow=True),
        panel("share", "stats.share", p_stats.SharePanel, modes=only, min_w=360, tall=150, label="send", when=stats_cloud.opened))
    return {spec.id: spec for spec in row if isinstance(spec, registry.PanelSpec)}


def wording() -> dict:
    """这一页的话。登记以前写在 p_stats.WORDS，登记的时候搬进 texts.py。"""
    from src.ui import texts
    from src.ui.panels import p_stats
    return getattr(p_stats, "WORDS", None) or {key: text for key, text in texts.TEXTS.items() if key.startswith("stats.") or key in ("says.tally", "says.share")}


class Marks:
    """今天的标记。"""

    def __init__(self):
        self.lock, self.data = RLock(), {"day": day(0), "marks": [], "deleted": []}

    def ensure_day(self):
        return False


class Page(Panels):
    ADDRESS = "https://stats.example.invalid"
    POINTS, follow = 3, False

    def setUp(self):
        super().setUp()
        from src.kibo import snap, stats_cloud, stats_local
        from src.kibo.map_service import MapService
        from src.ui import actions
        from src.ui.panels import p_stats
        outside = [name for name, module in list(sys.modules.items()) if name.split(".")[0] == "src" and not Path(getattr(module, "__file__", None) or env.BOX).resolve().is_relative_to(env.BOX.resolve())]
        self.assertEqual([], outside, "这几样是从仓库里导入的，会碰到主人的东西")
        self.s, self.cloud, self.stats = p_stats, stats_cloud, stats_local
        for old in Path("user_data").glob("stats_queue*"):
            old.unlink()
        self.assertTrue(stats_cloud.PATH.resolve().is_relative_to(env.BOX.resolve()))
        self.days, self.marks, self.told, self.reply = [], Marks(), [], {}
        self.tables = {region: table(region, self.POINTS) for region in ("xysg", "fls")}
        self.now, self.counted, self.wait = 0., [], None

        def history(records, rest=lambda: None, since="", until="9999", **_more):
            self.counted.append(since)
            for _ in self.days:
                if self.wait is not None:
                    self.wait.wait(5)
                rest()
            return [one for one in self.days if since <= one.day <= until]
        for target, name, value in ((snap, "table_for", lambda region, *_: self.tables.get(region)), (stats_cloud, "_split", lambda: SPLIT), (stats_local, "history", history),
                                    (stats_cloud, "ADDRESS", self.ADDRESS), (stats_cloud, "web", lambda _address: self.send), (p_stats, "_desk", None), (p_stats, "_busy", False),
                                    (MapService, "instance", classmethod(lambda _cls: NS(kibo_marks=self.marks)))):
            self.enterContext(patch.object(target, name, value))
        self.addCleanup(self.finish)

    def finish(self):
        """后台的都走完再收，不然它们会写到下一条用例里去。"""
        if self.wait is not None:
            self.wait.set()
        if self.s._desk is not None:
            self.until(lambda: not any(one.busy for one in (self.s._desk.counting, self.s._desk.asking, self.s._desk.sending)))

    def send(self, path, body, still):
        """假的那一头。"""
        if not still():
            raise self.cloud.Stopped
        self.told.append((path, json.loads(body) if body else None))
        reply = self.reply.get(path.split("?")[0], (200, '{"ok":true}'))
        if isinstance(reply, Exception):
            raise reply
        return reply

    # ---- 编记录 ----
    def fly(self, back, found=None, region="xysg", seen=None, loose=0):
        from src.kibo.swept import SURE
        self.days.append(self.stats.Day(day(back), region, dict.fromkeys(seen or self.tables[region].ids.tolist(), SURE), found or {}, loose))

    def agree(self):
        """当作点过同意了。"""
        self.assertTrue(self.consent.agree("upload_found"))
        self.desk().share.tidy()

    def later(self, seconds):
        """时间往后拨。"""
        self.now += seconds
        self.desk().share.clock = lambda: time.time() + self.now

    def desk(self):
        return self.s.desk()

    # ---- 摆出来 ----
    def open(self, name, width=0, height=0):
        """不给高就照台面的来：按内容给高度的，里面变了跟着变。"""
        with patch("tests.test_set_panel.specs", specs):
            body = self.show(name, width, height)
        self.follow = not height and not self.frame.spec.grow
        self.quiet()
        return body

    def until(self, ready, seconds=10.):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            env.pump(.005)
        self.assertTrue(ready(), "等太久了")

    def quiet(self):
        """后台的都做完，再喂一拍。"""
        for _ in range(3):
            self.beat()
            desk = self.desk()
            self.until(lambda: not any(one.busy for one in (desk.counting, desk.asking, desk.sending)))
        settle()
        for _ in range(2 if self.follow else 0):
            self.frame.setGeometry(0, 0, self.frame.width(), self.frame.tall(self.frame.width()))
            settle()

    def tap(self, button):
        self.assertTrue(button.isVisible(), f"「{button.text()}」看不见")
        self.assertTrue(button.isEnabled(), f"「{button.text()}」点不动")
        button.clicked.emit()
        self.quiet()

    def says(self, *texts):
        for text in texts:
            self.assertTrue(any(text in one for one in words(self.body)), f"没写「{text}」：{words(self.body)}")

    def silent(self, *texts):
        for text in texts:
            self.assertEqual([], [one for one in words(self.body) if text in one])

    def shown(self) -> list:
        """列表上现在是哪几行。"""
        return self.body.list.rows.rows if self.body.list.isVisible() else []

    def fits(self, what=""):
        """字没切掉，看得见的都在这一块里面，谁也没压着谁。"""
        body, boxes = self.body, []
        self.assertEqual([], clipped(body), what)
        rolls = body.findChildren(QScrollArea)
        for kind in (QAbstractButton, QLabel):
            for widget in body.findChildren(kind):
                if not widget.isVisible() or any(roll.widget() and roll.widget().isAncestorOf(widget) for roll in rolls if isinstance(roll, QScrollArea) and hasattr(roll, "widget")):
                    continue
                if isinstance(widget, QLabel) and (not widget.text() or isinstance(widget.parentWidget(), QAbstractButton)) or widget.parentWidget() is self.body.list:
                    continue
                rect = QRect(widget.mapTo(body, QPoint(0, 0)), widget.size())
                self.assertTrue(body.rect().contains(rect), f"{what} 露到外面去了：{widget.text()} {rect} {body.rect()}")
                boxes.append((widget.text(), rect))
        for i, (name, rect) in enumerate(boxes):
            for other, spot in boxes[i + 1:]:
                self.assertTrue((rect & spot).isEmpty(), f"{what}「{name}」和「{other}」叠在一起了")


class TallyTests(Page):
    def test_what_was_seen_against_what_should_come(self):
        self.fly(3, {102: ["异色"]}, loose=1)
        self.fly(2)
        self.fly(2, {101: ["没认出类型"], 102: ["闪光"]}, region="fls")
        self.open("tally", 480, 420)
        self.says("新芽山谷：看过 6 次，出过 1 只，按游戏里定的概率该出 0.1 只，数据不足。", "弗利斯城邦：看过 3 次，出过 2 只，按游戏里定的概率该出不到 0.1 只，数据不足。")
        self.says("一天算看过一次", "另有 1 只没算进去", "数据不足，说不出哪里更容易出")
        rows = self.shown()
        self.assertEqual(6, len(rows))
        self.assertEqual({"xysg-102", "fls-101", "fls-102"}, {one.id for one in rows[:3]}, "出过的在前")
        first = next(one for one in rows if one.id == "xysg-102")
        self.assertEqual("新芽山谷　看过 2 次，出过 1 只，该出不到 0.1 只", first.line)
        self.assertRegex(first.title, "传送点|说不出地名")
        self.assertTrue(all(not one.tag for one in rows), "一处都不够，就不一行一行地写")
        self.assertNotIn("%", "".join(words(self.body)), "不拿百分比糊弄人")

    def test_enough_says_more_or_less(self):
        self.tables = {"xysg": table("xysg", 3, .5)}
        for back in range(1, 21):
            self.fly(back, {101: ["异色"], 102: ["异色", "闪光"], 103: ["异色"] if back == 1 else []} if back != 1 else {103: ["异色"]})
        self.open("tally", 480, 420)
        tags = {one.id: one.tag for one in self.shown()}
        self.assertEqual({"xysg-101": "比该出的多", "xysg-102": "比该出的多", "xysg-103": "差得太多"}, tags)
        self.says("右边没有写字的，是看得还太少")

    def test_open_one_for_the_rest(self):
        self.tables = {"xysg": table("xysg", 3, .5)}
        for back in range(1, 21):
            self.fly(back, {102: ["异色"], 101: ["闪光"] if back < 9 else []})
        body = self.open("tally", 480, 460)
        view, row = body.list, next(i for i, one in enumerate(self.shown()) if one.id == "xysg-102")
        low = view.visualRect(view.rows.index(row, 0)).height()
        view.clicked.emit(view.rows.index(row, 0))
        settle()
        self.assertGreater(view.visualRect(view.rows.index(row, 0)).height(), low + 20)
        said = view.rows.said(view.rows.rows[row])
        self.assertIn("最可能是团团兽", said)
        self.assertIn("异色 20", said)
        self.assertRegex(said, r"大约是游戏里定的 0\.\d 到 1\.\d 倍")
        view.clicked.emit(view.rows.index(row, 0))
        settle()
        self.assertEqual(low, view.visualRect(view.rows.index(row, 0)).height(), "再点一下收起来")

    def test_far_off_says_which_way(self):
        """多得离谱和少得离谱，原因不一样。"""
        self.tables = {"xysg": table("xysg", 1), "fls": table("fls", 1, 1.5)}
        for back in range(1, 21):
            self.fly(back, {101: ["异色"]})
            self.fly(back, {101: ["异色"]} if back == 1 else {}, region="fls")
        self.open("tally", 480, 460)
        rows = {one.id: one for one in self.shown()}
        self.assertEqual({"差得太多"}, {one.tag for one in rows.values()})
        self.assertIn("可能是游戏在加概率", "".join(rows["xysg-101"].more))
        self.assertIn("可能是有的没认出来", "".join(rows["fls-101"].more))
        self.assertNotIn("加概率", "".join(rows["fls-101"].more))

    def test_by_kibo(self):
        for back in range(1, 5):
            self.fly(back, {102: ["异色"]})
        body = self.open("tally", 480, 420)
        body.how.set_current("kibo")
        self.quiet()
        self.assertEqual(["团团兽", "墩墩兽"], [one.title for one in self.shown()])
        self.assertEqual("看过 12 次，出过 3 只，该出 0.2 只", self.shown()[0].line)
        self.assertIn("出过 1 只", self.shown()[1].line, "分不清是哪种的，按几成算")

    def test_nothing_to_go_by_yet(self):
        body = self.open("tally")
        self.says("还没有跑图的记录", "跑完一趟，这里就有数了")
        self.assertFalse(body.again.isVisible())
        self.fits("没跑过")
        self.tables = {}
        self.desk().recount()
        self.quiet()
        self.says("这台电脑上没有刷新奇波的资料")
        self.fits("没有资料")
        self.tables = {"xysg": table("xysg")}
        self.fly(1)
        self.tap(body.again)
        self.says("新芽山谷：看过 3 次")

    def test_looking_again_tries_the_pack_again(self):
        """没有资料：说得出装不上的缘故；「再数一次」先把数据包重装一遍，在后台做，不卡界面。别的毛病和数据包没关系，不去碰它。"""
        from src.kibo import data_pack
        self.fly(1)
        self.agree()
        have, self.tables, tried = self.tables, {}, []

        def again():
            tried.append(current_thread() is main_thread())
            self.tables = have
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(0), "people": 12, "maps": {"xysg": [[101, 40, 0, {}, 0, .1]]}})
        with patch.object(data_pack, "again", again), patch.object(data_pack, "why", lambda: "C 盘剩的地方不够，要 100 兆。"):
            body = self.open("tally", 360, 300)
            for whose, there in (("mine", "新芽山谷：看过 3 次"), ("theirs", "12 个人凑在一起的")):
                self.tables = {}
                body.who.set_current(whose)
                self.quiet()
                self.says("这台电脑上没有刷新奇波的资料", "C 盘剩的地方不够")
                self.silent("放好以后点")
                self.fits("装不上的缘故")
                self.tap(body.again)
                self.says(there)
            self.assertEqual([False, False], tried)
            self.desk().theirs, self.desk().mine = self.s.Board("offline"), self.s.Board("failed")
            self.desk().ask(again=True)
            self.desk().recount()
            self.quiet()
        self.assertEqual(2, len(tried), "没连上、没数出来的，和数据包没关系")

    def test_starts_over_when_the_data_comes(self):
        """在设置里「再找一次」装好了，这一页写着「没有」的自己重数；数好了的不动。"""
        from src.kibo import data_pack
        self.fly(1)
        have, self.tables = self.tables, {}
        with patch.object(data_pack, "again"):
            self.open("tally")
            self.says("这台电脑上没有刷新奇波的资料")
            self.tables = have
            self.s.data_came()
            self.quiet()
            self.says("新芽山谷：看过 3 次")
            with patch.object(self.desk(), "recount") as recount:
                self.s.data_came()
                recount.assert_not_called()

    def test_the_first_count_waits_for_the_unpacking(self):
        """刚开软件，后台还在展开：等它做完再数，不先说一句「没有」。"""
        from src.kibo import data_pack
        self.fly(1)
        have, self.tables, done = self.tables, {}, Event()

        def prepare():
            done.wait(5)
            self.tables = have
        with patch.object(data_pack, "prepare", prepare), patch("tests.test_set_panel.specs", specs):
            self.show("tally")
            self.beat()
            env.pump(.05)
            self.silent("没有刷新奇波的资料")
            done.set()
            self.quiet()
            self.says("新芽山谷：看过 3 次")

    def test_broken_count_says_so(self):
        self.fly(1)
        with patch.object(self.stats, "history", side_effect=OSError("坏了")):
            body = self.open("tally")
        self.says("这会儿没数出来", "记录都还在")
        self.fits("没数出来")
        self.tap(body.again)
        self.says("新芽山谷：看过 3 次")

    def test_first_time_takes_a_while(self):
        self.fly(1)
        self.wait = Event()
        with patch("tests.test_set_panel.specs", specs):
            self.show("tally")
        self.beat()
        self.says("正在数…", "头一次要把以前的跑图记录都读一遍")
        self.fits("正在数")
        self.wait.set()
        self.quiet()
        self.says("新芽山谷：看过 3 次")

    def test_counts_again_only_when_something_changed(self):
        self.fly(1)
        self.open("tally")
        for _ in range(5):
            self.beat()
        self.assertEqual(1, len(self.counted))
        self.beat(runs=(NS(id="20261222_101010"),))
        self.until(lambda: not self.desk().counting.busy)
        self.assertEqual(2, len(self.counted), "又跑完一趟")

    def test_two_of_them_do_not_keep_each_other_counting(self):
        """「加面板」以后两页上各有一块。人在这一页，另一块藏着、外壳不喂它：又跑完一趟只重数一遍，不能两块来回数个没完。"""
        self.fly(1)
        self.open("tally")
        hidden = self.s.TallyPanel()
        self.addCleanup(hidden.deleteLater)
        hidden.fed = self.body.fed
        self.beat(runs=(NS(id="20261222_101010"),))
        for _ in range(4):
            self.until(lambda: not self.desk().counting.busy)
            settle()
        self.assertEqual(2, len(self.counted))

    def test_a_hidden_sample_does_not_ask_either(self):
        """「看看会传什么」点开以后翻走，它停在那儿藏着：又跑完一趟，它手上还是旧的，不能跟眼前那块来回叫人重数。"""
        self.fly(1)
        self.open("tally")
        hidden = self.s.SharePanel()
        self.addCleanup(hidden.deleteLater)
        hidden.fed, hidden.view = self.body.fed, "see"
        self.beat(runs=(NS(id="20261222_101010"),))
        for _ in range(4):
            self.until(lambda: not self.desk().counting.busy)
            settle()
        self.assertEqual(2, len(self.counted))

    def test_leaves_the_flight_alone(self):
        """跑图的时候不数；数到一半开始跑了，数完手上这天就停，跑完接着数。"""
        self.task.enabled = True
        self.fly(1)
        self.fly(2)
        with patch("tests.test_set_panel.specs", specs):
            self.show("tally")
        self.beat()
        self.says("软件正忙着，停下来以后再数", "会拖慢它")
        self.assertEqual([], self.counted)
        self.fits("正在跑")
        self.task.enabled, self.wait = False, Event()
        self.beat()
        self.assertEqual(1, len(self.counted))
        self.task.enabled = True
        self.beat()
        self.wait.set()
        self.until(lambda: not self.desk().counting.busy)
        self.beat()
        self.says("软件正忙着，停下来以后再数")
        self.task.enabled = False
        self.quiet()
        self.says("新芽山谷：看过 6 次")

    def test_everyones_only_for_those_who_joined(self):
        self.fly(1)
        body = self.open("tally", 480, 420)
        self.assertFalse(body.who.isVisible())
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(0), "people": 12, "packets": 90,
                                                     "maps": {"xysg": [[101, 900, 20, {"异色": 20}, .01, .03], [102, 40, 0, {}, 0, .1]]}})
        self.agree()
        self.quiet()
        self.assertTrue(body.who.isVisible())
        self.assertEqual([], [path for path, _body in self.told if "summary" in path], "没点过来看，就不去要")
        body.who.set_current("theirs")
        self.quiet()
        self.says("12 个人凑在一起的，今天早上算好的", "新芽山谷：看过 940 次，出过 20 只，按游戏里定的概率该出 9.8 只")
        self.assertEqual("比该出的多", self.shown()[0].tag)
        self.assertEqual("看一次出一只的机会大约 1.4% 到 3.4%。平均看 45 次出一只。", self.shown()[0].more[1])
        self.assertEqual("看一次出一只的机会多半不到 9.2%，一只还没出过。看得还不多，没出过不等于不出，说不准。", self.shown()[1].more[1])
        self.says("两张图一共看过 940 次，出过 20 只。和网页最上面是同一种加法。")
        self.silent("合在一起")
        for _ in range(4):
            self.beat()
        self.assertEqual(1, len([path for path, _body in self.told if "summary" in path]), "一天才算一次，不用老去要")
        self.consent.withdraw("upload_found")
        self.quiet()
        self.assertFalse(body.who.isVisible())
        self.says("新芽山谷：看过 3 次")

    def test_everyones_say_the_same_as_the_page(self):
        """网页的总数把看得少的地方一片一片合起来也算了，比这几处加起来多。多出来的是什么要说清，不然看着像算错了。"""
        self.agree()
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(0), "people": 12, "maps": {"xysg": [[101, 40, 2, {"异色": 2}, .01, .2]]},
                                                     "areas": {"xysg": [[88, 60, 3, {"异色": 3}, .01, .2]], "fls": [[11, 25, 1, {"闪光": 1}, 0, .3]]}})
        body = self.open("tally", 480, 420)
        body.who.set_current("theirs")
        self.quiet()
        self.says("新芽山谷：看过 40 次，出过 2 只", "两张图一共看过 85 次，出过 4 只。和网页最上面是同一种加法。", "比上面多出来的，是还看得太少、没单独写出来的地方合在一起的。")
        self.assertIn("出过不到 5 只，还说不准，别太当真。", self.shown()[0].more[1])
        body.how.set_current("kibo")
        self.quiet()
        self.assertFalse(any("机会" in text for one in self.shown() for text in one.more), "一处会出好几种，分不出是谁的机会")
        body.who.set_current("mine")
        self.quiet()
        self.silent("两张图一共")

    def test_looked_long_enough_and_still_nothing(self):
        """看了几千次一只没出，才不用再说「说不准」。"""
        self.agree()
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(0), "people": 12, "maps": {"xysg": [[101, 2000, 0, {}, 0, .002]]}})
        body = self.open("tally", 480, 420)
        body.who.set_current("theirs")
        self.quiet()
        self.assertEqual("看一次出一只的机会多半不到 0.18%，一只还没出过。", self.shown()[0].more[1])

    def test_five_found_but_still_far_apart(self):
        """看 414 次出 5 只：网页写说不准，软件也得写。"""
        self.agree()
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(0), "people": 7, "maps": {"xysg": [[101, 414, 5, {"异色": 5}, .0039, .0282]]}})
        body = self.open("tally", 360, 300)
        body.who.set_current("theirs")
        self.quiet()
        self.assertEqual("看一次出一只的机会大约 0.39% 到 2.8%。出过 5 只了，可这两个数还差得远，说不准。", self.shown()[0].more[1])

    def test_only_whole_areas_have_enough(self):
        """一处一处的都不够数，网页上一片一片的已经有了：不能还说「大家的还没有」。"""
        self.agree()
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(0), "people": 6, "maps": {}, "areas": {"xysg": [[88, 60, 3, {"异色": 3}, .01, .2]]}})
        body = self.open("tally", 360, 300)
        body.who.set_current("theirs")
        self.quiet()
        self.says("一处一处的都还看得太少", "两张图一共看过 60 次，出过 3 只。和网页最上面是同一种加法。点「看大家的概率图」")
        self.fits("只有一片一片的")

    def test_the_chart_is_for_everyone(self):
        """没参加的也能看：点了是打开网页，软件自己什么都不发。"""
        body = self.open("share")
        self.assertFalse(self.desk().on)
        self.fits("最窄的时候")
        self.tap(body.chart)
        self.assertEqual("see_chart", self.shell.do.call_args.args[0].do)
        self.assertEqual("看大家的概率图", body.chart.text())
        self.assertEqual(([], False), (self.told, self.cloud.PATH.exists()))

    def test_everyones_not_there_yet(self):
        self.agree()
        self.reply["/v1/summary"] = 404, '{"ok":false,"why":"none"}'
        body = self.open("tally", 360, 300)
        body.who.set_current("theirs")
        self.quiet()
        self.says("大家的还没有", "要至少 5 个人参加，同一处一共看过 20 次，这里才会写出来", "每天早上 5:10")
        self.fits("大家的还没有")
        self.reply["/v1/summary"] = OSError()
        self.desk().ask(again=True)
        self.quiet()
        self.says("没连上，看不到大家的")
        self.fits("没连上")
        self.reply["/v1/summary"] = 200, json.dumps({"schema": 1, "version": "1", "made": day(1), "people": 5, "maps": {"xysg": [[101, 40, 0, {}, 0, .1]]}})
        self.tap(body.again)
        self.says("5 个人凑在一起的，昨天早上算好的")

    def test_fits_when_narrowest(self):
        for back in range(1, 4):
            self.fly(back, {101: ["异色"]}, loose=2)
            self.fly(back, region="fls")
        self.agree()
        self.open("tally")
        self.fits("最窄最矮")
        self.assertGreaterEqual(self.body.list.height(), 56, "列表至少露得出一行")

    def test_keyboard_stays_inside(self):
        self.fly(1)
        body = self.open("tally", 480, 420)
        body.list.setFocus()
        self.desk().recount()
        self.beat()
        self.assertTrue(body.isAncestorOf(QApplication.focusWidget()) or QApplication.focusWidget() is body)
        self.quiet()

    def test_gone_while_counting(self):
        """数到一半这一块没了：不能崩，数好的留给下一块用。"""
        self.fly(1)
        self.wait = Event()
        self.body = body = self.s.TallyPanel()
        body.setParent(self.window)
        body.show()
        self.beat()
        self.assertTrue(self.desk().counting.busy)
        body.hide()
        body.deleteLater()
        env.pump(.02)
        self.assertFalse(isValid(body))
        self.wait.set()
        self.until(lambda: self.desk().mine is not None)
        self.assertEqual("ready", self.desk().mine.state)


class ManyTests(Page):
    POINTS = 1000                                      # 一包里一张图最多收这么多处，真的最多六百多

    def test_a_beat_stays_short(self):
        """一千多处，数好以后每一拍都不能卡。"""
        for back in range(1, 4):
            self.fly(back, {101 + n: ["异色"] for n in range(0, 40, 5)})
        body = self.open("tally", 700, 600)
        self.assertEqual(1000, len(self.shown()))
        took = []
        for i in range(12):
            if i % 4 == 3:
                body.how.set_current("kibo" if body.by == "place" else "place")
            began = time.perf_counter()
            self.body.sync()
            took.append(time.perf_counter() - began)
        self.assertLess(sorted(took)[len(took) // 2], .02)
        self.assertLess(max(took), .25, "换一种看法那一下可以久一点")


class NoAddressTests(Page):
    """主人还没点头：网址空着。"""
    ADDRESS = ""

    def test_the_whole_thing_does_not_exist(self):
        self.assertFalse(specs()["share"].when(), "登记表那边就不摆这一块")
        with patch.object(self.s, "Desk", side_effect=AssertionError("不该造")):
            self.s.beat(False)
        self.fly(1)
        body = self.open("tally", 480, 420)
        self.assertFalse(body.who.isVisible())
        self.assertIsNone(self.desk().share)
        self.consent.agree("upload_found")
        self.quiet()
        self.assertEqual(([], False), (self.told, self.cloud.PATH.exists()))
        self.body = self.open("share")
        self.assertEqual([], [one for one in words(self.body)])


    def test_other_work_comes_first_too(self):
        """读背包、量一次鼠标的时候，跑图任务没在跑，可软件手上有事：露在眼前的这一块也让开，忙完了自己接着数。"""
        self.fly(1)
        self.s.beat(True)
        self.assertIsNone(self.s._desk, "还没翻开过这一页，外壳就在说忙了，要记得住")
        with patch("tests.test_set_panel.specs", specs):
            self.show("tally", 480, 420)
        self.beat()
        self.says("软件正忙着，停下来以后再数", "会拖慢它")
        self.assertEqual([], self.counted)
        self.s.beat(False)
        self.quiet()
        self.says("新芽山谷：看过 3 次")

    def test_a_run_goes_first_even_when_nobody_looks(self):
        """正数着就翻走去跑图：那一块藏起来以后外壳不再喂它，只剩每拍这一句能让它停。数完手上这一天就停，跑完接着数。"""
        self.wait = Event()
        for back in (1, 2, 3):
            self.fly(back)
        self.open_counting()
        self.frame.hide()
        self.s.beat(True)
        self.wait.set()
        desk = self.desk()
        self.until(lambda: not desk.counting.busy)
        self.assertEqual((None, None), (desk.mine, desk.stamp), "停在半路，没有拿半截的数来画")
        self.assertIsNone(desk.share, "没有网址，别的一样都不做")
        self.s.beat(False)
        self.frame.show()
        self.quiet()
        self.assertEqual("ready", desk.mine.state)

    def open_counting(self):
        with patch("tests.test_set_panel.specs", specs):
            self.show("tally", 480, 420)
        self.beat()
        self.assertTrue(self.desk().counting.busy)


class JoinTests(Page):
    def test_off_until_the_person_says_yes(self):
        self.fly(1, {101: ["异色"]})
        self.fly(1, region="fls")
        body = self.open("share", 560, 460)
        self.says("你没有参加，什么都没有传")
        self.assertFalse(body.sent.isVisible() or body.quit.isVisible() or body.join.isVisible())
        self.tap(body.see)
        self.assertFalse(body.join.isEnabled(), "没打勾点不动")
        body._join()                                           # 直接叫也不行
        self.assertFalse(self.consent.given("upload_found"))
        space(body.agree)
        self.quiet()
        self.assertEqual(([], False, ""), (self.told, self.cloud.PATH.exists(), self.desk().share.state().install), "打了勾还没点，什么都不该有")
        self.tap(body.join)
        self.assertTrue(self.consent.given("upload_found"))
        self.says("正在参加，每天传前一天的", "明天早上开始传")
        self.assertRegex(self.desk().share.state().install, "^[0-9a-f]{32}$")
        self.assertEqual([], self.told, "点头那天的，要等过完了才传；以前的不传")
        self.assertIn("开始参加了", self.said[-1])

    def test_what_leaves_is_written_out_in_full(self):
        """会传什么，和包里有的一样一样对得上。多一样、少一样、给谁看变了，都要把 consent.KINDS 里的版本号加一，再改这一条。
        第 2 版（1.1.2）：传的没变，多写了结果放在网页上、谁都看得到。"""
        self.assertEqual((2, 1), (self.consent.KINDS["upload_found"], self.cloud.SCHEMA))
        self.assertEqual({"schema", "install", "version", "day", "maps"}, self.s.MADE.keys())
        for name in ("install", "version", "day", "looked", "found", *self.s.snap.REGIONS.values()):
            self.assertIn(name, wording()["stats.legend"], "原文里的字要有解释")
        self.cloud.check(self.s.MADE)
        body = self.open("share", 560, 460)
        self.tap(body.see)
        self.assertEqual(["· 哪一天。只到哪一天，不传几点", "· 那天看过哪些会刷新奇波的地方，写的是游戏里的编号。看得出你那天飞过哪一片",
                          "· 哪几处出过特殊奇波、是哪种特殊：异色、闪光这些。没认出来就写没认出类型", "· 这些编号是照哪一版资料写的",
                          "· 一串随机编号。靠它不重复数，也靠它删你传过的。点了同意才有，随时能换一个"],
                         next(one for one in words(body) if "哪一天" in one).split("\n"))
        self.says("UID", "截图", "电脑的名字", "那边的网站免不了看得到你的网络地址，收的程序不看也不记", "放在网页上，谁都看得到", "至少 5 个人看过、一共看过 20 次")

    def test_sample_is_the_real_thing(self):
        self.fly(2, {101: ["异色"]})
        self.fly(1, {102: ["闪光"]})
        self.fly(1, region="fls")
        self.fly(0, {103: ["异色"]})
        body = self.open("share", 560, 460)
        self.tap(body.see)
        got = json.loads(body.raw.toPlainText())
        self.cloud.check(got)
        self.assertEqual((day(1), "0" * 32, [[102, "闪光", 1]]), (got["day"], got["install"], got["maps"]["xysg"]["found"]), "今天的还没过完，给看昨天的")
        self.says("昨天的这一份：新芽山谷看过 3 处，出过 1 只，弗利斯城邦看过 3 处，出过 0 只", "一个字不差")

    def test_sample_without_any_records(self):
        body = self.open("share", 560, 460)
        self.tap(body.see)
        self.says("下面是编的")
        self.cloud.check(json.loads(body.raw.toPlainText()))

    def test_button_sits_right_under_the_words(self):
        """地方大的时候，也不用到最底下去找按钮。"""
        body = self.open("share", 620, 468)
        self.assertLess(body.foot.y() - body.sub.geometry().bottom(), 24)

    def test_tick_and_button_come_into_sight(self):
        """点开以后这一块长高了，打勾和按钮在它最下面。窗口不够高，台面要自己滚过去，不用人去找。"""
        from src.ui.panels import registry
        from src.ui.panels.bench import Workbench
        self.fly(1)
        self.open("share")                                    # 先有一份画好的，后台的都做完
        made = {key: spec.make() for key, spec in specs().items()}
        page = registry.PageSpec("stats", "stats.page", "grid", modes=registry.ADVANCED, group="look", wide=((1, ("tally", "share")),))
        bench = Workbench(specs(), {"stats": page}, lambda slot: made[slot.split("/")[-1]])
        self.addCleanup(bench.deleteLater)
        bench.resize(992, 704)
        bench.go("stats")
        bench.show()
        bench.activateWindow()
        settle()
        body, self.follow = made["share"], False
        self.body = body
        self.tap(body.see)
        env.pump(.1)
        for one in (body.agree, body.join):
            self.assertTrue(bench.rect().contains(QRect(one.mapTo(bench, QPoint(0, 0)), one.size())), f"「{one.text()}」在窗口外面")
        self.assertTrue(body.shut.hasFocus())

    def test_tick_comes_back_into_sight_when_the_sample_arrives(self):
        """头一次数要等：原文是后来才有的，这一块又长高一截，打勾和按钮不能被顶到窗口外面去。"""
        from src.ui.panels import registry
        from src.ui.panels.bench import Workbench
        self.fly(1)
        self.wait = Event()
        made = {key: spec.make() for key, spec in specs().items()}
        page = registry.PageSpec("stats", "stats.page", "grid", modes=registry.ADVANCED, group="look", wide=((1, ("tally", "share")),))
        bench = Workbench(specs(), {"stats": page}, lambda slot: made[slot.split("/")[-1]])
        self.addCleanup(bench.deleteLater)
        bench.resize(992, 704)
        bench.go("stats")
        bench.show()
        bench.activateWindow()
        settle()
        self.body = body = made["share"]
        self.beat()
        self.assertTrue(self.desk().counting.busy)
        body.lead(True)
        env.pump(.1)
        self.says("正在找最近一天的给你看")
        self.wait.set()
        self.quiet()
        env.pump(.1)
        self.says("昨天的这一份")
        for one in (body.agree, body.join):
            self.assertTrue(bench.rect().contains(QRect(one.mapTo(bench, QPoint(0, 0)), one.size())), f"「{one.text()}」在窗口外面")

    def test_tick_is_never_remembered(self):
        body = self.open("share", 560, 460)
        self.tap(body.see)
        space(body.agree)
        self.tap(body.shut)
        self.tap(body.see)
        self.assertFalse(body.agree.isChecked())
        self.assertFalse(body.join.isEnabled())

    def test_yes_that_could_not_be_kept(self):
        body = self.open("share", 560, 460)
        self.tap(body.see)
        space(body.agree)
        self.quiet()
        with patch.object(self.consent, "_save", return_value=False):
            self.tap(body.join)
        self.assertIn("没存上，先当没同意", self.said[-1])
        self.assertFalse(self.desk().on)

    def test_asked_again_when_more_would_leave(self):
        self.agree()
        with patch.dict(self.consent.KINDS, upload_found=self.consent.KINDS["upload_found"] + 1):
            body = self.open("share", 560, 460)
            self.says("这里写的和上次不一样了", "你没有参加")
            self.fits("说明改过")
            self.tap(body.see)
            space(body.agree)
            self.quiet()
            self.tap(body.join)
            self.assertTrue(self.desk().on)
            self.silent("和上次不一样")


    def test_from_the_front_page(self):
        """首页那句话带过来的：会传什么已经翻开了。点的是「参加」也不替他打勾，不打勾一样开始不了。"""
        for tick in (False, True):
            with self.subTest(tick):
                body = self.open("share", 560, 460)
                body.lead(tick)
                env.pump(.1)
                self.quiet()
                self.assertTrue(body.area.isVisible() and body.agree.isVisible())
                self.assertEqual((tick, not tick), (body.agree.hasFocus(), body.shut.hasFocus()))
                self.assertEqual((False, False), (body.agree.isChecked(), body.join.isEnabled()))
                self.assertEqual(tick, any("还差一步" in one for one in words(body)))
                self.fits("首页带过来的")
                body._join()
                self.assertFalse(self.consent.ever("upload_found"))
                self.assertEqual(([], False), (self.told, self.cloud.PATH.exists()))

    def test_saying_no_here_counts_as_an_answer(self):
        body = self.open("share", 560, 460)
        self.tap(body.see)
        self.assertEqual("先不参加", body.shut.text())
        self.tap(body.shut)
        self.assertEqual(("share_no", True), (self.shell.do.call_args.args[0].do, self.shell.do.call_args.args[0].arg))
        self.assertFalse(body.area.isVisible())
        self.shell.do.reset_mock()
        self.agree()
        self.tap(body.see)
        self.tap(body.shut)                                    # 参加着，只是收起来
        self.shell.do.assert_not_called()

    def test_enough_for_one_packet(self):
        """问他之前先看装不装得出一包。只在本机数，编号不造，一个请求都不发。"""
        self.assertFalse(self.s.enough(day(1), day(0)))
        self.fly(3)
        self.assertFalse(self.s.enough(day(1), day(0)), "只看刚跑完的那一两天")
        self.fly(0, {101: ["异色"]})
        self.assertTrue(self.s.enough(day(1), day(0)))
        self.tables = {}
        self.assertFalse(self.s.enough(day(1), day(0)), "没有刷新资料，装不出来")
        self.assertEqual(([], False, False), (self.told, self.cloud.PATH.exists(), self.consent.ever("upload_found")))

    def test_may_ask_only_those_who_never_said_yes(self):
        self.assertTrue(self.s.may_ask())
        with patch.object(self.cloud, "ADDRESS", ""):
            self.assertFalse(self.s.may_ask())
        self.agree()
        self.assertFalse(self.s.may_ask())
        self.consent.withdraw("upload_found")
        self.assertFalse(self.s.may_ask(), "参加过又停了的，不再去劝")


class StateTests(Page):
    """开着以后，每种情况说得清。"""

    def joined(self, days=0, height=0):
        """点过头，又过了几天，每天都跑过图。"""
        self.agree()
        for n in range(days):
            self.days.append(self.stats.Day(day(-n), "xysg", {101: 3, 102: 3}, {102: ["异色"]} if n == 0 else {}))
        if days:
            self.later(days * 86400 + 12 * 3600)
        return self.open("share", 480, height)

    def test_sends_by_itself(self):
        self.joined(2)
        self.assertEqual([("/v1/packet", day(0)), ("/v1/packet", day(-1))], [(path, body["day"]) for path, body in self.told])
        self.says("正在参加", "一共传过 2 天")
        self.fits("传好了")

    def test_waits_while_flying(self):
        self.task.enabled = True
        self.joined(1)
        self.assertEqual([], self.told)
        self.task.enabled = False
        self.quiet()
        self.assertEqual(1, len(self.told))

    def test_why_it_did_not_go(self):
        for reply, why in ((OSError(), "连不上"), ((500, '{"ok":false,"why":"broken"}'), "那边出了毛病"), ((503, '{"ok":false,"why":"closed"}'), "那边先不收了"),
                           ((503, '{"ok":false,"why":"full"}'), "今天收满了"), ((200, "<html>"), "看不懂"), ((500, '{"ok":false,"why":"没见过的"}'), "看不懂")):
            with self.subTest(why):
                self.reply["/v1/packet"] = reply
                self.setUpAgain()
                self.joined(1)
                self.says("有 1 天的还没传上", why, "再试，不用管它")
                self.fits(why)

    def setUpAgain(self):
        """同一条用例里从头来一遍。"""
        self.finish()
        self.s._desk, self.days, self.now = None, [], 0.
        self.cloud.PATH.unlink(missing_ok=True)

    def test_not_taken(self):
        self.reply["/v1/packet"] = 400, '{"ok":false,"why":"bad"}'
        body = self.joined(1)
        self.says("那边没收：它不认识这种写法，多半是软件旧了")
        self.fits("没收")
        self.tap(body.sent)
        self.assertIn("那边没收", self.shown()[0].line)

    def test_what_was_sent(self):
        body = self.joined(2)
        self.tap(body.sent)
        rows = self.shown()
        self.assertEqual(["看过 2 处，出过 0 只", "看过 2 处，出过 1 只"], [one.line for one in rows], "新的在前")
        self.fits("传过什么")
        body.list.clicked.emit(body.list.rows.index(1, 0))
        self.quiet()
        self.assertEqual(self.told[0][1], json.loads(body.paper.toPlainText()), "看到的就是发出去的")
        self.fits("原文")
        self.tap(body.shut)
        self.assertEqual("sent", body.view)
        self.tap(body.shut)
        self.assertEqual("", body.view)

    def test_old_ones_have_no_original_left(self):
        body = self.joined(1)
        self.desk().share.book["sent"][0]["text"] = ""
        self.tap(body.sent)
        body.list.clicked.emit(body.list.rows.index(0, 0))
        self.quiet()
        self.assertIn("原文没有留", body.paper.toPlainText())

    def test_stop(self):
        self.reply["/v1/packet"] = OSError()
        body = self.joined(1)
        self.tap(body.quit)
        self.assertFalse(self.consent.given("upload_found"))
        self.assertEqual((), self.desk().share.state().queued)
        self.says("你没有参加，什么都没有传")
        self.assertIn("等着传的也清掉了", self.said[-1])

    def test_stop_in_the_list_of_things_agreed_to(self):
        """在「我同意过的事」里收回的，这里也跟着变。"""
        self.reply["/v1/packet"] = OSError()
        self.joined(1)
        self.consent.withdraw("upload_found")
        self.beat()
        self.says("你没有参加")
        self.assertEqual((), self.desk().share.state().queued)

    def test_delete_what_was_sent(self):
        body = self.joined(2)
        old = self.desk().share.state().install
        self.tap(body.sent)
        self.tap(body.erase)
        self.says("你传过的 2 天全部删掉", "删了找不回来")
        self.fits("问一句")
        self.assertIs(body.question.no, QApplication.focusWidget(), "回车不会误点")
        self.assertNotIn("/v1/forget", [path for path, _body in self.told])
        self.tap(body.question.no)
        self.assertEqual(2, len(self.shown()))
        self.tap(body.erase)
        self.reply["/v1/forget"] = OSError()
        self.tap(body.question.yes)
        self.says("你传过的还没删成：连不上", "不用再点")
        self.fits("还没删成")
        self.reply.clear()
        self.later(1000)
        self.quiet()
        self.assertEqual(("/v1/forget", {"schema": 1, "install": old}), self.told[-1])
        self.assertEqual(0, self.desk().share.state().sent)
        self.assertFalse(body.sent.isVisible(), "没有传过的了")

    def test_delete_after_stopping(self):
        body = self.joined(1)
        self.tap(body.quit)
        self.says("你以前传过 1 天的，还在那边")
        self.assertIn("以前传过的还在那边", self.said[-1])
        self.fits("停了还有传过的")
        self.tap(body.sent)
        self.assertFalse(body.renew.isVisible())
        self.tap(body.erase)
        self.tap(body.question.yes)
        self.assertEqual("/v1/forget", self.told[-1][0])
        self.says("你没有参加，什么都没有传")

    def test_new_number(self):
        body = self.joined(1)
        old = self.desk().share.state().install
        self.tap(body.sent)
        self.tap(body.renew)
        self.says("以后传的和以前传的对不到一起")
        self.tap(body.question.yes)
        self.assertNotEqual(old, self.desk().share.state().install)
        self.assertEqual("换好了，下一份就用新的。", self.said[-1])
        self.assertEqual(1, len(self.shown()), "传过的还列着")

    def test_marked_wrong_today_is_kept_back(self):
        self.agree()
        self.marks.data = {"day": day(0), "deleted": [{"id": "a"}, {"x": 1}], "marks": [{"id": "b", "doubt": {"at": 1}}, {"id": "c"}, {"id": "d", "same_as": "b"}]}
        self.open("share")
        self.assertEqual({day(0): ["a", "b", "d"]}, self.desk().share.book["wrong"])

    def test_the_shell_line_alone_is_enough(self):
        """这一页没翻开，外壳那一行照样让它传。"""
        self.agree()
        self.days.append(self.stats.Day(day(0), "xysg", {101: 3}, {}))
        self.later(86400 + 12 * 3600)
        for _ in range(3):
            self.s.beat(False)
            self.until(lambda: not self.desk().sending.busy)
        self.assertEqual(["/v1/packet"], [path for path, _body in self.told])

    def test_fits_when_narrowest(self):
        self.fly(1)
        self.open("share")
        self.fits("没参加")
        small = self.frame.height()
        self.assertLess(small, 190, "平时只有两行字，不占地方")
        self.tap(self.body.see)
        self.fits("看会传什么")
        self.assertGreater(self.frame.height(), small + 200, "点开自己长高")
        self.assertTrue(self.body.isAncestorOf(QApplication.focusWidget()), "键盘跟进来，台面才会滚到这里")
        self.frame.setGeometry(0, 0, 360, 330)                 # 小窗里拉得很矮
        settle()
        self.fits("看会传什么，很矮")
        self.assertTrue(self.body.agree.isVisible(), "不用滚也看得见要打的勾")
        self.assertGreater(self.body.area.height(), 60)
        self.tap(self.body.shut)
        self.agree()
        self.quiet()
        self.fits("刚参加")


class WordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def test_plain_words_only(self):
        for key, text in wording().items():
            with self.subTest(key):
                self.assertEqual([], [word for word in (*JARGON, *OTHER_NAMES) if word in text and word != "预览"])
                self.assertEqual(text, text.strip())
                if key != "stats.legend":                      # 只有解释原文的那句要写
                    self.assertNotRegex(re.sub(r"{\w+}|UID", "", text), "[A-Za-z]{2,}", "不写英文")
                self.assertTrue(all(name.isidentifier() for _t, name, _s, _c in Formatter().parse(text) if name is not None))

    def test_every_sentence_is_used_and_exists(self):
        from src.ui.panels import p_stats
        code = Path(p_stats.__file__).read_text("utf-8")
        body, have = code.partition("panels.WORDS.update")[2] or code, wording().keys()
        asked = set(re.findall(r'"(stats\.\w+)"', body))
        self.assertLessEqual(asked, have)
        built = {key for key in have if re.match(r"stats\.(v_|why_|yes_|no_|mine|theirs|place|kibo$|page|tally|share|nodata|never|failed|counting|flying|asking|none|offline|thin|odd_)", key)}
        self.assertEqual({f"says.{key}" for key in specs()}, have - asked - built, "写了没用到，或者「加面板」那一列里少了一句说明")

    def test_every_answer_of_the_other_side_has_words(self):
        path = env.REPO / "cloud" / "stats" / "worker.js"
        if not path.is_file():
            self.skipTest("服务端的代码不在这个仓库里")
        code = path.read_text("utf-8")
        for why in set(re.findall(r'say\(\d+, "(\w+)"', code)) - {"none", "gone", "tables"}:
            self.assertIn(f"stats.why_{why}", wording())


if __name__ == "__main__":
    unittest.main()
