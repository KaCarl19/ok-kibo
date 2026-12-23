"""护栏（channel/guard）：没给的、没看清的、没勾的一律不放行；付费画面和付费按键全拦；要确认的只能由用户点。

付费画面的字取自 tests/test_pages.py 和客户端的页面标题，位置是编的。不含截图，不连接游戏。"""
import ast
import inspect
import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS

from src.kibo import ai_control
from src.kibo.channel import guard as g
from src.kibo.channel import pages

W, H = 1920, 1080
WALK = (("编队", .93, .16), ("骑乘", .93, .60), ("开启骑乘轮盘长按", .91, .64), ("星结奇波", .93, .67), ("动作表情", .93, .71))
MAP = (("冒险地图", .06, .04), ("弗利斯城邦", .50, .05), ("地区观测", .90, .30), ("世界地图", .94, .96))
MENU = (("帮助", .70, .20), ("心得", .75, .20), ("家园中枢", .80, .20), ("背包", .85, .20), ("星临图志", .70, .30), ("成就", .75, .30),
        ("商城", .73, .82), ("委托", .85, .82), ("观测", .78, .50), ("游记", .85, .50))
# 每一种付费画面大概会被读成什么。只要有一样没拦住，就可能花掉真钱
PAID_PAGES = {
    "抽卡": (("观测", .06, .04), ("概率详情", .20, .90), ("观测一次", .70, .90), ("观测十次", .85, .90)),
    "抽卡，只认出标题": (("观测", .06, .04), ("详情", .20, .90)),
    "抽卡，标题没认出": (("观测一次", .70, .90),),
    "抽卡，按钮写数字": (("观测10次", .85, .90),),
    "抽卡，按钮拆成两块": (("观测", .70, .90), ("一次", .76, .90)),
    "定向抽": (("定向映照", .06, .04), ("定向观测进度", .40, .80)),
    "抽卡结果": (("观测结果", .50, .10), ("跳过", .95, .05)),
    "抽卡，繁体": (("觀測", .06, .04), ("觀測一次", .70, .90)),
    "通行证": (("普罗米利亚游记", .08, .04), ("游记等级", .20, .20)),
    "通行证，标题是简称": (("游记", .06, .04), ("奖励", .30, .30)),
    "开通通行证": (("是否消耗，开通一次豪华版游记", .50, .45), ("确认", .60, .68), ("取消", .40, .68)),
    "月卡": (("飞信订约·余吟", .50, .30), ("签订", .50, .80)),
    "商城": (("商城", .06, .04), ("推荐", .10, .20)),
    "商城里的一样东西": (("本月限购：1/3", .50, .60), ("星愿家私", .06, .04)),
    "充值": (("充值", .50, .50),),
    "买东西的确认框": (("确认购买", .50, .50),),
    "买东西，字被拆开": (("购", .48, .50), ("买", .52, .50)),
    "只看到价格": (("¥648.00", .50, .50),),
    "价格被拆开": (("6", .48, .50), ("元", .52, .50)),
    "正在付款": (("微信支付", .50, .30), ("扫码", .50, .60), ("￥68", .50, .40)),
    "礼包": (("限定礼包", .50, .50),),
    "代币": (("星沙通路", .06, .04),),
    "皮肤店": (("角色装扮", .06, .04),),
    "日服商店": (("ショップ", .06, .04),),
    "日服抽卡": (("ガチャ", .50, .50),),
    "繁中儲值": (("儲值", .50, .50),),
}


def boxes(rows):
    """识字结果的样子：像素、左上角和宽高。"""
    return [NS(name=text, x=x * W - 40, y=y * H - 15, width=80, height=30) for text, x, y in rows]


def look(rows, **facts):
    return pages.Look(pages.read(boxes(rows), W, H), **facts)


def world(**facts):
    return look(WALK, minimap=True, mounted=False, **facts)


def fine(**changes):
    """什么都好的时候：勾了、用户没在玩、人在大世界。"""
    return g.Now(**{"consent": True, "playing": False, "look": world(), **changes})


def pace(most=1000):
    return g.Pace(most, 60., clock=lambda: 0.)


