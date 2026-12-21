"""Experiment REST endpoints (design §10.1) and DAQ proxies (§10.2)."""

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Optional

import httpx
import jwt
import websockets
from fastapi import APIRouter, Depends, HTTPException, Query, Response, WebSocket
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select
from urllib.parse import quote

from ..core.config import config
from ..core.db import SessionDep, engine
from ..models.auth import TokenPayload, User
from ..models.experiment import (
    AnalysisJob,
    AnalysisJobCreate,
    CalibrationArtifact,
    DefinitionPreviewRequest,
    DefinitionSaveRequest,
    Experiment,
    ExperimentCreate,
    ExperimentDefinitionVersion,
    ExperimentMember,
    ExperimentSchedule,
    ExperimentUpdate,
    MemberCreate,
    MemberUpdate,
    ScheduleCreate,
    ScheduleUpdate,
    TaskRun,
    TelegramChatUpdate,
    WorkflowDefinition,
    WorkflowRun,
    WorkflowCreate,
    WorkflowUpdate,
)
from .users import CurrentUser, get_current_user_from_query

_LOG = logging.getLogger("experiments")
router = APIRouter(prefix="/experiments", tags=["Experiments"])

OWNER = {"owner"}
EDITOR_PLUS = {"owner", "editor"}
MEMBER = {"owner", "editor", "operator"}


# ── helpers ───────────────────────────────────────────────────────


def _membership(session: Session, experiment_id: int, user_id) -> Optional[ExperimentMember]:
    return session.exec(
        select(ExperimentMember).where(
            ExperimentMember.experiment_id == experiment_id,
            ExperimentMember.user_id == user_id,
        )
    ).first()


def _require_experiment(session, experiment_id, user, roles=None) -> Experiment:
    exp = session.get(Experiment, experiment_id)
    member = _membership(session, experiment_id, user.id) if exp else None
    if not exp or (exp.deleted_at is not None and not member and not user.is_superuser):
        raise HTTPException(status_code=404, detail="Experiment not found")
    if roles is not None:
        if user.is_superuser:
            return exp
        if not member or member.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient role for this experiment")
    return exp


def _owner_count(session, experiment_id) -> int:
    return len(
        session.exec(
            select(ExperimentMember).where(
                ExperimentMember.experiment_id == experiment_id,
                ExperimentMember.role == "owner",
            )
        ).all()
    )


async def _daq_request(method: str, path: str, payload: Optional[dict] = None, timeout: float = 15.0):
    url = f"{config.DAQ_URL}/daq/experiments{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=False, headers=config.DAQ_HEADERS) as client:
            resp = await client.request(method, url, json=payload)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DAQ unreachable: {exc}")
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json() if resp.content else {}


def _json_diff(before: Any, after: Any, path: str = "") -> list[dict]:
    changes: list[dict] = []
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            sub = f"{path}.{key}" if path else str(key)
            if key not in before:
                changes.extend(_json_leaves(after[key], sub, after=None))
            elif key not in after:
                changes.extend(_json_leaves(before[key], sub, after=None, removed=True))
            else:
                changes.extend(_json_diff(before[key], after[key], sub))
    elif isinstance(before, list) and isinstance(after, list):
        if before != after:
            if len(before) == len(after):
                for idx, (old, new) in enumerate(zip(before, after)):
                    changes.extend(_json_diff(old, new, f"{path}[{idx}]"))
            else:
                changes.append({"path": path or "$", "before": before, "after": after})
    elif before != after:
        changes.append({"path": path or "$", "before": before, "after": after})
    return changes


def _json_leaves(value: Any, path: str, after: Any, removed: bool = False) -> list[dict]:
    """Expand an added/removed subtree into one entry per leaf."""
    if isinstance(value, dict) and value:
        changes: list[dict] = []
        for key in sorted(value):
            changes.extend(
                _json_leaves(value[key], f"{path}.{key}", after=None, removed=removed)
            )
        return changes
    if isinstance(value, list) and value:
        changes = []
        for idx, item in enumerate(value):
            changes.extend(
                _json_leaves(item, f"{path}[{idx}]", after=None, removed=removed)
            )
        return changes
    if removed:
        return [{"path": path, "before": value, "after": None}]
    return [{"path": path, "before": None, "after": value}]


