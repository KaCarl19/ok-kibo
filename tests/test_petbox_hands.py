"""照清单在奇波小屋里上锁、放生（petbox/hands.py）。画面是现画的、奇波和资料全是编的；走一整趟的时候接一座会照游戏反应的假小屋。

假小屋的按钮照真图和客户端的摆法放，点岔了记进 bad：小屋的锁、整理、喂食、快速选择、游戏中途问的「确认」。
report(个数, 从哪个种子起) 跑大批的，平时的测试只跑一小批。"""
import ast
from collections import Counter
import json
from pathlib import Path
import random
import re
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import cv2
import numpy as np

from src.kibo.petbox import hands, plan, read, rules, store
from src.kibo.petbox.hands import ASIDE, DONE, HOT, KEPT, LET_GO, LOCK, THERE, WAIT, Shelf, Step, Walk, Words
from src.kibo.petbox.read import BLIND, HOUSE, RELEASE, Detail, Seen, Slot
from tests import test_petbox_kit as kit
from tests import test_petbox_read as reading
from tests.test_petbox_read import FACTS, ICONS, pet as drawn, tool
from tools import check_petbox_hands


# ---- 画面 ----

def shot(pets=None, page=HOUSE, box=1, chosen=None, picked=(), light=None, words=None, **more):
    """画一张小屋：chosen 是「已选」写着几，picked 是选上了的那几格，light 是名字后面那把锁：True 锁着、False 没锁。返回 (画面, 认字)。"""
    words = words or tool.Words()
    frame = tool.paint(ICONS, pets or {}, words, box=box, page=page, **more)
    if chosen is not None:
        words.put(frame, f"已选：{chosen}", 1458, 1023)
    for slot in picked:                             # 照录像：左上角一块奶白圆牌，上面一道黑杠
        x, y = (round(v + d) for v, d in zip(read._centre(slot - 1), hands.MINUS))
        cv2.circle(frame, (x, y), 18, (222, 249, 255), -1)
        cv2.rectangle(frame, (x - 9, y - 2), (x + 9, y + 2), (24, 25, 38), -1)
    if light:
        tool.lock(frame, ICONS, .82, *hands.BIG_LOCK)
    elif light is not None:
        x, y = hands.BIG_LOCK
        frame[y - 25:y + 26, x - 25:x + 26] = 200
        cv2.circle(frame, (x, y), 17, (140, 146, 142), -1)
        tool.put(frame, ICONS.sheets["bolt"][1], .75 * .82, x - 1.2 * .82, y - .82, (.8, .82, .8))
    return frame, words.read


def shelf(*slots, **more):
    return hands.read_shelf(*shot(**more), slots, FACTS, ICONS)


def write_sheet(frame, words, scores):
    """最后那张单子上的总评，照录像的摆法写。"""
    for n, score in enumerate(scores):
        row, col = divmod(n, hands.SHEET_COLS)
        words.put(frame, str(score), hands.SHEET[0] + hands.SHEET_STEP[0] * col - 5, hands.SHEET[1] + hands.SHEET_STEP[1] * row)