class ActionTests(unittest.TestCase):
    def act(self, now, name="scan_here", tempo=None):
        return g.action(name, now, tempo or pace())

    def test_all_good_goes_through(self):
        self.assertEqual("", self.act(fine()))

    def test_nothing_given_means_no(self):
        self.assertIn("封号风险", self.act(g.Now()))
        self.assertIn("正在玩", self.act(g.Now(consent=True)))
        self.assertIn("看不到", self.act(g.Now(consent=True, playing=False)))

    def test_only_a_real_yes_counts_as_consent(self):
        for value in (False, None, 1, "true", "是"):
            self.assertIn("封号风险", self.act(fine(consent=value)), value)
        for value in (True, None, 0, ""):
            self.assertIn("正在玩", self.act(fine(playing=value)), value)

    def test_user_taking_over_shows_on_the_look_too(self):
        self.assertIn("正在玩", self.act(fine(look=world(user=True))))

    def test_unknown_screen_means_no(self):
        self.assertIn("认不出", self.act(fine(look=look((("奇怪的字", .5, .5),)))))
        self.assertIn("认不出", self.act(fine(look=pages.Look())))

    def test_foreign_clients_are_not_touched(self):
        for lang in ("ja", "zh-TW", None):
            self.assertIn("国服", self.act(fine(look=world(lang=lang))), lang)

    def test_every_paid_page_is_refused_whatever_the_switch_says(self):
        for name, rows in PAID_PAGES.items():
            for paid_ok in (False, True):       # 开发者那个开关管不到高层动作
                with self.subTest(name=name, paid_ok=paid_ok):
                    self.assertIn("付费", self.act(fine(look=look(rows), paid_ok=paid_ok)))

    def test_paid_words_on_top_of_the_world_still_count(self):
        for word in ("充值", "¥648.00", "观测一次", "飞信订约"):
            self.assertIn("付费", self.act(fine(look=look((*WALK, (word, .5, .5)), minimap=True, mounted=False))), word)

    def test_menu_and_map_are_not_paid_pages(self):
        for rows in (MENU, MAP):
            self.assertEqual("", self.act(fine(look=look(rows))))

    def test_a_whole_job_can_start_without_a_picture(self):
        """跑图、去看一遍，自己会开游戏，每一下之前都看画面。没在看游戏的时候也要能交代，不然 AI 什么都开始不了。"""
        for name in (*g.WHOLE, g.ANSWER):
            with self.subTest(name):
                self.assertEqual("", self.act(fine(look=None), name))
                self.assertEqual("", self.act(fine(look=look((("奇怪的字", .5, .5),))), name))
                self.assertIn("付费", self.act(fine(look=look(PAID_PAGES["抽卡"])), name))
                self.assertIn("封号风险", self.act(fine(look=None, consent=False), name))
                self.assertIn("正在玩", self.act(fine(look=None, playing=True), name))

    def test_too_fast(self):
        seconds, tempo = [0.], g.Pace(2, 60., clock=lambda: seconds[0])
        self.assertEqual(["", ""], [self.act(fine(), tempo=tempo) for _ in range(2)])
        seconds[0] = 15.
        self.assertRegex(self.act(fine(), tempo=tempo), r"太快.*45 秒")
        seconds[0] = 61.
        self.assertEqual("", self.act(fine(), tempo=tempo))

    def test_refused_tries_do_not_use_up_the_pace(self):
        tempo = pace(1)
        for _ in range(5):
            self.assertIn("封号风险", self.act(g.Now(), tempo=tempo))
        self.assertEqual("", self.act(fine(), tempo=tempo))

    def test_stop_always_goes_through(self):
        tempo = pace(1)
        self.act(fine(), tempo=tempo)
        for now in (g.Now(), fine(consent=False), fine(playing=True), fine(look=None), fine(look=look(PAID_PAGES["抽卡"]))):
            for _ in range(3):
                self.assertEqual("", self.act(now, "stop", tempo))


