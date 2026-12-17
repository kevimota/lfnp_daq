"""Apply detector state task: set detector to standby/on/off.

This task applies a specific state to a detector by ramping HV channels
to the appropriate setpoints and managing power states.
"""

import asyncio
import inspect
import json
import logging
from typing import Optional

from pydantic import BaseModel, Field

from ..scanner import HVTripError
from ..tasks import Task, TaskContext
from ..fsm import TaskState
from ...hardware.power import is_transient_hv_error

_LOG = logging.getLogger("daq.experiment.apply_state")


class ApplyDetectorStateParams(BaseModel):
    """Parameters for apply_detector_state task."""
    detector_names: list[str]  # Changed from single detector_name
    target_state: str = Field(..., pattern="^(standby|on|off)$")
    ramp_timeout_seconds: float = 300.0
    check_pwr_on: bool = True  # XLFNP safety: check Pw before ramping
    env_correction_mode: str = Field(default="active", pattern="^(off|dry_run|active)$")


class ApplyDetectorStateTask(Task):
    """Apply standby/on/off state to a detector."""

    @classmethod
    def param_schema(cls) -> type[ApplyDetectorStateParams]:
        return ApplyDetectorStateParams

    def resource_keys(self) -> set[tuple]:
        """Return resource keys for this task."""
        params = ApplyDetectorStateParams(**self.params)
        keys = set()

        # Need all HV channels for all detectors
        # We'll resolve detector_names to actual channels at execution time
        for detector_name in params.detector_names:
            keys.add(("detector", detector_name))

        return keys

    async def execute(self, context: TaskContext) -> dict:
        """Apply the detector state with parallel execution."""
        params = ApplyDetectorStateParams(**self.params)
        detector_names = params.detector_names

        _LOG.info(
            "Applying state '%s' to %d detector(s): %s",
            params.target_state,
            len(detector_names),
            ", ".join(detector_names),
        )

        # Transition to CONFIGURING
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot transition to CONFIGURING from {context.task_fsm.state}")

        ps_connections = []
        try:
            # Get experiment definition
            experiment = context.hardware_handles.get("experiment")
            if not experiment:
                raise RuntimeError("No experiment definition in context")

            # Validate all detectors exist in experiment
            detector_refs = {}
            for det_name in detector_names:
                detector_ref = None
                for det in experiment.detectors:
                    if det.name == det_name:
                        detector_ref = det
                        break
                if not detector_ref:
                    raise ValueError(f"Detector '{det_name}' not found in experiment")
                detector_refs[det_name] = detector_ref

            # Get HV channels for all detectors from backend database
            from ...core.db import get_session
            from sqlmodel import select
            from ...core.db import Detector, DetectorChannel

            all_channels = []  # List of (detector_name, channel, detector_ref)
            
            with get_session() as session:
                for det_name, detector_ref in detector_refs.items():
                    detector = session.exec(
                        select(Detector).where(Detector.name == det_name)
                    ).first()

                    if not detector:
                        raise ValueError(f"Detector '{det_name}' not found in database")

                    channels = session.exec(
                        select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)
                    ).all()

                    if not channels:
                        raise ValueError(f"Detector '{det_name}' has no channels")

                    for ch in channels:
                        all_channels.append((det_name, ch, detector_ref))

            # Get power supply interfaces
            # Collect all power supply IDs
            ps_ids = {ch.power_supply_id for _, ch, _ in all_channels}

            ps_override = context.hardware_handles.get("ps_interfaces")
            if ps_override is not None:
                ps_interfaces = {ps_id: ps_override[ps_id] for ps_id in ps_ids}
            else:
                from ...core.db import CaenPS
                from caen_libs._caenhvwrappertypes import SystemType, LinkType
                from ...hardware.power import CaenPSInterface

                ps_interfaces = {}
                for ps_id in ps_ids:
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

            # Hold one CAEN login per power supply for the whole operation.
            for ps_iface in ps_interfaces.values():
                ps_iface.connect()
                ps_connections.append(ps_iface)

            resolved_hv = {}
            if params.target_state == "on":
                resolved_hv = await self._resolve_hv_correction(
                    context, params, all_channels, ps_interfaces, set(detector_names)
                )

            # PARALLEL EXECUTION: Collect all commands first
            voltage_commands = []  # (ps_id, slot, channel, voltage, kind)
            power_on_commands = []  # (ps_id, slot, channel)
            power_off_commands = []  # (ps_id, slot, channel)

            if params.target_state == "on":
                # Ramp to working values
                # Order: LV first, then HV
                for kind in ["lv", "hv"]:
                    for det_name, ch, detector_ref in all_channels:
                        if ch.kind != kind:
                            continue
                        target_v = detector_ref.working_values.get(ch.label, ch.working_value)
                        if kind == "hv":
                            target_v = resolved_hv.get(
                                (ch.power_supply_id, ch.slot, ch.channel), target_v
                            )
                        voltage_commands.append((ch.power_supply_id, ch.slot, ch.channel, target_v, kind))
                        power_on_commands.append((ch.power_supply_id, ch.slot, ch.channel))

            elif params.target_state == "standby":
                # Ramp to standby values
                # Order: HV first, then LV
                for kind in ["hv", "lv"]:
                    for det_name, ch, detector_ref in all_channels:
                        if ch.kind != kind:
                            continue
                        target_v = ch.standby_value
                        voltage_commands.append((ch.power_supply_id, ch.slot, ch.channel, target_v, kind))
                        power_on_commands.append((ch.power_supply_id, ch.slot, ch.channel))

            elif params.target_state == "off":
                # Ramp to 0V and power off
                # Order: HV first, then LV
                for kind in ["hv", "lv"]:
                    for det_name, ch, detector_ref in all_channels:
                        if ch.kind != kind:
                            continue
                        voltage_commands.append((ch.power_supply_id, ch.slot, ch.channel, 0.0, kind))
                        power_off_commands.append((ch.power_supply_id, ch.slot, ch.channel))

            # STEP 1: Send all voltage commands (fast network operations)
            _LOG.info("Sending %d voltage commands...", len(voltage_commands))
            for ps_id, slot, channel, voltage, kind in voltage_commands:
                ps_iface = ps_interfaces[ps_id]
                try:
                    ps_iface.set_voltage(slot, channel, voltage)
                    _LOG.info(
                        "Set %s PS%d ch%d/%d to %.1fV",
                        kind, ps_id, slot, channel, voltage
                    )
                except Exception as e:
                    _LOG.error("Failed to set voltage: %s", e)
                    context.task_fsm.fail(str(e))
                    return {
                        "success": False,
                        "error": f"Failed to set voltage on PS{ps_id} ch{slot}/{channel}: {e}",
                    }

            # STEP 2: Power ON or OFF all channels (triggers ramping)
            if context.task_fsm.state in (
                TaskState.STOPPED,
                TaskState.FAILED,
                TaskState.TRIPPED,
            ):
                return self._interrupted_result(context)
            if params.target_state in ["on", "standby"]:
                _LOG.info("Powering ON %d channels...", len(power_on_commands))
                for ps_id, slot, channel in power_on_commands:
                    ps_iface = ps_interfaces[ps_id]
                    try:
                        # Pw is idempotent; never trust a stale status bit here.
                        ps_iface.power_on(slot, channel)
                    except Exception as e:
                        _LOG.error("Failed to power on PS%d ch%d/%d: %s", ps_id, slot, channel, e)
                        context.task_fsm.fail(str(e))
                        return {
                            "success": False,
                            "error": f"Failed to power on PS{ps_id} ch{slot}/{channel}: {e}",
                        }
                if params.check_pwr_on:
                    await self._verify_all_powered_on(
                        ps_interfaces, power_on_commands
                    )

            elif params.target_state == "off":
                # For "off", we wait for ramps first, then power off
                _LOG.info("Waiting for %d channels to ramp to 0V...", len(voltage_commands))
                completed = await self._wait_for_all_ramps(
                    ps_interfaces,
                    voltage_commands,
                    params.ramp_timeout_seconds,
                    context,
                )
                if not completed:
                    return self._interrupted_result(context)

                _LOG.info("Powering OFF %d channels...", len(power_off_commands))
                for ps_id, slot, channel in power_off_commands:
                    ps_iface = ps_interfaces[ps_id]
                    try:
                        ps_iface.power_off(slot, channel)
                        _LOG.info("Powered OFF PS%d ch%d/%d", ps_id, slot, channel)
                    except Exception as e:
                        _LOG.error("Failed to power off: %s", e)
                        context.task_fsm.fail(str(e))
                        return {
                            "success": False,
                            "error": f"Failed to power off on PS{ps_id} ch{slot}/{channel}: {e}",
                        }

            # STEP 3: Wait for all ramps (for "on" and "standby" states)
            if params.target_state in ["on", "standby"]:
                _LOG.info("Waiting for %d channels to ramp...", len(voltage_commands))
                completed = await self._wait_for_all_ramps(
                    ps_interfaces,
                    voltage_commands,
                    params.ramp_timeout_seconds,
                    context,
                    ensure_on=True,
                )
                if not completed:
                    return self._interrupted_result(context)

            # Transition to FINISHED
            context.task_fsm.finish()
            return {
                "success": True,
                "detector_names": detector_names,
                "target_state": params.target_state,
                "channels_ramped": len(voltage_commands),
            }

        except Exception as e:
            _LOG.exception("Apply detector state task failed: %s", e)
            if isinstance(e, HVTripError):
                context.task_fsm.trip(str(e))
                return {"success": False, "tripped": True, "error": str(e)}
            context.task_fsm.fail(str(e))
            return {"success": False, "error": str(e)}
        finally:
            for ps_iface in reversed(ps_connections):
                ps_iface.disconnect()

    async def _resolve_hv_correction(
        self,
        context: TaskContext,
        params: ApplyDetectorStateParams,
        all_channels: list,
        ps_interfaces: dict,
        detector_names: set[str],
    ) -> dict[tuple[int, int, int], float]:
        """Resolve corrected HV working setpoints for an ON transition."""
        if params.env_correction_mode == "off":
            return {}
        from ..env_correction import EnvCorrectionController, make_correction_channel

        channels = context.hardware_handles.get("correction_channels")
        if channels is None:
            channels = [
                make_correction_channel(det_name, detector_ref, ch)
                for det_name, ch, detector_ref in all_channels
                if getattr(ch, "kind", "hv") == "hv"
                and getattr(detector_ref, "correction", None) is not None
            ]
        else:
            channels = [
                ch for ch in channels if getattr(ch, "detector", None) in detector_names
            ]
        if not channels:
            return {}

        saved = {(ch.ps_id, ch.slot, ch.channel): 0.0 for ch in channels}
        controller = EnvCorrectionController(
            mode=params.env_correction_mode,
            channels=channels,
            ps_interfaces=ps_interfaces,
            hv_monitor=None,
            saved_setpoints=saved,
            sensor_reader=context.hardware_handles.get("sensor_reader"),
            now_fn=context.hardware_handles.get("now_fn"),
            monotonic_fn=context.hardware_handles.get("monotonic_fn"),
        )
        await controller.prepare()
        targets = {
            (ch.ps_id, ch.slot, ch.channel): float(ch.working_value)
            for ch in channels
        }
        resolved, rows = await controller.resolve_commanded(targets)
        await self._emit_adjustments(context, rows)
        return resolved

    async def _emit_adjustments(self, context: TaskContext, rows: list[dict]) -> None:
        for row in rows:
            status = row.get("status")
            level = "warning" if status in (
                "stale_sensor_hold",
                "formula_error",
                "write_failed",
            ) else "info"
            if level == "warning":
                _LOG.warning(
                    "HV adjustment %s on %s ch%d/%d: %s",
                    status,
                    row.get("detector"),
                    row.get("slot", 0),
                    row.get("channel", 0),
                    row.get("reason", ""),
                )
            if context.broadcaster is None:
                continue
            payload = dict(row)
            try:
                payload["sensor_inputs"] = json.loads(row["sensor_inputs_json"])
            except (KeyError, ValueError):
                payload["sensor_inputs"] = {}
            try:
                result = context.broadcaster.broadcast(
                    {"type": "hv_adjustment", "level": level, **payload}
                )
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                _LOG.warning("Failed to broadcast hv_adjustment event: %s", exc)
        if context.hardware_handles.get("persist_db"):
            from .. import db_log

            db_log.log_hv_adjustments(rows, workflow_run_id=context.workflow_run_id, task_run_id=context.task_run_id)
        notifier = context.hardware_handles.get("notifier")
        experiment_id = context.hardware_handles.get("experiment_id")
        if notifier is not None and experiment_id is not None and any(
            r.get("status") in ("stale_sensor_hold", "formula_error", "write_failed") for r in rows
        ):
            try:
                from ..notifications import WARNING

                result = notifier.notify(int(experiment_id), WARNING, "HV adjustment warning", "Environmental HV correction reported a warning status during apply_detector_state.")
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                _LOG.warning("Failed to notify HV adjustment warning: %s", exc)

    async def _verify_all_powered_on(
        self,
        ps_interfaces: dict,
        commands: list[tuple[int, int, int]],
        attempts: int = 5,
        interval: float = 0.5,
    ) -> None:
        """Confirm Pw asserted for every channel, retrying power-on briefly."""
        pending = list(commands)
        for _ in range(attempts):
            still = []
            for ps_id, slot, channel in pending:
                ps_iface = ps_interfaces[ps_id]
                try:
                    status = ps_iface.read_status(slot, channel)
                except Exception as exc:
                    _LOG.warning(
                        "Failed to read Pw for PS%d ch%d/%d: %s", ps_id, slot, channel, exc
                    )
                    still.append((ps_id, slot, channel))
                    continue
                if (
                    status.get("tripped")
                    or status.get("overcurrent")
                    or status.get("overvoltage")
                ):
                    raise HVTripError(
                        f"Channel PS{ps_id} ch{slot}/{channel} tripped while powering on"
                    )
                if status.get("is_on", False):
                    continue
                try:
                    ps_iface.power_on(slot, channel)
                except Exception as exc:
                    _LOG.warning(
                        "Power on retry failed for PS%d ch%d/%d: %s",
                        ps_id, slot, channel, exc,
                    )
                still.append((ps_id, slot, channel))
            pending = still
            if not pending:
                return
            await asyncio.sleep(interval)
        details = ", ".join(f"PS{p} ch{s}/{c}" for p, s, c in pending)
        raise RuntimeError(f"Channel(s) did not power on: {details}")

    async def _wait_for_all_ramps(
        self,
        ps_interfaces: dict,
        voltage_commands: list[tuple],
        timeout: float,
        context: TaskContext,
        ensure_on: bool = False,
    ) -> bool:
        """Wait for all channels to ramp to their target voltages.

        Monitors all channels in parallel. If any channel trips or fails,
        aborts immediately and raises an exception. Returns ``False`` when
        the task was stopped or failed while waiting.

        Args:
            ps_interfaces: Dict mapping ps_id to CaenPSInterface
            voltage_commands: List of (ps_id, slot, channel, target_v, kind)
            timeout: Maximum time to wait for all ramps
            context: TaskContext for FSM state management
            ensure_on: Power channels on if they are off

        Returns:
            True when every channel reached its target, False if interrupted.
        """
        start_time = asyncio.get_event_loop().time()
        tolerance = 1.0  # 1V floor for "at target"

        # Build tracking dict for all channels
        channel_status = {}
        for ps_id, slot, channel, target_v, kind in voltage_commands:
            key = (ps_id, slot, channel)
            channel_status[key] = {
                "target_v": target_v,
                "complete": False,
                "near": 0,
                "kind": kind,
            }

        while True:
            if context.task_fsm.state in (
                TaskState.STOPPED,
                TaskState.FAILED,
                TaskState.TRIPPED,
            ):
                _LOG.info(
                    "Ramp wait interrupted: task is %s",
                    context.task_fsm.state.value,
                )
                return False

            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > timeout:
                raise TimeoutError(f"Ramp timeout after {timeout}s")

            all_complete = True
            incomplete_channels = []

            for key, status in channel_status.items():
                ps_id, slot, channel = key
                target_v = status["target_v"]

                ps_iface = ps_interfaces[ps_id]
                try:
                    if (
                        "device" in getattr(ps_iface, "__dict__", {})
                        and ps_iface.device is None
                    ):
                        ps_iface.connect()
                    # Read current status
                    hw_status = ps_iface.read_status(slot, channel)
                    vmon = ps_iface.read_voltage(slot, channel)
                except Exception as e:
                    if not is_transient_hv_error(e):
                        raise
                    _LOG.warning(
                        "CAEN HV read failed for PS%d ch%d/%d, reconnecting: %s",
                        ps_id, slot, channel, e,
                    )
                    ps_iface.disconnect()
                    status["complete"] = False
                    all_complete = False
                    incomplete_channels.append({
                        "ps_id": ps_id,
                        "slot": slot,
                        "channel": channel,
                        "error": str(e),
                    })
                    continue

                # Check for trip
                if (
                    hw_status.get("tripped", False)
                    or hw_status.get("overcurrent", False)
                    or hw_status.get("overvoltage", False)
                    or hw_status.get("external_trip", False)
                ):
                    raise HVTripError(
                        f"Channel PS{ps_id} ch{slot}/{channel} tripped during ramp"
                    )

                if ensure_on and not hw_status.get("is_on", False):
                    try:
                        ps_iface.power_on(slot, channel)
                    except Exception as exc:
                        _LOG.warning(
                            "Power on failed for PS%d ch%d/%d during ramp wait: %s",
                            ps_id, slot, channel, exc,
                        )
                    status["complete"] = False
                    all_complete = False
                    incomplete_channels.append({
                        "ps_id": ps_id,
                        "slot": slot,
                        "channel": channel,
                        "error": "channel is off",
                    })
                    continue

                # Check if ramping at target. The tolerance matches the
                # detector-state display: regulation offset grows with the
                # setpoint, so a flat 1 V wrongly waits forever.
                is_ramping = hw_status.get("ramping_up", False) or hw_status.get("ramping_down", False)
                tolerance_v = max(tolerance, abs(target_v) * 0.10)
                close = abs(vmon - target_v) <= tolerance_v
                if close and not is_ramping:
                    status["complete"] = True
                    status["near"] = 0
                    continue
                # The CAEN ramping bit can stick after VMon reached the
                # target; trust two consecutive in-tolerance reads.
                if close:
                    status["near"] += 1
                    if status["near"] >= 2:
                        status["complete"] = True
                        continue
                else:
                    status["near"] = 0
                status["complete"] = False
                all_complete = False
                incomplete_channels.append({
                    "ps_id": ps_id,
                    "slot": slot,
                    "channel": channel,
                    "vmon": vmon,
                    "target": target_v,
                })

            if all_complete:
                _LOG.info("All %d channels completed ramp", len(channel_status))
                return True

            # Log progress every 10 seconds
            if int(elapsed) % 10 == 0:
                _LOG.debug(
                    "Ramp progress: %d/%d channels complete, elapsed %.1fs",
                    sum(1 for s in channel_status.values() if s["complete"]),
                    len(channel_status),
                    elapsed,
                )

            await asyncio.sleep(0.5)

    @staticmethod
    def _interrupted_result(context: TaskContext) -> dict:
        """Result dict for a task that was stopped while waiting."""
        if context.task_fsm.state == TaskState.STOPPED:
            return {"success": False, "stopped": True, "message": "Stopped during ramp"}
        return {
            "success": False,
            "error": f"Task interrupted ({context.task_fsm.state.value})",
        }
