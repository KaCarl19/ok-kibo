"""临时录制、双图路网和内存回执，仅验证离线数据与取消边界。"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from src.kibo import habitat_patrol, patrol, player_replay
from src.kibo.mesh_sketch import Sketch
from src.kibo.route import Route
from src.kibo.route_recorder import save_recording
from tests import test_daily_receipts as receipts
from tests import test_habitat_cycle as cycle
from tests import test_patrol as preflight
from tests.test_player_replay import _samples


class ReplayIntegrity(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.recording, _, _ = save_recording(self.root, "路线.甲", "fls", _samples(), .3)
        self.keys = self.root / "路线.甲.keys.json"
        self.keys.write_text('{"events":[]}', encoding="utf8")
        self.track = self.root / "路线.甲.track.json"
        self.cache = self.root / "路线.甲.replay"
        self.cache.mkdir()

    def build(self):
        return player_replay.build(self.keys, log=lambda _: None)[1]

    def test_dotted_name_and_legacy_or_unrelated_files_untouched(self):
        original = [self.cache / name for name in ("01.json", "来源.json", "source.sha1")]
        for path in original:
            path.write_bytes(b"old")
        paths = self.build()
        self.assertEqual(paths, player_replay.build(self.track, log=lambda _: None)[1])
        self.assertEqual([part.name for part in paths], ["01.json", "02.json"])
        self.assertTrue(all(path.read_bytes() == b"old" for path in original))

    def test_missing_or_damaged_segment_rebuilds_the_whole_batch(self):
        paths = self.build()
        paths[1].unlink()
        second = self.build()
        self.assertNotEqual(paths[0].parent, second[0].parent)
        self.assertTrue(paths[0].is_file())
        second[0].write_bytes(b'{"region":"xysg"}')
        third = self.build()
        self.assertNotEqual(second[0].parent, third[0].parent)
        self.assertEqual([Route.load(p).region for p in third], ["fls", "fls"])
        self.assertEqual(self.build(), third)

    def test_frame_change_invalidates_cache_without_reading_real_frames(self):
        folder = self.root / "frames_test"
        folder.mkdir()
        self.keys.write_text(json.dumps(dict(events=[], frames=folder.name)), encoding="utf8")
        with patch.object(player_replay, "flight_profile", return_value=([], [])) as estimate:
            paths = self.build()
            self.assertEqual(paths, self.build())
            (folder / "1.00.jpg").write_bytes(b"sample")
            self.assertNotEqual(paths, self.build())
            self.assertEqual(estimate.call_count, 2)

    def test_publish_interruption_preserves_usable_batch_and_discards_staging(self):
        paths = self.build()
        self.keys.write_text('{"events":[[1,"Space",1],[2,"Space",0]]}', encoding="utf8")
        save = Route.save

        def partial(route, path):
            if path.name == "02.json":
                raise OSError("模拟写满")
            save(route, path)

        with patch.object(Route, "save", partial), self.assertRaises(OSError):
            self.build()
        self.assertEqual(list(self.cache.iterdir()), [paths[0].parent])
        self.assertTrue(all(p.is_file() for p in paths))
        self.assertEqual(Route.load(self.build()[0]).actions[0]["key"], "up")

    def test_source_changed_mid_conversion_does_not_publish(self):
        save = Route.save

        def changed(route, path):
            save(route, path)
            self.keys.write_text("{}", encoding="utf8")

        with patch.object(Route, "save", changed), self.assertRaisesRegex(ValueError, "变化"):
            self.build()
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_cache_hit_rechecks_inputs_after_validating_parts(self):
        paths = self.build()
        cached = player_replay._cached

        def changed(*args):
            result = cached(*args)
            self.keys.write_text("{}", encoding="utf8")
            return result

        with patch.object(player_replay, "_cached", changed), self.assertRaisesRegex(ValueError, "变化"):
            self.build()
        self.assertTrue(all(part.is_file() for part in paths))

    def test_original_frame_path_is_still_used_when_sibling_copy_is_absent(self):
        external = self.root / "original" / "frames_01"
        external.mkdir(parents=True)
        keys = dict(frames=str(external))
        self.assertEqual(player_replay._frames_folder(self.recording, keys), external)
        sibling = self.root / external.name
        sibling.mkdir()
        self.assertEqual(player_replay._frames_folder(self.recording, keys), sibling)

    def test_concurrent_rebuilds_publish_once(self):
        save, gate = Route.save, Barrier(2, timeout=5)

        def together(route, path):
            if path.name == "01.json":
                gate.wait()
            save(route, path)

        with patch.object(Route, "save", together), ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: self.build(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(list(self.cache.iterdir()), [first[0].parent])

    def test_wrong_region_time_and_coordinate_never_assigned_to_replay(self):
        track = json.loads(self.track.read_bytes())
        for fields in (dict(region="xysg"), dict(x=-1.), dict(y=None), dict(t=-.01)):
            with self.subTest(fields=fields):
                track["samples"] = _samples()
                track["samples"][1].update(fields)
                self.track.write_text(json.dumps(track), encoding="utf8")
                with self.assertRaisesRegex(ValueError, "轨迹"):
                    self.build()
        self.assertEqual(list(self.cache.iterdir()), [])


class PatrolIntegrity(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / patrol.VERSION
        self.folder.mkdir()
        self.main = self.folder / "apc-network.json"
        network, self.extra, self.catalog = receipts.documents()
        self.main.write_text(json.dumps(network), encoding="utf8")

    def test_new_supplement_invalidates_both_kinds_of_preflight(self):
        survey = habitat_patrol.Survey(self.folder, self.catalog)
        (self.folder / "apc-supplement.json").write_text("{}", encoding="utf8")
        for check in (survey.check, survey.remote):
            with self.assertRaisesRegex(patrol.Hold, "路网已更新"):
                check(("xysg",), lambda: False, self.fail)

    def test_remote_discards_results_if_source_changes_during_preflight(self):
        survey = habitat_patrol.Survey(self.folder, self.catalog)

        def changed(*args):
            self.main.write_bytes(b"{}")
            return ()

        with patch("src.kibo.patrol_mesh.apc_remote.load_local", return_value=(object(), object())), \
                patch.object(habitat_patrol, "alternatives", return_value=()), \
                patch("src.kibo.nearby_patrol.prepare"), \
                patch("src.kibo.patrol_mesh.apc_remote.check", changed), \
                self.assertRaisesRegex(patrol.Hold, "路网已更新"):
            survey.remote(("fls",), lambda: False, lambda _: None)

    def test_gate_ids_are_unique_per_map(self):
        self.catalog.points.append(next(p for p in self.catalog.points if p.category == "transfer"))
        with self.assertRaisesRegex(patrol.Hold, "入口编号重复"):
            habitat_patrol.Survey(self.folder, self.catalog)

    def test_shared_library_concurrent_edits_keep_every_route(self):
        path = self.folder / "patrol.json"
        library = patrol.Library(path)
        gate = Barrier(6, timeout=5)

        def add(index):
            gate.wait()
            return library.save_route(f"第{index}条", Sketch("fls", 1, ((1, 2), (2, 3))))

        with ThreadPoolExecutor(max_workers=6) as pool:
            routes = list(pool.map(add, range(6)))
        self.assertEqual(patrol.Library(path).routes, {route.key: route for route in routes})

    def test_corrupt_library_cannot_hide_duplicate_fields(self):
        path = self.folder / "patrol.json"
        raw = b'{"version":1,"routes":{},"plans":{"a":[]},"plans":{"b":[]}}'
        path.write_bytes(raw)
        with self.assertRaisesRegex(patrol.Hold, "重复"):
            patrol.Library(path)
        self.assertEqual(path.read_bytes(), raw)

    def test_late_queue_change_or_cancel_never_finishes_preflight(self):
        fixture = preflight.PreflightTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                routes = [fixture.sketch((-12., 4.), (4., 4.), (12., 12.))]
                stopped = Event()

                def changed(index, route, text):
                    if "通过" in text:
                        if cancel:
                            stopped.set()
                        else:
                            routes.clear()

                with self.assertRaisesRegex(patrol.Hold, "已停止" if cancel else "路线已变化"):
                    patrol.preflight(fixture.folder, routes, stopped.is_set, changed)

    def test_cancel_inside_clock_blocks_the_first_scene_and_reentry(self):
        fixture = cycle.Fixture()
        calls = 0

        def interrupt():
            nonlocal calls
            calls += 1
            if calls == 2:
                fixture.cycle.stop()
            return fixture.t

        fixture.cycle._clock = interrupt
        with self.assertRaises(patrol.Hold):
            fixture.cycle.run_round()
        with self.assertRaises(patrol.Hold):
            fixture.cycle.run_round()
        self.assertEqual((fixture.reads, fixture.releases, fixture.replies), (0, 1, []))

    def test_single_consumer_cannot_be_replaced_while_confirming(self):
        fixture = receipts.DailyReceipts()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        controller = fixture.open()
        evidence = fixture.evidence()
        start, finish = Event(), Event()

        def wait_for_competitor():
            start.set()
            return not finish.wait(5)

        evidence[1].cancelled = wait_for_competitor
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(controller.accept, *evidence)
            try:
                self.assertTrue(start.wait(5))
                self.assertFalse(controller.accept(*evidence))
                with self.assertRaises(patrol.Hold):
                    controller.open_stop(receipts.MAIN, 2, fixture.flight, receipts.GEN)
                with self.assertRaises(patrol.Hold):
                    controller.summary()
            finally:
                finish.set()
            self.assertTrue(result.result(timeout=5))
        self.assertEqual(controller.summary().scanned, 2)
        self.assertEqual(fixture.writes, [set(), {2, 3}])
