"""Apply detector state task: set detector to standby/on/off.

This task applies a specific state to a detector by ramping HV channels
to the appropriate setpoints and managing power states.
"""

import asyncio
import logging
from typing import Optional

from pydantic import BaseModel, Field

from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.apply_state")


class ApplyDetectorStateParams(BaseModel):
    """Parameters for apply_detector_state task."""
    detector_name: str
    target_state: str = Field(..., pattern="^(standby|on|off)$")
    ramp_timeout_seconds: float = 300.0
    check_pwr_on: bool = True  # XLFNP safety: check Pw before ramping


class ApplyDetectorStateTask(Task):
    """Apply standby/on/off state to a detector."""

    @classmethod
    def param_schema(cls) -> type[ApplyDetectorStateParams]:
        return ApplyDetectorStateParams

    def resource_keys(self) -> set[tuple]:
        """Return resource keys for this task."""
        params = ApplyDetectorStateParams(**self.params)
        keys = set()

        # Need all HV channels for this detector
        # We'll resolve detector_name to actual channels at execution time
        # For now, return a placeholder that includes the detector name
        keys.add(("detector", params.detector_name))

        return keys

    async def execute(self, context: TaskContext) -> dict:
        """Apply the detector state."""
        params = ApplyDetectorStateParams(**self.params)

        _LOG.info(
            "Applying state '%s' to detector '%s'",
            params.target_state,
            params.detector_name,
        )

        # Transition to CONFIGURING
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot transition to CONFIGURING from {context.task_fsm.state}")

        try:
            # Get detector channels from experiment definition
            # This will be resolved from the experiment definition at runtime
            experiment = context.hardware_handles.get("experiment")
            if not experiment:
                raise RuntimeError("No experiment definition in context")

            # Find detector in experiment
            detector_ref = None
            for det in experiment.detectors:
                if det.name == params.detector_name:
                    detector_ref = det
                    break

            if not detector_ref:
                raise ValueError(f"Detector '{params.detector_name}' not found in experiment")

            # Get HV channels for this detector from backend database
            from ..core.db import get_session
            from sqlmodel import select
            from ..models.detector import Detector, DetectorChannel

            with get_session() as session:
                detector = session.exec(
                    select(Detector).where(Detector.name == params.detector_name)
                ).first()

                if not detector:
                    raise ValueError(f"Detector '{params.detector_name}' not found in database")

                channels = session.exec(
                    select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)
                ).all()

                if not channels:
                    raise ValueError(f"Detector '{params.detector_name}' has no channels")

            # Get power supply interface
            from ..core.db import CaenPS
            from caen_libs._caenhvwrappertypes import SystemType, LinkType
            from ..hardware.power import CaenPSInterface

            # Group channels by power supply
            ps_groups = {}
            for ch in channels:
                ps_id = ch.power_supply_id
                if ps_id not in ps_groups:
                    ps_groups[ps_id] = []
                ps_groups[ps_id].append(ch)

            # Create power supply interfaces
            ps_interfaces = {}
            for ps_id, ch_list in ps_groups.items():
                with get_session() as session:
                    ps = session.get(CaenPS, ps_id)
                    if not ps:
                        raise ValueError(f"Power supply {ps_id} not found")

                    ps_interfaces[ps_id] = CaenPSInterface(
                        SystemType(ps.system_type),
                        LinkType(ps.link_type),
                        ps.arg,
                        ps.username,
                        ps.password,
                    )

            # Apply state based on target
            success = True
            error_msg = None

            if params.target_state == "on":
                # Ramp to working values
                # Order: LV first, then HV (from detector_logic.py)
                for kind in ["lv", "hv"]:
                    for ps_id, ch_list in ps_groups.items():
                        ps_iface = ps_interfaces[ps_id]
                        ps_iface.connect()

                        for ch in ch_list:
                            if ch.kind != kind:
                                continue

                            # Get target voltage
                            target_v = detector_ref.working_values.get(ch.label, ch.working_value)

                            # Safety check: verify Pw status if requested
                            if params.check_pwr_on:
                                try:
                                    status = ps_iface.read_status(ch.slot, ch.channel)
                                    if not status.get("is_on", False):
                                        # Power on first
                                        ps_iface.power_on(ch.slot, ch.channel)
                                except Exception as e:
                                    _LOG.warning("Failed to check/power on channel: %s", e)

                            # Set voltage
                            try:
                                ps_iface.set_voltage(ch.slot, ch.channel, target_v)
                                _LOG.info(
                                    "Set %s ch%d/%d to %.1fV (working)",
                                    kind, ch.slot, ch.channel, target_v
                                )
                            except Exception as e:
                                _LOG.error("Failed to set voltage: %s", e)
                                success = False
                                error_msg = str(e)

                        ps_iface.disconnect()

            elif params.target_state == "standby":
                # Ramp to standby values
                # Order: HV first, then LV (from detector_logic.py)
                for kind in ["hv", "lv"]:
                    for ps_id, ch_list in ps_groups.items():
                        ps_iface = ps_interfaces[ps_id]
                        ps_iface.connect()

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
                                success = False
                                error_msg = str(e)

                        ps_iface.disconnect()

            elif params.target_state == "off":
                # Ramp to 0V and power off
                # Order: HV first, then LV (from detector_logic.py)
                for kind in ["hv", "lv"]:
                    for ps_id, ch_list in ps_groups.items():
                        ps_iface = ps_interfaces[ps_id]
                        ps_iface.connect()

                        for ch in ch_list:
                            if ch.kind != kind:
                                continue

                            try:
                                # Ramp to 0V
                                ps_iface.set_voltage(ch.slot, ch.channel, 0.0)
                                _LOG.info(
                                    "Set %s ch%d/%d to 0V",
                                    kind, ch.slot, ch.channel
                                )

                                # Wait for ramp
                                await self._wait_for_ramp(
                                    ps_iface, ch.slot, ch.channel, 0.0, params.ramp_timeout_seconds
                                )

                                # Power off
                                ps_iface.power_off(ch.slot, ch.channel)
                                _LOG.info("Powered off %s ch%d/%d", kind, ch.slot, ch.channel)

                            except Exception as e:
                                _LOG.error("Failed to power off: %s", e)
                                success = False
                                error_msg = str(e)

                        ps_iface.disconnect()

            # Transition to FINISHED
            if success:
                context.task_fsm.finish()
                return {
                    "success": True,
                    "detector_name": params.detector_name,
                    "target_state": params.target_state,
                }
            else:
                context.task_fsm.fail(error_msg or "Unknown error")
                return {
                    "success": False,
                    "error": error_msg or "Unknown error",
                }

        except Exception as e:
            _LOG.exception("Apply detector state task failed: %s", e)
            context.task_fsm.fail(str(e))
            return {"success": False, "error": str(e)}

    async def _wait_for_ramp(
        self,
        ps_iface,
        slot: int,
        channel: int,
        target_v: float,
        timeout: float,
    ) -> None:
        """Wait for voltage to ramp to target."""
        start_time = asyncio.get_event_loop().time()
        tolerance = 1.0  # 1V tolerance

        while True:
            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > timeout:
                raise TimeoutError(f"Ramp timeout after {timeout}s")

            status = ps_iface.read_status(slot, channel)
            vmon = ps_iface.read_voltage(slot, channel)

            if not status.get("ramping_up", False) and not status.get("ramping_down", False):
                # Not ramping, check if we're at target
                if abs(vmon - target_v) <= tolerance:
                    return

            await asyncio.sleep(0.5)
