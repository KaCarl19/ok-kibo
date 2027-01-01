import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from src.kibo import mounts as m
from src.tasks.KiboRouteTask import KiboRouteTask, _flight_settings


class MountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        with patch("src.tasks.KiboRouteTask.RecordBook"):
            self.task = task = KiboRouteTask(Mock(), Mock())
        task.config = task.default_config.copy()
        task.config[m.METHOD] = m.AUTO  # 这些用例覆盖「先指向再点击」回退；默认已改为仅点击
        task.config.update({"路线来源": "路线文件", m.USE: m.AUTOMATIC})      # 跑整张图不换坐骑，默认也不换：这里测的是自己画的线、选了「自动」的
        # 使用任务真实的输入分派。助手、前台、帧与计时等待均离线替代。
        task._child = Mock()
        task.sleep = Mock()
        task.log_info = Mock()
        task._in_combat = Mock(return_value=False)
        self.frame = np.random.default_rng(18).integers(0, 125, (270, 480, 3), dtype=np.uint8)
        cv2.ellipse(self.frame, (240, 130), (42, 42), 0, -105, -75, (220, 220, 220), -1)
        task.next_frame = Mock(return_value=self.frame)
        self.layout = [
            dict(dir="上", x=.50, y=.27, badges=["绿", "橙"]), dict(dir="右", x=.62, y=.48, badges=["绿"]),
            dict(dir="右下", x=.59, y=.63, badges=["橙"])]
        self.write_wheel()
        self.wheel = m.load_wheel(self.root)
        self.slot = self.wheel[0]["上"]
        self.state = Mock(return_value=SimpleNamespace(located=True, mounted=True, m_per_px=1,
                                                      x=1., y=2., region="test"))

    def wheel_world(self, sticky=False):
        """轮盘只在按住 T 时可见；sticky=True 时松开 T 后仍停留打开，点头像或 Esc 才关（子会话实测）。"""
        task, blank = self.task, np.zeros_like(self.frame)
        world = SimpleNamespace(held=False, open=False)

        def child_call(cmd, **kwargs):
            if cmd == "key_down" and kwargs.get("key") == "t":
                world.held = True
            elif cmd == "key_up" and kwargs.get("key") == "t":
                world.held, world.open = False, sticky
            elif cmd == "click" and not world.held:
                world.open = False
            return {}

        def send_key(key, *args, **kwargs):
            if key == "esc":
                world.open = False

        task._child.call.side_effect = child_call
        task.send_key = Mock(side_effect=send_key)
        task.next_frame = Mock(side_effect=lambda: self.frame if world.held or world.open else blank)
        return world

    def write_wheel(self):
        (self.root / "wheel.json").write_text(json.dumps(dict(screen=[480, 270], slots=self.layout, image="wheel_20261210_0300.png")), "utf-8")
        (self.root / "wheel_20261210_0300.png").write_bytes(cv2.imencode(".png", self.frame)[1].tobytes())

    def test_direction_to_pixel_delta(self):
        for name, x, y, dx, dy in (
                ("上", .50, .27, 0, -248), ("右上", .59, .31, 173, -205),
                ("右", .62, .48, 230, -22), ("右下", .59, .63, 173, 140),
                ("下", .50, .69, 0, 205), ("左下", .41, .63, -173, 140),
                ("左", .37, .47, -250, -32), ("左上", .41, .31, -173, -205)):
            with self.subTest(name=name):
                slot = m.Slot(name, x, y, True)
                self.assertEqual(slot.delta(1920, 1080), (dx, dy))
                self.assertEqual(slot.delta(3840, 2160), (round((x-.5)*3840), round((y-.5)*2160)))

    def test_wheel_proof_and_safe_layout(self):
        slots, ref = self.wheel
        self.assertTrue(m.matches_wheel(self.frame, ref, slots, self.slot))
        self.assertEqual(m.highlighted(self.frame), "上")
        covered = self.frame.copy()
        covered[62:82, 230:250] = 0
        self.assertFalse(m.matches_wheel(covered, ref, slots, self.slot))
        self.assertIsNone(m.highlighted(np.zeros_like(self.frame)))
        self.layout[0].update(x=.5, y=.5)
        self.write_wheel()
        with self.assertRaises(ValueError):
            m.load_wheel(self.root)

    def test_orange_selection_and_explicit_list(self):
        slots = self.wheel[0]
        self.assertEqual(m.calibration_slots(slots, ""), ["上", "右下"])
        self.assertEqual(m.calibration_slots(slots, "右下， 右,右下"), ["右下", "右"])
        with self.assertRaises(ValueError):
            m.calibration_slots(slots, "上,左")

    def test_defaults_and_risk_refusal_send_no_input(self):
        task = self.task
        self.assertEqual(task.default_config[m.USE], m.NONE)
        with self.assertRaisesRegex(RuntimeError, "风险"):
            task._prepare_mounts(self.state, self.root)
        task.config[m.USE] = m.NONE
        self.assertFalse(task._prepare_mounts(self.state, self.root / "不存在"))
        task.config[m.BATCH] = True
        with self.assertRaisesRegex(RuntimeError, "风险"):
            task._prepare_mounts(self.state, self.root)
        task.run()  # 真实入口也必须先检查风险
        task._child.call.assert_not_called()

    def test_move_then_click_after_failed_hud_uses_only_verified_tile(self):
        task = self.task
        self.wheel_world()
        task._wheel_hud = Mock(side_effect=["步行", None, "步行", "空中"])
        cfg = m.effective(task.config, {m.UP: 11.})
        self.assertEqual(task._switch_mount(self.state, self.wheel, self.slot, cfg), "空中")
        self.assertEqual(_flight_settings(task)[m.UP], 11.)
        self.assertEqual(task.config[m.UP], 8.)
        self.assertEqual(task._child.call.call_args_list, [
            call("key_down", key="t"), call("move_relative", dx=0, dy=-62), call("key_up", key="t"),
            call("key_down", key="t"), call("click", x=.5, y=.27), call("key_up", key="t")])
        self.assertFalse(task._pressed)

    def test_hud_failure_retries_then_stops_without_installing_profile(self):
        task = self.task
        task.config[m.METHOD] = m.CLICK
        self.wheel_world()
        task._wheel_hud = Mock(side_effect=["步行", None, "步行", "陆行"])
        with self.assertRaisesRegex(RuntimeError, "两次未确认"):
            task._switch_mount(self.state, self.wheel, self.slot, m.DEFAULTS)
        self.assertEqual(task._child.call.call_args_list.count(call("click", x=.5, y=.27)), 2)
        self.assertIs(_flight_settings(task), task.config)

    def test_click_rechecks_wheel_that_stays_open_after_release(self):
        task = self.task
        self.wheel_world(sticky=True)
        # 轮盘开着时不再先判断步行（右侧提示仍是步行，会再按 T 把轮盘关掉），直接点头像
        task._wheel_hud = Mock(side_effect=["步行", None, "地面"])
        self.assertEqual(task._switch_mount(self.state, self.wheel, self.slot, m.DEFAULTS), "地面")
        self.assertEqual(task._child.call.call_args_list, [
            call("key_down", key="t"), call("move_relative", dx=0, dy=-62), call("key_up", key="t"),
            call("click", x=.5, y=.27)])

    def test_click_again_after_release_when_wheel_stays_open(self):
        """子会话实测：按住 T 时点头像不生效；松开后轮盘停留打开，再点一次才选中。"""
        task = self.task
        task.config[m.METHOD] = m.CLICK
        self.wheel_world(sticky=True)
        task._wheel_hud = Mock(side_effect=["步行", "空中"])
        self.assertEqual(task._switch_mount(self.state, self.wheel, self.slot, m.DEFAULTS), "空中")
        self.assertEqual(task._child.call.call_args_list, [
            call("key_down", key="t"), call("click", x=.5, y=.27), call("key_up", key="t"),
            call("click", x=.5, y=.27)])

    def test_click_waits_for_slow_wheel(self):
        """子会话里按下 T 约 1.3–1.9 秒后轮盘才展开稳定：前几帧认不出也要继续等，认出后才点。"""
        task = self.task
        blank = np.zeros_like(self.frame)
        task.next_frame = Mock(side_effect=[blank] * 6 + [self.frame] * 4)
        self.assertTrue(task._wheel_action(self.wheel, self.slot, m.CLICK))
        self.assertIn(call("click", x=.5, y=.27), task._child.call.call_args_list)
        self.assertEqual(task.next_frame.call_count, 7)

    def test_wheel_open_needs_two_badges(self):
        self.assertFalse(m.wheel_open(np.zeros_like(self.frame)))
        self.assertFalse(m.wheel_open(None))

    def test_wheel_tabs_bar_not_cloud(self):
        """轮盘顶部「坐骑 | 载具」页签：选中侧亮白条、另一侧暗；整片白云不算（2026-12-10 城里灯火误判）。"""
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frame[155:178, 745:905] = 255  # 选中的「坐骑」页签
        self.assertTrue(m.wheel_tabs(frame))
        cloud = frame.copy()
        cloud[100:220, 700:1250] = 255
        self.assertFalse(m.wheel_tabs(cloud))
        self.assertFalse(m.wheel_tabs(np.zeros_like(frame)))

    def test_failed_switch_closes_wheel_left_open(self):
        """换坐骑失败后轮盘停留打开会挡住地图键：放弃前按 Esc 关掉。"""
        task = self.task
        task.config[m.METHOD] = m.CLICK
        world = self.wheel_world(sticky=True)
        task._child.call.side_effect = (lambda cmd, **kw: world.__dict__.update(
            held=cmd == "key_down" or (world.held and cmd != "key_up"),
            open=world.open or cmd == "key_up") or {})  # 点头像也关不掉
        task._wheel_hud = Mock(side_effect=["步行", None, None])
        with self.assertRaisesRegex(RuntimeError, "两次未确认"):
            task._switch_mount(self.state, self.wheel, self.slot, m.DEFAULTS)
        task.send_key.assert_any_call("esc")
        self.assertFalse(world.open)

    def test_fresh_hud_retry_accepts_only_positive_flight_cues(self):
        task = self.task
        task.ocr = Mock(side_effect=[[], [SimpleNamespace(name="菜单")], [SimpleNamespace(name="提升高度 Space")]])
        self.assertEqual(task._wheel_hud(), "空中")
        self.assertEqual(task.next_frame.call_count, 3)
        self.assertEqual(m.flight_hud("双击空格起飞"), "地面")
        self.assertEqual(m.flight_hud("退出骑乘 跳跃"), "陆行")
        self.assertIsNone(m.flight_hud("无法起飞"))

    def test_unmatched_frame_and_capture_error_release_t_without_click(self):
        task = self.task
        task.next_frame.return_value = np.zeros_like(self.frame)
        self.assertFalse(task._wheel_action(self.wheel, self.slot, m.CLICK))
        task.next_frame.side_effect = RuntimeError("截帧中断")
        with self.assertRaisesRegex(RuntimeError, "中断"):
            task._wheel_action(self.wheel, self.slot, m.CLICK)
        self.assertEqual(task._child.call.call_args_list,
                         [call("key_down", key="t"), call("key_up", key="t")] * 2)

    def test_air_descends_then_dismounts(self):
        task = self.task
        task._wheel_hud = Mock(side_effect=["空中", "空中", "地面", "步行"])
        task._tap = Mock()
        task.send_key_down = Mock(); task.send_key_up = Mock()
        self.assertTrue(task._wheel_walk(self.state))
        task.send_key_down.assert_called_once_with("ctrl")
        task.send_key_up.assert_called_once_with("ctrl")
        task._tap.assert_called_once_with("t", .08)

    def test_profile_merge_readback_and_once_before_route(self):
        task = self.task
        task.config.update({m.USE: "上", m.DOWN: 7., "我已了解键鼠模拟的封号风险": True})
        m.save_params(self.root, "上", {m.SUMMON: 2.2, m.GAP: .65, m.LEVEL: 850, m.UP: 11.})
        task._wheel_hud = Mock(side_effect=["步行", "步行", "步行", "地面"])
        task._tap = Mock()
        self.assertFalse(task._prepare_mounts(self.state, self.root))
        task._tap.assert_called_once_with("space", 2.2)
        task._child.call.assert_any_call("move_relative", dx=0, dy=-62)
        cfg = _flight_settings(task)
        self.assertEqual((cfg[m.UP], cfg[m.DOWN], cfg[m.LEVEL], cfg[m.GAP]), (11., 7., 850, .65))
        task._wheel_hud = Mock(return_value="空中")
        task._wheel_takeoff("地面", cfg)
        self.assertIn(call(.65), task.sleep.call_args_list)
        self.assertNotEqual(task.config[m.LEVEL], cfg[m.LEVEL])
        self.assertEqual(m.read_params(self.root)["上"][m.SUMMON], 2.2)

    def test_installed_copy_without_wheel_json_reads_live_wheel(self):
        """安装版没有 user_data/mounts/wheel.json：指定坐骑格时改为按住 T 读当前轮盘（2026-12-10 实测报错）。"""
        task = self.task
        task.config.update({m.USE: "上", "我已了解键鼠模拟的封号风险": True})
        import tempfile
        with tempfile.TemporaryDirectory() as empty:
            empty = Path(empty)
            task._inspect_mount_wheel = Mock(return_value=self.wheel)
            task._switch_mount = Mock(return_value="地面")
            self.assertFalse(task._prepare_mounts(self.state, empty))
            task._inspect_mount_wheel.assert_called_once()
            self.assertEqual(task._switch_mount.call_args[0][2].direction, "上")

    def test_specified_slot_failure_falls_back_to_current_mount(self):
        task = self.task
        task.config.update({m.USE: "上", "我已了解键鼠模拟的封号风险": True})
        task.log_info = Mock()
        import tempfile
        with tempfile.TemporaryDirectory() as empty:
            task._inspect_mount_wheel = Mock(side_effect=RuntimeError("未确认骑乘轮盘"))
            self.assertFalse(task._prepare_mounts(self.state, Path(empty)))
        self.assertIn("本轮直接用当前坐骑", task.log_info.call_args[0][0])

    def test_batch_data_and_failed_slot_preserves_old_params(self):
        task = self.task
        task.config.update({m.BATCH: True, "我已了解键鼠模拟的封号风险": True})
        m.save_params(self.root, "右下", {m.LEVEL: 901})
        task._switch_mount = Mock(return_value="空中")
        task._level_camera = Mock(return_value=self.frame)
        def calibrate(state, on_frame, on_sample):
            on_frame(self.frame, .4, 2)
            on_sample(dict(target=2, held_seconds=4., result="下探已触地"))
            if task._switch_mount.call_count == 2:
                raise RuntimeError("第二格中止")
            return dict(fits={"速度比和偏移": dict(ratio=1.25)})
        task._calibrate_climb = calibrate
        task._prepare_mounts(self.state, self.root)  # 单格失败后继续其他格（2026-12-10）
        saved = m.read_params(self.root)
        self.assertEqual(saved["上"][m.UP], 10.)
        self.assertEqual(saved["右下"], {m.LEVEL: 901})
        self.assertNotIn("右", saved)
        log, = self.root.glob("calib_*.jsonl")
        rows = [json.loads(x) for x in log.read_text("utf-8").splitlines()]
        self.assertIn("中止", [r["event"] for r in rows])
        self.assertEqual([r["slot"] for r in rows if r["event"] == "完成"], ["上"])
        shots = [r for r in rows if r["slot"] == "上" and r["event"] == "截图"]
        self.assertEqual([r["stage"] for r in shots], ["起飞后", "放平后", "下探中"])
        self.assertEqual(shots[-1]["ctrl_seconds"], .4)
        for row in shots:
            encoded = (self.root / row["file"]).read_bytes()
            np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(encoded, np.uint8), 1), self.frame)

    def auto_fixture(self):
        frame = np.zeros((1080,1920,3), np.uint8)
        rng = np.random.default_rng(7)
        for x, y in ((960,292),(1198,518),(960,745)):
            frame[y-30:y+30,x-30:x+30] = rng.integers(0,255,(60,60,3),dtype=np.uint8)
            cv2.circle(frame,(x+54,y-45),8,(0,160,255),2)
            frame[y-75:y-65, x+48:x+60] = (60,200,40)  # 绿色陆地徽章（在橙色上方）
        self.task.config["我已了解键鼠模拟的封号风险"] = True
        wheel = m.live_slots(frame)
        self.assertEqual(list(wheel[0]), ["上","右","下"])
        label = SimpleNamespace(x=20,y=30,width=50,height=12,name="编辑轮盘")
        frame[30:42:2,20:70] = 255
        reference = m.WheelReference.capture(frame,wheel[1],label)
        self.task._inspect_mount_wheel = Mock(return_value=(wheel[0],reference))
        self.task._mount_trial_site = Mock(return_value=True)
        self.task._switch_mount = Mock()
        self.task._on_a_flyer = Mock(return_value=False)          # 开始时站着，要去轮盘里挑
        return frame, wheel

    def test_auto_swap_priority_and_ambiguous_icons(self):
        frame, (slots, icons) = self.auto_fixture()
        saved = {m.profile_key(icons[name]): {"图标":icons[name], "能力":ability,
                 "calibration":{"fit":{"ratio":1}}, "贴地验证次数":3}
                 for name, ability in (("右","只能飞"), ("上","能跑能飞"))}
        # 交换实际头像像素，重新扫描整张轮盘。
        a,b = frame[262:322,930:990], frame[488:548,1168:1228]
        a[:],b[:] = b.copy(),a.copy()
        swapped = m.live_slots(frame)[1]
        self.assertEqual(m.profile_order(swapped,saved), [
            (0,"右",m.profile_key(icons["上"])), (1,"上",m.profile_key(icons["右"])), (2,"下",None)])
        near = np.frombuffer(bytes.fromhex(icons["上"]),np.uint8).copy()
        near[:50] ^= 1
        saved["icon-similar"] = dict(saved[m.profile_key(icons["上"])], 图标=near.tobytes().hex())
        self.assertIn((2,"右",None),m.profile_order(swapped,saved))
        reference = self.task._inspect_mount_wheel.return_value[1]
        self.assertFalse(m.matches_wheel(frame,reference,slots,slots["上"]))
        self.assertTrue(m.matches_wheel(frame,reference,slots,slots["下"]))
        frame[30:42,20:70] = 0
        self.assertFalse(m.matches_wheel(frame,reference,slots,slots["下"]))

    def test_auto_cache_short_circuits_before_trial(self):
        _, (_,icons) = self.auto_fixture()
        for name, ability in (("上","只能飞"),("下","能跑能飞")):
            m.save_params(self.root,m.profile_key(icons[name]),{"图标":icons[name],"能力":ability,
                          "calibration":{"fit":{"ratio":1}}, "贴地验证次数":4})
        self.task._switch_mount.return_value = "地面"
        self.task._collect_mount = Mock()
        self.assertFalse(self.task._prepare_mounts(self.state,self.root))
        self.assertEqual(self.task._switch_mount.call_args.args[2].direction,"下")
        self.task._switch_mount.assert_called_once()
        self.task._mount_trial_site.assert_not_called()
        self.task._collect_mount.assert_not_called()

    def test_inspect_requires_wheel_label_and_only_closes_verified_wheel(self):
        frame, _ = self.auto_fixture()
        del self.task._inspect_mount_wheel
        self.task._wheel_walk = Mock(return_value=True)
        self.task.send_key = Mock()
        self.task.next_frame.return_value = frame
        self.task.ocr = Mock(return_value=[])
        with self.assertRaisesRegex(RuntimeError,"未确认骑乘轮盘"):
            self.task._inspect_mount_wheel(self.state)
        self.task.send_key.assert_not_called()
        self.task.ocr.return_value = [SimpleNamespace(x=20,y=30,width=50,height=12,name="编辑轮盘")]
        slots, reference = self.task._inspect_mount_wheel(self.state)
        self.assertTrue(m.matches_wheel(frame,reference,slots,slots["上"]))
        self.task.send_key.assert_called_once_with("esc")

    def test_auto_first_fit_reused_after_restart(self):
        _, (_,icons) = self.auto_fixture()
        self.task._switch_mount.return_value = "地面"
        self.task._wheel_hud = Mock(return_value="空中")
        self.task.send_key = Mock()
        self.task._level_camera = Mock(return_value=self.frame)
        def calibrate(state,on_frame,on_sample):
            state()
            on_frame(self.frame,1.,2)
            return {"fits":{"速度比和偏移":{"ratio":1.5}}}
        self.task._calibrate_climb = Mock(side_effect=calibrate)
        self.assertFalse(self.task._prepare_mounts(self.state,self.root))
        row = m.read_params(self.root)[m.profile_key(icons["上"])]
        self.assertEqual((row["能力"],row[m.UP]),("能跑能飞",12.))
        self.task._mount_params = None
        self.assertFalse(self.task._prepare_mounts(self.state,self.root))
        self.task._calibrate_climb.assert_called_once()
        self.assertEqual(self.task._switch_mount.call_args.args[3][m.UP],12.)

    def test_auto_unknown_land_then_fly_only(self):
        _, (_,icons) = self.auto_fixture()
        self.task._switch_mount.side_effect = [m.Unconfirmed(), "陆行", "空中"]
        self.task._collect_mount = Mock(return_value={"calibration":{"fit":{"ratio":1}},
                                                      "贴地验证次数":4, m.UP:10.})
        self.assertFalse(self.task._prepare_mounts(self.state,self.root))
        saved = m.read_params(self.root)
        self.assertNotIn(m.profile_key(icons["上"]),saved)
        self.assertEqual(saved[m.profile_key(icons["右"])]["能力"],"只能跑")
        self.assertEqual(saved[m.profile_key(icons["下"])]["能力"],"只能飞")
        self.assertTrue(self.task._fly_only)
        self.assertEqual(self.task._mount_params[m.UP],10.)

    def test_auto_skips_fly_only_slots(self):
        """有能跑能飞的格子时不试只能飞的；只剩只能飞的格子时改用它们；一只飞行坐骑都没有时说明原因。"""
        frame, (slots, icons) = self.auto_fixture()
        fly_only = {d: m.Slot(s.direction, s.x, s.y, True, d == "下") for d, s in slots.items()}
        reference = self.task._inspect_mount_wheel.return_value[1]
        self.task._inspect_mount_wheel.return_value = (fly_only, reference)
        self.task._switch_mount.return_value = "地面"
        self.task._collect_mount = Mock(return_value={"calibration": {"fit": {"ratio": 1}}})
        self.task._prepare_mounts(self.state, self.root)
        self.assertEqual([c.args[2].direction for c in self.task._switch_mount.call_args_list], ["下"])
        air = {d: m.Slot(s.direction, s.x, s.y, True, False) for d, s in slots.items()}
        self.task._inspect_mount_wheel.return_value = (air, reference)
        self.task._switch_mount.reset_mock()
        self.task.log_info = Mock()
        self.task._prepare_mounts(self.state, self.root)
        self.task._switch_mount.assert_called()
        self.assertTrue(any("改用只能飞" in c.args[0] for c in self.task.log_info.call_args_list))
        none = {d: m.Slot(s.direction, s.x, s.y, False, False) for d, s in slots.items()}
        self.task._inspect_mount_wheel.return_value = (none, reference)
        self.task._switch_mount.reset_mock()
        self.task.log_info = Mock()
        self.assertFalse(self.task._prepare_mounts(self.state, self.root))
        self.task._switch_mount.assert_not_called()
        self.assertIn("没有飞行坐骑", self.task.log_info.call_args.args[0])

    def test_auto_unknown_or_land_reports_no_flight(self):
        self.auto_fixture()
        self.task._switch_mount.side_effect = [None, m.Unconfirmed(), "陆行"]
        # 首次安装的玩家：自动选坐骑失败不停跑，改用当前坐骑并说明原因（2026-12-10）
        self.task.log_info = Mock()
        self.assertFalse(self.task._prepare_mounts(self.state,self.root))
        self.assertIn("轮盘里没有可用的飞行坐骑标定", self.task.log_info.call_args.args[0])
        self.assertEqual(len(m.read_params(self.root)),1)
        self.assertIsNone(self.task._mount_params)

    def test_trial_site_checks_location_combat_terrain_and_obstacles(self):
        sample = self.state()
        sample.x = sample.y = 60.
        labels = np.ones((30,30),np.int32)
        zone, obstacles = Mock(), Mock()
        zone.contains.return_value = obstacles.contains.return_value = False
        with patch("src.kibo.no_go.zones",return_value=[zone]), patch(
                "src.tasks.KiboRouteTask.flight_zones",return_value=labels), patch(
                "src.kibo.obstacles.regional",return_value=obstacles):
            self.assertTrue(self.task._mount_trial_site(sample))
            zone.contains.return_value = True
            self.assertFalse(self.task._mount_trial_site(sample))
            zone.contains.return_value = False
            obstacles.contains.return_value = True
            self.assertFalse(self.task._mount_trial_site(sample))
            obstacles.contains.return_value = False
            labels[14,15] = 0
            self.assertFalse(self.task._mount_trial_site(sample))
            labels[14,15] = 1
            self.task._in_combat.return_value = True
            self.assertFalse(self.task._mount_trial_site(sample))
            self.task._in_combat.return_value = False
            sample.located = False
            self.assertFalse(self.task._mount_trial_site(sample))

    def test_auto_unsafe_site_defers_and_interruption_discards_fit(self):
        self.auto_fixture()
        self.task._mount_trial_site.return_value = False
        with self.assertRaisesRegex(RuntimeError,"推迟"):
            self.task._auto_mount(self.state,self.root)
        self.task._switch_mount.assert_not_called()
        self.task._mount_trial_site.side_effect = [True,True,False]
        self.task._switch_mount.return_value = "地面"
        self.task._collect_mount = Mock(return_value={"calibration":{"fit":{"ratio":1}}})
        self.task.log_info = Mock()
        self.assertFalse(self.task._prepare_mounts(self.state,self.root))
        self.assertIn("丢弃", self.task.log_info.call_args.args[0])
        self.assertEqual(m.read_params(self.root),{})
        self.assertIsNone(self.task._mount_params)
        self.task._child.call.assert_called_with("release_all")

    def test_bad_params_are_not_overwritten(self):
        path = self.root / "params.json"
        path.write_text("[", "utf-8")
        with self.assertLogs("src.kibo.mounts", "WARNING"):
            m.save_params(self.root, "上", m.DEFAULTS)
        kept, = self.root.glob("params.broken-*.json")
        self.assertEqual(("[", {"上": m.DEFAULTS}), (kept.read_text("utf-8"), m.read_params(self.root)), "坏的收到一边，新量的照存")

    def test_two_completed_mounts_keep_independent_fits_and_probe_timing(self):
        task = self.task
        task.config.update({m.BATCH: True, "我已了解键鼠模拟的封号风险": True})
        m.save_params(self.root, "右下", {m.DOWN: 6., "备注": "保留"})
        def switch(state, wheel, slot, cfg):
            task._mount_params = cfg
            return "空中"
        task._switch_mount = Mock(side_effect=switch)
        task._level_camera = Mock(return_value=self.frame)
        task._landed = Mock(return_value=False)
        task._wheel_hud = Mock(side_effect=["地面", "空中"] * 8)
        task._tap_interrupted = None
        task._tap = Mock(side_effect=lambda key, duration: duration)
        durations = iter([0, 2, 4, 6, 8] * 2)
        def probe(nav, sample, region, on_frame):
            duration = next(durations)
            on_frame(self.frame, .3)
            ratio = 1.25 if nav.flight.down == 8. else 1.5
            return "下探已触地", 1.2 + ratio * duration, sample
        task._descend_probe = Mock(side_effect=probe)
        self.assertTrue(task._prepare_mounts(self.state, self.root))
        saved = m.read_params(self.root)
        self.assertAlmostEqual(saved["上"][m.UP], 10.)
        self.assertAlmostEqual(saved["右下"][m.UP], 9.)
        self.assertEqual(saved["右下"]["备注"], "保留")
        self.assertEqual(task._tap.call_count, 8)
        log, = self.root.glob("calib_*.jsonl")
        rows = [json.loads(x) for x in log.read_text("utf-8").splitlines()]
        for name in saved:
            self.assertEqual(len(list((self.root / name).glob("*.png"))), 3)
            self.assertEqual([r["target"] for r in rows if r["slot"] == name and r["event"] == "升降"],
                             [0, 2, 4, 6, 8])
            self.assertEqual(next(r["target"] for r in rows
                                  if r["slot"] == name and r.get("stage") == "下探中"), 0)


