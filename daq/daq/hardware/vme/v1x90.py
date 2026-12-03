"""V1190A/B and V1290A/N multihit TDC drivers.

Both families share the HPTDC register map and microcontroller opcode
protocol, so one base class implements the common behaviour and the
subclasses only fix the variant limits (channels, TDCs, resolutions).
"""

import logging
import time
from typing import Sequence

from .decode import (
    V1190_BOARD_ID,
    V1290_BOARD_ID,
    V1X90_CHANNELS,
    V1X90_EDGE_MODES,
    V1X90_RESOLUTIONS,
    V1X90_TDCS,
    V1X90_VERS,
    EdgeMode,
    PairLeadingResolution,
    PairWidthResolution,
    Resolution,
    TDCEvent,
    decode_tdc,
    validate_tdc_config,
)
from .v1718 import V1718Bridge

_LOG = logging.getLogger("daq.vme")

_CONTROL = 0x1000
_STATUS = 0x1002
_INT_LEVEL = 0x100A
_INT_VECTOR = 0x100C
_GEO = 0x100E
_MCST_BASE = 0x1010
_MCST_CTRL = 0x1012
_MODULE_RESET = 0x1014
_SW_CLEAR = 0x1016
_SW_EVENT_RESET = 0x1018
_SW_TRIGGER = 0x101A
_EVENT_COUNTER = 0x101C
_EVENTS_STORED = 0x1020
_ALMOST_FULL = 0x1022
_BLT_EVENT_NUMBER = 0x1024
_FIRMWARE = 0x1026
_OUT_PROG = 0x102C
_MICRO = 0x102E
_MICRO_HANDSHAKE = 0x1030
_EVENT_FIFO = 0x1038
_EVENT_FIFO_STORED = 0x103C
_EVENT_FIFO_STATUS = 0x103E

_WRITE_OK = 0
_READ_OK = 1

# Control register bits
_CTRL_BERREN = 0
_CTRL_TERM = 1
_CTRL_TERM_SW = 2
_CTRL_EMPTY_EVENT = 3
_CTRL_ALIGN64 = 4
_CTRL_COMPENSATION = 5
_CTRL_TEST_FIFO = 6
_CTRL_READ_COMP = 7
_CTRL_EVENT_FIFO = 8
_CTRL_ETTT = 9

# Status register bits
_ST_DATA_READY = 15
_ST_ALM_FULL = 14
_ST_FULL = 13
_ST_TRG_MATCH = 12
_ST_ERROR = 9  # ERROR0; ERROR1..3 follow
_ST_TERM_ON = 10
_ST_PAIR = 1
_ST_TRIGGER_LOST = 0

# Opcodes
OP_TRG_MATCH = 0x0000
OP_CONT_STOR = 0x0100
OP_READ_ACQ_MODE = 0x0200
OP_SET_WIN_WIDTH = 0x1000
OP_SET_WIN_OFFS = 0x1100
OP_SET_SW_MARGIN = 0x1200
OP_SET_REJ_MARGIN = 0x1300
OP_EN_SUB_TRG = 0x1400
OP_DIS_SUB_TRG = 0x1500
OP_READ_TRG_CONF = 0x1600
OP_SET_DETECTION = 0x2200
OP_READ_DETECTION = 0x2300
OP_SET_LSB = 0x2400
OP_SET_PAIR_RES = 0x2500
OP_READ_RES = 0x2600
OP_SET_DEAD_TIME = 0x2800
OP_EN_HEAD_TRAILER = 0x3000
OP_DIS_HEAD_TRAILER = 0x3100
OP_SET_EVENT_SIZE = 0x3300
OP_SET_ERROR_TYPES = 0x3900
OP_EN_ERROR_MARK = 0x3500
OP_DIS_ERROR_MARK = 0x3600
OP_EN_ERROR_BYPASS = 0x3700
OP_DIS_ERROR_BYPASS = 0x3800
OP_SET_FIFO_SIZE = 0x3B00
OP_EN_CHANNEL = 0x4000
OP_DIS_CHANNEL = 0x4100
OP_EN_ALL_CH = 0x4200
OP_DIS_ALL_CH = 0x4300
OP_WRITE_EN_PATTERN = 0x4400
OP_READ_EN_PATTERN = 0x4500
OP_WRITE_EN_PATTERN32 = 0x4600
OP_SET_GLOB_OFFS = 0x5000
OP_SET_ADJUST_CH = 0x5200
OP_SET_RC_ADJ = 0x5400
OP_READ_TDC_ID = 0x6000
OP_READ_MICRO_REV = 0x6100
OP_READ_FW_DATE = 0xC200

