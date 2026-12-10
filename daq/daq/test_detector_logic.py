import unittest

from daq.detector_logic import (
    is_settled,
    is_tripped,
    kind_order,
    validate_setpoint,
)


class KindOrderTest(unittest.TestCase):
    def test_power_up_lv_first(self):
        self.assertEqual(kind_order("to_working"), ("lv", "hv"))

    def test_power_down_hv_first(self):
        self.assertEqual(kind_order("to_standby"), ("hv", "lv"))

    def test_unknown_defaults_to_power_up(self):
        self.assertEqual(kind_order("whatever"), ("lv", "hv"))


class ValidateSetpointTest(unittest.TestCase):
    def test_negative(self):
        self.assertIsNotNone(validate_setpoint(-1, 100))

    def test_above_vmax(self):
        self.assertIsNotNone(validate_setpoint(101, 100))

    def test_valid(self):
        self.assertIsNone(validate_setpoint(100, 100))
        self.assertIsNone(validate_setpoint(100, None))


class IsTrippedTest(unittest.TestCase):
    def test_trips(self):
        self.assertTrue(is_tripped({"overcurrent": True}))
        self.assertTrue(is_tripped({"overvoltage": True}))
        self.assertTrue(is_tripped({"external_trip": True}))

    def test_ramping_is_not_trip(self):
        self.assertFalse(is_tripped({"ramping_up": True, "overcurrent": False}))


class IsSettledTest(unittest.TestCase):
    def test_within_tolerance(self):
        self.assertTrue(is_settled(100.4, 100.0))
        self.assertTrue(is_settled(0.5, 0.0))

    def test_not_settled_right_after_setpoint(self):
        self.assertFalse(is_settled(0.0, 100.0))


if __name__ == "__main__":
    unittest.main()
