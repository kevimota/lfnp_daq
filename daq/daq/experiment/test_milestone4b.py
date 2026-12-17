"""Tests for Milestone 4b: stable_run chunked acquisition, disk guards and pause/resume."""

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import uproot

from .scanner import HVTripError
from .stable_run import RunWriter, StableRunScanner
from .dsl import Experiment, V1718Crate, V965, V1190
from .arbiter import ResourceArbiter
from .fsm import ExperimentState, TaskFSM, TaskState
from .orchestrator import WorkflowOrchestrator
from .tasks import TaskContext, get_task_registry
from .tasks.stable_run import StableRunParams, StableRunTask
from ..hardware.sim_power import SimCaenPS
from ..hardware.sim_digitizer import SimDigitizer
from ..hardware.vme.sim import SimV965, SimV1x90


class SimDigitizerAdapter:
    def __init__(self):
        self.configured = False
        self.opened = 0
        self.closed = 0
        self.triggers = 0
        self.begun = []
        self.ended = 0
        self.enabled_channels = [3, 7]
        self.on_trigger = None
        self.write_root = True

    async def open(self):
        self.opened += 1

    async def close(self):
        self.closed += 1

    async def configure(self, config):
        self.configured = True

    async def begin_point(self, run_dir, point_index, config, hv_channels, run_id):
        self.begun.append((point_index, config, hv_channels, run_id))

    async def end_point(self):
        self.ended += 1

    async def send_sw_trigger(self):
        self.triggers += 1
        if self.on_trigger is not None:
            self.on_trigger(self.triggers)
        await asyncio.sleep(0)

    async def read_event(self):
        return [
            np.ones(4, dtype=np.float32),
            np.full(4, 2.0, dtype=np.float32),
        ]


class FakeBroadcaster:
    def __init__(self):
        self.events = []

    async def broadcast(self, data):
        self.events.append(data)


def _ready_ps(voltage=500.0):
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
    ps.set_voltage(0, 1, voltage)
    ps.power_on(0, 1)
    return ps


async def _wait_for(predicate, timeout=5.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("Timed out waiting for condition")


@pytest.mark.asyncio
async def test_stable_run_chunk_rotation_vme_digitizer_and_metadata():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(500.0)
        experiment = Experiment(name="StableChunks")
        crate = V1718Crate(link=0)
        crate.add_module(V965(name="qdc", base_address=0x32000000))
        crate.add_module(V1190(name="tdc", base_address=0x33000000))
        experiment.add_vme_crate(crate)
        qdc = SimV965(base_address=0x32000000, n_channels=16)
        qdc.set_hit_probability(1.0)
        tdc = SimV1x90(base_address=0x33000000, model="V1190A", n_channels=128)
        tdc.set_hit_probability(1.0)
        digitizer = SimDigitizer(model=27, n_channels=2)

        scanner = StableRunScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={(0, 0x32000000): qdc, (0, 0x33000000): tdc},
            digitizers={9: digitizer},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            run_id=7,
            max_events=6,
            max_chunk_events=2,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1000.0,
            autosave_interval_events=1,
            on_exit="standby",
        )

        path = await scanner.run()

        assert path == Path(tmpdir) / "chunk_000003.root"
        assert [p.name for p in scanner.chunk_paths] == [
            "chunk_000001.root",
            "chunk_000002.root",
            "chunk_000003.root",
        ]
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "completed"
        assert manifest["run_id"] == 7
        assert manifest["total_chunks"] == 3
        assert manifest["total_events"] == 6
        assert [c["events"] for c in manifest["chunks"]] == [2, 2, 2]
        assert [c["file"] for c in manifest["chunks"]] == [
            "chunk_000001.root",
            "chunk_000002.root",
            "chunk_000003.root",
        ]
        assert qdc is not None and tdc is not None
        for chunk_path in scanner.chunk_paths:
            with uproot.open(chunk_path) as f:
                assert f["meta"].classname == "ROOT::RNTuple"
                meta = f["meta"].arrays()
                assert meta["chunk_index"][0] == int(chunk_path.stem.split("_")[1])
                assert meta["run_parameters"][0]["trigger_mode"] == "software"
                events = f["events"]
                assert events.num_entries == 2
                assert events["event_status"].array().tolist() == [0, 0]
                assert events["qdc_n_hits"].array().tolist() == [16, 16]
                assert events["tdc_n_hits"].array().tolist() == [128, 128]
                assert events["digitizer_9_ch0_waveform"].num_entries == 2
                assert events["digitizer_9_ch1_waveform"].num_entries == 2
                hv = f["hv_monitoring"]
                assert hv.num_entries >= 1
                assert len(hv["hv_vset"].array()[0]) == 1
        # on_exit standby leaves HV safe
        assert ps.read_status(0, 1)["is_on"] is False
        assert ps._vset[1] == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_stable_run_refuses_when_hv_channel_off():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        ps.set_voltage(0, 1, 500.0)
        experiment = Experiment(name="RefuseOff")
        scanner = StableRunScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            max_events=2,
            hv_channels=[(1, 0, 1)],
        )

        with pytest.raises(RuntimeError, match="not powered on"):
            await scanner.run()

        assert ps.read_status(0, 1)["is_on"] is False
        assert ps._vset[1] == pytest.approx(500.0)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "failed"
        assert manifest["chunks"] == []
        assert not (Path(tmpdir) / "chunk_000001.root").exists()


