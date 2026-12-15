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
from ..scanner import ExperimentScanner
from ..dsl import Experiment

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

        # Get experiment definition from context
        experiment = context.experiment_definition
        if not experiment:
            raise ValueError("No experiment definition in context")

        # Get output directory
        output_dir = Path(context.output_directory)
        output_dir.mkdir(parents=True, exist_ok=True)

        # Initialize hardware interfaces
        ps_interfaces = await self._init_ps_interfaces(experiment)
        vme_modules = await self._init_vme_modules(experiment)
        digitizers = await self._init_digitizers(experiment)

        # Create scanner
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
        )

        # Store scanner in context for pause/stop control
        context.hardware_handles["scanner"] = scanner

        # Transition to RUNNING
        context.task_fsm.transition_to("running")

        try:
            # Run the scan
            await scanner.run(params.voltage_points)

            # Success
            context.task_fsm.transition_to("completed")
            return {
                "success": True,
                "message": "Scan completed successfully",
                "output_directory": str(output_dir),
            }

        except Exception as e:
            logger.error(f"Scan failed: {e}", exc_info=True)
            context.task_fsm.transition_to("failed")
            return {
                "success": False,
                "error": str(e),
            }

    async def _init_ps_interfaces(self, experiment: Experiment) -> dict[int, 'CaenPSInterface']:
        """Initialize power supply interfaces from experiment definition."""
        from ..hardware.power import CaenPSInterface
        from ...core.db import get_session, CaenPS

        ps_interfaces = {}

        with get_session() as session:
            for detector in experiment.detectors:
                for channel in detector.channels:
                    ps_id = channel.power_supply_id
                    if ps_id not in ps_interfaces:
                        # Load power supply from database
                        ps = session.get(CaenPS, ps_id)
                        if not ps:
                            raise ValueError(f"Power supply {ps_id} not found in database")

                        ps_interfaces[ps_id] = CaenPSInterface(
                            system_type=ps.system_type,
                            link_type=ps.link_type,
                            address=ps.address,
                            username=ps.username,
                            password=ps.password,
                        )

        return ps_interfaces

    async def _init_vme_modules(self, experiment: Experiment) -> dict:
        """Initialize VME modules from experiment definition."""
        from ..hardware.vme import V1718Bridge, V965Driver, V1190Driver, V1290Driver

        vme_modules = {}

        for crate in experiment.vme_crates:
            bridge = V1718Bridge(link=crate.link)
            bridge.open()

            for module in crate.modules:
                key = (crate.link, module.base_address)

                if module.module_type == "V965":
                    driver = V965Driver(bridge, module.base_address)
                    driver.identify()
                    driver.configure(**module.config)
                elif module.module_type == "V1190":
                    driver = V1190Driver(bridge, module.base_address)
                    driver.identify()
                    driver.configure(**module.config)
                elif module.module_type == "V1290":
                    driver = V1290Driver(bridge, module.base_address)
                    driver.identify()
                    driver.configure(**module.config)
                else:
                    raise ValueError(f"Unknown VME module type: {module.module_type}")

                vme_modules[key] = driver

        return vme_modules

    async def _init_digitizers(self, experiment: Experiment) -> dict:
        """Initialize digitizers from experiment definition."""
        from ..hardware.digitizer_reader import DigitizerScanner
        from ...core.db import get_session, CaenDigitizer

        digitizers = {}

        with get_session() as session:
            for digitizer_def in experiment.digitizers:
                dig_id = digitizer_def.digitizer_id

                # Load digitizer from database
                dig = session.get(CaenDigitizer, dig_id)
                if not dig:
                    raise ValueError(f"Digitizer {dig_id} not found in database")

                scanner = DigitizerScanner(dig)
                digitizers[dig_id] = scanner

        return digitizers
