import unittest

from src.kibo.contract_config import DEFAULT_TIMEOUTS, load_timeout_config


class ContractConfigTests(unittest.TestCase):
    def test_defaults_are_positive_and_phase_specific(self):
        self.assertGreater(DEFAULT_TIMEOUTS.start_timeout, 0)
        self.assertGreater(DEFAULT_TIMEOUTS.registration_timeout, 0)
        self.assertNotEqual(
            DEFAULT_TIMEOUTS.start_timeout,
            DEFAULT_TIMEOUTS.registration_timeout,
        )

    def test_override_is_validated_without_mutating_defaults(self):
        config = load_timeout_config({"registration_timeout": 42})
        self.assertEqual(config.registration_timeout, 42)
        self.assertEqual(DEFAULT_TIMEOUTS.registration_timeout, 30.0)
        with self.assertRaises(KeyError):
            load_timeout_config({"unexpected": 1})

