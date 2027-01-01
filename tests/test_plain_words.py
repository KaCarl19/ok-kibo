"""内部提示翻成人话：只改显示，认不出的原样保留。停下来的原因归到 24 种「要你帮忙」里。"""
import ast
import os
from pathlib import Path
import re
import unittest

from src.kibo.plain_words import CASES, HELP, PC, RULES, classify, pc_kind, plain
from src.tasks.deaf_hands import DEAF, OWN

LAUNCHER = Path(__file__).resolve().parents[1] / "src/kibo/game_launcher.py"

# 从 game_launcher.py、KiboRouteTask.py、stall_watch.py 抄来的 43 条真实停止原文（界面规格第十四节那一份）
RAW = {
    "坐骑饱腹不足": "hungry", "坐骑食物或饱腹不足，已暂停": "hungry", "需要人工确认登录、付费或弹窗": "popup",
    "启动器被其他窗口挡住了，请到「子会话」处理后再点开始。": "covered",
    "没找到游戏：请先用官方启动器打开一次游戏并进入大世界，再开跑": "nogame",
    "只找到 WeGame 版游戏：请先在 WeGame 里启动游戏并进入大世界，再开跑": "nogame",
    "等待游戏进入大世界超时，请在小地图可见后再点开始": "manual", "检测到家园，请手动退出家园后再开始跑图": "garden",
    "启动助手连接已中断，请检查子会话": "desk", "子会话已切换": "desk", "请在游戏中处理资源更新，再回到大世界。": "update",
    "松键未确认，请检查游戏": "keys", "长时间没有进展，已自动停止": "stuck",
    "4 点刷新已暂停，请依次关闭月卡和奖励提示，返回大世界": "card", "奖励画面已变化，请确认已回到大世界": "card",
    "自动定位失败：请确认游戏在大世界画面（不在菜单、对话或过场里），": "lost", "连续五次传送失败，暂停跑图": "portal",
    "游戏掉线了。本趟已自动重开 2 次，不再重试，请检查网络或游戏后再开始": "dropped",
    "本趟已达到游戏重开上限，请手动检查游戏": "dropped", "游戏重开次数已用完": "dropped",
    "连续 3 次召唤坐骑都没成功：请确认「骑乘方式」与游戏设置一致，轮盘里装的是能飞的坐骑，再开跑": "mount",
    "轮盘里没有飞行坐骑（右上角带橙色图标），请放一只进轮盘": "mount", "游戏未在子会话前台": "covered",
    "家园画面未在子会话前台": "garden", "启动游戏后未看到游戏窗口，未重复点击，请检查子会话": "manual",
    "未找到游戏启动器 launcher.exe，请先用启动器打开游戏": "nogame", "请手动把游戏开到大世界后再开始跑图": "manual",
    "已关闭自动进入大世界，请手动点击「开始旅程」后重新开始": "manual",
    "一直截不到启动器画面，没有点「启动游戏」。请到「子会话」里手动点「启动游戏」，进到大世界后再点开始。": "manual",
    "没有找到游戏窗口，请先打开游戏": "nogame", "其他任务正在使用或释放按键，请稍后再开始跑图": "busy",
    "输入助手的会话不匹配": "desk", "被地形困住，停止跑图": "stuck", "请将游戏切到前台后重试": "covered",
    "轮盘里没有可用的飞行坐骑标定": "mount", "窗口状态未确认": "other",
    "慢加载期间子会话或前台已变化，请确认后重新开始": "desk", "等待期间窗口不在前台": "covered",
    "启动器没有启动游戏，请手动点「启动游戏」": "manual", "未能确认官方启动器状态": "manual",
    "和子会话输入助手的连接断开了": "desk", "自动重开游戏没成功：超时。请手动把游戏开到大世界后再开始": "dropped",
    "跑图已经 180 秒没有任何进展，已自动松开按键并停止。": "stuck",
}
# 规格那张表没写、但源码和框架里真会冒出来的
MORE = {
    "需要手动登录": "popup", "需要人工确认弹窗": "popup", "请手动关闭公告": "popup", "遇到氪金画面": "popup",
    "加载中出现新画面，请手动确认后再开始": "popup", "需要手动处理游戏更新": "update", "请手动关闭每日奖励画面": "card",
    "需要人工确认标题画面": "manual", "标题入口未确认，请检查当前画面": "manual", "启动游戏按钮未确认": "manual",
    "已到等待期限，请确认游戏画面": "manual", "启动游戏按钮位置被其它窗口遮挡": "covered",
    "本趟已用完游戏重开次数，停止自动恢复，请手动检查游戏": "dropped",
    "任务线程没有响应。跑图已经 200 秒没有任何进展，已自动松开按键并停止。": "stuck",
    "持续前进但未确认位移，已停止继续输入。松键未确认（OSError），请检查游戏。": "keys",
    "未确认骑乘轮盘，请检查界面和分辨率": "mount", "未确认地图标题，停止传送": "portal", "传送重试失败，没有目标区域定位：超时": "portal",
    "内置大地图定位没能自动开启，请打开「地图」页后再开始自动规划": "lost", "请先取得路线所在区域的定位": "lost",
    "Windows 未接收鼠标输入，请检查游戏和助手的权限": "pc", "其他任务正在准备游戏或授权失效": "busy",

    # 开跑前核对出来的（game_settings.tell）。里面写着哪一页、哪个键，不能被别的几种抢走
    "还没开跑。游戏里有 1 处设置要先改，改好再点开始：\n1. 按住空格召不出坐骑。请在游戏的 设置 → 控制 → 空中骑乘快捷操作 里选「长按跳跃」，现在是「连续跳跃」。\n"
    "另外有 1 处设置建议改：\n1. 可能把跑图打断。建议在游戏的 设置 → 其他 → 奇波对决邀请 里选「关闭」，现在是「开启」。\n游戏开在「后台桌面」那一页里。": "setting",
    # 游戏自己把号退出来了（kicked.words）。引号里是游戏的原话，什么字都有
    "这个号在别的设备上登录了，软件已经停下，不会自己登回去，免得把那边挤下线。要接着用，先在那边退出，再点一次开始。": "kicked",
    "游戏断开了连接，说：『客户端环境异常，请检查客户端完整性』。软件已经停下。建议先别用自动操作，自己登录看一下账号有没有问题。": "barred",
    "游戏把号退出来了，说：『登录验证失败，请重新登录』。软件已经停下，不会自己登回去。弄清楚是怎么回事，再点一次开始。": "barred",
    "游戏服务器在维护，开了以后再点一次开始。": "upkeep",
    "游戏掉线了，说：『链接心跳超时』。软件没能自己回去，请看看网络，再点一次开始。": "dropped",
    DEAF: "deaf", OWN: "deaf",               # 游戏一下按键都不理（deaf_hands）
    "游戏里弹出了一个要你自己点的提示框，软件没能关掉。请到后台桌面里点它右上角的 ×，再点开始。": "popup",
    # 开跑前走回大世界时停下的（channel/navigate.py、game_launcher.WAITS）
    "游戏停在「背包」，按了 3 次 Esc 都没有反应。请按 Esc 退出背包，回到大世界后再点继续。": "popup",
    "游戏里开着一个页面，按了 3 次 Esc 都没有反应。请按 Esc 关掉它，回到大世界后再点继续。": "popup",
    "认不出游戏停在哪一屏，按了 2 次 Esc 都没有反应。请看一眼游戏，回到大世界后再点继续。": "popup",
    "画面上写着「脱离卡死」，软件没有碰它。请自己关掉这个画面，回到大世界后再点继续。": "popup",
    "游戏停在「付费画面」，软件没有碰它。请自己关掉付费画面，回到大世界后再点继续。": "popup",
    "游戏停在设置里的「账户」那一页，上面有「切换账号」，软件没有碰它。请按 Esc 关掉设置，回到大世界后再点继续。": "popup",
    "游戏像是还在放剧情，已经等了 3 分钟。请看完这段剧情，再点继续。": "popup",
    "角色还在打架，等了 3 分钟也没停。请打完或者跑开，再点继续。": "popup",
    "来回走了几次都没能回到大世界。请到后台桌面看一眼，回到大世界后再点继续。": "popup",
    "你在副本里，退出会丢掉进度。请自己打完或退出来，再点继续。": "popup", "角色倒下了。请自己点「复活」，回到大世界后再点继续。": "popup",
    "游戏停在「家园中枢」，按了 3 次 Esc 都没有反应。请按 Esc 一层层关掉，再按 H 退出家园，回到大世界后再点继续。": "garden",
    "看着已经在大世界了，可是左上角的小地图一直认不出来。请看看它是不是被挡住了，再点继续。": "lost",
    "游戏不在后台桌面的最前面，软件没有动它。请到后台桌面里点一下游戏，再点继续。": "covered",
    "软件截不到游戏画面，先停下了。请看一眼游戏还在不在，再点继续。": "covered",
    "游戏停在「加载画面」，等了 300 秒还没变。请看一眼游戏是不是卡住了，回到大世界后再点继续。": "manual",
    "游戏加载好了，人在家园里。请离开家园，回到大世界后再点开始。": "garden",
    # 游戏开在用户自己的桌面上，停在别处（channel/lost.parked）
    "游戏停在「背包」。请按 Esc 退出背包，回到大世界后再点继续。": "popup", "游戏停在「付费画面」。请自己关掉付费画面，回到大世界后再点继续。": "popup",
    "游戏停在「战斗」。请打完或跑开，脱战后再点继续。": "popup", "画面上没有字。请看一眼游戏，回到大世界后再点继续。": "popup",
    "看着像在大世界，可是左上角的小地图认不出来。请看看小地图是不是被挡住了，再点继续。": "lost",
    "游戏要手动登录。请到后台桌面里登录，再点「开始旅程」，进到大世界后再点开始": "popup",
    "游戏停在「星结界面」，按了 3 次 G 都没有反应。请按 G 退出星结界面，回到大世界后再点继续。": "popup",
    "游戏停在「刚抓到的奇波的介绍页」，点了 3 次「左边的空白」都没有反应。请点一下左边空白的地方关掉它，别碰底下的「一键放生」，回到大世界后再点继续。": "popup",
    "游戏停在「首领战」。请先离开首领的领地，再点继续。": "popup", "像是正在放剧情，软件没有动它。请看完这段剧情，再点继续。": "popup",
    "看着已经在大世界了，可是右侧那几个按键的提示认不全。请看看它们是不是被挡住了，再点继续。": "covered",
    # 框架自己的提示，中文是 ok 带的翻译
    "显示设置自动HDR已打开, 可能导致任务运行异常!": "pc", "不支持当前分辨率800x600, 支持的最小分辨率是  (1280, 720)": "pc",
    "PC版需要管理员权限，请以管理员权限重启此应用！": "pc", "NVIDIA RTX HDR 已启用，可能导致功能异常！\n可尝试按 Alt+F3 将其关闭。": "pc",
    "启动超时!": "manual", "启动游戏失败, 请先手动启动游戏!": "manual", "无法启动游戏, 请手动打开游戏": "nogame",
    "你切到别的窗口去了，已经停手": "covered", "已暂停：游戏窗口最小化或者部分在屏幕外！": "covered", "无法启动：应用正由 mcp:12ab 控制": "busy",
}


