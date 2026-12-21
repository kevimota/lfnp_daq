"""Digitizer definitions for the DSL: one class per board family."""

import math
from typing import List, Optional, Union

from .base import DSLBase

DT5742_BOARD_MODEL = 18
DT5743_BOARD_MODEL = 27


def _validate_link(link: int) -> int:
    if isinstance(link, bool) or not isinstance(link, int):
        raise ValueError("Digitizer link must be an integer")
    if not 0 <= link <= 19:
        raise ValueError(f"Digitizer link must be in range [0, 19], got {link}")
    return link


def _validate_dc_offset(value) -> Union[int, List[int]]:
    """Single DAC code applied to all channels, or one code per channel."""
    if isinstance(value, (list, tuple)):
        codes = []
        for code in value:
            if isinstance(code, bool) or not isinstance(code, int):
                raise ValueError("dc_offset entries must be integers (DAC codes)")
            if not 0 <= code <= 0xFFFF:
                raise ValueError(f"dc_offset code {code} out of range [0, 65535]")
            codes.append(int(code))
        return codes
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("dc_offset must be an int DAC code or a list of int DAC codes")
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"dc_offset code {value} out of range [0, 65535]")
    return int(value)


def _validate_mv_list_or_scalar(label: str, value) -> Union[float, List[float]]:
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            if isinstance(item, bool) or not math.isfinite(float(item)):
                raise ValueError(f"{label} entries must be finite numbers")
            out.append(float(item))
        return out
    if isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError(f"{label} must be a finite number or list of finite numbers")
    return float(value)


class _DigitizerBase(DSLBase):
    BOARD_MODEL: int = 0
    DEFAULT_SAMPLING_GHZ: Optional[float] = None

    def __init__(
        self,
        name: str,
        link: int,
        sampling_frequency_ghz: Optional[float] = None,
        record_length: Optional[int] = None,
        post_trigger_size: int = 0,
        dc_offset: Union[int, List[int]] = 0,
        channels: Optional[List[int]] = None,
    ):
        self.name = name
        self.link = _validate_link(link)
        if sampling_frequency_ghz is not None:
            if (
                isinstance(sampling_frequency_ghz, bool)
                or not math.isfinite(float(sampling_frequency_ghz))
                or float(sampling_frequency_ghz) <= 0
            ):
                raise ValueError("sampling_frequency_ghz must be a positive finite number (GHz)")
            sampling_frequency_ghz = float(sampling_frequency_ghz)
        self.sampling_frequency_ghz = (
            sampling_frequency_ghz
            if sampling_frequency_ghz is not None
            else self.DEFAULT_SAMPLING_GHZ
        )
        if record_length is not None:
            if isinstance(record_length, bool) or int(record_length) <= 0:
                raise ValueError("record_length must be a positive integer")
            record_length = int(record_length)
        self.record_length = record_length
        if isinstance(post_trigger_size, bool) or not 0 <= int(post_trigger_size) <= 100:
            raise ValueError("post_trigger_size must be an integer in [0, 100]")
        self.post_trigger_size = int(post_trigger_size)
        self.dc_offset = _validate_dc_offset(dc_offset)
        self.channels = list(channels or [])

    def _base_dict(self) -> dict:
        return {
            "type": type(self).__name__,
            "name": self.name,
            "link": self.link,
            "sampling_frequency_ghz": self.sampling_frequency_ghz,
            "record_length": self.record_length,
            "post_trigger_size": self.post_trigger_size,
            "dc_offset": self.dc_offset,
            "channels": self.channels,
        }

    @staticmethod
    def _base_kwargs(data: dict) -> dict:
        return {
            "name": data["name"],
            "link": data["link"],
            "sampling_frequency_ghz": data.get("sampling_frequency_ghz"),
            "record_length": data.get("record_length"),
            "post_trigger_size": data.get("post_trigger_size", 0),
            "dc_offset": data.get("dc_offset", 0),
            "channels": data.get("channels"),
        }


class DigitizerDT5742(_DigitizerBase):
    """CAEN DT5742 digitizer (board_model 18, 16 channels, TR0 fast trigger)."""

    BOARD_MODEL = DT5742_BOARD_MODEL
    DEFAULT_SAMPLING_GHZ = 5.0

    def __init__(
        self,
        name: str,
        link: int,
        fast_trigger: bool = False,
        fast_trigger_edge: str = "rising",
        fast_trigger_threshold_mv: Union[float, List[float]] = 0.0,
        fast_trigger_offset_mv: Union[float, List[float]] = 0.0,
        fast_trigger_digitizing: bool = False,
        **kwargs,
    ):
        super().__init__(name, link, **kwargs)
        if fast_trigger_edge not in ("rising", "falling"):
            raise ValueError(
                f"fast_trigger_edge must be 'rising' or 'falling', got {fast_trigger_edge!r}"
            )
        self.fast_trigger = bool(fast_trigger)
        self.fast_trigger_edge = fast_trigger_edge
        self.fast_trigger_threshold_mv = _validate_mv_list_or_scalar(
            "fast_trigger_threshold_mv", fast_trigger_threshold_mv
        )
        self.fast_trigger_offset_mv = _validate_mv_list_or_scalar(
            "fast_trigger_offset_mv", fast_trigger_offset_mv
        )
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
            **cls._base_kwargs(data),
            fast_trigger=data.get("fast_trigger", False),
            fast_trigger_edge=data.get("fast_trigger_edge", "rising"),
            fast_trigger_threshold_mv=data.get("fast_trigger_threshold_mv", 0.0),
            fast_trigger_offset_mv=data.get("fast_trigger_offset_mv", 0.0),
            fast_trigger_digitizing=data.get("fast_trigger_digitizing", False),
        )


class DigitizerDT5743(_DigitizerBase):
    """CAEN DT5743 digitizer (board_model 27, 8 channels, no fast trigger)."""

    BOARD_MODEL = DT5743_BOARD_MODEL
    DEFAULT_SAMPLING_GHZ = 3.2

    def to_dict(self) -> dict:
        return self._base_dict()

    @classmethod
    def from_dict(cls, data: dict) -> "DigitizerDT5743":
        return cls(**cls._base_kwargs(data))
