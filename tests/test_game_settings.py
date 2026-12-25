"""核对游戏设置：认一屏上写着什么、哪几项和软件要的不一样、整套走一遍会不会点错。画面是画出来的，不连接游戏。

假的设置页照 2026-12-22 真图的位置画：一行隔多高、滑条从哪到哪、开关哪半边是白的。键帽和圆圈里的字画成一种颜色，
假的认字照颜色说出来，这样能查到软件裁的是不是对的那一小块。
"""
import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import game_settings as gs, tested
from src.kibo.battle import play
from src.kibo.channel import pages, scenes, work
from src.kibo.channel.pages import Look, Word
from src.kibo.plain_words import classify, plain
from src.tasks import AIControlTask as control, KiboRouteTask as module
from src.tasks.KiboRouteTask import KiboRouteTask
from tests.test_pages import real
from tests.test_work import FakeHands, world

W, H = 1920, 1080
SHOTS = Path("ui_refs/settings")            # 真图只在首席的电脑上，没有就跳过
ON, OFF = "开启", "关闭"
GEAR, ENVELOPE = (.0961, .107), (.1466, .107)
SHOP = ("普罗米利亚游记", "观测", "商城")


def slide(name, now, low, high):
    return "slide", name, (now, low, high)


def switch(name, now=ON):
    return "switch", name, now


def drop(name, now):
    return "drop", name, now


def key(name, now):
    return "key", name, now


def owner():
    """主人那个号的设置页，2026-12-22 实机看到的。"""
    return {
        "控制": [("head", "镜头控制"), slide("镜头灵敏度", 5, 1, 10), slide("柔和镜头", 0, 0, 4),
                 *map(switch, ("战斗镜头自动回正", "角色技能镜头", "奇波技能镜头", "奇波召唤镜头表现", "奇波合击镜头")),
                 ("head", "输入控制"), drop("索敌方式", "镜头方向优先"), drop("空中骑乘快捷操作", "长按跳跃")],
        "按键": [("head", "基础操作"), *(key(*one) for one in (
            ("向前移动", "W"), ("向后移动", "S"), ("向左移动", "A"), ("向右移动", "D"), ("呼出鼠标", "Alt"), ("交互", "F"), ("跳跃", "Space"),
            ("切换走/跑", "Ctrl"), ("切换角色1", "1"), ("切换角色2", "2"), ("切换角色3", "3"), ("聊天", "Enter"), ("星结奇波", "G"),
            ("召唤/收起奇波", "Z"), ("集中", "Tab"), ("召唤坐骑", "T"), ("坐骑轮盘", "长按 T"), ("奇波轮盘", "长按 Q"), ("任务追踪", "V"),
            ("飞行模式提升高度", "Space"), ("飞行模式降低高度", "Ctrl"))), ("head", "战斗操作"), *(key(*one) for one in (
                ("普攻", "左键"), ("星鸣技", "E"), ("星决技", "R"), ("奇波技能", "Q"), ("反制技", "右键"), ("冲刺/闪避", "Shift"), ("合击", "F"))),
            ("head", "界面操作"), *(key(*one) for one in (
                ("菜单/退出", "Esc"), ("角色", "C"), ("奇波小屋", "P"), ("背包", "B"), ("快捷背包", "Caps"), ("编队", "L"), ("地图", "M"), ("星之旅录", "Y"),
                ("活动", "F1"), ("普罗米利亚游记", "F2"), ("任务", "J"), ("观测", "F3"), ("委托", "F4"), ("活跃", "F5"), ("商城", "F6"), ("便携手工", "O")))],
        "图像": [("head", "基础图像"), *(drop(*one) for one in (("画质", "极致"), ("帧数", "60 帧"), ("显示模式", "全屏"), ("伤害跳字", "中"))),
                 ("head", "自定义设置"), *(drop(name, "高") for name in ("抗锯齿", "垂直同步", "纹理质量", "模型质量", "阴影质量", "角色阴影质量",
                                                                       "特效质量", "全局光照", "AO质量", "反射质量", "泛光效果", "草地质量", "人群密度")),
                 ("head", "颜色设置"), ("picture", "预览"), slide("亮度", 50, 40, 60), slide("饱和度", 50, 40, 60), slide("对比度", 50, 40, 60),
                 ("head", "高级图像设置"), drop("超采样", "DLSS"), drop("超采样档位", "DLAA"), slide("渲染比例", 100, 50, 170), slide("同屏人数", 8, 1, 12)],
        "其他": [("head", "其他"), switch("战斗敌方指示器"), switch("野外BOSS登场演出", OFF), switch("移动方向视角辅助", OFF), switch("奇波对决邀请", OFF),
                 switch("星结瞄准模式准心吸附"), drop("准心吸附强度", "低"), drop("小地图锁定模式", "锁定方向"), drop("追踪引导线", "集中时开启"),
                 drop("自动托管获取奖励倍数", OFF), ("head", "透明度"), slide("角色技能不透明度", 100, 0, 100), slide("友方技能不透明度", 20, 0, 100)]}


def stock():
    """从没改过设置的玩家：主人改过的那几项都是游戏默认的样子。"""
    book = owner()
    change(book, "空中骑乘快捷操作", "连续跳跃")
    change(book, "索敌方式", "移动方向优先")
    for name in ("野外BOSS登场演出", "移动方向视角辅助", "奇波对决邀请"):
        change(book, name, ON)
    return book


def change(book, name, now):
    for tab, rows in book.items():
        for i, row in enumerate(rows):
            if row[1] == name:
                rows[i] = (row[0], name, (now, *row[2][1:]) if row[0] == "slide" else now)
                return
    raise KeyError(name)


class Board:
    """画设置页的一屏。words 是整屏认得出的字，照真的那样：圆圈里的数字、单个字母的键帽整屏认的时候会漏。"""

    def __init__(self, book, tab="控制", scroll=0.):
        self.book, self.tab, self.scroll, self.codes = book, tab, scroll, {}

    def place(self):
        """每一行在多高（没往下翻的时候）。"""
        at, out, before = .156, [], ""
        for row in self.book[self.tab]:
            if out:
                at += .278 if before == "picture" else .0635 if before == "head" else .065 if row[0] == "head" else .0681
            out.append((row, at))
            before = row[0]
        return out

    @property
    def longest(self):
        """最多能往下翻多少：最后一行停在 .733。"""
        return max(0., self.place()[-1][1] - .733)

    def seen(self):
        return [(row, at - self.scroll) for row, at in self.place() if .139 < at - self.scroll < .763]

    def words(self):
        i = pages.SETTING_TABS.index(self.tab)
        out = [("设置", .049, .041), ("脱离卡死", .214, .808), ("恢复默认设置", .785, .809), (self.tab, .2323 + .0732 * i + .0562, .911)]
        for row, y in self.seen():
            kind, name = row[:2]
            out.append((name, .1475 + .0125 * len(name) / 2 if kind == "head" else .153 + .0125 * len(name) / 2, y))
            if kind == "drop":
                out.append((row[2], .730, y))
            elif kind == "switch":
                out += [(OFF, .755, y), (ON, .819, y)]
            elif kind == "slide":
                out.append(("O", self.knob(row[2]), y))                    # 圆钮常被认成一个字母，正好在中间时和下拉框的字一个位置
            elif kind == "key" and len(row[2]) > 2 and "按" not in row[2]:
                out.append((row[2], .787, y))
        return [Word(*one) for one in out]

    @staticmethod
    def knob(value):
        now, low, high = value
        return .6073 + .2405 * (now - low) / (high - low)

    def code(self, text):
        """这几个字画成哪种颜色。"""
        return self.codes.setdefault(text, (3, 40 + 7 * len(self.codes), 9))

    def frame(self):
        self.codes = {}
        image = np.full((H, W, 3), 185, np.uint8)

        def box(x0, y0, x1, y1, color):
            image[max(0, round(y0 * H)):round(y1 * H), round(x0 * W):round(x1 * W)] = color
        for row, y in self.seen():
            kind = row[0]
            if kind == "head":
                box(.144, y - .016, .865, y + .016, 65)
            elif kind == "picture":
                box(.241, y, .849, y + .2, 76)
            elif kind == "drop":
                box(.606, y - .022, .854, y + .022, 249)
            elif kind == "switch":
                box(.7177, y - .017, .8557, y + .017, 125)
                box(*((.718, .789) if row[2] == OFF else (.784, .8555))[:1], y - .016, (.789 if row[2] == OFF else .8555), y + .016, 255)
            elif kind == "slide":
                box(.6047, y - .0037, .8521, y + .0037, 125)
                cv2.circle(image, (round(self.knob(row[2]) * W), round(y * H)), 9, (236, 240, 236), -1)
                box(.575, y - .013, .592, y + .013, self.code(str(row[2][0])))
            elif kind == "key":
                self.cap(image, box, row[2], y)
        for x0, y0, x1, y1 in ((.05, .0, .95, .139), (.12, .763, .88, .86)):                # 露出来的只有中间那一块
            box(x0, y0, x1, y1, 200)
        return image

    def cap(self, image, box, text, y):
        box(.7355, y - .022, .840, y + .022, 228)
        box(.7781, y - .017, .797, y + .017, 252)
        if text.startswith("长按 "):
            box(.784, y - .029, .7912, y - .016, (240, 200, 110))                       # 长按的那种，键帽上头有个蓝三角
            text = text[3:]
        if text in ("左键", "右键"):                                                       # 一只鼠标：灰蓝的边，按哪边哪边是青的，和真图一样大
            left, top = round(.7875 * W) - 8, round(y * H) - 10
            cv2.rectangle(image, (left, top), (left + 16, top + 22), (165, 155, 145), 1)
            cv2.line(image, (left + 8, top), (left + 8, top + 9), (165, 155, 145), 1)
            image[top + 1:top + 10, slice(left + 1, left + 8) if text == "左键" else slice(left + 9, left + 16)] = (255, 220, 132)
        else:
            box(.782, y - .012, .793, y + .012, self.code(text))


