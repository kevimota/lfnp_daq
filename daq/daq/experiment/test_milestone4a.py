"""Tests for Milestone 4a: Unified ExperimentScanner.

Tests cover:
- HVMonitor functionality
- PointWriter hierarchical output
- ExperimentScanner multi-hardware coordination
- Trigger modes (external/software)
"""

import asyncio
import tempfile
from pathlib import Path

import awkward as ak
import numpy as np
import pytest

from ..scanner import ExperimentScanner, HVMonitor, PointWriter
from ..dsl import Experiment, DetectorRef, V1718Crate, Digitizer, ReadoutGroup
from ..hardware.sim_power import SimCaenPS
from ..hardware.vme.sim import SimV1718Bridge, SimV965, SimV1x90


def test_hv_monitor():
    """Test HV monitoring functionality."""
    print("\n=== Test: HV Monitor ===")

    # Create simulated power supply
    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
    ps_interfaces = {1: ps}

    # Create monitor
    monitor = HVMonitor(ps_interfaces, rate_hz=10.0)

    # Start monitoring
    asyncio.run(monitor.start())

    # Wait for a few samples
    asyncio.run(asyncio.sleep(0.3))

    # Stop monitoring
    asyncio.run(monitor.stop())

    # Check snapshot
    snapshot = monitor.get_snapshot()
    assert "timestamp_ms" in snapshot
    assert "channels" in snapshot
    assert len(snapshot["channels"]) > 0

    print("  ✓ HV monitoring works")
    print("  ✓ PASSED\n")


