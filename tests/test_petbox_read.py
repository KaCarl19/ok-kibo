"""看奇波小屋的画面。画面、小图、台子、字母、王冠、锁全是现编的，不含游戏素材，也不含任何人仓库里的东西。

字不用真的认：画的时候把每句话画成一小块彩色方格，假的认字再把它认回来，看错地方就读不出来。"""
import json
import tempfile
import unittest
import unittest.mock
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from src.kibo.petbox import data, read, rules
from tests import test_petbox_kit as kit
from tools import build_petbox_icons as builder
from tools import check_petbox_read as tool

SURE = .9
# 编号: (名字, 稀有度, 是不是先天)。稀有度定底色：灰 1 和 2，蓝 3，紫 4，金 5，彩 6
FACTORS = {71: ("硬壳·普通", 3, 1), 72: ("快手·优良", 4, 0), 73: ("长腿·卓越", 5, 0), 74: ("亮闪闪", 6, 0), 81: ("打瞌睡", 1, 0), 82: ("犯困", 2, 0),
           83: ("犯困", 2, 0), 84: ("大硬壳·普通", 3, 0), 85: ("慢吞吞·普通", 3, 0), 86: ("爱干净·优良", 4, 1)}
# 样子排第几 → 谁。13 和 12 只差一小块；剧情石和石一共用一张小图；两种布团同名不同图
LOOKS = [(11, 0, "石一"), (11, 1, "石一"), (12, 0, "石二"), (13, 0, "石三"), (21, 0, "布团"), (22, 0, "布团"), (31, 0, "剧情石"), (32, 0, "搬不走的石"), (33, 0, "图鉴外的石")]
STONE, DYED, SECOND, THIRD, CLOTH, CLOTH2, STORY, HEAVY, ODD = range(9)


def rgba(h, w):
    return np.zeros((h, w, 4), np.uint8)


