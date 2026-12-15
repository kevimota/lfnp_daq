"""Workflow orchestrator for executing experiment sequences.

Manages the lifecycle of workflow runs: starting workflows, executing tasks
in sequence, handling pauses/stops, and coordinating with the resource arbiter.
"""

import asyncio
import logging
import os
from datetime import datetime, UTC
from typing import Optional, Any

from .fsm import ExperimentFSM, ExperimentState, TaskFSM, TaskState
from .arbiter import ResourceArbiter, get_arbiter
from .tasks import Task, TaskContext, get_task_registry

_LOG = logging.getLogger("daq.experiment.orchestrator")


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
    ):
        self.experiment_id = experiment_id
        self.workflow_run_id = workflow_run_id
        self.definition_version_id = definition_version_id
        self.tasks = tasks
        self.data_path = data_path
        self.experiment = experiment
        self.hardware_handles = dict(hardware_handles or {})

        self.experiment_fsm = ExperimentFSM()
        self.task_fsm = TaskFSM()
        self.task_context: Optional[TaskContext] = None

        self.current_task_index = 0
        self.current_task: Optional[Task] = None
        self.task_task: Optional[asyncio.Task] = None

        self.started_at: Optional[datetime] = None
        self.stopped_at: Optional[datetime] = None
        self.error: Optional[str] = None

        # Lazy import to avoid triggering core/__init__.py which requires sqlmodel
        from ..core.websocket import DataBroadcaster
        self.broadcaster = DataBroadcaster()
        self._stop_requested = False


class WorkflowOrchestrator:
    """Orchestrates workflow execution with resource arbitration."""

    def __init__(self, data_path: str = "/data/daq/experiments"):
        self.data_path = data_path
        self._workflows: dict[int, WorkflowContext] = {}  # workflow_run_id -> context
        self._arbiter = get_arbiter()

    def start_workflow(
        self,
        experiment_id: int,
        workflow_run_id: int,
        definition_version_id: int,
        tasks: list[dict],
        experiment: Any = None,
        hardware_handles: Optional[dict[str, Any]] = None,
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
        )

        # Start the experiment FSM
        if not ctx.experiment_fsm.start(workflow_run_id):
            raise RuntimeError("Failed to start experiment FSM")

        ctx.started_at = datetime.now(UTC)
        self._workflows[workflow_run_id] = ctx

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

        # Request FSM stop
        if ctx.experiment_fsm.state == ExperimentState.RUNNING:
            ctx.experiment_fsm.stop()

        _LOG.info("Stop requested for workflow run %d", workflow_run_id)
        return True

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

    def list_active(self) -> list[int]:
        """List active workflow run IDs."""
        return list(self._workflows.keys())

    async def _run_workflow(self, ctx: WorkflowContext) -> None:
        """Execute workflow tasks in sequence."""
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
                ctx.task_fsm.reset()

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
                    data_path=ctx.data_path,
                    broadcaster=ctx.broadcaster,
                    hardware_handles=handles,
                )
                ctx.task_context = task_ctx

                # Acquire resources
                resource_keys = task.resource_keys()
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
                        elif ctx.task_fsm.state == TaskState.TRIPPED:
                            _LOG.error("Workflow %d task %d tripped: %s", ctx.workflow_run_id, ctx.current_task_index, error)
                            ctx.experiment_fsm.trip(error)
                        else:
                            _LOG.error("Workflow %d task %d failed: %s", ctx.workflow_run_id, ctx.current_task_index, error)
                            ctx.experiment_fsm.fail(error)
                        ctx.error = error
                        break

                    # Advance to next task
                    ctx.current_task_index += 1
                    ctx.experiment_fsm.advance_task()

                except Exception as e:
                    _LOG.exception("Workflow %d task %d exception: %s", ctx.workflow_run_id, ctx.current_task_index, e)
                    self._arbiter.release(resource_keys, ctx.workflow_run_id, task_id)
                    ctx.experiment_fsm.fail(str(e))
                    ctx.error = str(e)
                    break

            # Workflow completed
            if not ctx._stop_requested and not ctx.error:
                if ctx.experiment_fsm.state == ExperimentState.RUNNING:
                    ctx.experiment_fsm.stop()
                    ctx.experiment_fsm.complete()
                    _LOG.info("Workflow %d completed successfully", ctx.workflow_run_id)
            elif ctx._stop_requested:
                if ctx.experiment_fsm.state == ExperimentState.STOPPING:
                    ctx.experiment_fsm.stopped()
                    _LOG.info("Workflow %d stopped by user", ctx.workflow_run_id)

        except Exception as e:
            _LOG.exception("Workflow %d fatal error: %s", ctx.workflow_run_id, e)
            ctx.experiment_fsm.fail(str(e))
            ctx.error = str(e)

        finally:
            ctx.stopped_at = datetime.now(UTC)
            # Release all resources
            self._arbiter.release_all(ctx.workflow_run_id)
            # Remove from active workflows
            self._workflows.pop(ctx.workflow_run_id, None)


# Global orchestrator instance
_orchestrator = WorkflowOrchestrator()


def get_orchestrator() -> WorkflowOrchestrator:
    """Get the global workflow orchestrator."""
    return _orchestrator
