"""Tests for Milestone 5: environmental HV correction."""

import asyncio
import json
import math
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import uproot
from caen_libs import caenhvwrapper as hv

from .arbiter import ResourceArbiter
from .dsl import (
    DetectorRef,
    EnvCorrection,
    Experiment,
    V965,
)
from .env_correction import (
    CorrectionChannel,
    EnvCorrectionController,
    FormulaError,
    SafeFormula,
    SensorReading,
    clamp_target,
)
from .fsm import TaskFSM, TaskState
from .scanner import ExperimentScanner, HVMonitor
from .stable_run import StableRunScanner
from .tasks import TaskContext
from .tasks.apply_state import ApplyDetectorStateParams, ApplyDetectorStateTask
from .tasks.stable_run import StableRunParams, StableRunTask
from .tasks.unified_scan import UnifiedScanParams, UnifiedScanTask
from ..hardware.power import ps_session
from ..hardware.sim_power import SimCaenPS

NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: float = 0.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeSensors:
    def __init__(self):
        self.readings: dict[str, SensorReading] = {}

    def put(self, name: str, data: dict, timestamp: datetime | None = NOW):
        self.readings[name] = SensorReading(name, timestamp, data)

    def __call__(self, names: set[str]) -> dict[str, SensorReading]:
        return {name: self.readings[name] for name in names if name in self.readings}


class FakeBroadcaster:
    def __init__(self):
        self.events = []

    async def broadcast(self, data):
        self.events.append(data)


class _DigitizerAdapter:
    def __init__(self):
        self.configured = False
        self.on_trigger = None
        self.write_root = True

    async def open(self):
        pass

    async def close(self):
        pass

    async def configure(self, config):
        self.configured = True

    async def begin_point(self, run_dir, point_index, config, hv_channels, run_id):
        pass

    async def end_point(self):
        pass

    async def send_sw_trigger(self):
        if self.on_trigger is not None:
            self.on_trigger()

    async def read_event(self):
        return [np.ones(4, dtype=np.float32), np.full(4, 2.0, dtype=np.float32)]


def _ready_ps(voltage=500.0, ramp_rate=50000.0):
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=ramp_rate)
    ps.set_voltage(0, 1, voltage)
    ps.power_on(0, 1)
    return ps


def _correction(**overrides):
    kwargs = dict(
        sensor="lab-esp32-1",
        params={"T": "temperature"},
        formula="V0 + (T - T0) * 10",
        constants={"T0": 20.0},
        deadband_v=0.5,
        max_step_v=5.0,
        max_deviation_v=50.0,
        max_sensor_age_seconds=300.0,
        interval_seconds=10.0,
    )
    kwargs.update(overrides)
    return EnvCorrection(**kwargs)


def _controller(
    mode: str,
    correction: EnvCorrection,
    *,
    ps=None,
    sensors=None,
    clock=None,
    working: float = 500.0,
):
    ps = ps or _ready_ps(working)
    sensors = sensors if sensors is not None else FakeSensors()
    clock = clock or FakeClock()
    saved = {(1, 0, 1): working}
    monitor = HVMonitor({1: ps}, [(1, 0, 1)])
    monitor.set_setpoint(1, 0, 1, working)
    monitor.poll()
    channel = CorrectionChannel(
        detector="TestDet",
        channel_id=11,
        channel_label="chA",
        ps_id=1,
        slot=0,
        channel=1,
        working_value=working,
        correction=correction,
    )
    controller = EnvCorrectionController(
        mode,
        [channel],
        {1: ps},
        monitor,
        saved,
        sensor_reader=sensors,
        now_fn=lambda: NOW,
        monotonic_fn=clock,
    )
    return controller, ps, monitor, saved, sensors, clock


