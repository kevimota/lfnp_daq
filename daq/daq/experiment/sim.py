"""Simulated hardware for testing without physical devices.

Provides mock implementations of CAEN HV, VME modules, and digitizers that
generate realistic data and can inject faults for testing error handling.
"""

import random
import time
from datetime import datetime, UTC
from typing import Optional

import numpy as np


class SimCaenPS:
    """Simulated CAEN high-voltage power supply.

    Simulates per-channel VSet/VMon/IMon with configurable ramp rates,
    SVMax limits, and injectable faults (trips, transient errors).
    """

    def __init__(
        self,
        n_channels: int = 8,
        svmax_v: float = 3000.0,
        ramp_rate_vps: float = 10.0,
        iv_knee_v: float = 800.0,  # For I-V curve simulation
    ):
        self.n_channels = n_channels
        self.svmax_v = svmax_v
        self.ramp_rate_vps = ramp_rate_vps
        self.iv_knee_v = iv_knee_v

        # Per-channel state
        self._vset = [0.0] * n_channels
        self._vmon = [0.0] * n_channels
        self._iset = [0.0] * n_channels
        self._imon = [0.0] * n_channels
        self._is_on = [False] * n_channels
        self._tripped = [False] * n_channels
        self._last_update = time.monotonic()

        # Fault injection
        self._transient_error_rate = 0.0
        self._trip_probability = 0.0

    def connect(self) -> bool:
        """Simulate connection to mainframe."""
        return True

    def disconnect(self) -> None:
        """Simulate disconnection."""
        pass

    def set_voltage(self, slot: int, channel: int, voltage: float) -> None:
        """Set target voltage for a channel."""
        if self._should_inject_transient():
            raise RuntimeError("Simulated transient CAEN HV error (socket timeout)")

        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range (0..{self.n_channels - 1})")
        if voltage < 0 or voltage > self.svmax_v:
            raise ValueError(f"Voltage {voltage} out of range (0..{self.svmax_v})")

        self._vset[channel] = voltage
        self._update_ramp(channel)

    def set_all_voltages(self, channels: list[dict]) -> None:
        """Set voltages for multiple channels at once."""
        for ch in channels:
            self.set_voltage(ch["slot"], ch["channel"], ch["voltage"])

    def power_on(self, slot: int, channel: int) -> None:
        """Power on a channel."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._is_on[channel] = True

    def power_off(self, slot: int, channel: int) -> None:
        """Power off a channel."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._is_on[channel] = False

    def power_all_on(self, channels: list[dict]) -> None:
        """Power on multiple channels."""
        for ch in channels:
            self.power_on(ch["slot"], ch["channel"])

    def power_all_off(self, channels: list[dict]) -> None:
        """Power off multiple channels."""
        for ch in channels:
            self.power_off(ch["slot"], ch["channel"])

    def read_voltage(self, slot: int, channel: int) -> float:
        """Read measured voltage (VMon)."""
        if self._should_inject_transient():
            raise RuntimeError("Simulated transient CAEN HV error (read timeout)")
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._update_ramp(channel)
        return self._vmon[channel]

    def read_current(self, slot: int, channel: int) -> float:
        """Read measured current (IMon) with synthetic I-V curve."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._update_ramp(channel)
        return self._imon[channel]

    def read_status(self, slot: int, channel: int) -> dict:
        """Read channel status including ramping, tripped, etc."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")

        self._update_ramp(channel)

        # Check if still ramping
        ramping_up = self._vmon[channel] < self._vset[channel] - 0.1
        ramping_down = self._vmon[channel] > self._vset[channel] + 0.1

        return {
            "enabled": self._is_on[channel],
            "is_on": self._is_on[channel],
            "overcurrent": False,
            "overvoltage": False,
            "ramping_up": ramping_up,
            "ramping_down": ramping_down,
            "tripped": self._tripped[channel],
        }

    def read_all_channels(self, channel_config: list[dict]) -> list[dict]:
        """Read all configured channels and return measurements."""
        results = []
        for ch in channel_config:
            slot = ch["slot"]
            channel = ch["channel"]
            self._update_ramp(channel)
            results.append({
                "slot": slot,
                "channel": channel,
                "voltage": self._vmon[channel],
                "current": self._imon[channel],
                "status": self.read_status(slot, channel),
                "timestamp": datetime.now(UTC).isoformat(),
            })
        return results

    def read_voltage_limit(self, slot: int, channel: int) -> float:
        """Read SVMax for a channel."""
        return self.svmax_v

    def set_current_limit(self, slot: int, channel: int, current: float) -> None:
        """Set current limit for a channel."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._iset[channel] = current

    def set_ramp_rates(self, slot: int, channel: int, rup: float | None, rdwn: float | None) -> None:
        """Set ramp-up and ramp-down rates (V/s)."""
        pass  # Simulated ramp rate is fixed

    def inject_trip(self, channel: int) -> None:
        """Force a channel to trip (for testing)."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._tripped[channel] = True
        self._is_on[channel] = False

    def clear_trip(self, channel: int) -> None:
        """Clear a trip condition."""
        if channel < 0 or channel >= self.n_channels:
            raise ValueError(f"Channel {channel} out of range")
        self._tripped[channel] = False

    def set_transient_error_rate(self, rate: float) -> None:
        """Set probability of transient errors (0.0 to 1.0)."""
        self._transient_error_rate = max(0.0, min(1.0, rate))

    def _should_inject_transient(self) -> bool:
        """Check if a transient error should be injected."""
        return random.random() < self._transient_error_rate

    def _update_ramp(self, channel: int) -> None:
        """Update VMon toward VSet based on ramp rate and elapsed time."""
        now = time.monotonic()
        dt = now - self._last_update
        self._last_update = now

        vset = self._vset[channel]
        vmon = self._vmon[channel]

        # Ramp toward setpoint
        diff = vset - vmon
        if abs(diff) > 0.1:
            step = self.ramp_rate_vps * dt
            if diff > 0:
                vmon = min(vset, vmon + step)
            else:
                vmon = max(vset, vmon - step)

        self._vmon[channel] = vmon

        # Simulate I-V curve: current increases with voltage, with knee
        # Below knee: very low leakage current
        # Above knee: current rises sharply (exponential-like)
        if vmon < self.iv_knee_v:
            # Leakage current (microamps)
            self._imon[channel] = 0.001 + 0.0001 * vmon
        else:
            # Above knee: exponential rise
            over_voltage = vmon - self.iv_knee_v
            self._imon[channel] = 0.001 + 0.0001 * self.iv_knee_v + 0.01 * over_voltage**1.5


