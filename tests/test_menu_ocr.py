"""模拟三路菜单守卫。无真实设备、窗口、通道、模型或玩家数据。"""
from dataclasses import dataclass, replace
from inspect import signature
from math import inf, nan, nextafter
import sys
import time
from threading import Event
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import camera, menu_ocr, mesh_station
from src.kibo.patrol_mesh.apc_flight import Hold

GOOD = ("星结奇波", "唤回奇波", "开启骑乘轮盘长按", "动作表情")
PART = GOOD[1:]


@dataclass(frozen=True)
class Fix:
    generation: int = 7
    frame: float = 9.9
    received: float = 9.96
    region: str = "xysg"
    xy: tuple = (5., 6.)
    scale: float = .5
    valid: bool = True
    mounted: bool | None = False


class OpeningTests(TestCase):
    def setUp(self):
        self.tick = 2.
        self.wall = 10.
        self.mono = 2.
        self.frame = np.full((720, 1280, 3), 94, np.uint8)
        self.frame[352:466, 988:1021] = (145, 22, 98)
        self.frames = NS(clock=lambda: self.mono, wall=lambda: self.wall, window=(17, 1280, 720),
                         generation=7, source=(71, 1.5), session=2, read=Mock(side_effect=AssertionError))
        self.fix = Fix()
        self.fresh = replace(self.fix, frame=10., received=10.03, mounted=None)
        self.reader = NS(frames=self.frames, menu_frame=Mock(side_effect=self.sample))
        self.channel = Mock()
        self.channel.send.return_value = dict(ok=True, idle=True, child_guard_v1=True, helper_version=camera.VERSION,
                                              held_seconds=.065, msg="完成", card_page_v1=True)
        self.original = Mock()
        self.original.ocr.side_effect = AssertionError("不能回退串行读屏")
        self.guard, self.stage, self.sleep = Mock(), Mock(), Mock()
        self.calls = []
        self.labels = {720:PART, 266:GOOD, 532:GOOD}
        self.hook = lambda height: None
        self.mount = NS(mounted=False)
        self.special = False
        self.fly = False
        self.circle = (2, 3, 4)
        self.enterContext(patch.dict(sys.modules, {
            "apmap.bsm.calibrate": NS(detect_minimap=lambda _: self.circle, roi_bounds=lambda *a: (),
                                      crop_roi=lambda f,b: f),
            "apmap.bsm.mount": NS(detect_mount_state=lambda _: self.mount,
                                  detect_flight_keycaps=lambda *_: self.fly),
            "apmap.bsm.special_kibo": NS(detect_location=lambda *_: (self.special,), load_template=lambda: None)
        }))
        from src.kibo.patrol_mesh import apc_hud
        self.enterContext(patch.object(apc_hud, "foot_keycaps", lambda _: False, create=True))
        self.enterContext(patch.object(time, "perf_counter", lambda: self.tick))
        self.enterContext(patch.object(menu_ocr, "_compile", return_value=[]))
        self.enterContext(patch.object(menu_ocr, "_worker", side_effect=lambda *_: NS(ocr=self.ocr)))
        self.opt = menu_ocr.MenuOCR(self.original)
        self.addCleanup(self.opt.close)
        self.menu = camera._CheckedMenu(self.frames, self.original, self.channel, self.guard, self.sleep, self.stage)
        self.menu.open_ocr = self.opt

    def sample(self):
        self.advance(.04)
        return self.frame, 2., self.fresh

    def advance(self, duration):
        self.wall += duration
        self.mono += duration
        self.tick += duration

    def ocr(self, image, *, cls):
        self.assertFalse(cls)
        self.assertFalse(image.flags.writeable)
        h = image.shape[0]
        self.calls.append(h)
        self.hook(h)
        return [[([], (s, .98) if isinstance(s, str) else s) for s in self.labels[h]]]

    def stopped(self, error=Hold, *, read=False):
        count = len(self.calls)
        with self.assertRaises(error):
            self.menu.open(self.fix, self.reader, cards=True)
        self.channel.send.assert_not_called()
        self.original.ocr.assert_not_called()
        if read:
            self.assertCountEqual(self.calls[count:], [720, 266, 532])
        # 下个反例独立从采样前开始，避免上次时钟使新反例提前失败。
        self.tick, self.wall, self.mono = 2., 10., 2.

    def test_same_frame_three_views_g(self):
        self.menu.open(self.fix, self.reader, cards=True)
        self.assertCountEqual(self.calls, [720, 266, 532])
        self.channel.send.assert_called_once()
        out = self.channel.send.call_args.kwargs
        self.assertEqual((out["key"], out["duration"], out["front"]), ("g", .065, False))
        self.assertEqual(out["child_guard"], mesh_station.proof(self.frames, self.frame, 2., "open_cards"))
        self.assertEqual(self.menu.card_step, "card_hover")
        self.assertEqual(self.menu.state, "cards")
        self.sleep.assert_called_once_with(.75)
        self.frames.read.assert_not_called()
        self.reader.menu_frame.assert_called_once_with()
        self.original.ocr.assert_not_called()

    def test_authoritative_full_map_needs_no_positive_crops(self):
        self.labels = {720:GOOD, 266:(), 532:()}
        self.menu.open(self.fix, self.reader)
        self.assertEqual(self.channel.send.call_args.kwargs["key"], "m")
        self.sleep.assert_called_once_with(1.4)

    def test_default_is_old_path(self):
        self.assertIs(signature(camera.check_mesh_station).parameters["three_view"].default, False)
        self.menu.open_ocr = None
        self.original.ocr.side_effect = None
        self.original.ocr.return_value = [[([], (word,.99)) for word in GOOD]]
        self.menu.open(self.fix, self.reader)
        self.original.ocr.assert_called_once_with(self.frame, cls=False)
        self.assertEqual(self.calls, [])

    def test_full_negative_and_missing(self):
        for extra in (("确认购买",), ("资源", "下载"), ("本地资源", "需要更新"), ("确定",),
                      ("禁止星结奇波",), ("冒险地图",), ("战斗中",), ("退出骑乘",), ("起飞",)):
            with self.subTest(extra=extra):
                self.labels[720] = GOOD+extra
                self.stopped(read=True)
        for text in ((), ("星结奇波",), (("开启骑乘轮盘", .49),)):
            self.labels[720] = text
            self.stopped(read=True)
        self.labels[720] = (("星结奇波", nan),)
        self.stopped()

    def test_local_negative_missing_duplicates_and_cross_scale_conflict(self):
        for i in (266, 532):
            for bad in (GOOD[:-1], GOOD*2, GOOD+("确认",), GOOD+("资源", "下载"), GOOD+("购买",),
                        (("星结奇波", .8999),)+PART, ("星结奇波", "唤回奇波", "开启骑乘轮盘", "动作表情")):
                self.labels[i] = bad
                self.stopped(read=True)
            self.labels[i] = GOOD
        self.labels[266], self.labels[532] = GOOD[:2], GOOD[2:]
        self.stopped(read=True)

    def test_real_world_guards_still_run(self):
        for attr, value in (("mount", NS(mounted=True)), ("circle", None), ("special", True), ("fly", True)):
            with patch.object(self, attr, value):
                self.stopped(read=True)

    def test_bad_locator_never_enters_ocr(self):
        for changes in (dict(generation=9), dict(region="other"), dict(xy=(9.,6.)), dict(frame=9.96),
                        dict(received=10.16), dict(valid=False), dict(scale=.75), dict(mounted=True)):
            self.tick, self.wall, self.mono = 2., 10., 2.
            with patch.object(self, "fresh", replace(self.fresh, **changes)):
                self.stopped()
        self.assertFalse(self.calls)

    def test_three_clocks_and_dispatch_revalidate(self):
        def expire(which):
            if which=="open_cards":
                self.tick = nextafter(2.65, inf)
        self.stage.side_effect = expire
        self.stopped()
        self.assertFalse(self.menu.pending)

    def test_after_ocr_or_stage_stale(self):
        for field, value in (("wall",nextafter(10.65,inf)), ("mono",nextafter(2.65,inf)),
                             ("tick",nextafter(2.65,inf)), ("mono",2.01), ("wall",float("nan"))):
            self.tick, self.wall, self.mono = 2., 10., 2.
            self.stage.side_effect = lambda which: setattr(self, field, value) if which=="open_cards" else None
            self.stopped()

    def test_exact_boundary(self):
        def boundary(which):
            if which=="open_cards":
                self.wall, self.mono, self.tick = 10.65, 2.65, 2.65
        self.stage.side_effect = boundary
        self.menu.open(self.fix, self.reader, cards=True)
        self.channel.send.assert_called_once()

    def test_deadline_starts_before_localization(self):
        def late():
            self.tick = 2.651
            self.wall = 10.06
            return self.frame,2.,self.fresh
        self.reader.menu_frame.side_effect = late
        self.stopped()
        self.assertFalse(self.calls)

    def test_frame_changes_during_stage(self):
        def change(which):
            if which=="open_cards":
                self.frame[0,0,0] += 1
        self.stage.side_effect = change
        self.stopped()

    def test_revocation_after_proof(self):
        self.guard.side_effect = [None, None, Hold("撤销")]
        self.stopped()
        self.assertEqual(self.stage.call_args.args, ("open_cards",))

    def test_generation_change_after_proof(self):
        self.stage.side_effect = lambda stage: setattr(self.frames,"generation",88) if stage=="open_cards" else None
        self.stopped()

    def test_error_never_retries(self):
        def fail(h):
            if h==532:
                raise RuntimeError("合成识别失败")
        self.hook = fail
        self.stopped(RuntimeError)
        self.assertEqual(self.calls.count(532), 1)

    def test_wrong_crop_pixel_or_order(self):
        def swap(frame,text,*,recognize):
            recognize(frame[324:590,-324:].copy() + 1)
        with patch.object(menu_ocr,"world",swap):
            self.stopped()

    def test_thread_deadline_while_waiting(self):
        unlock = Event()
        self.hook = lambda h: unlock.wait(2.) if h==720 else None
        snapshot = self.frame.copy()
        snapshot.setflags(write=False)
        try:
            with self.assertRaises(Hold):
                self.opt._three(snapshot, self.tick+.04)
            with self.assertRaises(Hold):
                self.opt._three(snapshot, self.tick+1.)
        finally:
            unlock.set()
        self.channel.send.assert_not_called()

    def test_early_frame_and_wrong_dimensions(self):
        with patch.object(self.frames, "window", (17, 1920, 1080)):
            self.stopped()
        self.tick, self.wall, self.mono = 2., 10.01, 2.
        self.stopped()
        self.assertFalse(self.calls)

    def test_cumulative_clock_skew(self):
        def slow(h):
            if h == 720:
                self.tick += .014
        self.hook = slow
        def drift(label):
            if label == "open_cards":
                self.tick += .014
        self.stage.side_effect = drift
        self.stopped()
        self.assertEqual(self.stage.call_args.args, ("open_cards",))

    def test_shorter_absolute_deadline_is_exclusive(self):
        self.opt.deadline = 2.10
        def expire(label):
            if label == "open_cards":
                self.mono = self.tick = 2.10
                self.wall = 10.10
        self.stage.side_effect = expire
        self.stopped(read=True)
        self.assertEqual(self.stage.call_args.args, ("open_cards",))
        self.assertFalse(self.menu.pending)

    def test_pre_capture_guard_counts_towards_budget(self):
        def delay():
            self.advance(.6)
        self.guard.side_effect = delay
        def sample():
            self.advance(.055)
            return self.frame, 2.6, replace(self.fresh, frame=10.6, received=10.64)
        self.fix = replace(self.fix, frame=9.99, received=9.995)
        self.reader.menu_frame.side_effect = sample
        self.stopped()
        self.assertFalse(self.calls)

    def test_actor_identity_and_focus_after_stage(self):
        for attr, value in (("session", 8), ("window", (33, 1280, 720)),
                            ("source", (99, 1.5)), ("generation", 7.0)):
            with self.subTest(attr=attr), patch.object(self.frames, attr, getattr(self.frames, attr)):
                def change(phase):
                    if phase == "open_cards":
                        setattr(self.frames, attr, value)
                self.stage.side_effect = change
                self.stopped(read=True)
        self.stage.side_effect = None
        self.guard.side_effect = [None, None, Hold("窗口失焦")]
        self.stopped(read=True)

    def test_unknown_receipt_no_exit_or_second_dispatch(self):
        self.channel.send.return_value = {"ok":False,"msg":"操作后复核失败"}
        with self.assertRaises(Hold):
            self.menu.open(self.fix, self.reader, cards=True)
        self.assertTrue(self.menu.pending)
        with self.assertRaises(Hold):
            self.menu.close_menu()
        self.channel.send.assert_called_once()

    def test_warmup_no_evidence(self):
        self.opt.warm(self.frames.window, 5.)
        self.assertCountEqual(self.calls,[720,266,532])
        self.labels[720] = GOOD+("本地资源需要更新",)
        self.stopped()
        self.assertEqual(len(self.calls),6)


