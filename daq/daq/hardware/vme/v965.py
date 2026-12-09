"""V965 / V965A dual-range multievent QDC driver.

Variant (16 vs 8 channels) is detected from the configuration ROM and
Status Register 2 before any configuration is written; the detected variant
selects the threshold register stride and the data-word channel bit width.
"""

import logging
from dataclasses import dataclass
from typing import Sequence

from .v1718 import V1718Bridge

_LOG = logging.getLogger("daq.vme")

#: Board variant -> number of physical channels.
V965_CHANNELS = {"V965": 16, "V965A": 8}
#: Board ID read from the configuration ROM (board1<<8 | board0).
V965_BOARD_ID = 0x03C5
# Status register 2 (0x1022) bits [7:4]: CSEL1,CSEL0,DSEL1,DSEL0.
V965_CSEL = {"V965": 0x2, "V965A": 0xE}


@dataclass(frozen=True)
class V965Hit:
    channel: int
    high_range: bool
    adc: int
    under_threshold: bool = False
    overflow: bool = False


@dataclass(frozen=True)
class V965Event:
    geo: int
    crate: int
    counter: int | None
    hits: tuple[V965Hit, ...]


def decode_v965(words: Sequence[int], n_channels: int) -> list[V965Event]:
    """Decode V965/V965A 32-bit output words into events.

    Skips not-valid (empty-buffer) words. ``n_channels`` selects the channel
    bit width (4 for V965, 3 for V965A) and comes from hardware probing.
    """
    events: list[V965Event] = []
    geo = crate = 0
    hits: list[V965Hit] = []
    channel_bits = 0xF if n_channels == 16 else 0x7
    for raw in words:
        w = int(raw) & 0xFFFFFFFF
        kind = (w >> 24) & 0x7
        if kind == 2:  # header
            geo = (w >> 27) & 0x1F
            crate = (w >> 16) & 0xFF
            hits = []
        elif kind == 0:  # datum
            hits.append(
                V965Hit(
                    channel=(w >> 17) & channel_bits,
                    high_range=not bool((w >> 16) & 1),
                    adc=w & 0xFFF,
                    under_threshold=bool((w >> 13) & 1),
                    overflow=bool((w >> 12) & 1),
                )
            )
        elif kind == 4:  # end of block
            events.append(V965Event(geo, crate, w & 0xFFFFFF, tuple(hits)))
            hits = []
        # kind 6 = not valid datum; anything else is reserved.
    return events


def v965_threshold_offset(channel: int, high_range: bool, model: str) -> int:
    """VME offset of a V965/V965A threshold register."""
    if model == "V965":
        return 0x1080 + channel * 4 + (0 if high_range else 2)
    if model == "V965A":
        return 0x1080 + channel * 8 + (0 if high_range else 4)
    raise ValueError(f"unknown V965 variant {model!r}")


def validate_v965_config(cfg: dict, model: str) -> list[str]:
    """Collect config errors for a V965/V965A before writing registers."""
    errors: list[str] = []
    n_ch = V965_CHANNELS.get(model)
    if n_ch is None:
        return [f"unknown V965 variant {model!r}"]
    ped = cfg.get("iped")
    if ped is not None and not 0 <= int(ped) <= 255:
        errors.append("iped must be 0..255")
    if ped is not None and int(ped) < 60:
        errors.append("iped < 60 leaves I1 < I0 and breaks charge integration")
    for key in ("fast_clear_us", "window_us"):
        if cfg.get(key) is not None:
            value = float(cfg[key])
            if not 7.0 <= value <= 38.5:
                errors.append(f"{key} must be 7..38.5 us, got {value}")
    if cfg.get("threshold_step") not in (None, 2, 16):
        errors.append("threshold_step must be 2 or 16")
    for entry in cfg.get("channels", []):
        ch = int(entry.get("channel", -1))
        if not 0 <= ch < n_ch:
            errors.append(f"channel {ch} out of range for {model} (0..{n_ch - 1})")
            continue
        for key, high in (("threshold_high", True), ("threshold_low", False)):
            if entry.get(key) is None:
                continue
            value = int(entry[key])
            if not 0 <= value <= 255 or value & 0xFF != value:
                errors.append(f"ch{ch} {key} must be 0..255, got {value}")
            addr = v965_threshold_offset(ch, high, model)
            if not 0x1080 <= addr <= 0x10BE:
                errors.append(f"ch{ch} {key} maps outside the threshold memory")
    return errors

