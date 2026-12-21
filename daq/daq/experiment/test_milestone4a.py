"""Tests for Milestone 4a: unified ExperimentScanner and hierarchical ROOT output."""

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import uproot

from .scanner import (
    ExperimentScanner,
    HVMonitor,
    ScanWriter,
    STATUS_COUNTER_MISMATCH,
    STATUS_MISSING_MODULE_DATA,
    STATUS_OK,
    STATUS_TRIGGER_LOST,
)
from .dsl import Experiment, V1718Crate, V965, V1190
from .arbiter import ResourceArbiter
from .fsm import ExperimentState, TaskFSM, TaskState
from .orchestrator import WorkflowOrchestrator
from .tasks import TaskContext
from .tasks.unified_scan import UnifiedScanTask
from ..hardware.sim_power import SimCaenPS
from ..hardware.sim_digitizer import SimDigitizer
from ..hardware.vme.sim import SimV1718Bridge, SimV965, SimV1x90


class SimDigitizerAdapter:
    """Minimal async adapter matching the digitizer protocol used by the scanner."""

    def __init__(self):
        self.configured = False
        self.triggers = 0
        self.opened = 0
        self.closed = 0
        self.begun = []
        self.ended = 0
        self.write_root = True
        self.enabled_channels = [3, 7]
        self.yield_on_trigger = False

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
        if self.yield_on_trigger:
            await asyncio.sleep(0)

    async def read_event(self):
        return [
            np.ones(4, dtype=np.float32),
            np.full(4, 2.0, dtype=np.float32),
        ]


def _event(event_id: int) -> dict:
    return {
        "event_id": np.int32(event_id),
        "timestamp_ms": np.uint64(1000 + event_id),
        "digitizer_42_ch0_waveform": [],
        "vme_0_n_hits": np.int32(0),
        "vme_0_channel": [],
        "vme_0_adc": [],
    }


def _sample(timestamp: int) -> dict:
    return {
        "timestamp_ms": np.uint64(timestamp),
        "hv_vset": [500.0],
        "hv_vmon": [500.0],
        "hv_imon": [0.001],
        "hv_vcorr": [500.0],
        "is_on": [True],
        "tripped": [False],
        "overcurrent": [False],
        "overvoltage": [False],
        "env_values": [],
    }


def test_hv_monitor():
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
    ps.connect()
    ps.set_voltage(0, 1, 500.0)
    ps.power_on(0, 1)
    monitor = HVMonitor({1: ps})
    monitor.set_setpoint(1, 0, 1, 500.0)

    snapshot = monitor.poll()

    assert len(snapshot["channels"]) == 8
    ch1 = next(ch for ch in snapshot["channels"] if ch["channel"] == 1)
    assert ch1["vset"] == pytest.approx(500.0)
    assert ch1["is_on"] is True
    assert ch1["tripped"] is False
    sample = monitor.monitoring_sample()
    assert len(sample["is_on"]) == 8


def test_hv_monitor_explicit_channels():
    ps = SimCaenPS(n_channels=16, svmax=3000.0, ramp_rate=5000.0)
    monitor = HVMonitor({1: ps}, channels=[(1, 0, 3), (1, 1, 2)])
    monitor.set_setpoint(1, 0, 3, 500.0)

    snapshot = monitor.poll()

    assert [(ch["slot"], ch["channel"]) for ch in snapshot["channels"]] == [(0, 3), (1, 2)]
    assert list(monitor.monitoring_sample()["hv_vset"]) == pytest.approx([500.0, 0.0])
    with pytest.raises(ValueError):
        HVMonitor({}, channels=[(2, 0, 0)])


