import unittest

from src.kibo.contract_config import DEFAULT_ABSORB_FEATURES, load_absorb_config
from src.kibo.contracts import (
    ABSORB_CONTRACT_VERSION,
    AbsorbFeatureConfig,
    AbsorbObservation,
    AbsorbProvenance,
)


class AbsorbContractTests(unittest.TestCase):
    def test_defaults_are_off_and_non_executable(self):
        self.assertEqual(ABSORB_CONTRACT_VERSION, 1)
        self.assertTrue(DEFAULT_ABSORB_FEATURES)
        self.assertIn("minimap_shadow", {item.feature_id for item in DEFAULT_ABSORB_FEATURES})
        self.assertTrue(all(item.mode == "off" for item in DEFAULT_ABSORB_FEATURES))
        self.assertTrue(all(item.executable is False for item in DEFAULT_ABSORB_FEATURES))

    def test_override_keeps_feature_set_and_rejects_unknown(self):
        configs = load_absorb_config({"badge_probe": "shadow"})
        by_id = {item.feature_id: item for item in configs}
        self.assertEqual(by_id["badge_probe"].mode, "shadow")
        self.assertEqual(by_id["party_shadow"].mode, "off")
        with self.assertRaises(KeyError):
            load_absorb_config({"unknown": "shadow"})

    def test_observation_and_provenance_validate(self):
        observation = AbsorbObservation("badge_probe", 2, "candidate", 0.75, "f2")
        self.assertEqual(observation.generation, 2)
        provenance = AbsorbProvenance(
            "badge_probe", "sample", "rewritten", "owner-confirmed", ("sample.py",)
        )
        self.assertEqual(provenance.source_project, "sample")
        with self.assertRaises(ValueError):
            AbsorbFeatureConfig("badge_probe", "execute")
        with self.assertRaises(ValueError):
            AbsorbObservation("badge_probe", 0, "candidate", 1.1)


if __name__ == "__main__":
    unittest.main()
