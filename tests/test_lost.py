"""停在别处：认不出的画面能不能按 Esc，开跑前停在游戏里的某一页要不要走回去，付费画面凭的是哪几块字。画面都是编的，不连接游戏。"""
import unittest
from types import SimpleNamespace

from src.kibo import game_launcher as launch
from src.kibo.channel import lost
from tests.test_pages import FIGHT, FLY, WALK, look, real, world

# 没见过的整页：字多，散在各处，没有认得的标题
PAGE = look(("本期活动说明", .2, .12), ("第一天", .3, .3), ("第二天", .5, .3), ("第三天", .7, .3), ("累计签到", .3, .5), ("已经领取", .5, .5), ("活动时间", .7, .62))
TALK = look(("某某", .5, .78), ("你终于来了，我等你很久了。", .5, .85))
ASKED = look(("某某", .5, .78), ("要不要一起去看看？", .5, .85), ("好啊", .8, .5), ("下次吧", .8, .56), ("你是谁", .8, .62), ("（不说话）", .8, .68))


class HandsOffTests(unittest.TestCase):
    """认不出是哪一屏时，按 Esc 之前先问它。"""

    def test_a_whole_page_may_be_closed(self):
        self.assertIsNone(lost.hands_off(PAGE))

    def test_buttons_that_cannot_be_undone_are_never_risked(self):
        """首席列的那几样：旁边有它们，就一下都不按。"""
        for word in ("脱离卡死", "恢复默认设置", "切换账号", "退出登录", "一键放生"):
            with self.subTest(word):
                kind, why, ask = lost.hands_off(look(*[(one.text, one.x, one.y) for one in PAGE.words], (word, .8, .8)))
                self.assertEqual("risky", kind)
                self.assertIn(word[:4], why)
                self.assertTrue(ask.endswith("。"))

    def test_anything_like_a_story_is_waited_for(self):
        """对话、过场没有真图，只能照样子猜：正下方有一行字、别处没几个字，或者整屏就没几个字。"""
        for name, seen in {"一句台词": TALK, "有选项": ASKED, "只有字幕": look(("风从山谷里吹过来。", .5, .9)), "两三个字": look(("第一章", .5, .4), ("启程", .5, .5))}.items():
            with self.subTest(name):
                kind, why, ask = lost.hands_off(seen)
                self.assertEqual("story", kind)
                self.assertIn("剧情", why + ask)

    def test_letters_and_numbers_do_not_count(self):
        """左下角一直写着号码，键帽上有字母：不能因为它们就当成字很多的页面。"""
        self.assertEqual("story", lost.hands_off(look(*[(word.text, word.x, word.y) for word in TALK.words], *[(f"{n}", .1 * n, .1) for n in range(1, 9)]))[0])

    def test_nothing_written_at_all(self):
        self.assertEqual("blank", lost.hands_off(look())[0])
        self.assertEqual("blank", lost.hands_off(look(("Lv.20", .5, .5)))[0])

    def test_already_outside_but_the_little_map_is_not_seen(self):
        """2026-12-22 翻本机开游戏时存下的画面：认不出的多半是这一种，右侧提示都在，小地图没认出来。按 Esc 只会把主菜单打开。"""
        for hud in (WALK, FLY):
            kind, why, _ = lost.hands_off(look(*hud))
            self.assertEqual("dim", kind)
            self.assertIn("小地图", why)

    def test_what_is_said_can_be_shown_as_it_is(self):
        from src.kibo.plain_words import plain
        for seen in (TALK, look(), look(*WALK), look(*[(one.text, one.x, one.y) for one in PAGE.words], ("脱离卡死", .8, .8))):
            _, why, ask = lost.hands_off(seen)
            self.assertEqual((why, ask), (plain(why), plain(ask)))
            self.assertFalse(why.endswith("。"))


