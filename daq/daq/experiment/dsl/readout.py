"""Readout group definitions for the DSL."""

from typing import Any, Dict, List, Optional, Union
from .base import DSLBase
from .vme import VMEBase
from .digitizers import DigitizerDT5742, DigitizerDT5743
from .detectors import DetectorRef


class ReadoutGroup(DSLBase):
    """Group of modules read together on a common trigger.

    A readout group defines which modules are read when a trigger fires.
    The trigger source can be a detector, or it can be external.

    For VME modules, this defines a trigger group where one module acts as
    the master (checking LAM) and others are slaves read together.

    For digitizers, this defines which channels/digitizers acquire together.
    """

    def __init__(
        self,
        modules: List[Union[VMEBase, DigitizerDT5742, DigitizerDT5743]],
        trigger_source: Optional[DetectorRef] = None,
        use_blt: bool = True,
        max_events: Optional[int] = None,
    ):
        """Initialize readout group.

        Args:
            modules: List of VME modules or digitizers in this group.
            trigger_source: Optional detector reference for trigger source.
                If None, uses external trigger or software trigger.
            use_blt: Use block transfer for VME readout (faster).
            max_events: Maximum events to collect before stopping.
                If None, runs until explicitly stopped.
        """
        self.modules = modules
        self.trigger_source = trigger_source
        self.use_blt = use_blt
        self.max_events = max_events

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "ReadoutGroup",
            "modules": [m.to_dict() for m in self.modules],
            "use_blt": self.use_blt,
        }
        if self.trigger_source:
            result["trigger_source"] = self.trigger_source.to_dict()
        if self.max_events is not None:
            result["max_events"] = self.max_events
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReadoutGroup":
        """Create from dictionary."""
        from .vme import V965, V1190, V1290

        modules = []
        for module_data in data.get("modules", []):
            module_type = module_data["type"]
            if module_type == "V965":
                modules.append(V965.from_dict(module_data))
            elif module_type == "V1190":
                modules.append(V1190.from_dict(module_data))
            elif module_type == "V1290":
                modules.append(V1290.from_dict(module_data))
            elif module_type == "DigitizerDT5742":
                modules.append(DigitizerDT5742.from_dict(module_data))
            elif module_type == "DigitizerDT5743":
                modules.append(DigitizerDT5743.from_dict(module_data))
            else:
                raise ValueError(f"Unknown module type: {module_type}")

        trigger_source = None
        if "trigger_source" in data and data["trigger_source"]:
            trigger_source = DetectorRef.from_dict(data["trigger_source"])

        return cls(
            modules=modules,
            trigger_source=trigger_source,
            use_blt=data.get("use_blt", True),
            max_events=data.get("max_events"),
        )


class ScalerReadout(DSLBase):
    """Asynchronous scaler readout.

    Scalers are read periodically (e.g., every 10 seconds) rather than
    on a trigger. Used for monitoring rates, beam current, etc.
    """

    def __init__(
        self,
        name: str,
        interval_seconds: float = 10.0,
        channels: Optional[List[int]] = None,
    ):
        """Initialize scaler readout.

        Args:
            name: Scaler name/identifier.
            interval_seconds: Readout interval in seconds.
            channels: List of channel indices to read.
                If None, reads all channels.
        """
        self.name = name
        self.interval_seconds = interval_seconds
        self.channels = channels or []

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "type": "ScalerReadout",
            "name": self.name,
            "interval_seconds": self.interval_seconds,
            "channels": self.channels,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ScalerReadout":
        """Create from dictionary."""
        return cls(
            name=data["name"],
            interval_seconds=data.get("interval_seconds", 10.0),
            channels=data.get("channels", []),
        )
