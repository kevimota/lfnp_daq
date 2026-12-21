"""Milestone 7 backend experiment route tests (sqlite + overridden auth/DAQ proxy)."""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import JSON
from sqlmodel import Session, SQLModel, create_engine

from app.core.db import get_db
from app.models.auth import User
import app.models.detector  # noqa: F401  (registers detector table for FK)
from app.models.experiment import (
    CalibrationArtifact,
    Experiment,
    ExperimentMember,
    WorkflowRun,
)
from app.routes import experiments as exp_routes
from app.routes.users import get_current_user


def _make_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    # PostgreSQL JSONB is used by the models; swap to generic JSON for sqlite.
    for table in SQLModel.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)

    owner = User(username="owner1", email="owner@example.com", hashed_password="x")
    editor = User(username="editor1", email="editor@example.com", hashed_password="x")
    other = User(username="other1", email="other@example.com", hashed_password="x")
    for user in (owner, editor, other):
        session.add(user)
    session.commit()
    for user in (owner, editor, other):
        session.refresh(user)

    holder = {"user": owner}

    def fake_current_user():
        return holder["user"]

    daq_calls = []

    async def fake_daq_request(method, path, payload=None, timeout=15.0):
        daq_calls.append((method, path, payload))
        if path == "/analysis-scripts":
            return [{"name": "iv_knee_finder", "description": "Fit I-V knee"}]
        if path == "/definitions/preview":
            return {
                "experiment": {"type": "Experiment", "name": "PreviewExp"},
                "canonical_json": '{"type": "Experiment", "name": "PreviewExp"}',
                "source_hash": "abc123",
            }
        if path.endswith("/apply"):
            artifact_id = int(path.split("/")[-2])
            artifact = session.get(CalibrationArtifact, artifact_id)
            if artifact:
                artifact.status = "applied"
                session.add(artifact)
                session.commit()
        return {}

    monkeypatch.setattr(exp_routes, "_daq_request", fake_daq_request)

    app = FastAPI()
    app.include_router(exp_routes.router)
    app.dependency_overrides[get_db] = lambda: (yield session)
    app.dependency_overrides[get_current_user] = fake_current_user
    client = TestClient(app, raise_server_exceptions=False)
    return client, session, holder, daq_calls


def _create_experiment(client):
    resp = client.post("/experiments", json={"name": f"Exp-{uuid.uuid4().hex[:8]}", "description": "d"})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_experiment_crud_and_member_roles(monkeypatch):
    client, session, holder, _calls = _make_client(monkeypatch)
    owner, editor, other = holder["user"], None, None
    users = session.query(User).all() if hasattr(session, "query") else None
    from sqlmodel import select

    all_users = {u.username: u for u in session.exec(select(User)).all()}
    owner, editor, other = all_users["owner1"], all_users["editor1"], all_users["other1"]
    holder["user"] = owner

    exp = _create_experiment(client)
    exp_id = exp["id"]
    # creator is owner member
    members = client.get(f"/experiments/{exp_id}/members").json()
    assert [m["role"] for m in members] == ["owner"]
    assert members[0]["username"] == "owner1" and members[0]["email"]

    # candidates exclude existing members and are owner-only
    candidates = client.get(f"/experiments/{exp_id}/member-candidates")
    assert candidates.status_code == 200
    assert "owner1" not in [c["username"] for c in candidates.json()]

    # owner adds editor
    resp = client.post(f"/experiments/{exp_id}/members", json={"user_id": str(editor.id), "role": "editor"})
    assert resp.status_code == 201, resp.text
    assert resp.json()["username"] == "editor1"

    # Telegram chat: set at creation, changeable by owner/editor/superuser
    created = client.post("/experiments", json={"name": f"Chat-{uuid.uuid4().hex[:8]}", "telegram_chat_id": "-100111"})
    assert created.status_code == 201 and created.json()["telegram_chat_id"] == "-100111"

    resp = client.put(f"/experiments/{exp_id}/telegram-chat", json={"chat_id": "-100999"})
    assert resp.status_code == 200 and resp.json()["telegram_chat_id"] == "-100999"
    resp = client.post(f"/experiments/{exp_id}/telegram/test")
    assert resp.status_code == 200, resp.text
    assert ("POST", "/notifications/test", {"telegram": True, "experiment_id": exp_id}) in _calls

    holder["user"] = editor
    resp = client.put(f"/experiments/{exp_id}/telegram-chat", json={"chat_id": "-100888"})
    assert resp.status_code == 200 and resp.json()["telegram_chat_id"] == "-100888"

    # editor cannot add members, but can update experiment
    holder["user"] = editor
    assert client.post(f"/experiments/{exp_id}/members", json={"user_id": str(other.id), "role": "operator"}).status_code == 403
    assert client.get(f"/experiments/{exp_id}/member-candidates").status_code == 403
    assert client.put(f"/experiments/{exp_id}", json={"description": "by editor"}).status_code == 200

    # operator is read-only for definitions
    member = ExperimentMember(experiment_id=exp_id, user_id=other.id, role="operator")
    session.add(member)
    session.commit()
    holder["user"] = other
    assert client.post(f"/experiments/{exp_id}/definitions", json={"canonical_json": {"name": "x"}}).status_code == 403
    assert client.put(f"/experiments/{exp_id}/telegram-chat", json={"chat_id": "-100000"}).status_code == 403
    assert client.post(f"/experiments/{exp_id}/telegram/test").status_code == 403
    assert client.get(f"/experiments/{exp_id}").status_code == 200

    # last-owner guards
    holder["user"] = owner
    assert client.delete(f"/experiments/{exp_id}/members/{owner.id}").status_code == 409
    assert client.put(f"/experiments/{exp_id}/members/{owner.id}", json={"role": "editor"}).status_code == 409

    # soft delete hides from list
    assert client.delete(f"/experiments/{exp_id}").status_code == 200
    assert all(e["id"] != exp_id for e in client.get("/experiments").json())


