"""临时双图路网，真实 Flight/Receipt/Stationary 检查，回执只提交到测试内存。"""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src.kibo import daily_receipts as daily, susu
from src.kibo.daily_search import network_plan
from src.kibo.habitat_patrol import Survey
from src.kibo.patrol import Hold, PROJECTIONS, REGIONS, VERSION
from src.kibo.patrol_mesh import apc_receipt
from src.kibo.patrol_mesh.apc_entry import Capture, Stationary
from src.kibo.patrol_mesh.apc_flight import Calibration, Fix, Flight, Rate, Terrain
from src.kibo.patrol_mesh.apc_receipt import Receipt, ScanFeedback
from src.kibo.records import BEIJING


RESET = datetime(2027, 1, 1, 4, tzinfo=BEIJING).timestamp()
GEN = 7
MAIN = "新芽山谷 · 主线 1"
NEXT = "新芽山谷 · 主线 2"
CITY = "弗利斯城邦 · 主线 1"


def leg(path, visits, spans):
    return dict(entry=dict(station="gate", y=20.), route=path, spans=spans,
                visits=[dict(node=node, ids=ids) for node, ids in visits])


def documents():
    network = dict(version=VERSION, executable=False)
    extra = dict(version=VERSION, executable=False)
    points = []
    for region in REGIONS:
        # visits 恰好与经过顺序相反。回到 (1,2) 时高 34，首次经过时只允许 20。
        path = [(1, 2), (2, 2), (1, 2), (1, 3)]
        visits = [(path[3], ["d"]), (path[1], ["c"]), (path[0], ["a", "b"])]
        first = leg(path, visits, [(0, 1, 20.), (1, 3, 34.)])
        second = leg([(5, 5)], [((5, 5), ["e"])], [(0, 0, 25.)])
        missing = ["s", "u"] if region == "xysg" else ["s"]
        network[region] = dict(region=region, legs=[first, second], missing=missing)
        extra[region] = dict(region=region, legs=[leg([(6, 5)], [((6, 5), ["s"])], [(0, 0, 23.)])],
                             missing=[*"abcde", *missing[1:]])
        for sid in [*"abcde", *missing, "gate"]:
            kind = "transfer" if sid == "gate" else "kiboHabitat"
            points.append(susu.SusuPoint(sid, "合成", kind, None, None, region, 200., 300., None))
    return network, extra, SimpleNamespace(points=points)


class Mesh:
    version = VERSION

    def __init__(self, region):
        self.region = region
        self.map_params = PROJECTIONS[region]

    def world(self, x, y):
        cx, cz, side = self.map_params
        return cx + (x-4096)*side/8192, cz + (4096-y)*side/8192

    def hits(self, x, z):
        return [(0., 0)]


