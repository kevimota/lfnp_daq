"""Tests for Milestone 8: analysis scripts, isolated runner, DAQ jobs, run_analysis task."""

import asyncio
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import awkward as ak
import numpy as np
import pytest
import uproot
from fastapi import FastAPI
from fastapi.testclient import TestClient

from .analysis.registry import SCRIPTS, script_names
from .analysis.runner import AnalysisError, execute_job, run_script
from .analysis.scripts import iv_knee_finder, qdc_pedestal_summary, run_stability_summary, tdc_time_spectrum
from .arbiter import ResourceArbiter
from .fsm import TaskFSM, TaskState
from .tasks import TaskContext, get_task_registry
from .tasks.run_analysis import RunAnalysisTask


def _iv_current(v):
    return 0.001 + 0.0001 * v if v < 800 else 0.081 + 0.002 * (v - 800)


def _write_scan(path: Path) -> None:
    n = 10
    qdc_channels, qdc_adcs = [], []
    for i in range(n):
        qdc_channels.append([0, 1, 2])
        qdc_adcs.append([100, 0 if i % 2 else 1000, 50])
    tdc_channels = [[0, 1], [5]] * 5
    tdc_times = [[1000, 2000], [3000]] * 5
    with uproot.recreate(str(path)) as f:
        f.mktree("point_000/events", {
            "event_id": np.arange(n, dtype=np.int32),
            "timestamp_ms": (np.arange(n, dtype=np.uint64) * 1000),
            "qdc_main_n_hits": np.full(n, 3, dtype=np.int32),
            "qdc_main_channel": ak.Array(qdc_channels),
            "qdc_main_adc": ak.Array(qdc_adcs),
            "tdc_main_n_hits": np.array([len(r) for r in tdc_channels], dtype=np.int32),
            "tdc_main_channel": ak.Array(tdc_channels),
            "tdc_main_time_ps": ak.Array(tdc_times),
        })
        voltages = list(range(0, 1601, 100))
        f.mktree("point_000/hv_monitoring", {
            "timestamp_ms": (np.arange(len(voltages), dtype=np.uint64) * 1000),
            "hv_vmon": ak.Array([[float(v)] for v in voltages]),
            "hv_imon": ak.Array([[_iv_current(v)] for v in voltages]),
            "hv_vset": ak.Array([[float(v)] for v in voltages]),
            "hv_vcorr": ak.Array([[float(v)] for v in voltages]),
            "env_values": ak.Array([[22.0]] * len(voltages)),
        })


def _write_iv_scan(path: Path) -> None:
    voltages = [float(v) for v in range(0, 1601, 100)]
    n = len(voltages)
    with uproot.recreate(str(path)) as f:
        f.mktree("iv_scan", {
            "timestamp_ms": np.arange(n, dtype=np.uint64) * 1000,
            "point_index": np.zeros(n, dtype=np.int32),
            "sample_index": np.zeros(n, dtype=np.int32),
            "channel_id": np.full(n, 11, dtype=np.int32),
            "channel_label": ak.Array(["chA"] * n),
            "ps_id": np.ones(n, dtype=np.int32),
            "slot": np.zeros(n, dtype=np.int32),
            "channel": np.ones(n, dtype=np.int32),
            "v_commanded": np.array(voltages, dtype=np.float32),
            "v_set": np.array(voltages, dtype=np.float32),
            "v_mon": np.array(voltages, dtype=np.float32),
            "i_mon": np.array([_iv_current(v) for v in voltages], dtype=np.float32),
            "detector": ak.Array(["TestDet"] * n),
        })


def _write_stable_chunk(path: Path) -> None:
    n = 20
    with uproot.recreate(str(path)) as f:
        f.mktree("hv_monitoring", {
            "timestamp_ms": (np.arange(n, dtype=np.uint64) * 1000),
            "hv_vmon": ak.Array([[500.0]] * n),
            "hv_imon": ak.Array([[0.01]] * n),
            "hv_vcorr": ak.Array([[500.0]] * n),
            "env_values": ak.Array([[22.0, 1013.0]] * n),
        })
        f.mktree("events", {
            "event_id": np.arange(n, dtype=np.int32),
            "timestamp_ms": (np.arange(n, dtype=np.uint64) * 1000),
        })


# ── scripts ───────────────────────────────────────────────────────


def test_registry_lists_four_scripts():
    names = [s["name"] for s in script_names()]
    assert names == sorted(SCRIPTS.keys())
    assert set(names) == {"iv_knee_finder", "qdc_pedestal_summary", "tdc_time_spectrum", "run_stability_summary"}


def test_qdc_pedestal_summary_flags_noisy_channel():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000001.root"
        _write_scan(path)
        result = qdc_pedestal_summary.run([str(path)])
        by_channel = {(c["module"], c["channel"]): c for c in result["channels"]}
        assert by_channel[("qdc_main", 0)]["mean"] == pytest.approx(100.0)
        assert by_channel[("qdc_main", 0)]["noisy"] is False
        assert by_channel[("qdc_main", 1)]["noisy"] is True
        assert result["n_noisy"] >= 1


def test_tdc_time_spectrum_histograms():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000002.root"
        _write_scan(path)
        result = tdc_time_spectrum.run([str(path)], {"bins": 10})
        module = result["modules"][0]
        assert module["module"] == "tdc_main"
        assert module["n"] == 15
        assert sum(module["counts"]) == 15
        assert len(module["bins"]) == 11


