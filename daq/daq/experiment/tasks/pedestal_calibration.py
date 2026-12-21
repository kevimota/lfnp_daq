"""Pedestal calibration task: QDC/digitizer baseline statistics (M6)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import os
import statistics
import time
from pathlib import Path
from typing import Optional

import awkward as ak
import numpy as np
import uproot
from pydantic import BaseModel, Field

from ..calibration import emit_calibration_proposed, persist_and_notify_artifact, write_artifact
from ..scanner import _records_to_columns, _record_schema, _string_list
from ..tasks import Task, TaskContext
from .hardware_init import init_digitizers, init_vme_modules

_LOG = logging.getLogger("daq.experiment.pedestal_calibration")


class PedestalCalibrationParams(BaseModel):
    """Parameters for the pedestal_calibration task."""

    readout_groups: Optional[list[str]] = None
    n_triggers: int = Field(default=1000, gt=0)
    trigger_freq_hz: Optional[float] = Field(default=None, gt=0)
    trigger_mode: str = Field(default="software", pattern="^(software|external)$")
    noisy_rms_threshold: Optional[float] = Field(default=None, ge=0)


class PedestalCalibrationTask(Task):
    """Collect random/software triggers and summarise per-channel pedestals."""

    @classmethod
    def param_schema(cls) -> type[PedestalCalibrationParams]:
        return PedestalCalibrationParams

    def resource_keys(self) -> set[tuple]:
        return {("scan", "all"), ("pedestal_calibration", "all")}

    async def execute(self, context: TaskContext) -> dict:
        params = PedestalCalibrationParams(**self.params)
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot configure task from {context.task_fsm.state}")

        experiment = context.hardware_handles.get("experiment")
        output_dir = Path(context.data_path)
        output_dir.mkdir(parents=True, exist_ok=True)
        root_path = output_dir / f"pedestal_calibration_{context.task_run_id:06d}.root"
        stats_rows: list[dict] = []
        event_rows: list[dict] = []
        opened: list = []
        try:
            if not experiment:
                raise ValueError("No experiment definition in context")
            vme_modules = context.hardware_handles.get("vme_modules")
            if vme_modules is None:
                vme_modules = await init_vme_modules(experiment)
            digitizers = context.hardware_handles.get("digitizers")
            if digitizers is None:
                digitizers = await init_digitizers(experiment)
            vme_modules, digitizers = self._filter_modules(experiment, params, vme_modules, digitizers)
            if not vme_modules and not digitizers:
                raise ValueError("No VME QDC modules or digitizers configured for pedestal calibration")

            context.task_fsm.wait()
            for dig in digitizers.values():
                if hasattr(dig, "open"):
                    await self._maybe_await(dig.open())
                    opened.append(dig)
                if hasattr(dig, "configure"):
                    await self._maybe_await(dig.configure({"number_of_triggers": params.n_triggers}))
                if hasattr(dig, "begin_point"):
                    await self._maybe_await(dig.begin_point(str(output_dir), 0, {"number_of_triggers": params.n_triggers}, [], context.task_run_id))
            context.task_fsm.acquire()

            qdc_values: dict[tuple[str, int, str], list[float]] = {}
            dig_values: dict[tuple[str, int, str], list[float]] = {}
            for trigger_index in range(params.n_triggers):
                await self._trigger(vme_modules, digitizers, params)
                for mod_key, module in vme_modules.items():
                    if self._is_tdc(module):
                        continue
                    mod_name = self._module_name(experiment, mod_key)
                    for event in self._read_qdc_events(module):
                        hits = list(getattr(event, "hits", []) or [])
                        event_rows.append(
                            {
                                "timestamp_ms": np.uint64(int(time.time() * 1000)),
                                "trigger_index": np.int32(trigger_index),
                                "module": str(mod_name),
                                "channel": [int(h.channel) for h in hits],
                                "adc": [int(h.adc) for h in hits],
                                "high_range": [bool(getattr(h, "high_range", True)) for h in hits],
                            }
                        )
                        for hit in hits:
                            range_name = "high" if getattr(hit, "high_range", True) else "low"
                            qdc_values.setdefault((mod_name, int(hit.channel), range_name), []).append(float(hit.adc))
                for dig_id, dig in digitizers.items():
                    waveforms = []
                    if hasattr(dig, "read_event"):
                        waveforms = await self._maybe_await(dig.read_event()) or []
                    enabled = list(getattr(dig, "enabled_channels", []) or [])
                    for ch_idx, waveform in enumerate(waveforms):
                        if waveform is None or len(waveform) == 0:
                            continue
                        values = [float(x) for x in np.asarray(waveform, dtype=float).ravel()]
                        channel = int(enabled[ch_idx]) if ch_idx < len(enabled) else int(ch_idx)
                        dig_values.setdefault((f"digitizer_{dig_id}", channel, "waveform"), []).extend(values)
                if params.trigger_freq_hz:
                    await asyncio.sleep(1.0 / params.trigger_freq_hz)

            stats_rows = self._stats_rows(qdc_values, params) + self._stats_rows(dig_values, params, digitizer=True)
            noisy_count = sum(1 for row in stats_rows if row["noisy"])
        except Exception as exc:
            _LOG.error("Pedestal calibration failed: %s", exc, exc_info=True)
            try:
                self._write_root(root_path, params, context, stats_rows, event_rows, status="failed")
            except Exception as write_exc:
                _LOG.exception("Failed to write pedestal ROOT file: %s", write_exc)
            context.task_fsm.fail(str(exc))
            return {"success": False, "error": str(exc), "data_path": str(root_path)}
        finally:
            for dig in digitizers.values() if 'digitizers' in locals() and isinstance(digitizers, dict) else []:
                if hasattr(dig, "end_point"):
                    try:
                        await self._maybe_await(dig.end_point())
                    except Exception:
                        pass
            for dig in reversed(opened):
                try:
                    await self._maybe_await(dig.close())
                except Exception as exc:
                    _LOG.warning("Failed to close digitizer: %s", exc)

        self._write_root(root_path, params, context, stats_rows, event_rows, status="completed")
        metrics = {
            "n_triggers": int(params.n_triggers),
            "trigger_mode": params.trigger_mode,
            "n_channels": len(stats_rows),
            "n_noisy": int(noisy_count),
            "channels": stats_rows,
        }
        artifact_path, artifact = write_artifact(
            output_dir,
            task_run_id=context.task_run_id,
            workflow_run_id=context.workflow_run_id,
            kind="pedestal",
            metrics=metrics,
            proposed_changes=[],
            source_data_path=root_path,
        )
        await emit_calibration_proposed(context.broadcaster, artifact_path, artifact)
        artifact = await persist_and_notify_artifact(
            context.hardware_handles, artifact_path, artifact,
            experiment_id=context.hardware_handles.get("experiment_id"),
        )
        context.task_fsm.finish()
        return {
            "success": True,
            "data_path": str(root_path),
            "artifact_path": str(artifact_path),
            "metrics": metrics,
        }

    # -- helpers ---------------------------------------------------

    @staticmethod
    async def _maybe_await(value):
        if inspect.isawaitable(value):
            return await value
        return value

    @staticmethod
    def _module_name(experiment, key) -> str:
        base_address = key[1] if isinstance(key, tuple) and len(key) > 1 else key
        for crate in getattr(experiment, "vme_crates", []) or []:
            for module in getattr(crate, "modules", []):
                if int(module.base_address) == int(base_address):
                    return str(module.name).lower().replace(" ", "_")
        for group in getattr(experiment, "readout_groups", []) or []:
            for module in getattr(group, "modules", []):
                if hasattr(module, "base_address") and int(module.base_address) == int(base_address):
                    return str(module.name).lower().replace(" ", "_")
        return f"vme_{int(base_address):x}"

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

    def _filter_modules(self, experiment, params, vme_modules, digitizers):
        """Optionally restrict to named modules/groups; no-op when unspecified."""
        if not params.readout_groups:
            return vme_modules, digitizers
        wanted = set(params.readout_groups)
        name_by_addr: dict[int, str] = {}
        dig_names: dict[int, str] = {}
        for crate in getattr(experiment, "vme_crates", []):
            for module in crate.modules:
                name_by_addr[int(module.base_address)] = str(module.name)
        for group in getattr(experiment, "readout_groups", []):
            for module in getattr(group, "modules", []):
                if hasattr(module, "base_address"):
                    name_by_addr[int(module.base_address)] = str(module.name)
                if hasattr(module, "link") and hasattr(module, "BOARD_MODEL"):
                    dig_names[int(module.link)] = str(getattr(module, "name", ""))
        for dig in getattr(experiment, "digitizers", []):
            dig_names[int(dig.link)] = str(getattr(dig, "name", ""))
        filtered_vme = {
            key: mod for key, mod in vme_modules.items()
            if name_by_addr.get(int(key[1] if isinstance(key, tuple) else key), "") in wanted
        }
        filtered_dig = {
            dig_id: dig for dig_id, dig in digitizers.items() if dig_names.get(int(dig_id), "") in wanted
        }
        if filtered_vme or filtered_dig:
            return filtered_vme, filtered_dig
        return vme_modules, digitizers

    async def _trigger(self, vme_modules, digitizers, params) -> None:
        if params.trigger_mode == "software":
            for module in vme_modules.values():
                if hasattr(module, "trigger"):
                    module.trigger()
                elif hasattr(module, "software_trigger"):
                    module.software_trigger()
            for dig in digitizers.values():
                if hasattr(dig, "send_sw_trigger"):
                    await self._maybe_await(dig.send_sw_trigger())
            return
        # External: pulse goes directly to modules; just wait briefly for data.
        if any(hasattr(m, "data_ready") for m in vme_modules.values()):
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                ready = [bool(m.data_ready()) for m in vme_modules.values() if hasattr(m, "data_ready")]
                if ready and all(ready):
                    return
                await asyncio.sleep(0.001)
            raise TimeoutError("External trigger timeout")
        await asyncio.sleep(0.001)

    def _read_qdc_events(self, module) -> list:
        if hasattr(module, "read_events"):
            return list(module.read_events() or [])
        from ...hardware.vme.v965 import decode_v965

        words = module.blt_read(0, 1088)
        return decode_v965(words, int(getattr(module, "n_channels", 16)))

    @staticmethod
    def _stats_rows(values_by_key, params, *, digitizer=False) -> list[dict]:
        rows: list[dict] = []
        raw: list[tuple[str, int, str, list[float]]] = [(s, c, r, v) for (s, c, r), v in sorted(values_by_key.items())]
        # Relative noisy flag per (source, range) group.
        rms_by_group: dict[tuple[str, str], list[float]] = {}
        computed = []
        for source, channel, range_name, values in raw:
            mean = float(np.mean(values)) if values else math.nan
            rms = float(np.std(values)) if values else math.nan
            computed.append((source, channel, range_name, values, mean, rms))
            if math.isfinite(rms):
                rms_by_group.setdefault((source, range_name), []).append(rms)
        for source, channel, range_name, values, mean, rms in computed:
            group_rms = rms_by_group.get((source, range_name), [])
            median_rms = float(statistics.median(group_rms)) if group_rms else 0.0
            if params.noisy_rms_threshold is not None:
                noisy = math.isfinite(rms) and rms > params.noisy_rms_threshold
            else:
                noisy = math.isfinite(rms) and rms > 0 and (median_rms == 0 or rms > 3.0 * median_rms)
            rows.append(
                {
                    "source": str(source),
                    "channel": int(channel),
                    "range": str(range_name),
                    "n": int(len(values)),
                    "mean": float(mean),
                    "rms": float(rms),
                    "noisy": bool(noisy),
                }
            )
        return rows

    def _write_root(self, root_path, params, context, stats_rows, event_rows, *, status):
        root_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = root_path.with_name(root_path.name + ".tmp")
        with uproot.recreate(str(tmp_path)) as root_file:
            if event_rows:
                schema = _record_schema(event_rows)
                root_file.mktree("events", _records_to_columns(event_rows, schema))
            if stats_rows:
                schema = _record_schema(stats_rows)
                root_file.mktree("pedestal_stats", _records_to_columns(stats_rows, schema))
            root_file["meta"] = ak.Array(
                {
                    "task_run_id": np.asarray([int(context.task_run_id)], dtype=np.int64),
                    "workflow_run_id": np.asarray([int(context.workflow_run_id)], dtype=np.int64),
                    "status": np.asarray([status]),
                    "parameters": ak.Array(
                        [
                            {
                                "n_triggers": int(params.n_triggers),
                                "trigger_mode": str(params.trigger_mode),
                                "trigger_freq_hz": float(params.trigger_freq_hz or 0.0),
                                "noisy_rms_threshold": float(params.noisy_rms_threshold or 0.0),
                            }
                        ]
                    ),
                }
            )
        os.replace(tmp_path, root_path)
