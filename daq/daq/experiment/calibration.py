"""Calibration artifacts and I-V knee finding (Milestone 6).

M6 writes proposed artifacts as local JSON in the task data directory plus a
``calibration_proposed`` WebSocket event. The ``calibration_artifact`` DB
table, Alembic migration, and REST endpoints arrive in M7 (see design §1.2).
Artifacts are never auto-applied: an operator reviews and applies/rejects via
:func:`review_artifact`, which validates proposed working values against the
live ``SVMax`` before committing any channel update.
"""

from __future__ import annotations

import inspect
import json
import logging
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

_LOG = logging.getLogger("daq.experiment.calibration")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def artifact_path_for(data_path: Path | str, task_run_id: int) -> Path:
    return Path(data_path) / f"calibration_artifact_{int(task_run_id):06d}.json"


def _json_default(value):
    item = getattr(value, "item", None)
    if callable(item):
        return item()
    return str(value)


def _save_artifact(path: Path, artifact: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(artifact, indent=2, sort_keys=True, default=_json_default))
    os.replace(tmp_path, path)
    return path


def load_artifact(path: Path | str) -> dict:
    artifact = json.loads(Path(path).read_text())
    if not isinstance(artifact, dict) or "kind" not in artifact:
        raise ValueError(f"Invalid calibration artifact: {path}")
    return artifact


def write_artifact(
    data_path: Path | str,
    *,
    task_run_id: int,
    workflow_run_id: Optional[int] = None,
    experiment_id: Optional[int] = None,
    detector_id: Optional[int] = None,
    detector_name: str = "",
    kind: str,
    metrics: dict,
    proposed_changes: list[dict],
    source_data_path: Optional[Path | str] = None,
) -> tuple[Path, dict]:
    """Atomically write a ``proposed`` calibration artifact JSON file."""
    path = artifact_path_for(data_path, task_run_id)
    artifact = {
        "kind": kind,
        "status": "proposed",
        "created_at": _now_iso(),
        "workflow_run_id": workflow_run_id,
        "task_run_id": int(task_run_id),
        "experiment_id": experiment_id,
        "detector_id": detector_id,
        "detector_name": detector_name,
        "source_data_path": str(source_data_path) if source_data_path else "",
        "metrics": metrics,
        "proposed_changes": proposed_changes,
        "reviewed_by_user_id": None,
        "reviewed_at": None,
    }
    _save_artifact(path, artifact)
    return path, artifact


async def persist_and_notify_artifact(handles: dict, artifact_path: Path, artifact: dict, *, experiment_id: Any = None, detector_id: Any = None) -> dict:
    """Persist a proposed artifact to the DB (when enabled) and notify members."""
    handles = handles or {}
    if handles.get("persist_db"):
        from . import db_log

        db_id = db_log.insert_calibration_artifact(
            artifact,
            experiment_id=experiment_id or handles.get("experiment_id"),
            detector_id=detector_id,
        )
        if db_id is not None:
            artifact = update_artifact_file(artifact_path, {"calibration_artifact_id": db_id})
    notifier = handles.get("notifier")
    experiment_id = experiment_id or handles.get("experiment_id")
    if notifier is not None and experiment_id is not None:
        try:
            from .notifications import INFO

            result = notifier.notify(
                int(experiment_id), INFO,
                "Calibration proposal ready",
                f"A {artifact.get('kind', '')} calibration proposal is ready for review (artifact {artifact_path}).",
            )
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            _LOG.warning("Failed to send calibration notification: %s", exc)
    return artifact


async def emit_calibration_proposed(broadcaster: Any, artifact_path: Path, artifact: dict) -> None:
    if broadcaster is None:
        return
    message = {
        "type": "calibration_proposed",
        "level": "info",
        "artifact_path": str(artifact_path),
        "kind": artifact.get("kind", ""),
        "status": artifact.get("status", ""),
        "task_run_id": artifact.get("task_run_id"),
        "workflow_run_id": artifact.get("workflow_run_id"),
        "detector_name": artifact.get("detector_name", ""),
        "proposed_changes": artifact.get("proposed_changes", []),
    }
    try:
        result = broadcaster.broadcast(message)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:
        _LOG.warning("Failed to broadcast calibration_proposed event: %s", exc)


def _fit_line(xs: list[float], ys: list[float]) -> tuple[float, float]:
    n = len(xs)
    sum_x = sum(xs)
    sum_y = sum(ys)
    sum_xx = sum(x * x for x in xs)
    sum_xy = sum(x * y for x, y in zip(xs, ys))
    denom = n * sum_xx - sum_x * sum_x
    if denom == 0:
        return 0.0, (sum_y / n if n else 0.0)
    slope = (n * sum_xy - sum_x * sum_y) / denom
    intercept = (sum_y - slope * sum_x) / n
    return slope, intercept


