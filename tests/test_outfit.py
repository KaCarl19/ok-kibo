"""开跑前换编队、跑完换回去（docs/spec/outfit.md）。假的编队页照 12-29 实机的样子：点一下当场就换，点带着的那只会卸下来，奇波跟着角色走。"""
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import outfit
from src.kibo.channel import work
from src.kibo.outfit import HERO, KIBO, Astray, Wardrobe, alike, bare, choose, is_nebula

FACES = {}                      # 谁 → 小气泡里那张脸
IDS = {"源千代": 101001, "姬瑟贝露": 112001, "兰香子": 103001, "寒悠悠": 101003, "米砂": 107002, "芃芃": 101007}
FAR = {101003, 107002, 101007}


class Game:
    """假的游戏：编队三位、角色一页、三间小屋，每间三十格。既是手，也是画面。"""

    def __init__(self, team, bench=(), houses=None, pets=None, squad="队伍1"):
        self.t, self.page, self.squad_name = 0., "", squad
        self.roster = {name: level for name, level in (*team, *bench)}
        self.team = [name for name, _ in team]
        self.houses = houses or {f"{n}号小屋": [] for n in (1, 2, 3)}       # 每一间：[名字, 等级, 在干活] 一格一格
        self.pets = dict(pets or {})                                        # 谁带着哪一只：(哪间, 第几格)
        self.slot, self.kind, self.names, self.filter, self.wanted, self.turn = 0, "", False, None, [], 0
        self.did, self.miss, self.deaf, self.broken = [], 0, 0, None
        self.shaky, self.dead = 0, set()                                    # 头几回点之前画面换了；点了没反应的是哪几样
        self.folds, self.unreadable = False, set()                          # 筛选完收起来了；哪几只的名字一个字都认不出来
        self.numbered, self.astray = True, 0                                # 右上角几号位读不读得出来；头几下点奇波点到隔壁那位的
        self.elsewhere = {}                                                 # 别的小队里谁也带着它：(小屋, 第几只) → 谁
        self.blurs = []                                                     # 小队名头几眼认成了什么
        self.dim, self.called = set(), {}                                   # 哪几间的号码读不出来；哪几间改了名
        self.hidden, self.veiled = set(), set()                             # 哪几位的名字、哪几位的奇波名牌被挡住了

    # ---- 手 ----
    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds

    def picture(self):
        self.t += .05
        return self

    def boxes(self, part):
        return ()

    def aside(self):
        pass

    def key(self, name, hold=.05):
        assert name == "esc", name
        self.did.append("esc")
        self.page = {"奇波摊开": KIBO, "角色摊开": HERO, KIBO: "总览", HERO: "总览", "总览": "", "筛选": KIBO}[self.page]

    def pull(self, start, end, what=""):
        self.did.append("往下翻")

    def spot(self, x, y, what="", still=None):
        x, y = x * 1920, y * 1080
        if still is not None and (not still(self) or self.shaky):           # 点之前最后那一眼，画面换了：没点
            self.shaky = max(0, self.shaky - 1)
            return False
        self.did.append(what)
        if self.broken and self.broken in what:
            raise work.Halted("已经停下了。")
        near = lambda at: abs(at[0] - x) < 2 and abs(at[1] - y) < 2
        if what in self.dead:
            return
        if self.page == "总览":
            self.kind, slot = min(((kind, k) for kind in (HERO, KIBO) for k in range(3)), key=lambda at: abs(outfit.STAND[at[0]][at[1]][0] - x))
            if self.miss:                                   # 点空了
                self.miss -= 1
                return
            self.slot = slot
            if self.kind == KIBO and self.astray:
                self.astray, self.slot = self.astray - 1, (slot + 1) % 3
            self.page, self.filter = self.kind, None
            self.turn = list(self.houses).index(self.pets[self.team[slot]][0]) if self.kind == KIBO and self.team[slot] in self.pets else 0
        elif self.page in (KIBO, HERO):
            if near(outfit.SPREAD[self.page]):
                self.page += "摊开"
            elif near(outfit.SIFT):
                self.page = "筛选"
        elif self.page == "筛选":
            if near(outfit.RESET):
                self.wanted = []
            elif near(outfit.SURE):
                self.filter, self.page, self.turn = tuple(self.wanted) or None, "奇波" if self.folds else "奇波摊开", 0
            elif not near(outfit.ALL):
                self.wanted.append(what)
        elif near(outfit.NAMES[self.kind]):
            if self.deaf:
                self.deaf -= 1
                return
            self.names = not self.names
        elif self.kind == KIBO and near(outfit.SIFT):
            self.page = "筛选"
        elif self.kind == KIBO and near(outfit.NEXT):
            self.turn = min(self.turn + 1, self.pages() - 1)
        elif self.kind == KIBO and near(outfit.PREVIOUS):
            self.turn = max(self.turn - 1, 0)
        else:
            xs, ys = (outfit.XS, outfit.YS) if self.kind == KIBO else (outfit.HXS, outfit.HYS)
            column = min(range(10), key=lambda k: abs(xs[k] - x))
            row = min(range(3), key=lambda k: abs(ys[k] - 40 - y))
            self.chosen(row * 10 + column)

    # ---- 游戏里的事 ----
    def pages(self):
        return max(1, -(-len(self.seen()) // 30)) if self.filter else len(self.houses)

    def seen(self):
        """筛过的：所有小屋里是星云伊欧的，等级高的在前。"""
        rows = [(house, k) for house, cells in self.houses.items() for k in range(len(cells)) if "伊欧" in cells[k][0]]
        return sorted(rows, key=lambda at: -self.houses[at[0]][at[1]][1])

    def shown(self):
        if self.filter:
            return self.seen()[30 * self.turn:30 * self.turn + 30]
        house = list(self.houses)[self.turn]
        return [(house, k) for k in range(len(self.houses[house]))]

    def bench(self):
        mine = self.team[self.slot]
        return [mine, *sorted((name for name in self.roster if name != mine), key=lambda name: -self.roster[name])]

    def chosen(self, index):
        me = self.team[self.slot]
        if self.kind == HERO:
            name = self.bench()[index]
            if name in self.team:                           # 队里的：两个人换位子
                other = self.team.index(name)
                self.team[other] = me
            self.team[self.slot] = name
            return
        at = self.shown()[index]
        if self.pets.get(me) == at:                         # 正带着的，点一下就卸下来
            del self.pets[me]
            return
        for name in [name for name, one in self.pets.items() if one == at]:
            del self.pets[name]
        self.pets[me] = at

    def worn(self, name):
        house, k = self.pets[name]
        return self.houses[house][k]

    # ---- 画面 ----
    def cells(self, kind, rows=(0, 1, 2)):
        return {spot: cell for spot, cell in self.all(kind).items() if spot[0] in rows}

    def all(self, kind):
        out = {}
        if kind == HERO:
            for k, name in enumerate(self.bench()):
                out[divmod(k, 10)] = dict(name=name if self.names else "", level=None if self.names else self.roster[name], busy=False, used=False, lit=k == 0)
            return out
        for k, at in enumerate(self.shown()):
            name, level, busy = self.houses[at[0]][at[1]]
            wearer = next((who for who, one in self.pets.items() if one == at), None)
            also = self.elsewhere.get(at)           # 别的小队里谁也带着它：气泡上画着那一位
            out[divmod(k, 10)] = dict(face=FACES.setdefault(wearer or also, np.random.default_rng(len(FACES)).integers(0, 255, (28, 30, 3), np.uint8)).copy() if wearer or also else None, **dict(name=(name if name not in self.unreadable else "") if self.names else "", level=None if self.names else level, busy=busy,
                                      used=bool(wearer or also), lit=wearer == self.team[self.slot]))
        return out

    def members(self):
        rows = []
        for k, name in enumerate(self.team):
            pet = self.worn(name) if name in self.pets and k not in self.veiled else None
            rows.append({"hero": k not in self.hidden and {"id": str(IDS[name]), "name": name, "level": self.roster[name]},
                         "kibo": pet and {"name": bare(pet[0]), "prefix": pet[0].removesuffix(bare(pet[0])), "level": pet[1]}})
        return {"members": rows}

    def words(self, zone):
        if self.page == "总览":
            k = next(k for k in range(3) if zone[0] <= outfit.STAND[HERO][k][0] < zone[2])
            name = self.team[k]
            return ([] if k in self.hidden else [(f"Lv.{self.roster[name]}{name}", outfit.STAND[HERO][k][0], 300., 80.)]) + (
                [(self.worn(name)[0], outfit.STAND[KIBO][k][0], 250., 60.)] if name in self.pets and k not in self.veiled else [])
        if self.page == "筛选":
            return [("雷属性", 700, 500, 40), ("暗属性", 1000, 500, 40)]
        mine = self.team[self.slot]                 # 选奇波那一页上写着她是谁、带着谁
        return [(f"Lv.90{mine}", 900, 100, 40)] + ([(f"Lv.50{self.worn(mine)[0]}", 1100, 90, 40)] if mine in self.pets else [])

    def text(self, zone):
        if zone == outfit.PLACE:
            return str(self.slot + 1) * self.numbered
        if zone == outfit.SQUAD:
            return self.squad_name if not self.blurs else self.blurs.pop(0)
        if zone == outfit.QUICK:
            return "快速编队" if self.page == "总览" else ""
        if self.filter:
            return ""
        return f"{self.turn + 1:02d}" * (self.turn not in self.dim) if zone == outfit.INDEX else self.called.get(self.turn) or list(self.houses)[self.turn] if zone == outfit.CAPTION else ""


class Several(Game):
    """编了好几队的：右上角点开是四行，点一行就摆出来看，点了「启用编队」才真用它。没编的那一行三个位子都空着。"""

    def __init__(self, rows, used=0, **more):
        rows += [(f"第{'一二三四'[k]}小队", []) for k in range(len(rows), 4)]
        self.rows, self.used, self.shown_row, self.listed, self.jammed = rows, used, used, False, False
        super().__init__([(name, more["levels"][name]) for name in rows[used][1]], **{key: value for key, value in more.items() if key != "levels"}, squad=rows[used][0])
        self.roster = dict(more["levels"])
        self.show(used)

    def show(self, row):
        self.shown_row, (self.squad_name, self.team) = row, self.rows[row]

    def members(self):
        return super().members() if self.team else {"members": [{"hero": None, "kibo": None}] * 3}

    def words(self, zone):
        return super().words(zone) if self.team else []

    def text(self, zone):
        if zone == outfit.LISTED:
            return "预设编队" * self.listed
        if zone == outfit.UNUSED:
            return "当前队伍预设尚未启用，您要直接退出吗?" * (self.page == "问一句")
        if zone in outfit.EMPTY:
            return f"No.{outfit.EMPTY.index(zone) + 1}" * (outfit.EMPTY.index(zone) >= len(self.team))
        if zone == outfit.ENABLE:
            return "启用编队" * (self.page == "总览" and self.used != self.shown_row)
        if zone == outfit.QUICK and self.used != self.shown_row:
            return ""
        return super().text(zone)

    def key(self, name, hold=.05):
        if self.page == "总览" and self.used != self.shown_row:              # 摆着的不是在用的那一队：游戏先问一句
            self.did.append("esc")
            self.page = "问一句"
            return
        super().key(name, hold)
        if not self.page:
            self.show(self.used)

    def spot(self, x, y, what="", still=None):
        if self.page == "问一句":
            assert what == "确认" and still(self), what
            self.did.append(what)
            self.page = ""
            self.show(self.used)
            return
        if self.page != "总览" or not (self.listed or what in ("预设编队", "启用编队")):
            return super().spot(x, y, what, still)
        if still is not None and not still(self):
            return False
        self.did.append(what)
        if self.broken and self.broken in what:
            raise work.Halted("已经停下了。")
        if what == "启用编队":
            self.used = self.used if self.jammed else self.shown_row
        elif not self.listed:
            self.listed = True
        elif y * 1080 in map(float, outfit.ROWS) or round(y * 1080) in outfit.ROWS:
            row = outfit.ROWS.index(round(y * 1080))
            self.listed = row == self.shown_row                             # 点的就是正摆着的，不自己收
            self.show(row)
        else:
            self.listed = False


class Bench(unittest.TestCase):
    def setUp(self):
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "outfit.json"

        def go(game, need):
            self.assertEqual("team", need)
            game.page = game.page or "总览"
        for thing, name, fake in ((outfit.read, "_open", lambda game: game), (outfit.read, "_words", lambda game, ocr, zone, scale=2: game.words(zone)),
                                  (outfit.read, "_text", lambda game, ocr, zone, scale=2: game.text(zone)), (outfit.read, "read_team", lambda game, ocr, know: game.members()),
                                  (outfit.read, "_hero", lambda know, name: IDS.get(name)), (outfit, "page", lambda game, ocr: game.page),
                                  (outfit, "cells", lambda game, ocr, kind=KIBO, rows=(0, 1, 2): game.cells(kind, rows)), (work, "go", go)):
            self.enterContext(patch.object(thing, name, fake))
        self.said = []

    def game(self, **more):
        """源千代带夜猫鸮、姬瑟贝露带黑白无安、兰香子带小浮蝶；仓库里有一只闲着的 66 级星彩星云伊欧、一只在家园干活的 70 级。"""
        houses = {"1号小屋": [["夜猫鸮", 55, False], ["小浮蝶", 20, False], ["小浮蝶", 31, False]],
                  "2号小屋": [["黑白无安", 62, False], ["异色星云伊欧", 70, True]],
                  "3号小屋": [["苗鸡", 3, False], ["星彩星云伊欧", 66, False], ["星云伊欧", 12, False]]}
        pets = {"源千代": ("1号小屋", 0), "姬瑟贝露": ("2号小屋", 0), "兰香子": ("1号小屋", 2)}
        return Game(**{"team": [("源千代", 70), ("姬瑟贝露", 60), ("兰香子", 58)], "houses": houses, "pets": pets, **more})

    def robe(self, game, **more):
        return Wardrobe(game, NS(data=NS(part=lambda kind: {})), say=self.said.append, path=self.file, **more)

    def dress(self, game, far=FAR, **more):
        return self.robe(game).dress({}, None, far, **more)


class NamesTests(unittest.TestCase):
    def test_prefixes_do_not_matter(self):
        self.assertTrue(all(map(is_nebula, ("星云伊欧", "星彩星云伊欧", "闪光异色星云伊欧"))))
        self.assertFalse(any(map(is_nebula, ("伊欧", "", None, "夜猫鸮"))))
        self.assertEqual("夜猫鸮", bare("异色夜猫鸮"))

    def test_one_letter_misread_is_still_her(self):
        self.assertTrue(alike("源千代", "源干代"))
        self.assertFalse(alike("米砂", "米蒂"))              # 两个字的差一个就是别人
        self.assertFalse(alike("源千代", "源千代二"))
        self.assertFalse(alike(None, None))


class ChooseTests(unittest.TestCase):
    """谁上：远程优先，练度差太多的不换。"""

    def who(self, name, level, kibo=None):
        return {"id": IDS[name], "name": name, "level": level, "kibo": kibo and {"name": kibo, "level": 60}}

    def pick(self, team, others=()):
        best, outside = choose(team, others, FAR, lambda one: one["level"] or 0)
        return best and best["name"], outside

    def test_a_ranged_hero_of_the_same_strength_comes_in(self):
        team = [self.who("源千代", 70), self.who("姬瑟贝露", 60), self.who("兰香子", 58)]
        self.assertEqual(("寒悠悠", True), self.pick(team, [self.who("寒悠悠", 66), self.who("米砂", 62)]))
        self.assertEqual(("源千代", False), self.pick(team, [self.who("寒悠悠", 40)]))         # 差太多：打不动，不换
        self.assertEqual(("源千代", False), self.pick(team))

    def test_the_team_first_when_even(self):
        team = [self.who("源千代", 70), self.who("寒悠悠", 66), None]
        self.assertEqual(("寒悠悠", False), self.pick(team, [self.who("米砂", 66)]))

    def test_whoever_already_has_the_nebula_stays(self):
        team = [self.who("源千代", 70), self.who("姬瑟贝露", 62, "星彩星云伊欧"), None]
        self.assertEqual(("姬瑟贝露", False), self.pick(team))                                 # 都是近战、差不多：不折腾
        self.assertEqual(("寒悠悠", True), self.pick(team, [self.who("寒悠悠", 66)]))          # 有远程的还是换
        self.assertEqual(("源千代", False), self.pick([self.who("源千代", 70), self.who("姬瑟贝露", 30, "星云伊欧"), None]))

    def test_nobody_readable(self):
        self.assertEqual((None, False), self.pick([None, None, None], [self.who("寒悠悠", 66)]))
        self.assertEqual((None, False), self.pick([self.who("源千代", None), None, None]))


class SquadTests(Bench):
    """编好的几队里挑一队（2026-12-29）：主人定的，头一版只在玩家自己编好的几队里挑。"""
    LEVELS = {"源千代": 70, "姬瑟贝露": 60, "兰香子": 58, "寒悠悠": 68, "米砂": 66, "芃芃": 64}

    def several(self, *rows, **more):
        houses = {"1号小屋": [["夜猫鸮", 55, False], ["小浮蝶", 20, False]], "3号小屋": [["星彩星云伊欧", 66, False]]}
        return Several([*rows], levels=self.LEVELS, houses=houses, pets={"源千代": ("1号小屋", 0)}, **more)

    def test_which_one(self):
        who = lambda name, level, kibo=None: {"id": IDS[name], "name": name, "level": level, "kibo": kibo and {"name": kibo, "level": 60}}
        mark = lambda one: one["level"] or 0
        close = [who("源千代", 70), who("姬瑟贝露", 60), who("兰香子", 58)]
        far = [who("寒悠悠", 68), who("米砂", 66), who("芃芃", 64)]
        weak = [who("寒悠悠", 30), who("米砂", 30), who("芃芃", 30)]
        pick = lambda *squads, others=(): outfit.best_squad(squads, others, FAR, mark)
        self.assertEqual(1, pick(close, far), "现成的远程队")
        self.assertEqual(0, pick(far, close))
        self.assertEqual(0, pick(close, weak), "练度差太多的不换")
        self.assertEqual(2, pick(weak, close, far))
        self.assertEqual(0, pick(close, [far[0], None, far[2]]), "没编满的、有一位认不出来的不用")
        self.assertEqual(0, pick([close[0], None, close[2]], far), "现在这一队没看清，不换")
        self.assertEqual(1, pick(close, far, others=[who("寒悠悠", 68)]), "从外面换人进来也行的，先用现成的那一队")
        self.assertEqual(0, pick(close, [who("源千代", 70), who("姬瑟贝露", 61), who("兰香子", 58)]), "差不多的不折腾")

    def test_the_stronger_one_is_used_and_given_back(self):
        game = self.several(("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("空的", []), ("打群落", ["寒悠悠", "米砂", "芃芃"]))
        got = self.dress(game, squads=True)
        self.assertEqual((2, "打群落"), (game.used, game.squad_name))
        self.assertEqual(["换用「打群落」这一队", "「寒悠悠」带上星云伊欧，原来没带奇波"], got["changed"])
        self.assertEqual((1, "寒悠悠"), (got["slot"], got["team"][0]["name"]))
        self.assertEqual({"row": 0, "squad": "平时的", "to": 2}, json.loads(self.file.read_text("utf-8"))["home"])
        self.assertIn("用的是「平时的」，「打群落」里寒悠悠", self.robe(game).owed()[0])
        self.assertEqual("编队已经换回开跑前的样子", self.robe(game).undress())
        self.assertEqual((0, "平时的", {"源千代": ("1号小屋", 0)}), (game.used, game.squad_name, game.pets))
        self.assertFalse(self.file.exists())

    def test_looking_changes_nothing(self):
        rows = ("平时的", ["寒悠悠", "米砂", "芃芃"]), ("别的", ["源千代", "姬瑟贝露", "兰香子"])
        for used in (0, 1):
            game = self.several(*rows, used=used)
            robe = self.robe(game)
            robe._open()
            found = robe._squads(rows[used][0])
            self.assertEqual([rows[used][0], rows[1 - used][0], "第三小队", "第四小队"], [name for _, name, _ in found])
            self.assertEqual([None, None], [team for *_, team in found[2:]], "空着的两队不算")
            self.assertEqual((used, used, False), (game.used, game.shown_row, game.listed))
            self.assertNotIn("启用编队", game.did)
        self.assertEqual([], self.dress(self.several(*rows, used=0), far=FAR, squads=False)["changed"][1:])

    def test_stopped_while_another_one_is_shown(self):
        """看别的队看到一半停下来：退出去要把游戏问的那一句点掉，不然编队页一直关不上，后面什么都做不了。"""
        game = self.several(("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"]))
        robe = self.robe(game)
        robe._open()
        robe._show_squad(1)
        robe.leave()
        self.assertEqual(("", 0, "平时的"), (game.page, game.used, game.squad_name))

    def test_a_hidden_name_is_looked_up(self):
        """名牌叫大只的奇波挡住了的，点进她那一页看清。有空位子的不看了；名单里没有的那位（主角、新出的）当她不能打，这一队照样算。"""
        rows = ("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"]), ("两个人", ["寒悠悠", "米砂"])
        game = self.several(*rows)
        game.hidden = {1}
        robe = self.robe(game)
        robe._open()
        robe.now = robe.team()
        found = {name: team and [one["name"] for one in team] for _, name, team in robe._squads("平时的")}
        self.assertEqual({"平时的": rows[0][1], "打群落": rows[1][1], "两个人": None, "第四小队": None}, found)
        with patch.object(outfit.read, "_hero", lambda know, name: None if name == "米砂" else IDS.get(name)):
            game = self.several(*rows)
            game.hidden = {1}
            game.show(1)
            robe = self.robe(game)
            robe._open()
            self.assertEqual(["寒悠悠", "", "芃芃"], [one["name"] for one in robe._everyone()])
        self.assertEqual(1, outfit.best_squad([[dict(id=IDS[n], name=n, level=70, kibo=None) for n in rows[0][1]],
                                               [dict(id=IDS["寒悠悠"], name="寒悠悠", level=70, kibo=None), dict(id=0, name="", level=None, kibo=None),
                                                dict(id=IDS["芃芃"], name="芃芃", level=99, kibo=None)]], [], FAR, lambda one: one["level"] or 0))

    def test_two_with_one_name(self):
        """两队同名的，跑完说不清换回哪一队：不换小队，照现在这一队来。"""
        game = self.several(("队伍", ["源千代", "姬瑟贝露", "兰香子"]), ("队伍", ["寒悠悠", "米砂", "芃芃"]))
        self.dress(game, squads=True)
        self.assertEqual(0, game.used)
        self.assertNotIn("启用编队", game.did)

    def test_the_note_comes_first(self):
        """点「启用编队」以前先记账；点了没反应的、半路断了的，下一回照账换回去。"""
        rows = ("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"])
        game = self.several(*rows)
        game.jammed = True
        self.assertRaises(Astray, self.dress, game, squads=True)
        self.assertEqual("平时的", json.loads(self.file.read_text("utf-8"))["home"]["squad"])
        game.jammed, game.page = False, ""
        game.show(game.used)
        self.assertEqual("编队已经换回开跑前的样子", self.robe(game).undress())
        self.assertFalse(self.file.exists(), "本来就没换成：看到还是原来那一队，销账")
        game = self.several(*rows)
        game.broken = "显示名字"
        self.assertRaises(work.Halted, self.dress, game, squads=True)
        self.file.unlink(missing_ok=True)
        game = self.several(*rows)
        game.broken = "星云伊欧"                                           # 队换好了，带奇波的时候断了
        self.assertRaises(work.Halted, self.dress, game, squads=True)
        self.assertEqual(1, game.used)
        game.broken, game.page = None, ""
        self.robe(game).undress()
        self.assertEqual((0, False), (game.used, self.file.exists()))

    def test_the_same_seat_is_covered_in_both(self):
        """两队的 3 号位名牌都让奇波挡住：在平时那队里看清的是兰香子，换过去以后不能把她当成站在那里。
        以前账里写的是她，还的时候就把她换进打群落那一队，他编好的队永远少了一个人（12-29 审查）。"""
        rows = ("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["米砂", "芃芃", "寒悠悠"])
        for again in (False, True):
            with self.subTest(again=again):
                game = self.several(*rows)
                game.hidden = {2}
                self.assertEqual("寒悠悠", self.dress(game, squads=True)["team"][2]["name"])
                if again:                                                   # 上回没还清的，先照账还清、回到平时那队，再从头挑
                    game.page = ""
                    self.dress(game, squads=True)
                game.page = ""
                self.robe(game).undress()
                self.assertEqual([list(names) for _, names in rows], [names for _, names in game.rows[:2]])
                self.assertEqual((0, {"源千代": ("1号小屋", 0)}, False), (game.used, game.pets, self.file.exists()))

    def test_cut_off_right_after_going_home(self):
        """都还好了，点完「启用编队」那一下他又点了停止：下回不能说「那一队还没换回去」，从此一直不肯换。"""
        game = self.several(("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"]))
        self.dress(game, squads=True)
        robe, using = self.robe(game), Wardrobe._using

        def cut(one):
            if game.used == 0:
                raise work.Halted("你按了停止")
            return using(one)
        with patch.object(Wardrobe, "_using", cut):
            self.assertRaises(work.Halted, robe.undress)
        self.assertEqual((0, True), (game.used, self.file.exists()))
        game.page = ""
        self.assertEqual("编队已经换回开跑前的样子", self.robe(game).undress())
        self.assertFalse(self.file.exists())

    def test_he_changed_the_squad_himself(self):
        rows = ("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"]), ("第三队", ["源千代", "米砂", "兰香子"])
        game = self.several(*rows)
        self.dress(game, squads=True)                                       # 寒悠悠带着星云伊欧，没来得及还，他自己换回平时的
        game.used, game.page = 0, ""
        game.show(0)
        self.robe(game).undress()
        self.assertEqual((0, {"源千代": ("1号小屋", 0)}, False), (game.used, game.pets, self.file.exists()), "过去还清，再回来")
        game = self.several(*rows)
        game.pets["寒悠悠"] = ("3号小屋", 0)                                # 本来就带着：只换了一队用
        self.dress(game, squads=True)
        game.used, game.page = 2, ""
        game.show(2)
        self.robe(game).undress()
        self.assertEqual((2, False), (game.used, self.file.exists()), "他换成了第三队，别的没有要还的：听他的")
        game = self.several(*rows)
        self.dress(game, squads=True)
        game.used, game.page = 2, ""
        game.show(2)
        self.assertRaises(Astray, self.robe(game).undress)
        self.assertEqual((2, True), (game.used, self.file.exists()), "还欠着的，他用着第三队：不动，账留着")

    def test_one_that_cannot_be_read_does_not_stop_the_rest(self):
        """有一队怎么都看不清：那一队不算。以前整个不换了，星云伊欧也不带。"""
        rows = ("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("看不清的", ["寒悠悠", "米砂", "芃芃"])
        for thing, broken in (("heroes", lambda one: game.shown_row == 1), ("squad", lambda one: game.shown_row == 1)):
            game, real = self.several(*rows), getattr(Wardrobe, thing)
            game.hidden = {2} if thing == "heroes" else set()

            def fake(one, real=real, broken=broken):
                if broken(one):
                    raise Astray("没看清")
                return real(one)
            with self.subTest(thing), patch.object(Wardrobe, thing, fake):
                got = self.dress(game, squads=True)
                self.assertEqual((0, True), (game.used, got["nebula"]))
            self.file.unlink(missing_ok=True)

    def test_renamed_before_it_went_home(self):
        """那一行现在叫别的名字了：不点，账留着。"""
        game = self.several(("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"]))
        self.dress(game, squads=True)
        game.rows[0] = ("新名字", game.rows[0][1])
        with self.assertRaisesRegex(Astray, "新名字"):
            self.robe(game).undress()
        self.assertEqual((1, True), (game.used, self.file.exists()))

    def test_the_seat_he_named_keeps_the_squad(self):
        game = self.several(("平时的", ["源千代", "姬瑟贝露", "兰香子"]), ("打群落", ["寒悠悠", "米砂", "芃芃"]))
        self.dress(game, squads=True, fixed=1)
        self.assertEqual(0, game.used)


