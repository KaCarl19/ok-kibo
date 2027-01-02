"""从打开软件到进大世界的那一条路（docs/spec/start.md）：连助手、点启动器和标题页、软件打开时自己带一回。

启动流程用真的，后台桌面是假的：窗口、画面、两个助手和钟都在内存里，不连接任何设备，也不留截图。
"""
import sys
import time
import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from contextlib import nullcontext
from unittest.mock import Mock, patch

import src.kibo.map_service  # noqa: F401  它会把 bsm 的位置加进搜索路径
from src.kibo import camera, game_launcher as launch, kicked, startup_apps  # noqa: F401  startup_apps 要先装好：下面有的用例把 threading 换成假的
from src.kibo.camera_agent import ChildInputError
from src.kibo.channel import pages
from src.kibo.servers import Proof
from src.tasks.AIControlTask import AUTO, PAID, RISK
from src.ui import ok_patches
from tests.test_pages import FIGHT, FLY, WALK, look as seen_as, real, world as outdoors

SESSION = 7
# 拦没拦着记在 kicked 模块里，别带到别的测试去：patch.multiple(kicked, **UNHELD)
UNHELD = dict(_held=None, _going=None, _told=None, _said=("", float("-inf")), _left=None, _file=None, _who=None)


class BootConnectionTests(unittest.TestCase):
    """使用框架实际的重连循环，以内存传输代替所有文件读取和联网。"""
    def setUp(self):
        from ok.child_session import client, host
        from ok.child_session.protocol import AgentError

        self.error = AgentError
        self.info = dict(pid=72, port=8172, started=305., session=SESSION, elevated=True)
        root = str(Path(camera.__file__).absolute().parents[2])
        self.shared = client.AgentClient(root)
        self.enterContext(patch.object(host, "project_dir", return_value=root))
        self.enterContext(patch.object(client.AgentClient, "agent_info", side_effect=lambda: self.info.copy()))
        self.enterContext(patch.object(client, "logger"))
        self.wire = self.enterContext(patch.object(client, "protocol"))
        self.socket = self.enterContext(patch.object(client, "socket"))
        self.socket.create_connection.side_effect = lambda *args, **kwargs: Mock()
        self.sent = []
        self.wire.send_message.side_effect = lambda sock, message: self.sent.append(message["cmd"])
        self.wire.read_message.side_effect = self.reply
        self.fail_on = None
        self.ping = dict(ok=True, elevated=True, session=SESSION)

    def reply(self, reader):
        if self.sent[-1] == self.fail_on:
            raise ConnectionResetError()
        return self.ping.copy(), None

    def test_opening_the_launcher_is_never_replayed(self):
        """框架断线会自己重连再发一遍。启动器开没开成不知道的时候，不能再开第二个。"""
        self.fail_on = "launch"
        with self.assertRaisesRegex(launch.LaunchPaused, "启动器"):
            with camera._boot_connection(self.shared, SESSION) as agent:
                agent.request("launch")
        self.assertEqual(self.sent, ["hello", "ping", "launch"])
        self.assertIsNone(agent._sock)
        self.assertIsNone(self.shared._sock)

    def test_the_number_windows_gave_is_in_the_log(self):
        """启动器在里面开不了（错误 50），助手说得出数字。界面上只说不清楚开没开成，数字要留在日志里，电脑上的用户名不写。"""
        self.wire.read_message.side_effect = lambda _reader: (dict(error="launch failed: OSError(22, '不支持该请求。', 'C:\\\\Users\\\\某人\\\\launcher.exe', 50)") if self.sent[-1] == "launch" else self.ping.copy(), None)
        with self.assertRaises(launch.LaunchPaused), self.assertLogs(launch.logger, "WARNING") as log:
            with camera._boot_connection(self.shared, SESSION) as agent:
                agent.request("launch")
        said = "".join(log.output)
        self.assertIn("50)", said)
        self.assertNotIn("某人", said)

    def test_unclear_answer_to_opening_the_launcher_stops(self):
        with self.assertRaisesRegex(launch.LaunchPaused, "启动器"):
            with camera._boot_connection(self.shared, SESSION) as agent:
                self.ping["ok"] = False
                agent.request("launch")
        self.assertEqual(self.sent, ["hello", "ping", "launch"])

    def test_only_selector_is_restored_after_a_lost_answer(self):
        self.fail_on = "launch"
        with self.assertRaises(launch.LaunchPaused):
            with camera._boot_connection(self.shared, SESSION) as agent:
                agent.call("configure", window=launch.LAUNCHER_WINDOW)
                agent.request(self.fail_on)
        self.assertEqual(self.sent, ["hello", "ping", "configure", "launch",
                                     "hello", "ping", "configure"])
        self.assertEqual(self.wire.send_message.call_args.args[1]["window"], launch.GAME_WINDOW)

    def test_ordinary_agent_is_fine_but_its_permission_must_not_change(self):
        self.info["elevated"] = self.ping["elevated"] = False
        with camera._boot_connection(self.shared, SESSION) as agent:
            self.info["elevated"] = True
            with self.assertRaises(launch.LaunchPaused):
                agent.request("front")
        self.assertEqual(self.sent, ["hello", "ping"])

    def test_permission_that_differs_from_the_registration_is_rejected(self):
        self.ping["elevated"] = False
        with self.assertRaises(launch.LaunchPaused):
            with camera._boot_connection(self.shared, SESSION):
                self.fail("权限不一致")
        self.assertEqual(self.sent, ["hello", "ping"])

    def test_unchanged_session_with_new_agent_is_rejected_before_send(self):
        with camera._boot_connection(self.shared, SESSION) as agent:
            self.info["started"] += 1
            with self.assertRaises(self.error):
                agent.call("window_info")
        self.assertEqual(self.sent, ["hello", "ping"])

    def test_wrong_binding_never_touches_transport(self):
        for change in (dict(pid=True), dict(session=SESSION+1), dict(started=float("nan")),
                       dict(port=0), dict(elevated=1)):
            with self.subTest(change=change), patch.dict(self.info, change):
                with self.assertRaises(launch.LaunchPaused):
                    with camera._boot_connection(self.shared, SESSION):
                        self.fail("错误的连接身份")
        self.assertEqual(self.sent, [])
        self.socket.create_connection.assert_not_called()

    def test_boot_reads_registration_from_current_project_client(self):
        """A stale shared client must not hide the active desktop-path agent."""
        from ok.child_session import client

        self.shared._agent = (self.info["pid"], self.info["port"])

        self.shared.agent_info = Mock(
            side_effect=AssertionError("boot must not read the shared client's stale registration"))
        client.AgentClient.agent_info.side_effect = lambda: self.info.copy()
        with camera._boot_connection(self.shared, SESSION) as agent:
            self.assertIsNotNone(agent)

        self.assertEqual(self.sent, ["hello", "ping"])

    def test_probe_with_different_session_never_enters_prepare(self):
        self.ping.update(session=SESSION+1)
        with self.assertRaises(launch.LaunchPaused):
            with camera._boot_connection(self.shared, SESSION):
                self.fail("助手会话不匹配")
        self.assertEqual(self.sent, ["hello", "ping"])


# ---- 假的后台桌面 ----

def box(name, x=.5, y=.5, size=(1280, 720)):
    return NS(name=name, x=x * size[0] - 40, y=y * size[1] - 15, width=80, height=30, confidence=.99)


def page(*names, circle=False, at=None):
    """一张游戏画面。字从上往下排，at 把某个字放到指定的地方。"""
    spots = at or {}
    return NS(shape=(720, 1280, 3), circle=circle, boxes=[box(name, *spots.get(name, (.5, .3 + .05 * i))) for i, name in enumerate(names)])


def launcher(*more, button="启动游戏"):
    size = (1280, 772)
    return NS(shape=(772, 1280, 3), circle=False, boxes=[box(name, x, .5, size) for x, name in zip((.55, .65), more)]
              + ([box(button, .805, .895, size)] if button else []))


BLACK, CHECKING, HALF = page(), page("蓝色星原", "正在检查更新…(12.00%)"), page("适龄提示", "确定")      # 最后一张是淡入到一半、认错了的标题页
TITLE = page("AppVer:1.0.0.30", "适龄提示", "·开始旅程·", at={"·开始旅程·": (.25, .75)})
LOADING, WORLD = page("加载中"), page("编队", "骑乘", "动作表情", circle=True)
HOME, LEAVE = page("家园中枢", circle=True), page("是否要离开家园？", "确认", "取消", at={"确认": (.6, .65)})
LAUNCHER_CLICK, TITLE_CLICK, PRESS_H, LEAVE_CLICK = ("launcher_click", .8, .89), ("click", .25, .75), ("tap", "h"), ("click", .6, .65)


def shown(look):
    """场景测试里的一屏（真图上的字和位置），拿来当后台桌面的画面。"""
    return NS(shape=(720, 1280, 3), circle=look.minimap, signs=look.signs, mounted=look.mounted,
              boxes=[box(word.text, word.x, word.y) for word in look.words])


