"""Halt task: emergency stop and ramp to standby.

This task immediately stops all active tasks and ramps all detectors to standby.
It's used for emergency shutdown or cleanup.
"""

import logging
from typing import Optional

from pydantic import BaseModel, Field

from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.halt")


class HaltParams(BaseModel):
    """Parameters for halt task."""
    ramp_to_standby: bool = Field(default=True, description="Ramp detectors to standby")
    ramp_timeout_seconds: float = Field(default=300.0, description="Timeout for ramping")
    detector_names: Optional[list[str]] = Field(
        default=None,
        description="Specific detectors to halt (None = all detectors in experiment)"
    )


class HaltTask(Task):
    """Emergency halt: stop tasks and ramp to standby."""

    @classmethod
    def param_schema(cls) -> type[HaltParams]:
        return HaltParams

    def resource_keys(self) -> set[tuple]:
        """Halt tasks need access to all detectors specified."""
        params = HaltParams(**self.params)
        keys = set()

        if params.detector_names:
            for name in params.detector_names:
                keys.add(("detector", name))
        else:
            # If no specific detectors, we'll resolve at runtime
            keys.add(("detector", "*"))

        return keys

    async def execute(self, context: TaskContext) -> dict:
        """Execute halt: stop active tasks and ramp to standby."""
        params = HaltParams(**self.params)

        _LOG.info("Executing halt task")

        # Transition to CONFIGURING
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot transition to CONFIGURING from {context.task_fsm.state}")

        try:
            # Get experiment definition
            experiment = context.hardware_handles.get("experiment")
            if not experiment:
                raise RuntimeError("No experiment definition in context")

            # Determine which detectors to halt
            if params.detector_names:
                detector_names = params.detector_names
            else:
                detector_names = [det.name for det in experiment.detectors]

            _LOG.info("Halting detectors: %s", detector_names)

            # Ramp to standby if requested
            if params.ramp_to_standby:
                from ..safety import ramp_detectors_to_safe_state

                result = await ramp_detectors_to_safe_state(
                    detector_names,
                    "standby",
                    timeout=params.ramp_timeout_seconds,
                    ps_interfaces=context.hardware_handles.get("ps_interfaces"),
                )
                if result["errors"]:
                    _LOG.warning(
                        "Halt: some channels did not reach standby: %s",
                        "; ".join(result["errors"]),
                    )

            # Signal the orchestrator to stop
            # This will be handled by the orchestrator checking the task state
            context.task_fsm.finish()

            _LOG.info("Halt completed successfully")

            return {
                "success": True,
                "detectors_halted": detector_names,
                "ramped_to_standby": params.ramp_to_standby,
            }

        except Exception as e:
            _LOG.exception("Halt task failed: %s", e)
            context.task_fsm.fail(str(e))
            return {"success": False, "error": str(e)}