def test_scan_writer_autosave_meta():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000001.root"
        experiment = Experiment(name="TestExperiment")
        writer = ScanWriter(
            path,
            experiment,
            scan_parameters={
                "trigger_mode": "software",
                "triggers_per_point": 5,
                "hv_monitoring_rate_hz": 10.0,
                "autosave_interval_events": 5,
                "autosave_interval_seconds": 30,
            },
            point_voltages=[500.0, 600.0],
            autosave_interval_events=5,
        )
        writer.add_point(0)
        writer.write_hv_sample(0, _sample(1000))
        for i in range(5):
            writer.write_event(0, _event(i))

        # Event-count AutoSave has written the partial file.
        assert path.exists()
        with uproot.open(path) as f:
            assert f["point_000/events"].num_entries == 5
            assert f["point_000/hv_monitoring"].num_entries == 1
            assert f["meta"].classname == "ROOT::RNTuple"

        writer.finish_point(0, 1.25)
        manifest_path = Path(tmpdir) / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        assert manifest["status"] == "running"
        assert [p["status"] for p in manifest["points"]] == ["completed", "pending"]
        assert [p["events"] for p in manifest["points"]] == [5, 0]

        writer.add_point(1)
        writer.write_hv_sample(1, _sample(2000))
        for i in range(5):
            writer.write_event(1, _event(i))
        writer.finish_point(1, 2.5)
        writer.close()

        manifest = json.loads(manifest_path.read_text())
        assert manifest["status"] == "completed"
        assert manifest["total_events"] == 10
        assert [p["status"] for p in manifest["points"]] == ["completed", "completed"]
        assert [p["events"] for p in manifest["points"]] == [5, 5]

        with uproot.open(path) as f:
            assert f["point_000/events"].num_entries == 5
            assert f["point_001/events"].num_entries == 5
            assert f["point_001/hv_monitoring"].num_entries == 1
            meta = f["meta"].arrays()
            assert meta["scan_parameters"][0]["trigger_mode"] == "software"
            assert list(meta["point_parameters"][0]["point_voltages"]) == pytest.approx([500.0, 600.0])
            assert list(meta["point_parameters"][0]["point_durations"]) == pytest.approx([1.25, 2.5])


def test_scan_writer_time_autosave():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "scan_000002.root"
        writer = ScanWriter(
            path,
            Experiment(name="TimeAutoSave"),
            scan_parameters={
                "trigger_mode": "software",
                "triggers_per_point": 1,
                "hv_monitoring_rate_hz": 1.0,
                "autosave_interval_events": 1000,
                "autosave_interval_seconds": 0,
            },
            point_voltages=[100.0],
            autosave_interval_events=1000,
            autosave_interval_seconds=0,
            scan_id=2,
        )
        writer.add_point(0)
        writer.write_hv_sample(0, _sample(1000))

        assert path.exists()
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["points"][0]["hv_samples"] == 1
        assert manifest["scan_id"] == 2


def test_trigger_modes():
    experiment = Experiment(name="TestExperiment")
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=10,
        )
        assert scanner.trigger_mode == "software"
        with pytest.raises(ValueError):
            ExperimentScanner(
                experiment=experiment,
                ps_interfaces={1: ps},
                vme_modules={},
                digitizers={},
                output_dir=Path(tmpdir),
                trigger_mode="invalid",
            )


@pytest.mark.asyncio
async def test_multi_hardware_coordination():
    with tempfile.TemporaryDirectory() as tmpdir:
        experiment = Experiment(name="TestExperiment")
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)

        bridge = SimV1718Bridge(link=0)
        v965 = SimV965(base_address=0x32000000, n_channels=16)
        v965.set_hit_probability(1.0)
        tdc = SimV1x90(base_address=0x33000000, model="V1190A", n_channels=128)
        tdc.set_hit_probability(1.0)
        bridge.register_module(0x32000000, v965)
        bridge.register_module(0x33000000, tdc)
        bridge.open()

        digitizer = SimDigitizerAdapter()
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={(0, 0x32000000): v965, (0, 0x33000000): tdc},
            digitizers={42: digitizer},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=5,
            hv_monitoring_rate_hz=1000.0,
            scan_id=1,
        )

        path = await scanner.run([500.0, 600.0])

        assert path == Path(tmpdir) / "scan_000001.root"
        assert digitizer.configured is True
        assert digitizer.triggers == 10
        assert digitizer.opened == 1
        assert digitizer.closed == 1
        assert digitizer.ended == 2
        assert digitizer.write_root is False
        assert len(digitizer.begun) == 2
        assert digitizer.begun[0][0] == 0
        assert digitizer.begun[0][1]["number_of_triggers"] == 5
        assert digitizer.begun[0][2][0]["voltage"] == pytest.approx(500.0)
        assert digitizer.begun[1][2][0]["voltage"] == pytest.approx(600.0)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "completed"
        assert manifest["scan_id"] == 1
        assert manifest["total_events"] == 10
        assert [p["status"] for p in manifest["points"]] == ["completed", "completed"]
        assert [p["events"] for p in manifest["points"]] == [5, 5]
        with uproot.open(path) as f:
            assert f["meta"].classname == "ROOT::RNTuple"
            for point_idx in (0, 1):
                events = f[f"point_{point_idx:03d}/events"]
                assert events.num_entries == 5
                assert events["event_status"].array().tolist() == [0] * 5
                assert events["vme_32000000_n_hits"].array().tolist() == [16] * 5
                assert events["vme_33000000_n_hits"].array().tolist() == [128] * 5
                assert events["digitizer_42_ch3_waveform"].num_entries == 5
                assert events["digitizer_42_ch7_waveform"].num_entries == 5
                hv = f[f"point_{point_idx:03d}/hv_monitoring"]
                assert hv.num_entries >= 1
                assert len(hv["hv_vset"].array()[0]) == 8