ESC, AGAIN = ("tap", "esc"), "再点继续。"
BAG = shown(real("背包"))
SETTINGS = shown(seen_as(("设置", .049, .041), ("其他", .160, .156), ("脱离卡死", .214, .808), ("恢复默认设置", .785, .809), ("其他", .727, .911)))
ODD = [shown(seen_as(*[(f"没见过的字{name}{k}", .2 + .15 * (k % 4), .2 + .12 * (k // 4)) for k in range(8)])) for name in "一二三四"]
STORY = shown(seen_as(("某某", .5, .78), ("你终于来了，我等你很久了。", .5, .85)))


def until(view, action):
    """这一屏一直停着，收到这一下才往后走。"""
    return NS(view=view, action=action)


ON_TITLE, AT_HOME, ASKED = until(TITLE, TITLE_CLICK), until(HOME, PRESS_H), until(LEAVE, LEAVE_CLICK)


class Stopped(Exception):
    """用户点了停止。"""


class Desk:
    """假的后台桌面：框架助手看窗口、截图、开启动器，输入助手点和按，时间自己拨。
    views 是游戏画面，看一眼换一张（until 的等点了才换），最后一张一直用；sent 是真的发出去的每一下。"""

    def __init__(self, case, *views, opened=False):
        self.views, self.now, self.target, self.sent = list(views), 0., launch.GAME_WINDOW, []
        self.game = dict(session=SESSION, hwnd=51, exists=opened, foreground=False, width=1280, height=720)
        # 刚打开的启动器常常不是前台窗口，前面还压着别的
        self.starter = dict(session=SESSION, hwnd=81, exists=False, foreground=False, width=1280, height=772,
                            foreground_window={"class": "Notepad", "title": "不应写进日志"})
        self.starter_page, self.answers, self.on_look, self.stopped = launcher(), [], lambda: None, False
        self.current, self.child, self.own = 1, SESSION, ""
        self.manager = NS(uses_child_session=lambda: True, child_session_client=lambda: self)
        self.task = NS(config={launch.RISK: True}, _game_lang=None, log_info=Mock(), ocr_default_threshold=.2, ocr_fun=lambda lib: self.ocr)
        self.helper = NS(ensure=Mock(return_value=dict(session=SESSION)), call=Mock(side_effect=self.press), close=Mock())
        for each in (patch.object(launch, "time", NS(monotonic=lambda: self.now, sleep=self.sleep)),
                     patch("src.kibo.channel.work.SHOTS", Path(case.enterContext(TemporaryDirectory()))),          # 开一件作业先清掉上一次的图：别清掉用户那里的
                     patch.object(launch, "save_shot"), patch("src.kibo.game_version.note"),
                     patch.object(launch, "game_path", return_value=Path("X:/game/AzurPromilia.exe")),
                     patch.object(launch, "launcher_path", return_value=Path("X:/app/launcher.exe")),
                     patch.object(launch, "on_own_desktop", side_effect=lambda game: self.own), patch.object(launch, "_processes", return_value=[]), patch("src.tasks.AIControlTask._met"),          # 认出外服会记进 user_data，那是主人的
                     patch.object(launch, "of_game", return_value=Proof("zh-CN", "", False)),       # 假路径上没有文件，认不出是哪个服
                     patch.object(camera, "_boot_connection", side_effect=lambda shared, session: nullcontext(shared)),
                     patch("ok.child_session.win_api.current_session_id", side_effect=lambda: self.current),
                     patch("ok.child_session.win_api.child_session_id", side_effect=lambda: self.child),
                     patch("bsm.calibrate.detect_minimap", side_effect=lambda image: (1, 1, 1) if image.circle else None),
                     patch("bsm.mount.detect_mount_state", return_value=None),
                     patch("src.tasks.AIControlTask.look_at", side_effect=self.look_at)):
            case.enterContext(each)

    def sleep(self, seconds):
        self.now += seconds
        if self.now > 900:
            raise AssertionError("模拟流程停不下来")

    def ocr(self, area, image, match, scale, threshold, lib):
        from src.kibo.game_locale import observe
        observe(self.task, [one.name for one in image.boxes])
        self.on_look()
        return image.boxes, None

    @staticmethod
    def look_at(task, image, boxes):
        """像素检查（加载、传送面板、首领血条、骑没骑）看的是真画面，假画面上写着是什么就是什么。"""
        return pages.Look(pages.read(boxes, 1280, 720), image.circle, getattr(image, "mounted", None), signs=getattr(image, "signs", frozenset()),
                          lang=getattr(task, "_game_lang", None) or "")

    # 框架助手
    def call(self, cmd, **args):
        if cmd == "configure":
            self.target = args["window"]
        elif cmd == "window_info":
            return dict(self.starter if self.target is launch.LAUNCHER_WINDOW else self.game)
        elif cmd == "launch":
            self.sent.append(("launch", Path(args["path"]).name))
            self.starter["exists"] = True
        elif cmd == "front":
            self.game["foreground"] = True
        else:
            raise AssertionError(f"没想到会叫框架助手做「{cmd}」")
        return {"ok": True}

    try_call = call

    def frame(self):
        self.now += .2
        if self.target is launch.LAUNCHER_WINDOW:
            return self.starter_page
        if not self.game["exists"]:
            from ok.child_session.protocol import AgentError
            raise AgentError("窗口不在了")                         # 框架助手这时回的是出错，不是没有新画面
        while hasattr(first := self.views[0], "action"):
            if first.action not in self.sent:
                return first.view
            self.views.pop(0)
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]

    # 输入助手
    def press(self, cmd, **args):
        if cmd == "ping":
            return dict(ok=True, session=SESSION, launcher_click_v1=True)
        if cmd == "launcher_click":
            self.answers and self.answers.pop(0)()             # 要让它先出一次错，就往 answers 里放
            self.game["exists"] = True
        self.sent.append((cmd, round(args["x"], 2), round(args["y"], 2)) if "x" in args else (cmd, args.get("key")))
        return dict(ok=True, launcher_click_v1=True, **({"closed": ["Notepad"]} if cmd == "launcher_click" else {}))

    def check(self):
        if self.stopped:
            raise Stopped()

    def enter(self, **more):
        return camera.enter_world(self.task, self.manager, SESSION, self.check, self.helper, sleep=self.sleep, **more)

    @property
    def logs(self):
        return "\n".join(str(one.args[0]) for one in self.task.log_info.call_args_list)


class EnterWorldTests(unittest.TestCase):
    def test_sign_in_rewards_are_not_credentials(self):
        for phrase in ("每日登录", "累计登录3天", "连续登录", "登录第3天", "登录即可", "七日登录", "首日登录", "初次登录", "每曰登录", "每日登录1"):
            for ask in ("", "一键登录", "请输入验证码", "登录", "立即登录", "请输入密码"):
                view = page("星临旅记", phrase, "第3天", "已领取", ask)
                with self.subTest(phrase=phrase, ask=ask):
                    self.assertEqual(bool(ask), launch.decision(view.boxes, False)[0] == "需要手动登录")
                    self.assertEqual(bool(ask), pages.recognise(Desk.look_at(NS(), view, view.boxes)).scene == "login")

    def test_login_button_cannot_join_the_next_reward_label(self):
        for button in ("点击登录", "游客登录", "快速登录", "去登录", "快速登陆", "游客登录G", "快速登录（推荐）",
                       "请重新登录", "再次登录", "继续登录", "请登录", "手机登录", "邮箱登录", "哔哩哔哩登录", "使用微信登录", "请使用微信登录", "登录已过期，请重新登录", "先登录", "G登录"):
            for names in (("签到", button, "第3天", "已领取"), (button, "7天奖励", "签到"),
                          ("日常活跃", "周常活跃", "每日登录", button, "第3天", "已领取")):
                view = page(*names)
                with self.subTest(names):
                    self.assertEqual(("需要手动登录", None), launch.decision(view.boxes, False))
                    self.assertEqual("login", pages.recognise(Desk.look_at(NS(), view, view.boxes)).scene)

    def test_first_catch_must_not_take_the_daily_reward_shortcut(self):
        for names in (("选择小屋", "查看详情"), ("一键放生",), ("月卡", "一键放生"), ("选择小屋",), ("查看详情",), ("奇波图鉴已解锁",)):
            mixed = page("获得", *names, "点击下方空白处关闭")
            self.assertIsNone(launch.decision(mixed.boxes, False, close_monthly=True)[1])
            self.assertIn(pages.recognise(Desk.look_at(NS(), mixed, mixed.boxes)).scene, ("popup", "paid"))

    def test_sign_in_goes_back_without_claiming(self):
        for line in ("游客登录即可获得奖励", "游客登录第3天获得奖励"):
            prompt = page(line, "点击下方空白处关闭")
            self.assertEqual(("需要手动登录", None), launch.decision(prompt.boxes, False, close_monthly=True))
            self.assertEqual("login", pages.recognise(Desk.look_at(NS(), prompt, prompt.boxes)).scene)
        reward = page("每日登录", "奖励", "获得", "可领取", "点击下方空白处关闭")
        self.assertNotIn(pages.recognise(Desk.look_at(NS(), reward, reward.boxes)).scene, ("reward", "monthly_card"))
        self.assertIsNone(launch.decision(reward.boxes, False, close_monthly=True)[1])
        sign = page("星临旅记", "每日登录", "第3天", "已领取")
        desk = Desk(self, until(sign, ESC), WORLD, opened=True)
        desk.enter()
        self.assertEqual([ESC], desk.sent)

    def test_extra_title_requires_real_stable_button_and_review(self):
        def title(word="新篇启程", at=(.15, .07)):
            return page("AppVer:1.1", "适龄提示", "开始旅程", word, at={"开始旅程": (.52, .82), word: at})

        extra, action = title(), ("click", .52, .82)
        self.assertEqual((launch._TITLE_UNCLEAR, None), launch.decision(extra.boxes, False))
        with patch.object(launch, "EXTRA_TITLE", True):
            desk = Desk(self, until(extra, action), WORLD, opened=True)
            opened = Mock()
            desk.enter(opening=opened)
            self.assertEqual([action], desk.sent)
            self.assertGreaterEqual(desk.now, 8.)
            opened.assert_called()
            for bad in (title(at=(.5, .5)), title("×"), title("购买"), title("确认"), title("立即更新"),
                        title("开始旅程"), title("登录"), title("重新连接"), title("公告")):
                self.assertIsNone(launch.loose_entry(bad.boxes, bad.shape[:2]))
            changed = Desk(self, *([extra] * 6), page("购买"), WORLD, opened=True)
            changed.game["foreground"] = True
            changed.enter()
            self.assertEqual([], changed.sent)
            self.assertIsNone(launch.loose_entry(title("立即领取").boxes, extra.shape[:2]))
            extra.boxes[2].name = "开始 旅程"
            self.assertIsNone(launch.loose_entry(extra.boxes, extra.shape[:2]))

    def test_from_nothing_to_the_world_presses_each_button_once(self):
        """启动器不在前台、标题页淡入时认错、点完以后标题还停着几眼：都不耽误，也不多点。"""
        desk = Desk(self, BLACK, CHECKING, HALF, HALF, ON_TITLE, TITLE, TITLE, TITLE, LOADING, WORLD)
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK, TITLE_CLICK], desk.sent)
        self.assertFalse(launch.LOCK.locked())

    def test_the_daily_claim_page_passes_by_itself(self):
        """主人 2026-12-24 04:44：领月卡那一屏被当成要花钱的，三眼就停了，人还得自己去弄。"""
        claim, faded = page("累计订阅剩余：151天", "点击任意处领取今日订阅配送(5)"), page("累计订阅剩余：151天")
        items = page("获得", "点击下方空白处关闭")
        desk = Desk(self, claim, claim, faded, faded, faded, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)
        asked = Desk(self, claim, faded, faded, items, opened=True)
        with self.assertRaises(launch.LaunchPaused) as stop:
            asked.enter()
        self.assertEqual(("请手动关闭每日奖励画面", []), (str(stop.exception), asked.sent))       # 首页照这句问他以后要不要自己关
        shut = Desk(self, claim, faded, items, items, WORLD, WORLD, WORLD, opened=True)
        shut.game["foreground"] = True
        shut.enter(monthly=True)                                # 默认就替他关：领取那一屏不碰，后面那张只点一下下方空白
        self.assertEqual([("click", .5, .9)], shut.sent)
        stuck = Desk(self, claim, opened=True)
        with self.assertRaises(launch.LaunchPaused) as stop:
            stuck.enter()
        self.assertEqual(("请手动关闭每日奖励画面", []), (str(stop.exception), stuck.sent))
        self.assertLess(stuck.now, 60)                          # 一直不动的，别叫人干等三分钟

    def test_open_on_the_own_desktop_is_said_before_anything_is_opened(self):
        """用户 2026-12-24：自己桌面上开着游戏，后台白等两分半，只说「请手动点」。"""
        for own in ("game_here", "launcher_here"):
            desk = Desk(self, WORLD)
            desk.own = own
            with self.subTest(own), self.assertLogs("ok.kibo.game_launcher", "INFO") as log, self.assertRaises(launch.LaunchPaused) as stop:
                desk.enter()
            self.assertEqual((launch.HERE[own], [], 0.), (str(stop.exception), desk.sent, desk.now))
            self.assertIn(f"原因={own}", "".join(log.output))
        opened = Desk(self, WORLD, opened=True)
        opened.own = "game_here"
        opened.enter()                                          # 后台那个已经开着，自己桌面上有什么都不管

    def test_not_sure_about_the_own_desktop_is_said_and_goes_on(self):
        desk = Desk(self, WORLD)
        desk.own = "maybe_here"
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK], desk.sent)
        self.assertIn(launch.HERE["maybe_here"], desk.logs)

    def test_window_over_the_button_is_closed_and_then_pressed(self):
        """关挡着的窗口要几秒，点击请求过期了没点下去：重新看一遍画面再点，只点成一次。"""
        desk = Desk(self, WORLD)

        def late():
            raise ChildInputError("启动器点击请求已过期")
        desk.answers.append(late)
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK], desk.sent)
        self.assertEqual(3, sum(one.args[0] == "launcher_click" for one in desk.helper.call.call_args_list) + 1)
        self.assertIn("已关闭 1 个窗口", desk.logs)
        self.assertNotIn("不应写进日志", desk.logs)

    def test_title_may_take_as_long_as_it_wants(self):
        slow = [BLACK, CHECKING, HALF, CHECKING] * 24                          # 认了一百多秒都不是标题页
        desk = Desk(self, *slow, ON_TITLE, LOADING, WORLD, opened=True)
        desk.enter()
        self.assertGreater(desk.now, 150)
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_home_is_left_first(self):
        """确认框要点了才走。点之前同样再看一眼，看的是那句「离开家园」和「确认」，不是标题页。"""
        for foreground in (True, False):                                        # 被别的窗口挡在后面也出得来
            desk = Desk(self, AT_HOME, HOME, ASKED, LOADING, WORLD, opened=True)
            desk.game["foreground"] = foreground
            with self.subTest(foreground=foreground):
                desk.enter()
                self.assertEqual([PRESS_H, LEAVE_CLICK], desk.sent)

    def test_question_that_is_not_fully_drawn_yet_is_looked_at_again(self):
        half = page("是否要离", "确认", "取消")
        desk = Desk(self, AT_HOME, half, half, ASKED, LOADING, WORLD, opened=True)
        desk.enter()
        self.assertEqual([PRESS_H, LEAVE_CLICK], desk.sent)
        desk = Desk(self, AT_HOME, half, opened=True)                           # 一直认不全就停，不乱点
        with self.assertRaisesRegex(launch.LaunchPaused, "弹窗"):
            desk.enter()
        self.assertEqual([PRESS_H], desk.sent)

    def test_game_that_starts_at_home_ends_up_in_the_world(self):
        desk = Desk(self, ON_TITLE, LOADING, AT_HOME, ASKED, LOADING, WORLD)
        desk.enter()
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK, TITLE_CLICK, PRESS_H, LEAVE_CLICK], desk.sent)

    def test_already_there_presses_nothing(self):
        desk = Desk(self, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)

    # ---- 停在游戏里的别的页面 ----

    def test_whatever_page_it_is_parked_on_it_walks_back_by_itself(self):
        """原来停在背包、角色这些页面里要干等三分钟，然后请用户自己关。"""
        for name, view in {"背包": BAG, "设置": SETTINGS, **{one: shown(real(one)) for one in (
                "角色", "角色·定弦", "编队", "奇波小屋", "奇波小屋·筛选")},
                **{title: shown(seen_as((title, .06, .04), ("继续", .8, .9), ("一段说明", .5, .5))) for title in ("星临图志", "任务", "帕米邮局", "活动")}}.items():
            desk = Desk(self, until(view, ESC), WORLD, opened=True)
            with self.subTest(name):
                desk.enter()
                self.assertEqual([ESC], desk.sent)
                self.assertLess(desk.now, 15)
                self.assertIn("先回到大世界", desk.logs)
                self.assertFalse(launch.LOCK.locked())

    def test_not_knowing_the_server_yet_changes_nothing_here(self):
        """黑屏、加载时认不出是哪个服，看画面的那边留空；开游戏这条路照国服的走，该点的照点，不多等。"""
        from dataclasses import replace
        usual = Desk.look_at
        for view, press in ((shown(real("奇波介绍页")), ("click", .12, .6)), (BAG, ESC)):
            with patch.object(Desk, "look_at", staticmethod(lambda *args: replace(usual(*args), lang=""))):
                desk = Desk(self, until(view, press), WORLD, opened=True)
            desk.enter()
            self.assertEqual([press], desk.sent)
            self.assertLess(desk.now, 15)

    def test_mail_can_mention_logging_in_without_stopping_startup(self):
        for text in ("更新完成后请重新登录游戏即可", "活动期间前往登录即可领取", "使用手机登录的玩家"):
            mail = shown(seen_as(("邮件", .06, .04), (text, .52, .32)))
            desk = Desk(self, until(mail, ESC), WORLD, opened=True)
            desk.enter()
            self.assertEqual([ESC], desk.sent)

    def test_capture_screen_and_the_page_after_a_first_catch(self):
        """停在星结界面、头一次抓到的介绍页，也自己退出来，正被追着打的时候一样。介绍页上的图标会认成「￥」，不是付费画面。"""
        g, blank = ("tap", "g"), ("click", .12, .6)
        fight = shown(outdoors(*FIGHT[:-1], signs=frozenset(("首领血条",))))
        for page_now, out in ((real("星结界面"), g), (real("星结界面·骑着"), g), (real("星结界面", ("当前状态无法星结", .58, .48)), g),
                              (real("奇波介绍页"), blank), (real("奇波介绍页", ("￥", .62, .60)), blank)):
            for after in ([], [fight] * 9):
                desk = Desk(self, until(shown(page_now), out), *after, WORLD, opened=True)
                with self.subTest(page_now.words[0].text, after=len(after)):
                    desk.enter()
                    self.assertEqual([out], desk.sent)
                    self.assertNotIn("付费", desk.logs)

    def test_pages_under_pages_are_closed_one_by_one(self):
        """主菜单里打开的背包：关掉背包回到主菜单，再关主菜单。地图上的筛选、世界等级也是一层一层关。"""
        menu, area, panel, chart = (shown(real(name)) for name in ("主菜单", "大地图·筛选", "等级面板·现在", "大地图"))
        for first, then in ((BAG, menu), (area, chart), (panel, chart)):
            desk = Desk(self, opened=True)
            desk.views = [NS(view=first, action=ESC), NS(view=then, action="第二下"), WORLD]
            desk.game["foreground"] = True
            pressed = desk.press

            def press(cmd, **args):
                got = pressed(cmd, **args)
                if len(desk.sent) == 2 and cmd != "ping":
                    desk.sent.append("第二下")                                     # 菜单、地图原来就会关，点叉还是按 Esc 都行
                return got
            desk.helper.call.side_effect = press
            desk.enter()
            self.assertEqual([ESC, "第二下"], [desk.sent[0], desk.sent[2]])
            self.assertIn(desk.sent[1][0], ("tap", "click"))

    def test_deep_inside_home_it_comes_all_the_way_out(self):
        """「家园中枢」那一页上写着家园中枢，原来当成就在家园里，按了 H 没有用，等到超时。"""
        hub, home, ask = shown(real("家园中枢")), shown(real("家园")), shown(real("离开家园的框"))
        desk = Desk(self, until(hub, ESC), until(home, PRESS_H), until(ask, ("click", .65, .61)), LOADING, WORLD, opened=True)
        desk.enter()
        self.assertEqual([ESC, PRESS_H, ("click", .65, .61)], desk.sent)
        desk = Desk(self, until(ask, ("click", .65, .61)), LOADING, WORLD, opened=True)          # 走之前就停在那个框上
        desk.enter()
        self.assertEqual([("click", .65, .61)], desk.sent)

    def test_page_that_will_not_close_says_where_it_is_and_what_to_do(self):
        desk = Desk(self, BAG, opened=True)
        with self.assertRaises(launch.LaunchPaused) as caught:
            desk.enter()
        said = str(caught.exception)
        self.assertEqual([ESC] * 3, desk.sent)
        self.assertLess(desk.now, 60)
        for part in ("背包", "按了 3 次 Esc", AGAIN):
            self.assertIn(part, said)
        launch.save_shot.assert_called()

    def test_picture_that_stands_still_does_not_hold_it_up(self):
        """背包是静止的，截图接口十来秒才给一张新的：进来时看到的那一张先用上，不用干等。"""
        desk = Desk(self, until(BAG, ESC), WORLD, opened=True)
        moving, last = desk.frame, [None, 0.]

        def frame():
            view = moving()
            if view is last[0] and desk.now - last[1] < 10:
                return None
            last[:] = [view, desk.now]
            return view
        desk.frame = frame
        desk.enter()
        self.assertEqual([ESC], desk.sent)
        self.assertLess(desk.now, 25)

    def test_nothing_is_pressed_while_something_else_is_in_front(self):
        """按键是打给最前面那个程序的。游戏在后面就先切到前面来，切不过来就一下都不按。"""
        desk = Desk(self, until(BAG, ESC), WORLD, opened=True)
        desk.enter()                                                            # 一开始就在后面
        self.assertEqual([ESC], desk.sent)
        desk = Desk(self, BAG, opened=True)
        desk.call = desk.try_call = lambda cmd, call=desk.call, **args: {"ok": True} if cmd == "front" else call(cmd, **args)
        with self.assertRaisesRegex(launch.LaunchPaused, "最前面"):
            desk.enter()
        self.assertEqual([], desk.sent)
        desk = Desk(self, BAG, opened=True)                                     # 正要按的时候被别的窗口挡住：别说成「按了几次都没反应」
        desk.game["foreground"], looks = True, []

        def look():
            looks.append(1)
            desk.game["foreground"] = len(looks) < 3
        desk.on_look = look
        desk.call = desk.try_call = lambda cmd, call=desk.call, **args: {"ok": True} if cmd == "front" else call(cmd, **args)
        with self.assertRaises(launch.LaunchPaused) as caught:
            desk.enter()
        self.assertEqual([], desk.sent)
        self.assertIn("最前面", str(caught.exception))
        self.assertNotIn("Esc", str(caught.exception))

    def test_unknown_page_gets_two_or_three_tries(self):
        """先等一等，再按 Esc 看有没有变；每一下前后都认一遍整屏。换了一页就接着按，最多三下；连着两下没反应就停。"""
        desk = Desk(self, until(ODD[0], ESC), WORLD, opened=True)
        desk.enter()
        self.assertEqual([ESC], desk.sent)
        self.assertGreater(desk.now, 10)
        desk = Desk(self, ODD[0], opened=True)
        with self.assertRaises(launch.LaunchPaused) as caught:
            desk.enter()
        self.assertEqual([ESC] * 2, desk.sent)
        self.assertLess(desk.now, 60)
        self.assertIn("认不出", str(caught.exception))
        self.assertTrue(str(caught.exception).endswith(AGAIN))
        wordy = shown(seen_as(*[(f"没见过的字{k}，领取后可继续确认", .2 + .15 * (k % 4), .2 + .12 * (k // 4)) for k in range(8)]))
        desk = Desk(self, until(wordy, ESC), WORLD, opened=True)                # 整段说明里有「继续」「确认」，不等于有个框要人点
        desk.enter()
        self.assertEqual([ESC], desk.sent)
        desk = Desk(self, opened=True)                                          # 按一下换一页，换到第四页还是没见过
        desk.frame = lambda: (desk.sleep(.2), ODD[min(len(desk.sent), 3)])[1]
        with self.assertRaisesRegex(launch.LaunchPaused, "按了 3 次 Esc，还是认不出"):
            desk.enter()
        self.assertEqual([ESC] * 3, desk.sent)

    def test_unknown_page_with_a_button_that_cannot_be_undone(self):
        for word in ("切换账号", "脱离卡死", "恢复默认设置"):                      # 「切换账号」标题页、登录画面上也有：照登录办，等用户，一下都不按
            view = NS(**{**vars(ODD[0]), "boxes": [*ODD[0].boxes, box(word, .8, .8)]})
            desk = Desk(self, view, opened=True)
            with self.subTest(word), self.assertRaisesRegex(launch.LaunchPaused, "登录" if word == "切换账号" else word[:4]):
                desk.enter()
            self.assertEqual([], desk.sent)
            self.assertTrue(word == "切换账号" or desk.now < 30)
        desk = Desk(self, until(ODD[1], ESC), view, opened=True)                 # 按了一下才冒出来的，不按第二下
        with self.assertRaisesRegex(launch.LaunchPaused, "恢复默认"):
            desk.enter()
        self.assertEqual([ESC], desk.sent)

    def test_story_is_waited_for_and_never_pressed(self):
        """剧情、过场没有真图。像的就等，先告诉用户，最多三分钟；看完了自己接着走。"""
        for view in (STORY, shown(seen_as(signs=frozenset(("对话",)))), shown(seen_as(signs=frozenset(("过场",)))), page("一行字幕")):
            desk = Desk(self, *[view] * 30, WORLD, opened=True)
            desk.enter()
            self.assertEqual([], desk.sent)
            self.assertIn("请看完这段剧情", desk.logs)
            desk = Desk(self, view, opened=True)
            with self.assertRaises(launch.LaunchPaused) as caught:
                desk.enter()
            self.assertEqual([], desk.sent)
            self.assertIn("看完这段剧情，再点继续", str(caught.exception))
            self.assertTrue(180 <= desk.now < 200, desk.now)
        self.assertEqual(1, desk.logs.count("最多等 3 分钟"))                    # 说一遍就够

    def test_a_few_words_for_a_moment_are_not_called_a_story(self):
        """标题页淡入、刚进大世界的那几眼，字也很少，或者小地图还没出来：别急着说在放剧情，更不能停在复核那一步。"""
        faint, early = page("适龄提示"), shown(seen_as(*FLY))
        desk = Desk(self, BLACK, faint, faint, TITLE, faint, ON_TITLE, faint, LOADING, early, early, WORLD, opened=True)
        desk.game["foreground"] = True
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)
        for words in ("剧情", "小地图", "Esc"):
            self.assertNotIn(words, desk.logs)

    def test_lines_with_ordinary_words_are_still_a_story(self):
        """台词里常有「继续」「是否」「确认」。原来有这几个字就当成提示框，几秒就停了，叫人去点一个没有的框。"""
        for line in ("我们继续前进吧。", "你是否愿意帮我？", "这是最后的警告！", "先去确认村长的安危。", "别说了，一定是哪里出了错误。"):
            view = shown(seen_as(("某某", .5, .78), (line, .5, .85)))
            desk = Desk(self, *[view] * 30, WORLD, opened=True)
            with self.subTest(line):
                desk.enter()
                self.assertEqual([], desk.sent)
                self.assertIn("请看完这段剧情", desk.logs)

    def test_one_misread_glance_does_not_cut_the_story_short(self):
        """答应了等他看完，最多三分钟。中间有一两眼认岔，不能十来秒就停，更不能替他按 Esc。"""
        for views in ([STORY] * 12 + [ODD[0]] + [STORY] * 60, [STORY, STORY, ODD[0]] * 30, [STORY] * 8 + [ODD[0], ODD[1]] + [STORY] * 50):
            desk = Desk(self, *views, WORLD, opened=True)
            desk.enter()
            self.assertEqual([], desk.sent)
        for views in ([ODD[0]] + [BLACK] * 40, [ODD[0], ODD[0], BLACK, BLACK, BLACK] * 6):      # 开游戏时的黑屏也一样
            desk = Desk(self, *views, WORLD, opened=True)
            desk.enter()
            self.assertEqual([], desk.sent)
        desk = Desk(self, *[STORY, STORY, ODD[0]] * 400, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "请"):
            desk.enter()
        self.assertEqual([], desk.sent)
        self.assertLess(desk.now, 460)

    def test_story_with_dark_moments_in_it_is_still_a_story(self):
        """过场换镜头黑一下、两句话之间没字幕：照样提醒他，等过了头说的还是剧情，不是「等了很久游戏没进来」。"""
        for views in ([STORY, STORY, BLACK], [STORY, BLACK, BLACK, STORY], [STORY] * 3 + [LOADING]):
            desk = Desk(self, *(views * 12)[:30], WORLD, opened=True)
            desk.enter()
            self.assertIn("请看完这段剧情", desk.logs)
            desk = Desk(self, *views * 200, opened=True)
            with self.subTest(len(views)), self.assertRaisesRegex(launch.LaunchPaused, "还在放剧情.*再点继续"):
                desk.enter()
            self.assertEqual([], desk.sent)
            self.assertTrue(180 <= desk.now < 210, desk.now)
        desk = Desk(self, *[STORY] * 30, BLACK, opened=True)                    # 后来一直没有字：说的还是最后认出来的那一种
        with self.assertRaisesRegex(launch.LaunchPaused, "还在放剧情"):
            desk.enter()

    def test_what_it_asks_for_is_said_again_only_when_it_starts_over(self):
        """正等着他看剧情、登录，就别说「正在加载就等一会儿」。中间真往前走了又停下来的，要再说一遍。"""
        note = launch.WAITS["正在放剧情"][0]
        desk = Desk(self, *[STORY, STORY, BLACK] * 20, WORLD, opened=True)
        desk.enter()
        said = [one.args[0] for one in desk.task.log_info.call_args_list]
        self.assertEqual((1, []), (said.count(note), [text for text in said if "还没看到大世界" in text]))
        login = page("账号登录", "请输入密码")
        desk = Desk(self, *[login] * 6, *[ODD[0]] * 20, *[login] * 6, ON_TITLE, *[login] * 6, *[ODD[0]] * 20, TITLE, LOADING, WORLD, opened=True)
        desk.enter()
        said = [one.args[0] for one in desk.task.log_info.call_args_list]
        self.assertEqual((2, []), (said.count(launch.SIGN_IN), [text for text in said if "还没看到大世界" in text]))
        self.assertLess(said.index("在标题画面点「开始旅程」，正在进入大世界"), len(said) - 1 - said[::-1].index(launch.SIGN_IN))
        desk = Desk(self, *[STORY] * 9, *[BLACK] * 24, *[STORY] * 9, WORLD, opened=True)           # 黑了半分多钟，说过「还没看到大世界」；又有台词了，再提醒一遍
        desk.enter()
        said = [one.args[0] for one in desk.task.log_info.call_args_list]
        self.assertEqual((2, note), (said.count(note), said[-1]))

    def test_waiting_for_a_story_after_a_login_is_three_minutes_too(self):
        """登录最多等 10 分钟。登好以后剩下的不能算进后面：说好最多等 3 分钟的剧情，就是 3 分钟。"""
        login, tip = page("账号登录", "请输入密码"), page("善用奇波伙伴的能力，可以更好地探索这个世界哦。")
        desk = Desk(self, *[login] * 6, *[tip] * 3, STORY, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "还在放剧情"):
            desk.enter()
        self.assertTrue(190 < desk.now < 230, desk.now)
        desk = Desk(self, *[login] * 6, *[tip] * 3, BLACK, opened=True)         # 登好以后加载卡住的，也不用等十几分钟才说
        with self.assertRaises(launch.LaunchPaused):
            desk.enter()
        self.assertLess(desk.now, 240)

    def test_the_last_glance_may_take_longer_than_what_is_left(self):
        """认字要一两秒：最后那一眼认出已经在大世界了，不能因为认完刚过时限就说没进来。"""
        desk = Desk(self, *[BLACK] * 104, WORLD, opened=True)
        read = desk.ocr
        desk.ocr = lambda area, image, *rest: (image is WORLD and desk.sleep(12), read(area, image, *rest))[1]
        desk.enter()
        self.assertGreater(desk.now, 180)

    def test_notice_board_in_the_task_list_is_not_a_notice(self):
        """任务、台词里有「公告」两个字：画面上没有公告可关，不能头一眼就叫他去关。"""
        early = shown(seen_as(*FLY, ("查看公告板", .12, .4)))                     # 刚进大世界，小地图还没出来
        desk = Desk(self, early, early, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)
        line = shown(seen_as(("某某", .5, .78), ("你去看看公告板吧。", .5, .85)))
        desk = Desk(self, *[line] * 20, WORLD, opened=True)
        desk.enter()
        self.assertIn("请看完这段剧情", desk.logs)
        fight = shown(outdoors(*FIGHT[:-1], ("查看公告板", .12, .4), signs=frozenset(("首领血条",))))
        desk = Desk(self, *[fight] * 9, WORLD, opened=True)
        desk.enter()
        self.assertIn("有奇波在打你", desk.logs)
        real_one = page("公告", "一大段说明写在这里", "活动一", "活动二", "活动三", "活动四", "活动五", "活动六", "关闭", "×")
        desk = Desk(self, real_one, opened=True)                                # 真的公告照旧交给他关
        with self.assertRaisesRegex(launch.LaunchPaused, "请手动关闭公告"):
            desk.enter()
        self.assertEqual([], desk.sent)

    def test_a_notice_after_two_different_prompts(self):
        desk = Desk(self, page("请输入密码"), page("请输入密码"), page("公告", "关闭", "活动说明"), WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)

    def test_a_notice_that_flashes_by_is_not_a_notice(self):
        """公告的字只闪了一眼：和别的过场一样，连着三眼都是才停。"""
        notice = page("公告", "一大段说明写在这里", "活动一", "活动二", "活动三", "活动四", "活动五", "活动六", "关闭", "×")
        desk = Desk(self, BLACK, notice, notice, ON_TITLE, LOADING, WORLD, opened=True)
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)

    def moving(self, looks, each=3, say="正在下载资源"):
        """一眼约 1.7 秒。数字每 each 眼走一格。"""
        return [page(say, f"{k // each}%") for k in range(looks)]

    def test_a_download_that_moves_is_waited_for(self):
        """更新后头一次进游戏，要下载、编译十来分钟。旧约定只等 3 分钟，进度在走也停。"""
        for say in ("正在下载资源", "正在编译着色器"):                     # 后一种字少，像剧情：不说成在放剧情，不按 Esc
            desk = Desk(self, *self.moving(290, say=say), ON_TITLE, LOADING, WORLD, opened=True)
            with self.subTest(say):
                desk.enter()
                self.assertGreater(desk.now, 480)
                self.assertEqual([TITLE_CLICK], desk.sent)
                self.assertIn("游戏在准备资源，已经到 ", desk.logs)
                self.assertNotIn("剧情", desk.logs)

    def test_a_download_that_stands_still_is_not(self):
        desk = Desk(self, *self.moving(114), opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "进入大世界超时"):
            desk.enter()
        self.assertTrue(300 < desk.now < 325, desk.now)
        for most, low, high in ((400., 395, 410), (0., 178, 190)):           # 一直在走的也有头；写 0 就是老样子
            desk = Desk(self, *self.moving(500), opened=True)
            with self.subTest(most), patch.object(launch, "PROGRESS_MOST_S", most), self.assertRaisesRegex(launch.LaunchPaused, "进入大世界超时"):
                desk.enter()
            self.assertTrue(low < desk.now < high, desk.now)

    LOADED = [page("加载中", f"{k}%") for k in (12, 50, 90) for _ in range(3)]          # 加载画面本来就写着百分数，约 15 秒

    def test_numbers_seen_while_loading_do_not_hold_up_what_comes_next(self):
        """进了游戏，字上已经没有数字了：没见过的一页照旧马上走回去，剧情照旧告诉他。不能再当两分钟「还在下载」。"""
        desk = Desk(self, *self.LOADED, until(ODD[0], ESC), WORLD, opened=True)
        desk.enter()
        self.assertEqual([ESC], desk.sent)
        self.assertLess(desk.now, 45)
        desk = Desk(self, *self.LOADED, *[STORY] * 9, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)
        self.assertIn("请看完这段剧情", desk.logs)

    @staticmethod
    def wordy(number):
        """字多的编译页。"""
        return page("正在编译着色器", number, "头一回进游戏要做这一步", "快慢看显卡，中间别关游戏", "做好以后画面会顺一些", "以后再进就不用等了", "风扇响一点是正常的")

    def test_a_wordy_page_that_counts_is_not_escaped(self):
        """头一眼说不准数字在不在走，先等它变：一下 Esc 都不按。"""
        desk = Desk(self, *[self.wordy(f"{k // 3}%") for k in range(150)], ON_TITLE, LOADING, WORLD, opened=True)
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)
        self.assertGreater(desk.now, 240)
        self.assertNotIn("Esc", desk.logs)

    def test_a_wordy_page_with_a_number_that_stands_still_is(self):
        desk = Desk(self, until(self.wordy("3%"), ESC), WORLD, opened=True)
        desk.enter()
        self.assertEqual([ESC], desk.sent)
        self.assertTrue(18 < desk.now < 45, desk.now)

    def test_numbers_from_before_the_title_do_not_count_after_it(self):
        """标题页以前数字走过；点进去以后这一页的数字是死的，只等 10 秒。"""
        desk = Desk(self, *self.LOADED, ON_TITLE, LOADING, until(self.wordy("3%"), ESC), WORLD, opened=True)
        desk.enter()
        self.assertEqual([TITLE_CLICK, ESC], desk.sent)
        self.assertLess(desk.now, 75)

    def test_compiling_with_the_footer_of_the_title(self):
        """底下带着备案、版本号那几行的编译页，像认不清的标题页：数字在走就等，不走的照旧停。"""
        def compiling(number):
            return page("首次进入需要编译着色器", number, "适龄提示", "AppVer:1.0.0.30")
        desk = Desk(self, *[compiling(f"{k // 3}%") for k in range(150)], ON_TITLE, LOADING, WORLD, opened=True)
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)
        desk = Desk(self, compiling("12%"), opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "标题画面"):
            desk.enter()
        self.assertEqual([], desk.sent)
        self.assertLess(desk.now, 45)

    def test_an_update_he_has_to_answer_still_stops_at_once(self):
        ask = page("发现新版本", "120MB/1.2GB", "立即更新")
        desk = Desk(self, *self.moving(20), ask, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "处理游戏更新"):
            desk.enter()
        self.assertLess(desk.now, 45)
        self.assertEqual([], desk.sent)

    def test_story_or_fight_met_on_the_way_back(self):
        """关掉背包以后冒出来的剧情、打过来的奇波，也照样等，不是当场停下。"""
        fight = shown(outdoors(*FIGHT[:-1], signs=frozenset(("首领血条",))))
        for view, said in ((STORY, "请看完这段剧情"), (fight, "有奇波在打你"), (shown(seen_as(signs=frozenset(("对话",)))), "请看完这段剧情")):
            desk = Desk(self, until(BAG, ESC), *[view] * 60, WORLD, opened=True)
            desk.enter()
            self.assertEqual([ESC], desk.sent)
            self.assertIn(said, desk.logs)

    def test_misread_glance_in_a_story_met_on_the_way_back(self):
        """关掉背包冒出剧情，中间哪一眼认岔了都一样等，不能因为它正好是按键之前那一眼就当场停。"""
        for at in range(1, 45):
            desk = Desk(self, until(BAG, ESC), *[STORY] * at, ODD[0], *[STORY] * 60, WORLD, opened=True)
            with self.subTest(at):
                desk.enter()
                self.assertEqual([ESC], desk.sent)
        desk = Desk(self, until(BAG, ESC), *[STORY, ODD[0], ODD[1]] * 30, WORLD, opened=True)         # 一直在变，三眼一样的都凑不出来
        desk.enter()
        self.assertEqual([ESC], desk.sent)

    def test_back_in_the_world_just_before_the_time_is_up(self):
        """快到时限才放完剧情，切回大世界的那一眼没认清：导航说已经到了，就不能再报超时。"""
        for many in range(92, 118):
            desk = Desk(self, *[STORY] * many, ODD[0], WORLD, opened=True)
            desk.game["foreground"] = True
            with self.subTest(many):
                try:
                    desk.enter()
                except launch.LaunchPaused as why:                              # 剧情真放过了三分钟的，照旧停
                    self.assertIn("还在放剧情", str(why))
                    self.assertGreater(many, 105)
                self.assertEqual([], desk.sent)
        for many in range(98, 106):                                             # 加载到快满 3 分钟，去认那一眼的工夫过了点：也不能报超时
            desk = Desk(self, *[BLACK] * many, ODD[0], WORLD, opened=True)
            desk.game["foreground"] = True
            with self.subTest(black=many):
                desk.enter()
                self.assertEqual([], desk.sent)

    def test_the_three_minutes_it_promised_are_given_in_full(self):
        """说了最多等 3 分钟就给足：台词后面黑了一分多钟的过场，隔着一场架的第二段剧情，都不能提前停下来说「已经等了 3 分钟」。"""
        fight = shown(outdoors(*FIGHT[:-1], signs=frozenset(("首领血条",))))
        for views in ([BLACK] * 65 + [STORY] * 12 + [BLACK] * 50, [STORY] * 30 + [fight] * 76 + [STORY] * 60):
            desk = Desk(self, *views, WORLD, opened=True)
            with self.subTest(len(views)):
                desk.enter()
                self.assertEqual([], desk.sent)
        for flicker in ([STORY] * 8 + [fight] * 8, [STORY] * 8 + [BLACK] * 4):                  # 来回变的也有头
            desk = Desk(self, *flicker * 60, opened=True)
            with self.subTest(len(flicker)), self.assertRaisesRegex(launch.LaunchPaused, "再点继续"):
                desk.enter()
            self.assertEqual(([], True), (desk.sent, desk.now < 600))

    def test_a_picture_that_stands_still_is_not_a_long_story(self):
        """只有一眼字少，后面十来秒没有新画面，再来是黑的：没有一直看到它，不能算放了 8 秒剧情。"""
        desk = Desk(self, STORY, *[None] * 8, *[BLACK] * 4, WORLD, opened=True)
        desk.enter()
        self.assertNotIn("剧情", desk.logs)

    def test_a_story_that_begins_just_before_the_time_is_up(self):
        """加载到快满 3 分钟才放起剧情、才关掉每天的奖励：多看几眼再说，不能当成一直没进来。"""
        for many in range(98, 106):
            desk = Desk(self, *[BLACK] * many, *[STORY] * 30, WORLD, opened=True)
            with self.subTest(story=many):
                desk.enter()
                self.assertIn("请看完这段剧情", desk.logs)
        card, items = page("月卡", "今日奖励", circle=True), page("获得", "点击下方空白处关闭", circle=True)
        for many in range(98, 105):
            desk = Desk(self, *[BLACK] * many, card, items, WORLD, opened=True)
            desk.game["foreground"] = True
            with self.subTest(card=many):
                desk.enter(monthly=True)
                self.assertEqual(2, len(desk.sent))
        fight = shown(outdoors(*FIGHT[:-1], signs=frozenset(("首领血条",))))
        for flicker in ([STORY] + [BLACK] * 3, [STORY, fight], [STORY, STORY, fight, fight]):       # 一直没认准的，不能一眼一眼往后拖
            desk = Desk(self, *flicker * 300, opened=True)
            with self.subTest(len(flicker)), self.assertRaises(launch.LaunchPaused):
                desk.enter()
            self.assertLess(desk.now, 200)

    def test_a_game_opened_again_starts_from_scratch(self):
        """正等他看剧情、登录，游戏闪退了又重新打开：先前等的、说过的、点过的都不算数。新窗口头几眼是黑的，不能又叫他去看剧情。"""
        def crashed(before, *after):
            desk, left = Desk(self, *before, *after, opened=True), [len(before)]
            desk.game["foreground"] = True

            def look():
                left[0] -= 1
                if not left[0]:
                    desk.game["exists"] = False
            desk.on_look = look
            desk.enter()
            self.assertEqual(1, desk.sent.count(("launch", "launcher.exe")))
            return desk.logs.split("游戏开起来了")[1], desk.sent
        for many in (40, 85, 110):
            said, _ = crashed([STORY] * many, *[BLACK] * 5, TITLE, LOADING, WORLD)
            self.assertNotIn("剧情", said, many)
        login = page("账号登录", "请输入密码")
        said, _ = crashed([login] * 6, *[BLACK] * 5, *[login] * 6, TITLE, LOADING, WORLD)
        self.assertIn(launch.SIGN_IN, said)
        _, sent = crashed([TITLE] * 3 + [BLACK] * 2, *[BLACK] * 5, *[TITLE] * 4, LOADING, WORLD)
        self.assertEqual(2, sent.count(TITLE_CLICK))
        desk = Desk(self, STORY)                                                # 我们开起来的，又没了：不再开第二次，也别说成还在放剧情
        desk.on_look = lambda: desk.now > 60 and desk.game.update(exists=False)
        with self.assertRaisesRegex(launch.LaunchPaused, "进入大世界超时"):
            desk.enter()
        self.assertEqual(1, desk.sent.count(("launch", "launcher.exe")))

    def test_login_when_the_title_is_left_to_him(self):
        """关着「自动进入大世界」的：登好也不会自己接着进。别这么答应他，也别干等十分钟。"""
        desk = Desk(self, page("账号登录", "请输入密码"), opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "登录.*开始旅程.*再点开始"):
            desk.enter(entry=False)
        self.assertNotIn("自己接着", desk.logs)
        self.assertLess(desk.now, 20)
        from src.kibo.plain_words import classify                               # 首页只按种类说：要说「要登录就自己登录」，不能说成「游戏没能自己打开」
        with self.assertRaises(launch.LaunchPaused) as caught:
            Desk(self, page("账号登录", "请输入密码"), opened=True).enter(entry=False)
        self.assertEqual("popup", classify(caught.exception))

    def test_pages_of_the_login_are_left_to_the_user(self):
        """等他登录的十分钟里，会弹出滑块、选号这些没见过的小页面：不替他按 Esc，也不说成在放剧情。"""
        login, few = page("账号登录", "请输入密码"), page("向右拖动", "完成拼图")
        for view in (ODD[0], few):
            desk = Desk(self, *[login] * 6, *[view] * 40, *[login] * 3, *[view] * 9, ON_TITLE, LOADING, WORLD, opened=True)
            desk.enter()
            self.assertEqual([TITLE_CLICK], desk.sent)
            self.assertNotIn("剧情", desk.logs)
        desk = Desk(self, *[login] * 6, *[ODD[0]] * 9, ON_TITLE, LOADING, until(BAG, ESC), WORLD, opened=True)      # 登好了，进去停在背包，照样走回来
        desk.enter()
        self.assertEqual([TITLE_CLICK, ESC], desk.sent)

    def test_small_pages_of_the_login_with_a_way_back(self):
        """滑块、选地区这些小页面左上角可能写着「返回」：不是游戏里面的页面，不替他按 Esc。画面上可能有手机尾号、昵称，也不留图。"""
        login, slide = page("账号登录", "请输入密码"), shown(seen_as(("返回", .06, .04), ("向右拖动", .5, .5), ("完成拼图", .5, .6)))
        desk = Desk(self, *[login] * 6, *[slide] * 40, *[login] * 3, *[slide] * 9, ON_TITLE, LOADING, WORLD, opened=True)
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)
        launch.save_shot.assert_not_called()

    def test_boxes_over_the_title_while_signing_in(self):
        """滑块盖在标题页上、弹出一个只有「确定」的小框：用户正在上面点，说好了等 10 分钟，不能几秒就停。"""
        login = page("账号登录", "请输入密码")
        for view in (page("AppVer:1.0.0.30", "适龄提示", "向右拖动滑块"), page("网络不太稳定", "确定")):
            desk = Desk(self, *[login] * 6, *[view] * 40, *[login] * 3, ON_TITLE, LOADING, WORLD, opened=True)
            desk.enter()
            self.assertEqual([TITLE_CLICK], desk.sent)
            desk = Desk(self, *[login] * 6, view, opened=True)                  # 也有头
            with self.assertRaises(launch.LaunchPaused):
                desk.enter()
            self.assertEqual(([], True), (desk.sent, 600 <= desk.now < 660))
        desk = Desk(self, *[login] * 6, page("发现新版本", "立即更新"), opened=True)            # 更新、付费照旧停
        with self.assertRaises(launch.LaunchPaused):
            desk.enter()
        self.assertLess(desk.now, 60)

    def test_title_seen_for_a_moment_while_signing_in(self):
        """登录框换一页、关掉再开的那一下，后面的标题页露出来一眼：复核时登录框又在，只是这一轮不点，接着等他登。"""
        login = page("账号登录", "请输入密码")
        desk = Desk(self, *[login] * 6, TITLE, *[login] * 9, TITLE, *[login] * 9, ON_TITLE, LOADING, WORLD, opened=True)
        desk.game["foreground"] = True
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)
        self.assertEqual(1, desk.logs.count(launch.SIGN_IN))
        desk = Desk(self, TITLE, *[login] * 9, ON_TITLE, LOADING, WORLD, opened=True)           # 冷启动时标题页先露一眼，登录框才自己弹出来
        desk.game["foreground"] = True
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_signed_in_and_the_first_glance_is_unclear(self):
        """登好了，标题页正在淡入：等登录时看过的那些眼不算数，要重新数满三眼认不清才停。"""
        login = page("账号登录", "请输入密码")
        for many in (1, 2):
            desk = Desk(self, *[login] * 6, *[HALF] * many, ON_TITLE, LOADING, WORLD, opened=True)
            desk.enter()
            self.assertEqual([TITLE_CLICK], desk.sent)

    def test_login_that_only_shows_up_after_the_title_was_pressed(self):
        """点了「开始旅程」才弹出登录的：用户登好又回到标题页，要再点一次，不能干等到头。"""
        login, again = [page("账号登录", "请输入密码")] * 6, [LOADING, WORLD]
        desk = Desk(self, TITLE, opened=True)
        desk.frame = lambda: (desk.sleep(.2), TITLE if not desk.sent else login.pop() if login else
                              TITLE if desk.sent.count(TITLE_CLICK) < 2 else again.pop(0) if len(again) > 1 else again[0])[1]
        desk.enter()
        self.assertEqual([TITLE_CLICK] * 2, desk.sent)
        self.assertLess(desk.now, 60)

    def test_signed_in_and_went_in_by_himself(self):
        """用户登好以后顺手自己点了「开始旅程」，软件没看到标题页：停在背包照样走回来，放剧情照样提醒他。"""
        login, tip = page("账号登录", "请输入密码"), page("善用奇波伙伴的能力，可以更好地探索这个世界哦。")
        for loading in ([tip] * 3, []):
            desk = Desk(self, *[login] * 6, *loading, until(BAG, ESC), WORLD, opened=True)
            desk.enter()
            self.assertEqual([ESC], desk.sent)
            self.assertLess(desk.now, 60)
        desk = Desk(self, *[login] * 6, *[tip] * 3, *[STORY] * 30, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)
        self.assertIn("请看完这段剧情", desk.logs)

    def test_tips_on_the_loading_picture_are_not_a_shop(self):
        """加载时的小提示有一句写着「购买」。原来连看几眼就说遇到付费画面，其实只是在加载。"""
        tip = page("闪亮的硬币可以在家园购买到好东西，快去交易站出售货物吧~")
        desk = Desk(self, *[tip] * 12, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)

    def test_home_with_ordinary_words_in_the_task_list(self):
        for words in ("继续向前", "修复1处野外采集设施(0/1)"):
            home = shown(real("家园", (words, .10, .30)))
            desk = Desk(self, until(home, PRESS_H), until(shown(real("离开家园的框")), ("click", .65, .61)), LOADING, WORLD, opened=True)
            desk.enter()
            self.assertEqual([PRESS_H, ("click", .65, .61)], desk.sent)

    def test_places_it_will_not_leave_are_not_announced_as_if_it_would(self):
        """副本退出去会丢进度，倒下了要用户自己点复活：软件不会动，就别先说一句「先回到大世界」。"""
        for words, said in ((("退出副本", "剩余层数"), "副本"), (("BATTLEFAILED", "通过以下途径提升队伍实力"), "倒下")):
            desk = Desk(self, page(*words), opened=True)
            with self.subTest(said), self.assertRaisesRegex(launch.LaunchPaused, f"{said}.*请"):
                desk.enter()
            self.assertEqual([], desk.sent)
            self.assertNotIn("先回到大世界", desk.logs)

    def test_the_whole_team_is_down(self):
        """停在全队倒下的那一屏：点一下「复苏」，回到大世界，不停下来等人。旁边写着要花东西的不点。"""
        down = shown(real("全队倒下"))
        desk = Desk(self, until(down, ("click", .49, .74)), BLACK, WORLD, opened=True)
        desk.game["foreground"] = True
        desk.enter()
        self.assertEqual([("click", .49, .74)], desk.sent)
        desk = Desk(self, shown(real("全队倒下", ("x1", .55, .74))), opened=True)
        desk.game["foreground"] = True
        with self.assertRaisesRegex(launch.LaunchPaused, "怕是要花东西.*请自己点"):
            desk.enter()
        self.assertEqual([], desk.sent)

    def test_game_that_closes_on_the_way_back_is_opened_again(self):
        desk = Desk(self, until(BAG, ESC), WORLD, opened=True)
        desk.game["foreground"] = True
        pressed = desk.press

        def press(cmd, **args):
            got = pressed(cmd, **args)
            if cmd == "tap":
                desk.game["exists"] = False                                     # 按完那一下游戏闪退了
            return got
        desk.helper.call.side_effect = press
        desk.enter()
        self.assertEqual([ESC, ("launch", "launcher.exe"), LAUNCHER_CLICK], desk.sent)

    def test_story_that_starts_right_after_the_title(self):
        desk = Desk(self, ON_TITLE, LOADING, STORY, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "看完这段剧情"):
            desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_fight_is_left_to_the_user(self):
        fight = shown(outdoors(*FIGHT[:-1], signs=frozenset(("首领血条",))))
        desk = Desk(self, *[fight] * 9, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)
        for words in ("修复断桥", "修复1处野外采集设施(0/1)", "继续调查遗迹"):                       # 任务里的几个字，不是游戏要更新、有个框要点
            busy = shown(outdoors(*FIGHT[:-1], (words, .12, .4), signs=frozenset(("首领血条",))))
            desk = Desk(self, *[busy] * 9, WORLD, opened=True)
            desk.enter()
            self.assertEqual([], desk.sent)
            self.assertIn("有奇波在打你", desk.logs)
        desk = Desk(self, fight, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "还在打架.*请打完或者跑开"):
            desk.enter()
        self.assertEqual([], desk.sent)
        # 小地图和右侧三行都认得出的，和大世界分不清（和小怪打起来没有真图）：照旧直接开始，站着等三分钟只会白白挨打
        desk = Desk(self, shown(outdoors(*FIGHT)), opened=True)
        desk.enter()
        self.assertEqual(([], True), (desk.sent, desk.now < 5))

    def test_little_map_that_is_not_recognised(self):
        """右侧的提示都在，只是小地图没认出来：按 Esc 只会把主菜单打开。等，等不到说清楚是哪里不对。"""
        dim = shown(seen_as(*FLY))
        desk = Desk(self, *[dim] * 6, WORLD, opened=True)
        desk.enter()
        self.assertEqual([], desk.sent)
        with self.assertRaisesRegex(launch.LaunchPaused, "小地图一直认不出来"):
            (desk := Desk(self, dim, opened=True)).enter()
        self.assertEqual([], desk.sent)

    def test_words_in_the_task_list_do_not_stop_it(self):
        """人就在大世界里，左边的任务写着「继续」「修复」：原来当成提示框、更新停下来。"""
        for words in ("继续调查遗迹", "修复断桥", "修复1处野外采集设施(0/1)"):         # 最后这种长句子原来的判断叫「等待」，走着的时候没人再认一遍，干等三分钟
            for hud, riding in ((WALK, False), (FLY, True)):
                desk = Desk(self, shown(outdoors(*hud, (words, .12, .4), mounted=riding)), opened=True)
                with self.subTest(words, riding=riding):
                    desk.enter()
                    self.assertEqual(([], True), (desk.sent, desk.now < 10))

    def test_account_page_of_the_settings_is_not_a_login(self):
        desk = Desk(self, shown(seen_as(("设置", .049, .041), ("切换账号", .5, .4), ("用户中心", .5, .5), ("账户", .6, .911))), opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "切换账号.*再点继续"):
            desk.enter()
        self.assertEqual([], desk.sent)
        self.assertLess(desk.now, 10)

    def test_shop_must_be_seen_three_times_and_is_never_pressed(self):
        """画面切换的那一眼常常只剩「商城」两个字。头一眼起就不按，连着三眼都是才停；凭的是哪几个字、在哪，写进日志。"""
        shop = page("商城", at={"商城": (.06, .04)})
        for many in (1, 2):
            desk = Desk(self, *[shop] * many, WORLD, opened=True)
            desk.enter()
            self.assertEqual([], desk.sent)
        desk = Desk(self, shop, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "氪金"), self.assertLogs(launch.logger, "INFO") as logs:
            desk.enter()
        self.assertEqual([], desk.sent)
        self.assertIn("['商城', 0.06, 0.04]", "".join(logs.output))
        self.assertLess(desk.now, 5)
        still, took = Desk(self, shop, opened=True), []                         # 付费画面不动，截不到新图：没有新的就还是刚才那一眼
        still.frame = lambda: (still.sleep(4), took.append(1), shop if len(took) == 1 else None)[2]
        with self.assertRaisesRegex(launch.LaunchPaused, "氪金"):
            still.enter()
        self.assertLess(still.now, 20)
        self.assertEqual([], still.sent)
        plain = page("AppVer:1.0.0.30", "适龄提示", "开始旅程", at={"开始旅程": (.25, .75)})
        desk = Desk(self, until(plain, TITLE_CLICK), *[LOADING] * 118, shop, LOADING, shop, shop, WORLD, opened=True)      # 加载得慢，过了三分钟以后也一样
        desk.enter()
        self.assertGreater(desk.now, 200)
        self.assertEqual([TITLE_CLICK], desk.sent)
        desk = Desk(self, until(plain, TITLE_CLICK), *[LOADING] * 118, shop, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "氪金"):
            desk.enter()
        self.assertLess(desk.now, 215)
        desk = Desk(self, TITLE, shop, ON_TITLE, LOADING, WORLD, opened=True)   # 点「开始旅程」之前再看的那一眼
        desk.game["foreground"] = True
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)
        desk = Desk(self, until(BAG, ESC), shop, opened=True)                   # 走回去的路上冒出来的，也一下都不按
        with self.assertRaisesRegex(launch.LaunchPaused, "付费画面.*没有碰它"):
            desk.enter()
        self.assertEqual([ESC], desk.sent)

    def test_back_at_the_title_the_usual_way_takes_over(self):
        """关页面的时候掉回了标题页：「开始旅程」还是由原来那一步点，点之前照样再看一眼、照样问重开次数。"""
        asked = []
        desk = Desk(self, until(BAG, ESC), ON_TITLE, LOADING, WORLD, opened=True)
        desk.enter(opening=lambda: asked.append(len(desk.sent)))
        self.assertEqual([ESC, TITLE_CLICK], desk.sent)
        self.assertTrue(asked)
        desk = Desk(self, until(BAG, ESC), TITLE, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "请手动点击「开始旅程」"):
            desk.enter(entry=False)
        self.assertEqual([ESC], desk.sent)

    def test_stop_while_walking_back_is_immediate(self):
        reached = set()
        for glance in range(1, 12):
            desk, looks = Desk(self, until(BAG, ESC), until(shown(real("家园中枢")), ESC), until(AT_HOME.view, PRESS_H), WORLD, opened=True), []

            def look():
                looks.append(list(desk.sent))
                desk.stopped = len(looks) >= glance
            desk.on_look = look
            with self.assertRaises(Stopped, msg=glance):
                desk.enter()
            self.assertEqual(looks[-1], desk.sent)
            reached.add(len(desk.sent))
        self.assertLessEqual({0, 1}, reached)

    def test_going_round_in_circles_has_an_end(self):
        """导航说到了，原来的判断又说没到：来回几次就停，不能一直转。"""
        desk = Desk(self, opened=True)
        desk.views = [BAG]
        desk.frame = lambda: (desk.sleep(.2), WORLD if desk.sent and desk.sent[-1] == ESC and desk.now - wake[0] < 3 else BAG)[1]
        wake, pressed = [0.], desk.press

        def press(cmd, **args):
            wake[0] = desk.now if cmd == "tap" else wake[0]
            return pressed(cmd, **args)
        desk.helper.call.side_effect = press
        with patch.object(launch, "decision", return_value=("未知", None)), patch("src.kibo.channel.lost.better", return_value=launch.INSIDE), \
                self.assertRaisesRegex(launch.LaunchPaused, "请"):
            desk.enter()
        self.assertLess(len(desk.sent), 12)

    def test_login_update_and_paid_pages_are_left_to_the_user(self):
        for words, said in ((("账号登录", "请输入密码"), "登录"), (("发现新版本，是否更新", "确定", "取消"), "更新"),
                            (("AppVer:1.0.0.30", "开始旅程", "切换账号"), "登录"), (("本地资源需要更新", "开始旅程"), "更新"),
                            (("购买", "开始旅程"), "氪金"), (("月卡", "￥30"), "氪金"), (("公告", "￥6", "关闭"), "氪金")):
            with self.subTest(words=words):
                desk = Desk(self, page(*words), opened=True)
                desk.game["foreground"] = True
                with self.assertRaisesRegex(launch.LaunchPaused, said):
                    desk.enter(monthly=True)
                self.assertEqual([], desk.sent)
                self.assertFalse(launch.LOCK.locked())

    def test_title_is_not_pressed_beside_anything_that_needs_a_person(self):
        """拆成单字的也算；有两个入口、说不清点哪个的也不点。"""
        for words in (("下载资源",), ("检查更新", "取消"), ("立即下载",), ("需要", "更新"), ("支付",), ("￥6",), ("购", "买"), ("支", "付"),
                      ("请输入验证码",), ("验", "证码"), ("确定",), ("重新连接",), ("开始旅程",)):
            desk = Desk(self, page("AppVer:1.0.0.30", "适龄提示", "·开始旅程·", *words), opened=True)
            desk.game["foreground"] = True
            with self.subTest(words=words):
                with self.assertRaises(launch.LaunchPaused):
                    desk.enter()
                self.assertEqual([], desk.sent)

    def test_payment_that_pops_up_after_the_title_stops_there(self):
        desk = Desk(self, ON_TITLE, page("购买", "￥30"), opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "氪金"):
            desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_slow_loading_that_ends_at_home_says_so(self):
        """加载得太久，出来时人在家园里。这时只看不按，停下来的话不能只有「家园」两个字。"""
        desk = Desk(self, ON_TITLE, *[LOADING] * 115, HOME, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "人在家园里.*请"):
            desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_slow_loading_is_only_watched(self):
        plain = page("AppVer:1.0.0.30", "适龄提示", "开始旅程", at={"开始旅程": (.25, .75)})
        desk = Desk(self, until(plain, TITLE_CLICK), *[LOADING] * 130, WORLD, opened=True)
        desk.enter()
        self.assertGreater(desk.now, 200)
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_round_shape_alone_is_not_the_world(self):
        looks, desk = [], Desk(self, page("任务", circle=True), page("任务", circle=True), WORLD, opened=True)
        desk.enter(seen=lambda image, boxes, circle, state: looks.append((circle, state)))
        self.assertEqual([(True, "未知"), (True, "未知"), (True, "就绪")], looks)

    def test_another_window_or_desktop_in_its_place_is_not_pressed(self):
        for change in (dict(hwnd=99), dict(width=1000), dict(session=8), dict(exists=False)):
            desk = Desk(self, TITLE, opened=True)
            desk.game["foreground"] = True
            desk.on_look = partial(desk.game.update, change)                    # 认字的工夫换掉的
            with self.subTest(change=change), self.assertRaises(launch.LaunchPaused):
                desk.enter()
            self.assertEqual([], desk.sent)

    def test_prompt_that_shows_up_on_the_second_look_at_the_launcher_is_respected(self):
        for words in (("立即下载",), ("购", "买"), ("验", "证码"), ("确认",), ("没见过的字",)):
            desk = Desk(self, WORLD)
            desk.on_look = partial(setattr, desk, "starter_page", launcher(*words))
            with self.subTest(words=words), self.assertRaises(launch.LaunchPaused):
                desk.enter()
            self.assertEqual([("launch", "launcher.exe")], desk.sent)

    def test_press_nobody_answered_is_not_sent_again(self):
        """点没点下去不知道，再点一次就可能开出两个。"""
        def silent():
            raise ChildInputError("输入助手没有回应")
        desk = Desk(self, WORLD)
        desk.answers.append(silent)
        with self.assertRaises(ChildInputError):
            desk.enter()
        self.assertEqual(1, sum(one.args[0] == "launcher_click" for one in desk.helper.call.call_args_list))

    def test_stop_while_asking_the_helper_presses_nothing(self):
        desk = Desk(self, TITLE, opened=True)
        desk.game["foreground"], answer = True, desk.press

        def press(cmd, **args):
            desk.stopped = True
            return answer(cmd, **args)
        desk.helper.call.side_effect = press
        with self.assertRaises(Stopped):
            desk.enter()
        self.assertEqual([], desk.sent)

    def test_update_button_on_the_launcher_is_never_pressed(self):
        for starter in (launcher(button="更新游戏"), launcher("立即更新"), launcher("账号登录"), launcher("购买")):
            desk = Desk(self, WORLD)
            desk.starter_page = starter
            with self.subTest(words=[one.name for one in starter.boxes]), self.assertRaises(launch.LaunchPaused):
                desk.enter()
            self.assertEqual([("launch", "launcher.exe")], desk.sent)

    def test_stop_takes_effect_at_the_next_glance(self):
        """在哪一眼点的停止，那一眼以后就什么都不发。"""
        full = [("launch", "launcher.exe"), LAUNCHER_CLICK, TITLE_CLICK, PRESS_H, LEAVE_CLICK]
        views, reached = (BLACK, ON_TITLE, AT_HOME, ASKED, WORLD), set()
        for glance in range(1, 10):
            desk, looks = Desk(self, *views), []

            def look():
                looks.append(list(desk.sent))
                desk.stopped = len(looks) >= glance
            desk.on_look = look
            with self.subTest(glance=glance), self.assertRaises(Stopped):
                desk.enter()
            self.assertEqual(looks[-1], desk.sent)
            self.assertEqual(full[:len(desk.sent)], desk.sent)
            self.assertFalse(launch.LOCK.locked())
            reached.add(len(desk.sent))
        self.assertEqual({1, 2, 3, 4}, reached)                                 # 每一步之前都停过一次

    def test_nothing_happens_without_consent_or_outside_the_background_desktop(self):
        def risk(desk):
            desk.task.config[launch.RISK] = False

        def own_desktop(desk):
            desk.manager.uses_child_session = lambda: False

        def same_session(desk):
            desk.current = SESSION
        for change in (risk, own_desktop, same_session, lambda desk: setattr(desk, "child", None), lambda desk: setattr(desk, "child", 8)):
            desk = Desk(self, TITLE)
            change(desk)
            with self.subTest(change=change), self.assertRaises(launch.LaunchPaused):
                desk.enter()
            self.assertEqual([], desk.sent)
            desk.helper.ensure.assert_not_called()

    def test_consent_taken_back_half_way_stops_before_the_next_press(self):
        desk = Desk(self, BLACK, ON_TITLE, WORLD)
        desk.on_look = lambda: desk.task.config.update({launch.RISK: LAUNCHER_CLICK not in desk.sent})
        with self.assertRaises(launch.LaunchPaused):
            desk.enter()
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK], desk.sent)

    def test_helper_of_another_desktop_is_not_used(self):
        desk = Desk(self, TITLE, opened=True)
        desk.helper.ensure.return_value = dict(session=8)
        with self.assertRaisesRegex(launch.LaunchPaused, "会话"):
            desk.enter()
        self.assertEqual([], desk.sent)

    def test_both_buttons_are_left_to_the_user_when_asked(self):
        """「自动启动游戏」关着（主人 2026-12-25 要的开关）：连启动器也不开。旧约定是打开启动器，两个按钮留给他点。"""
        desk = Desk(self, WORLD)
        with self.assertRaisesRegex(launch.LaunchPaused, "请自己打开游戏"):
            desk.enter(entry=False)
        self.assertEqual([], desk.sent)
        desk = Desk(self, TITLE, opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "请手动点击「开始旅程」"):
            desk.enter(entry=False)
        self.assertEqual([], desk.sent)

    def test_caller_is_asked_before_either_button_and_may_refuse(self):
        desk, asked = Desk(self, BLACK, ON_TITLE, WORLD), []
        desk.enter(opening=lambda: asked.append(list(desk.sent)))
        self.assertIn([("launch", "launcher.exe")], asked)                      # 点「启动游戏」之前
        self.assertIn([("launch", "launcher.exe"), LAUNCHER_CLICK], asked)      # 点「开始旅程」之前
        for desk in (Desk(self, WORLD), Desk(self, TITLE, opened=True)):
            with self.assertRaisesRegex(launch.LaunchPaused, "上限"):
                desk.enter(opening=Mock(side_effect=launch.LaunchPaused("重开上限")))
            self.assertFalse({"launcher_click", "click"} & {one[0] for one in desk.sent})

    def test_caller_sees_every_glance_with_what_it_was_taken_for(self):
        desk, seen = Desk(self, CHECKING, ON_TITLE, WORLD, opened=True), []
        desk.game["foreground"] = True
        desk.enter(seen=lambda image, boxes, circle, state: seen.append((image is TITLE, circle, state)))
        self.assertEqual([(False, False, "等待"), (True, False, "点击"), (True, False, "点击"), (False, True, "就绪")], seen)

    def test_daily_layers_follow_the_switch(self):
        card, items = page("月卡", "今日奖励", circle=True), page("获得", "点击下方空白处关闭", circle=True)
        desk = Desk(self, card, items, WORLD, opened=True)
        desk.game["foreground"] = True
        desk.enter(monthly=True)
        self.assertEqual(["click", "click"], [one[0] for one in desk.sent])
        desk = Desk(self, card, opened=True)
        with self.assertRaises(launch.LaunchPaused):
            desk.enter()
        self.assertEqual([], desk.sent)

    def test_hands_of_the_work_layer_really_get_in_through_here(self):
        """别处的用例都拿替身顶着这个函数。这里真的接一回，参数对不上就会露馅。"""
        from src.tasks.AIControlTask import Errand, _Hands
        desk = Desk(self, BLACK, ON_TITLE, LOADING, WORLD)
        vars(desk.task).update(_ai_child=desk.helper, _check_owner=desk.check, info_set=Mock(),
                               executor=NS(check_enabled=Mock(), get_task_by_class_name=lambda name: None))
        hands = _Hands(desk.task, Errand("world", "回到大世界"))
        hands.sleep = desk.sleep
        with patch("ok.og.device_manager", desk.manager, create=True):
            hands.open()
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK, TITLE_CLICK], desk.sent)
        self.assertIn("等待进入大世界", "".join(one.args[1] for one in desk.task.info_set.call_args_list))

    def test_foreign_client_is_left_to_the_user(self):
        desk = Desk(self, page("ログイン画面です", "ゲームをはじめる", "おしらせです"), opened=True)
        with self.assertRaisesRegex(launch.LaunchPaused, "日服.*不会替你点"):
            desk.enter()
        self.assertEqual([], desk.sent)

    def abroad(self, proof, *views, path="Y:/装在哪/AzurPromilia.exe", **more):
        """后台桌面里已经开着的游戏，文件说是哪个服。返回停下来的话；走通了是空的。"""
        desk = Desk(self, *views, opened=True)
        desk.game["foreground"] = True
        with patch.object(launch, "_processes", return_value=[(1, 3, "azurpromiliajp.exe"), (SESSION, 9, "azurpromilia.exe")]), \
                patch.object(launch, "_path_of", side_effect=lambda pid: path if pid == 9 else "Z:/别的桌面.exe"), \
                patch.object(launch, "of_game", side_effect=lambda exe: proof if str(exe) == (path or "azurpromilia.exe") else self.fail(f"问错了程序：{exe}")):
            try:
                desk.enter(**more)
            except launch.LaunchPaused as error:
                return str(error), desk.sent
        return "", desk.sent

    def test_the_running_game_is_told_apart_by_its_files(self):
        """画面上一个外服的字都没读到，文件说是外服：标题页、公告、月卡、菜单一下都不点。已经在大世界的照旧接着跑。"""
        notice, card, items = page("公告", "×"), page("月卡", "今日奖励", circle=True), page("获得", "点击下方空白处关闭", circle=True)
        for lang, name in (("zh-TW", "繁中服"), ("ja", "日服")):
            for view in (TITLE, notice, card, items, BAG, BLACK):
                with self.subTest(name, view=[one.name for one in view.boxes]):
                    said, sent = self.abroad(Proof(lang, "", True), view, monthly=True)
                    self.assertIn(name, said)
                    self.assertEqual([], sent)
            self.assertEqual(("", []), self.abroad(Proof(lang, "", True), WORLD))
        self.assertEqual(("", [TITLE_CLICK]), self.abroad(Proof("zh-CN", "", False), ON_TITLE, WORLD))

    def test_korean_stops_even_in_the_world(self):
        """韩服软件没有做：已经在大世界、家园的也停，一下都不点。"""
        for view in (TITLE, page("公告", "×"), BAG, BLACK, WORLD):
            for sure in (True, False):
                with self.subTest([one.name for one in view.boxes]):
                    self.assertEqual(("这是韩服，软件没有做韩服。请改开国服、日服或者繁中服的游戏，再点开始。", []), self.abroad(Proof("ko", "", sure), view, monthly=True))

    def test_chosen_in_settings_counts_at_the_title_too(self):
        with patch("src.kibo.game_version.chosen", return_value="ja"):
            said, sent = self.abroad(Proof("zh-CN", "", True), TITLE)
        self.assertIn("你在设置里选的是日服", said)
        self.assertEqual([], sent)

    def test_unknown_files_leave_it_to_the_screen(self):
        """看不到装在哪的、文件认不出的：画面上认出是国服才点，和以前一样。"""
        for path in ("", "Y:/装在哪/AzurPromilia.exe"):
            self.assertEqual(("", [TITLE_CLICK]), self.abroad(Proof(None, "", False), ON_TITLE, WORLD, path=path))
            for view in (page("開始旅程", "AppVer:1.0.2"), page("公告", "×", "適齡提示", "遊戲"), page("×", "公告", "開始旅程", "適齡提示")):
                said, sent = self.abroad(Proof(None, "", False), view, path=path)
                self.assertIn("繁中服", said)
                self.assertEqual([], sent)
            said, sent = self.abroad(Proof(None, "", False), page("藍色星原", "適齡提示"), page("公告", "×"), path=path)       # 字有像外服的，还凑不够数；「公告」哪个服都这么写
            self.assertIn("没认出", said)
            self.assertEqual([], sent)

    def test_unknown_files_and_one_odd_glance_go_on(self):
        """文件认不出、画面没画完时读岔了一块：那一眼不点，接着看。"""
        odd = page("藍色星原")
        self.assertEqual(("", [TITLE_CLICK]), self.abroad(Proof(None, "", False), odd, odd, ON_TITLE, LOADING, WORLD))
        said, sent = self.abroad(Proof(None, "", False), odd)
        self.assertIn("繁中服", said)
        self.assertEqual([], sent)

    def test_a_chinese_game_is_not_doubted_for_one_odd_block(self):
        odd = page("开始旅程", "AppVer:1.0.2")
        odd.boxes[0].raw_name = "開始旅程"                      # 原来读成了繁体
        self.assertIn("繁中服", self.abroad(Proof(None, "", False), odd, path="")[0])
        self.assertEqual(("", [("click", .5, .3)]), self.abroad(Proof("zh-CN", "", True), until(odd, ("click", .5, .3)), WORLD))