class SimV1718Bridge:
    """Simulated V1718 USB-VME bridge.

    Provides VME bus cycles (D16/D32/BLT) against simulated VME modules.
    """

    def __init__(self, link: int = 0):
        self.link = link
        self._open = False
        self._modules: dict[int, "SimVME"] = {}  # base_address -> SimVME

    def open(self) -> "SimV1718Bridge":
        self._open = True
        return self

    def close(self) -> None:
        self._open = False

    def __enter__(self) -> "SimV1718Bridge":
        return self.open()

    def __exit__(self, *args) -> None:
        self.close()

    def register_module(self, base_address: int, module: "SimVME") -> None:
        """Register a simulated VME module at a base address."""
        self._modules[base_address] = module

    def write16(self, address: int, value: int) -> None:
        """16-bit write cycle."""
        self._check_open()
        base, offset = self._decode_address(address)
        module = self._modules.get(base)
        if module:
            module.write16(offset, value)

    def read16(self, address: int) -> int:
        """16-bit read cycle."""
        self._check_open()
        base, offset = self._decode_address(address)
        module = self._modules.get(base)
        if module:
            return module.read16(offset)
        return 0xFFFF  # Bus error / no module

    def write32(self, address: int, value: int) -> None:
        """32-bit write cycle."""
        self._check_open()
        base, offset = self._decode_address(address)
        module = self._modules.get(base)
        if module:
            module.write32(offset, value)

    def read32(self, address: int) -> int:
        """32-bit read cycle."""
        self._check_open()
        base, offset = self._decode_address(address)
        module = self._modules.get(base)
        if module:
            return module.read32(offset)
        return 0xFFFFFFFF

    def blt_read(self, address: int, n_words: int, mblt: bool = False) -> list[int]:
        """Block transfer read (D32 or D64)."""
        self._check_open()
        base, offset = self._decode_address(address)
        module = self._modules.get(base)
        if module:
            return module.blt_read(offset, n_words)
        return []

    def fw_release(self) -> str:
        """Return simulated firmware version."""
        return "SIM-1.0"

    def _check_open(self) -> None:
        if not self._open:
            raise RuntimeError("SimV1718Bridge is not open")

    def _decode_address(self, address: int) -> tuple[int, int]:
        """Decode VME address into base + offset."""
        # Assume 24-bit offset (16 MB window)
        for base in self._modules:
            if (address & 0xFF000000) == (base & 0xFF000000):
                return base, address - base
        # Fallback: use top 8 bits as base
        return address & 0xFF000000, address & 0x00FFFFFF


