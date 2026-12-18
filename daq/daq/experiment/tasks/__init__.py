"""Task registry for experiment workflows.

Tasks are individual units of work that can be composed into workflows.
Each task has parameters, resource requirements, and execution logic.
"""

from abc import ABC, abstractmethod
from typing import Any, Optional

from pydantic import BaseModel


class Task(ABC):
    """Base class for experiment tasks."""

    def __init__(self, task_run_id: int, params: dict):
        self.task_run_id = task_run_id
        self.params = params

    @classmethod
    def param_schema(cls) -> type[BaseModel]:
        """Pydantic model for task parameters."""
        raise NotImplementedError

    @abstractmethod
    def resource_keys(self) -> set[tuple]:
        """Return set of resource keys this task needs."""
        ...

    @abstractmethod
    async def execute(self, context: "TaskContext") -> dict:
        """Execute the task.

        Args:
            context: Execution context with FSM, hardware handles, etc.

        Returns:
            Dict with task results (e.g. data_path, run_id, etc.)
        """
        ...


class TaskContext:
    """Execution context passed to tasks during execution."""

    def __init__(
        self,
        task_fsm: "TaskFSM",
        resource_arbiter: "ResourceArbiter",
        workflow_run_id: int,
        task_run_id: int,
        data_path: str,
        broadcaster: Optional["DataBroadcaster"] = None,
        hardware_handles: Optional[dict[str, Any]] = None,
        task_index: Optional[int] = None,
    ):
        self.task_fsm = task_fsm
        self.resource_arbiter = resource_arbiter
        self.workflow_run_id = workflow_run_id
        self.task_run_id = task_run_id
        self.task_index = task_index
        self.data_path = data_path
        self.broadcaster = broadcaster
        self.hardware_handles: dict[str, Any] = dict(hardware_handles or {})


class TaskRegistry:
    """Registry of task types."""

    def __init__(self):
        self._tasks: dict[str, type[Task]] = {}

    def register(self, task_type: str, task_class: type[Task]) -> None:
        """Register a task type."""
        if task_type in self._tasks:
            raise ValueError(f"Task type {task_type!r} already registered")
        self._tasks[task_type] = task_class

    def get(self, task_type: str) -> type[Task]:
        """Get a registered task class by type."""
        if task_type not in self._tasks:
            raise KeyError(f"Task type {task_type!r} not found")
        return self._tasks[task_type]

    def list(self) -> list[str]:
        """List all registered task types."""
        return list(self._tasks.keys())


# Global task registry
_task_registry = TaskRegistry()
_builtins_registered = False


def _register_builtin_tasks() -> None:
    """Register the built-in experiment tasks on first registry use."""
    global _builtins_registered
    if _builtins_registered:
        return
    _builtins_registered = True

    from .apply_calibration import ApplyCalibrationTask
    from .apply_state import ApplyDetectorStateTask
    from .halt import HaltTask
    from .hv_optimization import HVOptimizationTask
    from .pedestal_calibration import PedestalCalibrationTask
    from .run_analysis import RunAnalysisTask
    from .stable_run import StableRunTask
    from .unified_scan import UnifiedScanTask
    from .wait import WaitTask

    for task_type, task_class in (
        ("apply_calibration", ApplyCalibrationTask),
        ("apply_detector_state", ApplyDetectorStateTask),
        ("halt", HaltTask),
        ("hv_optimization", HVOptimizationTask),
        ("pedestal_calibration", PedestalCalibrationTask),
        ("run_analysis", RunAnalysisTask),
        ("scan", UnifiedScanTask),
        # Back-compat alias for saved workflows; hidden from /task-types.
        ("unified_scan", UnifiedScanTask),
        ("stable_run", StableRunTask),
        ("wait", WaitTask),
    ):
        if task_type not in _task_registry.list():
            _task_registry.register(task_type, task_class)


def get_task_registry() -> TaskRegistry:
    """Get the global task registry."""
    _register_builtin_tasks()
    return _task_registry


def register_task(task_type: str, task_class: type[Task]) -> None:
    """Register a task in the global registry."""
    _task_registry.register(task_type, task_class)
