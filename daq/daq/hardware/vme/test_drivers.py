"""Offline checks of variant probing and opcode word counts."""

import unittest

from caen_libs.caenvme import IOSources

from .v1718 import V1718Bridge
from .v1x90 import (
    EdgeMode,
    PairLeadingResolution,
    PairWidthResolution,
    Resolution,
    V1190Driver,
    V1290Driver,
)
from .v965 import V965Driver
from ..vme_bridge import _valid_firmware


class FakeBridge:
    """Minimal bridge double: ROM/status reads + recorded 16-bit writes."""

    def __init__(self, regs: dict[int, int]):
        self.regs = regs
        self.writes: list[tuple[int, int]] = []

    def read16(self, addr: int) -> int:
        return self.regs.get(addr & 0xFFFF, 0)

    def write16(self, addr: int, value: int) -> None:
        self.writes.append((addr & 0xFFFF, value))


def v965_bridge(csel: int) -> FakeBridge:
    regs = {0x8026: 0, 0x802A: 0x40, 0x802E: 0xE6, 0x8032: 0,
            0x8036: 0, 0x803A: 0x03, 0x803E: 0xC5,
            0x804E: 0, 0x8052: 0, 0x8F02: 0, 0x8F06: 2,
            0x1000: 0x1234, 0x1022: csel << 4}
    return FakeBridge(regs)


def tdc_bridge(board: int, vers: int) -> FakeBridge:
    regs = {0x4030: vers, 0x4034: (board >> 16) & 0xFF,
            0x4038: (board >> 8) & 0xFF, 0x403C: board & 0xFF,
            0x404C: 1, 0x4080: 0, 0x4084: 0x16, 0x1026: 0x000C,
            0x1030: 0x1}  # WRITE_OK always set
    return FakeBridge(regs)


class V965DriverTests(unittest.TestCase):
    def test_probe_variant(self):
        driver = V965Driver(v965_bridge(0x2), 0xEE000000).identify()
        self.assertEqual(driver["model"], "V965")
        driver = V965Driver(v965_bridge(0xE), 0xEE000000).identify()
        self.assertEqual(driver["model"], "V965A")

    def test_explicit_variant_mismatch_rejected(self):
        driver = V965Driver(v965_bridge(0x2), 0xEE000000, model="V965A")
        with self.assertRaisesRegex(ValueError, "config says V965A"):
            driver.identify()

    def test_bad_board_id_rejected(self):
        bridge = v965_bridge(0x2)
        bridge.regs[0x803E] = 0xC6
        with self.assertRaisesRegex(ValueError, "board ID"):
            V965Driver(bridge, 0xEE000000).identify()

    def test_config_validation_before_writes(self):
        bridge = v965_bridge(0x2)
        driver = V965Driver(bridge, 0xEE000000)
        with self.assertRaisesRegex(ValueError, "out of range"):
            driver.configure({"channels": [{"channel": 16, "threshold_high": 5}],
                              "iped": 180})
        self.assertFalse(bridge.writes)

    def test_clear_data_releases_reset(self):
        bridge = v965_bridge(0x2)
        driver = V965Driver(bridge, 0xEE000000)
        driver.identify()
        bridge.writes.clear()
        driver.clear_data()
        self.assertEqual(bridge.writes, [
            (0x1032, 1 << 2),  # assert CLEAR DATA
            (0x1034, 1 << 2),  # release it again
            (0x1040, 0),       # event counter reset
        ])

    def test_configure_clears_test_acq_by_default(self):
        bridge = v965_bridge(0x2)
        driver = V965Driver(bridge, 0xEE000000)
        driver.identify()
        bridge.writes.clear()
        driver.configure({"iped": 180})
        self.assertIn((0x1034, 1 << 6), bridge.writes)

    def test_configure_sets_test_acq_when_requested(self):
        bridge = v965_bridge(0x2)
        driver = V965Driver(bridge, 0xEE000000)
        driver.identify()
        bridge.writes.clear()
        driver.configure({"iped": 180, "test_acq": True})
        self.assertIn((0x1032, 1 << 6), bridge.writes)
        self.assertNotIn((0x1034, 1 << 6), bridge.writes)

    def test_load_test_event_follows_manual_sequence(self):
        bridge = v965_bridge(0x2)
        driver = V965Driver(bridge, 0xEE000000)
        driver.identify()
        bridge.writes.clear()
        words = list(range(0x100, 0x120))
        driver.load_test_event(words)
        self.assertEqual(bridge.writes, [
            (0x1032, 1 << 6),          # reset write pointer
            (0x1034, 1 << 6),          # reset read pointer, release write
            *[(0x103E, w) for w in words],
            (0x1032, 1 << 6),          # reset write pointer, release read
        ])

    def test_load_test_event_requires_32_words(self):
        driver = V965Driver(v965_bridge(0x2), 0xEE000000)
        driver.identify()
        with self.assertRaisesRegex(ValueError, "exactly 32"):
            driver.load_test_event([0] * 31)


