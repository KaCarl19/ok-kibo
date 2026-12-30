"""家园中枢里换奇波：挑谁、认筛选窗和卡、一只一只换。

画面借 test_home_read 的假画面；走法用只有数据的假中枢试：点了没理、游戏不让撤、补不上、数字对不上都有。名字和数字都是编的。
"""
import ast
from contextlib import closing
from dataclasses import asdict, replace
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from src.kibo.channel import work
from src.kibo.home import crew, dispatch, read
from src.kibo.home.crew import IN_HUB, SHEET, Kibo, Saved, Swaps, choose
from src.kibo.home.dispatch import DONE, HOT, KEPT, WAIT, Offer
from src.kibo.home.read import HOME, HUB, LABOR, LIST, Tile, Worker
from tests.test_home_model import RAW_DATA, sample
from tests.test_home_read import ICONS, Page, crew_page, look
from tests.test_work import FakeHands

CURVES = {"加工": (90, 500), "锻造": (50, 3000), "采集": (31, 70), "孵化": (45, 3150), "拾取": (31, 70), "播种": (19, 100), "收获": (19, 100), "浇水": (22, -350)}        # 评分每高一分、起头多少，万分比
NAMES = {"2": "手工", "3": "伐木", "4": "采矿", "5": "耕作", "6": "浇水", "9": "照料", "11": "锻造"}
KINDS = [{"id": 30 + n, "name": name, "size": size, "labors": {str(k): [10, 60] for k in labors}, "recommended": False, "graze": []}
         for n, (name, size, labors) in enumerate((("岩蹄", 1, (5,)), ("粒粒", 1, (5,)), ("水卫", 1, (5, 6)), ("啵丁", 1, (5,)), ("羊仔", 1, (5,)), ("椒椒", 1, (5, 3)), ("小猫", 1, (9,)),
                                                   ("啾啾", 1, (9, 5)), ("大树", 3, (3,)), ("大熊", 3, (9,)), ("雷牛", 1, (3, 4)), ("铁匠", 1, (11,)), ("木匠", 1, (2,))))]
TALENTS = [{"id": 900 + n, "from": "天赋", "name": f"{name} {level} 级", "effect": "用时", "buff": 9, "merge": 3, "value": 300 * level, "roles": [role], "on": on, "every": False}
           for level in (1, 2, 3) for n, (name, role, on) in enumerate((("种植先锋", "播种", []), ("狩猎直觉", "采集", [["group", 700]]), ("狩猎先锋", "采集", [["group", 700]]),
                                                                       ("采伐先锋", "采集", [["group", 200]]), ("制革先锋", "加工", [["line", 6]])))]
FEED = {"id": 8, "name": "投食点", "kind": "采集", "group": 700, "type": 24, "limit": [[1, 1]], "posts": [{"role": "采集", "labors": [9], "sizes": [1, 2, 3]}],
        "output": [{"item": "毛", "count": 1, "seconds": 300}]}
DATA = sample(labors=NAMES, species=RAW_DATA["species"] + KINDS, bonuses=RAW_DATA["bonuses"] + TALENTS, buildings=RAW_DATA["buildings"] + [FEED],
              curves={role: {"buff": 0, "table": [max(0, k * s + base) for s in range(1, 101)]} for role, (k, base) in CURVES.items()})
SPECIES = {kind.name: kind.id for kind in DATA.species.values()}
CRAFT, WOOD, FARM, WATER, CARE = 2, 3, 5, 6, 9
FIELD = [[4, "播种", True], [4, "浇水", True], [4, "收获", True]]


def one(name, id, busy="", special=False, talents=None, **labors):
    """labors：耕作=(57, "金", "种植先锋") 这样写；没写天赋名的是没看过卡。"""
    code = {name: int(key) for key, name in NAMES.items()}
    rows = {code[key]: (value if isinstance(value, tuple) else (value,)) for key, value in labors.items()}
    skills = tuple(sorted((key, row[0], row[1] if len(row) > 1 else "") for key, row in rows.items()))
    return Kibo(SPECIES[name], name, special, skills, id, busy, tuple(sorted((key, row[2]) for key, row in rows.items() if len(row) > 2)))


def hub(*rows):
    return [replace(row, id=f"中枢第 {n} 只", busy=IN_HUB) for n, row in enumerate(rows, 1)]


def saved(here, lists, places=FIELD, **more):
    return Saved("2026-12-26 01:00:00", len(here), len(here), list(places), hub=hub(*here), lists={labor: list(rows) for labor, rows in lists.items()}, **more)


GOLD = 57, "金", "种植先锋"
OLD = [one("岩蹄", "", 耕作=GOLD), one("粒粒", "", 耕作=GOLD), one("小猫", "", 照料=(60, "紫", "狩猎直觉")), one("水卫", "", 耕作=30, 浇水=(58, "金", "种植先锋"))]
NEW = [one("啵丁", "第 1 只", 耕作=(73, "金", "种植先锋")), one("粒粒", "第 2 只", 耕作=(69, "紫", "种植先锋")), one("椒椒", "第 3 只", 耕作=68, 伐木=(60, "蓝", "小胃口的好帮手")),
       one("羊仔", "第 4 只", 耕作=(64, "金", "种植先锋"))]


def picked(state, **more):
    return [(swap.out.name, swap.into.name) for swap in choose(state, DATA, **more)[0]]