async def _wait_for(predicate, timeout=5.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("Timed out waiting for condition")


def test_safe_formula_allows_arithmetic_and_math():
    formula = SafeFormula(
        "V0 * (1 + alpha * (T - T0) + beta * (P - P0)) + sqrt(4) + exp(0) + log(1)",
        {"V0", "T", "P", "alpha", "beta", "T0", "P0"},
    )
    values = {
        "V0": 500.0,
        "T": 23.0,
        "P": 1010.0,
        "alpha": 0.002,
        "beta": -0.0005,
        "T0": 22.0,
        "P0": 1013.25,
    }
    expected = 500.0 * (1 + 0.002 * 1.0 + (-0.0005) * (-3.25)) + 2 + 1 + 0
    assert formula.evaluate(values) == pytest.approx(expected)
    assert formula.variables == {"V0", "T", "P", "alpha", "beta", "T0", "P0"}


@pytest.mark.parametrize(
    "formula",
    [
        "T.real",
        "unknown_var",
        "abs(T)",
        "__import__('os')",
        "T[0]",
        "lambda: T",
        "T = 2",
        "True",
    ],
)
def test_safe_formula_rejects_unsafe_syntax(formula):
    with pytest.raises(FormulaError):
        SafeFormula(formula, {"T"})


def test_safe_formula_rejects_huge_exponent_at_evaluation():
    compiled = SafeFormula("T ** T ** T", {"T"})
    with pytest.raises(FormulaError):
        compiled.evaluate({"T": 10.0})


@pytest.mark.parametrize(
    "formula,values",
    [
        ("V0 / (T - T0)", {"V0": 500.0, "T": 20.0, "T0": 20.0}),
        ("sqrt(T)", {"T": -1.0}),
        ("log(T)", {"T": 0.0}),
        ("exp(T)", {"T": 1000.0}),
        ("2 ** 1000000", {}),
        ("V0", {"V0": float("nan")}),
    ],
)
def test_safe_formula_rejects_runtime_errors(formula, values):
    compiled = SafeFormula(formula, set(values) | {"T", "V0", "T0"})
    with pytest.raises(FormulaError):
        compiled.evaluate(values)


def test_env_correction_dsl_validates_and_round_trips():
    correction = _correction()
    copied = EnvCorrection.from_dict(correction.to_dict())
    assert copied.sensor == correction.sensor
    assert copied.params == correction.params
    assert copied.constants == correction.constants
    assert copied.deadband_v == correction.deadband_v
    assert copied.max_step_v == correction.max_step_v
    assert copied.max_deviation_v == correction.max_deviation_v
    assert copied.max_sensor_age_seconds == correction.max_sensor_age_seconds
    assert copied.interval_seconds == correction.interval_seconds

    for kwargs in (
        {"sensor": ""},
        {"params": {}},
        {"formula": "unknown"},
        {"formula": "V0.real"},
        {"constants": {"V0": 400.0}},
        {"constants": {"T": 1.0}},
        {"max_step_v": 0.0},
        {"interval_seconds": 0.0},
        {"deadband_v": -1.0},
        {"max_sensor_age_seconds": 0.0},
        {"constants": {"T0": float("nan")}},
    ):
        with pytest.raises(ValueError):
            _correction(**kwargs)


def test_clamp_target_hard_ceiling_deviation_and_step():
    target, clamped = clamp_target(
        4000.0, current=500.0, working=500.0, svmax=3000.0,
        max_step_v=10000.0, max_deviation_v=5000.0,
    )
    assert target == pytest.approx(3000.0)
    assert clamped is True

    target, clamped = clamp_target(
        -10.0, current=500.0, working=500.0, svmax=3000.0,
        max_step_v=100.0, max_deviation_v=50.0,
    )
    assert target == pytest.approx(450.0)
    assert clamped is True

    target, clamped = clamp_target(
        600.0, current=500.0, working=500.0, svmax=3000.0,
        max_step_v=100.0, max_deviation_v=50.0,
    )
    assert target == pytest.approx(550.0)
    assert clamped is True

    target, clamped = clamp_target(
        520.0, current=500.0, working=500.0, svmax=3000.0,
        max_step_v=5.0, max_deviation_v=50.0,
    )
    assert target == pytest.approx(505.0)
    assert clamped is True

    target, clamped = clamp_target(
        502.0, current=500.0, working=500.0, svmax=3000.0,
        max_step_v=5.0, max_deviation_v=50.0,
    )
    assert target == pytest.approx(502.0)
    assert clamped is False


@pytest.mark.asyncio
async def test_env_correction_dry_run_logs_without_writing_hv():
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})
    controller, ps, monitor, saved, sensors, clock = _controller(
        "dry_run", _correction(), sensors=sensors
    )
    await controller.prepare()
    assert math.isnan(controller.env_values()[0])
    assert not controller.due()
    clock.advance(10.0)
    assert controller.due()
    rows = await controller.run_due()
    assert controller.env_values() == [22.0]
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "dry_run"
    assert row["dry_run"] is True
    assert row["applied"] is False
    assert row["v_raw"] == pytest.approx(520.0)
    assert row["v_target"] == pytest.approx(505.0)
    assert row["clamped"] is True
    assert row["vset_before"] == pytest.approx(500.0)
    assert row["vset_after"] == pytest.approx(500.0)
    assert json.loads(row["sensor_inputs_json"]) == {"T": 22.0}
    assert ps._vset[1] == pytest.approx(500.0)
    assert saved[(1, 0, 1)] == pytest.approx(500.0)
    monitor.poll()
    assert monitor.get_snapshot()["channels"][0]["vcorr"] == pytest.approx(505.0)
    assert controller.status_summary() == "ok"
    assert controller.last_status == {"TestDet": "dry_run"}


@pytest.mark.asyncio
async def test_env_correction_active_applies_step_and_updates_state():
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})
    controller, ps, monitor, saved, sensors, clock = _controller(
        "active", _correction(), sensors=sensors
    )
    await controller.prepare()
    clock.advance(10.0)
    rows = await controller.run_due()
    row = rows[0]
    assert row["status"] == "applied"
    assert row["applied"] is True
    assert row["v_target"] == pytest.approx(505.0)
    assert row["vset_after"] == pytest.approx(505.0)
    assert ps._vset[1] == pytest.approx(505.0)
    assert saved[(1, 0, 1)] == pytest.approx(505.0)

    clock.advance(10.0)
    rows = await controller.run_due()
    assert rows[0]["v_target"] == pytest.approx(510.0)
    assert ps._vset[1] == pytest.approx(510.0)
    assert saved[(1, 0, 1)] == pytest.approx(510.0)

    for expected in (515.0, 520.0):
        clock.advance(10.0)
        rows = await controller.run_due()
        assert rows[0]["status"] == "applied"
        assert rows[0]["v_target"] == pytest.approx(expected)
        assert ps._vset[1] == pytest.approx(expected)
        assert saved[(1, 0, 1)] == pytest.approx(expected)

    # At the target the next calculation falls inside the deadband.
    clock.advance(10.0)
    rows = await controller.run_due()
    assert rows[0]["status"] == "deadband"
    assert rows[0]["applied"] is False
    assert ps._vset[1] == pytest.approx(520.0)
    monitor.poll()
    assert monitor.get_snapshot()["channels"][0]["vcorr"] == pytest.approx(520.0)