class PressTests(unittest.TestCase):
    def press(self, rows=MAP, now=None, tempo=None, size=(W, H), **what):
        return g.press(now or fine(), tempo or pace(), boxes(rows), size, **what)

    def test_ordinary_keys_and_clicks_go_through(self):
        self.assertEqual("", self.press(key="w"))
        self.assertEqual("", self.press(point=(.5, .5)))
        self.assertEqual("", self.press(point=(0, 1)))

    def test_consent_and_the_user_come_first(self):
        self.assertIn("封号风险", self.press(now=g.Now(), key="w"))
        self.assertIn("正在玩", self.press(now=fine(playing=True), key="w"))
        self.assertIn("国服", self.press(now=fine(look=world(lang="ja")), key="w"))

    def test_keys_that_open_paid_pages(self):
        self.assertEqual({"f2", "f3", "f6"}, ai_control.PAID_KEYS)
        for key in ("f2", "F3", " f6 "):
            self.assertIn("付费", self.press(key=key), key)
            self.assertEqual("", self.press(now=fine(paid_ok=True), key=key), key)      # 开发者自己打开了开关

    def test_points_outside_the_window(self):
        for point in ((-.01, .5), (1.01, .5), (.5, 2), (math.nan, .5), (math.inf, .5), (True, .5), ("0.5", .5), (.5,), (), 7):
            for paid_ok in (False, True):
                self.assertIn("窗口外面", self.press(now=fine(paid_ok=paid_ok), point=point), point)

    def test_every_paid_page_blocks_keys_and_clicks(self):
        for name, rows in PAID_PAGES.items():
            with self.subTest(name=name):
                self.assertNotEqual("", self.press(rows, key="w"))
                self.assertNotEqual("", self.press(rows, key="enter"))
                self.assertNotEqual("", self.press(rows, point=(.02, .97)))        # 离所有字都很远也不行
                leave = self.press(rows, key="esc")                                # 只留下离开这一条路
                self.assertEqual(name == "正在付款", leave != "", leave)           # 用户正在付钱时连它也不按

    def test_paid_words_over_the_world_block_too(self):
        now = fine(look=world())
        for word in ("充值", "¥648.00", "观测10次", "飞信订约", "限定礼包"):
            self.assertIn("付费", self.press((*WALK, (word, .5, .5)), now=now, key="w"), word)

    def test_a_quest_that_says_buy_does_not_freeze_the_world(self):
        # 任务文字里 6126 条有 45 条带付费词。小地图和按键提示都看得到时，左侧任务栏里的字不算
        rows = (*WALK, ("去商店购买三个苹果", .10, .35))
        self.assertEqual("", self.press(rows, now=fine(look=world()), key="w"))
        self.assertEqual("", self.act_on(rows))
        self.assertNotEqual("", self.press(rows, now=fine(look=look(WALK)), key="w"))       # 没有小地图作证就从严
        now = fine(look=world())
        self.assertEqual("", self.press(rows, now=now, point=(.6, .5)))
        for point in ((.10, .35), (.14, .37)):                                     # 点到那一行上，或者挨着它
            self.assertIn("购买", self.press(rows, now=now, point=point), point)

    def test_a_teammate_talking_about_draws_does_not_freeze_the_world(self):
        rows = (*WALK, ("我刚观测10次啥也没有", .10, .45))
        self.assertEqual("", self.press(rows, now=fine(look=world()), key="w"))
        self.assertEqual("", self.act_on(rows))
        self.assertIn("付费", self.act_on((*WALK, ("观测10次", .5, .5))))

    def act_on(self, rows):
        return g.action("go_to", fine(look=look(rows, minimap=True, mounted=False)), pace())

    def test_paid_entries_on_the_menu_are_not_clicked(self):
        for text, x, y in MENU:
            why = self.press(MENU, point=(x, y))
            self.assertEqual(text in ("商城", "观测", "游记"), why != "", f"{text}：{why}")
        self.assertIn("横幅", self.press(MENU, point=(.95, .70)))
        self.assertNotEqual("", self.press((("前往观测", .5, .5),), point=(.5, .5)))   # 跳去抽卡的按钮

    def test_blank_or_unknown_screen_means_no(self):
        self.assertNotEqual("", self.press((), key="w"))
        self.assertIn("看不到", self.press(now=fine(look=None), key="w"))
        strange = fine(look=pages.Look())
        for word in ("奇怪的字", "Top Up"):                                # 外服的付费页，词表里没有
            self.assertIn("认不出", self.press(((word, .5, .5),), now=strange, key="enter"))
            self.assertIn("认不出", self.press(((word, .5, .5),), now=strange, point=(.5, .5)))
            self.assertEqual("", self.press(((word, .5, .5),), now=strange, key="esc"))     # 只留下离开这一条路

    def test_holding_the_mouse_near_paid_words(self):
        self.assertNotEqual("", self.press(MENU, key="mouse_left"))

    def test_one_thing_at_a_time(self):
        """付费画面上只放行 Esc，不能让它捎带一次点击。"""
        for what in ({}, {"key": "esc", "point": (.5, .5)}, {"key": "w", "point": (.5, .5)}):
            with self.assertRaises(ValueError):
                self.press(PAID_PAGES["抽卡"], **what)
        self.assertEqual("", self.press(key="mouse_left", point=(.5, .5)))


