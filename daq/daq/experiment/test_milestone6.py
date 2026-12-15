"""Tests for Milestone 6: calibration tasks and artifacts (simulated hardware only)."""

import asyncio
import json
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import uproot
from pydantic import ValidationError

from .arbiter import ResourceArbiter
from .calibration import find_iv_knee, review_artifact, write_artifact
from .dsl import DetectorRef, EnvCorrection, Experiment
from .env_correction import SensorReading
from .fsm import ExperimentState, TaskFSM, TaskState
from .orchestrator import WorkflowOrchestrator
from .tasks import TaskContext, get_task_registry
from .tasks.apply_calibration import ApplyCalibrationParams, ApplyCalibrationTask
from .tasks.hv_optimization import HVOptimizationParams, HVOptimizationTask, voltage_points
from .tasks.pedestal_calibration import PedestalCalibrationParams, PedestalCalibrationTask
from ..hardware.sim_power import SimCaenPS
from ..hardware.vme.sim import SimV965

NOW = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)


class FakeSensors:
    def __init__(self):
        self.readings = {}

    def put(self, name, data, timestamp=NOW):
        self.readings[name] = SensorReading(name, timestamp, data)

    def __call__(self, names):
        return {n: self.readings[n] for n in names if n in self.readings}


class FakeBroadcaster:
    def __init__(self):
        self.events = []

    async def broadcast(self, data):
        self.events.append(data)


class _FakeQueryResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class FakeSession:
    def __init__(self, detector, channels):
        self.detector = detector
        self.channels = list(channels)
        self.committed = False
        self.rolled_back = False
        self.added = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def exec(self, statement):
        if "detector_channel" in str(statement):
            return _FakeQueryResult(self.channels)
        return _FakeQueryResult([self.detector])

    def get(self, model, ident):
        if getattr(model, "__tablename__", "") == "detector_channel":
            return next((c for c in self.channels if c.id == ident), None)
        return None

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def _detector_and_channels(working=500.0, standby=10.0):
    detector = SimpleNamespace(id=1, name="TestDet")
    channels = [
        SimpleNamespace(
            id=11, detector_id=1, power_supply_id=1, slot=0, channel=1,
            kind="hv", label="chA", standby_value=standby, working_value=working, unit="V",
        )
    ]
    return detector, channels


def _correction():
    return EnvCorrection(
        sensor="lab-esp32-1",
        params={"T": "temperature"},
        formula="V0 + (T - T0) * 10",
        constants={"T0": 20.0},
        deadband_v=0.5,
        max_step_v=5.0,
        max_deviation_v=50.0,
        max_sensor_age_seconds=300.0,
        interval_seconds=100.0,
    )


def _experiment(correction=None):
    experiment = Experiment(name="CalibExp")
    experiment.add_detector(
        DetectorRef(name="TestDet", working_values={"chA": 500.0}, correction=correction)
    )
    return experiment


def _ctx(tmpdir, task_run_id, handles, broadcaster=None):
    return TaskContext(
        task_fsm=TaskFSM(),
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=6,
        task_run_id=task_run_id,
        data_path=tmpdir,
        broadcaster=broadcaster or FakeBroadcaster(),
        hardware_handles=handles,
    )


def _hv_params(**overrides):
    params = {
        "detector": "TestDet",
        "v_start": 0.0,
        "v_stop": 1500.0,
        "v_step": 250.0,
        "samples_per_point": 2,
        "sample_interval_seconds": 0.0,
        "relaxation_wait_seconds": 0.0,
        "ramp_timeout_seconds": 30.0,
    }
    params.update(overrides)
    return params


def _powered_ps(svmax=3000.0, cls=SimCaenPS):
    ps = cls(n_channels=8, svmax=svmax, ramp_rate=50000.0)
    ps.power_on(0, 1)
    return ps


# -- unit: knee finder / params / registry --------------------------


def test_find_iv_knee_piecewise_linear():
    voltages = [float(v) for v in range(0, 1601, 100)]
    currents = [0.001 + 0.0001 * v if v < 800 else 0.081 + 0.002 * (v - 800) for v in voltages]
    result = find_iv_knee(voltages, currents)
    assert result["status"] == "ok"
    assert result["knee_voltage"] == pytest.approx(800.0, abs=60.0)


def test_find_iv_knee_insufficient_and_flat():
    assert find_iv_knee([0.0, 100.0], [0.001, 0.002])["status"] == "insufficient_data"
    flat = find_iv_knee([float(v) for v in range(0, 1001, 100)], [0.001] * 11)
    assert flat["status"] == "no_knee"
    assert flat["knee_voltage"] is None


