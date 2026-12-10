"""Offline self-checks for VME word decoding and config validation.

Run with: python -m unittest daq.hardware.vme.test_decode
No hardware is needed.
"""

import unittest

from .v1x90 import (
    PairLeadingResolution,
    PairWidthResolution,
    Resolution,
    decode_tdc,
    validate_tdc_config,
)
from .v965 import (
    decode_v965,
    v965_threshold_offset,
    validate_v965_config,
)


def v965_header(geo: int, crate: int, count: int) -> int:
    return (geo << 27) | (2 << 24) | (crate << 16) | (count << 8)


def v965_data(geo: int, channel: int, adc: int, high: bool = True) -> int:
    return (geo << 27) | (channel << 17) | ((0 if high else 1) << 16) | (adc & 0xFFF)


def v965_eob(geo: int, counter: int) -> int:
    return (geo << 27) | (4 << 24) | (counter & 0xFFFFFF)


def tdc_global_header(counter: int, geo: int) -> int:
    return (0b01000 << 27) | ((counter & 0x7FFFF) << 5) | (geo & 0x1F)


def tdc_header(tdc: int, event_id: int, bunch: int) -> int:
    return (0b001 << 27) | ((tdc & 0x3) << 24) | ((event_id & 0xFFF) << 12) | (bunch & 0xFFF)


def tdc_measurement(channel: int, value: int, *, board: str, trailing: bool = False, width: int | None = None) -> int:
    shift = 21 if board.startswith("V1290") else 19
    w = (trailing << 26) | (channel << shift)
    meas_mask = 0x1FFFFF if board.startswith("V1290") else 0x7FFFF
    w |= ((width & 0x7F) << 12) | (value & 0xFFF) if width is not None else (value & meas_mask)
    return w


def tdc_ettt(tag: int) -> int:
    return (0b10001 << 27) | (tag & 0x07FFFFFF)


def tdc_trailer(status: int, words: int, geo: int) -> int:
    return (0b10000 << 27) | (status << 24) | (words << 5) | geo


class V965DecodeTests(unittest.TestCase):
    def test_v965_event(self):
        words = [
            v965_header(5, 3, 2),
            v965_data(5, 7, 1234),
            v965_data(5, 0, 400, high=False),
            v965_eob(5, 42),
        ]
        events = decode_v965(words, 16)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual((ev.geo, ev.crate, ev.counter), (5, 3, 42))
        self.assertEqual([(h.channel, h.high_range, h.adc) for h in ev.hits],
                         [(7, True, 1234), (0, False, 400)])

    def test_v965a_three_bit_channel(self):
        # V965A uses bits [19:17] for the channel; bit 20 must be ignored.
        word = (1 << 20) | v965_data(5, 6, 10)
        hit = decode_v965([v965_header(5, 1, 1), word, v965_eob(5, 1)], 8)[0].hits[0]
        self.assertEqual(hit.channel, 6)

    def test_not_valid_words_ignored(self):
        self.assertEqual(decode_v965([0xC0000000], 16), [])

    def test_threshold_stride_differs_by_variant(self):
        self.assertEqual(v965_threshold_offset(3, True, "V965"), 0x108C)
        self.assertEqual(v965_threshold_offset(3, False, "V965"), 0x108E)
        self.assertEqual(v965_threshold_offset(3, True, "V965A"), 0x1098)
        self.assertEqual(v965_threshold_offset(3, False, "V965A"), 0x109C)

    def test_config_validation(self):
        cfg = {"iped": 180, "channels": [{"channel": 12, "threshold_high": 100}]}
        self.assertEqual(validate_v965_config(cfg, "V965"), [])
        self.assertTrue(validate_v965_config(cfg, "V965A"))
        self.assertTrue(validate_v965_config({"iped": 30}, "V965"))
        self.assertTrue(validate_v965_config({"fast_clear_us": 50}, "V965"))


