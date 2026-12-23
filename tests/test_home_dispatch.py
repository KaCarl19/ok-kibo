"""家园派驻动手那一半：认派驻页、清单和先后、凭证、记账和换回去、一处一处换。

画面是画出来的，借 test_home_read 的小图和假认字；位置照真图量到的写，不从被测代码里取。
走法用只有数据的假家园试：规则照派驻页自己的代码写，会丢点击、会卡住、会弹框、会认错字，用户也会半路插手。
python -m tests.test_home_dispatch 600 跑六百个家园，每个换过去再换回来，报告派错几次、点到别的按钮几次、没做完的停在哪。
"""
import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import random
import re
import sys
import tempfile
import unittest
from unittest import mock

import cv2

from src.kibo.home import dispatch, read
from src.kibo.home.assign import Goal, plan
from src.kibo.home.dispatch import ASKING, CANCEL, DONE, HOT, KEPT, PUT, STATION, THERE, WAIT, Ask, Board, Cell, Spot, Walk, offer
from src.kibo.home.model import read_home
from src.kibo.home.read import DETAIL, HOME, HUB, LABOR, LIST, Tile
from tests.test_home_read import DATA, ICONS, Page, crew_page, detail_page, hub_page, list_page

NAMES = {key: kind.name for key, kind in DATA.buildings.items()}


# ---- 画出来的派驻页 ----

def hammer(image, x, y):
    """奇波正中在 (x, y) 时，右上角的小锤子。"""
    def at(dx, dy):
        return round(x + dx), round(y + dy)
    cv2.line(image, at(40, -9), at(44, -5), (76, 82, 98), 2)
    cv2.line(image, at(36, -10), at(39, -12), (29, 27, 40), 3)
    cv2.circle(image, at(35, -13), 3, (72, 67, 76), -1)
    cv2.circle(image, at(39.5, -18), 4, (134, 131, 131), -1)


def station_page(rows=(((4, 60), (0, 57)),), picked=(0, 0), here=None, working=(), button="精确派驻", title="砍树点", labor=3, who=None, score=None, slide=0, right=None):
    """rows：一行一行的 (第几张小图, 评分)，空位写 None。picked、here、working 是 (第几行, 第几格)。who、score：右边纸上的，不写就是选中的那只。"""
    shot, word = Page(), DATA.labors[labor]
    shot.image[231:917, 330:1040] = 229, 235, 242
    shot.text(f"奇波管理手册·{word}", 676, 208, 60)
    shot.text(f"~{title}的派驻~", 1210, 187, 60)
    shot.text(right or word, 1200, 542)
    whole = shot.image.copy()
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            x, y = 396.5 + 138.3 * c, 296.4 + 146.7 * r - slide
            if cell is None or not 170 < y < 1000:
                continue
            if (r, c) == picked:
                shot.image[round(y - 48):round(y + 56), round(x - 66):round(x + 66)] = 246, 241, 200
            shot.pet(cell[0], x, y, 1.92, frame=3 if (r, c) == picked else 0)
            if (r, c) in working:
                hammer(shot.image, x, y)
            if (r, c) == here:
                shot.text("当前放置", x, y + 48, 60, 12)
            shot.label(labor, cell[1], x - 29, y + 68.5, .384, 32)
    shot.image[:231], shot.image[917:] = whole[:231], whole[917:]           # 格子只在这一块里露出来
    chosen = rows[picked[0]][picked[1]] if picked else (None, None)
    if (who if who is not None else chosen[0]) is not None:
        shot.pet(who if who is not None else chosen[0], 1482, 325, 2.4, frame=5, turn=1)
    shot.text("工种评分", 1508, 548)
    shot.text(str(score if score is not None else chosen[1]), 1566, 549)
    shot.image[842:902, 1138:1570] = (112, 215, 243) if button == "精确派驻" else (52, 50, 50)
    shot.text(button, 1354, 871, 60)
    read_all = shot.ocr         # 真图上，一整行的长条里只有末尾几个小字，认字的就当没有
    shot.ocr = lambda part: read_all(part).replace("当前放置", "" if part.shape[1] > 8 * part.shape[0] else "当前放置")
    return shot


def bubble(shot, x, y):
    cv2.circle(shot.image, (x, y), 26, (227, 253, 253), -1)
    cv2.circle(shot.image, (x, y), 21, (79, 134, 113), -1)


def look(reader, shot, **more):
    return reader(shot.image, shot.ocr, ICONS, **more)


class StationTests(unittest.TestCase):
    def test_everything_on_the_page(self):
        board = look(dispatch.read_station, station_page([[(4, 60), (0, 57), (1, 51)]], picked=(0, 0), here=(0, 2), working={(0, 1), (0, 2)}))
        self.assertEqual((board.kind, board.labor, board.key, board.button), (2, "砍树", (5, False, 60), PUT))
        self.assertEqual([cell and (*cell.key, cell.labor, cell.working, cell.here, cell.picked) for cell in board.cells[0]],
                         [(5, False, 60, 3, False, False, True), (1, False, 57, 3, True, False, False), (2, False, 51, 3, True, True, False), None, None])
        x, y = board.cells[0][1].at
        self.assertAlmostEqual(x, 534.8 / 1920, places=3)
        self.assertAlmostEqual(y, 296.4 / 1080, places=3)

    def test_only_one_cell_is_read_for_the_last_look(self):
        shot = station_page([[(4, 60), (0, 57), (1, 51)], [(5, 40), (6, 33)]], picked=(1, 1), working={(0, 1)}, title="水晶台", labor=4)
        board = look(dispatch.read_station, shot)
        one = next(cell for cell in board.pets if cell.picked)
        self.assertEqual((one.species, one.special, one.score), (1, True, 33))
        last = look(dispatch.read_station, shot, only=one.at)
        self.assertEqual([cell.key for cell in last.pets], [one.key])
        self.assertEqual(replace(last, cells=()), replace(board, cells=()))

    def test_the_last_look_works_on_every_cell_wherever_the_page_stopped(self):
        """量出来的位置差半个像素，那一格不能就读不到了。"""
        for slide in (0, 1.6):
            shot = station_page([[(4, 60), (0, 57)], [(1, 51), (5, 40)]], picked=(0, 0), slide=slide)
            for cell in look(dispatch.read_station, shot).pets[::3]:
                for off in (-2, 0, 2):
                    at = cell.at[0], cell.at[1] + off / 1080
                    with self.subTest(slide=slide, cell=cell.score, off=off):
                        self.assertEqual(look(dispatch.read_station, shot, only=at).pets, [cell])

    def test_after_dragging(self):
        rows = [[(4, 10 + 5 * r + c) for c in range(5)] for r in range(7)]
        for slide in (0, 60, 293, 400):
            with self.subTest(slide=slide):
                board = look(dispatch.read_station, station_page(rows, picked=None, slide=slide, who=4, score=10))
                scores = [cell.score for cell in board.pets]
                self.assertGreaterEqual(len(scores), 15)
                self.assertEqual(scores, list(range(scores[0], scores[0] + len(scores))))

    def test_a_cell_blown_up_by_the_mouse_is_not_guessed(self):
        """鼠标停着的那一格会放大一圈。"""
        shot = station_page([[None, (0, 57)]], picked=(0, 1))
        shot.pet(4, 396.5, 294, 2.02)
        shot.label(3, 60, 366, 368, .4, 32)
        self.assertEqual([cell and cell.species for cell in look(dispatch.read_station, shot).cells[0][:2]], [None, 1])

    def test_what_does_not_agree_stays_empty(self):
        self.assertIsNone(look(dispatch.read_station, station_page(right="挖晶")).labor)
        self.assertEqual(look(dispatch.read_station, station_page(score="6o")).score, None)
        self.assertEqual(look(dispatch.read_station, station_page(button="派驻")).button, "")
        self.assertEqual(look(dispatch.read_station, station_page(button="取消精确派驻")).button, CANCEL)
        shot = station_page()
        shot.image[842:902, 1138:1240] = 52, 50, 50                 # 字是「精确派驻」，底色却不是黄的
        self.assertEqual(look(dispatch.read_station, shot).button, "")

    def test_bigger_window_reads_the_same(self):
        shot = station_page([[(4, 60), (0, 57)]], here=(0, 0), working={(0, 0)})
        board = look(dispatch.read_station, shot)
        shot.image = cv2.resize(shot.image, (2560, 1440), interpolation=cv2.INTER_LINEAR)
        again = look(dispatch.read_station, shot)
        self.assertEqual([(cell.key, cell.working, cell.here, cell.picked) for cell in board.pets], [(cell.key, cell.working, cell.here, cell.picked) for cell in again.pets])
        self.assertEqual((again.kind, again.key, again.button), (board.kind, board.key, board.button))


