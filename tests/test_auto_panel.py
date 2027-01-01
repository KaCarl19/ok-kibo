"""自动跑图页：每个控件写哪些旧键、写什么值，逐个核对，再和真的任务对一遍；跑着的时候改的不动正在跑的那趟；改回默认能撤销；
不起作用时写为什么；重新校准点之前写清会怎样，没勾风险不能点，做完一定把测试开关关掉。"""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QApplication
from tests.test_set_panel import EveryPanel as SettingPanels, Panels, only_in_the_sandbox, texts_in

load_tests = env.own_process(__name__)
RISK, TURN_ONLY, TURN = "我已了解键鼠模拟的封号风险", "仅校准转向", "转向灵敏度(像素/度)"
SOURCE, FILE, LAPS, RECORDING, MINUTES = "路线来源", "路线文件", "循环次数", "录制文件", "规划最长(分钟)"
FOLLOW, LIFT, LOW, CRUISE = "贴地 30 米（试验）", "地形提前爬升", "贴地离地高度(米)", "巡航离地高度(米)"
FILL, MOUNT, MONTH, FRAMES = "跑完后补飞(分钟)", "使用坐骑格", "自动关掉每日月卡和奖励画面", "跑图录像(供分析)"
RIDE, HOLD, HOP, WALK = "骑乘方式", "长按空格", "连续跳跃", "不骑乘"
BOOT, GO_KEY, SWAP_KEYS = "自动启动并进入大世界", "前进键", "切人键"
AVOID = ("启用避障", "画面预判撞墙", "地势提示(试验)", "智能三维落点校验", "智能三维脱困选路", "贴地时绕开山体")
FULL, MINE, REPLAY, AUTO = "整图全覆盖", "路线文件", "回放我的录制", "自动规划未扫奇波"


class AutoPanels(Panels):
    """配置是框架真的 Config，默认值、允许的值从真的跑图任务上取。"""

    def setUp(self):
        super().setUp()
        from ok.util.config import Config
        from src.kibo import tested
        from src.tasks.KiboRouteTask import KiboRouteTask
        from src.ui import actions
        from src.ui.panels import p_auto
        self.a, self.actions = p_auto, actions
        self.real = KiboRouteTask(Mock(), Mock())
        self.task.default_config = dict(self.real.default_config)
        self.task.config = Config("KiboRouteTask", dict(self.real.default_config))
        self.window._kibo_state = env.NS(facts=env.NS(ending="", ending_text="", where=""), timer=QTimer(self.window), dismiss=Mock())
        from ok import og
        og.main_window = self.window
        self.addCleanup(lambda: setattr(og, "main_window", None))
        self.enterContext(patch.object(actions, "before_start", []))
        self.enterContext(patch.object(actions, "run_index", lambda: self.index))
        self.index = env.NS(last=lambda: None, recent=lambda _count: (), folder_since=lambda _at: "", root=Path("user_data/runs"))
        self.data = Path("user_data")
        only_in_the_sandbox()
        for name in ("routes", "recorded_routes", "runs"):
            shutil.rmtree(self.data / name, ignore_errors=True)
            (self.data / name).mkdir(parents=True)
        (self.data / "patrol.json").unlink(missing_ok=True)
        self.enterContext(patch.object(p_auto, "terrain_missing", lambda: ()))
        p_auto._plan = p_auto._watch = None
        tested.notes().check("")                       # 游戏里的三样自己对过了

    def tick(self):
        """外壳的那一个定时器走一拍。"""
        self.window._kibo_state.timer.timeout.emit()
        env.pump()

    def config(self, *keys):
        return tuple(self.task.config[key] for key in keys)

    def after_restart(self):
        """关掉软件再打开：框架照默认值的类型核对，类型不对的会被换回默认。"""
        from ok.util.config import Config
        again = Config("KiboRouteTask", dict(self.real.default_config))
        self.assertEqual(dict(self.task.config), dict(again))
        return again

    def allowed(self, key, value):
        """这个值真的任务认不认：类型和默认一样，有下拉表的要在表里。"""
        self.assertIn(key, self.real.default_config)
        self.assertIs(type(self.real.default_config[key]), type(value), key)
        kind = self.real.config_type.get(key)
        if isinstance(kind, dict) and kind.get("type") == "drop_down":
            self.assertIn(value, kind["options"])

    def running(self):
        self.task.enabled = True
        self.beat()

    def draw(self, name="湖边一圈"):
        """路线库里存一条画好的线。"""
        from src.kibo.patrol import Library
        Library(self.data / "patrol.json").save_route(name, env.NS(region="xysg", points=[(100., 100.), (200., 150.), (300., 100.)]))

    def record(self, stem="录制_新芽山谷_20261222_1200", name="绕湖一圈"):
        folder = self.data / "recorded_routes"
        (folder / f"{stem}.json").write_text(json.dumps({"name": name, "region": "xysg", "source": "drawn", "waypoints": []}), "utf-8")
        (folder / f"{stem}.track.json").write_text("{}", "utf-8")
        return folder / f"{stem}.json"

    def slide(self, slider, value):
        slider.setSliderDown(True)
        slider.setValue(value)
        slider.setSliderDown(False)
        slider.sliderReleased.emit()
        env.pump()

    def tap(self, box, key, text):
        box.clicked.emit()
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(box, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier, text))
        env.pump()