# Register offsets (base address + offset, D16 unless noted).
_FIRMWARE = 0x1000
_GEO = 0x1002
_BIT_SET_1 = 0x1006
_BIT_CLEAR_1 = 0x1008
_INT_LEVEL = 0x100A
_INT_VECTOR = 0x100C
_STATUS_1 = 0x100E
_CTRL_1 = 0x1010
_SINGLE_SHOT_RESET = 0x1016
_EVENT_TRIGGER = 0x1020
_STATUS_2 = 0x1022
_EVENT_COUNTER_L = 0x1024
_EVENT_COUNTER_H = 0x1026
_FCLR_WINDOW = 0x102E
_BIT_SET_2 = 0x1032
_BIT_CLEAR_2 = 0x1034
_CRATE_SELECT = 0x103C
_TEST_EVENT_WRITE = 0x103E
_EVENT_COUNTER_RESET = 0x1040
_IPED = 0x1060
_SW_COMM = 0x1068
_SLIDE_CONSTANT = 0x106A

# Bit Set 2 / Bit Clear 2
_MODE_OFFLINE = 1
_MODE_CLEAR_DATA = 2
_MODE_OVER_RANGE = 3
_MODE_LOW_THRESHOLD = 4
_MODE_TEST_ACQ = 6
_MODE_SLIDE = 7
_MODE_STEP_TH = 8
_MODE_AUTO_INCR = 11
_MODE_EMPTY_ENABLE = 12
_MODE_SLIDE_SUB = 13
_MODE_ALL_TRG = 14

# Status Register 1
_DREADY = 0
_GLOBAL_DREADY = 1
_BUSY = 2
_GLOBAL_BUSY = 3
_PURGED = 4
_EVRDY = 5

# Control Register 1
_CTRL_BLKEND = 0
_CTRL_PROG_RESET = 4
_CTRL_BERR_ENABLE = 5
_CTRL_ALIGN64 = 6

_ROM_OUI = (0x8026, 0x802A, 0x802E)
_ROM_VERSION = 0x8032
_ROM_BOARD_ID = (0x8036, 0x803A, 0x803E)
_ROM_REVISION = (0x804E, 0x8052)
_ROM_SERIAL = (0x8F02, 0x8F06)


def _rom_word(bridge: V1718Bridge, base: int, addr: int) -> int:
    return bridge.read16(base + addr)