class PlainWordsTest(unittest.TestCase):
    def test_what_the_walk_back_says_is_shown_word_for_word(self):
        """这几句本来就是写给用户看的，说清了停在哪、该怎么做。不能被「窗口」「子会话」那几条整句换掉。"""
        from src.kibo.game_launcher import WAITS
        for text in (*(text for text in MORE if text.endswith("再点继续。")), *(text for pair in WAITS.values() for text in pair)):
            self.assertEqual(text, plain(text))
        self.assertTrue({end for _, end in WAITS.values()} <= set(MORE))        # 改了原文，上面那张单子也要跟着改

    def test_switched_away_is_not_a_window_that_changed(self):
        """他自己切走的，漏出来也要说成切走，不能说成「游戏窗口状态变了」。"""
        said = plain("你切到别的窗口去了，已经停手")
        self.assertIn("你切到别的窗口去了", said)
        self.assertIn("切回游戏", said)

    def test_known_messages_become_instructions(self):
        self.assertIn("自己点的窗口", plain("游戏准备暂停：需要人工确认登录、付费或弹窗"))
        self.assertIn("点「启动游戏」", plain("已打开游戏启动器，请点「启动游戏」"))
        self.assertIn("WeGame", plain("只找到 WeGame 版游戏：请先在 WeGame 里启动游戏并进入大世界，再开跑"))
        self.assertIn("跳过", plain("传送失败：加载后仍未取得同区定位"))

    def test_specific_rules_win_over_general_ones(self):
        self.assertIn("启动器", plain("未找到游戏启动器 launcher.exe，请先用启动器打开游戏"))
        self.assertIn("游戏窗口", plain("等待期间窗口不在前台"))

    def test_unknown_or_empty_text_is_kept(self):
        self.assertEqual(plain("新芽山谷 第 1/3 段 · 点 3/51"), "新芽山谷 第 1/3 段 · 点 3/51")
        self.assertEqual(plain(None), "")

    def test_every_answer_is_plain(self):
        for _needle, words in RULES:
            for jargon in ("定位模块", "子会话", "LaunchPaused", "预检", "同区"):
                self.assertNotIn(jargon, words)


