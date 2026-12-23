import unittest

from src.kibo.contracts import (
    AgentReceipt,
    AgentRegistration,
    FlightRoutePlan,
    MapEvent,
    MapSnapshot,
    PatrolRoutePlan,
    RegionPlanFailure,
    TimeoutConfig,
)


class PublicContractsTests(unittest.TestCase):
    def test_records_are_immutable_and_route_models_are_distinct(self):
        snapshot = MapSnapshot(
            session_id="session",
            generation=2,
            region="north",
            x=1.0,
            y=2.0,
            heading=3.0,
            captured_at=4.0,
            frame_id="frame",
            located=True,
        )
        event = MapEvent("frame", 2, snapshot, {"source": "synthetic"})
        with self.assertRaises(AttributeError):
            snapshot.region = "other"
        self.assertEqual(event.snapshot, snapshot)
        self.assertIsInstance(FlightRoutePlan("f", "r"), FlightRoutePlan)
        self.assertIsInstance(PatrolRoutePlan("p", "r"), PatrolRoutePlan)

    def test_registration_and_receipt_keep_session_scope(self):
        registration = AgentRegistration("agent.json", "s1", 10, 1.0, True, 4)
        receipt = AgentReceipt("request", registration.session_id, 4, "ok")
        self.assertEqual(receipt.registration_generation, registration.registration_generation)
        self.assertEqual(RegionPlanFailure("north", "ValueError", "bad").region, "north")

    def test_timeout_config_rejects_non_positive_values(self):
        with self.assertRaises(ValueError):
            TimeoutConfig(probe_timeout=0)
        with self.assertRaises(ValueError):
            TimeoutConfig(probe_timeout=float("nan"))
        with self.assertRaises(ValueError):
            TimeoutConfig(probe_timeout=True)

