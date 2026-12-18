"""Tests for Milestone 7: scheduler, notifications, persistence, DAQ API, calibration breaks."""

import asyncio
import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from . import db_log
from .arbiter import ResourceArbiter
from .dsl import DetectorRef, Experiment
from .fsm import TaskState
from .notifications import CRITICAL, INFO, WARNING, NotificationService, classify_event
from .orchestrator import WorkflowOrchestrator
from .scheduler import WorkflowScheduler, next_cron_run, next_run_at, reconcile_interrupted_runs
from ..hardware.sim_power import SimCaenPS

NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


# ── trigger parsing ───────────────────────────────────────────────


def test_next_run_interval_and_cron():
    assert next_run_at("interval", "3600", NOW) == NOW + timedelta(hours=1)
    assert next_cron_run("0 3 * * *", NOW) == datetime(2026, 1, 16, 3, 0, tzinfo=UTC)
    assert next_cron_run("*/30 9-17 * * 1-5", datetime(2026, 1, 15, 17, 30, tzinfo=UTC)) == datetime(
        2026, 1, 16, 9, 0, tzinfo=UTC
    )
    assert next_cron_run("0 0 1 * *", NOW) == datetime(2026, 2, 1, 0, 0, tzinfo=UTC)
    with pytest.raises(ValueError):
        next_run_at("interval", "0", NOW)


# ── notifications ─────────────────────────────────────────────────


class _NotifySession:
    def __init__(self, members, users):
        self.members = members
        self.users = users

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def exec(self, statement):
        return SimpleNamespace(all=lambda: list(self.members))

    def get(self, model, ident):
        return self.users.get(str(ident))


def test_classify_event_categories():
    assert classify_event("hv_trip") == CRITICAL
    assert classify_event("disk_warning", {"free_fraction": 0.01}) == CRITICAL
    assert classify_event("disk_warning", {"free_fraction": 0.05}) == WARNING
    assert classify_event("hv_adjustment", {"status": "stale_sensor_hold"}) == WARNING
    assert classify_event("hv_adjustment", {"status": "applied"}) is None
    assert classify_event("calibration_proposed") == INFO
    assert classify_event("workflow_finished") == INFO
    assert classify_event("workflow_failed") == WARNING


@pytest.mark.asyncio
async def test_notification_rate_limiting_and_transports():
    import uuid as uuid_mod

    user_id = uuid_mod.uuid4()
    members = [SimpleNamespace(user_id=user_id, notify_email=True, role="owner")]
    users = {str(user_id): SimpleNamespace(email="op@example.com")}
    session = _NotifySession(members, users)
    emails = []
    clock = {"t": 0.0}
    service = NotificationService(
        smtp_host="smtp.example",
        smtp_from="daq@example.com",
        rate_limit_seconds=300.0,
        session_factory=lambda: session,
        monotonic_fn=lambda: clock["t"],
        send_email_fn=lambda to, subj, body, frm: emails.append((to, subj)),
    )

    assert await service.notify(1, CRITICAL, "Trip", "bad") is True
    assert await service.notify(1, CRITICAL, "Trip 2", "bad again") is True  # CRITICAL bypasses
    assert await service.notify(1, WARNING, "Stale sensor", "x") is True
    assert await service.notify(1, WARNING, "Stale sensor", "y") is False  # coalesced
    clock["t"] += 301.0
    assert await service.notify(1, WARNING, "Stale sensor", "z") is True

    assert [e[0] for e in emails] == ["op@example.com"] * 4


