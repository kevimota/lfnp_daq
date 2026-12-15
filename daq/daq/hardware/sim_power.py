"""Simulated CAEN high-voltage power supply for testing."""

import time
import random


class SimCaenPS:
    """Simulated CAEN power supply with ramping and trip behavior."""

    def __init__(self, n_channels: int = 8, svmax: float = 3000.0, ramp_rate: float = 100.0):
        self.n_channels = n_channels
        self.svmax = svmax
        self.ramp_rate = ramp_rate  # V/s
        self._vset = [0.0] * n_channels
        self._vmon = [0.0] * n_channels
        self._is_on = [False] * n_channels
        self._tripped = [False] * n_channels
        self._transient_error_rate = 0.0
        self._last_update = time.monotonic()

    def connect(self) -> bool:
        return True

    def disconnect(self) -> None:
        pass

    def set_voltage(self, slot: int, channel: int, voltage: float) -> None:
        if self._should_inject_error():
            raise RuntimeError("Simulated transient error")
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        if voltage > self.svmax:
            raise ValueError(f"Voltage {voltage} exceeds SVMax {self.svmax}")
        self._vset[idx] = voltage

    def power_on(self, slot: int, channel: int) -> None:
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        self._is_on[idx] = True

    def power_off(self, slot: int, channel: int) -> None:
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        self._is_on[idx] = False

    def read_voltage(self, slot: int, channel: int) -> float:
        self._update_ramps()
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        return self._vmon[idx]

    def read_voltage_limit(self, slot: int, channel: int) -> float:
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        return float(self.svmax)

    def read_current(self, slot: int, channel: int) -> float:
        self._update_ramps()
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        # Simulated I-V curve: linear above knee voltage
        vmon = self._vmon[idx]
        knee = 800.0
        if vmon < knee:
            return 0.001 + 0.0001 * vmon  # Leakage current
        else:
            return 0.001 + 0.0001 * knee + 0.01 * (vmon - knee) ** 1.5

    def read_status(self, slot: int, channel: int) -> dict:
        self._update_ramps()
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        vset = self._vset[idx]
        vmon = self._vmon[idx]
        ramping = abs(vmon - vset) > 0.1
        return {
            "enabled": self._is_on[idx],
            "is_on": self._is_on[idx],
            "overcurrent": False,
            "overvoltage": False,
            "ramping_up": ramping and vmon < vset,
            "ramping_down": ramping and vmon > vset,
            "tripped": self._tripped[idx],
        }

    def read_channel_state(self, slot: int, channel: int) -> dict:
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        status = self.read_status(slot, channel)
        return {
            "vset": self._vset[idx],
            "vmon": self._vmon[idx],
            "imon": self.read_current(slot, channel),
            "status_raw": status,
        }

    def inject_trip(self, slot: int, channel: int) -> None:
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        self._tripped[idx] = True
        self._is_on[idx] = False

    def clear_trip(self, slot: int, channel: int) -> None:
        idx = slot * 8 + channel
        if idx >= self.n_channels:
            raise ValueError(f"Channel {slot}/{channel} out of range")
        self._tripped[idx] = False

    def set_transient_error_rate(self, rate: float) -> None:
        """Set probability of transient errors (0.0 to 1.0)."""
        self._transient_error_rate = max(0.0, min(1.0, rate))

    def _update_ramps(self) -> None:
        """Update VMon toward VSet based on ramp rate."""
        now = time.monotonic()
        dt = now - self._last_update
        self._last_update = now

        for i in range(self.n_channels):
            vset = self._vset[i]
            vmon = self._vmon[i]
            diff = vset - vmon
            if abs(diff) > 0.1:
                step = self.ramp_rate * dt
                if diff > 0:
                    vmon = min(vset, vmon + step)
                else:
                    vmon = max(vset, vmon - step)
            self._vmon[i] = vmon

    def _should_inject_error(self) -> bool:
        return random.random() < self._transient_error_rate
