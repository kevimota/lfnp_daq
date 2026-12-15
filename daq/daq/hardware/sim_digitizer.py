"""Simulated CAEN digitizer for testing."""

import asyncio
import time
import random
import numpy as np
from pathlib import Path


class SimDigitizer:
    """Simulated CAEN digitizer generating synthetic waveforms."""

    def __init__(self, model: int = 27, n_channels: int = 8):
        """Initialize simulated digitizer.

        Args:
            model: Board model (27 for DT5743, 18 for DT5742)
            n_channels: Number of channels
        """
        self.model = model
        self.n_channels = n_channels
        self.n_groups = 2 if model == 18 else 1
        self.channels_per_group = n_channels // self.n_groups
        self.record_length = 1024
        self.sampling_frequency = 1e9

        self._events: list[int] = []
        self._timestamps: list[float] = []
        self._waveforms: list[list] = []
        self._event_cursor = 0
        self._collected = 0
        self.sw_triggers = 0

    async def open(self) -> None:
        """Simulate opening digitizer."""
        pass

    async def close(self) -> None:
        """Simulate closing digitizer."""
        pass

    async def configure(self, config: dict) -> None:
        """Simulate digitizer configuration."""
        self.record_length = config.get("record_length", 1024)

    async def begin_point(self, run_dir: str, point_index: int, config: dict, point_config: list, run_id: int) -> None:
        """Start a new acquisition point."""
        self._events = []
        self._timestamps = []
        self._waveforms = []
        self._event_cursor = 0
        self._collected = 0

    async def send_sw_trigger(self) -> None:
        """Simulate a software trigger."""
        self.sw_triggers += 1

    async def read_event(self):
        """Return the next acquired event's waveforms."""
        if self._event_cursor >= len(self._waveforms):
            await self.step()
        if self._event_cursor >= len(self._waveforms):
            return []
        waveforms = self._waveforms[self._event_cursor]
        self._event_cursor += 1
        return waveforms

    async def end_point(self) -> None:
        """End current acquisition point."""
        pass

    async def step(self) -> dict:
        """Generate one acquisition step with synthetic events."""
        # Generate 1-5 events per step
        n_events = random.randint(1, 5)

        for _ in range(n_events):
            # Generate timestamp
            timestamp = time.time()
            self._timestamps.append(timestamp)

            # Generate waveforms for each channel
            waveforms = []
            for ch in range(self.n_channels):
                # Baseline noise
                waveform = np.random.normal(0, 0.01, self.record_length)

                # Add pulse at random position
                pulse_pos = random.randint(100, self.record_length - 100)
                pulse_height = random.uniform(0.5, 1.0)
                pulse_width = random.randint(10, 30)

                # Simple Gaussian pulse
                for i in range(max(0, pulse_pos - pulse_width), min(self.record_length, pulse_pos + pulse_width)):
                    waveform[i] += pulse_height * np.exp(-((i - pulse_pos) ** 2) / (2 * pulse_width ** 2))

                waveforms.append(waveform)

            self._waveforms.append(waveforms)
            self._events.append(self._collected)
            self._collected += 1

        return {
            "collected": self._collected,
            "goal_collected": self._collected,
            "target": 100,
            "random_collected": self._collected,
            "count_physical_only": False,
        }

    @property
    def collected(self) -> int:
        return self._collected

    @property
    def goal_collected(self) -> int:
        return self._collected

    @property
    def random_collected(self) -> int:
        return self._collected

    @property
    def count_physical_only(self) -> bool:
        return False

    @property
    def enabled_channels(self) -> list:
        return list(range(self.n_channels))