class RouteTests(AutoPanels):
    def test_which_route(self):
        self.draw()
        recording = self.record()
        body = self.show("routeset")
        self.assertTrue(body.route[FULL].isChecked(), "默认就是默认路线")
        for source in (MINE, REPLAY, AUTO, FULL):
            with self.subTest(source):
                body.route[source].clicked.emit()
                env.pump()
                self.assertEqual(source, self.config(SOURCE)[0])
                self.allowed(SOURCE, source)
        body.route[MINE].clicked.emit()
        self.pick(body.mine, "湖边一圈")
        path = Path(self.config(FILE)[0])
        self.assertTrue(path.is_file(), "列名字，不让人找文件；选了就写好能跑的那份")
        from src.kibo.route import Route
        self.assertEqual("湖边一圈", Route.load(path).name)
        self.assertGreaterEqual(body.mine.width(), 150, "太窄了看不出是哪条")
        self.allowed(FILE, str(path))
        body.laps.valueChanged.emit(3)
        self.assertEqual(3, self.config(LAPS)[0])
        self.allowed(LAPS, 3)
        body.route[REPLAY].clicked.emit()
        self.pick(body.recorded, "绕湖一圈")
        self.assertEqual(recording.resolve(), Path(self.config(RECORDING)[0]).resolve())
        body.route[AUTO].clicked.emit()
        body.minutes.valueChanged.emit(25)
        self.assertEqual(25, self.config(MINUTES)[0])
        self.allowed(MINUTES, 25)
        self.after_restart()

    def test_first_route_is_filled_in(self):
        """选了「我画的」就先用第一条，不能让人开跑以后才看到「没有选择路线文件」。"""
        self.draw("甲")
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        env.pump()
        self.assertTrue(self.config(FILE)[0].endswith(".json"))
        self.assertEqual("甲", body.mine.currentText())

    def test_nothing_drawn_yet_leads_to_where_you_draw(self):
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        env.pump()
        self.assertEqual(FULL, self.config(SOURCE)[0], "没有可跑的就先不换，不然点开始只会报错")
        self.assertTrue(body.route[MINE].isChecked())
        self.assertIn("这里没有能选的。去「地图」点「画路线」，画好点「飞这条」。", texts_in(body))
        body.go_draw.clicked.emit()
        self.assertEqual([("see_page", "map")], [(call.args[0].do, call.args[0].arg) for call in self.shell.do.call_args_list])

    def test_line_changed_after_it_was_picked(self):
        """选好以后又去「我的路线」里改了那条线：开跑前照新画的重写，不然飞的还是老样子。"""
        from src.kibo.patrol import Library
        from src.kibo.route import Route
        self.draw("湖边一圈")
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        library = Library(self.data / "patrol.json")
        key, = library.routes
        library.save_route("湖边一圈", env.NS(region="xysg", points=[(500., 500.), (600., 600.)]), key)
        for each in self.actions.before_start:
            each()
        self.assertEqual([(500., 500.), (600., 600.)], [(point.x, point.y) for point in Route.load(self.config(FILE)[0]).waypoints])

    def test_line_deleted_after_it_was_picked(self):
        """画的线删掉了，跑的那份还在：写它的名字，不能露出一长串编号。"""
        from src.kibo.patrol import Library
        self.draw("湖边一圈")
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        library = Library(self.data / "patrol.json")
        library.delete_route(*library.routes)
        body = self.show("routeset")
        self.assertEqual("湖边一圈", body.mine.currentText())
        self.assertEqual("我画的「湖边一圈」，跑 1 遍", self.a.changed()[0].now)
        for each in self.actions.before_start:
            each()
        self.assertTrue(Path(self.config(FILE)[0]).is_file())

    def test_line_whose_file_is_gone_says_so(self):
        self.task.config[SOURCE] = MINE
        self.task.config[FILE] = "C:/别处/老路线.json"
        body = self.show("routeset")
        self.assertIn("这条线的文件找不到了，换一条。", texts_in(body))

    def test_file_picked_long_ago_is_still_named(self):
        self.task.config[SOURCE] = MINE
        self.task.config[FILE] = "C:/别处/老路线.json"
        body = self.show("routeset")
        self.assertEqual("老路线", body.mine.currentText())
        self.assertEqual("C:/别处/老路线.json", self.config(FILE)[0], "只是看一眼，不能改掉")

    def test_recorded_only_when_there_is_one(self):
        body = self.show("routeset")
        self.assertFalse(body.route[REPLAY].isVisible(), "没有录过，也还没有录的入口，不放一条死路")
        self.record()
        body = self.show("routeset")
        self.assertTrue(body.route[REPLAY].isVisible())

    def test_recording_deleted_while_looking(self):
        """翻到这一页以后，录的才被删光：点了还是原来那条路线，不能停在一个已经没有的选项上。"""
        recording = self.record()
        body = self.show("routeset")
        recording.unlink()
        body.route[REPLAY].clicked.emit()
        self.beat()
        self.assertEqual(FULL, self.config(SOURCE)[0])
        self.assertTrue(body.route[FULL].isChecked())
        self.assertFalse(body.route[REPLAY].isVisible())

    def test_trial_route_from_the_developer_page(self):
        self.task.config[SOURCE] = "自主网格"
        body = self.show("routeset")
        self.assertFalse(any(radio.isChecked() for radio in body.route.values()))
        self.assertIn("现在用的是开发者选项里的试验路线。在这里选一条就换掉它。", texts_in(body))
        self.assertEqual("自主网格", self.config(SOURCE)[0])

    def test_a_planned_route_says_it_only_covers_part(self):
        """排 60 分钟也去不全（离线量过），不写明的话，没去的地方看着像扫不到。"""
        body = self.show("routeset")
        body.route[AUTO].clicked.emit()
        env.pump()
        self.assertEqual(20, body.minutes.value())
        self.assertTrue(body.minutes_line.isVisible())
        self.assertIn("只飞今天还没看过的地方，一张图最多飞 20 分钟，来不及的下次再去。想整张图从头飞一遍，选「默认路线」。", texts_in(body))
        body.minutes.valueChanged.emit(45)
        env.pump()
        self.assertIn("只飞今天还没看过的地方，一张图最多飞 45 分钟，来不及的下次再去。想整张图从头飞一遍，选「默认路线」。", texts_in(body))
        body.route[FULL].clicked.emit()
        env.pump()
        self.assertFalse(body.minutes_line.isVisible())

    def test_a_planned_route_flies_once(self):
        """「跑几遍」是给画的线的：软件规划的飞的是没看过的，飞第二遍没有意义，不照它，也不摆出来。"""
        self.task.config[LAPS] = 3
        body = self.show("routeset")
        body.route[AUTO].clicked.emit()
        env.pump()
        self.assertFalse(body.laps_line.isVisible())
        self.assertEqual("让软件规划：只飞今天还没看过的，一张图最长 20 分钟", self.a.changed()[0].now)

    def test_mount(self):
        body = self.show("routeset")
        self.assertFalse(body.mount_line.isVisible(), "默认路线固定骑蝴蝶，改了没反应的不露出来")
        body.route[AUTO].clicked.emit()
        env.pump()
        self.assertFalse(body.mount_line.isVisible(), "软件规划的走跑整图那一套，也不替他换")
        self.draw()
        self.beat()
        body.route[MINE].clicked.emit()
        env.pump()
        self.assertTrue(body.mount_line.isVisible())
        options = self.real.config_type[MOUNT]["options"]
        self.assertEqual(options, [value for value, _name in self.a.MOUNTS])
        for i, value in enumerate(options):
            body.mount.activated.emit(i)
            self.assertEqual(value, self.config(MOUNT)[0])
            self.allowed(MOUNT, value)
        self.after_restart()


