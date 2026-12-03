"""Pure decoders and variant metadata for the CAEN VME modules.

No hardware access here: only word parsing and config checks.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Sequence

#: Board variant -> number of physical channels.
V965_CHANNELS = {"V965": 16, "V965A": 8}
V1X90_CHANNELS = {"V1190A": 128, "V1190B": 64, "V1290A": 32, "V1290N": 16}
V1X90_TDCS = {"V1190A": 4, "V1190B": 2, "V1290A": 4, "V1290N": 2}
V1X90_RESOLUTIONS = {
    "V1190A": (100, 200, 800),
    "V1190B": (100, 200, 800),
    "V1290A": (25, 100, 200, 800),
    "V1290N": (25, 100, 200, 800),
}
V1X90_EDGE_MODES = {"pair": 0, "trailing": 1, "leading": 2, "both": 3}


class Resolution(Enum):
    """TDC resolution in ps (12-bit clock cycle word, 25 ns base)."""

    T100 = 100
    T200 = 200
    T800 = 800
    T25 = 25


class EdgeMode(Enum):
    """TDC edge detection mode; values are the opcode operands."""

    PAIR = 0
    TRAILING = 1
    LEADING = 2
    BOTH = 3


#: Board ID values read from the configuration ROM (board1<<8 | board0).
V965_BOARD_ID = 0x03C5
V1190_BOARD_ID = 0x04A6
V1290_BOARD_ID = 0x050A
# Status register 2 (0x1022) bits [7:4]: CSEL1,CSEL0,DSEL1,DSEL0.
V965_CSEL = {"V965": 0x2, "V965A": 0xE}
# ROM "vers" register (0x4030) values.
V1X90_VERS = {
    "V1190A": 0x00,
    "V1190B": 0x01,
    "V1290A": 0x00,
    "V1290N": 0x02,
}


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


@dataclass(frozen=True)
class TDCHit:
    channel: int
    measurement: int
    trailing: bool = False
    #: Pulse width in pair mode (measurement then holds the leading time).
    width: int | None = None
    tdc: int | None = None
    event_id: int | None = None
    bunch_id: int | None = None


@dataclass(frozen=True)
class TDCError:
    tdc: int
    flags: int
    event_id: int | None = None


@dataclass(frozen=True)
class TDCEvent:
    geo: int | None
    counter: int | None
    hits: tuple[TDCHit, ...]
    errors: tuple[TDCError, ...] = ()
    #: 32-bit @ 25 ns, reconstructed from the ETTT word + Global Trailer.
    trigger_time_tag: int | None = None
    status: int = 0
    word_count: int | None = None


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


def decode_tdc(
    words: Sequence[int],
    *,
    board: str,
    resolution_ps: int,
    mode: str = "trigger_matching",
    pair_mode: bool = False,
) -> list[TDCEvent]:
    """Decode V1190/V1290 32-bit output words.

    In trigger matching mode events are delimited by Global Header/Trailer.
    In continuous storage mode hits are returned as a single unframed event
    (``geo`` and ``counter`` are None). ``pair_mode`` selects the width +
    leading-time layout of the measurement word.
    """
    is_v1290 = board.startswith("V1290")
    channel_shift = 21 if is_v1290 else 19
    channel_mask = 0x1F if is_v1290 else 0x7F
    if is_v1290:
        meas_mask = 0x1FFFFF if resolution_ps == 25 else (0x1FFFF if resolution_ps == 800 else 0x7FFFF)
    else:
        meas_mask = 0x7FFFF

    events: list[TDCEvent] = []
    hits: list[TDCHit] = []
    errors: list[TDCError] = []
    geo = counter = None
    ettt_word: int | None = None
    trailer_lsb = 0
    status = word_count = 0
    pending_tdc: int | None = None
    pending_event_id: int | None = None
    pending_bunch_id: int | None = None

    def finish():
        tag = None
        if ettt_word is not None:
            tag = (ettt_word & 0x07FFFFFF) * 32 + (trailer_lsb & 0x1F)
        events.append(
            TDCEvent(
                geo=geo,
                counter=counter,
                hits=tuple(hits),
                errors=tuple(errors),
                trigger_time_tag=tag,
                status=status,
                word_count=word_count,
            )
        )

    for raw in words:
        w = int(raw) & 0xFFFFFFFF
        top = (w >> 27) & 0x1F
        if top == 0b01000:  # global header
            geo = w & 0x1F
            counter = (w >> 5) & 0x7FFFF
            hits, errors, ettt_word = [], [], None
            status = word_count = 0
            pending_tdc = pending_event_id = pending_bunch_id = None
        elif top == 0b10001:  # extended trigger time tag
            ettt_word = w
        elif top == 0b10000:  # global trailer
            status = (w >> 24) & 0x7
            trailer_lsb = w & 0x1F
            word_count = (w >> 5) & 0xFFFF
            if mode == "trigger_matching":
                finish()
        elif top == 0b11000:  # filler
            continue
        elif top & 0x18 == 0:  # TDC data: bits [29:27] give the sub-type
            subtype = top & 0x7
            if subtype == 0:  # measurement
                trailing = bool((w >> 26) & 1)
                channel = (w >> channel_shift) & channel_mask
                if pair_mode:
                    # width [18:12], leading time [11:0]
                    hits.append(
                        TDCHit(channel, w & 0xFFF, trailing, (w >> 12) & 0x7F,
                               pending_tdc, pending_event_id, pending_bunch_id)
                    )
                else:
                    hits.append(
                        TDCHit(channel, w & meas_mask, trailing, None,
                               pending_tdc, pending_event_id, pending_bunch_id)
                    )
            elif subtype == 1:  # TDC header: applies to the following hits
                pending_tdc = (w >> 24) & 0x3
                pending_event_id = (w >> 12) & 0xFFF
                pending_bunch_id = w & 0xFFF
            elif subtype == 3:  # TDC trailer
                pass
            elif subtype == 4:  # TDC error
                errors.append(TDCError((w >> 24) & 0x3, w & 0x7FFF))
    if mode == "continuous" and hits:
        finish()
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


def validate_tdc_config(cfg: dict, model: str) -> list[str]:
    """Collect config errors for a V1190/V1290 before writing registers."""
    errors: list[str] = []
    n_ch = V1X90_CHANNELS.get(model)
    if n_ch is None:
        return [f"unknown TDC variant {model!r}"]
    res = cfg.get("resolution_ps", 100)
    if isinstance(res, Resolution):
        res = res.value
    if res not in V1X90_RESOLUTIONS[model]:
        errors.append(
            f"resolution_ps {res} not supported for {model}: "
            f"{list(V1X90_RESOLUTIONS[model])}"
        )
    edge = cfg.get("edge_mode", "both")
    if isinstance(edge, EdgeMode):
        edge = edge.name.lower()
    if edge not in V1X90_EDGE_MODES:
        errors.append(f"edge_mode must be one of {sorted(V1X90_EDGE_MODES)}")
    elif edge == "pair" and model.startswith("V1290") and res == 25:
        errors.append("pair mode is not available at 25 ps resolution on V1290")
    if cfg.get("trigger_matching", True):
        width = cfg.get("window_width_ns", 500)
        offset = cfg.get("window_offset_ns", -1000)
        if not 0 < width <= 51200 or not -51200 <= offset <= 51200:
            errors.append("window width/offset out of the 12-bit 25 ns range")
        elif not (width + offset <= 1000 or (offset < 0 and width < -offset)):
            errors.append(
                "window must satisfy width+offset <= 1000 ns or "
                "width < |offset| (negative offset)"
            )
    for key in ("channel_enable_mask",):
        if cfg.get(key) is not None and int(cfg[key]) & ~((1 << n_ch) - 1):
            errors.append(f"{key} has bits beyond channel {n_ch - 1}")
    for ch in cfg.get("enabled_channels", []):
        if not 0 <= int(ch) < n_ch:
            errors.append(f"channel {ch} out of range for {model} (0..{n_ch - 1})")
    return errors