if __name__ == "__main__":
    unittest.main()


class GroundBadgeTests(unittest.TestCase):
    """主人 2026-12-10：要用的坐骑右上角同时有绿色（陆地）和橙色（飞行）图标。"""

    SHOT = Path(__file__).resolve().parents[1] / "user_data/mounts/wheel_20261210_0300.png"

    def frame(self, size):
        # 游戏截图只留本地（不提交）；没有就跳过。
        import cv2
        if not self.SHOT.is_file():
            self.skipTest("本机没有开发号轮盘截图")
        return cv2.resize(cv2.imread(str(self.SHOT)), size)

    def test_only_green_and_orange_slots_count_as_ground(self):
        for size in ((1280, 720), (1920, 1080), (2560, 1440)):
            slots, _ = m.live_slots(self.frame(size))
            self.assertEqual(sorted(d for d, s in slots.items() if s.ground), sorted(["上", "右下"]), size)

    def test_profile_order_skips_fly_only(self):
        icons = {d: "00" * 32 * 32 * 3 for d in ("上", "右上", "右下")}
        order = [d for _, d, _ in m.profile_order(icons, {}, {"上", "右下"})]
        self.assertEqual(sorted(order), sorted(["上", "右下"]))


class WheelMovedTests(unittest.TestCase):
    """2026-12 中旬游戏改版，整个轮盘往下挪了 64 像素（1080p），上面的页签没动。两种位置都要认得：老服、没更新的还是原来那样。"""

    def wheel(self, down, lit=None):
        frame, rng = np.zeros((1080, 1920, 3), np.uint8), np.random.default_rng(7)
        if lit is not None:
            angle = 45 * m.DIRECTIONS.index(lit) - 90
            cv2.ellipse(frame, (960, 518 + down), (170, 170), 0, angle - 14, angle + 14, (220, 220, 220), -1)
        for x, y in ((960, 292 + down), (1198, 518 + down), (960, 745 + down)):
            frame[y-30:y+30, x-30:x+30] = rng.integers(0, 255, (60, 60, 3), dtype=np.uint8)
            cv2.circle(frame, (x+54, y-45), 8, (0, 160, 255), 2)
            frame[y-75:y-65, x+48:x+60] = (60, 200, 40)
        return frame

    def test_both_places_are_read(self):
        (old, old_icons), (new, new_icons) = (m.live_slots(self.wheel(down)) for down in (0, 64))
        self.assertEqual((["上", "右", "下"],) * 2, (list(old), list(new)))
        for name in old:
            self.assertAlmostEqual(64 / 1080, new[name].y - old[name].y, places=3)
            self.assertEqual((old[name].x, old[name].orange, old[name].ground), (new[name].x, new[name].orange, new[name].ground))
            self.assertLessEqual(m.icon_distance(old_icons[name], new_icons[name]), .027, "同一只，换了位置还认得是它")

    def test_the_lit_sector_in_both_places(self):
        for down in (0, 64):
            for name in m.DIRECTIONS:
                with self.subTest(down=down, name=name):
                    self.assertEqual(name, m.highlighted(self.wheel(down, name)))
            self.assertIsNone(m.highlighted(self.wheel(down)))

    def test_a_saved_wheel_may_have_either_place(self):
        def saved(down, slip=0.):
            with TemporaryDirectory() as folder:
                cv2.imwrite(str(Path(folder) / "wheel.png"), self.wheel(round(down * 1080)))
                rows = [dict(dir="上", x=.5, y=.27 + down + slip, badges=["橙"]), dict(dir="下", x=.5, y=.69 + down, badges=["橙"])]
                (Path(folder) / "wheel.json").write_text(json.dumps(dict(screen=[1920, 1080], image="wheel.png", slots=rows)), encoding="utf-8")
                return m.load_wheel(Path(folder))[0]
        for down in (0., 64 / 1080):
            self.assertEqual({"上", "下"}, set(saved(down)))
        for slip in (-.05, .12):
            with self.assertRaises(ValueError):
                saved(0., slip)


class ReplayMountTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(m, "ROOT", Path(self.enterContext(TemporaryDirectory())) / "mounts"))         # 挑坐骑以前会建这个文件夹，别建到用户那里

    def test_replay_routes_keep_current_mount(self):
        """整图路线、自己的录制都是照一种坐骑飞的：自动选坐骑会试骑别的并留在上面，不许去选。整图指定了哪一格也不看。"""
        from src.tasks.KiboRouteTask import FULL_MAP, MY_REPLAY
        for source, slot in ((FULL_MAP, m.AUTOMATIC), (FULL_MAP, "上"), (MY_REPLAY, m.AUTOMATIC)):
            task = KiboRouteTask.__new__(KiboRouteTask)
            task.config = {m.USE: slot, "我已了解键鼠模拟的封号风险": True, "路线来源": source}
            task._auto_mount = task._use_slot = Mock()
            self.assertFalse(task._prepare_mounts(Mock()))
            task._auto_mount.assert_not_called()

    def test_other_errands_keep_the_mount_too(self):
        """玩家（1.1.2）：去捡蛋时先换坐骑，结果没起飞。已经骑好了的，不开轮盘、不赶他下来。用户点名了哪一格的照换。"""
        from src.tasks.KiboRouteTask import CHESTS, EGGS, GOTO, HUNT
        for source in (EGGS, CHESTS, HUNT, GOTO):
            with self.subTest(source):
                task = Mock(config={m.USE: m.AUTOMATIC, "我已了解键鼠模拟的封号风险": True, "路线来源": source})
                self.assertFalse(KiboRouteTask._prepare_mounts(task, Mock()))
                task._auto_mount.assert_not_called()
                task._wheel_walk.assert_not_called()
                self.assertIn("不换坐骑", task.log_info.call_args.args[0])
                task.config[m.USE] = "上"
                KiboRouteTask._prepare_mounts(task, Mock())
                task._use_slot.assert_called_once()

    def test_already_on_one_that_flies(self):
        """别的路线：右下的提示写着飞得起来的，就骑着它；只能跑的、站着的、看不出来的，才去轮盘里挑。"""
        for hint, picks in (("空中", 0), ("地面", 0), ("陆行", 1), ("步行", 1), (None, 1)):
            with self.subTest(hint):
                task = Mock(config={m.USE: m.AUTOMATIC, "我已了解键鼠模拟的封号风险": True, "路线来源": "路线文件"})
                task._wheel_hud.return_value, task._auto_mount.return_value = hint, False
                task._on_a_flyer = lambda: KiboRouteTask._on_a_flyer(task)
                self.assertFalse(KiboRouteTask._prepare_mounts(task, Mock()))
                self.assertEqual(picks, task._auto_mount.call_count)

    def test_own_route_still_picks_mount(self):
        task = Mock()
        task.config = {m.USE: m.AUTOMATIC, "我已了解键鼠模拟的封号风险": True, "路线来源": "路线文件"}
        task._wheel_requested.return_value = True
        task._auto_mount.return_value = False
        KiboRouteTask._prepare_mounts(task, Mock())
        task._auto_mount.assert_called_once()
