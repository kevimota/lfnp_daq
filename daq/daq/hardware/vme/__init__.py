"""Drivers for CAEN VME modules behind a V1718 USB-VME bridge."""

from .v965 import (
    V965Event,
    V965Hit,
    decode_v965,
    validate_v965_config,
)
from .v1x90 import (
    EdgeMode,
    PairLeadingResolution,
    PairWidthResolution,
    Resolution,
    TDCEvent,
    TDCHit,
    decode_tdc,
    validate_tdc_config,
)

from .v1718 import V1718Bridge
from .v965 import V965Driver
from .v1x90 import V1190Driver, V1290Driver

__all__ = [
    "V1718Bridge",
    "V965Driver",
    "V1190Driver",
    "V1290Driver",
    "Resolution",
    "EdgeMode",
    "PairLeadingResolution",
    "PairWidthResolution",
    "V965Event",
    "V965Hit",
    "TDCEvent",
    "TDCHit",
    "decode_v965",
    "decode_tdc",
    "validate_v965_config",
    "validate_tdc_config",
]