def test_run_writer_periodic_autosave_events_and_time():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "chunk_000001.root"
        params = {"trigger_mode": "software", "chunk_duration_s": 3600.0}
        writer = RunWriter(
            path,
            Experiment(name="AutoSave"),
            params,
            run_id=1,
            chunk_index=1,
            autosave_interval_events=2,
            autosave_interval_seconds=100.0,
        )
        event = {
            "event_id": np.int32(0),
            "timestamp_ms": np.uint64(1000),
            "hv_vset": [500.0],
            "hv_vmon": [500.0],
            "hv_imon": [0.001],
            "hv_vcorr": [500.0],
            "env_values": [],
        }
        writer.write_event(dict(event))
        assert not path.exists()
        writer.write_event(dict(event, event_id=np.int32(1)))
        assert path.exists()
        with uproot.open(path) as f:
            assert f["events"].num_entries == 2
        writer.close()

        time_path = Path(tmpdir) / "chunk_000002.root"
        time_writer = RunWriter(
            time_path,
            Experiment(name="TimeAutoSave"),
            params,
            run_id=1,
            chunk_index=2,
            autosave_interval_events=100,
            autosave_interval_seconds=1e-6,
        )
        time_writer.write_hv_sample({
            "timestamp_ms": np.uint64(1000),
            "hv_vset": [500.0],
            "hv_vmon": [500.0],
            "hv_imon": [0.001],
            "hv_vcorr": [500.0],
            "is_on": [True],
            "tripped": [False],
            "overcurrent": [False],
            "overvoltage": [False],
            "env_values": [],
        })
        assert time_path.exists()
        with uproot.open(time_path) as f:
            assert f["hv_monitoring"].num_entries == 1
        time_writer.close()


@pytest.mark.asyncio
async def test_stable_run_pause_resume_hold_new_chunk():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(400.0)
        digitizer = SimDigitizerAdapter()
        experiment = Experiment(name="PauseResume")
        orchestrator = WorkflowOrchestrator(data_path=tmpdir)
        ctx = orchestrator.start_workflow(
            experiment_id=5,
            workflow_run_id=2,
            definition_version_id=1,
            tasks=[{
                "type": "stable_run",
                "params": {
                    "trigger_mode": "software",
                    "trigger_rate_hz": 200.0,
                    "max_events": 1000,
                    "chunk_duration_s": 3600.0,
                    "hv_monitoring_rate_hz": 100.0,
                    "autosave_interval_events": 1,
                },
            }],
            experiment={"name": "PauseResume"},
            hardware_handles={
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {},
                "digitizers": {42: digitizer},
            },
        )

        await _wait_for(
            lambda: (
                ctx.task_context is not None
                and ctx.task_context.hardware_handles.get("scanner") is not None
                and ctx.task_context.hardware_handles["scanner"].manifest is not None
                and ctx.task_context.hardware_handles["scanner"].manifest.data["total_events"] >= 1
            )
        )
        scanner = ctx.task_context.hardware_handles["scanner"]
        data_dir = Path(tmpdir) / "exp_5" / "runs" / "wfr_2"
        run1 = data_dir / "chunk_000001.root"
        assert run1.exists()
        events1 = scanner.manifest.data["total_events"]
        assert events1 >= 1

        assert orchestrator.pause_workflow(2) is True
        await _wait_for(
            lambda: ctx.task_fsm.state == TaskState.PAUSED_HOLD
            and scanner.writer is None
        )
        paused_manifest = json.loads((data_dir / "manifest.json").read_text())
        assert paused_manifest["status"] == "paused"
        assert paused_manifest["paused_reason"] == "user"
        assert paused_manifest["total_chunks"] == 1
        assert paused_manifest["chunks"][0]["status"] == "completed"
        paused_events = paused_manifest["total_events"]
        assert paused_events >= events1
        # Hold mode keeps HV on while paused
        assert ps.read_status(0, 1)["is_on"] is True
        assert digitizer.ended == 1

        assert orchestrator.resume_workflow(2) is True
        await _wait_for(
            lambda: scanner.manifest.data["total_chunks"] >= 2
            and scanner.manifest.data["total_events"] > paused_events
        )
        assert ctx.task_fsm.state == TaskState.ACQUIRING
        run2 = data_dir / "chunk_000002.root"
        await _wait_for(lambda: run2.exists() and scanner.writer is not None)
        manifest = json.loads((data_dir / "manifest.json").read_text())
        assert manifest["status"] == "running"
        assert manifest["total_chunks"] >= 2
        assert manifest["chunks"][0]["events"] == paused_events
        assert manifest["chunks"][1]["events"] >= 1
        assert digitizer.begun[0][0] == 1
        assert digitizer.begun[1][0] == 2

        assert orchestrator.stop_workflow(2) is True
        await asyncio.wait_for(ctx.task_task, timeout=5)
        assert ctx.task_fsm.state == TaskState.STOPPED
        assert ps.read_status(0, 1)["is_on"] is False
        assert ps._vset[1] == pytest.approx(0.0)
        stopped_manifest = json.loads((data_dir / "manifest.json").read_text())
        assert stopped_manifest["status"] == "stopped"
        assert stopped_manifest["chunks"][-1]["status"] == "stopped"
        assert stopped_manifest["total_events"] == sum(
            c["events"] for c in stopped_manifest["chunks"]
        )