class PageTests(unittest.TestCase):
    def test_which_page(self):
        ask = Page()
        ask.text("提示", 577, 438)
        home = Page()
        home.text("家园中枢", 1784, 727, 60)
        home.text("离开家园", 1784, 802, 60)
        for shot, name in ((station_page(), STATION), (ask, ASKING), (detail_page(), DETAIL), (list_page({}), LIST), (hub_page(), HUB), (crew_page(), LABOR),
                           (home, HOME), (Page("背包"), None), (Page(), None)):
            with self.subTest(name=name):
                self.assertEqual(look(dispatch.where, shot), name)
        nameless = Page()
        bubble(nameless, 159, 453)
        self.assertEqual(look(dispatch.where, nameless), DETAIL)
        self.assertIsNone(dispatch.where(None, None, ICONS))

    def test_the_bubble_is_looked_for_not_assumed(self):
        """采集、加工、锻造三种详情页，绿气泡和它周围的东西挪在三个地方。"""
        for x, y, gap, title in ((395, 295, 56, (150, 191)), (271, 343, 63, (150, 191)), (159, 453, 63, (131, 278))):
            with self.subTest(x=x):
                shot = Page()
                bubble(shot, x, y)
                shot.text("木工房", *title, 60)
                shot.text("精确派驻中…", x + 95, y + 115, 60)
                shot.label(2, 65, x + gap, y + 86, .48, 43)
                spot = look(dispatch.read_spot, shot)
                self.assertEqual((spot.kind, spot.mode, spot.labors), (1, "精确派驻", {2: 65}))
                self.assertLess(abs(spot.at[0] * 1920 - x) + abs(spot.at[1] * 1080 - y), 5)
        self.assertIsNone(look(dispatch.read_spot, detail_page()))

    def test_the_box_that_pops_up(self):
        shot = Page()
        shot.text("提示", 577, 438)
        shot.text("当前奇波正在其他设备中工作，是否调到该设备精确派驻", 955, 536, 100)
        shot.text("取消", 961, 662)
        shot.text("确认", 1259, 662)
        self.assertEqual(look(dispatch.read_ask, shot), Ask("当前奇波正在其他设备中工作，是否调到该设备精确派驻", True))
        self.assertIsNone(look(dispatch.read_ask, station_page()))

    def test_which_boxes_are_known(self):
        """错一两个字也认得；说账号的那种，「其他设备」四个字一样，不能当成认得。"""
        def known(text):
            return next((why for words, why in dispatch.ASKS if words in text), "")
        for text, words in (("当前奇波正往其他设备中工作，是否调到该设备精确派驻", "别的建筑"), ("奇波在坐骑轮盘中，派驻后将从轮盘处移除，是否确认？", "坐骑"),
                            ("奇波止在装备中，是否确认派驻？", "编队")):
            self.assertIn(words, known(text))
        for text in ("您的账号在其他设备登录", "与服务器的连接已断开，是否重新连接？", "是否消耗星石立即完成派驻？", ""):
            self.assertEqual(known(text), "")

    def test_a_refusal_that_flies_by(self):
        shot = station_page()
        self.assertEqual(look(dispatch.read_refusal, shot), "")
        shot.text("生产队列中存在需要奇波的配方，无法选择替换", 960, 500, 100)
        self.assertIn("不让换", look(dispatch.read_refusal, shot))

    def test_nothing_dangerous_lies_under_the_places_that_get_clicked(self):
        """派驻页刚好自己关掉，点「精确派驻」的那一下会落在底下的详情页上。真图上量的几个按钮：左、上、右、下。"""
        x, y = dispatch.YELLOW[0] * 1920, dispatch.YELLOW[1] * 1080
        self.assertTrue(1150 < x < 1558 and 843 < y < 898)          # 在黄按钮里面
        for left, top, right, bottom in ((1175, 817, 1607, 874), (1252, 877, 1684, 934), (1416, 947, 1848, 1004), (187, 540, 478, 955)):       # 收取、开始生产（完成孵化）、锻造的开始生产、排着的队
            self.assertFalse(left - 8 <= x <= right + 8 and top - 8 <= y <= bottom + 8)
        for page, bad in ((LIST, (95, 830)), (DETAIL, (1390, 845)), (DETAIL, (1470, 905)), (DETAIL, (330, 600)), (STATION, (1354, 871)), (ASKING, (1259, 662))):
            left, top, right, bottom = dispatch.ZONES[page]
            self.assertFalse(left <= bad[0] / 1920 <= right and top <= bad[1] / 1080 <= bottom, (page, bad))


class PresentTests(unittest.TestCase):
    """刚打开派驻页，岗位上是谁。"""

    def board(self, *cells, full=False, **more):
        row = tuple(cells) + (() if full else (None,) * (5 - len(cells)))
        return Board(2, "砍树", (row,), more.pop("species", 5), False, more.pop("score", 60), more.pop("button", PUT))

    def cell(self, score=60, **more):
        return Cell(5, False, 3, score, more.get("working", False), more.get("here", False), more.get("picked", False), (.2, .27))

    def test_who_is_there(self):
        there = self.cell(53, here=True, picked=True, working=True)
        self.assertEqual(dispatch.present(self.board(self.cell(), there, score=53)), (5, False, 53))
        self.assertEqual(dispatch.present(self.board(self.cell(picked=True), self.cell(40))), ())               # 没人在岗，自己选了第一只
        self.assertEqual(dispatch.present(self.board(*[self.cell(n) for n in range(5)], full=True, score=71)), (5, False, 71))      # 排在下面没露出来
        self.assertEqual(dispatch.present(self.board(self.cell(), self.cell(53, picked=True, working=True), button=CANCEL, score=53)), (5, False, 53))       # 没认出「当前放置」，可是黑按钮只有选中在岗的那只才有

    def test_unclear_is_never_taken_for_nobody(self):
        for board in (self.board(self.cell(53, here=True, picked=True, working=True), score=58),            # 格子里和右边那张纸上写的不一样
                      self.board(self.cell(None, picked=True), button=CANCEL), self.board(self.cell(picked=True, working=True)), self.board(self.cell(picked=True), button=""),
                      self.board(self.cell(None, here=True, picked=True)), self.board(self.cell(), self.cell(40)), self.board(),
                      self.board(self.cell(here=True), self.cell(40, here=True))):
            self.assertIsNone(dispatch.present(board), board)


# ---- 清单 ----

def pet(id, species, labors, **more):
    return {"id": id, "species": species, "labors": labors, **more}


def small(buildings, pets, workers=30):
    """buildings：[(建筑编号, 在岗的编号或 None, 其余), …]，照列表的先后。"""
    rows = [{"id": f"{NAMES[kind]}（第 {n} 座）", "name": kind, "pets": who, **more} for n, (kind, who, more) in enumerate(buildings, 1)]
    return read_home({"level": 3, "workers": workers, "buildings": rows, "techs": [], "wild": [], "pets": pets}, DATA)


def layout(home, **chosen):
    """照编号指定派法：第几座 → 谁。返回像 plan() 那样的一种派法。"""
    from src.kibo.home.assign import Plan, _changes
    posts = {int(post.building.id.split("第 ")[1].split(" ")[0]): post.id for post in home.posts}
    want = dict(home.now)
    for number, uid in chosen.items():
        want.pop(posts[int(number[1:])], None)
        if uid:
            want[posts[int(number[1:])]] = uid
    return Plan(want, 0., _changes(home, want), None)


def wood(n, score, **more):
    return pet(f"中枢第 {n} 只", 5, {3: score}, **more)


class OfferTests(unittest.TestCase):
    def test_a_chain_is_done_from_the_idle_end(self):
        """闲着的顶上第 3 座，换下来的去第 1 座，第 1 座换下来的去第 2 座：没有一座空过，也没有谁被从别处硬调。"""
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {}), (2, "中枢第 3 只", {})], [wood(1, 30), wood(2, 20), wood(3, 40), wood(4, 50)])
        card = offer(layout(home, n3="中枢第 4 只", n1="中枢第 3 只", n2="中枢第 1 只"), home)
        self.assertEqual([(move.number, move.into.score, move.out.score) for move in card.moves], [(3, 50, 40), (1, 40, 30), (2, 30, 20)])
        self.assertEqual(card.left, ())
        self.assertIn("软件替你换 3 处", card.text())

    def test_what_would_leave_a_place_empty_is_left_to_the_user(self):
        pets = [wood(1, 30), wood(2, 20), wood(3, 40), pet("第 1 间小屋第 1 行第 1 只", 5, {3: 90})]
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {}), (2, "中枢第 3 只", {})], pets)
        for chosen, words in ((dict(n1="中枢第 2 只", n2="中枢第 1 只"), "那边就空了"), (dict(n1="中枢第 3 只", n3=None), "取消精确派驻"),
                              (dict(n1="中枢第 3 只", n3="第 1 间小屋第 1 行第 1 只"), "放进家园中枢")):
            with self.subTest(chosen=chosen):
                card = offer(layout(home, **chosen), home)
                self.assertEqual((len(card.moves), len(card.left)), (0, 2))
                self.assertIn(words, card.text())
                self.assertIn("没有软件能替你换的", card.text())

    def test_what_must_not_be_touched(self):
        pets = [wood(1, 30, keep=True), wood(2, 20), wood(3, 40, busy="战斗小队"), wood(4, 50), pet("中枢第 5 只", 3, {5: 30, 6: 30})]
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {"frozen": True}), (2, None, {}), (4, None, {})], pets)
        card = offer(layout(home, n1="中枢第 4 只", n3="中枢第 3 只"), home)
        self.assertEqual((card.moves, len(card.left)), ((), 2))
        self.assertIn("别动", card.left[0])
        self.assertIn("编队", card.left[1])
        self.assertEqual(offer(layout(home, n2="中枢第 4 只"), home).moves, ())
        farm = home.posts[-1]
        chosen = layout(home)
        from src.kibo.home.assign import Plan, _changes
        want = {**home.now, farm.id: "中枢第 5 只"}
        self.assertIn("还不会点", offer(Plan(want, 0., _changes(home, want), chosen.report), home).left[0])

    def test_lookalikes_are_counted(self):
        """第 1 座上的那只和要派到第 2 座的一模一样：认错了，第 1 座就空了。在哪都算，动手的时候再看它们歇没歇着。"""
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {}), (2, None, {})], [wood(1, 50), wood(2, 20), wood(3, 50), wood(4, 20), wood(5, 33)])
        card = offer(layout(home, n2="中枢第 3 只", n3="中枢第 5 只"), home)
        self.assertEqual([(move.number, move.into.twins, move.out and move.out.twins) for move in card.moves], [(3, 0, None), (2, 1, 1)])

    def test_a_lookalike_nobody_knows_where(self):
        """有一只一模一样的，不知道在哪干活：它要是歇在没读的地方，也没有小锤子，点了会被直接拽过来。"""
        home = small([(2, "中枢第 1 只", {})], [wood(1, 20), wood(2, 50), wood(3, 50, busy="在中枢里，没看到在哪座干活")])
        card = offer(layout(home, n1="中枢第 2 只"), home)
        self.assertEqual((card.moves, len(card.left)), ((), 1))
        self.assertIn("一模一样", card.left[0])

    def test_two_that_look_the_same_cannot_be_told_apart_afterwards(self):
        """第 1 座的两只照看都是 46 分，换不换都写着 46：换没换成看不出来，要用户自己来，等着它的那一处也是。"""
        beans = [pet("中枢第 1 只", 4, {9: 46, 11: 48}), pet("中枢第 2 只", 4, {9: 46, 11: 20})]
        home = small([(5, "中枢第 1 只", {}), (7, None, {})], beans)
        card = offer(layout(home, n1="中枢第 2 只", n2="中枢第 1 只"), home)
        self.assertEqual((card.moves, len(card.left)), ((), 2))
        self.assertIn("一模一样", card.left[0])

    def test_a_home_not_read_from_the_screen_is_refused(self):
        home = read_home({"level": 3, "workers": 9, "buildings": [{"name": "砍树点", "pets": None}], "techs": [], "wild": [], "pets": [wood(1, 30)]}, DATA)
        card = offer(plan(home).best, home)
        self.assertEqual((len(card.moves), len(card.left)), (0, 1))