def reader(board):
    """假的认字：整屏给整屏的字，一小块就看是哪种颜色。"""
    def boxes(part):
        if part.shape[:2] == (H, W):
            return [NS(name=word.text, x=word.x * W - 10, y=word.y * H - 10, width=20, height=20) for word in board.words()]
        found = [text for text, color in board.codes.items() if (part == color).all(-1).sum() > 200]
        return [NS(name=text, x=0, y=0, width=9, height=9) for text in found]
    return boxes


def look(book, tab="控制", scroll=0.):
    """看一屏，返回 {名字: 值}。"""
    board = Board(book, tab, scroll)
    frame = board.frame()
    return gs.read(frame, board.words(), reader(board), tab, gs.rows(board.words()))


class ReadTests(unittest.TestCase):
    """一屏上的字和画面 → 每一项现在是什么。"""

    def test_each_kind_of_row(self):
        got = look(owner())
        self.assertEqual({"镜头灵敏度": 5, "柔和镜头": 0, "战斗镜头自动回正": ON, "角色技能镜头": ON, "奇波技能镜头": ON, "奇波召唤镜头表现": ON, "奇波合击镜头": ON}, got)
        got = look(owner(), "其他")
        self.assertEqual((OFF, OFF, OFF, ON, "低", "锁定方向", "集中时开启"),
                         tuple(got[name] for name in ("野外BOSS登场演出", "移动方向视角辅助", "奇波对决邀请", "战斗敌方指示器", "准心吸附强度", "小地图锁定模式", "追踪引导线")))

    def test_sliders_are_read_twice_in_two_ways(self):
        """圆圈里的数和圆钮停的地方对得上才算；数字没认出来，看圆钮也行。"""
        for now in range(1, 11):
            book = owner()
            change(book, "镜头灵敏度", now)
            self.assertEqual(now, look(book)["镜头灵敏度"])
        for now in range(5):
            book = owner()
            change(book, "柔和镜头", now)
            self.assertEqual(now, look(book)["柔和镜头"])
        board = Board(owner())
        frame = board.frame()
        rows = gs.rows(board.words())
        self.assertEqual(5, gs.read(frame, board.words(), lambda part: [], "控制", rows)["镜头灵敏度"])
        wrong = gs.read(frame, board.words(), lambda part: [NS(name="8")], "控制", rows)
        self.assertNotIn("镜头灵敏度", wrong)
        self.assertNotIn("柔和镜头", wrong)

    def test_a_knob_in_the_middle_is_not_a_choice(self):
        """圆钮正好停在正中间时，整屏认字会在下拉框那个位置认出一个字母。"""
        got = look(owner(), "图像", 1.35)
        self.assertEqual((50, 50, 50), tuple(got[name] for name in ("亮度", "饱和度", "对比度")))
        self.assertNotIn("预览", got)

    def test_key_caps(self):
        got = look(owner(), "按键")
        self.assertEqual(("w", "s", "alt", "f", "space", "ctrl"),
                         tuple(got[name] for name in ("向前移动", "向后移动", "呼出鼠标", "交互", "跳跃", "切换走/跑")))
        got = look(owner(), "按键", 1.347)
        self.assertEqual(("mouse_left", "e", "r", "q", "mouse_right", "shift"),
                         tuple(got[name] for name in ("普攻", "星鸣技", "星决技", "奇波技能", "反制技", "冲刺/闪避")))

    def test_a_mouse_button_is_read_from_the_mouse_not_from_the_screen(self):
        """玩家反馈：没改过按键，却说普攻是鼠标右键。整张画面横着偏几个像素，原来看的是青色那块在画面哪里，左键就成了右键。"""
        board = Board(owner(), "按键", 1.347)
        frame, rows = board.frame(), gs.rows(board.words())
        for shift in range(-20, 21, 4):
            got = gs.read(np.roll(frame, shift, 1), board.words(), reader(board), "按键", rows)
            self.assertEqual(("mouse_left", "mouse_right"), (got.get("普攻"), got.get("反制技")), shift)

    def test_half_a_mouse_is_not_guessed(self):
        """看得到青色，可是说不准在鼠标哪一边：当没看清，也不拿去认字。"""
        board = Board(owner(), "按键", 1.347)
        frame, rows = board.frame(), gs.rows(board.words())
        y = round(rows["普攻"] * H)
        frame[y - 20:y + 20, 1490:1535] = 252
        frame[y - 9:y, 1508:1516] = (255, 220, 132)                         # 光有一块青的，没有鼠标的边
        self.assertNotIn("普攻", gs.read(frame, board.words(), lambda part: [NS(name="D")], "按键", rows))
        frame = np.roll(board.frame(), 72, 1)                               # 偏得太多，找不到那只鼠标的中线
        self.assertNotIn("普攻", gs.read(frame, board.words(), lambda part: [NS(name="D")], "按键", rows))

    def test_the_wheel_is_still_told_apart(self):
        """普攻换到中键上，「锁定」就到了左键上：照平常按只会一直锁定。要看得出来，要拦。"""
        board = Board(owner(), "按键", 1.347)
        frame, rows = board.frame(), gs.rows(board.words())
        y = round(rows["普攻"] * H)
        frame[y - 9:y, 1505:1520] = 252
        frame[y - 7:y - 1, 1510:1515] = (255, 220, 132)
        got = gs.read(frame, board.words(), reader(board), "按键", rows)
        self.assertEqual("mouse_middle", got["普攻"])
        self.assertEqual([("普攻", True)], [(p.name, p.stop) for p in gs.problems(got, (gs.HUNT,))])

    def test_a_tinted_cap_is_not_a_mouse(self):
        """画面偏蓝、颜色调浓了，键帽底下那条淡紫的边也发蓝：那是字母，不是鼠标。"""
        board = Board(owner(), "按键", 1.347)
        frame, rows = board.frame(), gs.rows(board.words())
        y = round(rows["冲刺/闪避"] * H)
        frame[y + 6:y + 10, 1496:1528] = (240, 195, 160)
        self.assertEqual("shift", gs.read(frame, board.words(), reader(board), "按键", rows)["冲刺/闪避"])

    def test_hold_mark_above_the_cap_is_not_a_mouse(self):
        got = look(owner(), "按键", .9)
        self.assertEqual(("t", "t", "q"), tuple(got[name] for name in ("召唤坐骑", "坐骑轮盘", "奇波轮盘")))

    def test_only_whole_rows(self):
        for scroll in np.arange(0., Board(owner(), "按键").longest, .031):
            rows = gs.rows(Board(owner(), "按键", float(scroll)).words())
            self.assertTrue(all(.163 < y < .742 for y in rows.values()))
            self.assertGreaterEqual(len(rows), 7)

    def test_group_titles_and_pictures_have_no_value(self):
        self.assertIn("输入控制", gs.rows(Board(owner(), "控制", .09).words()))
        self.assertNotIn("输入控制", look(owner(), "控制", .09))
        self.assertNotIn("战斗操作", look(owner(), "按键", 1.347))

    def test_what_cannot_be_read_is_left_out_not_guessed(self):
        board = Board(owner(), "按键")
        frame = board.frame()
        rows = gs.rows(board.words())
        for text in ("", "????", "汉字", "Sp"):
            self.assertEqual({}, gs.read(frame, board.words(), lambda part: [NS(name=text)], "按键", rows), text)
        blank = np.full((H, W, 3), 185, np.uint8)                          # 开关、下拉框、滑条都还没画出来
        self.assertEqual({}, gs.read(blank, [], lambda part: [], "其他", {"移动方向视角辅助": .3, "小地图锁定模式": .4, "亮度": .5}))

    def test_a_name_with_one_letter_wrong_still_counts(self):
        rows = gs.rows([Word("空中骑乘快捷搡作", .205, .3), Word("飞行模式提升 高度", .207, .4), Word("向刖移动", .180, .5), Word("设置", .049, .04)])
        self.assertEqual({"空中骑乘快捷操作": .3, "飞行模式提升高度": .4, "向刖移动": .5}, rows)      # 四个字里错一个，说不准是哪一个，不猜

    def test_a_choice_with_one_letter_wrong_still_counts(self):
        board = Board(owner(), "其他")
        frame, words = board.frame(), [Word("锁定万向", word.x, word.y) if word.text == "锁定方向" else word for word in board.words()]
        self.assertEqual("锁定方向", gs.read(frame, words, reader(board), "其他", gs.rows(words))["小地图锁定模式"])