class DressTests(Bench):
    def test_the_nebula_goes_on_and_comes_off(self):
        """没有远程的：人不换，给练度最高的带上闲着的那只最高的（在家园干活的不拿）；换回去一只不差。"""
        game = self.game()
        got = self.dress(game)
        self.assertEqual((1, ["「源千代」带上星云伊欧，原来是「夜猫鸮」"]), (got["slot"], got["changed"]))
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])
        self.assertEqual("源千代", got["team"][0]["name"])
        self.assertIsNone(game.filter)                                      # 筛选清掉了
        kept = json.loads(self.file.read_text("utf-8"))
        self.assertEqual([{"hero": "源千代", "number": 1, "house": "1号小屋", "spot": [0, 0], "name": "夜猫鸮", "level": 55, "busy": False}], kept["pets"])
        self.assertEqual("夜猫鸮", kept["team"][0]["kibo"]["name"])
        self.assertEqual("编队已经换回开跑前的样子", self.robe(game).undress())
        self.assertEqual({"源千代": ("1号小屋", 0), "姬瑟贝露": ("2号小屋", 0), "兰香子": ("1号小屋", 2)}, game.pets)
        self.assertFalse(self.file.exists())

    def test_a_ranged_hero_comes_in_and_goes_home(self):
        """换人：替下练度最低的那一位，她自己那只跟着来，再给她带星云伊欧；还的时候先还奇波再还人。"""
        game = self.game(bench=[("寒悠悠", 68), ("米砂", 20)])
        game.pets["寒悠悠"] = ("1号小屋", 1)
        got = self.dress(game)
        self.assertEqual((3, ["源千代", "姬瑟贝露", "寒悠悠"]), (got["slot"], game.team))
        self.assertEqual(["「寒悠悠」替「兰香子」上场", "「寒悠悠」带上星云伊欧，原来是「小浮蝶」"], got["changed"])
        self.assertEqual(("3号小屋", 1), game.pets["寒悠悠"])
        self.robe(game).undress()
        self.assertEqual(["源千代", "姬瑟贝露", "兰香子"], game.team)
        self.assertEqual((("1号小屋", 1), ("1号小屋", 2)), (game.pets["寒悠悠"], game.pets["兰香子"]))
        self.assertFalse(self.file.exists())

    def test_starts_from_a_page_inside(self):
        """他自己停在选奇波那一页就点了开始：先退回总览。"""
        game = self.game()
        game.page = game.kind = KIBO
        self.dress(game)
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])

    def test_nothing_to_change(self):
        game = self.game()
        game.pets["源千代"] = ("3号小屋", 1)
        self.assertEqual([], self.dress(game)["changed"])
        self.assertFalse(self.file.exists())
        before = list(game.did)
        self.assertEqual("", self.robe(game).undress())
        self.assertEqual(before, game.did)                                  # 没换过的一下都不点

    def test_no_nebula_at_home(self):
        game = self.game()
        game.houses["3号小屋"] = [["苗鸡", 3, False]]
        got = self.dress(game)
        self.assertEqual(["仓库里没有闲着的星云伊欧，照原来带的打"], got["changed"])
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])
        self.assertFalse(self.file.exists())

    def test_someone_elses_nebula_is_left_alone(self):
        game = self.game()
        game.pets["兰香子"] = ("3号小屋", 1)
        self.dress(game)
        self.assertEqual((("3号小屋", 2), ("3号小屋", 1)), (game.pets["源千代"], game.pets["兰香子"]))

    def test_the_seat_he_named(self):
        """他点名要 2 号位上：人不换，只给她带。"""
        game = self.game(bench=[("寒悠悠", 68)])
        self.assertEqual(2, self.dress(game, fixed=1)["slot"])
        self.assertEqual(["源千代", "姬瑟贝露", "兰香子"], game.team)
        self.assertEqual(("3号小屋", 1), game.pets["姬瑟贝露"])

    def test_the_seat_he_named_is_empty(self):
        """他点名的那一位是主角，名字是自己起的：认不出是谁，不换。"""
        game = self.game(team=[("小明", 70), ("姬瑟贝露", 60), ("兰香子", 58)], pets={"姬瑟贝露": ("2号小屋", 0)})
        game.hidden = {0}
        with self.assertRaises(Astray):
            self.dress(game, fixed=0)
        self.assertFalse(self.file.exists())
        self.assertEqual(2, self.dress(game)["slot"])                       # 没点名的：剩下两位里挑

    def test_labels_on_top_of_each_other(self):
        """她和奇波的名牌叠在一起（12-29 实机的 3 号位）：进角色页看亮着的是谁。换上来的那一位也被挡住了，照样换得成、换得回去。"""
        game = self.game(bench=[("寒悠悠", 40)])
        game.hidden = {0}
        got = self.dress(game)
        self.assertEqual(("源千代", ["「源千代」带上星云伊欧，原来是「夜猫鸮」"]), (got["team"][0]["name"], got["changed"]))
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])
        game.roster["寒悠悠"], game.hidden, game.pets["寒悠悠"] = 69, {1, 2}, ("1号小屋", 1)
        self.assertEqual(["「寒悠悠」替「兰香子」上场", "「寒悠悠」带上星云伊欧，原来是「小浮蝶」"], self.dress(game)["changed"])
        self.assertEqual("兰香子", json.loads(self.file.read_text("utf-8"))["team"][2]["name"])
        self.robe(game).undress()
        self.assertEqual((["源千代", "姬瑟贝露", "兰香子"], ("1号小屋", 1)), (game.team, game.pets["寒悠悠"]))

    def test_the_nebula_label_is_covered(self):
        """带着的就是星云伊欧，名牌被挡住了：进去看见亮着的是它，不换。"""
        game = self.game()
        game.pets["源千代"], game.veiled = ("3号小屋", 1), {0}
        self.assertEqual([], self.dress(game)["changed"])
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])
        self.assertFalse(self.file.exists())

    def test_houses_with_one_name(self):
        """几间小屋改成了一个名字：认号码。号码有时候读不出来，就认名字。"""
        game = self.game()
        game.called, game.turn = {0: "小屋", 1: "小屋", 2: "小屋"}, 2
        self.dress(game)
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])
        game.called, game.dim = {}, {0, 1, 2}
        self.dress(game)
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])

    def test_leaving(self):
        """不管停在里头哪一页都退回总览；不在编队里的一下都不按（在大世界按 Esc 会打开菜单）。"""
        game = self.game()
        robe = self.robe(game)
        robe.leave()
        self.assertEqual([], game.did)
        game.page = "奇波摊开"
        robe.leave()
        self.assertEqual("总览", game.page)

    def test_she_had_none(self):
        """原来一只都没带：带上，跑完卸下来。"""
        game = self.game()
        del game.pets["源千代"]
        self.assertEqual(["「源千代」带上星云伊欧，原来没带奇波"], self.dress(game)["changed"])
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])
        self.robe(game).undress()
        self.assertNotIn("源千代", game.pets)
        self.assertFalse(self.file.exists())

    def test_missed_clicks_and_a_stuck_switch(self):
        game = self.game()
        game.miss, game.deaf = 2, 1
        self.dress(game)
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])

    def test_the_neighbours_page(self):
        """大的一只伸到隔壁去，点开的是隔壁那位的：看右上角几号位，读不出来就看名字，不对就退回来重点。"""
        for numbered in (True, False):
            with self.subTest(numbered=numbered):
                game = self.game()
                game.astray, game.numbered = 2, numbered
                self.dress(game)
                self.assertEqual((("3号小屋", 1), ("2号小屋", 0)), (game.pets["源千代"], game.pets["姬瑟贝露"]))
                self.robe(game).undress()

    def test_a_break_in_the_middle_is_paid_back_first(self):
        """换到一半停了：原来的样子已经记下了。下一趟先照账换回去，再从头换；最后还是和最开始一模一样。"""
        game = self.game(bench=[("寒悠悠", 68)])
        game.pets["寒悠悠"] = ("1号小屋", 1)
        game.broken = "星云伊欧"
        with self.assertRaises(work.Halted):
            self.dress(game)
        self.assertEqual("寒悠悠", game.team[2])
        kept = json.loads(self.file.read_text("utf-8"))
        self.assertEqual(({"slot": 2, "out": "兰香子", "in": "寒悠悠"}, ["寒悠悠"]), (kept["hero"], [pet["hero"] for pet in kept["pets"]]))
        game.broken = None
        self.dress(game)
        self.assertEqual("兰香子", json.loads(self.file.read_text("utf-8"))["team"][2]["name"])
        self.robe(game).undress()
        self.assertEqual((["源千代", "姬瑟贝露", "兰香子"], ("1号小屋", 1)), (game.team, game.pets["寒悠悠"]))

    def test_restoring_never_takes_the_kibo_off(self):
        """已经是原来那只了（他自己换回去的）：点它反而卸下来，不点。"""
        game = self.game()
        self.dress(game)
        game.pets["源千代"] = ("1号小屋", 0)
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])
        self.assertFalse(self.file.exists())

    def test_whatever_he_put_on_himself_stays(self):
        """名牌被挡住了，进去一看带着的已经不是星云伊欧：是他自己换的，不动。换上去的那一位他也换掉了的，一样不动。"""
        game = self.game(bench=[("寒悠悠", 68), ("米砂", 30)])
        game.pets["寒悠悠"] = ("1号小屋", 1)
        self.dress(game)
        game.pets["寒悠悠"], game.veiled = ("3号小屋", 0), {2}
        self.robe(game).undress()
        self.assertEqual((("3号小屋", 0), "兰香子"), (game.pets["寒悠悠"], game.team[2]))
        self.dress(game)
        game.team[2] = "米砂"
        said = self.robe(game).undress()
        self.assertEqual("米砂", game.team[2])
        self.assertIn("「寒悠悠」不在队里了", said)
        self.assertFalse(self.file.exists())

    def test_the_note_is_written_before_the_hand_moves(self):
        """换人那一下点出去以前，账已经在盘上：点完软件没了，下一趟照样还得回去。"""
        game = self.game(bench=[("寒悠悠", 68)])
        game.broken = "寒悠悠"
        with self.assertRaises(work.Halted):
            self.dress(game)
        self.assertEqual({"slot": 2, "out": "兰香子", "in": "寒悠悠"}, json.loads(self.file.read_text("utf-8"))["hero"])

    def test_same_name_another_level(self):
        """挪过格子、那一间里又有同名不同级的：认等级。"""
        game = self.game(pets={"源千代": ("1号小屋", 1), "姬瑟贝露": ("2号小屋", 0), "兰香子": ("1号小屋", 0)})
        self.dress(game)
        game.houses["1号小屋"] = [["小浮蝶", 31, False], ["苗鸡", 5, False], ["小浮蝶", 20, False]]
        game.pets.pop("兰香子")
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 2), game.pets["源千代"])

    def test_he_moved_the_old_one(self):
        """原来那只被他挪了格子：同一间里名字、等级都对得上、只有一只的，就是它；对不上的不乱点，账留着。"""
        game = self.game()
        self.dress(game)
        game.houses["1号小屋"].reverse()
        game.pets["兰香子"] = ("1号小屋", 0)
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 2), game.pets["源千代"])
        self.dress(game)
        game.houses["1号小屋"][2] = ["苗鸡", 9, False]
        with self.assertRaisesRegex(Astray, "没找到原来的"):
            self.robe(game).undress()
        self.assertTrue(self.file.exists())
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])

    def test_another_squad_in_use(self):
        """换了一队用：不拿那一队的账来还，也不动。"""
        game = self.game()
        self.dress(game)
        game.squad_name, game.team = "队伍2", ["姬瑟贝露", "源千代", "兰香子"]
        with self.assertRaisesRegex(Astray, "队伍1"):
            self.robe(game).undress()
        self.assertTrue(self.file.exists())

    def test_another_squad_is_not_dressed_until_the_first_is_paid_back(self):
        """队伍1 欠着账，用队伍2 开跑：不换，账一个字都不动（以前队伍2 的账盖掉了队伍1 的）。"""
        game = self.game()
        self.dress(game)
        kept, game.squad_name, game.team = self.file.read_bytes(), "队伍2", ["姬瑟贝露", "源千代", "兰香子"]
        with self.assertRaisesRegex(Astray, "队伍1"):
            self.dress(game)
        self.assertEqual((kept, ("3号小屋", 1)), (self.file.read_bytes(), game.pets["源千代"]))

    def test_the_squad_was_renamed(self):
        """小队名对不上，三位还是换完那时候的三位：奇波跟着她走，照样还；换人要动这一队，说不准是不是那一队，不动。"""
        game = self.game()
        self.dress(game)
        game.squad_name = "蝴蝶队"
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])
        game = self.game(bench=[("寒悠悠", 68)])
        self.dress(game)
        game.squad_name = "蝴蝶队"
        with self.assertRaisesRegex(Astray, "兰香子"):
            self.robe(game).undress()
        self.assertEqual("寒悠悠", game.team[2])
        for _ in range(outfit.FAILS):               # 用着别的小队还不了的不算试过：切回来照样还
            with self.assertRaises(Astray):
                self.robe(game).undress()
        game.squad_name = "队伍1"
        self.robe(game).undress()
        self.assertEqual("兰香子", game.team[2])

    def test_the_squad_name_misread_once(self):
        """小队名认错一眼的，再看：连着两眼一样才算。一直认不清的不换。"""
        game = self.game()
        game.blurs = ["队伍l", ""]
        self.dress(game)
        self.assertEqual("队伍1", json.loads(self.file.read_text("utf-8"))["squad"])
        game.blurs = list("甲乙丙丁戊己庚")
        with self.assertRaisesRegex(Astray, "哪一小队"):
            self.robe(game).undress()
        self.assertTrue(self.file.exists())

    def test_a_note_that_cannot_be_read_is_not_nothing(self):
        """账打不开、写坏了，不能当成没有：那样会把换过的记成原来的。写坏的改名留着，说一声。"""
        game = self.game()
        self.dress(game)
        before = list(game.did)
        with patch.object(Path, "read_text", side_effect=PermissionError("占着")), self.assertRaisesRegex(Astray, "打不开"):
            self.robe(game).dress({}, None, FAR)
        self.assertEqual(before, game.did)
        whole = json.loads(self.file.read_text("utf-8"))
        for spoiled in (b"{", b"[]", b'{"team": [1, 2]}', b'{"squad": 1, "who": "", "team": [null, null, null], "pets": []}', b"\xff\xfe\x00",
                        *(json.dumps({**whole, **bad}).encode() for bad in ({"fails": "2"}, {"team": [{"name": "甲"}, None, None]}, {"pets": [{"hero": "源千代"}]}, {"hero": {"slot": 5, "out": "甲", "in": "乙"}},
                                                                            {"pets": [{**whole["pets"][0], "level": None}]}, {"after": 3}, {"pets": {}}, {"hero": {"slot": 1.0, "out": "甲", "in": "乙"}}))):
            self.file.write_bytes(spoiled)
            for _ in range(2):                      # 一直拦着，不是只拦一回
                with self.subTest(spoiled), self.assertRaisesRegex(Astray, "写坏了.*关掉再打开"):
                    self.robe(self.game()).dress({}, None, FAR)
            self.assertEqual(spoiled, self.file.read_bytes())
            outfit.forget(self.file)                # 他把开关关掉又打开：留个底，从头来
            self.assertFalse(self.file.exists())
            self.assertIsNone(self.robe(self.game())._load())
        self.assertEqual(13, len(list(self.file.parent.glob("outfit.*.old.json"))))          # 一份都没盖掉
        self.file.write_text(json.dumps(whole), "utf-8")
        with patch.object(Path, "read_text", side_effect=PermissionError("占着")):
            outfit.forget(self.file)                # 这会儿打不开的，说不准坏没坏：不挪
        self.assertTrue(self.file.exists())

    def test_a_note_without_the_account(self):
        """没写是哪个号的（那时候还没认出来）：照样认。"""
        game = self.game()
        self.dress(game)
        kept = json.loads(self.file.read_text("utf-8"))
        del kept["who"]
        self.file.write_text(json.dumps(kept), "utf-8")
        outfit.forget(self.file)                    # 还能还的，开关关掉再打开也不丢
        self.robe(game, who="aaaa").undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])

    def test_another_account(self):
        """账是别的号的：不还、不换、也不说。"""
        game = self.game()
        self.robe(game, who="aaaa").dress({}, None, FAR)
        self.assertEqual(("", None), self.robe(game, who="bbbb").owed())
        self.assertEqual("", self.robe(game, who="bbbb").undress())
        with self.assertRaisesRegex(Astray, "还没认出来"):
            self.robe(game).dress({}, None, FAR)
        with self.assertRaisesRegex(Astray, "另一个号"):
            self.robe(game, who="bbbb").dress({}, None, FAR)
        self.assertIn("源千代带着夜猫鸮", self.robe(game, who="aaaa").owed()[0])

    def test_same_kind_same_place_another_level(self):
        """原来那一格现在站着同名的另一只：等级不一样，不是它。原来那只在同一间挪了地方的，换挪过去的那只。"""
        game = self.game(pets={"源千代": ("1号小屋", 1), "姬瑟贝露": ("2号小屋", 0), "兰香子": ("1号小屋", 0)})
        self.dress(game)
        game.houses["1号小屋"] = [["夜猫鸮", 55, False], ["小浮蝶", 31, False], ["苗鸡", 5, False]]
        with self.assertRaisesRegex(Astray, "没找到原来的"):
            self.robe(game).undress()
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])
        self.assertTrue(self.file.exists())

    def test_somebody_else_has_it_now(self):
        """原来那只后来给了别人、派去了家园：不去拿。"""
        for busy in (True, False):
            game = self.game()
            self.dress(game)
            if busy:
                game.houses["1号小屋"][0][2] = True
            else:
                game.pets["兰香子"] = ("1号小屋", 0)
            with self.subTest(busy=busy), self.assertRaisesRegex(Astray, "别人带着"):
                self.robe(game).undress()
            self.assertEqual(("3号小屋", 1), game.pets["源千代"])
            self.file.unlink()

    def test_she_has_it_in_another_squad_too(self):
        """12-30 玩家的璐璐卡：别的小队里她也带着黑白无安，那只的格子上一直有个小气泡，画的是她自己。照样换回去；画的是别人的不拿。"""
        for who, back in (("源千代", True), ("红宝石", False)):
            game = self.game()
            home = game.pets["源千代"]
            self.dress(game)
            game.elsewhere[home] = who
            with self.subTest(who=who):
                if back:
                    self.robe(game).undress()
                    self.assertEqual(home, game.pets["源千代"])
                    self.assertFalse(self.file.exists())
                else:
                    with self.assertRaisesRegex(Astray, "别人带着"):
                        self.robe(game).undress()
                    self.file.unlink()

    def test_the_little_portraits(self):
        """同一张脸挪一个像素还认得，两张脸分得开，没有气泡的不算。"""
        one, two = (np.random.default_rng(seed).integers(0, 255, (28, 30, 3), np.uint8) for seed in (1, 2))
        self.assertTrue(outfit.same_face(one, np.roll(one, 1, 1)))
        self.assertFalse(outfit.same_face(one, two))
        self.assertFalse(outfit.same_face(one, None))

    def test_a_click_that_did_nothing_is_not_done(self):
        """点了没换上去、没卸下来的：不销账。"""
        game = self.game()
        self.dress(game)
        game.dead = {"夜猫鸮"}                              # 点了没反应
        with self.assertRaisesRegex(Astray, "没换回去"):
            self.robe(game).undress()
        self.assertTrue(self.file.exists())
        game.dead = set()
        self.robe(game).undress()
        del game.pets["源千代"]
        self.dress(game)
        game.dead = {"卸下星云伊欧"}
        with self.assertRaisesRegex(Astray, "没卸下来"):
            self.robe(game).undress()
        self.assertTrue(self.file.exists())

    def test_it_stops_trying_but_never_forgets(self):
        """原来那只放生了，永远找不到：试几回就不再动手，账一直留着，也不换新的。他自己弄好了，看得出来的自己销；或者把开关关掉再打开，从头来。"""
        game = self.game()
        self.dress(game)
        game.houses["1号小屋"][0] = ["苗鸡", 9, False]
        for left in reversed(range(outfit.FAILS)):
            with self.assertRaisesRegex(Astray, "没找到原来的.*" + "不再试了" * (not left)):
                self.robe(game).undress()
        kept = self.file.read_bytes()
        for _ in range(3):
            before = game.did.count("翻一间")
            with self.assertRaisesRegex(Astray, "没换回去.*关掉再打开"):
                self.dress(game)
            self.assertEqual((kept, before, ("3号小屋", 1)), (self.file.read_bytes(), game.did.count("翻一间"), game.pets["源千代"]))
        game.pets["源千代"] = ("3号小屋", 0)                  # 他自己给她换了一只苗鸡
        self.assertEqual(["「源千代」带上星云伊欧，原来是「苗鸡」"], self.dress(game)["changed"])
        self.file.write_bytes(kept)
        outfit.forget(self.file)
        self.assertFalse(self.file.exists())

    def test_her_kibo_first_then_she_goes(self):
        """她那只还不了，先不把她换下去：换下去就不在队里、再也还不了了，账也跟着没了。收尾一趟里就会连试两回。"""
        game = self.game(bench=[("寒悠悠", 68)])
        game.pets["寒悠悠"] = ("1号小屋", 1)
        self.dress(game)
        cell = game.houses["1号小屋"][1]
        game.houses["1号小屋"][1] = ["苗鸡", 9, False]
        for _ in range(2):
            with self.assertRaisesRegex(Astray, "没找到原来的"):
                self.robe(game).undress()
        self.assertEqual("寒悠悠", game.team[2])
        kept = json.loads(self.file.read_text("utf-8"))
        self.assertEqual(("寒悠悠", 1), (kept["hero"]["in"], len(kept["pets"])))
        game.houses["1号小屋"][1] = cell                      # 又看得到了
        self.robe(game).undress()
        self.assertEqual(("兰香子", ("1号小屋", 1)), (game.team[2], game.pets["寒悠悠"]))

    def test_a_name_that_cannot_be_read_is_not_an_empty_seat(self):
        """她带的那只改过名、一个字都认不出来：不能记成「原来没带」，那样只会卸下星云伊欧。不换。"""
        game = self.game()
        game.houses["1号小屋"][0][0], game.unreadable, game.veiled = "☆", {"☆"}, {0}
        with self.assertRaisesRegex(Astray, "哪一只没认准"):
            self.dress(game)
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])
        self.assertFalse(self.file.exists())

    def test_a_kibo_he_named_himself(self):
        game = self.game()
        game.houses["1号小屋"][0][0] = "小黑A1"
        self.dress(game)
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])

    def test_the_picture_changed_before_the_click(self):
        """点之前最后一眼画面换了：不点，等一下再来；一直在换的就算了。"""
        game = self.game()
        game.shaky = 2
        self.dress(game)
        self.assertEqual(("3号小屋", 1), game.pets["源千代"])
        game.shaky = 99
        with self.assertRaisesRegex(Astray, "画面换了"):
            self.robe(game).undress()
        self.assertTrue(self.file.exists())

    def test_the_filter_folds_the_page(self):
        game = self.game()
        game.folds = True
        self.dress(game)
        self.robe(game).undress()
        self.assertEqual(("1号小屋", 0), game.pets["源千代"])

    def test_told_to_stop(self):
        """叫停了：每一下以前都问，马上抛出去，后面一下都不多按。停在哪一步都一样，账该记的已经记着。"""
        asked, most = [], 10 ** 9

        def stop():
            asked.append((len(game.did), game.t))
            if len(asked) > most:
                raise work.Halted("你按了停止")
        game = self.game()
        self.robe(game, go_on=stop).dress({}, None, FAR)
        self.file.unlink()
        for most in range(3, len(asked), 29):
            game, asked[:] = self.game(), []
            with self.subTest(most), self.assertRaises(work.Halted):
                self.robe(game, go_on=stop).dress({}, None, FAR)
            self.assertEqual(len(game.did), next(did for did, _ in reversed(asked)))
            self.assertTrue(self.file.exists() or game.pets["源千代"] == ("1号小屋", 0))
            self.file.unlink(missing_ok=True)

    def test_says_whether_she_brings_the_nebula(self):
        """换完要告诉打法她带的是不是星云伊欧：是的一直召在外面。仓库里没有闲着的，就不是。"""
        self.assertTrue(self.dress(self.game())["nebula"])
        self.file.unlink()
        worn, none = self.game(), self.game()
        worn.pets["源千代"], none.houses["3号小屋"] = ("3号小屋", 1), [["苗鸡", 3, False]]
        self.assertTrue(self.dress(worn)["nebula"])
        self.assertFalse(self.dress(none)["nebula"])

    def test_leave_taken_back_during_the_last_look(self):
        """点之前最后那一眼要认一两秒的字：这中间收回了同意，这一张也不点。"""
        game, off, real = self.game(), [], outfit.cells

        def look(frame, ocr, kind=KIBO, rows=(0, 1, 2)):
            if len(rows) == 1:                      # 只有点之前那一眼只认一排
                off.append(len(game.did))
            return real(frame, ocr, kind, rows)

        def go_on():
            if off:
                raise work.Halted("你收回了同意")
        with patch.object(outfit, "cells", look), self.assertRaisesRegex(work.Halted, "收回"):
            self.robe(game, go_on=go_on).dress({}, None, FAR)
        self.assertEqual([len(game.did)], off)
        self.assertEqual(self.game().pets, game.pets)