class V965Driver:
    """Configure, read and decode one V965/V965A on a V1718 bridge."""

    def __init__(self, bridge: V1718Bridge, base_address: int, model: str | None = None):
        self.bridge = bridge
        self.base = int(base_address)
        self.model = model
        self.n_channels = V965_CHANNELS[model] if model else None

    def _addr(self, offset: int) -> int:
        return self.base + offset

    # ── identification ──────────────────────────────────────────

    def read_rom(self) -> dict:
        oui = [_rom_word(self.bridge, self.base, a) for a in _ROM_OUI]
        bid = [_rom_word(self.bridge, self.base, a) for a in _ROM_BOARD_ID]
        rev = [_rom_word(self.bridge, self.base, a) for a in _ROM_REVISION]
        serial = [_rom_word(self.bridge, self.base, a) for a in _ROM_SERIAL]
        return {
            "oui": (oui[0] << 16) | (oui[1] << 8) | oui[2],
            "version": _rom_word(self.bridge, self.base, _ROM_VERSION),
            "board_id": (bid[0] << 16) | (bid[1] << 8) | bid[2],
            "revision": (rev[0] << 8) | rev[1],
            "serial_number": (serial[0] << 8) | serial[1],
            "firmware_revision": self.bridge.read16(self._addr(_FIRMWARE)),
        }

    def identify(self) -> dict:
        """Probe the board, set ``model``/``n_channels`` and return its info.

        Raises ValueError on a wrong board ID or an unexpected CSEL/DSEL
        variant. An explicit model passed to the constructor bypasses the CSEL
        check (e.g. when a ROM is unreadable) but not the board ID check.
        """
        rom = self.read_rom()
        if rom["board_id"] != V965_BOARD_ID:
            raise ValueError(
                f"V965 at 0x{self.base:08X}: board ID 0x{rom['board_id']:06X} "
                f"!= 0x{V965_BOARD_ID:06X} (wrong base address or module type)"
            )
        csel = (self.bridge.read16(self._addr(_STATUS_2)) >> 4) & 0xF
        detected = next((m for m, v in V965_CSEL.items() if v == csel), None)
        if detected is None:
            raise ValueError(
                f"V965 at 0x{self.base:08X}: unknown CSEL/DSEL 0x{csel:X} "
                "in Status Register 2"
            )
        if self.model is not None and self.model != detected:
            raise ValueError(
                f"V965 at 0x{self.base:08X}: config says {self.model} "
                f"({V965_CHANNELS[self.model]} ch) but hardware is {detected} "
                f"({V965_CHANNELS[detected]} ch)"
            )
        self.model = detected
        self.n_channels = V965_CHANNELS[detected]
        _LOG.info(
            "V965 at 0x%08X: %s (%s ch), serial=%s firmware=0x%04X",
            self.base, self.model, self.n_channels, rom["serial_number"],
            rom["firmware_revision"],
        )
        return {**rom, "model": self.model, "n_channels": self.n_channels}

    def require_model(self) -> None:
        if self.model is None:
            self.identify()

    # ── basic cycles ────────────────────────────────────────────

    def software_reset(self) -> None:
        self.bridge.write16(self._addr(_SINGLE_SHOT_RESET), 0)

    def clear_data(self) -> None:
        self.bridge.write16(self._addr(_BIT_SET_2), 1 << _MODE_CLEAR_DATA)
        # CLEAR DATA holds the data reset until released via Bit Clear 2.
        self.bridge.write16(self._addr(_BIT_CLEAR_2), 1 << _MODE_CLEAR_DATA)
        self.bridge.write16(self._addr(_EVENT_COUNTER_RESET), 0)

    def trigger(self) -> None:
        """Software conversion (SW COMM)."""
        self.bridge.write16(self._addr(_SW_COMM), 0)

    def read_status(self) -> dict[str, bool]:
        s1 = self.bridge.read16(self._addr(_STATUS_1))
        s2 = self.bridge.read16(self._addr(_STATUS_2))
        return {
            "data_ready": bool((s1 >> _DREADY) & 1),
            "global_data_ready": bool((s1 >> _GLOBAL_DREADY) & 1),
            "busy": bool((s1 >> _BUSY) & 1),
            "global_busy": bool((s1 >> _GLOBAL_BUSY) & 1),
            "purged": bool((s1 >> _PURGED) & 1),
            "evrdy": bool((s1 >> _EVRDY) & 1),
            "buffer_empty": bool(s2 & 0x100),
            "buffer_full": bool(s2 & 0x200),
        }

    def data_ready(self) -> bool:
        return bool(self.bridge.read16(self._addr(_STATUS_1)) & (1 << _DREADY))

    def event_counter(self) -> int:
        lo = self.bridge.read16(self._addr(_EVENT_COUNTER_L))
        hi = self.bridge.read16(self._addr(_EVENT_COUNTER_H))
        return (hi << 16) | lo

    def set_geo(self, geo: int) -> None:
        self.bridge.write16(self._addr(_GEO), geo & 0x1F)

    def set_test_mode(self, enabled: bool) -> None:
        """Enable/disable acquisition test mode (Bit 6 of Bit Set 2)."""
        self._set_mode(_MODE_TEST_ACQ, bool(enabled))

    def load_test_event(self, words: Sequence[int]) -> None:
        """Load one 32-word test event per manual §5.7.2, leaving test mode on."""
        if len(words) != 32:
            raise ValueError("V965 test event needs exactly 32 words")
        self._set_mode(_MODE_TEST_ACQ, True)   # reset write pointer
        self._set_mode(_MODE_TEST_ACQ, False)  # reset read pointer, release write
        for w in words:
            self.bridge.write16(self._addr(_TEST_EVENT_WRITE), int(w) & 0xFFFF)
        self._set_mode(_MODE_TEST_ACQ, True)   # reset write pointer, release read

    # ── configuration ───────────────────────────────────────────

    def _set_mode(self, bit: int, enabled: bool) -> None:
        reg = _BIT_SET_2 if enabled else _BIT_CLEAR_2
        self.bridge.write16(self._addr(reg), 1 << bit)

    def set_iped(self, value: int) -> None:
        self.bridge.write16(self._addr(_IPED), int(value) & 0xFF)

    def get_iped(self) -> int:
        return self.bridge.read16(self._addr(_IPED)) & 0xFF

    def set_threshold(self, channel: int, value: int, *, high_range: bool = True, kill: bool = False) -> None:
        self.require_model()
        if not 0 <= channel < self.n_channels:
            raise ValueError(f"channel {channel} out of range (0..{self.n_channels - 1})")
        if not 0 <= int(value) <= 0xFF:
            raise ValueError("threshold must be 0..255")
        offset = v965_threshold_offset(channel, high_range, self.model)
        # Threshold register: kill bit 8, 8-bit threshold in bits [7:0].
        self.bridge.write16(self._addr(offset), (int(value) & 0xFF) | (0x100 if kill else 0))

    def set_fast_clear_window(self, us: float) -> None:
        """Set FCLR window in microseconds (7..38.5 us, 1/32 us steps)."""
        if not 7.0 <= float(us) <= 38.5:
            raise ValueError("fast clear window must be 7..38.5 us")
        n = round((float(us) - 7.0) * 32)
        self.bridge.write16(self._addr(_FCLR_WINDOW), n & 0x3FF)

    def set_crate_number(self, number: int) -> None:
        self.bridge.write16(self._addr(_CRATE_SELECT), int(number) & 0xFF)

    def set_block_transfer(self, *, blkend: bool = False, berr_enable: bool = False, align64: bool = False) -> None:
        mask = 0
        if blkend:
            mask |= 1 << _CTRL_BLKEND
        if berr_enable:
            mask |= 1 << _CTRL_BERR_ENABLE
        if align64:
            mask |= 1 << _CTRL_ALIGN64
        self.bridge.write16(self._addr(_CTRL_1), mask)

    def set_interrupt(self, level: int, vector: int) -> None:
        self.bridge.write16(self._addr(_INT_LEVEL), int(level) & 0x7)
        self.bridge.write16(self._addr(_INT_VECTOR), int(vector) & 0xFF)

    def set_event_trigger(self, n: int) -> None:
        self.bridge.write16(self._addr(_EVENT_TRIGGER), int(n) & 0xFFFF)

    def configure(self, cfg: dict) -> None:
        """Validate then apply a Python config dict to the board."""
        self.require_model()
        errors = validate_v965_config(cfg, self.model)
        if errors:
            raise ValueError(f"V965 at 0x{self.base:08X}: " + "; ".join(errors))

        self.software_reset()
        self.clear_data()
        if cfg.get("iped") is not None:
            self.set_iped(cfg["iped"])
        if cfg.get("geo") is not None:
            self.set_geo(cfg["geo"])
        if cfg.get("crate_number") is not None:
            self.set_crate_number(cfg["crate_number"])
        if cfg.get("fast_clear_us") is not None:
            self.set_fast_clear_window(cfg["fast_clear_us"])
        if cfg.get("event_trigger") is not None:
            self.set_event_trigger(cfg["event_trigger"])
        if cfg.get("interrupt_level") is not None:
            self.set_interrupt(cfg.get("interrupt_level", 0), cfg.get("interrupt_vector", 0))

        for entry in cfg.get("channels", []):
            ch = int(entry["channel"])
            if entry.get("threshold_high") is not None:
                self.set_threshold(ch, entry["threshold_high"], high_range=True,
                                   kill=bool(entry.get("kill", False)))
            if entry.get("threshold_low") is not None:
                self.set_threshold(ch, entry["threshold_low"], high_range=False,
                                   kill=bool(entry.get("kill", False)))

        # Bit Set 2 semantics: 1 disables the check. Defaults are CAEN's.
        self._set_mode(_MODE_LOW_THRESHOLD, not cfg.get("zero_suppression", True))
        self._set_mode(_MODE_OVER_RANGE, not cfg.get("overflow_suppression", True))
        self._set_mode(_MODE_STEP_TH, cfg.get("threshold_step", 16) == 2)
        self._set_mode(_MODE_SLIDE, cfg.get("sliding_scale", True))
        self._set_mode(_MODE_SLIDE_SUB, cfg.get("slide_sub", False))
        self._set_mode(_MODE_EMPTY_ENABLE, cfg.get("empty_enable", False))
        self._set_mode(_MODE_AUTO_INCR, cfg.get("auto_incr", True))
        self._set_mode(_MODE_ALL_TRG, cfg.get("all_triggers", True))
        self._set_mode(_MODE_OFFLINE, cfg.get("offline", False))
        self._set_mode(_MODE_TEST_ACQ, bool(cfg.get("test_acq", False)))
        if cfg.get("slide_constant") is not None:
            self.bridge.write16(self._addr(_SLIDE_CONSTANT), int(cfg["slide_constant"]) & 0xFFF)

        bt = cfg.get("block_transfer") or {}
        self.set_block_transfer(
            blkend=bt.get("blkend", False),
            berr_enable=bt.get("berr_enable", False),
            align64=bt.get("align64", False),
        )

    # ── readout ─────────────────────────────────────────────────

    def read_raw_d32(self, n_words: int = 1088) -> list[int]:
        """D32 readout; stops at the first not-valid (empty buffer) word."""
        words = []
        for _ in range(n_words):
            w = self.bridge.read32(self.base)
            if (w >> 24) & 0x7 == 6:
                break
            words.append(w)
        return words

    def read_raw_blt(self, max_words: int = 1088, *, mblt: bool = False) -> list[int]:
        return self.bridge.blt_read(self.base, max_words, mblt=mblt)

    def decode(self, words: Sequence[int]) -> list[V965Event]:
        self.require_model()
        return decode_v965(words, self.n_channels)

    def read_events(self, *, blt: bool = True, max_words: int = 1088) -> list[V965Event]:
        words = self.read_raw_blt(max_words) if blt else self.read_raw_d32(max_words)
        return self.decode(words)
