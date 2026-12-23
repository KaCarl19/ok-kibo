"""家园派驻：读画面、拼现状、走一遍要点哪里、换人清单。

画面全是画出来的：小图是随机色块，字用带颜色的方块代替，假的认字函数按颜色翻回文字。位置照真图量到的写，不从被测代码里取。
"""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from src.kibo.home import read
from src.kibo.home.assign import plan
from src.kibo.home.data import NoHomeData
from src.kibo.home.model import read_home
from src.kibo.home.read import Icons, Seen, Station, Tile, Worker, merge, page, plan_walk, seats, swaps
from tests.test_home_model import RAW_DATA, sample

MORE = [{"id": 5, "name": "独木", "size": 1, "labors": {"3": [10, 60]}, "recommended": False, "graze": []},
        {"id": 6, "name": "灯灯", "size": 2, "labors": {"4": [10, 60]}, "recommended": False, "graze": []}]
DATA = sample(species=RAW_DATA["species"] + MORE)
LABORS = list(DATA.labors)
PETS = [(1, "", 0, 0), (2, "", -8, 7.5), (3, "", 0, 0), (4, "", 8, 8), (5, "", 0, 0), (6, "", 0, 0), (1, "s1", 0, 0)]
SHOPS = [[1], [2, 3], [5], [7]]             # 砍树点和水晶台共用一张图


