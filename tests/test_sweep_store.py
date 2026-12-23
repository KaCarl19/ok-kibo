import json
import queue
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.map_service import MapService
from src.kibo.susu import SusuData, SusuCategory, SusuPoint
from src.kibo.sweep_store import SweepStore, region_index


class SweepTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.path = root / "user_data/map_sweep.json"
        self.old = root / "legacy/user.json"

    def store(self):
        return SweepStore(self.path, self.old)

    def test_index(self):
        cats = ["kiboHabitat", "boss", "eggNest", "other"]
        categories = [SusuCategory(c, c, None, [], True, 1) for c in cats]
        points = [SusuPoint(str(i), c, c, None, None, "fls", i, i, None) for i, c in enumerate(cats)]
        data = SusuData(categories, points, {})
        index = region_index(data, "fls")
        self.assertIs(index, region_index(data, "fls"))
        self.assertEqual([(p.id, p.category) for p in index.points],
                         [("0", "可捕捉奇波"), ("1", "地区首领"), ("2", "奇波蛋")])
        self.assertEqual(region_index(data, "xll").points, ())

    def test_seed_once_and_atomic_round_trip(self):
        self.old.parent.mkdir()
        seed = json.dumps({"sweep": {"visible": False}, "show_spawn_range": True})
        self.old.write_text(seed)
        store = self.store()
        self.assertFalse(store.tracker.visible)
        self.assertTrue(store.show_spawn)
        store.tracker.record("fls", 120, 130, mono=1)
        store.flush()
        self.assertEqual(self.old.read_text(), seed)
        before = self.path.read_bytes()
        store.dirty = True
        store.show_spawn = False
        with patch("src.kibo.sweep_store.os.replace", side_effect=OSError), self.assertRaises(OSError):
            store.flush()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        store.flush()
        restored = self.store()
        self.assertFalse(restored.show_spawn)
        np.testing.assert_array_equal(restored.tracker.grid("fls").cells, store.tracker.grid("fls").cells)

    def test_corrupt_seed_untouched(self):
        self.old.parent.mkdir()
        self.old.write_text("broken")
        with self.assertLogs(level="WARNING"):
            self.store().flush()
        self.assertEqual(self.old.read_text(), "broken")
        self.assertEqual(list(self.old.parent.iterdir()), [self.old])

    def test_generation_filters_before_listeners_and_sweep_record(self):
        service = MapService()
        self.assertEqual(service.generation, 0)
        service.worker = Mock(selection=queue.Queue())
        service.set_region("fls")
        fix = SimpleNamespace(region="fls", x=125, y=125)
        tracker = self.store().tracker
        received = []

        def listen(event, payload):
            received.append(event)
            if event == "sweep_fix":
                _, position, mounted, mono = payload
                tracker.record(position.region, position.x, position.y, mono=mono, mounted=mounted)

        service.listeners.append(listen)
        service.worker.drain.return_value = [("frame", (0,)), ("sweep_fix", (0,)),
                                             ("mount_state", (0,)), ("sweep_break", 0), ("sweep_catch", (0,))]
        version = tracker.version
        service.poll()
        self.assertEqual(received, [])
        self.assertEqual(version, tracker.version)
        service.worker.drain.return_value = [("sweep_fix", (1, fix, False, 1))]
        service.poll()
        self.assertGreater(tracker.version, version)
        self.assertEqual(received, ["sweep_fix"])

    def test_catch_image_update_and_undo(self):
        store = self.store()
        fix = SimpleNamespace(region="fls", x=15, y=25)
        result = SimpleNamespace(name="测试", prefix="异色", shiny=False)
        frame = np.zeros((32, 32, 3), np.uint8)
        entry = store.record_catch(fix, "abc", "new", result, frame)
        path = store.image_path(entry["image"])
        self.assertTrue(path.is_relative_to(self.path.parent / "catches"))
        self.assertTrue(path.is_file())
        result.shiny = True
        store.record_catch(fix, "abc", "update", result, frame)
        store.flush()
        restored = self.store()
        self.assertEqual(restored.tracker.catch_summary()["shiny"], 1)
        restored.pending_deletes.add(restored.tracker.undo_catch()["image"])
        restored.dirty = True
        restored.flush()
        self.assertFalse(path.exists())

