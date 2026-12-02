"""Pure decoders and variant metadata for the CAEN VME modules.

No hardware access here: only word parsing and config checks.
"""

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
    """Resolution in ps expressed as 12-bit clock cycle word (25ns base)"""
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