# ---- 跑图自己的那几样 ----

class RouteTests(unittest.TestCase):
    """重开次数、总时限、卡死看守、画面留档，都从回调传进去，公用的那条路不认识跑图。"""

    def prepare(self, enter, *, child=None, reserved=False, used=0, active=lambda: True, **config):
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.task = NS(config={launch.RISK: True, **config}, enabled=True, _game_recoveries=used, _run_summary=Mock(), _feedback=Mock(),
                       _stall=Mock(fired=False, stopped=False), log_info=Mock(), info_set=Mock(), logger=Mock())
        with patch.object(camera, "enter_world", enter), patch("ok.child_session.win_api.child_session_id", return_value=SESSION), \
                patch("src.kibo.camera_agent.ChildInputClient") as made:
            self.own = made.return_value
            KiboRouteTask._prepare_game(self.task, "设备", active, child, reserved=reserved)

    def test_settings_and_helper_are_passed_on(self):
        enter, child = Mock(), Mock()
        self.prepare(enter, child=child)
        self.assertEqual((self.task, "设备", SESSION, child), (*enter.call_args.args[:3], enter.call_args.args[4]))
        self.assertEqual((True, False), (enter.call_args.kwargs["entry"], enter.call_args.kwargs["monthly"]))
        child.close.assert_not_called()                                         # 整趟都在用的那个，不归这里关
        self.prepare(enter, **{launch.ENTER: False, launch.MONTHLY: True})
        self.assertEqual((False, True), (enter.call_args.kwargs["entry"], enter.call_args.kwargs["monthly"]))
        self.assertIs(self.own, enter.call_args.args[4])
        self.own.close.assert_called_once_with()

    def test_what_the_user_has_to_do_himself_pops_up(self):
        """光写进日志，他不知道软件在等他看完剧情、登录：要弹出来。首页那一块写着原话、电脑右下角也弹了，就不再来一条小提示。"""
        from src.ui.ui_state import toast
        notes = [note for note, _ in launch.WAITS.values()]

        def tells(*args, notify, **_):
            for text in (*notes, launch.SIGN_IN, launch.HERE["maybe_here"], "游戏开起来了，正在加载"):
                notify(text)
        self.prepare(tells)
        shown = {one.args[0]: one.kwargs.get("notify", False) for one in self.task.log_info.call_args_list}
        self.assertEqual({**{text: True for text in (*notes, launch.SIGN_IN, launch.HERE["maybe_here"])}, "游戏开起来了，正在加载": False}, shown)
        self.assertEqual(launch.HERE["maybe_here"], toast(launch.HERE["maybe_here"]), "首页不写这一句，要弹出来")
        for text in (*notes, launch.SIGN_IN):
            self.assertIn("请", text)
            self.assertEqual("", toast(text))

    def test_what_it_waits_for_is_kept_for_the_ai(self):
        """AI 问「好了没有」时说得出是在等他登录；过了那一步、停下来了，就不再说。"""
        seen = []

        def tells(*args, notify, **_):
            for text in (launch.SIGN_IN, "在标题画面点「开始旅程」，正在进入大世界", launch.WAITS["正在放剧情"][0]):
                notify(text)
                seen.append(self.task.asks)
        self.prepare(tells)
        self.assertEqual([launch.SIGN_IN, "", launch.WAITS["正在放剧情"][0]], seen)
        self.assertEqual("", self.task.asks)

        def fails(*args, notify, **_):
            notify(launch.SIGN_IN)
            raise launch.LaunchPaused("需要手动登录")
        with self.assertRaises(launch.LaunchPaused):
            self.prepare(fails)
        self.assertEqual("", self.task.asks)

    def test_reopening_is_counted_once_and_has_a_limit(self):
        def twice(*args, opening, **_):
            opening()
            opening()                                                           # 「启动游戏」和「开始旅程」是同一次重开
        for child, reserved, used, after in ((Mock(), False, 0, 1), (Mock(), True, 1, 1), (None, False, 0, 0)):
            self.prepare(twice, child=child, reserved=reserved, used=used)
            self.assertEqual(after, self.task._game_recoveries)
        with self.assertRaisesRegex(launch.LaunchPaused, "上限"):
            self.prepare(twice, child=Mock(), used=2)

    def test_every_check_asks_the_run_and_feeds_the_watch(self):
        def looks(task, manager, session, check, client, **_):
            check()
            check()
        self.prepare(looks)
        self.assertEqual((2, 2), (self.task._run_summary.check.call_count, self.task._stall.beat.call_count))
        with self.assertRaisesRegex(launch.LaunchPaused, "已停止"):
            self.prepare(looks, active=lambda: False)
        self.task._stall.beat.assert_not_called()

    def test_reason_is_shown_and_logged(self):
        with self.assertRaises(launch.LaunchPaused):
            self.prepare(Mock(side_effect=launch.LaunchPaused("需要手动登录")))
        self.task.info_set.assert_called_once_with("游戏准备", "需要手动登录")
        self.task.log_info.assert_called_once_with("游戏准备暂停：需要手动登录")
        self.own.close.assert_called_once_with()

    def test_menu_and_paid_screens_are_kept_for_other_servers(self):
        def looks(*args, seen, **_):
            seen(WORLD, WORLD.boxes, True, "就绪")
            seen(menu, menu.boxes, False, "点击")
            seen(paid, paid.boxes, False, "遇到氪金画面")
        menu, paid = page("帮助", "心得", "家园中枢", "背包"), page("购买")
        self.prepare(looks)
        self.assertEqual([("esc_menu", menu), ("paid_screen", paid)], [one.args for one in self.task._feedback.call_args_list])


