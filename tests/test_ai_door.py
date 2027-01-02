"""给 AI 的通道怎么接进软件：勾了才开、退出就关；动作在界面线程里做，和用户自己点的是同一个函数。"""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread, current_thread, main_thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from src.kibo.channel.work import Report
from src.tasks.AIControlTask import AUTO, RISK, Errand
from src.ui import actions
from src.ui.ai_door import Door


class DoorTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.control = SimpleNamespace(config={AUTO: True, RISK: True}, errand=None)
        self.route = SimpleNamespace(config={RISK: True})
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.door = Door(self.window, task=lambda name: {"AIControlTask": self.control, "KiboRouteTask": self.route}[name])
        self.addCleanup(self.door.close)
        from src.kibo.channel import server_http
        real = server_http.serve
        self.enterContext(patch.object(server_http, "serve", lambda channel: real(channel, self.folder)))
        self.enterContext(patch("src.kibo.channel.audit.Audit", Mock))
        self.enterContext(patch("src.kibo.channel.work.TIER_FILE", self.folder / "tier_read" / "now.json"))         # 别写到用户的文件夹里

    def away(self, call):
        """在别的线程里调，界面线程这边转着事件：和真的请求一样。"""
        got = []

        def work():
            try:
                got.append(call())
            except Exception as error:
                got.append(error)
        thread = Thread(target=work)
        thread.start()
        until = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        thread.join(1)
        return got[0]

    def test_closed_until_the_user_ticks_it(self):
        self.control.config[AUTO] = False
        with patch.object(Door, "open") as opened:
            self.door.start()
            time.sleep(.05)
        opened.assert_not_called()

    def test_opens_once_and_leaves_with_the_software(self):
        leaving = Event()
        self.door.start(leaving)
        until = time.monotonic() + 20
        while self.door.service is None and time.monotonic() < until:
            time.sleep(.02)
        note = self.folder / "http" / "session.json"
        self.assertTrue(note.exists())
        service = self.door.service
        self.door.open()
        self.assertIs(service, self.door.service)
        leaving.set()
        until = time.monotonic() + 10
        while note.exists() and time.monotonic() < until:
            time.sleep(.02)
        self.assertFalse(note.exists())

    def test_looking_tools_answer_and_unconnected_ones_are_not_listed(self):
        self.door.open()
        names = [tool.name for tool in self.door.channel.tools()]
        self.assertIn("get_state", names)
        self.assertIn("follow_route", names)
        self.assertNotIn("capture", names)

    def test_running_and_stopping_happen_in_the_window_thread(self):
        where = []
        with patch.object(actions, "fly_map", side_effect=lambda *args, window: where.append((current_thread(), (*args, window))) or ""):
            got = self.away(lambda: self.door.follow_route("弗利斯", 2))
        self.assertTrue(got["ok"])
        self.assertEqual([(main_thread(), ("弗利斯城邦", 2, self.window))], where)
        self.control.errand = SimpleNamespace(halt=False)
        with patch.object(actions, "stop_all", side_effect=lambda at_once: where.append((current_thread(), at_once)) or [1]):
            self.assertIn("停下了", self.away(self.door.stop)["summary"])
        self.assertEqual((main_thread(), True), where[-1], "他说停就是马上停：回话里写着按键都松开了，不能还等反复打奇波的收尾")
        self.assertTrue(self.control.errand.halt)

    def test_looking_things_over_is_handed_to_the_ai_task(self):
        asked = []
        self.control.offer_errand = lambda name, **options: asked.append((current_thread(), name, options)) or ""
        got = self.away(lambda: self.door.look_over("家园"))
        self.assertTrue(got["ok"])
        self.assertIn("plan_home", got["summary"])                         # 看完了接着用哪个工具
        self.away(lambda: self.door.look_over("角色和背包"))
        self.away(lambda: self.door.look_over("奇波仓库"))
        self.away(lambda: self.door.look_over("世界等级", "弗利斯"))
        self.away(lambda: self.door.look_over("世界等级"))
        self.assertEqual([(main_thread(), "home_read", {}), (main_thread(), "roster_read", {}), (main_thread(), "warehouse_read", {}),
                          (main_thread(), "difficulty_read", {"region": "弗利斯城邦"}), (main_thread(), "difficulty_read", {"region": ""})], asked)
        self.assertIn("没有「月球」", self.door.look_over("世界等级", "月球")["summary"])
        for why, word in (("risk", "没有勾选"), ("busy", "没有开始")):
            self.control.offer_errand = lambda name, **options: why
            got = self.away(lambda: self.door.look_over("家园"))
            self.assertFalse(got["ok"])
            self.assertIn(word, got["summary"])
        self.route.config[RISK] = False
        self.control.offer_errand = Mock(return_value="")
        self.assertIn("没有勾选", self.away(lambda: self.door.look_over("家园"))["summary"])
        self.control.offer_errand.assert_not_called()

    def test_signed_out_the_ai_cannot_start_anything(self):
        """号在别处登录了：外面的 AI 叫跑图、捡蛋、看家园，一样都不开始，也不算用户点过开始。回话里说清缘故，和只能由谁来点。"""
        from src.kibo import kicked
        from tests.test_child_prepare import UNHELD
        self.control.offer_errand = Mock(side_effect=lambda name, **options: "held" if kicked.held() else "")
        with patch.multiple(kicked, **UNHELD), patch.object(self.door, "_nests", return_value=2):
            kicked.stop(kicked.Out(kicked.KICKED))
            for ask in (lambda: self.door.follow_route("新芽山谷"), lambda: self.door.pick_egg("新芽山谷"), lambda: self.door.look_over("家园"), lambda: self.door.set_difficulty("5")):
                with patch.object(actions, "fly_map", side_effect=AssertionError("不该开始")), patch.object(actions, "fetch_eggs", side_effect=AssertionError("不该开始")):
                    got = self.away(ask)
                self.assertEqual((False, "held"), (got["ok"], got["data"]["status"]))
                for part in ("没有开始", "在别的设备上登录了", "你不能替他点"):
                    self.assertIn(part, got["summary"])
            self.assertIsNotNone(kicked.held())

    def test_on_another_server_the_ai_only_watches(self):
        """用户玩的是外服：AI 叫跑图、捡蛋，一样都不开始，用户自己点过头也一样。"""
        for lang in ("zh-TW", "ja"):
            with patch("src.kibo.game_version.server", return_value=lang), patch.object(self.door, "_nests", return_value=2):
                for ask in (lambda: self.door.follow_route("新芽山谷"), lambda: self.door.pick_egg("新芽山谷")):
                    with patch.object(actions, "fly_map", side_effect=AssertionError("不该开始")), patch.object(actions, "fetch_eggs", side_effect=AssertionError("不该开始")):
                        got = self.away(ask)
                    self.assertEqual((False, "abroad"), (got["ok"], got["data"]["status"]))
                    self.assertIn("只能看", got["summary"])

    def test_the_open_game_is_asked_too(self):
        """上回玩的是国服、没碰到过外服，可现在开着的是外服：一样不开始。"""
        from src.kibo.servers import Proof
        for last in (None, "zh-CN", "zh-TW"):
            for proof, why in ((Proof("zh-TW", "", True), "abroad"), (Proof("zh-TW", "", False), "abroad"), (Proof("ko", "", True), "abroad"), (Proof("zh-CN", "", True), ""), (None, "abroad" if last == "zh-TW" else "")):
                with self.subTest(last=last, proof=proof), patch("src.kibo.game_version.server", return_value=last), patch.multiple("src.kibo.game_launcher", here=lambda: proof, _heard=(float("-inf"), None)), \
                        patch.object(self.door, "_here", return_value=""):
                    self.assertEqual(why, self.door._launch("fly_map"))

    def test_remote_start_cannot_open_a_version_question(self):
        from src.ui import guard11_ui
        with patch("src.kibo.guard11.current", return_value=("zh-CN", None)), patch("src.kibo.game_launcher.look_once") as look, \
                patch.object(guard11_ui, "_ask", return_value=False) as ask, \
                patch.object(actions, "fly_map", side_effect=lambda window: "" if guard11_ui.permit(window, "farm") else "guard11"):
            self.assertEqual("guard11", self.away(lambda: self.door._launch("fly_map")))
            ask.assert_not_called()
            look.assert_not_called()

    def test_a_run_the_ai_starts_is_not_his_start(self):
        """维护的不拦着，AI 再叫跑图照样开。可那不是用户点的：留在画面上的框软件不去关，免得它叫一次、软件就去试一次。"""
        from src.kibo import kicked
        from tests.test_child_prepare import UNHELD
        with patch.multiple(kicked, **UNHELD), \
                patch.object(actions, "fly_map", side_effect=lambda *args, **more: kicked.go_on() or "") as flown:
            kicked.stop(kicked.Out(kicked.UPKEEP))
            self.assertTrue(self.away(lambda: self.door.follow_route("新芽山谷"))["ok"])
            flown.assert_called_once()
            self.assertIsNone(kicked.left_over())
            kicked.go_on()
            self.assertIsNotNone(kicked.left_over(), "轮到用户自己点，照样算")

    def test_changing_the_level_is_handed_over_too(self):
        asked = []
        self.control.offer_errand = lambda name, **options: asked.append((name, options)) or ""
        got = self.away(lambda: self.door.set_difficulty("第 5 档", "弗利斯"))
        self.assertTrue(got["ok"])
        self.assertIn("开始把弗利斯城邦的世界等级换成第 5 档「灵之星流」了，大约 1 分钟", got["summary"])       # 听错了用户当场就看得出来
        self.away(lambda: self.door.set_difficulty("灵之星流"))
        self.assertEqual([("difficulty_set", {"region": "弗利斯城邦", "level": 5}), ("difficulty_set", {"region": "", "level": 5})], asked)
        for tier in ("60", "高一点", "低一档", ""):
            got = self.door.set_difficulty(tier)
            self.assertFalse(got["ok"])
            self.assertIn("1 初之星溯", got["summary"])                      # 说清有哪几档，它才好改
        self.assertEqual(2, len(asked))

    def going(self, call, **patches):
        """在别的线程里开始一趟，记下交给 actions 的是什么。返回 (回话, 交过去的)。"""
        given = []
        (name, result), = patches.items()

        def start(*args, window, **more):
            self.assertIs(self.window, window)
            given.append((*args, more))
            if isinstance(result, Exception):
                raise result
            return result
        with patch.object(actions, name, start):
            return self.away(call), given

    def test_going_somewhere(self):
        from src.kibo import goto
        near = goto.Goal("xysg", 1., 2., "首领某某", "停在它的领地外面，离它 80 米")
        with patch.object(goto, "find", side_effect=lambda text, here: near if text == "某某" else goto._nearest([], here)), \
                patch.object(goto, "settle", side_effect=lambda goal, here: goal):
            got, given = self.going(lambda: self.door.go_to("某某"), go_to="")
            self.assertEqual("出发去首领某某（新芽山谷）了，会停在它的领地外面，离它 80 米。到没到用 get_state 看，要停用 stop。", got["summary"])
            self.assertEqual([(near, {})], given)
            got, given = self.going(lambda: self.door.go_to("月球"), go_to="")
            self.assertEqual((False, []), (got["ok"], given))
            self.assertIn("可以写传送点", got["summary"])
            got, _ = self.going(lambda: self.door.go_to("某某"), go_to="busy")
            self.assertIn("这件事没有开始", got["summary"])

    def test_picking_eggs(self):
        from src.kibo import egg_sightings
        known = {"xysg": [1] * 16, "fls": []}
        with patch.object(egg_sightings, "todo", lambda region: known[region]):
            for said, name in (("", "两图都跑"), ("新芽", "新芽山谷")):
                got, given = self.going(lambda: self.door.pick_egg(said), fetch_eggs="")
                self.assertRegex(got["summary"], "有 16 处，大约 20 分钟")
                self.assertEqual([(name, {})], given)
            for said, word in (("弗利斯城邦", "先跑一趟图"), ("月球", "新芽山谷、弗利斯城邦、两图都跑")):      # 一个都不知道，去了也是白开一趟游戏
                got, given = self.going(lambda: self.door.pick_egg(said), fetch_eggs="")
                self.assertEqual((False, []), (got["ok"], given))
                self.assertIn(word, got["summary"])
            got, _ = self.going(lambda: self.door.pick_egg("新芽"), fetch_eggs="first")
            self.assertIn("要用户先在软件里点一下同意", got["summary"])

    def test_hunting(self):
        """没说哪张图：先看人在的那张有没有。单子由写单子的地方把关，那句话原样告诉它。"""
        from src.kibo import hunt_plan, odds
        self.enterContext(patch.object(odds, "special_odds", return_value={"data": {"respawn": {"one_in": 512.}}}))      # 不靠本机展开的游戏数据
        spot = lambda site, *kinds, kind="群落", quest=False: SimpleNamespace(site=site, kind=kind, members=tuple((one, 2.) for one in kinds), special=True, quest=quest)
        books = {"xysg": SimpleNamespace(spots=[spot("群落12", "500001", "500002"), spot("群落13", "500002")]),
                 "fls": SimpleNamespace(spots=[spot("群落40", "500001"), spot("群落41", "500002", kind="首领")])}
        with patch.object(hunt_plan, "load", lambda region: books[region]):
            for args, here, order in (((("水灵仔",), None, ("新芽山谷", ["500002"], ()))), (("闪光的水灵仔", "新芽"), None, ("新芽山谷", ["500002"], ())),
                                      (("迅狼",), ("fls", 1., 2.), ("弗利斯城邦", ["500001"], ())), (("群落 12",), ("fls", 1., 2.), ("新芽山谷", ["500001", "500002"], ("群落12",)))):
                with self.subTest(args), patch.object(self.door, "_place", return_value=here):
                    got, given = self.going(lambda: self.door.hunt_species(*args, minutes=90), hunt="")
                    self.assertTrue(got["ok"], got["summary"])
                    self.assertEqual([(dict(region=order[0], kinds=order[1], sites=order[2], hours=1.5),)], given)
                    self.assertIn(f"在{order[0]}", got["summary"])
                    self.assertIn("最多 90 分钟", got["summary"])
                    if "闪光" not in args[0]:
                        self.assertRegex(got["summary"], "要告诉用户：打掉重生的，平均 \\d+ [只轮]才出一只特殊的")
            for args, word in ((("水灵仔", "弗利斯城邦"), "弗利斯城邦上没有能打的「水灵仔」，新芽山谷有。"), (("群落99",), "两张图上没有"), (("水灵崽",), "水灵仔"),
                               (("水灵仔", "两图都跑"), "不能刷"), (("兰香子",), "没有能打的")):
                got, given = self.going(lambda: self.door.hunt_species(*args), hunt="")
                self.assertEqual((False, []), (got["ok"], given), args)
                self.assertIn(word, got["summary"])
            for minutes in (0, 24 * 60 + 1):
                got, given = self.going(lambda: self.door.hunt_species("水灵仔", minutes=minutes), hunt="")
                self.assertEqual((False, []), (got["ok"], given))
            got, given = self.going(lambda: self.door.hunt_species("水灵仔", who=2.), hunt="")
            self.assertEqual((2, True), (given[0][0]["who"], "2 号位上场" in got["summary"]))
            self.assertEqual((False, []), (lambda got: (got[0]["ok"], got[1]))(self.going(lambda: self.door.hunt_species("水灵仔", who=4), hunt="")))
            got, _ = self.going(lambda: self.door.hunt_species("水灵仔"), hunt=ValueError("轮着去几处，要在 1 到 24 之间"))
            self.assertEqual((False, "轮着去几处，要在 1 到 24 之间。"), (got["ok"], got["summary"]))
        books["xysg"].spots[1:] = [spot("群落13", "500003", quest=True)]
        with patch.object(hunt_plan, "load", lambda region: books[region]), patch.object(self.door, "_place", return_value=None):
            for name, told in (("水灵偶", True), ("水灵仔", False)):
                got, _ = self.going(lambda: self.door.hunt_species(name), hunt="")
                self.assertEqual(told, "要告诉用户：它们要做完主线「约定的夙愿之星」才会出现" in got["summary"], got["summary"])
        with patch.object(hunt_plan, "load", lambda region: None):
            self.assertIn("没有群落资料", self.door.hunt_species("水灵仔")["summary"])

    def loop(self, **more):
        from src.kibo.hunt_loop import Question
        said = []

        def stop(why):
            said.append(("收尾", why))
            loop.held = True
        loop = SimpleNamespace(**{**dict(question=None, phase="fight", message="", trouble="", held=False, waiting=False, original=5, tier=5, stop=stop, plan=SimpleNamespace(region="xysg"),
                                          rules=SimpleNamespace(tiers=True)), **more})
        loop.reply = lambda choice, key: said.append((key, choice)) or True
        self.route.hunt, self.route.paused = loop, False
        return loop, said, Question

    def test_the_users_answer_goes_to_the_hunt(self):
        self.assertIn("没有在打群落", self.away(lambda: self.door.hunt_answer("还在"))["summary"])
        loop, said, Question = self.loop()
        loop.question = Question("yours", "抓到了没有？", ("抓到了", "没抓到", "先不管它"))
        for answer in ("没抓到", "「没抓到」。", "我没抓到它"):
            self.assertTrue(self.away(lambda: self.door.hunt_answer(answer))["ok"], answer)
        self.assertEqual([("yours", "没抓到")] * 3, said)
        for answer in ("抓到", "好的", "", "继续"):                             # 说不准是哪一个的，不能替用户挑
            got = self.away(lambda: self.door.hunt_answer(answer))
            self.assertFalse(got["ok"], answer)
            self.assertIn("抓到了没有？只能回：「抓到了」、「没抓到」、「先不管它」", got["summary"])
        self.assertEqual(3, len(said))
        # 话里带着「不」「没」的，意思常常正好相反。宁可再问一遍，不能替用户选错：选错了要么不刷了，要么把等级调走
        for options, answer, choice in ((("先去扫图", "不扫了，直接刷"), "不用先去扫图，直接刷", ""), (("先去扫图", "不扫了，直接刷"), "直接刷", "不扫了，直接刷"),
                                        (("先不调，我自己处理", "调回去"), "先不调回去", ""), (("先不调，我自己处理", "调回去"), "我自己处理", "先不调，我自己处理"),
                                        (("先去抓", "照样开始"), "不用先去抓，直接开始", ""), (("还在", "不见了"), "不知道还在不在", ""), (("还在", "不见了"), "它还在", "还在"),
                                        (("抓到了", "没抓到", "先不管它"), "抓到了没有", ""), (("抓到了", "没抓到", "先不管它"), "我抓到了", "抓到了"),
                                        (("知道了，开始", "先不了"), "开始", "知道了，开始"), (("知道了，开始", "先不了"), "了", ""),
                                        # 多出来的字把意思改了的：还没做完，说的是以后。选错了，软件当场就跑开去换等级，那只就没了
                                        (("抓到了", "没抓到", "先不管它"), "还没抓到", ""), (("抓到了", "没抓到", "先不管它"), "等我抓到了再说", ""),
                                        (("先不调，我自己处理", "调回去"), "抓完再调回去", ""), (("先不调，我自己处理", "调回去"), "等会儿调回去", ""),
                                        (("先不调，我自己处理", "调回去"), "好的，帮我调回去吧", "调回去"), (("抓到了", "没抓到", "先不管它"), "那只已经抓到了！", "抓到了"),
                                        # 「人到那里了」不是抓到了；「我来调」不是叫软件调。只说了前半句、多个「了」的听得懂
                                        (("抓到了", "没抓到", "先不管它"), "到了", ""), (("还在", "不见了"), "见了", ""),
                                        (("先不调，我自己处理", "调回去"), "我调回去", ""), (("先不调，我自己处理", "调回去"), "那就我调回去吧", ""),
                                        (("先不调，我自己处理", "调回去"), "不调了", "先不调，我自己处理"), (("抓到了", "没抓到", "先不管它"), "不管了", "先不管它"),
                                        (("我看着，你来切", "我自己切好了", "不切，就在这一档处理"), "你来切吧", "我看着，你来切"),
                                        (("我看着，你来切", "我自己切好了", "不切，就在这一档处理"), "不切了", "不切，就在这一档处理"),
                                        (("我看着，你来切", "我自己切好了", "不切，就在这一档处理"), "我来切", "")):
            loop.question, before = Question("k", "问你", options), len(said)
            got = self.away(lambda: self.door.hunt_answer(answer))
            self.assertEqual((bool(choice), [("k", choice)] * bool(choice)), (got["ok"], said[before:]), answer)
        del said[3:]
        self.control.config[RISK] = False                                        # 用户收回了让 AI 操作：回话也算动手
        self.assertIn("没有勾选", self.away(lambda: self.door.hunt_answer("没抓到"))["summary"])
        self.assertEqual(3, len(said))

    def test_what_people_really_say(self):
        """用户的原话常常原样填进来。听得懂的照办；差一个要紧的字都再问一遍：选错了，软件当场就跑开去换等级，那只可能就没了。"""
        from src.kibo.channel import orders
        switch = "我看着，你来切", "我自己切好了", "不切，就在这一档处理"
        for options, answers in (
                (("抓到了", "没抓到", "先不管它"), {"抓到了！": "抓到了", "抓到了呀": "抓到了", "刚抓到它了": "抓到了", "没抓到啊": "没抓到", "先不管了吧": "先不管它",
                                           # 还在抓的、正要去抓的、在猜的
                                           "没抓呢": "", "没抓到呢": "", "没抓": "", "现在没抓到": "", "快抓到了": "", "先抓到它吧": "", "帮我抓到它": "", "抓到了？": "", "抓到了吧": ""}),
                # 光说「没有」多半是没抓到，光说「看过了」不知道看到什么，「看过了没有」是在问：选错了，那一处又开打，真有一只就给打死了
                (("抓到了", "没抓到", "先不管它", "看过了，没有"), {**dict.fromkeys(("看过了，没有", "我去看过了，没有", "看了，什么都没有", "那里没有特殊奇波", "那边啥都没有", "你看错了", "嗯，看过了，没有"), "看过了，没有"),
                                                      **dict.fromkeys(("没有", "看过了", "看过了没有", "没有看", "还没有", "看过了，没有吧", "没看过"), ""), "没抓到": "没抓到", "不管了": "先不管它"}),
                (("还在", "不见了"), {"还在呢": "还在", "现在还在": "还在", "它已经不见了": "不见了", "刚刚还在": "", "刚还在呢": "", "我还在": "", "好像还在": "", "还在吧": "", "还在吗": ""}),
                (switch, {"我切好了": switch[1], "你切吧": switch[0], "先不切了": switch[2], "就在这一档处理吧": switch[2],
                          "我自己切": "", "我自己切吧": "", "自己切": "", "你自己切好了": "", "切": "", "那就切好了": "", "那我自己切好了": ""}),
                (("先不调，我自己处理", "调回去"), {"我自己处理吧": "先不调，我自己处理", "嗯，调回去": "调回去", "给我调回去": "调回去",
                                         "我自己处理好了": "", "我自己调回去": "", "自己调回去吧": "", "我先调回去": "", "先调回去再说": ""}),
                (("先去抓", "照样开始"), {"我先去抓": "先去抓", "开始吧": "照样开始"}), (("知道了，开始", "先不了"), {"好的，开始吧": "知道了，开始", "不了": "先不了", "好的": "", "不开始": ""}),
                (("知道了，接着刷", "先停下"), {"继续刷吧": "知道了，接着刷", "停吧": "先停下"}), (("先去扫图", "不扫了，直接刷"), {"去扫图吧": "先去扫图", "先不扫了": "不扫了，直接刷"})):
            for answer, choice in answers.items():
                with self.subTest(answer):
                    self.assertEqual(choice, orders._choice(answer, options))
        begun = time.monotonic()
        self.assertEqual("", orders._choice("我" + "刚" * 60, ("抓到了", "没抓到")))                  # 再怪的话也不能把它卡住
        self.assertLess(time.monotonic() - begun, 1.)

    def test_every_question_it_really_asks(self):
        """流程真会问的每一句：每一项照原样填、只填半句，都认得出是它。流程那边换了说法，SAYS 也要跟着换。"""
        import ast
        import inspect
        from src.kibo import hunt_loop
        from src.kibo.channel import orders
        asked = [[one.value for one in node.args[2:]] for node in ast.walk(ast.parse(inspect.getsource(hunt_loop)))
                 if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "_ask"]
        self.assertGreater(len(asked), 7)
        for options in asked:
            for one in options:
                for said in (one, *(() if one in orders.WHOLE else one.split("，"))):
                    self.assertEqual(one, orders._choice(said, options))
        self.assertLessEqual({*orders.SAYS, *orders.FACTS}, {one for options in asked for one in options})

    def test_pausing_and_winding_up_a_hunt(self):
        _, said, _ = self.loop()
        with patch.object(actions, "pause_run") as pause, patch.object(actions, "resume_run", return_value="") as resume:
            for answer, one in (("暂停", pause), ("继续", resume)):
                self.assertTrue(self.away(lambda: self.door.hunt_answer(answer))["ok"])
                one.assert_called_once_with()
        self.assertIn("暂停、继续、收尾结束", self.away(lambda: self.door.hunt_answer("快一点"))["summary"])
        self.assertFalse(self.away(lambda: self.door.hunt_answer("先别收尾"))["ok"])
        self.assertEqual([], said)
        for answer in ("收尾结束", "不刷了", "收尾"):                              # 再叫一次就是马上放手，等级调不回去：只传一次
            self.assertTrue(self.away(lambda: self.door.hunt_answer(answer))["ok"])
        self.assertEqual([("收尾", "用户说不刷了")], said)
        # 刚点了暂停，流程手上那一步（传送要几十秒）还没走完，它自己还不知道。不把任务的暂停解开，等到了那里就停住，等级一直留在低档
        for more, word in ((dict(), "在收尾了"), (dict(held=True), "接着收")):
            _, said, _ = self.loop(**more)
            self.route.paused = True
            with patch.object(actions, "resume_run", return_value="") as resume:
                self.assertIn(word, self.away(lambda: self.door.hunt_answer("收尾结束"))["summary"])
                resume.assert_called_once_with()
            self.assertEqual(len(said), int(not more))
        self.loop()
        self.assertRegex(self.away(lambda: self.door.hunt_answer("暂停"))["summary"], "30 分钟.*收尾结束")      # 晾着不管会自己停，那时等级不调回去
        self.loop(held=True)                                                     # 收尾时按的暂停：「收尾结束」是接着收，不能教他用这句来停
        told = self.away(lambda: self.door.hunt_answer("暂停"))["summary"]
        self.assertRegex(told, "接着收尾就填「继续」.*stop")
        self.assertNotIn("收尾结束", told)
        _, said, _ = self.loop(held=True)                                        # 它自己已经在收尾了（饿了、收回了同意），也不能再叫
        self.assertIn("已经在收尾", self.away(lambda: self.door.hunt_answer("收尾结束"))["summary"])
        self.assertEqual([], said)
        _, said, _ = self.loop(held=True, waiting=True, phase="paused")          # 只是暂停着的，还是要叫
        self.away(lambda: self.door.hunt_answer("收尾结束"))
        self.assertEqual(1, len(said))
        # 收尾收到一半按的暂停：再叫一次就是马上放手，所以只让它接着收
        _, said, _ = self.loop(held=True, waiting=True, phase="clean")
        with patch.object(actions, "resume_run", return_value="") as resume:
            self.assertIn("接着收", self.away(lambda: self.door.hunt_answer("收尾结束"))["summary"])
            resume.assert_called_once_with()
            self.assertIn("接着收", self.away(lambda: self.door.hunt_answer("继续"))["summary"])
        self.assertEqual([], said)

    def test_winding_up_while_it_waits_for_the_user(self):
        """掉线重进，正等着用户登录：叫了收尾也要等进了游戏才收得成，不能说「一两分钟」就让他走开。"""
        from src.kibo.game_launcher import SIGN_IN
        self.route.config[actions.SOURCE], self.route.info, self.route.asks = actions.HUNT, {}, SIGN_IN
        with patch.object(actions._run, "started_at", 42.):
            _, said, _ = self.loop(original=5, tier=1)
            self.facts()
            got = self.away(lambda: self.door.hunt_answer("不刷了"))
        self.assertEqual((True, 1), (got["ok"], len(said)))
        for part in ("登录", "进了游戏才", "stop"):
            self.assertIn(part, got["summary"])
        self.assertNotIn("一两分钟", got["summary"])

    def test_winding_up_may_ask_once_more(self):
        """有一只特殊的还没处理，收尾时要先问等级调不调回去。它在等回话，不能说成「在收尾了，过一会儿再看」。"""
        rare = {"special": {"kind": "闪光"}}
        _, said, Question = self.loop(run=rare)
        self.assertIn("再问一次", self.away(lambda: self.door.hunt_answer("收尾结束"))["summary"])
        self.assertEqual(1, len(said))
        question = Question("keep", "那只闪光奇波还没处理。现在把档位调回去，它会不会消失没人试过。", ("先不调，我自己处理", "调回去"))
        for waiting in (False, True):
            _, said, _ = self.loop(held=True, waiting=waiting, phase="ask", question=question, run=rare)
            got = self.away(lambda: self.door.hunt_answer("收尾结束"))
            self.assertFalse(got["ok"])
            self.assertIn("只能回：「先不调，我自己处理」、「调回去」", got["summary"])
            self.assertEqual([], said)

    def test_answering_while_it_is_paused(self):
        """它正问着话，用户又按了暂停：回了话要顺手让它接着做，不然答了也没有动静。"""
        loop, said, Question = self.loop(held=True, waiting=True, phase="ask")
        loop.question = Question("yours", "抓到了没有？", ("抓到了", "没抓到", "先不管它"))
        with patch.object(actions, "resume_run", return_value="") as resume:
            got = self.away(lambda: self.door.hunt_answer("抓到了"))
            self.assertEqual((True, [("yours", "抓到了")], 1), (got["ok"], said, resume.call_count))
            got = self.away(lambda: self.door.hunt_answer("继续"))                # 只说继续的：接着问
            self.assertTrue(got["ok"])
            self.assertIn("抓到了没有？只能回：「抓到了」", got["summary"])
            self.assertEqual((1, 2), (len(said), resume.call_count))
        with patch.object(actions._run, "started_at", 41.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
            self.facts("pause")
            self.assertRegex(self.door.job().ask, "能回的是「抓到了」.*暂停着.*抓到了没有？")
            self.facts()
            loop.waiting = False
            self.assertNotIn("暂停", self.door.job().ask)

    def test_stopping_a_hunt_tells_which_level_it_is_left_at(self):
        """叫停是马上放手，调低的等级不会自己调回去。原来只说「用 get_state 看」，可停下以后那里什么都没有。"""
        with patch.object(actions, "stop_all", return_value=[1]):
            self.loop(original=5, tier=1)
            said = self.away(self.door.stop)["summary"]
            for part in ("「灵之星流」", "「初之星溯」", "不会自己调回去", "set_difficulty"):
                self.assertIn(part, said)
            self.loop(original=5, tier=None)
            self.assertRegex(self.away(self.door.stop)["summary"], "「灵之星流」.*说不准")
            self.loop(original=5, tier=5, _doing=SimpleNamespace(name="set_tier"))      # 正在换的那几十秒：游戏里那一下可能已经点下去了
            self.assertRegex(self.away(self.door.stop)["summary"], "「灵之星流」.*说不准")
            for original, tier in ((5, 5), (None, None)):                        # 还没动过等级的，不吓唬他
                self.loop(original=original, tier=tier)
                self.assertNotIn("等级", self.away(self.door.stop)["summary"])
            self.route.hunt = None
            self.assertNotIn("等级", self.away(self.door.stop)["summary"])

    def facts(self, phase="run", ending="", say="界面上那句", **more):
        self.window._kibo_state = SimpleNamespace(tick=Mock(), view=SimpleNamespace(say=say), facts=SimpleNamespace(**{**dict(
            phase=phase, maps=("xysg",), seg=None, total=None, pct=None, left=None, ending=ending, ending_text=""), **more}))
        return self.window._kibo_state

    def test_not_wanted_any_more_before_the_hunt_has_begun(self):
        """开游戏、排单子要一两分钟，这时还没有流程可问：用户说不刷了就直接停，不能回一句「没有在打」又照打不误。"""
        self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
        self.facts("boot")
        with patch.object(actions._run, "started_at", 3.), patch.object(actions, "stop_all", return_value=[1]) as stop:
            self.door.job()
            for answer in ("抓到了", "暂停"):                                    # 没有流程可暂停：说清要先停就用 stop，这时停了不亏
                got = self.away(lambda: self.door.hunt_answer(answer))
                self.assertFalse(got["ok"])
                self.assertRegex(got["summary"], "还没开打.*stop.*没有动过")
            stop.assert_not_called()
            got = self.away(lambda: self.door.hunt_answer("收尾结束"))
            self.assertTrue(got["ok"])
            self.assertIn("没有动过", got["summary"])
            stop.assert_called_once_with(at_once=True)

    def test_a_first_yes_covers_the_feature_itself(self):
        """捡蛋、打群落本身第一次用也要点头。AI 那张卡片上写的是同样的说明，点一次记两条；收回哪一条都要重新问。"""
        from src.kibo import consent
        from src.ui.ai_door import Agreed
        given = set()
        with patch.object(consent, "given", lambda *item: item in given), patch.object(consent, "agree", lambda *item: given.add(item)), \
                patch.object(consent, "withdraw", lambda *item: given.discard(item)):
            agreed = Agreed()
            for tool, own in (("pick_egg", actions.PICKING), ("hunt_species", actions.HUNTING)):
                self.assertNotIn(tool, agreed)
                agreed.add(tool)
                self.assertIn(tool, agreed)
                self.assertEqual(tool == "pick_egg", actions.CLEARING in given, "捡蛋的卡片上写着会先打掉缠上来的")
                given.discard(actions.CLEARING)
                self.assertIn(tool, agreed, "少了这一条照样能捡，只是不还手")
                for one in [*given]:
                    given.discard(one)
                    self.assertNotIn(tool, agreed, one)
                    given.add(one)
                agreed.discard(tool)                                             # 不让 AI 做了，用户自己还能做
                self.assertEqual({own}, given)
                given.clear()
            agreed.add("set_difficulty")
            self.assertEqual({("act_ai", "换世界等级")}, given)
            # 真的那本账（Agreed）拿去给护栏用：每一样动作都问得出来，让 AI 打群落点过头的，替用户回话不用再点
            from src.kibo.channel import guard, tools
            asks = guard.Asks()
            asks.known = agreed
            for tool in tools.TOOLS.values():
                self.assertEqual(tool.confirm == guard.NEVER or tool.name == "set_difficulty", asks.need(tool, {}) == "", tool.name)
            agreed.add("hunt_species")
            asks._rows.clear()
            self.assertEqual("", asks.need(tools.TOOLS["hunt_answer"], {}))

    def test_every_choice_of_the_table_is_a_real_errand(self):
        from src.kibo.channel import orders, tools, work
        self.assertEqual(set(tools.TOOLS["look_over"].params[0].choices), set(orders.LOOK_OVER))
        for name, then in orders.LOOK_OVER.values():
            self.assertFalse(work.KINDS[name].changes, name)               # 只看不改
            self.assertTrue(not then or then in tools.TOOLS, then)

    def test_what_it_is_doing(self):
        self.assertIsNone(self.door.job())
        self.control.errand = Errand("home_read", "看一遍家园", said="打开家园中枢")
        self.assertEqual(("看一遍家园", "打开家园中枢", "running"), self.door.job()[:3])
        self.control.errand.report = Report(True, "家园看完了。")
        job = self.door.job()
        self.assertEqual(("看一遍家园", "done", "家园看完了。"), (job.name, job.state, job.result))
        self.control.errand.report = Report(False, "没走到家园。")
        self.assertEqual("failed", self.door.job().state)

        facts = dict(phase="run", maps=("fls", "xysg"), seg=3, total=7, pct=40, left=9, ending="", ending_text="")
        self.window._kibo_state = SimpleNamespace(facts=SimpleNamespace(**facts), view=SimpleNamespace(say="正在跑"))
        self.assertEqual(("跑图", "新芽山谷，第 3/7 段", "running", .4, 540, None, "", ""), tuple(self.door.job()))
        self.window._kibo_state.facts.phase = "pause"
        self.assertEqual("paused", self.door.job().state)
        self.window._kibo_state.facts = SimpleNamespace(**facts | dict(phase="boot", maps=(), seg=None, total=None, pct=None, left=None))
        self.assertEqual(("跑图", "正在打开游戏", "running", None, None, None, "", ""), tuple(self.door.job()))
        # 跑完以后说的是这一趟，不是更早那件作业
        self.window._kibo_state.facts = SimpleNamespace(**facts | dict(phase="idle", ending="done"))
        self.window._kibo_state.view.say = "跑完了，没有新的"
        self.assertEqual(("跑图", "done", "跑完了，没有新的"), (self.door.job().name, self.door.job().state, self.door.job().result))
        # 要用户帮忙的，停下来时的原话也带上：首页那句短，说不清是哪段剧情、要做什么
        self.window._kibo_state.view.say, self.window._kibo_state.facts.ending_text = "停下来了，要你帮个忙：游戏里有个窗口要你点", "请看完这段剧情，再点继续。"
        for ending, result in (("help:popup", "停下来了，要你帮个忙：游戏里有个窗口要你点。请看完这段剧情，再重新开始。"), ("help:other", "停下来了，要你帮个忙：游戏里有个窗口要你点")):
            self.window._kibo_state.facts.ending = ending
            self.assertEqual(("failed", result), (self.door.job().state, self.door.job().result))
        # 那一趟早收起来了，后来号被退出来：首页一直摆着的那一屏不是它的结局，不能说成跑图没做成
        self.window._kibo_state.facts = SimpleNamespace(**facts | dict(phase="idle", maps=(), ending="help:kicked", kept=True))
        self.assertEqual("看一遍家园", self.door.job().name)
        # 又交代了一件，跑图的事就翻篇了
        self.control.errand = Errand("warehouse_read", "看一遍奇波仓库")
        self.assertEqual("看一遍奇波仓库", self.door.job().name)
        self.control.errand.report = Report(True, "看完了。")
        self.assertEqual("看一遍奇波仓库", self.door.job().name)

    def test_waiting_for_the_user_before_it_gets_in(self):
        """停在登录、剧情那里等人的几分钟，AI 只听到「正在打开游戏」就只能说还在开。四种趟、交代的作业都一样。"""
        from src.kibo.channel import state as S
        from src.kibo.game_launcher import SIGN_IN
        with patch.object(actions._run, "started_at", 4.):
            self.route.info, self.route.asks = {}, SIGN_IN
            for source, name in (("整图全覆盖", "跑图"), (actions.EGGS, "捡蛋"), (actions.HUNT, "打群落"), (actions.GOTO, "去某个地方")):
                self.route.config[actions.SOURCE] = source
                for phase in ("boot", "run"):                                    # 过了八分钟，界面那边就算成在跑了，其实还在等
                    self.facts(phase, maps=())
                    job = self.door.job()
                    self.assertEqual((name, "running"), (job.name, job.state))
                    self.assertIn("请到「后台桌面」里登录", S.build(S.Observation(now=1., job=job)).standard())
            self.route.asks = ""
            self.facts("boot", maps=())
            self.assertEqual("正在打开游戏", self.door.job().detail)
        self.window._kibo_state = None
        self.control.errand = Errand("home_read", "看一遍家园", said=SIGN_IN)
        self.assertIn("请到「后台桌面」里登录", S.build(S.Observation(now=1., job=self.door.job())).standard())

    def test_what_it_does_before_taking_off(self):
        """游戏早开着，正在核对设置：原来一律说「正在打开游戏」，AI 照着念给用户，听着像卡住了（2026-12-22 实机）。"""
        from src.kibo.channel import state as S
        with patch.object(actions._run, "started_at", 5.):
            for source, name in (("整图全覆盖", "跑图"), (actions.EGGS, "捡蛋"), (actions.HUNT, "打群落"), (actions.GOTO, "去某个地方")):
                self.route.config[actions.SOURCE] = source
                for step, doing, detail, more in (("world", "核对游戏设置：正在看设置里的「图像」", "核对游戏设置", "正在看设置里的「图像」"),
                                                  ("world", "", "正在进到大世界", ""), ("locate", "", "正在准备起飞", ""), ("launcher", "", "正在打开游戏", ""), ("window", "", "正在打开游戏", "")):
                    self.route.info = {"正在做": doing}
                    self.facts("boot", step=step, maps=())
                    job = self.door.job()
                    with self.subTest(name, step=step, doing=doing):
                        self.assertEqual((name, detail, more, "running"), (job.name, job.detail, job.more, job.state))
                    if doing:
                        self.assertIn(f"正在{name}，核对游戏设置，正在看设置里的「图像」", S.build(S.Observation(now=1., job=job)).standard())

    def test_which_page_it_stopped_on_is_read_when_the_ai_asks(self):
        """没有任务在跑、停在背包页：AI 来问就认一遍字，说得出是背包。同一张画面、几秒内连着问的不重复认；每秒自己看的那一眼、任务正用着的都不认。"""
        import numpy as np
        from src.kibo import map_service
        from src.kibo.channel import state as S, tools
        from src.ui import ai_door
        from tests.test_pages import REAL
        corners = lambda x, y: [[1920 * x - 20, 1080 * y - 8], [1920 * x + 20, 1080 * y - 8], [1920 * x + 20, 1080 * y + 8], [1920 * x - 20, 1080 * y + 8]]
        ocr = Mock(return_value=[[(corners(x, y), (text, .9)) for text, x, y in REAL["背包"][2]]])
        self.control.executor = SimpleNamespace(ocr_lib=lambda name: SimpleNamespace(ocr=ocr))
        picture = [np.zeros((1080, 1920, 3), np.uint8)]
        ask = lambda: self.door.channel.call("get_state", {}, "甲").text
        with patch.object(map_service, "latest", lambda: picture[0]), patch.object(tools, "from_map", lambda: S.Observation(now=time.time())):
            self.door.open()
            self.door.channel.desk.live.tick()
            ocr.assert_not_called()
            for _ in range(3):
                self.assertIn("画面停在背包", ask())
            picture[0] = picture[0].copy()                                   # 换了一张，可才过了一会儿
            self.assertIn("画面停在背包", ask())
            self.assertEqual(1, ocr.call_count)
            with patch.object(ai_door, "PAGE_S", -1.):
                ask()                                                        # 隔久了又换过画面的，重新认
                self.assertEqual(2, ocr.call_count)
                self.control.errand = Errand("home_read", "看一遍家园", said="打开家园中枢")
                picture[0] = picture[0].copy()
                self.assertNotIn("背包", ask())
                self.assertEqual(2, ocr.call_count)
            self.control.errand, picture[0] = None, None                      # 定位没开，手里没有画面
            self.assertIn("认不出现在是哪一屏", ask())

    def test_other_trips_tell_their_own_story(self):
        """捡蛋、打群落、去某个地方：说到哪了、问什么、怎么结束的都听任务自己的，不叫「跑图」，也没有第几段。"""
        def show(phase="run", ending="", say="界面上那句"):
            facts = SimpleNamespace(phase=phase, maps=("xysg",), seg=None, total=None, pct=None, left=None, ending=ending, ending_text="")
            self.window._kibo_state = SimpleNamespace(facts=facts, view=SimpleNamespace(say=say))
            job = self.door.job()
            return job.name, job.detail, job.state, job.result, job.ask, job.more
        self.route.config[actions.SOURCE], self.route.info = actions.EGGS, {}
        self.assertEqual(("捡蛋", "正在打开游戏", "running", None, "", ""), show("boot"))
        self.route.info["进度"] = "新芽山谷 补 第 3/14 个蛋"
        self.assertEqual(("捡蛋", "补 第 3/14 个蛋", "running", None, "", "在新芽山谷"), show())
        self.route.config[actions.SOURCE] = "整图全覆盖"                          # 设置是借的，飞完就还回去了
        self.route.info["跑图状态"] = "捡蛋结束：新芽山谷，用时 20 分钟，捡到 14 个。"
        self.assertEqual(("捡蛋", "", "done", "捡蛋结束：新芽山谷，用时 20 分钟，捡到 14 个。", "", ""), show("idle", "done"))

        self.route.config[actions.SOURCE], self.route.info = actions.CHESTS, {"进度": "新芽山谷 第 3/20 处宝箱"}
        self.assertEqual(("捡宝箱", "第 3/20 处宝箱", "running", None, "", "在新芽山谷"), show())

        with patch.object(actions._run, "started_at", 5.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {"进度": "第 2/8 处「水灵仔」，已经打了 14 只，刷了 23 分钟。到现在出过一只的机会大约 3%"}
            loop, _, Question = self.loop()
            self.assertEqual(("打群落", "第 2/8 处「水灵仔」", "running", None, "", "已经打了 14 只，刷了 23 分钟。到现在出过一只的机会大约 3%"), show())
            loop.question = Question("there", "它还在不在？", ("还在", "不见了"))
            self.assertEqual(("打群落", "", "asking", None, "能回的是「还在」「不见了」。它问：它还在不在？", ""), show())
            loop.run = {"special": {"kind": "闪光"}}                            # 只说「它」的问题，前面补一句「它」是什么
            self.assertIn("它问：出了一只闪光奇波，已经停手。它还在不在？", show()[4])
            loop.run = {"special": {"kind": "闪光", "old": True}}                # 今天开刷之前就标过的，不是刷出来的
            self.assertIn("它问：碰到今天早先标过的那只闪光奇波，已经停手。它还在不在？", show()[4])
            loop.question = Question("yours", "有一只闪光奇波，它在「水灵仔」旁边。处理完告诉我：", ("抓到了", "没抓到"))
            self.assertNotIn("已经停手", show()[4])
            loop.question, loop.phase, loop.message = None, "done", "时间到了。这次刷了 60 分钟，打了 90 只。"
            self.route.hunt = None                                               # 流程结束了，任务不留它
            self.assertEqual(("done", "时间到了。这次刷了 60 分钟，打了 90 只。"), show("idle", "help:other")[2:4])
            loop.trouble = "ValueError: 甲"
            self.assertEqual("failed", show("idle", "help:other")[2])
        with patch.object(actions._run, "started_at", 6.):                       # 新的一趟：没开始打就停了，不能拿上一趟的话来说
            show("boot")
            self.route.info = {}
            self.assertEqual(("failed", "本机没有群落资料"), show("idle", "help:other", "本机没有群落资料")[2:4])

        with patch.object(actions._run, "started_at", 7.):
            self.route.config[actions.SOURCE], self.route.info, self.route.went = actions.GOTO, {"进度": "去唤雷遗迹传送点，再试一次"}, None
            self.assertEqual(("去某个地方", "唤雷遗迹传送点", "paused", None, "", "再试一次"), show("pause"))
            self.route.went = True, "跑完了：到了唤雷遗迹传送点（新芽山谷），停在那里。"
            self.assertEqual(("done", "到了唤雷遗迹传送点（新芽山谷），停在那里。"), show("idle", "done")[2:4])       # 前面还要写「上次结果：」，不要两层冒号
            self.route.went = False, "没跑完（那里飞不进去）：没到唤雷遗迹传送点（新芽山谷）。"
            self.assertEqual(("failed", self.route.went[1]), show("idle", "help:other")[2:4])

    def test_borrowed_settings_go_back_before_the_trip_is_written_off(self):
        """任务一停，借的「路线来源」马上还回去；界面还要一两拍才说这一趟完了。落在中间的那一眼，不能把它改说成「跑图没做成」。"""
        with patch.object(actions._run, "started_at", 8.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
            loop, _, _ = self.loop()
            self.facts()
            self.door.job()
            loop.phase, loop.message = "done", "到了你设的时长。这次刷了 60 分钟。"
            self.route.config[actions.SOURCE], self.route.hunt = "整图全覆盖", None
            for _ in range(3):
                self.assertEqual("打群落", self.door.job().name)
            self.facts("idle", "help:other")
            self.assertEqual(("打群落", "done", loop.message), (self.door.job().name, self.door.job().state, self.door.job().result))
        with patch.object(actions._run, "started_at", 9.):                       # 倒数那几秒设置还没借到，借到了要跟着改
            self.facts("count")
            self.assertEqual("跑图", self.door.job().name)
            self.route.config[actions.SOURCE] = actions.EGGS
            self.facts("boot")
            self.assertEqual("捡蛋", self.door.job().name)

    def test_the_level_a_hunt_reads_or_changes_is_written_down_too(self):
        """打群落自己读档、调低，不走作业那条路。不替它记一笔，换等级那个工具的说明还写着旧的那一档。"""
        from src.kibo.channel import work
        with patch.object(actions._run, "started_at", 60.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
            work.note_tier("新芽山谷", 3, (1, 2, 3))
            loop, _, _ = self.loop(tier=None)
            self.facts()
            self.door.job()
            self.assertEqual(3, work.saved_tiers()["新芽山谷"]["level"])
            for loop.tier in (3, 1):
                self.door.job()
                self.assertEqual((loop.tier, [1, 2, 3]), (work.saved_tiers()["新芽山谷"]["level"], work.saved_tiers()["新芽山谷"]["can"]))
            work.note_tier("新芽山谷", 2)                                        # 打完以后他自己又换过：旧的那一趟不能再盖回去
            self.route.hunt = None
            self.facts("idle", "done")
            self.door.job()
            self.assertEqual(2, work.saved_tiers()["新芽山谷"]["level"])
        with patch.object(actions._run, "started_at", 61.):                      # 单子上写了不动等级的，流程拿第 1 档充数，没人真看过
            loop, _, _ = self.loop(tier=1, rules=SimpleNamespace(tiers=False))
            self.facts()
            self.door.job()
            self.assertEqual(2, work.saved_tiers()["新芽山谷"]["level"])

    def test_a_new_trip_never_tells_what_the_last_one_did(self):
        with patch.object(actions._run, "started_at", 20.):
            self.route.config[actions.SOURCE], self.route.info, self.route.went = actions.GOTO, {}, (True, "跑完了：到了甲地。")
            self.facts()
            self.door.job()
            self.facts("idle", "done")
            self.assertEqual("到了甲地。", self.door.job().result)
        with patch.object(actions._run, "started_at", 21.):                      # 门关着的时候用户自己跑了一趟：说的是那一趟，不是甲地
            self.facts("idle", "done", "跑完了，没有新的")
            self.assertEqual(("跑图", "跑完了，没有新的"), (self.door.job().name, self.door.job().result))

        def start(goal, window):
            actions._run.started_at = 22.
            return ""
        ui = self.facts("idle", "done")
        with patch.object(actions._run, "started_at", 21.), patch.object(actions, "go_to", start), patch.object(self.door, "_goal", return_value=SimpleNamespace(
                region="xysg", name="乙地", note="")):
            self.assertTrue(self.away(lambda: self.door.go_to("乙地"))["ok"])
            ui.tick.assert_called_with()                                         # 界面自己要过一会儿才看一次，紧接着问的那一句会答成上一趟
            self.route.went = None                                               # actions._start 清掉的
            self.facts("idle", "help:popup", "停下来了，要你帮个忙：游戏像是还在放剧情", ending_text="游戏像是还在放剧情。请看完这段剧情，再点继续。")
            self.assertIn("要你帮个忙：游戏像是还在放剧情。请看完这段剧情，再重新开始。", said := self.door.job().result, "首页那句已经写着停在哪了")
            self.assertEqual(1, said.count("还在放剧情"))
            from src.kibo.game_launcher import WAITS
            late = WAITS["小地图认不出"][1]                                       # 这一句里有「大世界」，首页写的是换过词的
            self.facts("idle", "help:lost", f"停下来了，要你帮个忙：{late.partition('。')[0].replace('大世界', '能走动的画面')}", ending_text=late)
            self.assertEqual(1, self.door.job().result.count("一直认不出来"))
            self.facts("idle", "help:other", "停下来了，要你帮个忙：出了点没见过的事", reason="等待期间游戏窗口已变化")
            self.assertIn("缘故是：等待期间游戏窗口已变化。", self.door.job().result, "首页写着缘故，AI 也要说得出")
            self.facts("idle", "help:desk", "停下来了", ending_text="后台桌面断开了。")
            self.assertEqual(("去某个地方", "failed"), self.door.job()[0:3:2])
            self.assertIn("后台桌面断开了", self.door.job().result)

    def test_why_it_could_not_start_reaches_the_ai(self):
        with patch.object(actions._run, "started_at", 30.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
            self.facts()
            self.door.job()
            self.facts("idle", "help:other", ending_text="没有可以刷的群落（等级过高 3 处）。")
            self.assertIn("等级过高 3 处", self.door.job().result)
            self.route.info["跑图状态"] = "没打成：没有可以刷的群落（等级过高 3 处）。"
            self.assertEqual(self.route.info["跑图状态"], self.door.job().result)
            loop, _, _ = self.loop(message="", phase="done")                     # 流程建好了，一步没走就回来的
            self.facts()
            self.door.job()
            self.facts("idle", "help:other")
            self.assertEqual(self.route.info["跑图状态"], self.door.job().result)

    def test_a_hunt_that_stopped_by_itself_says_what_it_waits_for(self):
        """血量低、有个窗口不敢点：它自己停下来等人。只写「已暂停」的话，AI 会替用户按继续，没补血就接着打。"""
        with patch.object(actions._run, "started_at", 40.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {"进度": "第 2/8 处「水灵仔」，已经打了 14 只"}
            loop, _, _ = self.loop(phase="paused", message="血量低于 30%，先停下。补好血再点继续", held=True, waiting=True)
            self.facts("pause")
            job = self.door.job()
            self.assertEqual("asking", job.state)
            for part in ("能回的是「继续」「收尾结束」", "补好血"):
                self.assertIn(part, job.ask)
            loop.message = "已经暂停，点继续就接着来"                              # 是用户自己按的暂停，没有在等什么
            self.assertEqual(("paused", ""), self.door.job()[2::4][:2])
            loop.message = "你按了暂停。想接着刷就点继续"                          # 正打着的时候按的，是打架的那只手先看到的
            self.assertEqual(("paused", ""), self.door.job()[2::4][:2])
            self.facts("stopping")
            loop.phase, loop.waiting = "clean", False
            self.assertEqual(("正在停下", "running"), self.door.job()[1:3])

    def test_taking_back_the_yes_stops_what_the_ai_started(self):
        """「我同意过的事」那一页写着：收回以后，正在跑的会停下。打群落要先把等级调回去，叫它收尾；别的直接停。"""
        from src.kibo import consent
        given = {("act_ai", "打群落"), ("act_ai", "捡蛋")}
        with patch.object(consent, "given", lambda *item: item in given), patch.object(actions, "stop_all", return_value=[1]) as stop:
            for source, title in ((actions.HUNT, "打群落"), (actions.EGGS, "捡蛋")):
                for mine in (False, True):
                    given |= {("act_ai", title)}
                    self.route.config[actions.SOURCE], self.route.info = source, {}
                    _, said, _ = self.loop()
                    self.route.hunt = self.route.hunt if source == actions.HUNT else None
                    self.facts()
                    with patch.object(actions._run, "started_at", 50.):
                        self.door._led = 50. if mine else 1.                     # 用户自己开的那一趟不归这一条管
                        self.away(self.door.look)
                        given.discard(("act_ai", title))
                        for _ in range(3):
                            self.away(self.door.look)
                            self.app.processEvents()                             # 停是排到界面线程里做的，不等它
                    with self.subTest(title, mine=mine):
                        self.assertEqual(mine and source == actions.HUNT, bool(said))
                        self.assertEqual(int(mine and source == actions.EGGS), stop.call_count)
            self.assertEqual(1, len(said) + stop.call_count)

    def test_taking_back_the_yes_while_it_waits_for_an_answer(self):
        """收回同意以后没有人能替他回话了：它收尾时再问一句，就会一直挂着。替他选不动等级的那一项，最后那句话会说清楚停在第几档。"""
        from src.kibo import consent
        from src.kibo.hunt_loop import Question
        question = Question("keep", "会不会消失没人试过。", ("先不调，我自己处理", "调回去"))
        with patch.object(consent, "given", return_value=False), patch.object(actions, "stop_all", return_value=[1]) as stop, patch.object(actions._run, "started_at", 51.):
            self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
            _, said, _ = self.loop()
            self.route.paused = True                                             # 他刚按了暂停：叫了收尾还要解开，不然一步都不走
            self.facts()
            self.door._led = 51.
            with patch.object(actions, "resume_run", return_value="") as resume:
                self.away(self.door.look)
                self.app.processEvents()
                self.assertEqual((1, 1), (len(said), resume.call_count))
            for held in (dict(phase="ask", question=question), dict(phase="clean", waiting=True)):      # 后一种：收尾途中他自己按了暂停，再叫就是马上放手
                loop, said, _ = self.loop(held=True, **held)
                self.facts()
                self.door._led = 51.
                self.away(self.door.look)
                self.assertEqual([("keep", "先不调，我自己处理")] if loop.question else [], said)
            stop.assert_not_called()

    def test_a_run_started_from_the_task_list_is_not_the_last_trip(self):
        """进阶里「任务列表」的开始按钮不经过 actions，不记是什么时候开始的：用户自己跑的不能说成上一趟，更不能当成 AI 开的停掉。"""
        from src.kibo import consent
        with patch.object(actions._run, "started_at", 70.), patch.object(actions, "stop_all", return_value=[1]) as stop, patch.object(consent, "given", return_value=False):
            self.route.config[actions.SOURCE], self.route.info = actions.EGGS, {}
            self.facts()
            self.door.job()
            self.door._led = 70.
            self.assertTrue(self.door.led())
            self.route.config[actions.SOURCE] = "整图全覆盖"
            self.facts("idle", "done")
            self.assertEqual("捡蛋", self.door.job().name)
            self.facts()                                                         # 又飞起来了，可是没人按过那几个开始
            self.assertEqual("跑图", self.door.job().name)
            self.assertFalse(self.door.led())
            self.away(self.door.look)
            self.app.processEvents()
            stop.assert_not_called()

    def test_a_trip_started_before_the_landing_was_noticed_is_still_its_own(self):
        """上一趟刚落地，门还没看到，AI 又开了一趟：开的那几十毫秒里「在做什么」还写着没在做。这时看一眼，不能把新的一趟当成用户自己另开的。"""
        self.route.config[actions.SOURCE], self.route.info = actions.EGGS, {}
        with patch.object(actions._run, "started_at", 90.):
            self.facts()
            self.door.job()                                                      # 甲在飞
        with patch.object(actions._run, "started_at", 91.):                      # 乙的时间已经记下，界面还写着没在做
            self.door._led = 91.
            self.facts("idle", "done")
            self.door.job()
            self.facts("boot")
            self.door.job()
            self.assertTrue(self.door.led())
            self.facts("idle", "done")
            self.door.job()
            self.facts()                                                         # 乙也落了地，这回又飞起来，才是用户自己另开的
            self.door.job()
            self.assertFalse(self.door.led())

    def test_asked_right_after_a_stop(self):
        """「停，带我去唤雷遗迹」：叫停以后任务还要一两秒才退干净。不能回「它在跑图，要等它做完，不想等就用 stop」，再叫 stop 又说本来就没有在做。"""
        busy = patch.object(actions, "fetch_eggs", return_value="busy")
        for source, name in (("整图全覆盖", "跑图"), (actions.HUNT, "打群落")):
            self.route.config[actions.SOURCE], self.route.info = source, {}
            with patch.object(actions._run, "started_at", 95. + len(name)), busy, patch.object(self.door, "_nests", return_value=2):
                self.facts("stopping", seg=3, total=7)
                self.assertEqual((name, "正在停下"), self.door.job()[:2])
                said = self.away(lambda: self.door.pick_egg("新芽山谷"))["summary"]
                self.assertRegex(said, "刚叫停.*过几秒.*再调一次")
                self.assertNotIn("stop", said)
        self.window._kibo_state = None
        self.control.errand, self.control.offer_errand = Errand("home_read", "看一遍家园", said="打开家园中枢", halt=True), lambda name, **options: "busy"
        self.assertRegex(self.away(lambda: self.door.look_over("世界等级"))["summary"], "刚叫停.*再调一次")
        ui = self.facts("idle", "stopped")
        with patch.object(actions, "stop_all", return_value=[1]):
            self.away(self.door.stop)
        ui.tick.assert_called_once_with()                                        # 叫停以后马上让界面看一眼，不等它自己那半秒
        # 今天打完的那一趟还留在「在做什么」里，这时占着的是别的任务：不能教他去收一趟早就打完的
        with patch.object(self.door, "job", return_value=SimpleNamespace(name="打群落", state="done", detail="")):
            self.assertNotIn("收尾结束", self.away(lambda: self.door.look_over("家园"))["summary"])

    def test_the_last_trip_is_written_off_before_the_next_one_begins(self):
        """叫停以后任务刚退、界面那半秒还没看到，AI 又开了一趟：不先让界面看一眼，两趟会被当成一趟，一路写着「正在停下」。"""
        seen, ui = [], self.facts("idle", "stopped")
        ui.tick.side_effect = lambda: seen.append("看一眼")
        with patch.object(actions, "fly_map", side_effect=lambda *args, **more: seen.append("开始") or ""):
            self.assertTrue(self.away(lambda: self.door.follow_route("新芽山谷"))["ok"])
        self.assertEqual(["看一眼", "开始", "看一眼"], seen)

    def test_stopped_in_a_story_before_it_took_off(self):
        """这一趟已经结束了，没有「继续」可点。三种趟和跑图说的一样：首页那句，加上停下来时的原话。"""
        from src.kibo.game_launcher import WAITS
        late = WAITS["正在放剧情"][1]
        for i, source in enumerate(("整图全覆盖", actions.EGGS, actions.HUNT, actions.GOTO)):
            self.route.config[actions.SOURCE], self.route.info, self.route.went, self.route.hunt = source, {}, None, None
            with patch.object(actions._run, "started_at", 100. + i):
                self.facts("boot")
                self.door.job()
                self.facts("idle", "help:popup", "停下来了，要你帮个忙：游戏里有个窗口要你点", ending_text=late)
                self.assertEqual("停下来了，要你帮个忙：游戏里有个窗口要你点。" + late.replace("再点继续", "再重新开始"), self.door.job().result, source)
        self.route.config[actions.SOURCE], self.route.info = actions.EGGS, {"跑图状态": f"没捡完（{late}）：新芽山谷，捡到 2 个。"}
        with patch.object(actions._run, "started_at", 110.):
            self.facts()
            self.door.job()
            self.facts("idle", "help:popup")
            self.assertNotIn("再点继续", self.door.job().result)

    def test_a_hunt_that_had_to_let_go_did_not_succeed(self):
        """掉线、要登录、软件自己停下的：流程也走到了头，可是没打成，等级多半也没调回去。"""
        for ending, state in (("help:lost", "failed"), ("help:popup", "failed"), ("taken", "failed"), ("stopped", "failed"), ("help:other", "done"), ("done", "done"), ("found", "done")):
            with patch.object(actions._run, "started_at", self.door._trip[0] + 1. if self.door._trip else 80.):
                self.route.config[actions.SOURCE], self.route.info = actions.HUNT, {}
                loop, _, _ = self.loop()
                self.facts()
                self.door.job()
                loop.phase, loop.message = "done", "掉线了。这次刷了 20 分钟。"
                self.facts("idle", ending)
                self.assertEqual(state, self.door.job().state, ending)
        with patch.object(actions._run, "started_at", self.door._trip[0] + 1.):      # 打到一半取消了风险勾：归不到哪一类，光看结尾和正常打完的一样
            loop, _, _ = self.loop(_gone="你取消了「我已了解键鼠模拟的封号风险」")
            self.facts()
            self.door.job()
            loop.phase, loop.message = "done", "你取消了「我已了解键鼠模拟的封号风险」。档位没调回去。"
            self.facts("idle", "help:other")
            self.assertEqual("failed", self.door.job().state)

    def test_the_channel_hears_about_the_job(self):
        """位置来自大地图，在做什么来自任务；两样都没有就是没在看。"""
        from src.kibo.channel import tools
        from src.kibo.channel.state import Observation
        with patch.object(tools, "from_map", return_value=None):
            self.assertIsNone(self.door.look())
            self.control.errand = Errand("home_read", "看一遍家园", said="打开家园中枢")
            self.assertEqual(("看一遍家园", True), (self.door.look().job.name, self.door.look().away))
        with patch.object(tools, "from_map", return_value=Observation(now=1., region="xysg", page="world")):
            seen = self.door.look()
            self.assertEqual(("xysg", "看一遍家园", False), (seen.region, seen.job.name, seen.away))
        # 定位一直开着，可是作业在翻页面：认不出人在哪是应该的，不能报「定位丢了」。跑图时丢了定位就要报
        with patch.object(tools, "from_map", return_value=Observation(now=1.)):
            self.assertTrue(self.door.look().away)
            self.control.errand.report = Report(True, "家园看完了。")
            self.assertFalse(self.door.look().away)
            facts = SimpleNamespace(phase="run", maps=("xysg",), seg=3, total=7, pct=40, left=9, ending="", ending_text="")
            self.window._kibo_state = SimpleNamespace(facts=facts, view=SimpleNamespace(say="正在跑"))
            self.assertEqual(("跑图", False), (self.door.look().job.name, self.door.look().away))

    def test_refusals_are_told_in_words(self):
        for why, word in (("risk", "没有勾选"), ("busy", "没有开始")):
            with self.subTest(why), patch.object(actions, "fly_map", return_value=why):
                got = self.away(lambda: self.door.follow_route("新芽山谷"))
                self.assertFalse(got["ok"])
                self.assertIn(word, got["summary"])
        self.assertFalse(self.door.follow_route("月球")["ok"])

    def test_busy_says_with_what_and_that_this_one_has_not_begun(self):
        """原来只回「已经在跑了」：说「去唤雷遗迹」时正在跑图，AI 会转告成已经在去的路上了。"""
        self.facts("run", seg=3, total=7)
        for name, order in (("fly_map", lambda: self.door.follow_route("新芽山谷")), ("fetch_eggs", lambda: self.door.pick_egg("新芽山谷"))):
            with patch.object(actions, name, return_value="busy"), patch.object(self.door, "_nests", return_value=2):
                got = self.away(order)
                self.assertEqual((False, "busy"), (got["ok"], got["data"]["status"]))
                for part in ("这件事没有开始", "正在跑图", "stop"):
                    self.assertIn(part, got["summary"])
        self.control.offer_errand = lambda name, **options: "busy"
        self.assertIn("正在跑图", self.away(lambda: self.door.look_over("家园"))["summary"])
        with patch.object(self.door, "job", return_value=SimpleNamespace(name="打群落", state="asking", detail="")):
            self.assertRegex(self.away(lambda: self.door.look_over("家园"))["summary"], "正在打群落.*收尾结束")      # 直接停的话等级留在低档
        self.window._kibo_state = None                                           # 说不出在做什么的（别的程序占着、正在收尾），也要说没开始
        self.assertIn("这件事没有开始", self.away(lambda: self.door.look_over("家园"))["summary"])

    def test_how_long_a_run_takes_and_which_part_it_starts_from(self):
        for args, words in ((("新芽山谷",), "开始跑「新芽山谷」了，大约半小时"), (("两图都跑",), "大约一小时"), (("弗利斯城邦", 4), "从第 4 段接着跑「弗利斯城邦」了")):
            got, given = self.going(lambda: self.door.follow_route(*args), fly_map="")
            self.assertIn(words, got["summary"])
            self.assertEqual((args[0], (*args, 1)[1], {}), given[0])
        got, given = self.going(lambda: self.door.follow_route("两图都跑", 3), fly_map="")
        self.assertEqual((False, []), (got["ok"], given), "段号只管第一张图：会把跑完的那张从头再飞一遍")
        self.assertIn("停下的那张", got["summary"])

    def test_taking_back_the_ai_consent_is_enough(self):
        """跑图的勾和「让 AI 操作」的勾是两件事：用户收回后一个，AI 就不能再开跑，他自己照样能跑。"""
        self.control.config[RISK] = False
        with patch.object(actions, "fly_map", return_value="") as fly:
            got = self.away(lambda: self.door.follow_route("新芽山谷"))
        self.assertFalse(got["ok"])
        self.assertIn("没有勾选", got["summary"])
        fly.assert_not_called()
        self.assertFalse(self.door.now().consent)

    def test_busy_window_does_not_hang_the_request(self):
        with patch("src.ui.ai_door.WAIT_S", .05), self.assertRaises(TimeoutError):
            self.door._here(lambda: None)

    def test_what_the_guard_sees(self):
        state = SimpleNamespace(fix=True, mounted=True)
        with patch("src.kibo.map_service.MapService.running", return_value=SimpleNamespace(state=lambda: state)), \
                patch("ok.og.device_manager", SimpleNamespace(uses_child_session=lambda: True), create=True):
            now = self.door.now()
            self.assertEqual((True, False), (now.consent, now.playing))
            self.assertIsNotNone(now.look)
            state.fix = False
            self.assertIsNone(self.door.now().look)                        # 认不出位置，就不知道停在哪一屏
        with patch("src.kibo.map_service.MapService.running", return_value=None), \
                patch("ok.og.device_manager", SimpleNamespace(uses_child_session=lambda: False), create=True):
            self.assertTrue(self.door.now().playing)                       # 游戏在用户自己的桌面上，当他正在玩


if __name__ == "__main__":
    unittest.main()
