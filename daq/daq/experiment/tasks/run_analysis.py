"""Run analysis task: execute a registered analysis script (Milestone 8)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

from ..analysis.runner import AnalysisError, run_script
from ..tasks import Task, TaskContext

_LOG = logging.getLogger("daq.experiment.run_analysis")


class RunAnalysisParams(BaseModel):
    """Parameters for the run_analysis task."""

    script_name: str
    files: list[str] = Field(default=[])
    params: dict = Field(default={})
    timeout_seconds: float = Field(default=60.0, gt=0, le=300.0)


class RunAnalysisTask(Task):
    """Run a built-in analysis script in an isolated subprocess."""

    @classmethod
    def param_schema(cls) -> type[RunAnalysisParams]:
        return RunAnalysisParams

    def resource_keys(self) -> set[tuple]:
        return set()

    async def execute(self, context: TaskContext) -> dict:
        params = RunAnalysisParams(**self.params)
        if not context.task_fsm.configure():
            raise RuntimeError(f"Cannot configure task from {context.task_fsm.state}")
        context.task_fsm.wait()
        context.task_fsm.acquire()
        try:
            result = await run_script(
                params.script_name, params.files, params.params,
                timeout_seconds=params.timeout_seconds,
            )
        except AnalysisError as exc:
            _LOG.error("Analysis script %s failed: %s", params.script_name, exc)
            context.task_fsm.fail(str(exc))
            return {"success": False, "error": str(exc), "script_name": params.script_name}

        result_path = None
        try:
            result_path = Path(context.data_path) / f"analysis_{context.task_run_id:06d}.json"
            tmp_path = result_path.with_name(result_path.name + ".tmp")
            tmp_path.write_text(json.dumps(result, indent=2, default=str))
            os.replace(tmp_path, result_path)
        except Exception as exc:
            _LOG.warning("Failed to write analysis result file: %s", exc)
            result_path = None

        context.task_fsm.finish()
        return {
            "success": True,
            "script_name": params.script_name,
            "result": result,
            "result_path": str(result_path) if result_path else None,
        }