class HeroPageTests(unittest.TestCase):
    def test_a_fiery_kibo_behind_the_cards_is_not_a_gold_frame(self):
        """2026-12-31 实机：换成红宝石以后，她的火龙正好站在源千代那张卡后面，边上一片橙红，也当成亮着：换成了还说「换上去的不是」。"""
        page = np.full((1080, 1920, 3), (90, 120, 110), np.uint8)
        page[400:620, 200:420] = (70, 100, 190)                     # 火红的背景，盖着头一张
        y = outfit.HYS[0]
        for x in map(round, outfit.HXS[:3]):
            page[y - 118:y + 18, x - 52:x + 53] = (60, 60, 70)
        x = round(outfit.HXS[2])
        page[y - 126:y + 24, x - 58:x - 54] = page[y - 126:y + 24, x + 55:x + 59] = (170, 220, 255)      # 亮着的那张两边的金边
        names = lambda img: [NS(name=name, x=2 * (at - 225 - 30), y=8, width=120, height=30) for name, at in zip(("源千代", "涂山小玉", "红宝石"), outfit.HXS)]
        with patch.object(outfit.read, "_open", lambda frame: frame):
            got = outfit.cells(page, names, HERO, rows=(0,))
        self.assertEqual([False, False, True], [got[0, k]["lit"] for k in range(3)])


if __name__ == "__main__":
    unittest.main()