@pytest.mark.asyncio
async def test_explicit_hv_channels_scan():
    with tempfile.TemporaryDirectory() as tmpdir:
        experiment = Experiment(name="ExplicitHV")
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=2,
            hv_channels=[(1, 0, 2), (1, 0, 5)],
        )

        path = await scanner.run([300.0])

        assert ps.read_status(0, 2)["is_on"] is True
        assert ps.read_status(0, 5)["is_on"] is True
        assert ps.read_status(0, 0)["is_on"] is False
        assert ps.read_voltage(0, 2) == pytest.approx(300.0)
        assert ps.read_voltage(0, 5) == pytest.approx(300.0)
        with uproot.open(path) as f:
            events = f["point_000/events"]
            assert events.num_entries == 2
            hv = f["point_000/hv_monitoring"]
            assert len(hv["hv_vset"].array()[0]) == 2


@pytest.mark.asyncio
async def test_per_channel_voltage_points_scan():
    with tempfile.TemporaryDirectory() as tmpdir:
        experiment = Experiment(name="PerChannelHV")
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=1,
            hv_channels=[(1, 0, 1), (1, 0, 2), (1, 0, 3)],
        )

        path = await scanner.run(
            [],
            channel_points={
                (1, 0, 1): [100.0, 300.0],
                (1, 0, 2): [400.0, 200.0],
            },
        )

        # Last point wins; the unlisted channel is never touched.
        assert ps._vset[1] == pytest.approx(300.0)
        assert ps._vset[2] == pytest.approx(200.0)
        assert ps.read_status(0, 3)["is_on"] is False
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["points"][0]["voltages"] == {"1:0:1": 100.0, "1:0:2": 400.0}
        assert manifest["points"][1]["voltages"] == {"1:0:1": 300.0, "1:0:2": 200.0}
        progress = scanner.progress()
        assert progress["scan_type"] == "unified_scan"
        assert progress["triggers"] == 1
        assert progress["triggers_target"] == 1
        assert progress["voltages"] == {"1:0:1": 300.0, "1:0:2": 200.0}
        with uproot.open(path) as f:
            meta = f["meta"]["point_parameters"].array()[0]
            assert list(meta["point_channel_keys"]) == ["1:0:1", "1:0:2"]
            assert list(meta["point_channel_voltages"]) == pytest.approx(
                [100.0, 400.0, 300.0, 200.0]
            )


@pytest.mark.asyncio
async def test_per_channel_voltage_points_length_mismatch_rejected():
    with tempfile.TemporaryDirectory() as tmpdir:
        scanner = ExperimentScanner(
            experiment=Experiment(name="MismatchHV"),
            ps_interfaces={1: SimCaenPS(n_channels=8, svmax=3000.0)},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=1,
            hv_channels=[(1, 0, 1), (1, 0, 2)],
        )
        with pytest.raises(ValueError, match="same length"):
            await scanner.run(
                [], channel_points={(1, 0, 1): [100.0], (1, 0, 2): [100.0, 200.0]}
            )