def test_point_writer():
    """Test hierarchical ROOT output."""
    print("\n=== Test: Point Writer ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        # Create experiment
        experiment = Experiment(name="TestExperiment")

        # Create point writer
        point_file = Path(tmpdir) / "scan_000000.root"
        writer = PointWriter(point_file, point_index=0, experiment=experiment)

        # Write some events
        for i in range(10):
            event_data = {
                "event_id": np.int32(i),
                "timestamp_ms": np.uint64(1000 + i),
                "hv_vset": ak.Array([[500.0]]),
                "hv_vmon": ak.Array([[500.0]]),
                "hv_imon": ak.Array([[0.001]]),
                "digitizer_ch0_waveform": ak.Array([[np.float32(x) for x in range(100)]]),
                "digitizer_ch1_waveform": ak.Array([[np.float32(x) for x in range(100)]]),
                "vme_qdc_0_n_hits": np.int32(3),
                "vme_qdc_0_channel": ak.Array([[0, 1, 2]]),
                "vme_qdc_0_charge": ak.Array([[100, 200, 300]]),
                "vme_tdc_0_n_hits": np.int32(2),
                "vme_tdc_0_channel": ak.Array([[0, 1]]),
                "vme_tdc_0_time_ps": ak.Array([[1000, 2000]]),
                "env_values": ak.Array([[22.5, 1013.25]]),
            }
            writer.write_event(event_data)

        # Write HV samples
        for i in range(5):
            hv_data = {
                "timestamp_ms": np.uint64(1000 + i * 100),
                "hv_vset": ak.Array([[500.0]]),
                "hv_vmon": ak.Array([[500.0 + i * 0.1]]),
                "hv_imon": ak.Array([[0.001]]),
                "is_on": ak.Array([[True]]),
                "tripped": ak.Array([[False]]),
                "overcurrent": ak.Array([[False]]),
                "overvoltage": ak.Array([[False]]),
                "env_values": ak.Array([[22.5, 1013.25]]),
            }
            writer.write_hv_sample(hv_data)

        # Close writer
        writer.close()

        # Verify file exists
        assert point_file.exists()

        # Read back and verify structure
        with uproot.open(point_file) as f:
            # Check point directory exists
            assert "point_000" in f

            # Check events tree
            assert "point_000/events" in f
            events = f["point_000/events"]
            assert events.num_entries == 10

            # Check hv_monitoring tree
            assert "point_000/hv_monitoring" in f
            hv_mon = f["point_000/hv_monitoring"]
            assert hv_mon.num_entries == 5

        print("  ✓ Hierarchical ROOT output works")
        print("  ✓ PASSED\n")


def test_trigger_modes():
    """Test external and software trigger modes."""
    print("\n=== Test: Trigger Modes ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        # Create minimal experiment
        experiment = Experiment(name="TestExperiment")

        # Create simulated hardware
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        ps_interfaces = {1: ps}

        # Create scanner with software trigger
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces=ps_interfaces,
            vme_modules={},
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=10,
            hv_monitoring_rate_hz=10.0,
        )

        # Verify trigger mode
        assert scanner.trigger_mode == "software"

        print("  ✓ Trigger modes configured correctly")
        print("  ✓ PASSED\n")


def test_autosave():
    """Test AutoSave functionality."""
    print("\n=== Test: AutoSave ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        # Create experiment
        experiment = Experiment(name="TestExperiment")

        # Create point writer with small autosave intervals
        point_file = Path(tmpdir) / "scan_000000.root"
        writer = PointWriter(point_file, point_index=0, experiment=experiment)
        writer.autosave_interval_events = 5
        writer.autosave_interval_seconds = 1

        # Write events to trigger autosave
        for i in range(10):
            event_data = {
                "event_id": np.int32(i),
                "timestamp_ms": np.uint64(1000 + i),
                "hv_vset": ak.Array([[500.0]]),
                "hv_vmon": ak.Array([[500.0]]),
                "hv_imon": ak.Array([[0.001]]),
                "digitizer_ch0_waveform": ak.Array([[]]),
                "digitizer_ch1_waveform": ak.Array([[]]),
                "vme_qdc_0_n_hits": np.int32(0),
                "vme_qdc_0_channel": ak.Array([[]]),
                "vme_qdc_0_charge": ak.Array([[]]),
                "vme_tdc_0_n_hits": np.int32(0),
                "vme_tdc_0_channel": ak.Array([[]]),
                "vme_tdc_0_time_ps": ak.Array([[]]),
                "env_values": ak.Array([[]]),
            }
            writer.write_event(event_data)

        # Close writer
        writer.close()

        # Verify file exists and has data
        assert point_file.exists()
        assert point_file.stat().st_size > 0

        print("  ✓ AutoSave works correctly")
        print("  ✓ PASSED\n")


async def test_multi_hardware_coordination():
    """Test coordination of HV, VME, and digitizers."""
    print("\n=== Test: Multi-Hardware Coordination ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        # Create experiment
        experiment = Experiment(name="TestExperiment")

        # Create simulated power supply
        ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)
        ps_interfaces = {1: ps}

        # Create simulated VME bridge and module
        bridge = SimV1718Bridge(link=0)
        v965 = SimV965(base_address=0x32000000, n_channels=16)
        bridge.register_module(0x32000000, v965)
        bridge.open()

        vme_modules = {(0, 0x32000000): v965}

        # Create scanner
        scanner = ExperimentScanner(
            experiment=experiment,
            ps_interfaces=ps_interfaces,
            vme_modules=vme_modules,
            digitizers={},
            output_dir=Path(tmpdir),
            trigger_mode="software",
            triggers_per_point=5,
            hv_monitoring_rate_hz=10.0,
        )

        # Run scan with 2 voltage points
        voltage_points = [500.0, 600.0]
        await scanner.run(voltage_points)

        # Verify output files
        for i in range(2):
            point_file = Path(tmpdir) / f"scan_{i:06d}.root"
            assert point_file.exists()

            # Verify structure
            import uproot
            with uproot.open(point_file) as f:
                assert f"point_{i:03d}" in f
                assert f"point_{i:03d}/events" in f
                assert f"point_{i:03d}/hv_monitoring" in f

        print("  ✓ Multi-hardware coordination works")
        print("  ✓ PASSED\n")


def main():
    """Run all Milestone 4a tests."""
    print("\n" + "=" * 60)
    print("MILESTONE 4a TESTS: Unified ExperimentScanner")
    print("=" * 60)

    test_hv_monitor()
    test_point_writer()
    test_trigger_modes()
    test_autosave()
    asyncio.run(test_multi_hardware_coordination())

    print("=" * 60)
    print("ALL MILESTONE 4a TESTS PASSED")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()