class ChooseTests(unittest.TestCase):
    def test_the_owners_farm(self):
        """主人那两下：两只 57 金换成 73 金、64 金，不要排在前面的 69 紫、68 没天赋。只要两只，换够就停。"""
        self.assertEqual([("岩蹄", "啵丁"), ("粒粒", "羊仔")], sorted(picked(saved(OLD, {FARM: NEW})), reverse=False))

    def test_the_owners_care(self):
        """狩猎的天赋只有投食点用得上，去孵蛋就白带：分高出一截，天赋差一点也换。"""
        care = [one("小猫", "", 照料=(73, "紫", "狩猎直觉")), one("小猫", "", 照料=(60, "紫", "狩猎直觉"))]
        lists = {CARE: [one("啾啾", "第 1 只", 照料=(71, "蓝", "狩猎先锋"), 耕作=65)]}
        swaps, _ = choose(saved(care, lists, [[8, "采集", True], *[[5, "孵化", True]] * 3]), DATA)
        self.assertEqual([("小猫", 60, "啾啾")], [(swap.out.name, swap.out.at(CARE)[0], swap.into.name) for swap in swaps])
        self.assertIn("天赋差一点，算下来还是多产", swaps[0].why)
        self.assertIn("用不上", choose(saved(care, lists, [[5, "孵化", True]] * 2), DATA)[0][0].why)
        self.assertIn("还多会一样", swaps[0].why)
        self.assertIn("分高 11", swaps[0].why)

    def test_when_it_is_worth_it(self):
        """种地的分换来的是种子，涨得慢，高 5 分就换；砍树的要多产 5%；加工的分最值钱。"""
        farm, wood, craft = (FARM, "耕作", "岩蹄", "羊仔", "种植先锋", FIELD[:1]), (WOOD, "伐木", "雷牛", "大树", "采伐先锋", [[2, "采集", True]]), (CRAFT, "手工", "木匠", "木匠", "制革先锋", [[1, "加工", True]])
        for (labor, word, mine, his, skill, places), new, old, want in (
                (farm, (62, "金"), (57, "金"), True), (farm, (61, "金"), (57, "金"), False), (farm, (69, "紫"), (57, "金"), False), (farm, (68, ""), (57, "金"), False), (farm, (57, "金"), (57, "紫"), True),
                (wood, (60, "金"), (60, ""), True), (wood, (64, "金"), (60, ""), True), (wood, (44, "金"), (60, ""), False), (wood, (65, ""), (60, ""), False), (wood, (75, "蓝"), (55, "紫"), True),
                (craft, (69, ""), (56, "金"), True), (craft, (46, "蓝"), (56, ""), False)):
            with self.subTest(word=word, new=new, old=old):
                state = saved([one(mine, "", **{word: (*old, skill) if old[1] else old[0]})], {labor: [one(his, "第 1 只", **{word: (*new, skill) if new[1] else new[0]})]}, places)
                self.assertEqual([(mine, his)] if want else [], picked(state))

    def test_the_one_that_makes_the_most_comes_first(self):
        """加工的分比天赋值钱得多：90 分没天赋的，排在 46 分带天赋的前面。"""
        rows = [one("木匠", "第 1 只", 手工=90), one("木匠", "第 2 只", 手工=(46, "蓝", "制革先锋"))]
        swap, = choose(saved([one("木匠", "", 手工=40)], {CRAFT: rows}, [[1, "加工", True]]), DATA)[0]
        self.assertEqual(90, swap.into.at(CRAFT)[0])

    def test_lower_score_but_more_is_said_plainly(self):
        swap, = choose(saved([one("雷牛", "", 伐木=60)], {WOOD: [one("大树", "第 1 只", 伐木=(55, "金", "采伐先锋"))]}, [[2, "采集", True]]), DATA)[0]
        for words in ("分低 5", "天赋更好", "算下来还是多产"):
            self.assertIn(words, swap.why)

    def test_the_best_at_other_work_is_not_taken_away(self):
        """水卫浇水最好，还有一只也会浇，只是差得多：撤了它，浇水就从 62 分掉到 30 分。"""
        here = [one("水卫", "", 耕作=GOLD, 浇水=62), one("岩蹄", "", 耕作=(80, "金", "种植先锋")), one("羊仔", "", 浇水=30)]
        self.assertEqual([], picked(saved(here, {FARM: [one("啵丁", "第 1 只", 耕作=(66, "金", "种植先锋"))]})))
        self.assertEqual([("水卫", "啵丁")], picked(saved(here, {FARM: [one("啵丁", "第 1 只", 耕作=(66, "金", "种植先锋"), 浇水=62)]})), "换上来的也会、不比它差，就行")

    def test_one_the_game_would_not_send_is_not_offered(self):
        """中枢里还有一只分更高的闲着：游戏多半先派它，换上来的轮不到。"""
        here = [one("雷牛", "", 伐木=(60, "金", "采伐先锋")), one("椒椒", "", 伐木=75)]
        swaps, notes = choose(saved(here, {WOOD: [one("大树", "第 1 只", 伐木=(74, "金", "采伐先锋"))]}, [[2, "采集", True]]), DATA)
        self.assertEqual([], swaps)
        self.assertIn("75 分的椒椒，游戏多半先派它", "".join(notes))
        self.assertEqual([("雷牛", "大树")], picked(saved(here, {WOOD: [one("大树", "第 1 只", 伐木=(76, "金", "采伐先锋"))]}, [[2, "采集", True]])))

    def test_a_talent_that_does_not_fit_counts_for_nothing(self):
        """小胃口只省饱腹：颜色再好也当没有。"""
        fed = one("羊仔", "第 1 只", 耕作=(61, "金", "小胃口的好帮手"))
        self.assertEqual([], picked(saved(OLD, {FARM: [fed]})))
        self.assertEqual([], picked(saved(OLD, {FARM: [replace(fed, talents=())]})), "没看过卡的，不当成对得上")
        worse = [replace(OLD[0], talents=((FARM, "小胃口的好帮手"),)), *OLD[1:]]
        self.assertEqual([("岩蹄", "羊仔")], picked(saved(worse, {FARM: [one("羊仔", "第 1 只", 耕作=(62, "蓝", "种植先锋"))]})))
        blurred = [replace(OLD[0], talents=((FARM, None),)), *OLD[1:]]
        for best in (one("羊仔", "第 1 只", 耕作=(62, "蓝", "种植先锋")), one("羊仔", "第 1 只", 耕作=(90, "金", "种植先锋"))):
            swaps, notes = choose(saved(blurred, {FARM: [best]}), DATA)
            self.assertNotIn("岩蹄", [swap.out.name for swap in swaps], "中枢里的没看清是哪种天赋，不动它")
            self.assertIn("岩蹄的天赋没看到", "".join(notes))

    def test_who_is_left_alone(self):
        best = NEW[0]
        both = [SPECIES["岩蹄"], SPECIES["粒粒"]]
        for change, words in ((dict(held=both), ""), (dict(frozen=[FARM]), "锁着精确派驻"), (dict(kept=[best.species]), "别动"), (dict(kept=both), "别动")):
            with self.subTest(change=change):
                swaps, notes = choose(saved(OLD, {FARM: [best]}, **change), DATA)
                self.assertEqual([], swaps)
                self.assertIn(words, "".join(notes))
        for odd in (replace(best, busy="骑乘小队"), replace(best, busy=read.UNSURE), replace(best, species=None), replace(best, labors=((FARM, 73, None),))):
            with self.subTest(odd=odd):
                self.assertEqual([], picked(saved(OLD, {FARM: [odd]})))

    def test_what_was_not_compared_is_passed_on(self):
        """名单上有天赋、没认出是哪种的，标了「别动」没比的：不劝换，可是说得出是哪几只、为什么，挑放生要留着它们。比了也不会换的不说。"""
        def ask(*rows, here=OLD[:2], **more):
            swaps, notes = choose(saved(list(here), {FARM: list(rows)}, FIELD[:1] + FIELD[2:], **more), DATA, thin=(thin := {}))
            self.assertEqual([], swaps)
            return thin, "".join(notes)
        blurred = one("羊仔", "第 1 只", 耕作=(64, "金", None))
        for row in (blurred, replace(blurred, talents=())):
            with self.subTest(talents=row.talents):
                thin, said = ask(row)
                self.assertEqual({FARM: ("名单上有的天赋没看到，没法比", (row,))}, thin)
                self.assertIn("耕作：名单上羊仔的天赋没看到", said)
        thin, said = ask(one("羊仔", "第 1 只", 耕作=(50, "金", None)))
        self.assertEqual(({}, ""), (thin, said))
        for marked in ("啵丁", "岩蹄"):                 # 要换上的那种，在岗的那种
            with self.subTest(marked=marked):
                here = OLD[:2] if marked == "啵丁" else [OLD[0], one("粒粒", "", 耕作=(80, "金", "种植先锋"))]
                thin, _ = ask(NEW[0], here=here, kept=[SPECIES[marked]])
                self.assertEqual({FARM: ("有一种标了「别动」，没比", (NEW[0],))}, thin)

    def test_no_kind_of_work_runs_short(self):
        """水卫是唯一会浇水的：种地再差也不能撤它，除非换上来的也会。"""
        here = [OLD[0], one("水卫", "", 耕作=20, 浇水=50)]
        self.assertEqual([("岩蹄", "啵丁")], picked(saved(here, {FARM: [NEW[0]]})))
        self.assertIn(("水卫", "水卫"), picked(saved(here, {FARM: [one("水卫", "第 1 只", 耕作=(60, "金", "种植先锋"), 浇水=50)]})))

    def test_big_ones_do_not_take_small_places(self):
        """孵蛋的窝只收小个的。"""
        care = saved([one("小猫", "", 照料=40)], {CARE: [one("大熊", "第 1 只", 照料=70), one("小猫", "第 2 只", 照料=60)]}, [[5, "孵化", True]])
        self.assertEqual([("小猫", "小猫")], picked(care))

    def test_idle_workshops_are_not_worth_a_change(self):
        state = saved([one("铁匠", "", 锻造=30)], {}, [[7, "锻造", False]])
        swaps, notes = choose(state, DATA, thin=(thin := {}))
        self.assertEqual(([], ["这会儿都停着，没比过"]), (swaps, [why for why, _ in thin.values()]))
        self.assertIn("锻造：这些建筑现在都没在做东西", "".join(notes))

    def test_the_most_important_work_goes_first(self):
        """会两样的那只只算一处；种地、砍树先挑。"""
        self.assertEqual(["耕作", "伐木", "照料", "浇水", "锻造"], [DATA.labors[k] for k in saved(OLD, {}, FIELD + [[7, "锻造", True], [8, "采集", True], [2, "采集", True]]).order(DATA)])
        both = one("椒椒", "第 1 只", 耕作=90, 伐木=90)
        here = [one("岩蹄", "", 耕作=20), one("粒粒", "", 耕作=88), one("大树", "", 伐木=20)]
        self.assertEqual([("岩蹄", "椒椒")], picked(saved(here, {FARM: [both], WOOD: [replace(both, id="别的名单上")]}, FIELD + [[2, "采集", True]])))

    def test_what_he_crossed_out_stays(self):
        state = saved(OLD, {FARM: NEW})
        first = choose(state, DATA)[0]
        rest = choose(state, DATA, skip=[first[0].id])[0]
        self.assertNotIn(first[0].out.id, [swap.out.id for swap in rest])
        self.assertEqual(1, len(rest))

    def test_asks_only_for_the_cards_that_matter(self):
        """还在看的时候：在岗的先看，再看想换上来的；用不着比的那几只不看。"""
        blank = lambda rows: [replace(row, talents=()) for row in rows]
        state = saved(blank(OLD), {FARM: blank(NEW)})
        asked = []
        for _ in range(20):
            choose(state, DATA, ask=(ask := []))
            if not ask:
                break
            labor, kibo = ask[0]
            asked.append((kibo.name, kibo.at(labor)[0]))
            for rows in (state.hub, state.lists[FARM]):
                rows[:] = [replace(row, talents=((labor, "种植先锋"),)) if row.key == kibo.key else row for row in rows]
        self.assertEqual([("岩蹄", 57), ("粒粒", 57), ("啵丁", 73), ("羊仔", 64)], asked)
        self.assertEqual(2, len(choose(state, DATA)[0]))

    def test_kept_on_disk_and_back(self):
        state = saved(OLD, {FARM: NEW}, held=[31], notes=["一句"])
        self.assertEqual(state, Saved.load(json.loads(json.dumps(asdict(state), ensure_ascii=False))))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "crew.json"
            self.assertIsNone(crew.load(path))
            for bad in ("{", "[]", "{}"):
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(crew.Broken):
                    crew.load(path)


