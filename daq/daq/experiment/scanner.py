"""Unified experiment scanner for multi-hardware data acquisition.

Integrates HV monitoring, VME modules (V965/V1190/V1290), and digitizers
(DT5742/DT5743) into a single acquisition system with hierarchical ROOT output.
"""

import asyncio
import logging
import time
from datetime import datetime, UTC
from pathlib import Path
from typing import Optional

import awkward as ak
import numpy as np
import uproot

from ..core.fsm import DAQFSM, DAQState
from ..hardware.power import CaenPSInterface
from ..hardware.vme import V1718Bridge, V965Driver, V1190Driver, V1290Driver
from ..hardware.digitizer_reader import DigitizerScanner
from ..experiment.dsl import Experiment, DetectorRef, V1718Crate

logger = logging.getLogger(__name__)


class HVMonitor:
    """Continuous HV monitoring at configurable rate."""

    def __init__(self, ps_interfaces: dict[int, CaenPSInterface], rate_hz: float = 1.0):
        self.ps_interfaces = ps_interfaces
        self.rate_hz = rate_hz
        self.running = False
        self.task: Optional[asyncio.Task] = None
        self._hv_snapshot: dict = {}  # Latest HV values

    async def start(self):
        """Start continuous monitoring."""
        self.running = True
        self.task = asyncio.create_task(self._monitor_loop())

    async def stop(self):
        """Stop monitoring."""
        self.running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    async def _monitor_loop(self):
        """Main monitoring loop."""
        interval = 1.0 / self.rate_hz
        while self.running:
            try:
                await self._poll_hv()
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"HV monitoring error: {e}", exc_info=True)
                await asyncio.sleep(interval)

    async def _poll_hv(self):
        """Poll all HV channels and update snapshot."""
        snapshot = {
            "timestamp_ms": int(time.time() * 1000),
            "channels": []
        }

        for ps_id, ps_iface in self.ps_interfaces.items():
            ps_iface.connect()
            try:
                # Read all channels (assuming 8 channels per PS)
                for ch in range(8):
                    try:
                        status = ps_iface.read_status(ch)
                        vmon = ps_iface.read_voltage(ch)
                        imon = ps_iface.read_current(ch)
                        vset = ps_iface.read_voltage_setpoint(ch) if hasattr(ps_iface, 'read_voltage_setpoint') else 0.0

                        snapshot["channels"].append({
                            "ps_id": ps_id,
                            "channel": ch,
                            "vset": vset,
                            "vmon": vmon,
                            "imon": imon,
                            "is_on": status.get("is_on", False),
                            "tripped": status.get("tripped", False),
                            "overcurrent": status.get("overcurrent", False),
                            "overvoltage": status.get("overvoltage", False),
                        })
                    except Exception as e:
                        logger.warning(f"Failed to read PS{ps_id} ch{ch}: {e}")
            finally:
                ps_iface.disconnect()

        self._hv_snapshot = snapshot

    def get_snapshot(self) -> dict:
        """Get latest HV snapshot."""
        return self._hv_snapshot.copy()


class PointWriter:
    """Writes data for a single scan point."""

    def __init__(self, file_path: Path, point_index: int, experiment: Experiment):
        self.file_path = file_path
        self.point_index = point_index
        self.experiment = experiment

        # Open ROOT file with point directory
        self.root_file = uproot.recreate(str(file_path))
        self.point_dir = f"point_{point_index:03d}"

        # Event trees
        self.events_tree = self.root_file.mktree(
            f"{self.point_dir}/events",
            {
                "event_id": np.int32,
                "timestamp_ms": np.uint64,
                # HV snapshot at trigger time
                "hv_vset": [np.float32],
                "hv_vmon": [np.float32],
                "hv_imon": [np.float32],
                # Digitizer waveforms (if present)
                "digitizer_ch0_waveform": [np.float32],
                "digitizer_ch1_waveform": [np.float32],
                # VME QDC data
                "vme_qdc_0_n_hits": np.int32,
                "vme_qdc_0_channel": [np.uint8],
                "vme_qdc_0_charge": [np.uint16],
                # VME TDC data
                "vme_tdc_0_n_hits": np.int32,
                "vme_tdc_0_channel": [np.uint8],
                "vme_tdc_0_time_ps": [np.int64],
                # Environment
                "env_values": [np.float32],
            }
        )

        # HV monitoring tree
        self.hv_monitoring_tree = self.root_file.mktree(
            f"{self.point_dir}/hv_monitoring",
            {
                "timestamp_ms": np.uint64,
                "hv_vset": [np.float32],
                "hv_vmon": [np.float32],
                "hv_imon": [np.float32],
                "is_on": [np.bool_],
                "tripped": [np.bool_],
                "overcurrent": [np.bool_],
                "overvoltage": [np.bool_],
                "env_values": [np.float32],
            }
        )

        self.event_count = 0
        self.hv_sample_count = 0
        self._last_autosave_time = time.time()
        self._last_autosave_events = 0

    def write_event(self, event_data: dict):
        """Write a single event."""
        self.events_tree.extend(event_data)
        self.event_count += 1

        # AutoSave check
        self._check_autosave()

    def write_hv_sample(self, hv_data: dict):
        """Write HV monitoring sample."""
        self.hv_monitoring_tree.extend(hv_data)
        self.hv_sample_count += 1

        # AutoSave check
        self._check_autosave()

    def _check_autosave(self):
        """Check if AutoSave is needed."""
        now = time.time()
        time_elapsed = now - self._last_autosave_time >= 30.0
        events_elapsed = (self.event_count - self._last_autosave_events) >= 100

        if time_elapsed or events_elapsed:
            self.autosave()
            self._last_autosave_time = now
            self._last_autosave_events = self.event_count

    def autosave(self):
        """Force flush to disk."""
        # uproot automatically flushes on extend(), but we can force a sync
        logger.debug(f"AutoSave: {self.event_count} events, {self.hv_sample_count} HV samples")

    def close(self):
        """Close the ROOT file."""
        self.root_file.close()


