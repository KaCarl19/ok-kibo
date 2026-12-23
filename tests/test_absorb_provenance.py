import json
import tempfile
import unittest
from pathlib import Path

from tools.absorb_provenance import load_provenance


class AbsorbProvenanceTests(unittest.TestCase):
    def write(self, payload):
        handle = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        path = Path(handle.name)
        handle.close()
        path.write_text(json.dumps(payload), encoding="utf-8")
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        return path

    def test_loads_strict_local_ledger(self):
        path = self.write({
            "schema": 1,
            "contract_version": 1,
            "entries": [{
                "feature_id": "badge_probe",
                "source_project": "sample",
                "derivation": "rewritten",
                "license_scope": "owner-confirmed-pending-review",
                "source_files": ["sample.py"],
            }],
        })
        entries = load_provenance(path)
        self.assertEqual(entries[0].feature_id, "badge_probe")

    def test_rejects_bad_schema_unknown_fields_and_duplicates(self):
        base = {"schema": 1, "contract_version": 1, "entries": []}
        with self.assertRaises(ValueError):
            load_provenance(self.write(base))
        bad = dict(base, entries=[{
            "feature_id": "badge_probe", "source_project": "sample",
            "derivation": "rewritten", "license_scope": "pending",
            "unexpected": True,
        }])
        with self.assertRaises(ValueError):
            load_provenance(self.write(bad))
        duplicate = dict(base, entries=[
            {"feature_id": "badge_probe", "source_project": "sample", "derivation": "rewritten", "license_scope": "pending"},
            {"feature_id": "badge_probe", "source_project": "sample", "derivation": "rewritten", "license_scope": "pending"},
        ])
        with self.assertRaises(ValueError):
            load_provenance(self.write(duplicate))


if __name__ == "__main__":
    unittest.main()