@pytest.mark.asyncio
async def test_env_correction_stale_missing_and_formula_error_hold():
    sensors = FakeSensors()
    sensors.put(
        "lab-esp32-1",
        {"temperature": 22.0},
        timestamp=NOW - timedelta(seconds=301),
    )
    controller, ps, monitor, saved, sensors, clock = _controller(
        "active", _correction(), sensors=sensors
    )
    await controller.prepare()
    clock.advance(10.0)
    rows = await controller.run_due()
    assert rows[0]["status"] == "stale_sensor_hold"
    assert rows[0]["reason"] == "stale_sensor"
    assert rows[0]["applied"] is False
    assert ps._vset[1] == pytest.approx(500.0)
    assert controller.status_summary() == "stale_sensor_hold"

    sensors.put("lab-esp32-1", {"humidity": 40.0})
    clock.advance(10.0)
    rows = await controller.run_due()
    assert rows[0]["status"] == "stale_sensor_hold"
    assert rows[0]["reason"].startswith("missing_attribute")
    assert ps._vset[1] == pytest.approx(500.0)

    sensors.readings.clear()
    clock.advance(10.0)
    rows = await controller.run_due()
    assert rows[0]["status"] == "stale_sensor_hold"
    assert rows[0]["reason"] == "missing_sensor"

    div_correction = _correction(formula="V0 / (T - T0)", constants={"T0": 20.0})
    sensors.put("lab-esp32-1", {"temperature": 20.0})
    controller2, ps2, monitor2, saved2, _, clock2 = _controller(
        "active", div_correction, sensors=sensors
    )
    await controller2.prepare()
    clock2.advance(10.0)
    rows = await controller2.run_due()
    assert rows[0]["status"] == "formula_error"
    assert rows[0]["applied"] is False
    assert math.isnan(rows[0]["v_raw"])
    assert ps2._vset[1] == pytest.approx(500.0)
    assert saved2[(1, 0, 1)] == pytest.approx(500.0)
    assert controller2.status_summary() == "formula_error"


@pytest.mark.asyncio
async def test_env_correction_write_failure_holds_setpoint():
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})
    ps = _ready_ps(500.0)

    def fail_set_voltage(slot, channel, voltage):
        raise RuntimeError("PS write failed")

    ps.set_voltage = fail_set_voltage
    controller, ps, monitor, saved, sensors, clock = _controller(
        "active", _correction(), ps=ps, sensors=sensors
    )
    await controller.prepare()
    clock.advance(10.0)
    rows = await controller.run_due()
    assert rows[0]["status"] == "write_failed"
    assert rows[0]["applied"] is False
    assert "PS write failed" in rows[0]["reason"]
    assert saved[(1, 0, 1)] == pytest.approx(500.0)


@pytest.mark.asyncio
async def test_env_correction_disabled_mode_does_nothing():
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 30.0})
    controller, ps, monitor, saved, sensors, clock = _controller(
        "off", _correction(), sensors=sensors
    )
    await controller.prepare()
    clock.advance(1000.0)
    assert not controller.due()
    assert await controller.run_due() == []
    assert ps._vset[1] == pytest.approx(500.0)


@pytest.mark.asyncio
async def test_stable_run_active_correction_across_pause_resume_and_chunks():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(500.0, ramp_rate=50000.0)
        sensors = FakeSensors()
        sensors.put("lab-esp32-1", {"temperature": 22.0})
        correction = _correction(interval_seconds=0.01)
        experiment = Experiment(name="EnvRun")
        experiment.add_detector(
            DetectorRef(
                name="TestDet",
                working_values={"chA": 500.0},
                correction=correction,
            )
        )
        channel = CorrectionChannel(
            detector="TestDet",
            channel_id=11,
            channel_label="chA",
            ps_id=1,
            slot=0,
            channel=1,
            working_value=500.0,
            correction=correction,
        )
        broadcaster = FakeBroadcaster()
        scanner = StableRunScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: _DigitizerAdapter()},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            trigger_rate_hz=100.0,
            duration_s=None,
            chunk_duration_s=3600.0,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1000.0,
            autosave_interval_events=1,
            env_correction_mode="active",
            correction_channels=[channel],
            sensor_reader=sensors,
            now_fn=lambda: NOW,
            broadcaster=broadcaster,
            on_exit="keep",
        )

        run_task = asyncio.create_task(scanner.run())
        await _wait_for(
            lambda: scanner.writer is not None
            and scanner._saved_setpoints.get((1, 0, 1), 0.0) >= 510.0
        )
        assert ps.read_status(0, 1)["is_on"] is True
        assert scanner.writer is not None
        assert scanner.writer.adjustments
        assert broadcaster.events
        assert any(e["type"] == "hv_adjustment" for e in broadcaster.events)

        scanner.pause()
        await _wait_for(
            lambda: scanner.paused
            and scanner.writer is None
            and scanner.manifest is not None
            and scanner.manifest.data["status"] == "paused"
        )
        paused_setpoint = scanner._saved_setpoints[(1, 0, 1)]
        assert paused_setpoint == pytest.approx(510.0)
        assert ps.read_status(0, 1)["is_on"] is True
        assert ps._vset[1] == pytest.approx(510.0)

        sensors.put("lab-esp32-1", {"temperature": 24.0})
        scanner.resume()
        await _wait_for(
            lambda: scanner.writer is not None
            and scanner.writer.chunk_index >= 2
            and scanner._saved_setpoints.get((1, 0, 1), 0.0) > paused_setpoint
        )
        scanner.stop()
        await asyncio.wait_for(run_task, timeout=5.0)

        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "stopped"
        assert manifest["total_chunks"] >= 2
        assert manifest["total_adjustments"] >= 2
        assert manifest["env_correction"]["mode"] == "active"
        assert manifest["env_correction"]["detectors"]["TestDet"] in (
            "applied",
            "deadband",
        )
        assert scanner.chunk_paths and len(scanner.chunk_paths) >= 2

        found_adjustment = False
        found_env = False
        for path in scanner.chunk_paths:
            with uproot.open(path) as f:
                assert f["meta"].classname == "ROOT::RNTuple"
                meta = f["meta"].arrays()
                assert meta["run_parameters"][0]["env_correction_mode"] == "active"
                if "hv_adjustments" in f:
                    adjustments = f["hv_adjustments"].arrays()
                    statuses = [str(s) for s in adjustments["status"].to_list()]
                    if "applied" in statuses:
                        found_adjustment = True
                        idx = statuses.index("applied")
                        assert float(adjustments["vset_after"][idx]) > 500.0
                hv = f["hv_monitoring"]
                if hv.num_entries:
                    env = hv["env_values"].array().to_list()
                    if any(len(row) == 1 for row in env):
                        found_env = True
        assert found_adjustment
        assert found_env


