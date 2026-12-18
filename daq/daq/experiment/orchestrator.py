"""Workflow orchestrator for executing experiment sequences.

Manages the lifecycle of workflow runs: starting workflows, executing tasks
in sequence, handling pauses/stops, and coordinating with the resource arbiter.
"""

import asyncio
import contextvars
import inspect
import logging
import os
from datetime import datetime, UTC
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional, Any

from . import db_log
from .fsm import ExperimentFSM, ExperimentState, TaskFSM, TaskState
from .arbiter import ResourceArbiter, get_arbiter
from .notifications import CRITICAL, INFO, WARNING, NotificationService
from .tasks import Task, TaskContext, get_task_registry

_LOG = logging.getLogger("daq.experiment.orchestrator")

#: HV action applied when a workflow ends in a non-success state.  ``keep``
#: leaves HV untouched; ``standby`` ramps to standby values; ``off`` ramps to
#: 0 V and powers the channels off.
DEFAULT_TRIP_POLICY = {"on_stop": "standby", "on_trip": "standby", "on_fail": "keep"}
POLICY_ACTIONS = ("standby", "off", "keep")


def normalize_trip_policy(policy: Optional[dict] = None) -> dict[str, str]:
    """Fill defaults and drop unknown keys/actions from a stored policy."""
    normalized = dict(DEFAULT_TRIP_POLICY)
    for key in DEFAULT_TRIP_POLICY:
        action = (policy or {}).get(key)
        if action in POLICY_ACTIONS:
            normalized[key] = action
    return normalized


_current_workflow_run: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "current_workflow_run", default=None
)


class _WorkflowLogFilter(logging.Filter):
    """Only pass records logged while this workflow is the current one."""

    def __init__(self, workflow_run_id: int):
        super().__init__()
        self.workflow_run_id = workflow_run_id

    def filter(self, record: logging.LogRecord) -> bool:
        return _current_workflow_run.get() == self.workflow_run_id


def _attach_workflow_log(ctx: "WorkflowContext") -> logging.Handler:
    """Append this workflow's DAQ log records to ``<data_path>/daq.log``."""
    handler = RotatingFileHandler(
        Path(ctx.data_path) / "daq.log", maxBytes=10 * 1024 * 1024, backupCount=2
    )
    handler.setLevel(logging.INFO)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    handler.addFilter(_WorkflowLogFilter(ctx.workflow_run_id))
    logging.getLogger("daq").addHandler(handler)
    return handler


def _detach_workflow_log(handler: logging.Handler) -> None:
    logging.getLogger("daq").removeHandler(handler)
    handler.close()


class WorkflowContext:
    """Runtime context for an active workflow run."""

    def __init__(
        self,
        experiment_id: int,
        workflow_run_id: int,
        definition_version_id: int,
        tasks: list[dict],  # List of task specs: {type: str, params: dict}
        data_path: str,
        experiment: Any = None,
        hardware_handles: Optional[dict[str, Any]] = None,
        workflow_id: Optional[int] = None,
        persist: bool = False,
        trigger_source: str = "manual",
        notifier: Any = None,
        trip_policy: Optional[dict] = None,
    ):
        self.experiment_id = experiment_id
        self.workflow_run_id = workflow_run_id
        self.definition_version_id = definition_version_id
        self.workflow_id = workflow_id
        self.persist = persist
        self.trigger_source = trigger_source
        self.notifier = notifier if notifier is not None else NotificationService()
        self.trip_policy = normalize_trip_policy(trip_policy)
        self.tasks = tasks
        self.data_path = data_path
        self.experiment = experiment
        self.hardware_handles = dict(hardware_handles or {})
        self.hardware_handles.setdefault("notifier", self.notifier)
        self.hardware_handles.setdefault("persist_db", persist)
        self.hardware_handles.setdefault("experiment_id", experiment_id)
        self.hardware_handles.setdefault("workflow_id", workflow_id)

        self.experiment_fsm = ExperimentFSM()
        self.task_fsm = TaskFSM()
        self.task_context: Optional[TaskContext] = None

        self.current_task_index = 0
        self.current_task: Optional[Task] = None
        self.current_task_type: str = ""
        self.current_task_run_id: Optional[int] = None
        self.current_resource_keys: set = set()
        self.task_task: Optional[asyncio.Task] = None

        self.started_at: Optional[datetime] = None
        self.stopped_at: Optional[datetime] = None
        self.error: Optional[str] = None

        # Lazy import to avoid triggering core/__init__.py which requires sqlmodel
        from ..core.websocket import DataBroadcaster
        self.broadcaster = DataBroadcaster()
        self._stop_requested = False
        self._loop: Optional[asyncio.AbstractEventLoop] = None


