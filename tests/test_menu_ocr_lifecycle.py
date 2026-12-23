"""独立的入口接线检查。模块、路径、配置、窗口、会话和推理均为内存替身。"""
from contextlib import contextmanager
import sys
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import camera, menu_ocr
from src.kibo.patrol_mesh.apc_flight import Hold
import src.kibo


class FakePath:
    def __init__(self, text):
        self.text = text

    def __truediv__(self, sub):
        return FakePath(sub)

    def resolve(self, *, strict):
        assert strict
        return self

    def read_text(self, encoding):
        assert encoding == "utf-8-sig"
        if self.text == "AIControlTask.json":
            return '{"ack":true,"paid":false,"auto":true,"dir":"user_data/ai_control"}'
        assert self.text == "devices.json"
        return '{"capture":"ChildSession","interaction":"ChildSession"}'


class Lifecycle(TestCase):
    def setUp(self):
        self.steps = []
        frames = NS(window=(9, 1280, 720), guard=lambda: self.steps.append("guard"))
        engine = object()
        self.stop = False

        @contextmanager
        def conn(root, cancelled):
            self.assertIsInstance(root, FakePath)
            self.steps.append("begin")
            try:
                yield frames, engine
            finally:
                self.steps.append("end")

        @contextmanager
        def exclusive():
            self.steps.append("exclusive")
            try:
                yield "initial"
            finally:
                self.steps.append("released")

        self.channel = NS(exclusive=exclusive, directory=None, send=Mock(side_effect=AssertionError))
        self.make = Mock(return_value=self.channel)
        self.worker = Mock()
        self.worker.close.side_effect = lambda: self.steps.append("closed")
        self.worker.warm.side_effect = lambda *a: self.steps.append("warm")
        self.create = Mock(return_value=self.worker)
        self.enterContext(patch.object(menu_ocr, "MenuOCR", self.create))
        self.enterContext(patch.object(src.kibo, "patrol", NS(DATA=FakePath("none"), VERSION="v"), create=True))
        self.enterContext(patch.object(src.kibo, "susu", NS(load=object), create=True))
        self.enterContext(patch.dict(sys.modules, {
            "pathlib": NS(Path=FakePath),
            "apmap.bsm.mapdata": NS(MapData=lambda k: None, REGIONS=("xysg",)),
            "apmap.bsm.locator": NS(Matcher=lambda m: None),
            "src.kibo.patrol_mesh.apc_session": NS(connected=conn),
            "src.kibo.patrol_mesh.apc_local": NS(load=lambda *a: None, cached=None),
            "src.kibo.patrol_mesh.apc_observer": NS(BoundFrames=None,
                FrameLocator=lambda *a, **kw: NS(acquire=lambda: "xysg")),
            "src.tasks.AIControlTask": NS(PAID="paid", RISK="ack", AUTO="auto", DIR="dir"),
            "tools.kibo_ctl": NS(Client=self.make, session_info=lambda _: "initial"),
            "tools.check_mesh_approach": NS(Survey=None, landing_review=None),
        }))
        self.enterContext(patch.object(camera._CheckedMenu, "standby", self.standby))
        for name in ("cards", "card_pages"):
            self.enterContext(patch.object(camera._CheckedMenu, name, lambda obj, *a: obj.open_ocr))
        self.engine = engine

    def standby(self, *a):
        self.steps.append("standby")
        return None, {"votes": 8, "continuous_frames": 12}

    def run_case(self, flag=True, mode="cards"):
        return camera.check_mesh_station("synthetic", mode=mode, three_view=flag, stopped=lambda: self.stop)

    def tearDown(self):
        self.channel.send.assert_not_called()

    def test_default_does_not_compile(self):
        self.assertIsNone(self.run_case(False))
        self.create.assert_not_called()
        self.assertNotIn("warm", self.steps)

    def test_explicit_menu_warms_then_closes_while_exclusive(self):
        for mode in ("cards", "card_pages"):
            self.steps.clear()
            self.assertIs(self.run_case(mode=mode), self.worker)
            self.assertEqual(self.steps, ["begin", "exclusive", "guard", "guard", "warm",
                                          "guard", "standby", "closed", "released", "end"])
            self.assertEqual(self.create.call_args.args, (self.engine,))
            self.assertIsInstance(self.create.call_args.kwargs["deadline"], float)
            window, remaining = self.worker.warm.call_args.args
            self.assertEqual(window, (9, 1280, 720))
            self.assertTrue(0 < remaining <= 150.)

    def test_illegal_modes_rejected_pre_connection(self):
        for mode, value in (("inspect", True), ("transfer", True), ("cards", 1), ("cards", "yes")):
            with self.assertRaises(Hold):
                self.run_case(value, mode=mode)
        self.make.assert_not_called()
        self.assertFalse(self.steps)

    def test_dedicated_requires_explicit_menu_and_three_views(self):
        for mode, value, flag in (("inspect",True,True), ("transfer",True,True),
                                  ("preview",True,False), ("cards",1,True), ("cards",None,True)):
            with self.assertRaises(Hold):
                camera.check_mesh_station("synthetic", mode=mode, three_view=flag, dedicated=value)
        self.make.assert_not_called()
        self.assertFalse(self.steps)
        camera.check_mesh_station("synthetic", mode="cards", three_view=True, dedicated=True)
        self.assertIs(self.create.call_args.kwargs["dedicated"], True)
        self.assertEqual(self.steps[-3:], ["closed", "released", "end"])

    def test_warm_failure_always_closes_before_release(self):
        self.worker.warm.side_effect = Hold("预热失败")
        with self.assertRaises(Hold):
            self.run_case()
        self.assertEqual(self.steps[-3:], ["closed", "released", "end"])
        self.assertNotIn("standby", self.steps)

    def test_cancel_during_warm_releases_without_evidence(self):
        def cancel(*args):
            self.stop = True
        self.worker.warm.side_effect = cancel
        with self.assertRaises(Hold):
            self.run_case()
        self.assertEqual(self.steps[-3:], ["closed", "released", "end"])
        self.assertNotIn("standby", self.steps)
