"""Isolated subprocess runner for analysis scripts (§12.3)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from .registry import SCRIPTS

_LOG = logging.getLogger("daq.experiment.analysis.runner")

DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_TIMEOUT_SECONDS = 300.0
MAX_RESULT_BYTES = 20 * 1024 * 1024
_MEMORY_LIMIT_BYTES = 1 << 30  # 1 GiB


class AnalysisError(RuntimeError):
    """Raised when an analysis subprocess fails, times out, or overproduces."""


def _limits(timeout_seconds: float):
    import resource

    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY_LIMIT_BYTES, _MEMORY_LIMIT_BYTES))
        cpu = int(timeout_seconds) + 10
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))

    return apply


def _worker_env() -> dict:
    pythonpath = os.pathsep.join(p for p in sys.path if p)
    return {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": pythonpath}


def _jsonable(value: Any) -> Any:
    def default(obj):
        item = getattr(obj, "item", None)
        return item() if callable(item) else str(obj)

    return json.loads(json.dumps(value, default=default))


async def run_script(
    script_name: str,
    files: list[str],
    params: Optional[dict] = None,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Run a registered script in an isolated subprocess; return its result dict."""
    if script_name not in SCRIPTS:
        raise AnalysisError(f"Unknown analysis script: {script_name!r}")
    timeout_seconds = min(MAX_TIMEOUT_SECONDS, max(1.0, float(timeout_seconds)))
    payload = json.dumps({"script": script_name, "files": [str(f) for f in files], "params": params or {}})
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "daq.experiment.analysis.worker",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_worker_env(),
        preexec_fn=_limits(timeout_seconds),
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(payload.encode()), timeout=timeout_seconds
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise AnalysisError(f"Analysis script {script_name} timed out after {timeout_seconds:g}s") from None
    if len(stdout) > MAX_RESULT_BYTES:
        raise AnalysisError(f"Analysis script {script_name} produced oversized output")
    if proc.returncode != 0:
        detail = stderr.decode(errors="replace").strip()
        try:
            detail = json.loads(detail).get("error", detail)
        except (ValueError, AttributeError):
            pass
        raise AnalysisError(f"Analysis script {script_name} failed: {detail[:1000]}")
    try:
        return json.loads(stdout.decode())
    except (ValueError, UnicodeDecodeError) as exc:
        raise AnalysisError(f"Analysis script {script_name} returned invalid JSON: {exc}") from exc


def _update_job_row(job_id: int, *, status: str, result: Any = None, session_factory=None) -> None:
    try:
        from ...core.db import AnalysisJob, get_session

        factory = session_factory or get_session
        with factory() as session:
            row = session.get(AnalysisJob, int(job_id))
            if row is None:
                _LOG.warning("Analysis job %s not found in DB; skipping status update", job_id)
                return
            row.status = status
            if result is not None:
                row.result_json = _jsonable(result)
            if status in ("finished", "failed"):
                row.finished_at = datetime.now(UTC)
            session.add(row)
            session.commit()
    except Exception as exc:
        _LOG.warning("Failed to update analysis job %s in DB: %s", job_id, exc)


async def execute_job(
    job_id: int,
    script_name: str,
    files: list[str],
    params: Optional[dict] = None,
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    output_dir: Optional[Path | str] = None,
    session_factory=None,
) -> dict:
    """Run a job end-to-end: DB status transitions + optional result file."""
    _update_job_row(job_id, status="running", session_factory=session_factory)
    try:
        result = await run_script(script_name, files, params, timeout_seconds=timeout_seconds)
    except AnalysisError as exc:
        error_result = {"error": str(exc)}
        _update_job_row(job_id, status="failed", result=error_result, session_factory=session_factory)
        return error_result
    if output_dir is not None:
        try:
            out = Path(output_dir)
            out.mkdir(parents=True, exist_ok=True)
            tmp = out / "result.json.tmp"
            tmp.write_text(json.dumps(result, indent=2, default=str))
            tmp.replace(out / "result.json")
        except Exception as exc:
            _LOG.warning("Failed to write analysis result file for job %s: %s", job_id, exc)
    _update_job_row(job_id, status="finished", result=result, session_factory=session_factory)
    return result