@pytest.mark.asyncio
async def test_stable_run_task_passes_env_correction_mode_and_channels():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(500.0)
        sensors = FakeSensors()
        sensors.put("lab-esp32-1", {"temperature": 22.0})
        correction = _correction(interval_seconds=0.01)
        channel = CorrectionChannel(
            detector="TestDet",
            channel_id=11,
            channel_label="chA",
            ps_id=1,
            slot=0,
            channel=1,
            working_value=500.0,
            correction=correction,
        )
        ctx = TaskContext(
            task_fsm=TaskFSM(),
            resource_arbiter=ResourceArbiter(),
            workflow_run_id=4,
            task_run_id=4001,
            data_path=tmpdir,
            hardware_handles={
                "experiment": Experiment(name="TaskEnv"),
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {},
                "digitizers": {42: _DigitizerAdapter()},
                "correction_channels": [channel],
                "sensor_reader": sensors,
                "now_fn": lambda: NOW,
            },
        )
        task = StableRunTask(
            task_run_id=4001,
            params={
                "trigger_mode": "software",
                "trigger_rate_hz": 200.0,
                "duration_s": 0.2,
                "on_exit": "keep",
                "autosave_interval_events": 50,
                "env_correction_mode": "active",
            },
        )

        result = await task.execute(ctx)

        assert result["success"] is True
        assert ps.read_status(0, 1)["is_on"] is True
        assert ps._vset[1] > 500.0
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["env_correction"]["mode"] == "active"
        assert manifest["total_adjustments"] >= 1


def test_env_correction_mode_defaults_active_everywhere():
    assert StableRunParams().env_correction_mode == "active"
    assert UnifiedScanParams(voltage_points=[100.0]).env_correction_mode == "active"
    assert (
        ApplyDetectorStateParams(
            detector_names=["TestDet"], target_state="on"
        ).env_correction_mode
        == "active"
    )


@pytest.mark.asyncio
async def test_controller_commanded_change_bypasses_deadband_and_step():
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 30.0})
    controller, ps, monitor, saved, sensors, clock = _controller(
        "active", _correction(), sensors=sensors
    )
    await controller.prepare()
    resolved, rows = await controller.resolve_commanded({(1, 0, 1): 500.0})
    assert resolved[(1, 0, 1)] == pytest.approx(550.0)
    assert rows[0]["status"] == "applied"
    assert rows[0]["clamped"] is True
    assert rows[0]["v_target"] == pytest.approx(550.0)

    sensors.put("lab-esp32-1", {"temperature": 20.03})
    controller, ps, monitor, saved, sensors, clock = _controller(
        "active", _correction(deadband_v=0.5), sensors=sensors
    )
    await controller.prepare()
    resolved, rows = await controller.resolve_commanded({(1, 0, 1): 500.0})
    assert resolved[(1, 0, 1)] == pytest.approx(500.3)
    assert rows[0]["status"] == "applied"
    assert ps._vset[1] == pytest.approx(500.0)


@pytest.mark.asyncio
async def test_controller_commanded_change_stale_and_formula_error_use_v0():
    sensors = FakeSensors()
    sensors.put(
        "lab-esp32-1",
        {"temperature": 22.0},
        timestamp=NOW - timedelta(seconds=301),
    )
    controller, ps, monitor, saved, sensors, clock = _controller(
        "active", _correction(), sensors=sensors
    )
    await controller.prepare()
    resolved, rows = await controller.resolve_commanded({(1, 0, 1): 700.0})
    assert resolved[(1, 0, 1)] == pytest.approx(700.0)
    assert rows[0]["status"] == "stale_sensor_hold"
    assert rows[0]["reason"] == "stale_sensor"
    assert rows[0]["v_target"] == pytest.approx(700.0)
    assert math.isnan(rows[0]["v_raw"])

    sensors.put("lab-esp32-1", {"temperature": 20.0})
    correction = _correction(formula="V0 / (T - T0)", constants={"T0": 20.0})
    controller2, ps2, monitor2, saved2, _, clock2 = _controller(
        "active", correction, sensors=sensors
    )
    await controller2.prepare()
    resolved2, rows2 = await controller2.resolve_commanded({(1, 0, 1): 800.0})
    assert resolved2[(1, 0, 1)] == pytest.approx(800.0)
    assert rows2[0]["status"] == "formula_error"
    assert rows2[0]["v_target"] == pytest.approx(800.0)
    assert math.isnan(rows2[0]["v_raw"])


