"""Digitizer definitions for the DSL: one class per board family."""

import math
from typing import List, Optional

from .base import DSLBase

DT5742_BOARD_MODEL = 18
DT5743_BOARD_MODEL = 27


def _validate_link(link: int) -> int:
    if isinstance(link, bool) or not isinstance(link, int):
        raise ValueError("Digitizer link must be an integer")
    if not 0 <= link <= 19:
        raise ValueError(f"Digitizer link must be in range [0, 19], got {link}")
    return link


class _DigitizerBase(DSLBase):
    BOARD_MODEL: int = 0

    def __init__(self, name: str, link: int, channels: Optional[List[int]] = None):
        self.name = name
        self.link = _validate_link(link)
        self.channels = list(channels or [])

    def _base_dict(self) -> dict:
        return {
            "type": type(self).__name__,
            "name": self.name,
            "link": self.link,
            "channels": self.channels,
        }


class DigitizerDT5742(_DigitizerBase):
    """CAEN DT5742 digitizer (board_model 18, 16 channels, TR0 fast trigger)."""

    BOARD_MODEL = DT5742_BOARD_MODEL

    def __init__(
        self,
        name: str,
        link: int,
        fast_trigger: bool = False,
        fast_trigger_edge: str = "rising",
        fast_trigger_threshold_mv: float = 0.0,
        fast_trigger_offset_mv: float = 0.0,
        fast_trigger_digitizing: bool = False,
        channels: Optional[List[int]] = None,
    ):
        super().__init__(name, link, channels)
        if fast_trigger_edge not in ("rising", "falling"):
            raise ValueError(
                f"fast_trigger_edge must be 'rising' or 'falling', got {fast_trigger_edge!r}"
            )
        for label, value in (
            ("fast_trigger_threshold_mv", fast_trigger_threshold_mv),
            ("fast_trigger_offset_mv", fast_trigger_offset_mv),
        ):
            if isinstance(value, bool) or not math.isfinite(float(value)):
                raise ValueError(f"{label} must be a finite number")
        self.fast_trigger = bool(fast_trigger)
        self.fast_trigger_edge = fast_trigger_edge
        self.fast_trigger_threshold_mv = float(fast_trigger_threshold_mv)
        self.fast_trigger_offset_mv = float(fast_trigger_offset_mv)
        self.fast_trigger_digitizing = bool(fast_trigger_digitizing)

    def to_dict(self) -> dict:
        return {
            **self._base_dict(),
            "fast_trigger": self.fast_trigger,
            "fast_trigger_edge": self.fast_trigger_edge,
            "fast_trigger_threshold_mv": self.fast_trigger_threshold_mv,
            "fast_trigger_offset_mv": self.fast_trigger_offset_mv,
            "fast_trigger_digitizing": self.fast_trigger_digitizing,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "DigitizerDT5742":
        return cls(
            name=data["name"],
            link=data["link"],
            fast_trigger=data.get("fast_trigger", False),
            fast_trigger_edge=data.get("fast_trigger_edge", "rising"),
            fast_trigger_threshold_mv=data.get("fast_trigger_threshold_mv", 0.0),
            fast_trigger_offset_mv=data.get("fast_trigger_offset_mv", 0.0),
            fast_trigger_digitizing=data.get("fast_trigger_digitizing", False),
            channels=data.get("channels"),
        )


class DigitizerDT5743(_DigitizerBase):
    """CAEN DT5743 digitizer (board_model 27, 8 channels, no fast trigger)."""

    BOARD_MODEL = DT5743_BOARD_MODEL

    def to_dict(self) -> dict:
        return self._base_dict()

    @classmethod
    def from_dict(cls, data: dict) -> "DigitizerDT5743":
        return cls(name=data["name"], link=data["link"], channels=data.get("channels"))
