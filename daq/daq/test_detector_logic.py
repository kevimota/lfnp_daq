import unittest

from daq.detector_logic import (
    kind_order,
    validate_setpoint,
)


class KindOrderTest(unittest.TestCase):
    def test_power_up_lv_first(self):
        self.assertEqual(kind_order("to_on"), ("lv", "hv"))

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


if __name__ == "__main__":
    unittest.main()