def tile(number, *kinds, **more):
    return Tile(number, (.2, .3), kinds, more.pop("state", "工作中"), more.pop("locked", False), True, more.pop("species", None), more.pop("whole", True), number - 1)


class GatherTests(unittest.TestCase):
    def seen(self, tiles, used=2, cells=2, level=3):
        rows = tuple(tuple(Worker(30 + n, False, {5: 57}, "", (.7, .3), {5: "金"}) if n < cells else None for n in range(3)) for _ in range(1))
        return SimpleNamespace(crews=[read.Crew(used, 8, rows, "一", ())], lists=[tuple(tiles)], level=level)

    def test_how_many_of_each_are_needed(self):
        state = crew.gather(self.seen([tile(1, 2), tile(2, 7, state="空闲中"), tile(3, 5, locked=True, species=36), tile(4, 8, locked=True)]), DATA, "那时候", {31})
        self.assertEqual([[2, "采集", True], [7, "锻造", False], [5, "孵化", True], [8, "采集", True], [4, "播种", True], [4, "浇水", True], [4, "收获", True], [6, "拾取", True]], state.places)
        self.assertEqual(([36], [CARE], [31], 2), (state.held, state.frozen, state.kept, state.used))
        self.assertEqual([("岩蹄", ((5, 57, "金"),), IN_HUB), ("粒粒", ((5, 57, "金"),), IN_HUB)], [(row.name, row.labors, row.busy) for row in state.hub])

    def test_an_empty_place_is_said(self):
        self.assertIn("还空着 6 个位置", "".join(crew.gather(self.seen([tile(1, 2)]), DATA, "").notes))

    def test_what_was_not_seen_whole_is_not_guessed(self):
        for seen in (self.seen([tile(1, 2)], used=3), self.seen([]), self.seen([tile(1, 2), tile(2, 3, whole=False)]), self.seen([tile(1)]), self.seen([tile(1, 2, 3)])):
            with self.assertRaisesRegex(dispatch.Refused, "再看一遍"):
                crew.gather(seen, DATA, "")