class TicketTests(unittest.TestCase):
    def setUp(self):
        self.who = "一号"
        self.enterContext(mock.patch.object(dispatch.account, "at", lambda: SimpleNamespace(tag=self.who)))
        home = small([(2, None, {})], [wood(1, 30)])
        self.card = offer(layout(home, n1="中枢第 1 只"), home)

    def test_works_once(self):
        ticket = dispatch.agree(self.card)
        self.assertIs(dispatch.redeem(ticket), self.card)
        with self.assertRaises(dispatch.Refused):
            dispatch.redeem(ticket)

    def test_old_or_taken_back(self):
        ticket = dispatch.agree(self.card, clock=lambda: 0.)
        with self.assertRaisesRegex(dispatch.Refused, "太久"):
            dispatch.redeem(ticket, clock=lambda: 1801.)
        ticket = dispatch.agree(self.card)
        dispatch.withdraw(ticket)
        for bad in (ticket, "", None, "随便写的"):
            with self.assertRaisesRegex(dispatch.Refused, "没有给你点过头"):
                dispatch.redeem(bad)

    def test_another_account_does_not_get_this_list(self):
        ticket = dispatch.agree(self.card)
        self.who = "二号"
        with self.assertRaisesRegex(dispatch.Refused, "另一个游戏号"):
            dispatch.redeem(ticket)

    def test_only_the_person_can_nod(self):
        with ThreadPoolExecutor(1) as other:
            with self.assertRaises(PermissionError):
                other.submit(dispatch.agree, self.card).result()
        with self.assertRaises(dispatch.Refused):
            dispatch.agree(dispatch.Offer((), ("要你自己来的",)))


class BookTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home" / "moves.json"
        self.enterContext(mock.patch.object(dispatch.account, "at", lambda: SimpleNamespace(tag="一号")))
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {}), (2, None, {})], [wood(1, 30), wood(2, 20), wood(3, 40), wood(4, 50)])
        self.home, self.card = home, offer(layout(home, n1="中枢第 3 只", n2="中枢第 1 只", n3="中枢第 4 只"), home)        # 先后：没人的第 3 座，第 1 座，第 2 座

    def test_who_was_there_is_on_disk_before_anything_moves(self):
        dispatch.Book(self.card, self.path).mark(0, HOT)
        rows = json.loads(self.path.read_text(encoding="utf-8"))["rows"]
        self.assertEqual([(row["number"], row["out"] and row["out"]["id"], row["state"]) for row in rows], [(3, None, HOT), (1, "中枢第 1 只", WAIT), (2, "中枢第 2 只", WAIT)])

    def test_a_run_that_touched_nothing_leaves_the_last_one_alone(self):
        """空跑一趟（家园变过了、一处都没点）不能把上一回换过什么冲掉。"""
        book = dispatch.Book(self.card, self.path)
        book.mark(1, HOT)
        book.mark(1, DONE)
        before = self.path.read_bytes()
        book = dispatch.Book(self.card, self.path)
        book.mark(0, KEPT, "没找到")
        book.mark(1, THERE)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(len(dispatch.undo(self.path).moves), 1)

    def test_putting_it_back_runs_backwards(self):
        book = dispatch.Book(self.card, self.path)
        for i in range(3):
            book.mark(i, HOT)
            book.mark(i, DONE)
        back = dispatch.undo(self.path)
        self.assertEqual([(move.number, move.into.id, move.out.id) for move in back.moves], [(2, "中枢第 2 只", "中枢第 1 只"), (1, "中枢第 1 只", "中枢第 3 只")])
        self.assertIn("原来没人", back.left[0])
        self.assertIn("已经换好 3 处", dispatch.story(self.path))
        self.assertIs(dispatch.redeem(dispatch.agree(back)), back)
        self.assertEqual([move.after for move in back.moves], [0, 2])       # 第 1 座要的那只，要等第 2 座换好才闲下来

    def test_one_who_moved_into_an_empty_place_cannot_be_put_back(self):
        """第 1 座换下来的那只去填了原来没人的第 2 座。第 2 座软件不会撤，第 1 座要的偏偏是它：两处都要用户自己来。"""
        home = small([(2, "中枢第 1 只", {}), (2, None, {})], [wood(1, 30), wood(3, 50)])
        book = dispatch.Book(offer(layout(home, n1="中枢第 3 只", n2="中枢第 1 只"), home), self.path)
        for i in range(2):
            book.mark(i, HOT)
            book.mark(i, DONE)
        back = dispatch.undo(self.path)
        self.assertEqual((back.moves, len(back.left)), ((), 2))
        self.assertIn("砍树点（第 2 座）：原来没人", back.left[0])
        self.assertIn("砍树点（第 1 座）", back.left[1])
        self.assertIn("现在在「砍树点（第 2 座）」", back.left[1])

    def test_one_the_user_moved_himself_cannot_be_put_back(self):
        """第 2 座写着「本来就在」：换下来的那只，用户自己放过去了。第 1 座要换回的就是它，也不能从那边拽。"""
        home = small([(2, "中枢第 1 只", {}), (2, None, {})], [wood(1, 30), wood(3, 50)])
        book = dispatch.Book(offer(layout(home, n1="中枢第 3 只", n2="中枢第 1 只"), home), self.path)
        for i, state in ((0, HOT), (0, DONE), (1, THERE)):
            book.mark(i, state)
        back = dispatch.undo(self.path)
        self.assertEqual((back.moves, len(back.left)), ((), 1))
        self.assertIn("现在在「砍树点（第 2 座）」", back.left[0])

    def test_a_lookalike_nobody_knows_where_stops_putting_back_too(self):
        home = small([(2, "中枢第 1 只", {})], [wood(1, 20), wood(2, 50), wood(3, 20, busy="在中枢里，没看到在哪座干活")])
        book = dispatch.Book(offer(layout(home, n1="中枢第 2 只"), home), self.path)
        book.mark(0, HOT)
        book.mark(0, DONE)
        back = dispatch.undo(self.path)
        self.assertEqual((back.moves, len(back.left)), ((), 1))
        self.assertIn("一模一样", back.left[0])

    def test_after_a_power_cut(self):
        book = dispatch.Book(self.card, self.path)
        book.mark(0, DONE)
        book.mark(1, HOT)
        said = dispatch.story(self.path)
        for words in ("已经换好 1 处", "砍树点（第 1 座）」点过", "没看到成没成", "没换的：砍树点（第 2 座）"):
            self.assertIn(words, said)
        back = dispatch.undo(self.path)
        self.assertEqual(([move.number for move in back.moves], len(back.left)), ([1], 1))
        self.assertEqual({n: who for n, *who in back.seats}, {2: [5, 20], 3: [5, 50]})      # 说不准的那一座不拿来对

    def test_missing_or_broken(self):
        self.assertEqual((dispatch.story(self.path), dispatch.undo(self.path)), ("", None))
        self.path.parent.mkdir()
        self.path.write_text("{坏了", encoding="utf-8")
        with self.assertLogs(dispatch.logger, "WARNING"):
            self.assertEqual((dispatch.story(self.path), dispatch.undo(self.path)), ("", None))

    def test_the_saved_home_follows(self):
        """换完以后，上次看到的家园也改过来，不然界面还会照旧的再劝一遍。"""
        raw = {"level": 3, "buildings": [{"id": f"砍树点（第 {n} 座）", "name": 2, "pets": who} for n, who in enumerate(("中枢第 1 只", "中枢第 2 只", None), 1)],
               "pets": [wood(1, 30), wood(2, 20), wood(3, 40), wood(4, 50)]}
        book = dispatch.Book(self.card, self.path)
        book.mark(1, DONE)
        self.assertEqual([one["pets"] for one in dispatch.moved(raw, book.rows)["buildings"]], ["中枢第 3 只", "中枢第 2 只", None])
        book.mark(2, DONE)
        book.mark(0, KEPT, "没找到")
        self.assertEqual([one["pets"] for one in dispatch.moved(raw, book.rows)["buildings"]], ["中枢第 3 只", "中枢第 1 只", None])
        self.assertEqual(raw["buildings"][0]["pets"], "中枢第 1 只")
        raw["pets"].insert(0, wood(9, 9))               # 又看过一遍，编号都往后挪了：对不上就不改
        for i, one in enumerate(raw["pets"], 1):
            one["id"] = f"中枢第 {i} 只"
        self.assertIs(dispatch.moved(raw, book.rows), raw)


class OneWayOutTests(unittest.TestCase):
    def test_only_one_place_can_say_put(self):
        """「精确派驻」的唯一出口。别处只许拿 PUT 来比，不许做成一步。"""
        tree = ast.parse(Path(dispatch.__file__).read_text(encoding="utf-8"))
        made = [fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) for call in ast.walk(fn)
                if isinstance(call, ast.Call) and getattr(call.func, "id", "") == "Step" and call.args and getattr(call.args[0], "id", "") == "PUT"]
        self.assertEqual(made, ["_press"])
        used = [fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) for name in ast.walk(fn) if isinstance(name, ast.Name) and name.id == "YELLOW"]
        self.assertEqual(used, ["_press"])
        literal = [node for node in ast.walk(tree) if isinstance(node, ast.Constant) and node.value == PUT]
        self.assertEqual(len(literal), 1)


# ---- 假家园 ----

BUBBLES = {"采集": (395, 295), "锻造": (159, 453)}             # 别的都在 (271, 343)
SCREEN = {"收取": (1175, 817, 1607, 874), "开始生产": (1252, 877, 1684, 934), "锻造的开始生产": (1416, 947, 1848, 1004), "排着的队": (187, 540, 478, 955)}


def inside(x, y, box):
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


class Beast:
    """假家园里的一只。at：在哪座（第几座，0 是闲着）；team、mount：在编队、坐骑轮盘里。"""

    def __init__(self, one, rng):
        self.id, self.species, self.special, self.labors, self.name = one.id, one.species, one.special, one.labors, one.name
        self.at, self.team, self.mount, self.level, self.hub = 0, False, False, rng.randint(1, 60), one.id.startswith("中枢")


class House:
    def __init__(self, number, kind, busy):
        self.number, self.kind, self.pet, self.lock, self.busy, self.full = number, kind, None, False, busy, False        # busy：排着东西在做；full：仓库满了
        self.post = DATA.buildings[kind].posts[0]


