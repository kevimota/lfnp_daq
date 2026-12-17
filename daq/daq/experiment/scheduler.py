"""Workflow scheduler: interval/cron schedules, missed-run policy (M7).

Runs in the DAQ process (design §7.1). On each tick it loads enabled
``experiment_schedule`` rows that are due, allocates a ``workflow_run`` row,
and starts the workflow via the orchestrator. Resource conflicts follow the
schedule's missed policy: ``skip`` advances to the next occurrence;
``run_once_when_free`` stays due until hardware frees up. If the conflict
holder is a preemptible ``stable_run``, a calibration break is performed
instead (see ``WorkflowOrchestrator.preempt_and_run``).
"""

from __future__ import annotations

import asyncio
import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Optional

_LOG = logging.getLogger("daq.experiment.scheduler")


# ── trigger parsing ───────────────────────────────────────────────


def _parse_cron_field(field: str, lo: int, hi: int) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Invalid cron field: {field!r}")
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = int(step_text)
            if step <= 0:
                raise ValueError(f"Invalid cron step: {field!r}")
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = int(start_text), int(end_text)
        else:
            start = end = int(part)
        if start < lo or end > hi or start > end:
            raise ValueError(f"Cron value out of range: {field!r} ({lo}-{hi})")
        values.update(range(start, end + 1, step))
    return values


def next_cron_run(expr: str, after: datetime) -> datetime:
    """Next datetime matching a 5-field cron expression strictly after ``after``."""
    fields = str(expr).split()
    if len(fields) != 5:
        raise ValueError("cron trigger_expr must have 5 fields")
    minutes = sorted(_parse_cron_field(fields[0], 0, 59))
    hours = sorted(_parse_cron_field(fields[1], 0, 23))
    doms = _parse_cron_field(fields[2], 1, 31)
    months = _parse_cron_field(fields[3], 1, 12)
    dows = {d % 7 for d in _parse_cron_field(fields[4], 0, 7)}
    dom_restricted = fields[2] != "*"
    dow_restricted = fields[4] != "*"

    day = after.date()
    for _ in range(400):
        if day.month in months:
            dom_match = day.day in doms
            cron_dow = (day.weekday() + 1) % 7  # Mon=1..Sun=0
            dow_match = cron_dow in dows
            if dom_restricted and dow_restricted:
                day_match = dom_match or dow_match
            else:
                day_match = dom_match and dow_match
            if day_match:
                for hour in hours:
                    for minute in minutes:
                        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=after.tzinfo or UTC)
                        if candidate > after:
                            return candidate
        day += timedelta(days=1)
    raise ValueError(f"No cron occurrence within 400 days for {expr!r}")


def next_run_at(trigger_type: str, trigger_expr: str, after: datetime) -> datetime:
    if after.tzinfo is None:
        after = after.replace(tzinfo=UTC)
    if trigger_type == "interval":
        seconds = float(trigger_expr)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("interval trigger_expr must be positive seconds")
        return after + timedelta(seconds=seconds)
    if trigger_type == "cron":
        return next_cron_run(str(trigger_expr), after)
    raise ValueError(f"Unknown trigger_type: {trigger_type}")


# ── restart reconciliation (§8.3) ─────────────────────────────────


