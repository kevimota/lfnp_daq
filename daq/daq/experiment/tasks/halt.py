"""Halt task: emergency stop and ramp to standby.

This task immediately stops all active tasks and ramps all detectors to standby.
It's used for emergency shutdown or cleanup.
"""

import asyncio
import logging
from typing import Optional

from pydantic import BaseModel, Field

from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.halt")


class HaltParams(BaseModel):
    """Parameters for halt task."""
    ramp_to_standby: bool = Field(default=True, description="Ramp detectors to standby")
    ramp_timeout_seconds: float = Field(default=300.0, description="Timeout for ramping")
    detector_names: Optional[list[str]] = Field(
        default=None,
        description="Specific detectors to halt (None = all detectors in experiment)"
    )


class HaltTask(Task):
    """Emergency halt: stop tasks and ramp to standby."""

    @classmethod
    def param_schema(cls) -> type[HaltParams]:
        return HaltParams

    def resource_keys(self) -> set[tuple]:
        """Halt tasks need access to all detectors specified."""
        params = HaltParams(**self.params)
        keys = set()

        if params.detector_names:
            for name in params.detector_names:
                keys.add(("detector", name))
        else:
            # If no specific detectors, we'll resolve at runtime
            keys.add(("detector", "*"))

        return keys

    async def execute(self, context: TaskContext) -> dict:
        """Execute halt: stop active tasks and ramp to standby."""
        params = HaltParams(**self.params)

        _LOG.info("Executing halt task")

        # Transition to CONFIGURING
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot transition to CONFIGURING from {context.task_fsm.state}")

        try:
            # Get experiment definition
            experiment = context.hardware_handles.get("experiment")
            if not experiment:
                raise RuntimeError("No experiment definition in context")

            # Determine which detectors to halt
            if params.detector_names:
                detector_names = params.detector_names
            else:
                detector_names = [det.name for det in experiment.detectors]

            _LOG.info("Halting detectors: %s", detector_names)

            # Ramp to standby if requested
            if params.ramp_to_standby:
                await self._ramp_to_standby(context, experiment, detector_names, params.ramp_timeout_seconds)

            # Signal the orchestrator to stop
            # This will be handled by the orchestrator checking the task state
            context.task_fsm.finish()

            _LOG.info("Halt completed successfully")

            return {
                "success": True,
                "detectors_halted": detector_names,
                "ramped_to_standby": params.ramp_to_standby,
            }

        except Exception as e:
            _LOG.exception("Halt task failed: %s", e)
            context.task_fsm.fail(str(e))
            return {"success": False, "error": str(e)}

    async def _ramp_to_standby(
        self,
        context: TaskContext,
        experiment,
        detector_names: list[str],
        timeout: float,
    ) -> None:
        """Ramp all specified detectors to standby."""
        from ..core.db import get_session
        from sqlmodel import select
        from ..models.detector import Detector, DetectorChannel
        from ..core.db import CaenPS
        from caen_libs._caenhvwrappertypes import SystemType, LinkType
        from ..hardware.power import CaenPSInterface

        for detector_name in detector_names:
            _LOG.info("Ramping detector '%s' to standby", detector_name)

            # Get detector channels
            with get_session() as session:
                detector = session.exec(
                    select(Detector).where(Detector.name == detector_name)
                ).first()

                if not detector:
                    _LOG.warning("Detector '%s' not found in database, skipping", detector_name)
                    continue

                channels = session.exec(
                    select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)
                ).all()

                if not channels:
                    _LOG.warning("Detector '%s' has no channels, skipping", detector_name)
                    continue

            # Group channels by power supply
            ps_groups = {}
            for ch in channels:
                ps_id = ch.power_supply_id
                if ps_id not in ps_groups:
                    ps_groups[ps_id] = []
                ps_groups[ps_id].append(ch)

            # Create power supply interfaces and ramp
            for ps_id, ch_list in ps_groups.items():
                with get_session() as session:
                    ps = session.get(CaenPS, ps_id)
                    if not ps:
                        _LOG.warning("Power supply %s not found, skipping", ps_id)
                        continue

                    ps_iface = CaenPSInterface(
                        SystemType(ps.system_type),
                        LinkType(ps.link_type),
                        ps.arg,
                        ps.username,
                        ps.password,
                    )

                ps_iface.connect()

                try:
                    # Ramp HV first, then LV (from detector_logic.py)
                    for kind in ["hv", "lv"]:
                        for ch in ch_list:
                            if ch.kind != kind:
                                continue

                            # Get standby voltage
                            target_v = ch.standby_value

                            try:
                                ps_iface.set_voltage(ch.slot, ch.channel, target_v)
                                _LOG.info(
                                    "Set %s ch%d/%d to %.1fV (standby)",
                                    kind, ch.slot, ch.channel, target_v
                                )
                            except Exception as e:
                                _LOG.error("Failed to set voltage: %s", e)

                    # Wait for all channels to reach standby
                    start_time = asyncio.get_event_loop().time()
                    all_settled = False

                    while not all_settled:
                        elapsed = asyncio.get_event_loop().time() - start_time
                        if elapsed > timeout:
                            _LOG.warning("Ramp timeout after %.1fs", elapsed)
                            break

                        all_settled = True
                        for ch in channels:
                            try:
                                status = ps_iface.read_status(ch.slot, ch.channel)
                                vmon = ps_iface.read_voltage(ch.slot, ch.channel)
                                target = ch.standby_value

                                # Check if ramping
                                if status.get("ramping_up") or status.get("ramping_down"):
                                    all_settled = False
                                    break

                                # Check if at target
                                if abs(vmon - target) > 1.0:  # 1V tolerance
                                    all_settled = False
                                    break
                            except Exception as e:
                                _LOG.warning("Failed to read status: %s", e)

                        if not all_settled:
                            await asyncio.sleep(0.5)

                    if all_settled:
                        _LOG.info("Detector '%s' reached standby", detector_name)
                    else:
                        _LOG.warning("Detector '%s' did not fully settle", detector_name)

                finally:
                    ps_iface.disconnect()