@pytest.mark.asyncio
async def test_scan_correction_on_point_change_and_in_point_drift():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        sensors = FakeSensors()
        sensors.put("lab-esp32-1", {"temperature": 22.0})
        clock = FakeClock()
        correction = _correction(
            interval_seconds=10.0,
            max_step_v=5.0,
            max_deviation_v=50.0,
            deadband_v=0.5,
        )
        channel = CorrectionChannel(
            detector="TestDet",
            channel_id=11,
            channel_label="chA",
            ps_id=1,
            slot=0,
            channel=1,
            working_value=500.0,
            correction=correction,
        )
        adapter = _DigitizerAdapter()
        triggers = {"n": 0}

        def on_trigger():
            triggers["n"] += 1
            if triggers["n"] == 2:
                clock.advance(10.0)
                sensors.put("lab-esp32-1", {"temperature": 23.0})

        adapter.on_trigger = on_trigger
        broadcaster = FakeBroadcaster()
        scanner = ExperimentScanner(
            experiment=Experiment(name="ScanEnv"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: adapter},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=4,
            hv_channels=[(1, 0, 1)],
            env_correction_mode="active",
            correction_channels=[channel],
            sensor_reader=sensors,
            now_fn=lambda: NOW,
            monotonic_fn=clock,
            broadcaster=broadcaster,
        )

        path = await scanner.run([500.0, 1500.0])

        with uproot.open(path) as f:
            assert "hv_adjustments" in f
            rows = f["hv_adjustments"].arrays()
            assert [str(s) for s in rows["status"].to_list()] == [
                "applied",
                "applied",
                "applied",
            ]
            assert rows["v_target"].to_list() == pytest.approx([520.0, 525.0, 1530.0])
            assert rows["v_working"].to_list() == pytest.approx([500.0, 500.0, 1500.0])
        assert ps._vset[1] == pytest.approx(1530.0)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["total_adjustments"] == 3
        assert manifest["env_correction"]["mode"] == "active"
        assert manifest["env_correction"]["detectors"]["TestDet"] == "applied"
        adjustment_events = [
            event for event in broadcaster.events if event.get("type") == "hv_adjustment"
        ]
        assert len(adjustment_events) == 3


@pytest.mark.asyncio
async def test_scan_commanded_change_stale_sensor_applies_raw_v0():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        sensors = FakeSensors()
        sensors.put(
            "lab-esp32-1",
            {"temperature": 22.0},
            timestamp=NOW - timedelta(seconds=301),
        )
        correction = _correction(interval_seconds=10.0)
        channel = CorrectionChannel(
            detector="TestDet",
            channel_id=11,
            channel_label="chA",
            ps_id=1,
            slot=0,
            channel=1,
            working_value=500.0,
            correction=correction,
        )
        scanner = ExperimentScanner(
            experiment=Experiment(name="ScanStale"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: _DigitizerAdapter()},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=2,
            hv_channels=[(1, 0, 1)],
            env_correction_mode="active",
            correction_channels=[channel],
            sensor_reader=sensors,
            now_fn=lambda: NOW,
        )

        path = await scanner.run([500.0])

        assert ps._vset[1] == pytest.approx(500.0)
        with uproot.open(path) as f:
            rows = f["hv_adjustments"].arrays()
            assert [str(s) for s in rows["status"].to_list()] == ["stale_sensor_hold"]
            assert rows["v_target"].to_list() == pytest.approx([500.0])
            assert rows["applied"].to_list() == [False]
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["env_correction"]["status"] == "stale_sensor_hold"


@pytest.mark.asyncio
async def test_unified_scan_task_applies_default_active_correction():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        sensors = FakeSensors()
        sensors.put("lab-esp32-1", {"temperature": 22.0})
        correction = _correction(interval_seconds=100.0)
        channel = CorrectionChannel(
            detector="TestDet",
            channel_id=11,
            channel_label="chA",
            ps_id=1,
            slot=0,
            channel=1,
            working_value=500.0,
            correction=correction,
        )
        ctx = TaskContext(
            task_fsm=TaskFSM(),
            resource_arbiter=ResourceArbiter(),
            workflow_run_id=5,
            task_run_id=5001,
            data_path=tmpdir,
            hardware_handles={
                "experiment": Experiment(name="TaskScanEnv"),
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {},
                "digitizers": {42: _DigitizerAdapter()},
                "correction_channels": [channel],
                "sensor_reader": sensors,
                "now_fn": lambda: NOW,
            },
        )
        task = UnifiedScanTask(
            task_run_id=5001,
            params={
                "voltage_points": [500.0],
                "trigger_mode": "software",
                "triggers_per_point": 2,
            },
        )

        result = await task.execute(ctx)

        assert result["success"] is True
        assert ps._vset[1] == pytest.approx(520.0)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["env_correction"]["mode"] == "active"
        assert manifest["total_adjustments"] >= 1
        with uproot.open(Path(tmpdir) / "scan_005001.root") as f:
            assert "hv_adjustments" in f


class _FakeQueryResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _FakeDBSession:
    def __init__(self, detector, channels):
        self.detector = detector
        self.channels = channels

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def exec(self, statement):
        if "detector_channel" in str(statement):
            return _FakeQueryResult(self.channels)
        return _FakeQueryResult([self.detector])

    def get(self, model, ident):
        return None