def blocks(rng, high, wide, cell, colours, rough=.9):
    """随机色块拼成的椭圆小图，带透明边和深色描边。"""
    rows, cols = -(-high // cell), -(-wide // cell)
    art = colours[rng.integers(0, len(colours), (rows, cols))].repeat(cell, 0).repeat(cell, 1)[:high, :wide]
    y, x = np.mgrid[:high, :wide]
    r = ((y - high / 2 + .5) / (high / 2 * rough)) ** 2 + ((x - wide / 2 + .5) / (wide / 2 * rough)) ** 2
    out = np.dstack([art, np.where(r <= 1, 255, 0)]).astype(np.uint8)
    out[(r <= 1) & (r > .8), :3] = 25
    return out


def some_icons(seed=3):
    rng = np.random.default_rng(seed)
    many = rng.integers(40, 225, (24, 3))
    greens = np.array([[60, 160, 90], [90, 200, 120], [70, 180, 60], [110, 215, 150]])
    pets = []
    for _ in PETS:
        first = blocks(rng, 48, 48, 3, many, rng.uniform(.6, .9))
        frames = [first.copy() for _ in range(read.FRAMES)]
        for i, frame in enumerate(frames[1:], 1):       # 每一帧有一小块不一样
            frame[18:26, 14 + i:22 + i, :3] = many[i]
        pets.append(np.stack(frames))
    about = {"kind": "home_icons", "schema": 1, "version": "1", "labors": LABORS, "buildings": SHOPS,
             "names": {str(k): v.name for k, v in DATA.buildings.items()}, "pets": [list(row) for row in PETS]}
    return about, dict(labor=np.stack([blocks(rng, 72, 72, 9, many) for _ in LABORS]),
                       building=np.stack([blocks(rng, 112, 112, 7, many) for _ in SHOPS]), pet=np.stack(pets),
                       grass=blocks(rng, 193, 330, 6, greens, 1.), lock=blocks(rng, 36, 30, 5, many, 1.))


ABOUT, ART = some_icons()
ICONS = Icons(ABOUT, **ART)


class Page:
    """画一屏 1920×1080 的假画面。"""

    def __init__(self, title="", seed=1):
        rng = np.random.default_rng(seed)
        self.image = cv2.resize(rng.integers(90, 190, (27, 48, 3), np.uint8), (1920, 1080), interpolation=cv2.INTER_CUBIC)
        self.words = {}
        if title:
            self.text(title, 143, 48)

    def text(self, words, x, y, wide=20, high=10):
        code = next((k for k, v in self.words.items() if v == words), 5 + 6 * len(self.words))      # 编号隔开几格，缩放以后也不会串。同样的字共用一个
        self.words[code] = words
        self.image[round(y - high / 2):round(y + high / 2), round(x - wide / 2):round(x + wide / 2)] = 250, code, 2

    def ocr(self, part):
        """一块一块地找色块，按中间的颜色翻回文字，从左到右连起来。"""
        blue, code, red = (part[..., i].astype(int) for i in range(3))
        count, spots, stats, centre = cv2.connectedComponentsWithStats(((blue > 244) & (red < 12)).astype(np.uint8))
        found = []
        for i in range(1, count):
            key = round(float(np.median(code[spots == i])))
            if stats[i, cv2.CC_STAT_AREA] >= 60 and (near := [k for k in self.words if abs(k - key) <= 2]):
                found.append((centre[i][0], self.words[near[0]]))
        return "".join(words for _, words in sorted(found))

    def put(self, art, x, y, scale, smooth=True, turn=0):
        """把带透明的小图画在以 (x, y) 为中心的地方，scale 是一个贴图像素占几个屏幕像素，turn 是顺时针转几度。"""
        high, wide = art.shape[:2]
        x0, y0 = int(x - wide * scale / 2) - 1, int(y - high * scale / 2) - 1
        w, h = int(wide * scale) + 4, int(high * scale) + 4
        move = np.float32([[scale, 0, x - wide * scale / 2 - x0 + scale / 2 - .5], [0, scale, y - high * scale / 2 - y0 + scale / 2 - .5]])
        art = art.astype(np.float32)
        if smooth and scale < .7:
            art, move = cv2.GaussianBlur(art, (0, 0), .35 / scale), move
        if turn:
            spin = cv2.getRotationMatrix2D((x - x0 - .5, y - y0 - .5), -turn, 1)
            move = (np.vstack([spin, [0, 0, 1]]) @ np.vstack([move, [0, 0, 1]]))[:2]
        big = cv2.warpAffine(art, move, (w, h), flags=cv2.INTER_LINEAR)
        top, left = max(0, -y0), max(0, -x0)
        area = self.image[y0 + top:y0 + h, x0 + left:x0 + w]
        big = big[top:top + area.shape[0], left:left + area.shape[1]]
        alpha = big[..., 3:] / 255
        area[:] = np.clip(area * (1 - alpha) + big[..., :3] * alpha, 0, 255).astype(np.uint8)

    def pet(self, which, x, y, p, frame=0, turn=0):
        dx, dy = (v * p / 3 for v in PETS[which][2:])
        c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
        self.put(ART["pet"][which, frame], x + dx * c - dy * s, y + dx * s + dy * c, p, smooth=False, turn=turn)

    def label(self, labor, score, x, y, scale, gap):
        self.image[round(y - 11):round(y + 12), round(x - 14):round(x + 84)] = 60, 70, 60
        self.put(ART["labor"][LABORS.index(labor)], x, y, scale)
        if score is not None:
            self.text(str(score), x + gap, y + 2)

    def counts(self, numbers, mode="NUM"):
        self.text(mode, 1791, 156)
        for i, (labor, n) in enumerate(numbers.items()):
            self.put(ART["labor"][LABORS.index(labor)], 1773 if i == 0 else 1780, 304 + 59 * i, .5)
            self.text(str(n), 1807, 304 + 59 * i)


def hub_page(numbers=None, **more):
    shot = Page("家园中枢")
    shot.counts(numbers or {labor: i + 1 for i, labor in enumerate(LABORS)}, **more)
    shot.text("25753/32700", 1425, 908, 60)
    return shot


def crew_page(hand=(), box=(), used="6/8", slide=0, down=0, name="小屋一"):
    """hand、box：一行一行的格子；格子是 (第几张小图, {工种: 评分}, 标签) 或 None。标签写「－」的，画左上角那个圆钮。slide、down：两边各往上拖了多少像素。"""
    shot = Page("劳作管理")
    shot.text(used, 1693, 285)
    shot.text(name, 170, 1022, 60)
    for rows, x, y, step, line, scale, p, (cx, cy), up, gap, off in (
            (hand, 1338.75, 429.75, 140.8, 142.4, .384, 1.92, (27.4, -48.65), 22.6, 32, slide),
            (box, 71.25, 262.75, 144.8, 146.4, .48, 2.16, (34.25, -73.65), 28, 39, down)):
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                if cell is None or not 100 < (bottom := y + r * line - off) < 1000:
                    continue
                which, labors, *tag = cell
                at = x + c * step
                if which is not None:
                    shot.pet(which, at + cx, bottom + cy, p)
                small, hung = scale / .48, tag and tag != ["－"]
                if tag == ["－"]:
                    spot = round(at + cx - 58), round(bottom + cy - 36)
                    cv2.circle(shot.image, spot, 17, (225, 245, 254), -1)
                    cv2.rectangle(shot.image, (spot[0] - 8, spot[1] - 2), (spot[0] + 8, spot[1] + 1), (52, 46, 42), -1)
                elif hung:
                    shot.image[round(bottom - 20 * small):round(bottom + 6 * small), round(at + cx - 50 * small):round(at + cx + 50 * small)] = 225, 236, 245
                    shot.text(tag[0], at + cx, bottom - 8, 60)
                bottom -= small * ({1: 36.5, 2: 46, 3: 41} if hung else {3: 9.5}).get(len(labors), 0)      # 有几个工种，标签就停在不同的高度
                for i, (labor, score) in enumerate(reversed(labors.items())):
                    shot.label(labor, score, at, bottom - i * up, scale, gap)
    return shot


def list_page(tiles, slide=0, tail=()):
    """tiles：{第几格: (第几张建筑图, 状态, 第几只奇波或 None, 锁没锁)}。tail：只露出上半截的 {第几格: 牌子上的字，空的表示有气泡}。"""
    shot = Page("建筑管理")
    for at, (shop, state, who, locked) in tiles.items():
        x, y = 173.5 + 347 * (at % 4), 247.5 + 307 * (at // 4) - slide
        shot.put(ART["grass"], x + 165 * .905, y + 96.5 * .905, .905)
        if shop is not None:
            shot.put(ART["building"][shop], x + 130, y + 62.5, 1.045)
        if who is not None:
            shot.pet(who, x + 202, y + 26.5, 2.4, frame=5)
        if locked:
            shot.put(ART["lock"], x + 240.5, y - 3, .8)
        shot.image[round(y + 118):round(y + 158), round(x + 30):round(x + 250)] = 225, 240, 250
        shot.text(state, x + 157, y + 133)
        cv2.circle(shot.image, (round(x + 77.5), round(y - 34.5)), 36, (72, 188, 249), 5)
    for at, words in dict(tail).items():
        x, y = 173.5 + 347 * (at % 4), 247.5 + 307 * (at // 4) - slide
        if words:
            shot.text(words, x + 80, y - 30, 60)
        else:
            cv2.circle(shot.image, (round(x + 77.5), round(y - 34.5)), 36, (72, 188, 249), 5)
    return shot


def detail_page(name="砍树点", wild=(("伐木棚", "4/4"),), who=4, labors=None, percent="采集效率提升23%", mode="自由派驻中…", state="奇波正在工作中"):
    shot = Page()
    shot.text(name, 150, 191, 60)
    for i, (what, built) in enumerate(wild):
        shot.text(what, 112, 301 + 32 * i)
        shot.text(built, 240, 301 + 32 * i)
    if who is not None:
        shot.pet(who, 495, 340.7, 2.4, frame=2, turn=6)
    for i, (labor, score) in enumerate(reversed((labors or {3: 60}).items() if who is not None else ())):
        shot.label(labor, score, 450, 381.75 - 28 * i, .48, 43)
    shot.text(mode, 490, 410)
    shot.text(percent, 390, 446, 100)
    shot.text(state, 790, 846, 100)
    for i, (item, much) in enumerate((("木头", "大量产出"), ("树皮", "中量产出"))):
        shot.text(item, 350 + 162 * i, 649)
        shot.text(much, 352 + 162 * i, 675, 60)
    shot.text("60/时", 546, 929, 40)
    return shot


def shop_page(at, title, mode="精确派驻中…", labor=2, score=65, who=0):
    """加工、料理、孵化、锻造的详情页：整块跟着绿气泡挪了位置，标签比采集那种偏右 7 个像素，名字也可能写在别处。at 是气泡在哪。"""
    shot, (x, y) = Page(), at
    shot.text("木工房", *title, 60)
    if who is not None:
        shot.pet(who, x + 101, y + 45.7, 2.4, frame=2, turn=6)
    cv2.circle(shot.image, at, 26, (227, 253, 253), -1)
    cv2.circle(shot.image, at, 21, (79, 134, 113), -1)
    shot.label(labor, score, x + 63, y + 86.75, .48, 36)
    shot.text(mode, x + 95, y + 115, 60)
    return shot


def look(reader, shot, **more):
    return reader(shot.image, shot.ocr, icons=ICONS, **more)


class IconFileTests(unittest.TestCase):
    def test_round_trip_and_plain_words_when_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(NoHomeData) as caught:
                read.load_icons(folder)
            self.assertIn("本机没有", str(caught.exception))
            place = Path(folder) / "12"
            place.mkdir()
            np.savez_compressed(place / read.ICONS, about=np.array(json.dumps(ABOUT)), **ART)
            read.load_icons.cache_clear()
            icons = read.load_icons(folder)
            self.assertEqual((list(icons.labors), len(icons.pets)), (LABORS, len(PETS)))
            np.savez_compressed(place / read.ICONS, about=np.array(json.dumps(dict(ABOUT, schema=9))), **ART)
            read.load_icons.cache_clear()
            with self.assertRaises(NoHomeData):
                read.load_icons(folder)
        read.load_icons.cache_clear()

    def test_real_pack(self):
        try:
            icons = read.load_icons()
        except NoHomeData as error:
            self.skipTest(str(error))
        self.assertEqual(len(icons.labors), 9)
        self.assertGreater(len(icons.pets), 200)
        self.assertEqual(icons.art.shape[1:], (read.FRAMES, 48, 48, 4))


class PageTests(unittest.TestCase):
    def test_which_page(self):
        home = Page()
        home.text("家园中枢", 1784, 727, 60)
        home.text("离开家园", 1784, 802, 60)
        for shot, name in ((home, "家园"), (hub_page(), "家园中枢"), (crew_page(), "劳作管理"), (list_page({}), "建筑管理"),
                           (detail_page(), "建筑详情"), (Page("背包"), None), (Page(), None)):
            with self.subTest(name=name):
                self.assertEqual(look(page, shot), name)

    def test_readers_refuse_the_wrong_page_and_odd_frames(self):
        for reader in (read.read_hub, read.read_workers, read.read_buildings, read.read_building):
            self.assertIsNone(look(reader, Page("背包")), reader.__name__)
            for frame in (None, np.zeros((1080, 1440, 3), np.uint8), np.zeros((360, 640, 3), np.uint8), np.zeros((1080, 1920), np.uint8)):
                self.assertIsNone(reader(frame, lambda part: "家园中枢", icons=ICONS), reader.__name__)

    def test_bigger_window_reads_the_same(self):
        shot = hub_page()
        shot.image = cv2.resize(shot.image, (2560, 1440), interpolation=cv2.INTER_LINEAR)
        self.assertEqual(look(read.read_hub, shot).counts, {labor: i + 1 for i, labor in enumerate(LABORS)})

    def test_level_is_read_without_touching_the_home_name(self):
        shot = Page()
        shot.text("离开家园", 1784, 802, 60)
        shot.text("83", 335, 51)
        shot.text("谁谁的家园", 416, 48, 60)
        said = []

        def ocr(part):
            said.append(shot.ocr(part))
            return said[-1]
        self.assertEqual(read.read_level(shot.image, ocr, icons=ICONS), 83)
        self.assertNotIn("谁谁", "".join(said))
        # 站着不动久了，右边的提示会收起来，圆牌还在；光有个数字、没有那圈亮边不算
        for bright, level in ((True, 83), (False, None)):
            shot = Page()
            if bright:
                cv2.circle(shot.image, (335, 51), 26, (240, 200, 190), -1)
            shot.text("83", 335, 51)
            self.assertEqual((look(page, shot), look(read.read_level, shot)), ("家园" if bright else None, level))
        self.assertIsNone(look(read.read_level, hub_page()))


class HubTests(unittest.TestCase):
    def test_counts_follow_the_icons(self):
        hub = look(read.read_hub, hub_page({3: 12, 2: 5, 9: 0}))
        self.assertEqual(hub.counts, {3: 12, 2: 5, 9: 0})
        self.assertEqual(hub.food, (25753, 32700))

    def test_highest_scores_are_not_taken_for_counts(self):
        """圆钮转一下，同一列写的就成了最高评分。"""
        self.assertEqual(look(read.read_hub, hub_page(mode="MAX")).counts, {})

    def test_unclear_number_is_none(self):
        self.assertEqual(look(read.read_hub, hub_page({3: "l2", 2: 5})).counts, {3: None, 2: 5})

    def test_two_different_answers_count_as_unclear(self):
        shot, said = hub_page({3: 16}), []

        def ocr(part):
            text = shot.ocr(part)
            said.append(text)
            return "18" if text == "16" and said.count("16") == 2 else text
        self.assertEqual(read.read_hub(shot.image, ocr, icons=ICONS).counts, {3: None})


class WorkerTests(unittest.TestCase):
    HAND = [[(4, {3: 60}), (0, {2: 65, 3: 57}), (1, {3: 51, 4: 52})], [(5, {4: 73}), None, (6, {2: 40, 3: 41})]]
    BOX = [[(4, {3: 15}), (2, {5: 44, 6: 9}), None, (3, {11: 27, 9: 100})],
           [(5, {4: 40}), (0, {2: 36, 3: 16}, "骑乘小队"), (4, {3: 50}), None]]

    def kinds(self, rows):
        return [[cell and (cell.species, cell.labors) for cell in row] for row in rows]

    def test_both_sides(self):
        crew = look(read.read_workers, crew_page(self.HAND, self.BOX))
        self.assertEqual((crew.used, crew.room, crew.box), (6, 8, "小屋一"))
        self.assertEqual(self.kinds(crew.hub)[:2], [[(5, {3: 60}), (1, {2: 65, 3: 57}), (2, {3: 51, 4: 52})], [(6, {4: 73}), None, (1, {2: 40, 3: 41})]])
        self.assertEqual(self.kinds(crew.pets)[:2], [[(5, {3: 15}), (3, {5: 44, 6: 9}), None, (4, {11: 27, 9: 100})],
                                                     [(6, {4: 40}), (1, {2: 36, 3: 16}), (5, {3: 50}), None]])
        self.assertEqual([crew.hub[0][1].special, crew.hub[1][2].special], [False, True])
        self.assertEqual([cell and cell.busy for cell in crew.pets[1]], ["", "骑乘小队", "", None])
        x, y = crew.hub[0][0].at
        self.assertAlmostEqual(x, 1366.1 / 1920, places=2)
        self.assertAlmostEqual(y, 381.1 / 1080, places=2)

    def test_those_already_in_the_hub_have_a_button_instead_of_a_tag(self):
        """2026-12-23 实机：已经在中枢里的，小屋名单上不挂牌子，是左上角一个「－」圆钮。以前当成闲着的，三十二只都多算了一遍。"""
        hand = [[(4, {3: 60}, "－"), (0, {2: 65, 3: 57}, "－"), None]]
        box = [[(4, {3: 60}, "－"), (2, {5: 44, 6: 9}), (0, {2: 65, 3: 57}, "－"), (3, {11: 27, 9: 100}, "放牧中")]]
        for down in (0, 37):
            crew = look(read.read_workers, crew_page(hand, box * 3, down=down))
            for row in crew.pets[:2]:
                self.assertEqual(["派驻中", "", "派驻中", "放牧中"], [cell.busy for cell in row])
                self.assertEqual([5, 3, 1, 4], [cell.species for cell in row])
            self.assertEqual(["", "", None], [cell and cell.busy for cell in crew.hub[0]])        # 手册里人人都有这个圆钮，不说明什么

    def test_labels_stand_at_six_heights(self):
        """2026-12-23 实机：有几个工种、挂没挂牌子，标签停的高度都不一样。以前只认三种，另外三种读成一个标签都没有，
        挂着的牌子也跟着没了：18 只在放牧、解谜、骑乘的写成了闲着。"""
        one, two, three = {3: 60}, {2: 36, 4: 16}, {2: 45, 3: 41, 5: 40}
        rows = [[(4, one), (4, one, "放牧中"), (0, two), (0, two, "骑乘小队")], [(0, three), (0, three, "解谜小队"), (4, one, "战斗小队"), (4, one, "－")]]
        for down in (0, 61):
            crew = look(read.read_workers, crew_page([[(4, one, "－")]], rows * 2, down=down))
            seen = {cell.busy: cell for row in crew.pets for cell in row if cell and cell.busy}
            with self.subTest(down=down):
                self.assertEqual({"放牧中": one, "骑乘小队": two, "解谜小队": three, "战斗小队": one, "派驻中": one}, {busy: cell.labors for busy, cell in seen.items()})
                self.assertEqual({repr(one), repr(two), repr(three)}, {repr(cell.labors) for row in crew.pets for cell in row if cell and not cell.busy})
                self.assertEqual({5}, {cell.species for row in crew.pets for cell in row if cell and cell.labors == one})     # 头上露出来的够多，种类也认得

    def test_a_page_where_nearly_everyone_wears_a_tag(self):
        """第 19、20 间几乎都在放牧：哪个高度算「这一行」，不能跟着多数标签走。"""
        rows = [[(4, {3: 10 + r * 4 + c}, "放牧中") for c in range(4)] for r in range(3)]
        rows[1][2], rows[2][0] = (0, {2: 1, 3: 2, 4: 3}), (4, {3: 99})
        crew = look(read.read_workers, crew_page([[(4, {3: 60}, "－")]], rows, down=9))
        cells = [cell for row in crew.pets for cell in row if cell]
        self.assertEqual([({2: 1, 3: 2, 4: 3}, ""), ({3: 99}, "")], [(cell.labors, cell.busy) for cell in cells if cell.busy != "放牧中"])
        self.assertEqual([10, 11, 12, 13, 14, 15, 17, 19, 20, 21], [cell.labors[3] for cell in cells if cell.busy])

    def test_a_row_cut_off_at_the_bottom_does_not_drag_the_page_along(self):
        """最下面那行只露出标签、牌子还在画面外：看着像没挂牌子的停在别的高度。四只这样的也不能把整页带歪。"""
        empty = [None] * 4
        shot = crew_page([[(4, {3: 60}, "－")]], [empty, [(4, {3: 50}), None, None, None], empty, empty, empty, [(4, {3: n}, "放牧中") for n in (1, 2, 3, 4)]], down=20.75)
        shot.image[955:1000, :640] = 130
        first, *rest = look(read.read_workers, shot).pets
        self.assertEqual((5, {3: 50}, ""), (first[0].species, first[0].labors, first[0].busy))
        self.assertFalse([cell for row in (first[1:], *rest) for cell in row if cell])

    def test_an_unreadable_label_never_makes_someone_free(self):
        """标签没认出来：牌子还看得见就照牌子算；连有没有牌子都看不出来的，说没看清，不能当成闲着。"""
        shot = crew_page([[(4, {3: 60}, "－")]], [[(4, {3: 60}), (4, {3: 61}, "放牧中"), (4, {3: 62}), (4, {3: 63})]])
        noise = np.random.default_rng(5).integers(100, 160, (24, 32, 3))
        for c, y in ((1, 226), (2, 263), (3, 263)):                 # 图标糊了
            shot.image[y - 12:y + 12, 145 * c + 55:145 * c + 87] = noise
        shot.image[240:272, 340 + 145:470 + 145] = 130              # 最后一只连底下那块也看不清
        first, tagged, plain, lost = look(read.read_workers, shot).pets[0]
        self.assertEqual([({3: 60}, ""), ({}, "放牧中"), ({}, "")], [(one.labors, one.busy) for one in (first, tagged, plain)])
        self.assertEqual(({}, read.UNSURE), (lost.labors, lost.busy))
        self.assertTrue(read.UNSURE)

    def test_a_tag_nobody_can_read_still_hangs_there(self):
        """牌子上的字没认出来：标签停在挂着牌子的高度，就知道它挂着，标签也照样算它的。"""
        rows = [[(4, {3: 60}), (4, {3: 61}, "放牧中"), (0, {2: 4, 3: 5}, "解谜小队"), (4, {3: 62})]]
        shot = crew_page([[(4, {3: 60}, "－")]], rows)
        shot.words = {code: "" if words in ("放牧中", "解谜小队") else words for code, words in shot.words.items()}
        self.assertEqual([({3: 60}, ""), ({3: 61}, read.UNSURE), ({2: 4, 3: 5}, read.UNSURE), ({3: 62}, "")],
                         [(cell.labors, cell.busy) for cell in look(read.read_workers, shot).pets[0]])
        shot.words = {code: words or "旅行去了" for code, words in shot.words.items()}
        self.assertEqual(["", "在别的队伍里", "在别的队伍里", ""], [cell.busy for cell in look(read.read_workers, shot).pets[0]])

    def test_after_dragging_to_any_height(self):
        rows = [[(4, {3: 10 + r * 3 + c}) for c in range(3)] for r in range(7)]
        for slide in (57, 142, 203, 300):
            with self.subTest(slide=slide):
                crew = look(read.read_workers, crew_page(rows, slide=slide))
                seen = [cell.labors[3] for row in crew.hub for cell in row]
                self.assertGreaterEqual(len(seen), 9)
                self.assertEqual(seen, list(range(seen[0], seen[0] + len(seen))))

    def test_what_cannot_be_read_stays_empty(self):
        strange = [[(None, {3: 60}), (4, {3: "6o"}), (4, {3: 60})]]
        shot = crew_page(strange)
        shot.image[330:412, 1320:1412] = np.random.default_rng(5).integers(0, 200, (82, 92, 3))      # 没见过的奇波
        first, second, third = look(read.read_workers, shot).hub[0]
        self.assertEqual((first.species, first.labors), (None, {3: 60}))
        self.assertEqual((second.species, second.labors), (5, {3: None}))
        self.assertEqual((third.species, third.labors), (5, {3: 60}))

    def test_someone_without_a_label_is_not_an_empty_place(self):
        crew = look(read.read_workers, crew_page([[(4, {3: 60}), (4, {}), None]]))
        self.assertEqual([cell and (cell.species, cell.labors) for cell in crew.hub[0]], [(5, {3: 60}), (5, {}), None])


class BuildingListTests(unittest.TestCase):
    TILES = {0: (0, "工作中", 0, True), 1: (1, "工作中", 4, False), 2: (2, "待收取", None, False), 3: (3, "空闲中", 3, False),
             4: (1, "仓库已满", 1, False)}

    def test_everything_on_a_tile(self):
        tiles = look(read.read_buildings, list_page(self.TILES, tail={8: "", 9: "NO.10铁匠棚"}))
        self.assertEqual([t.number for t in tiles], [1, 2, 3, 4, 5, 9, 10])
        self.assertEqual([t.kinds for t in tiles], [(1,), (2, 3), (5,), (7,), (2, 3), (), (7,)])
        self.assertEqual([t.state for t in tiles], ["工作中", "工作中", "待收取", "空闲中", "仓库已满", None, None])
        self.assertEqual([t.locked for t in tiles], [True, False, False, False, False, None, None])
        self.assertEqual([t.someone for t in tiles], [True, True, False, True, True, None, None])
        self.assertEqual([t.species for t in tiles], [1, 5, None, 4, 2, None, None])
        self.assertEqual([t.whole for t in tiles], [True] * 5 + [False] * 2)
        self.assertAlmostEqual(tiles[1].at[0], 669 / 1920, places=2)

    def test_after_dragging(self):
        for slide, species in ((40, [1, 5, None, 4, 2]), (111, [2]), (163, [2, 6])):
            with self.subTest(slide=slide):
                shot = list_page({**self.TILES, 8: (2, "工作中", 5, True)}, slide=slide)
                tiles = look(read.read_buildings, shot)
                self.assertEqual([t.species for t in tiles if t.whole], species)
                self.assertTrue(all(t.number is None for t in tiles))          # 没有一格写着第几座，就不编

    def test_unknown_things_stay_unknown(self):
        shot = list_page({0: (None, "什么中", None, False)})
        shot.image[250:300, 350:400] = np.random.default_rng(2).integers(0, 200, (50, 50, 3))
        tile, = look(read.read_buildings, shot)
        self.assertEqual((tile.kinds, tile.state, tile.someone, tile.species), ((), None, None, None))

    def test_nothing_there(self):
        self.assertEqual(look(read.read_buildings, list_page({})), ())


class BuildingPageTests(unittest.TestCase):
    def test_everything(self):
        spot = look(read.read_building, detail_page(wild=(("伐木棚", "4/4"), ("果子屋", "3/5"))))
        self.assertEqual((spot.kind, spot.wild), (2, (("伐木棚", 4, 4), ("果子屋", 3, 5))))
        self.assertEqual((spot.percent, spot.mode, spot.state, spot.exp), (23, "自由派驻", "奇波正在工作中", 60))
        self.assertEqual((spot.someone, spot.species, spot.labors), (True, 5, {3: 60}))
        self.assertEqual(spot.makes, (("木头", "大量产出"), ("树皮", "中量产出")))

    def test_nobody_and_nothing_extra(self):
        spot = look(read.read_building, detail_page(wild=(), who=None, percent="", mode="未派驻奇波", state=""))
        self.assertEqual((spot.wild, spot.percent, spot.mode, spot.someone, spot.labors), ((), None, None, False, {}))

    def test_the_block_moves_with_the_green_bubble(self):
        """2026-12-23 实机：二十二座加工、料理、孵化的详情页，谁在、什么派驻方式一样都没读出来，因为只照采集那种的位置看。
        锻造铺的名字也写在别处，整座当成没点开。"""
        for at, title in (((271, 343), (150, 191)), ((159, 453), (131, 278))):
            with self.subTest(at=at):
                shot = shop_page(at, title)
                self.assertEqual("建筑详情", page(shot.image, shot.ocr, ICONS))
                spot = look(read.read_building, shot)
                self.assertEqual((1, "精确派驻", True, 1, {2: 65}), (spot.kind, spot.mode, spot.someone, spot.species, spot.labors))

    def test_a_building_named_in_the_quest_list_is_not_its_page(self):
        """锻造铺写名字的那块地方，在大世界里是任务栏：写着「去造一座木工房」不等于打开了木工房。"""
        shot = Page()
        shot.text("去造一座木工房", 131, 278, 60)
        self.assertIsNone(page(shot.image, shot.ocr, ICONS))

    def test_the_one_expected_is_not_there_yet(self):
        """预计自由派驻：图上画着一只半透明的，也写着它的评分，可它还没来。派驻方式没认出来的，光凭评分也不能说有人。"""
        spot = look(read.read_building, shop_page((271, 343), (150, 191), "预计自由派驻", who=None))
        self.assertEqual(("预计自由派驻", False, None, {2: 65}), (spot.mode, spot.someone, spot.species, spot.labors))
        self.assertIsNone(look(read.read_building, shop_page((271, 343), (150, 191), "看不清", who=None)).someone)

    def test_two_skills_and_expected_is_not_present(self):
        self.assertEqual(look(read.read_building, detail_page(who=1, labors={3: 51, 4: 52})).labors, {3: 51, 4: 52})
        self.assertEqual(look(read.read_building, detail_page(who=None, mode="预计自由派驻")).mode, "预计自由派驻")


def worker(species, labors, **more):
    return Worker(species, False, labors, more.pop("busy", ""), more.pop("at", (.5, .5)), **more)


def crew(hub=(), pets=(), used=None, room=8, box="一"):
    hub = tuple(tuple(row) for row in hub)
    return read.Crew(sum(cell is not None for row in hub for cell in row) if used is None else used, room, hub, box, tuple(tuple(row) for row in pets))


def tile(number, kinds, someone=True, species=None, state="工作中", **more):
    return Tile(number, (.1 * number, .3), tuple(kinds), state, more.get("locked", False), someone, species, more.get("whole", True))


def station(kind, species=None, labors=None, wild=(), someone=True):
    return Station(kind, tuple(wild), None, "自由派驻", someone, species, labors or {}, "奇波正在工作中", (), None)


def whole_home():
    """一座小家园，什么都读到了。"""
    hub = [[worker(5, {3: 60}), worker(1, {2: 40, 3: 20}), worker(5, {3: 30})], [worker(6, {4: 50}), worker(3, {5: 30, 6: 30}), None]]
    seen = Seen(page="家园", level=3, hub=read.Hub({2: 1, 3: 3, 4: 1, 5: 1, 6: 1}, None), looked={"家园"}, stuck={"建筑"})
    seen.crews = [crew(hub, [[worker(5, {3: 90}), worker(2, {3: 10, 4: 80}), None, worker(1, {2: 70, 3: 5}, busy="骑乘小队")]])]
    seen.lists = [(tile(1, [1], species=1, state="空闲中"), tile(2, [2, 3], species=5), tile(3, [2, 3], species=6),
                   tile(4, [5], someone=False, state="待收取"))]
    seen.stations = {1: station(1, 1, {2: 40}, [("风车", 1, 1)]), 2: station(2, 5, {3: 30}), 3: station(3, 6, {4: 50}),
                     4: station(5, someone=False)}
    return seen


class MergeTests(unittest.TestCase):
    def test_goes_straight_into_the_planner(self):
        raw, missing = merge(whole_home(), DATA)
        home = read_home(raw, DATA)
        self.assertEqual(home.level, 3)
        self.assertEqual({key: home.pets[uid].labors for key, uid in home.now.items()},
                         {"木工房（第 1 座）": {2: 40, 3: 20}, "砍树点（第 2 座）": {3: 30}, "水晶台（第 3 座）": {4: 50}})
        self.assertEqual([b.name for b in home.bonuses], ["风车"])
        self.assertEqual({p.busy for p in home.pets.values() if p.busy}, {"骑乘小队", read.ELSEWHERE})
        self.assertEqual(home.workers, 7)                      # 会种地的那只没在这几座里，多半在菜园，占着一个名额
        text = "\n".join(missing)
        for words in ("心得", "菜园小屋", "大草场", "在做什么"):
            self.assertIn(words, text)
        best = plan(home).best.layout
        self.assertEqual(home.pets[best["砍树点（第 2 座）"]].labors, {3: 90})

    def test_nothing_read_yet_is_said_not_invented(self):
        raw, missing = merge(Seen(), DATA)
        self.assertNotIn("level", raw)
        self.assertEqual((raw["buildings"], raw["pets"]), ([], []))
        text = "\n".join(missing)
        for words in ("家园等级", "有哪些建筑", "有哪些奇波"):
            self.assertIn(words, text)

    def test_unknown_worker_freezes_the_place_and_keeps_its_seat(self):
        for change in ({"species": None, "labors": {}}, {"species": 2, "labors": {3: 30}}, {"species": 5, "labors": {3: 31}}):
            with self.subTest(**change):
                seen = whole_home()
                seen.stations[2] = station(2, **change)
                raw, missing = merge(seen, DATA)
                home = read_home(raw, DATA)
                self.assertNotIn("砍树点（第 2 座）", home.now)
                self.assertTrue(next(b for b in home.buildings if b.id == "砍树点（第 2 座）").frozen)
                self.assertIn("第 2 座", "\n".join(missing))
                self.assertLess(home.workers, 7)
                self.assertNotIn("砍树点（第 2 座）", plan(home).best.layout)

    def test_same_kind_same_score_can_stand_in_for_each_other(self):
        seen = whole_home()
        seen.crews[0] = crew([[worker(5, {3: 30}), worker(5, {3: 30}), worker(1, {2: 40, 3: 20})], [worker(6, {4: 50}), None, None]])
        raw, _ = merge(seen, DATA)
        self.assertEqual(read_home(raw, DATA).pets[read_home(raw, DATA).now["砍树点（第 2 座）"]].labors, {3: 30})
        # 同样会砍树 30 分，另一样却不同，就分不清是哪一只
        seen.crews[0] = crew([[worker(1, {2: 40, 3: 30}), worker(1, {2: 11, 3: 30}), worker(6, {4: 50})]])
        seen.stations = {2: station(2, 1, {3: 30})}
        raw, missing = merge(seen, DATA)
        self.assertIn("分不清", "\n".join(missing))

    def test_not_knowing_which_of_two_does_not_make_everyone_busy(self):
        """第 2 座里是两只里的哪一只，分不清：只把这两只当成在忙。别的几座都对上了，剩下那只就是闲着。"""
        seen = whole_home()
        seen.crews[0] = crew([[worker(1, {2: 40, 3: 20}), worker(6, {4: 50}), worker(6, {4: 44})], [worker(2, {3: 30, 4: 11}), worker(2, {3: 30, 4: 12}), None]], used=5, room=9)
        seen.stations[2] = station(2, 2, {3: 30})
        raw, missing = merge(seen, DATA)
        self.assertIn("分不清", "\n".join(missing))
        self.assertEqual({tuple(p["labors"].items()): p["busy"] for p in raw["pets"] if p["id"].startswith("中枢")},
                         {((2, 40), (3, 20)): "", ((4, 50),): "", ((4, 44),): "", ((3, 30), (4, 11)): read.ELSEWHERE, ((3, 30), (4, 12)): read.ELSEWHERE})
        self.assertEqual(raw["workers"], 7)

    def test_a_pet_that_would_not_be_let_in_is_not_taken_for_the_worker(self):
        """暖蛋窝只收小个。认成了大个，那就是认错了，不能写进现状里让后面报错。"""
        seen = whole_home()
        seen.crews[0] = crew([[worker(4, {9: 50, 11: 20}), worker(3, {5: 30, 6: 30}), None]])
        big = sample(species=RAW_DATA["species"][:3] + [dict(RAW_DATA["species"][3], size=3)])
        for data, there in ((DATA, True), (big, False)):
            seen.lists, seen.stations = [(tile(1, [5], species=4, state="待收取"),)], {}
            raw, missing = merge(seen, data)
            self.assertEqual(bool(read_home(raw, data).now), there)
            self.assertEqual(any("没有找到" in line for line in missing), not there)

    def test_busy_workshops_are_left_alone(self):
        seen = whole_home()
        seen.lists[0] = (tile(1, [1], species=1, state="工作中"),) + seen.lists[0][1:]
        frozen = {b["id"]: b["frozen"] for b in merge(seen, DATA)[0]["buildings"]}
        self.assertEqual(frozen, {"木工房（第 1 座）": True, "砍树点（第 2 座）": False, "水晶台（第 3 座）": False, "暖蛋窝（第 4 座）": False})

    def test_how_much_of_the_boxes_was_seen_is_said(self):
        missing = merge(whole_home(), DATA)[1]
        self.assertTrue([line for line in missing if "第 1 间小屋只看到前 1 行" in line])
        self.assertTrue([line for line in missing if "小屋看了 1 间" in line])
        seen = whole_home()
        seen.crews = [replace(seen.crews[0], pets=seen.crews[0].pets + ((None,) * 4,) * 7)]
        self.assertFalse([line for line in merge(seen, DATA)[1] if "只看到前" in line])

    def said(self, seen, words, known=None):
        return [line for line in merge(seen, DATA, known)[1] if words in line]

    def test_an_empty_bottom_is_not_a_miss(self):
        """2026-12-23 实机：第 16、17 间是空的，第 18 间只有 5 只，都拖到底了，还说「只看到前 5 行，下面的没看」。"""
        seen = whole_home()
        seen.stuck.add("小屋一")
        self.assertTrue(self.said(seen, "只看到前"))              # 只是没拖成，不等于到底
        seen.ends.add("小屋一")
        self.assertFalse(self.said(seen, "只看到前"))
        seen = whole_home()                                      # 没拖到底，可仓库清单上下面是空的
        first = {1: (5, False), 2: (2, False), 4: (1, False)}
        self.assertFalse(self.said(seen, "只看到前", {1: first}))
        seen.ends.add("小屋一")                                   # 拖到底了，仓库清单上下面却还有：真看漏了
        self.assertEqual(["第 1 间小屋只看到前 1 行，仓库清单上下面还有 2 只。"], self.said(seen, "只看到前", {1: first | {5: (5, False), 30: (None, False)}}))

    def test_all_the_boxes_there_are_is_not_a_miss(self):
        """仓库一共 20 间，20 间都看了还说「别的小屋里的奇波没算进来」。只有几间的，翻回第一间也是看完了。"""
        seen = whole_home()
        seen.stuck.add("翻页")                                    # 点了两次没反应
        self.assertTrue(self.said(seen, "别的小屋"))
        seen.ends.add("翻页")
        self.assertFalse(self.said(seen, "别的小屋"))
        for boxes in (19, 20):
            seen = whole_home()
            seen.crews = [crew(pets=[[worker(5, {3: n})] + [None] * 3] * 8, box=str(n)) for n in range(1, boxes + 1)]
            self.assertEqual(boxes < 20, bool(self.said(seen, "别的小屋")))

    ROOM = [[worker(5, {3: 60}), worker(None, {4: 50}, busy="放牧中"), None, worker(1, {2: 1, 3: 1})], [worker(3, {5: 1, 6: 2}, busy="派驻中"), None, None, None]]
    LIST = {1: (5, False), 2: (6, False), 4: (1, False), 5: (3, False)}

    def room(self, told, rows=None):
        """第 1 间小屋长这样，仓库清单上是 told：返回（算进去的，说了什么）。"""
        seen, rows = whole_home(), rows or self.ROOM
        seen.crews = [crew([[worker(3, {5: 1, 6: 2})]], rows)]
        raw, missing = merge(seen, DATA, None if told is None else {1: told})
        if rows is self.ROOM:
            self.assertEqual((None, "放牧中"), seats(raw)[1, 2])           # 给仓库对账的那一份，写的还是家园里自己看到的
        return {pet["id"]: pet for pet in raw["pets"] if not pet["id"].startswith("中枢")}, "\n".join(missing)

    def test_the_box_list_fills_in_who_it_is(self):
        """名单上没认出种类的，照仓库清单同一格补上，写明是补的。牌子、评分还是名单上看到的。"""
        pets, said = self.room(self.LIST)
        at = "第 1 间小屋第 1 行第 2 只"
        self.assertEqual({"id": at, "species": 6, "labors": {4: 50}, "special": False, "busy": "放牧中", "lent": True}, pets[at])
        self.assertEqual([at], [key for key, pet in pets.items() if "lent" in pet])
        self.assertIn(at + "在家园里没认出是哪种奇波，种类是照仓库清单补的。", said)
        self.assertNotIn("没算进去", said)
        self.assertTrue(self.room(self.LIST | {2: (6, True)})[0][at]["special"])

    def test_the_box_list_is_not_trusted_when_it_does_not_add_up(self):
        """那一间有一格对不上，就是看过仓库以后挪过，一只都不补；没看过仓库、它也没认出来、标签对不上的，照旧。"""
        at = "第 1 间小屋第 1 行第 2 只"
        for name, told in (("没看过", None), ("没看过这一间", {}), ("换了一只", self.LIST | {1: (2, False)}), ("在中枢里的那只对不上", self.LIST | {5: (1, False)}),
                           ("那一格现在是空的", self.LIST | {3: (5, False)}), ("清单上没有它", {k: v for k, v in self.LIST.items() if k != 4}),
                           ("它也没认出来", self.LIST | {2: (None, False)})):
            with self.subTest(name):
                pets, said = self.room(told)
                self.assertNotIn(at, pets)
                self.assertIn(at + "没认出是哪种奇波，没算进去。", said)
        pets, said = self.room(self.LIST | {2: (5, False)})
        self.assertNotIn(at, pets)
        self.assertIn(at + "标签上的工种和这种奇波会的对不上", said)              # 标签是另一份证据：清单说它会砍树，标签上写着采矿
        lonely = [[worker(5, {3: 60}), worker(None, {4: 50}), worker(None, {4: 51}), None]]
        self.assertNotIn(at, self.room({1: (5, False), 2: (6, False), 3: (6, False)}, lonely)[0])           # 对得上的还没有要补的多
        self.assertIn(at, self.room({1: (5, False), 2: (6, False)}, [lonely[0][:2] + [None] * 2])[0])

    def test_a_box_with_a_gap_in_it_is_not_filled_in(self):
        """拖动前后两屏接不上，后面的格子就排错了：哪怕看着和仓库清单都对得上，也不拿它补。"""
        seen = whole_home()
        seen.crews = [crew((), [[worker(5, {3: 31}), worker(None, {4: 50}), None, None]]), crew((), [[worker(5, {3: 32})] + [None] * 3])]
        raw, missing = merge(seen, DATA, {1: {1: (5, False), 2: (6, False), 5: (5, False)}})
        self.assertTrue(any("接不上" in line for line in missing))
        self.assertFalse([pet for pet in raw["pets"] if "lent" in pet])

    def test_fewer_labels_than_the_book_says(self):
        """2026-12-23 实机：碎冰兔资料里会两样，有一只只挂着一样。两边都说是它，就照画面上的算；只有一边说的，还是可能认错了。"""
        rows = [[worker(1, {2: 44}), worker(None, {4: 50}), worker(5, {3: 9}), worker(6, {4: 8})]]
        told = {1: (1, False), 2: (6, False), 3: (5, False), 4: (6, False)}
        self.assertEqual({2: 44}, self.room(told, rows)[0]["第 1 间小屋第 1 行第 1 只"]["labors"])
        for box, first in ((None, worker(1, {2: 44})), (told, worker(1, {})), (told, worker(1, {2: 44, 4: 3})), (told, worker(None, {2: 44}))):
            with self.subTest(box=bool(box), first=first.labors):
                self.assertNotIn("第 1 间小屋第 1 行第 1 只", self.room(box, [[first, *rows[0][1:]]])[0])
        self.assertIn("第 1 间小屋第 1 行第 1 只工种标签没看清，没算进去。", self.room(told, [[worker(1, {}), *rows[0][1:]]])[1])

    def test_the_one_the_game_expects_is_free(self):
        """2026-12-23 实机：中枢里会照料、浇水的都当成在牧场、菜园里，占着名额。孵化桩写着「预计自由派驻」、画着谁几分的，那一只就是闲着的。"""
        def lay(*rows, **more):
            seen = whole_home()
            seen.crews = [crew([list(rows)])]
            seen.lists = [(tile(1, [7], someone=False, state="空闲中"),)]
            seen.stations = {1: replace(station(7, None, more.get("labors", {11: 40}), someone=False), mode=more.get("mode", "预计自由派驻"))}
            raw = merge(seen, more.get("data", DATA))[0]
            return [pet["busy"] for pet in raw["pets"]], raw["workers"]
        one, two = worker(4, {9: 50, 11: 40}), worker(4, {9: 51, 11: 41})
        away = read.ELSEWHERE
        self.assertEqual((["", away], 7), lay(one, two))
        self.assertEqual(([away, away], 6), lay(one, two, mode="自由派驻"))
        self.assertEqual(([away, away], 6), lay(one, replace(two, labors={9: 51, 11: 40})))                 # 两只都是这个分，不知道是哪一只
        self.assertEqual(([away, away], 6), lay(one, two, labors={11: None}))
        self.assertEqual(([away], 7), lay(one, labors={}))                    # 评分没读到：会打铁的只有这一只，也不拿它当证据

    def test_hungry_and_blocked_places_are_pointed_out(self):
        seen = whole_home()
        self.assertIn("每只的饱腹值没有读，都按吃饱算。", merge(seen, DATA)[1])
        rows = seen.lists[0]
        seen.lists[0] = (rows[0], replace(rows[1], state="饱腹值不足"), rows[2], replace(rows[3], state="矿镐等级不满足"))
        raw, missing = merge(seen, DATA)
        self.assertEqual([b["frozen"] for b in raw["buildings"]], [False, False, False, True])
        self.assertTrue([line for line in missing if "第 2 座写着饱腹值不足" in line])
        self.assertTrue([line for line in missing if "第 4 座" in line and "矿镐等级不满足" in line])

    def test_unnamed_building_is_skipped_and_its_people_kept(self):
        """两座矿场长一样，没点开就不知道是哪座：不算进去，在里面干活的也不能当成闲着。"""
        seen = whole_home()
        del seen.stations[3]
        raw, missing = merge(seen, DATA)
        self.assertNotIn("水晶台（第 3 座）", [b["id"] for b in raw["buildings"]])
        self.assertIn("第 3 座可能是砍树点、水晶台，要点开才知道是哪一座，没算进去。", missing)
        self.assertEqual(next(p for p in raw["pets"] if p["labors"] == {4: 50})["busy"], read.ELSEWHERE)

    def test_wild_only_when_all_are_built(self):
        for wild, chosen, words in ((("风车", 1, 1), [14], ""), (("风车", 0, 1), [], ""), (("风车", 1, 2), [], "风车"), (("水塔", 2, 2), [], "水塔")):
            with self.subTest(wild=wild):
                seen = whole_home()
                seen.stations[1] = station(1, 1, {2: 40}, [wild])
                raw, missing = merge(seen, DATA)
                self.assertEqual(raw["wild"], chosen)
                self.assertIn(words, "\n".join(missing))

    def test_labels_must_match_the_species(self):
        seen = whole_home()
        seen.crews = [crew([[worker(5, {4: 60}), worker(None, {3: 20}), worker(5, {3: None})]])]
        raw, missing = merge(seen, DATA)
        self.assertEqual(raw["pets"], [])
        self.assertEqual(sum("中枢第" in line for line in missing), 3)

    def test_screens_are_joined_by_what_they_share(self):
        rows = [[worker(5, {3: 10 + r * 3 + c}, at=(0, r)) for c in range(3)] for r in range(6)]
        moved = [[replace(cell, at=(1, 1)) for cell in row] for row in rows[2:]]
        seen = Seen(level=3, crews=[crew(rows[:4], used=18, room=32), crew(moved, used=18, room=32)])
        raw, missing = merge(seen, DATA)
        self.assertEqual([p["labors"][3] for p in raw["pets"]], list(range(10, 28)))
        self.assertFalse(any("中间" in line for line in missing))
        seen.crews = [crew(rows[:2], used=18, room=32), crew(rows[4:], used=18, room=32)]
        raw, missing = merge(seen, DATA)
        self.assertEqual(len(raw["pets"]), 12)
        self.assertIn("只读到 12 只", "\n".join(missing))

    def test_seeing_the_same_rows_again_does_not_double_them(self):
        """中途退出去再进来，又从头看了一遍；某一屏里有个数字没看清，用另一屏的。"""
        rows = [[worker(5, {3: 10 + r * 3 + c}) for c in range(3)] for r in range(5)]
        blurred = [[worker(5, {3: None}), *rows[2][1:]], [worker(None, {3: 19}), *rows[3][1:]], rows[4]]
        seen = Seen(level=3, crews=[crew(part, used=15, room=32) for part in (rows[:3], blurred, rows[:3], rows[2:])])
        raw, missing = merge(seen, DATA)
        self.assertEqual([p["labors"][3] for p in raw["pets"]], list(range(10, 25)))
        self.assertFalse(any("接不上" in line or "没算进去" in line for line in missing if "中枢" in line), missing)

    def test_empty_rows_between_two_screens_are_not_a_gap(self):
        empty, last = [None] * 4, [worker(5, {3: 44}), None, None, None]
        seen = whole_home()
        seen.crews = [crew(pets=[[worker(5, {3: 33})] + [None] * 3, empty, empty]), crew(pets=[empty, empty, last])]
        raw, missing = merge(seen, DATA)
        self.assertEqual([p["id"] for p in raw["pets"]], ["第 1 间小屋第 1 行第 1 只", "第 1 间小屋第 4 行第 1 只"])
        self.assertFalse(any("接不上" in line for line in missing))

    def test_who_sits_where_and_what_they_do(self):
        """给仓库的清单用：每一格是谁、挂着什么牌子，照仓库的第几间第几格。认不出是哪种的也写，牌子照样有用。"""
        seen = whole_home()
        first = [[worker(5, {3: 60}, busy="派驻中"), None, worker(None, {}, busy="解谜小队"), worker(5, {3: 7})], [worker(1, {2: 1, 3: 1})] + [None] * 3]
        seen.crews = [crew([[worker(5, {3: 60})]], first, box="一"), crew([[worker(5, {3: 60})]], [[None, worker(6, {4: 5}, busy="放牧中"), None, None]], box="二")]
        raw, _ = merge(seen, DATA)
        self.assertEqual({(1, 1): (5, "派驻中"), (1, 3): (None, "解谜小队"), (1, 4): (5, ""), (1, 5): (1, ""), (2, 2): (6, "放牧中")}, seats(json.loads(json.dumps(raw))))
        self.assertEqual({}, seats({"pets": raw["pets"]}))              # 以前存的没有这一份

    def test_who_is_free_is_only_said_when_the_hub_adds_up(self):
        """中枢写着两只，小屋里只认出一只在中枢里：漏认的那只会被当成闲着，这一份就都不给。接不上的那一间也不给，后面的格子全排错了。"""
        seen = whole_home()
        hub = [[worker(5, {3: 60}), worker(5, {3: 7})]]
        seen.crews = [crew(hub, [[worker(5, {3: 60}, busy="派驻中"), worker(5, {3: 7})]])]
        self.assertEqual({}, seats(merge(seen, DATA)[0]))
        gone = [[worker(5, {3: n})] + [None] * 3 for n in (31, 32)]
        seen.crews = [crew((), [[worker(5, {3: 11})] + [None] * 3], box="一"), crew((), gone[:1], box="二"), crew((), gone[1:], box="二")]
        self.assertEqual({(1, 1): (5, "")}, seats(merge(seen, DATA)[0]))

    def test_more_than_the_hub_holds_is_pointed_out(self):
        seen = whole_home()
        seen.crews[0] = replace(seen.crews[0], used=3)
        self.assertIn("可能有重复", "\n".join(merge(seen, DATA)[1]))

    def test_places_only_half_in_view_are_left_out_together(self):
        seen = whole_home()
        seen.lists[0] += tuple(tile(n, [7], someone=None, state=None, whole=False) for n in (5, 6))
        raw, missing = merge(seen, DATA)
        self.assertEqual(len(raw["buildings"]), 4)
        self.assertEqual(sum("第 5、6 座没露全" in line for line in missing), 1)
        self.assertEqual({p["busy"] for p in raw["pets"][:5]} - {""}, {read.ELSEWHERE})

    def test_counts_in_the_hub_check_the_list(self):
        seen = whole_home()
        seen.hub = read.Hub({3: 5, 4: 1}, None)
        self.assertIn("砍树", "\n".join(merge(seen, DATA)[1]))

    def test_pets_shown_in_the_box_but_working_are_not_counted_twice(self):
        seen = whole_home()
        seen.crews[0] = crew([[worker(5, {3: 60})]], [[worker(5, {3: 60}, busy="派驻中"), worker(5, {3: 7})]])
        self.assertEqual([p["labors"] for p in merge(seen, DATA)[0]["pets"]], [{3: 60}, {3: 7}])


def arrive(seen, step, shot):
    """画面停在那儿不动，最多看两眼。"""
    return any(seen.take(step, shot.image, shot.ocr, ICONS) for _ in range(2))


class WalkTests(unittest.TestCase):
    def test_from_the_very_beginning(self):
        steps = plan_walk(Seen(page="家园"))
        self.assertEqual([(s.act, s.key, s.until) for s in steps[:3]], [("看", "", "家园"), ("按键", "g", "家园中枢"), ("点", "", "劳作管理")])
        self.assertEqual(steps[2].at, (.933, .895))
        self.assertEqual([s.until for s in steps][-1], "家园")

    def test_starts_from_wherever_the_game_is(self):
        self.assertEqual([(s.act, s.until) for s in plan_walk(Seen(page="建筑详情"))[:3]], [("按键", "建筑管理"), ("按键", "家园中枢"), ("按键", "家园")])
        first, = plan_walk(Seen())
        self.assertEqual((first.act, first.until), ("看", "家园"))

    def test_steps_are_safe_to_carry_out(self):
        seen = whole_home()
        seen.stations = {}
        for start in (Seen(page="家园"), Seen(page="劳作管理"), seen):
            for step in plan_walk(start):
                self.assertTrue(step.until and step.note)
                self.assertIn(step.act, ("看", "按键", "点", "拖"))
                self.assertIn(step.key, ("", "g", "esc"))
                for x, y in filter(None, (step.at, step.to)):
                    self.assertTrue(0 < x < 1 and 0 < y < 1)
                self.assertEqual(bool(step.at), step.act in ("点", "拖"))
                here = step.until
            self.assertEqual(here, "家园")

    def test_every_building_is_opened_once(self):
        seen = whole_home()
        seen.stations = {2: None}                 # 点开过，没读出来
        steps = [s for s in plan_walk(seen, boxes=0) if s.until == "建筑详情"]
        self.assertEqual([s.number for s in steps], [1, 3, 4])
        self.assertEqual(steps[0].at, seen.lists[0][0].at)
        self.assertEqual(plan_walk(whole_home(), boxes=0), ())

    def test_drags_until_nothing_new_shows_up(self):
        shot = crew_page([[(4, {3: 60})] * 3], used="6/8")
        seen = whole_home()
        seen.page, seen.crews = "劳作管理", []
        self.assertTrue(arrive(seen, read.Step("点", "劳作管理", "", read="read_workers"), shot))
        step = plan_walk(seen, boxes=0)[0]
        self.assertEqual((step.act, step.until, step.part), ("拖", "劳作管理", "手册"))
        self.assertTrue(arrive(seen, step, shot))           # 拖完还是老样子，再试一次
        self.assertEqual(plan_walk(seen, boxes=0)[0], step)
        self.assertTrue(arrive(seen, step, shot))
        self.assertNotIn("拖", [s.act for s in plan_walk(seen, boxes=0)])
        seen = whole_home()
        seen.crews[0] = replace(seen.crews[0], used=None)           # 一共几只没读到，就拖到底为止
        self.assertIn("手册", [s.part for s in plan_walk(seen, boxes=0)])
        for more in ((), (tile(5, [7], whole=False),)):         # 最后一行是满的，或者只露出一截，下面都可能还有
            seen = whole_home()
            seen.stuck, seen.lists = set(), [seen.lists[0] + more]
            self.assertIn(("拖", "建筑管理"), [(s.act, s.until) for s in plan_walk(seen, boxes=0)])
        seen.lists = [seen.lists[0][:3]]
        self.assertNotIn("拖", [s.act for s in plan_walk(seen, boxes=0)])

    def test_boxes_are_read_one_after_another(self):
        seen = whole_home()
        self.assertIn(("拖", "小屋一"), [(s.act, s.part) for s in plan_walk(seen, boxes=1)])
        seen.stuck = {"小屋一", "小屋二"}
        self.assertFalse([s for s in plan_walk(seen, boxes=1) if s.until == "劳作管理"])
        self.assertIn(("点", "翻页"), [(s.act, s.part) for s in plan_walk(seen, boxes=3)])
        seen.crews.append(replace(seen.crews[0], box="二", pets=()))
        self.assertIn("翻页", [s.part for s in plan_walk(seen, boxes=9)])
        self.assertNotIn("翻页", [s.part for s in plan_walk(seen, boxes=2)])
        seen.stuck.add("翻页")                    # 翻回了第一间，或者翻不动
        self.assertNotIn("翻页", [s.part for s in plan_walk(seen, boxes=9)])

    def test_a_misread_box_name_is_still_the_same_box(self):
        box = [[(4, {3: 60}), None, None, None]]
        seen = replace(whole_home(), page="劳作管理", crews=[])
        for name, part, kept in (("小屋一", "", "小屋一"), ("小屋l", "手册", "小屋一"), ("小屋二", "翻页", "小屋二"), ("小屋-", "翻页", "小屋一")):
            shot = crew_page(box=box if name != "小屋二" else [[(5, {4: 9}), None, None, None]], used="0/8", name=name)
            step = read.Step("点", "劳作管理", "", read="read_workers", part=part)
            self.assertNotIn("翻页", seen.stuck)
            self.assertTrue(arrive(seen, step, shot))
            self.assertEqual(seen.crews[-1].box, kept)
        self.assertIn("翻页", seen.stuck)          # 翻回了第一间：名字认错了，里面的奇波还是那几只

    def test_reaching_the_end_is_not_giving_up(self):
        """拖两次没动是到底了，翻回第一间是都看完了。翻页点了两次没反应、那一屏等不到，也不再试，但不算看全，要照实说。"""
        same, other = (crew(box=box, pets=[[worker(5, {3: n})] + [None] * 3]) for n, box in enumerate("一二", 1))

        def go(part, *screens, quit=False):
            seen = Seen(page="劳作管理", crews=[same])
            step = read.Step("拖", "劳作管理", "", read="read_workers", part=part)
            for found in screens:
                with mock.patch.object(read, "page", return_value="劳作管理"), mock.patch.dict(read.READERS, read_workers=lambda *_, now=found: now):
                    self.assertTrue(arrive(seen, step, Page()))
            if quit:
                seen.give_up(step, Page().image, Page().ocr, ICONS)
            return part in seen.stuck, part in seen.ends
        for part, screens, quit, told in (("小屋一", [same], False, (False, False)), ("小屋一", [same, same], False, (True, True)), ("小屋一", [same], True, (True, False)),
                                          ("翻页", [same, same], False, (True, False)), ("翻页", [other, same], False, (True, True)), ("翻页", [other], True, (True, False))):
            with self.subTest(part=part, screens=len(screens), quit=quit):
                self.assertEqual(told, go(part, *screens, quit=quit))

    def test_a_page_that_never_shows_up_does_not_block_the_rest(self):
        seen = whole_home()
        seen.page, seen.stations = "建筑管理", {}
        step = plan_walk(seen, boxes=0)[0]
        self.assertEqual((step.until, step.number), ("建筑详情", 1))
        seen.give_up(step, Page("什么").image, Page("什么").ocr, ICONS)
        after = plan_walk(seen, boxes=0)
        self.assertEqual([(s.act, s.key, s.until, s.number) for s in after[:2]], [("按键", "esc", "建筑管理", 0), ("点", "", "建筑详情", 2)])
        shot = list_page({0: (1, "工作中", 4, False)})
        seen.give_up(after[0], shot.image, shot.ocr, ICONS)        # 其实还停在列表里
        self.assertEqual(plan_walk(seen, boxes=0)[0].number, 2)

    def test_a_screen_still_moving_or_still_empty_is_not_read(self):
        rows = [[(4, {3: 10 + r * 3 + c}) for c in range(3)] for r in range(7)]
        step = read.Step("拖", "劳作管理", "", read="read_workers", part="手册")
        seen = Seen(page="劳作管理")
        for slide, there in ((40, False), (90, False), (97, False), (97, True)):          # 松手以后还会滑一段
            shot = crew_page(rows, slide=slide)
            self.assertEqual(seen.take(step, shot.image, shot.ocr, ICONS), there, slide)
        self.assertEqual(len(seen.crews), 1)
        # 标题已经出来、格子还没出来：手册写着有人，却一格都没有
        self.assertFalse(arrive(seen, step, crew_page(used="6/8")))
        self.assertFalse(arrive(seen, read.Step("点", "建筑管理", "", read="read_buildings"), list_page({})))
        self.assertEqual((len(seen.crews), seen.lists), (1, []))

    def test_a_page_that_never_holds_still_is_read_anyway(self):
        shot, step = hub_page(), read.Step("按键", "家园中枢", "", key="g", read="read_hub")
        seen, told = Seen(page="家园"), []
        for i in range(10):                 # 那一屏自己有一大块一直在动
            shot.image[600:1000, 200:1200] = 40 * (i % 2)
            told.append(seen.take(step, shot.image, shot.ocr, ICONS))
            if told[-1]:
                break
        self.assertEqual(told, [False] * 7 + [True])

    def test_an_unclear_level_is_looked_at_again(self):
        seen, step = Seen(), read.Step("看", "家园", "", read="read_level")
        blurry, clear = Page(), Page()
        for shot in (blurry, clear):
            shot.text("离开家园", 1784, 802, 60)
        clear.text("3", 335, 51)
        self.assertFalse(seen.take(step, blurry.image, blurry.ocr, ICONS))
        self.assertTrue(seen.take(step, clear.image, clear.ocr, ICONS))
        self.assertEqual(seen.level, 3)
        seen = Seen()
        self.assertEqual(sum(seen.take(step, blurry.image, blurry.ocr, ICONS) for _ in range(8)), 1)        # 一直看不清，就空着往下走
        self.assertEqual((seen.level, seen.page), (None, "家园"))

    def test_taking_a_picture_moves_the_plan_on(self):
        seen = Seen(page="家园")
        home = Page()
        home.text("离开家园", 1784, 802, 60)
        home.text("3", 335, 51)
        for shot in (home, hub_page(), crew_page([[(4, {3: 60}), (0, {2: 65, 3: 57}), None]], used="2/8"), hub_page()):
            step = plan_walk(seen, boxes=0)[0]
            self.assertFalse(arrive(seen, step, Page("背包")))
            self.assertTrue(arrive(seen, step, shot), step)
        self.assertEqual((seen.level, len(seen.crews), seen.page), (3, 1, "家园中枢"))
        for shot in (list_page({0: (1, "工作中", 4, False)}), detail_page(labors={3: 60})):
            self.assertTrue(arrive(seen, plan_walk(seen, boxes=0)[0], shot))
        self.assertEqual(seen.stations[1].labors, {3: 60})
        raw, _ = merge(seen, DATA)
        self.assertEqual(read_home(raw, DATA).now, {"砍树点（第 1 座）": "中枢第 1 只"})


class FakeHome:
    """只有数据的假家园：照着步骤按键、点、拖，答得出每一屏该读到什么。一屏露全哪几行，照真图上量的算。

    pull：画面走的比手拖的多还是少；to_top：看完一座退回来，列表弹回最上面；named：牌子上看得到第几座；start：列表一打开就已经拖下去多少；
    deaf：每隔几下就有一下拖动、翻页没被游戏收到。
    """
    BACK = {"建筑详情": "建筑管理", "建筑管理": "家园中枢", "劳作管理": "家园中枢", "家园中枢": "家园"}

    def __init__(self, shops, hand=5, boxes=1, pull=1., to_top=False, named=False, start=0, deaf=0):
        self.shops, self.pull, self.to_top, self.named, self.start, self.deaf, self.moves = shops, pull, to_top, named, start, deaf, 0
        self.hand = [worker(5, {3: 1 + i}) for i in range(hand)]
        self.boxes = [[worker(6, {4: 1 + 30 * b + i}) if i % 7 else None for i in range(30)] for b in range(boxes)]
        self.page, self.box, self.opened, self.roll = "家园", 0, [], dict.fromkeys(("建筑", "手册", "小屋"), 0)

    def lines(self, part, first, apart, low, high, count, fit):
        """拖到现在，第几行在多高。count 行，一屏放得下 fit 行，拖到头就停。"""
        self.roll[part] = min(self.roll[part], max(0, count - fit) * apart + 12 * (count > fit))
        return [(r, y) for r in range(max(count, fit)) if low <= (y := first + apart * r - self.roll[part]) <= high]

    def tiles(self):
        found, lines = [], self.lines("建筑", 248.6, 307, 181, 866, -(-len(self.shops) // 4), 2)
        for r, y in lines:
            for c, kind in enumerate(self.shops[4 * r:4 * r + 4]):
                n, whole = 4 * r + c + 1, y <= 712
                found.append(Tile(n if self.named else None, (round((322.5 + 347 * c) / 1920, 4), round((y + (75 if whole else 15)) / 1080, 4)),
                                  (kind,) if whole else (), "工作中" if whole else None, False, True, 1 + n % 5 if whole else None, whole,
                                  4 * (r - lines[0][0]) + c))
        return tuple(found)

    def crew(self):
        def rows(pets, wide, lines):
            return tuple(tuple(pets[i] if i < len(pets) else None for i in range(r * wide, r * wide + wide)) for r, _ in lines)
        return read.Crew(len(self.hand), 32, rows(self.hand, 3, self.lines("手册", 429.75, 142.4, 418.7, 894, -(-len(self.hand) // 3), 4)),
                         f"小屋{self.box}", rows(self.boxes[self.box], 4, self.lines("小屋", 262.75, 146.4, 253.5, 941, 8, 5)))

    def do(self, step):
        before = self.page
        self.moves += step.act == "拖" or step.part == "翻页"
        if self.deaf and step.part and self.moves % self.deaf == 0:
            return
        if step.act == "按键":
            self.page = {"g": "家园中枢", "esc": self.BACK.get(before)}[step.key]
            if before == "建筑详情" and self.to_top:
                self.roll["建筑"] = 0
        elif step.act == "拖":
            part = "手册" if step.at[0] > .7 else "建筑" if before == "建筑管理" else "小屋"
            self.roll[part] += (step.at[1] - step.to[1]) * 1080 * self.pull
        elif step.act == "点" and before == "家园中枢":
            self.page = "劳作管理" if step.at[0] > .5 else "建筑管理"
            self.roll = {"建筑": self.start, "手册": 0, "小屋": 0}
        elif step.act == "点" and before == "劳作管理":
            self.box, self.roll["小屋"] = (self.box + 1) % len(self.boxes), 0
        elif step.act == "点":
            for r, y in self.lines("建筑", 248.6, 307, 181, 712, -(-len(self.shops) // 4), 2):
                for c in range(4):
                    if abs(step.at[0] * 1920 - 322.5 - 347 * c) < 100 and abs(step.at[1] * 1080 - 75 - y) < 60 and 4 * r + c < len(self.shops):
                        self.page = "建筑详情"
                        self.opened.append(4 * r + c + 1)

    def walk(self, boxes=1, most=400):
        """照 plan_walk 走到底。"""
        seen, blank = Seen(page="家园"), np.zeros((9, 16, 3), np.uint8)
        answers = {"read_level": lambda *_: 3, "read_hub": lambda *_: read.Hub({}, None), "read_workers": lambda *_: self.crew(),
                   "read_buildings": lambda *_: self.tiles(), "read_building": lambda *_: station(self.shops[self.opened[-1] - 1])}
        with mock.patch.multiple(read, page=lambda *_: self.page, STILL={}), mock.patch.dict(read.READERS, answers):       # 停没停稳另外测
            for _ in range(most):
                steps = plan_walk(seen, boxes)
                if not steps:
                    return seen
                self.do(steps[0])
                if not seen.take(steps[0], blank, None):
                    seen.give_up(steps[0], blank, None)
        raise AssertionError(f"走了 {most} 步还没完：{steps[0]}")


class WholeWalkTests(unittest.TestCase):
    def test_every_building_is_opened_once_however_the_list_moves(self):
        for count in (1, 4, 8, 9, 16, 17, 23):
            for pull in (.6, .85, 1., 1.15):
                for more in ({}, {"to_top": True}, {"named": True}, {"to_top": True, "named": True}):
                    with self.subTest(count=count, pull=pull, **more):
                        home = FakeHome([1 + n * 7 % 11 for n in range(count)], pull=pull, **more)
                        seen = home.walk(boxes=0)
                        self.assertEqual(sorted(home.opened), list(range(1, count + 1)))
                        self.assertEqual({n: s.kind for n, s in seen.stations.items()}, {n: home.shops[n - 1] for n in range(1, count + 1)})
                        self.assertFalse([line for line in merge(seen, DATA)[1] if "接不上" in line or "没露全" in line or "点开看" in line])

    def test_dragged_too_far_is_said_and_never_mixed_up(self):
        kinds = [1 + n * 7 % 11 for n in range(23)]
        for more in ({"pull": 1.4}, {"pull": 2.}, {"pull": 3.5}, {"pull": 3.5, "named": True}, {"pull": 5., "named": True},
                     {"start": 200}, {"start": 330}):
            with self.subTest(**more):
                home = FakeHome(kinds, **more)
                seen = home.walk(boxes=0)
                self.assertEqual({n: s.kind for n, s in seen.stations.items()}, {n: kinds[n - 1] for n in home.opened})
                said = [line for line in merge(seen, DATA)[1] if "接不上" in line or "没露全" in line]
                self.assertTrue(len(home.opened) == 23 or said, home.opened)

    def test_rows_that_all_look_alike_are_not_guessed(self):
        home = FakeHome([1] * 12)
        home.tiles = lambda real=home.tiles: tuple(replace(t, species=None) for t in real())
        seen = home.walk(boxes=0)
        self.assertEqual(sorted(home.opened), list(range(1, 9)))            # 接不上以后，不照旧位置乱点
        self.assertTrue([line for line in merge(seen, DATA)[1] if "接不上" in line])

    def test_a_pet_that_moves_house_meanwhile_does_not_end_the_walk(self):
        home = FakeHome([1 + n * 7 % 11 for n in range(18)])
        home.tiles = lambda real=home.tiles: tuple(
            replace(t, species=6) if t.kinds == (home.shops[6],) and t.whole and len(home.opened) % 2 else t for t in real())
        home.walk(boxes=0)
        self.assertEqual(sorted(home.opened), list(range(1, 19)))

    def test_a_place_that_was_missed_does_not_shift_the_rest(self):
        home = FakeHome([1 + n * 7 % 11 for n in range(8)])
        home.tiles = lambda real=home.tiles: tuple(t for t in real() if t.kinds != (home.shops[2],))
        seen = home.walk(boxes=0)
        self.assertEqual({n: s.kind for n, s in seen.stations.items()}, {n: home.shops[n - 1] for n in (1, 2, 4, 5, 6, 7, 8)})
        self.assertTrue([line for line in merge(seen, DATA)[1] if "第 3 座没露全" in line])

    def test_a_move_the_game_did_not_take_is_tried_again(self):
        for deaf in (2, 3):
            with self.subTest(deaf=deaf):
                home = FakeHome([1 + n * 7 % 11 for n in range(18)], 32, 3, deaf=deaf)
                raw, _ = merge(home.walk(boxes=9), DATA)
                self.assertEqual((sorted(home.opened), len(raw["pets"])), (list(range(1, 19)), 32 + sum(p is not None for p in sum(home.boxes, []))))

    def test_boxes_without_a_readable_name_are_still_told_apart(self):
        home = FakeHome([1], 5, 3)
        home.crew = lambda real=home.crew: replace(real(), box="")
        for boxes, told in ((9, ""), (2, "小屋看了 2 间，别的小屋里的奇波没算进来。")):            # 翻回第一间就是都看过了；只让看两间的，要说还有没看的
            raw, missing = merge(home.walk(boxes=boxes), DATA)
            self.assertEqual({f"第 {n} 间" for n in range(1, min(boxes, 3) + 1)}, {pet["id"][:5] for pet in raw["pets"] if pet["id"].startswith("第")})
            self.assertEqual(told, "".join(line for line in missing if "别的小屋" in line))
            self.assertEqual(len(raw["pets"]), 5 + sum(p is not None for p in sum(home.boxes[:boxes], [])))

    def test_every_pet_is_read_once(self):
        for hand, boxes, pull in ((0, 1, 1.), (12, 1, 1.), (13, 2, .85), (32, 3, 1.), (32, 3, .6), (32, 3, 1.15), (59, 4, .93),
                                  (60, 4, 1.08)):
            with self.subTest(hand=hand, boxes=boxes, pull=pull):
                home = FakeHome([1], hand, boxes, pull)
                raw, missing = merge(home.walk(boxes=9), DATA)
                scores = sorted((p["species"], *p["labors"].values()) for p in raw["pets"])
                self.assertEqual(scores, sorted((p.species, *p.labors.values()) for p in (*home.hand, *sum(home.boxes, [])) if p))
                self.assertFalse([line for line in missing if "接不上" in line or "只读到" in line])

    def test_a_page_that_will_not_open_is_tried_once(self):
        for lost in ("劳作管理", "建筑管理"):
            with self.subTest(lost=lost):
                home = FakeHome([1, 2])
                home.do = lambda step, real=home.do: None if step.until == lost else real(step)
                seen = home.walk()
                self.assertEqual((seen.page, bool(seen.crews), bool(seen.lists)), ("家园", lost != "劳作管理", lost != "建筑管理"))
                self.assertTrue([line for line in merge(seen, DATA)[1] if ("奇波没有读到" if lost == "劳作管理" else "建筑没有读到") in line])


class SwapTests(unittest.TestCase):
    def test_only_what_changes_in_words_a_person_can_check(self):
        raw, _ = merge(whole_home(), DATA)
        home = read_home(raw, DATA)
        best = plan(home).best
        rows = swaps(best, home)
        self.assertEqual({row.building for row in rows}, {c.post.building.id for c in best.changes})
        wood = next(row for row in rows if row.building == "砍树点（第 2 座）")
        self.assertEqual((wood.out.labors, wood.into.labors), ({3: 30}, {3: 90}))
        self.assertTrue(wood.fetch)
        for words in ("砍树点（第 2 座）", "独木", "砍树 30 分", "砍树 90 分", "第 1 间小屋第 1 行第 1 只"):
            self.assertIn(words, wood.text)

    def test_nothing_to_change(self):
        raw, _ = merge(whole_home(), DATA)
        home = read_home(raw, DATA)
        self.assertEqual(swaps(plan(home).now, home), ())

    def test_who_has_to_leave_when_the_hub_is_full(self):
        for room, names in ((5, ["中枢第 3 只", "中枢第 4 只"]), (6, ["中枢第 3 只"]), (7, [])):
            with self.subTest(room=room):
                seen = whole_home()
                seen.crews[0] = replace(seen.crews[0], room=room)
                home = read_home(merge(seen, DATA)[0], DATA)
                best = plan(home).best
                self.assertEqual(sum(row.fetch for row in swaps(best, home)), 2)
                self.assertEqual([p.id for p in read.leavers(best, home, seen)], names)

    def test_empty_places_are_named_as_such(self):
        seen = whole_home()
        seen.stations[2], seen.lists[0] = station(2, someone=False), tuple(
            tile(2, [2, 3], someone=False) if t.number == 2 else t for t in seen.lists[0])
        home = read_home(merge(seen, DATA)[0], DATA)
        row = next(r for r in swaps(plan(home).best, home) if r.building == "砍树点（第 2 座）")
        self.assertIsNone(row.out)
        self.assertIn("现在没人", row.text)


if __name__ == "__main__":
    unittest.main()
