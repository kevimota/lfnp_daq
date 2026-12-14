"""VME module definitions for the DSL."""

from typing import Any, Dict, List, Optional
from .base import DSLBase


class VMEBase(DSLBase):
    """Base class for VME modules."""

    def __init__(self, name: str, base_address: int, n_channels: int):
        """Initialize VME module.

        Args:
            name: Module name/identifier.
            base_address: VME base address (e.g., 0x32000000).
            n_channels: Number of channels on this module.
        """
        self.name = name
        self.base_address = base_address
        self.n_channels = n_channels
        self.enabled_channels: List[int] = list(range(n_channels))

    def set_enabled_channels(self, channels: List[int]) -> "VMEBase":
        """Set which channels are enabled.

        Args:
            channels: List of channel indices to enable.

        Returns:
            Self for method chaining.
        """
        if not all(0 <= ch < self.n_channels for ch in channels):
            raise ValueError(f"Channel indices must be in range [0, {self.n_channels})")
        self.enabled_channels = sorted(set(channels))
        return self


class V965(VMEBase):
    """CAEN V965 QDC module.

    16-channel (or 8-channel for V965A) charge-to-digital converter.
    """

    def __init__(
        self,
        name: str,
        base_address: int,
        n_channels: int = 16,
        iped: Optional[int] = None,
        threshold: Optional[int] = None,
    ):
        """Initialize V965 module.

        Args:
            name: Module name/identifier.
            base_address: VME base address.
            n_channels: Number of channels (16 for V965, 8 for V965A).
            iped: Pedestal current setting (0-255).
            threshold: Channel threshold (0-255).
        """
        super().__init__(name, base_address, n_channels)
        self.iped = iped
        self.threshold = threshold

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "V965",
            "name": self.name,
            "base_address": self.base_address,
            "n_channels": self.n_channels,
            "enabled_channels": self.enabled_channels,
        }
        if self.iped is not None:
            result["iped"] = self.iped
        if self.threshold is not None:
            result["threshold"] = self.threshold
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "V965":
        """Create from dictionary."""
        obj = cls(
            name=data["name"],
            base_address=data["base_address"],
            n_channels=data.get("n_channels", 16),
            iped=data.get("iped"),
            threshold=data.get("threshold"),
        )
        if "enabled_channels" in data:
            obj.set_enabled_channels(data["enabled_channels"])
        return obj


class V1190(VMEBase):
    """CAEN V1190 TDC module.

    32/64-channel time-to-digital converter.
    """

    def __init__(
        self,
        name: str,
        base_address: int,
        n_channels: int = 32,
        window_width: Optional[int] = None,
        window_offset: Optional[int] = None,
    ):
        """Initialize V1190 module.

        Args:
            name: Module name/identifier.
            base_address: VME base address.
            n_channels: Number of channels (32 or 64).
            window_width: Trigger window width (ns).
            window_offset: Trigger window offset (ns).
        """
        super().__init__(name, base_address, n_channels)
        self.window_width = window_width
        self.window_offset = window_offset

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "V1190",
            "name": self.name,
            "base_address": self.base_address,
            "n_channels": self.n_channels,
            "enabled_channels": self.enabled_channels,
        }
        if self.window_width is not None:
            result["window_width"] = self.window_width
        if self.window_offset is not None:
            result["window_offset"] = self.window_offset
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "V1190":
        """Create from dictionary."""
        obj = cls(
            name=data["name"],
            base_address=data["base_address"],
            n_channels=data.get("n_channels", 32),
            window_width=data.get("window_width"),
            window_offset=data.get("window_offset"),
        )
        if "enabled_channels" in data:
            obj.set_enabled_channels(data["enabled_channels"])
        return obj


class V1290(VMEBase):
    """CAEN V1290 TDC module.

    High-resolution 16-channel time-to-digital converter.
    """

    def __init__(
        self,
        name: str,
        base_address: int,
        n_channels: int = 16,
        window_width: Optional[int] = None,
        window_offset: Optional[int] = None,
    ):
        """Initialize V1290 module.

        Args:
            name: Module name/identifier.
            base_address: VME base address.
            n_channels: Number of channels (16).
            window_width: Trigger window width (ns).
            window_offset: Trigger window offset (ns).
        """
        super().__init__(name, base_address, n_channels)
        self.window_width = window_width
        self.window_offset = window_offset

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "V1290",
            "name": self.name,
            "base_address": self.base_address,
            "n_channels": self.n_channels,
            "enabled_channels": self.enabled_channels,
        }
        if self.window_width is not None:
            result["window_width"] = self.window_width
        if self.window_offset is not None:
            result["window_offset"] = self.window_offset
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "V1290":
        """Create from dictionary."""
        obj = cls(
            name=data["name"],
            base_address=data["base_address"],
            n_channels=data.get("n_channels", 16),
            window_width=data.get("window_width"),
            window_offset=data.get("window_offset"),
        )
        if "enabled_channels" in data:
            obj.set_enabled_channels(data["enabled_channels"])
        return obj


class V1718Crate(DSLBase):
    """CAEN V1718 USB-VME bridge crate.

    Represents a VME crate connected via a V1718 USB bridge.
    Modules are added to this crate and addressed via the bridge.
    """

    def __init__(self, link: int = 0, name: Optional[str] = None):
        """Initialize V1718 crate.

        Args:
            link: USB link number (0-19).
            name: Optional crate name. Defaults to "Crate_{link}".
        """
        self.link = link
        self.name = name or f"Crate_{link}"
        self.modules: List[VMEBase] = []

    def add_module(self, module: VMEBase) -> VMEBase:
        """Add a VME module to this crate.

        Args:
            module: VME module instance.

        Returns:
            The added module for method chaining.
        """
        self.modules.append(module)
        return module

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "type": "V1718Crate",
            "name": self.name,
            "link": self.link,
            "modules": [m.to_dict() for m in self.modules],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "V1718Crate":
        """Create from dictionary."""
        crate = cls(
            link=data.get("link", 0),
            name=data.get("name"),
        )
        for module_data in data.get("modules", []):
            module_type = module_data["type"]
            if module_type == "V965":
                crate.modules.append(V965.from_dict(module_data))
            elif module_type == "V1190":
                crate.modules.append(V1190.from_dict(module_data))
            elif module_type == "V1290":
                crate.modules.append(V1290.from_dict(module_data))
            else:
                raise ValueError(f"Unknown VME module type: {module_type}")
        return crate