# ---- 认画面 ----

def sheet_page(on=(), count=None):
    shot = Page("劳作管理")
    shot.image[238:910, 210:1700] = 252
    shot.text("筛选", 324, 274)
    shot.text(f"工种 {len(on) if count is None else count}/9", 540, 327, 60)
    for name in on:
        x, y = crew.ROWS[name]
        shot.image[round(y * 1080) - 22:round(y * 1080) + 22, (475 if x < .6 else 978):(950 if x < .6 else 1454)] = 77, 73, 72
    return shot


def tint(shot, x, y, colour, k=1.):
    """评分右边的小图标：一块白的，底下一条颜色。照真图量到的位置画。"""
    if colour:
        bgr = {"金": (80, 126, 135), "紫": (129, 99, 108), "蓝": (141, 127, 98)}[colour]
        shot.image[round(y - 11 * k):round(y + 12 * k), round(x + 54 * k):round(x + 84 * k)] = bgr
        shot.image[round(y - 6 * k):round(y + 5 * k), round(x + 66 * k):round(x + 75 * k)] = 235


class SheetTests(unittest.TestCase):
    def test_what_is_ticked(self):
        for on in ((), ("耕作",), ("照料", "燃火"), ("锻造",)):
            with self.subTest(on=on):
                self.assertEqual(frozenset(on), look(crew.read_sheet, sheet_page(on)).on)
                self.assertEqual(SHEET, look(crew.where, sheet_page(on)))
        self.assertIsNone(look(crew.read_sheet, sheet_page(("耕作",), count=2)), "数对不上就是没看准")
        self.assertIsNone(look(crew.read_sheet, crew_page()))
        self.assertEqual(LABOR, look(crew.where, crew_page()))

    def test_every_click_stays_in_its_own_place(self):
        for part, at in (("漏斗", crew.FUNNEL), ("取消筛选", crew.UNSIFT), ("确认", crew.SURE), ("关掉", crew.SHUT), ("奇波管理", read.INTO[LABOR]["at"]), *((SHEET, at) for at in crew.ROWS.values())):
            left, top, right, bottom = crew.ZONES[part]
            self.assertTrue(left <= at[0] <= right and top <= at[1] <= bottom, part)
        self.assertFalse(crew.ZONES["确认"][0] < .597, "「重置」在外面")


    def test_the_stroke_in_the_middle_is_often_read_as_a_one(self):
        """主人录像里六张有四张把「32/32」认成「32132」。"""
        for said, want in (("31/32", 31), ("…32132", 32), ("31132", 31), ("33132", None), ("3132", None), ("132132", None), ("32", None)):
            with self.subTest(said=said):
                self.assertEqual(want, look(crew.read_used, crew_page(used=said)))


class HandTests(unittest.TestCase):
    ROWS = [[(4, {3: 60}), (0, {2: 57, 3: 41}), (1, {3: 51, 4: 30})], [(5, {4: 40}), None, (3, {11: 20, 9: 33})]]

    def test_one_cell_reads_the_same_as_the_whole_page(self):
        """撤之前最后那一眼只看一格，拖到哪儿都要读得到。"""
        for slide in (0, 37):
            shot = crew_page(hand=self.ROWS, slide=slide)
            cells = look(crew.read_hand, shot)
            self.assertEqual(5 if not slide else len(cells), len(cells))
            for cell in cells:
                with self.subTest(slide=slide, cell=cell.labors):
                    again, = look(crew.read_hand, shot, only=cell.at)
                    self.assertEqual((cell.species, cell.labors), (again.species, again.labors))

    def test_the_button_is_looked_at_before_it_is_clicked(self):
        shot = crew_page(hand=self.ROWS)
        cell = look(crew.read_hand, shot)[0]
        self.assertFalse(crew.has_minus(shot.image, cell.at, shot.ocr, ICONS))
        x, y = round(1326.75), round(351.75)            # 照录像量的，不从代码里取
        shot.image[y - 17:y + 18, x - 17:x + 18] = 225, 245, 254
        shot.image[y - 2:y + 2, x - 8:x + 9] = 52, 46, 42
        self.assertTrue(crew.has_minus(shot.image, cell.at, shot.ocr, ICONS))

    def test_only_a_sifted_list_counts(self):
        rows = [[(4, {3: 60}), (0, {3: 57, 2: 41}, "－")]]
        self.assertIsNone(look(crew.read_names, crew_page(box=rows)))
        self.assertEqual([({3: 60}, ""), ({3: 57, 2: 41}, IN_HUB)], [(cell.labors, cell.busy) for cell in look(crew.read_names, crew_page(box=rows, name="奇波筛选中"))])