class DedicatedTests(OpeningTests):
    """两路独立模型也必须通过全部原菜单及时钟用例。"""
    def setUp(self):
        super().setUp()
        self.opt.close()
        menu_ocr._compile.side_effect = lambda _, threads=6: threads
        self.opt = menu_ocr.MenuOCR(self.original, dedicated=True)
        self.addCleanup(self.opt.close)
        self.menu.open_ocr = self.opt

    def test_real_world_guards_still_run(self):
        # 并发读图可先发现危险并取消未开始的 OCR。每个反例独立清退。
        for attr, value in (("mount", NS(mounted=True)), ("circle", None), ("special", True), ("fly", True)):
            with self.subTest(attr=attr), patch.object(self, attr, value):
                self.stopped()
                self.opt.close()
                self.opt = menu_ocr.MenuOCR(self.original, dedicated=True)
                self.addCleanup(self.opt.close)
                self.menu.open_ocr = self.opt

    def test_wrong_crop_pixel_or_order(self):
        def swap(frame, text, keys, recognize):
            recognize(frame[324:590, -324:].copy() + 1)
        with patch.object(menu_ocr, "_world_actions", swap):
            self.stopped()

    def test_same_roles_on_reuse(self):
        from threading import get_ident
        calls = {4: [], 6: []}
        ids = {4: set(), 6: set()}
        def make(_, threads):
            def read(im, *, cls):
                calls[threads].append(im.shape[0])
                ids[threads].add(get_ident())
                return self.ocr(im, cls=cls)
            return NS(ocr=read)
        menu_ocr._worker.side_effect = make
        for _ in range(3):
            self.opt.warm(self.frames.window, 5.)
        self.menu.open(self.fix, self.reader)
        self.assertEqual(calls, {6: [720]*4, 4: [532,266]*4})
        self.assertEqual(len(ids[6]), 1)
        self.assertEqual(len(ids[4]), 1)
        self.assertTrue(ids[6].isdisjoint(ids[4]))
        self.assertEqual(len(self.opt.workers), 2)
        self.opt.close()
        self.assertEqual(self.opt.workers, [])
        self.assertFalse(self.opt.pending)

    def test_variables_not_inherited_and_image_checked_during_inference(self):
        start, release = Event(), Event()
        def action(h):
            if h == 720:
                start.set()
                self.assertTrue(release.wait(1.))
        def inspect(image):
            self.assertTrue(start.wait(1.))
            self.assertFalse(image.flags.writeable)
            self.assertTrue(np.array_equal(image, self.frame))
            release.set()
            return False
        self.hook = action
        with patch.object(menu_ocr, "_world_image", inspect):
            self.menu.open(self.fix, self.reader)
        self.channel.send.assert_called_once()

    def test_no_inspection_result_is_not_success(self):
        with patch.object(menu_ocr, "_world_image", return_value=None):
            self.stopped(read=True)

    def test_late_visual_check_never_dispatches(self):
        def delay(_):
            self.advance(.63)
            return False
        with patch.object(menu_ocr, "_world_image", delay):
            self.stopped()

    def test_closed_pools_reject_both_roles(self):
        self.opt.close()
        for pool in (self.opt.pool, self.opt.full_pool):
            with self.assertRaises(RuntimeError):
                pool.submit(lambda: 0)