def _apply_state_setup():
    detector = SimpleNamespace(id=1, name="TestDet")
    channels = [
        SimpleNamespace(
            id=11,
            detector_id=1,
            power_supply_id=1,
            slot=0,
            channel=1,
            kind="hv",
            label="chA",
            standby_value=10.0,
            working_value=500.0,
            unit="V",
        ),
        SimpleNamespace(
            id=12,
            detector_id=1,
            power_supply_id=1,
            slot=0,
            channel=2,
            kind="lv",
            label="lvA",
            standby_value=5.0,
            working_value=12.0,
            unit="V",
        ),
    ]
    experiment = Experiment(name="ApplyEnv")
    experiment.add_detector(
        DetectorRef(
            name="TestDet",
            working_values={"chA": 500.0, "lvA": 12.0},
            correction=_correction(interval_seconds=100.0),
        )
    )
    return detector, channels, experiment


@pytest.mark.asyncio
async def test_apply_state_on_corrects_hv_only_and_never_lv(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})
    broadcaster = FakeBroadcaster()
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6001,
        data_path="/tmp",
        broadcaster=broadcaster,
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
            "sensor_reader": sensors,
            "now_fn": lambda: NOW,
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6001,
        params={"detector_names": ["TestDet"], "target_state": "on"},
    )

    result = await task.execute(ctx)

    assert result["success"] is True
    assert ps._vset[1] == pytest.approx(520.0)
    assert ps._vset[2] == pytest.approx(12.0)
    events = [e for e in broadcaster.events if e.get("type") == "hv_adjustment"]
    assert len(events) == 1
    assert events[0]["status"] == "applied"
    assert events[0]["v_working"] == pytest.approx(500.0)
    assert events[0]["v_target"] == pytest.approx(520.0)


@pytest.mark.asyncio
async def test_apply_state_on_stale_commanded_uses_raw_v0(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    sensors = FakeSensors()
    sensors.put(
        "lab-esp32-1",
        {"temperature": 22.0},
        timestamp=NOW - timedelta(seconds=301),
    )
    broadcaster = FakeBroadcaster()
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6002,
        data_path="/tmp",
        broadcaster=broadcaster,
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
            "sensor_reader": sensors,
            "now_fn": lambda: NOW,
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6002,
        params={"detector_names": ["TestDet"], "target_state": "on"},
    )

    result = await task.execute(ctx)

    assert result["success"] is True
    assert ps._vset[1] == pytest.approx(500.0)
    assert ps._vset[2] == pytest.approx(12.0)
    events = [e for e in broadcaster.events if e.get("type") == "hv_adjustment"]
    assert len(events) == 1
    assert events[0]["status"] == "stale_sensor_hold"
    assert events[0]["v_target"] == pytest.approx(500.0)


@pytest.mark.asyncio
async def test_apply_state_standby_does_not_apply_correction(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})
    broadcaster = FakeBroadcaster()
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6003,
        data_path="/tmp",
        broadcaster=broadcaster,
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
            "sensor_reader": sensors,
            "now_fn": lambda: NOW,
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6003,
        params={"detector_names": ["TestDet"], "target_state": "standby"},
    )

    result = await task.execute(ctx)

    assert result["success"] is True
    assert ps._vset[1] == pytest.approx(10.0)
    assert ps._vset[2] == pytest.approx(5.0)
    assert not [e for e in broadcaster.events if e.get("type") == "hv_adjustment"]


class _SessionPS(SimCaenPS):
    """Simulated PS with a CAEN-like device handle to track sessions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.device = None
        self.connect_calls = 0
        self.disconnect_calls = 0

    def connect(self):
        self.connect_calls += 1
        self.device = object()
        return True

    def disconnect(self):
        self.disconnect_calls += 1
        self.device = None


def test_ps_session_reuses_open_connection():
    ps = _SessionPS(n_channels=8)
    with ps_session(ps):
        assert ps.connect_calls == 1
        with ps_session(ps):
            assert ps.connect_calls == 1
        assert ps.disconnect_calls == 0
    assert ps.disconnect_calls == 1
    assert ps.device is None


@pytest.mark.asyncio
async def test_apply_state_holds_one_session_per_power_supply(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _SessionPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6004,
        data_path="/tmp",
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
            "sensor_reader": sensors,
            "now_fn": lambda: NOW,
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6004,
        params={"detector_names": ["TestDet"], "target_state": "on"},
    )

    result = await task.execute(ctx)

    assert result["success"] is True, result
    assert ps.connect_calls == 1
    assert ps.disconnect_calls == 1
    assert ps._vset[1] == pytest.approx(520.0)


class _RampTripPS(SimCaenPS):
    def read_status(self, slot, channel):
        idx = slot * 8 + channel
        if self._vset[idx] >= 400.0 and not self._tripped[idx]:
            self.inject_trip(slot, channel)
        return super().read_status(slot, channel)


@pytest.mark.asyncio
async def test_apply_state_ramp_trip_fails(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _RampTripPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6005,
        data_path="/tmp",
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6005,
        params={"detector_names": ["TestDet"], "target_state": "on"},
    )

    result = await task.execute(ctx)

    assert result["success"] is False
    assert result.get("tripped") is True
    assert "tripped" in result["error"]


class _FlakyPS(SimCaenPS):
    """Raises one transient CAEN error while the powered channel ramps."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._failed = False

    def read_status(self, slot, channel):
        idx = slot * 8 + channel
        if self._is_on[idx] and not self._failed and self._vset[idx] >= 400.0:
            self._failed = True
            raise hv.Error(
                "transient", hv.Error.Code.COMMUNICATIONERROR.value, "CAENHV_GetChParam"
            )
        return super().read_status(slot, channel)


@pytest.mark.asyncio
async def test_apply_state_retries_transient_caen_error(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _FlakyPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6006,
        data_path="/tmp",
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6006,
        params={"detector_names": ["TestDet"], "target_state": "on"},
    )

    result = await task.execute(ctx)

    assert result["success"] is True, result
    assert ps._failed is True