# ---- 软件打开时 ----

class SoftwareOpenTests(unittest.TestCase):
    """后台桌面连上以后先交代一件「回到大世界」，做完再打开 AI 通道。框架每两秒报一次状态，这里一次一次地报。"""

    def setUp(self):
        class Tab:
            def _apply_status(tab, status):
                # 框架先记下这一轮的状态，补丁再看。
                tab._status = status
                tab._agent_ready = bool((status.get("agent") or {}).get("elevated"))

        self.tab = Tab()
        self.tab.view, self.tab._launch_generation, self.tab._disposed = NS(is_connected=True), 1, False
        self.task = NS(config={AUTO: True, RISK: True, PAID: False}, enabled=False, errand=None, log_info=Mock(), start=Mock(),
                       offer_errand=Mock(side_effect=self.take))
        self.route = NS(enabled=False)
        self.manager = self.tab.device_manager = NS(uses_child_session=Mock(return_value=True))
        self.exit, self.pending = Mock(return_value=False), []
        self.executor = self.manager.executor = NS(
            current_task=None, exclusive_owner=None, onetime_tasks=[self.route, self.task], exit_event=NS(is_set=self.exit),
            get_task_by_class_name=lambda name: self.task if name == "AIControlTask" else None)
        self.status = dict(session=SESSION, agent=dict(session=SESSION, elevated=True))
        self.now, self.threads, self.service, self.follow_login = 0., [], Mock(), Mock()
        self.policy = NS(is_file=Mock(return_value=False))

        def thread(*, target, args=(), **kwargs):
            made = NS(run=partial(target, *args), alive=True)
            made.start, made.is_alive = lambda: self.threads.append(made), lambda: made.alive
            return made
        self.enterContext(patch.object(ok_patches, "_ai_keeper", None))
        self.enterContext(patch.object(ok_patches, "_ai_hold", False))
        self.enterContext(patch.multiple(kicked, **UNHELD))
        self.note = self.enterContext(patch.object(ok_patches, "_child_notice"))
        self.stopped_at = self.enterContext(patch("src.ui.actions.stopped_at", return_value=None))
        controller = NS(is_task_pending=lambda task: task in self.pending)
        self.enterContext(patch("ok.og.app", NS(start_controller=controller), create=True))
        self.enterContext(patch.dict(sys.modules, {
            "time": NS(**{**vars(time), "sleep": self.sleep, "monotonic": lambda: self.now}), "threading": NS(**{**vars(sys.modules["threading"]), "Thread": thread}),      # 写日期要用到真的那些
            "ok.child_session": NS(host=NS(project_dir=lambda: "synthetic")),
            "ok.ui.qt.child_session.child_session_tab": NS(ChildSessionTab=Tab),
            "ok.ui.qt.child_session.rdp_view": NS(RdpView=type("RdpView", (), {"_sync_native_window": lambda self: None})),
            "src.kibo.child_startup": NS(POLICY=self.policy, follow_login=self.follow_login),
            "src.kibo.map_service": NS(MapService=self.service)}))
        ok_patches.install_child_login_items()
        ok_patches.install_child_login_items()                                  # 装两遍也只算一遍

    def sleep(self, seconds):
        self.now += seconds
        if self.now > 300:
            self.fail("模拟流程未在时限内结束")

    def take(self, name):
        self.assertEqual("world", name)
        self.assertFalse(self.task.enabled)
        self.task.errand, self.task.enabled = NS(name=name, said="", report=None), True
        return ""

    def finish(self, ok=True, text="已经在大世界里了。"):
        self.task.enabled, self.task.errand.report = False, NS(ok=ok, text=text)

    def tick(self, times=1, **status):
        for _ in range(times):
            self.tab._apply_status(dict(self.status, **status))

    @property
    def shown(self):
        """这一页上写着什么，旁边有没有「再试一次」。"""
        return (*self.note.call_args.args[1:], "", False)[:2]

    def test_brings_the_game_in_first_and_opens_the_channel_afterwards(self):
        self.tick(3)
        self.task.offer_errand.assert_called_once_with("world")
        self.assertIn("大世界", self.shown[0])
        self.assertFalse(self.shown[1])
        self.assertEqual([], self.threads)                                      # 还没做完，通道先不开
        self.finish()
        self.tick(3)
        self.assertEqual("", self.shown[0])
        self.task.offer_errand.assert_called_once()
        keeper, = self.threads
        self.exit.side_effect = lambda: self.now > 12
        keeper.run()
        self.service.ensure_running.assert_called_once_with()
        self.task.start.assert_called_once_with()

    def test_nothing_is_sent_unless_everything_is_agreed_and_connected(self):
        for config in ({RISK: False}, {AUTO: False}, {PAID: True}):
            with self.subTest(config=config), patch.dict(self.task.config, config):
                self.tick()
        for agent in (None, dict(session=8, elevated=True), dict(session=SESSION, elevated=False)):
            self.tick(agent=agent)
        self.tick(session=None)
        self.tab.view.is_connected = False
        self.tick()
        self.tab.view.is_connected = True
        self.manager.uses_child_session.return_value = False                    # 用户在自己的桌面上玩
        self.tick()
        self.manager.uses_child_session.return_value = True
        self.exit.return_value = True
        self.tick()
        self.task.offer_errand.assert_not_called()
        self.assertEqual("", self.shown[0])
        self.assertEqual([], self.threads)

    def test_a_run_started_first_takes_over_for_good(self):
        """一打开软件他就去跑图了：让开。跑完游戏早就开着，不用再带一回；通道照旧，等空下来再开。"""
        def waiting(on):
            self.pending[:] = [self.route] if on else []                        # 点了开始，还在等后台桌面和游戏
        for change in (partial(setattr, self.route, "enabled"), waiting):
            change(True)
            self.tick(2)
            change(False)
            self.tick(2)
            self.task.offer_errand.assert_not_called()
            self.assertEqual(("", False), self.shown)
            self.assertEqual(1, len(self.threads))
            self.tab._launch_generation += 1
        self.tick()                                                             # 重新连上的，是新的一回
        self.task.offer_errand.assert_called_once()

    def test_short_use_by_someone_else_only_delays_it(self):
        for name in ("exclusive_owner", "current_task"):
            setattr(self.executor, name, object())
            self.tick(2)
            self.task.offer_errand.assert_not_called()
            setattr(self.executor, name, None)
        self.tick()
        self.task.offer_errand.assert_called_once()

    def test_run_started_half_way_takes_over_for_good(self):
        self.tick()
        self.route.enabled = True
        self.finish(False, "已经停下了：你点了停止，或者别的任务要用游戏。")
        self.tick(3)
        self.assertEqual(("", False), self.shown)                               # 让开不算出事，不用说
        self.route.enabled = False
        self.tick(3)
        self.task.offer_errand.assert_called_once()
        self.assertEqual(1, len(self.threads))

    def test_stopped_by_the_user_waits_to_be_asked_again(self):
        self.tick()
        ok_patches.hold_ai_channel()                                            # 界面上的停止都会叫它
        self.finish(False, "已经停下了：你点了停止，或者别的任务要用游戏。")
        self.tick(5)
        self.assertEqual(("已经停下了：你点了停止，或者别的任务要用游戏。", True), self.shown)
        self.task.offer_errand.assert_called_once()
        ok_patches._try_again(self.tab)
        self.assertEqual(2, self.task.offer_errand.call_count)
        self.finish()
        self.tick()
        keeper, = self.threads
        self.exit.side_effect = lambda: self.now > 12
        keeper.run()
        self.task.start.assert_called_once_with()                               # 又叫它做了，通道就不再拦着

    def test_stop_pressed_before_it_began_is_respected(self):
        """软件刚打开、还在连的时候他就点了停止：连上以后不去碰游戏。通道照样开，它自己不动游戏。"""
        self.stopped_at.return_value = 30.
        self.tick(3)
        self.task.offer_errand.assert_not_called()
        self.assertEqual(("", False), self.shown)
        self.assertEqual(1, len(self.threads))
        ok_patches._try_again(self.tab)
        self.task.offer_errand.assert_called_once()

    def test_held_channel_is_not_touched_by_itself(self):
        ok_patches.hold_ai_channel()
        self.tick(3)
        self.task.offer_errand.assert_not_called()

    def test_reason_stays_on_the_page_with_one_button(self):
        self.tick()
        self.finish(False, "需要手动登录。请到后台桌面里弄好，再试一次。")
        self.tick(4)
        self.assertEqual(("需要手动登录。请到后台桌面里弄好，再试一次。", True), self.shown)
        self.task.offer_errand.assert_called_once()                               # 不自己反复试
        self.assertEqual([], self.threads)

    def test_task_still_winding_down_is_not_taken_for_another_one(self):
        """话说完了、任务还在收尾的那一两秒，看上去也是「在忙」。当成让给了别人，就会自己一遍一遍地试。"""
        self.tick()
        self.finish(False, "需要手动登录。")
        self.task.enabled, self.executor.current_task = True, self.task
        self.tick(2)
        self.assertEqual("", self.shown[0])                                     # 收完尾再说
        self.task.enabled, self.executor.current_task = False, None
        self.tick(2)
        self.assertEqual(("需要手动登录。", True), self.shown)
        self.task.offer_errand.assert_called_once()

    def test_again_does_nothing_while_something_else_is_running(self):
        self.tick()
        self.finish(False, "需要手动登录。")
        self.tick()
        self.route.enabled = True
        ok_patches._try_again(self.tab)
        self.task.offer_errand.assert_called_once()

    def test_each_new_connection_gets_one_try_of_its_own(self):
        self.tick()
        self.finish(False, "需要手动登录。")
        self.tick()
        self.tab._launch_generation += 1
        self.tick(2)
        self.assertEqual(2, self.task.offer_errand.call_count)

    def test_short_loss_of_the_agent_does_not_start_over(self):
        self.tick()
        self.finish()
        self.tick()
        self.tick(agent=None)
        self.assertEqual("", self.shown[0])
        self.threads[0].alive = False                                           # 断开的时候，看着通道的那条线自己退了
        self.tick()
        self.task.offer_errand.assert_called_once()
        self.assertEqual(2, len(self.threads))

    def test_late_login_programs_are_still_followed_without_auto(self):
        self.task.config[AUTO] = False
        self.policy.is_file.return_value = True
        self.tick(2)
        follow, = self.threads
        follow.run()
        self.follow_login.assert_called_once_with("synthetic", SESSION)
        self.task.offer_errand.assert_not_called()

    def test_signed_out_it_waits_for_him(self):
        """号在别处登录了、被查了：软件重开、后台桌面重新连上，都不自己去开游戏，也不开通道。缘故写在这一页上，他点了「再试一次」才去。"""
        kicked.stop(kicked.Out(kicked.KICKED))
        for _ in range(3):
            self.tab._launch_generation += 1
            self.tick(2)
        self.task.offer_errand.assert_not_called()
        self.assertEqual([], self.threads)
        self.assertIn("在别的设备上登录了", self.shown[0])
        self.assertIn("再试一次", self.shown[0])
        self.assertNotIn("再点一次开始", self.shown[0])
        self.assertTrue(self.shown[1])
        ok_patches._try_again(self.tab)
        self.assertIsNone(kicked.held())
        self.task.offer_errand.assert_called_once_with("world")

    def test_the_page_says_what_he_was_told_last(self):
        """被查的框软件不替他关：点了「再试一次」还在，这一页要写「请点它右上角的 ×」，不是把缘故又说一遍。为别的停下的，说那一回的缘故。都没进去，接着拦。"""
        out = kicked.Out(kicked.BARRED, "客户端作弊")
        kicked.stop(out)
        self.tick()
        self.assertIn("『客户端作弊』", self.shown[0])
        for text in (None, "游戏不在后台桌面的最前面。请点一下游戏，再试一次。"):
            ok_patches._try_again(self.tab)
            self.assertIsNone(kicked.held())
            self.finish(ok=False, text=text or kicked.stop(out))
            self.tick(2)
            self.assertIn(text or "右上角的 ×，自己进到大世界，再试一次", self.shown[0])
            self.assertTrue(self.shown[1])
            self.assertEqual(out, kicked.held())
        self.assertEqual([], self.threads)
        kicked.stop(kicked.Out(kicked.KICKED))                                  # 后来在别处又被顶了：不能还写着上一回的
        self.tick()
        self.assertIn("在别的设备上登录了", self.shown[0])

    def test_trying_again_does_not_wait_for_ever(self):
        """点了「再试一次」，后台桌面一直没连上：过几分钟这一下就不算了，不能几个小时以后一连上就登回去。"""
        kicked.stop(kicked.Out(kicked.KICKED))
        self.tick()
        now = [100.]
        with patch.object(ok_patches.time, "monotonic", lambda: now[0]):
            self.tab.view.is_connected = False
            ok_patches._try_again(self.tab)
            self.assertIsNone(kicked.held())
            now[0] += kicked.FRESH_S + 1
            self.tab.view.is_connected = True
            self.tick(2)
            self.task.offer_errand.assert_not_called()
            self.assertIsNotNone(kicked.held())
            self.tab.view.is_connected = False                                  # 没连上的时候他又点了停止：也不算了
            ok_patches._try_again(self.tab)
            self.stopped_at.return_value = 101.
            self.tab.view.is_connected = True
            self.tick(2)
        self.task.offer_errand.assert_not_called()
        self.assertIsNotNone(kicked.held())

    def test_no_trying_again_while_something_is_still_running(self):
        """刚停下的那一趟还在收尾，或者开着别的任务：这时点了不算数，按钮先不给。空下来再给。"""
        kicked.stop(kicked.Out(kicked.KICKED))
        self.route.enabled = True
        self.tick()
        self.assertIn("在别的设备上登录了", self.shown[0])
        self.assertIn("还有任务没停下来", self.shown[0])
        self.assertFalse(self.shown[1])
        self.route.enabled = False
        self.tick()
        self.assertNotIn("还有任务没停下来", self.shown[0])
        self.assertTrue(self.shown[1])

    # ---- 看着通道的那条线 ----
    def keeper(self):
        self.tick()
        self.finish()
        self.tick()
        return self.threads[-1]

    def test_keeper_waits_for_continuous_idle_before_opening(self):
        keeper, started = self.keeper(), []
        self.task.start.side_effect = lambda: started.append(self.now)
        self.exit.side_effect = lambda: self.now >= 19
        pause = self.sleep

        def sleep(seconds):
            pause(seconds)
            self.executor.current_task = object() if self.now == 6 else None
            if self.now < 15:
                self.service.ensure_running.assert_not_called()                 # 别的任务正开着游戏时，定位也不去碰
        with patch.object(sys.modules["time"], "sleep", sleep):
            keeper.run()
        self.assertEqual([15], started)
        self.service.ensure_running.assert_called_once_with()

    def test_keeper_leaves_the_channel_shut_while_signed_out(self):
        """跑图时被顶，那一趟停了以后空下来了：不能又把通道打开，打开了也会马上自己关掉，来来回回。"""
        keeper, started = self.keeper(), []
        self.task.start.side_effect = lambda: started.append(self.now)
        kicked.stop(kicked.Out(kicked.BARRED))
        self.exit.side_effect = lambda: self.now >= 90
        pause = self.sleep

        def sleep(seconds):
            pause(seconds)
            self.route.enabled = 30 <= self.now < 45
            if self.now == 30:
                kicked.go_on(lambda: self.route.enabled)                        # 他点了开始，没进去又点了停止：接着等，不能自己又去
            if self.now == 60:
                kicked.go_on()                                                  # 他自己又点了开始
        with patch.object(sys.modules["time"], "sleep", sleep):
            keeper.run()
        self.assertGreater(min(started), 60)

    def test_keeper_stops_as_soon_as_anything_changes(self):
        for change in (lambda: setattr(self.tab, "_launch_generation", 99), lambda: self.manager.uses_child_session.configure_mock(return_value=False),
                       lambda: self.exit.configure_mock(return_value=True), lambda: self.tick(agent=dict(session=8, elevated=True)),
                       lambda: self.task.config.update({RISK: False})):
            with self.subTest(change=change):
                keeper, pause = self.keeper(), self.sleep

                def sleep(seconds):
                    pause(seconds)
                    if self.now % 300 >= 6:
                        change()
                with patch.object(sys.modules["time"], "sleep", sleep):
                    self.now = 0.
                    keeper.run()
                self.task.start.assert_not_called()
            self.doCleanups()
            self.setUp()


