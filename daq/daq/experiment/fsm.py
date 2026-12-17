"""State machines for experiments and tasks.

ExperimentFSM tracks the overall state of an experiment (multiple workflows/tasks).
TaskFSM tracks individual task execution states.
"""

from enum import Enum
from typing import Optional
from datetime import datetime, UTC


class ExperimentState(str, Enum):
    """Overall experiment state."""
    IDLE = "idle"
    RUNNING = "running"
    SUSPENDED = "suspended"
    STOPPING = "stopping"
    COMPLETED = "completed"
    STOPPED = "stopped"
    TRIPPED = "tripped"
    FAILED = "failed"
    NEEDS_OPERATOR = "needs_operator"


class TaskState(str, Enum):
    """Individual task execution state."""
    PENDING = "pending"
    CONFIGURING = "configuring"
    WAITING = "waiting"
    ACQUIRING = "acquiring"
    PAUSED_HOLD = "paused_hold"
    PAUSED_DISCARD = "paused_discard"
    FINISHED = "finished"
    STOPPED = "stopped"
    FAILED = "failed"
    TRIPPED = "tripped"


class ExperimentFSM:
    """State machine for overall experiment control."""

    def __init__(self):
        self._state = ExperimentState.IDLE
        self._workflow_run_id: Optional[int] = None
        self._current_task_index: int = 0
        self._started_at: Optional[datetime] = None
        self._stopped_at: Optional[datetime] = None
        self._error: Optional[str] = None

    @property
    def state(self) -> ExperimentState:
        return self._state

    @property
    def workflow_run_id(self) -> Optional[int]:
        return self._workflow_run_id

    @property
    def current_task_index(self) -> int:
        return self._current_task_index

    @property
    def error(self) -> Optional[str]:
        return self._error

    def start(self, workflow_run_id: int) -> bool:
        """Start the experiment with a workflow run."""
        if self._state != ExperimentState.IDLE:
            return False

        self._workflow_run_id = workflow_run_id
        self._current_task_index = 0
        self._started_at = datetime.now(UTC)
        self._stopped_at = None
        self._error = None
        self._state = ExperimentState.RUNNING
        return True

    def suspend(self) -> bool:
        """Suspend the experiment (e.g. for preemption)."""
        if self._state != ExperimentState.RUNNING:
            return False
        self._state = ExperimentState.SUSPENDED
        return True

    def resume(self) -> bool:
        """Resume the experiment from suspension."""
        if self._state != ExperimentState.SUSPENDED:
            return False
        self._state = ExperimentState.RUNNING
        return True

    def stop(self) -> bool:
        """Request graceful stop."""
        if self._state not in (ExperimentState.RUNNING, ExperimentState.SUSPENDED):
            return False
        self._state = ExperimentState.STOPPING
        return True

    def complete(self) -> bool:
        """Mark experiment as completed."""
        if self._state != ExperimentState.STOPPING:
            return False
        self._stopped_at = datetime.now(UTC)
        self._state = ExperimentState.COMPLETED
        return True

    def stopped(self) -> bool:
        """Mark experiment as stopped (by user)."""
        if self._state != ExperimentState.STOPPING:
            return False
        self._stopped_at = datetime.now(UTC)
        self._state = ExperimentState.STOPPED
        return True

    def trip(self, error: str) -> bool:
        """Mark experiment as tripped (hardware fault)."""
        if self._state not in (ExperimentState.RUNNING, ExperimentState.STOPPING):
            return False
        self._stopped_at = datetime.now(UTC)
        self._error = error
        self._state = ExperimentState.TRIPPED
        return True

    def fail(self, error: str) -> bool:
        """Mark experiment as failed."""
        if self._state not in (ExperimentState.RUNNING, ExperimentState.STOPPING, ExperimentState.SUSPENDED):
            return False
        self._stopped_at = datetime.now(UTC)
        self._error = error
        self._state = ExperimentState.FAILED
        return True

    def needs_operator(self) -> bool:
        """Mark experiment as needing operator intervention."""
        if self._state not in (ExperimentState.FAILED, ExperimentState.TRIPPED):
            return False
        self._state = ExperimentState.NEEDS_OPERATOR
        return True

    def reset(self) -> None:
        """Reset to IDLE state (after completion/failure)."""
        self._state = ExperimentState.IDLE
        self._workflow_run_id = None
        self._current_task_index = 0
        self._started_at = None
        self._stopped_at = None
        self._error = None

    def advance_task(self) -> int:
        """Advance to next task index. Returns new index."""
        self._current_task_index += 1
        return self._current_task_index

    def get_info(self) -> dict:
        """Get current FSM state as a dict."""
        return {
            "state": self._state.value,
            "workflow_run_id": self._workflow_run_id,
            "current_task_index": self._current_task_index,
            "started_at": self._started_at.isoformat() if self._started_at else None,
            "stopped_at": self._stopped_at.isoformat() if self._stopped_at else None,
            "error": self._error,
        }