class _LazyPowerPS(SimCaenPS):
    """Reports is_on=False until Pw is explicitly commanded."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.power_on_calls = 0

    def read_status(self, slot, channel):
        status = super().read_status(slot, channel)
        if self.power_on_calls == 0:
            status["is_on"] = False
        return status

    def power_on(self, slot, channel):
        self.power_on_calls += 1
        super().power_on(slot, channel)


class _StuckOffPS(SimCaenPS):
    """Pw never asserts, no matter how often it is commanded."""

    def power_on(self, slot, channel):
        pass


@pytest.mark.asyncio
async def test_apply_state_powers_on_before_ramping(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _LazyPowerPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6007,
        data_path="/tmp",
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6007,
        params={"detector_names": ["TestDet"], "target_state": "standby"},
    )

    result = await task.execute(ctx)

    assert result["success"] is True, result
    assert ps.power_on_calls >= 1
    assert ps.read_status(0, 1)["is_on"] is True


@pytest.mark.asyncio
async def test_apply_state_reports_channel_that_never_powers_on(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _StuckOffPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6008,
        data_path="/tmp",
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
        },
    )
    task = ApplyDetectorStateTask(
        task_run_id=6008,
        params={"detector_names": ["TestDet"], "target_state": "standby"},
    )

    result = await task.execute(ctx)

    assert result["success"] is False
    assert "did not power on" in result["error"]


@pytest.mark.asyncio
async def test_stable_run_on_exit_standby_keeps_power_on(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ps.set_voltage(0, 1, 500.0)
    ps.power_on(0, 1)
    ps.set_voltage(0, 2, 12.0)
    ps.power_on(0, 2)

    with tempfile.TemporaryDirectory() as tmpdir:
        scanner = StableRunScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: _DigitizerAdapter()},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            trigger_rate_hz=100.0,
            run_id=8,
            max_events=4,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1000.0,
            autosave_interval_events=1,
            env_correction_mode="off",
            on_exit="standby",
        )

        await scanner.run()

        # standby = low voltage with power still on, never a power-off.
        assert ps._vset[1] == pytest.approx(10.0)
        assert ps._vset[2] == pytest.approx(5.0)
        assert ps.read_status(0, 1)["is_on"] is True
        assert ps.read_status(0, 2)["is_on"] is True

        progress = scanner.progress()
        assert progress["kind"] == "stable_run"
        assert progress["events"] == 4
        assert progress["chunks"] >= 1
        assert progress["remaining_s"] is None


class _StuckRampPS(SimCaenPS):
    """Simulated supply whose ramping bit never clears."""

    def read_status(self, slot, channel):
        status = super().read_status(slot, channel)
        status["ramping_down"] = True
        return status


@pytest.mark.asyncio
async def test_stable_run_exit_ramp_is_bounded_and_progress_freezes(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _StuckRampPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ps.set_voltage(0, 1, 500.0)
    ps.power_on(0, 1)
    # Channel 2 stays powered off: the standby ramp must not wait for it.

    with tempfile.TemporaryDirectory() as tmpdir:
        scanner = StableRunScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: _DigitizerAdapter()},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            trigger_rate_hz=100.0,
            run_id=9,
            max_events=4,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1000.0,
            autosave_interval_events=1,
            env_correction_mode="off",
            on_exit="standby",
        )

        started = time.monotonic()
        await scanner.run()
        # A stuck ramping bit must not hold the task for the 300 s default.
        assert time.monotonic() - started < 15

        first = scanner.progress()["elapsed_s"]
        await asyncio.sleep(0.05)
        assert scanner.progress()["elapsed_s"] == first


@pytest.mark.asyncio
async def test_settle_wait_matches_detector_tolerance():
    from .safety import _wait_channels_settled

    class _PS:
        def read_status(self, slot, channel):
            return {"is_on": True}

        def read_voltage(self, slot, channel):
            return 504.0

    channel = SimpleNamespace(
        power_supply_id=1, slot=0, channel=0, standby_value=500.0
    )
    started = time.monotonic()
    await _wait_channels_settled(_PS(), [channel], "standby", timeout=10.0)
    # 4 V off at a 500 V target is within the detector-display tolerance.
    assert time.monotonic() - started < 2


class _OffsetStuckPS(SimCaenPS):
    """Simulated supply with a regulation offset and a stuck ramping bit."""

    def read_status(self, slot, channel):
        status = super().read_status(slot, channel)
        status["ramping_down"] = True
        return status

    def read_voltage(self, slot, channel):
        return super().read_voltage(slot, channel) + 0.5


@pytest.mark.asyncio
async def test_apply_state_already_at_target_completes(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = _OffsetStuckPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ps.set_voltage(0, 1, 500.0)
    ps.power_on(0, 1)
    ps.set_voltage(0, 2, 12.0)
    ps.power_on(0, 2)
    ctx = TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6010,
        data_path="/tmp",
        hardware_handles={"experiment": experiment, "ps_interfaces": {1: ps}},
    )
    task = ApplyDetectorStateTask(
        task_run_id=6010,
        params={
            "detector_names": ["TestDet"],
            "target_state": "on",
            "ramp_timeout_seconds": 2,
        },
    )

    started = time.monotonic()
    result = await task.execute(ctx)

    assert result["success"] is True
    assert time.monotonic() - started < 5


@pytest.mark.asyncio
async def test_apply_state_stop_interrupts_ramp_wait(monkeypatch):
    detector, channels, experiment = _apply_state_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    ps.set_voltage(0, 1, 500.0)
    ps.power_on(0, 1)
    ps.set_voltage(0, 2, 12.0)
    ps.power_on(0, 2)
    # VMon never reaches the target, so the ramp wait would run to timeout.
    reads = 0

    def _never_reaches(slot, channel):
        nonlocal reads
        reads += 1
        return 0.0

    ps.read_voltage = _never_reaches
    fsm = TaskFSM()
    ctx = TaskContext(
        task_fsm=fsm,
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=6011,
        data_path="/tmp",
        hardware_handles={"experiment": experiment, "ps_interfaces": {1: ps}},
    )
    task = ApplyDetectorStateTask(
        task_run_id=6011,
        params={
            "detector_names": ["TestDet"],
            "target_state": "on",
            "ramp_timeout_seconds": 30,
        },
    )

    run = asyncio.create_task(task.execute(ctx))
    while reads == 0:
        await asyncio.sleep(0.01)
    fsm.stop()

    result = await asyncio.wait_for(run, timeout=5)
    assert result["success"] is False
    assert result["stopped"] is True


class _FakeNotifier:
    def __init__(self):
        self.calls = []

    async def notify(self, experiment_id, category, subject, message):
        self.calls.append((experiment_id, category, subject, message))
        return True


@pytest.mark.asyncio
async def test_adjustment_warning_notifies():
    notifier = _FakeNotifier()
    with tempfile.TemporaryDirectory() as tmpdir:
        scanner = StableRunScanner(
            experiment=Experiment(name="NotifyExp"),
            ps_interfaces={},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            run_id=1,
            experiment_id=5,
            notifier=notifier,
        )
        await scanner._record_adjustment_rows(
            [
                {
                    "status": "stale_sensor_hold",
                    "detector": "TestDet",
                    "sensor_inputs_json": "{}",
                }
            ]
        )
        await scanner._record_adjustment_rows(
            [{"status": "applied", "detector": "TestDet", "sensor_inputs_json": "{}"}]
        )

    # Only the warning row notifies.
    assert len(notifier.calls) == 1
    assert notifier.calls[0][0] == 5


def _two_hv_setup():
    detector = SimpleNamespace(id=1, name="TestDet")
    channels = [
        SimpleNamespace(
            id=11, detector_id=1, power_supply_id=1, slot=0, channel=1,
            kind="hv", label="chA", standby_value=10.0, working_value=500.0, unit="V",
        ),
        SimpleNamespace(
            id=12, detector_id=1, power_supply_id=1, slot=0, channel=2,
            kind="hv", label="chB", standby_value=10.0, working_value=600.0, unit="V",
        ),
    ]
    experiment = Experiment(name="TwoHV")
    experiment.add_detector(DetectorRef(name="TestDet"))
    return detector, channels, experiment


def _unified_ctx(experiment, ps, tmpdir):
    return TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=7,
        task_run_id=7001,
        data_path=tmpdir,
        hardware_handles={
            "experiment": experiment,
            "ps_interfaces": {1: ps},
            "hv_channels": [(1, 0, 1), (1, 0, 2)],
            "vme_modules": {},
            "digitizers": {},
        },
    )


@pytest.mark.asyncio
async def test_unified_scan_per_channel_points(monkeypatch):
    detector, channels, experiment = _two_hv_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        task = UnifiedScanTask(
            task_run_id=7001,
            params={
                "channel_points": [
                    {"detector": "TestDet", "channel": "chA", "points": [100.0, 300.0]},
                    {"detector": "TestDet", "channel": "chB", "points": [400.0, 200.0]},
                ],
                "trigger_mode": "software",
                "triggers_per_point": 1,
                "env_correction_mode": "off",
            },
        )
        result = await task.execute(_unified_ctx(experiment, ps, tmpdir))

    assert result["success"] is True
    assert ps._vset[1] == pytest.approx(300.0)
    assert ps._vset[2] == pytest.approx(200.0)


@pytest.mark.asyncio
async def test_unified_scan_unknown_channel_rejected_before_hv(monkeypatch):
    detector, channels, experiment = _two_hv_setup()
    monkeypatch.setattr(
        "daq.core.db.get_session",
        lambda: _FakeDBSession(detector, channels),
    )
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        task = UnifiedScanTask(
            task_run_id=7002,
            params={
                "channel_points": [
                    {"detector": "TestDet", "channel": "nope", "points": [100.0]},
                ],
                "trigger_mode": "software",
                "triggers_per_point": 1,
                "env_correction_mode": "off",
            },
        )
        result = await task.execute(_unified_ctx(experiment, ps, tmpdir))

    assert result["success"] is False
    assert "unknown HV channel" in result["error"]
    assert ps._vset[1] == pytest.approx(0.0)


def test_unified_scan_params_reject_both_modes_and_mismatch():
    with pytest.raises(Exception, match="not both"):
        UnifiedScanParams(
            voltage_points=[100.0],
            channel_points=[{"detector": "D", "channel": "c", "points": [1.0]}],
        )
    with pytest.raises(Exception, match="same length"):
        UnifiedScanParams(
            channel_points=[
                {"detector": "D", "channel": "a", "points": [1.0]},
                {"detector": "D", "channel": "b", "points": [1.0, 2.0]},
            ]
        )
    with pytest.raises(Exception, match="needs voltage_points"):
        UnifiedScanParams()
    assert UnifiedScanParams(voltage_points=[100.0]).trigger_rate_hz is None
    assert (
        UnifiedScanParams(
            voltage_points=[100.0],
            trigger_mode="software",
            trigger_rate_hz=10.0,
        ).trigger_rate_hz
        == 10.0
    )
    with pytest.raises(Exception):
        UnifiedScanParams(voltage_points=[100.0], trigger_rate_hz=0)
