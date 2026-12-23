import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.kibo.target_height_evidence import load_target_levels
from tools.target_height_audit import _target_id


class _Mesh:
    def world(self, x, y):
        return float(x), float(y)


class TargetHeightEvidenceTests(unittest.TestCase):
    def _write(self, payload):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "evidence.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _payload(self, *, digest="digest", entries=None):
        return {
            "schema": 1,
            "version": "2868078",
            "regions": {"xysg": {
                "region": "xysg",
                "mesh_digest": digest,
                "entries": entries if entries is not None else [{
                    "sid": "kiboHabitat.1~500001~10~20",
                    "x": 10.0,
                    "z": 20.0,
                    "y": 123.4,
                    "distance_m": 0.2,
                    "unique": True,
                }],
            }},
        }

    def _load(self, path):
        catalog = SimpleNamespace(points=(SimpleNamespace(
            sid="kiboHabitat.1~500001~10~20", category="kiboHabitat",
            region="xysg", x=10.0, y=20.0),))
        return load_target_levels(path, region="xysg", mesh_version="2868078",
                                  mesh_digest="digest", catalog=catalog, mesh=_Mesh())

    def test_valid_entry_is_returned(self):
        path = self._write(self._payload())
        self.assertEqual(self._load(path), {"kiboHabitat.1~500001~10~20": (123.4,)})

    def test_stale_digest_fails_closed(self):
        path = self._write(self._payload(digest="stale"))
        self.assertEqual(self._load(path), {})

    def test_bad_entry_fails_closed_without_partial_result(self):
        entries = [
            {"sid": "kiboHabitat.1~500001~10~20", "x": 10, "z": 20,
             "y": 123, "distance_m": 0.2, "unique": True},
            {"sid": "unknown", "x": 0, "z": 0, "y": 1,
             "distance_m": 0.1, "unique": True},
        ]
        self.assertEqual(self._load(self._write(self._payload(entries=entries))), {})

    def test_id_parser_uses_habitat_object_prefix(self):
        self.assertEqual(_target_id("kiboHabitat.4500081~500046~-162.95~-525.39~L1-1"), 4500081)
        with self.assertRaises(ValueError):
            _target_id("other.1~500001~0~0")


if __name__ == "__main__":
    unittest.main()