@pytest.mark.asyncio
async def test_notification_settings_from_db():
    class _SettingsSession:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, model, ident):
            if self.value is None:
                return None
            if ident == "notifications":
                return SimpleNamespace(value=self.value)
            if ident == "telegram":
                return SimpleNamespace(value={"bot_token": "123:ABC"})
            if ident == 9:
                return SimpleNamespace(telegram_chat_id="-100999")
            return None

        def exec(self, statement):
            member = SimpleNamespace(user_id="x", notify_email=False, role="owner")
            return SimpleNamespace(all=lambda: [member])

    hooks = []
    settings = {
        "smtp_host": "db.example",
        "smtp_port": 2525,
        "smtp_user": "dbuser",
        "smtp_password": "dbpass",
        "smtp_from": "alerts@example.com",
        "use_tls": False,
    }
    service = NotificationService(
        smtp_host=None,
        smtp_from=None,
        session_factory=lambda: _SettingsSession(settings),
        send_email_fn=lambda *a: None,
        post_telegram_fn=lambda url, payload: hooks.append((url, payload)),
    )
    assert await service.notify(9, CRITICAL, "Trip", "bad") is True
    assert service.smtp_host == "db.example"
    assert service.smtp_port == 2525
    assert service.smtp_from == "alerts@example.com"
    assert service.use_tls is False
    assert service.telegram_bot_token == "123:ABC"
    assert hooks == [("https://api.telegram.org/bot123:ABC/sendMessage", {"chat_id": "-100999", "text": "Trip\nbad"})]

    # No stored row -> env/constructor values remain in force.
    fallback = NotificationService(
        smtp_host="env.example",
        session_factory=lambda: _SettingsSession(None),
        send_email_fn=lambda *a: None,
        post_telegram_fn=lambda url, payload: None,
    )
    await fallback.notify(9, CRITICAL, "Trip", "bad")
    assert fallback.smtp_host == "env.example"
    assert fallback.telegram_bot_token is None


def test_daq_notification_test_endpoint(monkeypatch):
    from daq.api import experiments as api_experiments

    emails, telegrams = [], []

    class FakeNotifier:
        def __init__(self, session_factory=None):
            self.smtp_host = "smtp.example"
            self.smtp_from = "daq@example.com"
            self.telegram_bot_token = "123:ABC"
            self._send_email_fn = lambda to, subj, body, frm: emails.append((to, frm))

        def _apply_db_settings(self):
            pass

        def _experiment_chat_id(self, experiment_id):
            return "-100999" if experiment_id == 9 else None

        async def _send_telegram(self, chat_id, subject, message):
            telegrams.append((chat_id, subject))
            return True

    monkeypatch.setattr(api_experiments, "NotificationService", FakeNotifier)
    app = FastAPI()
    app.include_router(api_experiments.router, prefix="/daq")
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post("/daq/experiments/notifications/test", json={"email": "op@example.com", "telegram": True, "experiment_id": 9})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"email_sent": True, "telegram_sent": True}
    assert emails == [("op@example.com", "daq@example.com")]
    assert telegrams == [("-100999", "LFNP DAQ test notification")]

    assert client.post("/daq/experiments/notifications/test", json={}).status_code == 422
    assert client.post("/daq/experiments/notifications/test", json={"telegram": True, "experiment_id": 5}).status_code == 422


# ── db_log ────────────────────────────────────────────────────────


class _CaptureSession:
    def __init__(self):
        self.added = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        obj.id = 42

    def get(self, model, ident):
        return None

    def rollback(self):
        pass


def test_db_log_hv_adjustments_and_artifact_insert():
    rows = [
        {
            "timestamp_ms": 1700000000000,
            "detector": "TestDet", "channel_id": 11, "channel_label": "chA",
            "ps_id": 1, "slot": 0, "channel": 1,
            "sensor_inputs_json": '{"T": 22.0}',
            "v_working": 500.0, "v_raw": float("nan"), "v_target": 520.0,
            "vset_before": 500.0, "vset_after": 520.0,
            "dry_run": False, "applied": True, "clamped": False,
            "status": "applied", "reason": "",
        }
    ]
    session = _CaptureSession()
    count = db_log.log_hv_adjustments(rows, workflow_run_id=7, task_run_id=7001, session_factory=lambda: session)
    assert count == 1
    assert session.committed is True
    row = session.added[0]
    assert row.workflow_run_id == 7
    assert row.task_run_id == 7001
    assert row.v_raw is None
    assert row.sensor_inputs_json == {"T": 22.0}
    assert row.timestamp == datetime.fromtimestamp(1700000000, tz=UTC)

    session2 = _CaptureSession()
    db_id = db_log.insert_calibration_artifact(
        {
            "kind": "hv_iv_knee", "status": "proposed", "workflow_run_id": 7,
            "task_run_id": 7001, "source_data_path": "x.root",
            "metrics": {"a": np.float32(1.5)}, "proposed_changes": [{"channel_id": 11}],
        },
        experiment_id=1, detector_id=1, session_factory=lambda: session2,
    )
    assert db_id == 42
    assert session2.added[0].metrics_json == {"a": 1.5}
    assert session2.added[0].experiment_id == 1


