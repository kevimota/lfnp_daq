"""Best-effort DB persistence for experiment runs (Milestone 7).

All helpers swallow DB errors (logged) so a missing table or unreachable
database never fails a run that is otherwise producing ROOT data. Persistence
is opt-in per workflow (orchestrator ``persist=True``, set by the DAQ API and
scheduler); row ids follow the orchestrator's synthetic task ids.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, datetime
from typing import Any, Optional

_LOG = logging.getLogger("daq.experiment.db_log")


def _factory(session_factory):
    if session_factory is not None:
        return session_factory
    from ..core.db import get_session

    return get_session


def _jsonable(value: Any) -> Any:
    def default(obj):
        item = getattr(obj, "item", None)
        return item() if callable(item) else str(obj)

    return json.loads(json.dumps(value, default=default))


def _float_or_none(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def workflow_run_started(workflow_run_id, *, experiment_id=None, workflow_id=None,
                         definition_version_id=None, data_path=None,
                         trigger_source="manual", session_factory=None) -> None:
    try:
        from ..core.db import WorkflowRun

        with _factory(session_factory)() as session:
            row = session.get(WorkflowRun, int(workflow_run_id))
            now = datetime.now(UTC)
            if row is None:
                row = WorkflowRun(
                    id=int(workflow_run_id), experiment_id=experiment_id, workflow_id=workflow_id,
                    definition_version_id=definition_version_id, status="running",
                    trigger_source=trigger_source, data_path=str(data_path) if data_path else None,
                    started_at=now,
                )
            else:
                row.status = "running"
                row.started_at = row.started_at or now
                if data_path:
                    row.data_path = str(data_path)
            session.add(row)
            session.commit()
    except Exception as exc:
        _LOG.warning("Failed to persist workflow_run start %s: %s", workflow_run_id, exc)


def workflow_run_finished(workflow_run_id, status, *, error="", session_factory=None) -> None:
    try:
        from ..core.db import WorkflowRun

        with _factory(session_factory)() as session:
            row = session.get(WorkflowRun, int(workflow_run_id))
            if row is None:
                return
            row.status = status
            row.error = error or None
            row.stopped_at = datetime.now(UTC)
            session.add(row)
            session.commit()
    except Exception as exc:
        _LOG.warning("Failed to persist workflow_run finish %s: %s", workflow_run_id, exc)


def task_run_started(task_run_id, workflow_run_id, *, task_index=0, task_type="",
                     params_json=None, session_factory=None) -> None:
    try:
        from ..core.db import TaskRun

        with _factory(session_factory)() as session:
            row = TaskRun(
                id=int(task_run_id), workflow_run_id=int(workflow_run_id),
                task_index=int(task_index), task_type=task_type,
                params_json=_jsonable(params_json or {}), status="running",
                started_at=datetime.now(UTC),
            )
            session.add(row)
            session.commit()
    except Exception as exc:
        _LOG.warning("Failed to persist task_run start %s: %s", task_run_id, exc)


def task_run_finished(task_run_id, status, *, data_path=None, error="", session_factory=None) -> None:
    try:
        from ..core.db import TaskRun

        with _factory(session_factory)() as session:
            row = session.get(TaskRun, int(task_run_id))
            if row is None:
                return
            row.status = status
            row.error = error or None
            if data_path:
                row.data_path = str(data_path)
            row.stopped_at = datetime.now(UTC)
            session.add(row)
            session.commit()
    except Exception as exc:
        _LOG.warning("Failed to persist task_run finish %s: %s", task_run_id, exc)


def insert_calibration_artifact(artifact: dict, *, experiment_id=None,
                                detector_id=None, session_factory=None) -> Optional[int]:
    """Insert a proposed artifact row; returns the DB id or None."""
    try:
        from ..core.db import CalibrationArtifact

        with _factory(session_factory)() as session:
            row = CalibrationArtifact(
                workflow_run_id=artifact.get("workflow_run_id"),
                task_run_id=artifact.get("task_run_id"),
                experiment_id=experiment_id or artifact.get("experiment_id"),
                detector_id=detector_id or artifact.get("detector_id"),
                kind=artifact.get("kind", ""),
                status=artifact.get("status", "proposed"),
                metrics_json=_jsonable(artifact.get("metrics") or {}),
                proposed_changes_json=_jsonable(artifact.get("proposed_changes") or []),
                source_data_path=artifact.get("source_data_path", ""),
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return int(row.id)
    except Exception as exc:
        _LOG.warning("Failed to persist calibration artifact: %s", exc)
        return None


def log_hv_adjustments(rows: list[dict], *, workflow_run_id=None, task_run_id=None,
                       session_factory=None) -> int:
    """Insert hv_adjustment_log rows (best effort); returns rows inserted."""
    if not rows:
        return 0
    try:
        from ..core.db import HVAdjustmentLog

        count = 0
        with _factory(session_factory)() as session:
            for row in rows:
                try:
                    inputs = json.loads(row.get("sensor_inputs_json") or "{}")
                except (TypeError, ValueError):
                    inputs = {}
                ts_ms = row.get("timestamp_ms")
                timestamp = (
                    datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=UTC)
                    if ts_ms is not None else datetime.now(UTC)
                )
                session.add(
                    HVAdjustmentLog(
                        workflow_run_id=workflow_run_id,
                        task_run_id=task_run_id,
                        timestamp=timestamp,
                        detector=str(row.get("detector", "")),
                        channel_id=row.get("channel_id"),
                        channel_label=str(row.get("channel_label", "")),
                        ps_id=row.get("ps_id"), slot=row.get("slot"), channel=row.get("channel"),
                        sensor_inputs_json=_jsonable(inputs),
                        v_working=_float_or_none(row.get("v_working")),
                        v_raw=_float_or_none(row.get("v_raw")),
                        v_target=_float_or_none(row.get("v_target")),
                        vset_before=_float_or_none(row.get("vset_before")),
                        vset_after=_float_or_none(row.get("vset_after")),
                        dry_run=bool(row.get("dry_run", False)),
                        applied=bool(row.get("applied", False)),
                        clamped=bool(row.get("clamped", False)),
                        status=str(row.get("status", "")),
                        reason=str(row.get("reason", "")),
                    )
                )
                count += 1
            session.commit()
            return count
    except Exception as exc:
        _LOG.warning("Failed to persist hv_adjustment_log rows: %s", exc)
        return 0