@pytest.mark.asyncio
async def test_stable_run_disk_warning_and_critical_pause_resume():
    with tempfile.TemporaryDirectory() as tmpdir:
        GiB = 1024 ** 3
        usage = SimpleNamespace(total=100 * GiB, free=5 * GiB)
        broadcaster = FakeBroadcaster()
        ps = _ready_ps(500.0)
        adapter = SimDigitizerAdapter()
        scanner = StableRunScanner(
            experiment=Experiment(name="DiskWarn"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: adapter},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            max_events=2,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1000.0,
            autosave_interval_events=1,
            broadcaster=broadcaster,
            disk_usage_fn=lambda _path: usage,
            disk_warning_fraction=0.10,
            disk_critical_fraction=0.02,
        )
        await scanner.run()
        assert any(e["type"] == "disk_warning" for e in broadcaster.events)
        assert any(e["level"] == "warning" for e in broadcaster.events)
        assert (Path(tmpdir) / "manifest.json").read_text()

        critical_dir = Path(tmpdir) / "critical"
        critical_dir.mkdir()
        usage.free = 1 * GiB  # 1% < 2% critical threshold
        ps2 = _ready_ps(600.0)
        adapter2 = SimDigitizerAdapter()
        broadcaster2 = FakeBroadcaster()
        scanner2 = StableRunScanner(
            experiment=Experiment(name="DiskCritical"),
            ps_interfaces={1: ps2},
            vme_modules={},
            digitizers={42: adapter2},
            output_dir=critical_dir,
            trigger_mode="software",
            max_events=3,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1000.0,
            autosave_interval_events=1,
            broadcaster=broadcaster2,
            disk_usage_fn=lambda _path: usage,
            disk_warning_fraction=0.10,
            disk_critical_fraction=0.02,
        )
        runner = asyncio.create_task(scanner2.run())
        await _wait_for(lambda: scanner2.paused)
        await _wait_for(
            lambda: json.loads((critical_dir / "manifest.json").read_text())[
                "status"
            ] == "paused"
        )
        manifest = json.loads((critical_dir / "manifest.json").read_text())
        assert manifest["paused_reason"] == "disk_critical"
        assert any(e["type"] == "disk_critical" for e in broadcaster2.events)
        assert ps2.read_status(0, 1)["is_on"] is False
        assert ps2._vset[1] == pytest.approx(0.0)
        assert not (critical_dir / "chunk_000001.root").exists()

        usage.free = 50 * GiB
        scanner2.resume()
        await asyncio.wait_for(runner, timeout=5)
        manifest = json.loads((critical_dir / "manifest.json").read_text())
        assert manifest["status"] == "completed"
        assert manifest["total_events"] == 3
        assert manifest["total_chunks"] == 1
        assert (critical_dir / "chunk_000001.root").exists()
        assert ps2.read_status(0, 1)["is_on"] is False  # standby on exit
        assert any(
            c["events"] == 3 for c in manifest["chunks"]
        )


