import unittest
from types import SimpleNamespace

from app.core.detector_logic import derive_detector_state, validate_setpoint


def channel(slot=0, standby=200.0, working=500.0, ps=1):
    return SimpleNamespace(
        power_supply_id=ps,
        slot=slot,
        channel=0,
        standby_value=standby,
        working_value=working,
    )


def reading(
    vmon,
    is_on=True,
    ramping=False,
    tripped=False,
    error=None,
):
    return {
        "vmon": vmon,
        "is_on": is_on,
        "ramping": ramping,
        "tripped": tripped,
        "error": error,
    }


class DeriveStateTest(unittest.TestCase):
    def test_off(self):
        self.assertEqual(
            derive_detector_state(
                [channel()], {(1, 0, 0): reading(0.0, is_on=False)}
            ),
            "off",
        )

    def test_on(self):
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(500.0)}),
            "on",
        )

    def test_standby(self):
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(200.0)}),
            "standby",
        )

    def test_ramping(self):
        self.assertEqual(
            derive_detector_state(
                [channel()], {(1, 0, 0): reading(350.0, ramping=True)}
            ),
            "ramping",
        )

    def test_trip_wins(self):
        self.assertEqual(
            derive_detector_state(
                [channel()], {(1, 0, 0): reading(500.0, tripped=True)}
            ),
            "trip",
        )

    def test_any_off_makes_detector_off(self):
        channels = [channel(slot=0), channel(slot=1)]
        readings = {
            (1, 0, 0): reading(500.0),
            (1, 1, 0): reading(0.0, is_on=False),
        }
        self.assertEqual(derive_detector_state(channels, readings), "off")

    def test_all_channels_must_be_on_for_on(self):
        channels = [channel(slot=0), channel(slot=1)]
        readings = {
            (1, 0, 0): reading(500.0),
            (1, 1, 0): reading(500.0),
        }
        self.assertEqual(derive_detector_state(channels, readings), "on")

    def test_tolerance_is_ten_percent(self):
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(549.0)}),
            "on",
        )
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(551.0)}),
            "undefined",
        )

    def test_undefined_between_setpoints(self):
        self.assertEqual(
            derive_detector_state([channel()], {(1, 0, 0): reading(350.0)}),
            "undefined",
        )

    def test_all_errors_is_error(self):
        self.assertEqual(
            derive_detector_state(
                [channel()], {(1, 0, 0): reading(0.0, error="unreachable")}
            ),
            "error",
        )

    def test_missing_reading_counts_as_error(self):
        self.assertEqual(derive_detector_state([channel()], {}), "error")

    def test_no_channels(self):
        self.assertEqual(derive_detector_state([], {}), "undefined")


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