class ClassifyTest(unittest.TestCase):
    def test_real_stop_messages(self):
        for text, case in (RAW | MORE).items():
            with self.subTest(text=text):
                self.assertEqual(case, classify(text))

    def test_what_kind_of_window_it_is(self):
        """「有个窗口要你点」里混着的几种要分得开：付费的只许重开一次，要登录的只能等，剧情放完就好了。首页上说的还是一种，不变。"""
        from src.kibo.plain_words import POPUPS, cause
        want = {"遇到氪金画面": "paid", "请自己关掉付费画面，回到大世界后再点继续。": "paid", "需要手动登录": "login", "请手动登录，进到大世界后再点继续。": "login",
                "请自己点「复活」。角色倒下了": "dead", "还在打架，等一等再点继续。": "fight", "请先脱战后再点继续。": "fight", "游戏里正在放剧情，看完再点继续。": "story",
                "请手动关闭公告": "notice", "需要人工确认弹窗": "popup", "需要人工确认登录、付费或弹窗": "popup", "认不出游戏停在哪一屏。请看一眼游戏": "popup"}
        for text, one in want.items():
            with self.subTest(text):
                self.assertEqual(("popup", one), (classify(text), cause(text)))
        self.assertEqual(set(POPUPS), set(want.values()))
        for text, case in (RAW | MORE).items():
            self.assertTrue(cause(text) in POPUPS if case == "popup" else cause(text) == case, text)
        self.assertEqual("kicked", cause("遇到氪金画面", "kicked"), "归好了的，只拆 popup")

    def test_anything_else_is_the_other_case(self):
        for text in ("", None, "跑图状态", "新芽山谷 第 1/3 段 · 点 3/51", "整图全部跑完"):
            self.assertEqual("other", classify(text))

    def test_what_the_check_really_says(self):
        """核对那边改了说法，这里先知道。"""
        from src.kibo import game_settings as g
        found = g.problems({g.MOUNT: "连续跳跃", "小地图锁定模式": "锁定镜头"})
        self.assertTrue(found and all(one.stop for one in found))
        self.assertEqual("setting", classify(f"还没开跑。{g.tell(found)}"))
        hint = [one._replace(stop=False) for one in found]
        self.assertEqual("other", classify(g.tell(hint)), "只是建议改的照样开跑，不算停下来")

    def test_what_the_launcher_step_says(self):
        """每一句都说清看到的是什么、去哪、做什么，界面上照原话摆，不叫人去错桌面。"""
        from src.kibo.game_launcher import HERE, NOT_OPENED, UPDATE_FIRST, UPDATE_LAUNCHER
        from src.ui.ui_state import _spoken
        want = dict(game_here="here", launcher_here="here", maybe_here="other", window_here="here", running="here", no_window="manual", no_picture="manual",
                    no_button="manual", checking="manual", no_reaction="manual", no_game="manual")
        self.assertEqual(want, {code: classify(text) for code, text in (HERE | NOT_OPENED).items()})
        self.assertEqual("update", classify(UPDATE_FIRST))
        self.assertEqual("update", classify(UPDATE_LAUNCHER))
        for code, text in (HERE | NOT_OPENED | {"updating": UPDATE_FIRST}).items():
            with self.subTest(code):
                self.assertEqual(text, plain(text))
                self.assertTrue(code == "maybe_here" or all(_spoken(text)))

    def test_every_kind_is_reachable(self):
        self.assertEqual(24, len(HELP))
        self.assertEqual(list(HELP), [name for name, _words in CASES])
        self.assertEqual("other", HELP[-1])
        from src.kibo.game_launcher import HERE
        self.assertEqual(set(HELP), {*(RAW | MORE).values(), classify(HERE["game_here"])})

    def test_no_word_is_hidden_by_an_earlier_kind(self):
        """每个关键字单独出现时，都该归到写它的那一种。写重了、写在后面永远轮不到的，这里会报。"""
        for name, words in CASES:
            for word in words:
                with self.subTest(case=name, word=word):
                    self.assertEqual(name, classify(word))

    def test_what_is_wrong_with_the_computer(self):
        for text, kind in {"显示设置自动HDR已打开, 可能导致任务运行异常!": "hdr", "AMD Radeon 滤镜": "filter",
                           "NVIDIA RTX HDR 已启用，可能导致功能异常！\n可尝试按 Alt+F3 将其关闭。": "filter",      # 要关的是显卡那边的
                           "分辨率800x600检查失败, 部分任务可能无法正常运行!": "size", "PC版需要管理员权限，请以管理员权限重启此应用！": "admin",
                           "Windows 未接收鼠标输入，请检查游戏和助手的权限": "admin", "截到的游戏画面只有一角。请把游戏关掉重开，再点开始。": "cut"}.items():
            with self.subTest(text=text):
                self.assertEqual("pc", classify(text))
                self.assertEqual(kind, pc_kind(text))
                self.assertIn(kind, PC)
        self.assertEqual("size", pc_kind(""))             # 说不清时给最常见的那一样

    def test_launcher_messages_are_all_known(self):
        """启动流程每一句停下来的话都要归得进去。新加一句认不出的，这里会提醒。"""
        unknown = {"窗口状态未确认", "等待期间窗口身份不明确", "等待期间游戏窗口已变化", "等待状态与操作目标冲突", "游戏窗口或尺寸已变化"}
        said = set()
        for node in ast.walk(ast.parse(LAUNCHER.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and getattr(node.exc.func, "id", "") == "LaunchPaused":
                said |= {n.value for n in ast.walk(node.exc) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        said -= {"点击", "就绪", "等待", "未知"}
        self.assertGreater(len(said), 25)
        self.assertEqual(set(), {text for text in said if classify(text) == "other"} - unknown)


class PageNameTests(unittest.TestCase):
    """叫他去「哪一页」，左栏里就得有叫这个名字的。规矩在 docs/spec/ui-layout.md「页叫什么」。"""
    SAID_IN = "src/kibo/run_summary.py", "src/kibo/goto.py", "src/kibo/channel/tools.py"

    def said(self):
        from src.ui.texts import TEXTS
        yield from TEXTS.items()
        for path in self.SAID_IN:
            for node in ast.walk(ast.parse((LAUNCHER.parents[2] / path).read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    yield f"{path}:{node.lineno}", node.value

    def test_every_page_it_names_is_really_there(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from src.ui.panels import named, registry
        off = "find", "egg", "route", "gather"                 # 登记着，可是拿掉了的那四页，见 registry._ROWS
        pages = {named(page.name) for key, page in registry.PAGES.items() if key not in off} | {"开始旅程"}          # 最后这个是游戏自己的一页
        seen = set()
        for where, text in self.said():
            for name in re.findall("「([^」{]+)」(?:[这那]一)?页", text):
                seen.add(name)
                with self.subTest(where=where, name=name):
                    self.assertIn(name, pages)
        self.assertIn("地图", seen)

    def test_one_name_for_our_map_and_one_for_the_games(self):
        """我们的那一页左栏里写「地图」；游戏里按 M 打开的那张叫「游戏里的大地图」。混着叫，他会去错的那一张上找。"""
        from src.ui.texts import TEXTS
        for where, text in self.said():
            with self.subTest(where):
                self.assertNotIn("「大地图」", text)
                self.assertNotIn("「关于」", text, "新界面没有这一页，在「设置」里的「更新和关于」")
                if where in TEXTS and where != "map.credit":    # 点位资料的署名，照原来的写
                    self.assertEqual(text.count("大地图"), text.count("游戏里的大地图"), text)


if __name__ == "__main__":
    unittest.main()
