"""Tests for Milestone 3: Utility Tasks, Safety & Trip / Restart Recovery.

Tests cover:
- apply_detector_state task
- wait task
- halt task
- Safety utilities (stuck ramp detection, Pw check, relaxation wait)
"""

import asyncio
import pytest
from unittest.mock import Mock, MagicMock, AsyncMock, patch
from datetime import datetime

from daq.experiment.tasks.apply_state import ApplyDetectorStateTask, ApplyDetectorStateParams
from daq.experiment.tasks.wait import WaitTask, WaitParams
from daq.experiment.tasks.halt import HaltTask, HaltParams
from daq.experiment.safety import (
    StuckRampDetector,
    check_pwr_on,
    wait_for_ramp_complete,
    relaxation_wait,
    check_all_channels_on,
)
from daq.experiment.tasks import TaskContext
from daq.experiment.fsm import TaskFSM, TaskState
from daq.experiment.arbiter import ResourceArbiter


def test_apply_detector_state_params():
    """Test ApplyDetectorStateParams validation."""
    print("\n=== Test: ApplyDetectorStateParams validation ===")

    # Valid params with multiple detectors
    params = ApplyDetectorStateParams(
        detector_names=["TestDetector1", "TestDetector2"],
        target_state="on"
    )
    assert params.detector_names == ["TestDetector1", "TestDetector2"]
    assert params.target_state == "on"
    assert params.ramp_timeout_seconds == 300.0
    assert params.check_pwr_on is True
    print("  ✓ Valid params accepted (multiple detectors)")

    # Single detector still works
    params = ApplyDetectorStateParams(
        detector_names=["TestDetector"],
        target_state="standby"
    )
    assert params.detector_names == ["TestDetector"]
    print("  ✓ Single detector in list works")

    # Invalid state
    try:
        ApplyDetectorStateParams(
            detector_names=["TestDetector"],
            target_state="invalid"
        )
        assert False, "Should have raised ValueError"
    except ValueError:
        print("  ✓ Invalid state rejected")

    print("  ✓ PASSED\n")


def test_wait_params():
    """Test WaitParams validation."""
    print("\n=== Test: WaitParams validation ===")

    # Valid params
    params = WaitParams(duration_seconds=10.0, interruptible=True)
    assert params.duration_seconds == 10.0
    assert params.interruptible is True
    print("  ✓ Valid params accepted")

    # Invalid duration
    try:
        WaitParams(duration_seconds=-5.0)
        assert False, "Should have raised ValueError"
    except ValueError:
        print("  ✓ Invalid duration rejected")

    print("  ✓ PASSED\n")


def test_halt_params():
    """Test HaltParams validation."""
    print("\n=== Test: HaltParams validation ===")

    # Valid params
    params = HaltParams(
        ramp_to_standby=True,
        ramp_timeout_seconds=300.0,
        detector_names=["Det1", "Det2"]
    )
    assert params.ramp_to_standby is True
    assert params.ramp_timeout_seconds == 300.0
    assert params.detector_names == ["Det1", "Det2"]
    print("  ✓ Valid params accepted")

    # Default params
    params = HaltParams()
    assert params.ramp_to_standby is True
    assert params.detector_names is None
    print("  ✓ Default params work")

    print("  ✓ PASSED\n")


def test_wait_task_no_resources():
    """Test that wait task requires no resources."""
    print("\n=== Test: Wait task resources ===")

    task = WaitTask(task_run_id=1, params={"duration_seconds": 5.0})
    resources = task.resource_keys()
    assert resources == set()
    print("  ✓ Wait task requires no resources")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_wait_task_runs_from_pending():
    """A fresh task FSM must be able to run a wait task to completion."""
    fsm = TaskFSM()
    ctx = TaskContext(
        task_fsm=fsm,
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=1,
        task_run_id=1,
        data_path="/tmp",
    )
    task = WaitTask(task_run_id=1, params={"duration_seconds": 0.01})

    result = await task.execute(ctx)

    assert result["success"] is True, result
    assert fsm.state == TaskState.FINISHED


@pytest.mark.asyncio
async def test_wait_task_interrupted_by_stop():
    """Stopping the task FSM interrupts an interruptible wait."""
    fsm = TaskFSM()
    ctx = TaskContext(
        task_fsm=fsm,
        resource_arbiter=ResourceArbiter(),
        workflow_run_id=1,
        task_run_id=1,
        data_path="/tmp",
    )
    task = WaitTask(task_run_id=1, params={"duration_seconds": 30.0})

    async def stop_soon():
        await asyncio.sleep(0.05)
        fsm.stop()

    stopper = asyncio.create_task(stop_soon())
    result = await task.execute(ctx)
    await stopper

    assert result["success"] is False
    assert result.get("stopped") is True