class SettingsTests(unittest.TestCase):
    def test_opt_in_requires_all_three_explicit_booleans(self):
        good = {AUTO: True, RISK: True, PAID: False}
        self.assertFalse(camera.auto_session_enabled(None))
        self.assertTrue(camera.auto_session_enabled(NS(config=good)))
        for key, expected in good.items():
            for value in (None, not expected, int(expected), str(expected)):
                with self.subTest(key=key, value=repr(value)):
                    config = {name: one for name, one in good.items() if name != key} if value is None else dict(good, **{key: value})
                    self.assertFalse(camera.auto_session_enabled(NS(config=config)))

    def test_start_page_only_overrides_first_framework_choice(self):
        class PatrolTab:
            pass

        class Window:
            config = {"kibo_start_page": True}

            def startup_task_tab(self):
                return self.tasks_page

        window = Window()
        window.tasks_page = object()
        patrol = PatrolTab()
        window._pages = {"tasks": window.tasks_page, "patrol": patrol}
        with patch.dict(sys.modules, {"src.ui.PatrolTab": NS(PatrolTab=PatrolTab)}):
            ok_patches.install_start_page(Window)
            ok_patches.install_start_page(Window)
            self.assertIs(window.startup_task_tab(), patrol)
            self.assertIs(window.startup_task_tab(), window.tasks_page)
            other = Window()
            other.tasks_page, other._pages = window.tasks_page, {}
            self.assertIs(other.startup_task_tab(), window.tasks_page)


if __name__ == "__main__":
    unittest.main()
