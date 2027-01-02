"""仓库家园页的两块。整理仓库：分四类说清为什么，能筛能排，标「别动」马上算数，两千只也不卡；没资料、没看过、看了一半、清单坏了都说得清。
家园分工：两套摆法说清差别，勾掉的马上重算，照着自己摆的单子关了软件再开还在。去游戏里看之前先说清楚，没打勾不动，看的时候停得下来。全用编的资料。"""
from contextlib import closing
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import _floating_env as env
from tests.test_petbox_kit import GRID, NOW, PLAIN, library, raw, ready, sight

load_tests = env.own_process(__name__)
RISK = "我已了解键鼠模拟的封号风险"


def facts_in(folder, extra=(), icons=True):
    """假的资料包。"""
    place = Path(folder) / "90000001"
    place.mkdir(parents=True, exist_ok=True)
    (place / "petbox.json").write_text(json.dumps(raw(extra), ensure_ascii=False), "utf-8")
    library(place, extra)
    if icons:
        (place / "petbox_icons.npz").write_bytes(b"x")
    return Path(folder)


def home_in(folder, icons=True):
    from tests.test_home_model import RAW_DATA
    place = Path(folder) / "90000001"
    place.mkdir(parents=True, exist_ok=True)
    (place / "home.json").write_text(json.dumps(RAW_DATA, ensure_ascii=False), "utf-8")
    if icons:
        (place / "home_icons.npz").write_bytes(b"x")
    return Path(folder)


class Data(unittest.TestCase):
    """整理仓库里只算不画的那一半。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")
        env.app()

    def setUp(self):
        from src.kibo.petbox import data, rules, store
        from src.ui.panels import p_box
        self.p, self.data, self.rules, self.store = p_box, data, rules, store
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.root, self.path = facts_in(self.folder / "packs"), self.folder / "petbox" / "petbox.sqlite"
        self.first = self.enterContext(patch("src.kibo.petbox.plan.home_first", return_value=rules.Needs(first="")))          # 家园当作已经换好了，没换好的另有测试

    def keep(self, *sights, total=None, at=NOW, boxes=()):
        """当作软件看过一遍。boxes 是空着的几间。"""
        rooms = {box: [] for box in boxes}
        for one in sights:
            rooms.setdefault(one.box, []).append(one)
        with closing(self.store.Store(self.path, self.data.load(self.root), clock=lambda: at)) as book:
            book.take(rooms, len(sights) if total is None else total, at)

    def look(self, *writes, now=NOW + 60, **more):
        return self.p.look_in(self.path, self.root, writes, now=now, **more)

    def ids(self, box, group):
        return [one.place for one in box.rows if one.group == group]


class Warehouse(Data):
    OFF = {name: {"on": False} for name in ("same", "good", "home", "team", "codex")}

    def test_nothing_to_go_by(self):
        self.assertEqual("never", self.look().state)
        self.assertFalse(self.path.parent.exists(), "只是看一眼，不该替人建一份清单")
        self.assertEqual("nodata", self.p.look_in(self.path, self.folder / "没有", now=NOW).state)
        self.keep(sight(1, 1))
        self.assertEqual("nodata", self.p.look_in(self.path, self.folder / "没有", now=NOW).state)
        self.assertTrue(self.look().icons)
        next(self.root.glob("*/petbox_icons.npz")).unlink()
        self.assertFalse(self.look().icons, "没有小图，去了也认不出来，要提前说")

    def test_four_groups_and_why(self):
        self.keep(sight(3, 4, locked=True), sight(3, 5, special=2, level=31), sight(3, 6), sight(3, 7), sight(3, 8), sight(3, 9, only=GRID), sight(4, 1))
        box = self.look(("save_settings", (self.OFF | {"same": {"on": True, "keep": 1}},)))
        self.assertEqual("ready", box.state)
        self.assertEqual(["第 3 间第 4 格", "第 3 间第 5 格"], self.ids(box, "keep"))
        self.assertEqual(["第 3 间第 9 格"], self.ids(box, "check"))
        self.assertEqual(["第 3 间第 6 格", "第 3 间第 7 格", "第 3 间第 8 格", "第 4 间第 1 格"], self.ids(box, "release"))
        rows = {one.place: one for one in box.rows}
        self.assertEqual(("石一", "10 级，评分 E，第1档"), (rows["第 3 间第 6 格"].name, rows["第 3 间第 6 格"].about))
        self.assertEqual(["闪光", ""], [rows[f"第 3 间第 {n} 格"].special for n in (5, 4)])
        self.assertIn("上了锁", rows["第 3 间第 4 格"].why)
        self.assertEqual(("自己起的名字", "六维", "因子"), rows["第 3 间第 9 格"].dim, "爱好、工分这几样不拦着放，不算在里面")
        self.assertTrue(all(one.why for one in box.rows), "每一只都要说得出为什么")

    def test_says_room_the_same_way_everywhere(self):
        """算的那边写「第 3 屋」，界面上一律叫「第 3 间」。"""
        self.keep(sight(3, 4, only=GRID), sight(3, 5))
        first = next(one.pet for one in self.look().rows if one.place == "第 3 间第 4 格")
        box = self.look(("pin", (first, True)), ("save_settings", (self.OFF,)))
        said = [text for one in box.rows for text in (one.place, *one.why, *one.more)]
        self.assertTrue(any("第 3 间第 4 格" in text for text in said if "分不清" in text), said)
        self.assertEqual([], [text for text in said if "屋" in text])

    def test_busy_is_not_broken(self):
        """别处正在写，这会儿读不了。清单是好的，不能说它坏了叫人收起来。"""
        self.keep(sight(1, 1))
        with patch.object(self.p, "_peek", side_effect=sqlite3.OperationalError("database is locked")):
            self.assertEqual("failed", self.look().state)

    def test_changed_while_reading(self):
        """刚读完文件又变了：记着的是读之前的时刻，下一拍就会再读一遍。"""
        import os
        self.keep(sight(1, 1))
        self.assertEqual(self.p.changed_at(self.path), self.look().stamp)
        real = self.p._peek

        def peek(*args):
            got = real(*args)
            os.utime(self.path, ns=(10 ** 18, 10 ** 18))
            return got
        with patch.object(self.p, "_peek", peek):
            box = self.look()
        self.assertNotEqual(self.p.changed_at(self.path), box.stamp)

    def test_rests_now_and_then_while_sorting(self):
        """后台一口气算完两千只，界面那边一帧要等一两百毫秒。所以连着算了 20 毫秒就歇一下，结果一样。"""
        clock = iter(range(1000))
        with patch.object(self.p.time, "perf_counter", lambda: next(clock) / 100), patch.object(self.p.time, "sleep") as nap:
            self.assertEqual(list(range(9)), list(self.p._Easy(range(9))))
        self.assertEqual(3, nap.call_count)

    def test_a_nickname_does_not_hide_the_kind(self):
        self.keep(sight(1, 1, nickname="团团"))
        self.assertEqual(("团团（石一）", "石一"), (self.look().rows[0].name, self.look().rows[0].kind))

    def test_kind_not_recognised(self):
        from src.kibo.petbox.store import Sight
        self.keep(Sight(1, 1, {"species": (None, 0), "grade": (2, .99)}))
        self.assertEqual("没认出是哪一种", self.look().rows[0].name)

    def test_looking_leaves_the_file_alone(self):
        self.keep(sight(1, 1))
        before = self.path.stat().st_mtime_ns
        self.look()
        self.assertEqual(before, self.path.stat().st_mtime_ns, "动了时间，软件就会以为清单变了，一直重读下去")

    def test_half_read(self):
        self.keep(sight(1, 1), sight(2, 1), total=None, boxes=(5,))
        box = self.look()
        self.assertEqual((1, 2, 5), tuple(room for room, _at in box.boxes))
        self.assertEqual(NOW, box.at)

    def test_marks_are_kept(self):
        self.keep(sight(1, 1), sight(1, 2))
        pet = self.look(("save_settings", (self.OFF,))).rows[0].pet
        box = self.look(("pin", (pet, True)))
        self.assertEqual((True, "keep"), (box.rows[0].pinned, box.rows[0].group))
        self.assertIn("你标了别动", box.rows[0].why)
        self.assertNotIn(pet, box.sheets["release"])
        self.assertTrue(self.look().rows[0].pinned, "关了再开还在")
        self.assertFalse(self.look(("pin", (pet, False))).rows[0].pinned)

    def test_something_gone_meanwhile_does_not_lose_the_rest(self):
        """点的时候软件正好重读完，那一只已经不在了：别的几样照样要存上。"""
        self.keep(sight(1, 1))
        box = self.look(("pin", (999, True)), ("save_settings", ({"same": {"on": True, "keep": 7}},)))
        self.assertEqual((7, False), (box.settings["same"]["keep"], box.unsaved))

    def test_rules_can_be_changed_and_put_back(self):
        self.keep(*(sight(1, n, grade=9 - n % 3, only=PLAIN) for n in range(1, 8)))
        count = lambda box: sum(one.group != "release" for one in box.rows)
        few = self.look(("save_settings", (self.OFF | {"same": {"on": True, "keep": 2}},)))
        self.assertEqual(2, count(few))
        back = self.look(("save_settings", (None,)))
        self.assertEqual(self.rules.tidy(None), back.settings)
        self.assertEqual(7, count(back))

    def test_rules_before_ever_looking(self):
        """还没看过也能先改规矩，改了还是「没看过」。"""
        self.look(("save_settings", ({"same": {"on": True, "keep": 9}},)))
        self.assertEqual(("never", 9), (self.look().state, self.look().settings["same"]["keep"]))

    def test_broken_or_newer_list(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes("不是清单".encode() * 400)
        before = self.path.read_bytes()
        self.assertEqual("broken", self.look().state)
        self.assertEqual("broken", self.look(("pin", (1, True))).state)
        self.assertEqual(before, self.path.read_bytes(), "坏的也不动它")
        kept = self.p.set_aside(self.path)
        self.assertEqual((before, "never"), (kept.read_bytes(), self.look().state), "收到一边，不删")
        self.keep(sight(1, 1))
        with closing(sqlite3.connect(self.path)) as file:
            file.execute("PRAGMA user_version = 99")
        self.assertEqual("newer", self.look().state)

    def test_what_nobody_can_see_yet(self):
        """有几样一只都没看清过，「可以放生」就一直是 0 只，要说得出是哪几样。"""
        self.keep(sight(1, 1, only=GRID), sight(1, 2, only=(*GRID, "factors")))
        self.assertEqual(("自己起的名字", "六维"), self.look().blind)

    def test_what_was_not_looked_at_goes_with_it(self):
        """爱好、工分这几样没看过也能放：单子开头、那一只身上都要写着。"""
        self.keep(sight(1, 1, only=set(PLAIN) - {"labour", "hobby"}), sight(1, 2), sight(1, 3, locked=True, only=(*GRID, "locked")))
        box = self.look(("save_settings", (self.OFF,)))
        self.assertEqual(["没看它在家园的工分、爱好，放之前自己看一眼", "", ""], [one.unseen for one in box.rows])
        self.assertEqual("有 1 只没看在家园的工分、爱好，放之前自己看一眼", box.note)
        self.assertIn(box.rows[0].unseen, box.rows[0].why)

    def test_half_known_ones_are_special_all_the_same(self):
        """在异色的单子上看到了，闪光的单子没看全：它一定是特殊的，只是说不准还带不带别的。"""
        from src.kibo.petbox.store import Sight
        cells = sight(1, 1).cells
        self.keep(sight(1, 1), sight(1, 2, special=3), Sight(1, 3, cells | {"special": (1, .5)}), Sight(1, 4, cells | {"special": (None, 0)}), Sight(1, 5, cells | {"special": (0, .5)}))
        box = self.look()
        self.assertEqual(["", "闪光异色", "异色，可能还带别的", None, None], [one.special for one in box.rows])
        self.assertEqual({"yes": 2, "no": 1, "dim": 2}, dict(box.kinds["special"]))
        self.assertEqual("特殊的认出 2 只：异色 1、闪光异色 1（其中 1 只可能不止这一种），还有 2 只没认过", box.rare)
        self.assertNotIn(box.rows[2].pet, box.sheets["release"])

    def test_sheets(self):
        self.keep(*(sight(1, n) for n in range(1, 26)), sight(2, 1, grade=8, species=21), total=26)
        box = self.look(("save_settings", (self.OFF | {"good": {"on": True, "grade": 7, "aptitude": 0, "factors": 0}},)))
        self.assertEqual((12, 13, 0), (len(box.sheets["release"]), box.left, box.today), "一张最多 12 只")
        self.assertEqual(["第 2 间第 1 格"], [one.place for one in box.rows if one.pet in box.sheets["lock"]], "好的、没上锁的，劝他锁上")
        self.keep(*(sight(1, n) for n in range(1, 26)), total=30)
        box = self.look()
        self.assertEqual((), box.sheets["release"])
        self.assertIn("30", box.note)

    def test_the_home_comes_first(self):
        """家园还没换好，放生的单子就是空的，说得出为什么。家园看旁边那个文件夹里的那一份。"""
        self.keep(sight(1, 1), sight(1, 2))
        self.first.return_value = self.rules.Needs(first="家园还有 2 只换上去更好")
        box = self.look(("save_settings", (self.OFF,)))
        self.assertEqual(((), "家园还有 2 只换上去更好"), (box.sheets["release"], box.note))
        asked = lambda: (self.first.call_args.args[0], *self.first.call_args.args[2:])
        self.assertEqual((None, self.root, NOW + 60), asked())
        home = self.folder / "home" / "now.json"
        home.parent.mkdir()
        home.write_text(json.dumps({"at": "2026-12-20 20:00:00", "home": {"level": 1}, "missing": []}), "utf-8")
        self.look()
        self.assertEqual(({"level": 1, "at": "2026-12-20 20:00:00", "missing": [], "crew": None, "hole": ""}, self.root, NOW + 60), asked())
        home.write_text("写坏了", "utf-8")
        self.look()
        self.assertEqual((None, self.root, NOW + 60), asked())

    def test_done_by_hand_counts_for_the_day(self):
        """照单子自己放掉的也算今天的。还在仓库里的不算，单子不会一边勾一边变短。"""
        self.keep(*(sight(1, n) for n in range(1, 26)))
        first = self.look(("save_settings", (self.OFF,)))
        ticked = {pet: NOW for pet in first.sheets["release"][:6]}
        same = self.look(ticked=ticked)
        self.assertEqual((first.sheets["release"], 0), (same.sheets["release"], same.today))
        gone = {one.spot for one in first.rows if one.pet in ticked}
        self.keep(*(sight(1, n) for n in range(1, 26) if (1, n) not in gone), at=NOW + 600)
        after = self.look(ticked=ticked, now=NOW + 660)
        self.assertEqual((6, 12, 7), (after.today, len(after.sheets["release"]), after.left))
        self.assertEqual(0, self.look(ticked=ticked, now=NOW + 86400).today, "过了凌晨 4 点重新算")

    def test_lost_ones(self):
        self.keep(sight(1, 1), sight(1, 2, species=21))
        pet = next(one.pet for one in self.look().rows if one.kind == "石一")
        self.look(("pin", (pet, True)))
        self.keep(sight(1, 2, species=21))
        box = self.look()
        self.assertEqual(((pet, "石一", "第 1 间第 1 格"),), box.lost)
        self.assertIn("没找到", box.note)
        self.assertEqual((), self.look(("forget", (pet,))).lost)


class Sifting(Data):
    def setUp(self):
        super().setUp()
        self.keep(sight(2, 1, species=21, level=55, special=2), sight(1, 3, species=11, level=12, grade=8, nickname="花花"), sight(1, 1, species=12, level=30, grade=5),
                  sight(1, 2, species=13, only=("species", "grade", "aptitude", "locked")))
        self.rows = self.look().rows

    def got(self, **how):
        return [one.place for one in self.p.sift(self.rows, **how)]

    def test_find(self):
        self.assertEqual(["第 1 间第 1 格", "第 1 间第 2 格", "第 1 间第 3 格", "第 2 间第 1 格"], self.got())
        self.assertEqual(["第 1 间第 1 格", "第 1 间第 2 格", "第 1 间第 3 格"], self.got(word="石"))
        self.assertEqual(["第 1 间第 3 格"], self.got(word=" 花花 "))
        self.assertEqual(["第 2 间第 1 格"], self.got(element="雾"))
        self.assertEqual(["第 1 间第 3 格"], self.got(band=(1, 20)))
        self.assertEqual(["第 1 间第 2 格"], self.got(band=(0, 0)), "没看清几级的")
        self.assertEqual(["第 2 间第 1 格"], self.got(special="yes"))
        self.assertEqual(["第 1 间第 1 格", "第 1 间第 3 格"], self.got(special="no"))
        self.assertEqual(["第 1 间第 2 格"], self.got(special="dim"))
        self.assertEqual([], self.got(word="石", element="雾"))

    def test_order(self):
        self.assertEqual(["第 2 间第 1 格", "第 1 间第 1 格", "第 1 间第 3 格", "第 1 间第 2 格"], self.got(order="level"), "没看清的排最后")
        self.assertEqual(["第 1 间第 3 格", "第 1 间第 1 格"], self.got(order="grade")[:2])
        self.assertEqual("第 2 间第 1 格", self.got(order="special")[0])
        self.assertEqual(["石一", "石二", "石三", "布团"], [one.kind for one in self.p.sift(self.rows, order="kind")], "一系的挨着，照长大的先后")

    def test_the_most_pressing_first(self):
        """软件排的先后：可以放的，差的在前；要看一眼的，差得最少的在前。"""
        rows = [replace(self.rows[0], id=str(n), pet=n, group=group, grade=grade, dim=dim, spot=(1, n)) for n, (group, grade, dim) in enumerate(
            (("release", 4, ()), ("release", 1, ()), ("check", 1, ("a", "b")), ("check", 1, ("a",))), 1)]
        self.assertEqual(["2", "1"], [one.id for one in self.p.sift(rows, group="release")])
        self.assertEqual(["4", "3"], [one.id for one in self.p.sift(rows, group="check")])


HUB = [{"id": "中枢第 1 只", "species": "毛团", "labors": {"砍树": 10, "木工": 8}}, {"id": "中枢第 2 只", "species": "石墩", "labors": {"挖晶": 20, "砍树": 5}}]
AWAY = [{"id": "第 9 间小屋第 1 行第 4 只", "species": "毛团", "labors": {"砍树": 70, "木工": 30}},
        {"id": "第 3 间小屋第 2 行第 1 只", "species": "石墩", "labors": {"挖晶": 26, "砍树": 6}}]


MIXED = HUB + [{"id": "中枢第 3 只", "species": "毛团", "labors": {"砍树": 50, "木工": 4}}, {"id": "中枢第 4 只", "species": "毛团", "labors": {"木工": 30}}] + AWAY[1:]       # 中枢里有闲着的好手：两处软件能换，一处要先从小屋里叫进来


def went(card, now, *ends):
    """当作软件照这一张做过一回：账本写在看到的家园旁边。返回每一处怎么样了，和作业交回来的一样。"""
    from src.kibo.home import dispatch
    book = dispatch.Book(card, Path(now).with_name(dispatch.MOVES.name))
    for i, end in enumerate(ends):
        if end not in (dispatch.WAIT, dispatch.THERE):
            book.mark(i, dispatch.HOT)                         # 真的点过才写盘
        book.mark(i, end, "它在编队里，软件点了「取消」" if end == dispatch.KEPT else "")
    return book.rows


def seen_home(**change):
    """编的家园现状：一座砍树、一座挖晶都有人，一座木工没人。"""
    return {"level": 3, "workers": 2, "techs": [], "wild": [], "pets": HUB + AWAY,
            "buildings": [{"id": "砍树点（第 1 座）", "name": 2, "pets": "中枢第 1 只"}, {"id": "水晶台（第 2 座）", "name": 3, "pets": "中枢第 2 只"},
                          {"id": "木工房（第 3 座）", "name": 1, "pets": None}]} | change


def seen_hub(path, new=(70, 60)):
    """两座要砍树的，中枢里两只都不行，名单上有好的。存成看过的一份。"""
    from dataclasses import asdict
    from src.kibo.home import crew
    from src.kibo.records import BEIJING
    one = lambda n, score, busy="": crew.Kibo(1, "毛团", False, ((3, score, ""),), f"{'中枢' if busy else '筛「砍树」以后'}第 {n} 只", busy)
    at = datetime.fromtimestamp(time.time() - 60, BEIJING)
    saved = crew.Saved(f"{at:%Y-%m-%d %H:%M:%S}", 2, 2, [[2, "采集", True]] * 2, hub=[one(1, 10, crew.IN_HUB), one(2, 20, crew.IN_HUB)],
                       lists={3: [one(n, score) for n, score in enumerate(new, 1)]}, notes=["浇花：名单没看清。"])
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(asdict(saved), ensure_ascii=False), "utf-8")


class Homework(unittest.TestCase):
    """家园分工里只算不画的那一半。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")
        env.app()

    def setUp(self):
        from src.ui.panels import p_box
        self.p, folder = p_box, Path(self.enterContext(TemporaryDirectory()))
        self.root, self.path = home_in(folder / "packs"), folder / "home" / "now.json"

    def keep(self, home=None, missing=(), at="2026-12-22 16:40:51"):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text(json.dumps({"at": at, "home": seen_home() if home is None else home, "missing": list(missing)}, ensure_ascii=False), "utf-8")

    def look(self, skip=()):
        return self.p.arrange(self.path, self.root, skip)

    def text(self, row):
        return [row.title, *(words for words, _face, _ink in row.lines)]

    def test_nothing_to_go_by(self):
        self.assertEqual("never", self.look().state)
        self.assertEqual("nodata", self.p.arrange(self.path, self.root / "没有").state)
        self.path.parent.mkdir()
        self.path.write_text("{", "utf-8")
        self.assertEqual("broken", self.look().state)
        self.keep(seen_home(level=99))
        self.assertEqual("broken", self.look().state, "读错了的家园不能拿来排")

    def test_what_changes_where_and_how_much(self):
        self.keep()
        work = self.look()
        self.assertEqual(("ready", 3, 4, 0), (work.state, work.buildings, work.pets, work.stray))
        rows = {row.id: self.text(row) for row in work.ways["best"].rows}
        self.assertEqual(["砍树点（第 1 座）", "换成 毛团（砍树 70 分），在第 9 间小屋第 1 行第 4 只", "现在是 毛团（砍树 10 分）"], rows["砍树点（第 1 座）"][:3])
        self.assertRegex(rows["砍树点（第 1 座）"][3], r"^一天多 \d+ 个木头、\d+ 个树皮$")
        self.assertTrue(all(row.on for row in work.ways["best"].rows))
        self.assertNotIn("%", json.dumps(rows, ensure_ascii=False), "不拿百分比糊弄人")

    def test_two_ways(self):
        """改动少的那套少改几处，还拿到大半好处。"""
        self.keep()
        work = self.look()
        few, most = work.ways["small"], work.ways["best"]
        self.assertEqual((1, 2), (few.count, most.count))
        self.assertGreaterEqual(few.share, .8)
        self.assertRegex(most.total, r"^照这样摆，一天大约多出 \d+ 个木头、\d+ 个树皮、\d+ 个红水晶，另外 1 样也多一点。都是估的。$")

    def test_left_out_ones_stay_on_the_list(self):
        self.keep()
        work = self.look(["砍树点（第 1 座）"])
        rows = {row.id: row for row in work.ways["best"].rows}
        self.assertEqual({"砍树点（第 1 座）": False, "水晶台（第 2 座）": True}, {id: row.on for id, row in rows.items()})
        self.assertEqual(["砍树点（第 1 座）", "不动，还是 毛团（砍树 10 分）", "勾上就换成 毛团（砍树 70 分）"], self.text(rows["砍树点（第 1 座）"]))
        self.assertEqual(1, work.ways["best"].count, "不动的不算要改的")
        again = self.p.again(work, (), self.path)
        self.assertEqual(self.look().ways, again.ways, "勾回来，和没勾掉过一样")

    def test_all_left_out(self):
        self.keep()
        way = self.look(["砍树点（第 1 座）", "水晶台（第 2 座）", "木工房（第 3 座）"]).ways["best"]
        self.assertEqual((0, "", ()), (way.count, way.total, way.todo))

    def test_the_list_to_follow(self):
        self.keep()
        said = [self.text(step) for step in self.look().ways["best"].todo]
        self.assertEqual(["撤出中枢：石墩（挖晶 20 分、砍树 5 分）", "在中枢第 2 只"], said[0])
        self.assertEqual(["撤出中枢：毛团（砍树 10 分、木工 8 分）", "在中枢第 1 只"], said[1])
        self.assertEqual(["叫进中枢：石墩（挖晶 26 分、砍树 6 分）", "在第 3 间小屋第 2 行第 1 只"], said[2])
        self.assertEqual(["砍树点（第 1 座）：换上 毛团（砍树 70 分）", "现在是 毛团（砍树 10 分）"], said[4])

    def test_nobody_there_now(self):
        self.keep(seen_home(workers=3))
        rows = {row.id: self.text(row) for row in self.look().ways["best"].rows}
        self.assertEqual(["派 毛团（木工 8 分），在中枢第 1 只", "现在没人"], rows["木工房（第 3 座）"][1:3])
        self.keep(seen_home(buildings=[{"id": "砍树点（第 1 座）", "name": 2, "pets": None}]))
        self.assertRegex(self.text(self.look().ways["best"].rows[0])[3], "^现在停着，派了一天出 ")

    def test_already_the_best(self):
        self.keep(seen_home(pets=HUB))
        work = self.look()
        self.assertEqual((0, 0), (work.ways["best"].count, len(work.ways["best"].rows)))
        self.assertTrue(work.anyone)
        self.keep(seen_home(pets=[], buildings=[{"id": "砍树点（第 1 座）", "name": 2, "pets": None}]))
        self.assertFalse(self.look().anyone, "一只能派的都没有，和「已经最好」不是一回事")

    def test_what_was_not_seen_is_said(self):
        from src.kibo.home.read import ELSEWHERE
        places = [f"第 {n} 间小屋第 1 行第 {n} 只" for n in range(1, 8)]
        self.keep(seen_home(pets=HUB + AWAY + [{"id": "中枢第 3 只", "species": "毛团", "labors": {"木工": 5}, "busy": ELSEWHERE}]),
                  missing=["家园等级没有读到。", "、".join(places) + "没认出是哪种奇波，没算进去。", f"{places[0]}、{places[1]}评分看不清，没算进去。"])
        work = self.look()
        self.assertEqual(1, work.stray)
        self.assertEqual(("家园等级没有读到。", "第 1 间小屋第 1 行第 1 只、第 2 间小屋第 1 行第 2 只、第 3 间小屋第 1 行第 3 只等 7 只，没认出是哪种奇波，没算进去。",
                          f"{places[0]}、{places[1]}评分看不清，没算进去。"), work.missing, "一长串位置只写前三个")
        self.assertTrue(any("没和游戏核对" in text for text in work.guesses) and any("没算进去的" in text for text in work.guesses))


    def test_the_card_for_the_software(self):
        """软件换的照它自己的先后编了号，要他自己来的跟在后面，写着为什么。勾掉的不在上面。"""
        self.keep(seen_home(workers=4, pets=MIXED))
        rows = self.p.sheet(self.look().ways["best"].card)
        self.assertEqual([("1", "木工房（第 3 座）"), ("2", "砍树点（第 1 座）"), ("", "水晶台（第 2 座）")], [(row.mark, row.title) for row in rows])
        self.assertEqual(["派 毛团（木工 30 分），在中枢第 4 只", "现在没人"], self.text(rows[0])[1:])
        self.assertEqual(["换成 毛团（砍树 50 分），在中枢第 3 只", "现在是 毛团（砍树 10 分）"], self.text(rows[1])[1:])
        self.assertEqual("这一处要你自己来", self.text(rows[2])[1])
        self.assertIn("要你先在游戏里把它放进家园中枢", self.text(rows[2])[2])
        rows = self.p.sheet(self.look(["木工房（第 3 座）"]).ways["best"].card)
        self.assertEqual(["砍树点（第 1 座）", "水晶台（第 2 座）"], [row.title for row in rows])
        self.assertEqual((), self.p.sheet(self.look(["砍树点（第 1 座）", "水晶台（第 2 座）", "木工房（第 3 座）"]).ways["best"].card))
        self.keep(seen_home(workers=4, pets=HUB + AWAY))                    # 木工房排什么没看，那边只说得出「用时一共减少 7%」
        said = [text for row in self.p.sheet(self.look().ways["best"].card) for text in self.text(row)]
        self.assertTrue(any("木工 8 分" in text for text in said), said)
        self.assertEqual([], [text for text in said if "%" in text], "不拿百分比糊弄人")

    def test_how_each_one_went(self):
        from src.kibo.home import dispatch
        self.keep(seen_home(workers=4, pets=MIXED))
        card = self.look().ways["best"].card
        ends = ((dispatch.DONE, "", "ok", "换好了"), (dispatch.THERE, "", "ok", "去看的时候已经是它了，不用换"), (dispatch.KEPT, "它在编队里，软件点了「取消」", "1", "没换：它在编队里，软件点了「取消」"),
                (dispatch.WAIT, "", "1", "没动"), (dispatch.HOT, "", "1", "点过了，没看到成没成，请你去看一眼"))
        self.assertEqual({dispatch.WAIT, dispatch.HOT, dispatch.DONE, dispatch.THERE, dispatch.KEPT}, {state for state, *_ in ends}, "有几种结果，就要说得出几种")
        for state, why, mark, words in ends:
            with self.subTest(state):
                row = self.p.sheet(card, [{"state": state, "why": why}] * 2)[0]
                self.assertEqual((mark, ["原来没人", "派 毛团（木工 30 分），在中枢第 4 只", words]), (row.mark, self.text(row)[1:]), "做完了就说原来是谁，再说换成谁")

    def test_the_last_time_and_how_to_put_it_back(self):
        """账本和看到的家园在同一个文件夹，跟着游戏号走。勾掉一处重排的时候也重新读：刚换完，家园文件不一定变过。"""
        from src.kibo.home import dispatch
        self.keep(seen_home(workers=4, pets=MIXED))
        work = self.look()
        self.assertEqual(("", None), (work.past, work.back))
        went(work.ways["best"].card, self.path, dispatch.DONE, dispatch.KEPT)
        for work in (self.look(), self.p.again(work, (), self.path)):
            self.assertRegex(work.past, r"那一回，已经换好 1 处。没换的：砍树点（第 1 座）。$")
            self.assertEqual((0, 1), (len(work.back.moves), len(work.back.left)), "原来没人的，要他自己撤下来")