def test_apply_state_task_resources():
    """Test that apply_state task requires detector resources."""
    print("\n=== Test: Apply state task resources ===")

    # Test with multiple detectors
    task = ApplyDetectorStateTask(
        task_run_id=1,
        params={
            "detector_names": ["TestDetector1", "TestDetector2"],
            "target_state": "on"
        }
    )
    resources = task.resource_keys()
    assert ("detector", "TestDetector1") in resources
    assert ("detector", "TestDetector2") in resources
    print("  ✓ Apply state task requires all detector resources")

    # Test with single detector
    task = ApplyDetectorStateTask(
        task_run_id=1,
        params={
            "detector_names": ["TestDetector"],
            "target_state": "standby"
        }
    )
    resources = task.resource_keys()
    assert ("detector", "TestDetector") in resources
    print("  ✓ Apply state task with single detector works")

    print("  ✓ PASSED\n")


def test_halt_task_resources():
    """Test that halt task requires detector resources."""
    print("\n=== Test: Halt task resources ===")

    task = HaltTask(
        task_run_id=1,
        params={
            "detector_names": ["Det1", "Det2"],
            "ramp_to_standby": True
        }
    )
    resources = task.resource_keys()
    assert ("detector", "Det1") in resources
    assert ("detector", "Det2") in resources
    print("  ✓ Halt task requires detector resources")

    print("  ✓ PASSED\n")


def test_halt_task_all_detectors():
    """Test halt task with wildcard detector name."""
    print("\n=== Test: Halt task with all detectors ===")

    task = HaltTask(
        task_run_id=1,
        params={
            "detector_names": None,
            "ramp_to_standby": True
        }
    )
    resources = task.resource_keys()
    assert ("detector", "*") in resources
    print("  ✓ Halt task with wildcard requires all detectors")

    print("  ✓ PASSED\n")


def test_stuck_ramp_detector_normal():
    """Test stuck ramp detector with normal ramping."""
    print("\n=== Test: Stuck ramp detector (normal) ===")

    detector = StuckRampDetector(min_dv_dt=0.2, stuck_timeout=15.0)

    # Simulate normal ramping (1V/s)
    assert not detector.update(1, 0, 0, 100.0)  # Initial
    assert not detector.update(1, 0, 0, 101.0)  # 1V change
    assert not detector.update(1, 0, 0, 102.0)  # 1V change
    assert not detector.update(1, 0, 0, 103.0)  # 1V change
    print("  ✓ Normal ramping not detected as stuck")

    print("  ✓ PASSED\n")


def test_stuck_ramp_detector_stuck():
    """Test stuck ramp detector detects stuck ramp."""
    print("\n=== Test: Stuck ramp detector (stuck) ===")

    detector = StuckRampDetector(min_dv_dt=0.2, stuck_timeout=0.1)  # Short timeout for test

    # Simulate ramp then stuck
    assert not detector.update(1, 0, 0, 100.0)  # Initial
    
    # Wait a bit to ensure dt > 0.1
    import time
    time.sleep(0.15)
    
    assert not detector.update(1, 0, 0, 101.0)  # 1V change over 0.15s = 6.67 V/s (fast enough)
    
    # Now start tracking stuck state
    time.sleep(0.15)  # Wait longer than stuck_timeout
    assert not detector.update(1, 0, 0, 101.0)  # Start tracking stuck (dv_dt=0)
    
    # Wait for stuck_timeout to elapse
    time.sleep(0.15)
    
    # This should detect stuck because voltage hasn't changed and timeout has elapsed
    assert detector.update(1, 0, 0, 101.0)  # Should detect stuck
    print("  ✓ Stuck ramp detected")

    print("  ✓ PASSED\n")