class WorkflowOrchestrator:
    """Orchestrates workflow execution with resource arbitration."""

    def __init__(self, data_path: str = "/data/daq/experiments", notifier: Any = None):
        self.data_path = data_path
        self._workflows: dict[int, WorkflowContext] = {}  # workflow_run_id -> context
        self._broadcasters: dict[int, Any] = {}  # experiment_id -> shared broadcaster
        self._arbiter = get_arbiter()
        self._notifier = notifier
        # After a stop request, cancel a workflow that still has not finished
        # so its resource locks are released instead of blocking new runs.
        self.stop_grace_seconds = 15.0

    def broadcaster_for(self, experiment_id: int):
        """Return the experiment-wide broadcaster shared by all its workflows."""
        if experiment_id not in self._broadcasters:
            # Lazy import to avoid triggering core/__init__.py which requires sqlmodel
            from ..core.websocket import DataBroadcaster

            self._broadcasters[experiment_id] = DataBroadcaster()
        return self._broadcasters[experiment_id]

    def start_workflow(
        self,
        experiment_id: int,
        workflow_run_id: int,
        definition_version_id: int,
        tasks: list[dict],
        experiment: Any = None,
        hardware_handles: Optional[dict[str, Any]] = None,
        workflow_id: Optional[int] = None,
        persist: bool = False,
        trigger_source: str = "manual",
        notifier: Any = None,
        trip_policy: Optional[dict] = None,
    ) -> WorkflowContext:
        """Start a new workflow run."""
        if workflow_run_id in self._workflows:
            raise ValueError(f"Workflow run {workflow_run_id} already active")

        if isinstance(experiment, dict):
            from .dsl import Experiment

            experiment = Experiment.from_dict(experiment)

        # Create workflow data directory
        workflow_dir = os.path.join(
            self.data_path,
            f"exp_{experiment_id}",
            "runs",
            f"wfr_{workflow_run_id}"
        )
        os.makedirs(workflow_dir, exist_ok=True)

        ctx = WorkflowContext(
            experiment_id=experiment_id,
            workflow_run_id=workflow_run_id,
            definition_version_id=definition_version_id,
            tasks=tasks,
            data_path=workflow_dir,
            experiment=experiment,
            hardware_handles=hardware_handles,
            workflow_id=workflow_id,
            persist=persist,
            trigger_source=trigger_source,
            notifier=notifier if notifier is not None else self._notifier,
            trip_policy=trip_policy,
        )
        # One broadcaster per experiment: live WebSocket clients survive runs.
        ctx.broadcaster = self.broadcaster_for(experiment_id)
        if persist:
            db_log.workflow_run_started(
                workflow_run_id,
                experiment_id=experiment_id,
                workflow_id=workflow_id,
                definition_version_id=definition_version_id,
                data_path=workflow_dir,
                trigger_source=trigger_source,
            )

        # Start the experiment FSM
        if not ctx.experiment_fsm.start(workflow_run_id):
            raise RuntimeError("Failed to start experiment FSM")

        ctx.started_at = datetime.now(UTC)
        self._workflows[workflow_run_id] = ctx
        try:
            ctx._loop = asyncio.get_running_loop()
        except RuntimeError:
            ctx._loop = None

        # Launch the workflow execution loop
        ctx.task_task = asyncio.create_task(self._run_workflow(ctx))

        _LOG.info("Started workflow run %d with %d tasks", workflow_run_id, len(tasks))
        return ctx

    def stop_workflow(self, workflow_run_id: int) -> bool:
        """Request graceful stop of a workflow."""
        ctx = self._workflows.get(workflow_run_id)
        if not ctx:
            return False

        ctx._stop_requested = True

        # Request stop on current task
        if ctx.current_task and ctx.task_context:
            scanner = ctx.task_context.hardware_handles.get("scanner")
            if scanner:
                scanner.stop()
        ctx.task_fsm.stop()

        # Request FSM stop
        if ctx.experiment_fsm.state == ExperimentState.RUNNING:
            ctx.experiment_fsm.stop()

        _LOG.info("Stop requested for workflow run %d", workflow_run_id)
        self._schedule_grace_cancel(ctx)
        return True

    def _schedule_grace_cancel(self, ctx: WorkflowContext) -> None:
        """Cancel the workflow task if it ignores the stop past the grace period.

        stop_workflow may run in a worker thread (sync FastAPI route), so the
        coroutine is scheduled thread-safely on the workflow's own loop.
        """
        if ctx.task_task is None or ctx.task_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = ctx._loop
        if loop is None or loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(
            self._cancel_after_grace(ctx.workflow_run_id), loop
        )

    async def _cancel_after_grace(self, workflow_run_id: int) -> None:
        await asyncio.sleep(self.stop_grace_seconds)
        ctx = self._workflows.get(workflow_run_id)
        if ctx is None or ctx.task_task is None or ctx.task_task.done():
            return
        _LOG.warning(
            "Workflow %d ignored stop for %.0fs; cancelling",
            workflow_run_id,
            self.stop_grace_seconds,
        )
        ctx.task_task.cancel()

    def pause_workflow(self, workflow_run_id: int) -> bool:
        """Pause the current task."""
        ctx = self._workflows.get(workflow_run_id)
        if not ctx or not ctx.task_fsm:
            return False

        if ctx.task_fsm.state == TaskState.ACQUIRING:
            scanner = (
                ctx.task_context.hardware_handles.get("scanner")
                if ctx.task_context
                else None
            )
            if scanner is not None and hasattr(scanner, "pause"):
                scanner.pause()
            return ctx.task_fsm.pause()
        return False

    def resume_workflow(self, workflow_run_id: int) -> bool:
        """Resume the current task."""
        ctx = self._workflows.get(workflow_run_id)
        if not ctx or not ctx.task_fsm:
            return False

        if ctx.task_fsm.state in (TaskState.PAUSED_HOLD, TaskState.PAUSED_DISCARD):
            resumed = ctx.task_fsm.resume()
            scanner = (
                ctx.task_context.hardware_handles.get("scanner")
                if ctx.task_context
                else None
            )
            if resumed and scanner is not None and hasattr(scanner, "resume"):
                scanner.resume()
            return resumed
        return False

    def get_context(self, workflow_run_id: int) -> Optional[WorkflowContext]:
        """Get workflow context by run ID."""
        return self._workflows.get(workflow_run_id)

    def _state_payload(self, ctx: WorkflowContext) -> dict:
        return {
            "type": "experiment_state",
            "experiment_id": ctx.experiment_id,
            "workflows": [
                {
                    "workflow_run_id": ctx.workflow_run_id,
                    "state": ctx.experiment_fsm.state.value,
                    "task_state": ctx.task_fsm.state.value,
                    "current_task_type": ctx.current_task_type,
                }
            ],
        }

    async def _broadcast_state(self, ctx: WorkflowContext) -> None:
        """Send the current state; doubles as a WebSocket heartbeat.

        A hung client must never stall the workflow, hence the timeout.
        """
        try:
            await asyncio.wait_for(
                ctx.broadcaster.broadcast(self._state_payload(ctx)), timeout=2.0
            )
        except Exception:
            pass

    async def _broadcast_state_loop(self, ctx: WorkflowContext) -> None:
        try:
            while True:
                await self._broadcast_state(ctx)
                await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            pass

    def list_active(self) -> list[int]:
        """List active workflow run IDs."""
        return list(self._workflows.keys())

    def contexts(self) -> list[WorkflowContext]:
        """Snapshot of active workflow contexts."""
        return list(self._workflows.values())

    async def _notify(self, ctx: WorkflowContext, category: str, subject: str, message: str) -> None:
        notifier = getattr(ctx, "notifier", None)
        if notifier is None:
            return
        try:
            result = notifier.notify(ctx.experiment_id, category, subject, message)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            _LOG.warning("Notification failed for workflow %s: %s", ctx.workflow_run_id, exc)

    async def preempt_and_run(
        self,
        holder_workflow_run_id: int,
        *,
        experiment_id: int,
        workflow_run_id: int,
        definition_version_id: int,
        tasks: list[dict],
        experiment: Any = None,
        hardware_handles: Optional[dict[str, Any]] = None,
        workflow_id: Optional[int] = None,
        persist: bool = False,
        trigger_source: str = "schedule",
        pause_timeout_seconds: float = 60.0,
        reacquire_timeout_seconds: float = 60.0,
        trip_policy: Optional[dict] = None,
    ) -> dict:
        """Calibration break: pause a stable_run, run calibration, resume it.

        The holder must be an active workflow whose current task is a
        ``stable_run``. Its arbiter locks are released while paused and
        re-acquired before resume. If resume cannot be completed the holder
        is failed to NEEDS_OPERATOR with a CRITICAL notification — it is
        never left paused silently.
        """
        holder = self._workflows.get(holder_workflow_run_id)
        if holder is None:
            raise ValueError(f"Holder workflow {holder_workflow_run_id} is not active")
        if holder.current_task_type != "stable_run":
            raise ValueError(f"Holder workflow {holder_workflow_run_id} is not running stable_run")
        keys = set(holder.current_resource_keys)
        holder_task_id = holder.current_task_run_id
        scanner = (
            holder.task_context.hardware_handles.get("scanner")
            if holder.task_context
            else None
        )

        _LOG.info("Calibration break: pausing stable_run workflow %s for workflow %s", holder_workflow_run_id, workflow_run_id)
        await self._notify(holder, WARNING, "Calibration break started", f"Stable run {holder_workflow_run_id} paused for scheduled calibration (workflow {workflow_run_id}).")
        if not self.pause_workflow(holder_workflow_run_id):
            raise RuntimeError(f"Could not pause stable_run workflow {holder_workflow_run_id}")

        deadline = asyncio.get_event_loop().time() + pause_timeout_seconds
        while asyncio.get_event_loop().time() < deadline:
            writer = getattr(scanner, "writer", None) if scanner is not None else None
            if holder.task_fsm.state == TaskState.PAUSED_HOLD and writer is None:
                break
            await asyncio.sleep(0.05)
        else:
            raise TimeoutError(f"stable_run {holder_workflow_run_id} did not pause in time")

        if keys and holder_task_id is not None:
            self._arbiter.release(keys, holder_workflow_run_id, holder_task_id)

        calibration_success = False
        try:
            calib_ctx = self.start_workflow(
                experiment_id=experiment_id,
                workflow_run_id=workflow_run_id,
                definition_version_id=definition_version_id,
                tasks=tasks,
                experiment=experiment,
                hardware_handles=hardware_handles,
                workflow_id=workflow_id,
                persist=persist,
                trigger_source=trigger_source,
                trip_policy=trip_policy,
            )
            if calib_ctx.task_task is not None:
                await calib_ctx.task_task
            calibration_success = calib_ctx.error is None
        except Exception as exc:
            _LOG.error("Calibration break workflow %s failed to run: %s", workflow_run_id, exc, exc_info=True)
            calibration_success = False

        resumed = False
        if keys and holder_task_id is not None:
            deadline = asyncio.get_event_loop().time() + reacquire_timeout_seconds
            while asyncio.get_event_loop().time() < deadline:
                success, _conflicts = self._arbiter.acquire(keys, holder_workflow_run_id, holder_task_id)
                if success:
                    break
                await asyncio.sleep(0.1)
            else:
                success = False
            if success:
                resumed = self.resume_workflow(holder_workflow_run_id)
        else:
            resumed = self.resume_workflow(holder_workflow_run_id)

        if not resumed:
            holder.error = f"Calibration break: failed to resume after workflow {workflow_run_id}"
            holder.experiment_fsm.fail(holder.error)
            holder.experiment_fsm.needs_operator()
            if holder.persist:
                db_log.workflow_run_finished(holder_workflow_run_id, "needs_operator", error=holder.error)
            await self._notify(holder, CRITICAL, "Stable run needs operator", holder.error)
        else:
            await self._notify(holder, INFO, "Calibration break finished", f"Stable run {holder_workflow_run_id} resumed after calibration workflow {workflow_run_id}.")
        return {
            "preempted": True,
            "holder_workflow_run_id": holder_workflow_run_id,
            "calibration_workflow_run_id": workflow_run_id,
            "calibration_success": calibration_success,
            "resumed": resumed,
        }

    async def _run_workflow(self, ctx: WorkflowContext) -> None:
        """Execute workflow tasks in sequence."""
        token = _current_workflow_run.set(ctx.workflow_run_id)
        log_handler = _attach_workflow_log(ctx)
        state_task = asyncio.create_task(self._broadcast_state_loop(ctx))
        try:
            task_registry = get_task_registry()

            while ctx.current_task_index < len(ctx.tasks) and not ctx._stop_requested:
                task_spec = ctx.tasks[ctx.current_task_index]
                task_type = task_spec["type"]
                task_params = task_spec.get("params", {})

                # Create task instance
                task_cls = task_registry.get(task_type)
                task_id = ctx.workflow_run_id * 1000 + ctx.current_task_index  # Simple ID scheme
                task = task_cls(task_run_id=task_id, params=task_params)

                ctx.current_task = task
                ctx.current_task_type = task_type
                ctx.current_task_run_id = task_id
                ctx.task_fsm.reset()
                if ctx.persist:
                    db_log.task_run_started(
                        task_id, ctx.workflow_run_id,
                        task_index=ctx.current_task_index, task_type=task_type,
                        params_json=task_params if isinstance(task_params, dict) else {},
                    )

                _LOG.info(
                    "Workflow %d: starting task %d/%d (%s)",
                    ctx.workflow_run_id,
                    ctx.current_task_index + 1,
                    len(ctx.tasks),
                    task_type,
                )

                # Create task context
                handles = dict(ctx.hardware_handles)
                if ctx.experiment is not None:
                    handles["experiment"] = ctx.experiment
                task_ctx = TaskContext(
                    task_fsm=ctx.task_fsm,
                    resource_arbiter=self._arbiter,
                    workflow_run_id=ctx.workflow_run_id,
                    task_run_id=task_id,
                    task_index=ctx.current_task_index,
                    data_path=ctx.data_path,
                    broadcaster=ctx.broadcaster,
                    hardware_handles=handles,
                )
                ctx.task_context = task_ctx

                # Acquire resources
                resource_keys = task.resource_keys()
                ctx.current_resource_keys = set(resource_keys)
                success, conflicts = self._arbiter.acquire(
                    resource_keys,
                    workflow_run_id=ctx.workflow_run_id,
                    task_run_id=task_id,
                )

                if not success:
                    error = f"Resource conflict: {conflicts}"
                    _LOG.error("Workflow %d task %d: %s", ctx.workflow_run_id, ctx.current_task_index, error)
                    ctx.experiment_fsm.fail(error)
                    ctx.error = error
                    if ctx.persist:
                        db_log.task_run_finished(task_id, "failed", error=error)
                    break

                try:
                    # Execute task
                    result = await task.execute(task_ctx)

                    # Release resources
                    self._arbiter.release(resource_keys, ctx.workflow_run_id, task_id)

                    if not result.get("success"):
                        error = result.get("error", "Task failed")
                        if result.get("stopped"):
                            _LOG.info("Workflow %d task %d stopped by user", ctx.workflow_run_id, ctx.current_task_index)
                            ctx.experiment_fsm.stopped()
                            task_status = "stopped"
                        elif ctx.task_fsm.state == TaskState.TRIPPED:
                            _LOG.error("Workflow %d task %d tripped: %s", ctx.workflow_run_id, ctx.current_task_index, error)
                            ctx.experiment_fsm.trip(error)
                            task_status = "tripped"
                            await self._notify(ctx, CRITICAL, "HV trip during experiment run", f"Workflow {ctx.workflow_run_id} task {task_type} tripped: {error}")
                        else:
                            _LOG.error("Workflow %d task %d failed: %s", ctx.workflow_run_id, ctx.current_task_index, error)
                            ctx.experiment_fsm.fail(error)
                            task_status = "failed"
                            await self._notify(ctx, WARNING, "Experiment task failed", f"Workflow {ctx.workflow_run_id} task {task_type} failed: {error}")
                        ctx.error = error
                        if ctx.persist:
                            db_log.task_run_finished(task_id, task_status, data_path=result.get("data_path"), error=error)
                        break
                    if ctx.persist:
                        db_log.task_run_finished(task_id, "finished", data_path=result.get("data_path"))

                    # Advance to next task
                    ctx.current_task_index += 1
                    ctx.experiment_fsm.advance_task()

                except Exception as e:
                    _LOG.exception("Workflow %d task %d exception: %s", ctx.workflow_run_id, ctx.current_task_index, e)
                    self._arbiter.release(resource_keys, ctx.workflow_run_id, task_id)
                    ctx.experiment_fsm.fail(str(e))
                    ctx.error = str(e)
                    if ctx.persist:
                        db_log.task_run_finished(task_id, "failed", error=str(e))
                    await self._notify(ctx, WARNING, "Experiment task failed", f"Workflow {ctx.workflow_run_id} task {task_type} failed: {e}")
                    break

            # Workflow completed
            if not ctx._stop_requested and not ctx.error:
                if ctx.experiment_fsm.state == ExperimentState.RUNNING:
                    ctx.experiment_fsm.stop()
                    ctx.experiment_fsm.complete()
                    _LOG.info("Workflow %d completed successfully", ctx.workflow_run_id)
                    await self._notify(ctx, INFO, "Experiment run finished", f"Workflow {ctx.workflow_run_id} completed successfully.")
            elif ctx._stop_requested:
                if ctx.experiment_fsm.state == ExperimentState.STOPPING:
                    ctx.experiment_fsm.stopped()
                    _LOG.info("Workflow %d stopped by user", ctx.workflow_run_id)

        except asyncio.CancelledError:
            # Grace-cancel after an ignored stop: uncancel so the finally
            # teardown (HV end policy, lock release) can still run.
            try:
                asyncio.current_task().uncancel()
            except Exception:
                pass
            _LOG.warning("Workflow %d cancelled after stop grace period", ctx.workflow_run_id)
            ctx._stop_requested = True
            if ctx.experiment_fsm.state == ExperimentState.RUNNING:
                ctx.experiment_fsm.stop()
            if ctx.experiment_fsm.state == ExperimentState.STOPPING:
                ctx.experiment_fsm.stopped()
        except Exception as e:
            _LOG.exception("Workflow %d fatal error: %s", ctx.workflow_run_id, e)
            ctx.experiment_fsm.fail(str(e))
            ctx.error = str(e)

        finally:
            try:
                await self._apply_end_policy(ctx)
            except Exception:
                _LOG.exception(
                    "Workflow %d: failed to apply HV end policy",
                    ctx.workflow_run_id,
                )
            ctx.stopped_at = datetime.now(UTC)
            if ctx.persist and ctx.experiment_fsm.state != ExperimentState.NEEDS_OPERATOR:
                final_status = {
                    ExperimentState.COMPLETED: "completed",
                    ExperimentState.STOPPED: "stopped",
                    ExperimentState.TRIPPED: "tripped",
                    ExperimentState.FAILED: "failed",
                    ExperimentState.NEEDS_OPERATOR: "needs_operator",
                }.get(ctx.experiment_fsm.state, "failed" if ctx.error else "completed")
                db_log.workflow_run_finished(ctx.workflow_run_id, final_status, error=ctx.error or "")
            # Release all resources
            self._arbiter.release_all(ctx.workflow_run_id)
            # Remove from active workflows
            self._workflows.pop(ctx.workflow_run_id, None)
            state_task.cancel()
            await asyncio.gather(state_task, return_exceptions=True)
            await self._broadcast_state(ctx)
            _current_workflow_run.reset(token)
            _detach_workflow_log(log_handler)

    async def _apply_end_policy(self, ctx: WorkflowContext) -> None:
        """Ramp HV to the configured safe state after a stop, trip or failure."""
        state = ctx.experiment_fsm.state
        if state == ExperimentState.TRIPPED:
            action = ctx.trip_policy["on_trip"]
        elif state in (ExperimentState.STOPPING, ExperimentState.STOPPED):
            action = ctx.trip_policy["on_stop"]
        elif state == ExperimentState.FAILED:
            action = ctx.trip_policy["on_fail"]
        else:
            return
        if action == "keep":
            return
        experiment = ctx.experiment
        detector_names = [
            det.name for det in getattr(experiment, "detectors", []) if det.name
        ]
        if not detector_names:
            _LOG.warning(
                "Workflow %d: HV policy '%s' requested but no detectors are known",
                ctx.workflow_run_id,
                action,
            )
            return

        _LOG.info(
            "Workflow %d ended in %s: applying HV policy '%s' to %s",
            ctx.workflow_run_id,
            state.value,
            action,
            detector_names,
        )
        from .safety import ramp_detectors_to_safe_state

        result = await ramp_detectors_to_safe_state(
            detector_names,
            action,
            ps_interfaces=ctx.hardware_handles.get("ps_interfaces"),
            # Don't hold workflow teardown for a slow ramp; hardware keeps moving.
            timeout=30.0,
        )
        if result["errors"]:
            await self._notify(
                ctx,
                WARNING,
                "HV safe state incomplete",
                f"Workflow {ctx.workflow_run_id} ended in {state.value}; "
                f"some channels could not be ramped to {action}: "
                + "; ".join(result["errors"]),
            )


# Global orchestrator instance
_orchestrator = WorkflowOrchestrator()


def get_orchestrator() -> WorkflowOrchestrator:
    """Get the global workflow orchestrator."""
    return _orchestrator