def test_iv_knee_finder_both_tree_layouts():
    with tempfile.TemporaryDirectory() as tmpdir:
        ivscan = Path(tmpdir) / "hv_optimization_000001.root"
        _write_iv_scan(ivscan)
        result = iv_knee_finder.run([str(ivscan)])
        assert result["channels"][0]["knee_status"] == "ok"
        assert result["channels"][0]["knee_voltage"] == pytest.approx(800.0, abs=60.0)

        scan = Path(tmpdir) / "scan_000003.root"
        _write_scan(scan)
        result2 = iv_knee_finder.run([str(scan)])
        assert result2["channels"][0]["channel"] == 0
        assert result2["channels"][0]["knee_status"] == "ok"
        assert result2["channels"][0]["knee_voltage"] == pytest.approx(800.0, abs=60.0)


def test_run_stability_summary_series_and_rates():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "run_000001.root"
        _write_stable_chunk(path)
        result = run_stability_summary.run([str(path)], {"bucket_seconds": 10.0})
        assert result["n_samples"] == 20
        assert result["n_events"] == 20
        assert result["channels"][0]["vmon"]["v"] == pytest.approx([500.0] * 20)
        assert result["env"]["values"][0] == pytest.approx([22.0, 1013.0])
        assert sum(result["trigger_rate"]["counts"]) == 20
        assert result["trigger_rate"]["bucket_start_ms"] == [0, 10000]


# ── runner ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_runner_executes_script_in_subprocess():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000004.root"
        _write_scan(path)
        result = await run_script("qdc_pedestal_summary", [str(path)])
        assert result["script"] == "qdc_pedestal_summary"
        assert result["n_noisy"] >= 1


@pytest.mark.asyncio
async def test_runner_rejects_unknown_script():
    with pytest.raises(AnalysisError, match="Unknown analysis script"):
        await run_script("not_a_script", [])


class _JobSession:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, model, ident):
        return self.row

    def add(self, obj):
        pass

    def commit(self):
        pass


@pytest.mark.asyncio
async def test_execute_job_success_and_failure_update_db_row():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000005.root"
        _write_scan(path)
        row = SimpleNamespace(id=5, status="pending", result_json=None, finished_at=None)
        session = _JobSession(row)
        out_dir = Path(tmpdir) / "job_out"
        result = await execute_job(5, "tdc_time_spectrum", [str(path)], {}, output_dir=out_dir, session_factory=lambda: session)
        assert row.status == "finished"
        assert row.result_json["script"] == "tdc_time_spectrum"
        assert (out_dir / "result.json").exists()

        row2 = SimpleNamespace(id=6, status="pending", result_json=None, finished_at=None)
        session2 = _JobSession(row2)
        failed = await execute_job(6, "nope", [], {}, session_factory=lambda: session2)
        assert row2.status == "failed"
        assert "error" in failed


# ── DAQ API ───────────────────────────────────────────────────────


def test_daq_analysis_api_background_job_and_validation(monkeypatch):
    from daq.api import experiments as api_experiments

    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000006.root"
        _write_scan(path)
        row = SimpleNamespace(id=7, status="pending", result_json=None, finished_at=None)
        session = _JobSession(row)
        monkeypatch.setattr(api_experiments, "DATA_ROOT", tmpdir)
        monkeypatch.setattr(api_experiments, "SESSION_FACTORY", lambda: session)

        app = FastAPI()
        app.include_router(api_experiments.router, prefix="/daq")
        with TestClient(app, raise_server_exceptions=False) as client:
            scripts = client.get("/daq/experiments/analysis-scripts")
            assert scripts.status_code == 200
            assert {s["name"] for s in scripts.json()} >= {"iv_knee_finder"}

            assert client.post("/daq/experiments/analysis-jobs/run", json={
                "job_id": 7, "script_name": "nope", "files": [],
            }).status_code == 422
            assert client.post("/daq/experiments/analysis-jobs/run", json={
                "job_id": 7, "script_name": "iv_knee_finder", "files": ["/etc/passwd"],
            }).status_code == 400

            resp = client.post("/daq/experiments/analysis-jobs/run", json={
                "job_id": 7, "script_name": "qdc_pedestal_summary", "files": [str(path)],
            })
            assert resp.status_code == 202, resp.text

            deadline = time.time() + 15
            while time.time() < deadline and row.status not in ("finished", "failed"):
                time.sleep(0.05)
            assert row.status == "finished", row.result_json


# ── run_analysis task ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_analysis_task_registered_and_executes():
    assert "run_analysis" in get_task_registry().list()
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000007.root"
        _write_scan(path)
        ctx = TaskContext(
            task_fsm=TaskFSM(), resource_arbiter=ResourceArbiter(),
            workflow_run_id=8, task_run_id=8001, data_path=tmpdir,
            hardware_handles={},
        )
        task = RunAnalysisTask(task_run_id=8001, params={
            "script_name": "qdc_pedestal_summary", "files": [str(path)],
        })
        result = await task.execute(ctx)
        assert result["success"] is True, result
        assert result["result"]["n_noisy"] >= 1
        assert Path(result["result_path"]).exists()
        result_doc = json.loads(Path(result["result_path"]).read_text())
        assert result_doc["script"] == "qdc_pedestal_summary"
        assert ctx.task_fsm.state == TaskState.FINISHED


@pytest.mark.asyncio
async def test_run_analysis_task_unknown_script_fails_cleanly():
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = TaskContext(
            task_fsm=TaskFSM(), resource_arbiter=ResourceArbiter(),
            workflow_run_id=8, task_run_id=8002, data_path=tmpdir,
            hardware_handles={},
        )
        task = RunAnalysisTask(task_run_id=8002, params={"script_name": "nope", "files": []})
        result = await task.execute(ctx)
        assert result["success"] is False
        assert ctx.task_fsm.state == TaskState.FAILED
