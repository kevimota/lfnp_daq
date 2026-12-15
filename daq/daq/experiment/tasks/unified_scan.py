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

logger = logging.getLogger(__name__)


class UnifiedScanParams(BaseModel):
    """Parameters for unified scan task."""
    voltage_points: list[float] = Field(description="Voltage setpoints for each scan point")
    trigger_mode: str = Field(default="external", description="Trigger mode: 'external' or 'software'")
    triggers_per_point: int = Field(default=1000, description="Number of triggers per voltage point")
    hv_monitoring_rate_hz: float = Field(default=1.0, description="HV monitoring rate in Hz")
    autosave_interval_events: int = Field(default=100, description="AutoSave every N events")
    autosave_interval_seconds: int = Field(default=30, description="AutoSave every N seconds")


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
            )
            context.hardware_handles["scanner"] = scanner

            context.task_fsm.wait()
            context.task_fsm.acquire()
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
        from ...hardware.power import CaenPSInterface
        from ...core.db import get_session, CaenPS, Detector, DetectorChannel
        from sqlmodel import select

        ps_interfaces = {}
        hv_channels: list[tuple[int, int, int]] = []
        seen_channels: set[tuple[int, int, int]] = set()
        with get_session() as session:
            for detector_ref in experiment.detectors:
                detector = session.exec(
                    select(Detector).where(Detector.name == detector_ref.name)
                ).first()
                if not detector:
                    raise ValueError(f"Detector '{detector_ref.name}' not found in database")
                channels = session.exec(
                    select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)
                ).all()
                for channel in channels:
                    if getattr(channel, "kind", "hv") != "hv":
                        continue
                    key = (channel.power_supply_id, channel.slot, channel.channel)
                    if key in seen_channels:
                        continue
                    seen_channels.add(key)
                    hv_channels.append(key)
                    ps_id = channel.power_supply_id
                    if ps_id in ps_interfaces:
                        continue
                    ps = session.get(CaenPS, ps_id)
                    if not ps:
                        raise ValueError(f"Power supply {ps_id} not found in database")
                    ps_interfaces[ps_id] = CaenPSInterface(
                        ps.system_type, ps.link_type, ps.arg, ps.username, ps.password
                    )
        return ps_interfaces, hv_channels

    async def _init_vme_modules(self, experiment) -> dict:
        """Initialize and configure VME modules from experiment definition."""
        from ...hardware.vme.v1718 import V1718Bridge
        from ...hardware.vme.v965 import V965Driver
        from ...hardware.vme.v1x90 import V1190Driver, V1290Driver

        vme_modules = {}
        bridges = {}
        drivers = {"V965": V965Driver, "V1190": V1190Driver, "V1290": V1290Driver}

        for crate in experiment.vme_crates:
            bridge = V1718Bridge(link=crate.link)
            bridge.open()
            bridges[crate.link] = bridge
            for module in crate.modules:
                cfg = module.to_dict()
                module_type = cfg["type"]
                driver_cls = drivers.get(module_type)
                if driver_cls is None:
                    raise ValueError(f"Unknown VME module type: {module_type}")
                driver = driver_cls(bridge, module.base_address)
                driver.identify()
                driver.configure(cfg)
                vme_modules[(crate.link, module.base_address)] = driver
        return vme_modules

    async def _init_digitizers(self, experiment) -> dict:
        """Initialize digitizers from experiment definition."""
        from ...hardware.digitizer_reader import DigitizerScanner
        from ...core.db import get_session, CaenDigitizer

        digitizers = {}
        with get_session() as session:
            for digitizer_def in experiment.digitizers:
                dig_id = digitizer_def.digitizer_id
                dig = session.get(CaenDigitizer, dig_id)
                if not dig:
                    raise ValueError(f"Digitizer {dig_id} not found in database")
                digitizers[dig_id] = DigitizerScanner(dig)
        return digitizers