# ── scheduler ─────────────────────────────────────────────────────


class _SchedSession:
    def __init__(self, schedules, workflows, experiments, versions):
        self.schedules = schedules
        self.workflows = {g(workflow_id): w for workflow_id, w in workflows.items()} if False else workflows
        self.experiments = experiments
        self.versions = versions
        self.added = []
        self._next_id = 77

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def exec(self, statement):
        text = str(statement)
        if "experiment_schedule" in text:
            return SimpleNamespace(all=lambda: list(self.schedules))
        if "workflow_run" in text:
            return SimpleNamespace(all=lambda: [])
        if "task_run" in text:
            return SimpleNamespace(all=lambda: [])
        return SimpleNamespace(all=lambda: [])

    def get(self, model, ident):
        table = getattr(model, "__tablename__", "")
        if table == "workflow_definition":
            return self.workflows.get(ident)
        if table == "experiment":
            return self.experiments.get(ident)
        if table == "experiment_definition_version":
            return self.versions.get(ident)
        if table == "experiment_schedule":
            return next((s for s in self.schedules if s.id == ident), None)
        return None

    def add(self, obj):
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id

    def commit(self):
        pass

    def refresh(self, obj):
        pass

    def rollback(self):
        pass


def _scheduler_setup(missed_policy="skip", next_run_at_dt=None):
    experiment = Experiment(name="SchedExp")
    experiment.add_detector(DetectorRef(name="TestDet", working_values={"chA": 500.0}))
    sched = SimpleNamespace(
        id=1, workflow_id=10, name="nightly", trigger_type="interval", trigger_expr="3600",
        missed_policy=missed_policy, enabled=True,
        last_run_at=None, next_run_at=next_run_at_dt or (NOW - timedelta(minutes=1)),
    )
    workflow = SimpleNamespace(
        id=10, experiment_id=1, name="wf",
        tasks_json=[{"type": "unified_scan", "params": {"voltage_points": [100.0]}}],
        trip_policy_json={},
    )
    exp_row = SimpleNamespace(id=1, active_definition_version_id=5)
    version = SimpleNamespace(id=5, canonical_json=experiment.to_dict())
    session = _SchedSession([sched], {10: workflow}, {1: exp_row}, {5: version})
    return sched, workflow, session


class _FakeOrchestrator:
    def __init__(self, contexts=()):
        self._arbiter = ResourceArbiter()
        self._contexts = list(contexts)
        self.started = []
        self.preempt_calls = []

    def contexts(self):
        return list(self._contexts)

    def start_workflow(self, **kwargs):
        self.started.append(kwargs)
        return SimpleNamespace(workflow_run_id=kwargs["workflow_run_id"], error=None, task_task=None)

    async def preempt_and_run(self, holder_id, **kwargs):
        self.preempt_calls.append((holder_id, kwargs))
        return {"preempted": True, "resumed": True, "calibration_success": True}


@pytest.mark.asyncio
async def test_scheduler_starts_due_workflow_and_reschedules():
    sched, workflow, session = _scheduler_setup()
    orch = _FakeOrchestrator()
    scheduler = WorkflowScheduler(orch, session_factory=lambda: session, now_fn=lambda: NOW)
    started = await scheduler.tick(NOW)
    assert started == 1
    assert orch.started[0]["persist"] is True
    assert orch.started[0]["trigger_source"] == "schedule"
    assert orch.started[0]["workflow_id"] == 10
    assert sched.last_run_at == NOW
    assert sched.next_run_at == NOW + timedelta(hours=1)


@pytest.mark.asyncio
async def test_scheduler_skip_and_run_once_when_busy():
    sched, workflow, session = _scheduler_setup(missed_policy="skip")
    orch = _FakeOrchestrator()
    orch._arbiter.acquire({("scan", "all")}, workflow_run_id=999, task_run_id=999)
    scheduler = WorkflowScheduler(orch, session_factory=lambda: session, now_fn=lambda: NOW)
    assert await scheduler.tick(NOW) == 0
    assert orch.started == []
    assert sched.next_run_at == NOW + timedelta(hours=1)

    sched2, workflow2, session2 = _scheduler_setup(missed_policy="run_once_when_free")
    orch2 = _FakeOrchestrator()
    orch2._arbiter.acquire({("scan", "all")}, workflow_run_id=999, task_run_id=999)
    scheduler2 = WorkflowScheduler(orch2, session_factory=lambda: session2, now_fn=lambda: NOW)
    assert await scheduler2.tick(NOW) == 0
    assert sched2.next_run_at == NOW - timedelta(minutes=1)  # stays due