class FakeVME:
    """Small VME event source with controllable counters/status."""

    def __init__(self, events, *, tdc=False, status=None):
        self.events = list(events)
        self.model = "V1190A" if tdc else "V965"
        self.status = dict(status or {})
        self.clears = 0

    def read_events(self):
        return list(self.events)

    def read_status(self):
        return dict(self.status)

    def clear_data(self):
        self.clears += 1

    def software_clear(self):
        self.clears += 1


def _vme_event(counter, channel=3, adc=42, time_ps=1000):
    hit = SimpleNamespace(channel=channel, adc=adc, time_ps=time_ps)
    return SimpleNamespace(counter=counter, hits=(hit,))


@pytest.mark.asyncio
async def test_vme_alignment_mismatch_trigger_lost_and_resync():
    with tempfile.TemporaryDirectory() as tmpdir:
        experiment = Experiment(name="VMEAlignment")
        crate = V1718Crate(link=0)
        crate.add_module(V965(name="qdc", base_address=0x32000000))
        crate.add_module(V1190(name="tdc", base_address=0x33000000))
        experiment.add_vme_crate(crate)

        qdc = FakeVME([_vme_event(1), _vme_event(2)])
        tdc = FakeVME([_vme_event(1), _vme_event(2)], tdc=True)
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces={},
            vme_modules={(0, 0x32000000): qdc, (0, 0x33000000): tdc},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            hv_channels=[],
        )

        batches = scanner._read_vme_batch()
        assert [flags for _, flags in batches] == [STATUS_OK, STATUS_OK]
        assert qdc.clears == 0
        assert tdc.clears == 0

        qdc.events = [_vme_event(1), _vme_event(2)]
        tdc.events = [_vme_event(1), _vme_event(3)]
        batches = scanner._read_vme_batch()
        assert len(batches) == 3
        assert batches[0][1] == STATUS_OK
        assert batches[1][1] & STATUS_COUNTER_MISMATCH
        assert batches[1][1] & STATUS_MISSING_MODULE_DATA
        assert batches[2][1] & STATUS_COUNTER_MISMATCH
        assert qdc.clears == 1
        assert tdc.clears == 1

        qdc.events = [_vme_event(1)]
        tdc.events = [_vme_event(1)]
        tdc.status = {"trigger_lost": True}
        batches = scanner._read_vme_batch()
        assert batches[0][1] == STATUS_TRIGGER_LOST
        assert qdc.clears == 2
        assert tdc.clears == 2

        event = await scanner._read_event(0, batches[0][0], batches[0][1])
        assert int(event["event_status"]) == STATUS_TRIGGER_LOST
        assert int(event["qdc_n_hits"]) == 1
        assert event["qdc_channel"] == [3]
        assert event["qdc_adc"] == [42]
        assert event["tdc_time_ps"] == [1000]


@pytest.mark.asyncio
async def test_sim_digitizer_integration():
    with tempfile.TemporaryDirectory() as tmpdir:
        experiment = Experiment(name="SimDigitizerExperiment")
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        digitizer = SimDigitizer(model=27, n_channels=4)
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={7: digitizer},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=3,
            hv_channels=[(1, 0, 0)],
        )

        path = await scanner.run([100.0])

        assert digitizer.sw_triggers == 3
        with uproot.open(path) as f:
            events = f["point_000/events"]
            assert events.num_entries == 3
            for channel in range(4):
                assert events[f"digitizer_7_ch{channel}_waveform"].num_entries == 3
            assert events["event_status"].array().tolist() == [0, 0, 0]