def find_iv_knee(voltages: list[float], currents: list[float]) -> dict:
    """Find the I-V knee as the intersection of two piecewise-linear regimes.

    Tries every interior breakpoint, fits a line to each side, and keeps the
    split with the lowest SSE. Returns ``status="ok"`` only when the right
    regime rises faster than the left and the lines intersect in range.
    """
    points = sorted(
        (float(v), float(i))
        for v, i in zip(voltages, currents)
        if math.isfinite(float(v)) and math.isfinite(float(i))
    )
    result: dict[str, Any] = {
        "status": "insufficient_data",
        "knee_voltage": None,
        "sse": None,
        "reduced_chi2": None,
        "left_slope": None,
        "right_slope": None,
        "n_points": len(points),
    }
    if len(points) < 6:
        return result

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    best: Optional[tuple[float, int, float, float, float, float]] = None
    for idx in range(2, len(points) - 2):
        m1, b1 = _fit_line(xs[: idx + 1], ys[: idx + 1])
        m2, b2 = _fit_line(xs[idx:], ys[idx:])
        sse = sum((y - (m1 * x + b1)) ** 2 for x, y in zip(xs[: idx + 1], ys[: idx + 1]))
        sse += sum((y - (m2 * x + b2)) ** 2 for x, y in zip(xs[idx:], ys[idx:]))
        if best is None or sse < best[0]:
            best = (sse, idx, m1, b1, m2, b2)
    assert best is not None
    sse, idx, m1, b1, m2, b2 = best
    result.update(
        {
            "sse": float(sse),
            "reduced_chi2": float(sse / max(1, len(points) - 4)),
            "left_slope": float(m1),
            "right_slope": float(m2),
            "breakpoint_voltage": float(xs[idx]),
        }
    )
    if m2 <= m1 or abs(m1 - m2) < 1e-15:
        result["status"] = "no_knee"
        return result
    knee = (b2 - b1) / (m1 - m2)
    if not math.isfinite(knee) or knee < xs[0] or knee > xs[-1]:
        result["status"] = "no_knee"
        return result
    result["status"] = "ok"
    result["knee_voltage"] = float(knee)
    return result


def _svmax_for(ps_iface: Any, slot: int, channel: int) -> float:
    if hasattr(ps_iface, "read_voltage_limit"):
        return float(ps_iface.read_voltage_limit(slot, channel))
    if hasattr(ps_iface, "svmax"):
        return float(ps_iface.svmax)
    raise RuntimeError("Power supply cannot report SVMax")


def _ps_interfaces_from_db(session: Any, ps_ids: set[int]) -> dict:
    from caen_libs._caenhvwrappertypes import LinkType, SystemType

    from ..hardware.power import CaenPSInterface
    from ..core.db import CaenPS

    interfaces = {}
    for ps_id in ps_ids:
        ps = session.get(CaenPS, ps_id)
        if ps is None:
            raise ValueError(f"Power supply {ps_id} not found in database")
        interfaces[ps_id] = CaenPSInterface(
            SystemType(ps.system_type), LinkType(ps.link_type), ps.arg, ps.username, ps.password
        )
    return interfaces


def review_artifact(
    artifact_path: Path | str,
    *,
    action: str,
    reviewed_by_user_id: Optional[int] = None,
    ps_interfaces: Optional[dict] = None,
    session_factory: Any = None,
) -> dict:
    """Apply or reject a proposed artifact; returns the updated artifact.

    ``apply`` validates every proposed ``new_working_value`` against live
    ``SVMax`` before mutating any channel, then commits all
    ``DetectorChannel.working_value`` updates in one transaction. No hardware
    voltages are commanded here.
    """
    if action not in ("apply", "reject"):
        raise ValueError("action must be 'apply' or 'reject'")
    path = Path(artifact_path)
    artifact = load_artifact(path)
    if artifact.get("status") != "proposed":
        raise ValueError(f"Artifact already reviewed (status={artifact.get('status')!r})")

    if action == "reject":
        artifact["status"] = "rejected"
        artifact["reviewed_by_user_id"] = reviewed_by_user_id
        artifact["reviewed_at"] = _now_iso()
        _save_artifact(path, artifact)
        return artifact

    review_proposed_changes(
        artifact.get("proposed_changes") or [],
        ps_interfaces=ps_interfaces,
        session_factory=session_factory,
    )
    artifact["status"] = "applied"
    artifact["reviewed_by_user_id"] = reviewed_by_user_id
    artifact["reviewed_at"] = _now_iso()
    _save_artifact(path, artifact)
    return artifact


def update_artifact_file(path: Path | str, updates: dict) -> dict:
    """Merge ``updates`` into a local artifact JSON file and return it."""
    artifact = load_artifact(path)
    artifact.update(updates)
    _save_artifact(Path(path), artifact)
    return artifact


def review_proposed_changes(
    changes: list[dict],
    *,
    ps_interfaces: Optional[dict] = None,
    session_factory: Any = None,
) -> None:
    """Validate proposed changes against live SVMax and commit them atomically."""
    from ..core.db import DetectorChannel, get_session

    factory = session_factory or get_session
    with factory() as session:
        rows = []
        interfaces = dict(ps_interfaces or {})
        for change in changes:
            channel_id = change.get("channel_id")
            new_value = change.get("new_working_value")
            if channel_id is None or new_value is None:
                raise ValueError(f"Invalid proposed change: {change!r}")
            new_value = float(new_value)
            if not math.isfinite(new_value) or new_value < 0:
                raise ValueError(f"Invalid proposed working value: {new_value!r}")
            row = session.get(DetectorChannel, int(channel_id))
            if row is None:
                raise ValueError(f"Detector channel {channel_id} not found")
            rows.append((row, change, new_value))
        if rows and not interfaces:
            interfaces = _ps_interfaces_from_db(session, {r.power_supply_id for r, _, _ in rows})
        for row, _change, new_value in rows:
            ps_iface = interfaces.get(row.power_supply_id)
            if ps_iface is None:
                raise ValueError(f"No power supply interface for PS{row.power_supply_id}")
            ps_iface.connect()
            try:
                svmax = _svmax_for(ps_iface, int(row.slot), int(row.channel))
            finally:
                ps_iface.disconnect()
            if new_value > svmax:
                raise ValueError(
                    f"Proposed working value {new_value} V exceeds SVMax {svmax} V "
                    f"for channel {row.id}"
                )
        try:
            for row, _change, new_value in rows:
                row.working_value = new_value
                session.add(row)
            session.commit()
        except Exception:
            session.rollback()
            raise
