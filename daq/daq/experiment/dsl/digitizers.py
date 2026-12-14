"""Digitizer definitions for the DSL."""

from typing import Any, Dict, List, Optional
from .base import DSLBase


class Digitizer(DSLBase):
    """CAEN digitizer (DT5742/DT5743).

    Represents a CAEN digitizer board. Currently supports DT5742 (16 channels)
    and DT5743 (8 channels).
    """

    def __init__(
        self,
        name: str,
        digitizer_id: int,
        trigger_mode: str = "random",
        trigger_frequency_hz: float = 1000.0,
        sampling_frequency_hz: float = 1e9,
        n_triggers: int = 1000,
        record_length: int = 1024,
        post_trigger: int = 50,
        dc_offset: Optional[int] = None,
        channels: Optional[List[int]] = None,
    ):
        """Initialize digitizer.

        Args:
            name: Digitizer name/identifier.
            digitizer_id: Database ID of the digitizer.
            trigger_mode: Trigger mode ("random", "external", etc.).
            trigger_frequency_hz: Trigger frequency in Hz.
            sampling_frequency_hz: Sampling frequency in Hz.
            n_triggers: Number of triggers to collect.
            record_length: Record length in samples.
            post_trigger: Post-trigger size (%).
            dc_offset: DC offset (DAC value).
            channels: List of enabled channel indices.
        """
        self.name = name
        self.digitizer_id = digitizer_id
        self.trigger_mode = trigger_mode
        self.trigger_frequency_hz = trigger_frequency_hz
        self.sampling_frequency_hz = sampling_frequency_hz
        self.n_triggers = n_triggers
        self.record_length = record_length
        self.post_trigger = post_trigger
        self.dc_offset = dc_offset
        self.channels = channels or []

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "Digitizer",
            "name": self.name,
            "digitizer_id": self.digitizer_id,
            "trigger_mode": self.trigger_mode,
            "trigger_frequency_hz": self.trigger_frequency_hz,
            "sampling_frequency_hz": self.sampling_frequency_hz,
            "n_triggers": self.n_triggers,
            "record_length": self.record_length,
            "post_trigger": self.post_trigger,
            "channels": self.channels,
        }
        if self.dc_offset is not None:
            result["dc_offset"] = self.dc_offset
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Digitizer":
        """Create from dictionary."""
        return cls(
            name=data["name"],
            digitizer_id=data["digitizer_id"],
            trigger_mode=data.get("trigger_mode", "random"),
            trigger_frequency_hz=data.get("trigger_frequency_hz", 1000.0),
            sampling_frequency_hz=data.get("sampling_frequency_hz", 1e9),
            n_triggers=data.get("n_triggers", 1000),
            record_length=data.get("record_length", 1024),
            post_trigger=data.get("post_trigger", 50),
            dc_offset=data.get("dc_offset"),
            channels=data.get("channels", []),
        )