@pytest.mark.asyncio
async def test_unified_scan_task_stop_keeps_hv_safe():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        digitizer = SimDigitizerAdapter()
        experiment = Experiment(name="StopExperiment")
        ctx = TaskContext(
            task_fsm=TaskFSM(),
            resource_arbiter=ResourceArbiter(),
            workflow_run_id=1,
            task_run_id=12,
            data_path=tmpdir,
            hardware_handles={
                "experiment": experiment,
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {},
                "digitizers": {42: digitizer},
            },
        )
        task = UnifiedScanTask(
            task_run_id=12,
            params={
                "voltage_points": [400.0, 500.0],
                "trigger_mode": "software",
                "triggers_per_point": 5,
                "hv_monitoring_rate_hz": 1000.0,
            },
        )

        runner = asyncio.create_task(task.execute(ctx))
        scanner = None
        for _ in range(200):
            scanner = ctx.hardware_handles.get("scanner")
            if scanner is not None and scanner.writer is not None:
                break
            await asyncio.sleep(0)
        assert scanner is not None
        scanner.stop()
        result = await asyncio.wait_for(runner, timeout=5)

        assert result["success"] is False
        assert result["stopped"] is True
        assert ctx.task_fsm.state == TaskState.STOPPED
        assert ps.read_status(0, 1)["is_on"] is False
        assert ps._vset[1] == pytest.approx(0.0)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "stopped"
        assert manifest["points"][0]["status"] == "stopped"
        assert manifest["points"][1]["status"] == "pending"


@pytest.mark.asyncio
async def test_unified_scan_task_trip_marks_tripped():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        ps.inject_trip(0, 0)
        experiment = Experiment(name="TripExperiment")
        ctx = TaskContext(
            task_fsm=TaskFSM(),
            resource_arbiter=ResourceArbiter(),
            workflow_run_id=1,
            task_run_id=13,
            data_path=tmpdir,
            hardware_handles={
                "experiment": experiment,
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 0)],
                "vme_modules": {},
                "digitizers": {},
            },
        )
        task = UnifiedScanTask(
            task_run_id=13,
            params={
                "voltage_points": [500.0],
                "trigger_mode": "software",
                "triggers_per_point": 1,
            },
        )

        result = await task.execute(ctx)

        assert result["success"] is False
        assert result["tripped"] is True
        assert ctx.task_fsm.state == TaskState.TRIPPED
        assert ps.read_status(0, 0)["is_on"] is False
        assert ps._vset[0] == pytest.approx(0.0)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "failed"
        assert manifest["points"][0]["status"] == "failed"


@pytest.mark.asyncio
async def test_unified_scan_workflow_end_to_end():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        bridge = SimV1718Bridge(link=0)
        v965 = SimV965(base_address=0x32000000, n_channels=16)
        v965.set_hit_probability(1.0)
        tdc = SimV1x90(base_address=0x33000000, model="V1190A", n_channels=128)
        tdc.set_hit_probability(1.0)
        bridge.register_module(0x32000000, v965)
        bridge.register_module(0x33000000, tdc)
        bridge.open()
        digitizer = SimDigitizer(model=27, n_channels=2)

        orchestrator = WorkflowOrchestrator(data_path=tmpdir)
        ctx = orchestrator.start_workflow(
            experiment_id=1,
            workflow_run_id=1,
            definition_version_id=1,
            tasks=[{
                "type": "scan",
                "params": {
                    "voltage_points": [200.0],
                    "trigger_mode": "software",
                    "triggers_per_point": 2,
                    "hv_monitoring_rate_hz": 1000.0,
                    "autosave_interval_events": 100,
                    "autosave_interval_seconds": 30,
                },
            }],
            experiment={"name": "E2EExperiment"},
            hardware_handles={
                "ps_interfaces": {1: ps},
                "hv_channels": [(1, 0, 1)],
                "vme_modules": {(0, 0x32000000): v965, (0, 0x33000000): tdc},
                "digitizers": {9: digitizer},
            },
        )

        await asyncio.wait_for(ctx.task_task, timeout=10)

        assert ctx.error is None
        assert ctx.experiment_fsm.state == ExperimentState.COMPLETED
        assert ctx.task_fsm.state == TaskState.FINISHED
        data_dir = Path(tmpdir) / "exp_1" / "runs" / "wfr_1"
        path = data_dir / "scan_0001_t0.root"
        assert path.exists()
        manifest = json.loads((data_dir / "manifest.json").read_text())
        assert manifest["status"] == "completed"
        assert manifest["scan_id"] == 1000
        assert manifest["total_events"] == 2
        assert digitizer.sw_triggers == 2
        with uproot.open(path) as f:
            events = f["point_000/events"]
            assert events.num_entries == 2
            assert events["event_status"].array().tolist() == [0, 0]
            assert events["vme_32000000_n_hits"].array().tolist() == [16, 16]
            assert events["vme_33000000_n_hits"].array().tolist() == [128, 128]
            assert events["digitizer_9_ch0_waveform"].num_entries == 2
            assert events["digitizer_9_ch1_waveform"].num_entries == 2
            assert f["point_000/hv_monitoring"].num_entries >= 1