class SimVME:
    """Base class for simulated VME modules."""

    def __init__(self, base_address: int, n_channels: int):
        self.base_address = base_address
        self.n_channels = n_channels
        self._data_ready = False
        self._event_counter = 0

    def write16(self, offset: int, value: int) -> None:
        """16-bit write to module register."""
        pass

    def read16(self, offset: int) -> int:
        """16-bit read from module register."""
        return 0

    def write32(self, offset: int, value: int) -> None:
        """32-bit write to module register."""
        pass

    def read32(self, offset: int) -> int:
        """32-bit read from module register."""
        return 0

    def blt_read(self, offset: int, n_words: int) -> list[int]:
        """Block transfer read of event data."""
        return []


class SimV965(SimVME):
    """Simulated V965 QDC (dual-range charge-to-digital converter).

    Generates valid V965 binary words with configurable hit patterns.
    """

    def __init__(self, base_address: int, model: str = "V965", n_channels: int = 16):
        super().__init__(base_address, n_channels)
        self.model = model
        self.geo = 0  # Geographical address
        self._buffer: list[int] = []  # Buffered event words
        self._hit_probability = 0.3  # Probability of a hit per channel
        self._trigger_count = 0

    def trigger(self) -> None:
        """Simulate a hardware trigger, generating event data."""
        self._buffer = self._generate_event()
        self._data_ready = True
        self._event_counter += 1
        self._trigger_count += 1

    def clear_data(self) -> None:
        """Clear data buffer."""
        self._buffer = []
        self._data_ready = False

    def data_ready(self) -> bool:
        """Check if event data is ready."""
        return self._data_ready

    def read32(self, offset: int) -> int:
        """Read one 32-bit word from event buffer."""
        if not self._buffer:
            # Return empty buffer word (not-valid)
            return 0x60000000
        word = self._buffer.pop(0)
        if not self._buffer:
            self._data_ready = False
        return word

    def blt_read(self, offset: int, n_words: int) -> list[int]:
        """Read all buffered event words."""
        words = self._buffer[:n_words]
        self._buffer = []
        self._data_ready = False
        return words

    def read16(self, offset: int) -> int:
        """Read status or configuration register."""
        # Status register 1: data_ready bit
        if offset == 0x100E:
            return 1 if self._data_ready else 0
        # Event counter
        if offset == 0x1024:
            return self._event_counter & 0xFFFF
        if offset == 0x1026:
            return (self._event_counter >> 16) & 0xFFFF
        return 0

    def write16(self, offset: int, value: int) -> None:
        """Write configuration register."""
        # GEO address
        if offset == 0x1002:
            self.geo = value & 0x1F

    def set_hit_probability(self, prob: float) -> None:
        """Configure hit probability per channel (0.0 to 1.0)."""
        self._hit_probability = max(0.0, min(1.0, prob))

    def _generate_event(self) -> list[int]:
        """Generate a valid V965 event with random hits."""
        words = []

        # Header word (kind=2)
        header = (0x2 << 24) | (self.geo << 27) | (0x00 << 16)
        words.append(header)

        # Generate hits with given probability
        for ch in range(self.n_channels):
            if random.random() < self._hit_probability:
                # Data word (kind=0)
                high_range = random.choice([True, False])
                adc = random.randint(0, 0xFFF)
                under_threshold = random.random() < 0.05
                overflow = random.random() < 0.02

                # Channel bits: 4 for V965 (16ch), 3 for V965A (8ch)
                ch_bits = 4 if self.n_channels == 16 else 3

                word = (0x0 << 24)  # kind=0 (data)
                word |= (ch & ((1 << ch_bits) - 1)) << 17  # channel
                word |= (0 if high_range else 1) << 16  # high_range bit
                word |= (1 if under_threshold else 0) << 13
                word |= (1 if overflow else 0) << 12
                word |= adc & 0xFFF  # ADC value
                words.append(word)

        # End of block (kind=4)
        eob = (0x4 << 24) | (self._event_counter & 0xFFFFFF)
        words.append(eob)

        return words