def reconcile_interrupted_runs(session_factory=None, now_fn: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict:
    """Mark workflow/task runs left ``running`` by a DAQ restart as interrupted.

    Never touches hardware.
    """
    from sqlmodel import select

    from ..core.db import TaskRun, WorkflowRun, get_session

    factory = session_factory or get_session
    counts = {"workflow_runs": 0, "task_runs": 0}
    now = now_fn()
    try:
        with factory() as session:
            runs = session.exec(
                select(WorkflowRun).where(WorkflowRun.status.in_(["running", "pending", "stopping", "suspended", "paused"]))
            ).all()
            for run in runs:
                run.status = "interrupted"
                run.error = run.error or "DAQ service restarted"
                run.stopped_at = now
                session.add(run)
                counts["workflow_runs"] += 1
            tasks = session.exec(select(TaskRun).where(TaskRun.status == "running")).all()
            for task in tasks:
                task.status = "interrupted"
                task.error = task.error or "DAQ service restarted"
                task.stopped_at = now
                session.add(task)
                counts["task_runs"] += 1
            session.commit()
    except Exception as exc:
        _LOG.warning("Restart reconciliation failed: %s", exc)
    return counts


# ── scheduler ─────────────────────────────────────────────────────


class WorkflowScheduler:
    """Polls due schedules and starts workflows (with calibration breaks)."""

    def __init__(
        self,
        orchestrator: Any,
        *,
        session_factory: Any = None,
        poll_interval_seconds: float = 30.0,
        now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
        reconcile_on_start: bool = True,
    ):
        self.orchestrator = orchestrator
        self._session_factory = session_factory
        self.poll_interval_seconds = float(poll_interval_seconds)
        self._now = now_fn
        self.reconcile_on_start = reconcile_on_start
        self._background: set[asyncio.Task] = set()
        self._stop_requested = False

    def _factory(self):
        if self._session_factory is not None:
            return self._session_factory
        from ..core.db import get_session

        return get_session

    def stop(self) -> None:
        self._stop_requested = True

    async def run_forever(self) -> None:
        if self.reconcile_on_start:
            counts = reconcile_interrupted_runs(session_factory=self._session_factory, now_fn=self._now)
            if counts["workflow_runs"] or counts["task_runs"]:
                _LOG.info("Reconciled interrupted runs on startup: %s", counts)
        while not self._stop_requested:
            try:
                await self.tick()
            except Exception as exc:
                _LOG.exception("Scheduler tick failed: %s", exc)
            await asyncio.sleep(self.poll_interval_seconds)

    async def tick(self, now: Optional[datetime] = None) -> int:
        """Start all due schedules once. Returns number of workflows started."""
        now = now or self._now()
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        from sqlmodel import select

        from ..core.db import Experiment, ExperimentDefinitionVersion, ExperimentSchedule, WorkflowDefinition, WorkflowRun

        started = 0
        with self._factory()() as session:
            schedules = session.exec(select(ExperimentSchedule).where(ExperimentSchedule.enabled == True)).all()  # noqa: E712
            for sched in schedules:
                try:
                    if sched.next_run_at is None:
                        sched.next_run_at = next_run_at(sched.trigger_type, sched.trigger_expr, now)
                        session.add(sched)
                        session.commit()
                        continue
                    due_at = sched.next_run_at
                    if due_at.tzinfo is None:
                        due_at = due_at.replace(tzinfo=UTC)
                    if due_at > now:
                        continue
                    workflow = session.get(WorkflowDefinition, sched.workflow_id)
                    if workflow is None:
                        continue
                    experiment_row = session.get(Experiment, workflow.experiment_id)
                    version = (
                        session.get(ExperimentDefinitionVersion, experiment_row.active_definition_version_id)
                        if experiment_row and experiment_row.active_definition_version_id
                        else None
                    )
                    if version is None:
                        _LOG.warning("Schedule %s: no active definition version; skipping", sched.id)
                        sched.next_run_at = next_run_at(sched.trigger_type, sched.trigger_expr, now)
                        session.add(sched)
                        session.commit()
                        continue

                    tasks = list(workflow.tasks_json or [])
                    holder = self._preemptible_holder(tasks)
                    if holder is not None:
                        run_row = WorkflowRun(
                            experiment_id=workflow.experiment_id, workflow_id=workflow.id,
                            definition_version_id=version.id, status="pending",
                            trigger_source="schedule", started_at=now,
                        )
                        session.add(run_row)
                        session.commit()
                        session.refresh(run_row)
                        run_id = int(run_row.id)
                        self._consume(session, sched, now)
                        task = asyncio.create_task(
                            self.orchestrator.preempt_and_run(
                                holder.workflow_run_id,
                                experiment_id=workflow.experiment_id,
                                workflow_run_id=run_id,
                                definition_version_id=version.id,
                                tasks=tasks,
                                experiment=_jsonable_dict(version.canonical_json),
                                workflow_id=workflow.id,
                                persist=True,
                                trigger_source="schedule",
                                trip_policy=workflow.trip_policy_json or {},
                            )
                        )
                        self._background.add(task)
                        task.add_done_callback(self._background.discard)
                        started += 1
                        _LOG.info("Schedule %s: calibration break started (workflow %s)", sched.id, run_id)
                        continue

                    conflicts = self._resource_conflicts(tasks)
                    if conflicts:
                        if sched.missed_policy == "run_once_when_free":
                            _LOG.info("Schedule %s due but resources busy (%s); will retry", sched.id, conflicts)
                        else:
                            sched.next_run_at = next_run_at(sched.trigger_type, sched.trigger_expr, now)
                            session.add(sched)
                            session.commit()
                            _LOG.info("Schedule %s skipped (resources busy: %s)", sched.id, conflicts)
                        continue

                    run_row = WorkflowRun(
                        experiment_id=workflow.experiment_id, workflow_id=workflow.id,
                        definition_version_id=version.id, status="pending",
                        trigger_source="schedule", started_at=now,
                    )
                    session.add(run_row)
                    session.commit()
                    session.refresh(run_row)
                    run_id = int(run_row.id)
                    self._consume(session, sched, now)
                    try:
                        self.orchestrator.start_workflow(
                            experiment_id=workflow.experiment_id,
                            workflow_run_id=run_id,
                            definition_version_id=version.id,
                            tasks=tasks,
                            experiment=_jsonable_dict(version.canonical_json),
                            workflow_id=workflow.id,
                            persist=True,
                            trigger_source="schedule",
                            trip_policy=workflow.trip_policy_json or {},
                        )
                        started += 1
                    except ValueError as exc:
                        _LOG.warning("Schedule %s start failed: %s", sched.id, exc)
                        if sched.missed_policy != "run_once_when_free":
                            sched.next_run_at = next_run_at(sched.trigger_type, sched.trigger_expr, now)
                            session.add(sched)
                            session.commit()
                except Exception as exc:
                    _LOG.exception("Schedule %s handling failed: %s", getattr(sched, "id", "?"), exc)
        return started

    def _consume(self, session, sched, now) -> None:
        sched.last_run_at = now
        sched.next_run_at = next_run_at(sched.trigger_type, sched.trigger_expr, now)
        session.add(sched)
        session.commit()

    def _task_keys(self, tasks: list[dict]) -> set[tuple]:
        from .tasks import get_task_registry

        registry = get_task_registry()
        keys: set[tuple] = set()
        for spec in tasks:
            try:
                cls = registry.get(spec.get("type", ""))
                keys.update(cls(task_run_id=0, params=spec.get("params") or {}).resource_keys())
            except Exception as exc:
                _LOG.debug("Could not resolve resource keys for %s: %s", spec.get("type"), exc)
        return keys

    def _resource_conflicts(self, tasks: list[dict]) -> set[tuple]:
        keys = self._task_keys(tasks)
        if not keys:
            return set()
        locked = {lock.resource_key for lock in self.orchestrator._arbiter.list_locks()}
        return keys & locked

    def _preemptible_holder(self, tasks: list[dict]):
        conflicts = self._resource_conflicts(tasks)
        if not conflicts:
            return None
        for ctx in self.orchestrator.contexts():
            if ctx.current_task_type != "stable_run":
                continue
            params = getattr(ctx.current_task, "params", {}) or {}
            if not params.get("preemptible"):
                continue
            if set(getattr(ctx, "current_resource_keys", set())) & conflicts:
                return ctx
        return None


def _jsonable_dict(value: Any) -> Any:
    return value


_scheduler: Optional[WorkflowScheduler] = None


def get_scheduler(orchestrator: Any = None) -> WorkflowScheduler:
    global _scheduler
    if _scheduler is None:
        if orchestrator is None:
            from .orchestrator import get_orchestrator

            orchestrator = get_orchestrator()
        _scheduler = WorkflowScheduler(orchestrator)
    return _scheduler
