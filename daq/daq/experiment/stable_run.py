"""Stable-run scanner with chunked ROOT output, disk guards and pause/resume.

Each chunk is an immutable ``chunk_NNNNNN.root`` file with root-level
``events`` and ``hv_monitoring`` trees plus a ``meta`` RNTuple. The active
chunk is atomically rewritten on periodic AutoSave and closed before the next
chunk opens. ``PAUSED_HOLD`` closes the active chunk and resumes on a new one.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

import awkward as ak
import numpy as np
import uproot

from .scanner import (
    HVTripError,
    ExperimentScanner,
    _empty_string_list,
    _list_column,
    _next_slot,
    _record_schema,
    _records_to_columns,
    _string_list,
)
from ..hardware.power import ps_session

_LOG = logging.getLogger("daq.experiment.stable_run")

_DISK_WARNING = "warning"
_EXIT_SETTLE_TIMEOUT = 30.0
_DISK_CRITICAL = "critical"


class StableRunManifest:
    """Manifest shared by all chunks of one stable run."""

    def __init__(
        self,
        output_dir: Path,
        run_id: int,
        experiment: Any,
        parameters: dict,
    ):
        self.output_dir = Path(output_dir)
        self.path = self.output_dir / "manifest.json"
        self.data: dict[str, Any] = {
            "run_id": int(run_id),
            "experiment_name": getattr(experiment, "name", ""),
            "status": "running",
            "started_at": datetime.now(UTC).isoformat(),
            "updated_at": datetime.now(UTC).isoformat(),
            "parameters": dict(parameters),
            "chunks": [],
            "total_chunks": 0,
            "total_events": 0,
            "total_hv_samples": 0,
            "total_adjustments": 0,
        }

    def add_chunk(self, chunk_index: int, file_path: Path) -> dict:
        entry = self.chunk(chunk_index)
        if entry is None:
            entry = {
                "chunk_index": int(chunk_index),
                "file": file_path.name,
                "status": "acquiring",
                "events": 0,
                "hv_samples": 0,
                "adjustments": 0,
                "started_at": datetime.now(UTC).isoformat(),
                "finished_at": None,
                "duration_seconds": None,
            }
            self.data["chunks"].append(entry)
        self._recount()
        return entry

    def chunk(self, chunk_index: int) -> dict | None:
        for entry in self.data["chunks"]:
            if entry["chunk_index"] == chunk_index:
                return entry
        return None

    def update_chunk(self, chunk_index: int, **values) -> None:
        entry = self.chunk(chunk_index)
        if entry is None:
            entry = self.add_chunk(chunk_index, self.output_dir / f"chunk_{chunk_index:06d}.root")
        entry.update(values)
        self._recount()

    def set_status(self, status: str, reason: Optional[str] = None) -> None:
        self.data["status"] = status
        if reason is None:
            self.data.pop("paused_reason", None)
        else:
            self.data["paused_reason"] = reason
        self._recount()

    def _recount(self) -> None:
        self.data["total_chunks"] = len(self.data["chunks"])
        self.data["total_events"] = sum(c.get("events", 0) for c in self.data["chunks"])
        self.data["total_hv_samples"] = sum(
            c.get("hv_samples", 0) for c in self.data["chunks"]
        )
        self.data["total_adjustments"] = sum(
            c.get("adjustments", 0) for c in self.data["chunks"]
        )
        self.data["updated_at"] = datetime.now(UTC).isoformat()

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_name(self.path.name + ".tmp")
        tmp_path.write_text(json.dumps(self.data, indent=2))
        os.replace(tmp_path, self.path)


class RunWriter:
    """Buffer one ``chunk_NNNNNN.root`` chunk and atomically rewrite on AutoSave."""

    def __init__(
        self,
        file_path: Path,
        experiment: Any,
        run_parameters: dict,
        run_id: int = 1,
        chunk_index: int = 1,
        autosave_interval_events: int = 100,
        autosave_interval_seconds: float = 30.0,
        manifest: Optional[StableRunManifest] = None,
    ):
        self.file_path = Path(file_path)
        self.experiment = experiment
        self.run_parameters = dict(run_parameters)
        self.run_id = int(run_id)
        self.chunk_index = int(chunk_index)
        self.autosave_interval_events = autosave_interval_events
        self.autosave_interval_seconds = autosave_interval_seconds
        self.manifest = manifest
        self.status = "acquiring"
        self.started_at = datetime.now(UTC).isoformat()
        self.events: list[dict] = []
        self.hv_samples: list[dict] = []
        self.adjustments: list[dict] = []
        self._started_monotonic = time.monotonic()
        self._last_flush = time.monotonic()
        self._events_since_flush = 0
        if manifest is not None:
            manifest.add_chunk(chunk_index, self.file_path)

    def write_event(self, event: dict) -> None:
        self.events.append(event)
        self._events_since_flush += 1
        self.maybe_autosave()

    def write_hv_sample(self, sample: dict) -> None:
        self.hv_samples.append(sample)
        self.maybe_autosave()

    def write_adjustment(self, row: dict) -> None:
        self.adjustments.append(row)
        self.maybe_autosave()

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
        detector_names = [d.name for d in getattr(self.experiment, "detectors", [])]
        detector_setpoints = [
            float(v)
            for d in getattr(self.experiment, "detectors", [])
            for v in d.working_values.values()
        ]
        p = self.run_parameters
        run_parameters = ak.Array([{
            "trigger_mode": str(p.get("trigger_mode", "external")),
            "duration_s": float(p.get("duration_s") or 0.0),
            "max_events": int(p.get("max_events") or 0),
            "chunk_duration_s": float(p.get("chunk_duration_s", 3600.0)),
            "max_chunk_events": int(p.get("max_chunk_events") or 0),
            "hv_monitoring_rate_hz": float(p.get("hv_monitoring_rate_hz", 1.0)),
            "autosave_interval_events": int(p.get("autosave_interval_events", 100)),
            "autosave_interval_seconds": float(p.get("autosave_interval_seconds", 30.0)),
            "on_exit": str(p.get("on_exit", "standby")),
            "env_correction_mode": str(p.get("env_correction_mode", "active")),
        }])
        return ak.Array({
            "experiment_definition_hash": np.asarray([definition_hash]),
            "run_id": np.asarray([self.run_id], dtype=np.int64),
            "chunk_index": np.asarray([self.chunk_index], dtype=np.int32),
            "run_parameters": run_parameters,
            "detector_names": _string_list(detector_names),
            "detector_setpoints": _list_column([detector_setpoints], np.float32),
            "module_serials": _empty_string_list(),
            "module_firmware": _empty_string_list(),
        })

    def _update_manifest(self, *, closed: bool = False) -> None:
        if self.manifest is None:
            return
        now = time.monotonic()
        values = {
            "file": self.file_path.name,
            "status": "completed" if closed and self.status == "completed" else self.status,
            "events": len(self.events),
            "hv_samples": len(self.hv_samples),
            "adjustments": len(self.adjustments),
            "duration_seconds": now - self._started_monotonic,
        }
        if closed:
            values["finished_at"] = datetime.now(UTC).isoformat()
        self.manifest.update_chunk(self.chunk_index, **values)
        self.manifest.write()

    def flush(self) -> None:
        """Atomically rewrite this chunk with everything buffered so far."""
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.file_path.with_name(self.file_path.name + ".tmp")
        with uproot.recreate(str(tmp_path)) as root_file:
            if self.events:
                schema = _record_schema(self.events)
                root_file.mktree(
                    "events", _records_to_columns(self.events, schema)
                )
            if self.hv_samples:
                schema = _record_schema(self.hv_samples)
                root_file.mktree(
                    "hv_monitoring", _records_to_columns(self.hv_samples, schema)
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
        self._update_manifest()

    def close(self, *, status: str = "completed") -> None:
        self.status = status
        self.flush()
        self._update_manifest(closed=True)


class StableRunScanner(ExperimentScanner):
    """Indefinite acquisition with chunk rotation, disk guards and pause/resume."""

    def __init__(
        self,
        experiment: Any,
        ps_interfaces: dict,
        vme_modules: dict,
        digitizers: dict,
        output_dir: Path,
        *,
        trigger_mode: str = "external",
        run_id: int = 1,
        scan_id: Optional[int] = None,
        duration_s: Optional[float] = None,
        max_events: Optional[int] = None,
        chunk_duration_s: float = 3600.0,
        max_chunk_events: Optional[int] = None,
        hv_monitoring_rate_hz: float = 1.0,
        autosave_interval_events: int = 100,
        autosave_interval_seconds: float = 30.0,
        on_exit: str = "standby",
        hv_channels: Optional[list[tuple[int, int, int]]] = None,
        task_fsm: Any = None,
        broadcaster: Any = None,
        disk_usage_fn: Any = None,
        disk_warning_fraction: float = 0.10,
        disk_critical_fraction: float = 0.02,
        disk_critical_min_free_bytes: int = 1 << 30,
        trigger_rate_hz: Optional[float] = None,
        env_correction_mode: str = "active",
        correction_channels: Optional[list[Any]] = None,
        sensor_reader: Any = None,
        now_fn: Any = None,
        monotonic_fn: Any = None,
        ramp_tolerance_v: float = 1.0,
        ramp_timeout_seconds: float = 300.0,
        workflow_run_id: Optional[int] = None,
        persist_db: bool = False,
        notifier: Any = None,
        experiment_id: Optional[int] = None,
    ):
        super().__init__(
            experiment=experiment,
            ps_interfaces=ps_interfaces,
            vme_modules=vme_modules,
            digitizers=digitizers,
            output_dir=output_dir,
            trigger_mode=trigger_mode,
            triggers_per_point=0,
            hv_monitoring_rate_hz=hv_monitoring_rate_hz,
            autosave_interval_events=autosave_interval_events,
            autosave_interval_seconds=autosave_interval_seconds,
            scan_id=run_id if scan_id is None else scan_id,
            ramp_tolerance_v=ramp_tolerance_v,
            ramp_timeout_seconds=ramp_timeout_seconds,
            hv_channels=hv_channels,
            env_correction_mode=env_correction_mode,
            correction_channels=correction_channels,
            sensor_reader=sensor_reader,
            now_fn=now_fn,
            monotonic_fn=monotonic_fn,
            broadcaster=broadcaster,
            workflow_run_id=workflow_run_id,
            persist_db=persist_db,
            notifier=notifier,
            experiment_id=experiment_id,
        )
        self.run_id = int(self.scan_id)
        self.duration_s = duration_s
        self.max_events = max_events
        self.chunk_duration_s = float(chunk_duration_s)
        self.max_chunk_events = max_chunk_events
        self.on_exit = on_exit
        self.task_fsm = task_fsm
        self.disk_usage_fn = disk_usage_fn
        self.disk_warning_fraction = float(disk_warning_fraction)
        self.disk_critical_fraction = float(disk_critical_fraction)
        self.disk_critical_min_free_bytes = int(disk_critical_min_free_bytes)
        self.trigger_rate_hz = trigger_rate_hz

        self.writer: Optional[RunWriter] = None
        self.manifest: Optional[StableRunManifest] = None
        self.chunk_paths: list[Path] = []
        self._run_parameters = {
            "trigger_mode": trigger_mode,
            "duration_s": duration_s,
            "max_events": max_events,
            "chunk_duration_s": self.chunk_duration_s,
            "max_chunk_events": max_chunk_events,
            "hv_monitoring_rate_hz": hv_monitoring_rate_hz,
            "autosave_interval_events": autosave_interval_events,
            "autosave_interval_seconds": autosave_interval_seconds,
            "on_exit": on_exit,
            "env_correction_mode": env_correction_mode,
        }
        self._saved_setpoints: dict[tuple[int, int, int], float] = {}
        self._next_chunk_index = 1
        self._chunk_started = 0.0
        self._chunk_events = 0
        self._events_total = 0
        self._started = False
        self._pause_requested = False
        self._disk_pause = False
        self._hv_standby_for_pause = False
        self._resume_event = asyncio.Event()
        self._resume_event.set()
        self._last_disk_status: Optional[str] = None
        self._run_started = 0.0
        self._run_finished: Optional[float] = None
        self._next_trigger = 0.0

    def stop(self) -> None:
        self._stop_requested = True
        self._resume_event.set()

    @property
    def paused(self) -> bool:
        return self._pause_requested

    def pause(self) -> None:
        self._pause_requested = True
        self._resume_event.clear()

    def resume(self) -> None:
        self._pause_requested = False
        self._resume_event.set()

    async def _apply_exit_state(self) -> None:
        """Honor ``on_exit``: standby keeps power on, off powers down, keep does nothing."""
        if self.on_exit == "keep":
            return
        if self.on_exit == "off":
            self._leave_hv_safe()
            return
        detector_names = [
            det.name for det in getattr(self.experiment, "detectors", []) if det.name
        ]
        if not detector_names:
            self._leave_hv_safe()
            return
        from .safety import ramp_detectors_to_safe_state

        started = time.monotonic()
        try:
            await asyncio.wait_for(
                ramp_detectors_to_safe_state(
                    detector_names,
                    "standby",
                    ps_interfaces=self.ps_interfaces,
                    timeout=_EXIT_SETTLE_TIMEOUT,
                    abort=lambda: self._stop_requested,
                ),
                timeout=_EXIT_SETTLE_TIMEOUT + 5.0,
            )
        except TimeoutError:
            _LOG.warning(
                "Standby ramp on exit still running after %.0fs; leaving HV to finish it",
                _EXIT_SETTLE_TIMEOUT,
            )
        except Exception:
            _LOG.exception("Standby ramp on exit failed; falling back to safe off")
            self._leave_hv_safe()
        else:
            _LOG.info(
                "Standby ramp on exit %s in %.1fs",
                "aborted" if self._stop_requested else "finished",
                time.monotonic() - started,
            )

    def progress(self) -> dict:
        """Live counters for the dashboard."""
        end = (
            self._run_finished
            if self._run_finished is not None
            else time.monotonic()
        )
        elapsed = max(0.0, end - self._run_started) if self._run_started else 0.0
        chunks = (self.manifest.data.get("chunks") or []) if self.manifest else []
        hv_samples = sum(int(c.get("hv_samples", 0)) for c in chunks)
        adjustments = sum(int(c.get("adjustments", 0)) for c in chunks)
        if self.writer is not None:
            hv_samples += len(self.writer.hv_samples)
            adjustments += len(self.writer.adjustments)
        return {
            "kind": "stable_run",
            "elapsed_s": elapsed,
            "duration_s": self.duration_s,
            "remaining_s": (
                max(0.0, self.duration_s - elapsed)
                if self.duration_s is not None
                else None
            ),
            "events": self._events_total,
            "max_events": self.max_events,
            "chunks": len(self.chunk_paths),
            "hv_samples": hv_samples,
            "adjustments": adjustments,
            "status": self.manifest.data.get("status") if self.manifest else None,
        }

    async def run(self) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._stop_requested = False
        self._pause_requested = False
        self._run_finished = None
        self._disk_pause = False
        self._hv_standby_for_pause = False
        self._resume_event.set()
        self._started = False
        self._events_total = 0
        self._chunk_events = 0
        self.writer = None
        self.chunk_paths = []
        self._next_chunk_index = self._find_next_chunk_index()
        self.manifest = StableRunManifest(
            self.output_dir, self.run_id, self.experiment, self._run_parameters
        )
        self.manifest.write()

        try:
            self._verify_hv_ready()
            self._started = True
            await self._configure_vme_modules()
            await self._configure_digitizers()
            await self._init_env_correction()

            self._run_started = time.monotonic()
            deadline = (
                self._run_started + self.duration_s
                if self.duration_s is not None
                else None
            )
            self._next_hv_poll = 0.0
            self._next_trigger = self._run_started

            while not self._stop_requested:
                if deadline is not None and time.monotonic() >= deadline:
                    break
                if self.max_events is not None and self._events_total >= self.max_events:
                    break

                if self._pause_requested:
                    await self._wait_for_resume()
                    continue

                if self.writer is None:
                    if not await self._ensure_open_chunk():
                        break
                elif self._should_rotate_chunk():
                    await self._close_chunk("completed")
                    if not await self._ensure_open_chunk():
                        break

                if self.writer is None:
                    continue

                await self._maybe_run_env_correction()
                self._maybe_poll_hv()
                await self._send_trigger()
                written_this_iter = 0
                for vme_events, flags in self._read_vme_batch():
                    if self._stop_requested or self._pause_requested:
                        break
                    if (
                        self.trigger_mode == "external"
                        and not vme_events
                        and not self.digitizers
                    ):
                        continue
                    if (
                        self.max_events is not None
                        and self._events_total >= self.max_events
                    ):
                        break
                    event = await self._read_event(
                        self._events_total, vme_events, flags
                    )
                    self.writer.write_event(event)
                    self._events_total += 1
                    self._chunk_events += 1
                    written_this_iter += 1
                    if (
                        self.max_events is not None
                        and self._events_total >= self.max_events
                    ):
                        break
                if self.writer is not None:
                    self.writer.maybe_autosave()
                if self.trigger_rate_hz and self.trigger_rate_hz > 0:
                    period = 1.0 / self.trigger_rate_hz
                    self._next_trigger += period
                    delay = self._next_trigger - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    else:
                        # Behind schedule: re-anchor but always yield, or a
                        # slow iteration would starve the event loop.
                        self._next_trigger = _next_slot(
                            self._next_trigger, period, time.monotonic()
                        )
                        await asyncio.sleep(0)
                elif self.trigger_mode == "external" and written_this_iter == 0:
                    await asyncio.sleep(0.01)
                else:
                    await asyncio.sleep(0)

            self._run_finished = time.monotonic()
            if self._stop_requested:
                await self._close_chunk("stopped")
                self.manifest.set_status("stopped")
                self.manifest.write()
                await self._apply_exit_state()
                return self._last_path()

            await self._close_chunk("completed")
            self.manifest.set_status("completed")
            self.manifest.write()
            if self.on_exit in ("standby", "off"):
                await self._apply_exit_state()
            return self._last_path()

        except HVTripError as exc:
            await self._fail_close("tripped")
            self.manifest.set_status("tripped")
            self.manifest.write()
            self._leave_hv_safe()
            await self._emit(
                "hv_trip", level="critical", message=str(exc), run_id=self.run_id
            )
            raise
        except Exception as exc:
            await self._fail_close("failed")
            self.manifest.set_status("failed")
            self.manifest.write()
            if self._started:
                self._leave_hv_safe()
            _LOG.exception("Stable run failed: %s", exc)
            raise
        finally:
            try:
                await self._end_digitizer_point()
            except Exception:
                _LOG.exception("Failed to stop digitizer acquisition")
            await self._close_digitizers()

    def _last_path(self) -> Path:
        if self.chunk_paths:
            return self.chunk_paths[-1]
        return self.output_dir / f"chunk_{self._next_chunk_index:06d}.root"

    def _find_next_chunk_index(self) -> int:
        max_index = 0
        for path in [*self.output_dir.glob("chunk_*.root"), *self.output_dir.glob("run_*.root")]:
            stem = path.stem
            try:
                max_index = max(max_index, int(stem.rsplit("_", 1)[1]))
            except (IndexError, ValueError):
                continue
        return max_index + 1

    # ── HV ──────────────────────────────────────────────────────

    def _verify_hv_ready(self) -> None:
        snapshot = self.hv_monitor.poll()
        faults = [
            ch for ch in snapshot["channels"]
            if ch["tripped"] or ch["overcurrent"] or ch["overvoltage"]
        ]
        if faults:
            details = ", ".join(
                f"PS{ch['ps_id']} ch{ch['slot']}/{ch['channel']}" for ch in faults
            )
            raise HVTripError(f"HV fault detected: {details}")
        off = [
            ch for ch in snapshot["channels"]
            if not ch["is_on"]
        ]
        if off:
            details = ", ".join(
                f"PS{ch['ps_id']} ch{ch['slot']}/{ch['channel']}" for ch in off
            )
            raise RuntimeError(f"HV channel(s) not powered on: {details}")

        self._saved_setpoints = {}
        for ch in snapshot["channels"]:
            key = (ch["ps_id"], ch["slot"], ch["channel"])
            setpoint = float(ch["vset"])
            if setpoint == 0.0 and ch["vmon"] != 0.0:
                setpoint = float(ch["vmon"])
            self._saved_setpoints[key] = setpoint
            self.hv_monitor.set_setpoint(*key, setpoint)

    def _hv_fault_channels(self, snapshot: dict) -> list[dict]:
        return [
            ch for ch in snapshot["channels"]
            if ch["tripped"]
            or ch["overcurrent"]
            or ch["overvoltage"]
            or not ch["is_on"]
        ]

    def _poll_hv(self, *, record: bool = True) -> dict:
        snapshot = self.hv_monitor.poll()
        if record and self.writer is not None:
            self.writer.write_hv_sample(self.hv_monitor.monitoring_sample())
        faults = self._hv_fault_channels(snapshot)
        if faults:
            details = ", ".join(
                f"PS{ch['ps_id']} ch{ch['slot']}/{ch['channel']}" for ch in faults
            )
            raise HVTripError(f"HV fault detected: {details}")
        return snapshot

    def _maybe_poll_hv(self) -> None:
        now = time.monotonic()
        if now >= self._next_hv_poll:
            self._poll_hv()
            self._next_hv_poll = _next_slot(
                self._next_hv_poll, 1.0 / self.hv_monitoring_rate_hz, now
            )

    async def _restore_hv_setpoints(self) -> None:
        for key in self.hv_monitor.channels:
            ps_id, slot, channel = key
            ps_iface = self.ps_interfaces[ps_id]
            voltage = self._saved_setpoints.get(key, 0.0)
            with ps_session(ps_iface):
                ps_iface.set_voltage(slot, channel, voltage)
                ps_iface.power_on(slot, channel)
            self.hv_monitor.set_setpoint(ps_id, slot, channel, voltage)
        await self._wait_for_saved_setpoints()

    async def _wait_for_saved_setpoints(self) -> None:
        deadline = time.monotonic() + self.ramp_timeout_seconds
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError(
                    f"Ramp timeout after {self.ramp_timeout_seconds}s"
                )
            all_settled = True
            for key in self.hv_monitor.channels:
                ps_id, slot, channel = key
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
                target = self._saved_setpoints.get(key, 0.0)
                if status.get("ramping_up") or status.get("ramping_down"):
                    all_settled = False
                elif abs(vmon - target) > self.ramp_tolerance_v:
                    all_settled = False
            if all_settled:
                return
            await asyncio.sleep(0.01)

    # ── Chunks, disk guards and pause ───────────────────────────

    def _disk_status(self) -> Optional[str]:
        usage = (
            self.disk_usage_fn(self.output_dir)
            if self.disk_usage_fn is not None
            else shutil.disk_usage(self.output_dir)
        )
        total = getattr(usage, "total", 0) or 0
        free = getattr(usage, "free", 0) or 0
        fraction = (free / total) if total > 0 else 1.0
        min_free_critical = (
            total >= self.disk_critical_min_free_bytes
            and free < self.disk_critical_min_free_bytes
        )
        if fraction < self.disk_critical_fraction or min_free_critical:
            return _DISK_CRITICAL
        if fraction < self.disk_warning_fraction:
            return _DISK_WARNING
        return None

    async def _check_disk(self) -> Optional[str]:
        status = self._disk_status()
        if status == _DISK_WARNING and self._last_disk_status != _DISK_WARNING:
            usage = (
                self.disk_usage_fn(self.output_dir)
                if self.disk_usage_fn is not None
                else shutil.disk_usage(self.output_dir)
            )
            fraction = (
                (usage.free / usage.total * 100.0) if usage.total else 0.0
            )
            await self._emit(
                "disk_warning",
                level="warning",
                message=f"Disk space low: {fraction:.1f}% free",
                free_bytes=int(usage.free),
                total_bytes=int(usage.total),
            )
        self._last_disk_status = status
        return status

    async def _ensure_open_chunk(self) -> bool:
        while not self._stop_requested:
            if self._pause_requested:
                await self._wait_for_resume()
                continue
            disk = await self._check_disk()
            if disk == _DISK_CRITICAL:
                self._disk_pause = True
                self.pause()
                await self._emit(
                    "disk_critical",
                    level="critical",
                    message="Disk space critically low; pausing acquisition",
                )
                await self._wait_for_resume()
                continue
            break
        if self._stop_requested:
            return False
        if self._hv_standby_for_pause:
            await self._restore_hv_setpoints()
            self._hv_standby_for_pause = False
        await self._open_chunk_async()
        return True

    def _open_chunk(self) -> None:
        index = self._next_chunk_index
        self._next_chunk_index += 1
        path = self.output_dir / f"chunk_{index:06d}.root"
        self.manifest.add_chunk(index, path)
        self.writer = RunWriter(
            path,
            self.experiment,
            self._run_parameters,
            run_id=self.run_id,
            chunk_index=index,
            autosave_interval_events=self.autosave_interval_events,
            autosave_interval_seconds=self.autosave_interval_seconds,
            manifest=self.manifest,
        )
        self.manifest.write()
        self.chunk_paths.append(path)
        self._chunk_started = time.monotonic()
        self._chunk_events = 0
        self._clear_vme_modules()
        self._active_digitizer_points = []
        _LOG.info("Opened stable-run chunk %s", path.name)

    async def _begin_digitizer_chunk(self, chunk_index: int) -> None:
        self._active_digitizer_points = []
        hv_channels = [
            {
                "slot": slot,
                "channel": channel,
                "voltage": self._saved_setpoints.get(
                    (ps_id, slot, channel),
                    self.hv_monitor._setpoints.get((ps_id, slot, channel), 0.0),
                ),
            }
            for ps_id, slot, channel in self.hv_monitor.channels
        ]
        for dig_id, digitizer in self.digitizers.items():
            if not hasattr(digitizer, "begin_point"):
                continue
            cfg = dict(self._digitizer_configs.get(dig_id, {}))
            cfg.setdefault("number_of_triggers", 0)
            await self._maybe_await(
                digitizer.begin_point(
                    str(self.output_dir),
                    chunk_index,
                    cfg,
                    hv_channels,
                    self.run_id,
                )
            )
            self._active_digitizer_points.append(digitizer)

    async def _close_chunk(self, status: str) -> None:
        if self.writer is None:
            return
        writer = self.writer
        self.writer = None
        try:
            await self._end_digitizer_point()
        finally:
            writer.close(status=status)
        _LOG.info(
            "Closed stable-run chunk %s (%s, %d events)",
            writer.file_path.name,
            status,
            len(writer.events),
        )

    async def _fail_close(self, status: str) -> None:
        try:
            await self._close_chunk(status)
        except Exception:
            _LOG.exception("Failed to close stable-run chunk after error")

    def _should_rotate_chunk(self) -> bool:
        if self.writer is None:
            return False
        if (
            self.max_chunk_events is not None
            and self._chunk_events >= self.max_chunk_events
        ):
            return True
        return (time.monotonic() - self._chunk_started) >= self.chunk_duration_s

    async def _wait_for_resume(self) -> None:
        if self.writer is not None:
            await self._close_chunk("completed")
        if self._disk_pause:
            self._leave_hv_safe()
            self._hv_standby_for_pause = True
            self.manifest.set_status("paused", "disk_critical")
        else:
            self.manifest.set_status("paused", "user")
        self.manifest.write()
        if self.task_fsm is not None:
            from .fsm import TaskState

            if self.task_fsm.state == TaskState.ACQUIRING:
                self.task_fsm.pause()
        # Release CAEN sessions while paused: a calibration break may use the
        # same hardware.  The outer ps_sessions scope reconnects on resume.
        for ps_iface in self.ps_interfaces.values():
            ps_iface.disconnect()
        while self._pause_requested and not self._stop_requested:
            await self._resume_event.wait()
        if self._stop_requested:
            return
        for ps_iface in self.ps_interfaces.values():
            ps_iface.connect()
        if self._disk_pause:
            self._disk_pause = False
        if self.task_fsm is not None:
            from .fsm import TaskState

            if self.task_fsm.state == TaskState.PAUSED_HOLD:
                self.task_fsm.resume()
        # Restore the pre-pause HV operating point (a calibration break may
        # have moved HV, e.g. hv_optimization exiting to standby).
        if self._saved_setpoints:
            await self._restore_hv_setpoints()
        self.manifest.set_status("running")
        self.manifest.write()

    async def _open_chunk_async(self) -> None:
        self._open_chunk()
        await self._begin_digitizer_chunk(self.writer.chunk_index)
