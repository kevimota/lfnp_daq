"""Apply/reject a calibration artifact proposal (M6 operator confirmation)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from ..calibration import review_artifact
from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.apply_calibration")


class ApplyCalibrationParams(BaseModel):
    """Parameters for the apply_calibration task."""

    artifact_path: str
    action: str = Field(pattern="^(apply|reject)$")
    reviewed_by_user_id: Optional[int] = None


class ApplyCalibrationTask(Task):
    """Review a proposed artifact: validate + apply, or reject. Commands no HV."""

    @classmethod
    def param_schema(cls) -> type[ApplyCalibrationParams]:
        return ApplyCalibrationParams

    def resource_keys(self) -> set[tuple]:
        return {("calibration", "all")}

    async def execute(self, context: TaskContext) -> dict:
        params = ApplyCalibrationParams(**self.params)
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot configure task from {context.task_fsm.state}")
        context.task_fsm.wait()
        context.task_fsm.acquire()
        try:
            artifact_path = Path(params.artifact_path)
            if not artifact_path.is_absolute():
                artifact_path = Path(context.data_path) / artifact_path
            artifact = review_artifact(
                artifact_path,
                action=params.action,
                reviewed_by_user_id=params.reviewed_by_user_id,
                ps_interfaces=context.hardware_handles.get("ps_interfaces"),
            )
        except Exception as exc:
            _LOG.error("Calibration review failed: %s", exc, exc_info=True)
            context.task_fsm.fail(str(exc))
            return {"success": False, "error": str(exc)}
        context.task_fsm.finish()
        return {
            "success": True,
            "action": params.action,
            "status": artifact.get("status"),
            "artifact_path": str(artifact_path),
            "proposed_changes": artifact.get("proposed_changes", []),
            "reviewed_by_user_id": artifact.get("reviewed_by_user_id"),
        }