class ShelfTests(unittest.TestCase):
    """第几间、哪种样子、选了几只，问到的那几格。"""

    def test_the_same_as_reading_the_whole_box(self):
        pets = {1: drawn(), 9: drawn(letter=6, slab=4, locked=True), 14: drawn(tag="骑乘中")}
        for page in (HOUSE, RELEASE):
            if page == HOUSE:
                pets[14].pop("tag", None)
            frame, ocr = shot(pets, page, box=7)
            whole = read.read_grid(frame, ocr, FACTS, ICONS)
            got = hands.read_shelf(frame, ocr, (1, 2, 9, 14), FACTS, ICONS)
            with self.subTest(page):
                self.assertEqual((page, 7), (got.page, got.box))
                self.assertEqual({slot: whole.slots[slot - 1] for slot in (1, 2, 9, 14)}, got.cells)

    def test_how_many_are_chosen(self):
        for chosen in (0, 1, 12):
            self.assertEqual(chosen, shelf(page=RELEASE, chosen=chosen).count)
        self.assertIsNone(shelf(page=RELEASE).count)                        # 没看到那几个字，不当成 0
        self.assertIsNone(shelf(page=HOUSE, chosen=3).count)

    def test_other_pages(self):
        for more in (dict(title="背包"), dict(page=read.FILTER), dict(page=read.SIFTED), dict(bar=3)):        # bar：短横和编号说的不是一间
            with self.subTest(more):
                self.assertIsNone(shelf(**more))
        self.assertIsNone(hands.read_shelf(np.zeros((600, 800, 3), np.uint8), None, (), FACTS, ICONS))

    def test_a_chosen_one_looks_different(self):
        pets = {5: drawn(), 6: drawn(letter=5)}
        plain, one = (shelf(5, 6, pets=pets, page=RELEASE, chosen=n, picked=(5,)[:n]) for n in (0, 1))
        self.assertEqual(({5: False, 6: False}, {5: True, 6: False}), (plain.minus, one.minus))
        self.assertEqual(plain.cells, one.cells)                            # 盖着记号，照样认得出是谁
        self.assertEqual({5, 6}, {slot for slot, there in one.full.items() if there})
        self.assertEqual({5: False, 6: False}, shelf(5, 6, pets=pets | {5: drawn(sparks=1)}, page=RELEASE, chosen=0).minus)            # 闪一下不算
        self.assertEqual(({}, {}), (shelf(pets=pets).minus, shelf(pets=pets).full))        # 没问哪几格的，不多看

    def test_half_a_badge_is_not_a_choice(self):
        """正在冒出来的那一下，还不算选上。"""
        off, on = (shot({5: drawn()}, RELEASE, chosen=1, picked=(5,)[:n])[0].astype(int) for n in (0, 1))
        self.assertIsNot(True, hands._minus(((off + on) // 2).astype(np.uint8), 5))


class LockTests(unittest.TestCase):
    def test_three_answers(self):
        for light in (True, False):
            self.assertIs(light, hands.read_lock(shot({9: drawn()}, opened=9, detail={}, light=light)[0], ICONS).value)
        self.assertEqual(BLIND, hands.read_lock(shot({9: drawn()}, opened=9, detail={})[0], ICONS))          # 那里什么都没画：不能当成没锁
        self.assertEqual(BLIND, hands.read_lock(shot(page=RELEASE)[0], ICONS))

    def test_half_way_is_not_an_answer(self):
        """正在变样的时候两把叠在一起。"""
        locked, not_yet = (shot(light=light)[0].astype(int) for light in (True, False))
        self.assertIsNone(hands.read_lock(((locked + not_yet) // 2).astype(np.uint8), ICONS).value)


def said(*rows):
    """一屏字：(写什么, x, y)，位置 0–1。"""
    boxes = [SimpleNamespace(name=text, x=x * 1000 - 5, y=y * 1000 - 5, width=10, height=10) for text, x, y in rows]
    return hands.read_words(np.zeros((1000, 1000, 3), np.uint8), lambda frame: boxes)


NO, YES = ("取消", .499, .613), ("确认", .654, .611)
RED = "放生奇波不可逆转，请慎重操作"
LINE = "返还升级与成长材料" + RED


class WordsTests(unittest.TestCase):
    def test_a_question(self):
        got = said(("奇波小屋", .07, .04), ("提示", .30, .405), ("该奇波已锁定，是否要解除锁定并选择放生？", .5, .49), NO, YES, ("确认放生", .87, .946))
        self.assertEqual((NO[1:], YES[1:], True), (got.no, got.yes, got.asking))
        self.assertEqual("提示该奇波已锁定，是否要解除锁定并选择放生？", got.said)

    def test_no_question(self):
        got = said(("奇波小屋", .07, .04), ("已选：3", .77, .946), ("确认放生", .87, .946), ("快速选择", .43, .946))
        self.assertEqual(((), (), False), (got.no, got.yes, got.asking))

    def test_two_of_the_same_are_not_guessed(self):
        got = said(NO, YES, ("确定", .7, .9))
        self.assertEqual((NO[1:], (), True), (got.no, got.yes, got.asking))

    def test_the_scores_on_the_last_sheet(self):
        """一只一只的总评，先左右后上下。看不清的占着位子，不当成没有。"""
        for wrote, seen in ((("5839", "4288", "14262", "7340", "7001"), (5839, 4288, 14262, 7340, 7001)), (("5839", "看不清", "42"), (5839, None, None)), ((), ())):
            words, frame = tool.Words(), np.zeros((1080, 1920, 3), np.uint8)
            write_sheet(frame, words, wrote)
            self.assertEqual(seen, hands.read_sheet(frame, words.read))
        self.assertEqual((), hands.read_sheet(np.zeros((600, 800, 3), np.uint8), None))

    def test_the_wording_is_the_games(self):
        """认得的几句照抄客户端文字表。改了字，就认不出弹出来的是什么了。"""
        for text in ("该奇波已锁定，是否要解除锁定并选择放生？", "该奇波为闪光异色奇波，是否要选择放生？", "今日奇波放生额外奖励已达上限，确认要放生吗？", LINE, "是否确认放生如下奇波？"):
            self.assertTrue([one for one in hands.KNOWN if one in text], text)
        self.assertNotIn(hands.FINAL, LOCKED)                       # 录像上这两个框标题、红字都一样，不能认混：那边的「确认」是解锁
        for text in (LOCKED, "放生奇波不可逆转（特殊个体放生回归初始状态）", "注意！其中包括高等级奇波，是否确认放生如下奇波？", "注意！其中包括已上阵奇波，是否确认放生如下奇波？", "注意！自然点数获取已达上限，是否确认放生如下奇波？"):
            self.assertTrue([one for one in hands.WARNS if one in text], text)
        for text in ("该奇波正在家园中，不可放生", "奇波正在旅行中，无法放生", "特殊奇波不能放生", "一次放生奇波超过上限"):
            self.assertTrue([one for one in hands.REFUSED if one in text], text)
        self.assertFalse([one for one in hands.WARNS if one in LINE])


class OneWayOutTests(unittest.TestCase):
    """会改仓库的两下，全文件各只有一处说得出。"""

    def test_only_one_place_each(self):
        tree, found = ast.parse(Path(hands.__file__).read_text(encoding="utf-8")), {}
        for func in [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]:
            for node in ast.walk(func):
                if isinstance(node, ast.Name) and node.id in ("LOCK", "LET_GO"):
                    found.setdefault(node.id, []).append(func.name)
        self.assertEqual({"LOCK": ["_lock"], "LET_GO": ["_let_go"]}, found)

    def test_the_last_click_waits_for_a_nod(self):
        """软件自己在游戏里走通一遍、主人点了头，才能改成 True。改的时候把核对的结果写进 docs/spec/petbox.md。"""
        self.assertIs(False, hands.PROVEN)

    def test_nothing_else_is_ever_pointed_at(self):
        """写死的几处，离不许点的按钮都够远。"""
        never = {"小屋的锁": (65, 985, 105, 1025), "整理": (942, 985, 1097, 1026), "喂食": (1317, 969, 1748, 1026), "漏斗": (508, 983, 552, 1027),
                 "重选": (1345, 1000, 1395, 1050), "关闭": (1840, 15, 1898, 75)}
        slots = [[v * k for v, k in zip(read.spot(n), (1920, 1080))] for n in range(1, 31)]
        for x, y in (hands.BIG_LOCK, hands.BLANK, read.SPOTS["release"], read.SPOTS["leave_release"], *slots):
            for name, (left, top, right, bottom) in never.items():
                self.assertFalse(left - 8 <= x <= right + 8 and top - 8 <= y <= bottom + 8, (name, x, y))
        left, top, right, bottom = 727, 1002, 947, 1043                     # 快速选择：进放生模式那一下点两次，也落不到它上面
        self.assertFalse(left <= read.SPOTS["release"][0] <= right and top <= read.SPOTS["release"][1] <= bottom)


# ---- 假小屋 ----

BUTTONS = {                                 # 照真图和客户端的摆法量的，像素
    HOUSE: {"小屋的锁": (65, 985, 105, 1025), "漏斗": (508, 983, 552, 1027), "放生": (727, 985, 937, 1026), "整理": (942, 985, 1097, 1026),
            "喂食": (1317, 969, 1748, 1026), "大锁": (1545, 147, 1585, 187), "关闭": (1840, 15, 1898, 75)},
    RELEASE: {"漏斗": (473, 1001, 517, 1045), "一键放生": (520, 1002, 722, 1043), "快速选择": (727, 1002, 947, 1043), "重选": (1345, 1000, 1395, 1050),
              "确认放生": (1420, 1000, 1800, 1045), "离开": (1820, 1000, 1890, 1050), "关闭": (1840, 15, 1898, 75)}}
ASK = {"取消": (835, 638, 1080, 687), "确认": (1130, 638, 1390, 687)}
SHEET = {"取消": (1025, 851, 1265, 898), "确认": (1290, 851, 1582, 898)}
LOCKED, RARE, FULL = "该奇波已锁定，是否要解除锁定并选择放生？" + RED, "该奇波为{}奇波，是否要选择放生？", "今日奇波放生额外奖励已达上限，确认要放生吗？"
NOTICE = "注意！其中包括高等级奇波，"
STRANGE = "与服务器的连接已断开，是否重新连接？"
AWAY = {"出战中": "team", "家园中": "home", "展示中": "show"}
CALM = dict(keep=True, tag=True, shift=False, prize="点空白处", big=False, lax=False)          # 不出岔子的小屋，各样见 FakeBox


class Beast:
    """假小屋里的一只。duty 是空的才是闲着。"""

    def __init__(self, pid, **looks):
        self.id, self.new = pid, False
        self.species, self.special, self.level, self.grade, self.score, self.aptitude, self.locked, self.duty = 11, 0, 10, 2, 500, 1, False, ""
        self.nickname, self.trained = "", False
        vars(self).update(looks)

    def cells(self):
        return {name: getattr(self, name) for name in ("species", "special", "nickname", "level", "grade", "aptitude", "locked")}

    @property
    def key(self):
        """看得见的全部。这些都一样的两只，换了位置谁也分不出来。"""
        return *self.cells().values(), self.score, self.duty


class FakeBox:
    """只有数据的假小屋。规矩照客户端的文字和真图写，没核实的地方每回随便挑一种（quirk），走法都要受得住：

    keep 换间以后选好的还在；tag 特殊的底下写着「特殊」；shift 放完以后后面的往前补；prize 「获得」怎么关；big 鼠标停着的那一格会放大。

    - 平时点一格，右边换成那一只；点大锁，锁上、打开来回换，服务器慢一拍才变。放生模式里点一格是选中，再点一下是取消。
    - 选到锁着的、特殊的，游戏弹框问；在干活的飘一句话，不给选。lax 的小屋什么都不拦：拦不拦都要靠走法自己看出来。
    - 「确认放生」弹出单子，照第几间、第几格排，点「确认」整批放掉；小屋回到平时的样子，那几格空着，也可能后面的往前挪。「获得」点下方空白处才关，也可能自己关。
    trouble：各种倒霉事的机会。meddle 是用户、别的东西半路动了一下。
    """

    shape = 1080, 1920, 3

    def __init__(self, homes, rng, **trouble):
        """homes：{(第几间, 第几格): Beast}"""
        self.homes, self.rng, self.trouble = dict(homes), rng, trouble
        self.quirk = SimpleNamespace(keep=rng.random() < .8, tag=rng.random() < .9, shift=rng.random() < .2, prize=rng.choice(("点空白处", "点空白处", "自己关")),
                                     big=rng.random() < .5, lax=rng.random() < .3)
        self.odd = {}                                               # (谁, 哪只眼睛) → 它每一眼都看错的那一项
        self.page, self.box, self.opened, self.right, self.picked = HOUSE, rng.choice((1, 1, 1, 2, 5)), 0, None, []
        self.hidden, self.lagging, self.stuck, self.queue, self.later, self.clock = 0, 0, 0, [], [], 0
        self.ask, self.sheet, self.prize, self.flying, self.toast = None, None, 0, 0, ""
        self.mouse, self.sent, self.steps = (960, 540), Counter(), Counter()          # sent：点到了什么；steps：走法给出过哪几种步骤
        self.freed, self.locks, self.undone, self.bad = [], [], [], []      # 放掉的一批批 [(谁, 当时的样子)]；点到锁的每一下 (谁, 当时的样子, 第几拍)；被打开的锁；点到的不该点的
        self.taps = []                                              # 放生模式里点过的格子
        self.touched, self.turned = {}, -99                         # 用户动过谁、在第几拍；用户哪一拍换过画面
        self.quiet, self.shot = self.lucky("quiet"), None           # quiet：没有东西在动的那几屏一动不动，截图接口不给新的一张

    def lucky(self, name):
        return self.rng.random() < self.trouble.get(name, 0)

    # ---- 手 ----

    def do(self, step):
        if step.at:
            self.mouse = step.at[0] * 1920, step.at[1] * 1080
        if step.act == "让开":
            self.mouse = 1915, 1075
        if step.act in ("看", "让开"):
            return
        if self.stuck:                      # 画面卡着：攒着，缓过来再一起算，也许就丢了
            if not self.lucky("drop"):
                self.queue.append(step)
        elif not self.lucky("deaf"):
            self.act(step)

    def act(self, step):
        if step.act == "按键":
            if self.ask or self.sheet or self.prize:
                return
            to = self.box + {"a": -1, "d": 1}[step.key]
            if 1 <= to <= read.BOXES:
                self.box, self.hidden, self.opened, self.right = to, self.rng.randint(0, 2), 0, self.right
                if not self.quirk.keep and self.picked:
                    self.picked = []                # 换间会不会把选好的清掉，没有样本
            return
        self.land(*self.mouse_of(step), step.act)

    @staticmethod
    def mouse_of(step):
        return step.at[0] * 1920, step.at[1] * 1080

    def land(self, x, y, act):
        what = self.under(x, y)
        self.sent[what if isinstance(what, str) else "一格"] += 1
        if act == LOCK and what not in ("大锁", "空地") or act == LET_GO and what not in ("单子上的确认", "空地"):
            self.bad.append(f"{act}点在了{what}上")
        if isinstance(what, tuple):
            self.tap(what)
        elif what == "取消":
            self.ask = self.sheet = None
            self.hidden = self.rng.randint(0, 1)
        elif what == "单子上的确认":
            if act != LET_GO:
                self.bad.append("别的步骤点了最后的「确认」")
            self.let_go()
        elif what == "大锁":
            if act != LOCK:
                self.bad.append("别的步骤点了大锁")
            self.locks.append((self.right, self.right.key, self.clock))
            self.later.append((self.clock + self.late(), "锁", self.right))
        elif what == "放生":
            self.page, self.hidden, self.picked = RELEASE, self.rng.randint(0, 2), []
        elif what == "离开":
            self.page, self.hidden, self.picked = HOUSE, self.rng.randint(0, 2), []
        elif what == "确认放生":
            if self.picked:
                if self.lucky("full"):
                    self.ask = FULL
                else:
                    self.open_sheet()
            else:
                self.say("请先选择要放生的奇波")
        elif what == "空白":
            if self.prize:
                self.prize, self.hidden = 0, 1
        elif what != "空地":
            self.bad.append(what)

    def open_sheet(self):
        self.sheet, self.hidden = tuple(one for _, one in sorted(self.homes.items(), key=lambda row: row[0]) if one in self.picked), self.rng.randint(0, 2)

    def under(self, x, y):
        def on(box):
            return box[0] <= x <= box[2] and box[1] <= y <= box[3]
        if self.prize:
            return "空白" if y > 815 else "空地"
        if self.ask or self.sheet:
            found = next((name for name, box in (SHEET if self.sheet else ASK).items() if on(box)), "空地")
            return {"确认": "单子上的确认" if self.sheet else "游戏问的确认"}.get(found, found)
        name = next((name for name, box in BUTTONS[self.page].items() if on(box)), None)
        if name and (name != "大锁" or self.right):
            return name
        for slot in range(1, 31):
            cx, cy = read._centre(slot - 1)
            if abs(x - cx) < 72 and -62 < y - cy < 90:
                return self.box, slot
        return "空地"

    def tap(self, place):
        one = self.homes.get(place)
        self.taps += [place] if self.page == RELEASE else []
        if one is None:
            return
        if self.page == HOUSE:
            self.opened, self.right, self.lagging = place[1], one, self.rng.randint(0, 2)
        elif one in self.picked:
            self.picked.remove(one)
        elif self.quirk.lax:
            self.picked.append(one)
        elif one.duty:
            self.say("该奇波正在家园中，不可放生")
        elif one.locked:
            self.ask = LOCKED
        elif one.special:
            self.ask = RARE.format(read.SPECIALS[one.special])
        else:
            self.picked.append(one)

    def say(self, text):
        self.toast, self.flying = text, 3

    def late(self):
        return self.rng.randint(0, 40 if self.lucky("slow") else self.trouble.get("lag", 1))

    def let_go(self):
        self.freed.append([(one, one.key) for one in self.sheet])
        self.later.append((self.clock + self.late(), "放", self.sheet))
        self.sheet = None
        self.hidden = 1

    # ---- 日子一天一天过 ----

    def tick(self):
        """隔半秒。返回是不是有新的画面。"""
        self.clock += 1
        if self.stuck:
            self.stuck -= 1
            if not self.stuck:
                queue, self.queue = self.queue, []
                for step in queue:
                    self.act(step)
            return False
        self.hidden, self.flying, self.lagging = max(0, self.hidden - 1), max(0, self.flying - 1), max(0, self.lagging - 1)
        for row in [row for row in self.later if row[0] <= self.clock]:
            self.later.remove(row)
            self.settle(*row[1:])
        if self.prize and self.quirk.prize == "自己关":
            self.prize -= 1
        if self.lucky("freeze"):
            self.stuck = self.rng.randint(4, 14)
        if self.lucky("meddle"):
            self.meddle()
        if self.lucky("popup") and not (self.sheet or self.prize):
            self.ask = STRANGE
        moving = self.opened and self.page == HOUSE or not self.quiet           # 点开的那只会动
        page = (self.page, self.box, self.opened, self.hidden, self.lagging, self.flying, self.ask, self.sheet, self.prize,
                tuple(self.picked), self.mouse)
        before, self.shot = self.shot, (page, {place: tuple(vars(one).values()) for place, one in self.homes.items()})
        return bool(moving) or self.shot != before

    def settle(self, what, who):
        if what == "锁":
            if who.locked:
                self.undone.append((who, self.clock))
            who.locked = not who.locked
            return
        if self.quirk.prize != "没有":
            self.prize = self.rng.randint(3, 5)
        gone = set(map(id, who))
        self.homes = {place: one for place, one in self.homes.items() if id(one) not in gone}
        self.page, self.picked, self.opened = HOUSE, [], 0
        if self.quirk.shift:                # 后面的往前挪，把空出来的填上
            for box in {place[0] for place in self.homes}:
                rows = sorted(slot for b, slot in self.homes if b == box)
                moved = {(box, n): self.homes.pop((box, slot)) for n, slot in enumerate(rows, 1)}
                self.homes |= moved

    def meddle(self):
        """用户自己动了一下。放生模式里挪不了、也锁不了，只能多选一只、少选一只、换间、离开。"""
        places = [place for place in self.homes if place[0] == self.box]
        if self.covered:
            self.ask = self.sheet = None
        elif places and self.rng.random() < .7:
            place = self.rng.choice(places)
            what, one = self.rng.choice(("锁", "换", "点", "走", "升") if self.page == HOUSE else ("点",)), self.homes[place]
            if what == "点":
                self.turned = self.clock
                self.tap(place)
                return
            self.touched[one.id] = self.clock
            if what == "锁":
                one.locked = not one.locked
            elif what == "换":
                other = self.rng.choice(places)
                self.touched[self.homes[other].id] = self.clock
                self.homes[place], self.homes[other] = self.homes[other], one
            elif what == "升":
                one.level += 1
            elif (to := (self.box, self.rng.randint(1, 30))) not in self.homes:
                self.homes[to] = self.homes.pop(place)
        else:
            self.turned = self.clock
            if self.rng.random() < .5:
                self.page, self.picked = RELEASE if self.page == HOUSE else HOUSE, []
            else:
                self.box, self.opened = self.rng.randint(1, read.BOXES), 0

    # ---- 眼睛。画面上有的，加上认错、认不出 ----

    def seen(self, value, wrong=None, always=False):
        """看一样东西：偶尔看不清，极少看错。always：这一项每一眼都看错。"""
        if self.lucky("blur"):
            return BLIND
        if wrong is not None and (always or self.lucky("misread")):
            return Seen(wrong, .95)
        return Seen(value, .97)

    def stubborn(self, one, eye, *parts):
        """有的奇波，同一只眼睛每次都把同一项看错；别的眼睛另算。返回哪一项，多半是没有。"""
        if (one.id, eye) not in self.odd:
            self.odd[one.id, eye] = self.rng.choice(parts) if self.lucky("stubborn") else ""
        return self.odd[one.id, eye]

    @property
    def covered(self):
        return self.ask or self.sheet or self.prize

    def cell(self, slot):
        one = self.homes.get((self.box, slot))
        if one is None:
            return Slot(slot, self.seen(False))
        x, y = read._centre(slot - 1)
        blown = abs(self.mouse[0] - x) < 72 and -62 < self.mouse[1] - y < 90
        if blown and self.quirk.big and self.page == RELEASE and one not in self.picked:
            return Slot(slot, Seen(True, .99))              # 鼠标停着的那一格放大了，认不出是谁
        bad = self.stubborn(one, "格子", "species", "grade", "score", "aptitude", "locked", "tag")
        word = one.duty and next(name for name, duty in AWAY.items() if duty == one.duty) or ("特殊" if one.special and self.quirk.tag else "")
        tag = BLIND if self.page != RELEASE else self.seen(word, "", bad == "tag")
        hidden = one in self.picked and self.rng.random() < .3              # 记号可能盖住一角
        kind = BLIND if hidden else self.seen(one.species, 12, bad == "species")
        return Slot(slot, self.seen(True), kind, ((kind.value, .97),) if kind.value else (), self.seen(one.special in (1, 3)),
                    *(self.seen(getattr(one, name), getattr(one, name) + 1, bad == name) for name in ("grade", "score", "aptitude")),
                    self.seen(one.locked, not one.locked, bad == "locked"), tag)

    def scores(self):
        """最后那张单子上一只一只的总评。"""
        rows = [one.score + self.lucky("misread") for one in self.sheet or ()]
        return tuple(rows[1:] if self.lucky("blur") else rows)

    def shelf(self, slots=()):
        if self.hidden or self.covered and self.rng.random() < .7 or self.prize:
            return None
        page = HOUSE if self.covered else self.page         # 弹框后面变暗了：放生模式会认成平时的样子
        if self.lucky("blur"):
            return None
        count = None if page != RELEASE or self.lucky("blur") else len(self.picked) + self.lucky("misread")
        return Shelf(page, self.box, count, {slot: self.cell(slot) for slot in slots}, {slot: self.seen(self.homes.get((self.box, slot)) in self.picked).value for slot in slots},
                     {slot: self.seen((self.box, slot) in self.homes).value for slot in range(1, 31)} if slots else {})

    def detail(self):
        one = self.right
        if self.hidden or self.covered or self.page != HOUSE or one is None or not self.opened or self.lagging or self.lucky("blur"):
            return Detail(tab="battle" if one else None)            # 总评没读出来的，也说不出点开的是第几格
        here = self.homes.get((self.box, self.opened))
        if here is not one:                                 # 左边换过了，右边还是上一只：两边对不上
            return Detail(tab="battle")
        wrong = dict(species=12, special=0, nickname="", level=one.level + 1, grade=one.grade + 1, aptitude=one.aptitude + 1, locked=not one.locked)
        bad = self.stubborn(one, "右边", *wrong)
        items = {name: self.seen(value, wrong[name], bad == name) for name, value in one.cells().items()}
        return Detail(self.opened, "battle", items | {"score": Seen(one.score, .99), "trained": Seen(True, .95) if one.trained else BLIND})

    def lock(self):
        if self.right is None or self.hidden or self.covered or self.page != HOUSE:
            return BLIND
        return self.seen(self.right.locked, not self.right.locked, self.stubborn(self.right, "大锁", "locked"))

    def words(self):
        no, yes = ((SHEET if self.sheet else ASK)[name] for name in ("取消", "确认"))

        def middle(box):
            return round((box[0] + box[2]) / 3840, 4), round((box[1] + box[3]) / 2160, 4)
        top = "奇波小屋"
        if self.hidden and self.covered:
            return Words(top)
        if self.sheet:
            text = NOTICE * any(one.level > 30 for one in self.sheet) + LINE
            return Words(top + text, text, middle(no), middle(yes), True)
        if self.ask:
            return Words(top + self.ask + "取消确认", "提示" + self.ask, middle(no), middle(yes), True)
        if self.prize:
            return Words("获得" + ("点击下方空白处关闭" if self.quirk.prize == "点空白处" else ""))
        return Words(top + (self.toast if self.flying else ""))


EYES = dict(read_shelf=lambda game, ocr, slots=(), facts=None, icons=None: game.shelf(slots), read_lock=lambda game, icons=None: game.lock(),
            read_words=lambda game, boxes: game.words(), read_sheet=lambda game, ocr: game.scores())
BOOK = kit.facts()                          # 走法用的资料，也是编的
OFF = {name: {"on": False} for name in rules.RULES}
TROUBLE = dict(deaf=.03, drop=.5, freeze=.004, meddle=.002, popup=.0008, misread=.01, blur=.03, stubborn=.01, quiet=.4,
               lag=6, slow=.01, full=.1, stale=2)


def walk_through(game, walk, most=9000):
    """照 steps() 走到底。"""
    with mock.patch.multiple(hands, **EYES), mock.patch.object(read, "read_detail", lambda game, *_, **__: game.detail()):
        steps = walk.steps()
        step = next(steps)
        for _ in range(most):
            game.steps[step.act] += 1
            game.do(step)
            new = game.tick()
            try:
                step = steps.send((game, new))
            except StopIteration:
                return walk
    raise AssertionError(f"走了 {most} 步还没完：{step}")


def listed_in(homes, op, settings=OFF, pins=(), facts=BOOK, **known):
    """把仓库读一遍，出一张清单：(清单, 本机清单, {清单上的编号: (谁, 当时的样子)})。"""
    now, box = time.time(), store.Store(":memory:", facts)
    kit.fill(box, *(kit.sight(*place, duty=one.duty or "idle", **known, **one.cells()) for place, one in homes.items()), at=now)
    for pet in box.pets():
        if (pet.box, pet.slot) in pins:
            box.pin(pet.id)
    sheet = plan.make(box.snapshot(), facts, settings, kit.ready(), now)[op]
    return sheet, box, {item.pet: (homes[item.box, item.slot], homes[item.box, item.slot].key) for item in sheet.items}


def passed(sheet, box):
    """放生的过一遍 plan.accept。返回那张确认的编号；上锁的不用过。"""
    if sheet.op == "release" and sheet.items:
        problems = plan.accept(sheet, SimpleNamespace(plan=sheet.digest, count=sheet.count, at=time.time(), nonce="点过头"), box, lambda approval: True, needs=kit.ready())
        assert not problems, problems
    return "点过头"


GOOD = {"good": {"on": True, "grade": 6, "aptitude": 4, "factors": 0}}          # 建议上锁的：特殊的，加上资质、评分到线的


def some_house(rng, op, **trouble):
    """随便一个仓库：一到三间，长得像的不少。读一遍、出一张清单，再让仓库自己变几处。返回 (清单, 本机清单, 假小屋, 清单上每只当时是谁)。"""
    homes = {}
    kinds = rng.sample((11, 12, 13, 21, 22, 100, 101, 102), rng.randint(1, 4))
    for box in rng.sample(range(1, 7), rng.randint(1, 3)):
        for slot in rng.sample(range(1, 31), rng.randint(1, 12)):
            grade = rng.choice((1, 2, 2, 3, 6))
            homes[box, slot] = Beast(len(homes) + 1, species=rng.choice(kinds), level=rng.choice((1, 1, 5, 10, 31)),
                                     grade=grade, score=100 * grade + rng.choice((0, 7, 30)), aptitude=rng.choice((1, 1, 2, 4)),
                                     special=rng.choice((0,) * 9 + (1, 2, 4)), locked=rng.random() < .15,
                                     duty=rng.choice(("",) * 12 + ("team", "home", "show")), nickname=rng.choice(("",) * 9 + ("团团",)))
    pins = [place for place in homes if rng.random() < .05]
    sheet, box, listed = listed_in(homes, op, OFF | {"daily": rng.choice((1, 3, 8, 20))} if op == "release" else GOOD, pins)
    game = FakeBox(homes, rng, **trouble)
    for _ in range(rng.randint(0, trouble.get("stale", 0))):
        game.meddle()
    game.page, game.picked, game.touched, game.turned = HOUSE, [], {}, -99
    return sheet, box, game, listed


def trial(seed, op, trouble=TROUBLE, proven=True):
    """随便一个仓库走一回，对一遍账。返回 (清单, 走完的 Walk, 假小屋, 不该有的事)。清单是空的返回 None。"""
    sheet, box, game, listed = some_house(random.Random(seed), op, **trouble)
    try:
        if not sheet.items:
            return None
        with mock.patch.object(hands, "PROVEN", proven):
            walk = walk_through(game, Walk(sheet, box, None, None, ICONS, nonce=passed(sheet, box)))
        for _, what, who in game.later:                     # 服务器慢半拍的，等它到账再对
            game.settle(what, who)
        return sheet, walk, game, judge(sheet, walk, game, listed)
    finally:
        box.close()


def judge(sheet, walk, game, listed):
    wrong, sent = [f"点到了「{what}」" for what in game.bad], game.steps
    if sheet.op == "release":
        if len(game.freed) > 1 or sent[LET_GO] > 1:
            wrong.append("最后那个「确认」点了不止一次")
        for batch in game.freed:
            if Counter(key for _, key in batch) != Counter(key for _, key in listed.values()):
                wrong.append("放掉的不是清单上那几只")
        if DONE in (states := [row["state"] for row in walk.rows]) and not game.steps[LET_GO] or len(states) > plan.BATCH:
            wrong.append("没放就说放了，或者一批太多")
    else:
        mine, keys = {one.id for one, _ in listed.values()}, {key for _, key in listed.values()}
        for one, key, when in game.locks:
            if when - max(game.touched.get(one.id, -99), game.turned) <= 3:
                continue                                            # 就在看完最后一眼、点下去之间，用户自己动了
            if one.id not in mine and key not in keys:
                wrong.append("点了清单以外的锁")
            if key[6]:
                wrong.append("点了锁着的")
        if sent[LOCK] > sum(row["state"] in (DONE, HOT) or "点过锁" in row["why"] for row in walk.rows):
            wrong.append("点锁的次数比说的多")
        for one, when in game.undone:
            if when - game.touched.get(one.id, -99) > 3:
                wrong.append("把锁打开了")
    for row in walk.rows:
        one, _ = listed[row["pet"]]
        there, state, met = game.homes.get((row["box"], row["slot"])), row["state"], one.id in game.touched
        if state in (WAIT, HOT) and not walk.end and state == WAIT or state == KEPT and not row["why"]:
            wrong.append("没做，没说为什么")
        if sheet.op == "release":
            if state == DONE and not game.freed or state in (WAIT, KEPT) and game.freed:
                wrong.append(f"说「{state}」，和放没放对不上")
        elif state in (DONE, THERE) and not met and not (there and there.locked):
            wrong.append(f"说「{state}」，其实没锁上")
    return wrong


class WalkTests(unittest.TestCase):
    """一条条走法。没说倒霉事的，就是一座不出岔子的假小屋。"""

    def house(self, op, homes, pins=(), blank=(), **quirk):
        """blank：仓库里没看过的几项。"""
        homes = {place: Beast(n, **looks) for n, (place, looks) in enumerate(homes.items(), 1)}
        self.sheet, self.box, self.listed = listed_in(homes, op, OFF if op == "release" else GOOD, pins, **dict.fromkeys(blank))
        self.addCleanup(self.box.close)
        self.game = FakeBox(homes, random.Random(1))
        self.game.box, self.game.quirk = 1, SimpleNamespace(**CALM | quirk)
        self.saved = []
        return self.game

    @staticmethod
    def about(step, word):
        return step.act == word if word in (LOCK, LET_GO) else word in step.note

    def before(self, word, job):
        """做到说明里有这个字的那一步之前，出一件事。"""
        do, waiting = self.game.do, [job]

        def act(step):
            if waiting and self.about(step, word):
                waiting.pop()()
            do(step)
        self.game.do = act

    def deaf(self, word):
        """说明里有这个字的那一步，游戏头一回没收到。"""
        do, waiting = self.game.do, [word]

        def act(step):
            if waiting and self.about(step, word):
                waiting.pop()
            else:
                do(step)
        self.game.do = act

    def go(self, proven=True, save=None):
        with mock.patch.object(hands, "PROVEN", proven):
            save = save or (lambda notes: self.saved.append(json.loads(json.dumps(notes))))
            walk = walk_through(self.game, Walk(self.sheet, self.box, None, None, ICONS, save, passed(self.sheet, self.box)))
        self.assertEqual([], judge(self.sheet, walk, self.game, self.listed))
        self.states = [row["state"] for row in walk.rows]
        return walk

    # ---- 放生 ----

    THREE = {(1, 2): {}, (1, 9): {"level": 5}, (3, 30): {"level": 7}, (1, 3): {"locked": True}, (3, 1): {"special": 1}, (3, 2): {"duty": "home"}}

    def test_everyone_on_the_list_and_nobody_else(self):
        game = self.house("release", self.THREE | {(1, 9): {"species": 21}}, pins=[(1, 9)])
        self.assertEqual(2, len(self.sheet.items))
        walk = self.go()
        self.assertEqual(([DONE] * 2, "", False), (self.states, walk.end, walk.stay))
        self.assertEqual([{1, 3}], [{one.id for one, _ in batch} for batch in game.freed])
        self.assertEqual({(1, 3), (1, 9), (3, 1), (3, 2)}, set(game.homes))
        self.assertEqual((1, 1), (game.steps[LET_GO], game.sent["确认放生"]))
        self.assertEqual("放掉 2 只。要接着放，先再看一遍奇波仓库。", walk.text())
        self.assertEqual((HOUSE, 0), (game.page, game.prize))
        self.assertEqual([HOT, DONE], [notes["rows"][-1]["state"] for notes in (self.saved[0], self.saved[-1])])

    def test_what_nobody_has_looked_at(self):
        """爱好、工分、家园天赋、养过没有，画面上读不到，不拦着。可是点开一看是养过的，整批停。"""
        blank = tuple(rules.MAYBE)
        self.house("release", self.THREE, blank=blank)
        self.assertEqual("", self.go().end)
        self.assertEqual([DONE] * 3, self.states)
        game = self.house("release", self.THREE, blank=blank)
        game.homes[3, 30].trained = True
        self.assertIn("养过，放了可惜", self.go().end)
        self.assertEqual([], game.freed)

    def test_until_the_last_sheet_was_seen_for_real(self):
        """PROVEN 还没放开：走到最后那张单子，点「取消」，一只都不放。"""
        game = self.house("release", self.THREE)
        walk = self.go(proven=False)
        self.assertEqual(([], 0, 1, [WAIT] * 3), (game.freed, game.steps[LET_GO], game.sent["取消"], self.states))
        self.assertEqual((HOUSE, [], False), (game.page, game.picked, walk.stay))
        self.assertIn("最后那张单子和清单一只不差。放生还没开放", walk.text())
        self.assertIn("一只都没放", walk.text())

    def test_one_that_does_not_match_stops_the_whole_batch(self):
        for name, value in dict(level=6, grade=3, aptitude=2, special=2, nickname="团团", locked=True, species=12).items():
            with self.subTest(name):
                game = self.house("release", self.THREE)
                setattr(game.homes[3, 30], name, value)             # 最后才轮到的那只变过了
                walk = self.go()
                self.assertEqual(([], 0, [WAIT] * 3), (game.freed, game.sent["放生"], self.states))         # 连放生模式都没进
                self.assertIn("和清单上的不一样", walk.end)

    def test_changed_after_it_was_opened(self):
        """逐只点开都对，进了放生模式再看，那一格变了。"""
        for name, value in dict(score=999, grade=3, aptitude=2, locked=True, species=12, special=1, duty="home").items():
            with self.subTest(name):
                game = self.house("release", self.THREE, lax=True)
                self.before("选上「石一」（第 1 间第 9 格）", lambda: setattr(game.homes[3, 30], name, value))
                walk = self.go()
                self.assertEqual(([], 0), (game.freed, game.sent["确认放生"]))
                self.assertIn("要选「石一」（第 3 间第 30 格）的时候", walk.end)

    def test_changed_after_it_was_chosen(self):
        """选好以后锁上了：按「确认放生」之前那一遍要看出来。"""
        game = self.house("release", self.THREE, lax=True)
        self.before("选上「石一」（第 3 间第 30 格）", lambda: setattr(game.homes[1, 2], "locked", True))
        walk = self.go()
        self.assertEqual(([], 0), (game.freed, game.sent["确认放生"]))
        self.assertIn("按「确认放生」之前又看了一遍，「石一」（第 1 间第 2 格）上了锁", walk.end)

    def test_one_taken_off_and_another_put_on(self):
        """全选好以后，用户点掉一只、换上总评一样的另一只：只数对，单子上的总评也对，可是换上的那只不在清单上。"""
        game = self.house("release", self.THREE | {(3, 3): {"nickname": "团团"}})
        do = game.do

        def act(step):
            if step.act == ASIDE.act and len(game.picked) == 3:
                game.picked[0] = game.homes[3, 3]
            do(step)
        game.do = act
        walk = self.go()
        self.assertEqual(([], 0), (game.freed, game.sent["确认放生"]))
        self.assertIn("「石一」（第 1 间第 2 格）没有选着", walk.end)

    def test_the_user_chose_one_more(self):
        game = self.house("release", self.THREE, lax=True)
        self.before("按「确认放生」", lambda: game.picked.append(game.homes[1, 3]))         # 就在按下去之前：单子上多了一只
        walk = self.go()
        self.assertEqual([], game.freed)
        self.assertIn("单子上看到 4 只，清单是 3 只", walk.end)

    def test_the_user_swapped_one_for_another(self):
        game = self.house("release", self.THREE, lax=True)
        self.before("按「确认放生」", lambda: game.picked.__setitem__(0, game.homes[3, 1]))
        game.homes[3, 1].score = 777
        walk = self.go()
        self.assertEqual([], game.freed)
        self.assertIn("单子上的总评和清单对不上", walk.end)

    def test_the_sheet_is_in_the_same_order_as_the_boxes(self):
        """总评一个挨一个对，不是凑齐了就算。"""
        game = self.house("release", {(1, 1): {"score": 510}, (2, 1): {"score": 520}})
        game.scores = lambda: (520, 510)
        self.assertIn("单子上的总评和清单对不上", self.go().end)
        self.assertEqual([], game.freed)

    def test_no_badge_no_choice(self):
        """「已选」加了一，那一格左上角却没有「－」：选上的不知道是谁，停。"""
        game, real = self.house("release", self.THREE), FakeBox.shelf
        game.shelf = lambda slots=(): (seen := real(game, slots)) and hands.replace(seen, minus=dict.fromkeys(slots, False))
        walk = self.go()
        self.assertEqual(([], [(1, 2)]), (game.freed, game.taps))
        self.assertIn("没看到选上的「－」", walk.end)

    def test_nothing_gained_nothing_written_down(self):
        """没看到「获得」就不敢说放掉了：名额照旧占着，请他重新看一遍。"""
        game = self.house("release", self.THREE, prize="没有")
        walk = self.go()
        self.assertEqual((1, [HOT] * 3), (len(game.freed), self.states))
        self.assertIn("一直没看到「获得」", walk.end)

    def test_one_more_is_missing(self):
        """放完一数，少的不止清单上那几格：那一间不记账。"""
        game = self.house("release", self.THREE)
        self.before(LET_GO, lambda: game.homes.pop((1, 3)))
        walk = self.go()
        self.assertEqual([HOT, HOT, DONE], self.states)
        self.assertIn("放掉 1 只。点过最后那个「确认」，有 2 只没看清放没放成", walk.text())

    def test_no_second_click_when_it_is_not_clear_whether_the_first_one_worked(self):
        """点完那一格「已选」一直看不清：再点一下也许正好把它点掉，所以不点，停下。"""
        game = self.house("release", self.THREE)
        real = game.shelf

        def shelf(slots=()):
            seen = real(slots)
            return hands.replace(seen, count=None) if seen and game.picked else seen
        game.shelf = shelf
        walk = self.go()
        self.assertEqual(([], [(1, 2)]), (game.freed, game.taps))
        self.assertIn("看不清选了几只", walk.end)

    def test_the_user_left_just_before_the_yellow_button(self):
        """平时的样子下，黄条那一片是「喂食」。点的那一处要正好躲开它。"""
        game = self.house("release", self.THREE)

        def leave():
            game.page, game.picked = HOUSE, []
        self.before("按「确认放生」", leave)
        walk = self.go()
        self.assertEqual(([], []), (game.freed, game.bad))
        self.assertIn("没看到要放哪几只的单子", walk.end)

    def test_changing_boxes_throws_the_choice_away(self):
        game = self.house("release", self.THREE, keep=False)
        walk = self.go()
        self.assertEqual([], game.freed)
        self.assertIn("游戏写着选了 0 只，应该是 2 只", walk.end)

    def test_a_reminder_on_the_last_sheet(self):
        game = self.house("release", {(1, 1): {"level": 31}, (1, 2): {}})
        walk = self.go()
        self.assertEqual(([], 1), (game.freed, game.sent["取消"]))
        self.assertIn(f"游戏提醒说「{NOTICE}{LINE}」", walk.end)

    def test_buttons_the_other_way_round(self):
        """两个按钮的位置和别的框不一样，就不知道哪个是哪个。"""
        for where in ({"确认": SHEET["取消"], "取消": SHEET["确认"]}, {"取消": SHEET["取消"], "确认": (980, 700, 1220, 750)}):
            with self.subTest(where), mock.patch.dict(SHEET, where):
                game = self.house("release", self.THREE)
                self.assertIn("两个按钮的位置不对劲", self.go().end)
                self.assertEqual([], game.freed)

    def test_the_game_asks_something_it_may_ask(self):
        game = self.house("release", self.THREE)
        self.before("选上「石一」（第 1 间第 9 格）", lambda: setattr(game, "ask", LOCKED))
        walk = self.go()
        self.assertEqual(([], 1, 0, False), (game.freed, game.sent["取消"], game.sent["游戏问的确认"], walk.stay))
        self.assertIn(f"游戏问「提示{LOCKED}」", walk.end)

    def test_asked_to_unlock_instead_of_the_last_sheet(self):
        """按了「确认放生」，出来的却是问要不要解锁的那个框：点「取消」，不点「确认」。"""
        game = self.house("release", self.THREE)
        game.open_sheet = lambda: setattr(game, "ask", LOCKED)
        walk = self.go()
        self.assertEqual(([], 0, 1, 0), (game.freed, game.steps[LET_GO], game.sent["取消"], game.sent["游戏问的确认"]))
        self.assertIn("没看到要放哪几只的单子", walk.end)

    def test_a_box_never_seen_before_is_left_alone(self):
        for op, word in (("release", "点开"), ("release", "选上"), ("release", "按「确认放生」"), ("lock", "点开"), ("lock", LOCK)):
            with self.subTest((op, word)):
                game = self.house(op, dict.fromkeys(((1, 1), (1, 2)), {"special": int(op == "lock")}))
                self.before(word, lambda: setattr(game, "ask", STRANGE))
                walk = self.go()
                self.assertEqual((0, 0, STRANGE, True), (game.sent["取消"], game.sent["游戏问的确认"], game.ask, walk.stay))
                self.assertIn("没见过的框，上面写着「提示与服务器的连接已断开，是否重新连接？」", walk.end)

    def test_refused_in_passing(self):
        game = self.house("release", {(1, 1): {}, (1, 2): {}}, tag=False)
        game.homes[1, 2].duty = "home"
        game.cell = lambda slot, cell=game.cell: hands.replace(cell(slot), tag=Seen("", .97))          # 格子上没有标出来
        self.assertRegex(self.go().end, "游戏(写着选了 1 只，应该是 2 只|说不可放生)")
        self.assertEqual([], game.freed)

    def test_the_last_click_is_never_repeated(self):
        game = self.house("release", self.THREE)
        self.deaf(LET_GO)
        walk = self.go()
        self.assertEqual((1, [], [HOT] * 3, True), (game.steps[LET_GO], game.freed, self.states, walk.stay))
        self.assertIn("单子还停在那里", walk.text())
        self.assertIn("有 3 只没看清放没放成", walk.text())

    def test_the_sheet_closed_while_writing_it_down(self):
        """落盘的那一下，用户自己点了「取消」：单子没了，最后那一下就不点。"""
        game = self.house("release", self.THREE)

        def slow(notes):
            if notes["rows"][0]["state"] == HOT:
                game.sheet = None
        walk = self.go(save=slow)
        self.assertEqual((0, [], [WAIT] * 3), (game.steps[LET_GO], game.freed, self.states))
        self.assertIn("要点「确认」的时候画面变了", walk.end)

    def test_the_local_list_takes_it_for_someone_else(self):
        for found in (None, 999):
            game = self.house("release", self.THREE)
            with self.subTest(found), mock.patch.object(self.box, "detail", return_value=found):
                self.assertIn("认成了另一只", self.go().end)
                self.assertEqual([], game.freed)

    def test_stuck_right_after_the_last_click(self):
        game = self.house("release", self.THREE)
        self.before(LET_GO, lambda: setattr(game, "stuck", 10 ** 6))
        walk = self.go()
        self.assertEqual((1, [HOT] * 3, True), (game.steps[LET_GO], self.states, walk.stay))
        self.assertIn("画面停住了", walk.end)

    def test_the_rest_moved_up(self):
        """放完以后后面的往前补，那一格又有了奇波：看不出放没放成，照实说，不说成没放。"""
        game = self.house("release", {(1, 1): {}, (1, 2): {"locked": True}, (1, 3): {"locked": True}}, shift=True)
        walk = self.go()
        self.assertEqual((1, [HOT]), (len(game.freed), self.states))
        self.assertIn("有 1 只没看清放没放成，请重新看一遍奇波仓库", walk.text())

    def test_a_slow_server(self):
        game = self.house("release", self.THREE)
        game.late = lambda: 30
        self.assertEqual("", self.go().end)
        self.assertEqual([DONE] * 3, self.states)

    def test_marked_while_working(self):
        """做到一半，用户在界面上标了「别动」。标的是同种的另一只也一样：分不清哪只是它标过的，就都不放。"""
        for word in ("进放生模式", "选上「石一」（第 3 间第 30 格）", "按「确认放生」"):
            with self.subTest(word):
                game = self.house("release", self.THREE)
                self.before(word, lambda: self.box.pin(self.sheet.items[0].pet))
                walk = self.go()
                self.assertEqual(([], word != "进放生模式"), (game.freed, bool(game.sent["确认放生"])))       # 早一步看得出来的，就不走到最后
                self.assertRegex(walk.end, "你标了别动|和你标过的那只.*分不清")

    def test_nothing_is_let_go_when_it_cannot_be_written_down(self):
        def full(notes):
            raise OSError("盘满了")
        for op, last in (("release", LET_GO), ("lock", LOCK)):
            with self.subTest(op):
                game = self.house(op, {(1, 1): {"special": int(op == "lock")}})
                walk = self.go(save=full)
                self.assertEqual((0, [WAIT]), (game.steps[last], self.states))
                self.assertIn("记不下做到哪了", walk.end)

    # ---- 上锁 ----

    RARE = {(1, 2): {"special": 1}, (1, 9): {"special": 2, "level": 5}, (3, 30): {"special": 4}, (1, 3): {}, (3, 1): {"special": 1, "locked": True}}

    def test_everyone_gets_locked(self):
        game = self.house("lock", self.RARE)
        walk = self.go()
        self.assertEqual(([DONE] * 3, "", False, 3), (self.states, walk.end, walk.stay, game.steps[LOCK]))
        self.assertEqual({(1, 2), (1, 9), (3, 30), (3, 1)}, {place for place, one in game.homes.items() if one.locked})
        self.assertEqual("锁好 3 只。", walk.text())
        self.assertEqual({True}, {self.box.pet(item.pet).known("locked") for item in self.sheet.items})        # 记回本机清单

    def test_already_locked(self):
        game = self.house("lock", self.RARE)
        game.homes[1, 9].locked = True
        walk = self.go()
        self.assertEqual([DONE, THERE, DONE], self.states)
        self.assertEqual("锁好 2 只。本来就锁着的 1 只。", walk.text())

    def test_locked_by_the_user_a_moment_ago(self):
        """点开的时候还没锁，记「要点它了」落盘的那一下，用户自己锁上了：再点就打开了。"""
        game = self.house("lock", self.RARE)

        def slow(notes):
            if notes["rows"][0]["state"] == HOT:
                game.homes[1, 2].locked = True
        walk = self.go(save=slow)
        self.assertEqual(([], 0, True), (game.undone, game.steps[LOCK], game.homes[1, 2].locked))
        self.assertIn("要点「石一」（第 1 间第 2 格）的锁，画面变了", walk.end)

    def test_the_lock_waits_until_the_picture_moves_again(self):
        """落盘以后只来了一张新的，画面又停住了：停着的时候不点，缓过来看清了再点。"""
        game, still = self.house("lock", {(1, 1): {"special": 1}}), []
        do, tick = game.do, game.tick

        def ticked():
            hot = self.saved and self.saved[-1]["rows"][0]["state"] == HOT
            if hot and not still:
                still.append(tick())
                game.stuck = 5
                return still[0]
            return tick()

        def act(step):
            self.assertFalse(step.act == LOCK and game.stuck)
            do(step)
        game.tick, game.do = ticked, act
        self.assertEqual("锁好 1 只。", self.go().text())

    def test_the_same_slot_in_another_box(self):
        """正要点开的时候用户换了间：那边同一格上是一模一样的另一只，不能当成是它。"""
        for op, special in (("lock", 1), ("release", 0)):
            with self.subTest(op):
                game = self.house(op, dict.fromkeys(((1, 2), (3, 2)), {"special": special}))
                self.before("点开「石一」（第 1 间第 2 格）", lambda: setattr(game, "box", 3))
                walk = self.go()
                self.assertEqual((0, [WAIT, WAIT]), (game.steps[LOCK] + game.steps[LET_GO], self.states))
                self.assertIn("没能点开「石一」（第 1 间第 2 格）", walk.end)

    def test_one_click_each_no_matter_what(self):
        game = self.house("lock", self.RARE)
        self.deaf(LOCK)                                             # 头一只那一下游戏没收到
        walk = self.go()
        self.assertEqual(([KEPT, DONE, DONE], 3), (self.states, game.steps[LOCK]))
        self.assertIn("「石一」（第 1 间第 2 格）没做：点过锁，没看到锁上。", walk.text())

    def test_a_lock_that_took_its_time(self):
        """头一只很久才锁上：做完别的再回来看，看到了才说锁好。"""
        game = self.house("lock", self.RARE)
        game.late = lambda first=[40]: first.pop() if first else 0
        self.assertEqual("锁好 3 只。", self.go().text())
        self.assertEqual(3, game.steps[LOCK])

    def test_two_in_a_row_without_a_result(self):
        game = self.house("lock", self.RARE)
        game.late = lambda: 10 ** 6
        walk = self.go()
        self.assertEqual(([HOT, HOT, WAIT], 2), (self.states, game.steps[LOCK]))
        self.assertIn("点了两只的锁，都看不出锁没锁上", walk.end)

    def test_someone_else_is_there_now(self):
        game = self.house("lock", self.RARE)
        game.homes[1, 9].species = 21
        walk = self.go()
        self.assertEqual(([DONE, WAIT, WAIT], 1), (self.states, game.steps[LOCK]))
        self.assertIn("那一格上现在是另一只，物种和清单上的不一样。仓库变过了", walk.end)

    def test_grown_since_then(self):
        """升了级，多半还是它，可是说不死：这一只先不锁，别的照做。"""
        game = self.house("lock", self.RARE)
        game.homes[1, 9].level = 8
        walk = self.go()
        self.assertEqual([DONE, KEPT, DONE], self.states)
        self.assertIn("没做：等级和清单上的不一样。", walk.text())

    def test_the_place_is_empty(self):
        for op in ("lock", "release"):
            with self.subTest(op):
                game = self.house(op, self.RARE if op == "lock" else self.THREE)
                del game.homes[1, 9]
                walk = self.go()
                self.assertIn("（第 1 间第 9 格）那一格现在是空的", walk.end)
                self.assertFalse(game.freed)

    def test_the_two_views_of_the_lock_must_agree(self):
        """没有看到一把没锁的锁，就不点。"""
        for value in (True, None):
            with self.subTest(value):
                game = self.house("lock", {(1, 1): {"special": 1}})
                game.lock = lambda: Seen(value, .97)
                walk = self.go()
                self.assertEqual(([KEPT], 0), (self.states, game.steps[LOCK]))
                self.assertIn("锁没看清", walk.text())

    def test_marked_ones_are_left_alone(self):
        game = self.house("lock", self.RARE)
        self.before("点开「石一」（第 1 间第 9 格）", lambda: self.box.pin(self.sheet.items[1].pet))
        self.assertIn("没做：你标了别动。", self.go().text())
        self.assertEqual(2, game.steps[LOCK])

    # ---- 两种都一样的 ----

    def test_from_wherever_it_was_left(self):
        for page, box in ((RELEASE, 1), (HOUSE, 20), (RELEASE, 5)):
            with self.subTest((page, box)):
                game = self.house("release", self.THREE)
                game.page, game.box = page, box
                self.assertEqual("", self.go().end)

    def test_a_click_the_game_ignored_is_tried_again(self):
        for word in ("点开", "进放生模式", "选上", "换到第", "退出放生模式"):
            with self.subTest(word):
                self.house("release", self.THREE)
                self.deaf(word)
                self.assertEqual("", self.go().end)
                self.assertEqual([DONE] * 3, self.states)

    def test_the_user_took_over(self):
        for op, homes in (("release", self.THREE), ("lock", self.RARE)):
            with self.subTest(op):
                game = self.house(op, homes)
                self.before("点开「石一」（第 1 间第 9 格）", lambda: setattr(game, "page", RELEASE))
                self.go()
                self.assertFalse(game.freed)

    def test_the_user_went_into_the_other_mode_between_two(self):
        """做完一只、去点下一只之前，小屋已经在放生模式了：点下去就是选中一只要放的，所以先看清是哪种样子。"""
        game = self.house("lock", self.RARE)
        self.before("看做成了没有", lambda: setattr(game, "page", RELEASE))
        walk = self.go()
        self.assertEqual([], game.taps)
        self.assertIn("奇波小屋忽然进了放生模式，不是软件点的", walk.end)

    def test_a_list_from_before(self):
        """清单上的那只，本机清单里已经没有了：游戏里一下都不动。"""
        game = self.house("lock", self.RARE)
        self.box.wipe()
        walk = self.go()
        self.assertEqual((hands.CHANGED, 0), (walk.end, sum(game.sent.values())))

    def test_a_release_that_never_passed_the_gate(self):
        """没过 plan.accept 的放生清单，名额没占上，一下都不动；别的清单根本不接。"""
        game = self.house("release", self.THREE)
        with mock.patch.object(hands, "PROVEN", True):
            walk = walk_through(game, Walk(self.sheet, self.box, None, None, ICONS, nonce="没过的"))
        self.assertEqual((0, 0), (sum(game.sent.values()), game.steps[LET_GO]))
        self.assertIn("还没过最后那一关", walk.text())
        for op in ("mark", "relocate"):
            with self.assertRaises(ValueError):
                Walk(hands.replace(self.sheet, op=op), self.box, None, None, ICONS)

    def test_the_same_reason_is_told_once(self):
        states = [(KEPT, "锁没看清")] * 5 + [(KEPT, "你标了别动"), (DONE, "")]
        rows = [dict(pet=n, name="石一", box=1, slot=n, state=state, why=why) for n, (state, why) in enumerate(states, 1)]
        self.house("lock", self.RARE)
        walk = Walk(self.sheet, self.box, None, None, ICONS)
        walk.rows = rows
        self.assertEqual("锁好 1 只。「石一」（第 1 间第 1 格）、「石一」（第 1 间第 2 格）、「石一」（第 1 间第 3 格）等 5 只没做：锁没看清。「石一」（第 1 间第 6 格）没做：你标了别动。", walk.text())

    def test_a_picture_that_never_moves_again(self):
        for op, homes in (("release", self.THREE), ("lock", self.RARE)):
            with self.subTest(op):
                game = self.house(op, homes)
                self.before("点开「石一」（第 1 间第 9 格）", lambda: setattr(game, "stuck", 10 ** 6))
                walk = self.go()
                self.assertEqual((hands.STUCK, True), (walk.end, walk.stay))
                self.assertEqual(1 + (op == "lock"), game.steps["点"] + game.steps[LOCK] - 1)          # 停住以后，一下都没再点

    def test_what_happened_is_told_after_a_power_cut(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "hands.json"
            self.assertEqual("", hands.story(path))
            for op, rows, words in (("lock", (DONE, DONE, HOT), "锁好 2 只。「石一」（第 1 间第 1 格）点过锁，没看到锁没锁上。"),
                                    ("release", (HOT, HOT), "点过最后那个「确认」，有 2 只没看清放没放成"),
                                    ("release", (WAIT,), "一只都没放。"), ("lock", (KEPT,), "一只都没锁。")):
                rows = [dict(pet=1, name="石一", box=1, slot=1, state=state, why="") for state in rows]
                path.write_text(json.dumps({"at": "2027-01-15 16:00:00", "op": op, "rows": rows}, ensure_ascii=False), encoding="utf-8")
                self.assertIn(f"2027-01-15 16:00:00 那一回，{words}", hands.story(path))
            path.write_text("写坏了", encoding="utf-8")
            with self.assertLogs(hands.logger, "WARNING"):
                self.assertEqual("", hands.story(path))


class ManyHousesTests(unittest.TestCase):
    """会丢点击、卡住、弹框、认错字，用户半路插手，游戏不拦。放错、锁错、点到别的按钮、说假话，一次都不许有。"""

    def many(self, op, seeds, trouble=TROUBLE):
        done = listed = 0
        for seed in seeds:
            if one := trial(seed, op, trouble):
                sheet, walk, game, wrong = one
                self.assertEqual([], wrong, (seed, walk.end, walk.rows))
                listed += len(sheet.items)
                done += sum(row["state"] == DONE for row in walk.rows)
        return done, listed

    def test_release(self):
        done, listed = self.many("release", range(150))
        self.assertGreater(done, 40)

    def test_lock(self):
        done, listed = self.many("lock", range(100))
        self.assertGreater(done / listed, .6)

    def test_without_trouble_everything_gets_done(self):
        for op in ("release", "lock"):
            for seed in range(60):
                if one := trial(seed, op, {"lag": 2}):
                    sheet, walk, game, wrong = one
                    self.assertEqual([], wrong, seed)
                    if op == "release" and max(walk.pets[item.pet].known("level") for item in sheet.items) > 30 or not game.quirk.keep and walk.end:
                        self.assertRegex(walk.end, "高等级奇波|只，应该是", seed)              # 单子上多一句提醒；换间就把选好的清掉
                    else:
                        self.assertEqual("", walk.end, seed)
                        self.assertLessEqual({row["state"] for row in walk.rows}, {DONE, HOT} if game.quirk.shift else {DONE}, seed)

    def test_never_past_the_last_sheet_yet(self):
        for seed in range(40):
            if one := trial(seed, "release", {"lag": 2}, proven=False):
                self.assertEqual(([], 0, []), (one[2].freed, one[2].steps[LET_GO], one[3]), seed)


class Painted(FakeBox):
    """同一座假小屋，这回真的画出来、用真的读法去读。奇波只画「石二」，资质最低那档。"""

    def __init__(self, homes):
        super().__init__(homes, random.Random(1))
        self.words, self.kept = tool.Words(), (None, None)
        self.box, self.quirk = 1, SimpleNamespace(**CALM)

    def ocr(self, part):
        return self.words.read(part)

    def boxes(self, frame):
        """整屏一块一块的字：画的时候每句话的开头是一小块紫的。"""
        spots = cv2.connectedComponentsWithStats((np.abs(frame.astype(int) - self.words.MARK).max(-1) < 60).astype(np.uint8))[2][1:]
        return [SimpleNamespace(name=self.words.read(frame[y:y + h, x:x + 26]), x=x, y=y, width=24, height=h)
                for x, y, _, h, area in spots if area >= 8]

    def frame(self):
        if self.kept[0] != self.shot:
            self.kept = self.shot, self.draw()
        return self.kept[1]

    def draw(self):
        words, release = self.words, self.page == RELEASE
        here = {slot: one for (box, slot), one in self.homes.items() if box == self.box}
        pets = {slot: reading.pet(reading.SECOND, one.grade, 2, locked=one.locked, score=one.score, tag="特殊" if release and one.special else None)
                for slot, one in here.items()}
        one, more = self.right, {}
        if one and self.opened and not release:
            detail = dict(letter=one.grade, score=one.score, name="石二", level=f"{one.level}/50", marks=(0,) if one.special else (),
                          factors=reading.bars(71))
            more = dict(opened=self.opened, light=one.locked, detail=detail)
        frame, _ = shot(pets, self.page, self.box, len(self.picked) if release else None, [slot for slot, one in here.items() if one in self.picked],
                        words=words, **more)
        if self.covered:
            frame = (frame * .3).astype(np.uint8)
            rows = [("提示", (580, 437)), (self.ask, (960, 530))]
            if self.prize:
                rows = [("获得", (960, 351)), ("点击下方空白处关闭", (960, 809))]
            elif self.sheet:
                rows = [(LINE, (1282, 766))]
                write_sheet(frame, words, self.scores())
            for text, (x, y) in rows:
                words.put(frame, text, x, y)
            for name, (left, top, right, bottom) in ({} if self.prize else SHEET if self.sheet else ASK).items():
                words.put(frame, name, (left + right) / 2 - 12, (top + bottom) / 2)
        return frame


class PaintedTests(unittest.TestCase):
    """从画面到动手，一整趟都用真的读法。"""

    def go(self, op, homes):
        homes = {place: Beast(n, species=12, score=reading.score(reading.SECOND, 2), **looks) for n, (place, looks) in enumerate(homes.items(), 1)}
        known = dict.fromkeys(rules.MAYBE) | dict(potentials=[5] * 6, factors=[71])
        sheet, box, _ = listed_in(homes, op, OFF if op == "release" else GOOD, facts=FACTS, **known)
        self.addCleanup(box.close)
        game = Painted(homes)
        with mock.patch.object(hands, "PROVEN", True):
            walk = Walk(sheet, box, game.ocr, game.boxes, ICONS, nonce=passed(sheet, box))
            steps = walk.steps()
            step = next(steps)
            for _ in range(200):
                game.steps[step.act] += 1
                game.do(step)
                new = game.tick()
                try:
                    step = steps.send((game.frame(), new))
                except StopIteration:
                    return walk, game
        self.fail(f"走了 200 步还没完：{step}")

    def test_lock(self):
        walk, game = self.go("lock", {(1, 8): {"special": 2}, (1, 9): {}})
        self.assertEqual(("锁好 1 只。", [], 1), (walk.text(), game.bad, game.steps[LOCK]))
        self.assertEqual({(1, 8)}, {place for place, one in game.homes.items() if one.locked})

    def test_release(self):
        walk, game = self.go("release", {(1, 8): {"level": 3}, (1, 9): {"special": 2}, (1, 10): {"locked": True}})
        self.assertEqual(("放掉 1 只。要接着放，先再看一遍奇波仓库。", []), (walk.text(), game.bad))
        self.assertEqual({(1, 9), (1, 10)}, set(game.homes))


class ToolTests(unittest.TestCase):
    """拿新截图核对用的 tools/check_petbox_hands.py：说得出认成了什么、会不会点。"""

    def test_says_what_it_sees(self):
        pets, words = {5: drawn(), 6: drawn(letter=5)}, tool.Words()
        for n, line in enumerate(("已选 0，选着的格子：没有", "已选 1，选着的格子：5")):
            frame, _ = shot(pets, RELEASE, chosen=n, picked=(5,)[:n], words=words)
            self.assertEqual(["第 1 间，放生的样子，有 2 只", "没有弹框", line], check_petbox_hands.tell(frame, words.read, lambda frame: [], FACTS, ICONS))
        self.assertIn("名字后面那把锁：没锁", check_petbox_hands.tell(*shot(pets, light=False, words=words), lambda frame: [], FACTS, ICONS))

    def test_says_what_it_would_do_with_a_box(self):
        for rows, end in ((((LINE, .5, .2), NO, YES), ("最后那张单子：看到 1 只，总评 [512]。没有多余的提醒", f"认得（{hands.FINAL}），会点「取消」")),
                          (((NOTICE + LINE, .5, .2), NO, YES), ("最后那张单子：看到 1 只，总评 [512]。多了「注意、高等级」，不放", f"认得（{hands.FINAL}），会点「取消」")),
                          (((STRANGE, .5, .2), NO, YES), ("没见过，一下都不点",))):
            self.assertEqual(end, tuple(check_petbox_hands.asked(said(*rows), (512,))[2:]))
        self.assertEqual(["没有弹框，飘着一句「不可放生」"], check_petbox_hands.asked(said(("该奇波正在家园中，不可放生", .5, .2))))


def plain(text):
    return re.sub(r"「[^」]*」|\d+", "…", text)


def report(times, first=0, op="release"):
    """跑很多回，说清楚：放错、锁错、点错几次，没做完的停在哪。"""
    count, states, whys, ends, sent = Counter(), Counter(), Counter(), Counter(), Counter()
    for seed in range(first, first + times):
        if (one := trial(seed, op)) is None:
            count["清单是空的"] += 1
            continue
        sheet, walk, game, wrong = one
        count["走了几回"] += 1
        count["清单上的"] += len(sheet.items)
        count["不该有的事"] += len(wrong)
        count["放掉的批数"] += len(game.freed)
        for text in wrong:
            print(seed, text)
        states.update(row["state"] for row in walk.rows)
        whys.update(plain(row["why"]) for row in walk.rows if row["state"] == KEPT)
        ends[plain(walk.end) or "走完了"] += 1
        sent += game.sent
    for name, rows in ((op, count), ("每一只", states), ("没做的缘故", whys), ("怎么结束的", ends), ("点到了什么", sent)):
        print(name, *(f"\n  {n:6d}  {what}" for what, n in rows.most_common(40)))


if __name__ == "__main__":
    if sys.argv[1:2] and sys.argv[1].isdigit():
        report(*map(int, sys.argv[1:3]), *sys.argv[3:4])
    else:
        unittest.main()
