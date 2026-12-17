"""Wait task: simple delay between tasks.

This task waits for a specified duration before proceeding to the next task.
"""

import asyncio
import logging

from pydantic import BaseModel, Field

from ..fsm import TaskState
from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.wait")


class WaitParams(BaseModel):
    """Parameters for wait task."""
    duration_seconds: float = Field(..., gt=0, description="Wait duration in seconds")
    interruptible: bool = Field(default=True, description="Can be interrupted by stop/pause")


class WaitTask(Task):
    """Wait for a specified duration."""

    @classmethod
    def param_schema(cls) -> type[WaitParams]:
        return WaitParams

    def resource_keys(self) -> set[tuple]:
        """Wait tasks don't need any hardware resources."""
        return set()

    async def execute(self, context: TaskContext) -> dict:
        """Wait for the specified duration."""
        params = WaitParams(**self.params)

        _LOG.info("Waiting for %.1f seconds", params.duration_seconds)

        # Transition to WAITING
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot transition to CONFIGURING from {context.task_fsm.state}")
        if not context.task_fsm.wait():
            raise RuntimeError(f"Cannot transition to WAITING from {context.task_fsm.state}")

        try:
            elapsed = 0.0
            interval = 0.5  # Check every 0.5s for interrupts

            while elapsed < params.duration_seconds:
                # Check if interrupted
                if params.interruptible:
                    state = context.task_fsm.state
                    if state in (TaskState.STOPPED, TaskState.TRIPPED):
                        _LOG.info("Wait interrupted by state change to %s", state)
                        return {
                            "success": False,
                            "error": f"Interrupted by state: {state}",
                            "stopped": True,
                        }

                sleep_time = min(interval, params.duration_seconds - elapsed)
                await asyncio.sleep(sleep_time)
                elapsed += sleep_time

            _LOG.info("Wait completed after %.1f seconds", elapsed)

            # Transition to FINISHED
            if not context.task_fsm.finish():
                raise RuntimeError(f"Cannot transition to FINISHED from {context.task_fsm.state}")

            return {
                "success": True,
                "duration_seconds": params.duration_seconds,
            }

        except Exception as e:
            _LOG.exception("Wait task failed: %s", e)
            context.task_fsm.fail(str(e))
            return {"success": False, "error": str(e)}