def _validate_tasks(tasks: Any) -> None:
    if tasks is None:
        return
    if not isinstance(tasks, list) or any(
        not isinstance(t, dict) or not isinstance(t.get("type"), str) for t in tasks
    ):
        raise HTTPException(status_code=422, detail="tasks_json must be a list of {type, params} objects")


def _validate_trigger(trigger_type: str, expr: str) -> None:
    if trigger_type == "interval":
        try:
            seconds = float(expr)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="interval trigger_expr must be seconds (float)")
        if seconds <= 0:
            raise HTTPException(status_code=422, detail="interval must be > 0")
    elif trigger_type == "cron":
        fields = str(expr).split()
        if len(fields) != 5:
            raise HTTPException(status_code=422, detail="cron trigger_expr must have 5 fields")
        for field in fields:
            if any(ch not in "0123456789/*,-" for ch in field):
                raise HTTPException(status_code=422, detail=f"Invalid cron field: {field}")
    else:
        raise HTTPException(status_code=422, detail=f"Unknown trigger_type: {trigger_type}")


def _validate_missed_policy(value: str) -> None:
    if value not in ("skip", "run_once_when_free"):
        raise HTTPException(status_code=422, detail=f"Invalid missed_policy: {value}")


def _dump(obj: Any) -> dict:
    return obj.model_dump()


def _canonical_dict(value: Any) -> dict:
    if isinstance(value, str):
        return json.loads(value)
    return value or {}


# ── analysis scripts / jobs (M8 runner in DAQ) ────────────────────


@router.get("/analysis-scripts")
async def list_analysis_scripts(current_user: CurrentUser):
    return await _daq_request("GET", "/analysis-scripts")


@router.get("/task-types")
async def list_task_types(current_user: CurrentUser):
    """Registered DAQ task types and their parameter schemas (workflow builder)."""
    return await _daq_request("GET", "/task-types")


