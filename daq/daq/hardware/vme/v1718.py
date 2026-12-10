"""V1718 / VX1718 USB-VME bridge driver.

Thin, module-oriented wrapper around ``caen_libs.caenvme``: cycles use a
module base address, while the bridge's own registers and front-panel
features (pulsers, scaler, I/O mux, location monitor) are exposed directly.
"""

import logging
from typing import Sequence

from caen_libs.caenvme import (
    AddressModifiers as AM,
    ArbiterTypes,
    BoardType,
    BusReqLevels,
    ContinuosRun,
    DataWidth as DW,
    Device,
    IOSources,
    IRQLevels,
    IOPolarity,
    InputSelect,
    LEDPolarity,
    OutputSelect,
    PulserSelect,
    ReleaseTypes,
    RequesterTypes,
    ScalerMode,
    ScalerSource,
    TimeUnits,
    VMETimeouts,
)

_LOG = logging.getLogger("daq.vme")

_STATUS_BITS = {
    "sysres": 0x0001,
    "sysctrl": 0x0002,
    "dtack": 0x0010,
    "berr": 0x0020,
    "dip0": 0x0100,
    "dip1": 0x0200,
    "dip2": 0x0400,
    "dip3": 0x0800,
    "dip4": 0x1000,
    "usb_high_speed": 0x8000,
}