class TintTests(unittest.TestCase):
    def test_colours_on_both_sides(self):
        for colour in read.TINTS:
            with self.subTest(colour=colour):
                shot = Page("劳作管理")
                shot.image[:] = 75
                tint(shot, 300, 400, colour)
                tint(shot, 900, 400, colour, .8)
                view = read._fit(shot.image, shot.ocr, ICONS)
                self.assertEqual((colour, colour), (read._tint(view, 300, 400, 1.), read._tint(view, 900, 400, .8)))

    def test_a_grey_one_is_not_guessed(self):
        shot = Page()
        shot.image[:] = 90
        shot.image[394:405, 366:375] = 235
        self.assertIsNone(read._tint(read._fit(shot.image, shot.ocr, ICONS), 300, 400, 1.))


class CardTests(unittest.TestCase):
    def card(self, *lines):
        """一行一行的字：[(字, 横), …]。"""
        boxes = [SimpleNamespace(name=word, x=x, y=20 + 40 * n, width=60, height=24) for n, row in enumerate(lines) for word, x in row]
        return crew.read_card(np.zeros((1440, 2560, 3), np.uint8), lambda part: boxes[::-1], DATA)

    def test_reads_by_the_black_bars(self):
        found = self.card([("水卫", 100), ("Lv.61", 400)], [("89/100", 30)], [("工种·浇水", 40), ("58", 500)], [("浇水效率提升9%", 40)], [("浇水先锋", 80)], [("作物成熟所需时间-10%", 80)],
                          [("工种·耕作", 40), ("57", 500)], [("收获时额外获得种子概率提升11%", 40)], [("种植 先锋", 80)])
        self.assertEqual({WATER: (58, None), FARM: (57, "种植先锋")}, found)
        self.assertEqual({FARM: (68, None), WOOD: (60, "小胃口的好帮手")}, self.card([("工种·耕作68", 40)], [("采集效率提升20%", 40)], [("工种：伐木", 40), ("60", 500)], [("小胃口的好帮手", 80)]))
        self.assertEqual("熔炼天性", self.card([("工种·手工", 40), ("60", 500)], [("熔炼天性", 80)])[2][1])
        self.assertEqual({}, self.card([("劳作管理手册", 40)]))


# ---- 一只一只换 ----

