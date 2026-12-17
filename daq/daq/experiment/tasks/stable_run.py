"""Stable-run task: indefinite chunked acquisition with pause/resume and disk guards."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from ..stable_run import StableRunScanner
from ..tasks import Task, TaskContext
from ...hardware.power import ps_sessions
from .hardware_init import (
    init_correction_channels,
    init_digitizers,
    init_ps_interfaces,
    init_vme_modules,
)

logger = logging.getLogger(__name__)


class StableRunParams(BaseModel):
    """Parameters for a stable_run task."""

    detectors: Optional[list[str]] = None
    readout_groups: Optional[list[str]] = None
    duration_s: Optional[float] = Field(default=None, gt=0)
    max_events: Optional[int] = Field(default=None, gt=0)
    chunk_duration_s: float = Field(default=3600.0, gt=0)
    max_chunk_events: Optional[int] = Field(default=None, gt=0)
    trigger_mode: str = Field(default="external", pattern="^(external|software)$")
    trigger_rate_hz: Optional[float] = Field(default=None, gt=0)
    hv_monitoring_rate_hz: float = Field(default=1.0, gt=0)
    autosave_interval_events: int = Field(default=100, gt=0)
    autosave_interval_seconds: float = Field(default=30.0, gt=0)
    env_correction_mode: str = Field(
        default="active", pattern="^(off|dry_run|active)$"
    )
    on_exit: str = Field(default="standby", pattern="^(standby|keep|off)$")
    preemptible: bool = Field(
        default=False,
        description="Allow a scheduled calibration break to pause and resume this run",
    )


class StableRunTask(Task):
    """Take stable, indefinite physics data in rotating ROOT chunks."""

    @classmethod
    def param_schema(cls) -> type[StableRunParams]:
        return StableRunParams

    def resource_keys(self) -> set[tuple]:
        return {("scan", "all"), ("stable_run", "all")}

    async def execute(self, context: TaskContext) -> dict:
        params = StableRunParams(**self.params)

        experiment = context.hardware_handles.get("experiment")
        if not experiment:
            raise ValueError("No experiment definition in context")

        output_dir = Path(context.data_path)
        output_dir.mkdir(parents=True, exist_ok=True)

        if not context.task_fsm.configure():
            raise RuntimeError(
                f"Cannot configure task from {context.task_fsm.state}"
            )

        try:
            if context.hardware_handles.get("ps_interfaces") is not None:
                ps_interfaces = context.hardware_handles["ps_interfaces"]
                hv_channels = context.hardware_handles.get("hv_channels")
            else:
                ps_interfaces, hv_channels = await init_ps_interfaces(experiment)
            vme_modules = context.hardware_handles.get("vme_modules")
            if vme_modules is None:
                vme_modules = await init_vme_modules(experiment)
            digitizers = context.hardware_handles.get("digitizers")
            if digitizers is None:
                digitizers = await init_digitizers(experiment)
            correction_channels = context.hardware_handles.get("correction_channels")
            if (
                params.env_correction_mode != "off"
                and correction_channels is None
                and any(
                    getattr(det, "correction", None) is not None
                    for det in getattr(experiment, "detectors", [])
                )
            ):
                correction_channels = await init_correction_channels(experiment)

            scanner = StableRunScanner(
                experiment=experiment,
                ps_interfaces=ps_interfaces,
                vme_modules=vme_modules,
                digitizers=digitizers,
                output_dir=output_dir,
                trigger_mode=params.trigger_mode,
                run_id=context.task_run_id,
                duration_s=params.duration_s,
                max_events=params.max_events,
                chunk_duration_s=params.chunk_duration_s,
                max_chunk_events=params.max_chunk_events,
                hv_monitoring_rate_hz=params.hv_monitoring_rate_hz,
                autosave_interval_events=params.autosave_interval_events,
                autosave_interval_seconds=params.autosave_interval_seconds,
                on_exit=params.on_exit,
                hv_channels=hv_channels,
                task_fsm=context.task_fsm,
                broadcaster=context.broadcaster,
                trigger_rate_hz=params.trigger_rate_hz,
                env_correction_mode=params.env_correction_mode,
                correction_channels=correction_channels,
                sensor_reader=context.hardware_handles.get("sensor_reader"),
                now_fn=context.hardware_handles.get("now_fn"),
                monotonic_fn=context.hardware_handles.get("monotonic_fn"),
                disk_usage_fn=context.hardware_handles.get("disk_usage_fn"),
                disk_warning_fraction=context.hardware_handles.get(
                    "disk_warning_fraction", 0.10
                ),
                disk_critical_fraction=context.hardware_handles.get(
                    "disk_critical_fraction", 0.02
                ),
                disk_critical_min_free_bytes=context.hardware_handles.get(
                    "disk_critical_min_free_bytes", 1 << 30
                ),
                workflow_run_id=context.workflow_run_id,
                persist_db=bool(context.hardware_handles.get("persist_db")),
                notifier=context.hardware_handles.get("notifier"),
                experiment_id=context.hardware_handles.get("experiment_id"),
            )
            context.hardware_handles["scanner"] = scanner

            context.task_fsm.wait()
            context.task_fsm.acquire()
            with ps_sessions(ps_interfaces):
                last_path = await scanner.run()
            manifest = scanner.manifest.data if scanner.manifest else {}
            chunks = [str(path) for path in scanner.chunk_paths]
            manifest_path = (
                str(scanner.manifest.path)
                if scanner.manifest is not None
                else None
            )
            if scanner.stopped:
                context.task_fsm.stop()
                return {
                    "success": False,
                    "stopped": True,
                    "message": "Stable run stopped",
                    "data_path": str(last_path),
                    "chunks": chunks,
                    "manifest_path": manifest_path,
                    "events": manifest.get("total_events", 0),
                }
            context.task_fsm.finish()
            return {
                "success": True,
                "message": "Stable run completed successfully",
                "data_path": str(last_path),
                "chunks": chunks,
                "manifest_path": manifest_path,
                "events": manifest.get("total_events", 0),
            }

        except Exception as exc:
            from ..scanner import HVTripError

            if isinstance(exc, HVTripError):
                logger.error("HV trip during stable run: %s", exc, exc_info=True)
                context.task_fsm.trip(str(exc))
                return {
                    "success": False,
                    "tripped": True,
                    "error": str(exc),
                }
            logger.error("Stable run failed: %s", exc, exc_info=True)
            context.task_fsm.fail(str(exc))
            return {
                "success": False,
                "error": str(exc),
            }