def test_voltage_points_and_param_defaults():
    assert voltage_points(0, 1000, 250) == [0.0, 250.0, 500.0, 750.0, 1000.0]
    assert voltage_points(1000, 0, 250) == [1000.0, 750.0, 500.0, 250.0, 0.0]
    hv = HVOptimizationParams(detector="d", v_start=0, v_stop=100, v_step=10)
    assert hv.env_correction_mode == "active"
    assert hv.on_exit == "standby"
    assert hv.samples_per_point == 30
    assert hv.auto_power_on is False
    ped = PedestalCalibrationParams()
    assert ped.n_triggers == 1000
    assert ped.trigger_mode == "software"
    with pytest.raises(ValidationError):
        ApplyCalibrationParams(artifact_path="x.json", action="maybe")


def test_calibration_tasks_registered():
    names = get_task_registry().list()
    assert {"pedestal_calibration", "hv_optimization", "apply_calibration"} <= set(names)


# -- hv_optimization -------------------------------------------------


@pytest.mark.asyncio
async def test_hv_optimization_sweep_proposes_knee_and_exits_standby(monkeypatch):
    detector, channels = _detector_and_channels()
    session = FakeSession(detector, channels)
    monkeypatch.setattr("daq.core.db.get_session", lambda: session)
    ps = _powered_ps()
    broadcaster = FakeBroadcaster()
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(tmpdir, 7001, {"experiment": _experiment(), "ps_interfaces": {1: ps}}, broadcaster)
        task = HVOptimizationTask(task_run_id=7001, params=_hv_params())
        result = await task.execute(ctx)

        assert result["success"] is True, result
        assert ctx.task_fsm.state == TaskState.FINISHED
        assert ps._vset[1] == pytest.approx(10.0)  # standby on exit
        assert ps.read_status(0, 1)["is_on"] is True

        root_path = Path(result["data_path"])
        with uproot.open(root_path) as f:
            assert f["iv_scan"].num_entries == 7 * 2
            assert f["meta"].classname == "ROOT::RNTuple"

        artifact = json.loads(Path(result["artifact_path"]).read_text())
        assert artifact["kind"] == "hv_iv_knee"
        assert artifact["status"] == "proposed"
        assert artifact["detector_name"] == "TestDet"
        assert len(artifact["proposed_changes"]) == 1
        change = artifact["proposed_changes"][0]
        assert change["channel_id"] == 11
        assert change["old_working_value"] == pytest.approx(500.0)
        assert change["new_working_value"] == pytest.approx(800.0, abs=300.0)

        events = [e for e in broadcaster.events if e.get("type") == "calibration_proposed"]
        assert len(events) == 1
        assert events[0]["kind"] == "hv_iv_knee"