@pytest.mark.asyncio
async def test_scheduler_triggers_calibration_break_for_preemptible_holder():
    sched, workflow, session = _scheduler_setup()
    holder = SimpleNamespace(
        workflow_run_id=55, current_task_type="stable_run",
        current_resource_keys={("scan", "all")},
        current_task=SimpleNamespace(params={"preemptible": True}),
    )
    orch = _FakeOrchestrator(contexts=[holder])
    orch._arbiter.acquire({("scan", "all")}, workflow_run_id=55, task_run_id=55000)
    scheduler = WorkflowScheduler(orch, session_factory=lambda: session, now_fn=lambda: NOW)
    assert await scheduler.tick(NOW) == 1
    await asyncio.sleep(0)  # let the scheduled calibration-break task run
    assert len(orch.preempt_calls) == 1
    assert orch.preempt_calls[0][0] == 55
    assert sched.last_run_at == NOW


def test_reconcile_marks_interrupted_runs():
    class ReconcileSession:
        def __init__(self):
            self.runs = [SimpleNamespace(status="running", error=None, stopped_at=None)]
            self.tasks = [SimpleNamespace(status="running", error=None, stopped_at=None)]
            self.committed = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def exec(self, statement):
            if "task_run" in str(statement):
                return SimpleNamespace(all=lambda: list(self.tasks))
            return SimpleNamespace(all=lambda: list(self.runs))

        def add(self, obj):
            pass

        def commit(self):
            self.committed = True

    session = ReconcileSession()
    counts = reconcile_interrupted_runs(session_factory=lambda: session, now_fn=lambda: NOW)
    assert counts == {"workflow_runs": 1, "task_runs": 1}
    assert session.runs[0].status == "interrupted"
    assert session.runs[0].error == "DAQ service restarted"
    assert session.tasks[0].status == "interrupted"


# ── DAQ API ───────────────────────────────────────────────────────


class _ApiSession:
    def __init__(self, artifact_row):
        self.artifact_row = artifact_row
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, model, ident):
        if getattr(model, "__tablename__", "") == "calibration_artifact":
            return self.artifact_row
        return None

    def add(self, obj):
        pass

    def commit(self):
        self.committed = True

    def refresh(self, obj):
        pass


def test_daq_experiments_api_workflow_lifecycle(monkeypatch):
    from daq.api import experiments as api_experiments

    with tempfile.TemporaryDirectory() as tmpdir:
        Path(tmpdir, "manifest.json").write_text(json.dumps({"status": "running"}))
        Path(tmpdir, "hello.txt").write_text("hello-data")
        ctx = SimpleNamespace(
            workflow_run_id=42, experiment_id=1,
            experiment_fsm=SimpleNamespace(state=SimpleNamespace(value="running")),
            task_fsm=SimpleNamespace(state=SimpleNamespace(value="acquiring")),
            current_task_index=0, current_task_type="wait", error=None,
            data_path=tmpdir,
        )

        class FakeOrch:
            def __init__(self):
                self._arbiter = ResourceArbiter()
                self._ctx = ctx
                self.started = None

            def start_workflow(self, **kwargs):
                self.started = kwargs
                return self._ctx

            def get_context(self, workflow_run_id):
                return self._ctx if workflow_run_id == 42 else None

            def stop_workflow(self, workflow_run_id):
                return True

            def pause_workflow(self, workflow_run_id):
                return workflow_run_id == 42

            def resume_workflow(self, workflow_run_id):
                return workflow_run_id == 42

        fake = FakeOrch()
        monkeypatch.setattr(api_experiments, "get_orchestrator", lambda: fake)

        app = FastAPI()
        app.include_router(api_experiments.router, prefix="/daq")
        client = TestClient(app, raise_server_exceptions=False)

        resp = client.post("/daq/experiments/workflow-runs/start", json={
            "workflow_run_id": 42, "experiment_id": 1, "definition_version_id": 5,
            "definition": {"type": "Experiment", "name": "ApiExp"},
            "tasks": [{"type": "wait", "params": {"duration_seconds": 1}}],
            "workflow_id": 10,
        })
        assert resp.status_code == 201, resp.text
        assert fake.started["persist"] is True
        assert fake.started["workflow_id"] == 10

        status = client.get("/daq/experiments/workflow-runs/42/status")
        assert status.status_code == 200
        assert status.json()["current_task_type"] == "wait"

        assert client.post("/daq/experiments/workflow-runs/42/pause").status_code == 200
        assert client.post("/daq/experiments/workflow-runs/42/resume").status_code == 200
        assert client.post("/daq/experiments/workflow-runs/42/stop").status_code == 200
        assert client.get("/daq/experiments/workflow-runs/999/status").status_code == 404

        manifest = client.get("/daq/experiments/workflow-runs/42/manifest")
        assert manifest.json()["status"] == "running"
        files = client.get("/daq/experiments/workflow-runs/42/files").json()
        assert {f["name"] for f in files} >= {"manifest.json", "hello.txt"}
        download = client.get("/daq/experiments/workflow-runs/42/files/hello.txt")
        assert download.text == "hello-data"
        assert client.get("/daq/experiments/workflow-runs/42/files/%2e%2e%2fhello.txt").status_code == 400