class TDCDecodeTests(unittest.TestCase):
    def test_trigger_matching_event_and_ettt(self):
        words = [
            tdc_global_header(7, 3),
            tdc_header(1, 10, 20),
            tdc_measurement(60, 12345, board="V1190"),
            tdc_measurement(61, 55, board="V1190", trailing=True),
            tdc_ettt(0x1234567),
            tdc_trailer(2, 6, 3),
        ]
        (event,) = decode_tdc(words, board="V1190A", resolution=Resolution.T100)
        self.assertEqual((event.geo, event.counter, event.status, event.word_count), (3, 7, 2, 6))
        self.assertEqual([(h.channel, h.raw_measurement, h.trailing) for h in event.hits],
                         [(60, 12345, False), (61, 55, True)])
        self.assertEqual([h.time_ps for h in event.hits], [12345 * 100, 55 * 100])
        self.assertEqual(event.hits[0].tdc, 1)
        self.assertEqual(event.hits[0].event_id, 10)
        self.assertEqual(event.hits[0].bunch_id, 20)
        tag_raw = 0x1234567 * 32 + 3
        self.assertEqual(event.trigger_time_tag_raw, tag_raw)
        self.assertEqual(event.trigger_time_tag_ps, tag_raw * 25_000)

    def test_v1290_25ps_channel_and_measurement_bits(self):
        word = tdc_measurement(31, 0x1ABCDE, board="V1290A")
        (event,) = decode_tdc([word], board="V1290A", resolution=Resolution.T25,
                              mode="continuous")
        self.assertEqual(event.hits[0].channel, 31)
        self.assertEqual(event.hits[0].raw_measurement, 0x1ABCDE)
        self.assertEqual(event.hits[0].raw_word, word)
        self.assertEqual(event.hits[0].time_ps, 0x1ABCDE * 25)

    def test_pair_mode_layout(self):
        word = tdc_measurement(5, 0xABC, board="V1190", width=0x21)
        (event,) = decode_tdc([word], board="V1190B", resolution=Resolution.T100,
                              mode="continuous",
                              pair_leading=PairLeadingResolution.T200,
                              pair_width=PairWidthResolution.T100)
        hit = event.hits[0]
        self.assertEqual((hit.raw_measurement, hit.raw_width), (0xABC, 0x21))
        self.assertEqual(hit.raw_word, word)
        self.assertEqual((hit.time_ps, hit.width_ps), (0xABC * 200, 0x21 * 100))

    def test_config_validation(self):
        self.assertEqual(validate_tdc_config({}, "V1190A"), [])
        self.assertTrue(validate_tdc_config({"resolution_ps": 25}, "V1190A"))
        self.assertTrue(validate_tdc_config({"edge_mode": "pair", "resolution_ps": 25}, "V1290A"))
        self.assertTrue(validate_tdc_config({"enabled_channels": [32]}, "V1290A"))
        # Pair mode requires both pair resolutions.
        errors = validate_tdc_config({"edge_mode": "pair", "resolution_ps": 100}, "V1190A")
        self.assertTrue(any("pair_leading_resolution_ps" in e for e in errors))
        self.assertTrue(any("pair_width_resolution_ps" in e for e in errors))
        # Valid pair config, including 400 ps leading (pair-only) and 800 ps read.
        self.assertEqual(validate_tdc_config({
            "edge_mode": "pair",
            "resolution_ps": 800,
            "pair_leading_resolution_ps": PairLeadingResolution.T400,
            "pair_width_resolution_ps": PairWidthResolution.T800,
        }, "V1290A"), [])
        self.assertTrue(validate_tdc_config({
            "edge_mode": "pair",
            "resolution_ps": 100,
            "pair_leading_resolution_ps": 300,
            "pair_width_resolution_ps": 100,
        }, "V1190A"))
        # Default window (-1000 ns offset, 500 ns width) must pass.
        self.assertEqual(validate_tdc_config(
            {"window_width_ns": 500, "window_offset_ns": -1000}, "V1190A"
        ), [])
        self.assertTrue(validate_tdc_config(
            {"window_width_ns": 2000, "window_offset_ns": 3000}, "V1190A"
        ))


if __name__ == "__main__":
    unittest.main()