class ScrollTests(unittest.TestCase):
    """往下翻：翻多少、到没到底、按键那一页停在哪。"""

    def test_bottom_is_known_from_how_far_it_moved(self):
        rows = {"甲": .5, "乙": .568, "丙": .64}
        self.assertAlmostEqual(.45, gs.moved(rows, {"乙": .118, "丙": .19, "丁": .3}))
        self.assertAlmostEqual(0., gs.moved(rows, rows))
        self.assertIsNone(gs.moved(rows, {"丁": .3}))

    def test_never_far_enough_to_show_the_shop(self):
        """「普罗米利亚游记」「观测」「商城」一露出来，防氪护栏就会退出去。不管从哪开始、游戏多滚了两成，都不许露出来，而且「地图」一定看得到。"""
        board = Board(owner(), "按键")
        for start in np.arange(0., 2.09, .011):
            for slip in (.85, 1., 1.07, 1.2):
                board.scroll, seen = float(start), set()
                for _ in range(12):
                    rows = {row[1]: y for row, y in board.seen() if row[0] == "key" and .163 < y < .742}
                    seen |= set(rows)
                    if not (pull := gs.reach("按键", rows)):
                        break
                    board.scroll = min(board.longest, board.scroll + pull * slip)
                    self.assertFalse(set(SHOP) & {word.text for word in board.words()}, (start, slip, board.scroll))
                else:
                    self.fail("停不下来")
                self.assertIn("地图", seen, (start, slip))

    def test_one_pull_never_skips_a_row(self):
        for tab in gs.TABS:
            pull = gs.reach(tab, {"甲": .3})
            self.assertTrue(.3 < pull * 1.2 <= .742 - .163, pull)


