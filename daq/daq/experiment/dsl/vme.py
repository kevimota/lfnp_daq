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

    Full configuration options:
    - iped: Pedestal current setting (0-255)
    - threshold: Channel threshold (0-255)
    - fast_clear_us: Fast clear window (7-38.5 us)
    - zero_suppression: Enable zero suppression (default True)
    - overflow_suppression: Enable overflow suppression (default True)
    - sliding_scale: Enable sliding scale (default True)
    - slide_sub: Enable slide sub (default False)
    - threshold_step: Threshold step (2 or 16, default 16)
    - empty_enable: Enable empty events (default False)
    - auto_incr: Enable auto increment (default True)
    - all_triggers: Enable all triggers (default True)
    - offline: Offline mode (default False)
    - test_acq: Test acquisition mode (default False)
    - slide_constant: Slide constant value
    - geo: Geographic address (0-31)
    - crate_number: Crate number
    - event_trigger: Event trigger setting
    - interrupt_level: Interrupt level (0-7)
    - interrupt_vector: Interrupt vector
    - block_transfer: Block transfer settings (blkend, berr_enable, align64)
    - channels: Per-channel configuration (threshold_high, threshold_low, kill)
    """

    def __init__(
        self,
        name: str,
        base_address: int,
        n_channels: int = 16,
        # Basic settings
        iped: Optional[int] = None,
        threshold: Optional[int] = None,
        fast_clear_us: Optional[float] = None,
        # Feature flags
        zero_suppression: bool = True,
        overflow_suppression: bool = True,
        sliding_scale: bool = True,
        slide_sub: bool = False,
        threshold_step: int = 16,
        empty_enable: bool = False,
        auto_incr: bool = True,
        all_triggers: bool = True,
        offline: bool = False,
        test_acq: bool = False,
        # Advanced settings
        slide_constant: Optional[int] = None,
        geo: Optional[int] = None,
        crate_number: Optional[int] = None,
        event_trigger: Optional[int] = None,
        interrupt_level: Optional[int] = None,
        interrupt_vector: Optional[int] = None,
        block_transfer: Optional[Dict[str, bool]] = None,
        # Per-channel configuration
        channels: Optional[List[Dict[str, Any]]] = None,
    ):
        """Initialize V965 module.

        Args:
            name: Module name/identifier.
            base_address: VME base address.
            n_channels: Number of channels (16 for V965, 8 for V965A).
            iped: Pedestal current setting (0-255).
            threshold: Channel threshold (0-255).
            fast_clear_us: Fast clear window in microseconds (7-38.5 us).
            zero_suppression: Enable zero suppression.
            overflow_suppression: Enable overflow suppression.
            sliding_scale: Enable sliding scale correction.
            slide_sub: Enable slide sub mode.
            threshold_step: Threshold step size (2 or 16).
            empty_enable: Enable empty event readout.
            auto_incr: Enable auto increment.
            all_triggers: Enable all triggers.
            offline: Enable offline mode.
            test_acq: Enable test acquisition mode.
            slide_constant: Slide constant value.
            geo: Geographic address (0-31).
            crate_number: Crate number.
            event_trigger: Event trigger setting.
            interrupt_level: Interrupt level (0-7).
            interrupt_vector: Interrupt vector.
            block_transfer: Block transfer settings dict.
            channels: Per-channel configuration list.
        """
        super().__init__(name, base_address, n_channels)
        self.iped = iped
        self.threshold = threshold
        self.fast_clear_us = fast_clear_us
        self.zero_suppression = zero_suppression
        self.overflow_suppression = overflow_suppression
        self.sliding_scale = sliding_scale
        self.slide_sub = slide_sub
        self.threshold_step = threshold_step
        self.empty_enable = empty_enable
        self.auto_incr = auto_incr
        self.all_triggers = all_triggers
        self.offline = offline
        self.test_acq = test_acq
        self.slide_constant = slide_constant
        self.geo = geo
        self.crate_number = crate_number
        self.event_trigger = event_trigger
        self.interrupt_level = interrupt_level
        self.interrupt_vector = interrupt_vector
        self.block_transfer = block_transfer or {}
        self.channels = channels or []

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "V965",
            "name": self.name,
            "base_address": self.base_address,
            "n_channels": self.n_channels,
            "enabled_channels": self.enabled_channels,
            "zero_suppression": self.zero_suppression,
            "overflow_suppression": self.overflow_suppression,
            "sliding_scale": self.sliding_scale,
            "slide_sub": self.slide_sub,
            "threshold_step": self.threshold_step,
            "empty_enable": self.empty_enable,
            "auto_incr": self.auto_incr,
            "all_triggers": self.all_triggers,
            "offline": self.offline,
            "test_acq": self.test_acq,
        }
        # Optional fields
        if self.iped is not None:
            result["iped"] = self.iped
        if self.threshold is not None:
            result["threshold"] = self.threshold
        if self.fast_clear_us is not None:
            result["fast_clear_us"] = self.fast_clear_us
        if self.slide_constant is not None:
            result["slide_constant"] = self.slide_constant
        if self.geo is not None:
            result["geo"] = self.geo
        if self.crate_number is not None:
            result["crate_number"] = self.crate_number
        if self.event_trigger is not None:
            result["event_trigger"] = self.event_trigger
        if self.interrupt_level is not None:
            result["interrupt_level"] = self.interrupt_level
        if self.interrupt_vector is not None:
            result["interrupt_vector"] = self.interrupt_vector
        if self.block_transfer:
            result["block_transfer"] = self.block_transfer
        if self.channels:
            result["channels"] = self.channels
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
            fast_clear_us=data.get("fast_clear_us"),
            zero_suppression=data.get("zero_suppression", True),
            overflow_suppression=data.get("overflow_suppression", True),
            sliding_scale=data.get("sliding_scale", True),
            slide_sub=data.get("slide_sub", False),
            threshold_step=data.get("threshold_step", 16),
            empty_enable=data.get("empty_enable", False),
            auto_incr=data.get("auto_incr", True),
            all_triggers=data.get("all_triggers", True),
            offline=data.get("offline", False),
            test_acq=data.get("test_acq", False),
            slide_constant=data.get("slide_constant"),
            geo=data.get("geo"),
            crate_number=data.get("crate_number"),
            event_trigger=data.get("event_trigger"),
            interrupt_level=data.get("interrupt_level"),
            interrupt_vector=data.get("interrupt_vector"),
            block_transfer=data.get("block_transfer", {}),
            channels=data.get("channels", []),
        )
        if "enabled_channels" in data:
            obj.set_enabled_channels(data["enabled_channels"])
        return obj


class V1190(VMEBase):
    """CAEN V1190 TDC module.

    Time-to-digital converter: V1190A has 128 channels, V1190B has 64.

    Full configuration options:
    - resolution_ps: Time resolution in picoseconds (25, 100, 200, 800)
    - edge_mode: Edge detection mode ("pair", "trailing", "leading", "both")
    - trigger_matching: Enable trigger matching mode (default True)
    - window_width_ns: Trigger window width in nanoseconds
    - window_offset_ns: Trigger window offset in nanoseconds
    - extra_search_ns: Extra search window in nanoseconds
    - reject_margin_ns: Reject margin in nanoseconds
    - subtract_trigger_time: Subtract trigger time from measurements
    - dead_time_ns: Dead time in nanoseconds (5, 10, 30, 100)
    - tdc_header_trailer: Enable TDC header/trailer (default True)
    - error_mark: Enable error marking (default True)
    - error_bypass: Enable error bypass (default False)
    - error_types: Error types to mark
    - max_hits_per_event: Maximum hits per event
    - fifo_size: FIFO size setting
    - channel_enable_mask: Channel enable mask (bitmask)
    - enabled_channels: List of enabled channel indices
    - global_offset: Global offset (coarse, fine) tuple
    - channel_adjust: Per-channel adjustment dict
    - rc_adjust: RC adjustment per TDC (V1290 only)
    - geo: Geographic address (0-31)
    - interrupt_level: Interrupt level (0-7)
    - interrupt_vector: Interrupt vector
    - almost_full: Almost full watermark
    - blt_event_number: BLT event number
    - out_prog: Output program setting
    - control: Control register settings dict
    - pair_leading_resolution_ps: Pair leading edge resolution (pair mode only)
    - pair_width_resolution_ps: Pair width resolution (pair mode only)
    """

    DEFAULT_CHANNELS = 128

    def __init__(
        self,
        name: str,
        base_address: int,
        n_channels: int = DEFAULT_CHANNELS,
        # Basic timing
        resolution_ps: int = 100,
        edge_mode: str = "leading",
        # Trigger matching
        trigger_matching: bool = True,
        window_width_ns: Optional[float] = None,
        window_offset_ns: Optional[float] = None,
        extra_search_ns: Optional[float] = None,
        reject_margin_ns: Optional[float] = None,
        subtract_trigger_time: bool = False,
        # Dead time and errors
        dead_time_ns: Optional[int] = None,
        tdc_header_trailer: bool = True,
        error_mark: bool = True,
        error_bypass: bool = False,
        error_types: Optional[int] = None,
        # Event settings
        max_hits_per_event: Optional[int] = None,
        fifo_size: Optional[int] = None,
        # Channel configuration
        channel_enable_mask: Optional[int] = None,
        enabled_channels: Optional[List[int]] = None,
        global_offset: Optional[tuple] = None,
        channel_adjust: Optional[Dict[int, int]] = None,
        rc_adjust: Optional[Dict[int, int]] = None,
        # Advanced settings
        geo: Optional[int] = None,
        interrupt_level: Optional[int] = None,
        interrupt_vector: Optional[int] = None,
        almost_full: Optional[int] = None,
        blt_event_number: Optional[int] = None,
        out_prog: Optional[int] = None,
        control: Optional[Dict[str, bool]] = None,
        # Pair mode (only when edge_mode="pair")
        pair_leading_resolution_ps: Optional[int] = None,
        pair_width_resolution_ps: Optional[int] = None,
    ):
        """Initialize V1190 module.

        Args:
            name: Module name/identifier.
            base_address: VME base address.
            n_channels: Number of channels (V1190A: 128, V1190B: 64).
            resolution_ps: Time resolution in picoseconds (25, 100, 200, 800).
            edge_mode: Edge detection mode ("pair", "trailing", "leading", "both").
            trigger_matching: Enable trigger matching mode.
            window_width_ns: Trigger window width in nanoseconds.
            window_offset_ns: Trigger window offset in nanoseconds.
            extra_search_ns: Extra search window in nanoseconds.
            reject_margin_ns: Reject margin in nanoseconds.
            subtract_trigger_time: Subtract trigger time from measurements.
            dead_time_ns: Dead time in nanoseconds (5, 10, 30, 100).
            tdc_header_trailer: Enable TDC header/trailer.
            error_mark: Enable error marking.
            error_bypass: Enable error bypass.
            error_types: Error types to mark.
            max_hits_per_event: Maximum hits per event.
            fifo_size: FIFO size setting.
            channel_enable_mask: Channel enable mask (bitmask).
            enabled_channels: List of enabled channel indices.
            global_offset: Global offset (coarse, fine) tuple.
            channel_adjust: Per-channel adjustment dict.
            rc_adjust: RC adjustment per TDC (V1290 only).
            geo: Geographic address (0-31).
            interrupt_level: Interrupt level (0-7).
            interrupt_vector: Interrupt vector.
            almost_full: Almost full watermark.
            blt_event_number: BLT event number.
            out_prog: Output program setting.
            control: Control register settings dict.
            pair_leading_resolution_ps: Pair leading edge resolution.
            pair_width_resolution_ps: Pair width resolution.
        """
        super().__init__(name, base_address, n_channels)
        self.resolution_ps = resolution_ps
        self.edge_mode = edge_mode
        self.trigger_matching = trigger_matching
        self.window_width_ns = window_width_ns
        self.window_offset_ns = window_offset_ns
        self.extra_search_ns = extra_search_ns
        self.reject_margin_ns = reject_margin_ns
        self.subtract_trigger_time = subtract_trigger_time
        self.dead_time_ns = dead_time_ns
        self.tdc_header_trailer = tdc_header_trailer
        self.error_mark = error_mark
        self.error_bypass = error_bypass
        self.error_types = error_types
        self.max_hits_per_event = max_hits_per_event
        self.fifo_size = fifo_size
        self.channel_enable_mask = channel_enable_mask
        self.enabled_channels = enabled_channels or []
        self.global_offset = global_offset
        self.channel_adjust = channel_adjust or {}
        self.rc_adjust = rc_adjust or {}
        self.geo = geo
        self.interrupt_level = interrupt_level
        self.interrupt_vector = interrupt_vector
        self.almost_full = almost_full
        self.blt_event_number = blt_event_number
        self.out_prog = out_prog
        self.control = control or {}
        self.pair_leading_resolution_ps = pair_leading_resolution_ps
        self.pair_width_resolution_ps = pair_width_resolution_ps

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = {
            "type": "V1190",
            "name": self.name,
            "base_address": self.base_address,
            "n_channels": self.n_channels,
            "enabled_channels": self.enabled_channels,
            "resolution_ps": self.resolution_ps,
            "edge_mode": self.edge_mode,
            "trigger_matching": self.trigger_matching,
            "subtract_trigger_time": self.subtract_trigger_time,
            "tdc_header_trailer": self.tdc_header_trailer,
            "error_mark": self.error_mark,
            "error_bypass": self.error_bypass,
        }
        # Optional fields
        if self.window_width_ns is not None:
            result["window_width_ns"] = self.window_width_ns
        if self.window_offset_ns is not None:
            result["window_offset_ns"] = self.window_offset_ns
        if self.extra_search_ns is not None:
            result["extra_search_ns"] = self.extra_search_ns
        if self.reject_margin_ns is not None:
            result["reject_margin_ns"] = self.reject_margin_ns
        if self.dead_time_ns is not None:
            result["dead_time_ns"] = self.dead_time_ns
        if self.error_types is not None:
            result["error_types"] = self.error_types
        if self.max_hits_per_event is not None:
            result["max_hits_per_event"] = self.max_hits_per_event
        if self.fifo_size is not None:
            result["fifo_size"] = self.fifo_size
        if self.channel_enable_mask is not None:
            result["channel_enable_mask"] = self.channel_enable_mask
        if self.global_offset is not None:
            result["global_offset"] = self.global_offset
        if self.channel_adjust:
            result["channel_adjust"] = self.channel_adjust
        if self.rc_adjust:
            result["rc_adjust"] = self.rc_adjust
        if self.geo is not None:
            result["geo"] = self.geo
        if self.interrupt_level is not None:
            result["interrupt_level"] = self.interrupt_level
        if self.interrupt_vector is not None:
            result["interrupt_vector"] = self.interrupt_vector
        if self.almost_full is not None:
            result["almost_full"] = self.almost_full
        if self.blt_event_number is not None:
            result["blt_event_number"] = self.blt_event_number
        if self.out_prog is not None:
            result["out_prog"] = self.out_prog
        if self.control:
            result["control"] = self.control
        if self.pair_leading_resolution_ps is not None:
            result["pair_leading_resolution_ps"] = self.pair_leading_resolution_ps
        if self.pair_width_resolution_ps is not None:
            result["pair_width_resolution_ps"] = self.pair_width_resolution_ps
        return result

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "V1190":
        """Create from dictionary."""
        obj = cls(
            name=data["name"],
            base_address=data["base_address"],
            n_channels=data.get("n_channels", cls.DEFAULT_CHANNELS),
            resolution_ps=data.get("resolution_ps", 100),
            edge_mode=data.get("edge_mode", "leading"),
            trigger_matching=data.get("trigger_matching", True),
            window_width_ns=data.get("window_width_ns"),
            window_offset_ns=data.get("window_offset_ns"),
            extra_search_ns=data.get("extra_search_ns"),
            reject_margin_ns=data.get("reject_margin_ns"),
            subtract_trigger_time=data.get("subtract_trigger_time", False),
            dead_time_ns=data.get("dead_time_ns"),
            tdc_header_trailer=data.get("tdc_header_trailer", True),
            error_mark=data.get("error_mark", True),
            error_bypass=data.get("error_bypass", False),
            error_types=data.get("error_types"),
            max_hits_per_event=data.get("max_hits_per_event"),
            fifo_size=data.get("fifo_size"),
            channel_enable_mask=data.get("channel_enable_mask"),
            enabled_channels=data.get("enabled_channels", []),
            global_offset=data.get("global_offset"),
            channel_adjust=data.get("channel_adjust", {}),
            rc_adjust=data.get("rc_adjust", {}),
            geo=data.get("geo"),
            interrupt_level=data.get("interrupt_level"),
            interrupt_vector=data.get("interrupt_vector"),
            almost_full=data.get("almost_full"),
            blt_event_number=data.get("blt_event_number"),
            out_prog=data.get("out_prog"),
            control=data.get("control", {}),
            pair_leading_resolution_ps=data.get("pair_leading_resolution_ps"),
            pair_width_resolution_ps=data.get("pair_width_resolution_ps"),
        )
        if "enabled_channels" in data:
            obj.set_enabled_channels(data["enabled_channels"])
        return obj


class V1290(V1190):
    """CAEN V1290 TDC module.

    High-resolution time-to-digital converter: V1290A has 32 channels,
    V1290N has 16.

    Inherits all V1190 configuration options. Additional V1290-specific features:
    - rc_adjust: RC adjustment per TDC (only available on V1290)
    """

    DEFAULT_CHANNELS = 32

    def __init__(
        self,
        name: str,
        base_address: int,
        n_channels: int = DEFAULT_CHANNELS,
        **kwargs,
    ):
        """Initialize V1290 module.

        Args:
            name: Module name/identifier.
            base_address: VME base address.
            n_channels: Number of channels (V1290A: 32, V1290N: 16).
            **kwargs: All V1190 parameters.
        """
        super().__init__(name, base_address, n_channels, **kwargs)
        # Override type for serialization
        self.type_name = "V1290"

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        result = super().to_dict()
        result["type"] = "V1290"
        return result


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