def test_daq_api_calibration_reject_and_conflict(monkeypatch):
    from daq.api import experiments as api_experiments

    row = SimpleNamespace(
        id=9, workflow_run_id=1, task_run_id=1000, experiment_id=1, detector_id=1,
        kind="hv_iv_knee", status="proposed", metrics_json={},
        proposed_changes_json=[{"channel_id": 11, "new_working_value": 750.0}],
        source_data_path="x.root", created_at=NOW, reviewed_by_user_id=None, reviewed_at=None,
    )
    session = _ApiSession(row)
    monkeypatch.setattr(api_experiments, "SESSION_FACTORY", lambda: session)

    app = FastAPI()
    app.include_router(api_experiments.router, prefix="/daq")
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.post("/daq/experiments/calibrations/9/reject", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "rejected"
    assert row.status == "rejected"

    resp2 = client.post("/daq/experiments/calibrations/9/apply", json={})
    assert resp2.status_code == 409


# ── calibration break end-to-end ──────────────────────────────────


class _SlowDigitizer:
    def __init__(self):
        self.write_root = True
        self.enabled_channels = [0]

    async def open(self):
        pass

    async def close(self):
        pass

    async def configure(self, config):
        pass

    async def begin_point(self, *args):
        pass

    async def end_point(self):
        pass

    async def send_sw_trigger(self):
        pass

    async def read_event(self):
        await asyncio.sleep(0.02)
        return [np.ones(4, dtype=np.float32)]


class _FakeNotifier:
    def __init__(self):
        self.calls = []

    async def notify(self, experiment_id, category, subject, message):
        self.calls.append((experiment_id, category, subject))
        return True


@pytest.mark.asyncio
async def test_calibration_break_pauses_and_resumes_stable_run():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        ps.set_voltage(0, 1, 500.0)
        ps.power_on(0, 1)
        experiment = Experiment(name="BreakExp")
        experiment.add_detector(DetectorRef(name="TestDet", working_values={"chA": 500.0}))
        handles = {
            "ps_interfaces": {1: ps},
            "hv_channels": [(1, 0, 1)],
            "vme_modules": {},
            "digitizers": {42: _SlowDigitizer()},
        }
        notifier = _FakeNotifier()
        orchestrator = WorkflowOrchestrator(data_path=tmpdir, notifier=notifier)
        holder = orchestrator.start_workflow(
            experiment_id=1, workflow_run_id=100, definition_version_id=1,
            tasks=[{
                "type": "stable_run",
                "params": {
                    "trigger_mode": "software", "max_events": 25,
                    "preemptible": True, "ramp_timeout_seconds": 30.0,
                },
            }],
            experiment=experiment, hardware_handles=dict(handles),
        )
        for _ in range(500):
            if holder.task_fsm.state == TaskState.ACQUIRING:
                break
            await asyncio.sleep(0.01)
        assert holder.task_fsm.state == TaskState.ACQUIRING

        result = await asyncio.wait_for(
            orchestrator.preempt_and_run(
                100,
                experiment_id=1, workflow_run_id=101, definition_version_id=1,
                tasks=[{"type": "pedestal_calibration", "params": {"n_triggers": 3}}],
                experiment=experiment, hardware_handles=dict(handles),
                pause_timeout_seconds=15.0, reacquire_timeout_seconds=15.0,
            ),
            timeout=60,
        )
        assert result["preempted"] is True
        assert result["calibration_success"] is True, result
        assert result["resumed"] is True

        await asyncio.wait_for(holder.task_task, timeout=30)
        assert holder.error is None, holder.error
        scanner = holder.task_context.hardware_handles["scanner"]
        assert len(scanner.chunk_paths) >= 2

        subjects = [subject for _, _, subject in notifier.calls]
        assert "Calibration break started" in subjects
        assert "Calibration break finished" in subjects


@pytest.mark.asyncio
async def test_end_policy_applies_hv_action_on_stop(monkeypatch):
    calls = []

    async def fake_ramp(detector_names, action, **kwargs):
        calls.append((list(detector_names), action))
        return {"action": action, "detectors": {}, "errors": []}

    monkeypatch.setattr("daq.experiment.safety.ramp_detectors_to_safe_state", fake_ramp)

    async def run_policy(policy, run_id):
        experiment = Experiment(name="PolicyExp")
        experiment.add_detector(DetectorRef(name="TestDet"))
        with tempfile.TemporaryDirectory() as tmpdir:
            orchestrator = WorkflowOrchestrator(data_path=tmpdir, notifier=_FakeNotifier())
            ctx = orchestrator.start_workflow(
                experiment_id=1, workflow_run_id=run_id, definition_version_id=1,
                tasks=[{"type": "wait", "params": {"duration_seconds": 30}}],
                experiment=experiment,
                trip_policy=policy,
            )
            for _ in range(300):
                if ctx.task_fsm.state == TaskState.WAITING:
                    break
                await asyncio.sleep(0.01)
            assert ctx.task_fsm.state == TaskState.WAITING
            orchestrator.stop_workflow(run_id)
            await asyncio.wait_for(ctx.task_task, timeout=10)

    await run_policy({"on_stop": "standby"}, 201)
    await run_policy({"on_stop": "keep"}, 202)

    assert calls == [(["TestDet"], "standby")]


def test_task_types_endpoint_lists_registered_tasks():
    from ..api import experiments as api_experiments

    app = FastAPI()
    app.include_router(api_experiments.router, prefix="/daq")
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.get("/daq/experiments/task-types")

    assert resp.status_code == 200, resp.text
    types = {item["type"]: item["schema"] for item in resp.json()}
    assert "stable_run" in types
    assert "scan" in types
    assert "unified_scan" not in types
    assert "duration_s" in types["stable_run"]["properties"]
    assert "detector_names" in types["apply_detector_state"]["properties"]


@pytest.mark.asyncio
async def test_broadcaster_shared_per_experiment_and_workflow_log(tmp_path):
    import logging

    experiment = Experiment(name="LogExp")
    experiment.add_detector(DetectorRef(name="TestDet"))
    orchestrator = WorkflowOrchestrator(data_path=str(tmp_path), notifier=_FakeNotifier())
    shared = orchestrator.broadcaster_for(7)

    daq_logger = logging.getLogger("daq")
    old_level = daq_logger.level
    daq_logger.setLevel(logging.INFO)
    try:
        ctx = orchestrator.start_workflow(
            experiment_id=7, workflow_run_id=301, definition_version_id=1,
            tasks=[{"type": "wait", "params": {"duration_seconds": 0.01}}],
            experiment=experiment,
        )

        assert ctx.broadcaster is shared
        await asyncio.wait_for(ctx.task_task, timeout=10)
    finally:
        daq_logger.setLevel(old_level)
    assert orchestrator.broadcaster_for(7) is shared
    assert orchestrator.broadcaster_for(8) is not shared
    log = (Path(ctx.data_path) / "daq.log").read_text()
    assert "Waiting for" in log


def test_workflow_files_for_finished_run(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from ..api import experiments as api_experiments
    from ..core.db import WorkflowRun

    run_dir = tmp_path / "wfr_55"
    run_dir.mkdir()
    (run_dir / "run_000001.root").write_bytes(b"root")
    (run_dir / "manifest.json").write_text("{}")

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, model, ident):
            if model is WorkflowRun and ident == 55:
                return SimpleNamespace(data_path=str(run_dir))
            return None

    monkeypatch.setattr("daq.core.db.get_session", lambda: _Session())

    class _Orch:
        def get_context(self, workflow_run_id):
            return None

    monkeypatch.setattr(api_experiments, "get_orchestrator", lambda: _Orch())

    app = FastAPI()
    app.include_router(api_experiments.router, prefix="/daq")
    client = TestClient(app, raise_server_exceptions=False)

    resp = client.get("/daq/experiments/workflow-runs/55/files")
    assert resp.status_code == 200, resp.text
    assert {f["name"] for f in resp.json()} == {"run_000001.root", "manifest.json"}
    file = client.get("/daq/experiments/workflow-runs/55/files/run_000001.root")
    assert file.status_code == 200 and file.content == b"root"
    assert client.get("/daq/experiments/workflow-runs/999/files").status_code == 404

    import io
    import zipfile

    def _fake_cache_root():
        path = tmp_path / "cache"
        path.mkdir(exist_ok=True)
        return str(path)

    monkeypatch.setattr("daq.api.files._cache_root", _fake_cache_root)
    archive = client.get("/daq/experiments/workflow-runs/55/download")
    assert archive.status_code == 200, archive.text
    with zipfile.ZipFile(io.BytesIO(archive.content)) as zf:
        assert set(zf.namelist()) == {"run_000001.root", "manifest.json"}
    # Cached: a second download of the unchanged directory is served again.
    assert client.get("/daq/experiments/workflow-runs/55/download").status_code == 200


@pytest.mark.asyncio
async def test_workflow_broadcasts_state_heartbeat(tmp_path):
    class _Client:
        def __init__(self):
            self.messages = []

        async def send_text(self, message):
            self.messages.append(message)

    experiment = Experiment(name="HbExp")
    experiment.add_detector(DetectorRef(name="TestDet"))
    orchestrator = WorkflowOrchestrator(data_path=str(tmp_path), notifier=_FakeNotifier())
    client = _Client()
    orchestrator.broadcaster_for(7).add_client(client)

    ctx = orchestrator.start_workflow(
        experiment_id=7, workflow_run_id=302, definition_version_id=1,
        tasks=[{"type": "wait", "params": {"duration_seconds": 0.05}}],
        experiment=experiment,
    )
    await asyncio.wait_for(ctx.task_task, timeout=10)

    payloads = [json.loads(message) for message in client.messages]
    assert payloads and all(p["type"] == "experiment_state" for p in payloads)
    final = payloads[-1]["workflows"][0]
    assert final["workflow_run_id"] == 302
    assert final["state"] in ("completed", "stopped")


@pytest.mark.asyncio
async def test_stop_grace_cancels_workflow_that_ignores_stop(monkeypatch):
    async def fake_ramp(detector_names, action, **kwargs):
        return {"action": action, "detectors": {}, "errors": []}

    monkeypatch.setattr("daq.experiment.safety.ramp_detectors_to_safe_state", fake_ramp)

    experiment = Experiment(name="GraceExp")
    experiment.add_detector(DetectorRef(name="TestDet"))
    with tempfile.TemporaryDirectory() as tmpdir:
        orchestrator = WorkflowOrchestrator(data_path=tmpdir, notifier=_FakeNotifier())
        orchestrator.stop_grace_seconds = 0.2
        ctx = orchestrator.start_workflow(
            experiment_id=1, workflow_run_id=401, definition_version_id=1,
            tasks=[{
                "type": "wait",
                "params": {"duration_seconds": 30, "interruptible": False},
            }],
            experiment=experiment,
            trip_policy={"on_stop": "keep"},
        )
        for _ in range(300):
            if ctx.task_fsm.state == TaskState.WAITING:
                break
            await asyncio.sleep(0.01)
        assert ctx.task_fsm.state == TaskState.WAITING

        assert orchestrator.stop_workflow(401) is True
        await asyncio.wait_for(ctx.task_task, timeout=5)

        # Workflow unwound and released its locks for the next run.
        assert orchestrator.get_context(401) is None
        success, _ = orchestrator._arbiter.acquire(
            {("scan", "all")}, workflow_run_id=999, task_run_id=999
        )
        assert success is True
        orchestrator._arbiter.release_all(999)