_ROM_SERIAL = (0x4080, 0x4084)
_MICRO_TIMEOUT_S = 2.0

# OP_SET_LSB operands: 00=800 ps, 01=200 ps, 10=100 ps, 11=25 ps (V1290).
# Pair-mode codes live in decode.py next to the resolution enums.


def _ns_to_12bit(ns: float) -> int:
    """Convert nanoseconds to a signed 12-bit word of 25 ns clock cycles."""
    cycles = round(float(ns) / 25)
    if not -2048 <= cycles <= 2047:
        raise ValueError(f"{ns} ns out of the 12-bit 25 ns range")
    return cycles & 0xFFF


class V1x90Driver:
    """Base driver for the V1190/V1290 TDC family."""

    board_id = 0
    model = ""

    def __init__(
        self,
        bridge: V1718Bridge,
        base_address: int,
        model: str | None = None,
    ):
        self.bridge = bridge
        self.base = int(base_address)
        self.model = model or self.model
        self.n_channels = V1X90_CHANNELS.get(self.model)
        self.n_tdcs = V1X90_TDCS.get(self.model)
        self.resolution = Resolution.T100
        self.mode = "trigger_matching"
        self.pair_mode = False
        self.pair_leading: PairLeadingResolution | None = None
        self.pair_width: PairWidthResolution | None = None

    def _addr(self, offset: int) -> int:
        return self.base + offset

    # ── identification ──────────────────────────────────────────

    def read_rom(self) -> dict:
        def rom(addr: int) -> int:
            return self.bridge.read16(self._addr(addr))

        serial = (rom(_ROM_SERIAL[0]) << 8) | rom(_ROM_SERIAL[1])
        return {
            "board_id": (rom(0x4034) << 16) | (rom(0x4038) << 8) | rom(0x403C),
            "vers": rom(0x4030),
            "revision": rom(0x404C),
            "serial_number": serial,
            "firmware_revision": rom(_FIRMWARE),
        }

    def identify(self) -> dict:
        """Probe board ID + ROM version, set the exact variant, return info."""
        rom = self.read_rom()
        if rom["board_id"] != self.board_id:
            raise ValueError(
                f"{self.__class__.__name__} at 0x{self.base:08X}: board ID "
                f"0x{rom['board_id']:04X} != 0x{self.board_id:04X}"
            )
        family = "V1190" if self.board_id == V1190_BOARD_ID else "V1290"
        detected = next(
            (m for m, v in V1X90_VERS.items() if m.startswith(family) and v == rom["vers"]),
            None,
        )
        if detected is None:
            raise ValueError(
                f"{family} at 0x{self.base:08X}: unknown ROM vers 0x{rom['vers']:02X}"
            )
        if self.model and self.model != detected:
            raise ValueError(
                f"at 0x{self.base:08X}: config says {self.model} "
                f"({V1X90_CHANNELS[self.model]} ch) but hardware is {detected} "
                f"({V1X90_CHANNELS[detected]} ch)"
            )
        self.model = detected
        self.n_channels = V1X90_CHANNELS[detected]
        self.n_tdcs = V1X90_TDCS[detected]
        _LOG.info(
            "%s at 0x%08X: %s (%s ch, %s TDCs), serial=%s firmware=0x%04X",
            family, self.base, self.model, self.n_channels, self.n_tdcs,
            rom["serial_number"], rom["firmware_revision"],
        )
        return {**rom, "model": self.model, "n_channels": self.n_channels, "n_tdcs": self.n_tdcs}

    def require_model(self) -> None:
        if self.model is None:
            self.identify()

    # ── microcontroller protocol ───────────────────────────────

    def _wait_handshake(self, bit: int) -> None:
        deadline = time.monotonic() + _MICRO_TIMEOUT_S
        while not (self.bridge.read16(self._addr(_MICRO_HANDSHAKE)) & (1 << bit)):
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"{self.model or 'V1x90'}: microcontroller handshake timeout "
                    f"(bit {bit}) at 0x{self.base:08X}"
                )

    def write_opcode(self, opcode: int, operands: Sequence[int] = ()) -> None:
        self._wait_handshake(_WRITE_OK)
        self.bridge.write16(self._addr(_MICRO), opcode)
        for word in operands:
            self._wait_handshake(_WRITE_OK)
            self.bridge.write16(self._addr(_MICRO), int(word) & 0xFFFF)

    def read_opcode(self, opcode: int, n_words: int = 1) -> list[int]:
        self._wait_handshake(_WRITE_OK)
        self.bridge.write16(self._addr(_MICRO), opcode)
        result = []
        for _ in range(n_words):
            self._wait_handshake(_READ_OK)
            result.append(self.bridge.read16(self._addr(_MICRO)))
        return result

    # ── basic cycles ────────────────────────────────────────────

    def module_reset(self) -> None:
        self.bridge.write16(self._addr(_MODULE_RESET), 0)

    def software_clear(self) -> None:
        self.bridge.write16(self._addr(_SW_CLEAR), 0)

    def software_event_reset(self) -> None:
        self.bridge.write16(self._addr(_SW_EVENT_RESET), 0)

    def software_trigger(self) -> None:
        self.bridge.write16(self._addr(_SW_TRIGGER), 0)

    def set_geo(self, geo: int) -> None:
        self.bridge.write16(self._addr(_GEO), geo & 0x1F)

    def event_counter(self) -> int:
        return self.bridge.read32(self._addr(_EVENT_COUNTER))

    def events_stored(self) -> int:
        return self.bridge.read16(self._addr(_EVENTS_STORED))

    def read_status(self) -> dict[str, bool]:
        s = self.bridge.read16(self._addr(_STATUS))
        errors = [(s >> (6 + i)) & 1 for i in range(4)]
        return {
            "data_ready": bool((s >> _ST_DATA_READY) & 1),
            "almost_full": bool((s >> _ST_ALM_FULL) & 1),
            "full": bool((s >> _ST_FULL) & 1),
            "trigger_matching": bool((s >> _ST_TRG_MATCH) & 1),
            "term_on": bool((s >> _ST_TERM_ON) & 1),
            "pair": bool((s >> _ST_PAIR) & 1),
            "trigger_lost": bool((s >> _ST_TRIGGER_LOST) & 1),
            "error": any(errors),
            "error_bits": "".join(str(b) for b in errors),
        }

    def data_ready(self) -> bool:
        return bool(self.bridge.read16(self._addr(_STATUS)) & (1 << _ST_DATA_READY))

    # ── configuration ───────────────────────────────────────────

    def set_acquisition_mode(self, mode: str) -> None:
        if mode == "trigger_matching":
            self.write_opcode(OP_TRG_MATCH)
        elif mode == "continuous":
            self.write_opcode(OP_CONT_STOR)
        else:
            raise ValueError("mode must be 'trigger_matching' or 'continuous'")
        self.mode = mode

    def get_acquisition_mode(self) -> bool:
        """True when trigger matching mode is active."""
        return bool(self.read_opcode(OP_READ_ACQ_MODE)[0] & 1)

    def set_trigger_window(
        self,
        width_ns: float,
        offset_ns: float,
        *,
        extra_search_ns: float | None = None,
        reject_margin_ns: float | None = None,
        subtract_trigger_time: bool = False,
    ) -> None:
        self.write_opcode(OP_SET_WIN_WIDTH, [_ns_to_12bit(width_ns)])
        self.write_opcode(OP_SET_WIN_OFFS, [_ns_to_12bit(offset_ns)])
        if extra_search_ns is not None:
            self.write_opcode(OP_SET_SW_MARGIN, [_ns_to_12bit(extra_search_ns)])
        if reject_margin_ns is not None:
            self.write_opcode(OP_SET_REJ_MARGIN, [_ns_to_12bit(reject_margin_ns)])
        self.write_opcode(OP_EN_SUB_TRG if subtract_trigger_time else OP_DIS_SUB_TRG)

    def read_trigger_configuration(self) -> list[int]:
        return self.read_opcode(OP_READ_TRG_CONF, 5)

    def set_edge_detection(self, mode: EdgeMode) -> None:
        """Set edge detection mode (pair, trailing, leading, or both)."""
        if mode not in EdgeMode:
            raise ValueError(f"Invalid edge mode: {mode}. Must be one of {list(EdgeMode)}")
        self.write_opcode(OP_SET_DETECTION, [mode.value])
        self.pair_mode = (mode == EdgeMode.PAIR)
        if not self.pair_mode:
            self.pair_leading = self.pair_width = None

    def set_resolution(self, ps: int | Resolution) -> None:
        """Set the read resolution / leading-trailing LSB (opcode 24xx)."""
        try:
            res = ps if isinstance(ps, Resolution) else Resolution(ps)
        except ValueError:
            raise ValueError(
                f"resolution {ps} ps is not valid; choose from "
                f"{[r.value for r in Resolution]}"
            ) from None
        self.require_model()
        if res.value not in V1X90_RESOLUTIONS[self.model]:
            raise ValueError(
                f"{res.name} (ps={res.value}) not supported for {self.model}: "
                f"{V1X90_RESOLUTIONS[self.model]}"
            )
        self.write_opcode(OP_SET_LSB, [res.code])
        self.resolution = res

    def set_pair_resolution(
        self,
        leading: int | PairLeadingResolution,
        width: int | PairWidthResolution,
    ) -> None:
        """Set pair-mode leading-time and width resolutions (opcode 25xx)."""
        if not self.pair_mode:
            raise ValueError("pair resolutions require pair edge mode")
        lead = (leading if isinstance(leading, PairLeadingResolution)
                else PairLeadingResolution(leading))
        wid = (width if isinstance(width, PairWidthResolution)
               else PairWidthResolution(width))
        # leading time in bits [2:0], pulse width in bits [11:8]
        self.write_opcode(OP_SET_PAIR_RES, [lead.code | (wid.code << 8)])
        self.pair_leading = lead
        self.pair_width = wid

    def set_dead_time(self, ns: int) -> None:
        codes = {5: 0, 10: 1, 30: 2, 100: 3}
        if ns not in codes:
            raise ValueError("dead time must be 5, 10, 30 or 100 ns")
        self.write_opcode(OP_SET_DEAD_TIME, [codes[ns]])

    def set_tdc_header_trailer(self, enabled: bool) -> None:
        self.write_opcode(OP_EN_HEAD_TRAILER if enabled else OP_DIS_HEAD_TRAILER)

    def set_max_hits_per_event(self, limit: int) -> None:
        self.write_opcode(OP_SET_EVENT_SIZE, [int(limit) & 0xFF])

    def set_fifo_size(self, words: int) -> None:
        self.write_opcode(OP_SET_FIFO_SIZE, [int(words) & 0x7])

    def set_error_handling(self, *, mark: bool = True, bypass: bool = False, types: int | None = None) -> None:
        self.write_opcode(OP_EN_ERROR_MARK if mark else OP_DIS_ERROR_MARK)
        self.write_opcode(OP_EN_ERROR_BYPASS if bypass else OP_DIS_ERROR_BYPASS)
        if types is not None:
            self.write_opcode(OP_SET_ERROR_TYPES, [int(types) & 0x7FF])

    def enable_channel(self, ch: int) -> None:
        self.write_opcode(OP_EN_CHANNEL | ch)

    def disable_channel(self, ch: int) -> None:
        self.write_opcode(OP_DIS_CHANNEL | ch)

    def set_channel_enable_mask(self, mask: int) -> None:
        """Write the enable pattern; word count is fixed by the variant."""
        self.require_model()
        n_words = {128: 8, 64: 4, 32: 2, 16: 1}[self.n_channels]
        if self.model.startswith("V1290") and self.resolution is Resolution.T25:
            # At 25 ps each TDC has only 8 active channels (0,4,...28);
            # the mandatory pattern is 0x11111111 (manual Appendix B).
            for tdc in range(self.n_tdcs):
                self.write_opcode(OP_WRITE_EN_PATTERN32 | tdc, [0x1111, 0x1111])
            return
        operands = [(int(mask) >> (16 * i)) & 0xFFFF for i in range(n_words)]
        self.write_opcode(OP_WRITE_EN_PATTERN, operands)

    def get_channel_enable_mask(self) -> list[int]:
        self.require_model()
        n_words = {128: 8, 64: 4, 32: 2, 16: 1}[self.n_channels]
        return self.read_opcode(OP_READ_EN_PATTERN, n_words)

    def set_global_offset(self, coarse: int, fine: int) -> None:
        self.write_opcode(OP_SET_GLOB_OFFS, [int(coarse) & 0xFFFF, int(fine) & 0xFFFF])

    def set_channel_adjust(self, channel: int, offset: int) -> None:
        self.write_opcode(OP_SET_ADJUST_CH | channel, [int(offset) & 0xFF])

    def set_rc_adjust(self, tdc: int, value: int) -> None:
        if not self.model.startswith("V1290"):
            raise ValueError("RC adjust is only available on V1290")
        self.write_opcode(OP_SET_RC_ADJ | tdc, [int(value) & 0xFFF])

    def read_tdc_id(self, tdc: int) -> list[int]:
        return self.read_opcode(OP_READ_TDC_ID | tdc, 2)

    def read_micro_firmware(self) -> dict:
        rev = self.read_opcode(OP_READ_MICRO_REV)[0]
        date = self.read_opcode(OP_READ_FW_DATE, 4)
        return {"revision": rev, "date": date}

    def set_control(self, **flags: bool) -> None:
        """Set Control Register bits by name (see ``_CTRL_*`` constants)."""
        names = {
            "berr_enable": _CTRL_BERREN,
            "term": _CTRL_TERM,
            "term_sw": _CTRL_TERM_SW,
            "empty_event": _CTRL_EMPTY_EVENT,
            "align64": _CTRL_ALIGN64,
            "compensation": _CTRL_COMPENSATION,
            "test_fifo": _CTRL_TEST_FIFO,
            "read_comp": _CTRL_READ_COMP,
            "event_fifo": _CTRL_EVENT_FIFO,
            "ett_tag": _CTRL_ETTT,
        }
        value = self.bridge.read16(self._addr(_CONTROL))
        for name, enabled in flags.items():
            if name not in names:
                raise ValueError(f"unknown control flag {name!r}")
            bit = 1 << names[name]
            value = (value | bit) if enabled else (value & ~bit)
        self.bridge.write16(self._addr(_CONTROL), value)

    def configure(self, cfg: dict) -> None:
        self.require_model()
        errors = validate_tdc_config(cfg, self.model)
        if errors:
            raise ValueError(f"{self.model} at 0x{self.base:08X}: " + "; ".join(errors))

        self.software_clear()
        self.set_acquisition_mode("trigger_matching" if cfg.get("trigger_matching", True) else "continuous")

        edge_mode = cfg.get("edge_mode", "both")
        if isinstance(edge_mode, str):
            edge_mode = EdgeMode[edge_mode]
        self.set_edge_detection(edge_mode)
        self.set_resolution(cfg.get("resolution_ps", Resolution.T100))
        if self.pair_mode:
            self.set_pair_resolution(
                cfg["pair_leading_resolution_ps"],
                cfg["pair_width_resolution_ps"],
            )
        if cfg.get("dead_time_ns") is not None:
            self.set_dead_time(cfg["dead_time_ns"])
        self.set_tdc_header_trailer(cfg.get("tdc_header_trailer", True))
        self.set_error_handling(
            mark=cfg.get("error_mark", True),
            bypass=cfg.get("error_bypass", False),
            types=cfg.get("error_types"),
        )
        if cfg.get("max_hits_per_event") is not None:
            self.set_max_hits_per_event(cfg["max_hits_per_event"])
        if cfg.get("fifo_size") is not None:
            self.set_fifo_size(cfg["fifo_size"])
        if cfg.get("trigger_matching", True):
            self.set_trigger_window(
                cfg.get("window_width_ns", 500),
                cfg.get("window_offset_ns", -1000),
                extra_search_ns=cfg.get("extra_search_ns"),
                reject_margin_ns=cfg.get("reject_margin_ns"),
                subtract_trigger_time=cfg.get("subtract_trigger_time", False),
            )
            if cfg.get("trigger_configuration") is not None:
                _LOG.debug("%s: trigger config = %s", self.model, self.read_trigger_configuration())

        mask = cfg.get("channel_enable_mask")
        if mask is None and cfg.get("enabled_channels") is not None:
            mask = sum(1 << int(ch) for ch in cfg["enabled_channels"])
        self.set_channel_enable_mask((1 << self.n_channels) - 1 if mask is None else mask)
        if cfg.get("global_offset") is not None:
            off = cfg["global_offset"]
            self.set_global_offset(off[0], off[1])
        for ch, value in (cfg.get("channel_adjust") or {}).items():
            self.set_channel_adjust(int(ch), value)
        if cfg.get("rc_adjust") is not None and self.model.startswith("V1290"):
            for tdc, value in cfg["rc_adjust"].items():
                self.set_rc_adjust(int(tdc), value)
        if cfg.get("geo") is not None:
            self.set_geo(cfg["geo"])
        if cfg.get("interrupt_level") is not None:
            self.bridge.write16(self._addr(_INT_LEVEL), int(cfg["interrupt_level"]) & 0x7)
        if cfg.get("interrupt_vector") is not None:
            self.bridge.write16(self._addr(_INT_VECTOR), int(cfg["interrupt_vector"]) & 0xFF)
        if cfg.get("almost_full") is not None:
            self.bridge.write16(self._addr(_ALMOST_FULL), int(cfg["almost_full"]) & 0xFFFF)
        if cfg.get("blt_event_number") is not None:
            self.bridge.write16(self._addr(_BLT_EVENT_NUMBER), int(cfg["blt_event_number"]) & 0x1F)
        if cfg.get("out_prog") is not None:
            self.bridge.write16(self._addr(_OUT_PROG), int(cfg["out_prog"]) & 0xFFF)
        control = cfg.get("control") or {}
        self.set_control(**control)

    # ── readout ─────────────────────────────────────────────────

    def read_raw_d32(self, n_words: int = 16384) -> list[int]:
        words = []
        for _ in range(n_words):
            w = self.bridge.read32(self.base)
            if (w >> 27) & 0x1F == 0b11000:  # filler / empty buffer
                break
            words.append(w)
            if (w >> 27) & 0x1F == 0b10000:  # global trailer
                break
        return words

    def read_raw_fifo_d32(self, n_words: int = 16384) -> list[int]:
        words = []
        for _ in range(n_words):
            w = self.bridge.read32(self._addr(_EVENT_FIFO))
            if (w >> 27) & 0x1F == 0b11000:
                break
            words.append(w)
        return words

    def read_raw_blt(self, max_bytes: int = 65536, *, mblt: bool = False) -> list[int]:
        result = self.bridge.blt_read(self.base, max_bytes // 4, mblt=mblt)
        data = b"".join(w.to_bytes(4, "little") for w in result)
        return [int.from_bytes(data[4 * i : 4 * i + 4], "little") for i in range(len(data) // 4)]

    def decode(self, words: Sequence[int]) -> list[TDCEvent]:
        self.require_model()
        if self.pair_mode and self.pair_leading is None:
            raise ValueError("pair mode is enabled but pair resolutions are not set")
        return decode_tdc(
            words,
            board=self.model,
            resolution=self.resolution,
            mode=self.mode,
            pair_leading=self.pair_leading,
            pair_width=self.pair_width,
        )

    def read_events(self, *, blt: bool = True, max_bytes: int = 65536) -> list[TDCEvent]:
        words = self.read_raw_blt(max_bytes) if blt else self.read_raw_d32()
        return self.decode(words)


class V1190Driver(V1x90Driver):
    board_id = V1190_BOARD_ID


class V1290Driver(V1x90Driver):
    board_id = V1290_BOARD_ID