class BetterTests(unittest.TestCase):
    """开跑前，原来的判断说不准、说要人处理的，再认一遍。"""

    def test_pages_it_can_walk_away_from(self):
        """背包里有「礼包」这一类，原来当成付费画面停下；设置、角色页上的字，原来当成提示框、登录、更新停下。"""
        for state in ("未知", "遇到氪金画面", "需要人工确认弹窗", "需要手动登录", "需要手动处理游戏更新", "请手动关闭公告"):
            for name in ("背包", "角色", "编队", "奇波小屋", "奇波小屋·放生", "大地图·筛选", "等级面板·现在", "家园中枢", "一座建筑", "离开家园的框", "进家园的框"):
                with self.subTest(state=state, name=name):
                    self.assertEqual(launch.INSIDE, lost.better(state, real(name)))
        for title in ("设置", "星临图志", "任务", "帕米邮局"):
            self.assertEqual(launch.INSIDE, lost.better("需要人工确认弹窗", look((title, .06, .04), ("继续", .8, .9))), title)
        self.assertEqual(launch.STRANGE, lost.better("未知", look(("返回", .06, .04), ("向右拖动", .5, .5))))        # 登录时的小页面也写「返回」，说不准

    def test_a_notice_is_a_box_of_its_own(self):
        """任务、台词里有「公告」两个字，画面上没有公告可关。单独写着「公告」的，照旧交给他自己关。"""
        said = "请手动关闭公告"
        self.assertEqual("正在放剧情", lost.better(said, look(("某某", .5, .78), ("你去看看公告板吧。", .5, .85))))
        self.assertEqual("小地图认不出", lost.better(said, look(*FLY, ("查看公告板", .12, .4))))
        self.assertEqual("正在打架", lost.better(said, world(*FIGHT, ("查看公告板", .12, .4))))
        self.assertEqual(launch.STRANGE, lost.better(said, look(*[(one.text, one.x, one.y) for one in PAGE.words], ("去公告板接委托", .5, .66))))
        for words in (("公告", "正文写在这里", "×"), ("公告", "正文写在这里")):
            self.assertEqual(said, lost.better(said, look(*[(word, .5, .2 + .2 * i) for i, word in enumerate(words)])))

    def test_words_in_the_task_list_do_not_hide_the_world(self):
        """左边任务栏里写着「继续」「修复」，原来当成提示框、更新停下来等人。"""
        for hud, riding in ((WALK, False), (FLY, True)):
            for words in ("继续调查遗迹", "修复断桥", "购买药剂并交给他"):
                for state in ("需要人工确认弹窗", "需要手动处理游戏更新", "遇到氪金画面"):
                    self.assertEqual("就绪", lost.better(state, world(*hud, (words, .12, .4), mounted=riding)))

    def test_ordinary_words_do_not_make_a_dialog(self):
        """提示框要有单独一块的按钮，或者正中间一句问话。台词、说明里带着「继续」「确认」的不算。"""
        popup, story = "需要人工确认弹窗", "正在放剧情"
        self.assertEqual(story, lost.better(popup, look(("某某", .5, .78), ("我们继续前进吧。", .5, .85))))
        self.assertEqual(launch.STRANGE, lost.better(popup, look(*[(one.text, one.x, one.y) for one in PAGE.words], ("领取后可继续确认下一天", .5, .66))))
        self.assertEqual("正在打架", lost.better(popup, world(*FIGHT, ("继续调查遗迹", .12, .4))))
        for box in (("确认", .6, .65), ("提示", .5, .3), ("是否要更换？", .5, .5)):
            self.assertEqual(popup, lost.better(popup, look(*[(one.text, one.x, one.y) for one in PAGE.words], box)), box)

    def test_loading_with_a_tip_about_shopping(self):
        """认出小提示就是游戏自己的加载画面，不是付费的，也说明人已经登好了。"""
        tip = look(("闪亮的硬币可以在家园购买到好东西，快去交易站出售货物吧~", .5, .9))
        for state in ("遇到氪金画面", "需要人工确认弹窗", "未知", "等待"):
            self.assertEqual(launch.LOADING, lost.better(state, tip))
        dark = frozenset(("加载",))                                                      # 登录的小框把背景压暗了，像素检查也叫加载，不能当成登好了
        for state in ("遇到氪金画面", "未知"):
            self.assertEqual("未知", lost.better(state, look(("向右拖动", .5, .5), signs=dark)))

    def test_waiting_is_looked_at_again_too(self):
        """任务写着「修复1处野外采集设施」，原来的判断当成更新进度叫「等待」。认准了是大世界、家园、页面、打架的才改，真在加载的不动。"""
        fight, story, dim = launch.WAITS
        task = ("修复1处野外采集设施(0/1)", .12, .4)
        for seen, state in ((world(*WALK, task), "就绪"), (world(*FLY, task, mounted=True), "就绪"), (real("家园", task), "家园"), (real("背包"), launch.INSIDE),
                            (world(*FIGHT, task), fight), (look(signs=frozenset(("对话",))), story), (look(*WALK, task), dim)):
            self.assertEqual(state, lost.better("等待", seen))
        self.assertEqual(dim, lost.better("需要手动处理游戏更新", look(*WALK, ("修复断桥", .12, .4))))
        for seen in (look(), look(("加载中", .9, .95)), look(("正在检查更新…(12.00%)", .5, .9)), TALK, PAGE, look(("AppVer", .06, .05), ("欢迎回来", .5, .1))):
            self.assertEqual("等待", lost.better("等待", seen))

    def test_words_in_a_fight_are_not_an_update_or_a_login(self):
        fight, story, _ = launch.WAITS
        for state in ("需要手动处理游戏更新", "需要手动登录", "需要人工确认弹窗", "需要人工确认标题画面"):
            self.assertEqual(fight, lost.better(state, world(*FIGHT, ("修复断桥", .12, .4))))
            self.assertEqual(story, lost.better(state, look(signs=frozenset(("对话",)))))

    def test_what_needs_a_person_stays_as_it_was(self):
        for state, seen in (("遇到氪金画面", look(("商城", .06, .04), ("购买", .8, .9))), ("需要手动登录", look(("请输入密码", .5, .5))),
                            ("需要手动处理游戏更新", look(("需要更新", .5, .4), ("确定", .5, .6))), ("需要人工确认弹窗", look(("是否确认整理", .5, .45), ("确认", .6, .68))),
                            ("需要人工确认标题画面", look(("AppVer", .06, .05), ("开始旅程", .5, .82), ("没见过的字", .5, .5))), ("未知", look(("加载中", .9, .95)))):
            with self.subTest(state):
                self.assertEqual(state, lost.better(state, seen))

    def test_home_itself_keeps_its_own_way_out(self):
        self.assertEqual("家园", lost.better("家园", real("家园")))
        self.assertEqual("家园", lost.better("家园", look(("家园中枢", .5, .3))))          # 认不准的时候也听原来的
        self.assertEqual(launch.INSIDE, lost.better("家园", real("家园中枢")))               # 「家园中枢」那一页按 H 没有用

    def test_story_and_fight_are_waited_for(self):
        fight, story, dim = launch.WAITS
        for seen in (TALK, ASKED, look(signs=frozenset(("对话",))), look(signs=frozenset(("过场",)))):
            self.assertEqual(story, lost.better("未知", seen))
        self.assertEqual(fight, lost.better("未知", world(*FIGHT)))
        self.assertEqual(fight, lost.better("未知", world(*FIGHT, signs=frozenset(("首领血条",)))))
        self.assertEqual(dim, lost.better("未知", look(*WALK)))
        asked = look(*[(one.text, one.x, one.y) for one in TALK.words], ("确认", .6, .65))
        self.assertEqual("需要人工确认弹窗", lost.better("需要人工确认弹窗", asked))         # 真有一个要人点的框，不能说成在放剧情

    def test_black_pictures_are_still_waited_for_as_loading(self):
        self.assertEqual("未知", lost.better("未知", look()))

    def test_pages_never_seen_go_to_the_walker(self):
        self.assertEqual(launch.STRANGE, lost.better("未知", PAGE))                       # 和认得的页面分开说：用户正在登录时，没见过的不去碰

    def test_account_page_of_the_settings_is_left_alone(self):
        """停在设置的「账户」那一页：不是登录画面，别等人登录十分钟；上面有「切换账号」，也不替他按。"""
        said = lost.better("需要手动登录", look(("设置", .049, .041), ("切换账号", .5, .4), ("用户中心", .5, .5), ("账户", .6, .911)))
        self.assertIn("切换账号", said)
        self.assertTrue(said.endswith("再点继续。"))

    def test_every_way_of_waiting_says_what_to_do(self):
        from src.kibo.plain_words import plain
        for note, end in launch.WAITS.values():
            self.assertTrue(end.endswith("再点继续。"))
            self.assertIn("请", end)
            for text in (note, end):
                self.assertEqual(text, plain(text))
                self.assertNotRegex(text, "[A-Za-z]")