def letters(h, w, size, colours, left=False, disc=False):
    out = []
    for n, colour in enumerate(colours):
        page = rgba(h, w)
        if disc:
            cv2.circle(page, (w // 2, h // 2), h // 3, (*colour, 255), -1)
        text = "FEDCBAS"[n] if n < 7 else "S" * (n - 5)
        scale = size * (1 if n < 7 else .8 if left else .62)
        (tw, th), _ = cv2.getTextSize(text, 0, scale, 4)
        at = (3 if left else (w - tw) // 2, (h + th) // 2)
        if not disc:
            cv2.putText(page, text, at, 0, scale, (40, 40, 40, 255), 8, cv2.LINE_AA)
        cv2.putText(page, text, at, 0, scale, (*((245, 245, 245) if disc else colour), 255), 3, cv2.LINE_AA)
        out.append(page)
    return np.stack(out)


def creature(rng, colours):
    """一只编出来的像素小图：一团色块，外面一圈黑边。"""
    art, body = rgba(48, 48), np.zeros((48, 48), np.uint8)
    cv2.ellipse(body, (24, 30), (int(rng.integers(11, 16)), int(rng.integers(9, 14))), 0, 0, 360, 1, -1)
    for _ in range(3):
        cv2.circle(body, (int(rng.integers(14, 34)), int(rng.integers(14, 34))), int(rng.integers(3, 7)), 1, -1)
    blocks = cv2.resize(rng.integers(0, len(colours), (16, 16)).astype(np.uint8), (48, 48), interpolation=cv2.INTER_NEAREST)
    art[..., :3] = np.array(colours, np.uint8)[blocks]
    art[(cv2.erode(body, np.ones((3, 3), np.uint8)) == 0) & (body > 0), :3] = 28
    art[..., 3] = body * 255
    return art


def make_icons():
    """一份编出来的图标包，格式和 build_petbox_icons.py 写的一样。"""
    rng = np.random.default_rng(3)
    art, looks, first = [], [], {}
    palettes = [[tuple(int(v) for v in rng.integers(50, 250, 3)) for _ in range(5)] for _ in range(12)]

    def add(name, picture):
        first[name] = len(art)
        for frame in range(read.FRAMES):                    # 动起来：每一帧往上挪一点
            art.append(np.roll(picture, -(frame % 4), 0))
    add(11, creature(rng, palettes[0]))
    dyed = art[first[11]].copy()
    dyed[..., :3] = np.where(dyed[..., :3].max(-1, keepdims=True) > 40, 255 - dyed[..., :3], dyed[..., :3])
    add("dyed", dyed)
    add(12, creature(rng, palettes[2]))
    twin = art[first[12]].copy()
    twin[26:31, 17:23, :3] = 255 - twin[26:31, 17:23, :3]
    add(13, twin)
    for n, sid in enumerate((21, 22, 32, 33)):
        add(sid, creature(rng, palettes[4 + n]))
    first[31] = first[11]
    for sid, kind, _ in LOOKS:
        px, py = (10, 12.5) if sid == 33 else (0, 12.5)     # 有一种摆得偏一点
        looks.append([sid, kind, px, py, first["dyed" if kind else sid]])

    slabs = []
    for colour in ((120, 170, 205), (178, 186, 190), (130, 140, 190), (228, 220, 210), (110, 200, 240), (225, 150, 215)):
        half = rgba(32, 48)
        outline = np.array([(24, 1), (46, 12), (46, 20), (24, 31), (1, 20), (1, 12)])
        cv2.fillPoly(half, [outline], (*(int(v * .62) for v in colour), 255))
        cv2.fillPoly(half, [np.array([(24, 1), (46, 12), (24, 23), (1, 12)])], (*colour, 255))
        cv2.polylines(half, [outline], True, (32, 24, 40, 255), 1)
        slabs.append(np.repeat(np.repeat(half, 2, 0), 2, 1))
    crowns = []
    for colour in ((190, 180, 175), (140, 165, 215), (235, 225, 205), (70, 205, 245), (245, 150, 225)):
        page = rgba(56, 64)
        cv2.fillPoly(page, [np.array([(8, 14), (20, 28), (32, 8), (44, 28), (56, 14), (52, 46), (12, 46)])], (*colour, 255))
        cv2.circle(page, (32, 34), 5, (255, 255, 255, 255), -1)
        cv2.line(page, (12, 42), (52, 42), (*(int(v * .6) for v in colour), 255), 3)
        crowns.append(page)
    greys = [(150, 150, 150), (175, 150, 140), (110, 170, 70), (150, 140, 40), (200, 110, 60), (220, 160, 40), (190, 70, 160), (40, 160, 220), (200, 160, 240)]
    marks = []
    for n, colour in enumerate(((60, 170, 200), (240, 170, 150), (230, 120, 240))):
        page = rgba(48, 48)
        cv2.circle(page, (24, 24), 16, (*colour, 255), -1)
        cv2.rectangle(page, (12 + 6 * n, 14), (20 + 6 * n, 32), (255, 255, 255, 255), -1)
        marks.append(page)
    tile = rgba(98, 118)
    cv2.fillPoly(tile, [np.array([(59, 24), (114, 54), (59, 84), (4, 54)])], (255, 255, 255, 60))
    cv2.polylines(tile, [np.array([(59, 24), (114, 54), (114, 62), (59, 92), (4, 62), (4, 54)])], True, (255, 255, 255, 230), 3)
    cv2.circle(tile, (59, 44), 7, (255, 255, 255, 220), -1)
    plate, bolt, pen = rgba(60, 60), rgba(60, 60), rgba(24, 23)
    cv2.circle(plate, (30, 30), 23, (255, 255, 255, 255), -1)
    cv2.rectangle(bolt, (20, 28), (40, 46), (255, 255, 255, 255), -1)
    cv2.ellipse(bolt, (30, 28), (8, 12), 0, 180, 360, (255, 255, 255, 255), 4)
    cv2.rectangle(pen, (3, 5), (18, 20), (255, 255, 255, 128), 2)
    cv2.line(pen, (8, 15), (20, 2), (255, 255, 255, 128), 3)
    elem, jobs = [], []
    for colour in ((126, 125, 255), (99, 170, 255)):
        page = rgba(49, 49)
        cv2.circle(page, (24, 24), 20, (*colour, 255), -1)
        elem.append(page)
    for n in range(len(read.JOBS)):
        page = rgba(72, 72)
        cv2.circle(page, (36, 36), 26, (*(int(v) for v in rng.integers(60, 240, 3)), 255), -1)
        cv2.line(page, (18, 12 + 5 * n), (54, 60 - 5 * n), (20, 20, 20, 255), 8)
        jobs.append(page)
    return read.Icons({"version": np.array("90000001"), "looks": np.array(looks, np.float32), "art": np.stack(art), "base": np.stack(slabs),
                       "crown": np.stack(crowns), "badge": letters(97, 97, 1.5, greys, disc=True), "strip": letters(52, 56, 1.1, greys),
                       "stat": letters(46, 72, 1.1, greys, left=True), "mark": np.stack(marks), "tile": tile[None], "bolt": np.stack([plate, bolt]),
                       "pen": pen[None], "elem": np.stack(elem), "job": np.stack(jobs),
                       "factors": np.array([(key, rarity, born) for key, (_, rarity, born) in FACTORS.items()]),
                       "factor_names": np.array([name for name, *_ in FACTORS.values()])})


ICONS, FACTS = make_icons(), kit.facts()


def score(look, letter):
    """这种奇波、这个评级，正好说得通的一个总评。"""
    return FACTS.floor(FACTS.species(LOOKS[look][0]), letter) + 107


def bars(*keys):
    """几条因子：名字和它该有的底色。"""
    return [FACTORS[key][:2] for key in keys]


def pet(look=HEAVY, letter=4, slab=2, **more):
    return {"look": look, "letter": letter, "slab": slab, "score": score(look, letter)} | more


def look_at(pets, ocr=None, facts=FACTS, tweak=None, brush=ICONS, **more):
    """画一间，再读一遍格子。tweak 在读之前改画面；brush 是画的时候用的小图。"""
    words = tool.Words()
    frame = tool.paint(brush, pets, words, **more)
    if tweak:
        frame = tweak(frame)
    return read.read_grid(frame, ocr(words) if ocr else words.read, facts, ICONS)


def open_up(detail, look=HEAVY, letter=4, slab=2, ocr=None, facts=FACTS, brief=False, pets=None, tweak=None, **more):
    """画一间，点开第 9 格，读右边。右边默认写着和格子上一样的评级和总评。"""
    words, one = tool.Words(), pet(look, letter, slab, **more)
    detail = {"letter": letter, "score": one["score"], "name": LOOKS[look][2], "level": "12/50"} | detail
    frame = tool.paint(ICONS, {9: one} | (pets or {}), words, opened=9, detail=detail)
    if tweak:
        frame = tweak(frame)
    return read.read_detail(frame, ocr(words) if ocr else words.read, facts, ICONS, brief)


def between(one, two):
    """两张画面各一半叠在一起读：正在换画面时就是这样。"""
    words = tool.Words()
    first, second = (tool.paint(ICONS, pets, words) for pets in (one, two))
    return read.read_grid(cv2.addWeighted(first, .5, second, .5, 0), words.read, FACTS, ICONS).slots


def smear(slot):
    """把这一格的小图涂花，字和锁留着。"""
    x, y = (round(v) for v in read._centre(slot - 1))

    def tweak(frame):
        frame[y - 40:y + 25, x - 30:x + 30] = np.random.default_rng(5).integers(0, 255, (65, 60, 3))
        return frame
    return tweak


class GridTests(unittest.TestCase):
    """左边 30 格。"""

    def seen(self, item, value, sure=SURE):
        self.assertEqual(value, item.value)
        self.assertGreaterEqual(item.sure, sure)

    def doubt(self, item):
        self.assertLess(item.sure, SURE, item)

    def test_reads_a_whole_box(self):
        pets = {1: pet(HEAVY, 1, 1), 2: pet(SECOND, 2, 2, locked=True), 6: pet(THIRD, 3, 3, dot=True), 7: pet(CLOTH, 4, 4, low=1, new=True), 9: pet(DYED, 5, 5),
                12: pet(CLOTH2, 6, 6, locked=True, sparks=3), 13: pet(ODD, 7, 2), 18: pet(HEAVY, 8, 3), 25: pet(SECOND, 9, 1, locked=True), 30: pet(ODD, 4, 6)}
        grid = look_at(pets, box=3)
        self.assertEqual(read.HOUSE, grid.page)
        self.seen(grid.box, 3)
        self.assertTrue(grid.whole)
        self.assertIsNone(grid.picked)
        self.assertEqual(list(range(1, 31)), [s.slot for s in grid.slots])
        for slot in grid.slots:
            with self.subTest(slot=slot.slot):
                want = pets.get(slot.slot)
                self.seen(slot.taken, want is not None)
                if want is None:
                    self.assertEqual((read.BLIND, read.BLIND), (slot.species, slot.locked))
                    continue
                if want["look"] != DYED:
                    self.seen(slot.species, LOOKS[want["look"]][0])
                self.seen(slot.grade, want["letter"])
                self.seen(slot.score, want["score"])
                self.seen(slot.aptitude, max(1, want["slab"] - 1))
                self.seen(slot.locked, want.get("locked", False))
                self.seen(slot.dyed, want["look"] == DYED)
                self.assertEqual(read.BLIND, slot.tag)          # 平时画面上没有标记，不能说它闲着
                self.assertNotIn("duty", slot.cells())
                self.assertNotIn("special", slot.cells())

    def test_two_kinds_sharing_one_picture_are_never_told_apart(self):
        for look in (STONE, STORY):
            slot = look_at({5: pet(look)}).slots[4]
            self.doubt(slot.species)
            self.assertEqual({11, 31}, {sid for sid, _ in slot.kinds})

    def test_two_pictures_that_differ_in_one_patch(self):
        for look, sid in ((SECOND, 12), (THIRD, 13)):
            self.seen(look_at({5: pet(look)}).slots[4].species, sid)

        def cover(frame):                                   # 不一样的那一块正好被挡住：谁也不敢说
            x, y = (round(v) for v in read._centre(4))
            frame[y + 4:y + 18, x - 16:x + 1] = 255
            return frame
        slot = look_at({5: pet(SECOND)}, tweak=cover).slots[4]
        self.doubt(slot.species)
        self.assertEqual({12, 13}, {sid for sid, _ in slot.kinds})

    def test_a_kind_without_a_picture_stays_unknown(self):
        changed = ICONS.sheets["art"].copy()                # 一半一样、一半不一样：是另一种
        first = ICONS.looks[HEAVY][4]
        changed[first:first + read.FRAMES, 28:, :, :3] = 255 - changed[first:first + read.FRAMES, 28:, :, :3]
        for more in ({"tweak": smear(5)}, {"brush": read.Icons(ICONS.sheets | {"art": changed})}):
            slot = look_at({5: pet()}, **more).slots[4]
            self.assertEqual((True, None, ()), (slot.taken.value, slot.species.value, slot.kinds))
            self.assertEqual((None, 0), slot.cells()["species"])
            self.assertEqual(4, slot.grade.value)

    def test_the_open_one_moves(self):
        for frame in (1, 3, 6):
            self.seen(look_at({5: pet(frame=frame)}, opened=5).slots[4].species, 32)

    def test_covered_points_are_left_out(self):
        """锁、评级条盖住的地方不拿来比；放生模式里有标记的，评级条往上挪了。"""
        spots = {"正中": (0, 0), "锁": read.LOCK, "评级条": (0, read.PILL), "挪上来的评级条": (0, read.PILL - read.LIFT)}
        for lifted, covered in ((False, {"锁", "评级条"}), (True, {"锁", "评级条", "挪上来的评级条"})):
            self.assertEqual(covered, {name for name, (x, y) in spots.items() if not read._free(np.array([x]), np.array([y]), lifted)[0]})

    def test_a_crown_on_the_head_does_not_count_against_the_picture(self):
        pets = {n + 1: pet(slab=3 + n // 2, low=n % 2) for n in range(8)}
        for slot in look_at(pets).slots[:8]:
            self.assertGreater(slot.kinds[0][1], .98, slot.slot)
            self.seen(slot.aptitude, pets[slot.slot]["slab"] - 1)

    def test_halfway_between_two_pictures_is_not_believed(self):
        plain, crowned = {n: pet(slab=2, crown=0) for n in (6, 7, 8, 9)}, {n: pet(slab=2, crown=n - 4) for n in (6, 7, 8, 9)}
        slots = between(plain | {1: pet(), 5: pet(), 2: pet(letter=3), 3: pet(slab=2, crown=0), 4: pet(slab=2, crown=2)},
                        crowned | {1: pet(locked=True), 5: pet(locked=True), 2: pet(letter=4), 3: pet(slab=3, crown=0), 4: pet(slab=3, crown=2)})
        self.assertNotIn(False, [slots[n].locked.value for n in (0, 4)])        # 半透明的锁，不许说成没锁
        self.assertIsNone(slots[1].grade.value)
        for n in (2, 3, 5, 6, 7, 8):                        # 两种台子之间；戴没戴王冠之间
            self.doubt(slots[n].aptitude)

    def test_crown_and_stand_must_agree(self):
        self.seen(look_at({5: pet(slab=4)}).slots[4].aptitude, 3)
        self.assertIsNone(look_at({5: pet(slab=4, crown=2)}).slots[4].aptitude.value)
        self.assertIsNone(look_at({5: pet(slab=2, crown=5)}).slots[4].aptitude.value)
        self.assertIsNone(look_at({5: pet(slab=6, crown=0)}).slots[4].aptitude.value)

    def test_a_strange_stand_only_casts_doubt_on_aptitude(self):
        green = read.Icons(ICONS.sheets | {"base": ICONS.sheets["base"].copy()})
        page = green.sheets["base"][1]
        page[(page[..., 3] > 0) & (page[..., :3].max(-1) > 70), :3] = 60, 220, 60
        for crown, value in ((0, None), (3, 3)):
            slot = look_at({5: pet(crown=crown)}, brush=green).slots[4]
            self.seen(slot.taken, True)
            self.seen(slot.species, 32)
            self.assertEqual(value, slot.aptitude.value)
            self.doubt(slot.aptitude)

    def test_letter_and_score_must_agree(self):
        slot = look_at({5: pet(letter=4) | {"score": score(HEAVY, 6)}}).slots[4]
        self.doubt(slot.grade)
        self.doubt(slot.score)
        slot = look_at({5: pet(letter=4) | {"score": "九百"}}).slots[4]
        self.doubt(slot.grade)
        self.assertIsNone(slot.score.value)

    def test_without_facts_nothing_vouches_for_the_letter(self):
        slot = look_at({5: pet()}, facts=data.NOTHING).slots[4]
        self.seen(slot.species, 32)
        self.assertEqual(4, slot.grade.value)
        self.doubt(slot.grade)

    def test_release_mode_shows_who_is_busy(self):
        tags = {1: "特殊", 2: "骑乘中", 3: "出战中", 4: "劳作中", 5: "旅行中", 6: "没见过的字", 7: None}
        grid = look_at({n: pet(tag=tag, locked=n == 2) for n, tag in tags.items()}, page=read.RELEASE)
        self.assertEqual(read.RELEASE, grid.page)
        self.assertTrue(grid.whole)
        want = {1: (None, 0), 2: "ride", 3: "team", 4: "home", 5: "tour"}
        for n in range(1, 8):
            with self.subTest(tag=tags[n]):
                slot = grid.slots[n - 1]
                self.seen(slot.species, 32)
                self.seen(slot.grade, 4)
                self.seen(slot.score, score(HEAVY, 4))
                self.seen(slot.locked, n == 2)
                duty = slot.cells().get("duty")
                if n in (2, 3, 4, 5):
                    self.assertEqual(want[n], duty[0])
                    self.assertGreaterEqual(duty[1], SURE)
        self.assertEqual((None, 0), grid.slots[0].cells()["duty"])      # 「特殊」说的是它是谁，不是在做什么
        self.assertNotIn("duty", grid.slots[5].cells())
        self.assertEqual("idle", grid.slots[6].cells()["duty"][0])
        self.assertLess(grid.slots[6].cells()["duty"][1], SURE)         # 没标记不等于一定闲着

    def test_two_white_rims_and_nobody_knows_which_is_open(self):
        def twice(frame):
            (x, y), (a, b) = (map(round, read._centre(n)) for n in (8, 4))
            frame[b - 60:b + 90, a - 75:a + 75] = frame[y - 60:y + 90, x - 75:x + 75]
            return frame
        self.assertIsNone(look_at({5: pet(), 9: pet()}, opened=9, tweak=twice).picked)

    def test_release_mode_marks_what_to_release_not_what_is_open(self):
        self.assertEqual(5, look_at({5: pet()}, opened=5).picked.slot)
        self.assertIsNone(look_at({5: pet()}, opened=5, page=read.RELEASE).picked)

    def test_filter_hides_some_so_it_is_not_a_whole_box(self):
        for page in (read.FILTER, read.SIFTED):
            grid = look_at({5: pet()}, page=page)
            self.assertEqual(page, grid.page)
            self.assertEqual(32, grid.slots[4].species.value)
            self.assertFalse(grid.whole)
            self.assertIsNone(read.sights(grid))

    def test_number_and_bar_must_agree(self):
        self.seen(look_at({}, box=20).box, 20)
        self.seen(look_at({}, box=7, called="2号仓").box, 7)
        for more in ({"box": 4, "bar": 7}, {"box": 21, "bar": 3}):
            grid = look_at({5: pet()}, **more)
            self.doubt(grid.box)
            self.assertFalse(grid.whole)
            self.assertIsNone(read.sights(grid))

    def test_while_the_page_is_sliding_nothing_is_certain(self):
        for shift in (-60, -20, 25, 70):
            with self.subTest(shift=shift):
                grid = look_at({n: pet() for n in range(1, 31, 2)}, shift=shift)
                self.assertFalse(grid.whole)
                self.assertFalse([s for s in grid.slots if s.taken.sure >= SURE and s.taken.value != (s.slot % 2 == 1)])

    def test_other_screens(self):
        noise = np.random.default_rng(2).integers(0, 255, (1080, 1920, 3)).astype(np.uint8)
        self.assertFalse(read.read_grid(noise, lambda part: "奇波小屋", FACTS, ICONS).whole)
        for frame in (None, np.zeros((1080, 1920, 3), np.uint8), np.full((1080, 1920, 3), 200, np.uint8), np.zeros((1080, 1440, 3), np.uint8), np.zeros((360, 640, 3), np.uint8),
                      np.zeros((1080, 1920), np.uint8), np.zeros((1080, 1920, 3), np.float32)):
            self.assertEqual(read.Grid(), read.read_grid(frame, lambda part: "奇波小屋", FACTS, ICONS))
            self.assertEqual(read.Detail(), read.read_detail(frame, lambda part: "奇波小屋", FACTS, ICONS))
        self.assertEqual(read.Grid(), look_at({5: pet()}, title="劳作管理"))
        words = tool.Words()
        frame = tool.paint(ICONS, {5: pet()}, words, opened=5, title="劳作管理", detail={"name": "搬不走的石", "score": score(HEAVY, 4), "letter": 4})
        self.assertEqual(read.Detail(), read.read_detail(frame, words.read, FACTS, ICONS))

    def test_without_pictures_nothing_is_read(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertIsNone(read.load_icons(empty))
        words = tool.Words()
        frame = tool.paint(ICONS, {5: pet()}, words)
        with unittest.mock.patch.object(read, "load_icons", return_value=None):
            self.assertEqual(read.Grid(), read.read_grid(frame, words.read, FACTS))
            self.assertEqual(read.Detail(), read.read_detail(frame, words.read, FACTS))

    def test_pictures_that_come_later_are_seen(self):
        """头一次开软件，数据包在后台展开，要十来秒。早问了一步得到「没有」，不能整个会话都记着没有。"""
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(read.load_icons(folder))
            (Path(folder) / "1").mkdir()
            np.savez_compressed(Path(folder) / "1" / read.FILE, schema=read.SCHEMA, **ICONS.sheets)
            found = read.load_icons(folder)
            self.assertEqual(ICONS.looks, found.looks)
            self.assertIs(found, read.load_icons(folder), "有了就只读一次")

    def test_other_resolutions(self):
        pets = {5: pet(slab=3, locked=True), 20: pet(CLOTH, 6)}
        grid = look_at(pets, box=2, tweak=lambda frame: cv2.resize(frame, (2560, 1440), interpolation=cv2.INTER_LINEAR))
        self.assertTrue(grid.whole)
        self.assertEqual((32, 21), (grid.slots[4].species.value, grid.slots[19].species.value))
        self.assertEqual((2, True, 4), (grid.slots[4].aptitude.value, grid.slots[4].locked.value, grid.slots[4].grade.value))
        small = look_at(pets, box=2, tweak=lambda frame: cv2.resize(frame, (1280, 720), interpolation=cv2.INTER_AREA))      # 太小了认不全，但不许认错
        for slot, want in ((small.slots[4], 32), (small.slots[19], 21)):
            self.assertTrue(slot.species.sure < SURE or slot.species.value == want)

    def test_the_frame_is_left_alone(self):
        words = tool.Words()
        frame = tool.paint(ICONS, {5: pet()}, words, opened=5, detail={"name": "搬不走的石", "score": score(HEAVY, 4), "letter": 4})
        before = frame.copy()
        read.read_grid(frame, words.read, FACTS, ICONS)
        read.read_detail(frame, words.read, FACTS, ICONS)
        self.assertTrue(np.array_equal(before, frame))

    def test_random_boxes(self):
        """随便摆三间：说看清了的，一个都不许错。"""
        tally = tool.drill(ICONS, FACTS, 3, log=lambda text: None)
        self.assertEqual({}, {key: n for key, n in tally.items() if key[1] == "错"})
        total = Counter()
        for (name, _), n in tally.items():
            total[name] += n
        for name, least in (("taken", 1.), ("grade", .93), ("score", .93), ("aptitude", .8), ("locked", .93)):
            self.assertGreaterEqual(tally[name, "对"], least * total[name], name)


class ListTests(unittest.TestCase):
    """用游戏的筛选筛完以后那张单子，和选条件的面板。摆法照 2026-12-23 实机的截图画。"""

    def test_reads_every_one_in_order(self):
        pets = {1: pet(HEAVY, 4, 2, frame=3), 2: pet(DYED, 6, 3, locked=True), 3: pet(CLOTH, 5, 5, low=1, sparks=3), 4: pet(ODD, 3, 4, new=True), 5: pet(SECOND, 7, 6, dot=True),
                6: pet(THIRD, 1, 1), 7: pet(CLOTH2, 9, 2, locked=True)}
        grid = look_at(pets, page=read.SIFTED, opened=1)
        self.assertEqual((read.SIFTED, None, 1), (grid.page, grid.box.value, grid.picked.slot))         # 单子上看不出在哪一间
        self.assertEqual(7, len(grid.listed))
        for slot in grid.listed:
            want = pets[slot.slot]
            with self.subTest(slot=slot.slot):
                self.assertEqual((LOOKS[want["look"]][0], want["score"], want["letter"], max(1, want["slab"] - 1), want.get("locked", False), want["look"] == DYED),
                                 tuple(getattr(slot, name).value for name in ("species", "score", "grade", "aptitude", "locked", "dyed")))
                self.assertGreaterEqual(min(getattr(slot, name).sure for name in ("species", "score", "grade", "aptitude", "locked")), SURE)
        self.assertFalse(grid.whole)                        # 单子不是哪一间，不能当一间交给清单
        self.assertIsNone(read.sights(grid))

    def test_the_same_one_reads_the_same_on_both(self):
        """认回去靠的就是这个：同一只在小屋里、在单子上，读出来的几样要一样。"""
        for n, look in enumerate((HEAVY, DYED, SECOND, STONE, CLOTH), 1):
            one = pet(look, n + 1, n + 1, locked=n % 2 == 0)
            here, there = look_at({14: one}).slots[13], look_at({1: one}, page=read.SIFTED).slots[0]
            self.assertIsNotNone(read._face(here))
            self.assertEqual(read._face(here), read._face(there))

    def test_nothing_listed(self):
        self.assertEqual([], look_at({}, page=read.SIFTED).listed)

    def test_a_list_with_a_gap_or_a_blur_is_not_read(self):
        """单子是一只挨一只排的。中间空了一格，或者有一格看不清，就是还没画完。"""
        self.assertIsNone(look_at({1: pet(), 3: pet()}, page=read.SIFTED).listed)

        def smear(frame):
            x, y = (round(v) for v in read._centre(2, read.LIST))
            frame[y - 20:y + 90, x - 70:x + 70] = 128
            return frame
        grid = look_at({1: pet(), 2: pet()}, page=read.SIFTED, tweak=smear)
        self.assertIsNone(grid.slots[2].taken.value)
        self.assertIsNone(grid.listed)
        for shift in (-60, 25, 70):                         # 单子正在滑进来
            self.assertIn(look_at({n: pet() for n in range(1, 9)}, page=read.SIFTED, shift=shift).listed, (None, ))

    def test_a_house_is_not_a_list(self):
        self.assertIsNone(look_at({1: pet()}).listed)

    def test_which_page_it_is(self):
        words = tool.Words()
        for page in (read.HOUSE, read.RELEASE, read.FILTER, read.SIFTED):
            self.assertEqual(page, read.page_of(tool.paint(ICONS, {1: pet()}, words, page=page), words.read))
        self.assertIsNone(read.page_of(tool.paint(ICONS, {1: pet()}, words, title="劳作管理"), words.read))
        self.assertIsNone(read.page_of(None, words.read))

    def test_which_room_it_is(self):
        """换间以后只看编号。放生模式、筛选开着、短横和编号说的不是同一间，都不算看准。"""
        words = tool.Words()
        for box in (1, 2, 20):
            self.assertEqual(box, read.box_of(tool.paint(ICONS, {1: pet()}, words, box=box), words.read))
        for page in (read.RELEASE, read.FILTER, read.SIFTED):
            self.assertIsNone(read.box_of(tool.paint(ICONS, {1: pet()}, words, box=2, page=page), words.read))
        frame, moved = tool.paint(ICONS, {}, words, box=2), tool.paint(ICONS, {}, words, box=3)
        frame[950:975] = moved[950:975]
        self.assertIsNone(read.box_of(frame, words.read))
        self.assertIsNone(read.box_of(None, words.read))

    def test_a_golden_key_alone_is_not_a_list(self):
        """面板正在打开：筛选键已经变成金色，面板上的字还没出来。这时左下角是小屋的锁，当成单子去点「红叉」，就把小屋锁上了。"""
        words = tool.Words()
        frame = tool.paint(ICONS, {1: pet()}, words)
        cv2.circle(frame, (530, 1004), 20, (190, 232, 248), -1)
        self.assertIsNone(read.page_of(frame, words.read))
        self.assertEqual(read.Grid(), read.read_grid(frame, words.read, FACTS, ICONS))
        for what, half in (("只有字", lambda f: f.__setitem__((slice(985, 1027), slice(60, 108)), 235)), ("只有红叉", lambda f: f.__setitem__((slice(990, 1022), slice(110, 180)), 200))):
            with self.subTest(what):
                frame = tool.paint(ICONS, {1: pet()}, words, page=read.SIFTED)
                half(frame)
                self.assertIsNone(read.page_of(frame, words.read))

    def test_what_is_chosen(self):
        words = tool.Words()
        show = lambda *names: tool.paint(ICONS, {1: pet()}, words, page=read.FILTER, chosen=names)
        for names in ((), ("当前小屋",), ("所有小屋",), ("所有小屋", "异色"), ("所有小屋", "星彩"), ("所有小屋", "闪光"), ("所有小屋", "闪光", "评分")):
            self.assertEqual(set(names), read.chosen(show(*names)))
        self.assertIsNone(read.chosen(cv2.addWeighted(show("当前小屋"), .5, show("所有小屋"), .5, 0)))         # 正在换颜色
        self.assertIsNone(read.chosen(None))

    def test_clicks_land_on_what_they_say(self):
        """每一下都在写着那个字的按钮上，不碰放生、整理、喂食、重置，也不碰别的选项。"""
        for name in ("所有小屋", "异色", "星彩", "闪光"):
            (x, y), at = read.SIFT[name], next((x, y) for one, x, y in read.OPTIONS if one == name)
            half = 55 if name in ("异色", "星彩") else 120
            self.assertLess(abs(x - at[0]), half - 10, name)
            self.assertLessEqual(907, y if at[1] == 912 else 907)
            self.assertFalse([other for other, ox, oy in read.OPTIONS if other != name and abs(oy - y) < 30 and abs(ox - x) < 60], name)
        self.assertEqual({"open", "所有小屋", "异色", "星彩", "闪光", "sure", "clear"}, set(read.SIFT))
        for name, (x0, y0, x1, y1) in {"总评": (571, 984, 743, 1026), "放生": (764, 984, 920, 1026), "整理": (940, 984, 1098, 1026), "重置": (1455, 954, 1502, 1002)}.items():
            self.assertFalse([p for p in read.SIFT.values() if x0 <= p[0] <= x1 and y0 <= p[1] <= y1], name)


class RollTests(unittest.TestCase):
    """单子比一屏长，按住两列中间的空当往下翻着看。翻一次移多少由游戏定，停在半个像素上是常事；到底停在哪照主号的两张真单子画。"""
    COUNT, STOPS = 44, (0., 333.65, tool.list_end(44))

    @classmethod
    def setUpClass(cls):
        rng, cls.words, cls.pets = np.random.default_rng(4), tool.Words(), {}
        for n in range(1, cls.COUNT + 1):
            one = pet(int(rng.integers(len(LOOKS))), int(rng.integers(1, 10)), int(rng.integers(1, 7)), locked=bool(rng.integers(2)), sparks=int(rng.integers(3)))
            cls.pets[n] = one | {"score": one["score"] + n}             # 总评各不一样，接错了一行就看得出来
        cls.frames = {off: cls.draw(off) for off in cls.STOPS}
        cls.grids = {off: cls.look(off) for off in cls.STOPS}

    @classmethod
    def draw(cls, off=0., count=COUNT, **more):
        """单子上有 count 只，往下翻了 off 像素。比备好的多，就从头再排一遍。"""
        return tool.paint(ICONS, {n: cls.pets[(n - 1) % cls.COUNT + 1] for n in range(1, count + 1)}, cls.words, page=read.SIFTED, off=off, **more)

    @classmethod
    def look(cls, off, about=None):
        return read.read_grid(cls.frames[off], cls.words.read, FACTS, ICONS, off=off if about is None else about)

    def test_every_row_is_read_wherever_it_stops(self):
        seen = set()
        for off, grid in self.grids.items():
            with self.subTest(off=off):
                self.assertEqual((read.SIFTED, None), (grid.page, grid.box.value))
                self.assertGreaterEqual(len(grid.slots), 24)
                self.assertEqual([n for n in range(grid.slots[0].slot, grid.slots[-1].slot + 1) if n <= self.COUNT], [one.slot for one in grid.listed])       # 编号接着头一屏往下数
                self.assertEqual({one.slot: self.pets[one.slot]["score"] for one in grid.listed}, {one.slot: one.score.value for one in grid.listed})
                same = [read._akin(one, read.Slot(1, species=read.Seen(LOOKS[self.pets[one.slot]["look"]][0], 1.))) for one in grid.listed if one.species.value]
                self.assertGreaterEqual(len(same), .9 * len(grid.listed))
                self.assertTrue(all(same))
                self.assertGreaterEqual(sum(one.grade.value == self.pets[one.slot]["letter"] for one in grid.listed), .93 * len(grid.listed))
                seen |= {one.slot for one in grid.listed}
        self.assertEqual(set(self.pets), seen)
        self.assertEqual([False, False, True], [len(grid.listed) < len(grid.slots) for grid in self.grids.values()])        # 最后一行有空位的，就是到底了

    def test_small_slips_do_not_pile_up(self):
        """每翻一次量的差一点点，翻几十次就偏出去了：每一屏都自己再对准一回。"""
        for off in self.STOPS[1:]:
            for wrong in (-.9, 0., .9):
                lay, places = read._rolled(self.frames[off], ICONS, off + wrong)
                self.assertAlmostEqual(read.LIST.top - off, lay.top, delta=.35)
                self.assertEqual([slot.slot - 1 for slot in self.grids[off].slots], list(places))
            self.assertAlmostEqual(off, self.grids[off].off, delta=.35)
        self.assertEqual(0, self.grids[0.].off)

    def test_a_wrong_guess_reads_nothing(self):
        off = self.STOPS[1]
        self.assertIsNone(self.look(off, off + 60).listed)
        self.assertIsNone(self.look(off, 0.).listed)

    def test_how_far_it_moved(self):
        stops = self.STOPS
        for a, b in zip(stops, stops[1:]):
            self.assertAlmostEqual(b - a, read.moved(self.frames[a], self.frames[b]), delta=.3)
        noisy = (self.frames[0.] + np.random.default_rng(2).normal(0, 2, self.frames[0.].shape)).round().clip(0, 255).astype(np.uint8)
        self.assertAlmostEqual(0, read.moved(self.frames[0.], noisy), delta=.1)
        small = [cv2.resize(self.frames[off], (1600, 900), interpolation=cv2.INTER_AREA) for off in stops[:2]]
        self.assertAlmostEqual(stops[1], read.moved(*small), delta=.5)              # 量出来的一律按 1080p 算

    def test_cannot_tell_how_far(self):
        """换了一张单子、翻过了头、画面没了：不许猜一个数。"""
        other = tool.paint(ICONS, {n: pet(CLOTH, 5, 5) | {"score": 4000 + n} for n in range(1, 40)}, self.words, page=read.SIFTED)
        for after in (other, self.draw(810, 68), np.full((1080, 1920, 3), 120, np.uint8), None):
            self.assertIsNone(read.moved(self.frames[0.], after))
        self.assertIsNone(read.moved(None, self.frames[0.]))
        alike = [tool.paint(ICONS, {n: pet(HEAVY, 4, 2) for n in range(1, 49)}, self.words, page=read.SIFTED, off=off) for off in (0., 337.3)]
        self.assertIsNone(read.moved(*alike))               # 每一行都一模一样：移了两行还是一行，看不出来

    def test_the_lane_is_empty(self):
        """按下去的地方、拖过的一路都要空着，不然拖走的是一只奇波。"""
        for frame in self.frames.values():
            self.assertTrue(read.clear_lane(frame))
        for shift in (-75, 40, 80):
            self.assertFalse(read.clear_lane(self.draw(shift=shift)))
        self.assertFalse(read.clear_lane(np.random.default_rng(1).integers(0, 255, (1080, 1920, 3)).astype(np.uint8)))
        self.assertFalse(read.clear_lane(None))
        (x, low), (over, high) = read.LANE
        self.assertEqual(x, over)
        for col in range(read.COLS):                        # 离两边的台子、锁都够远
            self.assertGreater(abs(x - read._centre(col, read.LIST)[0]), 70)
        self.assertLess(low - high, 2.5 * read.LIST.tall)   # 两屏至少重着两行

    def test_the_bottom(self):
        """拖了没动，是真到底了还是那一下没拖上：最后一行停的高度总是一样。"""
        end = tool.list_end(48)
        for off, count, last, want in ((end, 48, 48, True), (0., 48, 30, False), (end - 60, 48, 42, False), (0., 30, 30, True), (0., 31, 30, False), (tool.list_end(36), 36, 36, True)):
            with self.subTest(off=off, count=count):
                grid = read.Grid(read.SIFTED, slots=tuple(read.Slot(n) for n in range(last - 23, last + 1)), off=off)
                self.assertEqual(want, read.at_bottom(self.draw(off, count), grid))

    def test_two_screens_are_put_together(self):
        rows = self.grids[0.].listed
        for off in self.STOPS[1:]:
            rows = read.joined(rows, self.grids[off].listed)
        self.assertEqual([one["score"] for one in self.pets.values()], [one.score.value for one in rows])
        self.assertEqual(list(self.pets), [one.slot for one in rows])

    def test_two_screens_that_do_not_fit(self):
        """重着的有一只对不上，或者没重着：中间差了几行，后面的就全排错了。"""
        from dataclasses import replace
        first, second = (self.grids[off].listed for off in self.STOPS[:2])
        for name, value in (("score", 1), ("species", 77)):
            wrong = [replace(one, **{name: read.Seen(value, .97)}) if one.slot == 20 else one for one in second]
            self.assertIsNone(read.joined(first, wrong))
        for rows in (-1, 1, 5):                             # 多数、少数了一行；一行都没重着
            self.assertIsNone(read.joined(first, [replace(one, slot=one.slot + 6 * rows) for one in second]))

    def test_one_that_was_blurred_is_filled_in_later(self):
        """一屏上没看清、另一屏上看清了的，用看清的那个；没看清不等于对不上。"""
        from dataclasses import replace
        first, second = (self.grids[off].listed for off in self.STOPS[:2])
        blurred = [replace(one, species=read.BLIND, grade=read.BLIND) if one.slot == 20 else one for one in first]
        self.assertEqual(second[7], read.joined(blurred, second)[19])
        again = [replace(one, species=read.BLIND) if one.slot == 20 else one for one in second]
        self.assertEqual(first[19], read.joined(first, again)[19])


class DetailTests(unittest.TestCase):
    """右边点开的那一只。"""

    def test_battle_page(self):
        d = open_up({"level": "37/60", "crown": 3, "locked": True, "elements": (1,), "row": "打手硬脾气", "stats": (5, 1, 9, 8, 3, 7), "numbers": ("950", "5,898", "196", "56.2%", "192", "7"),
                     "friend": 3, "skill": "滚过去", "first": "Lv.2", "factors": bars(71, 72, 73, 74)}, slab=4, locked=True)
        self.assertEqual((9, "battle"), (d.slot, d.tab))
        want = {"species": 32, "special": 0, "nickname": "", "level": 37, "cap": 60, "grade": 4, "score": score(HEAVY, 4), "aptitude": 3, "locked": True, "elements": (1,),
                "role": 2001, "trait": "硬脾气", "potentials": [5, 1, 9, 8, 3, 7], "friend": 3, "trained": True, "skill": "滚过去", "skill_levels": (2, 1, 1, 1),
                "factors": [71, 72, 73, 74], "stats": (950., 5898., 196., 56.2, 192., 7.)}
        for name, value in want.items():
            with self.subTest(name=name):
                self.assertEqual(value, d[name].value)
                self.assertGreaterEqual(d[name].sure, SURE)
        self.assertEqual((("硬壳·普通", 71, True), ("快手·优良", 72, False), ("长腿·卓越", 73, False), ("亮闪闪", 74, False)), d["factor_rows"].value)
        self.assertEqual({"species", "special", "nickname", "level", "grade", "aptitude", "potentials", "factors", "locked", "trained"}, set(d.cells()))

    def test_a_missing_number_is_not_papered_over(self):
        d = open_up({"numbers": ("950", "五千", "196", "56.2%", "192", "7"), "rest": "Lv.1Lv.3"})
        self.assertEqual((950., None, 196., 56.2, 192., 7.), d["stats"].value)
        self.assertLess(d["stats"].sure, SURE)
        self.assertLess(d["skill_levels"].sure, SURE)

    def test_basic_page(self):
        d = open_up({"tab": "basic", "body": "体型:小型身高：40cm", "race": "石头类·滚动族幼年期", "jobs": ((0, 33),)})
        self.assertEqual("basic", d.tab)
        self.assertEqual(("小型", "40cm", "石头类·滚动族", "幼年期", ((1, 33),)), tuple(d[n].value for n in ("body", "height", "race", "stage", "labour")))
        self.assertNotIn("factors", d.cells())              # 这一页没有因子，不能写成「看了没读出来」
        self.assertNotIn("labour", d.cells())               # 上限没写在这一页，凑不齐清单要的样子

    def test_a_job_the_kind_cannot_do_is_not_believed(self):
        d = open_up({"tab": "basic", "body": "", "race": "", "jobs": ((3, 33),)})
        self.assertIsNone(d["labour"].value)

    def test_special_marks(self):
        for marks, value in (((), 0), ((1,), 1), ((0,), 2), ((0, 1), 3), ((2,), 4), ((0, 2), 5)):
            with self.subTest(marks=marks):
                look = DYED if 1 in marks else STONE
                d = open_up({"marks": marks, "name": "石一"}, look=look, brief=True)
                self.assertEqual(value, d["special"].value)
                self.assertGreaterEqual(d["special"].sure, SURE)

    def test_a_half_shown_mark_is_not_read_as_none(self):
        words, seen = tool.Words(), []
        detail = {"letter": 4, "score": score(STONE, 4), "name": "石一", "level": "12/50"}
        for marks in ((), (0,)):
            seen.append(tool.paint(ICONS, {9: pet(STONE)}, words, opened=9, detail=detail | {"marks": marks}))
        for part in (.5, .75):
            d = read.read_detail(cv2.addWeighted(seen[0], part, seen[1], 1 - part, 0), words.read, FACTS, ICONS, True)
            self.assertEqual((9, None), (d.slot, d["special"].value))

    def test_an_unknown_mark_is_not_read_as_none(self):
        """游戏以后要是多出一种特殊标记，不能当成普通的。"""
        def stamp(x):
            def tweak(frame):
                cv2.drawMarker(frame, (x, 123), (90, 60, 200), cv2.MARKER_TRIANGLE_UP, 18, 4)
                return frame
            return tweak
        self.assertIsNone(open_up({}, brief=True, tweak=stamp(1519))["special"].value)
        self.assertIsNone(open_up({"marks": (0,), "name": "石一"}, look=STONE, brief=True, tweak=stamp(1552))["special"].value)

    def test_marks_and_picture_disagree(self):
        self.assertIsNone(open_up({"marks": (), "name": "石一"}, look=DYED, brief=True)["special"].value)
        self.assertIsNone(open_up({"marks": (1,), "name": "石一"}, look=STONE, brief=True)["special"].value)

    def test_the_name_settles_a_shared_picture(self):
        for look, sid in ((STONE, 11), (STORY, 31)):
            d = open_up({}, look=look, brief=True)
            self.assertEqual((sid, ""), (d["species"].value, d["nickname"].value))
            self.assertGreaterEqual(d["species"].sure, SURE)
        self.assertEqual(11, open_up({"name": "花石一", "marks": (1,)}, look=DYED, brief=True)["species"].value)

    def test_the_picture_settles_a_shared_name(self):
        for look, sid in ((CLOTH, 21), (CLOTH2, 22)):
            d = open_up({"row": "帮手", "elements": (2,)}, look=look, brief=True)
            self.assertEqual(sid, d["species"].value)
            self.assertGreaterEqual(d["species"].sure, SURE)

    def test_nickname(self):
        d = open_up({"name": "小煤球"}, brief=True)
        self.assertEqual((32, "小煤球"), (d["species"].value, d["nickname"].value))
        self.assertGreaterEqual(d["nickname"].sure, SURE)
        self.assertEqual(33, open_up({"name": "圖鑑外的石"}, look=ODD, brief=True)["species"].value)        # 认成了繁体，还是那个名字
        self.assertEqual("", open_up({"name": "圖鑑外的石"}, look=ODD, brief=True)["nickname"].value)
        for wrong in ("搬不走的右", "搬不赤的石", ""):       # 和种名差一两个字：是认错了，不是起了名字
            with self.subTest(name=wrong):
                d = open_up({"name": wrong}, brief=True)
                self.assertIsNone(d["nickname"].value)
                self.assertEqual(32, d["species"].value)
        d = open_up({"name": "小煤球"}, look=STONE, brief=True)        # 起了名字，小图又和别的种共用：说不出是哪一种
        self.assertLess(d["species"].sure, SURE)

    def test_the_panel_has_not_caught_up(self):
        for old in ({"score": score(HEAVY, 4) + 1}, {"score": score(HEAVY, 6), "letter": 6}, {"name": "石二"}):
            with self.subTest(old=old):
                d = open_up(old, brief=True)
                self.assertIsNone(d.slot)
                self.assertEqual({}, d.cells())
                self.assertEqual({"score", "grade"}, set(d.items))

    def test_opened_one_is_in_another_box(self):
        words = tool.Words()
        frame = tool.paint(ICONS, {5: pet()}, words, detail={"letter": 4, "score": score(HEAVY, 4), "name": "搬不走的石", "level": "12/50"})
        d = read.read_detail(frame, words.read, FACTS, ICONS)
        self.assertEqual((None, {}, 32), (d.slot, d.cells(), d["species"].value))
        self.assertEqual([], [name for name in ("grade", "locked", "aptitude") if d[name].sure >= SURE])
        self.assertFalse([s for s in read.read_grid(frame, words.read, FACTS, ICONS).slots if s.picked])

    def test_one_unreadable_letter_leans_on_the_other(self):
        d = open_up({"letter": None}, brief=True)
        self.assertEqual((9, 4), (d.slot, d["grade"].value))

        def blot(frame):                                    # 格子上的字母被挡住了
            x, y = read._centre(8)
            frame[round(y) + 62:round(y) + 92, round(x) - 50:round(x) - 16] = 90
            return frame
        d = open_up({}, brief=True, tweak=blot)
        self.assertEqual((9, 4), (d.slot, d["grade"].value))

    def test_two_letters_read_apart_vouch_for_each_other(self):
        """有几种奇波资料里没有分数线，字母和总评没法互相核对；左右两处的字母是分开认的，一样就算数。"""
        bare = data.Book(kit.raw() | {"tiers": {}})
        for letter, sure in ((4, True), (None, False)):
            grade = open_up({"letter": letter}, facts=bare, brief=True)["grade"]
            self.assertEqual((4, sure), (grade.value, grade.sure >= SURE))

    def test_a_name_that_does_not_look_like_the_picture(self):
        """认不出小图（比如换了装扮），名字又说是一种有小图的：信一半。"""
        d = open_up({"level": "20/50"}, brief=True, tweak=smear(9))
        self.assertEqual((32, 20), (d["species"].value, d["level"].value))
        self.assertLess(d["species"].sure, SURE)

    def test_a_shared_name_without_a_picture_stays_open(self):
        self.assertLess(open_up({}, look=CLOTH, brief=True, tweak=smear(9))["species"].sure, SURE)
        rows = kit.raw()
        next(row for row in rows["species"] if row["id"] == 31)["also"] = ["石一"]          # 同名，小图也共用：看什么都分不出来
        d = open_up({}, look=STONE, brief=True, facts=data.Book(rows))
        self.assertEqual((9, True), (d.slot, d["species"].sure < SURE))

    def test_the_pen_after_the_name_is_not_read(self):
        """名字后面有一支改名用的笔，真的认字会把它也认成一个字。"""
        def ocr(words):
            return lambda part: words.read(part) + ("乙" if part.shape[0] == 35 * 2 and part.shape[1] > 88 * 2 else "")
        d = open_up({}, brief=True, ocr=ocr)
        self.assertEqual((32, ""), (d["species"].value, d["nickname"].value))

    def test_level_is_read_twice(self):
        def shaky(words):
            """放大两倍和三倍各认一次，结果不一样。"""
            def ocr(part):
                text = words.read(part)
                return "72/50" if text == "12/50" and part.shape[0] == 35 * 2 else "17/50" if text == "12/50" else text
            return ocr
        self.assertEqual((12, .97), (lambda s: (s.value, s.sure))(open_up({}, brief=True)["level"]))
        self.assertLess(open_up({}, brief=True, ocr=shaky)["level"].sure, SURE)
        for text in ("70/50", "0/50", "一二", ""):
            self.assertIsNone(open_up({"level": text}, brief=True)["level"].value, text)

    def test_factors(self):
        full = 71, 81, 84, 85, 72, 86, 73, 74
        self.assertEqual(list(full), open_up({"factors": bars(*full)}, brief=True)["factors"].value)
        self.assertEqual([71], open_up({"factors": [("F硬壳·普通", 3)]}, brief=True)["factors"].value)      # 前面的小图标有时会被认成一个字
        self.assertEqual([71, 72], open_up({"factors": bars(71, 72, 71)}, brief=True)["factors"].value)       # 清单不收重复的
        for why, bad in {"表里没有": ("没这个·普通", 3), "两个因子同名": ("犯困", 2), "底色和档次对不上": ("快手·优良", 3), "彩的写成灰的": ("亮闪闪", 1), "没认出字": ("", 3),
                         "前面多了一截": ("可不要大硬壳·普通", 3)}.items():
            with self.subTest(why=why):
                self.assertEqual((None, 0), open_up({"factors": [*bars(71), bad]}, brief=True).cells()["factors"])
        for why, bad in {"中间空了一条": [*bars(71), None, *bars(72)], "一条都没有，多半还没画出来": (), "第一条不是先天的": bars(72, 71)}.items():
            with self.subTest(why=why):
                self.assertEqual((None, 0), open_up({"factors": bad}, brief=True).cells()["factors"])

    def test_untrained_is_never_claimed(self):
        self.assertEqual((None, 0), open_up({}, brief=True).cells()["trained"])
        self.assertEqual(True, open_up({"rest": "Lv.1Lv.3Lv.1"}, brief=True).cells()["trained"][0])
        self.assertEqual(True, open_up({"friend": 2}, brief=True).cells()["trained"][0])
        self.assertEqual((None, 0), open_up({"friend": 12}, brief=True).cells()["trained"])       # 好感最多 10 级，认错了

    def test_element_and_role_must_fit_the_kind(self):
        self.assertGreaterEqual(open_up({"elements": (1,), "row": "打手"}, brief=True)["species"].sure, SURE)
        self.assertGreaterEqual(open_up({"elements": (2, 1), "row": "打手"}, brief=True)["species"].sure, SURE)
        self.assertLess(open_up({"elements": (2,), "row": "打手"}, brief=True)["species"].sure, SURE)
        self.assertLess(open_up({"elements": (1,), "row": "帮手"}, brief=True)["species"].sure, SURE)

    def test_lock_and_aptitude_are_checked_against_the_grid(self):
        self.assertIsNone(open_up({"locked": True}, brief=True)["locked"].value)
        self.assertIsNone(open_up({"locked": False}, locked=True, brief=True)["locked"].value)
        self.assertIsNone(open_up({"crown": 4}, slab=3, brief=True)["aptitude"].value)
        self.assertEqual(1, open_up({}, slab=2, brief=True)["aptitude"].value)
        self.assertEqual(False, open_up({}, brief=True)["locked"].value)

    def test_brief_reads_less(self):
        counts = []
        for brief in (True, False):
            words = tool.Words()
            frame = tool.paint(ICONS, {9: pet()}, words, opened=9, detail={"letter": 4, "score": score(HEAVY, 4), "name": "搬不走的石"})
            read.read_detail(frame, words.read, FACTS, ICONS, brief)
            counts.append(words.calls)
        self.assertLessEqual(counts[0] + 6, counts[1])


class StoreTests(unittest.TestCase):
    """读到的东西能不能直接交给清单。"""

    def test_a_read_box_goes_into_the_store(self):
        grid = look_at({2: pet(CLOTH, 3, 4, locked=True), 9: pet(HEAVY, 4, 2)}, box=6, opened=9)
        box = kit.open_store(self)
        report = box.take({grid.box.value: read.sights(grid)}, total=2)
        self.assertEqual(2, len(report.new))
        cloth, heavy = box.pets()
        self.assertEqual((6, 2, 21, 3, 3, True), (cloth.box, cloth.slot, *(cloth.known(n) for n in ("species", "grade", "aptitude", "locked"))))
        self.assertEqual(9, grid.picked.slot)
        d = open_up({"level": "20/50", "factors": bars(71), "crown": 0})
        self.assertEqual(heavy.id, box.detail(6, d.slot, d.cells()))
        heavy = box.pet(heavy.id)
        self.assertEqual((20, [71], "", 0, [5] * 6, None), tuple(heavy.known(n) for n in ("level", "factors", "nickname", "special", "potentials", "trained")))
        verdict = {v.pet.id: v for v in rules.sort_out(box.snapshot(kit.NOW), box.facts, now=kit.NOW)}[heavy.id]
        self.assertNotEqual(rules.RELEASE, verdict.group)
        self.assertTrue({"hobby", "labour", "talents", "duty", "trained"} <= set(verdict.look))     # 这两页读不到的，规则会说还没看清

    def test_details_can_travel_with_the_box(self):
        grid = look_at({9: pet(HEAVY, 4, 2)}, opened=9)
        alone, = read.sights(grid)
        both, = read.sights(grid, {9: open_up({"level": "20/50"})})
        self.assertNotIn("level", alone.cells)
        self.assertEqual(20, both.cells["level"][0])
        self.assertEqual((1, 9), (both.box, both.slot))

    def test_an_empty_box_is_an_empty_list(self):
        self.assertEqual([], read.sights(look_at({}, box=5)))

    def test_one_unclear_slot_holds_back_the_whole_box(self):
        def smear(frame):
            x, y = (round(v) for v in read._centre(11))
            frame[y - 20:y + 90, x - 70:x + 70] = 128
            return frame
        grid = look_at({5: pet()}, tweak=smear)
        self.assertIsNone(grid.slots[11].taken.value)
        self.assertIsNone(read.sights(grid))


class SpecialTests(unittest.TestCase):
    """三张筛出来的单子认回仓库里的哪一格。认错一只特殊的当普通，它就可能被放生，所以说不准的一律不写普通。"""

    def one(self, score, species=32, dyed=False, **more):
        """读到的一格，默认样样清楚。"""
        items = {"grade": 4, "score": score, "aptitude": 1, "locked": False} | more
        kinds = ((species, .97),) if species else ()
        return read.Slot(1, read.Seen(True, .99), read.Seen(species, .97) if species else read.BLIND, kinds, read.Seen(dyed, .97),
                         **{name: read.BLIND if value is None else read.Seen(value, .97) for name, value in items.items()})

    def ask(self, slots, whole=True, **lists):
        """slots：{位置: 那一格}；lists：每种单子上的几只，没写的是空着的一张。whole：哪几张看全了，True 是都看全了。"""
        sheets = {kind: (lists.get(name, ()), whole is True or name in whole) for name, kind in (("dyed", "异色"), ("star", "星彩"), ("flash", "闪光"))}
        found, stray, self.crooked = read.specials(slots, sheets)
        return {place: value for place, (value, sure) in found.items() if value is None or sure >= SURE}, stray

    def test_every_kind_finds_its_way_back(self):
        slots = {(1, 1): self.one(5000), (1, 2): self.one(5001, dyed=True), (2, 1): self.one(5002), (2, 9): self.one(5003, dyed=True), (3, 4): self.one(5004), (3, 5): self.one(5005)}
        got, stray = self.ask(slots, dyed=[slots[1, 2], slots[2, 9]], star=[slots[3, 4], slots[3, 5]], flash=[slots[2, 1], slots[2, 9], slots[3, 5]])
        self.assertEqual(({(1, 1): 0, (1, 2): 1, (2, 1): 2, (2, 9): 3, (3, 4): 4, (3, 5): 5}, 0), (got, stray))

    def test_two_alike_and_only_one_is_listed(self):
        """重名同分的两只，单子上只有一只：分不清是哪只，两只都不许写成普通的。"""
        slots = {(1, 1): self.one(5000), (7, 3): self.one(5000), (2, 2): self.one(6000)}
        got, stray = self.ask(slots, flash=[self.one(5000)])
        self.assertEqual(({(1, 1): None, (7, 3): None, (2, 2): 0}, 0), (got, stray))
        both, _ = self.ask(slots, flash=[self.one(5000), self.one(5000)])           # 两只都在单子上就不用分
        self.assertEqual({(1, 1): 2, (7, 3): 2, (2, 2): 0}, both)

    def test_colour_tells_the_two_apart(self):
        """别的都一样，只有颜色不一样：小图本来就看得出哪只是异色。"""
        slots = {(1, 1): self.one(5000), (7, 3): self.one(5000, dyed=True)}
        self.assertEqual({(1, 1): 0, (7, 3): 1}, self.ask(slots, dyed=[self.one(5000, dyed=True)])[0])

    def test_nobody_is_plain_until_all_three_are_whole(self):
        slots = {(1, 1): self.one(5000), (1, 2): self.one(5001), (1, 3): self.one(5002)}
        lists = {"star": [slots[1, 2], slots[1, 3]], "flash": [slots[1, 3]]}
        got, _ = self.ask(slots, whole=("dyed", "star"), **lists)
        self.assertEqual({(1, 3): 5}, got)              # 两张单子上都有，用不着看完；只在星彩上的，闪不闪光还不知道
        found, *_ = read.specials(slots, {"星彩": (lists["star"], True)})     # 另外两张没读成
        self.assertNotIn((1, 1), found)                 # 没看到的不写，留着以前认过的
        self.assertEqual({4}, {value for value, sure in found.values() if sure < SURE})         # 是特殊的，哪一种还说不准

    def test_one_too_many_on_the_list(self):
        """单子上多出一只：可能是哪一格读错了，同一种的、同分的都不许写成普通。"""
        slots = {(1, 1): self.one(5000), (1, 2): self.one(5300), (1, 3): self.one(5000, species=21), (1, 4): self.one(7000, species=22)}
        got, stray = self.ask(slots, star=[self.one(5900)])
        self.assertEqual(({(1, 1): None, (1, 2): None, (1, 3): 0, (1, 4): 0}, 1), (got, stray))
        got, stray = self.ask(slots, star=[self.one(5000, species=12), slots[1, 4]])        # 物种对不上、总评一样的也算
        self.assertEqual(({(1, 1): None, (1, 2): 0, (1, 3): None, (1, 4): 4}, 1), (got, stray))

    def test_more_on_the_list_than_in_the_boxes(self):
        slots = {(1, 1): self.one(5000), (1, 2): self.one(5300)}
        got, stray = self.ask(slots, star=[self.one(5000), self.one(5000)])
        self.assertEqual(({(1, 1): 4, (1, 2): None}, 1), (got, stray))

    def test_the_same_stranger_on_two_lists_is_one(self):
        self.assertEqual(1, self.ask({(1, 1): self.one(5000)}, star=[self.one(5900)], flash=[self.one(5900)])[1])

    def test_a_blurred_slot_is_not_called_plain_if_it_could_be_the_one(self):
        """有一样没看清的格子：别的都和单子上的一样，就可能是它；有一样明摆着不同，才敢说不是。"""
        slots = {(1, 1): self.one(5000), (1, 2): self.one(None), (1, 3): self.one(None, locked=True), (1, 4): self.one(5000, species=None)}
        self.assertEqual({(1, 1): 2, (1, 2): None, (1, 3): 0, (1, 4): None}, self.ask(slots, flash=[self.one(5000)])[0])

    def test_looks_dyed_but_is_not_listed(self):
        """格子上明明是异色的颜色，单子上却没有：单子没看全（比如还选着别的条件），这一趟谁都不许写成普通。"""
        slots = {(1, 1): self.one(5000, dyed=True), (1, 2): self.one(5300)}
        found, stray, _ = read.specials(slots, {"异色": ([], True), "星彩": ([], True), "闪光": ([], True)})
        self.assertEqual({(1, 1): (None, 0)}, found)
        self.assertEqual(1, stray)

    def test_two_kinds_that_never_go_together(self):
        """异色和星彩不会长在同一只身上。真碰上了说明认错了，不写。"""
        slots = {(1, 1): self.one(5000)}
        self.assertEqual({(1, 1): None}, self.ask(slots, dyed=[self.one(5000)], star=[self.one(5000)])[0])

    def test_the_list_runs_in_the_order_of_the_boxes(self):
        """单子按小屋、格子的先后排。先后对不上，就是哪里接错了、认错了，这张不能当看全了：别的不许写成普通。"""
        slots = {(1, 4): self.one(5000), (2, 1): self.one(5001), (2, 30): self.one(5002), (3, 1): self.one(5003)}
        right = [slots[1, 4], slots[2, 1], slots[2, 30]]
        self.assertEqual({(1, 4): 2, (2, 1): 2, (2, 30): 2, (3, 1): 0}, self.ask(slots, flash=right)[0])
        self.assertEqual([], self.crooked)
        got, _ = self.ask(slots, flash=[right[0], right[2], right[1]])
        self.assertEqual({(1, 4): 2, (2, 1): 2, (2, 30): 2}, got)       # 认准的照旧是特殊的，没在单子上的不写
        self.assertEqual(["闪光"], self.crooked)

    def test_twins_do_not_upset_the_order(self):
        """一模一样的几只，挑说得通的那只算；没认出来的、对不上的跳过去，不算乱。"""
        slots = {(1, 4): self.one(5000), (2, 1): self.one(5001), (2, 30): self.one(5000), (3, 1): self.one(5003)}
        for rows, crooked in (([5000, 5001, 5000], []), ([5001, 5000], []), ([5001, 5000, 5003], []), ([5001, 5000, 5000], ["闪光"]), ([5000, 4000, 5003], []), ([5003, 5000], ["闪光"])):
            with self.subTest(rows):
                self.ask(slots, flash=[self.one(n) for n in rows])
                self.assertEqual(crooked, self.crooked)
        self.ask(slots, flash=[self.one(5003), self.one(5000, species=None), self.one(None)])
        self.assertEqual([], self.crooked)

    def test_goes_into_the_box_with_the_rest(self):
        grid = look_at({2: pet(CLOTH, 3, 4), 9: pet(HEAVY, 4, 2)}, box=6)
        sights = read.sights(grid, special={(6, 9): (2, .97), (6, 2): (None, 0), (5, 1): (4, .97)})
        self.assertEqual([(None, 0), (2, .97)], [sight.cells["special"] for sight in sights])
        self.assertNotIn("special", read.sights(grid)[0].cells)         # 没去看的不写


class WalkTests(unittest.TestCase):
    """按什么顺序看。"""

    def at(self, box, page=read.HOUSE, sure=.99):
        return read.Grid(page, read.Seen(box, sure), ())

    def brief(self, steps):
        return [step.key or (step.do if step.do in ("grid", "detail") else f"{step.at}") for step in steps]

    def boxes(self, steps, do="grid"):
        return [step.box for step in steps if step.do == do]

    def test_reads_every_box_once_from_the_first(self):
        steps = read.plan_walk(self.at(1))
        self.assertEqual(list(range(1, 21)), self.boxes(steps))
        self.assertEqual(["d"] * 19, [s.key for s in steps if s.do == "key"])
        self.assertEqual("grid", steps[0].do)
        self.assertEqual({"grid", "key"}, {s.do for s in steps})

    def test_goes_to_the_near_end_first(self):
        steps = read.plan_walk(self.at(3), boxes=8)
        self.assertEqual([3, 2, 1, 4, 5, 6, 7, 8], self.boxes(steps))
        self.assertEqual("aa" + "d" * 7, "".join(s.key for s in steps))
        self.assertEqual([6, 7, 8, 5, 4, 3, 2, 1], self.boxes(read.plan_walk(self.at(6), boxes=8)))

    def test_every_step_says_where_it_should_end_up(self):
        at = 5
        for step in read.plan_walk(self.at(5), boxes=9, look=[(2, 30), (9, 1), (2, 4)]):
            at += {"d": 1, "a": -1}.get(step.key, 0)
            self.assertEqual(at, step.box, step)
            self.assertTrue(step.why)

    def test_only_what_is_left(self):
        steps = read.plan_walk(self.at(4), done=[1, 2, 3, 4, 6], boxes=7)
        self.assertEqual([5, 7], self.boxes(steps))
        self.assertEqual([], read.plan_walk(self.at(4), done=range(1, 21)))

    def test_opens_the_doubtful_ones_after_all_boxes(self):
        steps = read.plan_walk(self.at(1), look=[(3, 8), (1, 2), (3, 1), (3, 8)], boxes=3)
        kinds = [s.do for s in steps]
        self.assertLess(max(n for n, k in enumerate(kinds) if k == "grid"), min(n for n, k in enumerate(kinds) if k == "detail"))
        self.assertEqual([(3, 1), (3, 8), (1, 2)], [(s.box, s.slot) for s in steps if s.do == "detail"])
        self.assertEqual(1, sum(s.at == (round(1386 / 1920, 4), round(637 / 1080, 4)) for s in steps))      # 战斗信息页点一次就够

    def test_both_tabs_take_turns(self):
        steps = read.plan_walk(self.at(1), done=[1], look=[(1, 1), (1, 2), (1, 3)], boxes=1, tabs=("battle", "basic"))
        self.assertEqual(["battle", "basic", "basic", "battle", "battle", "basic"], [s.tab for s in steps if s.do == "detail"])
        self.assertEqual(3 + 4, sum(s.do == "point" for s in steps))

    def test_filter_is_closed_with_the_arrow_never_escape(self):
        steps = read.plan_walk(self.at(2, read.FILTER), boxes=3)
        self.assertEqual("point", steps[0].do)
        self.assertAlmostEqual(.978, steps[0].at[0], delta=.002)
        self.assertAlmostEqual(.04, steps[0].at[1], delta=.002)
        self.assertEqual({"", "a", "d"}, {s.key for s in steps})

    def test_release_mode_never_touches_a_pet(self):
        """放生模式里点一下就是选中一只要放的：进去以后只许换间，出来以前一格都不许点。"""
        leave, enter = ((round(x / 1920, 4), round(y / 1080, 4)) for x, y in (read.SPOTS["leave_release"], read.SPOTS["release"]))
        for grid in (self.at(2), self.at(2, read.RELEASE)):
            for tags in (True, False):
                with self.subTest(page=grid.page, tags=tags):
                    inside = grid.page == read.RELEASE
                    for step in read.plan_walk(grid, look=[(1, 5), (3, 6)], boxes=3, tags=tags):
                        if step.do == "point":
                            self.assertTrue(not inside or step.at == leave, step)
                            inside = step.at == enter
                        if step.do == "grid":
                            self.assertEqual(tags, inside)
                        self.assertFalse(inside and step.do == "detail")
                    self.assertFalse(inside)

    def test_only_points_at_known_places(self):
        """点得到的只有 30 格、两个页签、进出放生模式和返回箭头。确认放生、喂食、整理都不在里面。"""
        allowed = {read.spot(n) for n in range(1, 31)} | {(round(x / 1920, 4), round(y / 1080, 4)) for x, y in read.SPOTS.values()}
        look = [(b, s) for b in (1, 2) for s in range(1, 31)]
        steps = [s for page in (read.HOUSE, read.RELEASE, read.FILTER) for s in read.plan_walk(self.at(1, page), look=look, boxes=2, tags=True, tabs=("battle", "basic"))]
        points = {s.at for s in steps if s.do == "point"}
        self.assertEqual(allowed, points)
        for name, (x0, y0, x1, y1) in {"确认放生": (1420, 1000, 1805, 1046), "喂食": (1316, 968, 1750, 1026), "整理": (940, 984, 1098, 1026), "快速选择": (724, 1003, 950, 1046)}.items():
            self.assertFalse([p for p in points if x0 <= p[0] * 1920 <= x1 and y0 <= p[1] * 1080 <= y1], name)

    def test_unknown_place_gives_no_plan(self):
        for grid in (read.Grid(), self.at(3, sure=.5), self.at(None, sure=0)):
            self.assertEqual([], read.plan_walk(grid, look=[(1, 1)]))

    def test_a_live_filter_gives_no_plan(self):
        """筛选还生效、面板却收起来了：右上角这时是关闭小屋的叉，照「返回箭头」点会把小屋关掉。"""
        self.assertEqual([], read.plan_walk(self.at(1, read.SIFTED), look=[(1, 1)]))

    def test_spots_match_the_drawn_slots(self):
        """计划里点的地方，正是画面上那一格：点了第几格，白边就该在第几格。"""
        for n in (1, 6, 14, 30):
            x, y = read.spot(n)
            cx, cy = read._centre(n - 1)
            self.assertLess(abs(x * 1920 - cx), 2)
            self.assertLess(abs(y * 1080 - cy), 30)
            self.assertEqual(n, look_at({m: pet() for m in {n, 9}}, opened=n).picked.slot)


class WholeTripTests(unittest.TestCase):
    """一座三间的假仓库，照计划换间、点格子，读到的交给清单，最后和真的比。"""

    def setUp(self):
        self.house = {1: {3: pet(HEAVY, 4, 2), 8: pet(STONE, 5, 3, locked=True)}, 2: {}, 3: {30: pet(CLOTH2, 6, 4)}}
        self.more = {(1, 3): {"level": "20/50", "factors": bars(71, 73)}, (1, 8): {"level": "7/50", "marks": (0,), "crown": 2, "locked": True, "factors": bars(86)},
                     (3, 30): {"name": "小煤球", "level": "31/60", "crown": 3, "elements": (2,), "row": "帮手", "factors": bars(71)}}
        self.box, self.shown, self.tab = 2, (1, 3), "battle"        # 一开始停在第 2 间，右边还是上回点开的那只

    def screen(self):
        words, (box, slot) = tool.Words(), self.shown
        one = self.house[box][slot]
        detail = {"letter": one["letter"], "score": one["score"], "name": LOOKS[one["look"]][2], "tab": self.tab} | self.more[self.shown]
        frame = tool.paint(ICONS, self.house[self.box], words, box=self.box, opened=slot if box == self.box else 0, detail=detail)
        return frame, words.read, FACTS, ICONS

    def do(self, step):
        """游戏会怎么反应：A、D 换间，点到有主的格子就在右边打开它，点页签换页。"""
        self.box += {"a": -1, "d": 1}.get(step.key, 0)
        slot = next((n for n in range(1, 31) if read.spot(n) == step.at), 0)
        if slot in self.house[self.box]:
            self.shown = self.box, slot
        for name in ("battle", "basic"):
            if step.at == tuple(round(v / size, 4) for v, size in zip(read.SPOTS[name], (1920, 1080))):
                self.tab = name

    def test_from_the_first_look_to_a_full_list(self):
        box, boxes = kit.open_store(self), {}
        for step in read.plan_walk(read.read_grid(*self.screen()), boxes=3):
            self.do(step)
            if step.do == "grid":
                grid = read.read_grid(*self.screen())
                self.assertEqual(step.box, grid.box.value)
                boxes[step.box] = read.sights(grid)
        self.assertEqual({1: 2, 2: 0, 3: 1}, {n: len(found) for n, found in boxes.items()})
        box.take(boxes, total=3)
        look = [(v.pet.box, v.pet.slot) for v in rules.sort_out(box.snapshot(kit.NOW), FACTS, now=kit.NOW) if v.look]
        for step in read.plan_walk(read.read_grid(*self.screen()), done=boxes, look=look, boxes=3):
            self.do(step)
            if step.do == "detail":
                d = read.read_detail(*self.screen())
                self.assertEqual((step.slot, step.tab), (d.slot, d.tab))
                self.assertIsNotNone(box.detail(step.box, d.slot, d.cells()))
        names = "species", "special", "nickname", "level", "grade", "aptitude", "factors", "locked"
        self.assertEqual({(1, 3): (32, 0, "", 20, 4, 1, [71, 73], False), (1, 8): (11, 2, "", 7, 5, 2, [86], True), (3, 30): (22, 0, "小煤球", 31, 6, 3, [71], False)},
                         {(p.box, p.slot): tuple(p.known(name) for name in names) for p in box.pets()})


def painted_house(boxes, **options):
    """一座画出来的假小屋：怎么点、怎么拖照 test_work 的 House，画面现画，字从画面上认。boxes：{间: {格: (真的是哪种, 画成什么样)}}。"""
    from types import SimpleNamespace
    from tests.test_work import House
    words, drawn = tool.Words(), {}

    class Painted(House):
        def picture(self):
            listed = self.on and not self.panel
            state = self.panel, frozenset(self.on or ()), self.box, frozenset(self.picked), self.off
            if state not in drawn:
                pets = dict(enumerate(self.sheet()[1], 1)) if listed else self.boxes[self.box]
                drawn[state] = tool.paint(ICONS, {n: got.pet for n, got in pets.items()}, words, box=self.box, chosen=self.picked, off=self.off,
                                          page=read.SIFTED if listed else read.FILTER if self.panel else read.HOUSE)
            self.tick += 1
            self.frame = drawn[state].copy()
            self.frame[1066:1070, 900:904] = self.tick % 250            # 右下角那一小块老在变，像游戏里的延迟数字
            return self.frame

        def read(self, part):
            return words.read(part)
    return Painted({n: {slot: SimpleNamespace(kind=kind, pet=one) for slot, (kind, one) in ones.items()} for n, ones in boxes.items()}, **options)


class JobTests(unittest.TestCase):
    """看仓库那件作业从头走到尾：画面是画的，读法是真的，点哪里、等什么由作业定（src/kibo/channel/work.py）。"""

    def test_the_whole_job_on_painted_screens(self):
        from functools import partial
        from src.kibo.channel import work
        from src.kibo.petbox import store
        house = {1: {3: (0, pet(HEAVY, 4, 2)), 8: (3, pet(DYED, 5, 3, locked=True)), 9: (2, pet(CLOTH2, 5, 4))}, 2: {},
                 3: {1: (4, pet(HEAVY, 6, 1)), 2: (5, pet(SECOND, 3, 6)), 30: (0, pet(CLOTH, 7, 5, locked=True))}}
        box, hands = kit.open_store(self), painted_house(house, on={"所有小屋", "闪光"})
        with unittest.mock.patch.object(data, "load", return_value=FACTS), unittest.mock.patch.object(read, "load_icons", return_value=ICONS), \
                unittest.mock.patch.object(store, "Store", return_value=box), unittest.mock.patch.object(box, "close"), unittest.mock.patch.object(work, "go"), \
                unittest.mock.patch.object(read, "BOXES", 3), unittest.mock.patch.object(read, "plan_walk", partial(read.plan_walk, boxes=3)), \
                unittest.mock.patch.object(read, "read_grid", partial(read.read_grid, boxes=3)), unittest.mock.patch.object(work, "HOME_FILE", Path("没看过家园")):
            got = work.begin("warehouse_read", hands, {})
        self.assertTrue(got.ok, got.text)
        self.assertEqual({(n, slot): kind for n, ones in house.items() for slot, (kind, _) in ones.items()}, {(p.box, p.slot): p.known("special") for p in box.pets()})
        self.assertIn("特殊的 4 只：闪光 1、闪光异色 1、星彩 1、闪光星彩 1。", got.text)
        self.assertEqual((["左下角", "漏斗", "所有小屋", "异色", "确认", "左下角"], [], None, ""), (hands.taps[:6], hands.oops, hands.on, hands.ends))

    def test_a_long_list_is_read_to_its_end(self):
        """单子上 37 只：拖一次，停在半个像素上，两屏接起来一只不差。"""
        from src.kibo.channel import work
        ones = [pet(n % len(LOOKS), n % 9 + 1, n % 6 + 1, locked=n % 3 == 0) for n in range(37)]
        ones = [one | {"score": one["score"] + n} for n, one in enumerate(ones)]
        hands = painted_house({1: {n + 1: (2, one) for n, one in enumerate(ones[:30])}, 2: {n + 1: (2, one) for n, one in enumerate(ones[30:])}}, on={"所有小屋", "闪光"})
        with unittest.mock.patch.object(read, "load_icons", return_value=ICONS):
            rows, why = work._scroll(hands, FACTS)
        self.assertEqual(("", 1, []), (why, hands.pulls, hands.oops))
        self.assertEqual([one["score"] for one in ones], [one.score.value for one in rows])
        self.assertAlmostEqual(tool.list_end(37), hands.off)


class BuilderTests(unittest.TestCase):
    """整理小图的工具：用一份编的解包产物。"""

    def harvest(self, root):
        def save(name, image):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            cv2.imencode(".png", image)[1].tofile(path)
        rows = ["file,sprite_rect_w,sprite_rect_h,tex_rect_off_x,tex_rect_off_y"]
        for name in {file for files, _ in builder.SHEETS.values() for file in files}:
            save(name, np.full((64, 96, 4) if "pixelbase" in name else (20, 30, 4), 200, np.uint8))
        for folder, stem in (("kibo", "tex_icon_pet_7"), ("kibo_shiny", "tex_icon_pet_7_s1")):
            for n in range(1, 9):
                save(f"capture/icons/{folder}/pixel/{stem}_{n}.png", np.full((40, 60, 4), 10 * n, np.uint8))
                rows.append(f"icons/{folder}/pixel/{stem}_{n}.png,96.0,96.0,18.0761,2.0761")
        (root / "capture/index.csv").write_text("\ufeff" + "\n".join(rows), encoding="utf-8")
        (root / "capture/capture.json").write_text(json.dumps({"resource_version": "90000001"}), encoding="utf-8")
        tables = root / "tables/local/tables"
        tables.mkdir(parents=True)
        blank = {"petPixelIcon": "", "petPixelPosition": "", "petPixelIconSp": "", "petPixelPositionSp": ""}
        pets = [blank | {"id": 7, "petPixelIcon": "a/tex_icon_pet_7_1.png", "petPixelPosition": "8|4.5|0", "petPixelIconSp": "a/tex_icon_pet_7_s1_1.png", "petPixelPositionSp": "0#12.5#0"},
                blank | {"id": 8, "petPixelIcon": "a/tex_icon_pet_7_1.png", "petPixelPosition": "0|12.5|0"}, blank | {"id": 9},
                blank | {"id": 10, "petPixelIcon": "a/tex_icon_pet_10_1.png", "petPixelPosition": "0|12.5|0"}]
        (tables / "pet.json").write_text(json.dumps({"rows": pets}), encoding="utf-8")
        dna = [{"id": 71, "name": "n1", "rarity": 3, "talentDnaType": 1}, {"id": 72, "name": "n2", "rarity": 2, "talentDnaType": 2}, {"id": 73, "name": "n2", "rarity": 2, "talentDnaType": 2}]
        (tables / "pet_dna.json").write_text(json.dumps({"rows": dna, "texts": {"zh-CN": {"n1": "硬壳·普通", "n2": "犯困"}}}), encoding="utf-8")

    def test_builds_a_pack_the_reader_can_open(self):
        with tempfile.TemporaryDirectory() as folder:
            root, out = Path(folder) / "harvest", Path(folder) / "packs"
            self.harvest(root)
            path = builder.build(root, out, log=lambda text: None)
            self.assertEqual(out / "90000001" / read.FILE, path)
            icons = read.load_icons(str(out))
            self.assertEqual("90000001", icons.version)
            self.assertEqual([(7, 0, 8., 4.5, 0), (7, 1, 0., 12.5, 8), (8, 0, 0., 12.5, 0)], icons.looks)      # 没有小图的不收，共用的只存一份
            self.assertEqual((16, 48, 48, 4), icons.art.shape)
            solid = np.argwhere(icons.art[2][..., 3] > 0)           # 透明边补回来了：左边空 18 点，下边空 2 点，缩一半
            self.assertEqual(([27, 9], [46, 38]), (solid.min(0).tolist(), solid.max(0).tolist()))
            self.assertEqual(30, icons.art[2][30, 20, 0])
            self.assertEqual({"硬壳·普通": [(71, 3, True)], "犯困": [(72, 2, False), (73, 2, False)]}, icons.factors)
            with self.assertRaises(FileExistsError):
                builder.build(root, out, log=lambda text: None)
            builder.build(root, out, replace=True, log=lambda text: None)
            self.assertEqual([read.FILE], [p.name for p in path.parent.iterdir()])

    def test_broken_packs_are_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, content in (("3", b"junk"), ("2", b"")):
                (Path(folder) / name).mkdir()
                (Path(folder) / name / read.FILE).write_bytes(content)
            (Path(folder) / "1").mkdir()
            self.assertIsNone(read.load_icons(folder))


@unittest.skipUnless(read.load_icons(), "本机没有图标包")
class LocalPackTests(unittest.TestCase):
    """只在有图标包的电脑上跑：真小图画成假小屋来考它。"""

    def test_drill_with_real_pictures(self):
        tally = tool.drill(read.load_icons(), data.load(), 2, log=lambda text: None)
        self.assertEqual({}, {key: n for key, n in tally.items() if key[1] == "错"})
        self.assertGreater(tally["species", "对"], 30)

    def test_every_pictured_kind_is_in_the_facts(self):
        facts = data.load()
        if facts.version == read.load_icons().version:
            self.assertEqual([], [look[0] for look in read.load_icons().looks if facts.species(look[0]) is None])

    def test_no_factor_name_is_the_tail_of_another(self):
        """认因子名允许前面多出一两个字。要是有个名字正好是另一个的后半截，这样认就会张冠李戴。"""
        names = list(read.load_icons().factors)
        self.assertEqual([], [(a, b) for a in names for b in names if a != b and b.endswith(a)])


if __name__ == "__main__":
    unittest.main()