class AskTests(unittest.TestCase):
    first, always, never = (NS(name=n, title=t, confirm=c) for n, t, c in (
        ("pick_egg", "捡蛋", g.FIRST), ("capture", "捕捉", g.ALWAYS), ("go_to", "去某个地方", g.NEVER)))

    def setUp(self):
        self.now = 1000.
        self.asks = g.Asks(clock=lambda: self.now)

    def test_some_things_need_no_asking(self):
        self.assertEqual("", self.asks.need(self.never, {}))
        self.assertEqual([], self.asks.waiting())

    def test_first_time_only(self):
        self.assertIn("点确认", self.asks.need(self.first, {"region": "新芽山谷"}))
        [ask] = self.asks.waiting()
        self.assertEqual(("pick_egg", "捡蛋", {"region": "新芽山谷"}), (ask.tool, ask.title, ask.args))
        self.asks.approve(ask.id)
        self.assertEqual("", self.asks.need(self.first, {"region": "新芽山谷"}))
        self.now += 9999
        self.assertEqual("", self.asks.need(self.first, {"region": "弗利斯城邦"}))      # 以后都不用再问
        self.assertEqual({"pick_egg"}, self.asks.known)
        self.assertEqual("", g.Asks(known=self.asks.known).need(self.first, {}))       # 存起来，下次启动还认

    def test_a_yes_taken_back_in_the_settings_has_to_be_given_again(self):
        """卡片上点过同意、AI 还没来做，用户又在「我同意过的事」里收回了：那一下同意不能还留着用一次。"""
        self.asks.need(self.first, {})
        old = self.asks.waiting()[0]
        self.asks.approve(old.id)
        self.asks.known.discard("pick_egg")
        self.assertIn("点确认", self.asks.need(self.first, {}))
        [ask] = self.asks.waiting()
        self.assertNotEqual(old.id, ask.id)
        self.asks.approve(ask.id)
        self.assertEqual("", self.asks.need(self.first, {}))

    def test_answering_follows_the_yes_to_hunting(self):
        """让 AI 打群落点过头的，替用户回话不用再点；没点过的（那一趟是用户自己开的），要先点。"""
        answer = NS(name=g.ANSWER, title="替用户回话", confirm=g.FIRST)
        self.assertEqual("", g.Asks({"hunt_species"}).need(answer, {"answer": "还在"}))
        asks = g.Asks({"pick_egg"})
        self.assertIn("点确认", asks.need(answer, {"answer": "还在"}))
        asks.approve(asks.waiting()[0].id)
        self.assertEqual("", asks.need(answer, {"answer": "不见了"}))
        self.assertEqual({"pick_egg", g.ANSWER}, asks.known)                           # 只是能回话，不是让它自己去打

    def test_pausing_needs_no_yes(self):
        """用户自己开的那一趟、他说「等一下」：停手总该放行，不能等他点完同意，这中间还照打不误。别的话照旧要先点头。"""
        tool = NS(name=g.ANSWER, title="替用户回话", confirm=g.FIRST)
        self.assertEqual("", self.asks.need(tool, {"answer": "暂停"}))
        self.assertEqual("", self.asks.need(tool, {"answer": "「暂停」"}))
        self.assertTrue(self.asks.need(tool, {"answer": "继续"}))

    def test_every_time(self):
        self.assertNotEqual("", self.asks.need(self.always, {}))
        self.asks.approve(self.asks.waiting()[0].id)
        self.assertEqual("", self.asks.need(self.always, {}))
        self.assertNotEqual("", self.asks.need(self.always, {}))                       # 点一次只管一次
        self.assertEqual(set(), self.asks.known)
        self.assertNotEqual("", g.Asks(known={"capture"}).need(self.always, {}))       # 存档里写了也不算

    def test_yes_is_used_once_even_when_two_ask_together(self):
        self.asks.need(self.always, {})
        self.asks.approve(self.asks.waiting()[0].id)
        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(lambda _: self.asks.need(self.always, {}), range(200)))
        self.assertEqual(1, got.count(""))

    def test_yes_only_covers_exactly_what_was_shown(self):
        self.asks.need(self.always, {"what": "上锁"})
        self.asks.approve(self.asks.waiting()[0].id)
        self.assertNotEqual("", self.asks.need(self.always, {"what": "放生"}))
        self.assertEqual("", self.asks.need(self.always, {"what": "上锁"}))

    def test_asking_again_does_not_pile_up(self):
        for _ in range(5):
            self.asks.need(self.always, {})
        self.assertEqual(1, len(self.asks.waiting()))
        self.assertIn("还在等", self.asks.need(self.always, {}))

    def test_yes_can_be_taken_back(self):
        self.asks.need(self.always, {})
        ask = self.asks.waiting()[0]
        self.assertTrue(self.asks.approve(ask.id))
        self.assertTrue(self.asks.refuse(ask.id))
        self.assertIn("没同意", self.asks.need(self.always, {}))
        self.asks.need(self.first, {})
        ask = self.asks.waiting()[0]
        self.asks.approve(ask.id)
        self.asks.refuse(ask.id)
        self.assertEqual(set(), self.asks.known)
        self.assertFalse(self.asks.approve(ask.id))                                    # 说了不同意，要重新提才能再点

    def test_yes_is_for_what_comes_right_after(self):
        """点头是冲着眼前这只点的。中间去做了别的、叫停过，眼前就不是那只了。"""
        for between in (lambda: self.asks.need(self.never, {}), self.asks.forget):
            self.asks.need(self.always, {})
            self.asks.approve(self.asks.waiting()[0].id)
            between()
            self.assertIn("点确认", self.asks.need(self.always, {}))
            self.asks.approve(self.asks.waiting()[0].id)
            self.assertEqual("", self.asks.need(self.always, {}))

    def test_no_covers_the_same_thing_with_other_numbers(self):
        """「第一次要确认」问的是这类事能不能做。换个数再提，还是同一件。"""
        self.asks.need(self.first, {"minutes": 60})
        self.assertIn("还在等", self.asks.need(self.first, {"minutes": 61}))
        self.assertEqual(1, len(self.asks.waiting()))
        self.asks.refuse(self.asks.waiting()[0].id)
        self.assertIn("没同意", self.asks.need(self.first, {"minutes": 62}))

    def test_no_means_no_for_a_while(self):
        self.asks.need(self.always, {})
        self.asks.refuse(self.asks.waiting()[0].id)
        self.assertIn("没同意", self.asks.need(self.always, {}))
        self.assertEqual([], self.asks.waiting())
        self.now += g.ASK_S + 1
        self.assertIn("点确认", self.asks.need(self.always, {}))

    def test_yes_goes_stale(self):
        self.asks.need(self.always, {})
        ask = self.asks.waiting()[0]
        self.now += g.ASK_S - 1
        self.asks.approve(ask.id)
        self.now += g.ASK_S + 1
        self.assertNotEqual("", self.asks.need(self.always, {}))

    def test_late_or_made_up_clicks_do_nothing(self):
        self.asks.need(self.always, {})
        ask = self.asks.waiting()[0]
        self.now += g.ASK_S + 1
        self.assertEqual([], self.asks.waiting())
        self.assertFalse(self.asks.approve(ask.id))
        self.assertFalse(self.asks.approve(999))
        self.assertNotEqual("", self.asks.need(self.always, {}))

    def test_a_crazy_caller_cannot_fill_the_list(self):
        for n in range(200):
            self.asks.need(self.always, {"what": str(n)})
        self.assertLessEqual(len(self.asks.waiting()), g.ASKS_MOST)
        self.assertIn("太多", self.asks.need(self.always, {"what": "再来一件"}))


class PurityTests(unittest.TestCase):
    def test_guard_neither_sees_nor_presses(self):
        """只判断：不导入截图、键鼠、网络。"""
        tree = ast.parse(inspect.getsource(g))
        names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {f"{n.module}.{a.name}" if n.module.startswith("src") else n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        self.assertLessEqual(names, {"__future__", "json", "time", "collections", "dataclasses", "threading", "src.kibo.ai_control",
                                     "src.kibo.channel.pages", "src.kibo.channel.scenes.TRACKER", "src.kibo.channel.scenes.WORLD"})

    def test_setting_names_match_the_channel_task(self):
        source = (ai_control.DEFAULT_DIR.parents[1] / "src/tasks/AIControlTask.py").read_text(encoding="utf-8")
        for name in (g.RISK, g.PAID):
            self.assertIn(f'"{name}"', source)


if __name__ == "__main__":
    unittest.main()