class ProblemTests(unittest.TestCase):
    """哪几项不对、怎么说、拦不拦。"""

    def whole(self, book):
        """一整套读到的。"""
        def value(kind, _name, now):
            if kind == "key":
                return {"左键": "mouse_left", "右键": "mouse_right"}.get(now) or gs.key_of(now.removeprefix("长按 "))
            return now[0] if kind == "slide" else now
        return {row[1]: value(*row) for rows in book.values() for row in rows if row[0] not in ("head", "picture")}

    def test_the_owner_has_nothing_to_change(self):
        for doing in ((), (gs.RUN,), (gs.EGGS,), (gs.HUNT,)):
            self.assertEqual([], gs.problems(self.whole(owner()), doing))
        self.assertEqual("", gs.tell([]))

    def test_a_player_who_never_touched_the_settings(self):
        """默认的「空中骑乘快捷操作」是连着跳两下，软件按住空格叫不出坐骑：这一条最要紧，不改不开跑。"""
        found = gs.problems(self.whole(stock()), (gs.RUN,))
        self.assertEqual([("空中骑乘快捷操作", "连续跳跃", "长按跳跃", True)], [(p.name, p.now, p.want, p.stop) for p in found if p.stop])
        self.assertEqual({"野外BOSS登场演出", "移动方向视角辅助", "奇波对决邀请"}, {p.name for p in found if not p.stop})
        self.assertIn("设置 → 控制 → 空中骑乘快捷操作", found[0].say)
        self.assertIn("「长按跳跃」", found[0].say)
        text = gs.tell(found)
        self.assertLess(text.index("空中骑乘快捷操作"), text.index("登场演出"), "要先改的写在前面")
        self.assertIn("1 处", text)
        self.assertIn("3 处", text)

    def test_what_stops_a_run(self):
        for name, now, stop in (("小地图锁定模式", "镜头朝向", True), ("柔和镜头", 2, False), ("空中骑乘快捷操作", OFF, True), ("隐藏HUD右侧按键提示", ON, True),
                                ("移动方向视角辅助", ON, False), ("野外BOSS登场演出", ON, False), ("奇波对决邀请", ON, False), ("亮度", 56, False),
                                ("饱和度", 41, False), ("对比度", 60, False), ("镜头水平反转", ON, False)):
            seen = {**self.whole(owner()), name: now}
            (one,) = gs.problems(seen, (gs.RUN,))
            self.assertEqual((name, str(now), stop), (one.name, one.now, one.stop))
            self.assertIn("设置 → ", one.say)
            self.assertIn(one.want, one.say)

    def test_a_value_known_to_be_fine_is_not_a_problem(self):
        """清单里没测过、但说得清没关系的，不提；某一个值才要紧的，只说那一个。"""
        fine = tuple(item._replace(fine=("镜头朝向",)) if item.id == "g.minimap" else item for item in tested.ITEMS)
        with patch.object(tested, "ITEMS", fine):
            self.assertEqual([], gs.problems({"小地图锁定模式": "镜头朝向"}))
            self.assertEqual(1, len(gs.problems({"小地图锁定模式": "乱写的"})))
        seen = self.whole(owner())
        self.assertEqual([], gs.problems({**seen, "伤害跳字": "小"}, (gs.HUNT,)))
        self.assertEqual([], gs.problems({**seen, "伤害跳字": "大"}, (gs.RUN,)))
        (one,) = gs.problems({**seen, "伤害跳字": "大"}, (gs.HUNT,))
        self.assertEqual(("伤害跳字", "大", "中", False), one[:3] + one[4:])
        self.assertIn("血条", one.say)

    def test_catching_has_its_own_settings(self):
        """星结键、准心吸附，只有自动抓的时候才说。单独看设置、只打不抓，都不提。"""
        seen = {**self.whole(owner()), "星结奇波": "h", "星结瞄准模式准心吸附": OFF, "准心吸附强度": "高"}
        for doing in ((), gs.JOBS, (gs.HUNT,)):
            self.assertEqual([], gs.problems(seen, doing), doing)
        self.assertEqual({"星结奇波": True, "星结瞄准模式准心吸附": False, "准心吸附强度": False}, {p.name: p.stop for p in gs.problems(seen, (gs.HUNT, gs.CATCH))})
        self.assertNotIn(gs.CATCH, gs.JOBS)

    def test_only_what_matters_counts_as_unread(self):
        """画质、帧数这些怎样都行的，没看清也不提。"""
        seen = self.whole(owner())
        for name in ("画质", "帧数", "显示模式", "垂直同步", "战斗镜头自动回正", "准心吸附强度", "星结奇波", "隐藏HUD右侧按键提示"):
            seen.pop(name, None)
        self.assertEqual((), gs.missing(seen))
        for name in ("伤害跳字", "索敌方式", "地图"):
            self.assertEqual(1, len(gs.missing({key: value for key, value in seen.items() if key != name})), name)

    def test_not_seen_is_not_wrong(self):
        self.assertEqual([], gs.problems({}))
        self.assertEqual([], gs.problems({"地图": None, "柔和镜头": None}))

    def test_changed_keys_name_the_action_and_the_key(self):
        seen = {**self.whole(owner()), "地图": "n", "普攻": "k", "背包": "i", "交互": "g"}
        found = {p.name: p for p in gs.problems(seen, (gs.RUN,))}
        self.assertEqual({"地图"}, set(found))
        self.assertEqual(("N", "M", True), found["地图"][1:3] + found["地图"][4:])
        for words in ("「地图」", "N", "M", "设置 → 按键"):
            self.assertIn(words, found["地图"].say)
        self.assertEqual({"地图", "交互"}, {p.name for p in gs.problems(seen, (gs.RUN, gs.EGGS))})
        self.assertEqual({"地图", "普攻"}, {p.name for p in gs.problems(seen, (gs.HUNT,))})
        whole = {p.name: p.stop for p in gs.problems(seen)}                  # 单独看设置时全说：背包只有看仓库那些作业才用，不拦
        self.assertEqual({"地图": True, "交互": True, "普攻": True, "背包": False}, whole)
        self.assertIn("鼠标左键", next(p.want for p in gs.problems(seen) if p.name == "普攻"))

    def test_swapped_fight_buttons_are_followed_not_refused(self):
        """玩家把普攻、反制、闪避这三个键互相调换了：软件照着按，不用他改回来。"""
        mine = self.whole(owner())
        left, right, shift = "mouse_left", "mouse_right", "shift"
        self.assertEqual({}, gs.fight_keys(mine))
        self.assertEqual({}, gs.fight_keys({}))
        for (hit, block, dash), want in (((right, left, shift), {"attack": right, "heavy_attack": right, "counter": left}),
                                         ((left, shift, right), {"counter": shift, "dodge": right}),
                                         ((right, shift, left), {"attack": right, "heavy_attack": right, "counter": shift, "dodge": left})):
            seen = {**mine, "普攻": hit, "反制技": block, "冲刺/闪避": dash}
            with self.subTest(seen=(hit, block, dash)):
                self.assertEqual(want, gs.fight_keys(seen))
                for doing in ((gs.HUNT,), (gs.RUN,), ()):
                    self.assertEqual([], gs.problems(seen, doing))
                self.assertEqual(gs.as_tested(mine, (gs.HUNT,)), gs.as_tested(seen, (gs.HUNT,)), "首页那张清单也不能说它不对")

    def test_a_swap_that_does_not_add_up_is_still_refused(self):
        """换到别的键上的、两样撞在一起的、有一样没看清的，按错了就是乱挥，仍旧请他改回来。"""
        mine = {name: key for name, key in self.whole(owner()).items() if name not in gs.FIGHT}
        for keys in (("mouse_right", None, "shift"), ("mouse_right", "k", "shift"), ("mouse_right", "mouse_right", "shift"), ("mouse_middle", "mouse_right", "shift"),
                     ("mouse_right", "mouse_left", None), ("mouse_right", "mouse_left", "k"), ("shift", "mouse_right", "mouse_left"), (None, "shift", "mouse_right")):
            seen = mine | {name: key for name, key in zip(gs.FIGHT, keys) if key}
            with self.subTest(keys=keys):
                self.assertEqual({}, gs.fight_keys(seen))
                self.assertTrue(any(p.name in gs.FIGHT for p in gs.problems(seen, (gs.HUNT,))))

    def test_two_actions_on_one_button_is_a_doubt_not_a_stop(self):
        """游戏里两样不会同一个键：普攻读成右键、反制也是右键（或者没看清），多半是软件看错了。说一声，照跑，照平常的键按。"""
        mine = {name: key for name, key in self.whole(owner()).items() if name not in gs.FIGHT}
        same, unread = {**mine, "普攻": "mouse_right", "反制技": "mouse_right", "冲刺/闪避": "shift"}, {**mine, "普攻": "mouse_right", "冲刺/闪避": "shift"}
        faded = {**mine, "普攻": "0", "反制技": "c", "冲刺/闪避": "shift"}                # 颜色太淡，看不出青色，那只鼠标认成了一个字母
        for seen, doing in ((same, (gs.HUNT,)), (same, (gs.HUNT, gs.CATCH)), (unread, (gs.HUNT,)), (faded, (gs.HUNT,)), (faded, (gs.HUNT, gs.CATCH))):
            found = gs.problems(seen, doing)
            self.assertEqual({"普攻"} | ({"反制技"} if seen is faded else set()), {one.name for one in found})
            self.assertFalse(any(one.stop for one in found), (seen, doing))
            self.assertIn("本来就是鼠标左键的，不用管", next(one.say for one in found if one.name == "普攻"))
            self.assertEqual({}, gs.fight_keys(seen))
        (one,) = gs.problems({**mine, "普攻": "mouse_right", "反制技": "k", "冲刺/闪避": "shift"}, (gs.HUNT,))[:1]
        self.assertEqual(("普攻", True), (one.name, one.stop), "反制真的让开了，普攻就是真的换过")

    def test_a_letter_that_really_took_the_mouse_place_is_a_change(self):
        """普攻换到 Q，游戏会把奇波技能放到左键上：那个 Q 不是看错。左键、右键真的对调了，普攻又认成字母的也一样。"""
        mine = self.whole(owner())
        for change_, doing in (({"普攻": "q", "奇波技能": "mouse_left"}, (gs.HUNT,)), ({"普攻": "c", "角色": "mouse_left"}, (gs.HUNT, gs.CATCH)),
                               ({"普攻": "0", "反制技": "mouse_left"}, (gs.RUN, gs.CATCH)), ({"反制技": "q", "奇波技能": "mouse_right"}, (gs.HUNT,))):
            self.assertTrue(any(one.stop for one in gs.problems({**mine, **change_}, doing)), change_)

    def test_catching_does_not_follow_a_swap(self):
        """投卡按的也是左键，对调以后投卡是哪个键没试过：要自己抓的，还得改回来。"""
        seen = {**self.whole(owner()), "普攻": "mouse_right", "反制技": "mouse_left"}
        for doing, told in (((gs.HUNT, gs.CATCH), ["普攻", "反制技"]), ((gs.RUN, gs.CATCH), ["普攻"])):          # 抓的时候不按反制
            self.assertEqual([(name, True) for name in told], [(p.name, p.stop) for p in gs.problems(seen, doing)])
            self.assertIn("普攻", gs.as_tested(seen, doing)["g.keys"])
            for gone in ("普攻", "反制技"):                                       # 有一样没看清，说不准是不是真的换过：要投卡的不赌
                part = {name: key for name, key in seen.items() if name != gone}
                self.assertEqual([True], [p.stop for p in gs.problems(part, doing)], (doing, gone))

    def test_keys_told_to_the_software_are_respected(self):
        """在「我改过游戏按键」里说过的，就照说的比。"""
        seen = {**self.whole(owner()), "向前移动": "e", "切换角色1": "7"}
        found = {p.name: p for p in gs.problems(seen, (gs.RUN,))}
        self.assertEqual({"向前移动", "切换角色"}, set(found))
        self.assertIn("我改过游戏按键", found["向前移动"].say)
        self.assertIn("我改过游戏按键", found["切换角色"].say)
        self.assertEqual([], gs.problems(seen, (gs.RUN,), {"前进键": "e", "切人键": "7,2,3"}))
        self.assertEqual([], gs.problems(self.whole(owner()), (gs.RUN,), {"切人键": "1,2"}), "只轮两个人，不算错")
        self.assertEqual({"向前移动"}, {p.name for p in gs.problems(self.whole(owner()), (gs.RUN,), {"前进键": "e"})})

    def test_look_alike_letters_are_not_a_change(self):
        """单个字母偶尔认成长得像的数字，不能因为这个拦着不让跑。"""
        seen = {**self.whole(owner()), "召唤/收起奇波": "2", "切换角色1": "i", "向后移动": "5"}
        self.assertEqual([], gs.problems(seen, (gs.RUN,)))

    def test_mount_shortcut_must_match_how_the_software_calls_it(self):
        seen = self.whole(stock())
        name = "空中骑乘快捷操作"
        self.assertFalse([p for p in gs.problems(seen, (gs.RUN,), {"骑乘方式": "不骑乘"}) if p.name == name])
        for ride in ("长按空格", "连续跳跃"):                         # 软件那边开跑时一律改回「长按空格」：两边都是「连续跳跃」的也要拦
            (one,) = [p for p in gs.problems(seen, (gs.RUN,), {"骑乘方式": ride}) if p.name == name]
            self.assertEqual((True, "长按跳跃"), (one.stop, one.want))
            self.assertEqual([], gs.problems(self.whole(owner()), (gs.RUN,), {"骑乘方式": ride}))

    def test_sensitivity_is_only_noted_down(self):
        """转头快慢由量转速的那一套（camera_rate）照读到的重新量，不叫用户改手感。没看清倒是要说：那边会照旧用以前量的。"""
        seen = {**self.whole(owner()), "镜头灵敏度": 8}
        self.assertEqual([], gs.problems(seen))
        del seen["镜头灵敏度"]
        self.assertEqual(1, len(gs.missing(seen)))
        self.assertIn("镜头灵敏度", gs.missing(seen)[0])

    def test_aiming_only_matters_in_a_fight(self):
        seen = {**self.whole(owner()), "索敌方式": "移动方向优先"}
        self.assertEqual([], gs.problems(seen, (gs.RUN,)))
        self.assertEqual([("索敌方式", False)], [(p.name, p.stop) for p in gs.problems(seen, (gs.HUNT,))])

    def test_every_sentence_is_plain_and_gets_through_unchanged(self):
        """这些话会经过首页那一层翻译：碰上它认得的字眼会被换成别的事。"""
        seen = {**dict.fromkeys(gs.KEYS, "0"), **{rule.name: "?" for rule in gs.RULES}, "切换角色1": "8", "切换角色2": "8", "切换角色3": "8"}
        found = gs.problems(seen)
        self.assertGreater(len(found), 30)
        for text, kind in (*((p.say, "other") for p in found), (gs.tell(found), "setting"), *((one, "other") for one in gs.missing({}))):
            self.assertEqual((kind, text), (classify(text), plain(text)))
            self.assertNotRegex(text, r"\b[a-z_]{3,}|None|\{|\}")

    def test_keys_are_the_ones_the_software_really_presses(self):
        """这张表和场景表、战斗的键位表各写了一份，改一处要跟着改。"""
        for name, action in (("菜单/退出", "back"), ("地图", "map"), ("背包", "bag"), ("角色", "hero"), ("编队", "team"), ("奇波小屋", "kibo"), ("召唤坐骑", "mount"),
                             ("交互", "talk")):
            self.assertEqual(scenes.KEYS[action][0], gs.KEYS[name][0], name)
        for name, action in (("普攻", "attack"), ("反制技", "counter"), ("冲刺/闪避", "dodge"), ("星鸣技", "skill"), ("星决技", "ultimate"), ("奇波技能", "command_kibo"),
                             ("向前移动", "forward"), ("向后移动", "back"), ("向左移动", "left"), ("向右移动", "right")):
            self.assertEqual(play.KEYS[action][0], gs.KEYS[name][0], name)


class KeepTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "game_settings.json"

    def test_missing_and_broken_files_count_as_never_read(self):
        self.assertEqual({}, gs.load(self.path))
        for text in ("{坏的", "[]", '{"at": "x"}', '{"settings": 3}'):
            self.path.write_text(text, encoding="utf-8")
            with self.assertLogs(gs.logger, "WARNING"):
                self.assertEqual({}, gs.load(self.path))
        self.path.write_text('{"at": "x", "settings": {"镜头灵敏度": 5}}', encoding="utf-8")
        self.assertEqual({"镜头灵敏度": 5}, gs.load(self.path))

    def test_what_is_kept_says_when_and_whose(self):
        self.assertEqual(("", "", {}), gs.last(self.path))
        with patch.object(gs, "FILE", self.path):
            gs.save({"镜头灵敏度": 5}, "aaaa1111")
        at, who, seen = gs.last(self.path)
        self.assertRegex(at, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual(("aaaa1111", {"镜头灵敏度": 5}), (who, seen))
        self.assertEqual({"镜头灵敏度": 5}, gs.load(self.path))
        self.path.write_text('{"at": "x", "settings": {"镜头灵敏度": 5}}', encoding="utf-8")
        self.assertEqual(("x", "", {"镜头灵敏度": 5}), gs.last(self.path), "以前存的没写是哪个号")
        self.path.write_text("{坏的", encoding="utf-8")
        with self.assertLogs(gs.logger, "WARNING"):
            self.assertEqual(("", "", {}), gs.last(self.path))

    def test_changes_since_last_time(self):
        old, new = {"镜头灵敏度": 5, "地图": "m", "亮度": 50}, {"镜头灵敏度": 8, "地图": "m", "柔和镜头": 0}
        self.assertEqual(["镜头灵敏度 5 → 8"], gs.changes(old, new))          # 上次没看到的、这次没看到的都不算变


class Game(FakeHands):
    """假的游戏和作业的手：大世界、主菜单、设置页。点到别的地方、露出付费的字，当场就报错或者退出去，和真的护栏一样。"""

    def __init__(self, book, slip=1.07, **more):
        super().__init__()
        self.board, self.place, self.slip, self.visited = Board(book), "world", slip, []
        self.deaf, self.wrong_tab, self.frozen, self.guard = 0, 0, 0, True
        self.__dict__.update(more)

    # ---- 眼睛 ----

    def look(self):
        return world() if self.place == "world" else real("主菜单") if self.place == "menu" else Look(tuple(self.board.words()))

    def picture(self):
        if self.frozen:                                    # 画面静止时截图接口会有几回不给新的
            self.frozen -= 1
            return self.frame
        self.frame = self.board.frame() if self.place == "settings" else menu() if self.place == "menu" else np.zeros((H, W, 3), np.uint8)
        return self.frame

    def boxes(self, part):
        return reader(self.board)(part) if self.place == "settings" else []

    # ---- 手 ----

    def key(self, name, hold=.05):
        super().key(name, hold)
        if name != "esc":
            raise AssertionError(f"按了 {name}")
        self.place = {"world": "menu", "menu": "world", "settings": "menu"}[self.place]

    def spot(self, x, y, what=""):
        super().spot(x, y, what)
        if self.deaf:
            self.deaf -= 1
            return
        if self.place == "menu" and abs(x - GEAR[0]) < .01 and abs(y - GEAR[1]) < .012:
            self.place = "settings"
            return
        if self.place != "settings" or abs(y - .911) > .015:
            raise AssertionError(f"点到了不该点的地方：{x:.3f}, {y:.3f}")
        now = pages.SETTING_TABS.index(self.board.tab)
        i = next(i for i in range(7) if abs(x - (.2323 + .0732 * i + .0890 * (i > now))) < .008)
        if pages.SETTING_TABS[i] not in self.board.book:
            raise AssertionError(f"点进了「{pages.SETTING_TABS[i]}」")
        if self.wrong_tab:
            self.wrong_tab -= 1
            return
        self.board.tab, self.board.scroll = pages.SETTING_TABS[i], 0.
        self.visited.append(self.board.tab)

    def pull(self, start, end, what=""):
        super().pull(start, end, what)
        if self.place != "settings" or not (start[0] == end[0] == .3 and all(.15 < y < .76 for y in (start[1], end[1]))):
            raise AssertionError(f"拖的地方不对：{start} {end}")                    # 滑条、开关都在右半边，下面两个按钮在 .78 以下
        self.board.scroll = min(self.board.longest, max(0., self.board.scroll + (start[1] - end[1]) * self.slip))
        if self.guard and (shop := [word.text for word in self.board.words() if word.text in SHOP]):
            self.place = "menu"                            # 真的护栏看到付费的字就按 Esc 退出去，再说停下
            raise work.Halted(f"检测到「{shop[0]}」，已发送 Esc，先停下了。")

    def aside(self):
        raise AssertionError("不用挪鼠标")


def menu():
    """主菜单左上角那一排图标，只画齿轮和信封。"""
    image = np.full((H, W, 3), 60, np.uint8)
    for (x, y), wide, high in ((GEAR, 40, 31), (ENVELOPE, 30, 23)):
        left, top = round(x * W - wide / 2), round(y * H - high / 2)
        cv2.ellipse(image, (round(x * W), round(y * H)), (wide // 2 - 1, high // 2 - 1), 0, 0, 360, (245, 240, 238), 3)
        image[top:top + high, left + wide // 2 - 2:left + wide // 2 + 2] = image[top + high // 2, left:left + wide] = 240
        image[top + high // 2, left:left + wide] = 240
    return image


class ErrandTests(unittest.TestCase):
    """整套走一遍：进设置页、四页看完、退回大世界。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.file = Path(stack.enter_context(TemporaryDirectory())) / "game_settings.json"
        stack.enter_context(patch.object(gs, "FILE", self.file))
        stack.enter_context(patch.object(work.account, "at", lambda: NS(tag="aaaa1111")))

    def go(self, book=None, **more):
        self.game = Game(book or owner(), **more)
        return work.begin("settings", self.game, self.game.__dict__.pop("options", {}))

    def test_reads_all_four_pages_and_comes_back(self):
        got = self.go()
        self.assertTrue(got.ok, got.text)
        self.assertEqual("world", self.game.place)
        self.assertEqual(["按键", "图像", "其他"], self.game.visited)
        for name, now in (("镜头灵敏度", 5), ("柔和镜头", 0), ("空中骑乘快捷操作", "长按跳跃"), ("向前移动", "w"), ("普攻", "mouse_left"), ("地图", "m"), ("亮度", 50),
                          ("小地图锁定模式", "锁定方向"), ("移动方向视角辅助", OFF)):
            self.assertEqual(now, got.value[name], name)
        self.assertEqual((), got.missing)
        self.assertIn("没有要改的", got.text)
        saved = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertRegex(saved["at"], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertEqual((got.value, "aaaa1111"), (saved["settings"], saved["who"]))
        self.assertLess(sum(one[0] == "pull" for one in self.game.sent if isinstance(one, tuple)), 10)

    def test_a_swap_is_mentioned(self):
        book = owner()
        change(book, "普攻", "右键")
        change(book, "反制技", "左键")
        self.assertIn("打架的键换过：普攻是鼠标右键、反制技是鼠标左键", self.go(book).text)

    def test_the_default_player_is_told_what_to_change(self):
        got = self.go(stock())
        self.assertTrue(got.ok)
        self.assertIn("设置 → 控制 → 空中骑乘快捷操作", got.text)
        self.assertEqual("连续跳跃", got.value["空中骑乘快捷操作"])

    def test_works_however_far_a_pull_really_scrolls(self):
        for slip in (.85, 1., 1.2):
            got = self.go(slip=slip)
            self.assertTrue(got.ok, (slip, got.text))
            self.assertEqual((), got.missing, slip)

    def test_starts_from_any_page(self):
        """设置页一打开默认在「控制」，万一不是，也先认清现在是哪个再点。"""
        self.game = Game(owner())
        self.game.board.tab = "其他"
        got = work.begin("settings", self.game, {})
        self.assertTrue(got.ok, got.text)
        self.assertEqual(["控制", "按键", "图像", "其他"], self.game.visited)

    def test_whole_goes_to_the_bottom(self):
        got = self.go(options={"whole": True})
        self.assertTrue(got.ok)
        self.assertEqual((100, 20, 8), tuple(got.value[name] for name in ("角色技能不透明度", "友方技能不透明度", "同屏人数")))
        self.assertNotIn("商城", got.value)

    def test_a_controller_adds_more_rows(self):
        book = owner()
        book["控制"] += [("head", "控制器设置"), slide("手柄震动强度", 3, 0, 5), switch("镜头水平反转", OFF), switch("镜头垂直反转", OFF), switch("隐藏HUD右侧按键提示", ON)]
        got = self.go(book)
        self.assertEqual(ON, got.value["隐藏HUD右侧按键提示"])
        self.assertIn("隐藏HUD右侧按键提示", got.text)

    def test_a_click_or_a_picture_that_gets_lost(self):
        for more in (dict(deaf=1), dict(wrong_tab=1), dict(frozen=5)):
            got = self.go(**more)
            self.assertTrue(got.ok, (more, got.text))
            self.assertEqual((), got.missing)
        self.file.unlink()
        got = self.go(deaf=99)
        self.assertEqual((False, "world"), (got.ok, self.game.place), "点不开就回大世界，说没成")
        self.assertIn("设置", got.text)
        self.assertFalse(self.file.exists())

    def test_the_shop_showing_up_ends_it_without_harm(self):
        """哪天游戏把「商城」挪到前面去了：护栏照样拦，软件回到大世界，说没读成。"""
        book = owner()
        book["按键"].insert(12, key("商城", "F6"))
        got = self.go(book)
        self.assertFalse(got.ok)
        self.assertIn("商城", got.text)
        self.assertEqual("world", self.game.place)
        self.assertFalse(self.file.exists())

    def test_another_picture_in_the_middle_stops_the_pulling(self):
        """翻到一半画面换了：不知道那是什么，不能接着拖。"""
        self.game = Game(owner())
        pull = self.game.pull

        def lost(*args):
            pull(*args)
            self.game.place = "menu"
        self.game.pull = lost
        got = work.begin("settings", self.game, {})
        self.assertFalse(got.ok)
        self.assertIn("控制", got.text)
        self.assertEqual(1, sum(one[0] == "pull" for one in self.game.sent if isinstance(one, tuple)))
        self.assertEqual("world", self.game.place)
        self.assertFalse(self.file.exists())

    def test_no_gear_no_click(self):
        with patch.object(pages, "gear", return_value=None):
            got = self.go()
        self.assertFalse(got.ok)
        self.assertFalse([one for one in self.game.sent if one[0] == "spot"])
        self.assertEqual("world", self.game.place)

    def test_stopping_does_not_press_anything_more(self):
        self.game = Game(owner())
        self.game.pull = Mock(side_effect=work.Halted("已经停下了：你点了停止，或者别的任务要用游戏。"))
        self.game.look = Mock(side_effect=[world()] * 6 + [real("主菜单")] * 6 + [work.Halted("已经停下了。")] * 9)
        got = work.begin("settings", self.game, {})
        self.assertFalse(got.ok)
        self.assertEqual([("key", "esc")], [one for one in self.game.sent if one[0] == "key"])

    def test_unreadable_rows_are_listed(self):
        book = owner()
        change(book, "地图", "汉字")
        got = self.go(book)
        self.assertTrue(got.ok)
        self.assertEqual(1, len(got.missing))
        self.assertIn("地图", got.missing[0])
        self.assertNotIn("地图", got.value)

    def test_changes_go_to_the_log(self):
        self.go()
        book = owner()
        change(book, "镜头灵敏度", 8)
        with self.assertLogs(work.logger, "INFO") as logs:
            self.go(book)
        self.assertTrue([line for line in logs.output if "镜头灵敏度 5 → 8" in line])

    def test_it_only_looks(self):
        kind = work.KINDS["settings"]
        self.assertFalse(kind.changes)
        self.assertLess(kind.minutes, 2)


def fit(**config):
    """跑图任务，只有核对设置用得着的几样。"""
    task = KiboRouteTask.__new__(KiboRouteTask)
    task.config = {gs.SWITCH: True, "我已了解键鼠模拟的封号风险": True, **config}
    vars(task).update(_child="助手", _child_readonly=True, cache="旧画面", _game_lang="zh-CN", enabled=True, _stall=NS(fired=False, stopped=False, beat=Mock()))
    task.log_info, task.info_set = Mock(), Mock()
    return task


class BeforeRunTests(unittest.TestCase):
    """跑图、捡蛋、打群落开头：同一次开游戏只看一回，不对就不开跑，没看成就照跑。"""

    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.window = {"session": 3, "hwnd": 111}
        stack.enter_context(patch("ok.og", NS(device_manager=NS(hwnd_window=NS(info=lambda refresh=False: self.window)))))
        self.tag = "aaaa1111"
        stack.enter_context(patch.object(module.account, "at", lambda: NS(tag=self.tag)))
        self.notes = tested.Notes(Path(stack.enter_context(TemporaryDirectory())) / "tested.json")
        stack.enter_context(patch.object(tested, "notes", lambda: self.notes))
        self.seen = {"空中骑乘快捷操作": "长按跳跃", "小地图锁定模式": "锁定方向"}
        self.did, self.lent = [], []
        self.back = work.Report(True, "已经在大世界里了。")
        self.report = None
        stack.enter_context(patch.object(work, "begin", self.begin))
        stack.enter_context(patch.object(work, "Shots", lambda name: NS(add=Mock())))

    def begin(self, name, hands, options):
        self.did.append(name)
        self.lent.append((hands.task._ai_child, hands.task._child_readonly, hands.task.allow_paid, hands.task.held))
        return self.back if name == "world" else self.report or work.Report(True, "看完了", self.seen)

    def said(self, task):
        return "\n".join(str(call.args[0]) for call in task.log_info.call_args_list)

    def loud(self, task):
        return [str(call.args[0]) for call in task.log_info.call_args_list if call.kwargs.get("notify")]

    def test_fine_settings_are_read_once_per_game_and_account(self):
        task = fit()
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertTrue(task._settings_fit((gs.EGGS,)))
        self.assertEqual(["settings"], self.did)
        self.assertEqual([], self.loud(task))
        self.window = {"session": 3, "hwnd": 222}                             # 游戏重开过
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.tag = "bbbb2222"                                                # 换了号
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(["settings"] * 3, self.did)

    def own(self):
        """自己的桌面：没有助手，窗口也没有 info 这一问。"""
        self.enterContext(patch("ok.og", NS(device_manager=NS(hwnd_window=NS(hwnd=111)))))
        task = fit()
        task._child = None
        return task

    def test_on_his_own_desktop_it_can_be_shut_again(self):
        self.assertTrue(tested.DESK, "2026-12-25 实机过了")
        self.enterContext(patch.object(tested, "DESK", False))
        task = self.own()
        self.assertTrue(task._own_settings((gs.RUN,)))
        self.assertEqual([], self.did)
        task.log_info.assert_not_called()
        self.assertTrue(task._own_settings((gs.HUNT,)))
        self.assertIn("默认的键", self.said(task))
        self.assertEqual([], self.did)

    def test_on_his_own_desktop_once_it_is_proven(self):
        """打开以后：同一次开的游戏只看一回，照窗口号认；说话不提后台桌面。"""
        task = self.own()
        with patch.object(tested, "DESK", True):
            self.assertTrue(task._own_settings((gs.RUN,)))
            self.assertTrue(task._own_settings((gs.RUN,)))
            self.assertEqual((["settings"], (None, 111, "aaaa1111")), (self.did, task._settings_seen[0]))
            task._settings_seen = None
            problems = [NS(stop=True, name="小地图锁定模式", say="改成锁定方向", value="", act="stop")]
            with patch.object(gs, "problems", return_value=problems), patch.object(gs, "tell", return_value="请改"):
                self.assertFalse(task._own_settings((gs.RUN,)))
        self.assertNotIn("后台桌面", self.said(task))

    def test_the_account_recognised_on_the_way_is_the_one_that_counts(self):
        """作业开头会认一遍现在是哪个号（见 work.begin）：头一回用、刚换过号的，看之前和看之后写的不是同一个。"""
        task, self.tag = fit(), ""

        def begin(*args):
            self.tag = "cccc3333"
            return self.begin(*args)
        with patch.object(work, "begin", begin):
            self.assertTrue(task._settings_fit((gs.RUN,)))
            self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(["settings"], self.did)

    def test_borrows_the_guarded_exit_and_gives_it_back(self):
        task = fit()
        task._settings_fit((gs.RUN,))
        self.assertEqual([("助手", False, False, set())], self.lent)
        self.assertEqual((True, "旧画面"), (task._child_readonly, task.cache))
        self.assertNotIn("_ai_child", vars(task))
        self.assertNotIn("allow_paid", vars(task))

    def test_a_blocker_stops_the_run_until_it_is_fixed(self):
        task = fit()
        self.seen = {"空中骑乘快捷操作": "连续跳跃", "移动方向视角辅助": ON}
        self.assertFalse(task._settings_fit((gs.RUN,)))
        (text,) = self.loud(task)
        self.assertIn("设置 → 控制 → 空中骑乘快捷操作", text)
        self.assertIn("移动方向视角辅助", text)
        self.assertEqual(("setting", text), (classify(text), plain(text)))
        self.seen = {"空中骑乘快捷操作": "长按跳跃"}                              # 改好了再点开始：要重新看，不能拿刚才的说事
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(["settings"] * 2, self.did)

    def test_swapped_fight_buttons_do_not_stop_a_hunt(self):
        task = fit()
        self.seen = {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual([], self.loud(task), "照着按就行，不用弹出来")
        self.assertIn("普攻是鼠标右键、反制技是鼠标左键", self.said(task))
        task.log_info.reset_mock()
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertNotIn("普攻", self.said(task), "不打架的不用提")
        self.assertFalse(task._settings_fit((gs.HUNT, gs.CATCH)))
        self.assertIn("改回 鼠标左键", self.loud(task)[-1])

    def test_a_reread_that_fails_keeps_what_was_seen_this_game(self):
        """照着换过的键打过一回，再打时没看成、没看清：照这次开游戏时看到的按，说一声；下一回还要重看。"""
        task = fit()
        swapped = {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        self.seen = swapped
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        want = gs.fight_keys(swapped)
        for self.report in (work.Report(False, "没能打开游戏的设置。"), work.Report(True, "看完了", {"普攻": "mouse_right"})):
            task.log_info.reset_mock()
            self.assertTrue(task._settings_fit((gs.HUNT,)))
            self.assertEqual(want, gs.fight_keys(task._settings_now))
            self.assertIn("照上次看到的按", self.loud(task)[0])
        self.report, self.seen = None, {"普攻": "mouse_left", "反制技": "mouse_right", "冲刺/闪避": "shift"}
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual({}, gs.fight_keys(task._settings_now))
        self.assertEqual(4, self.did.count("settings"))

    def test_what_was_read_this_time_beats_what_was_read_before(self):
        """拦下来以后他改回去了，重看时只有闪避没看清：看清的那两样说了算，不能又说他没改。"""
        swapped = {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        for doing in ((gs.HUNT, gs.CATCH), (gs.HUNT,)):
            task, self.seen = fit(), swapped
            self.assertEqual(gs.CATCH not in doing, task._settings_fit(doing))
            self.seen = {"普攻": "mouse_left", "反制技": "mouse_right"}
            self.assertTrue(task._settings_fit(doing))
            self.assertEqual({}, gs.fight_keys(task._settings_now))
        task, self.seen = fit(), swapped
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.seen = {"普攻": "mouse_middle", "冲刺/闪避": "shift"}
        self.assertFalse(task._settings_fit((gs.HUNT,)), "又换到中键上了")

    def test_a_refusal_stands_until_the_page_says_otherwise(self):
        """说过要改的，再点一次开始时设置页没打开：不能就这么放过去投卡。话里也不能又说照常开跑。"""
        task = fit()
        self.seen = {"普攻": "mouse_right", "冲刺/闪避": "shift"}
        self.assertFalse(task._settings_fit((gs.HUNT, gs.CATCH)))
        task.log_info.reset_mock()
        self.report = work.Report(False, "没能打开游戏的设置。")
        self.assertFalse(task._settings_fit((gs.HUNT, gs.CATCH)))
        self.assertNotIn("照常开跑", self.said(task))
        (text,) = self.loud(task)
        self.assertIn("说的是上次看到的", text)
        self.assertEqual("setting", classify(text))

    def test_a_failed_look_lifts_no_refusal(self):
        """拦过的，不管是哪一项、靠哪一行认出来的，没看到改好以前都还拦。"""
        for first, second, doing in (({"普攻": "q", "奇波技能": "mouse_left", "反制技": "mouse_right", "冲刺/闪避": "shift"}, None, (gs.HUNT,)),
                                     ({"普攻": "q", "奇波技能": "mouse_left", "反制技": "mouse_right", "冲刺/闪避": "shift"}, {"普攻": "q"}, (gs.HUNT, gs.CATCH)),
                                     ({"普攻": "k", "冲刺/闪避": "shift"}, {"反制技": "mouse_right", "冲刺/闪避": "shift"}, (gs.HUNT,)),
                                     ({"召唤坐骑": "k"}, None, (gs.RUN,)),
                                     ({"切换角色1": "x", "切换角色2": "2", "切换角色3": "3"}, {"切换角色2": "2", "切换角色3": "3"}, (gs.RUN,)),
                                     ({"普攻": "k", "反制技": "mouse_left", "冲刺/闪避": "shift"}, {"反制技": "mouse_right"}, (gs.HUNT,))):
            task, self.report, self.seen = fit(), None, first
            self.assertFalse(task._settings_fit(doing))
            self.report, self.seen = None if second else work.Report(False, "没能打开游戏的设置。"), second
            self.assertFalse(task._settings_fit(doing), (first, second))
            self.assertEqual("普攻" not in (second or {}), "说的是上次看到的" in self.loud(task)[-1], "这回自己看到的就不这么说")
            self.report, self.seen = None, {**{name: name[-1] if name in gs.SWAPS else gs.KEYS[name][0] for name in first}, "反制技": "mouse_right"}
            self.assertTrue(task._settings_fit(doing), "看到改好了就放行")

    def test_a_row_that_went_away_with_the_controller_is_not_kept(self):
        """接着手柄才有的那一行：拔了手柄，页上就没有了，不能还照上次的拦。整页没看成的不算。"""
        task, self.seen = fit(), {"隐藏HUD右侧按键提示": ON}
        self.assertFalse(task._settings_fit((gs.RUN,)))
        self.report = work.Report(False, "没能打开游戏的设置。")
        self.assertFalse(task._settings_fit((gs.RUN,)))
        self.report, self.seen = None, {"地图": "m"}
        self.assertTrue(task._settings_fit((gs.RUN,)))

    def test_what_was_seen_earlier_is_not_told_as_new(self):
        """建议改的他改了，再看时没看成：不再照上次的说一遍。不知道是哪个窗口的，一样都不留。"""
        task, self.seen = fit(), {"移动方向视角辅助": ON}
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.notes.look_again(True)
        self.report = work.Report(False, "没能打开游戏的设置。")
        task.log_info.reset_mock()
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertNotIn("移动方向视角辅助", self.said(task))
        self.window, self.report, self.seen = {}, None, {"召唤坐骑": "k"}
        self.assertFalse(task._settings_fit((gs.RUN,)))
        self.report = work.Report(False, "没能打开游戏的设置。")
        self.assertTrue(task._settings_fit((gs.RUN,)))

    def test_a_doubt_about_a_fight_key_is_said_even_when_it_is_old(self):
        """要投卡的拦过一回，他改成不投卡再点，设置页没打开：可以打，但是要说反制上次看到的是左键。"""
        task, self.seen = fit(), {"反制技": "mouse_left", "冲刺/闪避": "shift"}
        self.assertFalse(task._settings_fit((gs.HUNT, gs.CATCH)))
        self.report = work.Report(False, "没能打开游戏的设置。")
        task.log_info.reset_mock()
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        (text,) = self.loud(task)
        for words in ("「反制技」", "上次看到的"):
            self.assertIn(words, text)

    def test_filled_in_keys_do_not_count_as_read(self):
        """第一回都是默认的，后来他换了，重看时没看清：下一回开打还要看，不能一直当成默认的。"""
        plain, swapped = {name: gs.KEYS[name][0] for name in gs.FIGHT}, {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        task, self.seen = fit(), plain
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual(1, self.did.count("settings"))
        self.notes.look_again(True)
        self.seen = {"冲刺/闪避": "shift"}
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.seen = swapped
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual("mouse_right", gs.fight_keys(task._settings_now)["attack"])

    def test_keys_not_read_are_looked_at_again_before_the_next_hunt(self):
        task = fit()
        self.report = work.Report(False, "没能打开游戏的设置。")
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.report, self.seen = None, {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual("mouse_right", gs.fight_keys(task._settings_now)["attack"])
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(2, self.did.count("settings"), "跑图不按这几个键，不为它们重看")

    def test_a_swap_undone_between_two_hunts_is_seen(self):
        """照着换过的键打过一回，他又在游戏里改回去了：同一次开的游戏，再打也要重新看，不能照旧的按。"""
        task = fit()
        self.seen = {"普攻": "mouse_right", "反制技": "mouse_left", "冲刺/闪避": "shift"}
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.seen = {"普攻": "mouse_left", "反制技": "mouse_right", "冲刺/闪避": "shift"}
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual({}, gs.fight_keys(task._settings_now))
        self.assertTrue(task._settings_fit((gs.HUNT,)))
        self.assertEqual(["settings"] * 2, self.did, "没换过的，同一次开的游戏还是只看一回")

    def test_a_hint_is_said_once_and_the_run_goes_on(self):
        task = fit()
        self.seen = {"奇波对决邀请": ON}
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(1, len(self.loud(task)))

    def test_another_job_is_judged_by_what_was_already_read(self):
        """跑图时看过一遍，接着去捡蛋：不用再看，但是捡蛋才用的键改过了，照样要拦。"""
        task = fit()
        self.seen = {"交互": "g"}
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertFalse(task._settings_fit((gs.EGGS,)))
        self.assertIn("交互", self.loud(task)[-1])

    def test_not_read_means_run_anyway(self):
        task = fit()
        self.report = work.Report(False, "没能打开游戏的设置。")
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(["settings", "world"], self.did)
        self.assertIn("没能打开游戏的设置", self.said(task))
        self.assertEqual([], self.loud(task))
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertEqual(["settings", "world"], self.did, "同一次开游戏里不反复试")

    def test_stuck_outside_the_world_is_not_a_place_to_run_from(self):
        task = fit()
        self.report, self.back = work.Report(False, "没读成。"), work.Report(False, "游戏里开着一个页面。请按 Esc 关掉它。")
        self.assertFalse(task._settings_fit((gs.RUN,)))
        self.assertEqual("还没开跑。游戏里开着一个页面。请按 Esc 关掉它。", self.loud(task)[-1])

    def test_turned_off_foreign_or_stopped(self):
        for task in (fit(**{gs.SWITCH: False}), fit(**{gs.SWITCH: None})):
            self.assertTrue(task._settings_fit((gs.RUN,)))
        foreign = fit()
        foreign._game_lang = "ja"
        self.assertTrue(foreign._settings_fit((gs.RUN,)))
        self.assertEqual([], self.did)
        stopped = fit()
        self.report = work.Report(False, "已经停下了。")
        stopped._stall.fired = True
        self.assertFalse(stopped._settings_fit((gs.RUN,)))
        self.assertEqual([], self.loud(stopped))
        self.assertNotIn("world", self.did)

    def test_unknown_window_is_read_again(self):
        self.window = {}
        task = fit()
        task._settings_fit((gs.RUN,))
        task._settings_fit((gs.RUN,))
        self.assertEqual(["settings"] * 2, self.did)

    def test_a_broken_screenshot_does_not_kill_the_run(self):
        from ok.task.exceptions import CaptureException
        task = fit()
        with patch.object(work, "begin", side_effect=[CaptureException("截不到"), work.Report(True, "回来了")]):
            self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertTrue(task._child_readonly)

    def test_the_switch_is_on_by_default_and_tucked_away(self):
        import inspect
        source = inspect.getsource(KiboRouteTask.__init__)
        self.assertIn("game_settings.SWITCH: True", source)
        self.assertNotIn(gs.SWITCH, KiboRouteTask.BASIC_SETTINGS)
        run = inspect.getsource(KiboRouteTask._run_route)
        self.assertLess(run.index("self._start_child()"), run.index("_settings_fit("))
        self.assertLess(run.index("_settings_fit("), run.index("RunRecorder()"))


class ChainTests(unittest.TestCase):
    """开跑前那一步、作业、手、查付费的出口连起来走一遍。假的只有画面、认字和后台桌面那头的助手。"""

    def start(self, book):
        stack, task = self.enterContext(ExitStack()), fit()
        self.game, self.sent, self.clock = game, sent, _ = Game(book, guard=False), [], 0.

        def rest(seconds):
            self.clock += seconds

        def rows(part, cls):
            return [[([(b.x, b.y), (b.x + b.width, b.y), (b.x + b.width, b.y + b.height), (b.x, b.y + b.height)], (b.name, .99)) for b in game.boxes(part)]]

        def call(name, **a):
            sent.append(name)
            if name == "tap":
                game.key(a["key"], a["seconds"])
            elif name == "click":
                game.spot(a["x"], a["y"])
            else:
                game.pull((a["x1"], a["y1"]), (a["x2"], a["y2"]))
            return {"ok": True, "held_seconds": a.get("seconds")}
        for one in (patch.object(gs, "FILE", Path(stack.enter_context(TemporaryDirectory())) / "game_settings.json"),
                    patch.object(work, "Shots", lambda name: NS(add=Mock())), patch.object(module.account, "at", lambda: NS(tag="aaaa1111")),
                    patch.object(tested, "notes", Mock(return_value=tested.Notes(Path(stack.enter_context(TemporaryDirectory())) / "tested.json"))),
                    patch("ok.og", NS(device_manager=NS(hwnd_window=NS(info=lambda refresh=False: {"session": 3, "hwnd": 111})))),
                    patch.object(control, "time", NS(monotonic=lambda: self.clock, sleep=rest)),
                    patch.object(control, "look_at", lambda task, frame, boxes: game.look())):
            stack.enter_context(one)
        vars(task).update(_child=NS(call=call), _enabled=True, _executor=NS(
            next_frame=lambda time_out=6: game.picture(), ocr_lib=lambda name: NS(ocr=rows), exit_event=NS(is_set=lambda: False)))
        task.ocr = lambda frame: [NS(name=word.text, x=(word.x or .5) * W - 10, y=(word.y or .5) * H - 10, width=20, height=20) for word in game.look().words]
        return task

    def test_there_and_back(self):
        task = self.start(owner())
        self.assertTrue(task._settings_fit((gs.RUN,)), task.log_info.call_args_list)
        self.assertEqual("world", self.game.place)
        self.assertEqual({"tap", "click", "drag"}, set(self.sent))
        self.assertEqual((5, "长按跳跃", "m"), tuple(task._settings_seen[1][name] for name in ("镜头灵敏度", "空中骑乘快捷操作", "地图")))      # 量转速的从这里取灵敏度
        self.assertTrue(task._child_readonly)
        self.assertNotIn("_ai_child", vars(task))

    def test_the_shop_is_caught_by_the_real_guard(self):
        book = owner()
        book["按键"].insert(12, key("商城", "F6"))
        task = self.start(book)
        self.assertTrue(task._settings_fit((gs.RUN,)))
        self.assertIn("商城", str(task.log_info.call_args_list))
        self.assertEqual(("world", {}), (self.game.place, task._settings_seen[1]))

    def test_nothing_is_sent_after_the_user_stops(self):
        task = self.start(owner())
        call = task._child.call

        def until(name, **a):
            if len(self.sent) == 4:
                task._enabled = False
            return call(name, **a)
        task._child.call = until
        self.assertFalse(task._settings_fit((gs.RUN,)))
        self.assertEqual(5, len(self.sent))
        self.assertTrue(task._child_readonly)


@unittest.skipUnless(SHOTS.exists(), "这台电脑上没有设置页的真图")
class RealPictureTests(unittest.TestCase):
    """真图上只看像素的那几样：齿轮、开关、圆钮、鼠标图标。不认字，几秒钟。"""

    def load(self, name):
        return cv2.imdecode(np.fromfile(SHOTS / f"{name}.png", np.uint8), cv2.IMREAD_COLOR)

    def test_gear(self):
        x, y = pages.gear(self.load("menu"))
        self.assertAlmostEqual(.0961, x, delta=.002)
        self.assertAlmostEqual(.107, y, delta=.003)
        self.assertIsNone(pages.gear(self.load("控制_1")))

    def test_switches_and_knobs(self):
        got = gs.read(self.load("其他_1"), [Word("低", .730, .559), Word("锁定方向", .730, .626)], lambda part: [], "其他", {
            "战斗敌方指示器": .219, "野外BOSS登场演出": .288, "移动方向视角辅助": .356, "奇波对决邀请": .424, "星结瞄准模式准心吸附": .492, "准心吸附强度": .559,
            "小地图锁定模式": .627})
        self.assertEqual([ON, OFF, OFF, OFF, ON, "低", "锁定方向"], list(got.values()))
        self.assertEqual({"镜头灵敏度": 5, "柔和镜头": 0}, gs.read(self.load("控制_1"), [], lambda part: [], "控制", {"镜头灵敏度": .219, "柔和镜头": .288}))
        self.assertEqual({"亮度": 50, "饱和度": 50, "对比度": 50}, gs.read(self.load("画面_4"), [], lambda part: [], "图像", {"亮度": .490, "饱和度": .557, "对比度": .626}))

    def test_mouse_buttons(self):
        got = gs.read(self.load("按键_4"), [], lambda part: [], "按键", {"普攻": .364, "星鸣技": .432, "反制技": .636, "冲刺/闪避": .702})
        self.assertEqual({"普攻": "mouse_left", "反制技": "mouse_right"}, got)
        whole = self.load("按键_4")
        for wide in (1366, 1920, 2560):
            for shift in (-14, -7, 7, 14):
                frame = cv2.resize(np.roll(whole, shift, 1), (wide, round(wide * 9 / 16)), interpolation=cv2.INTER_AREA if wide < 1920 else cv2.INTER_LINEAR)
                self.assertEqual({"普攻": "mouse_left", "反制技": "mouse_right"}, gs.read(frame, [], lambda part: [], "按键", {"普攻": .364, "反制技": .636}), (wide, shift))
        self.assertEqual({}, gs.read(self.load("按键_3"), [], lambda part: [], "按键", {"坐骑轮盘": .412, "奇波轮盘": .479, "召唤坐骑": .344}))


if __name__ == "__main__":
    unittest.main()
