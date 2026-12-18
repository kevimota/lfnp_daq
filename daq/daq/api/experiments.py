"""DAQ experiment endpoints (design §10.2) — proxied by the backend."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..experiment.analysis.registry import SCRIPTS, script_names
from ..experiment.analysis.runner import execute_job
from ..experiment.loader import LoaderError, preview_definition
from ..experiment.notifications import NotificationService
from ..experiment.orchestrator import get_orchestrator
from ..experiment.validator import SecurityViolation

_LOG = logging.getLogger("daq.api.experiments")
router = APIRouter(prefix="/experiments", tags=["Experiments"])

SESSION_FACTORY: Any = None  # test hook; defaults to core.db.get_session
DATA_ROOT: Any = None  # test hook; defaults to $DAQ_DATA_ROOT or /data/daq
_background_jobs: set = set()


def _data_root() -> Path:
    import os

    if DATA_ROOT is not None:
        return Path(DATA_ROOT)
    return Path(os.getenv("DAQ_DATA_ROOT", "/data/daq"))


def _session_factory():
    if SESSION_FACTORY is not None:
        return SESSION_FACTORY
    from ..core.db import get_session

    return get_session


class PreviewRequest(BaseModel):
    source_py: str


class StartRequest(BaseModel):
    workflow_run_id: int
    experiment_id: int
    definition_version_id: Optional[int] = None
    definition: dict[str, Any]
    tasks: list[dict[str, Any]] = []
    trip_policy: dict[str, Any] = {}
    workflow_id: Optional[int] = None


class CalibrationReviewRequest(BaseModel):
    reviewed_by_user_id: Optional[str] = None


class NotificationTestRequest(BaseModel):
    email: Optional[str] = None
    telegram: bool = False
    experiment_id: Optional[int] = None


class AnalysisJobRunRequest(BaseModel):
    job_id: int
    script_name: str
    files: list[str] = []
    params: dict[str, Any] = {}
    timeout_seconds: float = 60.0
    output_dir: Optional[str] = None


@router.post("/notifications/test")
async def test_notification(req: NotificationTestRequest):
    """Send one test alert through the real transport (admin Settings + env fallback)."""
    import inspect as _inspect

    email = (req.email or "").strip() or None
    if not email and not req.telegram:
        raise HTTPException(status_code=422, detail="Provide an email or telegram=True to test")

    service = NotificationService(session_factory=_session_factory())
    service._apply_db_settings()
    subject = "LFNP DAQ test notification"
    message = "This is a test alert from the LFNP DAQ notification settings. If you received this, alerts are configured correctly."
    result = {"email_sent": False, "telegram_sent": False}

    if email:
        if not service.smtp_host:
            raise HTTPException(status_code=422, detail="SMTP is not configured (Admin → Settings → Email notifications)")
        try:
            sent = service._send_email_fn(email, subject, message, service.smtp_from or "")
            if _inspect.isawaitable(sent):
                await sent
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to send test email: {exc}")
        result["email_sent"] = True

    if req.telegram:
        if req.experiment_id is None:
            raise HTTPException(status_code=422, detail="experiment_id is required for a Telegram test")
        if not service.telegram_bot_token:
            raise HTTPException(status_code=422, detail="Telegram bot token is not configured (Admin → Settings → Telegram alerts)")
        chat_id = service._experiment_chat_id(req.experiment_id)
        if not chat_id:
            raise HTTPException(status_code=422, detail="No Telegram chat ID set for this experiment")
        if not await service._send_telegram(chat_id, subject, message):
            raise HTTPException(status_code=502, detail="Failed to send test Telegram message (check bot token, chat ID, and that the bot is in the group)")
        result["telegram_sent"] = True

    return result


@router.get("/analysis-scripts")
def list_analysis_scripts():
    return script_names()


@router.get("/task-types")
def list_task_types():
    """Registered task types with their parameter JSON schemas (for the UI builder)."""
    from ..experiment.tasks import get_task_registry

    registry = get_task_registry()
    return [
        {"type": name, "schema": registry.get(name).param_schema().model_json_schema()}
        for name in registry.list()
        # unified_scan is a hidden back-compat alias for scan.
        if name != "unified_scan"
    ]


@router.post("/analysis-jobs/run", status_code=202)
async def run_analysis_job(req: AnalysisJobRunRequest):
    import asyncio

    if req.script_name not in SCRIPTS:
        raise HTTPException(status_code=422, detail=f"Unknown analysis script: {req.script_name!r}")
    root = _data_root().resolve()
    resolved_files = []
    for name in req.files:
        path = Path(name).resolve()
        if not str(path).startswith(str(root) + "/") and path != root:
            raise HTTPException(status_code=400, detail=f"File outside data root: {name}")
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"File not found: {name}")
        resolved_files.append(str(path))
    output_dir = None
    if req.output_dir:
        out = Path(req.output_dir).resolve()
        if not str(out).startswith(str(root) + "/") and out != root:
            raise HTTPException(status_code=400, detail="output_dir outside data root")
        output_dir = out
    task = asyncio.get_running_loop().create_task(
        execute_job(
            req.job_id, req.script_name, resolved_files, req.params,
            timeout_seconds=req.timeout_seconds, output_dir=output_dir,
            session_factory=_session_factory(),
        )
    )
    _background_jobs.add(task)
    task.add_done_callback(_background_jobs.discard)
    return {"job_id": req.job_id, "status": "running", "script_name": req.script_name}


@router.post("/definitions/preview")
async def preview(req: PreviewRequest):
    try:
        return await preview_definition(req.source_py)
    except (LoaderError, SecurityViolation, SyntaxError, TimeoutError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/workflow-runs/start", status_code=201)
async def start_workflow(req: StartRequest):
    orch = get_orchestrator()
    try:
        ctx = orch.start_workflow(
            experiment_id=req.experiment_id,
            workflow_run_id=req.workflow_run_id,
            definition_version_id=req.definition_version_id or 0,
            tasks=req.tasks,
            experiment=req.definition,
            workflow_id=req.workflow_id,
            persist=True,
            trigger_source="api",
            trip_policy=req.trip_policy,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"workflow_run_id": ctx.workflow_run_id, "status": "running", "data_path": ctx.data_path}


def _context_or_404(workflow_run_id: int):
    ctx = get_orchestrator().get_context(workflow_run_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Workflow run not active")
    return ctx


def _workflow_path(workflow_run_id: int) -> Path:
    """Data directory for a workflow run, active or finished."""
    ctx = get_orchestrator().get_context(workflow_run_id)
    if ctx is not None:
        return Path(ctx.data_path)
    from ..core.db import get_session, WorkflowRun

    with get_session() as session:
        row = session.get(WorkflowRun, workflow_run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    if not row.data_path:
        raise HTTPException(status_code=404, detail="Workflow run has no data path")
    path = Path(row.data_path)
    if not path.is_dir():
        raise HTTPException(status_code=404, detail="Workflow data directory not found")
    return path


@router.post("/workflow-runs/{workflow_run_id}/stop")
def stop_workflow(workflow_run_id: int):
    ctx = _context_or_404(workflow_run_id)
    get_orchestrator().stop_workflow(workflow_run_id)
    return {"workflow_run_id": workflow_run_id, "status": "stopping"}


@router.post("/workflow-runs/{workflow_run_id}/pause")
def pause_workflow(workflow_run_id: int):
    _context_or_404(workflow_run_id)
    if not get_orchestrator().pause_workflow(workflow_run_id):
        raise HTTPException(status_code=409, detail="Workflow cannot be paused in its current state")
    return {"workflow_run_id": workflow_run_id, "status": "paused"}


@router.post("/workflow-runs/{workflow_run_id}/resume")
def resume_workflow(workflow_run_id: int):
    _context_or_404(workflow_run_id)
    if not get_orchestrator().resume_workflow(workflow_run_id):
        raise HTTPException(status_code=409, detail="Workflow cannot be resumed in its current state")
    return {"workflow_run_id": workflow_run_id, "status": "running"}


@router.get("/workflow-runs/{workflow_run_id}/status")
def workflow_status(workflow_run_id: int):
    ctx = _context_or_404(workflow_run_id)
    orch = get_orchestrator()
    scanner = None
    task_context = getattr(ctx, "task_context", None)
    if task_context is not None:
        scanner = task_context.hardware_handles.get("scanner")
    progress = None
    if scanner is not None and hasattr(scanner, "progress"):
        try:
            progress = scanner.progress()
        except Exception:
            progress = None
    return {
        "workflow_run_id": ctx.workflow_run_id,
        "experiment_id": ctx.experiment_id,
        "experiment_state": ctx.experiment_fsm.state.value,
        "task_state": ctx.task_fsm.state.value,
        "current_task_index": ctx.current_task_index,
        "current_task_type": ctx.current_task_type,
        "error": ctx.error,
        "progress": progress,
        "locks": [list(map(str, lock.resource_key)) for lock in orch._arbiter.get_workflow_locks(ctx.workflow_run_id)],
    }


def _run_file(base: Path, name: str) -> Path:
    base = Path(base).resolve()
    target = (base / name).resolve()
    if not str(target).startswith(str(base) + "/") and target != base:
        raise HTTPException(status_code=400, detail="Invalid file name")
    return target


@router.get("/workflow-runs/{workflow_run_id}/manifest")
def workflow_manifest(workflow_run_id: int):
    base = _workflow_path(workflow_run_id)
    path = base / "manifest.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Manifest not found")
    import json

    return json.loads(path.read_text())


@router.get("/workflow-runs/{workflow_run_id}/log")
def workflow_log(workflow_run_id: int):
    base = _workflow_path(workflow_run_id)
    path = base / "daq.log"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Log not found")
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(path.read_text(errors="replace"))


@router.get("/workflow-runs/{workflow_run_id}/files")
def workflow_files(workflow_run_id: int):
    base = _workflow_path(workflow_run_id)
    files = []
    if base.exists():
        for path in sorted(base.rglob("*")):
            if path.is_file():
                files.append({"name": str(path.relative_to(base)), "size": path.stat().st_size})
    return files


@router.get("/workflow-runs/{workflow_run_id}/files/{name:path}")
def workflow_file_download(workflow_run_id: int, name: str):
    base = _workflow_path(workflow_run_id)
    path = _run_file(base, name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, filename=path.name)


@router.get("/workflow-runs/{workflow_run_id}/download")
def workflow_download(workflow_run_id: int):
    """Zip the whole run directory, cached until its contents change."""
    import json
    import os
    import threading
    import zipfile

    from .files import _cache_root, _run_fingerprint

    base = _workflow_path(workflow_run_id)
    cache = Path(_cache_root())
    zip_path = cache / f"workflow_{workflow_run_id}.zip"
    meta_path = cache / f"workflow_{workflow_run_id}.json"
    fingerprint = _run_fingerprint(str(base))

    if zip_path.is_file() and meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text())
            if (
                meta.get("fingerprint") == fingerprint
                and meta.get("size") == zip_path.stat().st_size
            ):
                return FileResponse(zip_path, filename=f"workflow_{workflow_run_id}.zip")
        except (OSError, ValueError):
            pass

    tmp_path = zip_path.with_name(
        f"{zip_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    )
    try:
        # ZIP_STORED: ROOT files are already compressed.
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_STORED) as archive:
            for path in sorted(base.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(base))
        os.replace(tmp_path, zip_path)
        meta_path.write_text(
            json.dumps({"fingerprint": fingerprint, "size": zip_path.stat().st_size})
        )
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    return FileResponse(zip_path, filename=f"workflow_{workflow_run_id}.zip")


def _reviewed_by(value: Optional[str]):
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _serialize_artifact(row) -> dict:
    return {
        "id": row.id,
        "workflow_run_id": row.workflow_run_id,
        "task_run_id": row.task_run_id,
        "experiment_id": row.experiment_id,
        "detector_id": row.detector_id,
        "kind": row.kind,
        "status": row.status,
        "metrics_json": row.metrics_json,
        "proposed_changes_json": row.proposed_changes_json,
        "source_data_path": row.source_data_path,
        "created_at": row.created_at.isoformat() if getattr(row, "created_at", None) else None,
        "reviewed_by_user_id": str(row.reviewed_by_user_id) if getattr(row, "reviewed_by_user_id", None) else None,
        "reviewed_at": row.reviewed_at.isoformat() if getattr(row, "reviewed_at", None) else None,
    }


def _review_calibration(cal_id: int, action: str, req: CalibrationReviewRequest):
    from ..core.db import CalibrationArtifact, DetectorChannel

    factory = _session_factory()
    with factory() as session:
        row = session.get(CalibrationArtifact, cal_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Calibration artifact not found")
        if row.status != "proposed":
            raise HTTPException(status_code=409, detail=f"Artifact already reviewed (status={row.status!r})")
        if action == "apply":
            from ..experiment.calibration import _ps_interfaces_from_db, review_proposed_changes

            changes = list(row.proposed_changes_json or [])
            ps_ids = set()
            for change in changes:
                channel = session.get(DetectorChannel, int(change["channel_id"]))
                if channel is None:
                    raise HTTPException(status_code=404, detail=f"Detector channel {change.get('channel_id')} not found")
                ps_ids.add(int(channel.power_supply_id))
            interfaces = _ps_interfaces_from_db(session, ps_ids) if ps_ids else {}
            try:
                review_proposed_changes(changes, ps_interfaces=interfaces, session_factory=factory)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
        row.status = "applied" if action == "apply" else "rejected"
        row.reviewed_by_user_id = _reviewed_by(req.reviewed_by_user_id)
        row.reviewed_at = datetime.now(UTC)
        session.add(row)
        session.commit()
        session.refresh(row)
        return _serialize_artifact(row)


@router.post("/calibrations/{cal_id}/apply")
def apply_calibration(cal_id: int, req: CalibrationReviewRequest):
    return _review_calibration(cal_id, "apply", req)


@router.post("/calibrations/{cal_id}/reject")
def reject_calibration(cal_id: int, req: CalibrationReviewRequest):
    return _review_calibration(cal_id, "reject", req)