class FakeHub:
    """只有数据的家园中枢。lazy：第几下撤、补游戏没理；stuck：不让撤的；refuse：怎么点都补不上的；slow：撤了以后数字不变，格子已经空了。"""
    shape = 1080, 1920, 3

    def __init__(self, here, box, lazy=(), stuck=(), refuse=(), page=HOME, slow=False):
        self.page, self.hub, self.box, self.lazy, self.stuck, self.refuse = page, list(here), list(box), set(lazy), set(stuck), set(refuse)
        self.room, self.on, self.sift, self.pressed, self.log, self.mouse, self.slow = len(here), set(), None, 0, [], None, slow

    def do(self, step):
        near = lambda at, to: abs(at[0] - to[0]) < .02 and abs(at[1] - to[1]) < .03
        if step.act == "按键":
            self.page = {("g", HOME): HUB, ("esc", HUB): HOME, ("esc", LABOR): HUB, ("esc", LIST): HUB}.get((step.key, self.page), self.page)
        elif step.act == "停着":
            self.mouse = step.at
        elif step.act == "让开":
            self.mouse = None
        elif step.act == "点":
            if self.page == HUB:
                self.page = LABOR
            elif self.page == LABOR and near(step.at, crew.FUNNEL):
                self.page = SHEET
            elif self.page == LABOR and near(step.at, crew.UNSIFT):
                self.sift = None
            elif self.page == SHEET and near(step.at, crew.SURE):
                self.page, (self.sift,) = LABOR, self.on
            elif self.page == SHEET:
                self.on ^= {next(name for name, at in crew.ROWS.items() if near(step.at, at))}
        elif step.act in (crew.OUT, crew.IN):
            self.pressed += 1
            if self.pressed in self.lazy:
                return
            if step.act == crew.OUT:
                spot = next(i for i, one in enumerate(self.hub) if near(step.at, self.minus(i)))
                if self.hub[spot].name not in self.stuck:
                    self.log.append(("撤", self.hub[spot].name))
                    self.box.append(replace(self.hub.pop(spot), busy=""))
            else:
                one = next(kibo for kibo, cell in zip(self.shown(), self.names()) if near(step.at, (cell.at[0], cell.at[1] + crew.FOOT)))
                if len(self.hub) < self.room and one.name not in self.refuse:
                    self.log.append(("补", one.name))
                    self.box.remove(one)
                    self.hub.append(replace(one, busy=IN_HUB))

    def where(self):
        return self.page

    def sheet(self):
        return crew.Sheet(frozenset(self.on)) if self.page == SHEET else None

    def used(self):
        return (self.room if self.slow else len(self.hub)) if self.page == LABOR else None

    @staticmethod
    def worker(one, at):
        return Worker(one.species, one.special, {k: score for k, score, _ in one.labors}, one.busy, at, {k: tint for k, _, tint in one.labors})

    def shown(self):
        labor = next(key for key, name in DATA.labors.items() if name == self.sift)
        return sorted((one for one in self.hub + self.box if one.at(labor)[0]), key=lambda one: (-one.at(labor)[0], one.name))[:20]           # 头一屏

    def names(self):
        return tuple(self.worker(one, (.05 + .075 * (n % 4), .17 + .135 * (n // 4))) for n, one in enumerate(self.shown())) if self.page == LABOR and self.sift else None

    @staticmethod
    def spot(i):
        return .71 + .073 * (i % 3), .35 + .13 * (i // 3)

    def minus(self, i):
        return self.spot(i)[0] + crew.HAND_MINUS[0] / 1920, self.spot(i)[1] + crew.HAND_MINUS[1] / 1080

    def hand(self, only=()):
        cells = tuple(self.worker(replace(one, busy=""), self.spot(i)) for i, one in enumerate(self.hub))
        return tuple(cell for cell in cells if not only or cell.at == only) if self.page == LABOR else None

    def card(self):
        if not self.mouse or not self.sift:
            return {}
        spots = [(kibo, cell.at[0], cell.at[1] + crew.FOOT) for kibo, cell in zip(self.shown(), self.names())] + [(kibo, *self.spot(i)) for i, kibo in enumerate(self.hub)]
        one = next((kibo for kibo, x, y in spots if abs(x - self.mouse[0]) < .02 and abs(y - self.mouse[1]) < .02), None)
        return {labor: (score, one.talent(labor)) for labor, score, _ in one.labors} if one else {}


EYES = dict(where=lambda game, *_: game.where(), read_sheet=lambda game, *_: game.sheet(), read_used=lambda game, *_: game.used(), read_names=lambda game, *_: game.names(),
            read_hand=lambda game, *_, only=(): game.hand(only), has_minus=lambda *_: True, read_card=lambda game, *_: game.card())


def play(walk, game, at=None):
    """把一步一步的都做完。at(做过几下撤和补)：半路上动点手脚。"""
    steps, acts = walk.steps(), []
    step = next(steps, None)
    while step is not None:
        acts.append(step.act)
        game.do(step)
        if at:
            at(game)
        try:
            step = steps.send((game, True))
        except StopIteration:
            step = None
        if len(acts) > 3000:
            raise AssertionError("停不下来")
    return acts


class Hub(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "crew_moves.json"
        self.enterContext(mock.patch.multiple(crew, **EYES))
        self.state = saved(OLD, {FARM: NEW})
        self.card = Offer(tuple(choose(self.state, DATA)[0]))

    def game(self, **more):
        return FakeHub(hub(*OLD), NEW, **more)

    def walk(self, card=None, **more):
        return Swaps(card or self.card, DATA, None, path=self.path, **more)


class SwapTests(Hub):
    def test_one_out_one_in(self):
        game, walk = self.game(), self.walk()
        play(walk, game)
        self.assertEqual([("撤", "岩蹄"), ("补", "啵丁"), ("撤", "粒粒"), ("补", "羊仔")], game.log)
        self.assertEqual(([DONE, DONE], "", False), ([row["state"] for row in walk.book.rows], walk.end, walk.stay))
        self.assertIn("已经换好 2 只", walk.text())
        self.assertIsNone(game.sift, "筛选取消掉，别留着")
        self.assertEqual(4, len(game.hub))

    def test_from_any_page(self):
        for page in (HUB, LIST, LABOR, SHEET):
            with self.subTest(page=page):
                game = self.game(page=page)
                game.on = {"燃火", "锻造"}                 # 上回他自己勾着的
                walk = self.walk()
                with mock.patch.object(game, "do", side_effect=lambda step, do=game.do: setattr(game, "page", LABOR) if game.page == SHEET and step.at == crew.SHUT else do(step)):
                    play(walk, game)
                self.assertEqual([DONE, DONE], [row["state"] for row in walk.book.rows], walk.text())

    def test_a_click_that_was_not_taken(self):
        """撤的那下没理：一只都没少，这只不换，接着下一只。补的那下没理：再点一次。"""
        game, walk = self.game(lazy={1}), self.walk()
        play(walk, game)
        self.assertEqual([KEPT, DONE], [row["state"] for row in walk.book.rows])
        self.assertIn("它还在", walk.text())
        game, walk = self.game(lazy={2}), self.walk()
        play(walk, game)
        self.assertEqual([DONE, DONE], [row["state"] for row in walk.book.rows])

    def test_a_slow_server_is_not_a_refusal(self):
        """格子已经空了、数字还是老的：撤下来了，只是还没回过来。停下，不再撤第二只。"""
        game, walk = self.game(slow=True), self.walk()
        play(walk, game)
        self.assertEqual(([("撤", "岩蹄")], [HOT, WAIT], True), (game.log, [row["state"] for row in walk.book.rows], walk.stay))
        self.assertIn("看不清撤成没有", walk.text())

    def test_busy_ones_cannot_be_taken_out(self):
        game, walk = self.game(stuck={"岩蹄"}), self.walk()
        play(walk, game)
        self.assertEqual(([("撤", "粒粒"), ("补", "羊仔")], 4), (game.log, len(game.hub)))
        self.assertIn("游戏不让撤", walk.text())

    def test_no_place_is_left_empty(self):
        """补不上，就把撤下来的那只放回去。"""
        game, walk = self.game(refuse={"啵丁"}), self.walk()
        play(walk, game)
        self.assertEqual([("撤", "岩蹄"), ("补", "岩蹄"), ("撤", "粒粒"), ("补", "羊仔")], game.log)
        self.assertEqual(([KEPT, DONE], 4), ([row["state"] for row in walk.book.rows], len(game.hub)))
        self.assertIn("已经把岩蹄放回去了", walk.text())

    def test_when_even_that_fails_it_says_so_and_stays(self):
        game, walk = self.game(refuse={"啵丁", "岩蹄"}), self.walk()
        play(walk, game)
        self.assertEqual((True, [HOT, WAIT], 3), (walk.stay, [row["state"] for row in walk.book.rows], len(game.hub)))
        for words in ("少一只", "岩蹄", "没换完"):
            self.assertIn(words, walk.text())
        self.assertIn("撤下了岩蹄", crew.story(self.path))

    def test_the_empty_place_is_still_said_next_time(self):
        """换好一只，第二只撤了就断：下次打开先说空着谁的位置，换回去那张也先叫他补上。看过、数对了就不说了。"""
        game, walk = self.game(), self.walk()
        steps = walk.steps()
        step = next(steps)
        while len(game.log) < 3:
            game.do(step)
            step = steps.send((game, True))
        for _ in range(6):
            game.do(step)
            step = steps.send((game, True))
        said = crew.hole(self.state, self.path)
        for words in ("粒粒", "少一只", "57 分", "补上"):
            self.assertIn(words, said)
        back = crew.undo(self.path, said)
        self.assertEqual(([("啵丁", "岩蹄")], (said,)), ([(swap.out.name, swap.into.name) for swap in back.moves], back.left))
        self.state.at = "2999-01-01 00:00:00"
        self.assertEqual("", crew.hole(self.state, self.path))
        self.state.used -= 1
        self.assertIn("粒粒", crew.hole(self.state, self.path))
        self.assertEqual("", crew.hole(self.state, self.path.with_name("没有")))

    def test_nothing_is_taken_out_when_the_new_one_is_gone(self):
        game, walk = self.game(), self.walk()
        game.box = game.box[1:]
        play(walk, game)
        self.assertEqual(([("撤", "粒粒"), ("补", "羊仔")], [KEPT, DONE]), (game.log, [row["state"] for row in walk.book.rows]))
        self.assertIn("没找到啵丁", walk.text())

    def test_another_count_means_another_home(self):
        game, walk = self.game(), self.walk()
        game.hub.pop()
        play(walk, game)
        self.assertEqual([], game.log)
        self.assertIn("重新看一遍", walk.text())
        self.assertFalse(self.path.exists(), "一下都没点的，不冲掉上一回的账")

    def test_taking_back_the_nod(self):
        game = self.game()
        walk = self.walk(may=lambda: not game.log)
        play(walk, game)
        self.assertEqual([("撤", "岩蹄"), ("补", "啵丁")], game.log, "撤了的先补好，下一只不再动")
        self.assertIn("收回", walk.text())

    def test_the_account_is_on_disk_before_the_click(self):
        game, walk, told = self.game(), self.walk(), []
        play(walk, game, at=lambda game: told.append(crew.story(self.path)) if game.pressed == 1 and not told else None)
        self.assertIn("撤下岩蹄", told[0])
        with mock.patch.object(dispatch.Book, "_save", side_effect=OSError):
            game, walk = self.game(), self.walk()
            play(walk, game)
        self.assertEqual([], game.log)
        self.assertIn("记不下", walk.text())

    def test_putting_it_all_back(self):
        game = self.game()
        play(self.walk(), game)
        back = crew.undo(self.path)
        self.assertEqual([("羊仔", "粒粒"), ("啵丁", "岩蹄")], [(swap.out.name, swap.into.name) for swap in back.moves])
        game.log.clear()
        walk = self.walk(back)
        play(walk, game)
        self.assertEqual({"岩蹄", "粒粒", "小猫", "水卫"}, {one.name for one in game.hub}, walk.text())
        self.assertIsNone(crew.undo(self.path.with_name("没有")))

    def test_what_was_seen_follows(self):
        """换好的写回看过的那一份，不再劝他换一遍。"""
        walk = self.walk()
        play(walk, self.game())
        rows = json.loads(json.dumps(walk.book.rows))
        self.assertEqual([], choose(crew.moved(self.state, rows), DATA)[0])

    def test_two_doors_only(self):
        """会改家园的两下，各只有一个地方说得出。"""
        tree, used = ast.parse(Path(crew.__file__).read_text(encoding="utf-8")), {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for name in (n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in ("OUT", "IN")):
                    used.setdefault(name, []).append(node.name)
        self.assertEqual({"OUT": ["_out"], "IN": ["_in"]}, used)


class LookTests(Hub):
    def test_fills_in_the_list_and_the_cards(self):
        blank = [replace(row, talents=()) for row in OLD]
        state = saved(blank, {})
        game = FakeHub(hub(*OLD), NEW)
        walk = crew.Look(state, DATA, None, None)
        acts = play(walk, game)
        self.assertEqual("", walk.end)
        self.assertEqual({FARM, WATER}, set(state.lists))
        self.assertEqual([("岩蹄", "啵丁"), ("粒粒", "羊仔")], sorted(picked(state)))
        self.assertFalse({crew.OUT, crew.IN} & set(acts), "看的时候什么都不换")
        self.assertEqual([], game.log)
        self.assertLessEqual(acts.count("停着"), 6, "用不着比的不看")

    def test_the_worst_are_far_down_the_list(self):
        """在岗的分低，排在名单头一屏外面：去右边手册里看它的卡。"""
        poor = [one("岩蹄", "", 耕作=(30, "金", "小胃口的好帮手"))]
        state = saved([replace(row, talents=()) for row in poor], {}, FIELD[:1])
        game = FakeHub(hub(*poor), [one("椒椒", f"第 {n} 只", 耕作=score) for n, score in enumerate(range(40, 59), 1)] + [one("羊仔", "第 30 只", 耕作=(60, "蓝", "种植先锋"))])
        walk = crew.Look(state, DATA, None, None)
        play(walk, game)
        self.assertEqual("小胃口的好帮手", state.hub[0].talent(FARM))
        self.assertEqual([("岩蹄", "羊仔")], picked(state))
        with mock.patch.object(crew, "read_hand", lambda *_, **__: ()):
            state = saved([replace(row, talents=()) for row in poor], {}, FIELD[:1])
            play(crew.Look(state, DATA, None, None), game)
        self.assertEqual([], picked(state))
        self.assertIn("岩蹄的天赋没看到", "".join(choose(state, DATA)[1]))

    def test_twins_with_different_talents_are_not_told_apart(self):
        """种类、分、颜色都一样，天赋不一样：点的时候分不出是哪一只，就都不用。"""
        fits, not_ = one("羊仔", "第 1 只", 耕作=(73, "金", "种植先锋")), one("羊仔", "第 2 只", 耕作=(73, "金", "小胃口的好帮手"))
        for box, want in (([fits, not_], []), ([not_, fits], []), ([fits, replace(fits, id="第 2 只")], [("岩蹄", "羊仔")])):
            with self.subTest(want=want):
                state = saved([replace(row, talents=()) for row in OLD[:1]], {}, FIELD[:1])
                play(crew.Look(state, DATA, None, None), FakeHub(hub(*OLD[:1]), box))
                self.assertEqual(want, picked(state))

    def test_one_that_will_not_show_does_not_stop_the_rest(self):
        state = saved([replace(row, talents=()) for row in OLD], {})
        game = FakeHub(hub(*OLD), NEW)
        real = game.names
        game.names = lambda: None if game.sift == "浇水" else real()
        walk = crew.Look(state, DATA, None, None)
        play(walk, game)
        self.assertEqual({FARM}, set(state.lists))
        self.assertIn("浇水", "".join(state.notes))


class ErrandTests(Hub):
    """两件作业：手接在假中枢上。"""

    def setUp(self):
        super().setUp()
        self.went, self.nod = [], True
        self.file = self.path.with_name("crew.json")
        self.file.write_text(json.dumps(asdict(self.state), ensure_ascii=False), encoding="utf-8")
        for patch in (mock.patch.object(work, "go", lambda hands, need: self.went.append(need)), mock.patch.object(work, "CREW_FILE", self.file), mock.patch.object(crew, "MOVES", self.path),
                      mock.patch.object(read, "load_icons", lambda: None), mock.patch.object(work, "_home_data", lambda: DATA), mock.patch.object(work, "HOME_FILE", self.path.parent / "home" / "now.json"),
                      mock.patch.object(dispatch.account, "at", lambda: SimpleNamespace(tag="一号")), mock.patch("src.kibo.consent.given", lambda *what: self.nod and what == dispatch.FIRST)):
            self.enterContext(patch)

    def hands(self, game):
        class Hands(FakeHands):
            fresh = True

            def picture(self):
                return game

            def key(self, name, hold=.05):
                game.do(dispatch.Step("按键", key=name))

            def spot(self, x, y, what=""):
                kind = "点"
                if game.page == LABOR and x > .6 and y < .9:
                    kind = crew.OUT
                elif game.page == LABOR and y < .9:
                    kind = crew.IN
                game.do(dispatch.Step(kind, at=(x, y)))

            def hover(self, x, y):
                game.do(dispatch.Step("停着", at=(x, y)))

            def aside(self):
                game.do(dispatch.Step("让开"))

            def pull(self, start, end, what=""):
                pass
        return Hands(picture=game)

    def test_swaps_and_remembers(self):
        game = self.game()
        report = work.begin("home_swap", self.hands(game), {"ticket": dispatch.agree(self.card)})
        self.assertTrue(report.ok, report.text)
        self.assertEqual((["home", "world"], 4), (self.went, len(game.log)))
        self.assertEqual([], choose(crew.load(self.file), DATA)[0])

    def warehouse(self, *rows):
        """仓库里几只：(种类, 在做什么, 标没标别动)，照格子排。"""
        from src.kibo.petbox import store
        path = self.path.parent / "petbox" / store.PATH.name
        path.parent.mkdir(exist_ok=True)
        with closing(store.Store(path)) as book:
            book.take({1: [store.Sight(1, slot, {"species": (SPECIES[name], .95)}) for slot, (name, *_) in enumerate(rows, 1)]})
            book.lend("duty", {(1, slot): (duty, .95) for slot, (_, duty, _) in enumerate(rows, 1)}, time.time() - 60)
            for pet, (*_, pin) in zip(book.pets(), rows):
                if pin:
                    book.pin(pet.id)
        return path

    def test_the_new_ones_are_no_longer_idle(self):
        """翻过小屋、记着啵丁闲着，换进家园以后不能还当它闲着：放生靠这个挡。再读一遍仓库，也不许照旧的那份又记回去。"""
        from src.kibo.petbox import rules, store
        path = self.warehouse(("啵丁", "idle", False), ("大树", "idle", False), ("岩蹄", "home", False))
        work.keep(work.HOME_FILE, {"at": work.stamp(), "home": {"seats": [[1, 1, SPECIES["啵丁"], ""], [1, 2, SPECIES["大树"], ""], [1, 3, SPECIES["岩蹄"], IN_HUB]]}, "missing": []})
        work._duties()
        self.assertTrue(work.begin("home_swap", self.hands(self.game()), {"ticket": dispatch.agree(self.card)}).ok)
        work._duties()
        with closing(store.Store(path)) as book:
            pets = book.pets()
            self.assertEqual([None, "idle", "home"], [pet.known("duty") for pet in pets])
            self.assertEqual([True, False], ["在做什么" in "".join(rules.unclear(pet, {}, book.facts, time.time())) for pet in pets[:2]], "没看清在做什么的，进不了放生的单子")

    def test_marked_after_the_look(self):
        self.warehouse(("岩蹄", "home", True))
        game = self.game()
        self.assertIn("给岩蹄标了「别动」", work.begin("home_swap", self.hands(game), {"ticket": dispatch.agree(self.card)}).text)
        self.assertEqual([], game.log)

    def test_nothing_without_a_nod(self):
        game, ticket = self.game(), dispatch.agree(self.card)
        self.nod = False
        self.assertIn("点头", work.begin("home_swap", self.hands(game), {"ticket": ticket}).text)
        self.nod = True
        self.assertIn("没有给你点过头", work.begin("home_swap", self.hands(game), {"ticket": "随便写的"}).text)
        self.assertEqual(([], []), (self.went, game.log))

    def test_looks_and_keeps(self):
        self.file.unlink()
        state = saved([replace(row, talents=()) for row in OLD], {})
        game = FakeHub(hub(*OLD), NEW)
        with mock.patch.object(work, "_walk_home", lambda *_, **__: None), mock.patch.object(crew, "gather", lambda *_: state):
            report = work.begin("home_crew", self.hands(game), {})
        self.assertTrue(report.ok, report.text)
        self.assertIn("有 2 只值得换", report.text)
        self.assertEqual(2, len(choose(crew.load(self.file), DATA)[0]))
        with mock.patch.object(work, "_walk_home", lambda *_, **__: None), mock.patch.object(crew, "gather", side_effect=dispatch.Refused("没看全。")):
            self.assertFalse(work.begin("home_crew", self.hands(game), {}).ok)
        self.assertTrue(crew.load(self.file), "没看成，上次的还在")


if __name__ == "__main__":
    unittest.main()