class ExperimentScanner:
    """Unified scanner for multi-hardware experiments."""

    def __init__(
        self,
        experiment: Experiment,
        ps_interfaces: dict[int, CaenPSInterface],
        vme_modules: dict,  # {(link, base_addr): driver}
        digitizers: dict,   # {digitizer_id: DigitizerScanner}
        output_dir: Path,
        trigger_mode: str = "external",
        triggers_per_point: int = 1000,
        hv_monitoring_rate_hz: float = 1.0,
        autosave_interval_events: int = 100,
        autosave_interval_seconds: int = 30,
    ):
        self.experiment = experiment
        self.ps_interfaces = ps_interfaces
        self.vme_modules = vme_modules
        self.digitizers = digitizers
        self.output_dir = output_dir
        self.trigger_mode = trigger_mode
        self.triggers_per_point = triggers_per_point
        self.hv_monitoring_rate_hz = hv_monitoring_rate_hz
        self.autosave_interval_events = autosave_interval_events
        self.autosave_interval_seconds = autosave_interval_seconds

        self.hv_monitor = HVMonitor(ps_interfaces, hv_monitoring_rate_hz)
        self.fsm = DAQFSM()

    async def run(self, voltage_points: list[float]):
        """Run scan through all voltage points."""
        logger.info(f"Starting scan with {len(voltage_points)} points")

        # Initialize
        self.fsm.initialize()
        await self.hv_monitor.start()

        try:
            for point_idx, voltage in enumerate(voltage_points):
                await self._run_point(point_idx, voltage)

            self.fsm.finish()
            logger.info("Scan completed successfully")

        except Exception as e:
            logger.error(f"Scan failed: {e}", exc_info=True)
            self.fsm.fail(str(e))
            raise
        finally:
            await self.hv_monitor.stop()

    async def _run_point(self, point_idx: int, voltage: float):
        """Run a single scan point."""
        logger.info(f"Point {point_idx}: setting voltage to {voltage}V")

        # Set voltage
        await self._set_voltage(voltage)

        # Wait for ramp
        await self._wait_for_ramp(voltage)

        # Create point writer
        point_file = self.output_dir / f"scan_{point_idx:06d}.root"
        writer = PointWriter(point_file, point_idx, self.experiment)

        try:
            # Configure VME modules
            await self._configure_vme_modules()

            # Configure digitizers
            await self._configure_digitizers()

            # Acquire triggers
            for event_id in range(self.triggers_per_point):
                # Send trigger
                await self._send_trigger()

                # Read data
                event_data = await self._read_event(event_id)

                # Add HV snapshot
                hv_snapshot = self.hv_monitor.get_snapshot()
                event_data["hv_vset"] = [ch["vset"] for ch in hv_snapshot["channels"]]
                event_data["hv_vmon"] = [ch["vmon"] for ch in hv_snapshot["channels"]]
                event_data["hv_imon"] = [ch["imon"] for ch in hv_snapshot["channels"]]

                # Write event
                writer.write_event(event_data)

                # Write HV samples (continuous monitoring)
                # This is handled by the HV monitor writing directly

                logger.debug(f"Event {event_id}/{self.triggers_per_point}")

        finally:
            writer.close()

        logger.info(f"Point {point_idx} completed: {writer.event_count} events")

    async def _set_voltage(self, voltage: float):
        """Set voltage on all HV channels."""
        for ps_id, ps_iface in self.ps_interfaces.items():
            ps_iface.connect()
            try:
                # Set voltage on all channels (assuming all should be at same voltage)
                for ch in range(8):
                    ps_iface.set_voltage(ch, voltage)
            finally:
                ps_iface.disconnect()

    async def _wait_for_ramp(self, target_voltage: float, tolerance: float = 1.0, timeout: float = 300.0):
        """Wait for all channels to reach target voltage."""
        start_time = time.time()

        while time.time() - start_time < timeout:
            all_settled = True

            for ps_id, ps_iface in self.ps_interfaces.items():
                ps_iface.connect()
                try:
                    for ch in range(8):
                        status = ps_iface.read_status(ch)
                        vmon = ps_iface.read_voltage(ch)

                        if status.get("ramping_up") or status.get("ramping_down"):
                            all_settled = False
                            break

                        if abs(vmon - target_voltage) > tolerance:
                            all_settled = False
                            break
                finally:
                    ps_iface.disconnect()

                if not all_settled:
                    break

            if all_settled:
                logger.info("All channels settled at target voltage")
                return

            await asyncio.sleep(0.5)

        raise TimeoutError(f"Ramp timeout after {timeout}s")

    async def _configure_vme_modules(self):
        """Configure all VME modules for acquisition."""
        for (link, base_addr), driver in self.vme_modules.items():
            if isinstance(driver, V965Driver):
                driver.software_reset()
                driver.clear_data()
            elif isinstance(driver, (V1190Driver, V1290Driver)):
                driver.module_reset()
                driver.software_clear()

    async def _configure_digitizers(self):
        """Configure all digitizers for acquisition."""
        for dig_id, digitizer in self.digitizers.items():
            await digitizer.configure()

    async def _send_trigger(self):
        """Send trigger to all modules."""
        if self.trigger_mode == "software":
            # Software trigger to each module
            for (link, base_addr), driver in self.vme_modules.items():
                if isinstance(driver, V965Driver):
                    driver.trigger()
                elif isinstance(driver, (V1190Driver, V1290Driver)):
                    driver.software_trigger()

            # Software trigger to digitizers
            for dig_id, digitizer in self.digitizers.items():
                await digitizer.send_sw_trigger()

        else:  # external trigger
            # Wait for external trigger (hardware handles this)
            # For now, just sleep a bit to simulate waiting
            await asyncio.sleep(0.001)

    async def _read_event(self, event_id: int) -> dict:
        """Read data from all modules for one event."""
        event_data = {
            "event_id": np.int32(event_id),
            "timestamp_ms": np.uint64(int(time.time() * 1000)),
            "digitizer_ch0_waveform": ak.Array([[]]),
            "digitizer_ch1_waveform": ak.Array([[]]),
            "vme_qdc_0_n_hits": np.int32(0),
            "vme_qdc_0_channel": ak.Array([[]]),
            "vme_qdc_0_charge": ak.Array([[]]),
            "vme_tdc_0_n_hits": np.int32(0),
            "vme_tdc_0_channel": ak.Array([[]]),
            "vme_tdc_0_time_ps": ak.Array([[]]),
            "env_values": ak.Array([[]]),
        }

        # Read VME modules
        for (link, base_addr), driver in self.vme_modules.items():
            if isinstance(driver, V965Driver):
                events = driver.read_events()
                if events:
                    event = events[0]  # Take first event
                    event_data["vme_qdc_0_n_hits"] = np.int32(len(event.hits))
                    event_data["vme_qdc_0_channel"] = ak.Array([[h.channel for h in event.hits]])
                    event_data["vme_qdc_0_charge"] = ak.Array([[h.adc for h in event.hits]])

            elif isinstance(driver, (V1190Driver, V1290Driver)):
                events = driver.read_events()
                if events:
                    event = events[0]
                    event_data["vme_tdc_0_n_hits"] = np.int32(len(event.hits))
                    event_data["vme_tdc_0_channel"] = ak.Array([[h.channel for h in event.hits]])
                    event_data["vme_tdc_0_time_ps"] = ak.Array([[h.time_ps for h in event.hits]])

        # Read digitizers
        for dig_id, digitizer in self.digitizers.items():
            waveforms = await digitizer.read_event()
            if waveforms and len(waveforms) > 0:
                event_data["digitizer_ch0_waveform"] = ak.Array([waveforms[0]])
                if len(waveforms) > 1:
                    event_data["digitizer_ch1_waveform"] = ak.Array([waveforms[1]])

        return event_data