class WorkerTests(TestCase):
    class NormalizeImage:
        mean = np.array([.485, .456, .406], np.float32).reshape(1, 1, 3)
        std = np.array([.229, .224, .225], np.float32).reshape(1, 1, 3)

        def __call__(self, data):
            x = data["image"].astype(np.float32)
            return {"image": (x*np.float32(1/255)-self.mean)/self.std}

    def test_all_values_and_strided_crop(self):
        op = self.NormalizeImage()
        lut = menu_ocr._normalize(op)
        pixels = np.arange(16*32*3, dtype=np.uint8).reshape(16, 32, 3)[:, 9:]
        self.assertEqual(lut({"image": pixels})["image"].tobytes(),
                         op({"image": pixels})["image"].tobytes())
        with self.assertRaises(Hold):
            lut({"image": pixels.astype(np.float32)})

    def test_each_request_is_independent_without_shared_io(self):
        op = self.NormalizeImage()
        engine = NS(text_detector=NS(_run_openvino_async=Mock(), preprocess_op=[None, op]),
                    text_recognizer=NS(_run_openvino_async=Mock()))
        requests = [Mock() for _ in range(4)]
        for i, req in enumerate(requests):
            req.infer.return_value = [i]
        models = [NS(create_infer_request=Mock(side_effect=requests[k::2])) for k in (0, 1)]
        data = {"x": np.zeros((1, 3, 48, 320), np.float32)}
        for n in range(2):
            lane = menu_ocr._worker(engine, models)
            for j, part in enumerate((lane.text_detector, lane.text_recognizer)):
                i = n*2+j
                self.assertEqual(part._run_openvino_async(data), [i])
                requests[i].infer.assert_called_once_with(data, share_inputs=False, share_outputs=False)
        self.assertIs(engine.text_detector.preprocess_op[1], op)
        engine.text_detector._run_openvino_async.assert_not_called()
        engine.text_recognizer._run_openvino_async.assert_not_called()