class TaskFSM:
    """State machine for individual task execution."""

    def __init__(self, pause_mode: str = "hold"):
        """Initialize task FSM.

        Args:
            pause_mode: "hold" (keep data, default for stable_run) or
                       "discard" (redo point, default for scan tasks)
        """
        if pause_mode not in ("hold", "discard"):
            raise ValueError(f"pause_mode must be 'hold' or 'discard', got {pause_mode!r}")
        self._pause_mode = pause_mode
        self._state = TaskState.PENDING

    @property
    def state(self) -> TaskState:
        return self._state

    @property
    def pause_mode(self) -> str:
        return self._pause_mode

    def configure(self) -> bool:
        """Start configuring the task."""
        if self._state != TaskState.PENDING:
            return False
        self._state = TaskState.CONFIGURING
        return True

    def wait(self) -> bool:
        """Transition to waiting (e.g. for HV ramp)."""
        if self._state != TaskState.CONFIGURING:
            return False
        self._state = TaskState.WAITING
        return True

    def acquire(self) -> bool:
        """Start data acquisition."""
        if self._state not in (TaskState.CONFIGURING, TaskState.WAITING):
            return False
        self._state = TaskState.ACQUIRING
        return True

    def pause(self) -> bool:
        """Pause the task."""
        if self._state != TaskState.ACQUIRING:
            return False
        if self._pause_mode == "hold":
            self._state = TaskState.PAUSED_HOLD
        else:
            self._state = TaskState.PAUSED_DISCARD
        return True

    def resume(self) -> bool:
        """Resume from pause."""
        if self._state not in (TaskState.PAUSED_HOLD, TaskState.PAUSED_DISCARD):
            return False
        self._state = TaskState.ACQUIRING
        return True

    def finish(self) -> bool:
        """Mark task as finished."""
        if self._state not in (TaskState.ACQUIRING, TaskState.WAITING):
            return False
        self._state = TaskState.FINISHED
        return True

    def stop(self) -> bool:
        """Stop the task (by user)."""
        if self._state not in (TaskState.CONFIGURING, TaskState.WAITING, TaskState.ACQUIRING,
                                TaskState.PAUSED_HOLD, TaskState.PAUSED_DISCARD):
            return False
        self._state = TaskState.STOPPED
        return True

    def fail(self, error: str = "") -> bool:
        """Mark task as failed."""
        if self._state not in (TaskState.CONFIGURING, TaskState.WAITING, TaskState.ACQUIRING):
            return False
        self._state = TaskState.FAILED
        return True

    def trip(self, error: str = "") -> bool:
        """Mark task as tripped (hardware fault)."""
        if self._state not in (TaskState.ACQUIRING, TaskState.WAITING, TaskState.CONFIGURING):
            return False
        self._state = TaskState.TRIPPED
        return True

    def reset(self) -> None:
        """Reset to PENDING state."""
        self._state = TaskState.PENDING

    def get_info(self) -> dict:
        """Get current FSM state as a dict."""
        return {
            "state": self._state.value,
            "pause_mode": self._pause_mode,
        }