class SimV1x90(SimVME):
    """Simulated V1190/V1290 TDC (time-to-digital converter).

    Generates valid TDC binary words with configurable hit patterns.
    """

    def __init__(self, base_address: int, model: str = "V1190A", n_channels: int = 128):
        super().__init__(base_address, n_channels)
        self.model = model
        self.n_tdcs = {"V1190A": 4, "V1190B": 2, "V1290A": 4, "V1290N": 2}[model]
        self.resolution_ps = 100  # ps per count
        self.geo = 0
        self._buffer: list[int] = []
        self._data_ready = False
        self._event_counter = 0
        self._hit_probability = 0.2

    def trigger(self) -> None:
        """Simulate a hardware trigger."""
        self._buffer = self._generate_event()
        self._data_ready = True
        self._event_counter += 1

    def clear_data(self) -> None:
        """Clear data buffer."""
        self._buffer = []
        self._data_ready = False

    def data_ready(self) -> bool:
        """Check if event data is ready."""
        return self._data_ready

    def read32(self, offset: int) -> int:
        """Read one 32-bit word."""
        if not self._buffer:
            return 0xF8000000  # Filler (empty)
        word = self._buffer.pop(0)
        if not self._buffer:
            self._data_ready = False
        return word

    def blt_read(self, offset: int, n_words: int) -> list[int]:
        """Read all buffered words."""
        words = self._buffer[:n_words]
        self._buffer = []
        self._data_ready = False
        return words

    def read16(self, offset: int) -> int:
        """Read status or configuration."""
        if offset == 0x1002:  # Status
            return 1 << 15 if self._data_ready else 0  # data_ready bit
        if offset == 0x101C:  # Event counter
            return self._event_counter & 0xFFFFFFFF
        return 0

    def write16(self, offset: int, value: int) -> None:
        """Write configuration."""
        if offset == 0x100E:  # GEO
            self.geo = value & 0x1F

    def set_hit_probability(self, prob: float) -> None:
        """Configure hit probability per channel."""
        self._hit_probability = max(0.0, min(1.0, prob))

    def _generate_event(self) -> list[int]:
        """Generate a valid TDC event."""
        words = []

        # Global header (top=0b01000)
        header = (0b01000 << 27) | (self.geo & 0x1F) | (self._event_counter << 5)
        words.append(header)

        # Generate hits
        for ch in range(self.n_channels):
            if random.random() < self._hit_probability:
                # TDC data word (measurement)
                tdc = 0  # Simplified: only TDC 0
                time_ps = random.randint(0, 100000)  # 0 to 100 ns
                raw = time_ps // self.resolution_ps
                trailing = random.random() < 0.1

                # Channel shift: 19 for V1190, 21 for V1290
                ch_shift = 19 if self.model.startswith("V1190") else 21
                ch_mask = 0x7F if self.model.startswith("V1190") else 0x1F

                word = (0b000 << 27)  # TDC data subtype
                word |= (ch & ch_mask) << ch_shift
                word |= (1 if trailing else 0) << 26
                word |= raw & 0x7FFFF  # measurement

                words.append(word)

        # Global trailer (top=0b10000)
        trailer = (0b10000 << 27) | (0 << 24) | (self._event_counter << 5) | 0
        words.append(trailer)

        return words


class SimDigitizer:
    """Simulated CAEN digitizer (DT5742/DT5743).

    Generates synthetic waveforms for testing digitizer readout.
    """

    def __init__(self, model: int = 27, n_channels: int = 8):
        self.model = model
        self.n_channels = n_channels
        self._waveforms: list[list[np.ndarray]] = []
        self._events: list[int] = []
        self._timestamps: list[float] = []
        self._event_counter = 0

    async def open(self) -> None:
        """Simulate opening digitizer."""
        pass

    async def close(self) -> None:
        """Simulate closing digitizer."""
        pass

    async def configure(self, config: dict) -> None:
        """Simulate digitizer configuration."""
        pass

    async def begin_point(self, run_dir: str, point_index: int, config: dict, point_config: list, run_id: int) -> None:
        """Simulate beginning of a data point."""
        pass

    async def end_point(self) -> None:
        """Simulate end of a data point."""
        pass

    async def step(self) -> dict:
        """Simulate one acquisition step, generating waveforms."""
        n_triggers = 10  # Generate 10 events per step
        for _ in range(n_triggers):
            self._generate_event()
        return {
            "collected": len(self._events),
            "goal_collected": len(self._events),
            "target": 100,
        }

    @property
    def collected(self) -> int:
        return len(self._events)

    @property
    def goal_collected(self) -> int:
        return len(self._events)

    @property
    def random_collected(self) -> int:
        return len(self._events)

    @property
    def count_physical_only(self) -> bool:
        return False

    @property
    def enabled_channels(self) -> list[int]:
        return list(range(self.n_channels))

    def _generate_event(self) -> None:
        """Generate one synthetic waveform event."""
        rec_len = 1024
        t = np.arange(rec_len)
        waveforms = []

        for ch in range(self.n_channels):
            # Simple Gaussian pulse + noise
            baseline = np.random.normal(0, 0.01, rec_len)
            t_peak = random.randint(200, 800)
            amplitude = random.uniform(0.1, 1.0)
            sigma = random.uniform(20, 50)
            pulse = amplitude * np.exp(-((t - t_peak) ** 2) / (2 * sigma ** 2))
            waveform = (baseline + pulse).astype(np.float32)
            waveforms.append(waveform)

        self._waveforms.append(waveforms)
        self._events.append(self._event_counter)
        self._timestamps.append(time.time())
        self._event_counter += 1

    async def _write_root(self, path: str) -> None:
        """Simulate writing ROOT file (not implemented in sim)."""
        pass