class V1x90DriverTests(unittest.TestCase):
    def test_probe_variant(self):
        self.assertEqual(
            V1190Driver(tdc_bridge(0x04A6, 0x01), 0xEE000000).identify()["model"],
            "V1190B",
        )
        self.assertEqual(
            V1290Driver(tdc_bridge(0x050A, 0x02), 0xEE000000).identify()["model"],
            "V1290N",
        )

    def test_enable_pattern_word_count(self):
        for board, vers, expected_operands in (
            (0x04A6, 0x00, 8), (0x04A6, 0x01, 4),
            (0x050A, 0x00, 2), (0x050A, 0x02, 1),
        ):
            bridge = tdc_bridge(board, vers)
            driver = V1190Driver(bridge, 0xEE000000) if board == 0x04A6 else V1290Driver(bridge, 0xEE000000)
            driver.identify()
            driver.set_channel_enable_mask(1)
            opcodes = [v for addr, v in bridge.writes if addr == 0x102E]
            self.assertEqual(opcodes[0], 0x4400)
            self.assertEqual(len(opcodes), 1 + expected_operands)

    def test_resolution_opcode_codes(self):
        bridge = tdc_bridge(0x04A6, 0x00)
        driver = V1190Driver(bridge, 0xEE000000)
        driver.identify()
        for ps, expected_code in ((100, 2), (200, 1), (800, 0)):
            driver.set_resolution(ps)
            opcodes = [v for addr, v in bridge.writes if addr == 0x102E]
            self.assertEqual(opcodes[-2:], [0x2400, expected_code])

    def test_pair_resolution_uses_pair_opcode(self):
        bridge = tdc_bridge(0x04A6, 0x00)
        driver = V1190Driver(bridge, 0xEE000000)
        driver.identify()
        driver.set_edge_detection(EdgeMode.PAIR)
        driver.set_resolution(Resolution.T100)
        driver.set_pair_resolution(PairLeadingResolution.T200, PairWidthResolution.T400)
        opcodes = [v for addr, v in bridge.writes if addr == 0x102E]
        # 24xx read resolution, then 25xx leading code 1 | width code 2 << 8.
        self.assertEqual(opcodes[-4:], [0x2400, 2, 0x2500, 0x201])

    def test_pair_requires_both_resolutions(self):
        driver = V1190Driver(tdc_bridge(0x04A6, 0x00), 0xEE000000)
        driver.identify()
        with self.assertRaisesRegex(ValueError, "pair_leading_resolution_ps"):
            driver.configure({"edge_mode": EdgeMode.PAIR, "resolution_ps": 100})

    def test_default_edge_mode_is_leading(self):
        bridge = tdc_bridge(0x050A, 0x02)
        driver = V1290Driver(bridge, 0xEE000000)
        driver.identify()
        driver.configure({})
        # opcode 0x2200 (set detection) is followed by operand 2 (leading)
        opcodes = [v for addr, v in bridge.writes if addr == 0x102E]
        self.assertEqual(opcodes[opcodes.index(0x2200) + 1], 2)

    def test_edge_mode_accepts_lowercase_string(self):
        driver = V1290Driver(tdc_bridge(0x050A, 0x02), 0xEE000000)
        driver.identify()
        driver.configure({"edge_mode": "leading"})
        self.assertFalse(driver.pair_mode)

    def test_v1290_25ps_uses_physical_enable_pattern(self):
        # 460n/0x11111111 is only for the lower-resolution modes; at 25 ps
        # the physical channel pattern uses the normal 44xx opcode.
        for vers, n_words in ((0x00, 2), (0x02, 1)):
            bridge = tdc_bridge(0x050A, vers)
            driver = V1290Driver(bridge, 0xEE000000)
            driver.identify()
            driver.resolution = Resolution.T25
            driver.set_channel_enable_mask(0xFFFFFFFF)
            opcodes = [v for addr, v in bridge.writes if addr == 0x102E]
            self.assertEqual(opcodes, [0x4400] + [0xFFFF] * n_words)


class FakeV1718Device:
    """Records scaler configuration and mimics the CAENVMELib readback."""

    def __init__(self):
        self.scaler = (0, 0, IOSources.MANUAL_SW, IOSources.MANUAL_SW, IOSources.MANUAL_SW)

    def set_scaler_conf(self, limit, auto_reset, hit, gate, reset):
        self.scaler = (limit, auto_reset, hit, gate, reset)

    def get_scaler_conf(self):
        limit, auto_reset, hit, gate, reset = self.scaler
        return limit, 0x400 if auto_reset else 0, hit, gate, reset


class V1718ScalerTests(unittest.TestCase):
    def test_in0_hit_source_uses_mux_bit_10(self):
        bridge = V1718Bridge(0)
        bridge.device = FakeV1718Device()
        bridge.configure_scaler(1023, True, IOSources.INPUT_SRC_0,
                                IOSources.MANUAL_SW, IOSources.MANUAL_SW)
        # CAENVMELib maps only cvCoincidence to the manual's Input 0 bit.
        self.assertEqual(bridge.device.scaler[2], IOSources.COINCIDENCE)
        self.assertEqual(bridge.get_scaler()[2], IOSources.INPUT_SRC_0)


class FirmwareFilterTests(unittest.TestCase):
    def test_zero_or_missing_firmware_rejected(self):
        for fw in ("0.00", "0", "0.0", "", "  "):
            self.assertFalse(_valid_firmware(fw))
        for fw in ("4.2", "1.0", "10.01"):
            self.assertTrue(_valid_firmware(fw))


if __name__ == "__main__":
    unittest.main()
