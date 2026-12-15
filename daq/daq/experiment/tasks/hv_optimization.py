"""HV optimization task: I-V sweep, knee fit, proposed working values (M6)."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Optional

import awkward as ak
import numpy as np
import uproot
from pydantic import BaseModel, Field

from ..calibration import emit_calibration_proposed, find_iv_knee, persist_and_notify_artifact, write_artifact
from ..env_correction import EnvCorrectionController, make_correction_channel
from ..safety import StuckRampDetector
from ..scanner import HVTripError, _records_to_columns, _record_schema, _string_list
from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.hv_optimization")


class HVOptimizationParams(BaseModel):
    """Parameters for the hv_optimization task."""

    detector: str
    v_start: float
    v_stop: float
    v_step: float = Field(gt=0)
    samples_per_point: int = Field(default=30, gt=0)
    sample_interval_seconds: float = Field(default=1.0, ge=0)
    relaxation_wait_seconds: float = Field(default=15.0, ge=0)
    ramp_timeout_seconds: float = Field(default=300.0, gt=0)
    ramp_tolerance_v: float = Field(default=1.0, gt=0)
    env_correction_mode: str = Field(default="active", pattern="^(off|dry_run|active)$")
    on_exit: str = Field(default="standby", pattern="^(standby|keep|off)$")
    auto_power_on: bool = False


def voltage_points(v_start: float, v_stop: float, v_step: float) -> list[float]:
    if v_step <= 0 or not math.isfinite(v_step):
        raise ValueError("v_step must be positive and finite")
    direction = 1.0 if v_stop >= v_start else -1.0
    points: list[float] = []
    value = float(v_start)
    while direction * (value - float(v_stop)) <= 1e-9:
        points.append(round(value, 10))
        value += direction * float(v_step)
    return points or [float(v_start)]


class HVOptimizationTask(Task):
    """Sweep HV, fit the I-V knee per channel, and propose new working values."""

    @classmethod
    def param_schema(cls) -> type[HVOptimizationParams]:
        return HVOptimizationParams

    def resource_keys(self) -> set[tuple]:
        params = HVOptimizationParams(**self.params)
        return {("detector", params.detector), ("scan", "all")}

    async def execute(self, context: TaskContext) -> dict:
        params = HVOptimizationParams(**self.params)
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot configure task from {context.task_fsm.state}")

        experiment = context.hardware_handles.get("experiment")
        output_dir = Path(context.data_path)
        output_dir.mkdir(parents=True, exist_ok=True)
        sweeps: list[dict] = []
        adjustment_rows: list[dict] = []
        root_path = output_dir / f"hv_optimization_{context.task_run_id:06d}.root"
        channels: list = []
        ps_interfaces: dict = {}
        detector_ref = None
        detector_id: Optional[int] = None
        sweep_started = False
        try:
            if not experiment:
                raise ValueError("No experiment definition in context")
            detector_ref, detector_id, channels = self._load_channels(experiment, params.detector)
            ps_interfaces = self._ps_interfaces(context, channels)
            points = voltage_points(params.v_start, params.v_stop, params.v_step)
            self._validate_sweep(ps_interfaces, channels, points, params)
            controller = await self._make_controller(context, params, detector_ref, channels, ps_interfaces)

            context.task_fsm.wait()
            context.task_fsm.acquire()
            sweep_started = True
            for point_index, voltage in enumerate(points):
                targets = {key: float(voltage) for key in self._keys(channels)}
                if controller is not None:
                    controller.set_working_value({key: float(voltage) for key in targets})
                    commanded = {
                        (ch.ps_id, ch.slot, ch.channel): float(voltage)
                        for ch in controller.channels
                    }
                    resolved, rows = await controller.resolve_commanded(commanded)
                    targets.update(resolved)
                    adjustment_rows.extend(rows)
                    await self._emit_adjustments(context, rows)
                self._set_voltages(ps_interfaces, channels, targets)
                await self._wait_for_ramps(ps_interfaces, channels, targets, params)
                if params.relaxation_wait_seconds > 0:
                    await asyncio.sleep(params.relaxation_wait_seconds)
                for sample_index in range(params.samples_per_point):
                    self._sample(ps_interfaces, channels, voltage, targets, point_index, sample_index, sweeps, params.detector)
                    if params.sample_interval_seconds > 0 and sample_index + 1 < params.samples_per_point:
                        await asyncio.sleep(params.sample_interval_seconds)
        except Exception as exc:
            tripped = isinstance(exc, HVTripError)
            _LOG.error("HV optimization failed: %s", exc, exc_info=True)
            try:
                self._write_root(root_path, experiment, params, context, sweeps, adjustment_rows, status="tripped" if tripped else "failed")
            except Exception as write_exc:
                _LOG.exception("Failed to write HV optimization ROOT file: %s", write_exc)
            if sweep_started:
                self._exit_hv(ps_interfaces, channels, "standby")
            if tripped:
                context.task_fsm.trip(str(exc))
            else:
                context.task_fsm.fail(str(exc))
            return {"success": False, "tripped": tripped, "error": str(exc), "data_path": str(root_path)}

        self._write_root(root_path, experiment, params, context, sweeps, adjustment_rows, status="completed")
        proposed_changes, metrics = self._propose(params, detector_ref, channels, sweeps, ps_interfaces)
        artifact_path, artifact = write_artifact(
            output_dir,
            task_run_id=context.task_run_id,
            workflow_run_id=context.workflow_run_id,
            detector_id=detector_id,
            detector_name=params.detector,
            kind="hv_iv_knee",
            metrics=metrics,
            proposed_changes=proposed_changes,
            source_data_path=root_path,
        )
        await emit_calibration_proposed(context.broadcaster, artifact_path, artifact)
        artifact = await persist_and_notify_artifact(
            context.hardware_handles, artifact_path, artifact,
            experiment_id=context.hardware_handles.get("experiment_id"),
            detector_id=detector_id,
        )
        self._exit_hv(ps_interfaces, channels, params.on_exit)
        context.task_fsm.finish()
        return {
            "success": True,
            "detector": params.detector,
            "data_path": str(root_path),
            "artifact_path": str(artifact_path),
            "proposed_changes": proposed_changes,
            "metrics": metrics,
        }

    @staticmethod
    def _keys(channels: list) -> list[tuple[int, int, int]]:
        return [(int(ch.power_supply_id), int(ch.slot), int(ch.channel)) for ch in channels]

    def _load_channels(self, experiment, detector_name: str):
        detector_ref = next((d for d in getattr(experiment, "detectors", []) if d.name == detector_name), None)
        if detector_ref is None:
            raise ValueError(f"Detector '{detector_name}' not found in experiment")
        from ...core.db import Detector, DetectorChannel, get_session
        from sqlmodel import select

        with get_session() as session:
            detector = session.exec(select(Detector).where(Detector.name == detector_name)).first()
            if not detector:
                raise ValueError(f"Detector '{detector_name}' not found in database")
            rows = session.exec(select(DetectorChannel).where(DetectorChannel.detector_id == detector.id)).all()
            detector_id = int(detector.id)
        channels = [ch for ch in rows if getattr(ch, "kind", "hv") == "hv"]
        if not channels:
            raise ValueError(f"Detector '{detector_name}' has no HV channels")
        return detector_ref, detector_id, channels

    def _ps_interfaces(self, context: TaskContext, channels: list) -> dict:
        override = context.hardware_handles.get("ps_interfaces")
        ps_ids = {int(ch.power_supply_id) for ch in channels}
        if override is not None:
            return {ps_id: override[ps_id] for ps_id in ps_ids}
        from caen_libs._caenhvwrappertypes import LinkType, SystemType

        from ...core.db import CaenPS, get_session
        from ...hardware.power import CaenPSInterface

        interfaces = {}
        with get_session() as session:
            for ps_id in ps_ids:
                ps = session.get(CaenPS, ps_id)
                if not ps:
                    raise ValueError(f"Power supply {ps_id} not found")
                interfaces[ps_id] = CaenPSInterface(
                    SystemType(ps.system_type), LinkType(ps.link_type), ps.arg, ps.username, ps.password
                )
        return interfaces

    def _validate_sweep(self, ps_interfaces, channels, points, params) -> None:
        for ch in channels:
            ps_iface = ps_interfaces[int(ch.power_supply_id)]
            ps_iface.connect()
            try:
                if hasattr(ps_iface, "read_voltage_limit"):
                    svmax = float(ps_iface.read_voltage_limit(int(ch.slot), int(ch.channel)))
                elif hasattr(ps_iface, "svmax"):
                    svmax = float(ps_iface.svmax)
                else:
                    raise RuntimeError(f"Power supply {ch.power_supply_id} cannot report SVMax")
                status = ps_iface.read_status(int(ch.slot), int(ch.channel))
                if status.get("tripped") or status.get("overcurrent") or status.get("overvoltage"):
                    raise HVTripError(f"PS{ch.power_supply_id} ch{ch.slot}/{ch.channel} faulted before sweep")
                if not status.get("is_on", False) and not params.auto_power_on:
                    raise ValueError(
                        f"HV channel PS{ch.power_supply_id} {ch.slot}/{ch.channel} is powered off"
                    )
            finally:
                ps_iface.disconnect()
            for voltage in points:
                if voltage < 0 or voltage > svmax:
                    raise ValueError(
                        f"Sweep voltage {voltage} V exceeds SVMax {svmax} V "
                        f"for PS{ch.power_supply_id} {ch.slot}/{ch.channel}"
                    )

    async def _make_controller(self, context, params, detector_ref, channels, ps_interfaces):
        if params.env_correction_mode == "off" or getattr(detector_ref, "correction", None) is None:
            return None
        correction_channels = context.hardware_handles.get("correction_channels")
        if correction_channels is None:
            correction_channels = [
                make_correction_channel(params.detector, detector_ref, ch) for ch in channels
            ]
        else:
            correction_channels = [
                ch for ch in correction_channels if getattr(ch, "detector", None) == params.detector
            ]
        if not correction_channels:
            return None
        saved: dict[tuple[int, int, int], float] = {}
        for ch in channels:
            key = (int(ch.power_supply_id), int(ch.slot), int(ch.channel))
            ps_iface = ps_interfaces[key[0]]
            saved[key] = 0.0
            try:
                ps_iface.connect()
                if hasattr(ps_iface, "read_channel_state"):
                    saved[key] = float(ps_iface.read_channel_state(key[1], key[2]).get("vset", 0.0))
            except Exception:
                pass
            finally:
                try:
                    ps_iface.disconnect()
                except Exception:
                    pass
        controller = EnvCorrectionController(
            mode=params.env_correction_mode,
            channels=correction_channels,
            ps_interfaces=ps_interfaces,
            hv_monitor=None,
            saved_setpoints=saved,
            sensor_reader=context.hardware_handles.get("sensor_reader"),
            now_fn=context.hardware_handles.get("now_fn"),
            monotonic_fn=context.hardware_handles.get("monotonic_fn"),
            ramp_timeout_seconds=params.ramp_timeout_seconds,
        )
        await controller.prepare()
        return controller

    def _set_voltages(self, ps_interfaces, channels, targets) -> None:
        for ch in channels:
            key = (int(ch.power_supply_id), int(ch.slot), int(ch.channel))
            ps_iface = ps_interfaces[key[0]]
            ps_iface.connect()
            try:
                ps_iface.set_voltage(key[1], key[2], float(targets[key]))
                ps_iface.power_on(key[1], key[2])
            finally:
                ps_iface.disconnect()

    async def _wait_for_ramps(self, ps_interfaces, channels, targets, params) -> None:
        deadline = time.monotonic() + params.ramp_timeout_seconds
        stuck = StuckRampDetector()
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError(f"Ramp timeout after {params.ramp_timeout_seconds}s")
            all_settled = True
            for ch in channels:
                key = (int(ch.power_supply_id), int(ch.slot), int(ch.channel))
                target = float(targets[key])
                ps_iface = ps_interfaces[key[0]]
                ps_iface.connect()
                try:
                    status = ps_iface.read_status(key[1], key[2])
                    if status.get("tripped") or status.get("overcurrent") or status.get("overvoltage"):
                        raise HVTripError(f"PS{key[0]} ch{key[1]}/{key[2]} tripped during ramp")
                    vmon = float(ps_iface.read_voltage(key[1], key[2]))
                finally:
                    ps_iface.disconnect()
                if stuck.update(key[0], key[1], key[2], vmon) and abs(vmon - target) > params.ramp_tolerance_v:
                    raise RuntimeError(f"Stuck ramp on PS{key[0]} {key[1]}/{key[2]}")
                if status.get("ramping_up") or status.get("ramping_down") or abs(vmon - target) > params.ramp_tolerance_v:
                    all_settled = False
            if all_settled:
                return
            await asyncio.sleep(0.05)

    def _sample(self, ps_interfaces, channels, voltage, targets, point_index, sample_index, sweeps, detector_name="") -> None:
        for ch in channels:
            key = (int(ch.power_supply_id), int(ch.slot), int(ch.channel))
            ps_iface = ps_interfaces[key[0]]
            ps_iface.connect()
            try:
                status = ps_iface.read_status(key[1], key[2])
                if status.get("tripped") or status.get("overcurrent") or status.get("overvoltage"):
                    raise HVTripError(f"PS{key[0]} ch{key[1]}/{key[2]} tripped during sweep")
                vmon = float(ps_iface.read_voltage(key[1], key[2]))
                imon = float(ps_iface.read_current(key[1], key[2]))
            finally:
                ps_iface.disconnect()
            sweeps.append(
                {
                    "timestamp_ms": np.uint64(int(time.time() * 1000)),
                    "point_index": np.int32(point_index),
                    "sample_index": np.int32(sample_index),
                    "detector": str(detector_name),
                    "channel_id": np.int32(int(getattr(ch, "id", 0) or 0)),
                    "channel_label": str(getattr(ch, "label", "") or ""),
                    "ps_id": np.int32(key[0]),
                    "slot": np.int32(key[1]),
                    "channel": np.int32(key[2]),
                    "v_commanded": np.float32(voltage),
                    "v_set": np.float32(targets[key]),
                    "v_mon": np.float32(vmon),
                    "i_mon": np.float32(imon),
                }
            )

    def _exit_hv(self, ps_interfaces, channels, on_exit: str) -> None:
        if on_exit == "keep" or not channels:
            return
        for ch in channels:
            key = (int(ch.power_supply_id), int(ch.slot), int(ch.channel))
            ps_iface = ps_interfaces.get(key[0])
            if ps_iface is None:
                continue
            target = float(getattr(ch, "standby_value", 0.0)) if on_exit == "standby" else 0.0
            try:
                ps_iface.connect()
                ps_iface.set_voltage(key[1], key[2], target)
                if on_exit == "standby":
                    ps_iface.power_on(key[1], key[2])
                else:
                    ps_iface.power_off(key[1], key[2])
            except Exception as exc:
                _LOG.warning("HV exit to %s failed on PS%d %d/%d: %s", on_exit, key[0], key[1], key[2], exc)
            finally:
                try:
                    ps_iface.disconnect()
                except Exception:
                    pass

    def _propose(self, params, detector_ref, channels, sweeps, ps_interfaces):
        proposed_changes: list[dict] = []
        channel_metrics: list[dict] = []
        for ch in channels:
            key = (int(ch.power_supply_id), int(ch.slot), int(ch.channel))
            rows = [r for r in sweeps if (int(r["ps_id"]), int(r["slot"]), int(r["channel"])) == key]
            # Average samples at each commanded voltage.
            by_voltage: dict[float, list[dict]] = {}
            for row in rows:
                by_voltage.setdefault(float(row["v_commanded"]), []).append(row)
            xs = sorted(by_voltage)
            ys = [
                float(np.mean([r["i_mon"] for r in by_voltage[x]])) for x in xs
            ]
            vs = [float(np.mean([r["v_mon"] for r in by_voltage[x]])) for x in xs]
            knee = find_iv_knee(vs, ys)
            old_value = float(
                (getattr(detector_ref, "working_values", {}) or {}).get(
                    getattr(ch, "label", ""), getattr(ch, "working_value", 0.0)
                )
            )
            svmax = None
            try:
                ps_iface = ps_interfaces[key[0]]
                ps_iface.connect()
                try:
                    svmax = float(ps_iface.read_voltage_limit(key[1], key[2])) if hasattr(ps_iface, "read_voltage_limit") else float(ps_iface.svmax)
                finally:
                    ps_iface.disconnect()
            except Exception:
                svmax = None
            new_value = knee.get("knee_voltage") if knee.get("status") == "ok" else None
            if new_value is not None and svmax is not None and new_value > svmax:
                knee = {**knee, "status": "no_knee", "knee_voltage": None}
                new_value = None
            metric = {
                "channel_id": int(getattr(ch, "id", 0) or 0),
                "channel_label": str(getattr(ch, "label", "") or ""),
                "ps_id": key[0],
                "slot": key[1],
                "channel": key[2],
                "old_working_value": old_value,
                "new_working_value": new_value,
                "knee_voltage": knee.get("knee_voltage"),
                "knee_status": knee.get("status"),
                "sse": knee.get("sse"),
                "reduced_chi2": knee.get("reduced_chi2"),
                "left_slope": knee.get("left_slope"),
                "right_slope": knee.get("right_slope"),
                "n_points": int(knee.get("n_points", len(xs))),
                "iv_points": [
                    {"v_commanded": float(x), "v_mon": float(v), "i_mon": float(y)}
                    for x, v, y in zip(xs, vs, ys)
                ],
            }
            channel_metrics.append(metric)
            if new_value is not None:
                proposed_changes.append(
                    {
                        "channel_id": metric["channel_id"],
                        "channel_label": metric["channel_label"],
                        "old_working_value": old_value,
                        "new_working_value": float(new_value),
                        "knee_voltage": float(new_value),
                    }
                )
        metrics = {
            "detector": params.detector,
            "v_start": float(params.v_start),
            "v_stop": float(params.v_stop),
            "v_step": float(params.v_step),
            "samples_per_point": int(params.samples_per_point),
            "env_correction_mode": params.env_correction_mode,
            "channels": channel_metrics,
        }
        return proposed_changes, metrics

    def _write_root(self, root_path, experiment, params, context, sweeps, adjustment_rows, *, status):
        root_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = root_path.with_name(root_path.name + ".tmp")
        detector_name = params.detector if params else ""
        with uproot.recreate(str(tmp_path)) as root_file:
            if sweeps:
                schema = _record_schema(sweeps)
                root_file.mktree("iv_scan", _records_to_columns(sweeps, schema))
            if adjustment_rows:
                schema = _record_schema(adjustment_rows)
                root_file.mktree("hv_adjustments", _records_to_columns(adjustment_rows, schema))
            root_file["meta"] = ak.Array(
                {
                    "task_run_id": np.asarray([int(context.task_run_id)], dtype=np.int64),
                    "workflow_run_id": np.asarray([int(context.workflow_run_id)], dtype=np.int64),
                    "status": np.asarray([status]),
                    "detector_names": _string_list([detector_name] if detector_name else []),
                    "parameters": ak.Array(
                        [
                            {
                                "v_start": float(params.v_start),
                                "v_stop": float(params.v_stop),
                                "v_step": float(params.v_step),
                                "samples_per_point": int(params.samples_per_point),
                                "sample_interval_seconds": float(params.sample_interval_seconds),
                                "relaxation_wait_seconds": float(params.relaxation_wait_seconds),
                                "env_correction_mode": str(params.env_correction_mode),
                                "on_exit": str(params.on_exit),
                                "auto_power_on": bool(params.auto_power_on),
                            }
                        ]
                    ),
                }
            )
        os.replace(tmp_path, root_path)

    async def _emit_adjustments(self, context, rows) -> None:
        for row in rows:
            status = row.get("status")
            level = "warning" if status in ("stale_sensor_hold", "formula_error", "write_failed") else "info"
            if context.broadcaster is None:
                continue
            payload = dict(row)
            try:
                payload["sensor_inputs"] = json.loads(row["sensor_inputs_json"])
            except (KeyError, ValueError):
                payload["sensor_inputs"] = {}
            try:
                result = context.broadcaster.broadcast({"type": "hv_adjustment", "level": level, **payload})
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

                result = notifier.notify(int(experiment_id), WARNING, "HV adjustment warning", "Environmental HV correction reported a warning status during hv_optimization.")
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                _LOG.warning("Failed to notify HV adjustment warning: %s", exc)
