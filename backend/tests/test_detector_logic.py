import unittest
from types import SimpleNamespace

from app.core.detector_logic import derive_detector_state, validate_setpoint


def channel(slot=0, standby=0.0, working=100.0, ps=1):
    return SimpleNamespace(
        power_supply_id=ps, slot=slot, channel=0,
        standby_value=standby, working_value=working,
    )


def reading(vmon, ramping=False, tripped=False, error=None):
    return {"vmon": vmon, "ramping": ramping, "tripped": tripped, "error": error}


class DeriveStateTest(unittest.TestCase):
    def test_standby(self):
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(0.0)}),
            "standby",
        )

    def test_working(self):
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(100.4)}),
            "working",
        )

    def test_ramping_wins(self):
        self.assertEqual(
            derive_detector_state(
                [channel()], {(1, 0, 0): reading(50.0, ramping=True)}
            ),
            "ramping",
        )

    def test_tripped_is_error(self):
        self.assertEqual(
            derive_detector_state(
                [channel()], {(1, 0, 0): reading(100.0, tripped=True)}
            ),
            "error",
        )

    def test_mixed(self):
        channels = [channel(slot=0), channel(slot=1)]
        readings = {(1, 0, 0): reading(0.0), (1, 1, 0): reading(100.0)}
        self.assertEqual(derive_detector_state(channels, readings), "mixed")

    def test_missing_reading_is_unknown(self):
        self.assertEqual(derive_detector_state([channel()], {}), "unknown")
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(0.0, error="x")}),
            "unknown",
        )

    def test_no_channels_is_unknown(self):
        self.assertEqual(derive_detector_state([], {}), "unknown")


class ValidateSetpointTest(unittest.TestCase):
    def test_negative_rejected(self):
        self.assertIsNotNone(validate_setpoint(-1, 100))

    def test_above_vmax_rejected(self):
        self.assertIsNotNone(validate_setpoint(101, 100))

    def test_valid(self):
        self.assertIsNone(validate_setpoint(100, 100))
        self.assertIsNone(validate_setpoint(50, None))


if __name__ == "__main__":
    unittest.main()