class FakeGame:
    """只有数据的假家园。规矩照派驻页自己的代码（pageStation）写：

    - 列表只列中枢里会这个工种、体型对的；闲着的在前，歇着的、干活的在后，在岗的最后。打开时选中在岗的，没人在岗选第一只。
    - 点「精确派驻」：那只的队列离不了它，飘一句话；在编队、坐骑、别处干活的，弹框问；都不是，派驻页自己关掉，过一会儿服务器才换。
      在别处歇着的不会问，直接拽走。换下来的就闲着，自由派驻的会自己去填空岗位。
    - 重新打开得太早，写的还是原来那只，而且一直不改。
    shape 是画面多大，走法不看它，作业看。trouble：各种倒霉事的机会，blink 是选中的那只在动，这一眼没认出来；stale：清单列好以后、动手以前，家园里又变过几处。
    """

    shape = 1080, 1920, 3

    def __init__(self, home, rng, **trouble):
        self.rng, self.trouble = rng, trouble
        self.pets = {one.id: Beast(one, rng) for one in home.pets.values()}
        self.houses = {}
        for post in home.posts:
            number = int(post.building.id.split("第 ")[1].split(" ")[0])
            house = self.houses[number] = House(number, post.building.kind.id, post.building.frozen)
            if post.id in home.now:
                house.pet, house.lock = self.pets[home.now[post.id]], rng.random() < .5
                house.pet.at = number
        self.page, self.hidden, self.roll, self.scroll, self.open, self.cur, self.pick = HOME, 0, 0., 0., None, None, None
        self.asked, self.flying, self.stuck, self.queue, self.later, self.clock = "", 0, 0, [], [], 0
        self.sent, self.mouse = Counter(), (960, 540)               # 点到了什么；鼠标停在哪
        self.quiet, self.shot = self.lucky("quiet"), None           # quiet：列表那一屏一动不动，没变过就没有新画面；shot：上一张是什么样
        self.bad, self.puts, self.wrong, self.met, self.torn = [], [], [], set(), 0    # 点到的不该点的；点「精确派驻」的每一下；错在哪；做的时候用户、游戏自己动过的几座；看不出来的几回
        for one in self.pets.values():      # 清单列好以后才进编队的
            one.team, one.mount = one.hub and self.lucky("team"), one.hub and self.lucky("mount")
        for house in self.houses.values():
            house.full = house.post.role == "采集" and self.lucky("full")
        for _ in range(rng.randint(0, trouble.get("stale", 0))):
            self.meddle()
        self.met.clear()

    known, placed = {}, frozenset()        # 列清单的时候每一座上是谁、几分；用户自己放上去的 (第几座, 谁)

    def lucky(self, name):
        return self.rng.random() < self.trouble.get(name, 0)

    def go(self, page):
        """换一屏。动画放完之前看不清。"""
        self.page, self.hidden = page, self.rng.randint(0, 2)

    # ---- 手 ----

    def do(self, step):
        if step.at:                         # 鼠标停在哪，点没点着都挪过去了
            self.mouse = [side * share for side, share in zip((1920, 1080), step.to or step.at)]
        if step.act == "让开":
            self.mouse = 1915, 1075
        if step.act in ("看", "让开"):
            return
        if self.stuck:                      # 画面卡着：先攒着，缓过来再一起算，点的那几下也许就丢了
            if not self.lucky("drop"):
                self.queue.append(step)
        elif not self.lucky("deaf"):
            self.act(step)

    def act(self, step):
        if step.act == "按键":
            if step.key == "g" and self.page == HOME:
                self.go(HUB)
            elif step.key == "esc":
                if self.page == ASKING:
                    self.go(STATION)
                elif self.page in (STATION, DETAIL, LIST, HUB):
                    self.go({STATION: DETAIL, DETAIL: LIST, LIST: HUB, HUB: HOME}[self.page])
        elif step.act == "拖":
            much = (step.at[1] - step.to[1]) * 1080
            if self.page == LIST:
                self.roll = max(0., min(self.roll + much, max(0, -(-len(self.houses) // 4) - 2) * 307 + 12 * (len(self.houses) > 8)))
            elif self.page == STATION:
                self.scroll = max(0., min(self.scroll + much, max(0, -(-len(self.listed()) // 5) - 4) * 146.7))
        else:
            self.land(step.at[0] * 1920, step.at[1] * 1080)

    def land(self, x, y):
        what = self.under(x, y)
        self.sent[what[0]] += 1
        if what[0] == "一格建筑":
            self.open = self.houses[what[1]]
            self.go(DETAIL)
        elif what[0] == "建筑管理":
            self.go(LIST)
            self.roll = 0.
        elif what[0] == "绿气泡":
            self.cur, self.scroll = self.open.pet, 0.
            self.pick = self.cur or next(iter(self.listed()), None)
            self.go(STATION)
        elif what[0] == "一格奇波":
            self.pick = what[1]
        elif what[0] == "精确派驻":
            self.put()
        elif what[0] == "取消":
            self.go(STATION)
        elif what[0] != "空地":
            self.bad.append(what[0])

    def under(self, x, y):
        """这一点上是什么，框照真图量的。"""
        if self.page == ASKING:
            return ("取消",) if inside(x, y, (835, 638, 1074, 687)) else ("确认",) if inside(x, y, (1095, 638, 1394, 687)) else ("空地",)
        if self.page == HUB:
            return ("建筑管理",) if inside(x, y, (90, 640, 370, 810)) else ("奇波管理",) if inside(x, y, (1700, 900, 1880, 1040)) else ("空地",)
        if self.page == LIST:
            if inside(x, y, (40, 790, 210, 970)):
                return ("一键收取",)
            for number, (c, top) in self.shown().items():
                if inside(x, y, (173 + 347 * c, top, 470 + 347 * c, top + 160)) and y < 910:
                    return "一格建筑", number
        if self.page == DETAIL:
            bx, by = self.bubble()
            if (x - bx) ** 2 + (y - by) ** 2 < 28 ** 2:
                return ("绿气泡",)
            role = self.open.post.role
            for name in ("收取",) if role == "采集" else ("锻造的开始生产", "排着的队") if role == "锻造" else ("开始生产", "排着的队"):
                if inside(x, y, SCREEN[name]):
                    return (name,)
        if self.page == STATION:
            if inside(x, y, (1138, 843, 1570, 903)) and self.pick:
                return ("取消精确派驻",) if self.pick is self.cur and self.cur.at == self.open.number and self.open.lock else ("精确派驻",)
            for one, cx, cy in self.cells():
                if inside(x, y, (cx - 62, cy - 48, cx + 62, cy + 80)):
                    return "一格奇波", one
        return ("空地",)

    def put(self):
        """点了「精确派驻」。"""
        house, one, mine = self.open, self.pick, self.cur
        other = self.houses.get(one.at)
        self.puts.append((house.number, one, mine, mine is not None and mine.at == house.number and house.lock))         # 锁没锁，照这一页上看到的算
        if other is not None and other.busy:
            self.flying = 3
        elif one.team or one.mount or other is not None and self.works(other):
            self.asked = ("奇波正在装备中，是否确认派驻？" if one.team else "奇波在坐骑轮盘中，派驻后将从轮盘处移除，是否确认？" if one.mount
                          else "当前奇波正在其他设备中工作，是否调到该设备精确派驻")
            self.go(ASKING)
        else:
            if other is not None and (other.number in self.met or (other.number, one.id) in self.placed and
                                      self.known.get(other.number) == (one.species, one.labors.get(other.post.labors[0]))):
                self.torn += 1              # 刚刚才放上去的；或者列清单以后，用户把那一座换成了同种同分的它。画面上都看不出来
            elif other is not None:
                self.wrong.append(f"把第 {other.number} 座上歇着的那只拽走了")
            self.go(DETAIL)
            self.later.append((self.clock + self.rng.randint(1, 1 + self.trouble.get("lag", 2)), house, one))

    def works(self, house):
        """这一座上的奇波算「正在干活」还是「歇着」。"""
        return house.post.role == "采集" and not house.full or house.busy

    # ---- 日子一天一天过 ----

    def tick(self):
        """隔半秒。返回是不是有新的画面。"""
        self.clock += 1
        self.hidden, self.flying = max(0, self.hidden - 1), max(0, self.flying - 1)
        if self.stuck:
            self.stuck -= 1
            if not self.stuck:
                for step in self.queue:
                    self.act(step)
                self.queue = []
            return False
        for when, house, one in [row for row in self.later if row[0] <= self.clock]:
            self.settle(house, one)
        self.later = [row for row in self.later if row[0] > self.clock]
        if self.lucky("freeze"):
            self.stuck = self.rng.randint(4, 14)
        if self.lucky("meddle"):
            self.meddle()
        if self.lucky("popup") and self.page in (DETAIL, STATION, LIST):
            self.asked = self.rng.choice(("与服务器的连接已断开，是否重新连接？", "是否消耗星石加速生产？", ""))
            self.go(ASKING)
        before, self.shot = self.shot, (self.page, self.hidden, self.roll, self.houses and {n: (house.pet, self.works(house)) for n, house in self.houses.items()})
        return not self.quiet or self.page != LIST or self.shot != before

    def settle(self, house, one, lock=True):
        if one.at:
            self.houses[one.at].pet = None
        if house.pet:
            house.pet.at = 0
        house.pet, house.lock, one.at = one, lock, house.number
        self.roam()

    def roam(self):
        """自由派驻：闲着的自己去填没人的采集建筑。"""
        for house in self.houses.values():
            if house.pet is None and self.works(house) and self.rng.random() < self.trouble.get("roam", .8):
                able = [one for one in self.fits(house) if not one.at and not one.team and not one.mount]
                if able:
                    house.pet, house.lock = self.rng.choice(able), False
                    house.pet.at = house.number
                    self.met.add(house.number)

    def meddle(self):
        """用户自己动手：换一座上的奇波，或者把一只撤回小屋。"""
        house = self.rng.choice(list(self.houses.values()))
        idle = [one for one in self.fits(house) if not one.at]
        self.met.add(house.number)
        if idle and self.rng.random() < .7:
            one = self.rng.choice(idle)
            self.placed |= {(house.number, one.id)}
            self.settle(house, one, self.rng.random() < .5)
        elif house.pet:
            house.pet.hub, house.pet.at, house.pet = False, 0, None

    # ---- 画面上该有什么 ----

    def fits(self, house):
        return [one for one in self.pets.values() if one.hub and house.post.labors[0] in one.labors and DATA.species[one.species].size in house.post.sizes]

    def listed(self):
        def rank(one):
            there = self.houses.get(one.at)
            return one is self.cur, there is not None and self.works(there), there is not None, -one.level, one.id
        return sorted(self.fits(self.open), key=rank) if self.open else []

    def cells(self):
        """露出来的：(谁, 正中的 x, y)。"""
        return [(one, 396.5 + 138.3 * (i % 5), y) for i, one in enumerate(self.listed()) if 230 < (y := 296.4 + 146.7 * (i // 5) - self.scroll) < 834]

    def bubble(self):
        return BUBBLES.get(self.open.post.role, (271, 343))

    def shown(self):
        """建筑列表里露出来的：第几座 → (第几列, 底座左上角的 y)。"""
        return {n: ((n - 1) % 4, y) for n in self.houses if 181 <= (y := 248.6 + 307 * ((n - 1) // 4) - self.roll) <= 866}

    # ---- 眼睛。画面上有的，加上认错、认不出 ----

    def misread(self, one, value):
        """同一座派驻页里，这一格的评分每次都认成同一个错的数。只错格子里的，右边那张纸是大字，另算。"""
        luck = random.Random(f"{self.trouble.get('seed')}{self.open.number}{one.id}")
        return max(1, value + luck.choice((-10, -1, 1, 10))) if luck.random() < self.trouble.get("misread", 0) else value

    def where(self):
        return None if self.hidden else self.page

    def tiles(self):
        found, first = [], min((n for n in self.shown()), default=1)
        for n, (c, y) in self.shown().items():
            house, whole = self.houses[n], y <= 712
            state = "工作中" if house.busy or house.pet and self.works(house) else "空闲中" if house.post.role != "采集" else "仓库已满" if house.full else "无奇波派驻"
            found.append(Tile(None, (round((322.5 + 347 * c) / 1920, 4), round((y + (75 if whole else 15)) / 1080, 4)), (house.kind,) if whole else (),
                              None if self.lucky("blur") else state if whole else None, None, None, house.pet and house.pet.species if whole else None, whole, n - first))
        return tuple(found)

    def spot(self):
        house, (x, y) = self.open, self.bubble() if self.open else (0, 0)
        if self.where() != DETAIL or self.lucky("blur") or (x - self.mouse[0]) ** 2 + (y - self.mouse[1]) ** 2 < 32 ** 2:           # 鼠标停在上面，气泡会放大一圈
            return None
        x += self.clock % 2                 # 气泡的箭头在转，每一眼量到的正中差一点
        guess = house.pet or next(iter(self.fits(house)), None)
        return Spot(house.kind, (round(x / 1920, 4), round(y / 1080, 4)), "精确派驻" if house.pet and house.lock else "自由派驻" if house.pet else "预计自由派驻",
                    {house.post.labors[0]: guess.labors[house.post.labors[0]]} if guess else {})

    def board(self, only=()):
        if self.where() != STATION:
            return None
        house, labor = self.open, self.open.post.labors[0]
        rows, top = {}, None
        for one, x, y in self.cells():
            top = y if top is None else top
            there = self.houses.get(one.at)
            at = round(x / 1920, 4), round((y + self.clock % 2) / 1080, 4)          # 位置是照标签量的，选中的那格在闪，每一眼差一点
            if only and max(abs(at[0] - only[0]) * 1920, abs(at[1] - only[1]) * 1080) > 6:
                continue
            blown = one is not self.pick and inside(*self.mouse, (x - 62, y - 48, x + 62, y + 80))              # 鼠标停着的那一格也会放大，选中的不会
            lost = blown or self.lucky("blur") or one is self.pick and self.lucky("blink")
            seen = Cell(None if lost else one.species, one.special, labor, self.misread(one, one.labors[labor]), there is not None and self.works(there),
                        one is self.cur, one is self.pick, at)
            rows.setdefault(round((y - top) / 146.7), []).append(seen)
        cells = tuple(tuple(row) + (() if only else (None,) * (5 - len(row))) for row in rows.values()) + (() if only or len(rows) > 3 else ((None,) * 5,))
        one = self.pick
        lock = one is not None and one is self.cur and one.at == house.number and house.lock
        species, score = None if self.lucky("blink") else one and one.species, one and (None if self.lucky("blur") else one.labors[labor])
        return Board(house.kind, DATA.labors[labor], cells, species, bool(one and one.special), score,
                     (CANCEL if lock else PUT) if one else "")

    def ask(self):
        return Ask(self.asked, True) if self.where() == ASKING else None


EYES = dict(where=lambda game, *_: game.where(), read_spot=lambda game, *_: game.spot(), read_ask=lambda game, *_: game.ask(),
            read_station=lambda game, ocr, icons=None, only=(): game.board(only), read_refusal=lambda game, *_: "游戏不让换" if game.flying else "")


def walk_through(game, card, path, may=lambda: True, most=6000):
    """照 steps() 走到底，返回那个 Walk。"""
    with mock.patch.multiple(dispatch, **EYES), mock.patch.multiple(read, page=lambda game, *_: game.where(), STILL={}), \
            mock.patch.dict(read.READERS, {"read_buildings": lambda game, *_: game.tiles()}):
        walk = Walk(card, None, ICONS, path, may)
        steps = walk.steps()
        step = next(steps)
        for _ in range(most):
            game.do(step)
            new = game.tick()
            try:
                step = steps.send((game, new))
            except StopIteration:
                return walk
    raise AssertionError(f"走了 {most} 步还没完：{step}")


def some_home(rng):
    """随便一个家园：3 到 13 座，中枢里 5 到 40 只，分数挤在一起，常有一模一样的。"""
    kinds = [rng.choice((1, 1, 2, 2, 2, 3, 3, 5, 7)) for _ in range(rng.randint(3, 13))]
    pets, low = [], rng.randint(20, 60)
    for n in range(1, rng.choice((5, 9, 14, 20, 32, 40)) + 1):
        kind = DATA.species[rng.choice((1, 2, 4, 5, 6))]
        pets.append(pet(f"中枢第 {n} 只", kind.id, {k: rng.randint(low, low + rng.choice((2, 8, 25))) for k in kind.labors}, keep=rng.random() < .05))
    for n in range(rng.randint(0, 3)):
        kind = DATA.species[rng.choice((1, 2, 5))]
        pets.append(pet(f"第 1 间小屋第 1 行第 {n + 1} 只", kind.id, {k: 90 + n for k in kind.labors}))
    free, buildings = [one for one in pets if one["id"].startswith("中枢")], []
    for kind in kinds:
        post = DATA.buildings[kind].posts[0]
        able = [one for one in free if post.labors[0] in one["labors"] and DATA.species[one["species"]].size in post.sizes]
        who = rng.choice(able) if able and rng.random() < .8 else None
        if who:
            free.remove(who)
        buildings.append((kind, who and who["id"], {"frozen": kind in (1, 5, 7) and rng.random() < .15}))
    return small(buildings, pets, workers=99)


TROUBLE = dict(deaf=.03, drop=.5, freeze=.004, meddle=.0015, popup=.0008, misread=.06, blur=.02, blink=.2, quiet=.4, team=.02, mount=.02, lag=6, full=.1, stale=2)


def trial(seed, path, trouble=TROUBLE):
    """随便一个家园走一回，对一遍账。返回 (清单, 走完的 Walk, 假家园, 不该有的事)。没有能换的返回 None。"""
    rng = random.Random(seed)
    home = some_home(rng)
    plans = plan(home, Goal(weights={"采集": rng.choice((1, 3))}))
    card = offer(plans.best if rng.random() < .7 else plans.small, home)
    if not card.moves:
        return None
    game = FakeGame(home, rng, seed=seed, **trouble)
    game.known = {n: tuple(who) for n, *who in card.seats}
    walk = walk_through(game, card, path)
    return card, walk, game, judge(card, walk, game)


def back_again(walk, game, path):
    """接着照 undo() 换回去，同样对一遍账。没有可换回去的返回 None。"""
    card = dispatch.undo(path) if any(row["state"] in (DONE, HOT) for row in walk.book.rows) else None
    if card is None or not card.moves:
        return None
    for house, one in [(house, one) for _, house, one in game.later]:           # 上一回还没到账的先到账
        game.settle(house, one)
    game.later, game.page, game.stuck, game.queue = [], HOME, 0, []
    for old in (game.puts, game.bad, game.wrong, game.met):
        old.clear()
    game.known = {n: tuple(who) for n, *who in card.seats}
    walk = walk_through(game, card, path)
    return card, walk, game, judge(card, walk, game)


def judge(card, walk, game):
    wrong = list(game.wrong) + [f"点到了「{what}」" for what in game.bad]
    moves = {move.number: move for move in card.moves}
    for number, one, was, locked in game.puts:
        move = moves.get(number)
        if move is None or (one.species, one.special, one.labors.get(move.labor)) != move.into.key:
            wrong.append(f"第 {number} 座派错了")
        elif (was and (was.species, was.special, was.labors.get(move.labor))) != (move.out and move.out.key) and (move.out or locked):
            wrong.append(f"第 {number} 座换掉的不是清单上那只")           # 没人的岗位，游戏自己派了一只来填空（没锁住），照样换
    wrong += [f"第 {number} 座点了 {n} 次" for number, n in Counter(number for number, *_ in game.puts).items() if n > 1]
    for row, move in zip(walk.book.rows, card.moves):
        house = game.houses[move.number]
        there = house.pet and (house.pet.species, house.pet.special, house.pet.labors.get(move.labor))
        pressed, got = move.number in walk.pressed, any(number == move.number for number, *_ in game.puts)         # 软件点过；游戏收到了
        if row["state"] in (DONE, THERE) and there != move.into.key and move.number not in game.met:
            wrong.append(f"第 {move.number} 座说换好了，其实没有")
        if row["state"] == DONE and not pressed or row["state"] == WAIT and pressed:
            wrong.append(f"第 {move.number} 座记的是「{row['state']}」，和点没点过对不上")
        if row["state"] == KEPT and there == move.into.key and got and move.number not in game.met:
            wrong.append(f"第 {move.number} 座说没换，其实换了")
        if row["state"] == KEPT and not row["why"] or row["state"] in (WAIT, HOT) and not walk.end:
            wrong.append(f"第 {move.number} 座没换，没说为什么")
    return wrong


class WalkTests(unittest.TestCase):
    """走一整趟。假家园不捣乱的时候，能换的都要换好。"""

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "moves.json"
        self.enterContext(mock.patch.object(dispatch.os, "fsync", lambda fd: None))

    def go(self, buildings, pets, chosen, prepare=lambda game: None, **trouble):
        home = small(buildings, pets)
        card = offer(layout(home, **chosen), home)
        game = FakeGame(home, random.Random(5), **trouble)
        prepare(game)
        self.walk = walk_through(game, card, self.path)
        self.assertEqual(judge(card, self.walk, game), [])
        return game, [row["state"] for row in self.walk.book.rows], [row["why"] for row in self.walk.book.rows]

    def test_a_chain_is_all_done(self):
        game, states, _ = self.go([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {}), (2, "中枢第 3 只", {})], [wood(1, 30), wood(2, 20), wood(3, 40), wood(4, 50)],
                                  dict(n3="中枢第 4 只", n1="中枢第 3 只", n2="中枢第 1 只"))
        self.assertEqual((states, self.walk.end, game.page), ([DONE] * 3, "", LIST))
        self.assertEqual({n: house.pet.id for n, house in game.houses.items()}, {1: "中枢第 3 只", 2: "中枢第 1 只", 3: "中枢第 4 只"})
        self.assertEqual(game.sent["精确派驻"], 3)
        self.assertEqual(self.walk.told(), "已经换好 3 处。")

    def test_far_down_the_list_and_back_up(self):
        kinds = [((1, 2, 5, 3, 7)[n * 7 % 11 % 5], None, {}) for n in range(23)]
        kinds[21] = (3, "中枢第 1 只", {})
        kinds[1] = (3, None, {})
        pets = [pet("中枢第 1 只", 6, {4: 30}), pet("中枢第 2 只", 6, {4: 50})]
        game, states, _ = self.go(kinds, pets, dict(n22="中枢第 2 只", n2="中枢第 1 只"), roam=0)
        self.assertEqual((states, [number for number, *_ in game.puts]), ([DONE, DONE], [22, 2]))

    def test_a_place_that_never_shows_up_is_given_up(self):
        """第 7 座一直认不出来：来回拖几趟就算了，不能没完没了。"""
        def hide(game):
            real = game.tiles
            game.tiles = lambda: tuple(tile for tile, n in zip(real(), game.shown()) if n != 7)
        kinds = [((1, 2, 5, 3, 7)[n * 7 % 11 % 5], None, {}) for n in range(23)]
        kinds[6] = (2, None, {})
        _, states, whys = self.go(kinds, [wood(1, 30)], dict(n7="中枢第 1 只"), hide, roam=0)
        self.assertEqual((states, whys), ([KEPT], ["建筑列表里没找到它"]))

    def test_a_list_that_all_looks_alike_is_not_guessed(self):
        game, states, _ = self.go([(2, None, {}) for _ in range(23)], [wood(1, 30)], dict(n22="中枢第 1 只"))
        self.assertEqual((states, game.sent["一格建筑"]), ([WAIT], 0))
        self.assertIn("数不出", self.walk.end)

    def test_an_old_list_does_not_drag_someone_out_of_a_quiet_workshop(self):
        """清单列好以后，用户把要派的那只放进了一座没开工的木工房：派驻页上它没有小锤子，点了游戏也不会问。"""
        def bench(n, score):
            return pet(f"中枢第 {n} 只", 1, {2: score, 3: 50})
        game, states, whys = self.go([(2, None, {}), (1, None, {}), (1, None, {})], [bench(1, 30), bench(2, 44)], dict(n1="中枢第 1 只"),
                                     lambda game: game.settle(game.houses[3], game.pets["中枢第 1 只"]) or game.met.clear(), roam=0)
        self.assertEqual((states, game.sent["精确派驻"], game.houses[3].pet.id), ([KEPT], 0, "中枢第 1 只"))
        self.assertIn("第 3 座", whys[0])

    def test_swapped_for_another_of_the_same_kind(self):
        """第 3 座原来是 30 分的，用户换成了要派走的那只，同一种：列表里看着没变，点开看评分才知道。"""
        def bench(n, score):
            return pet(f"中枢第 {n} 只", 1, {2: score, 3: 11 + n})
        game, states, whys = self.go([(1, None, {}), (1, None, {}), (1, "中枢第 1 只", {})], [bench(1, 30), bench(2, 44)], dict(n1="中枢第 2 只"),
                                     lambda game: game.settle(game.houses[3], game.pets["中枢第 2 只"]) or game.met.clear())
        self.assertEqual((states, game.sent["精确派驻"], game.houses[3].pet.id), ([KEPT], 0, "中枢第 2 只"))
        self.assertIn("第 3 座", whys[0])

    def test_the_next_in_a_chain_waits_for_the_one_before(self):
        """第 1 座没换成，它那只还在上面歇着（仓库满了，没有小锤子）：第 2 座就不能去拿它。"""
        def full(game):
            game.houses[1].full = True
            game.pets["中枢第 3 只"].team = True
        game, states, whys = self.go([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {})], [wood(1, 30), wood(2, 20), wood(3, 50)], dict(n1="中枢第 3 只", n2="中枢第 1 只"), full)
        self.assertEqual((states, game.sent["精确派驻"], game.houses[1].pet.id), ([KEPT, KEPT], 1, "中枢第 1 只"))
        self.assertIn("还在第 1 座上", whys[1])

    def test_an_empty_place_filled_by_the_one_just_replaced(self):
        """换下来的那只自己跑去填了空岗：清单上那一处写着没人，照样换。"""
        def stone(n, wood, stone):
            return pet(f"中枢第 {n} 只", 2, {3: wood, 4: stone})
        game, states, _ = self.go([(2, "中枢第 1 只", {}), (3, None, {}), (2, "中枢第 3 只", {})], [stone(1, 30, 30), wood(2, 50), stone(3, 20, 45), wood(4, 60)],
                                  dict(n1="中枢第 2 只", n3="中枢第 4 只", n2="中枢第 3 只"), roam=1)
        self.assertEqual((states, [(number, one.id, was and was.id) for number, one, was, _ in game.puts]),
                         ([DONE] * 3, [(1, "中枢第 2 只", "中枢第 1 只"), (3, "中枢第 4 只", "中枢第 3 只"), (2, "中枢第 3 只", "中枢第 1 只")]))

    def test_someone_far_down_the_page_is_looked_for(self):
        crowd = [wood(n, 90) for n in range(2, 30)]
        game, states, _ = self.go([(2, None, {})], [wood(1, 30), *crowd], dict(n1="中枢第 1 只"),
                                  lambda game: setattr(game.pets["中枢第 1 只"], "level", 0))
        self.assertEqual(states, [DONE])

    def test_one_drag_the_game_ignored_is_not_the_end(self):
        def deaf(game):
            game.pets["中枢第 1 只"].level = 0
            real, dropped = game.act, []
            game.act = lambda step: dropped.append(1) if step.act == "拖" and game.page == STATION and not dropped else real(step)
        _, states, whys = self.go([(2, None, {})], [wood(1, 30), *(wood(n, 90) for n in range(2, 30))], dict(n1="中枢第 1 只"), deaf)
        self.assertEqual((states, whys), ([DONE], [""]))

    def test_a_twin_at_work_is_not_dragged_away(self):
        """木工房闲着的时候，上面那只算歇着：没有小锤子，点了也不会问，直接就拽走了。一模一样的分不清，就不换。"""
        def bench(n, score):
            return pet(f"中枢第 {n} 只", 1, {2: score, 3: 11})
        _, states, whys = self.go([(1, "中枢第 1 只", {}), (1, "中枢第 2 只", {})], [bench(1, 50), bench(2, 20), bench(3, 50)], dict(n2="中枢第 3 只"))
        self.assertEqual(states, [KEPT])
        self.assertIn("一模一样", whys[0])
        game, states, _ = self.go([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {})], [wood(1, 50), wood(2, 20), wood(3, 50)], dict(n2="中枢第 3 只"))      # 在干活的有小锤子，分得清
        self.assertEqual((states, game.puts[0][1].id), ([DONE], "中枢第 3 只"))

    def test_a_twin_this_very_run_left_resting(self):
        """刚派去第 1 座的那只，照看的分数和第 2 座要的那只一样，歇在没开工的铁匠棚里；要的那只反倒被游戏派去别处干活了。
        带锤子的恰好也是一只：不能当成没带的就是要派的，那是刚派好的。"""
        def iron(n, forge, care):
            return pet(f"中枢第 {n} 只", 4, {11: forge, 9: care})
        forge, nest = next(k for k, name in NAMES.items() if name == "铁匠棚"), next(k for k, name in NAMES.items() if name == "暖蛋窝")
        game, states, whys = self.go([(forge, "中枢第 1 只", {}), (nest, "中枢第 3 只", {}), (forge, None, {})], [iron(1, 29, 28), iron(2, 33, 28), iron(3, 20, 20)],
                                     dict(n1="中枢第 2 只", n2="中枢第 1 只"), lambda game: setattr(game.houses[3], "busy", True), roam=1)
        self.assertEqual((states, game.houses[1].pet.id, game.houses[3].pet.id), ([DONE, KEPT], "中枢第 2 只", "中枢第 1 只"))
        self.assertIn("一模一样", whys[1])

    def test_a_lookalike_whose_own_place_was_not_changed(self):
        """第 1 座没换成，那只还歇在上面；第 2 座换下来的和它一模一样。换回去的时候两只都没有小锤子，不能猜。"""
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {})], [wood(1, 30), wood(2, 30), wood(3, 50), wood(4, 40)])
        game = FakeGame(home, random.Random(5), roam=0)
        game.pets["中枢第 3 只"].team = game.houses[1].full = True
        walk = walk_through(game, offer(layout(home, n1="中枢第 3 只", n2="中枢第 4 只"), home), self.path)
        self.assertEqual([row["state"] for row in walk.book.rows], [KEPT, DONE])
        game.page = HOME
        walk = walk_through(game, dispatch.undo(self.path), self.path)
        self.assertEqual(([row["state"] for row in walk.book.rows], game.houses[1].pet.id, game.wrong), ([KEPT], "中枢第 1 只", []))

    def test_a_lookalike_in_a_place_that_never_shows_up(self):
        """第 3 座在列表里一直没认出来，列清单的时候上面歇着一只一模一样的：照那时候的算，不能当它不在。"""
        def hide(game):
            real = game.tiles
            game.houses[3].full = True
            game.tiles = lambda: tuple(tile if n != 3 else replace(tile, whole=False) for tile, n in zip(real(), game.shown()))
        _, states, whys = self.go([(2, "中枢第 1 只", {}), (3, None, {}), (2, "中枢第 3 只", {})], [wood(1, 30), wood(2, 50), wood(3, 50)], dict(n1="中枢第 2 只"), hide, roam=0)
        self.assertEqual(states, [KEPT])
        self.assertIn("一模一样", whys[0])

    def test_a_misread_score_is_checked_against_the_paper(self):
        """在岗那只的分数在格子里认错一位，刚好成了要派的那只的分：右边那张纸上写的不一样，就不能说「本来就在」。"""
        game, states, _ = self.go([(2, "中枢第 1 只", {})], [wood(1, 41), wood(2, 40)], dict(n1="中枢第 2 只"),
                                  lambda game: setattr(game, "misread", lambda one, value: 40 if one.id == "中枢第 1 只" else value))
        self.assertEqual((states, game.sent["精确派驻"]), ([KEPT], 0))

    def test_boxes_the_game_asks_with(self):
        for name, words in (("team", "编队"), ("mount", "坐骑")):
            with self.subTest(name=name):
                game, states, whys = self.go([(2, "中枢第 1 只", {}), (2, None, {})], [wood(1, 30), wood(2, 50), wood(3, 40)], dict(n1="中枢第 2 只", n2="中枢第 3 只"),
                                             lambda game: setattr(game.pets["中枢第 2 只"], name, True))
                self.assertEqual((sorted(states), game.sent["确认"], game.sent["取消"]), (sorted([KEPT, DONE]), 0, 1))          # 只跳过这一处
                self.assertIn(words, "".join(whys))

    def test_cancel_may_lead_back_to_the_detail_page(self):
        """点「取消」以后回到哪一屏没有样本：回到详情页也认，不能说成没见过的框。"""
        def box(game):
            game.pets["中枢第 2 只"].team = True
            real = game.land

            def land(x, y):
                asking = game.page == ASKING
                real(x, y)
                if asking and game.page == STATION:
                    game.go(DETAIL)
            game.land = land
        game, states, whys = self.go([(2, "中枢第 1 只", {}), (2, None, {})], [wood(1, 30), wood(2, 50), wood(3, 40)], dict(n1="中枢第 2 只", n2="中枢第 3 只"), box)
        self.assertEqual((sorted(states), self.walk.end, game.sent["确认"]), (sorted([KEPT, DONE]), "", 0))
        self.assertIn("编队", "".join(whys))

    def test_a_box_never_seen_before_is_left_alone(self):
        def strange(game):
            real = game.put

            def put():
                real()
                game.asked = "是否消耗星石立即完成派驻？"
                game.later = []
                game.go(ASKING)
            game.put = put
        game, states, _ = self.go([(2, "中枢第 1 只", {}), (2, None, {})], [wood(1, 30), wood(2, 50), wood(3, 40)], dict(n1="中枢第 2 只", n2="中枢第 3 只"), strange)
        self.assertEqual((states, game.page, self.walk.stay), ([HOT, WAIT], ASKING, True))
        self.assertEqual((game.sent["确认"], game.sent["取消"], game.sent["精确派驻"]), (0, 0, 1))
        self.assertIn("星石", self.walk.end)
        self.assertIn("没看到成没成", self.walk.told())

    def test_frozen_right_after_the_click(self):
        """点完画面卡住三秒、七秒：绝不再点一次。"""
        for drop in (0, 1):
            for seconds in (3, 7):
                with self.subTest(drop=drop, seconds=seconds):
                    def freeze(game):
                        real = game.put

                        def put():
                            real()
                            game.stuck = 2 * seconds
                        game.put = put
                    game, states, _ = self.go([(2, "中枢第 1 只", {})], [wood(1, 30), wood(2, 50)], dict(n1="中枢第 2 只"), freeze, drop=drop)
                    self.assertEqual((states, game.sent["精确派驻"]), ([DONE], 1))

    def test_a_click_sent_while_the_picture_is_stuck_is_not_repeated(self):
        """点开第 5 座的时候画面卡住七秒：缓过来，攒着的几下会一起算。要是又点了一下，第二下就落在点开以后的「排着的队」上。"""
        bench = [pet(f"中枢第 {n} 只", 1, {2: 40 + n, 3: 11}) for n in range(1, 6)]
        for seconds in (4, 7, 12):
            with self.subTest(seconds=seconds):
                def freeze(game):
                    real, once = game.do, []

                    def do(step):
                        if step.act == "点" and game.page == LIST and not once:
                            once.append(1)
                            game.stuck = 2 * seconds
                        real(step)
                    game.do = do
                game, states, _ = self.go([(1, None, {}) for _ in range(5)], bench, dict(n5="中枢第 5 只"), freeze, drop=0)
                self.assertEqual((game.sent["排着的队"], game.bad), (0, []))
                self.assertLessEqual(game.sent["一格建筑"], 2)              # 动手点开一次，要是退回来重走，最多再一次

    def test_a_click_the_game_ignored_is_tried_again(self):
        """列表在动的，点了没理就再点一次。列表一动不动的，看不出它理没理：这一处不换，退出来重走，下一处照样换。"""
        for quiet, states in ((False, [DONE, DONE]), (True, [KEPT, DONE])):
            with self.subTest(quiet=quiet):
                def deaf(game):
                    real, dropped = game.act, []
                    game.quiet = quiet
                    game.act = lambda step: dropped.append(1) if step.act == "点" and game.page == LIST and not dropped else real(step)
                game, got, _ = self.go([(2, None, {}), (2, None, {})], [wood(1, 30), wood(2, 40)], dict(n1="中枢第 1 只", n2="中枢第 2 只"), deaf, roam=0)
                self.assertEqual((got, game.bad), (states, []))

    def test_a_list_that_never_moves(self):
        """列表那一屏要是本来就一动不动，截图接口不给新画面：没有新画面不等于卡住，照样要走得完，拖到头也一样。"""
        kinds = [((1, 2, 5, 3, 7)[n * 7 % 11 % 5], None, {}) for n in range(23)]
        kinds[21], kinds[1] = (3, "中枢第 1 只", {}), (3, None, {})
        pets = [pet("中枢第 1 只", 6, {4: 30}), pet("中枢第 2 只", 6, {4: 50})]
        _, states, _ = self.go(kinds, pets, dict(n22="中枢第 2 只", n2="中枢第 1 只"), lambda game: setattr(game, "quiet", True), roam=0)
        self.assertEqual(states, [DONE, DONE])

    def test_a_slow_server(self):
        """点完十五秒服务器才换，详情页每回刚打开又有两眼没看清：不能等都不等就说没换。"""
        def slow(game):
            put, spot, turn, blinks = game.put, game.spot, game.go, []

            def later():
                put()
                game.later = [(game.clock + 30, house, one) for _, house, one in game.later]
            game.put, game.go = later, lambda page: (turn(page), blinks.__setitem__(slice(None), [1, 1]))
            game.spot = lambda: None if blinks and not game.hidden and blinks.pop() else spot()
        _, states, whys = self.go([(2, "中枢第 1 只", {})], [wood(1, 30), wood(2, 50)], dict(n1="中枢第 2 只"), slow, roam=0)
        self.assertEqual((states, whys), ([DONE], [""]))

    def test_the_end_always_says_why(self):
        def blind(game):
            game.tiles = lambda: ()

        def flicker(odd):
            def prepare(game):
                real, turn = game.where, []
                game.where = lambda: None if turn.append(1) or len(turn) % 2 == odd else real()
            return prepare
        for name, prepare in (("列表读不出来", blind), ("这一眼认得下一眼认不得", flicker(0)), ("反过来", flicker(1))):
            with self.subTest(name=name):
                _, states, _ = self.go([(2, None, {})], [wood(1, 30)], dict(n1="中枢第 1 只"), prepare)
                self.assertEqual(states, [WAIT])
                self.assertRegex(self.walk.end, "^[^，。].+没有再动。$")

    def test_stuck_for_good(self):
        """点开一座以后画面再也没动过：等一阵，停下说清楚，不再点。"""
        def freeze(game):
            real = game.do
            game.do = lambda step: (setattr(game, "stuck", 9999) if step.act == "点" and game.page == LIST else None, real(step))
        game, states, _ = self.go([(2, None, {})], [wood(1, 30)], dict(n1="中枢第 1 只"), freeze, drop=0)
        self.assertEqual((states, self.walk.stay, [step.act for step in game.queue].count("点")), ([KEPT], True, 1))
        self.assertIn("停住了", self.walk.end)

    def test_the_click_was_not_received(self):
        def deaf(game):
            game.put = lambda: game.puts.append((game.open.number, game.pick, game.cur, False))
        game, states, whys = self.go([(2, "中枢第 1 只", {}), (2, None, {})], [wood(1, 30), wood(2, 50), wood(3, 40)], dict(n1="中枢第 2 只", n2="中枢第 3 只"), deaf, roam=0)
        self.assertEqual((states, game.sent["精确派驻"]), ([KEPT, KEPT], 2))
        self.assertIn("没有再点", whys[0])

    def test_the_same_place_is_never_clicked_twice(self):
        """清单里同一座写了两遍，头一下游戏又没理：第二遍也不许再点。"""
        home = small([(2, None, {})], [wood(1, 30)])
        card, game = offer(layout(home, n1="中枢第 1 只"), home), FakeGame(home, random.Random(5), roam=0)
        game.put = lambda: game.puts.append((game.open.number, game.pick, game.cur, False))
        walk = walk_through(game, replace(card, moves=card.moves * 2), self.path)
        self.assertEqual((game.sent["精确派驻"], [row["state"] for row in walk.book.rows]), (1, [KEPT, WAIT]))
        self.assertIn("已经点过一次", walk.end)

    def test_a_place_outside_the_allowed_part_is_not_clicked(self):
        """把「收取」认成了绿气泡：那里不许点，停下。"""
        game, states, _ = self.go([(2, None, {})], [wood(1, 30)], dict(n1="中枢第 1 只"), lambda game: setattr(game, "bubble", lambda: (1390, 845)))
        self.assertEqual((states, game.sent["收取"], game.sent["绿气泡"]), ([WAIT], 0, 0))
        self.assertIn("不对劲", self.walk.end)

    def test_someone_else_is_there_now(self):
        """清单列好以后岗位上换过人：停下来请他重看，一处都不点。"""
        def meddle(game):
            game.settle(game.houses[1], game.pets["中枢第 3 只"])
        game, states, _ = self.go([(2, "中枢第 1 只", {}), (2, "中枢第 5 只", {})], [wood(1, 30), wood(2, 50), wood(3, 40), wood(4, 45), wood(5, 20)],
                                  dict(n1="中枢第 2 只", n2="中枢第 4 只"), meddle)
        self.assertEqual((states, game.sent["精确派驻"], self.walk.stay, game.page), ([WAIT, WAIT], 0, False, LIST))
        self.assertIn("重新看一遍", self.walk.end)
        self.assertEqual(self.walk.told(), "一处都没换。")

    def test_already_there(self):
        game, states, _ = self.go([(2, "中枢第 1 只", {})], [wood(1, 30), wood(2, 50)], dict(n1="中枢第 2 只"), lambda game: game.settle(game.houses[1], game.pets["中枢第 2 只"]))
        self.assertEqual((states, game.sent["精确派驻"]), ([THERE], 0))

    def test_a_queue_that_started_meanwhile(self):
        def queue(game):
            game.houses[1].busy = True
        _, states, whys = self.go([(1, None, {})], [pet("中枢第 1 只", 1, {2: 50, 3: 11})], dict(n1="中枢第 1 只"), queue)
        self.assertEqual(states, [KEPT])
        self.assertIn("正在做东西", whys[0])

    def test_taken_back_halfway(self):
        home = small([(2, None, {}), (2, None, {})], [wood(1, 30), wood(2, 50)])
        card, asked = offer(layout(home, n1="中枢第 1 只", n2="中枢第 2 只"), home), []
        game = FakeGame(home, random.Random(5), roam=0)
        walk = walk_through(game, card, self.path, may=lambda: not asked.append(1) and len(asked) < 2)
        self.assertEqual(([row["state"] for row in walk.book.rows], game.sent["精确派驻"]), ([DONE, WAIT], 1))
        self.assertIn("收回", walk.end)

    def test_nothing_is_clicked_when_it_cannot_be_written_down(self):
        real = dispatch.Book.mark
        with mock.patch.object(dispatch.Book, "mark", lambda book, i, state, why="": (_ for _ in ()).throw(OSError("满了")) if state == HOT else real(book, i, state, why)):
            home = small([(2, None, {})], [wood(1, 30)])
            card, game = offer(layout(home, n1="中枢第 1 只"), home), FakeGame(home, random.Random(5))
            walk = walk_through(game, card, self.path)
        self.assertEqual(game.sent["精确派驻"], 0)
        self.assertIn("记不下", walk.end)

    def test_a_disk_that_stalls_between_looking_and_clicking(self):
        """核对过了，把「点了」写到盘上时硬盘停了半分钟，这时候选中的已经不是它了：要重新核一眼才点。"""
        now, real = [0.], dispatch.Book.mark
        def stall(book, i, state, why=""):
            real(book, i, state, why)
            if state == HOT:
                now[0] += 30
                self.game.pick = self.game.pets["中枢第 3 只"]
        home = small([(2, None, {})], [wood(1, 30), wood(2, 50), wood(3, 40)])
        card, self.game = offer(layout(home, n1="中枢第 2 只"), home), FakeGame(home, random.Random(5), roam=0)
        with mock.patch.object(dispatch.Book, "mark", stall), mock.patch.object(dispatch.time, "monotonic", lambda: now[0]):
            walk = walk_through(self.game, card, self.path)
        self.assertEqual((self.game.sent["精确派驻"], [row["state"] for row in walk.book.rows]), (0, [KEPT]))
        self.assertIn("没换的", dispatch.story(self.path))

    def test_the_mouse_happens_to_rest_on_the_bubble(self):
        """列表里那一格刚好在气泡上面：点开以后气泡就是放大的，要先把鼠标挪开。"""
        def over(game):
            game.bubble = lambda: (322, 324)
        _, states, whys = self.go([(2, None, {})], [wood(1, 30)], dict(n1="中枢第 1 只"), over)
        self.assertEqual((states, whys), ([DONE], [""]))

    def test_nothing_is_written_between_the_last_look_and_the_click(self):
        """带话的那一步，作业会先存一张图。点「精确派驻」这一步不能带话，不然又要等硬盘。"""
        home = small([(2, None, {})], [wood(1, 30)])
        card, game, seen = offer(layout(home, n1="中枢第 1 只"), home), FakeGame(home, random.Random(5)), []
        real = game.do
        game.do = lambda step: (seen.append(step), real(step))
        walk_through(game, card, self.path)
        at = next(i for i, step in enumerate(seen) if step.act == PUT)
        self.assertEqual((seen[at].note, seen[at - 1].act, seen[at - 1].note), ("", "看", ""))
        self.assertIn("砍树点（第 1 座）", "".join(step.note for step in seen[at - 4:at]))        # 话在前面就说了

    def test_the_name_on_the_page_counts_not_the_picture_in_the_list(self):
        """列表里照图认错了是哪种建筑：点开看名字，对的就照换；名字也对不上，才是家园变过了。"""
        def picture(game):
            real = game.tiles
            game.tiles = lambda: tuple(replace(tile, kinds=(7,)) for tile in real())
        _, states, _ = self.go([(2, None, {})], [wood(1, 30)], dict(n1="中枢第 1 只"), picture)
        self.assertEqual(states, [DONE])

        def rebuilt(game):
            game.houses[1].kind = 7
        game, states, _ = self.go([(2, None, {}), (2, None, {})], [wood(1, 30), wood(2, 40)], dict(n1="中枢第 1 只", n2="中枢第 2 只"), rebuilt)
        self.assertEqual((states, game.sent["精确派驻"], self.walk.stay), ([WAIT, WAIT], 0, False))
        self.assertIn("家园变过了", self.walk.end)

    def test_a_still_picture_is_not_trusted(self):
        """最后核对要一张新的画面。画面停住了，照旧的那张看着都对，也不点。"""
        home = small([(2, None, {})], [wood(1, 30)])
        card, game = offer(layout(home, n1="中枢第 1 只"), home), FakeGame(home, random.Random(5))
        real, asked = game.tick, []
        game.tick = lambda: real() and not (game.page == STATION and game.pick is not None and asked.append(1) is None and len(asked) > 6)
        walk = walk_through(game, card, self.path)
        self.assertEqual(game.sent["精确派驻"], 0)
        self.assertIn("停住了", walk.end)

    def test_put_back(self):
        """换过去，再照 undo() 给的清单换回来，和原来一模一样。"""
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {}), (2, "中枢第 3 只", {})], [wood(1, 30), wood(2, 20), wood(3, 40), wood(4, 50)])
        game = FakeGame(home, random.Random(5))
        before = {n: house.pet.id for n, house in game.houses.items()}
        walk_through(game, offer(layout(home, n3="中枢第 4 只", n1="中枢第 3 只", n2="中枢第 1 只"), home), self.path)
        self.assertNotEqual({n: house.pet.id for n, house in game.houses.items()}, before)
        back = dispatch.undo(self.path)
        game.page = HOME
        game.puts.clear()
        walk = walk_through(game, back, self.path)
        self.assertEqual({n: house.pet.id for n, house in game.houses.items()}, before)
        self.assertEqual([row["state"] for row in walk.book.rows], [DONE] * 3)

    def test_putting_back_stops_where_the_chain_breaks(self):
        """换回去的时候，前一处没成（它进了编队），后面等着它让出来的那一处也不能动：那只还在上面歇着，点了会被直接拽走。"""
        home = small([(2, "中枢第 1 只", {}), (2, "中枢第 2 只", {})], [wood(1, 30), wood(2, 20), wood(3, 50)])
        game = FakeGame(home, random.Random(5), roam=0)
        walk_through(game, offer(layout(home, n1="中枢第 3 只", n2="中枢第 1 只"), home), self.path)
        self.assertEqual({n: house.pet.id for n, house in game.houses.items()}, {1: "中枢第 3 只", 2: "中枢第 1 只"})
        game.page, game.pets["中枢第 2 只"].team, game.houses[2].full = HOME, True, True
        walk = walk_through(game, dispatch.undo(self.path), self.path)
        self.assertEqual([row["state"] for row in walk.book.rows], [KEPT, KEPT])
        self.assertEqual({n: house.pet.id for n, house in game.houses.items()}, {1: "中枢第 3 只", 2: "中枢第 1 只"})

    def test_many_homes_with_everything_going_wrong(self):
        """会丢点击、卡住、弹框、认错字、用户半路插手。派错、点到别的按钮、说假话，一次都不许有。"""
        done = tried = 0
        for seed in range(120):
            if (one := trial(seed, self.path)) is None:
                continue
            card, walk, game, wrong = one
            self.assertEqual(wrong, [], (seed, walk.end, [(row["building"], row["state"], row["why"]) for row in walk.book.rows]))
            tried += len(card.moves)
            done += sum(row["state"] == DONE for row in walk.book.rows)
        self.assertGreater(tried, 150)
        self.assertGreater(done / tried, .35)           # 家园里换过人就整件停下，一回里后面的都算没动

    def test_many_homes_put_back_with_everything_going_wrong(self):
        done = tried = 0
        for seed in range(500, 600):
            one = trial(seed, self.path)
            if one is None or (one := back_again(one[1], one[2], self.path)) is None:
                continue
            card, walk, game, wrong = one
            self.assertEqual(wrong, [], (seed, walk.end, [(row["building"], row["state"], row["why"]) for row in walk.book.rows]))
            tried += len(card.moves)
            done += sum(row["state"] in (DONE, THERE) for row in walk.book.rows)
        self.assertGreater(tried, 40)
        self.assertGreater(done / tried, .3)

    def test_quiet_homes_get_everything_done(self):
        done = tried = 0
        for seed in range(60):
            if (one := trial(seed, self.path, {"lag": 2})) is None:
                continue
            card, walk, game, wrong = one
            self.assertEqual((wrong, walk.end), ([], ""), seed)
            tried += len(card.moves)
            done += sum(row["state"] == DONE for row in walk.book.rows)
            for row in walk.book.rows:
                self.assertTrue(row["state"] in (DONE, THERE) or re.search("一模一样|正在别的建筑里干活|那一处没换成", row["why"]), (seed, row["building"], row["why"]))
        self.assertGreater(done / tried, .8)


def plain(text):
    """去掉是哪一座、哪一种，好归在一起数。"""
    return re.sub("|".join(one.name for one in DATA.species.values()), "它", re.sub(r"「[^」]*」|\d+", "…", text))


def report(times, first=0):
    """跑很多回，每回换过去、再换回来。说清楚：派错几次、点到别的按钮几次、没做完的停在哪。"""
    count, states, whys, ends, sent = Counter(), Counter(), Counter(), Counter(), Counter()
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(dispatch.os, "fsync", lambda fd: None):
        path = Path(folder) / "moves.json"
        for seed in range(first, first + times):
            if (one := trial(seed, path)) is None:
                count["没有能换的"] += 1
                continue
            for what in ("换过去", "换回来"):
                card, walk, game, wrong = one
                count[what] += 1
                count["清单上的"] += len(card.moves)
                count["派错、点错、说假话"] += len(wrong)
                count["用户自己刚放上去的又被拽走，画面上看不出来"] += game.torn
                for text in wrong:
                    print(seed, what, text)
                states.update(row["state"] for row in walk.book.rows)
                whys.update(plain(row["why"]) for row in walk.book.rows if row["state"] == KEPT)
                ends[plain(walk.end) or "走完了"] += 1
                sent += game.sent
                game.sent, game.torn = Counter(), 0
                if what == "换回来" or (one := back_again(walk, game, path)) is None:
                    break
    for name, rows in (("", count), ("每一处", states), ("没换的缘故", whys), ("怎么结束的", ends), ("点到了什么", sent)):
        print(name, *(f"\n  {n:5d}  {what}" for what, n in rows.most_common()))


if __name__ == "__main__":
    if sys.argv[1:2] and sys.argv[1].isdigit():
        report(*map(int, sys.argv[1:3]))
    else:
        unittest.main()