@router.get("/{experiment_id}/analysis-jobs", response_model=list[AnalysisJob])
def list_analysis_jobs(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    run_ids = [r.id for r in session.exec(select(WorkflowRun).where(WorkflowRun.experiment_id == experiment_id)).all()]
    if not run_ids:
        return []
    return [_dump(j) for j in session.exec(select(AnalysisJob).where(AnalysisJob.workflow_run_id.in_(run_ids))).all()]


@router.post("/{experiment_id}/analysis-jobs", status_code=202, response_model=AnalysisJob)
async def create_analysis_job(experiment_id: int, req: AnalysisJobCreate, session: SessionDep, current_user: CurrentUser):
    """Create a job row and start it in the DAQ background runner.

    ``params_json`` convention: ``{"files": [...], "params": {...},
    "timeout_seconds": 60, "output_dir": "..."}`` (all optional).
    """
    _require_experiment(session, experiment_id, current_user, roles=MEMBER)
    if req.workflow_run_id is not None:
        run = session.get(WorkflowRun, req.workflow_run_id)
        if not run or run.experiment_id != experiment_id:
            raise HTTPException(status_code=404, detail="Workflow run not found")
    job = AnalysisJob(
        workflow_run_id=req.workflow_run_id,
        task_run_id=req.task_run_id,
        script_name=req.script_name,
        params_json=req.params_json,
        status="pending",
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    payload = req.params_json or {}
    try:
        await _daq_request("POST", "/analysis-jobs/run", {
            "job_id": job.id,
            "script_name": req.script_name,
            "files": payload.get("files") or [],
            "params": payload.get("params") or {},
            "timeout_seconds": float(payload.get("timeout_seconds") or 60.0),
            "output_dir": payload.get("output_dir"),
        })
    except HTTPException as exc:
        job.status = "failed"
        job.result_json = {"error": f"DAQ analysis start failed: {exc.detail}"}
        job.finished_at = datetime.now(UTC)
        session.add(job)
        session.commit()
        session.refresh(job)
    return _dump(job)


@router.get("/{experiment_id}/analysis-jobs/{job_id}", response_model=AnalysisJob)
def get_analysis_job(experiment_id: int, job_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    job = session.get(AnalysisJob, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    return _dump(job)


# ── experiments ───────────────────────────────────────────────────


@router.get("", response_model=list[Experiment])
def list_experiments(session: SessionDep, current_user: CurrentUser):
    if current_user.is_superuser:
        return [_dump(e) for e in session.exec(select(Experiment).where(Experiment.deleted_at == None)).all()]  # noqa: E712
    member_rows = session.exec(select(ExperimentMember).where(ExperimentMember.user_id == current_user.id)).all()
    ids = [m.experiment_id for m in member_rows]
    if not ids:
        return []
    return [_dump(e) for e in session.exec(select(Experiment).where(Experiment.id.in_(ids), Experiment.deleted_at == None)).all()]  # noqa: E712


@router.post("", status_code=201, response_model=Experiment)
def create_experiment(req: ExperimentCreate, session: SessionDep, current_user: CurrentUser):
    exp = Experiment(
        name=req.name,
        description=req.description,
        telegram_chat_id=(req.telegram_chat_id or "").strip() or None,
    )
    session.add(exp)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="Experiment name already exists")
    session.refresh(exp)
    session.add(ExperimentMember(experiment_id=exp.id, user_id=current_user.id, role="owner"))
    session.commit()
    session.refresh(exp)
    return _dump(exp)


@router.get("/{experiment_id}", response_model=Experiment)
def get_experiment(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    return _dump(_require_experiment(session, experiment_id, current_user))


@router.put("/{experiment_id}", response_model=Experiment)
def update_experiment(experiment_id: int, req: ExperimentUpdate, session: SessionDep, current_user: CurrentUser):
    exp = _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    if req.name is not None:
        exp.name = req.name
    if req.description is not None:
        exp.description = req.description
    exp.updated_at = datetime.now(UTC)
    session.add(exp)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="Experiment name already exists")
    session.refresh(exp)
    return _dump(exp)


@router.delete("/{experiment_id}")
def delete_experiment(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    exp = _require_experiment(session, experiment_id, current_user, roles=OWNER)
    exp.deleted_at = datetime.now(UTC)
    session.add(exp)
    session.commit()
    return {"success": True, "message": "Experiment deleted (soft)"}


# ── members ───────────────────────────────────────────────────────


def _member_payload(session: Session, member: ExperimentMember) -> dict:
    payload = _dump(member)
    user = session.get(User, member.user_id)
    payload["username"] = user.username if user else None
    payload["email"] = user.email if user else None
    payload["full_name"] = user.full_name if user else None
    return payload


@router.get("/{experiment_id}/members")
def list_members(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    members = session.exec(select(ExperimentMember).where(ExperimentMember.experiment_id == experiment_id)).all()
    return [_member_payload(session, m) for m in members]


@router.get("/{experiment_id}/member-candidates")
def list_member_candidates(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    """Users not yet members — same owner gate as adding one."""
    _require_experiment(session, experiment_id, current_user, roles=OWNER)
    member_ids = {m.user_id for m in session.exec(select(ExperimentMember).where(ExperimentMember.experiment_id == experiment_id)).all()}
    users = session.exec(select(User)).all()
    return [
        {"id": str(u.id), "username": u.username, "email": u.email, "full_name": u.full_name}
        for u in sorted(users, key=lambda u: u.username)
        if u.id not in member_ids
    ]


@router.post("/{experiment_id}/members", status_code=201)
def add_member(experiment_id: int, req: MemberCreate, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=OWNER)
    if req.role not in ("editor", "operator"):
        raise HTTPException(status_code=422, detail="New members must be editor or operator")
    if session.get(User, req.user_id) is None:
        raise HTTPException(status_code=404, detail="User not found")
    if _membership(session, experiment_id, req.user_id):
        raise HTTPException(status_code=409, detail="User is already a member")
    member = ExperimentMember(
        experiment_id=experiment_id, user_id=req.user_id, role=req.role,
        notify_email=req.notify_email,
    )
    session.add(member)
    session.commit()
    session.refresh(member)
    return _member_payload(session, member)


@router.put("/{experiment_id}/members/{user_id}")
def update_member(experiment_id: int, user_id: uuid.UUID, req: MemberUpdate, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=OWNER)
    member = _membership(session, experiment_id, user_id)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    if req.role is not None and req.role not in ("owner", "editor", "operator"):
        raise HTTPException(status_code=422, detail=f"Invalid role: {req.role}")
    if req.role is not None and member.role == "owner" and req.role != "owner" and _owner_count(session, experiment_id) <= 1:
        raise HTTPException(status_code=409, detail="Cannot demote the last owner")
    if req.role is not None:
        member.role = req.role
    if req.notify_email is not None:
        member.notify_email = req.notify_email
    session.add(member)
    session.commit()
    session.refresh(member)
    return _member_payload(session, member)


@router.put("/{experiment_id}/telegram-chat")
def update_telegram_chat(experiment_id: int, req: TelegramChatUpdate, session: SessionDep, current_user: CurrentUser):
    """Telegram group for this experiment's alerts. Owner/editor/superuser (EDITOR_PLUS)."""
    exp = _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    exp.telegram_chat_id = (req.chat_id or "").strip() or None
    exp.updated_at = datetime.now(UTC)
    session.add(exp)
    session.commit()
    session.refresh(exp)
    return _dump(exp)


@router.post("/{experiment_id}/telegram/test")
async def test_telegram(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    return await _daq_request("POST", "/notifications/test", {"telegram": True, "experiment_id": experiment_id}, timeout=20.0)


@router.delete("/{experiment_id}/members/{user_id}")
def remove_member(experiment_id: int, user_id: uuid.UUID, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=OWNER)
    member = _membership(session, experiment_id, user_id)
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    if member.role == "owner" and _owner_count(session, experiment_id) <= 1:
        raise HTTPException(status_code=409, detail="Cannot remove the last owner")
    session.delete(member)
    session.commit()
    return {"success": True}


# ── definitions ───────────────────────────────────────────────────


@router.post("/{experiment_id}/definitions/preview")
async def preview_definition(experiment_id: int, req: DefinitionPreviewRequest, session: SessionDep, current_user: CurrentUser):
    exp = _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    result = await _daq_request("POST", "/definitions/preview", {"source_py": req.source_py})
    active = session.get(ExperimentDefinitionVersion, exp.active_definition_version_id) if exp.active_definition_version_id else None
    canonical = _canonical_dict(result.get("canonical_json") or result.get("experiment"))
    diff = _json_diff(active.canonical_json if active else {}, canonical)
    return {
        "experiment": result.get("experiment"),
        "canonical_json": canonical,
        "source_hash": result.get("source_hash", ""),
        "active_version_id": exp.active_definition_version_id,
        "changed": bool(diff),
        "diff": diff,
    }


@router.post("/{experiment_id}/definitions", status_code=201, response_model=ExperimentDefinitionVersion)
async def save_definition(experiment_id: int, req: DefinitionSaveRequest, session: SessionDep, current_user: CurrentUser):
    exp = _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    if req.canonical_json is not None:
        canonical = req.canonical_json
    elif req.source_py:
        result = await _daq_request("POST", "/definitions/preview", {"source_py": req.source_py})
        canonical = _canonical_dict(result.get("canonical_json") or result.get("experiment"))
    else:
        raise HTTPException(status_code=422, detail="Provide source_py or canonical_json")
    versions = session.exec(select(ExperimentDefinitionVersion).where(ExperimentDefinitionVersion.experiment_id == experiment_id)).all()
    version_number = max((v.version_number for v in versions), default=0) + 1
    content_hash = hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()
    version = ExperimentDefinitionVersion(
        experiment_id=experiment_id,
        version_number=version_number,
        source_py=req.source_py,
        canonical_json=canonical,
        content_hash=content_hash,
        created_by_user_id=current_user.id,
    )
    session.add(version)
    session.commit()
    session.refresh(version)
    exp.active_definition_version_id = version.id
    exp.updated_at = datetime.now(UTC)
    session.add(exp)
    session.commit()
    session.refresh(version)
    return _dump(version)


@router.get("/{experiment_id}/definitions")
def list_definitions(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    versions = session.exec(
        select(ExperimentDefinitionVersion).where(ExperimentDefinitionVersion.experiment_id == experiment_id)
    ).all()
    return [
        {
            "id": v.id, "experiment_id": v.experiment_id, "version_number": v.version_number,
            "content_hash": v.content_hash, "created_by_user_id": v.created_by_user_id,
            "created_at": v.created_at,
        }
        for v in sorted(versions, key=lambda v: v.version_number)
    ]


def _get_version(session, experiment_id, version_id) -> ExperimentDefinitionVersion:
    version = session.get(ExperimentDefinitionVersion, version_id)
    if not version or version.experiment_id != experiment_id:
        raise HTTPException(status_code=404, detail="Definition version not found")
    return version


@router.get("/{experiment_id}/definitions/{ver_id}", response_model=ExperimentDefinitionVersion)
def get_definition(experiment_id: int, ver_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    return _dump(_get_version(session, experiment_id, ver_id))


@router.get("/{experiment_id}/definitions/{ver_id}/diff")
def diff_definition(experiment_id: int, ver_id: int, session: SessionDep, current_user: CurrentUser, base_version_id: Optional[int] = Query(default=None)):
    exp = _require_experiment(session, experiment_id, current_user)
    version = _get_version(session, experiment_id, ver_id)
    base_id = base_version_id if base_version_id is not None else exp.active_definition_version_id
    if base_id is None or base_id == ver_id:
        return {"version_id": ver_id, "base_version_id": base_id, "diff": []}
    base = _get_version(session, experiment_id, base_id)
    return {"version_id": ver_id, "base_version_id": base_id, "diff": _json_diff(base.canonical_json, version.canonical_json)}


# ── workflows ─────────────────────────────────────────────────────


@router.get("/{experiment_id}/workflows", response_model=list[WorkflowDefinition])
def list_workflows(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    return [_dump(w) for w in session.exec(select(WorkflowDefinition).where(WorkflowDefinition.experiment_id == experiment_id)).all()]


@router.post("/{experiment_id}/workflows", status_code=201, response_model=WorkflowDefinition)
def create_workflow(experiment_id: int, req: WorkflowCreate, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    _validate_tasks(req.tasks_json)
    wf = WorkflowDefinition(experiment_id=experiment_id, name=req.name, tasks_json=req.tasks_json, trip_policy_json=req.trip_policy_json)
    session.add(wf)
    session.commit()
    session.refresh(wf)
    return _dump(wf)


def _get_workflow(session, experiment_id, wf_id) -> WorkflowDefinition:
    wf = session.get(WorkflowDefinition, wf_id)
    if not wf or wf.experiment_id != experiment_id:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return wf


@router.put("/{experiment_id}/workflows/{wf_id}", response_model=WorkflowDefinition)
def update_workflow(experiment_id: int, wf_id: int, req: WorkflowUpdate, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    wf = _get_workflow(session, experiment_id, wf_id)
    if req.name is not None:
        wf.name = req.name
    if req.tasks_json is not None:
        _validate_tasks(req.tasks_json)
        wf.tasks_json = req.tasks_json
    if req.trip_policy_json is not None:
        wf.trip_policy_json = req.trip_policy_json
    wf.updated_at = datetime.now(UTC)
    session.add(wf)
    session.commit()
    session.refresh(wf)
    return _dump(wf)


@router.delete("/{experiment_id}/workflows/{wf_id}")
def delete_workflow(experiment_id: int, wf_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    wf = _get_workflow(session, experiment_id, wf_id)
    session.delete(wf)
    session.commit()
    return {"success": True}


@router.post("/{experiment_id}/workflows/{wf_id}/start", status_code=201, response_model=WorkflowRun)
async def start_workflow(experiment_id: int, wf_id: int, session: SessionDep, current_user: CurrentUser):
    exp = _require_experiment(session, experiment_id, current_user, roles=MEMBER)
    wf = _get_workflow(session, experiment_id, wf_id)
    if not exp.active_definition_version_id:
        raise HTTPException(status_code=409, detail="No active definition version")
    version = session.get(ExperimentDefinitionVersion, exp.active_definition_version_id)
    now = datetime.now(UTC)
    run = WorkflowRun(
        experiment_id=experiment_id, workflow_id=wf.id,
        definition_version_id=version.id, status="running",
        trigger_source="manual", started_at=now,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    try:
        await _daq_request("POST", "/workflow-runs/start", {
            "workflow_run_id": run.id,
            "experiment_id": experiment_id,
            "definition_version_id": version.id,
            "definition": version.canonical_json,
            "tasks": wf.tasks_json or [],
            "trip_policy": wf.trip_policy_json or {},
        })
    except HTTPException as exc:
        run.status = "failed"
        run.error = str(exc.detail)
        run.stopped_at = datetime.now(UTC)
        session.add(run)
        session.commit()
        raise HTTPException(status_code=502, detail=f"DAQ start failed: {exc.detail}")
    return _dump(run)


def _get_run(session, experiment_id, run_id) -> WorkflowRun:
    run = session.get(WorkflowRun, run_id)
    if not run or run.experiment_id != experiment_id:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return run


async def _workflow_run_action(experiment_id, run_id, action, session, current_user, new_status):
    _require_experiment(session, experiment_id, current_user, roles=MEMBER)
    run = _get_run(session, experiment_id, run_id)
    await _daq_request("POST", f"/workflow-runs/{run_id}/{action}", {})
    run.status = new_status
    session.add(run)
    session.commit()
    session.refresh(run)
    return _dump(run)


@router.post("/{experiment_id}/workflow-runs/{wfr_id}/stop", response_model=WorkflowRun)
async def stop_workflow_run(experiment_id: int, wfr_id: int, session: SessionDep, current_user: CurrentUser):
    return await _workflow_run_action(experiment_id, wfr_id, "stop", session, current_user, "stopping")


@router.post("/{experiment_id}/workflow-runs/{wfr_id}/pause", response_model=WorkflowRun)
async def pause_workflow_run(experiment_id: int, wfr_id: int, session: SessionDep, current_user: CurrentUser):
    return await _workflow_run_action(experiment_id, wfr_id, "pause", session, current_user, "paused")


@router.post("/{experiment_id}/workflow-runs/{wfr_id}/resume", response_model=WorkflowRun)
async def resume_workflow_run(experiment_id: int, wfr_id: int, session: SessionDep, current_user: CurrentUser):
    return await _workflow_run_action(experiment_id, wfr_id, "resume", session, current_user, "running")


TERMINAL_RUN_STATUSES = {"completed", "stopped", "failed", "tripped", "needs_operator"}


async def _run_with_live(session, run: WorkflowRun) -> dict:
    payload = _dump(run)
    live = None
    # Only active runs can have live DAQ state; finished runs use the DB row.
    if run.status not in TERMINAL_RUN_STATUSES:
        try:
            live = await _daq_request("GET", f"/workflow-runs/{run.id}/status", timeout=2.0)
        except Exception:
            live = None
    payload["live"] = live
    payload["effective_status"] = (live or {}).get("experiment_state") or run.status
    return payload


@router.get("/{experiment_id}/workflow-runs")
async def list_workflow_runs(
    experiment_id: int,
    session: SessionDep,
    current_user: CurrentUser,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    _require_experiment(session, experiment_id, current_user)
    runs = session.exec(
        select(WorkflowRun)
        .where(WorkflowRun.experiment_id == experiment_id)
        .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())  # type: ignore[attr-defined]
        .offset(offset)
        .limit(limit)
    ).all()
    return [await _run_with_live(session, run) for run in runs]


@router.get("/{experiment_id}/workflow-runs/{wfr_id}")
async def get_workflow_run(experiment_id: int, wfr_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    run = _get_run(session, experiment_id, wfr_id)
    return await _run_with_live(session, run)


@router.get("/{experiment_id}/workflow-runs/{wfr_id}/files")
async def list_workflow_run_files(experiment_id: int, wfr_id: int, session: SessionDep, current_user: CurrentUser):
    """Files produced by a workflow run (ROOT chunks, manifest, log, artifacts)."""
    _require_experiment(session, experiment_id, current_user)
    _get_run(session, experiment_id, wfr_id)
    return await _daq_request("GET", f"/workflow-runs/{wfr_id}/files")


@router.get("/{experiment_id}/workflow-runs/{wfr_id}/log")
async def get_workflow_run_log(experiment_id: int, wfr_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    _get_run(session, experiment_id, wfr_id)
    url = f"{config.DAQ_URL}/daq/experiments/workflow-runs/{wfr_id}/log"
    try:
        async with httpx.AsyncClient(timeout=10, verify=False, headers=config.DAQ_HEADERS) as client:
            resp = await client.get(url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"DAQ unreachable: {exc}")
    if resp.status_code == 404:
        return Response(content="", media_type="text/plain")
    if resp.status_code >= 400:
        raise HTTPException(status_code=resp.status_code, detail=resp.text)
    return Response(content=resp.text, media_type="text/plain")


@router.get("/{experiment_id}/workflow-runs/{wfr_id}/files/{name:path}")
async def download_workflow_run_file(
    experiment_id: int,
    wfr_id: int,
    name: str,
    session: SessionDep,
    current_user: User = Depends(get_current_user_from_query),
):
    _require_experiment(session, experiment_id, current_user)
    _get_run(session, experiment_id, wfr_id)
    from .daq import _stream_from_daq

    url = f"{config.DAQ_URL}/daq/experiments/workflow-runs/{wfr_id}/files/{quote(name)}"
    basename = name.rsplit("/", 1)[-1]
    return await _stream_from_daq(url, "application/octet-stream", filename=basename)


@router.get("/{experiment_id}/workflow-runs/{wfr_id}/download")
async def download_workflow_run_archive(
    experiment_id: int,
    wfr_id: int,
    session: SessionDep,
    current_user: User = Depends(get_current_user_from_query),
):
    _require_experiment(session, experiment_id, current_user)
    _get_run(session, experiment_id, wfr_id)
    from .daq import _stream_from_daq

    url = f"{config.DAQ_URL}/daq/experiments/workflow-runs/{wfr_id}/download"
    return await _stream_from_daq(url, "application/zip", filename=f"workflow_{wfr_id}.zip")


# ── schedules ─────────────────────────────────────────────────────


@router.get("/{experiment_id}/schedules", response_model=list[ExperimentSchedule])
def list_schedules(experiment_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user)
    wf_ids = [w.id for w in session.exec(select(WorkflowDefinition).where(WorkflowDefinition.experiment_id == experiment_id)).all()]
    if not wf_ids:
        return []
    return [_dump(s) for s in session.exec(select(ExperimentSchedule).where(ExperimentSchedule.workflow_id.in_(wf_ids))).all()]


@router.post("/{experiment_id}/schedules", status_code=201, response_model=ExperimentSchedule)
def create_schedule(experiment_id: int, req: ScheduleCreate, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    _get_workflow(session, experiment_id, req.workflow_id)
    _validate_trigger(req.trigger_type, req.trigger_expr)
    _validate_missed_policy(req.missed_policy)
    sched = ExperimentSchedule(
        workflow_id=req.workflow_id, name=req.name, trigger_type=req.trigger_type,
        trigger_expr=req.trigger_expr, missed_policy=req.missed_policy, enabled=req.enabled,
    )
    session.add(sched)
    session.commit()
    session.refresh(sched)
    return _dump(sched)


def _get_schedule(session, experiment_id, sched_id) -> ExperimentSchedule:
    sched = session.get(ExperimentSchedule, sched_id)
    if not sched:
        raise HTTPException(status_code=404, detail="Schedule not found")
    _get_workflow(session, experiment_id, sched.workflow_id)
    return sched


@router.put("/{experiment_id}/schedules/{sched_id}", response_model=ExperimentSchedule)
def update_schedule(experiment_id: int, sched_id: int, req: ScheduleUpdate, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    sched = _get_schedule(session, experiment_id, sched_id)
    if req.trigger_type is not None:
        sched.trigger_type = req.trigger_type
    if req.trigger_expr is not None:
        sched.trigger_expr = req.trigger_expr
    _validate_trigger(sched.trigger_type, sched.trigger_expr)
    if req.name is not None:
        sched.name = req.name
    if req.missed_policy is not None:
        _validate_missed_policy(req.missed_policy)
        sched.missed_policy = req.missed_policy
    if req.enabled is not None:
        sched.enabled = req.enabled
        if req.enabled:
            sched.next_run_at = None  # DAQ scheduler recomputes on next tick
    session.add(sched)
    session.commit()
    session.refresh(sched)
    return _dump(sched)


@router.delete("/{experiment_id}/schedules/{sched_id}")
def delete_schedule(experiment_id: int, sched_id: int, session: SessionDep, current_user: CurrentUser):
    _require_experiment(session, experiment_id, current_user, roles=EDITOR_PLUS)
    sched = _get_schedule(session, experiment_id, sched_id)
    session.delete(sched)
    session.commit()
    return {"success": True}


# ── calibrations ──────────────────────────────────────────────────


@router.get("/{experiment_id}/calibrations", response_model=list[CalibrationArtifact])
def list_calibrations(experiment_id: int, session: SessionDep, current_user: CurrentUser, status_filter: Optional[str] = Query(default=None, alias="status")):
    _require_experiment(session, experiment_id, current_user)
    stmt = select(CalibrationArtifact).where(CalibrationArtifact.experiment_id == experiment_id)
    if status_filter:
        stmt = stmt.where(CalibrationArtifact.status == status_filter)
    return [_dump(a) for a in session.exec(stmt).all()]


async def _review_calibration(experiment_id, cal_id, action, session, current_user):
    roles = OWNER if action == "apply" else EDITOR_PLUS
    _require_experiment(session, experiment_id, current_user, roles=roles)
    artifact = session.get(CalibrationArtifact, cal_id)
    if not artifact or artifact.experiment_id != experiment_id:
        raise HTTPException(status_code=404, detail="Calibration artifact not found")
    await _daq_request("POST", f"/calibrations/{cal_id}/{action}", {"reviewed_by_user_id": str(current_user.id)})
    session.refresh(artifact)
    return _dump(artifact)


@router.post("/{experiment_id}/calibrations/{cal_id}/apply", response_model=CalibrationArtifact)
async def apply_calibration(experiment_id: int, cal_id: int, session: SessionDep, current_user: CurrentUser):
    return await _review_calibration(experiment_id, cal_id, "apply", session, current_user)


@router.post("/{experiment_id}/calibrations/{cal_id}/reject", response_model=CalibrationArtifact)
async def reject_calibration(experiment_id: int, cal_id: int, session: SessionDep, current_user: CurrentUser):
    return await _review_calibration(experiment_id, cal_id, "reject", session, current_user)


# ── live WebSocket proxy ──────────────────────────────────────────


@router.websocket("/ws/{experiment_id}")
async def proxy_experiment_websocket(websocket: WebSocket, experiment_id: int, token: str = Query(...)):
    """Relay live experiment events; JWT in query (same pattern as /daq/ws)."""
    # Accept first so the browser gets a real close code instead of a failed handshake.
    await websocket.accept()
    try:
        payload = jwt.decode(token, config.SECRET_KEY, algorithms=[config.ALGORITHM])
        token_data = TokenPayload(**payload)
        if not token_data.sub:
            raise ValueError
        with Session(engine) as session:
            user = session.get(User, uuid.UUID(token_data.sub))
    except (jwt.InvalidTokenError, ValidationError, ValueError):
        user = None
    if not user or not user.is_active:
        await websocket.close(code=4401)
        return

    daq_ws_url = f"ws://{config.DAQ_HOST}:{config.DAQ_PORT}/ws/experiments/{experiment_id}"
    try:
        upstream = await websockets.connect(daq_ws_url, additional_headers=config.DAQ_HEADERS)
    except Exception:
        await websocket.close(code=1011)
        return

    async def client_to_upstream():
        while True:
            await upstream.send(await websocket.receive_text())

    async def upstream_to_client():
        async for message in upstream:
            await websocket.send_text(message)

    tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        code = getattr(upstream, "close_code", None)
        await upstream.close()
        try:
            await websocket.close(code=code if code and code >= 1000 and code not in (1005, 1006) else 1000)
        except Exception:
            pass