def main():
    test_hv_monitor()
    test_hv_monitor_explicit_channels()
    test_scan_writer_autosave_meta()
    test_scan_writer_time_autosave()
    test_trigger_modes()
    asyncio.run(test_multi_hardware_coordination())
    asyncio.run(test_explicit_hv_channels_scan())
    asyncio.run(test_vme_alignment_mismatch_trigger_lost_and_resync())
    asyncio.run(test_sim_digitizer_integration())
    asyncio.run(test_unified_scan_task_stop_keeps_hv_safe())
    asyncio.run(test_unified_scan_task_trip_marks_tripped())
    asyncio.run(test_unified_scan_workflow_end_to_end())


if __name__ == "__main__":
    main()


class _OffsetPS(SimCaenPS):
    """Supply regulating a few volts off setpoint (within display tolerance)."""

    def read_voltage(self, slot, channel):
        return super().read_voltage(slot, channel) + 4.0


@pytest.mark.asyncio
async def test_scan_stop_during_ramp_wait_returns_promptly():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        ps.read_voltage = lambda slot, channel: 0.0  # never settles
        scanner = ExperimentScanner(
            experiment=Experiment(name="StopRamp"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=1,
            hv_channels=[(1, 0, 1)],
            ramp_timeout_seconds=30.0,
        )
        run = asyncio.create_task(scanner.run([500.0]))
        for _ in range(200):
            if scanner.writer is not None:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        scanner.stop()
        await asyncio.wait_for(run, timeout=5)

        assert ps._vset[1] == pytest.approx(0.0)
        assert ps.read_status(0, 1)["is_on"] is False
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "stopped"
        assert manifest["points"][0]["status"] == "stopped"


@pytest.mark.asyncio
async def test_scan_ramp_settles_within_display_tolerance():
    with tempfile.TemporaryDirectory() as tmpdir:
        ps = _OffsetPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        scanner = ExperimentScanner(
            experiment=Experiment(name="OffsetSettle"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=1,
            hv_channels=[(1, 0, 1)],
        )
        await asyncio.wait_for(scanner.run([500.0]), timeout=10)
        manifest = json.loads((Path(tmpdir) / "manifest.json").read_text())
        assert manifest["status"] == "completed"


def test_next_slot_anchors_schedule():
    from .scanner import _next_slot

    assert _next_slot(10.0, 1.0, 9.0) == 10.0
    assert _next_slot(10.0, 1.0, 10.4) == 11.0
    assert _next_slot(10.0, 1.0, 15.9) == 16.0
    assert _next_slot(10.0, 0.5, 10.5) == 10.5 or _next_slot(10.0, 0.5, 10.5) == 11.0


@pytest.mark.asyncio
async def test_scan_external_without_trigger_source_fails_fast():
    with tempfile.TemporaryDirectory() as tmpdir:
        scanner = ExperimentScanner(
            experiment=Experiment(name="NoSource"),
            ps_interfaces={1: SimCaenPS(n_channels=8, svmax=3000.0)},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="external",
            triggers_per_point=1,
            hv_channels=[(1, 0, 1)],
        )
        with pytest.raises(ValueError, match="External trigger mode needs"):
            await scanner.run([500.0])


@pytest.mark.asyncio
async def test_stable_run_external_without_modules_records_no_events():
    from .stable_run import StableRunScanner

    with tempfile.TemporaryDirectory() as tmpdir:
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=50000.0)
        ps.set_voltage(0, 1, 500.0)
        ps.power_on(0, 1)
        scanner = StableRunScanner(
            experiment=Experiment(name="HVOnlyStable"),
            ps_interfaces={1: ps},
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="external",
            duration_s=0.3,
            hv_channels=[(1, 0, 1)],
            hv_monitoring_rate_hz=20.0,
            env_correction_mode="off",
            on_exit="keep",
        )
        await asyncio.wait_for(scanner.run(), timeout=10)
        assert scanner.manifest.data["total_events"] == 0
        assert scanner.manifest.data["total_hv_samples"] >= 1


def test_init_digitizers_resolves_by_link_and_validates_model(monkeypatch):
    from types import SimpleNamespace

    from .dsl import DigitizerDT5742, DigitizerDT5743
    from .tasks.hardware_init import init_digitizers

    row = SimpleNamespace(
        id=9, name="dig", board_model=27, connection_type=0,
        arg="4", conet_node=0, vme_base_address=0, comment="",
    )

    class _Result:
        def first(self):
            return row

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def exec(self, statement):
            return _Result()

    monkeypatch.setattr("daq.core.db.get_session", lambda: _Session())

    class _Exp:
        digitizers = [DigitizerDT5743(name="d", link=4)]

    result = asyncio.run(init_digitizers(_Exp()))
    assert list(result) == [4]

    class _BadExp:
        digitizers = [DigitizerDT5742(name="d", link=4)]

    with pytest.raises(ValueError, match="board_model 18"):
        asyncio.run(init_digitizers(_BadExp()))


@pytest.mark.asyncio
async def test_scanner_maps_external_fast_trigger_config():
    from .dsl import DigitizerDT5742

    class _FakeDig:
        def __init__(self):
            self.write_root = True
            self.cfg = None

        async def open(self):
            pass

        async def configure(self, cfg):
            self.cfg = cfg

    fake = _FakeDig()
    experiment = Experiment(name="FastTrig")
    experiment.add_digitizer(
        DigitizerDT5742(
            name="dt",
            link=3,
            fast_trigger=True,
            fast_trigger_edge="falling",
            fast_trigger_threshold_mv=-400.0,
            fast_trigger_offset_mv=0.0,
            fast_trigger_digitizing=True,
        )
    )
    scanner = ExperimentScanner(
        experiment=experiment,
        ps_interfaces={},
        vme_modules={},
        digitizers={3: fake},
        output_dir=Path(tempfile.mkdtemp()),
        trigger_mode="external",
        triggers_per_point=7,
        hv_channels=[],
        env_correction_mode="off",
    )

    await scanner._configure_digitizers()

    assert fake.cfg["trigger_mode"] == "fast"
    assert fake.cfg["number_of_triggers"] == 7
    assert fake.cfg["fast_trigger_thresholds"] == [0x51C6, 0x51C6]
    assert fake.cfg["fast_trigger_dc_offsets"] == [0x8000, 0x8000]
    assert fake.cfg["fast_trigger_edge"] == "falling"
    assert fake.cfg["fast_trigger_digitizing"] is True
    assert fake.cfg["sampling_frequency_hz"] == 5e9


def test_x742_dc_offset_scalar_and_per_channel():
    from types import SimpleNamespace

    from ..hardware.digitizer_driver import X742Driver

    class _Dev:
        def __init__(self):
            self.offsets = []

        def read_register(self, addr):
            return 0x200

        def set_channel_dc_offset(self, ch, code):
            self.offsets.append((ch, code))

    driver = X742Driver(SimpleNamespace(model=18, channels=2))
    driver.enabled_channels = [0, 1, 2]

    dev = _Dev()
    driver.configure_triggers(dev, {"dc_offset": 0x8000})
    assert dev.offsets == [(0, 0x8000), (1, 0x8000), (2, 0x8000)]

    dev = _Dev()
    driver.configure_triggers(dev, {"dc_offset": [100, 200]})
    assert dev.offsets == [(0, 100), (1, 200)]

    with pytest.raises(ValueError, match="dc_offset"):
        driver.configure_triggers(_Dev(), {"dc_offset": [1, 2, 3, 4]})