@pytest.mark.asyncio
async def test_hv_optimization_rejects_svmax_before_touching_hardware(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = _powered_ps(svmax=1000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(tmpdir, 7002, {"experiment": _experiment(), "ps_interfaces": {1: ps}})
        task = HVOptimizationTask(task_run_id=7002, params=_hv_params())
        result = await task.execute(ctx)

        assert result["success"] is False
        assert "SVMax" in result["error"]
        assert ps._vset[1] == pytest.approx(0.0)  # never commanded
        assert not Path(result["artifact_path"]).exists() if "artifact_path" in result else True
        assert not list(Path(tmpdir).glob("calibration_artifact_*.json"))


@pytest.mark.asyncio
async def test_hv_optimization_refuses_powered_off_channels(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)  # off
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(tmpdir, 7003, {"experiment": _experiment(), "ps_interfaces": {1: ps}})
        task = HVOptimizationTask(task_run_id=7003, params=_hv_params())
        result = await task.execute(ctx)
        assert result["success"] is False
        assert "powered off" in result["error"]
        assert ps._vset[1] == pytest.approx(0.0)

        # auto_power_on opts in explicitly.
        ps2 = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        ctx2 = _ctx(tmpdir, 7004, {"experiment": _experiment(), "ps_interfaces": {1: ps2}})
        task2 = HVOptimizationTask(task_run_id=7004, params=_hv_params(auto_power_on=True))
        result2 = await task2.execute(ctx2)
        assert result2["success"] is True, result2
        assert ps2.read_status(0, 1)["is_on"] is True


class _TrippingPS(SimCaenPS):
    def read_status(self, slot, channel):
        if self._vset[slot * 8 + channel] >= 1000.0 and not self._tripped[slot * 8 + channel]:
            self.inject_trip(slot, channel)
        return super().read_status(slot, channel)


@pytest.mark.asyncio
async def test_hv_optimization_trip_ramps_to_standby_and_fails(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = _powered_ps(cls=_TrippingPS)
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(tmpdir, 7005, {"experiment": _experiment(), "ps_interfaces": {1: ps}})
        task = HVOptimizationTask(task_run_id=7005, params=_hv_params())
        result = await task.execute(ctx)

        assert result["success"] is False
        assert result["tripped"] is True
        assert ctx.task_fsm.state == TaskState.TRIPPED
        assert ps._vset[1] == pytest.approx(10.0)  # standby after trip
        assert not list(Path(tmpdir).glob("calibration_artifact_*.json"))


@pytest.mark.asyncio
async def test_hv_optimization_on_exit_off(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = _powered_ps()
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(tmpdir, 7006, {"experiment": _experiment(), "ps_interfaces": {1: ps}})
        task = HVOptimizationTask(task_run_id=7006, params=_hv_params(on_exit="off"))
        result = await task.execute(ctx)
        assert result["success"] is True, result
        assert ps._vset[1] == pytest.approx(0.0)
        assert ps.read_status(0, 1)["is_on"] is False


@pytest.mark.asyncio
async def test_hv_optimization_applies_env_correction_to_commanded_points(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = _powered_ps()
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0})  # +20 V correction
    broadcaster = FakeBroadcaster()
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(
            tmpdir, 7007,
            {
                "experiment": _experiment(_correction()),
                "ps_interfaces": {1: ps},
                "sensor_reader": sensors,
                "now_fn": lambda: NOW,
            },
            broadcaster,
        )
        task = HVOptimizationTask(task_run_id=7007, params=_hv_params(v_start=500.0, v_stop=1000.0, v_step=100.0, samples_per_point=1))
        result = await task.execute(ctx)

        assert result["success"] is True, result
        with uproot.open(result["data_path"]) as f:
            rows = f["iv_scan"].arrays()
            assert float(rows["v_set"][0]) == pytest.approx(520.0)
            assert float(rows["v_commanded"][0]) == pytest.approx(500.0)
            adjustments = f["hv_adjustments"].arrays()
            assert [str(s) for s in adjustments["status"].to_list()] == ["applied"] * 6
        events = [e for e in broadcaster.events if e.get("type") == "hv_adjustment"]
        assert len(events) == 6


@pytest.mark.asyncio
async def test_hv_optimization_stale_sensor_uses_raw_commanded_voltage(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = _powered_ps()
    sensors = FakeSensors()
    sensors.put("lab-esp32-1", {"temperature": 22.0}, timestamp=NOW - timedelta(seconds=301))
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(
            tmpdir, 7008,
            {
                "experiment": _experiment(_correction()),
                "ps_interfaces": {1: ps},
                "sensor_reader": sensors,
                "now_fn": lambda: NOW,
            },
        )
        task = HVOptimizationTask(task_run_id=7008, params=_hv_params(v_start=500.0, v_stop=600.0, v_step=100.0, samples_per_point=1))
        result = await task.execute(ctx)

        assert result["success"] is True, result
        with uproot.open(result["data_path"]) as f:
            rows = f["iv_scan"].arrays()
            assert float(rows["v_set"][0]) == pytest.approx(500.0)
            adjustments = f["hv_adjustments"].arrays()
            assert [str(s) for s in adjustments["status"].to_list()] == ["stale_sensor_hold", "stale_sensor_hold"]


# -- pedestal_calibration --------------------------------------------


class FakeQDC:
    model = "V965"
    n_channels = 4

    def __init__(self):
        self.triggers = 0

    def trigger(self):
        self.triggers += 1

    def read_events(self):
        hits = [
            SimpleNamespace(channel=0, adc=100, high_range=True),
            SimpleNamespace(channel=1, adc=0 if self.triggers % 2 else 1000, high_range=True),
            SimpleNamespace(channel=2, adc=50, high_range=False),
            SimpleNamespace(channel=3, adc=200, high_range=True),
        ]
        return [SimpleNamespace(hits=hits)]


class FakeDigitizer:
    def __init__(self):
        self.opened = False
        self.closed = False

    async def open(self):
        self.opened = True

    async def close(self):
        self.closed = True

    async def configure(self, config):
        pass

    async def begin_point(self, *args):
        pass

    async def end_point(self):
        pass

    async def send_sw_trigger(self):
        pass

    async def read_event(self):
        return [np.ones(4), np.full(4, 2.0)]

    @property
    def enabled_channels(self):
        return [5, 7]


@pytest.mark.asyncio
async def test_pedestal_calibration_stats_noisy_flag_and_artifact():
    qdc = FakeQDC()
    dig = FakeDigitizer()
    broadcaster = FakeBroadcaster()
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(
            tmpdir, 7101,
            {
                "experiment": Experiment(name="PedExp"),
                "vme_modules": {(0, 0x32000000): qdc},
                "digitizers": {42: dig},
            },
            broadcaster,
        )
        task = PedestalCalibrationTask(task_run_id=7101, params={"n_triggers": 10})
        result = await task.execute(ctx)

        assert result["success"] is True, result
        assert qdc.triggers == 10
        with uproot.open(result["data_path"]) as f:
            assert f["events"].num_entries == 10
            stats = f["pedestal_stats"].arrays()
            rows = list(zip(
                [str(s) for s in stats["source"].to_list()],
                stats["channel"].to_list(),
                stats["range"].to_list(),
                stats["mean"].to_list(),
                stats["rms"].to_list(),
                stats["noisy"].to_list(),
            ))
        by_key = {(src, ch, rng): (mean, rms, noisy) for src, ch, rng, mean, rms, noisy in rows if src == "vme_32000000"}
        assert by_key[("vme_32000000", 0, "high")][0] == pytest.approx(100.0)
        assert by_key[("vme_32000000", 1, "high")][2] is True
        assert by_key[("vme_32000000", 0, "high")][2] is False
        assert by_key[("vme_32000000", 2, "low")][0] == pytest.approx(50.0)

        artifact = json.loads(Path(result["artifact_path"]).read_text())
        assert artifact["kind"] == "pedestal"
        assert artifact["status"] == "proposed"
        assert artifact["proposed_changes"] == []
        assert artifact["metrics"]["n_triggers"] == 10
        assert artifact["metrics"]["n_noisy"] >= 1
        events = [e for e in broadcaster.events if e.get("type") == "calibration_proposed"]
        assert len(events) == 1
        assert dig.closed is True


@pytest.mark.asyncio
async def test_pedestal_calibration_with_simulated_v965():
    sim = SimV965(base_address=0x32000000, n_channels=16)
    sim.set_hit_probability(1.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        ctx = _ctx(
            tmpdir, 7102,
            {
                "experiment": Experiment(name="PedSim"),
                "vme_modules": {(0, 0x32000000): sim},
                "digitizers": {},
            },
        )
        task = PedestalCalibrationTask(task_run_id=7102, params={"n_triggers": 5})
        result = await task.execute(ctx)
        assert result["success"] is True, result
        with uproot.open(result["data_path"]) as f:
            assert f["events"].num_entries == 5
            assert f["pedestal_stats"].num_entries > 0


# -- artifact review ---------------------------------------------------


def test_review_artifact_apply_updates_working_values_transactionally():
    detector, channels = _detector_and_channels()
    session = FakeSession(detector, channels)
    ps = SimCaenPS(n_channels=8, svmax=3000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        path, _ = write_artifact(
            tmpdir, task_run_id=7201, kind="hv_iv_knee", metrics={},
            proposed_changes=[{"channel_id": 11, "old_working_value": 500.0, "new_working_value": 750.0}],
        )
        artifact = review_artifact(path, action="apply", reviewed_by_user_id=7, ps_interfaces={1: ps}, session_factory=lambda: session)
        assert artifact["status"] == "applied"
        assert artifact["reviewed_by_user_id"] == 7
        assert artifact["reviewed_at"]
        assert channels[0].working_value == pytest.approx(750.0)
        assert session.committed is True

        with pytest.raises(ValueError, match="already reviewed"):
            review_artifact(path, action="apply", ps_interfaces={1: ps}, session_factory=lambda: session)


def test_review_artifact_reject_leaves_channels_untouched():
    detector, channels = _detector_and_channels()
    session = FakeSession(detector, channels)
    with tempfile.TemporaryDirectory() as tmpdir:
        path, _ = write_artifact(
            tmpdir, task_run_id=7202, kind="hv_iv_knee", metrics={},
            proposed_changes=[{"channel_id": 11, "old_working_value": 500.0, "new_working_value": 750.0}],
        )
        artifact = review_artifact(path, action="reject", reviewed_by_user_id=3, session_factory=lambda: session)
        assert artifact["status"] == "rejected"
        assert channels[0].working_value == pytest.approx(500.0)
        assert session.committed is False


def test_review_artifact_rejects_over_svmax_without_partial_writes():
    detector, channels = _detector_and_channels()
    # second HV channel sharing the same PS
    channels.append(SimpleNamespace(
        id=12, detector_id=1, power_supply_id=1, slot=0, channel=2,
        kind="hv", label="chB", standby_value=10.0, working_value=600.0, unit="V",
    ))
    session = FakeSession(detector, channels)
    ps = SimCaenPS(n_channels=8, svmax=3000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        path, _ = write_artifact(
            tmpdir, task_run_id=7203, kind="hv_iv_knee", metrics={},
            proposed_changes=[
                {"channel_id": 11, "old_working_value": 500.0, "new_working_value": 750.0},
                {"channel_id": 12, "old_working_value": 600.0, "new_working_value": 4000.0},
            ],
        )
        with pytest.raises(ValueError, match="SVMax"):
            review_artifact(path, action="apply", ps_interfaces={1: ps}, session_factory=lambda: session)
        assert channels[0].working_value == pytest.approx(500.0)
        assert channels[1].working_value == pytest.approx(600.0)
        assert session.committed is False
        assert json.loads(Path(path).read_text())["status"] == "proposed"


@pytest.mark.asyncio
async def test_apply_calibration_task_apply_and_reject(monkeypatch):
    detector, channels = _detector_and_channels()
    session = FakeSession(detector, channels)
    monkeypatch.setattr("daq.core.db.get_session", lambda: session)
    ps = SimCaenPS(n_channels=8, svmax=3000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        path, _ = write_artifact(
            tmpdir, task_run_id=7204, kind="hv_iv_knee", metrics={},
            proposed_changes=[{"channel_id": 11, "old_working_value": 500.0, "new_working_value": 900.0}],
        )
        ctx = _ctx(tmpdir, 7204, {"ps_interfaces": {1: ps}})
        task = ApplyCalibrationTask(
            task_run_id=7204,
            params={"artifact_path": str(path), "action": "apply", "reviewed_by_user_id": 9},
        )
        result = await task.execute(ctx)
        assert result["success"] is True, result
        assert result["status"] == "applied"
        assert channels[0].working_value == pytest.approx(900.0)
        assert ctx.task_fsm.state == TaskState.FINISHED

        # Second review of the same artifact fails without side effects.
        ctx2 = _ctx(tmpdir, 7205, {"ps_interfaces": {1: ps}})
        task2 = ApplyCalibrationTask(task_run_id=7205, params={"artifact_path": str(path), "action": "reject"})
        result2 = await task2.execute(ctx2)
        assert result2["success"] is False
        assert channels[0].working_value == pytest.approx(900.0)


# -- orchestrator end-to-end ------------------------------------------


@pytest.mark.asyncio
async def test_orchestrator_hv_optimization_then_apply_proposal(monkeypatch):
    detector, channels = _detector_and_channels()
    monkeypatch.setattr("daq.core.db.get_session", lambda: FakeSession(detector, channels))
    ps = _powered_ps()
    with tempfile.TemporaryDirectory() as tmpdir:
        orchestrator = WorkflowOrchestrator(data_path=tmpdir)
        ctx = orchestrator.start_workflow(
            experiment_id=1,
            workflow_run_id=1,
            definition_version_id=1,
            tasks=[
                {"type": "hv_optimization", "params": _hv_params()},
                {
                    "type": "apply_calibration",
                    "params": {
                        "artifact_path": "calibration_artifact_001000.json",
                        "action": "apply",
                        "reviewed_by_user_id": 5,
                    },
                },
            ],
            experiment=_experiment(),
            hardware_handles={"ps_interfaces": {1: ps}},
        )
        await asyncio.wait_for(ctx.task_task, timeout=30)

        assert ctx.error is None, ctx.error
        assert ctx.experiment_fsm.state == ExperimentState.COMPLETED
        data_dir = Path(tmpdir) / "exp_1" / "runs" / "wfr_1"
        artifact = json.loads((data_dir / "calibration_artifact_001000.json").read_text())
        assert artifact["status"] == "applied"
        assert artifact["reviewed_by_user_id"] == 5
        assert channels[0].working_value == pytest.approx(artifact["proposed_changes"][0]["new_working_value"])
