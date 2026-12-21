"""Unified experiment scanner for HV + VME + digitizer acquisition.

The scanner owns one scan ROOT file (``scan_NNNNNN.root``) with a
``point_NNN/{events,hv_monitoring}`` tree pair per scan point and a root-level
``meta`` RNTuple. uproot writes a TTree in one batch, so point data is buffered
and the file is atomically rewritten on AutoSave and at the end of the scan.
"""

import asyncio
import hashlib
import inspect
import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Awaitable, Optional, TYPE_CHECKING

import awkward as ak
import numpy as np
import uproot

from .env_correction import EnvCorrectionController
from ..hardware.power import ps_session

if TYPE_CHECKING:
    from ..hardware.power import CaenPSInterface
    from .dsl import Experiment

_LOG = logging.getLogger("daq.experiment.scanner")

# Per-event VME alignment flags stored in the ``event_status`` branch.
STATUS_OK = 0
STATUS_COUNTER_MISMATCH = 1
STATUS_TRIGGER_LOST = 2
STATUS_MISSING_MODULE_DATA = 4


def _next_slot(scheduled: float, period: float, now: float) -> float:
    """Next anchored schedule slot after ``now`` (missed slots are skipped)."""
    if period <= 0:
        return now
    if scheduled > now:
        return scheduled
    missed = int((now - scheduled) // period) + 1
    return scheduled + missed * period


def _tr0_threshold_mv_to_code(mv: float) -> int:
    # DT5742 manual 9.8.3: 0x6666 == 0 mV, 13.2 counts per mV at the connector.
    return max(0, min(0xFFFF, round(0x6666 + float(mv) * 13.2)))


def _tr0_dc_offset_mv_to_code(mv: float) -> int:
    # 0x8000 == 0 mV, +/-2000 mV at the connector (offset DAC after /2 attenuator).
    return max(0, min(0xFFFF, round(0x8000 + (float(mv) / 2000.0) * 0x8000)))


class HVTripError(RuntimeError):
    """Raised when an HV channel reports a trip/fault condition."""


def _empty_list_column(n_rows: int, dtype) -> ak.Array:
    offsets = ak.index.Index64(np.zeros(n_rows + 1, dtype=np.int64))
    return ak.Array(
        ak.contents.ListOffsetArray(offsets, ak.contents.NumpyArray(np.array([], dtype=dtype)))
    )


def _list_column(rows: list[list], dtype) -> ak.Array:
    dtype = np.dtype(dtype)
    if not any(len(row) for row in rows):
        return _empty_list_column(len(rows), dtype)
    return ak.values_astype(ak.Array([[float(x) for x in r] if dtype.kind == "f" else list(r) for r in rows]), dtype)


def _empty_string_list() -> ak.Array:
    chars = ak.contents.NumpyArray(
        np.array([], dtype=np.uint8), parameters={"__array__": "char"}
    )
    strings = ak.contents.ListOffsetArray(
        ak.index.Index64(np.array([0], dtype=np.int64)),
        chars,
        parameters={"__array__": "string"},
    )
    return ak.Array(
        ak.contents.ListOffsetArray(
            ak.index.Index64(np.array([0, 0], dtype=np.int64)), strings
        )
    )


def _string_list(values: list[str]) -> ak.Array:
    if not values:
        return _empty_string_list()
    return ak.Array([list(values)])


def _list_dtype(field: str, dtype) -> np.dtype:
    if field.endswith("_channel") or field.endswith("_adc"):
        return np.dtype(np.uint16)
    if field.endswith("_time_ps"):
        return np.dtype(np.int64)
    if any(flag in field for flag in ("is_on", "tripped", "overcurrent", "overvoltage")):
        return np.dtype(np.bool_)
    return np.dtype(dtype)


def _records_to_columns(records: list[dict], schema: dict[str, tuple[bool, np.dtype]]) -> dict:
    """Turn buffered event/sample dicts into uproot's one-shot column dict."""
    columns = {}
    for field, (is_list, dtype) in schema.items():
        values = [record.get(field) for record in records]
        if is_list:
            rows = [[] if value is None else list(value) for value in values]
            columns[field] = _list_column(rows, _list_dtype(field, dtype))
        else:
            scalar_dtype = np.dtype(np.int32) if field in ("event_id",) else (
                np.dtype(np.uint64) if field == "timestamp_ms" else dtype
            )
            if scalar_dtype.kind in ("U", "O"):
                columns[field] = ak.Array(["" if value is None else str(value) for value in values])
            else:
                clean = [0 if value is None else value for value in values]
                columns[field] = np.asarray(clean, dtype=scalar_dtype)
    return columns


def _record_schema(records: list[dict]) -> dict[str, tuple[bool, np.dtype]]:
    schema: dict[str, tuple[bool, np.dtype]] = {}
    for record in records:
        for field, value in record.items():
            if field in schema:
                continue
            if isinstance(value, (list, tuple, np.ndarray)):
                dtype = np.asarray(value).dtype if len(value) else np.dtype(np.float32)
                if field in ("hv_vset", "hv_vmon", "hv_imon", "hv_vcorr", "env_values") or "waveform" in field:
                    dtype = np.dtype(np.float32)
                if any(flag in field for flag in ("is_on", "tripped", "overcurrent", "overvoltage")):
                    dtype = np.dtype(np.bool_)
                if field.endswith("_channel") or field.endswith("_adc"):
                    dtype = np.dtype(np.uint16)
                if field.endswith("_time_ps"):
                    dtype = np.dtype(np.int64)
                schema[field] = (True, dtype)
            else:
                dtype = np.asarray(value).dtype
                if field == "timestamp_ms":
                    dtype = np.dtype(np.uint64)
                elif field == "event_id":
                    dtype = np.dtype(np.int32)
                schema[field] = (False, dtype)
    return schema


class HVMonitor:
    """Poll configured HV channels at a caller-controlled rate."""

    def __init__(
        self,
        ps_interfaces: dict[int, "CaenPSInterface"],
        channels: list[tuple[int, int, int]] | None = None,
    ):
        self.ps_interfaces = ps_interfaces
        self._setpoints: dict[tuple[int, int, int], float] = {}
        self._vcorr: dict[tuple[int, int, int], float] = {}
        self._env_values: list[float] = []
        self._snapshot: dict[str, Any] = {
            "timestamp_ms": int(time.time() * 1000),
            "channels": [],
        }
        if channels is None:
            self.channels = [
                (ps_id, 0, channel)
                for ps_id, ps_iface in ps_interfaces.items()
                for channel in range(getattr(ps_iface, "n_channels", 8))
            ]
        else:
            self.channels = [
                (int(ps_id), int(slot), int(channel))
                for ps_id, slot, channel in channels
            ]
            missing = {ps_id for ps_id, _, _ in self.channels} - set(ps_interfaces)
            if missing:
                raise ValueError(f"PS interfaces missing for HV channels: {sorted(missing)}")

    def set_setpoint(self, ps_id: int, slot: int, channel: int, voltage: float) -> None:
        self._setpoints[(ps_id, slot, channel)] = float(voltage)

    def set_vcorr(self, ps_id: int, slot: int, channel: int, voltage: float) -> None:
        self._vcorr[(ps_id, slot, channel)] = float(voltage)

    def set_env_values(self, values: list[float]) -> None:
        self._env_values = [float(value) for value in values]

    def poll(self) -> dict:
        """Read every channel and replace the latest snapshot."""
        channels = []
        for ps_id, slot, channel in self.channels:
            ps_iface = self.ps_interfaces[ps_id]
            try:
                with ps_session(ps_iface):
                    if hasattr(ps_iface, "read_channel_state"):
                        state = ps_iface.read_channel_state(slot, channel)
                        status = state.get("status_raw", state)
                        vset = self._setpoints.get((ps_id, slot, channel), state.get("vset", 0.0))
                        vmon = state.get("vmon", 0.0)
                        imon = state.get("imon", 0.0)
                    else:
                        status = ps_iface.read_status(slot, channel)
                        vset = self._setpoints.get((ps_id, slot, channel), 0.0)
                        vmon = ps_iface.read_voltage(slot, channel)
                        imon = ps_iface.read_current(slot, channel)
                channels.append({
                    "ps_id": ps_id,
                    "slot": slot,
                    "channel": channel,
                    "vset": float(vset),
                    "vcorr": float(self._vcorr.get((ps_id, slot, channel), vset)),
                    "vmon": float(vmon),
                    "imon": float(imon),
                    "is_on": bool(status.get("is_on", False)),
                    "tripped": bool(status.get("tripped", False)),
                    "overcurrent": bool(status.get("overcurrent", False)),
                    "overvoltage": bool(status.get("overvoltage", False)),
                    "ramping": bool(status.get("ramping_up", False) or status.get("ramping_down", False)),
                })
            except Exception as exc:
                _LOG.warning("HV poll failed on PS%d ch%d/%d: %s", ps_id, slot, channel, exc)
                # Drop the session so the next poll reconnects a dead link.
                ps_iface.disconnect()
        self._snapshot = {
            "timestamp_ms": int(time.time() * 1000),
            "channels": channels,
        }
        return self._snapshot

    def get_snapshot(self) -> dict:
        return {
            "timestamp_ms": self._snapshot["timestamp_ms"],
            "channels": [dict(ch) for ch in self._snapshot["channels"]],
        }

    def monitoring_sample(self) -> dict:
        channels = self._snapshot["channels"]
        return {
            "timestamp_ms": np.uint64(self._snapshot["timestamp_ms"]),
            "hv_vset": [ch["vset"] for ch in channels],
            "hv_vmon": [ch["vmon"] for ch in channels],
            "hv_imon": [ch["imon"] for ch in channels],
            "hv_vcorr": [ch["vcorr"] for ch in channels],
            "is_on": [ch["is_on"] for ch in channels],
            "tripped": [ch["tripped"] for ch in channels],
            "overcurrent": [ch["overcurrent"] for ch in channels],
            "overvoltage": [ch["overvoltage"] for ch in channels],
            "env_values": list(self._env_values),
        }


class ScanWriter:
    """Buffer all scan points and write the hierarchical scan ROOT file."""

    def __init__(
        self,
        file_path: Path,
        experiment: "Experiment",
        scan_parameters: dict,
        point_voltages: list[float],
        autosave_interval_events: int = 100,
        autosave_interval_seconds: float = 30.0,
        scan_id: Optional[int] = None,
    ):
        self.file_path = Path(file_path)
        self.experiment = experiment
        self.scan_parameters = scan_parameters
        self.point_voltages = list(point_voltages)
        self.scan_id = scan_id if scan_id is not None else 0
        self.status = "running"
        self.started_at = datetime.now(UTC).isoformat()
        self.point_durations: dict[int, float] = {}
        self.point_events: dict[int, list[dict]] = {}
        self.point_hv: dict[int, list[dict]] = {}
        self.point_status: dict[int, str] = {}
        self.adjustments: list[dict] = []
        self.env_correction: dict[str, Any] = {
            "mode": str(scan_parameters.get("env_correction_mode", "active")),
            "status": "idle",
            "detectors": {},
        }
        self.autosave_interval_events = autosave_interval_events
        self.autosave_interval_seconds = autosave_interval_seconds
        self._events_since_flush = 0
        self._last_flush = time.monotonic()

    def add_point(self, point_index: int) -> None:
        self.point_events.setdefault(point_index, [])
        self.point_hv.setdefault(point_index, [])
        self.point_status.setdefault(point_index, "acquiring")

    def write_event(self, point_index: int, event: dict) -> None:
        self.add_point(point_index)
        self.point_events[point_index].append(event)
        self._events_since_flush += 1
        self.maybe_autosave()

    def write_hv_sample(self, point_index: int, sample: dict) -> None:
        self.add_point(point_index)
        self.point_hv[point_index].append(sample)
        self.maybe_autosave()

    def write_adjustment(self, row: dict) -> None:
        self.adjustments.append(row)
        self.maybe_autosave()

    def set_env_correction(self, summary: dict) -> None:
        self.env_correction = dict(summary)

    def finish_point(
        self,
        point_index: int,
        duration_seconds: float,
        *,
        status: str = "completed",
    ) -> None:
        self.point_durations[point_index] = float(duration_seconds)
        self.point_status[point_index] = status
        self.flush()

    def manifest(self) -> dict:
        points = []
        for index, voltage in enumerate(self.point_voltages):
            point = {
                "point_index": index,
                "status": self.point_status.get(index, "pending"),
                "events": len(self.point_events.get(index, [])),
                "hv_samples": len(self.point_hv.get(index, [])),
                "duration_seconds": self.point_durations.get(index),
            }
            if isinstance(voltage, dict):
                point["voltages"] = {k: float(v) for k, v in voltage.items()}
            else:
                point["voltage"] = float(voltage)
            points.append(point)
        return {
            "scan_id": self.scan_id,
            "file": self.file_path.name,
            "status": self.status,
            "experiment_name": getattr(self.experiment, "name", ""),
            "started_at": self.started_at,
            "updated_at": datetime.now(UTC).isoformat(),
            "scan_parameters": self.scan_parameters,
            "points": points,
            "total_events": sum(len(v) for v in self.point_events.values()),
            "total_adjustments": len(self.adjustments),
            "env_correction": dict(self.env_correction),
        }

    def write_manifest(self) -> None:
        path = self.file_path.parent / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(json.dumps(self.manifest(), indent=2))
        os.replace(tmp_path, path)

    def maybe_autosave(self) -> None:
        elapsed = time.monotonic() - self._last_flush
        if (
            self._events_since_flush >= self.autosave_interval_events
            or elapsed >= self.autosave_interval_seconds
        ):
            self.flush()

    def _meta(self) -> ak.Array:
        definition_hash = hashlib.sha256(
            json.dumps(self.experiment.to_dict(), sort_keys=True).encode()
        ).hexdigest()
        point_indices = list(range(len(self.point_voltages)))
        # Per-channel points carry a voltage per HV channel; the scalar
        # point_voltages column then holds the first channel's value and the
        # full matrix lives in point_channel_voltages (point-major order).
        channel_keys: list[str] = []
        channel_values: list[float] = []
        point_voltages: list[float] = []
        for point in self.point_voltages:
            if isinstance(point, dict):
                if not channel_keys:
                    channel_keys = list(point.keys())
                point_voltages.append(float(point[channel_keys[0]]) if channel_keys else 0.0)
                channel_values.extend(
                    float(point.get(key, 0.0)) for key in channel_keys
                )
            else:
                point_voltages.append(float(point))
        point_durations = [float(self.point_durations.get(i, 0.0)) for i in point_indices]
        detector_names = [d.name for d in getattr(self.experiment, "detectors", [])]
        detector_setpoints = [
            float(v)
            for d in getattr(self.experiment, "detectors", [])
            for v in d.working_values.values()
        ]
        point_parameters = ak.Array([{
            "point_voltages": np.asarray(point_voltages, dtype=np.float32),
            "point_durations": np.asarray(point_durations, dtype=np.float32),
            "point_indices": np.asarray(point_indices, dtype=np.int32),
            **(
                {
                    "point_channel_keys": channel_keys,
                    "point_channel_voltages": np.asarray(
                        channel_values, dtype=np.float32
                    ),
                }
                if channel_keys
                else {}
            ),
        }])
        setpoints = _list_column([detector_setpoints], np.float32)
        return ak.Array({
            "experiment_definition_hash": np.asarray([definition_hash]),
            "scan_parameters": ak.Array([{
                "trigger_mode": str(self.scan_parameters["trigger_mode"]),
                "trigger_rate_hz": float(self.scan_parameters.get("trigger_rate_hz") or 0.0),
                "triggers_per_point": int(self.scan_parameters["triggers_per_point"]),
                "hv_monitoring_rate_hz": float(self.scan_parameters["hv_monitoring_rate_hz"]),
                "autosave_interval_events": int(self.scan_parameters["autosave_interval_events"]),
                "autosave_interval_seconds": int(self.scan_parameters["autosave_interval_seconds"]),
                "env_correction_mode": str(self.scan_parameters.get("env_correction_mode", "active")),
            }]),
            "point_parameters": point_parameters,
            "detector_names": _string_list(detector_names),
            "detector_setpoints": setpoints,
            "module_serials": _empty_string_list(),
            "module_firmware": _empty_string_list(),
        })

    def flush(self) -> None:
        """Atomically rewrite the scan file with everything buffered so far."""
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.file_path.with_name(self.file_path.name + ".tmp")
        with uproot.recreate(str(tmp_path)) as root_file:
            for point_index in sorted(self.point_events):
                events = self.point_events[point_index]
                hv_samples = self.point_hv.get(point_index, [])
                if events:
                    schema = _record_schema(events)
                    root_file.mktree(
                        f"point_{point_index:03d}/events",
                        _records_to_columns(events, schema),
                    )
                if hv_samples:
                    schema = _record_schema(hv_samples)
                    root_file.mktree(
                        f"point_{point_index:03d}/hv_monitoring",
                        _records_to_columns(hv_samples, schema),
                    )
            if self.adjustments:
                schema = _record_schema(self.adjustments)
                root_file.mktree(
                    "hv_adjustments", _records_to_columns(self.adjustments, schema)
                )
            root_file["meta"] = self._meta()
        os.replace(tmp_path, self.file_path)
        self._events_since_flush = 0
        self._last_flush = time.monotonic()
        self.write_manifest()

    def close(self, *, status: str = "completed") -> None:
        self.status = status
        self.flush()
        self.write_manifest()


class ExperimentScanner:
    """Coordinate HV, VME and digitizer readout across scan voltage points."""

    def __init__(
        self,
        experiment: "Experiment",
        ps_interfaces: dict[int, "CaenPSInterface"],
        vme_modules: dict,
        digitizers: dict,
        output_dir: Path,
        trigger_mode: str = "external",
        trigger_rate_hz: Optional[float] = None,
        triggers_per_point: int = 1000,
        hv_monitoring_rate_hz: float = 1.0,
        autosave_interval_events: int = 100,
        autosave_interval_seconds: int = 30,
        scan_id: int = 1,
        ramp_tolerance_v: float = 1.0,
        ramp_timeout_seconds: float = 300.0,
        hv_channels: Optional[list[tuple[int, int, int]]] = None,
        env_correction_mode: str = "active",
        correction_channels: Optional[list[Any]] = None,
        sensor_reader: Any = None,
        now_fn: Any = None,
        monotonic_fn: Any = None,
        broadcaster: Any = None,
        workflow_run_id: Optional[int] = None,
        persist_db: bool = False,
        notifier: Any = None,
        experiment_id: Optional[int] = None,
        task_index: Optional[int] = None,
    ):
        if trigger_mode not in ("external", "software"):
            raise ValueError("trigger_mode must be 'external' or 'software'")
        if triggers_per_point < 0:
            raise ValueError("triggers_per_point must be >= 0")
        if hv_monitoring_rate_hz <= 0:
            raise ValueError("hv_monitoring_rate_hz must be > 0")
        if env_correction_mode not in ("off", "dry_run", "active"):
            raise ValueError("env_correction_mode must be 'off', 'dry_run' or 'active'")
        self.experiment = experiment
        self.ps_interfaces = ps_interfaces
        self.vme_modules = vme_modules
        self.digitizers = digitizers
        self.output_dir = Path(output_dir)
        self.trigger_mode = trigger_mode
        self.trigger_rate_hz = trigger_rate_hz
        self.triggers_per_point = triggers_per_point
        self.hv_monitoring_rate_hz = hv_monitoring_rate_hz
        self.autosave_interval_events = autosave_interval_events
        self.autosave_interval_seconds = autosave_interval_seconds
        self.scan_id = scan_id
        self.ramp_tolerance_v = ramp_tolerance_v
        self.ramp_timeout_seconds = ramp_timeout_seconds
        self.hv_monitor = HVMonitor(ps_interfaces, hv_channels)
        self.env_correction_mode = env_correction_mode
        self._correction_channels = list(correction_channels or [])
        self._sensor_reader = sensor_reader
        self._now_fn = now_fn
        self._monotonic_fn = monotonic_fn
        self.env_controller: Any = None
        self.broadcaster = broadcaster
        self.workflow_run_id = workflow_run_id
        self.persist_db = persist_db
        self.notifier = notifier
        self.experiment_id = experiment_id
        self.task_index = task_index
        self._saved_setpoints: dict[tuple[int, int, int], float] = {}
        self.writer: Optional[ScanWriter] = None
        self._next_hv_poll = 0.0
        self._stop_requested = False
        self._digitizer_configs: dict = {}
        self._active_digitizer_points: list = []
        self._opened_digitizers: list = []
        self._points_total = 0
        self._current_point = -1
        self._scan_started = 0.0

    def stop(self) -> None:
        """Request a graceful stop after the current trigger."""
        self._stop_requested = True

    @property
    def stopped(self) -> bool:
        return self._stop_requested

    def _ensure_saved_setpoints(self) -> None:
        for key in self.hv_monitor.channels:
            self._saved_setpoints.setdefault(
                key, float(self.hv_monitor._setpoints.get(key, 0.0))
            )

    async def _init_env_correction(self) -> None:
        self._ensure_saved_setpoints()
        self.env_controller = EnvCorrectionController(
            mode=self.env_correction_mode,
            channels=self._correction_channels,
            ps_interfaces=self.ps_interfaces,
            hv_monitor=self.hv_monitor,
            saved_setpoints=self._saved_setpoints,
            sensor_reader=self._sensor_reader,
            now_fn=self._now_fn,
            monotonic_fn=self._monotonic_fn,
            ramp_tolerance_v=self.ramp_tolerance_v,
            ramp_timeout_seconds=self.ramp_timeout_seconds,
            abort=lambda: self._stop_requested,
        )
        await self.env_controller.prepare()
        self._update_correction_manifest()

    async def _record_adjustment_rows(self, rows: list[dict]) -> None:
        if not rows:
            return
        for row in rows:
            if self.writer is not None and hasattr(self.writer, "write_adjustment"):
                self.writer.write_adjustment(row)
            payload = dict(row)
            try:
                payload["sensor_inputs"] = json.loads(row["sensor_inputs_json"])
            except (KeyError, ValueError):
                payload["sensor_inputs"] = {}
            level = "warning" if row.get("status") in (
                "stale_sensor_hold",
                "formula_error",
                "write_failed",
            ) else "info"
            await self._emit("hv_adjustment", level=level, **payload)
        if getattr(self, "persist_db", False):
            from . import db_log

            db_log.log_hv_adjustments(
                rows, workflow_run_id=self.workflow_run_id, task_run_id=self.scan_id
            )
        warning_statuses = {
            str(row.get("status"))
            for row in rows
            if row.get("status") in ("stale_sensor_hold", "formula_error", "write_failed")
        }
        if (
            warning_statuses
            and self.notifier is not None
            and self.experiment_id is not None
        ):
            try:
                from .notifications import WARNING

                result = self.notifier.notify(
                    int(self.experiment_id),
                    WARNING,
                    "HV correction warning",
                    "Environmental HV correction is holding setpoints: "
                    + ", ".join(sorted(warning_statuses)),
                )
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                _LOG.warning("Failed to notify HV correction warning: %s", exc)
        self._update_correction_manifest()

    async def _maybe_run_env_correction(self) -> None:
        if self.env_controller is None or not self.env_controller.due():
            return
        rows = await self.env_controller.run_due()
        await self._record_adjustment_rows(rows)

    def _update_correction_manifest(self) -> None:
        if self.env_controller is None:
            return
        payload = {
            "mode": self.env_correction_mode,
            "status": self.env_controller.status_summary(),
            "detectors": dict(self.env_controller.last_status),
        }
        manifest = getattr(self, "manifest", None)
        if manifest is not None:
            manifest.data["env_correction"] = payload
            manifest.write()
        elif self.writer is not None and hasattr(self.writer, "set_env_correction"):
            self.writer.set_env_correction(payload)

    async def _emit(self, event_type: str, **payload: Any) -> None:
        message = {"type": event_type, **payload}
        if self.broadcaster is not None:
            try:
                result = self.broadcaster.broadcast(message)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                _LOG.warning("Failed to broadcast %s event: %s", event_type, exc)
        if event_type == "disk_warning":
            _LOG.warning("%s", payload.get("message", "Disk space low"))
        elif event_type == "hv_trip":
            _LOG.error("%s", payload.get("message", "HV trip"))

    def progress(self) -> dict:
        """Live counters for the dashboard."""
        voltages = None
        triggers = 0
        if self.writer is not None and 0 <= self._current_point < len(self.writer.point_voltages):
            voltages = self.writer.point_voltages[self._current_point]
            triggers = len(self.writer.point_events.get(self._current_point, []))
        return {
            "kind": "scan",
            "scan_type": "unified_scan",
            "point_index": self._current_point,
            "points_total": self._points_total,
            "elapsed_s": (
                max(0.0, time.monotonic() - self._scan_started)
                if self._scan_started
                else 0.0
            ),
            "voltages": voltages,
            "triggers": triggers,
            "triggers_target": self.triggers_per_point or None,
            "samples": None,
            "samples_target": None,
        }

    async def run(
        self,
        voltage_points: list[float],
        channel_points: Optional[dict[tuple[int, int, int], list[float]]] = None,
    ) -> Path:
        """Run the scan through all voltage points and return the ROOT path.

        With ``channel_points`` each point sets every listed channel to its
        own value for that point (all lists must have the same length);
        unlisted channels are left untouched. Without it, every point applies
        one common voltage to all HV channels.
        """
        points: list[Any]
        if channel_points:
            lengths = {len(values) for values in channel_points.values()}
            if len(lengths) != 1:
                raise ValueError(
                    f"Per-channel voltage points must all have the same length, got {sorted(lengths)}"
                )
            count = lengths.pop()
            if count == 0:
                raise ValueError("Per-channel voltage points must not be empty")
            known = set(self.hv_monitor.channels)
            unknown = [key for key in channel_points if key not in known]
            if unknown:
                raise ValueError(f"Voltage points for unknown HV channels: {unknown}")
            point_targets = [
                {key: float(channel_points[key][idx]) for key in channel_points}
                for idx in range(count)
            ]
            points = [
                {
                    f"{ps_id}:{slot}:{channel}": value
                    for (ps_id, slot, channel), value in sorted(targets.items())
                }
                for targets in point_targets
            ]
        else:
            points = [float(v) for v in voltage_points]
            point_targets = [{} for _ in points]
        if (
            self.trigger_mode == "external"
            and not self.vme_modules
            and not self.digitizers
        ):
            raise ValueError(
                "External trigger mode needs at least one VME module or digitizer; "
                "with none installed no triggers can arrive"
            )
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._stop_requested = False
        self._points_total = len(points)
        self._current_point = -1
        self._scan_started = time.monotonic()
        if self.workflow_run_id is not None and self.task_index is not None:
            file_name = f"scan_{self.workflow_run_id:04d}_t{self.task_index}.root"
        else:
            file_name = f"scan_{self.scan_id:06d}.root"
        file_path = self.output_dir / file_name
        self.writer = ScanWriter(
            file_path,
            self.experiment,
            scan_parameters={
                "trigger_mode": self.trigger_mode,
                "trigger_rate_hz": self.trigger_rate_hz,
                "triggers_per_point": self.triggers_per_point,
                "hv_monitoring_rate_hz": self.hv_monitoring_rate_hz,
                "autosave_interval_events": self.autosave_interval_events,
                "autosave_interval_seconds": self.autosave_interval_seconds,
                "env_correction_mode": self.env_correction_mode,
            },
            point_voltages=points,
            autosave_interval_events=self.autosave_interval_events,
            autosave_interval_seconds=self.autosave_interval_seconds,
            scan_id=self.scan_id,
        )
        try:
            await self._configure_vme_modules()
            await self._configure_digitizers()
            await self._init_env_correction()
            for point_idx, voltage in enumerate(points):
                if self._stop_requested:
                    break
                self._current_point = point_idx
                await self._run_point(point_idx, voltage, point_targets[point_idx])
            if self._stop_requested:
                self._leave_hv_safe()
                self.writer.close(status="stopped")
            else:
                self.writer.close(status="completed")
            return file_path
        except asyncio.CancelledError:
            # Grace-cancel from the orchestrator after a stop that did not
            # take effect: leave HV safe and close out as stopped, then
            # return normally so the task reports the stop.
            self._stop_requested = True
            try:
                asyncio.current_task().uncancel()
            except Exception:
                pass
            _LOG.warning("Scan cancelled; leaving HV safe")
            self._leave_hv_safe()
            if self.writer is not None:
                try:
                    self.writer.close(status="stopped")
                except Exception:
                    _LOG.exception("Failed to close scan file after cancellation")
            return file_path
        except Exception:
            self.writer.status = "failed"
            for idx, point_status in self.writer.point_status.items():
                if point_status == "acquiring":
                    self.writer.point_status[idx] = "failed"
            try:
                self.writer.flush()
            except Exception:
                _LOG.exception("Failed to flush scan file after error")
            self._leave_hv_safe()
            raise
        finally:
            await self._close_digitizers()

    async def _run_point(
        self,
        point_idx: int,
        voltage: float | dict,
        point_targets: Optional[dict[tuple[int, int, int], float]] = None,
    ) -> None:
        per_channel = isinstance(voltage, dict)
        base_targets: dict[tuple[int, int, int], float] = (
            dict(point_targets or voltage) if per_channel else {}
        )
        label = (
            ", ".join(f"PS{p} ch{s}/{c}={v:.1f}V" for (p, s, c), v in sorted(base_targets.items()))
            if per_channel
            else f"{voltage:.1f} V"
        )
        _LOG.info("Point %d: setting voltage to %s", point_idx, label)
        self.writer.add_point(point_idx)
        point_start = time.monotonic()
        targets: dict[tuple[int, int, int], float] = {}
        if self.env_controller is not None:
            if per_channel:
                commanded = {
                    (ch.ps_id, ch.slot, ch.channel): base_targets[
                        (ch.ps_id, ch.slot, ch.channel)
                    ]
                    for ch in self.env_controller.channels
                    if (ch.ps_id, ch.slot, ch.channel) in base_targets
                }
                self.env_controller.set_working_value(commanded)
            else:
                self.env_controller.set_working_value(float(voltage))
                commanded = {
                    (ch.ps_id, ch.slot, ch.channel): float(voltage)
                    for ch in self.env_controller.channels
                }
            resolved, rows = await self.env_controller.resolve_commanded(commanded)
            targets.update(resolved)
            await self._record_adjustment_rows(rows)
        targets = {**base_targets, **targets}
        self._set_voltage(None if per_channel else voltage, targets)
        settled = await self._wait_for_ramp(None if per_channel else voltage, targets)
        if not settled:
            duration = time.monotonic() - point_start
            self.writer.finish_point(point_idx, duration, status="stopped")
            _LOG.info("Point %d stopped during ramp", point_idx)
            return
        self._clear_vme_modules()

        # Always take at least one monitoring sample per point.
        self._poll_and_record_hv(point_idx)
        self._next_hv_poll = time.monotonic() + 1.0 / self.hv_monitoring_rate_hz

        await self._begin_digitizer_point(
            point_idx, None if per_channel else voltage, targets
        )
        if self.trigger_mode == "software":
            triggerable = any(
                hasattr(m, "trigger") or hasattr(m, "software_trigger")
                for m in self.vme_modules.values()
            ) or any(hasattr(d, "send_sw_trigger") for d in self.digitizers.values())
            if not triggerable:
                _LOG.warning(
                    "Point %d: software trigger mode but no VME module or "
                    "digitizer can be triggered; events will be empty",
                    point_idx,
                )
        events_written = 0
        next_trigger = time.monotonic()
        try:
            while events_written < self.triggers_per_point and not self._stop_requested:
                await self._maybe_run_env_correction()
                self._maybe_poll_and_record_hv(point_idx)
                await self._send_trigger()
                written_this_iter = 0
                for vme_events, flags in self._read_vme_batch():
                    if events_written >= self.triggers_per_point or self._stop_requested:
                        break
                    if (
                        self.trigger_mode == "external"
                        and not vme_events
                        and not self.digitizers
                    ):
                        # No hardware data arrived: an external trigger never
                        # happened, so there is no event to record.
                        continue
                    event = await self._read_event(events_written, vme_events, flags)
                    self.writer.write_event(point_idx, event)
                    events_written += 1
                    written_this_iter += 1
                if self.trigger_mode == "software" and self.trigger_rate_hz and self.trigger_rate_hz > 0:
                    if events_written < self.triggers_per_point:
                        period = 1.0 / self.trigger_rate_hz
                        next_trigger += period
                        delay = next_trigger - time.monotonic()
                        if delay > 0:
                            await asyncio.sleep(delay)
                        else:
                            # Behind schedule: re-anchor but always yield.
                            next_trigger = _next_slot(
                                next_trigger, period, time.monotonic()
                            )
                            await asyncio.sleep(0)
                elif (
                    self.trigger_mode == "external"
                    and written_this_iter == 0
                    and not self._stop_requested
                ):
                    await asyncio.sleep(0.01)
        finally:
            await self._end_digitizer_point()

        duration = time.monotonic() - point_start
        status = "stopped" if self._stop_requested else "completed"
        self.writer.finish_point(point_idx, duration, status=status)
        _LOG.info("Point %d %s: %d events", point_idx, status, events_written)

    def _set_voltage(
        self,
        voltage: Optional[float],
        targets: Optional[dict[tuple[int, int, int], float]] = None,
    ) -> None:
        for ps_id, slot, channel in self.hv_monitor.channels:
            key = (ps_id, slot, channel)
            if voltage is None and key not in (targets or {}):
                continue  # per-channel point: leave unlisted channels alone
            target = float((targets or {}).get(key, voltage))
            ps_iface = self.ps_interfaces[ps_id]
            with ps_session(ps_iface):
                ps_iface.set_voltage(slot, channel, target)
                ps_iface.power_on(slot, channel)
            self.hv_monitor.set_setpoint(ps_id, slot, channel, target)
            self._saved_setpoints[key] = target

    def _leave_hv_safe(self) -> None:
        """Best-effort ramp to zero and power off on abort/stop."""
        for ps_id, slot, channel in self.hv_monitor.channels:
            ps_iface = self.ps_interfaces[ps_id]
            try:
                with ps_session(ps_iface):
                    ps_iface.set_voltage(slot, channel, 0.0)
                    ps_iface.power_off(slot, channel)
                self.hv_monitor.set_setpoint(ps_id, slot, channel, 0.0)
                self._saved_setpoints[(ps_id, slot, channel)] = 0.0
            except Exception as exc:
                _LOG.warning("HV safe shutdown failed on PS%d ch%d/%d: %s", ps_id, slot, channel, exc)

    async def _wait_for_ramp(
        self,
        target_voltage: Optional[float],
        targets: Optional[dict[tuple[int, int, int], float]] = None,
    ) -> bool:
        """Wait for ramp targets to settle. Returns False when stopped."""
        deadline = time.monotonic() + self.ramp_timeout_seconds
        near: dict[tuple[int, int, int], int] = {}
        while True:
            if self._stop_requested:
                return False
            if time.monotonic() > deadline:
                raise TimeoutError(f"Ramp timeout after {self.ramp_timeout_seconds}s")
            all_settled = True
            for ps_id, slot, channel in self.hv_monitor.channels:
                key = (ps_id, slot, channel)
                if target_voltage is None and key not in (targets or {}):
                    continue  # per-channel point: only listed channels ramp
                target = float((targets or {}).get(key, target_voltage))
                ps_iface = self.ps_interfaces[ps_id]
                with ps_session(ps_iface):
                    status = ps_iface.read_status(slot, channel)
                    if (
                        status.get("tripped")
                        or status.get("overcurrent")
                        or status.get("overvoltage")
                    ):
                        raise HVTripError(
                            f"PS{ps_id} ch{slot}/{channel} tripped during ramp"
                        )
                    vmon = ps_iface.read_voltage(slot, channel)
                # Match the detector-display tolerance: regulation offset
                # grows with the setpoint, a flat 1 V waits forever.
                tolerance_v = max(self.ramp_tolerance_v, abs(target) * 0.10)
                ramping = status.get("ramping_up") or status.get("ramping_down")
                close = abs(vmon - target) <= tolerance_v
                if close and not ramping:
                    near.pop(key, None)
                    continue
                # The CAEN ramping bit can stick; trust two in-tolerance reads.
                if close:
                    near[key] = near.get(key, 0) + 1
                    if near[key] >= 2:
                        continue
                else:
                    near[key] = 0
                all_settled = False
            if all_settled:
                return True
            await asyncio.sleep(0.05)

    def _poll_and_record_hv(self, point_idx: int) -> None:
        snapshot = self.hv_monitor.poll()
        self.writer.write_hv_sample(point_idx, self.hv_monitor.monitoring_sample())
        faults = [
            ch for ch in snapshot["channels"]
            if ch["tripped"] or ch["overcurrent"] or ch["overvoltage"]
        ]
        if faults:
            details = ", ".join(
                f"PS{ch['ps_id']} ch{ch['slot']}/{ch['channel']}" for ch in faults
            )
            raise HVTripError(f"HV fault detected: {details}")

    def _maybe_poll_and_record_hv(self, point_idx: int) -> None:
        now = time.monotonic()
        if now >= self._next_hv_poll:
            self._poll_and_record_hv(point_idx)
            self._next_hv_poll = _next_slot(
                self._next_hv_poll, 1.0 / self.hv_monitoring_rate_hz, now
            )

    # ── VME ─────────────────────────────────────────────────────

    def _module_name(self, key) -> str:
        _, base_address = key
        for crate in getattr(self.experiment, "vme_crates", []):
            for module in crate.modules:
                if module.base_address == base_address:
                    return module.name.lower().replace(" ", "_")
        return f"vme_{base_address:x}"

    @staticmethod
    def _is_tdc(module) -> bool:
        model = str(getattr(module, "model", "") or "")
        class_name = type(module).__name__
        return (
            model.startswith(("V1190", "V1290"))
            or "1190" in class_name
            or "1290" in class_name
            or hasattr(module, "n_tdcs")
        )

    @staticmethod
    def _is_sim(module) -> bool:
        return not hasattr(module, "read_events")

    async def _configure_vme_modules(self) -> None:
        self._clear_vme_modules()

    def _clear_vme_modules(self) -> None:
        for module in self.vme_modules.values():
            if self._is_tdc(module):
                if hasattr(module, "software_clear"):
                    module.software_clear()
                elif hasattr(module, "clear_data"):
                    module.clear_data()
            elif hasattr(module, "clear_data"):
                module.clear_data()

    def _module_status_flags(self) -> int:
        flags = 0
        for module in self.vme_modules.values():
            read_status = getattr(module, "read_status", None)
            if read_status is None:
                continue
            try:
                status = read_status()
            except Exception:
                continue
            if isinstance(status, dict) and status.get("trigger_lost"):
                flags |= STATUS_TRIGGER_LOST
        return flags

    def _align_module_events(
        self, module_events: dict[str, list]
    ) -> list[tuple[dict[str, Any], Optional[int]]]:
        names = list(module_events)
        all_events = [ev for evs in module_events.values() for ev in evs]
        if all_events and all(getattr(ev, "counter", None) is not None for ev in all_events):
            maps = {
                name: {ev.counter: ev for ev in module_events[name]}
                for name in names
            }
            counters = sorted(set().union(*(set(m) for m in maps.values())))
            return [
                ({name: maps[name].get(counter) for name in names}, counter)
                for counter in counters
            ]
        max_len = max((len(module_events[name]) for name in names), default=0)
        return [
            (
                {
                    name: (
                        module_events[name][i]
                        if i < len(module_events[name])
                        else None
                    )
                    for name in names
                },
                None,
            )
            for i in range(max_len)
        ]

    def _read_vme_batch(self) -> list[tuple[dict[str, Any], int]]:
        if not self.vme_modules:
            return [({}, STATUS_OK)]

        module_events: dict[str, list] = {}
        any_events = False
        for key, module in self.vme_modules.items():
            name = self._module_name(key)
            events = list(self._read_module_events(module, self._is_tdc(module)) or [])
            module_events[name] = events
            any_events = any_events or bool(events)

        base_flags = self._module_status_flags()
        if not any_events:
            self._clear_vme_modules()
            return [({}, base_flags | STATUS_MISSING_MODULE_DATA | STATUS_COUNTER_MISMATCH)]

        aligned = self._align_module_events(module_events)
        batches: list[tuple[dict[str, Any], int]] = []
        needs_resync = bool(base_flags & STATUS_TRIGGER_LOST)
        for per_module, counter in aligned:
            flags = base_flags
            if any(ev is None for ev in per_module.values()):
                flags |= STATUS_MISSING_MODULE_DATA
            counters = [
                getattr(ev, "counter", None)
                for ev in per_module.values()
                if ev is not None
            ]
            if len(counters) != len(per_module) or (
                any(c is not None for c in counters) and len(set(counters)) > 1
            ):
                flags |= STATUS_COUNTER_MISMATCH
            if flags:
                needs_resync = True
                _LOG.warning(
                    "VME alignment issue at counter %s: status=%d (%s)",
                    counter,
                    flags,
                    {name: getattr(ev, "counter", None) for name, ev in per_module.items()},
                )
            batches.append((per_module, flags))
        if needs_resync:
            self._clear_vme_modules()
        return batches or [({}, base_flags | STATUS_MISSING_MODULE_DATA)]

    async def _send_trigger(self) -> None:
        if self.trigger_mode == "software":
            for module in self.vme_modules.values():
                if hasattr(module, "trigger"):
                    module.trigger()
                elif hasattr(module, "software_trigger"):
                    module.software_trigger()
            for digitizer in self.digitizers.values():
                if hasattr(digitizer, "send_sw_trigger"):
                    await self._maybe_await(digitizer.send_sw_trigger())
            return

        # External trigger: the pulse goes directly to every module; wait for
        # data-ready rather than sending anything over the V1718 bridge.
        if not self.vme_modules:
            return
        if not any(hasattr(module, "data_ready") for module in self.vme_modules.values()):
            await asyncio.sleep(0.001)
            return
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            ready = [
                bool(getattr(module, "data_ready")())
                for module in self.vme_modules.values()
                if hasattr(module, "data_ready")
            ]
            if ready and all(ready):
                return
            await asyncio.sleep(0.001)
        raise TimeoutError("External trigger timeout")

    async def _read_event(
        self,
        event_id: int,
        vme_events: Optional[dict[str, Any]] = None,
        status: int = STATUS_OK,
    ) -> dict:
        event = {
            "event_id": np.int32(event_id),
            "timestamp_ms": np.uint64(int(time.time() * 1000)),
            "event_status": np.int32(status),
        }
        vme_events = vme_events or {}

        for key, module in self.vme_modules.items():
            name = self._module_name(key)
            is_tdc = self._is_tdc(module)
            mod_event = vme_events.get(name)
            if mod_event is not None:
                hits = mod_event.hits
                event[f"{name}_n_hits"] = np.int32(len(hits))
                event[f"{name}_channel"] = [int(hit.channel) for hit in hits]
                if is_tdc:
                    event[f"{name}_time_ps"] = [int(hit.time_ps) for hit in hits]
                else:
                    event[f"{name}_adc"] = [int(hit.adc) for hit in hits]
            else:
                event[f"{name}_n_hits"] = np.int32(0)
                event[f"{name}_channel"] = []
                if is_tdc:
                    event[f"{name}_time_ps"] = []
                else:
                    event[f"{name}_adc"] = []

        for dig_id, digitizer in self.digitizers.items():
            waveforms = []
            if hasattr(digitizer, "read_event"):
                waveforms = await self._maybe_await(digitizer.read_event())
            if not waveforms:
                continue
            enabled = list(getattr(digitizer, "enabled_channels", []) or [])
            for ch_idx, waveform in enumerate(waveforms):
                if waveform is None:
                    continue
                channel = enabled[ch_idx] if ch_idx < len(enabled) else ch_idx
                event[f"digitizer_{dig_id}_ch{channel}_waveform"] = [
                    float(x) for x in waveform
                ]
        return event

    def _read_module_events(self, module, is_tdc: bool) -> list:
        if not self._is_sim(module):
            return list(module.read_events())
        if is_tdc:
            from ..hardware.vme.v1x90 import Resolution, decode_tdc

            model = str(getattr(module, "model", "V1190A"))
            words = module.blt_read(0, 16384)
            return decode_tdc(words, board=model, resolution=Resolution.T100)
        from ..hardware.vme.v965 import decode_v965

        words = module.blt_read(0, 1088)
        return decode_v965(words, getattr(module, "n_channels", 16))

    # ── Digitizer ───────────────────────────────────────────────

    async def _configure_digitizers(self) -> None:
        configs = {}
        for digitizer_def in getattr(self.experiment, "digitizers", []):
            cfg = digitizer_def.to_dict()
            cfg["number_of_triggers"] = self.triggers_per_point
            sampling_ghz = cfg.pop("sampling_frequency_ghz", None)
            if sampling_ghz is not None:
                cfg["sampling_frequency_hz"] = float(sampling_ghz) * 1e9
            if cfg.get("record_length") is not None:
                cfg["record_length"] = int(cfg["record_length"])
            cfg["post_trigger_size"] = int(cfg.get("post_trigger_size", 0))
            cfg["dc_offset"] = cfg.get("dc_offset", 0)
            if self.trigger_mode == "software":
                cfg["trigger_mode"] = "random"
            elif getattr(digitizer_def, "fast_trigger", False):
                # Task-level external trigger maps to the DT5742 TR0 fast
                # trigger with the definition's comparator settings.
                # Scalar mV values replicate per group (2 groups on DT5742);
                # lists are applied per group in order.
                cfg["trigger_mode"] = "fast"

                def _per_group(value):
                    if isinstance(value, (list, tuple)):
                        if len(value) > 2:
                            raise ValueError(
                                "fast trigger values must have at most 2 entries (one per group)"
                            )
                        return list(value)
                    return [value, value]

                cfg["fast_trigger_thresholds"] = [
                    _tr0_threshold_mv_to_code(v)
                    for v in _per_group(digitizer_def.fast_trigger_threshold_mv)
                ]
                cfg["fast_trigger_dc_offsets"] = [
                    _tr0_dc_offset_mv_to_code(v)
                    for v in _per_group(digitizer_def.fast_trigger_offset_mv)
                ]
                cfg["fast_trigger_edge"] = digitizer_def.fast_trigger_edge
                cfg["fast_trigger_digitizing"] = (
                    digitizer_def.fast_trigger_digitizing
                )
            else:
                cfg["trigger_mode"] = "external"
            configs[digitizer_def.link] = cfg
        self._digitizer_configs = configs

        self._opened_digitizers = []
        for dig_id, digitizer in self.digitizers.items():
            cfg = configs.get(dig_id, {})
            if hasattr(digitizer, "write_root"):
                digitizer.write_root = False
            if hasattr(digitizer, "open"):
                await self._maybe_await(digitizer.open())
                self._opened_digitizers.append(digitizer)
            if hasattr(digitizer, "configure"):
                await self._maybe_await(digitizer.configure(cfg))

    async def _begin_digitizer_point(
        self,
        point_idx: int,
        voltage: Optional[float],
        targets: Optional[dict[tuple[int, int, int], float]] = None,
    ) -> None:
        self._active_digitizer_points = []
        hv_channels = [
            {
                "slot": slot,
                "channel": channel,
                "voltage": float(
                    (targets or {}).get(
                        (ps_id, slot, channel),
                        voltage
                        if voltage is not None
                        else self._saved_setpoints.get((ps_id, slot, channel), 0.0),
                    )
                ),
            }
            for ps_id, slot, channel in self.hv_monitor.channels
        ]
        for dig_id, digitizer in self.digitizers.items():
            if not hasattr(digitizer, "begin_point"):
                continue
            cfg = dict(self._digitizer_configs.get(dig_id, {}))
            cfg.setdefault("number_of_triggers", self.triggers_per_point)
            await self._maybe_await(
                digitizer.begin_point(
                    str(self.output_dir),
                    point_idx,
                    cfg,
                    hv_channels,
                    self.scan_id,
                )
            )
            self._active_digitizer_points.append(digitizer)

    async def _end_digitizer_point(self) -> None:
        active = self._active_digitizer_points
        self._active_digitizer_points = []
        for digitizer in active:
            if hasattr(digitizer, "end_point"):
                await self._maybe_await(digitizer.end_point())

    async def _close_digitizers(self) -> None:
        opened = self._opened_digitizers
        self._opened_digitizers = []
        for digitizer in reversed(opened):
            close = getattr(digitizer, "close", None)
            if close is not None:
                try:
                    await self._maybe_await(close())
                except Exception as exc:
                    _LOG.warning("Failed to close digitizer: %s", exc)

    @staticmethod
    async def _maybe_await(value):
        if inspect.isawaitable(value):
            return await value
        return value


def __getattr__(name: str):
    if name in ("RunWriter", "StableRunManifest", "StableRunScanner"):
        from . import stable_run

        return getattr(stable_run, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