class DailyReceipts(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name).resolve() / VERSION
        self.folder.mkdir()
        self.path = self.folder / "apc-network.json"
        self.other = self.folder / "apc-supplement.json"
        self.network, self.extra, self.catalog = documents()
        self.save()
        self.wall = RESET - 100.
        self.mono = 200.
        clock = SimpleNamespace(time=lambda: self.wall, monotonic=lambda: self.mono)
        self.enterContext(patch.object(daily, "time", clock))
        self.enterContext(patch.object(apc_receipt, "time", clock))
        self.enterContext(patch.object(susu, "load", return_value=self.catalog))
        self.enterContext(patch.object(apc_receipt, "enabled_folder", return_value=self.folder))
        self.writes = []

        def in_memory(receipt, scanned):
            self.writes.append(frozenset(scanned))
            receipt.scanned = scanned
            receipt.started = True

        self.enterContext(patch.object(Receipt, "write", in_memory))
        self.plan = network_plan(Survey(self.folder, self.catalog), now=self.wall)
        self.flight = self.new_flight()

    def tearDown(self):
        self.assertFalse((self.folder / "apc-flight-events").exists())

    def save(self):
        self.path.write_text(json.dumps(self.network), encoding="utf8")
        self.extra["source"] = sha256(self.path.read_bytes()).hexdigest()
        self.other.write_text(json.dumps(self.extra), encoding="utf8")

    def tick(self, dt):
        self.wall += dt
        self.mono += dt

    def new_flight(self, key=MAIN, number=1, generation=GEN, height=20.):
        route = next(s.route for s in self.plan.sections if s.route.key == key)
        terrain = Terrain(Mesh(route.region), None, None)
        terrain.verified_folder = self.folder
        rate = Rate(8., .2, .5, .06)
        flight = Flight(terrain, Calibration("合成", rate, rate, 9., verified=True))
        flight.land(Fix(route.region, route.stops[number-1], self.mono-4, terrain.scale, epoch=generation),
                    "合成", grounded=True)
        self.arrive(flight, key, number, generation, height)
        return flight

    def arrive(self, flight, key, number, generation, height):
        route = next(s.route for s in self.plan.sections if s.route.key == key)
        flight.last = Fix(route.region, route.stops[number-1], self.mono-.05, flight.terrain.scale, epoch=generation)
        flight.y = height
        flight.receipt.action(flight)

    def open(self, key=MAIN, number=1, generation=GEN, flight=None, plan=None):
        return daily.DailyReceiptController(plan or self.plan, key, number, flight or self.flight, generation,
                                           now=self.wall)

    def evidence(self, ids=("a", "b"), flight=None):
        flight = flight or self.flight
        fix = flight.last
        observer = Stationary({fix.region: flight.terrain}, lambda: False)
        for _ in range(14):
            self.tick(.25)
            frame = Capture(fix.epoch, self.wall-.01, self.wall-.02, fix.region, fix.xy, fix.scale, True, True)
            observer.add(frame, self.wall, self.mono)
        feedback = ScanFeedback(fix.epoch, fix.region, frame.frame, ids, True, frame.frame-.25, frame.frame-.1, False)
        return flight.receipt.anchor, observer, feedback

    def test_sequential_confirmations_use_receipt_indices_and_only_count_own_map(self):
        controller = self.open()
        first = controller.summary()
        self.assertEqual((first.region, first.planned, first.unplanned, first.scanned, first.pending),
                         ("xysg", 6, 1, 0, 7))
        with self.assertRaises(FrozenInstanceError):
            first.scanned = 100
        for n, ids, y, expected in [(1, ("b", "a"), 20., {2, 3}), (2, ("c",), 20., {1, 2, 3}),
                                    (3, ("d",), 34., {0, 1, 2, 3})]:
            if n > 1:
                self.tick(1.)
                self.arrive(self.flight, MAIN, n, GEN, y)
                controller.open_stop(MAIN, n, self.flight, GEN)
            args = self.evidence(ids)
            self.assertTrue(controller.accept(*args))
            self.assertFalse(controller.accept(*args))
            self.assertTrue(args[1].closed)
            self.assertEqual(self.flight.receipt.scanned, expected)
            self.assertEqual(self.writes[-1], expected)
            self.assertEqual(controller.summary().scanned, len(expected))
        self.tick(5.)
        new = self.new_flight(NEXT, generation=GEN+1, height=25.)
        controller.open_stop(NEXT, 1, new, GEN+1)
        self.assertTrue(controller.accept(*self.evidence(("e",), new)))
        summary = controller.summary()
        self.assertEqual((summary.scanned, summary.pending, summary.executable), (5, 2, False))
        self.assertEqual(first.scanned, 0)

    def test_same_ids_different_region_and_single_region_plan(self):
        plan = network_plan(Survey(self.folder, self.catalog), ("fls",), now=self.wall)
        city = self.new_flight(CITY)
        controller = self.open(CITY, flight=city, plan=plan)
        self.assertTrue(controller.accept(*self.evidence(flight=city)))
        summary = controller.summary()
        self.assertEqual((summary.region, summary.planned, summary.unplanned, summary.scanned, summary.pending),
                         ("fls", 6, 0, 2, 4))
        self.assertEqual(city.receipt.scanned, {7, 8})

    def test_explicit_midpoint_does_not_infer_prior_scans(self):
        flight = self.new_flight(number=2)
        controller = self.open(number=2, flight=flight)
        self.assertTrue(controller.accept(*self.evidence(("c",), flight)))
        self.assertEqual(controller.summary().scanned, 1)
        self.assertEqual(controller.summary().pending, 6)

    def test_unbound_or_tampered_route_rejected(self):
        for key in ("新芽山谷 · 补线 1", "新芽山谷 · 短线 1", "drawn-preview/xysg/0",
                    "target-preview/1", CITY, NEXT, "主线 1", "", None):
            with self.subTest(key=key), self.assertRaises(Hold):
                self.open(key)
        for n in (0, 2, True, 1., -1, 4):
            with self.subTest(stop=n), self.assertRaises(Hold):
                self.open(number=n)
        item = self.plan.sections[0]
        for delta in (dict(key=NEXT), dict(region="fls"), dict(area=True), dict(name="替身"),
                      dict(stops=item.route.stops[::-1]), dict(points=((1., 2.), *item.route.points[1:]))):
            fake = replace(item, route=replace(item.route, **delta))
            with self.subTest(delta=delta), self.assertRaises(Hold):
                self.open(plan=replace(self.plan, sections=(fake, *self.plan.sections[1:])))
        fake = replace(item, groups=item.groups[::-1])
        for delta in (dict(sections=(fake, *self.plan.sections[1:])), dict(unplanned=()), dict(files=()),
                      dict(files=((self.path, "0"*64),)), dict(sketches=(1,)), dict(day="2025-12-31")):
            with self.assertRaises(Hold):
                self.open(plan=replace(self.plan, **delta))

    def test_wrong_entry_height_for_repeat_and_shared_node_rejected(self):
        for n in (1, 2):
            flight = self.new_flight(number=n, height=34.)
            self.assertIn(34., flight.receipt.sites["xysg", "a" if n == 1 else "c"][2])
            with self.assertRaises(Hold):
                self.open(number=n, flight=flight)

    def test_simulation_unverified_generation_pending_and_history_rejected(self):
        for n in (True, 0, GEN+1, float(GEN)):
            with self.assertRaises(Hold):
                self.open(generation=n)
        for field, value in (("simulation", True), ("receipt_error", True), ("pending", object()),
                             ("receipt", None), ("cal", replace(self.flight.cal, verified=False)),
                             ("error", float("nan")), ("y", 32.), ("last", replace(self.flight.last, confirmed=False))):
            with self.subTest(field=field), patch.object(self.flight, field, value), self.assertRaises(Hold):
                self.open()
        receipt = self.flight.receipt
        for field, value in (("started", False), ("digest", "0"*64), ("sites", {}), ("sections", []),
                             ("scanned", {1}), ("anchor", None), ("last_feedback", self.wall-.1)):
            with self.subTest(field=field), patch.object(receipt, field, value), self.assertRaises(Hold):
                self.open()
        self.tick(.7)
        with self.assertRaises(Hold):
            self.open()

    def test_strict_whole_station_and_feedback_timing_before_original_confirm(self):
        for delta in (dict(ids=("a",)), dict(ids=("b", "b")), dict(ids=("a", "c")), dict(ids=("a", "b", "s")),
                      dict(ids=["a", "b"]), dict(region="fls"), dict(generation=GEN+1), dict(generation=float(GEN)),
                      dict(confirmed=1), dict(lit_before=None), dict(before=None), dict(triggered=float("nan")),
                      dict(frame=RESET), dict(before=0.), dict(triggered=self.wall)):
            flight = self.new_flight()
            controller = self.open(flight=flight)
            anchor, obs, feedback = self.evidence(flight=flight)
            with self.subTest(delta=delta), patch.object(flight, "confirm_scan") as confirm:
                self.assertFalse(controller.accept(anchor, obs, replace(feedback, **delta)))
                self.assertFalse(controller.accept(anchor, obs, feedback))
                confirm.assert_not_called()
                self.assertEqual(controller.summary().scanned, 0)

    def test_preopen_frame_or_replaced_middle_sample_is_not_valid(self):
        for delta in (dict(generation=GEN+1), dict(mounted=None), dict(region="fls"), dict(valid=False),
                      dict(scale=.9), dict(xy=(0., 0.)), dict(received=0.), dict(frame=None)):
            flight = self.new_flight()
            controller = self.open(flight=flight)
            anchor, obs, feedback = self.evidence(flight=flight)
            sample, stamp, when = obs.samples[6]
            obs.samples[6] = replace(sample, **delta), stamp, when
            with self.subTest(delta=delta), patch.object(flight, "confirm_scan") as confirm:
                self.assertFalse(controller.accept(anchor, obs, feedback))
                confirm.assert_not_called()
        flight = self.new_flight()
        opened = self.wall
        controller = self.open(flight=flight)
        anchor, obs, feedback = self.evidence(flight=flight)
        sample, stamp, when = obs.samples[0]
        obs.samples[0] = replace(sample, frame=opened, received=opened), stamp, when
        self.assertFalse(controller.accept(anchor, obs, feedback))

    def test_changed_flight_and_stale_anchor_cannot_consume_feedback(self):
        for attr in ("anchor", "token", "last", "y", "receipt", "folder", "terrain", "simulation", "scanned"):
            flight = self.new_flight()
            controller = self.open(flight=flight)
            anchor, obs, feedback = self.evidence(flight=flight)
            obj = flight if attr in ("last", "y", "receipt", "terrain", "simulation") else flight.receipt
            setattr(obj, attr, {88} if attr == "scanned" else None)
            with self.subTest(attr=attr), patch.object(flight, "confirm_scan") as confirm:
                self.assertFalse(controller.accept(anchor, obs, feedback))
                confirm.assert_not_called()
        flight = self.new_flight()
        controller = self.open(flight=flight)
        anchor, obs, feedback = self.evidence(flight=flight)
        self.assertFalse(controller.accept((GEN, anchor[1], anchor[2]-.01), obs, feedback))

    def test_true_without_exact_receipt_delta_or_false_after_delta_never_count(self):
        for result, scanned in ((True, set()), (True, {2}), (True, {2, 3, 4}), (False, {2, 3}), (1, {2, 3})):
            flight = self.new_flight()
            controller = self.open(flight=flight)
            args = self.evidence(flight=flight)

            def altered(observer, feedback):
                flight.receipt.scanned = scanned
                flight.receipt.last_feedback = feedback.frame
                return result

            with self.subTest(result=result, scanned=scanned), patch.object(flight, "confirm_scan", altered):
                self.assertFalse(controller.accept(*args))
                self.assertEqual(controller.summary().scanned, 0)

    def test_reentry_and_concurrent_view_cannot_confirm_twice(self):
        controller = self.open()
        other = self.open()
        args = self.evidence()
        attempts = []

        def nested():
            attempts.extend((controller.accept(*args), other.accept(*args)))
            with self.assertRaises(Hold):
                controller.open_stop(MAIN, 2, self.flight, GEN)
            return False

        args[1].cancelled = nested
        self.assertTrue(controller.accept(*args))
        self.assertTrue(attempts)
        self.assertFalse(any(attempts))
        self.assertFalse(other.accept(*args))
        self.assertEqual(self.writes, [set(), {2, 3}])

    def test_stop_order_and_inactive_generation_cannot_be_reused(self):
        controller = self.open()
        self.assertTrue(controller.accept(*self.evidence()))
        self.tick(1.)
        self.arrive(self.flight, MAIN, 2, GEN, 20.)
        for key, n, gen in ((MAIN, 1, GEN), (MAIN, 3, GEN), (MAIN, 2, GEN+1), (NEXT, 1, GEN+1)):
            with self.assertRaises(Hold):
                controller.open_stop(key, n, self.flight, gen)
        controller.open_stop(MAIN, 2, self.flight, GEN)
        args = self.evidence(("c",))
        args[1].cancelled = lambda: True
        self.assertFalse(controller.accept(*args))
        with self.assertRaises(Hold):
            controller.open_stop(MAIN, 3, self.flight, GEN)
        self.assertEqual(controller.summary().scanned, 2)

    def test_source_digest_drift_or_supplement_change_ends_round_permanently(self):
        for path in (self.path, self.other):
            flight = self.new_flight()
            controller = self.open(flight=flight)
            args = self.evidence(flight=flight)
            original = path.read_bytes()
            path.write_bytes(original+b" ")
            with patch.object(flight, "confirm_scan") as confirm:
                self.assertFalse(controller.accept(*args))
                confirm.assert_not_called()
            path.write_bytes(original)
            with self.assertRaises(Hold):
                controller.summary()

    def test_cross_day_during_collection_aborts_and_rollback_cannot_reopen(self):
        self.wall = RESET-3.5
        controller = self.open()
        args = self.evidence()
        self.assertEqual(self.wall, RESET)
        with patch.object(self.flight, "confirm_scan") as confirm:
            self.assertFalse(controller.accept(*args))
            confirm.assert_not_called()
        self.wall -= 1.
        with self.assertRaises(Hold):
            controller.summary()

    def test_mid_confirm_refresh_does_not_even_submit_to_original_writer(self):
        self.wall = RESET-3.6
        controller = self.open()
        args = self.evidence()

        def change_day():
            if args[1].closed:
                self.tick(.1)
            return False

        args[1].cancelled = change_day
        self.assertFalse(controller.accept(*args))
        self.assertIs(args[1].cancelled, change_day)
        self.assertEqual(self.writes, [set()])
        self.assertFalse(self.flight.receipt.scanned)
        with self.assertRaises(Hold):
            controller.summary()

    def test_mid_confirm_observer_switch_or_network_replacement_cannot_leave_credit(self):
        for change in ("supplement", "anchor", "terrain", "clock"):
            self.save()
            flight = self.new_flight()
            controller = self.open(flight=flight)
            args = self.evidence(flight=flight)

            def intervene():
                if args[1].closed:
                    if change == "supplement":
                        self.other.write_bytes(self.other.read_bytes()+b" ")
                    elif change == "anchor":
                        flight.receipt.anchor = None
                    elif change == "terrain":
                        flight.terrain.verified_folder = self.folder.parent
                    else:
                        self.tick(.7)
                return False

            args[1].cancelled = intervene
            with self.subTest(change=change):
                self.assertFalse(controller.accept(*args))
                self.assertIs(args[1].cancelled, intervene)
                self.assertFalse(flight.receipt.scanned)

    def test_cannot_count_an_invented_success_without_consuming_stationary(self):
        controller = self.open()
        args = self.evidence()

        def forged(observer, feedback):
            self.flight.receipt.scanned = {2, 3}
            self.flight.receipt.last_feedback = feedback.frame
            return True

        with patch.object(self.flight, "confirm_scan", forged):
            self.assertFalse(controller.accept(*args))
        self.assertEqual(controller.summary().scanned, 0)

    def test_monotonic_time_jump_or_delayed_first_capture_refused_before_confirm(self):
        for start in (False, True):
            flight = self.new_flight()
            controller = self.open(flight=flight)
            if start:
                self.tick(.6)
            args = self.evidence(flight=flight)
            if not start:
                self.mono += .4
            with self.subTest(start=start), patch.object(flight, "confirm_scan") as confirm:
                self.assertFalse(controller.accept(*args))
                confirm.assert_not_called()

    def test_yesterday_flight_origin_rejected_even_with_fresh_last_fix(self):
        self.wall = RESET + 1.
        plan = network_plan(Survey(self.folder, self.catalog), now=self.wall)
        with self.assertRaises(Hold):
            self.open(plan=plan)

    def test_late_feedback_clock_rollback_and_change_after_success(self):
        controller = self.open()
        args = self.evidence()
        self.tick(.66)
        self.assertFalse(controller.accept(*args))
        self.assertEqual(controller.summary().scanned, 0)
        self.wall -= .1
        with self.assertRaises(Hold):
            controller.summary()
        new = self.new_flight()
        controller = self.open(flight=new)
        self.assertTrue(controller.accept(*self.evidence(flight=new)))
        self.wall = RESET
        with self.assertRaises(Hold):
            controller.summary()
