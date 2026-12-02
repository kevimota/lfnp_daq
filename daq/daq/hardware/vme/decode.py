from dataclasses import dataclass
from enum import Enum
from typing import Sequence

# Board variant -> number of physical channels.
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
    'Resolution in ps expressed as 12-bit clock cycle word (25ns base)'
    T100 = 100
    T200 = 200
    T800 = 800
    T25 = 25

class EdgeMode(Enum):
    PAIR = 0
    TRAILING = 1
    LEADING = 2
    BOTH = 3

# Board ID values read from the configuration ROM (board1<<8 | board0).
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

def validate_tdc_config(cfg: dict, model: str) -> list[str]:
    'Collect config errors for a V1190/V1290 before writing registers.'
    errors: list[str] = []
    n_ch = V1X90_CHANNELS.get(model)
    if n_ch is None:
        return [f"unknown TDC variant {model!r}"]
    res = cfg.get("resolution_ps", 100)
    if res not in V1X90_RESOLUTIONS[model]:
        errors.append(
            f"resolution_ps {res} not supported for {model}: "
            f"{list(V1X90_RESOLUTIONS[model])}"
        )
    edge = cfg.get("edge_mode", "both")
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