class ParkedTests(unittest.TestCase):
    def test_where_it_is_and_what_to_do(self):
        """游戏开在用户自己的桌面上，软件不替他走回去。停下时要说清停在哪、请他做什么，原来只有一句「未确认安全的接管画面」。"""
        from src.kibo.plain_words import classify, plain
        for seen, parts in ((real("背包"), ("背包", "Esc")), (TALK, ("剧情",)), (look(("商城", .06, .04), ("购买", .8, .9)), ("付费画面",)),
                            (look(("是否确认整理", .5, .45), ("确认", .6, .68)), ("提示框",)), (PAGE, ("认不出",)), (look(), ("没有字",)),
                            (look(*WALK), ("小地图",)), (None, ("截不到",))):
            said = lost.parked(seen)
            with self.subTest(said):
                for part in (*parts, "请"):
                    self.assertIn(part, said)
                self.assertTrue(said.endswith("再点继续。"))
                self.assertEqual(said, plain(said))
                self.assertNotEqual("other", classify(said), "首页要认得出是哪一种，不能写「说不准为什么」")

    def test_every_page_lands_in_the_right_kind(self):
        """首页不显示原话，只照归到的那一种说固定的一句：归错了，就会叫他去换坐骑、去挪一个没有的窗口。"""
        from src.kibo.channel import scenes as s
        from src.kibo.plain_words import classify
        kinds = {**dict.fromkeys(("launcher", "title", "loading"), "manual"), **dict.fromkeys(("monthly_card", "reward"), "card"), "update": "update",
                 "offline": "dropped", "kicked": "kicked", "barred": "barred", "signed_out": "barred", "upkeep": "upkeep", **dict.fromkeys([name for name in s.SCENES if name.startswith("home") and name != "home_enter"], "garden")}
        for page in s.SCENES.values():
            if page.id not in s.WORLD:                                          # 在大世界的另有一句，见下面
                self.assertEqual(kinds.get(page.id, "popup"), classify(f"{page.head}。{page.ask}"), page.id)
        for seen, kind in ((look(), "popup"), (look(*FLY), "lost"), (world(*WALK), "covered"), (None, "covered"), (TALK, "popup")):
            self.assertEqual(kind, classify(lost.parked(seen)), lost.parked(seen))

    def test_in_the_world_with_the_keys_covered(self):
        """小地图认出来了，只是右侧那几个键被挡住了：别怪到小地图头上。"""
        said = lost.parked(world(*WALK))
        self.assertIn("右侧", said)
        self.assertNotIn("小地图", said)
        self.assertTrue(said.endswith("再点继续。"))

    def test_the_sentence_reaches_the_user(self):
        """原来只抛出去：还没起飞就停的没有总结，那句话谁都看不到，首页写「说不准为什么」。"""
        from unittest.mock import Mock
        from src.kibo import run_index
        from src.tasks.KiboRouteTask import KiboRouteTask
        said = "停在「背包」页面。请按 Esc 退出背包，回到大世界后再点继续。"
        task = SimpleNamespace(_child=None, _wheel_requested=lambda: False, hwnd=SimpleNamespace(is_foreground=lambda: True), sleep=lambda seconds: None,
                               _require_front=lambda: None, next_frame=lambda: None, _route_screen_warning=lambda frame: "", _world_hud=lambda frame: False,
                               _map_title_visible=lambda frame: False, _parked=lambda frame: said, info_set=Mock(), log_info=Mock())
        with self.assertRaisesRegex(launch.LaunchPaused, said):
            KiboRouteTask._take_over(task)
        task.info_set.assert_called_once_with("游戏准备", said)
        lines = [one.args[0] for one in task.log_info.call_args_list]
        self.assertIn(f"游戏准备暂停：{said}", lines)
        self.assertEqual("help", run_index.ending(lines[::-1])[0])

    def test_a_run_on_the_own_desktop_says_it(self):
        import numpy as np
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = SimpleNamespace(_game_lang="zh-CN", ocr=lambda frame: [SimpleNamespace(name="背包", x=70, y=30, width=60, height=26, confidence=.99)])
        self.assertIn("背包", KiboRouteTask._parked(task, np.zeros((1080, 1920, 3), np.uint8)))
        self.assertIn("截不到", KiboRouteTask._parked(task, None))


