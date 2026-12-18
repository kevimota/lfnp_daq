"""Scan task: wraps existing CurrentScanner/DigitizerScan as an experiment task.

This provides backward compatibility by reusing the existing scan infrastructure
while integrating it into the experiment workflow system.
"""

import asyncio
import logging
import os
from datetime import datetime, UTC

from pydantic import BaseModel, Field
from typing import Literal, Optional

from ..tasks import Task, TaskContext
from ..fsm import TaskState

# Import existing scan infrastructure
from ...scans import CurrentScanner, DigitizerScan, SCAN_TYPES
from ...core.fsm import DAQFSM
from ...core.data_writer import DataWriter
from ...core.websocket import DataBroadcaster
from ...hardware.power import CaenPSInterface
from ...hardware.digitizer_reader import DigitizerScanner

_LOG = logging.getLogger("daq.experiment.scan")


class ScanParams(BaseModel):
    """Parameters for a scan task."""
    scan_type: Literal["hv_scan", "digitizer_scan"] = Field(
        default="hv_scan",
        description="Scan type: hv_scan measures HV current per point; digitizer_scan also records digitizer waveforms",
    )
    voltage_points: list[list[dict]] = Field(
        default_factory=list,
        description="One entry per scan point; each entry is a list of {slot, channel, voltage} channels",
    )
    wait_time_seconds: int = 30
    sample_interval_seconds: float = 1.0
    number_of_samples: int = 60
    end_voltage: int = 0
    power_supply_id: Optional[int] = None
    digitizer_id: Optional[int] = None
    trigger_mode: Optional[str] = None
    trigger_frequency_hz: Optional[float] = None
    sampling_frequency_hz: Optional[float] = None
    number_of_triggers: Optional[int] = None
    record_length: Optional[int] = None
    post_trigger_size: Optional[int] = None
    dc_offset: Optional[int] = None
    channels: Optional[list[dict]] = None
    fast_trigger_digitizing: Optional[bool] = None
    fast_trigger_threshold: Optional[int] = None
    fast_trigger_dc_offset: Optional[int] = None
    fast_trigger_edge: Optional[str] = None


class ScanTask(Task):
    """Scan task that wraps existing scan functionality."""

    @classmethod
    def param_schema(cls) -> type[ScanParams]:
        return ScanParams

    def resource_keys(self) -> set[tuple]:
        """Return resource keys for this scan."""
        params = ScanParams(**self.params)
        keys = set()

        # HV channels
        if params.power_supply_id and params.voltage_points:
            for point in params.voltage_points:
                for ch in point:
                    keys.add(("ps_channel", params.power_supply_id, ch["slot"], ch["channel"]))

        # Digitizer
        if params.digitizer_id:
            keys.add(("digitizer", params.digitizer_id))

        return keys

    async def execute(self, context: TaskContext) -> dict:
        """Execute the scan using existing CurrentScanner/DigitizerScan."""
        params = ScanParams(**self.params)

        # Create FSM
        fsm = DAQFSM(data_path=context.data_path)
        fsm.initialize()

        # Create data writer
        writer = DataWriter(data_path=context.data_path)

        # Create broadcaster (if available)
        broadcaster = context.broadcaster or DataBroadcaster()

        # Get power interface
        power_interface = None
        if params.power_supply_id:
            # Get power supply from DB and create interface
            from ...core.db import get_session, CaenPS
            from caen_libs._caenhvwrappertypes import SystemType, LinkType

            with get_session() as session:
                ps_row = session.get(CaenPS, params.power_supply_id)
                if not ps_row:
                    raise ValueError(f"Power supply {params.power_supply_id} not found")

                power_interface = CaenPSInterface(
                    SystemType(ps_row.system_type),
                    LinkType(ps_row.link_type),
                    ps_row.arg,
                    ps_row.username,
                    ps_row.password,
                )

        # Get digitizer scanner
        digitizer_scanner = None
        if params.digitizer_id:
            from ...core.db import get_session, CaenDigitizer

            with get_session() as session:
                dig_row = session.get(CaenDigitizer, params.digitizer_id)
                if not dig_row:
                    raise ValueError(f"Digitizer {params.digitizer_id} not found")
                digitizer_scanner = DigitizerScanner(dig_row)

        # Build config dict
        config = {
            "type": params.scan_type,
            "voltage_points": params.voltage_points,
            "wait_time_seconds": params.wait_time_seconds,
            "sample_interval_seconds": params.sample_interval_seconds,
            "number_of_samples": params.number_of_samples,
            "end_voltage": params.end_voltage,
        }

        # Add digitizer config if present
        if params.scan_type == "digitizer_scan":
            config.update({
                "digitizer_id": params.digitizer_id,
                "trigger_mode": params.trigger_mode,
                "trigger_frequency_hz": params.trigger_frequency_hz,
                "sampling_frequency_hz": params.sampling_frequency_hz,
                "number_of_triggers": params.number_of_triggers,
                "record_length": params.record_length,
                "post_trigger_size": params.post_trigger_size,
                "channels": params.channels or [],
                "dc_offset": params.dc_offset,
                "fast_trigger_digitizing": params.fast_trigger_digitizing,
                "fast_trigger_threshold": params.fast_trigger_threshold,
                "fast_trigger_dc_offset": params.fast_trigger_dc_offset,
                "fast_trigger_edge": params.fast_trigger_edge,
            })

        # Create scanner
        scanner_cls = SCAN_TYPES[params.scan_type]
        if params.scan_type == "digitizer_scan":
            scanner = scanner_cls(fsm, power_interface, writer, broadcaster, digitizer=digitizer_scanner)
        else:
            scanner = scanner_cls(fsm, power_interface, writer, broadcaster)

        # Use task_run_id as run_id for backward compatibility
        run_id = self.task_run_id

        # Store scanner in context for pause/stop control
        context.hardware_handles["scanner"] = scanner
        context.hardware_handles["fsm"] = fsm

        # Transition to CONFIGURING
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot transition to CONFIGURING from {context.task_fsm.state}")

        # Run the scan
        try:
            result = await scanner.run_current_scan(config, run_id=run_id)

            # Transition to FINISHED
            if result.get("success"):
                context.task_fsm.finish()
                return {
                    "success": True,
                    "run_id": run_id,
                    "data_path": result.get("data_path"),
                }
            else:
                error = result.get("error", "Unknown error")
                if "Stopped by user" in error:
                    context.task_fsm.stop()
                    return {"success": False, "error": error, "stopped": True}
                else:
                    context.task_fsm.fail(error)
                    return {"success": False, "error": error}

        except Exception as e:
            _LOG.exception("Scan task failed: %s", e)
            context.task_fsm.fail(str(e))
            return {"success": False, "error": str(e)}


# Import FSM and TaskContext for type hints
from ..fsm import TaskFSM
from ..arbiter import ResourceArbiter
from ...core.websocket import DataBroadcaster