def test_definitions_versioning_preview_and_diff(monkeypatch):
    client, session, holder, calls = _make_client(monkeypatch)
    exp = _create_experiment(client)
    exp_id = exp["id"]

    # start requires an active definition
    from sqlmodel import select

    wf_resp = client.post(f"/experiments/{exp_id}/workflows", json={"name": "wf", "tasks_json": [{"type": "wait", "params": {}}]})
    assert wf_resp.status_code == 201, wf_resp.text
    wf_id = wf_resp.json()["id"]
    assert client.post(f"/experiments/{exp_id}/workflows/{wf_id}/start").status_code == 409

    v1 = client.post(f"/experiments/{exp_id}/definitions", json={"canonical_json": {"type": "Experiment", "name": "A"}})
    assert v1.status_code == 201, v1.text
    assert v1.json()["version_number"] == 1

    preview = client.post(f"/experiments/{exp_id}/definitions/preview", json={"source_py": "x = 1"})
    assert preview.status_code == 200, preview.text
    assert preview.json()["changed"] is True
    assert any(d["path"] == "name" for d in preview.json()["diff"])

    v2 = client.post(f"/experiments/{exp_id}/definitions", json={"canonical_json": {"type": "Experiment", "name": "B"}})
    assert v2.json()["version_number"] == 2
    listed = client.get(f"/experiments/{exp_id}/definitions").json()
    assert [v["version_number"] for v in listed] == [1, 2]
    assert all("source_py" not in v for v in listed)

    diff = client.get(f"/experiments/{exp_id}/definitions/{v2.json()['id']}/diff?base_version_id={v1.json()['id']}")
    assert diff.status_code == 200
    assert diff.json()["diff"] == [{"path": "name", "before": "A", "after": "B"}]

    # start now proxies to DAQ with the active canonical definition
    start = client.post(f"/experiments/{exp_id}/workflows/{wf_id}/start")
    assert start.status_code == 201, start.text
    assert start.json()["status"] == "running"
    start_call = [c for c in calls if c[1] == "/workflow-runs/start"]
    assert start_call and start_call[0][2]["definition"]["name"] == "B"
    assert start_call[0][2]["workflow_run_id"] == start.json()["id"]

    run_id = start.json()["id"]
    runs = client.get(f"/experiments/{exp_id}/workflow-runs")
    assert runs.status_code == 200, runs.text
    assert [r["id"] for r in runs.json()] == [run_id]
    assert runs.json()[0]["effective_status"] == "running"
    single = client.get(f"/experiments/{exp_id}/workflow-runs/{run_id}")
    assert single.status_code == 200 and single.json()["id"] == run_id
    assert client.get(f"/experiments/{exp_id}/workflow-runs/99999").status_code == 404
    assert client.post(f"/experiments/{exp_id}/workflow-runs/{run_id}/pause").status_code == 200
    assert client.post(f"/experiments/{exp_id}/workflow-runs/{run_id}/stop").status_code == 200