class PaidWordsTests(unittest.TestCase):
    """认成付费画面时，记下是哪几块字、在哪。2026-12-22 换等级时把普通的大地图认错了一眼，事后没法知道是哪几个字。"""

    def test_which_words_and_where(self):
        self.assertEqual([["商城", .06, .04], ["购买", .8, .9]], lost.paid_words(look(("商城", .06, .04), ("新芽山谷", .5, .05), ("购买", .8, .9))))
        self.assertEqual([["￥68", .7, .5]], lost.paid_words(look(("￥68", .7, .5))))
        self.assertEqual([["观测10次", .7, .9]], lost.paid_words(look(("观测10次", .7, .9))))

    def test_words_split_over_two_boxes(self):
        """「6」和「元」是两块，合起来才像价格。"""
        for text in ("元1白明站", "元12 号营地"):          # 大地图最上边露出半截的地名
            self.assertEqual([], lost.paid_words(look((text, .34, .01), ("冒险地图", .07, .04))), text)
        for text in ("元30", "元30.5", "元 648"):
            self.assertTrue(lost.paid_words(look((text, .3, .5))), text)
        self.assertEqual([["6元", .3, .5]], lost.paid_words(look(("新芽山谷", .5, .05), ("6", .3, .5), ("元", .32, .5))))

    def test_nothing_there(self):
        self.assertEqual([], lost.paid_words(real("大地图")))
        self.assertEqual([["充值", None, None]], lost.paid_words(look("充值")))


if __name__ == "__main__":
    unittest.main()