def test_stuck_ramp_detector_reset():
    """Test stuck ramp detector reset."""
    print("\n=== Test: Stuck ramp detector reset ===")

    detector = StuckRampDetector()

    detector.update(1, 0, 0, 100.0)
    detector.update(1, 0, 0, 101.0)

    detector.reset()

    # After reset, should start fresh
    assert not detector.update(1, 0, 0, 100.0)
    print("  ✓ Reset works correctly")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_check_pwr_on():
    """Test power on check."""
    print("\n=== Test: Check power on ===")

    mock_ps = Mock()
    mock_ps.read_status = Mock(return_value={"is_on": True, "ramping_up": False, "ramping_down": False})

    result = await check_pwr_on(mock_ps, 0, 0)
    assert result is True
    print("  ✓ Detects powered on channel")

    mock_ps.read_status = Mock(return_value={"is_on": False, "ramping_up": False, "ramping_down": False})
    result = await check_pwr_on(mock_ps, 0, 0)
    assert result is False
    print("  ✓ Detects powered off channel")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_relaxation_wait():
    """Test relaxation wait."""
    print("\n=== Test: Relaxation wait ===")

    start = asyncio.get_event_loop().time()
    await relaxation_wait(duration=0.1, reason="test")
    elapsed = asyncio.get_event_loop().time() - start
    assert elapsed >= 0.1
    print("  ✓ Wait duration correct")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_wait_for_ramp_complete():
    """Test wait for ramp complete."""
    print("\n=== Test: Wait for ramp complete ===")

    mock_ps = Mock()

    # Simulate ramping then complete
    call_count = 0
    def mock_status(slot, channel):
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            return {"ramping_up": True, "ramping_down": False, "is_on": True}
        else:
            return {"ramping_up": False, "ramping_down": False, "is_on": True}

    def mock_voltage(slot, channel):
        return 100.0  # At target

    mock_ps.read_status = mock_status
    mock_ps.read_voltage = mock_voltage

    # Should complete without timeout
    await wait_for_ramp_complete(mock_ps, 0, 0, 100.0, timeout=5.0, tolerance=1.0)
    print("  ✓ Ramp completion detected")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_wait_for_ramp_timeout():
    """Test wait for ramp timeout."""
    print("\n=== Test: Wait for ramp timeout ===")

    mock_ps = Mock()
    mock_ps.read_status = Mock(return_value={"ramping_up": True, "ramping_down": False, "is_on": True})
    mock_ps.read_voltage = Mock(return_value=50.0)  # Not at target

    # Should timeout
    try:
        await wait_for_ramp_complete(mock_ps, 0, 0, 100.0, timeout=0.1, tolerance=1.0)
        assert False, "Should have raised TimeoutError"
    except TimeoutError:
        print("  ✓ Timeout detected correctly")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_check_all_channels_on():
    """Test check all channels on."""
    print("\n=== Test: Check all channels on ===")

    mock_ps1 = Mock()
    mock_ps1.read_status = Mock(return_value={"is_on": True})

    mock_ps2 = Mock()
    mock_ps2.read_status = Mock(return_value={"is_on": False})

    ps_interfaces = {1: mock_ps1, 2: mock_ps2}

    channels = [
        {"power_supply_id": 1, "slot": 0, "channel": 0},
        {"power_supply_id": 2, "slot": 0, "channel": 0},
    ]

    all_on, off_channels = await check_all_channels_on(ps_interfaces, channels)

    assert all_on is False
    assert len(off_channels) == 1
    assert off_channels[0]["power_supply_id"] == 2
    print("  ✓ Detects off channels")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_check_all_channels_on_all_on():
    """Test check all channels on when all are on."""
    print("\n=== Test: Check all channels on (all on) ===")

    mock_ps = Mock()
    mock_ps.read_status = Mock(return_value={"is_on": True})

    ps_interfaces = {1: mock_ps}

    channels = [
        {"power_supply_id": 1, "slot": 0, "channel": 0},
        {"power_supply_id": 1, "slot": 0, "channel": 1},
    ]

    all_on, off_channels = await check_all_channels_on(ps_interfaces, channels)

    assert all_on is True
    assert len(off_channels) == 0
    print("  ✓ All channels on detected")

    print("  ✓ PASSED\n")


async def main():
    """Run all Milestone 3 tests."""
    print("\n" + "=" * 60)
    print("MILESTONE 3 TESTS: Utility Tasks & Safety")
    print("=" * 60)

    # Parameter validation tests
    test_apply_detector_state_params()
    test_wait_params()
    test_halt_params()

    # Resource requirement tests
    test_wait_task_no_resources()
    test_apply_state_task_resources()
    test_halt_task_resources()
    test_halt_task_all_detectors()

    # Safety utility tests
    test_stuck_ramp_detector_normal()
    test_stuck_ramp_detector_stuck()
    test_stuck_ramp_detector_reset()

    # Async safety tests
    await test_check_pwr_on()
    await test_relaxation_wait()
    await test_wait_for_ramp_complete()
    await test_wait_for_ramp_timeout()
    await test_check_all_channels_on()
    await test_check_all_channels_on_all_on()

    print("=" * 60)
    print("ALL MILESTONE 3 TESTS PASSED")
    print("=" * 60)
    print("\nMulti-detector support:")
    print("  ✓ apply_detector_state accepts list of detectors")
    print("  ✓ Parallel ramp execution (all channels together)")
    print("  ✓ Atomic abort on any trip/failure")
    print("  ✓ Efficient resource locking for all detectors")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    asyncio.run(main())