def test_schedules_and_calibrations(monkeypatch):
    client, session, holder, calls = _make_client(monkeypatch)
    from sqlmodel import select

    all_users = {u.username: u for u in session.exec(select(User)).all()}
    owner, editor = all_users["owner1"], all_users["editor1"]
    holder["user"] = owner
    exp = _create_experiment(client)
    exp_id = exp["id"]
    session.add(ExperimentMember(experiment_id=exp_id, user_id=editor.id, role="editor"))
    session.commit()

    wf = client.post(f"/experiments/{exp_id}/workflows", json={"name": "wf", "tasks_json": []}).json()

    bad = client.post(f"/experiments/{exp_id}/schedules", json={
        "workflow_id": wf["id"], "trigger_type": "interval", "trigger_expr": "banana",
    })
    assert bad.status_code == 422

    good = client.post(f"/experiments/{exp_id}/schedules", json={
        "workflow_id": wf["id"], "name": "nightly", "trigger_type": "cron",
        "trigger_expr": "0 3 * * *", "missed_policy": "run_once_when_free",
    })
    assert good.status_code == 201, good.text
    assert len(client.get(f"/experiments/{exp_id}/schedules").json()) == 1

    artifact = CalibrationArtifact(
        experiment_id=exp_id, kind="hv_iv_knee", status="proposed",
        metrics_json={}, proposed_changes_json=[{"channel_id": 11, "new_working_value": 750.0}],
    )
    session.add(artifact)
    session.commit()
    session.refresh(artifact)

    # editor cannot apply (owner only), owner can (DAQ proxy flips status)
    holder["user"] = editor
    assert client.post(f"/experiments/{exp_id}/calibrations/{artifact.id}/apply").status_code == 403
    holder["user"] = owner
    applied = client.post(f"/experiments/{exp_id}/calibrations/{artifact.id}/apply")
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"
    assert any(c[1].endswith("/apply") for c in calls)

    listed = client.get(f"/experiments/{exp_id}/calibrations", params={"status": "applied"}).json()
    assert [a["id"] for a in listed] == [artifact.id]


def test_analysis_job_create_is_pending(monkeypatch):
    client, session, holder, calls = _make_client(monkeypatch)
    exp = _create_experiment(client)
    resp = client.post(f"/experiments/{exp['id']}/analysis-jobs", json={
        "script_name": "iv_knee_finder",
        "params_json": {"files": ["/data/daq/x.root"], "params": {}, "timeout_seconds": 30},
    })
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "pending"
    run_calls = [c for c in calls if c[1] == "/analysis-jobs/run"]
    assert run_calls and run_calls[0][2]["job_id"] == resp.json()["id"]
    assert run_calls[0][2]["files"] == ["/data/daq/x.root"]
    scripts = client.get("/experiments/analysis-scripts").json()
    assert [s["name"] for s in scripts] == ["iv_knee_finder"]


def test_workflow_run_files_and_status_scaling(monkeypatch):
    client, session, holder, calls = _make_client(monkeypatch)
    exp = _create_experiment(client)
    exp_id = exp["id"]
    runs = []
    for status in ("completed", "running"):
        run = WorkflowRun(experiment_id=exp_id, status=status, trigger_source="manual")
        session.add(run)
        session.commit()
        session.refresh(run)
        runs.append(run)

    calls.clear()
    resp = client.get(f"/experiments/{exp_id}/workflow-runs")
    assert resp.status_code == 200, resp.text
    # Only the active run asks the DAQ for live status.
    status_calls = [c[1] for c in calls if c[1].endswith("/status")]
    assert status_calls == [f"/workflow-runs/{runs[1].id}/status"]

    limited = client.get(f"/experiments/{exp_id}/workflow-runs?limit=1")
    assert [r["id"] for r in limited.json()] == [runs[1].id]

    files = client.get(f"/experiments/{exp_id}/workflow-runs/{runs[0].id}/files")
    assert files.status_code == 200, files.text
    assert ("GET", f"/workflow-runs/{runs[0].id}/files", None) in calls


def test_json_diff_reports_only_changed_leaves():
    from app.routes.experiments import _json_diff

    before = {
        "detectors": [
            {"name": "A", "working_values": {"ch1": 500.0}},
            {"name": "B", "working_values": {"ch1": 100.0}},
        ],
        "vme_crates": [],
        "removed": {"nested": 7},
    }
    after = {
        "detectors": [
            {"name": "A", "working_values": {"ch1": 500.0}},
            {"name": "B", "working_values": {"ch1": 120.0}},
        ],
        "vme_crates": [],
        "digitizers": [{"name": "d1", "digitizer_id": 9}],
    }

    changes = _json_diff(before, after)
    by_path = {c["path"]: c for c in changes}

    assert by_path["detectors[1].working_values.ch1"] == {
        "path": "detectors[1].working_values.ch1",
        "before": 100.0,
        "after": 120.0,
    }
    # Added subtrees are expanded leaf by leaf, not dumped as one blob.
    assert by_path["digitizers[0].name"]["before"] is None
    assert by_path["digitizers[0].name"]["after"] == "d1"
    assert by_path["digitizers[0].digitizer_id"]["after"] == 9
    # Unchanged detector A produces nothing.
    assert not any(c["path"].startswith("detectors[0]") for c in changes)
    assert not any(c["path"] == "vme_crates" for c in changes)
    assert by_path["removed.nested"] == {
        "path": "removed.nested",
        "before": 7,
        "after": None,
    }
