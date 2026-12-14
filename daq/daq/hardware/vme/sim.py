"""Simulated VME hardware for testing without physical devices.

Provides SimV1718Bridge, SimV965, and SimV1x90 that generate valid event
words compatible with the real V965Driver and V1x90Driver decoders.
"""

import random
import time


class SimV1718Bridge:
    """Simulated V1718 USB-VME bridge.

    Provides VME bus cycles (D16/D32/BLT) against simulated VME modules.
    Mirrors the ``V1718Bridge`` interface so the two can be swapped in tests.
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
        for base in self._modules:
            if (address & 0xFF000000) == (base & 0xFF000000):
                return base, address - base
        return address & 0xFF000000, address & 0x00FFFFFF


class SimVME:
    """Base class for simulated VME modules."""

    def __init__(self, base_address: int, n_channels: int):
        self.base_address = base_address
        self.n_channels = n_channels
        self._data_ready = False
        self._event_counter = 0

    def write16(self, offset: int, value: int) -> None:
        pass

    def read16(self, offset: int) -> int:
        return 0

    def write32(self, offset: int, value: int) -> None:
        pass

    def read32(self, offset: int) -> int:
        return 0

    def blt_read(self, offset: int, n_words: int) -> list[int]:
        return []


class SimV965(SimVME):
    """Simulated V965 QDC (dual-range charge-to-digital converter).

    Generates valid V965 binary words with configurable hit patterns.
    Word format is compatible with ``decode_v965()`` in ``v965.py``.
    """

    def __init__(self, base_address: int, model: str = "V965", n_channels: int = 16):
        super().__init__(base_address, n_channels)
        self.model = model
        self.geo = 0
        self._buffer: list[int] = []
        self._hit_probability = 0.3
        self._trigger_count = 0

    def trigger(self) -> None:
        """Simulate a hardware trigger, generating event data."""
        self._buffer = self._generate_event()
        self._data_ready = True
        self._event_counter += 1
        self._trigger_count += 1

    def clear_data(self) -> None:
        self._buffer = []
        self._data_ready = False

    def data_ready(self) -> bool:
        return self._data_ready

    def read32(self, offset: int) -> int:
        """Read one 32-bit word from event buffer."""
        if not self._buffer:
            return 0x60000000  # not-valid (empty buffer) word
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
        if offset == 0x1002:
            self.geo = value & 0x1F

    def set_hit_probability(self, prob: float) -> None:
        self._hit_probability = max(0.0, min(1.0, prob))

    def _generate_event(self) -> list[int]:
        words = []

        # Header word (kind=2)
        header = (0x2 << 24) | (self.geo << 27) | (0x00 << 16)
        words.append(header)

        ch_bits = 4 if self.n_channels == 16 else 3

        for ch in range(self.n_channels):
            if random.random() < self._hit_probability:
                high_range = random.choice([True, False])
                adc = random.randint(0, 0xFFF)
                under_threshold = random.random() < 0.05
                overflow = random.random() < 0.02

                word = (0x0 << 24)  # kind=0 (data)
                word |= (ch & ((1 << ch_bits) - 1)) << 17
                word |= (0 if high_range else 1) << 16
                word |= (1 if under_threshold else 0) << 13
                word |= (1 if overflow else 0) << 12
                word |= adc & 0xFFF
                words.append(word)

        # End of block (kind=4)
        eob = (0x4 << 24) | (self._event_counter & 0xFFFFFF)
        words.append(eob)

        return words


class SimV1x90(SimVME):
    """Simulated V1190/V1290 TDC (time-to-digital converter).

    Generates valid TDC binary words with configurable hit patterns.
    Word format is compatible with ``decode_tdc()`` in ``v1x90.py``.
    """

    def __init__(self, base_address: int, model: str = "V1190A", n_channels: int = 128):
        super().__init__(base_address, n_channels)
        self.model = model
        self.n_tdcs = {"V1190A": 4, "V1190B": 2, "V1290A": 4, "V1290N": 2}[model]
        self.resolution_ps = 100
        self.geo = 0
        self._buffer: list[int] = []
        self._data_ready = False
        self._event_counter = 0
        self._hit_probability = 0.2

    def trigger(self) -> None:
        self._buffer = self._generate_event()
        self._data_ready = True
        self._event_counter += 1

    def clear_data(self) -> None:
        self._buffer = []
        self._data_ready = False

    def data_ready(self) -> bool:
        return self._data_ready

    def read32(self, offset: int) -> int:
        if not self._buffer:
            return 0xF8000000  # Filler (empty)
        word = self._buffer.pop(0)
        if not self._buffer:
            self._data_ready = False
        return word

    def blt_read(self, offset: int, n_words: int) -> list[int]:
        words = self._buffer[:n_words]
        self._buffer = []
        self._data_ready = False
        return words

    def read16(self, offset: int) -> int:
        if offset == 0x1002:  # Status
            return 1 << 15 if self._data_ready else 0
        if offset == 0x101C:  # Event counter
            return self._event_counter & 0xFFFFFFFF
        return 0

    def write16(self, offset: int, value: int) -> None:
        if offset == 0x100E:
            self.geo = value & 0x1F

    def set_hit_probability(self, prob: float) -> None:
        self._hit_probability = max(0.0, min(1.0, prob))

    def _generate_event(self) -> list[int]:
        words = []

        # Global header (top=0b01000)
        header = (0b01000 << 27) | (self.geo & 0x1F) | (self._event_counter << 5)
        words.append(header)

        ch_shift = 19 if self.model.startswith("V1190") else 21
        ch_mask = 0x7F if self.model.startswith("V1190") else 0x1F

        for ch in range(self.n_channels):
            if random.random() < self._hit_probability:
                tdc = 0
                time_ps = random.randint(0, 100000)
                raw = time_ps // self.resolution_ps
                trailing = random.random() < 0.1

                word = (0b000 << 27)
                word |= (ch & ch_mask) << ch_shift
                word |= (1 if trailing else 0) << 26
                word |= raw & 0x7FFFF
                words.append(word)

        # Global trailer (top=0b10000)
        trailer = (0b10000 << 27) | (0 << 24) | (self._event_counter << 5) | 0
        words.append(trailer)

        return words