class V1718Bridge:
    """Open a V1718 USB link and drive one VME crate.

    Address modifiers default to A32 user access (the mode used by the V965,
    V1190 and V1290); pass ``am_*`` to use A24 or supervisory cycles.
    """

    def __init__(
        self,
        link: int = 0,
        *,
        am_data: AM = AM.A32_U_DATA,
        am_blt: AM = AM.A32_U_BLT,
        am_mblt: AM = AM.A32_U_MBLT,
    ):
        self.link = int(link)
        self.device: Device | None = None
        self.am_data = am_data
        self.am_blt = am_blt
        self.am_mblt = am_mblt

    # ── lifecycle ───────────────────────────────────────────────

    def open(self) -> "V1718Bridge":
        if self.device is None:
            self.device = Device.open(BoardType.V1718, self.link)
            _LOG.info("V1718 link %s opened (fw=%s)", self.link, self.fw_release())
        return self

    def close(self) -> None:
        if self.device is not None:
            self.device.close()
            self.device = None

    def __enter__(self) -> "V1718Bridge":
        return self.open()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _dev(self) -> Device:
        if self.device is None:
            raise RuntimeError("V1718 bridge is not open")
        return self.device

    def fw_release(self) -> str:
        return self._dev().board_fw_release()

    def driver_release(self) -> str:
        return self._dev().driver_release()

    # ── VME bus cycles ──────────────────────────────────────────

    def read16(self, addr: int) -> int:
        return self._dev().read_cycle(addr, self.am_data, DW.D16)

    def read32(self, addr: int) -> int:
        return self._dev().read_cycle(addr, self.am_data, DW.D32)

    def write16(self, addr: int, value: int) -> None:
        self._dev().write_cycle(addr, value & 0xFFFF, self.am_data, DW.D16)

    def write32(self, addr: int, value: int) -> None:
        self._dev().write_cycle(addr, value & 0xFFFFFFFF, self.am_data, DW.D32)

    def rmw16(self, addr: int, value: int) -> int:
        return self._dev().rmw_scycle(addr, value, self.am_data, DW.D16)

    def read_many(
        self, addrs: Sequence[int], widths: Sequence[DW] | None = None
    ) -> list[int]:
        widths = widths or [DW.D16] * len(addrs)
        return self._dev().multi_read(addrs, [self.am_data] * len(addrs), widths)

    def write_many(
        self, addrs: Sequence[int], values: Sequence[int], widths: Sequence[DW] | None = None
    ) -> None:
        widths = widths or [DW.D16] * len(addrs)
        self._dev().multi_write(addrs, values, [self.am_data] * len(addrs), widths)

    def blt_read(self, addr: int, n_words: int, *, fifo: bool = True, mblt: bool = False) -> list[int]:
        """Read ``n_words`` 32-bit words; BERR at end-of-data is not an error."""
        dev = self._dev()
        size = n_words * 4
        if mblt:
            result = (
                dev.fifo_mblt_read_cycle(addr, size, self.am_mblt)
                if fifo
                else dev.mblt_read_cycle(addr, size, self.am_mblt)
            )
        else:
            result = (
                dev.fifo_blt_read_cycle(addr, size, self.am_blt, DW.D32)
                if fifo
                else dev.blt_read_cycle(addr, size, self.am_blt, DW.D32)
            )
        data = result.data
        n = len(data) // 4
        return [int.from_bytes(data[4 * i : 4 * i + 4], "little") for i in range(n)]

    def blt_write(self, addr: int, words: Sequence[int], *, mblt: bool = False) -> int:
        data = b"".join(int(w).to_bytes(4, "little") for w in words)
        dev = self._dev()
        if mblt:
            return dev.mblt_write_cycle(addr, data, self.am_mblt)
        return dev.blt_write_cycle(addr, data, self.am_blt, DW.D32)

    def ado_cycle(self, addr: int, *, handshake: bool = False) -> None:
        dev = self._dev()
        (dev.adoh_cycle if handshake else dev.ado_cycle)(addr, self.am_data)

    # ── bus settings ────────────────────────────────────────────

    def system_reset(self) -> None:
        self._dev().system_reset()

    def read_status(self) -> dict[str, bool]:
        value = self._dev().read_register(0x00)
        return {name: bool(value & mask) for name, mask in _STATUS_BITS.items()}

    def read_rotary_switches(self) -> int:
        """VME base address rotary switches (internal register 0x36, D16)."""
        return self._dev().read_register(0x36) & 0xFFFF

    def set_arbiter(self, value: ArbiterTypes) -> None:
        self._dev().set_arbiter_type(value)

    def get_arbiter(self) -> ArbiterTypes:
        return self._dev().get_arbiter_type()

    def set_requester(self, value: RequesterTypes) -> None:
        self._dev().set_requester_type(value)

    def get_requester(self) -> RequesterTypes:
        return self._dev().get_requester_type()

    def set_release(self, value: ReleaseTypes) -> None:
        self._dev().set_release_type(value)

    def get_release(self) -> ReleaseTypes | None:
        # caen-libs 3.3.0 requires a value argument that the C API ignores.
        try:
            return self._dev().get_release_type(ReleaseTypes.RWD)
        except TypeError:
            return None

    def set_bus_req_level(self, value: BusReqLevels) -> None:
        self._dev().set_bus_req_level(value)

    def get_bus_req_level(self) -> BusReqLevels:
        return self._dev().get_bus_req_level()

    def set_timeout(self, value: VMETimeouts) -> None:
        self._dev().set_timeout(value)

    def get_timeout(self) -> VMETimeouts:
        return self._dev().get_timeout()

    def set_fifo_mode(self, enabled: bool) -> None:
        self._dev().set_fifo_mode(0 if enabled else 1)

    def get_fifo_mode(self) -> bool:
        return self._dev().get_fifo_mode() == 0

    # ── internal registers & front-panel I/O ───────────────────

    def read_register(self, reg: int) -> int:
        return self._dev().read_register(reg)

    def write_register(self, reg: int, value: int) -> None:
        self._dev().write_register(reg, value)

    def configure_output(
        self,
        out: OutputSelect,
        polarity: IOPolarity = IOPolarity.DIRECT,
        led: LEDPolarity = LEDPolarity.ACTIVE_HIGH,
        source: IOSources = IOSources.MANUAL_SW,
    ) -> None:
        self._dev().set_output_conf(out, polarity, led, source)

    def get_output_conf(self, out: OutputSelect):
        return self._dev().get_output_conf(out)

    def configure_input(
        self,
        inp: InputSelect,
        polarity: IOPolarity = IOPolarity.DIRECT,
        led: LEDPolarity = LEDPolarity.ACTIVE_HIGH,
    ) -> None:
        self._dev().set_input_conf(inp, polarity, led)

    def get_input_conf(self, inp: InputSelect):
        return self._dev().get_input_conf(inp)

    def set_output_lines(self, mask: int) -> None:
        self._dev().set_output_register(mask)

    def clear_output_lines(self, mask: int) -> None:
        self._dev().clear_output_register(mask)

    def pulse_output_lines(self, mask: int) -> None:
        self._dev().pulse_output_register(mask)

    def read_input_lines(self) -> int:
        return self.read_register(0x08)

    # ── pulsers ─────────────────────────────────────────────────

    def configure_pulser(
        self,
        pulser: PulserSelect,
        period: int,
        width: int,
        unit: TimeUnits,
        n_pulses: int = 0,
        start: IOSources = IOSources.MANUAL_SW,
        reset: IOSources = IOSources.MANUAL_SW,
    ) -> None:
        self._dev().set_pulser_conf(pulser, period, width, unit, n_pulses, start, reset)

    def get_pulser(self, pulser: PulserSelect):
        return self._dev().get_pulser_conf(pulser)

    def start_pulser(self, pulser: PulserSelect) -> None:
        self._dev().start_pulser(pulser)

    def stop_pulser(self, pulser: PulserSelect) -> None:
        self._dev().stop_pulser(pulser)

    # ── scaler ──────────────────────────────────────────────────

    def configure_scaler(
        self,
        limit: int = 1023,
        auto_reset: bool = False,
        hit: IOSources = IOSources.MANUAL_SW,
        gate: IOSources = IOSources.MANUAL_SW,
        reset: IOSources = IOSources.MANUAL_SW,
    ) -> None:
        # CAENVMELib writes mux bit 10=0 for cvInputSrc0, but the V1718
        # manual defines bit 10=1 as Input 0; cvCoincidence sets that bit.
        dev_hit = IOSources.COINCIDENCE if hit == IOSources.INPUT_SRC_0 else hit
        self._dev().set_scaler_conf(limit, int(auto_reset), dev_hit, gate, reset)

    def get_scaler(self):
        limit, auto, hit, gate, reset = self._dev().get_scaler_conf()
        if hit == IOSources.COINCIDENCE:
            hit = IOSources.INPUT_SRC_0
        return limit, auto, hit, gate, reset

    def read_scaler_count(self) -> int:
        return self.read_register(0x1D)

    def reset_scaler_count(self) -> None:
        self._dev().reset_scaler_count()

    def enable_scaler_gate(self) -> None:
        self._dev().enable_scaler_gate()

    def disable_scaler_gate(self) -> None:
        self._dev().disable_scaler_gate()

    def scaler_sw_start(self) -> None:
        self._dev().set_scaler_sw_start()

    def scaler_sw_stop(self) -> None:
        self._dev().set_scaler_sw_stop()

    def scaler_sw_reset(self) -> None:
        self._dev().set_scaler_sw_reset()

    def set_scaler_mode(self, mode: ScalerMode) -> None:
        self._dev().set_scaler_mode(mode)

    def get_scaler_mode(self) -> ScalerMode:
        return self._dev().get_scaler_mode()

    def set_scaler_source(self, source: ScalerSource, *, gate: bool = False, clear: bool = False, start: bool = False) -> None:
        dev = self._dev()
        if gate:
            dev.set_scaler_gate_source(source)
        elif clear:
            dev.set_scaler_clear_source(source)
        elif start:
            dev.set_scaler_start_source(source)
        else:
            dev.set_scaler_input_source(source)

    def set_scaler_continuous_run(self, value: ContinuosRun) -> None:
        self._dev().set_scaler_continuous_run(value)

    def set_scaler_max_hits(self, value: int) -> None:
        self._dev().set_scaler_max_hits(value)

    def set_scaler_dwell_time(self, value: int) -> None:
        self._dev().set_scaler_dwell_time(value)

    # ── location monitor, interrupts, display ──────────────────

    def set_location_monitor(
        self,
        addr: int,
        am: AM = AM.A32_U_DATA,
        *,
        write: bool = True,
        lword: bool = True,
        iack: bool = False,
    ) -> None:
        """Fire LM_OUT when a VME cycle matches addr/AM/direction/width."""
        self._dev().set_location_monitor(addr, am, int(write), int(lword), int(iack))

    def read_display(self):
        return self._dev().read_display()

    def irq_check(self) -> IRQLevels:
        return self._dev().irq_check()

    def irq_enable(self, mask: IRQLevels) -> None:
        self._dev().irq_enable(mask)

    def irq_disable(self, mask: IRQLevels) -> None:
        self._dev().irq_disable(mask)

    def irq_wait(self, mask: IRQLevels, timeout_ms: int) -> None:
        self._dev().irq_wait(mask, timeout_ms)

    def iack_cycle(self, level: IRQLevels, width: DW = DW.D16) -> int:
        return self._dev().iack_cycle(level, width)

    # ── convenience for module drivers ─────────────────────────

    def set_bits(self, addr: int, mask: int) -> None:
        """Write a CAEN Bit Set register (D16)."""
        self.write16(addr, mask)

    def clear_bits(self, addr: int, mask: int) -> None:
        """Write a CAEN Bit Clear register (D16)."""
        self.write16(addr, mask)
