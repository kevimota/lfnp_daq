"""Unified scan task for multi-hardware experiments.

Uses ExperimentScanner to coordinate HV, VME modules, and digitizers
with hierarchical ROOT output.
"""

import asyncio
import logging
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from ..tasks import Task, TaskContext
from ..scanner import ExperimentScanner, HVTripError
from ...hardware.power import ps_sessions

logger = logging.getLogger(__name__)


class UnifiedScanParams(BaseModel):
    """Parameters for unified scan task."""
    voltage_points: list[float] = Field(description="Voltage setpoints for each scan point")
    trigger_mode: str = Field(default="external", description="Trigger mode: 'external' or 'software'")
    triggers_per_point: int = Field(default=1000, description="Number of triggers per voltage point")
    hv_monitoring_rate_hz: float = Field(default=1.0, description="HV monitoring rate in Hz")
    autosave_interval_events: int = Field(default=100, description="AutoSave every N events")
    autosave_interval_seconds: int = Field(default=30, description="AutoSave every N seconds")
    env_correction_mode: str = Field(
        default="active", pattern="^(off|dry_run|active)$"
    )


class UnifiedScanTask(Task):
    """Unified scan task using ExperimentScanner."""

    @classmethod
    def param_schema(cls) -> type[UnifiedScanParams]:
        return UnifiedScanParams

    def resource_keys(self) -> set[tuple]:
        """Return resource keys for this scan."""
        params = UnifiedScanParams(**self.params)
        keys = set()

        # Get experiment from context to determine resources
        # For now, we'll lock all detectors and modules
        # In practice, this should be determined from the experiment definition
        keys.add(("scan", "all"))

        return keys

    async def execute(self, context: TaskContext) -> dict:
        """Execute the unified scan."""
        params = UnifiedScanParams(**self.params)

        experiment = context.hardware_handles.get("experiment")
        if not experiment:
            raise ValueError("No experiment definition in context")

        output_dir = Path(context.data_path)
        output_dir.mkdir(parents=True, exist_ok=True)

        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot configure task from {context.task_fsm.state}")

        try:
            if context.hardware_handles.get("ps_interfaces") is not None:
                ps_interfaces = context.hardware_handles["ps_interfaces"]
                hv_channels = context.hardware_handles.get("hv_channels")
            else:
                ps_interfaces, hv_channels = await self._init_ps_interfaces(experiment)
            vme_modules = context.hardware_handles.get("vme_modules")
            if vme_modules is None:
                vme_modules = await self._init_vme_modules(experiment)
            digitizers = context.hardware_handles.get("digitizers")
            if digitizers is None:
                digitizers = await self._init_digitizers(experiment)
            correction_channels = context.hardware_handles.get("correction_channels")
            if (
                params.env_correction_mode != "off"
                and correction_channels is None
                and any(
                    getattr(det, "correction", None) is not None
                    for det in getattr(experiment, "detectors", [])
                )
            ):
                correction_channels = await self._init_correction_channels(experiment)

            scanner = ExperimentScanner(
                experiment=experiment,
                ps_interfaces=ps_interfaces,
                vme_modules=vme_modules,
                digitizers=digitizers,
                output_dir=output_dir,
                trigger_mode=params.trigger_mode,
                triggers_per_point=params.triggers_per_point,
                hv_monitoring_rate_hz=params.hv_monitoring_rate_hz,
                autosave_interval_events=params.autosave_interval_events,
                autosave_interval_seconds=params.autosave_interval_seconds,
                scan_id=context.task_run_id,
                hv_channels=hv_channels,
                env_correction_mode=params.env_correction_mode,
                correction_channels=correction_channels,
                sensor_reader=context.hardware_handles.get("sensor_reader"),
                now_fn=context.hardware_handles.get("now_fn"),
                monotonic_fn=context.hardware_handles.get("monotonic_fn"),
                broadcaster=context.broadcaster,
                workflow_run_id=context.workflow_run_id,
                persist_db=bool(context.hardware_handles.get("persist_db")),
                notifier=context.hardware_handles.get("notifier"),
                experiment_id=context.hardware_handles.get("experiment_id"),
            )
            context.hardware_handles["scanner"] = scanner

            context.task_fsm.wait()
            context.task_fsm.acquire()
            with ps_sessions(ps_interfaces):
                path = await scanner.run(params.voltage_points)
            if scanner.stopped:
                context.task_fsm.stop()
                return {
                    "success": False,
                    "stopped": True,
                    "message": "Scan stopped",
                    "data_path": str(path),
                }
            context.task_fsm.finish()
            return {
                "success": True,
                "message": "Scan completed successfully",
                "data_path": str(path),
            }

        except HVTripError as e:
            logger.error(f"HV trip during scan: {e}", exc_info=True)
            context.task_fsm.trip(str(e))
            return {
                "success": False,
                "tripped": True,
                "error": str(e),
            }
        except Exception as e:
            logger.error(f"Scan failed: {e}", exc_info=True)
            context.task_fsm.fail(str(e))
            return {
                "success": False,
                "error": str(e),
            }

    async def _init_ps_interfaces(self, experiment) -> tuple[dict, list[tuple[int, int, int]]]:
        """Initialize power supplies and HV channels referenced by experiment detectors."""
        from .hardware_init import init_ps_interfaces

        return await init_ps_interfaces(experiment)

    async def _init_vme_modules(self, experiment) -> dict:
        """Initialize and configure VME modules from experiment definition."""
        from .hardware_init import init_vme_modules

        return await init_vme_modules(experiment)

    async def _init_digitizers(self, experiment) -> dict:
        """Initialize digitizers from experiment definition."""
        from .hardware_init import init_digitizers

        return await init_digitizers(experiment)

    async def _init_correction_channels(self, experiment) -> list:
        """Initialize environmental-correction HV channels from experiment definition."""
        from .hardware_init import init_correction_channels

        return await init_correction_channels(experiment)
