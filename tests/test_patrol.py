import json
import os
from hashlib import sha256
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.kibo.mesh_sketch import Drafts, Sketch
from src.kibo.patrol import Hold, Library, PROJECTIONS, Route, VERSION, pilots, preflight
from src.kibo.patrol_mesh import apc_batch, apc_pilots
from src.kibo.patrol_mesh.apc_flight import Terrain
from src.kibo.patrol_mesh.apc_network import pixel, world


class PatrolTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "patrol.json"
        self.library = Library(self.path)
        self.line = Sketch("xysg", 0, ((4100., 4100.), (4200., 4100.)))

    def test_snapshot_and_order_survive_reload(self):
        store = Drafts()
        store.commit("xysg", self.line.points)
        first = self.library.save_route("甲", store.snapshot("xysg"))
        store.commit("xysg", [(4300, 4100)])
        second = self.library.save_route("乙", store.snapshot("xysg"))
        order = (second.key, first.key, second.key)
        self.library.save_plan("往返", order)
        self.library.save_route("丙", self.line, second.key)
        saved = Library(self.path)
        self.assertEqual(saved.routes[first.key].points, self.line.points)
        self.assertEqual(saved.routes[second.key].name, "丙")
        self.assertEqual(saved.plans["往返"], order)
        self.assertEqual(len(second.points), 3)
        with self.assertRaises(Hold):
            saved.delete_route(first.key)
        saved.delete_plan("往返")
        saved.delete_route(first.key)
        self.assertNotIn(first.key, Library(self.path).routes)

    def test_invalid_input_and_stale_writer(self):
        other = Library(self.path)
        route = self.library.save_route("手绘", self.line)
        original = self.path.read_bytes()
        for action in (lambda: other.save_route("另一个窗口", self.line),
                       lambda: self.library.save_route(" 手绘 ", self.line),
                       lambda: self.library.save_plan("过长", [route.key]*101),
                       lambda: self.library.delete_plan("默认巡游"),
                       lambda: self.library.save_plan("未知", ["unknown"])):
            with self.assertRaises(Hold):
                action()
        with patch.object(Path, "replace", side_effect=OSError), self.assertRaises(OSError):
            self.library.save_plan("失败", [route.key])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertNotIn("失败", self.library.plans)

    def test_invalid_files_untouched(self):
        for version, points in ((True, self.line.points), (2, self.line.points), (1, [1, 2]),
                                (1, [[True, 1], [1, 2]]), (1, [[0, 1], [8192, 2]])):
            record = dict(name="甲", region="xysg", points=points)
            raw = json.dumps(dict(version=version, routes={"a"*32: record}, plans={"甲": []}))
            self.path.write_text(raw, encoding="utf8")
            with self.assertRaises(Hold):
                Library(self.path)
            self.assertEqual(self.path.read_text(encoding="utf8"), raw)

    def test_stop_and_first_failure(self):
        route = Route("first", "甲", "xysg", self.line.points)
        folder = self.path.parent / VERSION
        folder.mkdir()
        seen = []
        with patch("src.kibo.susu.load"), patch("src.kibo.patrol_mesh.apc_local.load", side_effect=Hold("网格异常")) as load:
            for stopped, reason in ((True, "已停止"), (False, "网格异常")):
                with self.assertRaisesRegex(Hold, reason):
                    preflight(folder, [route, route], lambda: stopped, lambda index, *_: seen.append(index))
            load.assert_called_once()
        self.assertEqual(seen, [1])


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / VERSION
        self.folder.mkdir()
        x, z, side = PROJECTIONS["xysg"]
        mesh = SimpleNamespace(region="xysg", map_params=(x, z, side), hits=lambda *_: [(10., 0)],
                               levels=lambda *_: [10.],
                               world=lambda u, v: (x+(u-4096)*side/8192, z-(v-4096)*side/8192))
        self.terrain = Terrain(mesh, lambda *_: [(10., 90.)], lambda *_: True)
        self.catalog = SimpleNamespace(points=[])
        self.cells = {(i, j): (26., 40.) for i in range(-3, 42) for j in range(-1, 3)}
        self.messages = []
        for name, value in (("susu.load", self.catalog), ("patrol_mesh.apc_local.load", self.terrain),
                            ("patrol_mesh.apc_local.cached", ()), ("patrol_mesh.apc_network.nodes", self.cells),
                            ("patrol_mesh.apc_verify.nodes", self.cells)):
            self.enterContext(patch("src.kibo."+name, return_value=value))

    def xy(self, point):
        return pixel(self.terrain.mesh, point)

    def point(self, category, sid, position):
        x, y = self.xy(position)
        self.catalog.points.append(SimpleNamespace(category=category, sid=sid, x=x, y=y, region="xysg", sub=None))

    def check(self, *routes):
        preflight(self.folder, routes, lambda: False, lambda index, _, message: self.messages.append((index, message)))

    def sketch(self, *points):
        return Route("draw", "手绘", "xysg", tuple(map(self.xy, points)))

    def example(self):
        origin = (-12., 4.)
        path = [(0, 0), (1, 0), (2, 0), (3, 1), (4, 1)]
        visits = [dict(node=node, ids=[uid]) for node, uid in ((path[2], "甲"), (path[4], "乙"))]
        self.point("transfer", "gate", origin)
        for visit in visits:
            self.point("kiboHabitat", visit["ids"][0], world(visit["node"]))
        coords = [origin, *map(world, path)]
        leg = dict(area=1, route=path, entry=dict(station="gate", y=27.5), visits=visits, spans=[(0, 4, 27.5)],
                   metres=round(sum(dist(a, b) for a, b in zip(coords, coords[1:])), 1))
        source = json.dumps(dict(version=VERSION, executable=False, xysg=dict(legs=[leg]))).encode()
        report = dict(version=VERSION, executable=False, scanned=0, source=sha256(source).hexdigest(),
                      xysg=dict(region="xysg", legs=[leg], missing=[]), fls=dict(legs=[]))
        files = {"apc-network.json": source, apc_pilots.NAME: json.dumps(report).encode()}
        self.enterContext(patch("src.kibo.patrol.read_file", side_effect=lambda path: files[path.name]))
        return next(iter(pilots(self.folder, self.catalog)[2].values()))

    def test_drawn_start_touches_buffer_and_clear_long_line(self):
        self.point("exploreChallenge", "挑战", (4., 4.))
        # 最东避让格到 48 米，恰好再留 2 米仍视为接触。
        with self.assertRaisesRegex(Hold, "起点.*避让区"):
            self.check(self.sketch((50., 4.), (66., 4.)))
        self.check(self.sketch((50.1, 4.), (320., 4.)))
        self.assertIn("静态检查通过", self.messages[-1][1])

    def test_drawn_diagonal_rejects_whole_queue_and_checks_takeoff(self):
        route = self.sketch((-12., 4.), (4., 4.), (12., 12.))
        with patch("src.kibo.patrol_mesh.apc_network.caution_cells", return_value={(0, 1)}):
            with self.assertRaisesRegex(Hold, "航段.*避让区"):
                self.check(route, route)
        self.assertEqual(self.messages, [(1, "正在核对网格和航线")])
        self.terrain.restriction = lambda a, b: "起飞受限" if a == b == route.points[0] else None
        with self.assertRaisesRegex(Hold, "起飞受限"):
            self.check(route)

    def test_example_origin_entry_diagonal_and_end(self):
        route = self.example()
        for cell in ((-2, 0), (-1, 0), (2, 1), (4, 1)):
            with self.subTest(cell=cell), patch("src.kibo.patrol_mesh.apc_network.caution_cells", return_value={cell}):
                with patch.object(apc_batch, "traverse") as run, self.assertRaisesRegex(Hold, "避让区"):
                    self.check(route)
                run.assert_not_called()
        self.check(route)
        self.assertIn("9 组模拟通过", self.messages[-1][1])

    def test_example_last_case_motion_after_final_visit_is_not_ignored(self):
        route = self.example()
        traverse = apc_batch.traverse

        def late_motion(terrain, origin, leg, speed, delay, **options):
            yield from traverse(terrain, origin, leg, speed, delay, **options)
            if (speed, delay) == apc_pilots.EXTRA[-1] and options.get("check_motion"):
                options["check_motion"](route.points[-1], self.xy((38.1, 12.)))

        with patch("src.kibo.patrol_mesh.apc_network.caution_cells", return_value={(5, 1)}), \
                patch.object(apc_batch, "traverse", late_motion), self.assertRaisesRegex(Hold, "模拟位移.*避让区"):
            self.check(route)
        self.assertEqual(len(self.messages), 1)


class PatrolUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from src.ui import PatrolTab as ui
        self.ui = ui
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tab = ui.PatrolTab(self.root)
        from PySide6.QtCore import QEvent
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.tab.deleteLater)
        self.addCleanup(self.tab.close)

    def wait_check(self):
        deadline = monotonic()+5
        while self.tab.worker and monotonic() < deadline:
            self.app.processEvents()
            sleep(.005)
        self.assertIsNone(self.tab.worker)
        self.assertTrue(self.tab.editor.isEnabled())
        self.assertTrue(self.tab.stop.isHidden())

    def add_line(self, name):
        route = self.tab.library.save_route(name, Sketch("fls", 0, ((1, 2), (30, 40))))
        self.tab.refresh_routes(route.key)
        self.tab.append_route()
        return route

    def test_pc_only_navigation(self):
        from PySide6.QtWidgets import QPushButton
        for width in (660, 990):
            self.tab.resize(width, 680)
            self.tab.show()
            self.app.processEvents()
            controls = {b.text() for b in self.tab.findChildren(QPushButton)}
            self.assertEqual(self.tab.name, "奇波寻踪")
            self.assertTrue({"奇波栖息地", "定点蹲守", "捡蛋点", "自定义路线"} <= controls)
            self.assertIn("演练", self.tab.cycle_page.toolTip())
            self.assertIn("演练", self.tab.eggs_page.toolTip())
            self.assertFalse(any("双端" in text or "云游戏" in text for text in controls))
            self.assertFalse(hasattr(self.tab, "open_observer"))
            self.assertFalse(hasattr(self.tab, "observer"))
            self.assertTrue(self.tab.survey.isVisible())
        self.tab.dispose()
        self.tab.dispose()

    def test_edit_cancel_and_draw(self):
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        route = self.add_line("原路线")
        editor = self.ui.RouteEditor(self.tab, route.region, route)
        editor.canvas.points.pop()
        editor.reject()
        self.assertEqual(self.tab.library.routes[route.key].points, route.points)
        editor = self.ui.RouteEditor(self.tab, "xysg")
        editor.canvas.resize(600, 400)
        editor.name.setText("新路线")
        for east, button in ((300, Qt.LeftButton), (315, Qt.LeftButton), (330, Qt.LeftButton), (330, Qt.RightButton)):
            pos = QPointF(east, 200)
            for kind, held in ((QEvent.MouseButtonPress, button), (QEvent.MouseButtonRelease, Qt.NoButton)):
                self.app.sendEvent(editor.canvas, QMouseEvent(kind, pos, pos, button, held, Qt.NoModifier))
        editor.save()
        self.assertEqual(self.tab.library.routes[editor.key].points, ((4096., 4096.), (4126., 4096.)))

    def test_reorder_switch_and_missing_sample(self):
        first = self.add_line("甲")
        second = self.add_line("乙")
        self.tab.append_route()
        self.tab.reorder(-1)
        self.tab.reorder(-1)
        self.assertEqual(self.tab.entries(), (second.key, first.key, second.key))
        self.tab.reorder(0)
        with patch.object(self.ui.QInputDialog, "getText", return_value=("备选", True)):
            self.tab.new_plan()
        self.assertFalse(self.tab.run_all.isEnabled())
        self.tab.library.save_plan("备选", ["pilot/xysg/1/expired"])
        self.tab.refresh_queue()
        self.assertFalse(self.tab.run_all.isEnabled())
        self.tab.queue.setCurrentRow(0)
        self.tab.reorder(0)
        self.tab.plan.setCurrentIndex(0)
        self.assertEqual(self.tab.entries(), (first.key, second.key))

    def test_sample_copy_is_an_independent_sketch(self):
        sample = Route("pilot/xysg/1/example", "示例", "xysg", ((1, 2), (30, 40)), ((30, 40),), 1, 8)
        self.tab.samples = {sample.key: sample}
        self.tab.refresh_routes()
        self.tab.append_route()
        editor = self.ui.RouteEditor(self.tab, sample.region, sample)
        editor.save()
        saved = Library(self.root / "patrol.json")
        copy = saved.routes[editor.key]
        self.assertNotEqual(copy.key, sample.key)
        self.assertEqual(copy.points, sample.points)
        self.assertFalse(copy.area or copy.stops or copy.targets)
        self.assertEqual(saved.plans["默认巡游"], (sample.key,))

    def test_worker_stop_failure_and_recovery(self):
        route = self.add_line("路线")
        self.tab.append_route()
        self.tab.check_all()
        self.wait_check()
        self.assertIn("缺少", self.tab.status.text())

        def wait_until_stop(folder, batch, stopped, notify):
            deadline = monotonic()+2
            while not stopped() and monotonic() < deadline:
                sleep(.005)

        with patch.object(self.ui, "preflight", wait_until_stop):
            self.tab.check_all()
            self.tab.stop_check()
            self.wait_check()
            self.assertEqual(self.tab.status.text(), "已停止")
        with patch.object(self.ui, "preflight", side_effect=lambda folder, batch, stopped, notify: notify(1, batch[0], "通过")):
            self.tab.check_single()
            self.wait_check()
            self.assertIn("通过", self.tab.status.text())
            self.assertEqual(self.tab.entries(), (route.key, route.key))

    def test_corrupt_file_disables_edits(self):
        path = self.root / "patrol.json"
        path.write_bytes(b"{")
        tab = self.ui.PatrolTab(self.root)
        self.addCleanup(tab.close)
        self.assertFalse(tab.editor.isEnabled())
        self.assertEqual(path.read_bytes(), b"{")