class RideTests(AutoPanels):
    """用户从 1.0 带过来的「不骑乘」，在新界面里看不到，也改不回来（1.1.1 以前）。"""
    FIX = "这种路线要骑着坐骑飞。点开始的时候，会自动改成「长按空格」。"

    def test_seen_and_changed_on_every_route(self):
        self.draw()
        self.task.config[RIDE] = WALK
        body = self.show("routeset")
        self.assertTrue(body.ride_line.isVisible())
        self.assertEqual(WALK, body.ride.currentText())
        self.assertIn(self.FIX, texts_in(body))
        self.pick(body.ride, HOLD)
        self.assertEqual(HOLD, self.config(RIDE)[0])
        self.assertNotIn(self.FIX, texts_in(body))
        body.route[MINE].clicked.emit()
        self.pick(body.ride, WALK)
        self.assertEqual(WALK, self.config(RIDE)[0])
        self.allowed(RIDE, WALK)
        self.assertNotIn(self.FIX, texts_in(body), "自己画的线，任务不替他改")
        self.assertIn("软件不叫坐骑，在地上走，不飞。", texts_in(body))
        self.after_restart()

    def test_double_jump_only_shows_for_those_who_have_it(self):
        body = self.show("routeset")
        self.assertEqual([HOLD, WALK], [body.ride.itemText(i) for i in range(body.ride.count())])
        self.task.config[RIDE] = HOP
        self.beat()
        self.assertEqual(HOP, body.ride.currentText())
        self.assertEqual(HOP, self.config(RIDE)[0], "只是看一眼，不能改掉")
        self.assertIn("「连续跳跃」升多高没有量过。点开始的时候，会自动改成「长按空格」。", texts_in(body))
        self.pick(body.ride, HOLD)
        self.assertEqual(HOLD, self.config(RIDE)[0])
        self.assertEqual([HOLD, WALK], [body.ride.itemText(i) for i in range(body.ride.count())])

    def test_agrees_with_the_task(self):
        """界面说会自动改的那几种路线，和任务真会改的是同一批。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        body = self.show("routeset")
        for source in (FULL, MINE, REPLAY, AUTO, "自主网格"):
            self.task.config.update({SOURCE: source, RIDE: WALK})
            self.beat()
            real = Mock(config=dict(self.task.config))
            with self.subTest(source):
                self.assertEqual(KiboRouteTask._ride_to_fly(real), self.FIX in texts_in(body))
                self.assertTrue(KiboRouteTask._ride_to_fly(Mock(config={**self.task.config, RIDE: HOP})), "「连续跳跃」哪种路线都改")

    def test_putting_everything_back_covers_it(self):
        self.task.config[RIDE] = WALK
        change, = self.a.changed()
        self.assertEqual((RIDE, WALK, HOLD), (change.name, change.now, change.old))
        self.a.plan().reset([change.control])
        self.assertEqual(HOLD, self.config(RIDE)[0])
        self.assertEqual((), self.a.changed())


class HeightTests(AutoPanels):
    HIGH = "不看地形，山多的地方会飞很高。选「贴着地面飞」就不会。"

    def setUp(self):
        from src.ui.panels import p_auto
        self.missing = p_auto.terrain_missing                  # 真的那个，下一行就换成假的了
        super().setUp()
        self.task.config[FOLLOW] = False            # 从「照录制的高度飞」改起

    def test_new_install_flies_low(self):
        """新装的默认贴着地面飞：实机验的都是这一种，要的地形资料随包带着（2026-12-23）。"""
        self.assertIs(True, self.real.default_config[FOLLOW])
        self.assertIs(True, self.real.default_config[LIFT])
        self.assertEqual(15., self.real.default_config[LOW])
        self.assertIs(True, self.real.default_config["传送先验重定位"])

    def test_low_and_recorded(self):
        body = self.show("routeset")
        self.assertTrue(body.recorded_height.isChecked())
        self.assertFalse(body.low.isVisible())
        body.low_height.clicked.emit()
        env.pump()
        self.assertEqual((True, True, 15.), self.config(FOLLOW, LIFT, LOW), "主人定的 15 米")
        self.assertTrue(body.low.isVisible())
        self.assertEqual("15 米", body.low_text.text())
        for metres in (5, 80, 14):
            self.slide(body.low, metres)
            self.assertEqual(float(metres), self.config(LOW)[0])
            self.allowed(LOW, float(metres))
        self.assertIn("低于 15 米容易擦到树和房子。", texts_in(body))
        self.assertEqual(50., self.config(CRUISE)[0], "贴地的滑块不能写到另一项去")
        self.slide(body.low, 15)
        self.assertNotIn("低于 15 米容易擦到树和房子。", texts_in(body))
        body.recorded_height.clicked.emit()
        self.assertIs(False, self.config(FOLLOW)[0])
        self.after_restart()

    def test_low_needs_early_climb(self):
        """以前关掉过「地形提前爬升」的，光开贴地不起作用，也不会提示。"""
        self.task.config[LIFT] = False
        body = self.show("routeset")
        body.low_height.clicked.emit()
        self.assertEqual((True, True), self.config(FOLLOW, LIFT))

    def test_a_planned_route_needs_the_ground(self):
        """没开贴着飞、没有地形数据的，排不了，飞的是默认路线整张图：选着它的时候当场写明，不能还说只飞没看过的。"""
        off = "没选「贴着地面飞」，或者没有地形数据，排不了。这样点开始，会照默认路线把整张图飞一遍。"
        self.task.config.update({FOLLOW: False, SOURCE: AUTO})
        body = self.show("routeset")
        self.assertIn(off, texts_in(body))
        self.assertEqual("照录制的高度飞", body.recorded_height.text())
        self.assertFalse(body.cruise.isVisible())
        self.task.config[FOLLOW] = True
        self.beat()
        self.assertNotIn(off, texts_in(body))
        with patch.object(self.a, "terrain_missing", lambda: ("新芽山谷", "弗利斯城邦")):
            self.beat()
            self.assertIn(off, texts_in(body))

    def test_drawn_routes_can_fly_low_too(self):
        """画的线也贴着地面飞，管用的是贴地那个滑块。以前这里只给大约的高度，关着贴地的人在这种路线上打不开（2026-12-24）。"""
        self.draw()
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        env.pump()
        self.assertTrue(body.recorded_height.isChecked())
        self.assertEqual("按大约的高度飞", body.recorded_height.text(), "没有录过高度，照录制的飞无从谈起")
        self.assertIn(self.HIGH, texts_in(body))
        body.low_height.clicked.emit()
        env.pump()
        self.assertEqual((True, True), self.config(FOLLOW, LIFT))
        self.assertTrue(body.low.isVisible())
        self.assertFalse(body.cruise.isVisible() or body.cruise_note.isVisible(), "这时候用不上，不露出来")
        self.assertNotIn(self.HIGH, texts_in(body))
        self.slide(body.low, 20)
        self.assertEqual((20., 50.), self.config(LOW, CRUISE))
        self.assertIn(("飞多高", "贴着地面飞，20 米"), [(one.name, one.now) for one in self.a.changed()])
        body.route[FULL].clicked.emit()
        env.pump()
        self.assertEqual("照录制的高度飞", body.recorded_height.text())

    def test_no_terrain_means_flying_high_on_these_routes(self):
        self.task.config.update({FOLLOW: True, SOURCE: MINE})
        with patch.object(self.a, "terrain_missing", lambda: ("新芽山谷", "弗利斯城邦")):
            body = self.show("routeset")
            self.assertIn("这台电脑没有地形数据，这种路线会飞得很高。换成「默认路线」会低一些。", texts_in(body))
            self.assertTrue(body.cruise.isVisible())
            self.assertFalse(body.low.isVisible())
        with patch.object(self.a, "terrain_missing", lambda: ("弗利斯城邦",)):
            self.beat()
            self.assertIn("弗利斯城邦没有地形数据，在那张图上会飞得很高。", texts_in(body))
            self.assertTrue(body.low.isVisible())

    def test_terrain_of_another_version_is_still_flown_low(self):
        """游戏更新过、数据还是上一版的：哪种路线都照样贴着飞，管用的还是贴地那个滑块，只是至少 20 米，要写明（2026-12-24）。"""
        from src.tasks.KiboRouteTask import ROUGH_CLEARANCE_M
        words = f"地形数据和游戏不是同一版，会飞高一点，离地至少 {ROUGH_CLEARANCE_M:.0f} 米。去「设置」的「更新和关于」看怎么办。"
        body = self.show("routeset")
        for source in (AUTO, FULL):
            self.task.config.update({FOLLOW: True, SOURCE: source})
            for kind, old in ((None, False), ("fits", False), ("old", True), ("abroad", False), ("ahead", True)):
                with self.subTest(source=source, kind=kind):
                    self.window._kibo_shell = env.NS(game_data=kind and env.NS(kind=kind))
                    body.sync()
                    env.pump()
                    self.assertEqual((False, True), (body.cruise.isVisible(), body.low.isVisible()))
                    self.assertEqual(old, words in texts_in(body))
                    self.assertEqual("贴着地面飞，15 米", self.a._tell_height(self.a.plan().get))
        self.task.config.update({FOLLOW: False, SOURCE: MINE})
        body.sync()
        self.assertNotIn(words, texts_in(body), "没选贴着飞，和地形是哪一版没有关系")
        self.assertIn(self.HIGH, texts_in(body))

    def test_one_map_without_terrain_is_named_before_he_picks(self):
        """两张图只有一张有数据：选「贴着地面飞」对没有的那张不管用，要一起说。"""
        self.task.config[SOURCE] = MINE
        with patch.object(self.a, "terrain_missing", lambda: ("弗利斯城邦",)):
            body = self.show("routeset")
            self.assertIn(self.HIGH + "弗利斯城邦没有地形数据，在那张图上会飞得很高。", texts_in(body))

    def test_early_climb_off_is_not_low_either(self):
        """以前关掉过「地形提前爬升」的，任务不贴着飞，这里也不能说贴着。"""
        self.task.config.update({FOLLOW: True, LIFT: False, SOURCE: MINE})
        body = self.show("routeset")
        self.assertTrue(body.recorded_height.isChecked() and body.cruise.isVisible())
        self.assertIn(self.HIGH, texts_in(body))

    def test_which_maps_these_routes_need(self):
        """画的线看它画在哪张图上，规划的看选着哪张。只有老的那份地形不算数：这两种路线用不上它。"""
        self.draw()
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        env.pump()
        self.assertEqual(("xysg",), self.a.maps_of(self.a.plan().get))
        self.task.config[SOURCE] = AUTO
        self.window._kibo_state.facts.region = "xysg"
        self.assertEqual(("xysg", "fls"), self.a.maps_of(self.a.plan().get))
        self.task.config["整图地图"] = "弗利斯城邦"
        self.assertEqual(("fls",), self.a.maps_of(self.a.plan().get), "人站在哪张上不管")
        from src.kibo import game_data
        from src.kibo.patrol_mesh.apc_local import FILES, VERSION
        with tempfile.TemporaryDirectory() as folder, patch.object(game_data, "ROOT", Path(folder) / "game_data"), patch.object(self.a, "_data", lambda: Path(folder)):
            mesh = Path(folder) / "terrain_local" / VERSION
            mesh.mkdir(parents=True)
            for name in FILES["fls"]:
                (mesh / name).touch()
            self.assertEqual(("弗利斯城邦",), self.missing())
            self.task.config.update({SOURCE: FULL, "整图地图": "弗利斯城邦"})
            self.assertEqual((), self.missing())
            (Path(folder) / "game_data" / "1").mkdir(parents=True)
            (Path(folder) / "game_data" / "1" / "fls-ground.npy").touch()
            self.task.config[SOURCE] = AUTO
            self.assertEqual((), self.missing())

    def test_drawn_routes_use_the_other_key(self):
        self.draw()
        body = self.show("routeset")
        body.route[MINE].clicked.emit()
        env.pump()
        self.assertEqual((15, 55), (body.cruise.minimum(), body.cruise.maximum()))
        for metres in (15, 55):
            self.slide(body.cruise, metres)
            self.assertEqual(float(metres), self.config(CRUISE)[0])
            self.allowed(CRUISE, float(metres))
        self.assertEqual((False, 15.), self.config(FOLLOW, LOW))
        self.after_restart()

    def test_every_height_offered_is_one_the_task_accepts(self):
        """超出范围不是飞得怪，是开跑就停：route.FlightHeight 只认 10 到 55。"""
        from src.kibo.route import FlightHeight
        body = self.show("routeset")
        for metres in (body.cruise.minimum(), body.cruise.maximum()):
            FlightHeight(float(metres))
        with self.assertRaises(ValueError):
            FlightHeight(80.)

    def test_no_terrain_data(self):
        with patch.object(self.a, "terrain_missing", lambda: ("新芽山谷", "弗利斯城邦")):
            body = self.show("routeset")
            self.assertFalse(body.low_height.isEnabled())
            self.assertIn("这台电脑没有地形数据，用不了。", texts_in(body))
            self.task.config[FOLLOW] = True                        # 换过电脑，以前选过
            self.beat()
            self.assertTrue(body.low_height.isEnabled() and body.recorded_height.isEnabled(), "已经选着的要能换走")
            self.assertIn("这台电脑没有地形数据，用不了。", texts_in(body))
            from src.kibo import data_pack
            with patch.object(data_pack, "why", lambda: "C 盘剩的地方不够，要 100 兆。"):
                self.beat()
                self.assertIn("这台电脑没有地形数据，用不了。C 盘剩的地方不够，要 100 兆。", texts_in(body), "说得出为什么没有")
        with patch.object(self.a, "terrain_missing", lambda: ("弗利斯城邦",)):
            body = self.show("routeset")
            self.assertTrue(body.low_height.isEnabled())
            self.assertIn("弗利斯城邦没有地形数据，那张图还是照录制的飞。", texts_in(body))

    def test_another_map_picked_while_this_is_open(self):
        """「开始跑图」就在旁边，换张图，这里的提示要跟着变。"""
        missing = []
        with patch.object(self.a, "terrain_missing", lambda: tuple(missing)):
            body = self.show("routeset")
            self.assertTrue(body.low_height.isEnabled())
            missing.append("弗利斯城邦")
            self.task.config["整图地图"] = "弗利斯城邦"
            self.beat()
            self.assertFalse(body.low_height.isEnabled())
            self.assertIn("这台电脑没有地形数据，用不了。", texts_in(body))

    def test_wheel_passing_over_the_slider_changes_nothing(self):
        """滚着看这一栏的时候，鼠标正好在滑块上，不能把高度改了。"""
        self.task.config[FOLLOW] = True
        body = self.show("routeset")
        at = QPointF(body.low.rect().center())
        QApplication.sendEvent(body.low, QWheelEvent(at, body.low.mapToGlobal(at), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                                                     Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        env.pump()
        self.assertEqual(15., self.config(LOW)[0])

    def test_last_flight_is_quoted_right(self):
        self.index.last = lambda: env.NS(height=(13, 21))
        self.task.config[FOLLOW] = True
        body = self.show("routeset")
        self.assertIn("上一趟有一半时间离地不到 21 米。", texts_in(body))


class BackfillTests(AutoPanels):
    def setUp(self):
        super().setUp()
        self.task.config[FOLLOW] = False

    def test_minutes_and_off(self):
        self.task.config[FOLLOW] = True
        body = self.show("routeset")
        self.assertEqual((True, 20), (body.fill.isChecked(), body.fill_minutes.value()))
        for minutes in (5, 60):
            body.fill_minutes.valueChanged.emit(minutes)
            self.assertEqual(minutes, self.config(FILL)[0])
            self.allowed(FILL, minutes)
        self.flick(body.fill, False)
        self.assertEqual(0, self.config(FILL)[0])
        self.allowed(FILL, 0)
        self.flick(body.fill, True)
        self.assertEqual(60, self.config(FILL)[0], "关了再开，还是原来那么久")
        self.after_restart()

    def test_says_why_it_does_nothing(self):
        body = self.show("routeset")
        self.assertFalse(body.fill_minutes_line.isVisible())
        self.assertIn("照录制的高度飞时不会补漏，选贴着地面飞才有用。", texts_in(body))
        self.assertTrue(body.fill.isEnabled(), "可以先关好开好，只是这样飞用不上")
        self.task.config[FOLLOW] = True
        self.beat()
        self.assertNotIn("照录制的高度飞时不会补漏，选贴着地面飞才有用。", texts_in(body))
        self.assertTrue(body.fill_minutes_line.isVisible())
        self.task.config["贴地时绕开山体"] = False
        self.beat()
        self.assertIn("「自动躲开障碍」没全开的时候不会补漏。", texts_in(body))
        self.task.config.update({SOURCE: MINE, FOLLOW: False})
        self.beat()
        self.assertTrue(body.fill_minutes_line.isVisible(), "画的线一直会补")

    def test_reason_agrees_with_the_task(self):
        """界面说会补漏，任务就真的会补；反过来也一样。"""
        from src.tasks.KiboRouteTask import KiboRouteTask
        body = self.show("routeset")
        for source in (FULL, REPLAY, AUTO):
            for follow in (True, False):
                for hills in (True, False):
                    for lift in (True, False):
                        self.task.config.update({SOURCE: source, FOLLOW: follow, "贴地时绕开山体": hills, LIFT: lift})
                        real = Mock(config=self.task.config)
                        minutes = KiboRouteTask._backfill_minutes(real, True)
                        with self.subTest(source=source, follow=follow, hills=hills, lift=lift):
                            self.assertEqual(minutes > 0, not self.a.why_no_fill(self.a.plan().get))


class HabitTests(AutoPanels):
    def test_plain_switches(self):
        body = self.show("habits")
        for switch, key in ((body.aside, self.a.ASIDE), (body.boot, BOOT), (body.check, self.a.CHECK), (body.month, MONTH), (body.frames, FRAMES)):
            with self.subTest(key):
                self.assertEqual(self.real.default_config[key], switch.isChecked())
                for on in (not switch.isChecked(), switch.isChecked()):
                    self.flick(switch, on)
                    self.assertIs(on, self.config(key)[0])
                    self.allowed(key, on)
        self.after_restart()

    def test_how_often_it_swaps(self):
        """主人 2026-12-29：「多加一个切人速度调整」。拖一下就记下，写明几秒一次；以前关着的，拖了就打开。"""
        body, every, scan = self.show("habits"), self.a.PACE, self.a.SCAN
        self.assertEqual(("4 秒一次", 4), (body.pace.text.text(), body.pace.slider.value()))
        body.pace.slider.setValue(2)
        self.assertEqual((2.0, True, "2 秒一次"), (self.config(every)[0], self.config(scan)[0], body.pace.text.text()))
        self.assertIsInstance(self.config(every)[0], float)
        self.allowed(every, 2.0)
        self.assertEqual(["切人速度"], [one.name for one in self.a.changed()])
        self.assertEqual(("2 秒切一次", "4 秒切一次"), (self.a.changed()[0].now, self.a.changed()[0].old))
        self.task.config[scan] = False
        self.beat()
        self.assertIn("现在关着", body.pace_line.note.text())
        body.pace.slider.setValue(3)
        self.assertIs(True, self.config(scan)[0])
        self.assertNotIn("现在关着", body.pace_line.note.text())
        self.after_restart()

    def test_starting_the_game_on_the_settings_page(self):
        """设置页上那个显眼的开关，和跑图习惯里的是同一项：哪边改了，两边都变。用自己的桌面，写清还是要自己先打开。"""
        body = self.show("boot")
        self.assertTrue(body.boot.isChecked())
        self.window._kibo_state.facts.where = "back"
        self.beat()
        self.assertIn("打开启动器，进到能走动的画面", body.line.note.text())
        self.window._kibo_state.facts.where = "desk"
        self.beat()
        self.assertIn("要自己先打开游戏", body.line.note.text())
        self.assertIn("开始旅程", body.line.note.text(), "这一下还是替他点的")
        self.flick(body.boot, False)
        self.assertIs(False, self.config(BOOT)[0])
        self.assertIn("不替你打开", body.line.note.text())
        self.assertFalse(self.show("habits").boot.isChecked())
        self.a.plan().put({BOOT: True})
        env.pump()
        self.assertTrue(body.boot.isChecked())

    def test_checking_the_game_settings(self):
        """默认开着，写清楚会看多久、不会替人改；关掉也写清会怎样。"""
        from src.kibo import game_settings
        self.enterContext(patch("src.kibo.tested.DESK", True))       # 自己的桌面上也看的时候，两种桌面一样；下面再试关着的
        body = self.show("habits")
        self.assertEqual(game_settings.SWITCH, self.a.CHECK)
        self.assertTrue(body.check.isChecked())
        self.assertIn("每次打开游戏看一遍，不到一分钟。对不上的告诉你在哪改，软件自己不改。", texts_in(body))
        self.flick(body.check, False)
        env.pump()
        self.assertIn("关着的话，设置对不上时，可能叫不出坐骑，也可能认不出你在哪。", texts_in(body))
        self.assertIn("开跑前核对游戏设置", [change.name for change in self.a.changed()])
        self.flick(body.check, True)
        self.window._kibo_state.facts.where = "desk"
        shut = patch("src.kibo.tested.DESK", False)
        shut.start()
        self.addCleanup(patch.stopall)
        self.beat()
        self.assertIn("用自己的桌面跑，它还不替你看，要自己对一遍；打奇波时照游戏默认的按键按。在后台跑的才看。", texts_in(body))
        self.assertFalse(body.check.isEnabled(), "这会儿勾不勾都一样，不能让人以为它会看")
        shut.stop()
        self.beat()
        self.assertIn("每次打开游戏看一遍，不到一分钟。对不上的告诉你在哪改，软件自己不改。", texts_in(body))
        self.assertTrue(body.check.isEnabled())

    def test_turning_aside_to_look(self):
        """没看清的当场拐过去看：默认开着；不是跑整张图、没贴着地面飞的时候，写清楚用不上。"""
        body = self.show("habits")
        self.assertTrue(body.aside.isChecked())
        self.assertIn("路上看到像特殊奇波的，拐过去看清再接着飞。一趟最多 4 次。", texts_in(body))
        self.flick(body.aside, False)
        env.pump()
        self.assertIn("关着的话，等整张图跑完再回头去看。", texts_in(body))
        self.assertIn("没看清的当场拐过去看", [change.name for change in self.a.changed()])
        self.task.config[FOLLOW] = False
        self.beat()
        self.assertIn("只有跑整张图、贴着地面飞的时候才会拐。", texts_in(body))
        self.assertFalse(body.aside.isEnabled())

    def test_dodging_is_all_the_old_keys_at_once(self):
        body = self.show("habits")
        for key in AVOID:
            self.allowed(key, True)
        self.assertTrue(body.avoid.isChecked())
        self.flick(body.avoid, False)
        env.pump()
        self.assertEqual((True,) * len(AVOID), self.config(*AVOID), "先问一次")
        self.assertIn("关掉以后会一直往山和墙上撞。确定要关吗？", texts_in(body))
        body.ask.no.clicked.emit()
        env.pump()
        self.assertEqual((True,) * len(AVOID), self.config(*AVOID))
        self.assertTrue(body.avoid.isChecked())
        self.flick(body.avoid, False)
        body.ask.yes.clicked.emit()
        self.assertEqual((False,) * len(AVOID), self.config(*AVOID))
        self.flick(body.avoid, True)
        self.assertEqual((True,) * len(AVOID), self.config(*AVOID), "打开不用问")
        self.after_restart()

    def test_some_changed_one_by_one_before(self):
        self.task.config["画面预判撞墙"] = False
        body = self.show("habits")
        self.assertIn("有几项单独改过。", texts_in(body))
        self.assertTrue(body.avoid_all.isVisible())
        body.avoid_all.clicked.emit()
        env.pump()
        self.assertEqual((True,) * len(AVOID), self.config(*AVOID))
        self.assertFalse(body.avoid_all.isVisible())

    def test_pictures_say_how_big(self):
        folder = self.data / "runs" / "20261222_120000" / "frames"
        folder.mkdir(parents=True)
        (folder / "000001.jpg").write_bytes(b"x" * 3_000_000)
        body = self.show("habits")
        self.assertIn("攒多了占地方，在「发现」页里能清。上一趟占了 3 MB。", texts_in(body), "没答应过自动删，就不能写会自动删")
        self.beat(clean=True)
        self.assertIn("只留最近 5 趟的，更早的自动删。上一趟占了 3 MB。", texts_in(body))
        from src.kibo.run_recorder import KEEP_RUNS
        self.assertEqual(5, KEEP_RUNS, "主人定的")

    def test_game_keys(self):
        body = self.show("habits")
        self.assertEqual("W", body.go.text())
        self.assertEqual(["1", "2", "3"], [box.text() for box in body.swaps if box.isVisible()])
        self.tap(body.go, Qt.Key.Key_E, "e")
        self.assertEqual("e", self.config(GO_KEY)[0])
        self.allowed(GO_KEY, "e")
        self.tap(body.swaps[1], Qt.Key.Key_7, "7")
        self.assertEqual("1,7,3", self.config(SWAP_KEYS)[0])
        self.allowed(SWAP_KEYS, "1,7,3")
        from src.kibo.camera_agent import vk_code
        from src.kibo.scan import ScanCycler
        vk_code("e")
        self.assertEqual(("1", "7", "3"), ScanCycler(self.config(SWAP_KEYS)[0].split(",")).keys)
        self.after_restart()

    def test_keys_that_cannot_be_used(self):
        body = self.show("habits")
        for box, key, text, why in ((body.go, Qt.Key.Key_1, "1", "这个键已经用在别处了，换一个。"), (body.swaps[0], Qt.Key.Key_W, "w", "这个键已经用在别处了，换一个。"),
                                    (body.go, Qt.Key.Key_F9, "", "F9 是停止键，换一个。"), (body.go, Qt.Key.Key_Shift, "", "只能用字母键和数字键。")):
            with self.subTest(why):
                self.tap(box, key, text)
                self.assertIn(why, texts_in(body))
                self.assertEqual(("w", "1,2,3"), self.config(GO_KEY, SWAP_KEYS))
        body.go.clicked.emit()
        self.assertEqual("按一个键…", body.go.text())
        self.tap(body.go, Qt.Key.Key_Escape, "")
        self.assertEqual("W", body.go.text(), "不想改了按 Esc")

    def test_enter_held_down_is_not_the_key(self):
        """按回车点开的，手还没松：连着来的回车不是要选的那个键。"""
        body = self.show("habits")
        body.go.clicked.emit()
        QApplication.sendEvent(body.go, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", True))
        env.pump()
        self.assertEqual("按一个键…", body.go.text())

    def test_flipping_a_switch_keeps_the_keyboard_there(self):
        body = self.show("habits")
        body.frames.setFocus()
        self.flick(body.frames, False)
        self.assertIs(body.frames, self.window.focusWidget())

    def test_waiting_for_a_key_keeps_quiet(self):
        """等着按键的时候外壳又喂了一拍，不能把「按一个键…」冲掉。"""
        body = self.show("habits")
        body.go.clicked.emit()
        self.beat()
        self.assertEqual("按一个键…", body.go.text())


class WhileRunningTests(AutoPanels):
    def test_change_waits_for_the_next_run(self):
        self.task.config[FOLLOW] = False
        body = self.show("routeset")
        self.running()
        self.assertIn("软件正忙着。这里改的，下一趟才生效。", texts_in(body))
        body.low_height.clicked.emit()
        env.pump()
        self.assertIs(False, self.config(FOLLOW)[0], "任务飞第二张图时会再看一遍设置，现在写进去就动到这一趟了")
        self.assertTrue(body.low_height.isChecked(), "界面上要看得出已经改了")
        self.tick()
        self.assertIs(False, self.config(FOLLOW)[0])
        self.task.enabled = False
        self.tick()
        self.assertEqual((True, True), self.config(FOLLOW, LIFT), "一停下来就写进去，这一块关没关都一样")

    def test_each_habit_says_when(self):
        body = self.show("habits")
        self.assertFalse([text for text in texts_in(body) if "生效" in text])
        self.running()
        shown = texts_in(body)
        self.assertEqual(6, shown.count("下一趟才生效"), shown)
        self.assertEqual("下一趟才生效。", body.pace_line.note.text())
        self.assertEqual(1, shown.count("马上生效"))
        self.flick(body.month, True)
        self.assertIs(True, self.config(MONTH)[0])
        self.flick(body.frames, False)
        self.assertIs(True, self.config(FRAMES)[0])

    def test_saying_when_does_not_make_the_panel_taller(self):
        """一跑起来就长高一截，下面那块会被挤到要滚才看得到。"""
        self.show("habits")
        before = self.frame.tall(300)
        self.running()
        self.assertLessEqual(self.frame.tall(300), before + 4)

    def test_changing_back_leaves_nothing_waiting(self):
        self.show("routeset")
        self.running()
        self.a.plan().put({LAPS: 4})
        self.a.plan().put({LAPS: 1})
        self.assertEqual({}, self.a.plan().later)

    def test_written_before_the_next_start_and_on_exit(self):
        self.show("habits")
        self.running()
        self.a.plan().put({FRAMES: False})
        self.task.enabled = False
        for each in self.actions.before_start:                     # 停下和再开始挨得太近，还没轮到那一拍
            each()
        self.assertIs(False, self.config(FRAMES)[0])
        self.task.enabled = True
        self.a.plan().put({FRAMES: True})
        self.a.plan().leave()                                      # 直接退出软件
        self.assertIs(True, self.config(FRAMES)[0])

    def test_changed_somewhere_else_in_the_meantime(self):
        """这边记着「改回默认」，用户又在首页勾了「以后软件自己关」。停下来不能拿先记的盖掉后来的。"""
        self.task.config.update({MONTH: False, FRAMES: False})
        self.show("habits")
        self.running()
        self.a.plan().reset(self.a.CONTROLS)
        self.assertEqual((True, True), (self.a.plan().get(MONTH), self.a.plan().get(FRAMES)))
        self.task.config[MONTH] = True                            # 首页上点掉，又点上
        self.task.config[FRAMES] = True
        self.task.config[MONTH] = False
        self.a.plan().put({LAPS: 2})
        self.task.config[LAPS] = 7
        self.assertEqual(7, self.a.plan().get(LAPS), "界面上也听后来的")
        self.task.enabled = False
        self.a.plan().settle()
        self.assertEqual((7, True), self.config(LAPS, FRAMES))
        self.assertEqual({}, self.a.plan().later)

    def test_borrowed_settings_are_not_mine(self):
        """AI 让跑某张图、飞画的线时，会借用几项设置，跑完才还。那不是用户选的。"""
        self.task.config[SOURCE] = REPLAY
        self.actions._run.lent = {SOURCE: (FULL, REPLAY)}
        self.task.enabled = True
        body = self.show("routeset")
        self.assertTrue(body.route[FULL].isChecked())
        self.assertEqual((), self.a.changed())

    def test_picking_the_same_as_the_borrowed_one_still_sticks(self):
        """AI 借着「默认路线」跑，用户这时也选了「默认路线」。跑完还的时候，不能把用户刚选的换回去。"""
        for wrote_first in (True, False):
            with self.subTest(wrote_first=wrote_first):
                self.a.plan().later.clear()
                self.task.config[SOURCE] = FULL
                self.actions._run.lent = {SOURCE: (AUTO, FULL)}
                self.task.enabled = True
                self.assertEqual(AUTO, self.a.plan().get(SOURCE))
                self.a.plan().put({SOURCE: FULL})
                self.assertEqual(FULL, self.a.plan().get(SOURCE), "点了就要看得出选的是它")
                self.task.enabled = False
                for each in (self.a.plan().settle, self.actions._tick) if wrote_first else (self.actions._tick, self.a.plan().settle):
                    each()
                self.assertEqual(FULL, self.config(SOURCE)[0])
                self.assertFalse(self.a.plan().later or self.actions._run.lent)

    def test_quitting_in_the_middle_of_a_borrowed_run(self):
        self.task.config[SOURCE] = FULL
        self.actions._borrow(self.task, {SOURCE: REPLAY})
        self.task.enabled = True
        self.a.plan().put({SOURCE: AUTO, LAPS: 3})
        self.a.plan().leave()
        self.actions._run.lent = None
        self.actions.restore_map()                                 # 下次打开软件时叫的那一声
        self.assertEqual((AUTO, 3), self.config(SOURCE, LAPS))

    def test_quitting_after_picking_the_same_as_the_borrowed_one(self):
        self.task.config[SOURCE] = FULL
        self.actions._borrow(self.task, {SOURCE: REPLAY})
        self.task.enabled = True
        self.a.plan().put({SOURCE: REPLAY})
        self.a.plan().leave()
        self.actions._run.lent = None
        self.actions.restore_map()
        self.assertEqual(REPLAY, self.config(SOURCE)[0])


class ResetTests(AutoPanels):
    def change(self):
        self.task.config.update({FOLLOW: True, LOW: 20., FILL: 0, GO_KEY: "e", "启用避障": False, RISK: True, TURN: 9.5, "传送点距航点(米)": 80})

    def test_lists_first_then_puts_back_and_can_undo(self):
        self.change()
        before = dict(self.task.config)
        body = self.show("habits")
        body.reset.clicked.emit()
        env.pump()
        self.assertEqual(before, dict(self.task.config), "先列出来，不直接改")
        shown = texts_in(body)
        for text in ("有 4 项和默认不一样", "飞多高", "现在：贴着地面飞，20 米。默认：贴着地面飞，15 米", "跑完回头补漏", "现在：关。默认：最长 20 分钟",
                     "自动躲开障碍", "现在：有几项单独改过。默认：开", "我改过游戏按键", "现在：往前走 E，换角色 1、2、3。默认：往前走 W，换角色 1、2、3"):
            self.assertIn(text, shown)
        body.changes.all.clicked.emit()
        env.pump()
        default = self.real.default_config
        for key in (FOLLOW, LOW, FILL, GO_KEY, "启用避障"):
            self.assertEqual(default[key], self.config(key)[0], key)
        self.assertEqual((True, 9.5, 80), self.config(RISK, TURN, "传送点距航点(米)"), "同意过的、量出来的、不在这一页的都不动")
        self.assertFalse(body.reset.isEnabled())
        self.assertIn("改回默认了。", texts_in(body))
        body.undo.clicked.emit()
        env.pump()
        self.assertEqual(before, dict(self.task.config))
        self.after_restart()

    def test_undo_is_gone_once_something_else_changes(self):
        self.change()
        body = self.show("habits")
        body.reset.clicked.emit()
        body.changes.all.clicked.emit()
        self.flick(body.frames, False)
        env.pump()
        self.assertFalse(body.undo.isVisible(), "再撤销就会把刚改的也冲掉")

    def test_one_at_a_time(self):
        self.change()
        body = self.show("habits")
        body.reset.clicked.emit()
        env.pump()
        body.changes.rows[0].button.clicked.emit()
        env.pump()
        self.assertEqual((True, 15.), self.config(FOLLOW, LOW))
        self.assertEqual("e", self.config(GO_KEY)[0])
        self.assertIn("有 3 项和默认不一样", texts_in(body))
        body.changes.no.clicked.emit()
        env.pump()
        self.assertFalse(body.changes.isVisible())

    def test_does_not_touch_the_run_in_progress(self):
        self.change()
        body = self.show("habits")
        self.running()
        before = dict(self.task.config)
        body.reset.clicked.emit()
        body.changes.all.clicked.emit()
        env.pump()
        self.assertEqual(before, dict(self.task.config))
        self.assertEqual((), self.a.changed(), "界面上已经是默认的了")
        self.assertIn("改回默认了，下一趟才生效。", texts_in(body))
        body.undo.clicked.emit()
        env.pump()
        self.assertEqual({}, self.a.plan().later)
        self.assertEqual(4, len(self.a.changed()))

    def test_keyboard_stays_with_what_you_were_doing(self):
        """卡片收起来以后，焦点不能跳到标题旁边的「拿出去」上：再按一下回车，整块就跑出去了。"""
        self.change()
        body = self.show("habits")
        self.window.activateWindow()
        body.reset.setFocus()
        body.reset.clicked.emit()
        self.assertIs(body.changes.no, self.window.focusWidget())
        body.changes.no.clicked.emit()
        env.pump()
        self.assertIs(body.reset, self.window.focusWidget())
        body.reset.clicked.emit()
        body.changes.all.setFocus()
        body.changes.all.clicked.emit()
        env.pump()
        self.assertIs(body.undo, self.window.focusWidget())
        body.avoid.setFocus()
        self.flick(body.avoid, False)
        self.assertIs(body.ask.no, self.window.focusWidget())
        body.ask.no.clicked.emit()
        env.pump()
        self.assertIs(body.avoid, self.window.focusWidget())

    def test_nothing_changed(self):
        body = self.show("habits")
        self.assertFalse(body.reset.isEnabled())
        self.assertIn("都是默认的。", texts_in(body))

    def test_every_control_at_its_default_is_not_a_change(self):
        self.assertEqual((), self.a.changed())
        for control in self.a.CONTROLS:
            for key in control.keys:
                self.assertIn(key, self.real.default_config)
            self.assertTrue(control.tell(self.a.plan().default))
        written = [key for control in self.a.CONTROLS for key in control.keys]
        self.assertEqual(len(written), len(set(written)), "一项设置只归一个控件管")

    def test_owner_defaults(self):
        default = self.real.default_config
        self.assertEqual((15., "记录并继续", True), (default[LOW], default["发现后"], default[FOLLOW]),
                         "实飞一直是贴着地面飞这一套，新装的也从它开始")


class DeveloperSwitchTests(AutoPanels):
    def test_test_only_switches_never_show(self):
        """开着就不跑图、只做一次测试的那几个，忘了关的话点开始什么都不会发生。"""
        from src.ui.window_fixes import TEST_ONLY
        written = {key for control in self.a.CONTROLS for key in control.keys}
        self.assertFalse(written & set(TEST_ONLY))
        from tests.test_set_panel import specs
        for name in specs():
            self.show(name)
            shown = " ".join(texts_in(self.frame))
            self.assertFalse([word for word in (*TEST_ONLY, "调试", "标定") if word in shown], name)


class ShortcutTests(AutoPanels):
    def test_a_key_of_the_shortcuts_is_not_taken(self):
        """暂停键是 Alt+K 的，软件再去按 K：他按着 Alt 切窗口的那一下，就把自己停住了。"""
        from src.ui import hotkeys
        body = self.show("habits")
        hotkeys.book().put(self.basic(), "pause", "Alt+K")
        before = dict(self.task.config)
        body.go.picked.emit("K")
        self.assertEqual((before, "Alt+K 是暂停键，换一个。"), (dict(self.task.config), body.wrong.text()))
        body.go.picked.emit("J")
        self.assertEqual("", body.wrong.text())


class CalibrationTests(AutoPanels):
    def setUp(self):
        super().setUp()
        self.started = []

        def start(task, _window=None):
            self.started.append(self.task.config[TURN_ONLY])
            task.enabled = True
        self.enterContext(patch("ok.ui.qt.tasks.tasks_page.start_task", start))
        self.enterContext(patch("ok.ui.qt.tasks.tasks_page.stop_task", lambda task: setattr(task, "enabled", False)))
        self.clock = [1000.]
        self.enterContext(patch.object(self.a, "_now", lambda: self.clock[0]))
        self.enterContext(patch.object(self.actions, "_now", lambda: self.clock[0]))
        self.window.run_bar.hotkey = lambda: "F9"

    def log(self, *events):
        folder = self.data / "runs" / "20261222_130000"
        folder.mkdir(exist_ok=True)
        (folder / "log.jsonl").write_text("".join(json.dumps({"t": 1., "event": text}, ensure_ascii=False) + "\n" for text in events), "utf-8")
        self.index.folder_since = lambda _at: folder.name

    def ask(self, risk=True):
        self.task.config[RISK] = risk
        body = self.show("calib")
        body.start.clicked.emit()
        env.pump()
        return body

    def finish(self, *events):
        self.log(*events)
        self.task.enabled = False
        for _ in range(3):
            self.clock[0] += .6
            self.tick()
        self.beat()

    def test_says_what_will_happen_before_anything_does(self):
        body = self.ask()
        shown = " ".join(texts_in(body))
        for words in ("召唤会飞的坐骑", "十几秒", "空地"):
            self.assertIn(words, shown)
        self.assertEqual(([], False), (self.started, self.task.config[TURN_ONLY]))
        body.never.clicked.emit()
        env.pump()
        self.assertTrue(body.start.isVisible())
        self.assertEqual([], self.started)

    def test_cannot_start_without_the_risk_tick(self):
        body = self.ask(risk=False)
        self.assertFalse(body.go.isEnabled())
        self.assertEqual("我已了解键鼠模拟的封号风险", body.risk.text())
        self.assertIn("先看清上面的风险，打个勾", texts_in(body))
        body.go.clicked.emit()                                     # 就算叫到了也不开
        self.assertEqual([], self.started)
        self.flick(body.risk, True)
        env.pump()
        self.assertIs(True, self.task.config[RISK])
        self.assertTrue(body.go.isEnabled())
        self.assertTrue(self.consent.risk_since(self.task), "哪天打的勾也记下来")

    def test_keyboard_goes_to_stop_and_then_to_ok(self):
        body = self.ask()
        self.assertIs(body.never, self.window.focusWidget(), "按回车不会误点成开始")
        body.go.setFocus()
        body.go.clicked.emit()
        env.pump()
        self.assertIs(body.stop, self.window.focusWidget())
        self.finish("转向校准完成")
        self.assertIs(body.ok, self.window.focusWidget())
        body.ok.clicked.emit()
        env.pump()
        self.assertIs(body.start, self.window.focusWidget())

    THEIRS = "人没有停在空中，量不了。", "未看到提升或降低高度提示，停止标定", "战斗中停止坐骑标定"          # KiboRouteTask 里的原话：骑不上会飞的、飞不起来、旁边有怪

    def test_every_way_it_fails_has_its_own_words(self):
        """量不成的每一种缘故，任务那边怎么说，这里就认得出来，换成一句照着做得了的。那边改了说法，这里先知道。"""
        from pathlib import Path
        from src.kibo import camera_rate as rate
        for text in (rate.POOR, rate.BLIND, rate.STUCK, rate.SOFT, rate.LOST, rate.BACKWARDS, *self.THEIRS):
            with self.subTest(text):
                marks = [words for mark, words in self.a.WHY if mark in text]
                self.assertEqual(1, len(marks), "一种缘故只对上一句")
                self.assertNotRegex(self.a.t(marks[0]), "。$", "后面还要接字")
        source = (Path(self.a.__file__).parents[3] / "src/tasks/KiboRouteTask.py").read_text("utf-8")
        for text in self.THEIRS:
            self.assertIn(text, source)

    def test_says_what_it_will_really_do(self):
        body = self.show("calib")
        self.assertIn("软件自己也会量", " ".join(texts_in(body)), "多半用不着自己来")
        body.start.clicked.emit()
        env.pump()
        said = " ".join(texts_in(body))
        self.assertIn("停在空中把镜头左右转两圈", said)
        self.assertIn("召得出坐骑的空地", said)
        self.assertNotIn("往前走", said)

    def test_blocked_by_the_settings_check_says_what_to_change(self):
        """量之前也先核对游戏设置。只写「有设置要改」的话，改哪一项、去哪改，哪里都看不到，点「再试一次」还是这一句。"""
        from tests.test_ui_state import SETTINGS
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.finish(SETTINGS)
        shown = " ".join(texts_in(body))
        self.assertIn("长按跳跃", shown)
        self.assertNotIn("建议", shown, "不改也跑得成的不抄，混在一起会以为都非改不可")

    def test_only_sets_the_old_key_and_calls_start_run(self):
        body = self.ask()
        body.go.clicked.emit()
        env.pump()
        self.assertEqual([True], self.started, "开始那一刻开关是开着的")
        self.assertIn("正在量，不用管它。", texts_in(body))
        self.assertTrue(body.stop.isVisible())

    def test_done_is_read_from_the_log_and_the_switch_goes_back(self):
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.finish("开始", "转向校准完成，已保存 12.514 像素/度。关闭「仅校准转向」即可跑图")
        self.assertIs(False, self.task.config[TURN_ONLY])
        self.assertIn("量好了，已经存下来。", texts_in(body))
        self.window._kibo_state.dismiss.assert_called_once_with()
        body.ok.clicked.emit()
        env.pump()
        self.assertRegex(" ".join(texts_in(body)), r"上次量的：\d+ 月 \d+ 日")

    def test_signed_out_while_measuring_is_left_for_him(self):
        """量到一半号被退出来的：这里写没量成、为什么。只翻篇，不替他把首页「要你帮忙」那一屏收起来（fold），不然亮一下就没了。"""
        from src.kibo import kicked
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.finish(f"跑图停止：{kicked.words(kicked.Out('kicked', '重复登录'))}")
        self.assertIn("没量成：这个号在别的设备上登录了。原来的数没动。", texts_in(body))
        self.window._kibo_state.dismiss.assert_called_once_with()

    def test_failure_says_why(self):
        """原因从这趟的日志里认。原话是 route.calibrate_turn 和任务写的，那边改了字这里要跟着改。"""
        import inspect
        from src.kibo import route
        real = inspect.getsource(route.calibrate_turn)
        lost, still = "认不出你在哪，让左上角的小地图露出来再试", "镜头几乎没转，把游戏里的镜头灵敏度调高一点再试"
        for line, mark, why in (("跑图停止：尚未定位，请先打开地图定位", "尚未定位", lost), ("跑图停止：未读到角色箭头朝向，请确认已定位", "未读到角色箭头朝向", lost),
                                ("跑图停止：右转实测 3.2°，需要至少 20°；请检查", "需要至少 20°", still), ("跑图停止：输入助手断开", "", "后台桌面断开了")):
            with self.subTest(line):
                self.assertIn(mark, real)
                body = self.ask()
                body.go.clicked.emit()
                self.tick()
                self.finish("跑图记录：user_data", line, "本轮跳过：无")
                self.assertIs(False, self.task.config[TURN_ONLY])
                self.assertIn(f"没量成：{why}。原来的数没动。", texts_in(body))

    def test_game_did_not_open(self):
        """游戏没打开就没有日志，原因只有状态机听到了。"""
        body = self.ask()
        self.window._kibo_state.tracker = env.NS(notes=[(900., "坐骑饱腹不足"), (1001., "没找到游戏")])       # 第一句是上一趟的
        body.go.clicked.emit()
        self.tick()
        self.task.enabled = False
        for _ in range(3):
            self.clock[0] += .6
            self.tick()
        self.assertIn("没量成：没找到游戏。原来的数没动。", texts_in(body))

    def test_switch_goes_back_even_if_the_log_is_broken(self):
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        with patch.object(self.actions, "run_index", side_effect=RuntimeError("坏了")), self.assertLogs("src.ui.panels.p_auto", "ERROR"):
            self.task.enabled = False
            for _ in range(3):
                self.clock[0] += .6
                self.tick()
        self.assertIs(False, self.task.config[TURN_ONLY])
        self.assertIn("没量成。原来的数没动。", texts_in(body))

    def test_stop_puts_the_switch_back(self):
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.clock[0] += 2.
        self.beat()
        body.stop.clicked.emit()
        env.pump()
        self.assertFalse(self.task.enabled)
        self.finish("开始")
        self.assertIs(False, self.task.config[TURN_ONLY])
        self.assertIn("停下了，没量完。原来的数没动。", texts_in(body))

    def test_works_when_this_panel_is_gone(self):
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.frame.hide()
        self.finish("转向校准完成，已保存")
        self.assertIs(False, self.task.config[TURN_ONLY])

    def test_refused_start_puts_the_switch_back(self):
        self.env.devices.capture = "WGC"
        self.window.run_bar.hotkey = lambda: ""
        body = self.ask()
        body.go.clicked.emit()
        env.pump()
        self.assertEqual(([], False), (self.started, self.task.config[TURN_ONLY]))
        self.assertIn("用你的桌面跑，停止键必须能用。现在一个都没定。", texts_in(body))

    def test_on_my_desktop_it_counts_first_and_can_be_called_off(self):
        self.env.devices.capture = "WGC"
        body = self.ask()
        self.assertIn("点完有 5 秒，把手从鼠标键盘上拿开。", " ".join(texts_in(body)))
        body.go.clicked.emit()
        env.pump()
        self.assertEqual(([], True), (self.started, self.task.config[TURN_ONLY]))
        for _ in range(12):                                        # 数着的时候不能当成没开成
            self.clock[0] += .5
            if self.actions.counting() > 1:
                self.tick()
                self.assertIs(True, self.task.config[TURN_ONLY])
        self.actions.cancel_count()
        self.clock[0] += 1.
        self.tick()
        self.clock[0] += 10.
        self.tick()
        self.assertIs(False, self.task.config[TURN_ONLY], "数的时候点了「先不开始」")

    def test_countdown_really_starts_the_measurement(self):
        self.env.devices.capture = "WGC"
        body = self.ask()
        body.go.clicked.emit()
        for _ in range(9):
            self.clock[0] += .5
            self.tick()
        self.clock[0] += .6
        self.actions._tick()
        self.assertEqual([True], self.started)

    def test_next_real_run_is_never_a_measurement(self):
        """刚量完，下一拍还没到，就点了开始跑图。"""
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.log("转向校准完成")
        self.task.enabled = False
        self.clock[0] += 5.
        self.assertEqual("", self.actions.start_run(self.window))
        self.assertEqual([True, False], self.started, "第二次是真的跑图，开关已经写回去了")
        self.beat()
        self.assertIn("量好了，已经存下来。", texts_in(body))

    def test_called_off_then_a_real_run_right_away(self):
        """数着的时候点了「先不开始」，马上又点开始跑图。那一趟不能变成只量不跑，它的倒数也不能写成是在量。"""
        self.env.devices.capture = "WGC"
        body = self.ask()
        body.go.clicked.emit()
        self.clock[0] += 2.
        self.tick()
        self.actions.cancel_count()
        self.clock[0] += .5
        self.assertEqual("", self.actions.start_run(self.window))
        self.tick()
        self.assertFalse(self.a.watch().on())
        self.clock[0] += 5.1
        self.actions._tick()
        self.assertEqual([False], self.started)

    def test_a_blink_between_opening_the_game_and_starting(self):
        """等游戏打开和真的开始之间，框架有一瞬两边都不算。这时候把开关关了，就变成真跑一趟。"""
        body = self.ask()
        body.go.clicked.emit()
        self.tick()
        self.task.enabled = False
        self.tick()
        self.assertIs(True, self.task.config[TURN_ONLY])
        self.task.enabled = True
        self.clock[0] += 2.
        self.tick()
        self.assertIs(True, self.task.config[TURN_ONLY])
        self.assertTrue(body.stop.isVisible())

    def test_stop_while_counting_ends_it_at_once(self):
        self.env.devices.capture = "WGC"
        body = self.ask()
        body.go.clicked.emit()
        self.clock[0] += 1.
        self.tick()
        self.assertIn("4 秒后开始，先别碰鼠标键盘", texts_in(body))
        body.stop.clicked.emit()
        self.tick()
        self.assertIs(False, self.task.config[TURN_ONLY])
        self.assertIn("停下了，没量完。原来的数没动。", texts_in(body))

    def test_not_while_a_run_is_going(self):
        self.task.config[RISK] = self.task.enabled = True
        body = self.show("calib")
        self.assertFalse(body.start.isEnabled())
        self.assertIn("软件正忙着，停下以后再量。", texts_in(body))

    def test_measuring_started_in_the_task_list(self):
        """在「任务列表」里开着「仅校准转向」点的开始，状态条写「正在量」。这一页三块不能还写「正在跑图」。"""
        self.window._kibo_state.facts.testing = True
        self.task.config[RISK] = self.task.enabled = True
        for name in ("routeset", "habits", "calib"):
            with self.subTest(name):
                body = self.show(name)
                self.beat()
                shown = "".join(texts_in(body))
                self.assertNotIn("正在跑图", shown)
                self.assertNotIn("下一趟才生效", shown)
        self.assertFalse(body.start.isEnabled(), "正在量着，不能再点一次")
        self.assertIn("正在量，不用管它。", texts_in(body))

    def test_before_the_task_is_ready(self):
        self.env.executor.onetime_tasks.clear()
        body = self.show("calib")
        self.assertFalse(body.start.isEnabled())
        self.assertIn("软件还没准备好，过几秒再点。", texts_in(body))

    def test_says_it_moves_the_mouse(self):
        self.show("calib")
        self.assertIn("会动鼠标键盘", texts_in(self.frame))


class EveryPanel(AutoPanels):
    MINE = ("routeset", "habits", "calib")
    assert_fits = SettingPanels.assert_fits
    test_fits_when_narrowest_in_both_modes = SettingPanels.test_fits_when_narrowest_in_both_modes
    test_every_control_has_a_name_for_the_screen_reader = SettingPanels.test_every_control_has_a_name_for_the_screen_reader

    def test_four_keys_and_waiting_for_one_still_fit(self):
        self.task.config[SWAP_KEYS] = "1,2,3,4"
        body = self.show("habits")
        self.assert_fits(self.frame)
        body.go.clicked.emit()
        env.pump(0.05)                                             # 一层套一层，要转几轮才排好
        self.frame.resize(self.frame.spec.min_w, self.frame.tall(self.frame.spec.min_w))
        env.pump(0.05)
        self.assertEqual("按一个键…", body.go.text())
        self.assert_fits(self.frame)

    def test_busiest_looks_still_fit(self):
        self.draw("从湖边一直画到唤雷遗迹那条最长的线")
        self.record()
        self.task.config.update({SOURCE: MINE, FOLLOW: True, LOW: 6., "启用避障": False})
        for name in ("routeset", "habits", "calib"):
            body = self.show(name)
            if name == "habits":
                self.running()
                body.reset.clicked.emit()
            elif name == "calib":
                self.task.config[RISK] = self.task.enabled = False
                self.beat()
                body.start.clicked.emit()
            env.pump()
            self.frame.resize(self.frame.spec.min_w, max(self.frame.tall(self.frame.spec.min_w), self.frame.spec.least() if self.frame.spec.grow else 0))
            env.pump()
            with self.subTest(name):
                self.assert_fits(self.frame)


if __name__ == "__main__":
    unittest.main()