class Words(unittest.TestCase):
    """多多少，说成人话。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def say(self, *items, seconds=None, faster=1., idle=False, role="采集"):
        from src.kibo.home.by_hand import Gain
        from src.ui.panels.p_box import gain_words
        return gain_words(Gain(items, seconds, faster, idle), role)

    def test_every_kind(self):
        self.assertEqual("一天多 127 个风铜矿、63 个尘石、1 个黄玉", self.say(("风铜矿", 127.2), ("尘石", 63.4), ("黄玉", 1.4)))
        self.assertEqual("一天多 10 个土、10 个水，一共 5 样", self.say(*((name, 10.) for name in "土水火风冰")))
        self.assertEqual("一天多不到 1 个", self.say(("蛋", .3)))
        self.assertEqual("一天少 12 个木头", self.say(("木头", -12.)))
        self.assertEqual("现在停着，派了一天出 40 个木头", self.say(("木头", 40.), idle=True))
        self.assertEqual("做一件从 54 秒到 27 秒", self.say(seconds=(54, 27), faster=2., role="加工"))
        self.assertEqual("原来做 10 件的工夫，能做 12 件", self.say(faster=1.23, role="加工"))
        self.assertEqual("原来孵 10 个蛋的工夫，能孵 12 个", self.say(faster=1.23, role="孵化"))
        self.assertEqual("快一点点", self.say(faster=1.02, role="加工"))
        self.assertEqual("会慢一点", self.say(faster=.8, role="加工"))
        self.assertEqual("", self.say(faster=1., role="加工"))


class Task:
    """AI 操控任务的样子：收下作业、说做到哪、叫停。"""

    def __init__(self):
        from src.kibo.channel import work
        self.config, self.errand, self.enabled, self.running, self.asked, self.kinds = {RISK: True}, None, False, False, [], work

    def run_errand(self, name, **options):
        from src.tasks.AIControlTask import Errand
        self.kinds.check(name, options)                            # 作业名、选项写错了当场报错，和真的一样
        if self.config.get(RISK) is not True:
            return "risk"
        if self.errand is not None and self.errand.report is None:
            return "busy"
        self.asked.append((name, options))
        self.errand = Errand(name, self.kinds.KINDS[name].title, options)
        return ""

    def done(self, ok=True, text="看完了。", rows=None):
        self.errand.report = self.kinds.Report(ok, text, rows)


class Board(unittest.TestCase):
    """一块单独摆着。任务和截图方式是假的，资料包、清单、家园都在临时目录里。"""
    PANEL, SIZE = "BoxesPanel", (480, 330)

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")
        from ok.ui.qt.kit.theme import Theme, theme
        from PySide6.QtGui import QFontDatabase
        from src.ui import look
        env.app()
        for name in ("seguisb.ttf", "segoeuib.ttf"):               # 半粗和粗的西文，不装的话量出来比真机窄
            QFontDatabase.addApplicationFont(str(Path("C:/Windows/Fonts") / name))
        theme.set_theme(Theme.DARK)
        theme.set_accent(look.color("accent"))

    def setUp(self):
        from src.ui.panels import p_box
        self.p, self.shipped = p_box, (p_box.LOCK_ON, p_box.SEND_ON)
        self.enterContext(patch.multiple(p_box, LOCK_ON=True, SEND_ON=True))         # 露不露另有测试，别的都照露着的测
        from ok import og
        from PySide6.QtWidgets import QWidget
        from src.kibo import consent
        from src.kibo.petbox import data, store
        from src.ui import actions
        from src.ui.panels import p_box
        from tests.test_found_panels import settle
        self.p, self.store, self.data, self.actions, self.settle = p_box, store, data, actions, settle
        folder = self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch.object(consent, "PATH", folder / "consent.json"))
        consent.reload()
        self.addCleanup(consent.reload)
        self.root = home_in(facts_in(folder / "packs"))
        self.enterContext(patch("src.kibo.petbox.plan.home_first", return_value=ready()))
        self.box, self.home = folder / "petbox" / "petbox.sqlite", folder / "home" / "now.json"
        self.task, self.route = Task(), env.make_task("KiboRouteTask", "自动跑图")
        tasks = {"AIControlTask": self.task, "KiboRouteTask": self.route}
        executor = SimpleNamespace(exclusive_owner=None, onetime_tasks=[self.route], get_task_by_class_name=tasks.get)
        self.devices = SimpleNamespace(back=True, uses_child_session=lambda: self.devices.back, hwnd_window=SimpleNamespace(exists=True))
        self.executor = executor
        for name, value in dict(executor=executor, device_manager=self.devices, app=None, main_window=None).items():
            self.enterContext(patch.object(og, name, value, create=True))
        self.enterContext(patch.object(actions, "_run", actions._Run()))
        self.addCleanup(actions._stop_timer)
        self.enterContext(patch.object(actions, "FLIP_S", 0))
        self.top = QWidget()
        self.top.resize(1280, 720)
        self.top.show()
        self.addCleanup(self.top.deleteLater)

    # ---- 资料 ----
    def keep(self, *sights, total=None, at=None, boxes=()):
        at, rooms = time.time() - 60 if at is None else at, {box: [] for box in boxes}
        for one in sights:
            rooms.setdefault(one.box, []).append(one)
        with closing(self.store.Store(self.box, self.data.load(self.root), clock=lambda: at)) as book:
            book.take(rooms, len(sights) if total is None else total, at)

    def settings(self, value):
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            book.save_settings(value)

    def pins(self):
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            return {(pet.box, pet.slot) for pet in book.pets() if pet.pinned}

    def live(self, home=None, missing=(), ago=0):
        from src.kibo.records import BEIJING
        at = datetime.fromtimestamp(time.time() - 60 - ago, BEIJING)
        self.home.parent.mkdir(exist_ok=True)
        self.home.write_text(json.dumps({"at": f"{at:%Y-%m-%d %H:%M:%S}", "home": home or seen_home(), "missing": list(missing)}, ensure_ascii=False), "utf-8")

    # ---- 这一块 ----
    def open(self, size=None):
        """造一块摆上去，等它把资料读出来。"""
        kind = getattr(self.p, self.PANEL)
        path = self.box if self.PANEL == "BoxesPanel" else self.home
        self.enterContext(patch.multiple(kind, PATH=path, ROOT=self.root))
        panel = self.panel = kind()
        self.asked = []
        panel.pressed.connect(self.asked.append)
        panel.setParent(self.top)
        panel.setGeometry(0, 0, *(size or self.SIZE))
        panel.show()
        self.beat()
        return panel

    def beat(self, **more):
        from src.ui.panels import Feed
        self.panel.feed(Feed(advanced=True, **more))
        self.wait(lambda: not self.panel.behind.busy)
        self.settle()

    def wait(self, ready, seconds=10.):
        end = time.monotonic() + seconds
        while not ready() and time.monotonic() < end:
            env.pump(.01)
        self.assertTrue(ready())

    def tap(self, button):
        """当作人点了一下：看得见、点得动才算。"""
        self.assertTrue(button.isVisible(), f"「{button.text()}」看不见")
        self.assertTrue(button.isEnabled(), f"「{button.text()}」点不动")
        self.assertIn(self.panel, (button, *parents(button)))
        button.clicked.emit()
        self.beat()

    def tick(self, check):
        from tests.test_home_panels import space
        self.assertTrue(check.isVisible())
        space(check)
        self.beat()

    def words(self):
        from tests.test_home_panels import words
        return words(self.panel)

    def says(self, text):
        self.assertTrue(any(text in words for words in self.words()), f"没写「{text}」：{self.words()}")

    def silent(self, text):
        self.assertEqual([], [words for words in self.words() if text in words])

    def fits(self, what=""):
        """字没切掉，看得见的控件都在这一块里面，谁也没压着谁。"""
        from PySide6.QtCore import QPoint, QRect
        from PySide6.QtWidgets import QAbstractButton, QLabel, QLineEdit, QScrollArea
        from ok.ui.qt.kit.inputs import ComboBox
        from tests.test_home_panels import clipped
        panel, boxes = self.panel, []
        self.assertEqual([], clipped(panel), what)
        rolls = panel.findChildren(QScrollArea)
        for kind in (QAbstractButton, QLabel, QLineEdit, ComboBox):
            for widget in panel.findChildren(kind):
                rolled = any(roll.widget().isAncestorOf(widget) for roll in rolls)
                if not widget.isVisible() or rolled or isinstance(widget, QLabel) and (not widget.text() or isinstance(widget.parentWidget(), QAbstractButton)):
                    continue
                rect = QRect(widget.mapTo(panel, QPoint(0, 0)), widget.size())
                self.assertTrue(panel.rect().contains(rect), f"{what} 露到外面去了：{getattr(widget, 'text', str)() or widget.accessibleName()} {rect}")
                if widget.parentWidget() is not None and not isinstance(widget.parentWidget(), (ComboBox, QLineEdit)):
                    boxes.append((getattr(widget, "text", str)() or widget.accessibleName(), rect))
        for i, (name, rect) in enumerate(boxes):
            for other, spot in boxes[i + 1:]:
                self.assertTrue((rect & spot).isEmpty(), f"{what}「{name}」和「{other}」叠在一起了")
        if panel.list.isVisible():
            self.assertGreaterEqual(panel.list.height(), 56, f"{what} 列表只剩一条缝")


def parents(widget):
    while (widget := widget.parentWidget()) is not None:
        yield widget


class Asking(Board):
    """去游戏里看一遍：两块是同一套，各走一遍。"""
    ERRAND = "warehouse_read"

    def test_says_what_happens_before_anything_moves(self):
        panel = self.open()
        self.tap(panel.go_look)
        self.assertEqual([], self.task.asked, "先说清楚，还没动")
        self.says("分钟")
        self.says("在后台做，你可以接着用电脑")
        self.silent("封你的号")
        self.assertIs(self.top.window().focusWidget(), panel.no, "回车不会误点")
        self.tap(panel.no)
        self.assertEqual("", panel.view)
        self.tap(panel.go_look)
        self.tap(panel.go)
        self.assertEqual([self.ERRAND], [name for name, _options in self.task.asked])

    def test_buttons_sit_right_under_the_words(self):
        """大屏上也不用到最底下去找按钮。"""
        from PySide6.QtCore import QPoint
        panel = self.open((640, 700))
        bottom = lambda widget: widget.mapTo(panel, QPoint(0, widget.height())).y()
        top = lambda widget: widget.mapTo(panel, QPoint(0, 0)).y()
        self.assertLess(top(panel.go_look) - bottom(panel.sub), 24)
        self.tap(panel.go_look)
        self.assertLess(top(panel.go) - bottom(panel.card), 24)
        self.assertEqual(0, panel.area.verticalScrollBar().maximum(), "放得下就整张露出来，不用滚")

    def test_risk_is_the_persons_own_tick(self):
        self.task.config[RISK] = False
        panel = self.open()
        self.tap(panel.go_look)
        self.says("这个风险要你自己承担")
        self.assertFalse(panel.agree.isChecked())
        self.assertFalse(panel.go.isEnabled(), "没打勾点不动")
        self.assertIs(False, self.task.config[RISK], "软件不替人打勾")
        self.says("看清了打个勾才能开始")                                   # 小窗里那个勾要往下滚才看得见，按钮为什么灰着先说清
        self.tick(panel.agree)
        self.silent("打个勾才能开始")
        self.assertIs(True, self.task.config[RISK])
        self.tap(panel.go)
        self.assertEqual(1, len(self.task.asked))

    def test_shows_where_it_is_and_stops(self):
        panel = self.open()
        self.tap(panel.go_look)
        self.tap(panel.go)
        self.task.errand.said = "读第 5 间的格子"
        self.beat()
        self.says("读第 5 间的格子")
        self.says("看完了，结果自己会出来")
        self.assertLess(panel.busy.y(), panel.sub.y(), "先说正在做什么，再说不用守着")
        self.fits("正在看")
        self.assertFalse(panel.go_look.isVisible(), "正在看的时候不能又去看一遍")
        self.tap(panel.stop)
        self.assertEqual([("stop_all", "stop")], [(press.do, press.tone) for press in self.asked], "和别处的停止是同一个")

    def test_the_keyboard_stays_in_this_block(self):
        """按钮一个一个换着收起来：键盘落在「停止」上，看完了回到「去看」上。跳到标题旁边的「拿出去」上，再按一下回车整块就跑出去了。"""
        from PySide6.QtWidgets import QPushButton
        QPushButton("拿出去", self.top).show()
        panel, focus = self.open(), lambda: self.top.window().focusWidget()
        self.tap(panel.go_look)
        panel.go.setFocus()
        self.tap(panel.go)
        self.assertIs(panel.stop, focus())
        self.task.done(False, "已经停下了。")
        self.beat()
        self.assertIs(panel.go_look, focus())

    def test_not_finished_says_why(self):
        panel = self.open()
        self.tap(panel.go_look)
        self.tap(panel.go)
        self.task.done(False, "已经停下了。")
        self.beat()
        self.says("上次没看完：已经停下了。")
        self.assertTrue(panel.go_look.isVisible())
        self.fits("没看完")

    def test_one_thing_at_a_time(self):
        panel = self.open()
        self.tap(panel.go_look)
        self.route.enabled = True
        self.beat()
        self.assertFalse(panel.go.isEnabled())
        self.says("软件正忙着，停下以后再来。")
        self.route.enabled = False
        self.task.run_errand("difficulty_read")
        self.beat()
        self.says("正在看世界等级，等它做完再来。")
        self.task.done()
        with patch.object(self.actions, "waiting", lambda task: task is self.route):      # 点了开始跑图，还在等后台桌面接上：没亮起来，也算在忙
            self.beat()
            self.assertFalse(panel.go.isEnabled())
            self.says("停下以后再来。")
        self.executor.exclusive_owner = "mcp:1"
        self.beat()
        self.says("别的程序正在操作")
        self.assertFalse(panel.go.isEnabled())

    def test_on_my_own_desktop_counts_down_first(self):
        self.devices.back = False
        panel = self.open()
        self.tap(panel.go_look)
        self.says("把手从鼠标键盘上拿开")
        self.tap(panel.go)
        self.assertEqual([], self.task.asked, "先数 5 秒")
        self.says("秒后开始")
        self.tap(panel.no)
        self.assertEqual((0, ""), (self.actions.counting(), panel.view))
        self.tap(panel.go_look)
        self.tap(panel.go)
        with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.assertEqual(1, len(self.task.asked))
        self.task.done()
        self.devices.hwnd_window.exists = False
        self.beat()
        self.tap(panel.go_look)
        self.says("要你先打开游戏")
        self.assertFalse(panel.go.isEnabled())

    def test_not_ready_yet(self):
        with patch.object(self.executor, "get_task_by_class_name", lambda _name: None):
            panel = self.open()
            self.tap(panel.go_look)
            self.says("软件还没准备好")
            self.assertFalse(panel.go.isEnabled())

    def test_comes_back_by_itself_when_done(self):
        """看完了，不用点，新的自己出来。"""
        panel = self.open()
        self.tap(panel.go_look)
        self.tap(panel.go)
        self.arrive()
        self.beat()
        self.assertEqual("never", panel.data.state, "还在看，先不读：读一半的会一直重读")
        self.task.done()
        self.beat()
        self.beat()
        self.assertEqual("ready", panel.data.state)

    def arrive(self):
        self.keep(sight(1, 1))

    def test_no_data_on_this_computer(self):
        for pack in self.root.glob("*/*.json"):
            pack.unlink()
        panel = self.open()
        self.says("这台电脑上没有")
        self.assertFalse(panel.go_look.isVisible(), "去了也看不懂")
        self.fits("没有资料")
        home_in(facts_in(self.root))
        with patch("src.kibo.data_pack.again") as again:                  # 真的会去展开随软件带的包，要十几秒
            self.tap(panel.retry)
        again.assert_called_once_with()
        self.assertEqual("never", panel.data.state)

    def test_starts_over_when_the_data_comes(self):
        """头一次开软件，包要展开十来秒。先翻到了这一页的，展开完自己变过来，不用他再点「再找一次」。"""
        for pack in self.root.glob("*/*.json"):
            pack.unlink()
        panel = self.open()
        self.says("这台电脑上没有")
        home_in(facts_in(self.root))
        panel.data_came()
        self.beat()
        self.assertEqual("never", panel.data.state)
        for busy, times in ((False, 0), (True, 1)):                       # 读好了的不动；正读到一半的可能读到的还是「没有」，排在后面再读一次
            with self.subTest(busy=busy), patch.object(panel, "load") as load, patch.object(panel.behind, "busy", busy):
                panel.data_came()
                self.assertEqual(times, load.call_count)

    def test_pictures_that_come_with_a_better_pack_are_noticed(self):
        """旧的数据包里没有小图。开着软件换上了新的那份：资料早就有了，小图才到，不能还说没有。"""
        for path in self.root.glob("*/*_icons.npz"):
            path.unlink()
        panel = self.open()
        self.assertFalse(panel.data.icons)
        home_in(facts_in(self.root))
        panel.data_came()
        self.beat()
        self.assertTrue(panel.data.icons)

    def test_a_pack_that_did_not_install_says_why_and_is_tried_again(self):
        """硬盘满了、文件被占着：说真正的缘故。腾出地方再点「再找一次」就行。重装要十来秒，不能在界面线程里做。"""
        from src.kibo import data_pack
        for pack in self.root.glob("*/*.json"):
            pack.unlink()
        why, asked, drawn = ["硬盘满了，游戏数据展开要 84 MB。腾出地方以后再找一次，或者重开软件。"], [], threading.Event()

        def again():
            asked.append(threading.current_thread() is threading.main_thread())
            drawn.wait(5)
            home_in(facts_in(self.root))
            why[0] = ""
        self.enterContext(patch.object(data_pack, "why", lambda: why[0]))
        self.enterContext(patch.object(data_pack, "again", again))
        panel = self.open()
        self.says("硬盘满了")
        self.silent("放好以后点一下")
        self.fits("没装成")
        panel.retry.clicked.emit()
        self.says("正在找")
        self.assertFalse(panel.retry.isEnabled(), "正在找，别再点")
        self.fits("正在找")
        drawn.set()
        self.beat()
        self.assertEqual([False], asked, "在后台做")
        self.assertEqual("never", panel.data.state)
        self.silent("硬盘满了")

    def test_looking_again_never_leaves_the_button_dead(self):
        """正在读的时候点了「再找一次」，紧接着又有一次要读，排着的那次重装就被顶掉了：按钮不能一直灰着，也不能一直写着「正在找」。"""
        from src.kibo import data_pack
        for pack in self.root.glob("*/*.json"):
            pack.unlink()
        panel, held = self.open(), threading.Event()
        real = panel.job

        def slow():
            work = real()
            return lambda: (held.wait(5), work())[1]
        with patch.object(panel, "job", slow), patch.object(data_pack, "again"):
            panel.load()
            panel.retry.clicked.emit()
            self.says("正在找")
            panel.load()
            held.set()
            self.beat()
        self.silent("正在找")
        self.assertTrue(panel.retry.isEnabled())

    def test_no_small_pictures(self):
        for pack in self.root.glob("*/*.npz"):
            pack.unlink()
        panel = self.open()
        self.says("用的小图")
        self.assertFalse(panel.go_look.isEnabled())
        self.fits("没有小图")

    def test_everything_fits_when_narrowest(self):
        """最窄最矮的时候，还没看过、点之前、没打勾、正在看，字都露全，按钮都点得到。"""
        self.task.config[RISK] = False
        panel = self.open()
        self.fits("没看过")
        self.tap(panel.go_look)
        self.fits("点之前")
        self.devices.back = self.devices.hwnd_window.exists = False
        self.beat()
        self.fits("自己的桌面")


class AskingHome(Asking):
    PANEL, SIZE, ERRAND = "HomeworkPanel", (360, 240), "home_read"

    def arrive(self):
        self.live()


class Boxes(Board):
    """整理仓库。"""
    LOOSE = {name: {"on": False} for name in ("same", "good", "home", "team", "codex")}

    def some(self):
        self.keep(sight(1, 1, special=2, level=31), sight(1, 2, locked=True), sight(1, 3, species=21, level=5), sight(1, 4), sight(2, 1, only=GRID), sight(2, 2, grade=1, hobby=2),
                  boxes=range(1, 21))
        self.settings(self.LOOSE)

    def shown(self):
        return [one.place for one in self.panel.list.rows.rows]

    def press_pin(self, row):
        """点那一行右边的「别动」。"""
        from PySide6.QtCore import QEvent, QPoint
        view = self.panel.list
        rect = view.visualRect(view.rows.index(row, 0))
        at = QPoint(rect.right() - 24, rect.top() + 25)
        for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            env.pointer(view.viewport(), kind, local=at)
        self.beat()

    def test_four_kinds_and_one_at_a_time(self):
        self.some()
        panel = self.open()
        self.says("20 间，一共 6 只")
        self.assertEqual({"keep": 2, "home": 0, "release": 3, "check": 1}, {group: tile.count for group, tile in panel.tiles.items()})
        self.assertEqual(6, len(self.shown()))
        self.tap(panel.tiles["release"])
        self.assertEqual(["第 2 间第 2 格", "第 1 间第 4 格", "第 1 间第 3 格"][:1], self.shown()[:1], "差的在前")
        self.assertEqual(3, len(self.shown()))
        self.says("放不放，你说了算")
        self.tap(panel.tiles["release"])
        self.assertEqual(6, len(self.shown()), "再点一下，全都看")
        self.tap(panel.tiles["home"])
        self.says("这一类现在一只都没有。")

    def test_why_zero_can_be_released(self):
        """软件还看不到的几样，会让可以放的一直是 0 只。要说清是哪几样，不能只写一个 0。"""
        self.keep(sight(1, 1, only=GRID), sight(1, 2, only=GRID))
        self.settings(self.LOOSE)
        panel = self.open()
        self.tap(panel.tiles["release"])
        self.says("自己起的名字、六维、因子，这 3 样一只都还没看清过，所以现在是 0 只")
        self.silent("要去家园看一遍")                      # GRID 里有「在做什么」，知道谁在忙
        self.tap(panel.tiles["check"])
        self.tap(panel.open_all)
        self.assertEqual(("ask", True), (panel.view, panel.each.isChecked()))
        self.tap(panel.go)
        self.assertEqual([("warehouse_read", {"details": 600})], self.task.asked)

    def test_who_is_busy_is_seen_at_home(self):
        """奇波小屋里看不出谁在忙。一只都不知道的时候，要说去哪儿看，不能只说没看清。"""
        self.keep(sight(1, 1, only=set(PLAIN) - {"duty"}))
        self.settings(self.LOOSE)
        panel = self.open()
        self.tap(panel.tiles["release"])
        self.says("在做什么，这 1 样一只都还没看清过，所以现在是 0 只。谁在队伍里、谁在干活，要去家园看一遍才知道：在「家园分工」里点「去游戏里看一遍」。")
        self.fits("不知道谁在忙")

    def test_never_looked_whether_they_are_special_is_not_none(self):
        """光看格子认不出特不特殊。没认过就说没认过，不写 0，也不能让人以为一只都没有。"""
        blind = [sight(1, n, only=("species", "grade", "aptitude", "locked")) for n in range(1, 4)]
        for more, words in (((), "一共 3 只。是不是特殊的还没认过。"), ((sight(1, 4),), "一共 4 只。还没认出特殊的，有 3 只没认过。"),
                            ((sight(1, 4), sight(1, 5, special=2)), "一共 5 只。特殊的认出 1 只：闪光 1，还有 3 只没认过。")):
            with self.subTest(words):
                self.keep(*blind, *more)
                self.settings(self.LOOSE)
                panel = self.open()
                self.assertTrue(panel.line.text().endswith(words), panel.line.text())
                self.assertFalse([text for text in self.words() if "特殊的" in text and "0 只" in text])
                self.tap(panel.tiles["keep"])
                self.says("没认过特不特殊、又没别的理由要留的，在「要你看一眼」里。")
                self.tap(panel.tiles["keep"])
                self.tap(panel.sift)
                self.assertIn("特不特殊还没认（3 只）", [panel.special.itemText(i) for i in range(panel.special.count())])

    def test_kept_for_another_reason_without_being_looked_at(self):
        """默认的规矩：评分好的就留着，用不着认过特不特殊。那句话不能说没认过的都在另一类里。"""
        self.keep(sight(1, 1, grade=8, only=("species", "grade", "aptitude", "locked")))
        panel = self.open()
        self.tap(panel.tiles["keep"])
        self.assertEqual(["第 1 间第 1 格"], self.shown())
        self.says("没认过特不特殊、又没别的理由要留的，在「要你看一眼」里。")

    def test_all_of_them_looked_at_says_no_more(self):
        self.some()
        panel = self.open()
        self.assertTrue(panel.line.text().endswith("一共 6 只。特殊的 1 只：闪光 1。"), panel.line.text())
        self.tap(panel.tiles["keep"])
        self.assertNotIn("没认过特不特殊", panel.note.text())

    def test_without_opening_each_one(self):
        panel = self.open()
        self.tap(panel.go_look)
        self.assertFalse(panel.each.isChecked(), "默认走快的")
        before = panel.time.text()
        self.tick(panel.each)
        self.assertNotEqual(before, panel.time.text(), "慢多少要跟着变")
        self.tick(panel.each)
        self.tap(panel.go)
        self.assertEqual([("warehouse_read", {"details": 0})], self.task.asked)

    def test_how_long_when_it_was_not_all_seen(self):
        """只看过一间就停了：一只一只点开要多久，不能按手上这几只算。看全过的，按数出来的总数算。"""
        from src.kibo.channel import work
        base = work.KINDS["warehouse_read"].minutes
        for total, count in ((None, 300), (500, 500)):
            with self.subTest(total=total):
                with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
                    book.take({1: [sight(1, 1)]}, total)
                panel = self.open((480, 640))
                self.tap(panel.go_look)
                self.tick(panel.each)
                self.says(f"大约 {round(base + count * self.p.SECONDS_EACH / 60)} 分钟")

    def test_open_one_to_read_the_rest(self):
        self.some()
        panel = self.open()
        view = panel.list
        row = self.shown().index("第 2 间第 1 格")
        low = view.visualRect(view.rows.index(row, 0)).height()
        view.clicked.emit(view.rows.index(row, 0))
        self.beat()
        self.assertGreater(view.visualRect(view.rows.index(row, 0)).height(), low + 20)
        self.assertIn("没看清：自己起的名字、六维", view.rows.said(view.rows.rows[row]))
        view.clicked.emit(view.rows.index(row, 0))
        self.beat()
        self.assertEqual(low, view.visualRect(view.rows.index(row, 0)).height(), "再点一下收起来")

    def test_do_not_touch(self):
        self.some()
        panel = self.open()
        self.tap(panel.tiles["release"])
        place = self.shown()[0]
        self.press_pin(0)
        self.assertNotIn(place, self.shown(), "不算可以放的了")
        self.assertEqual({(2, 2)}, self.pins())
        self.assertEqual({"keep": 3, "release": 2}, {group: panel.tiles[group].count for group in ("keep", "release")})
        self.tap(panel.tiles["keep"])
        self.assertIn(place, self.shown())
        panel.list.clicked.emit(panel.list.rows.index(self.shown().index(place), 0))        # 只用键盘的人：选中这一行，按下面那个按钮
        self.beat()
        self.assertEqual("这只可以动了", panel.pin_one.text())
        self.tap(panel.pin_one)
        self.assertEqual(set(), self.pins())

    def test_pressing_the_pill_only_pins(self):
        """点右边的「别动」只标记，不顺带把那一行摊开。"""
        self.some()
        panel = self.open((480, 640))
        self.press_pin(1)
        self.assertEqual(({(1, 2)}, ""), (self.pins(), panel.picked))
        panel.list.clicked.emit(panel.list.rows.index(3, 0))
        self.beat()
        opened = panel.picked
        self.press_pin(0)
        self.assertEqual(({(1, 1), (1, 2)}, opened), (self.pins(), panel.picked), "正摊着的那只也不动")

    def test_says_so_even_when_more_is_waiting(self):
        """第一只没存上，后面又点了一只：没存上的要说，不能让后一次盖过去。"""
        self.some()
        panel, told = self.open(), []
        real = self.p._write
        self.enterContext(patch.object(self.p, "tell", lambda _owner, words, *_more: told.append(words)))
        with patch.object(self.p, "_write", side_effect=[False, True]) as write:
            panel._pin(panel.data.rows[0])
            panel._pin(panel.data.rows[1])
            self.wait(lambda: not panel.behind.busy)
        self.assertEqual(2, write.call_count)
        self.assertTrue(callable(real) and any("没存上" in words for words in told), told)

    def test_own_writing_is_not_a_change(self):
        """标「别动」会写清单，文件的时间跟着变。界面正好在这时打了一拍，不能当成别人改的又排一次读。"""
        import os
        from threading import Event
        self.some()
        panel, go, real = self.open(), Event(), self.p._peek
        with patch.object(self.p, "_peek", lambda *args: (go.wait(5), real(*args))[1]):
            panel._pin(panel.data.rows[0])
            self.wait(lambda: self.pins())                     # 已经写进去了，还没读完
            os.utime(self.box)
            panel.sync()
            waiting = panel.behind.next
            go.set()
            self.wait(lambda: not panel.behind.busy)
        self.assertIsNone(waiting)
        self.assertTrue(panel.data.rows[0].pinned)
        os.utime(self.box, ns=(10 ** 18, 10 ** 18))
        panel.sync()
        self.assertTrue(panel.behind.busy, "不忙的时候，别人改了还是要看出来")
        self.wait(lambda: not panel.behind.busy)

    def test_our_own_mistake_is_not_a_broken_list(self):
        """软件自己算的时候出错，清单是好的，不能劝人把它收起来，标过的「别动」会跟着没了。"""
        self.some()
        with patch.object(self.p.rules, "sort_out", side_effect=KeyError("写错了")), self.assertLogs("src.ui.panels.p_box", "ERROR"):
            panel = self.open()
            self.assertFalse(panel.set_aside.isVisible() or panel.go_look.isVisible())
            self.says("存着的都没动")
            self.fits("没读出来")
        self.tap(panel.retry)
        self.assertEqual("ready", panel.data.state)

    def test_ticked_but_still_there(self):
        """勾了放掉，再看一遍它还在：单子是新的，勾也重来，名额也还回来。真放掉的还算今天的。"""
        self.keep(*(sight(1, slot) for slot in range(1, 24)), at=time.time() - 3600)
        self.settings(self.LOOSE)
        panel = self.open()
        self.tap(panel.release)
        for row in (0, 1):
            panel.list.clicked.emit(panel.list.rows.index(row, 0))
        self.beat()
        self.says("还剩 10 只。今天还能放 18 只，上限 20 只。")
        self.keep(*(sight(1, slot) for slot in range(2, 24)), at=time.time() + 1)      # 第 1 格的放掉了，第 2 格的其实还在
        self.beat()
        self.beat()
        self.assertEqual(1, len(panel.ticks["release"]))
        self.says("还剩 12 只。今天还能放 19 只，上限 20 只。")

    def test_find_and_sort(self):
        self.some()
        panel = self.open()
        panel.word.setText("布")
        self.beat()
        self.assertEqual(["第 1 间第 3 格"], self.shown())
        panel.word.setText("没有这种")
        self.beat()
        self.says("这样找一只都没有")
        panel.word.clear()
        self.tap(panel.sift)
        self.assertEqual(["哪种属性都看", "沙（5 只）", "雾（1 只）"], [panel.element.itemText(i) for i in range(panel.element.count())])
        self.assertEqual(["几级的都看", "1 到 20 级（5 只）", "21 到 40 级（1 只）"], [panel.band.itemText(i) for i in range(panel.band.count())])
        self.assertEqual(["特不特殊都看", "特殊的（1 只）", "普通的（5 只）"], [panel.special.itemText(i) for i in range(panel.special.count())])
        self.pick(panel.special, "特殊的（1 只）")
        self.assertEqual(["第 1 间第 1 格"], self.shown())
        self.assertIn("1", panel.sift.text())
        self.tap(panel.clear)
        self.assertEqual(6, len(self.shown()))
        self.pick(panel.order, "等级高的在前")
        self.assertEqual("第 1 间第 1 格", self.shown()[0])

    def pick(self, combo, text):
        self.assertGreaterEqual(at := combo.findText(text), 0, text)
        combo.setCurrentIndex(at)
        combo.activated.emit(at)
        self.beat()

    def test_rules_change_the_groups_right_away(self):
        self.some()
        panel = self.open()
        self.tap(panel.rules)
        self.says("永远不会算成可以放")
        self.assertTrue(panel.tiles["keep"].isVisible(), "改的时候看得见变成几只")
        before = panel.tiles["keep"].count
        switch = panel.controls["same"]
        switch.setChecked(True)
        switch.clicked[bool].emit(True)
        self.beat()
        self.assertGreater(panel.tiles["keep"].count, before)
        self.tap(panel.default)
        self.assertEqual(self.p.rules.tidy(None), panel.data.settings)
        self.assertFalse(panel.default.isEnabled(), "已经是默认的了")
        self.tap(panel.presets["few"])
        self.assertEqual(1, panel.data.settings["same"]["keep"])
        self.assertTrue(panel.data.settings["codex"]["on"])
        self.tap(panel.done)
        self.assertEqual("", panel.view)

    def test_every_rule_can_be_set(self):
        """算的那边有哪几条、哪几个数，这里就要有哪几个控件，少一个都不行。"""
        self.some()
        panel = self.open()
        self.tap(panel.rules)
        wanted = set(self.p.rules.RULES) | {(name, key) for name, rule in self.p.rules.RULES.items() for key in rule.numbers} | {"daily"}
        self.assertEqual(wanted, set(panel.controls))
        for name, rule in self.p.rules.RULES.items():
            for key, (_label, low, high) in rule.numbers.items():
                with self.subTest(name=name, key=key):
                    panel.set_rule(name, key, high)
                    self.beat()
                    self.assertEqual(high, panel.data.settings[name][key])
                    panel.set_rule(name, key, low)
                    self.beat()
                    self.assertEqual(low, panel.data.settings[name][key])
        panel.set_rule("daily", "", 3)
        self.beat()
        self.assertEqual(3, panel.data.settings["daily"])

    def test_why_some_or_all_must_wait(self):
        """能放的比单子上多，或者单子出不来，都要说为什么，不能让人对着数字找按钮。"""
        many = [sight(1, slot) for slot in range(1, 24)]
        self.keep(*many)
        self.settings(self.LOOSE)
        panel = self.open()
        self.tap(panel.tiles["release"])
        self.assertEqual("照着自己放生（12 只）", panel.release.text())
        self.says("这张单子先放 12 只。放完看一遍仓库，今天还能再放 8 只。3 只今天放不下了，过了凌晨 4 点再放。")
        self.silent("只数不全")                                # 总数对得上，别的几间就是空的
        self.fits("放不完")
        self.keep(*many, total=30)
        self.beat()
        self.beat()
        self.assertEqual((23, False), (panel.tiles["release"].count, panel.release.isVisible()))
        self.says("现在还出不了放生的单子：数量对不上：游戏里显示 30 只")
        self.fits("对不上")

    def test_the_second_sheet_of_the_day(self):
        """今天放过 12 只了，还剩 13 只能放：单子只有 8 只，剩下的要等明天，不能叫他白看一遍仓库。"""
        self.keep(*(sight(1, slot) for slot in range(1, 14)))
        self.settings(self.LOOSE)
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            self.assertTrue(book.book("上一张", "", range(101, 113), 20))
        self.tap(self.open().tiles["release"])
        self.says("这张单子先放 8 只。5 只今天放不下了，过了凌晨 4 点再放。")

    def test_follow_the_list_by_hand(self):
        """照着自己放：上限写在上面，一只一只勾，关了再开还在；勾过的不会让单子变短。"""
        self.keep(*(sight(1, n) for n in range(1, 24)))
        self.settings(self.LOOSE)
        panel = self.open()
        self.tap(panel.release)
        self.says("今天还能放 20 只，上限 20 只。")
        self.says("放生以后找不回来")
        self.assertEqual(12, len(self.shown()))
        self.assertFalse(any(tile.isVisible() for tile in panel.tiles.values()), "放在游戏旁边看的时候，只留单子")
        panel.list.clicked.emit(panel.list.rows.index(3, 0))
        self.beat()
        self.says("还剩 11 只")
        self.says("今天还能放 19 只，上限 20 只。")
        panel.hide()
        again = self.open()
        self.tap(again.release)
        self.says("还剩 11 只")
        self.assertEqual(12, len(self.shown()))
        self.tap(again.shut)
        self.assertEqual("", again.view)

    def test_the_list_says_what_was_not_looked_at(self):
        """用户点头、动手放之前看得见：单子开头写着，每一行也写着。"""
        self.keep(*(sight(1, n, only=set(PLAIN) - {"labour", "talents", "hobby", "trained"}) for n in range(1, 4)))
        self.settings(self.LOOSE)
        panel = self.open()
        self.tap(panel.tiles["release"])
        self.says("有 3 只没看在家园的工分、家园天赋、爱好、养没养过，放之前自己看一眼。")
        self.fits("没看过的几样")
        self.tap(panel.release)
        self.says("有 3 只没看在家园的工分、家园天赋、爱好、养没养过，放之前自己看一眼。")
        view = panel.list
        self.assertIn("没看它在家园的工分、家园天赋、爱好、养没养过，放之前自己看一眼", view.itemDelegate().under_words(view.rows.rows[0]))
        self.fits("照着放的单子")

    def test_worth_locking(self):
        self.keep(sight(1, 1, grade=8, species=21), sight(1, 2, grade=8, species=21, locked=True), sight(1, 3))
        panel = self.open()
        self.tap(panel.lock)
        self.assertEqual(["第 1 间第 1 格"], self.shown())
        self.says("锁上了，就不会不小心放掉")
        panel.list.clicked.emit(panel.list.rows.index(0, 0))
        self.beat()
        self.says("都勾完了")

    def test_no_button_for_what_the_software_cannot_do_yet(self):
        """替你动手的还没做，按钮不出现，也不放灰的。"""
        self.some()
        panel = self.open()
        from PySide6.QtWidgets import QAbstractButton
        said = [button.text() for button in panel.findChildren(QAbstractButton)]
        self.assertEqual([], [text for text in said if "替" in text])

    def test_half_read_and_old(self):
        self.keep(sight(1, 1), total=40, boxes=(1, 2, 3), at=time.time() - 3 * 86400)
        self.open()
        self.says("只看过 3 间，还有 17 间没看")
        self.says("3 天前看的")
        self.fits("看了一半")

    def test_lost_ones_can_be_given_up(self):
        self.keep(sight(1, 1), sight(1, 2, species=21), boxes=range(1, 21))
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            book.pin(next(pet.id for pet in book.pets() if pet.slot == 1))
        self.keep(sight(1, 2, species=21), boxes=range(1, 21))
        panel = self.open()
        self.says("你标过或改过的有 1 只没找到：石一（第 1 间第 1 格）")
        self.tap(panel.give_up)
        self.says("不找这 1 只了，好吗？")
        self.fits("不找了")
        self.tap(panel.go_look)
        self.assertTrue(panel.card.isVisible() and not panel.question.isVisible(), "一次只摊一张")
        self.tap(panel.no)
        self.tap(panel.give_up)
        self.assertIs(panel.question.no, self.top.window().focusWidget())
        self.tap(panel.question.no)
        self.says("没找到")
        self.assertIs(panel.give_up, self.top.window().focusWidget())
        self.tap(panel.give_up)
        self.tap(panel.question.yes)
        self.silent("没找到")

    def test_not_sure_it_is_the_same_one(self):
        self.keep(sight(1, 1))
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book, book.db:
            book.db.execute("UPDATE pets SET doubt = '换过格子，请看一眼'")
        self.settings(self.LOOSE)
        panel = self.open()
        self.assertFalse(panel.settle_one.isVisible())
        panel.list.clicked.emit(panel.list.rows.index(0, 0))
        self.beat()
        self.tap(panel.settle_one)
        self.assertEqual("release", panel.data.rows[0].group)

    def test_broken_list(self):
        self.box.parent.mkdir()
        self.box.write_bytes(b"not a list" * 500)
        panel = self.open()
        self.says("以前存的清单坏了")
        self.fits("清单坏了")
        self.tap(panel.set_aside)
        self.assertEqual("never", panel.data.state)
        self.assertEqual(1, len(list(self.box.parent.glob("petbox.broken-*"))), "收到一边，没有删")

    def test_newer_list(self):
        self.keep(sight(1, 1))
        with closing(sqlite3.connect(self.box)) as file:
            file.execute("PRAGMA user_version = 99")
        panel = self.open()
        self.says("更新的软件写的")
        self.assertFalse(panel.set_aside.isVisible(), "没坏，不能叫人收起来")
        self.assertFalse(panel.go_look.isVisible())

    def test_changed_somewhere_else(self):
        self.some()
        panel = self.open()
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            book.pin(book.pets()[0].id)
        self.beat()
        self.assertTrue(panel.data.rows[0].pinned)

    def test_keyboard_goes_in_and_comes_back(self):
        """摊开一张，键盘跟进去；收起来，回到原来那个按钮，不能跳到标题旁边的「拿出去」上。"""
        self.keep(*(sight(1, slot, special=2 * (slot == 9)) for slot in range(1, 10)))
        self.settings(self.LOOSE)
        panel = self.open((560, 640))
        focus = lambda: self.top.window().focusWidget()
        for door, inside, back in ((panel.rules, panel.done, panel.done), (panel.lock, panel.list, panel.shut), (panel.release, panel.list, panel.shut),
                                   (panel.go_look, panel.no, panel.no)):
            with self.subTest(door.text()):
                self.tap(door)
                self.assertIs(inside, focus())
                self.tap(back)
                self.assertIs(door, focus())

    def test_every_look_fits_when_narrowest(self):
        self.some()
        panel = self.open()
        steps = (("主画面", None), ("筛选", panel.sift), ("收起筛选", panel.sift), ("要看一眼", panel.tiles["check"]), ("规矩", panel.rules), ("改好了", panel.done),
                 ("可以放", panel.tiles["release"]), ("照着自己放", panel.release), ("收起来", panel.shut), ("去看之前", panel.go_look), ("算了", panel.no))
        for name, button in steps:
            if button is not None:
                self.tap(button)
            with self.subTest(name):
                self.fits(name)

    def test_two_thousand(self):
        """两千只：读和分都不在界面线程，界面这边打开、换一类、滚一屏都要快。"""
        from src.ui.panels.p_box import KiboPaint
        self.keep(*(sight(n // 30 + 1, n % 30 + 1, species=(11, 12, 13, 21)[n % 4], level=1 + n % 90, grade=1 + n % 9, hobby=1 + n % 2) for n in range(2000)))
        panel, spent, painted = self.open((620, 700)), {}, []
        under = KiboPaint.under                                    # 每画一行叫一次。不能换 paint：框架会记着换上去的那个

        def cpu(name, call):
            began = time.process_time()
            call()
            spent[name] = time.process_time() - began
        self.assertEqual(2000, len(self.shown()))
        with patch.object(KiboPaint, "under", lambda *args: (painted.append(1), under(*args))):
            cpu("same", lambda: panel.sync())
            cpu("group", lambda: (panel.tiles["keep"].clicked.emit(), self.settle()))
            cpu("word", lambda: (panel.word.setText("石"), self.settle()))
            panel.word.clear()
            self.settle()
            painted.clear()
            cpu("roll", lambda: (panel.list.verticalScrollBar().setValue(20000), panel.list.viewport().grab()))
        self.assertTrue(5 < len(painted) < 60, len(painted))
        self.assertLess(spent["same"], .01, spent)
        self.assertLess(max(spent.values()), .25, spent)


class Places(Board):
    """家园分工。"""
    PANEL, SIZE = "HomeworkPanel", (360, 240)

    def shown(self):
        return [(one.title, one.on) for one in self.panel.list.rows.rows]

    def hit(self, row):
        self.panel.list.clicked.emit(self.panel.list.rows.index(row, 0))
        self.beat()

    def test_two_ways_side_by_side(self):
        self.live()
        panel = self.open((420, 560))
        self.says("3 座建筑，4 只奇波")
        self.assertEqual(["只改 1 处", "全按最好的摆"], [panel.few.name.text(), panel.most.name.text()])
        self.says("改 2 处")
        self.assertEqual([("砍树点（第 1 座）", True)], self.shown())
        self.tap(panel.most)
        self.assertEqual([("砍树点（第 1 座）", True), ("水晶台（第 2 座）", True)], self.shown())
        self.says("一天大约多出")
        self.fits("两套")

    def test_a_whole_row_shows_when_smallest(self):
        """最小的小窗里，至少露得出一整条：哪座、换谁、现在是谁。"""
        self.live()
        panel = self.open()
        for step in (None, lambda: self.hit(0), lambda: self.tap(panel.tick_all), lambda: self.tap(panel.hand)):
            if step is not None:
                step()
            with self.subTest(panel.view):
                self.assertGreaterEqual(panel.list.height(), 88)
                self.fits("最小")

    def test_leaving_one_out_plans_again_at_once(self):
        self.live()
        panel = self.open()
        self.tap(panel.most)
        self.hit(0)
        self.assertEqual([("砍树点（第 1 座）", False), ("水晶台（第 2 座）", True)], self.shown())
        self.says("改 1 处")
        self.assertEqual("照着自己摆（1 处）", panel.hand.text())
        self.hit(1)
        self.says("都勾掉了")
        self.assertFalse(panel.hand.isVisible())
        self.fits("都勾掉了")
        self.tap(panel.tick_all)
        self.assertEqual([True, True], [on for _title, on in self.shown()])

    def test_choices_survive_a_restart(self):
        self.live()
        panel = self.open()
        self.tap(panel.most)
        self.hit(0)
        panel.hide()
        self.open()
        self.assertEqual([("砍树点（第 1 座）", False), ("水晶台（第 2 座）", True)], self.shown())

    def test_follow_the_list_by_hand(self):
        self.live()
        panel = self.open((400, 420))
        self.tap(panel.hand)
        self.assertFalse(panel.few.isVisible(), "放在游戏旁边看的时候，只留单子")
        self.says("按 G 打开家园中枢")
        panel.resize(*self.SIZE)
        self.beat()
        self.silent("按 G 打开家园中枢")                       # 最小的时候地方全留给单子
        panel.resize(400, 420)
        self.beat()
        self.says("按 G 打开家园中枢")
        steps = len(self.shown())
        self.assertEqual("撤出中枢：毛团（砍树 10 分、木工 8 分）", self.shown()[0][0])
        self.hit(0)
        self.says(f"还剩 {steps - 1} 步")
        self.fits("照着自己摆")
        panel.hide()
        again = self.open()
        self.assertEqual("hand", again.view, "关了软件再开，单子还摊着")
        self.says(f"还剩 {steps - 1} 步")
        for row in range(1, steps):
            self.hit(row)
        self.says("都摆好了")
        self.tap(again.shut)
        self.assertEqual("", again.view)

    def test_keyboard_goes_in_and_comes_back(self):
        self.live()
        panel = self.open((420, 560))
        focus = lambda: self.top.window().focusWidget()
        for door, inside in ((panel.hand, panel.list), (panel.doubts, panel.shut)):
            with self.subTest(door.text()):
                self.tap(door)
                self.assertIs(inside, focus())
                self.tap(panel.shut)
                self.assertIs(door, focus())

    def test_seen_again_starts_a_new_list(self):
        self.live(ago=3600)
        panel = self.open()
        self.tap(panel.hand)
        self.hit(0)
        self.live()
        self.beat()
        self.beat()
        self.assertEqual(("", set()), (panel.view, panel.done))

    def test_already_the_best(self):
        self.live(seen_home(pets=HUB))
        panel = self.open()
        self.says("已经是最好的摆法了")
        self.assertFalse(panel.hand.isVisible() or panel.few.isVisible())
        self.fits("最好了")

    def test_nobody_to_send(self):
        self.live(seen_home(pets=[], buildings=[{"id": "砍树点（第 1 座）", "name": 2, "pets": None}]))
        self.open()
        self.says("没有能派的奇波")

    def test_one_way_only(self):
        """两套要改的一样多，就只摆一张，不让人选两个一样的。"""
        self.live(seen_home(pets=HUB + AWAY[:1]))
        panel = self.open()
        self.assertEqual((True, False), (panel.few.isVisible(), panel.most.isVisible()))
        self.says("这样就是最好的了")

    def test_what_is_not_known_is_said(self):
        from src.kibo.home.read import ELSEWHERE
        self.live(seen_home(pets=HUB + AWAY + [{"id": "中枢第 3 只", "species": "毛团", "labors": {"木工": 5}, "busy": ELSEWHERE}]), ["家园等级没有读到。"])
        panel = self.open()
        self.assertTrue(panel.doubts.isVisible(), "最小的时候也点得到")
        panel.resize(420, 560)
        self.beat()
        self.says("中枢里有 1 只没弄清在哪座干活")
        self.tap(panel.doubts)
        self.says("家园等级没有读到。")
        self.says("没和游戏核对")
        self.fits("没看清的")
        self.tap(panel.shut)
        self.assertEqual("", panel.view)

    def test_old_and_broken(self):
        self.live(ago=2 * 86400)
        self.open()
        self.says("2 天前看的")
        self.home.write_text("{", "utf-8")
        self.beat()
        self.beat()
        self.says("上次看到的家园对不上")
        self.assertTrue(self.panel.go_look.isVisible())
        self.fits("对不上")


class Letting(Board):
    """软件照单子整理仓库。用真的点头凭证，交给假作业。"""

    def setUp(self):
        super().setUp()
        from src.kibo import nod
        from src.kibo.petbox import hands
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))    # 假游戏用核对过的版本
        self.nod, self.hands = nod, hands
        self.enterContext(patch.object(nod, "_given", {}))
        self.enterContext(patch.object(hands, "PROVEN", True))
        self.keep(*(sight(1, slot, special=2) for slot in range(1, 4)), sight(1, 4), sight(1, 5, grade=1, species=21), sight(1, 6, locked=True))
        self.settings(Boxes.LOOSE)

    def sheet(self, op="lock"):
        panel = self.open()
        self.tap(getattr(panel, op))
        self.tap(panel.let)
        self.assertEqual(("do", op), (panel.view, panel.op))
        return panel

    def flip(self, row=0):
        view = self.panel.list
        view.clicked.emit(view.rows.index(row, 0))
        self.beat()

    def received(self):
        name, options = self.task.asked[-1]
        self.assertEqual("warehouse_do", name)
        plan, yes = self.nod.redeem(options["ticket"])
        self.assertEqual(plan.digest, yes.plan)
        return plan

    def finish_count(self):
        with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.beat()

    def test_untried_hands_stay_out_of_sight(self):
        """没在真游戏里试过的，1.1.0 不露出来：锁、放两张单子照样看得到，只是没有「让软件替你」。"""
        self.assertEqual((True, False), self.shipped, "锁试过了，派驻没有")
        self.p.LOCK_ON, self.hands.PROVEN = False, True
        panel = self.open()
        for button in (panel.lock, panel.release):
            self.tap(button)
            self.assertFalse(panel.let.isVisible())
            self.tap(panel.shut)

    def test_the_release_link_stays_away_until_the_last_sheet_is_proven(self):
        self.hands.PROVEN = False
        panel = self.open()
        self.tap(panel.release)
        self.assertFalse(panel.let.isVisible())
        panel._let()
        self.assertEqual("release", panel.view)
        self.tap(panel.shut)
        self.tap(panel.lock)
        self.assertTrue(panel.let.isVisible())
        self.assertEqual("试验：让软件替你锁", panel.let.text())
        self.tap(panel.shut)
        self.hands.PROVEN = True
        self.tap(panel.release)
        self.assertTrue(panel.let.isVisible())
        self.assertEqual("试验：让软件替你放", panel.let.text())

    def test_everything_starts_ticked_and_one_can_be_taken_out(self):
        panel = self.sheet()
        plan = panel.data.plans["lock"]
        self.assertEqual({item.pet for item in plan.items}, panel.wanted)
        self.says("勾着的 3 只，大约 2 分钟")
        self.assertFalse(panel.tick_all.isVisible())
        pet = panel.list.rows.rows[1].pet
        self.flip(1)
        self.says("勾着的 2 只，大约 1 分钟")
        self.says("锁这 2 只")
        self.tap(panel.tick_all)
        self.assertIn(pet, panel.wanted)
        self.flip(1)
        self.tap(panel.send)
        self.assertEqual(replace(plan, count=2, items=tuple(i for i in plan.items if i.pet != pet)), self.received())
        self.flip(1)
        self.assertNotIn(pet, panel.wanted, "交代下去的单子不能再改")

    def test_a_long_list_starts_with_a_short_batch(self):
        """127 只一口气锁要二十多分钟。先勾排在最前的几只，要多锁的点「全勾上」；放生的照旧全勾着。"""
        self.enterContext(patch.object(self.p, "LOCK_FEW", 2))
        panel = self.sheet()
        first = [item.pet for item in panel.data.plans["lock"].items]
        self.assertEqual(set(first[:2]), panel.wanted)
        self.says("锁这 2 只")
        self.tap(panel.tick_all)
        self.assertEqual(set(first), panel.wanted)

    def test_another_account_in_the_middle(self):
        """做到一半换了号，或者是别的一份界面交代的：单子已经不在了，怎么收场的在右下角说一声。照常做完的写在单子上，不再说。"""
        told, words = [], "现在开着的是另一个游戏号，这张清单不是它的，一只都没动。"
        self.enterContext(patch.object(self.p, "tell", lambda _owner, words, *_more: told.append(words)))
        panel = self.sheet()
        self.tap(panel.send)
        self.beat()
        panel.forget()
        self.beat()
        self.task.done(False, words)
        self.beat()
        self.assertEqual([words], told)
        self.tap(panel.lock)
        self.tap(panel.let)
        self.beat()
        self.tap(panel.send)
        self.beat()
        self.task.done(True, "锁好 3 只。")
        self.beat()
        self.says("锁好 3 只")
        self.assertEqual(1, len(told))

    def test_changing_your_mind_about_looking_again_keeps_the_result(self):
        """结果留到点「收起来」。点了「去游戏里看一遍」又算了，还在；真去看了才收。"""
        panel = self.sheet()
        self.tap(panel.send)
        self.task.done(True, "锁好 3 只。")
        self.beat()
        self.tap(panel.again)
        self.silent("锁好 3 只")
        self.tap(panel.no)
        self.says("锁好 3 只")
        self.assertEqual("do", panel.view)
        self.tap(panel.again)
        self.tap(panel.go)
        self.assertEqual(("warehouse_read", None), (self.task.asked[-1][0], panel.sent))

    def counting_down(self):
        self.devices.back = False
        panel = self.sheet("release")
        self.tap(panel.send)
        self.tap(panel.go)
        self.assertGreater(self.actions.counting(), 0)
        return panel

    def test_the_file_changed_but_not_read_again(self):
        """数秒时在别处标了「别动」，界面还没来得及重读，正好数完：不交代。"""
        from contextlib import closing
        panel = self.counting_down()
        with closing(self.p.store.Store(self.box)) as box:
            box.pin(next(iter(panel.wanted)))
        with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.assertEqual(([], "do"), (self.task.asked, panel.view))

    def test_still_reading_again(self):
        """数完的时候正在重读，手上还是旧的一张：不交代。"""
        panel = self.counting_down()
        with patch.object(panel.behind, "busy", True), patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.assertEqual(([], "do"), (self.task.asked, panel.view))

    def test_opening_the_sheet_reads_the_last_time_again(self):
        """别的一份交代的，仓库清单没变，只有「上一回」变了：摊开时重新读一遍。"""
        panel = self.open()
        self.box.with_name(self.hands.NOTES.name).write_text(json.dumps({"op": "lock", "at": "昨天", "rows": [{"state": self.hands.DONE}]}), "utf-8")
        self.tap(panel.lock)
        self.tap(panel.let)
        self.beat()
        self.says("昨天")

    def test_switching_accounts_stops_the_countdown(self):
        panel = self.counting_down()
        panel.forget()
        self.assertEqual(0, self.actions.counting())
        self.actions.when_ready(launch := lambda: None)                 # 别处正在数的，不归这里管
        panel.forget()
        self.assertIs(launch, self.actions._run.launch)
        self.actions.cancel_count()

    def test_ones_already_done_by_hand_are_not_offered(self):
        panel = self.open()
        self.tap(panel.lock)
        done = panel.list.rows.rows[0].pet
        self.flip()
        self.tap(panel.let)
        self.assertNotIn(done, [one.pet for one in panel.list.rows.rows])
        self.flip()
        self.tap(panel.tick_all)
        self.assertEqual(set(panel.data.sheets["lock"]) - {done}, panel.wanted)

    def test_nothing_ticked_cannot_start(self):
        panel = self.sheet()
        for i in range(3):
            self.flip(i)
        self.says("一只都没勾")
        self.assertFalse(panel.send.isEnabled())
        panel._send()
        self.assertEqual(([], None), (self.task.asked, panel.agreed))

    def test_locking_goes_straight_on_once_the_risk_is_ticked(self):
        panel = self.sheet()
        self.tap(panel.send)
        self.assertIs(panel.sent, self.task.errand)
        self.assertEqual(panel.data.plans["lock"], self.received())

    def test_without_the_risk_it_asks_first(self):
        self.task.config[RISK] = False
        panel = self.sheet()
        self.tap(panel.send)
        self.says("软件打开奇波小屋")
        self.assertFalse(panel.each_line.isVisible())
        self.assertFalse(panel.go.isEnabled())
        self.assertEqual([], self.task.asked)
        self.tick(panel.agree)
        self.tap(panel.go)
        self.assertEqual("lock", self.received().op)

    def test_releasing_always_asks_again(self):
        panel = self.sheet("release")
        for batch in range(2):
            self.tap(panel.send)
            self.assertEqual(batch, len(self.task.asked))
            self.assertEqual("nod", panel.view)
            self.says("放掉就找不回来")
            self.says("知道了，放掉这 2 只")
            self.tap(panel.go)
            self.assertEqual("release", self.received().op)
            self.task.done(text="放掉 2 只。")
            self.beat()
            if not batch:
                self.tap(panel.shut)
                self.tap(panel.release)
                self.tap(panel.let)

    def test_the_ticket_is_made_only_by_the_last_click(self):
        with patch.object(self.nod, "agree", wraps=self.nod.agree) as agree:
            panel = self.sheet("release")
            self.flip()
            self.flip()
            self.tap(panel.send)
            agree.assert_not_called()
            self.tap(panel.no)
            self.assertEqual("do", panel.view)
            self.flip()
            self.tap(panel.send)
            self.says("知道了，放掉这 1 只")
            agree.assert_not_called()
            self.tap(panel.go)
            agree.assert_called_once_with(panel.agreed)
            self.assertEqual(1, self.received().count)

    def test_a_refused_errand_gives_the_ticket_back(self):
        panel = self.sheet()
        with patch.object(self.task, "run_errand", return_value="busy") as run, patch.object(self.nod, "withdraw", wraps=self.nod.withdraw) as withdraw:
            self.tap(panel.send)
            ticket = run.call_args.kwargs["ticket"]
            withdraw.assert_called_once_with(ticket)
            with self.assertRaises(self.nod.Refused):
                self.nod.redeem(ticket)
        self.says("有别的事正在做")
        self.assertIsNone(panel.sent)

    def test_a_double_press_never_starts_a_release(self):
        panel = self.sheet("release")
        with patch.object(self.actions, "FLIP_S", 60):
            panel._send()
            self.assertEqual("do", panel.view)
        self.tap(panel.send)
        with patch.object(self.actions, "FLIP_S", 60):
            panel._go()
            self.assertEqual(("nod", []), (panel.view, self.task.asked))

    def test_a_refused_ticket_says_why(self):
        panel = self.sheet()
        with patch.object(self.nod, "agree", side_effect=self.nod.Refused("这张清单不能用。")):
            self.tap(panel.send)
        self.says("这张清单不能用。")
        self.assertEqual([], self.task.asked)

    def test_a_list_that_changed_while_counting_does_not_start(self):
        self.devices.back = False
        panel = self.sheet()
        self.says("这期间别碰鼠标键盘")
        with patch.object(self.nod, "agree", wraps=self.nod.agree) as agree:
            self.tap(panel.send)
            self.says("秒后开始")
            panel.load()                       # 编号一样，出单子的时间变了
            self.beat()
            self.finish_count()
            agree.assert_not_called()
        self.assertEqual(("do", []), (panel.view, self.task.asked))
        self.says("单子刚刚变了")

    def test_the_last_check_before_the_ticket(self):
        self.devices.back = False
        panel = self.sheet("release")
        with patch.object(self.nod, "agree", wraps=self.nod.agree) as agree:
            self.tap(panel.send)
            self.tap(panel.go)
            self.assertGreater(self.actions.counting(), 0)
            self.hands.PROVEN = False
            self.finish_count()
            agree.assert_not_called()
            self.assertEqual([], self.task.asked)

    def test_no_ticket_if_the_risk_or_the_desk_changes(self):
        self.devices.back = False
        panel = self.sheet()
        with patch.object(self.nod, "agree", wraps=self.nod.agree) as agree:
            self.tap(panel.send)
            self.task.config[RISK] = False
            self.finish_count()
            self.task.config[RISK] = True
            self.beat()
            self.tap(panel.send)
            self.devices.hwnd_window.exists = False
            self.finish_count()
            agree.assert_not_called()
        self.says("要你先打开游戏")

    def test_the_previous_batch_and_unseen_fields_are_visible(self):
        self.keep(*(sight(1, i, only=set(PLAIN) - {"hobby"}) for i in range(1, 3)))
        past = {"op": "lock", "at": "昨天", "rows": [{"state": self.hands.DONE}]}
        self.box.with_name(self.hands.NOTES.name).write_text(json.dumps(past), "utf-8")
        panel = self.sheet("release")
        self.says("昨天 那一回，锁好 1 只。")
        one = panel.list.rows.rows[0]
        self.assertIn("爱好", panel.paint.under_words(one))
        self.assertIn("要放", panel.said(one))
        self.flip()
        self.assertIn("不放", panel.said(one))

    def test_a_pet_marked_leave_alone_drops_out(self):
        panel = self.sheet("release")
        pet, other = panel.data.sheets["release"]
        for pid in (pet, other):
            with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
                book.pin(pid)
            panel.load()
            self.beat()
            self.assertNotIn(pid, panel.wanted)
            if pid == pet:
                self.assertEqual({other}, panel.wanted)
                self.says("放掉这 1 只")
        self.assertEqual("", panel.view)

    def test_the_outcome_stays_until_put_away(self):
        panel = self.sheet("release")
        self.tap(panel.send)
        self.tap(panel.go)
        self.task.done(text="放掉 2 只。")
        self.keep(sight(1, 1, locked=True), total=3)
        self.beat()
        self.assertFalse(panel.data.sheets["release"])
        self.says("做完了")
        self.says("放掉 2 只。")
        self.assertFalse(panel.list.isVisible())
        self.assertTrue(panel.again.isVisible())
        self.tap(panel.shut)
        self.assertEqual(("", None), (panel.view, panel.sent))

    def test_what_was_not_done_is_listed_with_the_reason(self):
        panel = self.sheet()
        self.tap(panel.send)
        missing = ("第 1 间第 1 格：名字不对", "第 1 间第 3 格：锁没看清")
        self.task.errand.report = self.task.kinds.Report(False, "锁好 1 只。", missing=missing)
        self.beat()
        self.says("没做完")
        self.says("锁好 1 只。")
        self.assertEqual("\n".join(missing), panel.told.text())
        self.assertTrue(panel.told.isVisible())

    def test_a_long_report_leaves_room_to_close(self):
        panel = self.sheet()
        self.tap(panel.send)
        missing = tuple(f"第 1 间第 {n} 格：名字和清单上不一样" for n in range(1, 21))
        report = self.task.kinds.Report(False, "一只都没锁。" + "。".join(missing), missing=missing)
        self.task.errand.report = report
        self.beat()
        self.fits("很长的回话")
        self.assertEqual(report.text, panel.sub.text())
        self.assertGreater(panel.area.verticalScrollBar().maximum(), 0)
        self.tap(panel.shut)
        self.tap(panel.lock)
        self.says("还剩 3 只")

    def test_stop_while_working(self):
        self.executor.onetime_tasks.append(self.task)
        panel = self.sheet()
        panel.pressed.connect(self.actions.press)
        panel.send.setFocus()
        self.tap(panel.send)
        self.assertIs(self.top.focusWidget(), panel.stop)
        self.task.errand.said = "第 2 只，共 3 只"
        self.beat()
        self.says("正在照单子锁。第 2 只，共 3 只")
        self.tap(panel.stop)
        self.assertTrue(self.task.errand.halt)
        self.says("正在停下")
        self.assertFalse(panel.stop.isEnabled())

    def test_switching_accounts_puts_it_away(self):
        self.devices.back = False
        panel = self.sheet()
        self.tap(panel.send)
        self.assertGreater(self.actions.counting(), 0)
        panel.forget()
        self.finish_count()
        self.assertEqual(("", set(), None, None), (panel.op, panel.wanted, panel.agreed, panel.sent))
        self.assertEqual([], self.task.asked)

    def test_ticks_by_hand_are_untouched(self):
        panel = self.open()
        self.tap(panel.lock)
        self.flip()
        path = self.box.with_name("by_hand.json")
        before = path.read_bytes()
        self.tap(panel.let)
        self.flip()
        self.flip(1)
        self.tap(panel.tick_all)
        self.assertEqual(before, path.read_bytes())

    def test_the_buttons_fit_the_smallest_window(self):
        self.task.config[RISK] = False
        panel = self.sheet("release")
        self.assertEqual((480, 330), panel.size().toTuple())
        self.flip()
        self.fits("挑")
        self.tap(panel.send)
        self.fits("再问一遍")
        self.tick(panel.agree)
        self.tap(panel.go)
        self.fits("正在做")
        self.task.done(text="放掉 1 只。")
        self.beat()
        self.fits("做完")
        self.tap(panel.again)
        self.assertTrue(panel.each_line.isVisible())
        self.says("开始看")

    def test_keyboard_and_reader(self):
        from PySide6.QtCore import Qt
        from tests.test_home_panels import space
        panel = self.sheet()
        self.assertIs(panel.list, self.top.focusWidget())
        index = panel.list.rows.index(0, 0)
        self.assertEqual(index, panel.list.currentIndex())
        self.assertIn("要锁", index.data(Qt.ItemDataRole.AccessibleTextRole))
        space(panel.list)
        self.beat()
        self.assertIn("不锁", index.data(Qt.ItemDataRole.AccessibleTextRole))


class Sending(Board):
    """让软件照单子派：先摊开单子，点了头才动；做的时候停得下来，做完说清每一处怎么样了，能换回去。"""
    PANEL, SIZE = "HomeworkPanel", (420, 560)

    def setUp(self):
        super().setUp()
        from src.kibo import consent
        from src.kibo.home import dispatch
        self.consent, self.dispatch = consent, dispatch
        self.live(seen_home(workers=4, pets=MIXED))
        consent.agree(*self.actions.SENDING)

    def test_untried_hands_stay_out_of_sight(self):
        self.p.SEND_ON = False
        self.assertFalse(self.open().trial.isVisible())

    def shown(self):
        return [(one.mark, one.title) for one in self.panel.list.rows.rows]

    def lines(self, row):
        return [words for words, _face, _ink in self.panel.list.rows.rows[row].lines]

    def sheet(self, size=None):
        """摊开那一张。"""
        panel = self.open(size)
        self.tap(panel.trial)
        return panel

    def off(self):
        """点了「照这个派」，作业收下了。返回凭证换回来的那一张。"""
        self.tap(self.panel.send)
        (name, options), = self.task.asked
        self.assertEqual("home_dispatch", name)
        return self.dispatch.redeem(options["ticket"])

    def test_the_same_nod_everywhere(self):
        self.assertEqual(self.dispatch.FIRST, self.actions.SENDING)
        self.assertEqual("home_dispatch", self.p.SEND)
        self.assertEqual(self.dispatch.MOVES, self.p.HomeworkPanel.PATH.with_name(self.dispatch.MOVES.name), "账本要读得到作业写的那一份")
        self.assertEqual(("ticket",), self.task.kinds.KINDS[self.p.SEND].options)

    def test_the_list_comes_before_anything_moves(self):
        panel = self.open()
        self.silent("还没在真游戏里试过")
        self.assertFalse(panel.send.isVisible(), "平时收着")
        self.tap(panel.trial)
        self.says("试验：还没在真游戏里试过")
        self.says("软件换 2 处，大约 3 分钟。")
        self.silent("要你自己来")
        self.assertEqual([("1", "木工房（第 3 座）"), ("2", "砍树点（第 1 座）")], self.shown())
        self.assertEqual("照这个派", panel.send.text())
        self.assertIs(self.top.window().focusWidget(), panel.no, "回车不会误点")
        panel.list.clicked.emit(panel.list.rows.index(0, 0))
        self.beat()
        self.assertEqual(("send", set(), []), (panel.view, panel.skip, self.task.asked), "这一张只看，点了什么都不变")
        self.fits("单子")
        self.tap(panel.no)
        self.assertEqual("", panel.view)
        self.assertIs(self.top.window().focusWidget(), panel.trial)

    def test_what_is_left_to_him_says_why(self):
        panel = self.open()
        self.tap(panel.most)
        self.tap(panel.trial)
        self.assertEqual([("1", "木工房（第 3 座）"), ("2", "砍树点（第 1 座）"), ("", "水晶台（第 2 座）")], self.shown())
        self.says("软件换 2 处，大约 3 分钟。另外 1 处要你自己来。")
        self.assertEqual("这一处要你自己来", self.lines(2)[0])
        self.assertIn("第 1 处。木工房（第 3 座）。派 毛团", panel.list.rows.said(panel.list.rows.rows[0]))
        self.assertTrue(panel.list.rows.said(panel.list.rows.rows[2]).startswith("水晶台（第 2 座）。这一处要你自己来。"))

    def test_nothing_it_can_do_gives_no_button(self):
        self.live()
        panel = self.sheet()
        self.says("这一份里没有软件能替你换的")
        self.assertFalse(panel.send.isVisible())
        self.assertEqual(["这一处要你自己来"], [self.lines(row)[0] for row in range(len(self.shown()))])
        self.fits("都要自己来")

    def test_exactly_that_list_and_only_once(self):
        """点的是眼前这一张，凭证换回来的也得是它，而且只能用一次。"""
        panel = self.sheet()
        card = panel.data.ways["small"].card
        self.assertEqual(card, self.off())
        with self.assertRaises(self.dispatch.Refused):
            self.dispatch.redeem(self.task.asked[0][1]["ticket"])

    def test_the_first_time_asks_once_more(self):
        self.consent.withdraw(*self.actions.SENDING)
        panel = self.sheet()
        self.tap(panel.send)
        self.assertEqual(("nod", []), (panel.view, self.task.asked), "第一次先说清楚，还没动")
        for words in ("点「精确派驻」", "只点「取消」", "大约 3 分钟", "在后台做，你可以接着用电脑", "原来没人的，要你自己撤下来"):
            self.says(words)
        self.silent("封你的号")
        self.assertIs(self.top.window().focusWidget(), panel.no)
        self.fits("第一次")
        self.tap(panel.no)
        self.assertEqual(("send", False), (panel.view, self.consent.given(*self.actions.SENDING)), "算了就回到单子上")
        self.tap(panel.send)
        self.tap(panel.go)
        self.assertEqual((True, 1, "send"), (self.consent.given(*self.actions.SENDING), len(self.task.asked), panel.view))
        self.task.done(rows=went(panel.agreed, self.home.with_name("别处") / "now.json", self.dispatch.DONE, self.dispatch.DONE))
        self.beat()
        self.tap(panel.shut)
        self.tap(panel.trial)
        self.tap(panel.send)
        self.assertEqual(2, len(self.task.asked), "以后点「照这个派」就去")

    def test_the_risk_is_his_own_tick(self):
        self.task.config[RISK] = False
        panel = self.sheet()
        self.tap(panel.send)
        self.assertEqual("nod", panel.view)
        self.says("这个风险要你自己承担")
        self.assertFalse(panel.go.isEnabled())
        self.assertIs(False, self.task.config[RISK], "软件不替人打勾")
        self.fits("没打勾")
        self.tick(panel.agree)
        self.tap(panel.go)
        self.assertEqual((True, 1), (self.task.config[RISK], len(self.task.asked)))

    def test_a_yes_that_was_not_kept(self):
        """硬盘满了，同意没存下来：不能当他同意过。"""
        self.consent.withdraw(*self.actions.SENDING)
        panel = self.sheet()
        self.tap(panel.send)
        with patch.object(self.consent, "agree", return_value=False):
            self.tap(panel.go)
        self.assertEqual(("nod", []), (panel.view, self.task.asked))
        self.says("没存下来")

    def test_a_double_press_does_not_set_off(self):
        """「试验」那一行和「照这个派」都在最下面：双击的第二下不能把没看过的单子点过去。"""
        panel = self.open()
        with patch.object(self.actions, "FLIP_S", .8):
            self.tap(panel.trial)
            self.tap(panel.send)
            self.assertEqual(("send", []), (panel.view, self.task.asked))
            later = time.monotonic() + 1
            with patch.object(self.actions, "_now", lambda: later):
                self.tap(panel.send)
        self.assertEqual(1, len(self.task.asked))

    def test_says_where_it_is_and_stops(self):
        from PySide6.QtWidgets import QPushButton
        QPushButton("拿出去", self.top).show()                              # 真的那块外面有标题栏，按钮收起来时键盘会跳到它上面
        panel = self.sheet()
        panel.send.setFocus()
        self.off()
        self.says("马上就开始")
        self.assertIs(self.top.window().focusWidget(), panel.stop, "按钮收起来了，键盘落在「停止」上")
        self.task.errand.said = "第 2 处，共 2 处：选中毛团"
        self.beat()
        self.says("正在照单子派。第 2 处，共 2 处：选中毛团")
        self.assertEqual([("1", "木工房（第 3 座）"), ("2", "砍树点（第 1 座）")], self.shown(), "单子还摊着，对得上是哪一处")
        self.assertFalse([button.text() for button in (panel.send, panel.no, panel.undo, panel.shut, panel.trial) if button.isVisible()], "做的时候只有「停止」")
        self.fits("正在派")
        self.tap(panel.stop)
        self.assertEqual([("stop_all", "stop")], [(press.do, press.tone) for press in self.asked])

    def test_says_how_each_one_went(self):
        """做完：换好了几处，哪一处没换、为什么。单子等他收起来，家园照换过以后的样子重排。"""
        panel = self.sheet()
        card = self.off()
        rows = went(card, self.home, self.dispatch.DONE, self.dispatch.KEPT)
        buildings = [dict(one, pets="中枢第 4 只") if "木工房" in one["id"] else one for one in seen_home()["buildings"]]
        saved = json.loads(self.home.read_text("utf-8"))
        self.home.write_text(json.dumps(saved | {"home": saved["home"] | {"buildings": buildings}}, ensure_ascii=False), "utf-8")
        self.task.done(rows=rows, text="已经换好 1 处。「砍树点（第 1 座）」没换：它在编队里，软件点了「取消」。")
        self.beat()
        self.beat()
        self.says("做完了")
        self.says("已经换好 1 处。有 1 处没换，下面写着为什么。")
        self.assertEqual([("ok", "木工房（第 3 座）"), ("2", "砍树点（第 1 座）")], self.shown())
        self.assertEqual(("换好了", "没换：它在编队里，软件点了「取消」"), (self.lines(0)[-1], self.lines(1)[-1]))
        self.assertIs(self.top.window().focusWidget(), panel.shut)
        self.fits("做完了")
        self.tap(panel.shut)
        self.assertEqual(([(None, "砍树点（第 1 座）")], ""), (self.shown(), panel.view), "换好的不再劝一遍")

    def test_stopped_halfway_keeps_the_whole_story(self):
        """叫停、出错的，作业交回来的只有一段话：照原话写，不编每一处怎么样了。"""
        panel = self.sheet()
        self.off()
        self.task.done(False, "已经停下了。已经换好 1 处。「砍树点（第 1 座）」点过「精确派驻」，没看到成没成，请你去看一眼。")
        self.beat()
        self.says("没做完")
        self.says("没看到成没成，请你去看一眼")
        self.assertEqual([], self.shown())
        self.silent("上次没看完")
        self.fits("叫停")
        self.tap(panel.shut)
        self.silent("上次没看完")

    def test_stopped_by_what_it_saw(self):
        """自己停下的，那段话和每一处怎么样了都有。"""
        panel = self.sheet()
        card = self.off()
        self.task.done(False, "「砍树点（第 1 座）」上现在没人，家园里换过人了，没有再动。已经换好 1 处。还有 1 处没轮到。", went(card, self.home, self.dispatch.DONE, self.dispatch.WAIT))
        self.beat()
        self.says("家园里换过人了")
        self.assertEqual(("换好了", "没动"), (self.lines(0)[-1], self.lines(1)[-1]))
        self.fits("自己停下")
        self.assertEqual((True, "换回去"), (panel.undo.isVisible(), panel.undo.text()))

    def test_puts_the_last_time_back(self):
        """软件重开过也换得回去：先看是哪几处，照样要点头。"""
        went(self.p.arrange(self.home, self.root).ways["small"].card, self.home, self.dispatch.KEPT, self.dispatch.DONE)
        panel = self.sheet()
        self.says("那一回，已经换好 1 处")
        self.assertEqual("把上一回的换回去", panel.undo.text())
        self.tap(panel.undo)
        self.says("把上一回换的换回去")
        self.says("那一回，已经换好 1 处")                                  # 换的是哪一回，点头以前看得见
        self.silent("还没在真游戏里试过")                                   # 换过一回的，再这么说就不对了
        self.says("真游戏里还没怎么试过")
        self.assertEqual([("1", "砍树点（第 1 座）")], self.shown())
        self.assertEqual(["换成 毛团（砍树 10 分），在中枢第 1 只", "现在是 毛团（砍树 50 分）"], self.lines(0))
        self.assertEqual("照这个换回去", panel.send.text())
        self.assertFalse(panel.undo.isVisible())
        self.fits("换回去")
        self.assertEqual(panel.data.back, self.off())
        self.task.errand.said = "点开「砍树点（第 1 座）」"
        self.beat()
        self.says("正在换回去。点开「砍树点（第 1 座）」")
        self.task.done(rows=went(panel.agreed, self.home, self.dispatch.DONE))
        self.beat()
        self.assertFalse(panel.undo.isVisible())
        self.tap(panel.shut)
        for reopened in (False, True):                                      # 软件重开过也一样
            panel = self.open() if reopened else panel
            self.tap(panel.trial)
            self.assertFalse(panel.undo.isVisible(), "上一回就是「换回去」，再换一次等于又派一遍")
        self.tap(panel.send)
        self.task.done(rows=went(panel.agreed, self.home, self.dispatch.DONE, self.dispatch.DONE))
        self.beat()
        self.assertTrue(panel.undo.isVisible(), "又派过一回，就又能换回去")

    def test_nothing_was_changed_this_time(self):
        """这一回一处都没点就停了，账本上还是更早那一回：不能摆一个「换回去」，点下去退掉的是他想留着的。"""
        went(self.p.arrange(self.home, self.root).ways["small"].card, self.home, self.dispatch.KEPT, self.dispatch.DONE)
        panel = self.sheet()
        self.off()
        self.task.done(False, "已经停下了。一处都没换。")
        self.beat()
        self.says("一处都没换")
        self.assertFalse(panel.undo.isVisible())
        self.tap(panel.shut)
        self.tap(panel.trial)
        self.assertTrue(panel.undo.isVisible(), "回到单子上，写着是哪一回，照样能换回去")

    def test_puts_this_time_back_from_the_result(self):
        panel = self.sheet()
        self.task.done(rows=went(self.off(), self.home, self.dispatch.KEPT, self.dispatch.DONE))
        self.beat()
        self.beat()
        self.assertEqual("换回去", panel.undo.text())
        self.tap(panel.undo)
        self.tap(panel.send)
        self.assertEqual(panel.data.back, self.dispatch.redeem(self.task.asked[1][1]["ticket"]))

    def test_the_other_copy_did_it(self):
        """这一块摆在两页上，是另一页那一份派的，只有一处点过、没看到成没成：家园文件没变，这一份摊开的时候也得知道。"""
        panel = self.open()
        went(panel.data.ways["small"].card, self.home, self.dispatch.HOT, self.dispatch.WAIT)
        self.beat()
        self.assertEqual("", panel.data.past)
        self.tap(panel.trial)
        self.says("点过「精确派驻」，没看到成没成，请你去看一眼")
        self.assertTrue(panel.undo.isVisible())

    def test_put_back_only_by_hand(self):
        """换上去的那一处原来没人：软件不撤人，写清要他自己来，不给按钮。"""
        went(self.p.arrange(self.home, self.root).ways["small"].card, self.home, self.dispatch.DONE, self.dispatch.WAIT)
        panel = self.sheet()
        self.tap(panel.undo)
        self.assertIn("要你自己撤下毛团", self.lines(0)[1])
        self.assertFalse(panel.send.isVisible())
        self.silent("还没在真游戏里试过")                                   # 没有要它动手的

    def test_not_taken_gives_the_ticket_back(self):
        """刚好有别的事先开始了：说清楚，凭证收回来，不留着让它以后突然动。"""
        panel, kept = self.sheet(), []
        with patch.object(self.task, "run_errand", lambda name, ticket: (kept.append(ticket), "busy")[1]):
            self.tap(panel.send)
        self.says("有别的事正在做")
        self.assertEqual("send", panel.view)
        with self.assertRaises(self.dispatch.Refused):
            self.dispatch.redeem(kept[0])

    def test_waits_for_the_new_list(self):
        """刚勾掉一处就摊开单子，重排的又正好卡住：眼前还是旧的那一张，先不给点，换成新的再说。"""
        panel, go, real = self.open(), threading.Event(), self.p.again
        with patch.object(self.p, "again", lambda *args: (go.wait(5), real(*args))[1]):
            panel._skip({"木工房（第 3 座）"})
            panel.trial.clicked.emit()
            panel.sync()
            self.assertFalse(panel.send.isEnabled())
            go.set()
            self.beat()
        self.assertEqual([("1", "砍树点（第 1 座）")], self.shown())
        self.assertEqual(["砍树点（第 1 座）"], [move.building for move in self.off().moves])

    def test_a_changed_list_is_a_new_one(self):
        """单子摊着的时候换了内容：刚换的 0.8 秒里点了不算，那一下是冲着旧的去的。"""
        panel, now = self.sheet(), [time.monotonic() + 10]
        with patch.object(self.actions, "FLIP_S", .8), patch.object(self.actions, "_now", lambda: now[0]):
            panel._skip({"木工房（第 3 座）"})
            self.beat()
            self.tap(panel.send)
            self.assertEqual([], self.task.asked)
            now[0] += 1
            self.tap(panel.send)
        self.assertEqual(1, len(self.task.asked))

    def test_what_happened_stays_until_he_puts_it_away(self):
        """派完了人不在，外面的 AI 又看了一遍家园：写着哪处没换、为什么的那一张还在。"""
        panel = self.sheet()
        self.task.done(rows=went(self.off(), self.home, self.dispatch.DONE, self.dispatch.KEPT))
        self.beat()
        self.live(seen_home(workers=4, pets=MIXED), ago=-30)
        self.beat()
        self.beat()
        self.assertEqual(self.panel.data.at, panel.at)
        self.assertEqual(("send", "没换：它在编队里，软件点了「取消」"), (panel.view, self.lines(1)[-1]))
        self.tap(panel.shut)

    def test_another_account_in_the_middle(self):
        """开着的是另一个号，单子跟着收起来了：作业怎么收场的，右下角说一声，别处都没写。"""
        told = []
        self.enterContext(patch.object(self.p, "tell", lambda _owner, words, *_more: told.append(words)))
        panel = self.sheet()
        self.off()
        panel.forget()
        self.beat()
        self.silent("正在照单子派")
        self.says("正在照清单派驻家园")
        self.task.done(False, "现在开着的是另一个游戏号，这张清单不是它的，一处都没换。请重新看一遍家园。")
        self.beat()
        self.assertEqual(["现在开着的是另一个游戏号，这张清单不是它的，一处都没换。请重新看一遍家园。"], told)
        self.tap(panel.trial)
        self.off_again(panel)
        self.assertEqual(1, len(told), "照常做完的，单子上写着，不用再说")

    def test_switching_accounts_stops_the_countdown(self):
        self.devices.back = False
        panel = self.sheet()
        self.tap(panel.send)
        if panel.view == "nod":
            self.tap(panel.go)
        self.assertGreater(self.actions.counting(), 0)
        panel.forget()
        self.assertEqual(0, self.actions.counting())

    def off_again(self, panel):
        self.tap(panel.send)
        self.task.done(rows=went(panel.agreed, self.home, self.dispatch.DONE, self.dispatch.DONE))
        self.beat()
        self.says("做完了")

    def test_one_thing_at_a_time(self):
        panel = self.sheet()
        self.route.enabled = True
        self.beat()
        self.assertFalse(panel.send.isEnabled())
        self.assertIs(panel.no, self.top.window().focusWidget(), "重画一遍，键盘不能从「算了」上跑掉")
        self.says("软件正忙着，停下以后再来。")
        self.fits("正忙着")

    def test_the_keyboard_never_leaves_this_block(self):
        """数数、开始、叫停、停好，按钮一个个变灰、收起来：键盘一直在这一块里，落着的那个按一下也不会惹事。"""
        from PySide6.QtWidgets import QPushButton
        QPushButton("拿出去", self.top).show()
        self.devices.back = False
        panel, focus = self.sheet(), lambda: self.top.window().focusWidget()
        panel.send.setFocus()
        self.tap(panel.send)
        self.assertIs(panel.no, focus(), "数着的时候，落在「算了」上")
        with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.beat()
        self.assertIs(panel.stop, focus())
        self.task.errand.halt = True
        self.beat()
        self.assertIs(panel, focus(), "正在停下，没有能按的了")
        self.task.done(False, "已经停下了。")
        self.beat()
        self.assertIs(panel.shut, focus())

    def test_on_my_own_desktop_counts_down_first(self):
        self.devices.back = False
        panel = self.sheet()
        self.says("软件换 2 处，大约 3 分钟，这期间别碰鼠标键盘。")          # 第二回起没有那张说明了，这里每回都要写
        self.tap(panel.send)
        self.says("秒后开始")
        self.assertEqual([], self.task.asked)
        self.assertFalse(panel.send.isEnabled())
        self.fits("数着")
        self.tap(panel.no)
        self.assertEqual((0, "", []), (self.actions.counting(), panel.view, self.task.asked))
        self.tap(panel.trial)
        self.tap(panel.send)
        with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.assertEqual(1, len(self.task.asked))
        self.devices.hwnd_window.exists = False
        self.task.done(False, "已经停下了。")
        self.beat()
        self.tap(panel.shut)
        self.tap(panel.trial)
        self.says("要你先打开游戏")
        self.assertFalse(panel.send.isEnabled())

    def test_another_account_while_counting(self):
        """数数的时候换了游戏号：那一张是上一个号的，数完了什么都不做。"""
        self.devices.back = False
        panel = self.sheet()
        self.tap(panel.send)
        panel.forget()
        with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
            self.actions._tick()
        self.beat()
        self.assertEqual(([], ""), (self.task.asked, panel.view))

    def test_changed_his_mind_while_counting(self):
        """数数的时候收回了「家园派驻」，或者又看过一遍家园：数完了什么都不做。"""
        self.devices.back = False
        for change in (lambda: self.consent.withdraw(*self.actions.SENDING), lambda: self.live(seen_home(workers=4, pets=MIXED))):
            self.consent.agree(*self.actions.SENDING)
            self.live(seen_home(workers=4, pets=MIXED), ago=3600)
            panel = self.sheet()
            self.tap(panel.send)
            self.assertGreater(self.actions.counting(), 0)
            change()
            self.beat()
            self.beat()
            with patch.object(self.actions, "_now", lambda: time.monotonic() + 6):
                self.actions._tick()
            self.beat()
            self.assertEqual(([], 0), (self.task.asked, self.actions.counting()))
            panel.hide()

    def test_seen_again_puts_the_old_list_away(self):
        self.live(seen_home(workers=4, pets=MIXED), ago=3600)
        panel = self.sheet()
        self.live(seen_home(workers=4, pets=MIXED))
        self.beat()
        self.beat()
        self.assertEqual("", panel.view)

    def test_steps_ticked_by_hand_start_over_when_the_software_moved_some(self):
        """换过几处以后，「照着自己摆」是另一张单子：以前勾的「做好了」不能落在新的一步上。"""
        panel = self.open()
        self.tap(panel.hand)
        panel.list.clicked.emit(panel.list.rows.index(0, 0))
        self.beat()
        self.assertEqual(1, len(panel.done))
        saved = json.loads(self.home.read_text("utf-8"))
        self.home.write_text(json.dumps(saved | {"missing": ["家园等级没有读到。"]}, ensure_ascii=False), "utf-8")
        self.beat()
        self.beat()
        self.assertEqual(set(), panel.done)

    def test_everything_fits_when_narrowest(self):
        """最窄最矮的小窗：单子露得出一整条，「试验」和「照这个派」都在。"""
        self.consent.withdraw(*self.actions.SENDING)
        self.task.config[RISK] = False
        went(self.p.arrange(self.home, self.root).ways["small"].card, self.home, self.dispatch.KEPT, self.dispatch.DONE)
        panel = self.open((360, 240))
        self.assertTrue(panel.doubts.isVisible(), "收掉「试验」那一行就放得下了，别的不跟着收")
        panel.turn("send")
        self.beat()
        for step in (None, lambda: self.tap(panel.send), lambda: self.tick(panel.agree), lambda: self.tap(panel.go),
                     lambda: self.task.done(rows=went(panel.agreed, self.home, self.dispatch.DONE, self.dispatch.KEPT))):
            if step is not None:
                step()
                self.beat()
            with self.subTest(view=panel.view, sent=panel.sent is not None):
                self.fits("最窄")
                if panel.view == "send":
                    self.assertGreaterEqual(panel.list.height(), 88)
        self.assertTrue(panel.shut.isVisible())


class InTheHub(Board):
    """家园分工，现在用的那一块：只换家园中枢里的，一条一条写着撤谁、换谁、为什么。"""
    PANEL, SIZE = "CrewPanel", (420, 560)

    def setUp(self):
        from src.kibo.petbox import plan
        self.home_first = plan.home_first              # super() 里把它换成「换好了」，这里留一份真的
        super().setUp()
        from src.kibo import consent
        from src.kibo.home import crew, dispatch
        self.crew, self.dispatch, self.home = crew, dispatch, self.home.with_name("crew.json")
        self.see()
        consent.agree(*self.actions.SENDING)

    def see(self, new=(70, 60)):
        seen_hub(self.home, new)

    def shown(self):
        return [(one.on, one.title) for one in self.panel.list.rows.rows]

    def test_the_files_are_its_own(self):
        from src.kibo.channel import work
        from src.ui.panels import registry
        self.assertEqual(work.CREW_FILE, self.p.CrewPanel.PATH)
        self.assertEqual(self.crew.MOVES, self.p.CrewPanel.PATH.with_name(self.crew.MOVES.name))
        self.assertIn(self.p.CrewPanel, [getattr(spec, "make", None) for part in registry.BOX for spec in (part if isinstance(part, (tuple, list)) else (part,))])
        self.assertEqual((("whole",), ("ticket",)), (work.KINDS["home_crew"].options, work.KINDS["home_swap"].options))

    def test_the_list_says_why_and_can_be_crossed_out(self):
        panel = self.open()
        self.assertEqual([(True, "砍树：撤下毛团，换上毛团")] * 2, self.shown())
        self.assertIn("换上的 70 分，没有天赋；撤下的 10 分", panel.list.rows.rows[0].lines[0][0])
        self.fits("平时")
        panel.list.pressed_row.emit(panel.list.rows.rows[0])
        self.beat()
        self.assertEqual([True, False], sorted((on for on, _title in self.shown()), reverse=True))
        self.assertEqual(1, len(panel.data.ways["small"].card.moves))
        self.tap(panel.tick_all)
        self.assertEqual([(True, "砍树：撤下毛团，换上毛团")] * 2, self.shown())
        self.see(new=())
        self.beat()
        self.says("不用换")

    def test_crossing_out_the_one_that_took_its_place(self):
        """名单上只有一只好的：勾掉撤第一只，变成撤第二只；再勾掉，两条都还在，都能勾回来。"""
        self.see(new=(70,))
        panel = self.open()
        first, = panel.list.rows.rows
        panel.list.pressed_row.emit(first)
        self.beat()
        second = next(one for one in panel.list.rows.rows if one.on)
        self.assertNotEqual(first.id, second.id)
        panel.list.pressed_row.emit(second)
        self.beat()
        self.assertEqual({(first.id, False), (second.id, False)}, {(one.id, one.on) for one in panel.list.rows.rows})
        panel.list.pressed_row.emit(next(one for one in panel.list.rows.rows if one.id == second.id))
        self.beat()
        self.assertEqual({(first.id, False), (second.id, True)}, {(one.id, one.on) for one in panel.list.rows.rows})

    def pets(self, pin=False):
        """仓库里一只闲着的，和要换上去的是同一种。"""
        self.keep(sight(1, 1, species=1))
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            book.lend("duty", {(1, 1): ("idle", .95)}, time.time() - 30)
            if pin:
                book.pin(book.pets()[0].id)

    def duty(self):
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            return book.pets()[0].known("duty")

    def test_by_hand_they_are_no_longer_idle(self):
        """照着自己换的，软件看不到换没换：单子一摊开，仓库里就不再记着那一种闲着，不然刚换上去的会进放生的单子。"""
        self.pets()
        panel = self.open()
        self.assertEqual("idle", self.duty())
        self.tap(panel.hand)
        self.wait(lambda: not panel.beside.busy)
        self.assertIsNone(self.duty())
        self.silent("没能在仓库的清单里记下")

    def test_marked_after_the_look(self):
        """看完家园以后才标「别动」的，也不撤、不换上。"""
        self.pets(pin=True)
        panel = self.open()
        self.assertEqual(0, panel.data.ways["small"].count)
        self.assertIn("别动", "".join(panel.data.missing))

    def test_release_waits_for_exactly_what_this_page_asks(self):
        """这一页劝换谁，放生的单子就等换了谁，话也一样；这一页说不用换、标了「别动」的，放生就不拦。空着一个位置的先补上。"""
        def first():
            with closing(self.store.Store(self.box, self.data.load(self.root))) as book, patch("src.kibo.petbox.plan.home_first", self.home_first):
                return self.p._home_first(self.box, self.root, book.snapshot(), time.time()).first
        self.home.with_name("now.json").write_text(json.dumps({"at": json.loads(self.home.read_text("utf-8"))["at"], "missing": [], "home": {
            "level": 1, "buildings": [], "pets": [{"id": "第 1 间小屋第 1 行第 1 只", "species": 1, "labors": {"3": 70}}]}}, ensure_ascii=False), "utf-8")
        self.pets()
        moves = self.p.line_up(self.home, self.root).ways["small"].card.moves
        self.assertEqual(2, len(moves))
        said = first()
        self.assertIn("家园还有 2 只换上去更好", said)
        for move in moves:
            self.assertIn(move.building, said)
        book = self.dispatch.Book(self.p.line_up(self.home, self.root).ways["small"].card, self.home.with_name(self.crew.MOVES.name))
        book.mark(0, self.dispatch.HOT, "撤下了毛团，毛团还没补上，中枢里少一只")
        self.assertEqual(self.p.line_up(self.home, self.root).hole.rstrip("。"), first())
        self.home.with_name(self.crew.MOVES.name).unlink()
        self.see(new=())
        self.assertEqual((0, ""), (self.p.line_up(self.home, self.root).ways["small"].count, first()))
        self.see()
        with closing(self.store.Store(self.box, self.data.load(self.root))) as box:
            box.pin(box.pets()[0].id)
        self.assertEqual((0, ""), (self.p.line_up(self.home, self.root).ways["small"].count, first()))
        self.home.write_text("{坏的", "utf-8")
        self.assertIn("还不知道家园中枢里该换谁", first())

    def test_marking_one_changes_the_list_at_once(self):
        """在仓库里标了「别动」，这一页自己重排，不用再看一遍家园；摊着的单子换了，勾过的重来。只是记了别的，勾着的不动。"""
        self.pets()
        panel = self.open()
        self.tap(panel.hand)
        self.wait(lambda: not panel.beside.busy)
        self.beat()
        panel.list.pressed_row.emit(panel.list.rows.rows[0])
        self.wait(lambda: not panel.beside.busy)
        self.beat()
        self.beat()
        self.assertEqual((1, 4), (len(panel.done), len(self.shown())))
        with closing(self.store.Store(self.box, self.data.load(self.root))) as book:
            book.pin(book.pets()[0].id)
        self.beat()
        self.assertEqual((0, set()), (panel.data.ways["small"].count, panel.done))
        near, stamp = panel.near, panel.stamp
        self.beat()
        self.assertEqual((near, stamp), (panel._near(), panel.stamp), "看一眼不能动清单的时间，不然会一直重读")

    def test_the_empty_place_is_said_up_front(self):
        """上一回撤了一只就断了：不用点进去，一打开就写着空着谁的位置，没有要换的时候也写。"""
        from src.kibo.home import crew
        book = self.dispatch.Book(self.p.line_up(self.home, self.root).ways["small"].card, self.home.with_name(crew.MOVES.name))
        book.mark(0, self.dispatch.HOT, "撤下了毛团，毛团还没补上，中枢里少一只")
        self.see(new=())
        panel = self.open()
        self.says("右上角不到 2 只的话，在左边点一下毛团")
        self.fits("空着一个")

    def test_by_hand(self):
        panel = self.open()
        self.tap(panel.hand)
        self.assertEqual(4, len(self.shown()))
        self.says("奇波管理")
        self.assertEqual(["撤下 毛团", "换上 毛团"], [title for _on, title in self.shown()][:2])
        self.fits("照着自己摆")
        self.assertTrue(self.home.with_name("crew_hand.json").exists())

    def test_looking_can_take_the_boxes_along(self):
        panel = self.open()
        self.tap(panel.again)
        self.says("把 20 间小屋和每座建筑也翻一遍")
        short = panel.minutes()
        panel.whole.setChecked(True)
        self.assertGreater(panel.minutes(), short)
        self.tap(panel.go)
        self.assertEqual([("home_crew", {"whole": True})], self.task.asked)

    def test_stays_out_of_sight_until_tried(self):
        self.p.SEND_ON = False
        self.assertFalse(self.open().trial.isVisible())

    def test_sent_and_told(self):
        panel = self.open()
        self.tap(panel.trial)
        self.says("软件换 2 处")
        self.fits("单子")
        self.tap(panel.send)
        (name, options), = self.task.asked
        self.assertEqual("home_swap", name)
        card = self.dispatch.redeem(options["ticket"])
        self.assertEqual(2, len(card.moves))
        book = self.dispatch.Book(card, self.home.with_name(self.crew.MOVES.name))
        for i, (state, why) in enumerate(((self.dispatch.DONE, ""), (self.dispatch.KEPT, "多半它正在干活，游戏不让撤"))):
            book.mark(i, self.dispatch.HOT)
            book.mark(i, state, why)
        self.task.done(rows=book.rows)
        self.beat()
        self.says("已经换好 1 只")
        self.assertEqual(["换好了", "没换：多半它正在干活，游戏不让撤"], [one.lines[-1][0] for one in panel.list.rows.rows])
        self.fits("做完")
        self.tap(panel.undo)
        self.assertEqual(1, len(panel.list.rows.rows))

    def test_the_first_time_says_what_it_does(self):
        from src.kibo import consent
        consent.withdraw(*self.actions.SENDING)
        panel = self.open()
        self.tap(panel.trial)
        self.tap(panel.send)
        self.assertEqual(("nod", []), (panel.view, self.task.asked))
        self.says("补不上就把撤下来的放回去")
        self.says("会空出一个位置")
        self.fits("第一次")


class ReleaseHearsTheHome(Board):
    """放生拦不拦照家园那边的说法：家园那几份变了，「整理仓库」自己换成新话，不等仓库再变一次。"""
    PANEL, SIZE = "BoxesPanel", (620, 700)

    def setUp(self):
        from src.kibo.petbox import plan
        real = plan.home_first
        super().setUp()
        self.enterContext(patch("src.kibo.petbox.plan.home_first", real))

    def test_the_files_it_listens_to(self):
        from src.kibo.channel import work
        from src.kibo.home import crew
        at = lambda kind: [kind.PATH.parents[1] / name for name in kind.NEAR]
        self.assertEqual([work.HOME_FILE, work.CREW_FILE, work.CREW_FILE.with_name(crew.MOVES.name)], at(self.p.BoxesPanel))
        self.assertEqual([self.store.PATH], at(self.p.CrewPanel))

    def test_the_hub_comes_in_after_the_boxes(self):
        self.live({"level": 1, "buildings": [], "pets": [{"id": "第 1 间小屋第 1 行第 1 只", "species": 1, "labors": {"3": 60}}]})
        self.keep(sight(1, 1, species=1))
        panel, crew = self.open(), self.home.with_name("crew.json")
        self.assertIn("还不知道家园中枢里该换谁", panel.data.note)
        seen_hub(crew)
        saved = json.loads(crew.read_text("utf-8")) | {"at": json.loads(self.home.read_text("utf-8"))["at"]}
        crew.write_text(json.dumps(saved), "utf-8")
        self.beat()
        self.assertIn("家园还有 2 只换上去更好", panel.data.note)
        crew.write_text(json.dumps(saved | {"lists": {"3": []}}), "utf-8")
        self.beat()
        self.assertEqual("", panel.data.note)
        with patch.object(panel, "load") as load:
            self.beat()
        load.assert_not_called()
        self.home.unlink()
        self.beat()
        self.assertIn("还没看过家园", panel.data.note)


class AskingHub(Asking):
    PANEL, SIZE, ERRAND = "CrewPanel", (360, 240), "home_crew"

    def setUp(self):
        super().setUp()
        self.home = self.home.with_name("crew.json")

    def arrive(self):
        InTheHub.see(self)

    def test_smallest(self):
        self.arrive()
        panel = self.open()
        self.fits("最窄")
        self.tap(panel.trial if panel.trial.isVisible() else panel.hand)
        self.fits("最窄的单子")


class Alive(Board):
    """换主题、关掉、算到一半没了，都不能崩。"""

    def test_gone_before_the_answer_comes(self):
        import gc
        import weakref
        self.keep(sight(1, 1))
        for name, path in (("BoxesPanel", self.box), ("HomeworkPanel", self.home)):
            kind = getattr(self.p, name)
            with patch.multiple(kind, PATH=path, ROOT=self.root):
                for _ in range(5):
                    panel = kind()
                    panel.setParent(self.top)
                    panel.show()
                    seen = weakref.ref(panel)
                    panel.setParent(None)
                    panel.deleteLater()
                    del panel
                    env.pump()
                    gc.collect()
                    self.assertIsNone(seen(), "后台线程里不许留着这一块")
        env.pump(.3)

    def test_theme_changes_with_everything_open(self):
        from ok.ui.qt.kit.theme import Theme, theme
        self.keep(sight(1, 1), sight(1, 2, special=1))
        panel = self.open()
        self.addCleanup(theme.set_theme, Theme.DARK)
        for button in (None, panel.rules, panel.done, panel.go_look):
            if button is not None:
                self.tap(button)
            theme.set_theme(Theme.LIGHT)
            env.pump()
            panel.grab()
            theme.set_theme(Theme.DARK)
            env.pump()

    def test_every_control_has_a_name(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QAccessible
        from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QComboBox, QLineEdit
        self.keep(sight(1, 1))
        self.live()
        for name in ("BoxesPanel", "HomeworkPanel"):
            self.PANEL = name
            panel = self.open((620, 700))
            for view in ("", "rules") if name == "BoxesPanel" else ("", "hand"):
                panel.turn(view)
                self.beat()
                for widget in (*panel.findChildren(QAbstractButton), *panel.findChildren(QComboBox), *panel.findChildren(QLineEdit), panel.list):
                    if widget.isVisible() and widget.focusPolicy() != Qt.FocusPolicy.NoFocus and not isinstance(widget.parentWidget(), (QAbstractSpinBox, QComboBox)) and widget.objectName() not in ("qt_spinbox_lineedit",):
                        self.assertTrue(QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name), (name, view, type(widget).__name__))


def row() -> tuple:
    """登记表里的这一页。首席接上以前先用这一份，接上以后就用登记表里的。"""
    from src.ui.panels import p_box, registry
    if "box" in registry.PAGES:
        return tuple(registry.PANELS[key] for key in ("boxes", "homework")), registry.PAGES["box"]
    only = registry.ADVANCED
    *panels, page = registry._new(
        registry.PageSpec("box", "nav_later_adv.box", "box", modes=only, group="run", wide=((6, ("boxes",)), (4, ("homework",)))),
        registry.PanelSpec("boxes", "box.title", p_box.BoxesPanel, modes=only, min_w=480, min_h=330, grow=True, label="move"),
        registry.PanelSpec("homework", "homework.title", p_box.HomeworkPanel, modes=only, min_w=360, min_h=240, grow=True, label="move"))
    return tuple(panels), page


class InTheShell(env.Case):
    """装进真的外壳：翻到这一页、拿出去、放回来、换主题、换成简易、重建窗口，都不能崩。"""
    tabs, old = [env.HOME], False

    def setUp(self):
        from src.kibo.petbox import data, store
        from src.ui.panels import p_box, registry
        folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        root, box, self.home = home_in(facts_in(folder / "packs")), folder / "petbox" / "petbox.sqlite", folder / "home" / "now.json"
        with closing(store.Store(box, data.load(root))) as book:
            book.take({n: [sight(n, slot) for slot in range(1, 31)] for n in range(1, 11)}, 300, time.time() - 60)
        self.home.parent.mkdir()
        self.home.write_text(json.dumps({"at": "2026-12-20 20:00:00", "home": seen_home(), "missing": []}, ensure_ascii=False), "utf-8")
        seen_hub(self.home.with_name("crew.json"))
        for kind, path in ((p_box.BoxesPanel, box), (p_box.HomeworkPanel, self.home), (p_box.CrewPanel, self.home.with_name("crew.json"))):
            self.enterContext(patch.multiple(kind, PATH=path, ROOT=root))
        panels, page = row()
        self.enterContext(patch.dict(registry.PANELS, {one.id: one for one in panels}))
        self.enterContext(patch.dict(registry.PAGES, {page.id: page}))
        super().setUp()
        self.shell = self.window._kibo_shell
        self.ai.errand, self.ai.run_errand = None, lambda name, **more: self.asked.append((name, more)) or ""
        self.asked = []

    def open(self):
        self.shell.go("box")
        env.pump(.02)
        found = [self.shell.widgets[f"box/{name}"] for name in ("boxes", "homework")]
        self.ready(*found)
        return found

    def ready(self, *bodies):
        end = time.monotonic() + 10
        while (busy := any(body.behind.busy or body.data is None for body in bodies)) and time.monotonic() < end:
            env.pump(.01)
        self.assertFalse(busy)
        self.shell.refresh()
        env.pump()

    def test_opens_side_by_side(self):
        boxes, homework = self.open()
        self.assertEqual(("ready", 300, "ready"), (boxes.data.state, len(boxes.data.rows), homework.data.state))
        self.assertTrue(boxes.list.isVisible() and homework.list.isVisible())
        self.assertGreater(boxes.width(), homework.width())
        self.assertEqual("仓库家园", self.shell.nav.item("box").text())

    def test_out_and_back_keeps_what_was_picked(self):
        from ok.ui.qt.kit.theme import Theme, theme
        self.addCleanup(theme.set_theme, Theme.DARK)
        boxes, homework = self.open()
        boxes.tiles["keep"].clicked.emit()
        homework.hand.clicked.emit()
        env.pump()
        shown = len(boxes.list.rows.rows)
        frames = [self.out(body) for body in (boxes, homework)]
        self.assertTrue(all(frame.isVisible() for frame in frames))
        for look_ in (Theme.LIGHT, Theme.DARK):
            theme.set_theme(look_)
            env.pump()
            for frame in frames:
                frame.grab()
        self.shell.go("home")
        self.shell.refresh()
        env.pump()
        self.assertTrue(boxes.isVisible() and homework.isVisible(), "翻到别的页，拿出去的还在外面")
        self.assertEqual(("keep", shown, "hand"), (boxes.group, len(boxes.list.rows.rows), homework.view))
        for body in (boxes, homework):
            self.host.dock(body, show=True)
            env.pump(.02)
        self.assertEqual(("keep", "hand", False), (boxes.group, homework.view, self.host.is_out(boxes)))
        self.assertEqual("home", self.shell.bench.current, "放回来主窗口不翻页")
        self.shell.go("box")
        env.pump(.02)
        self.assertTrue(boxes.list.isVisible() and homework.list.isVisible())

    def test_go_and_stop_from_the_small_window(self):
        from src.kibo import consent
        from src.ui import actions
        self.enterContext(patch.object(actions, "FLIP_S", 0))
        self.ai.config[consent.RISK] = True
        boxes, _homework = self.open()
        self.out(boxes)
        boxes.go_look.clicked.emit()
        env.pump()
        boxes.go.clicked.emit()
        env.pump()
        self.assertEqual([("warehouse_read", {"details": 0})], self.asked)
        self.ai.errand = SimpleNamespace(name="warehouse_read", title="看奇波仓库", said="", halt=False, report=None)
        self.shell.refresh()
        env.pump()
        self.assertTrue(boxes.stop.isVisible())
        with patch.object(actions, "stop_all") as stop:
            boxes.stop.clicked.emit()
        stop.assert_called_once()

    def test_gone_while_still_reading(self):
        """正在读的时候换成简易、重建窗口，算好的来了没人要，不能崩。"""
        self.shell.go("box")
        env.pump()
        self.window._kibo_mode.choose("simple")
        env.pump()
        self.assertTrue(self.shell.nav.item("box").isHidden())
        self.window._kibo_mode.choose("advanced")
        self.shell.go("box")
        self.rebuild()
        env.pump(.4)
        self.shell = self.window._kibo_shell
        self.open()


if __name__ == "__main__":
    unittest.main()