@pytest.mark.asyncio
async def test_stable_run_hv_trip_flushes_chunk_and_alerts():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(500.0)
        adapter = SimDigitizerAdapter()
        adapter.on_trigger = lambda n: ps.inject_trip(0, 1) if n >= 2 else None
        broadcaster = FakeBroadcaster()
        scanner = StableRunScanner(
            experiment=Experiment(name="Trip"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: adapter},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            max_events=20,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1e9,
            autosave_interval_events=100,
            broadcaster=broadcaster,
        )

        with pytest.raises(HVTripError):
            await scanner.run()

        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "tripped"
        assert manifest["total_chunks"] == 1
        chunk = manifest["chunks"][0]
        assert chunk["status"] == "tripped"
        assert chunk["events"] >= 2
        path = Path(tmpdir) / "chunk_000001.root"
        assert path.exists()
        with uproot.open(path) as f:
            assert f["events"].num_entries == chunk["events"]
        assert broadcaster.events[-1]["type"] == "hv_trip"
        assert broadcaster.events[-1]["level"] == "critical"
        assert ps.read_status(0, 1)["is_on"] is False
        assert ps._vset[1] == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_stable_run_unexpected_power_off_is_trip():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(500.0)
        adapter = SimDigitizerAdapter()
        adapter.on_trigger = lambda n: ps.power_off(0, 1) if n >= 1 else None
        scanner = StableRunScanner(
            experiment=Experiment(name="PowerOffTrip"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={42: adapter},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            max_events=10,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=1e9,
        )

        with pytest.raises(HVTripError, match="HV fault"):
            await scanner.run()
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "tripped"


@pytest.mark.asyncio
async def test_stable_run_task_on_exit_keep_and_duration():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _ready_ps(700.0)
        experiment = Experiment(name="TaskKeep")
        ctx = TaskContext(
            task_fsm=TaskFSM(),
            resource_arbiter=ResourceArbiter(),
            workflow_run_id=3,
            task_run_id=3001,
            data_path=tmpdir,
            hardware_handles={
                "experiment": experiment,
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {},
                "digitizers": {42: SimDigitizerAdapter()},
            },
        )
        task = StableRunTask(
            task_run_id=3001,
            params={
                "trigger_mode": "software",
                "duration_s": 0.05,
                "on_exit": "keep",
                "autosave_interval_events": 100,
            },
        )

        result = await task.execute(ctx)

        assert result["success"] is True
        assert ctx.task_fsm.state == TaskState.FINISHED
        assert result["events"] > 0
        assert Path(result["data_path"]).name == "chunk_000001.root"
        assert Path(result["data_path"]).exists()
        assert result["manifest_path"] == str(Path(tmpdir) / "manifest.json")
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "completed"
        assert manifest["total_events"] == result["events"]
        assert ps.read_status(0, 1)["is_on"] is True
        assert ps._vset[1] == pytest.approx(700.0)


@pytest.mark.asyncio
async def test_stable_run_task_requires_hv_on_returns_failure():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        ctx = TaskContext(
            task_fsm=TaskFSM(),
            resource_arbiter=ResourceArbiter(),
            workflow_run_id=3,
            task_run_id=3002,
            data_path=tmpdir,
            hardware_handles={
                "experiment": Experiment(name="TaskOff"),
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {},
                "digitizers": {},
            },
        )
        task = StableRunTask(
            task_run_id=3002,
            params={"trigger_mode": "software", "max_events": 1},
        )

        result = await task.execute(ctx)

        assert result["success"] is False
        assert "not powered on" in result["error"]
        assert ctx.task_fsm.state == TaskState.FAILED
        assert ps.read_status(0, 1)["is_on"] is False


def test_stable_run_registered_and_params():
    registry = get_task_registry()
    assert "stable_run" in registry.list()
    assert registry.get("stable_run") is StableRunTask
    params = StableRunParams(
        duration_s=10,
        max_events=100,
        chunk_duration_s=5,
        max_chunk_events=25,
        on_exit="keep",
        env_correction_mode="dry_run",
    )
    assert params.on_exit == "keep"
    assert params.chunk_duration_s == 5.0
    with pytest.raises(Exception):
        StableRunParams(trigger_mode="bad")
    with pytest.raises(Exception):
        StableRunParams(on_exit="explode")


def main():
    asyncio.run(test_stable_run_chunk_rotation_vme_digitizer_and_metadata())
    asyncio.run(test_stable_run_refuses_when_hv_channel_off())
    test_run_writer_periodic_autosave_events_and_time()
    asyncio.run(test_stable_run_pause_resume_hold_new_chunk())
    asyncio.run(test_stable_run_disk_warning_and_critical_pause_resume())
    asyncio.run(test_stable_run_hv_trip_flushes_chunk_and_alerts())
    asyncio.run(test_stable_run_unexpected_power_off_is_trip())
    asyncio.run(test_stable_run_task_on_exit_keep_and_duration())
    asyncio.run(test_stable_run_task_requires_hv_on_returns_failure())
    test_stable_run_registered_and_params()


if __name__ == "__main__":
    main()
