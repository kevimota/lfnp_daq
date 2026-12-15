"""Tests for experiment layer components."""

import asyncio
import tempfile
import os
import pytest

from .experiment.fsm import ExperimentFSM, ExperimentState, TaskFSM, TaskState
from .experiment.arbiter import ResourceArbiter
from .experiment.registry import ModuleRegistry, ModulePlugin
from .hardware.sim_power import SimCaenPS  # noqa: E402
from .hardware.vme.sim import SimV965, SimV1x90, SimV1718Bridge  # noqa: E402


@pytest.mark.asyncio
async def test_experiment_fsm_basic():
    """Test basic ExperimentFSM transitions."""
    print("\n=== Test: ExperimentFSM basic transitions ===")

    fsm = ExperimentFSM()
    assert fsm.state == ExperimentState.IDLE
    print("  ✓ Initial state: IDLE")

    # Start
    assert fsm.start(workflow_run_id=1)
    assert fsm.state == ExperimentState.RUNNING
    assert fsm.workflow_run_id == 1
    print("  ✓ Start → RUNNING")

    # Suspend/Resume
    assert fsm.suspend()
    assert fsm.state == ExperimentState.SUSPENDED
    print("  ✓ Suspend → SUSPENDED")

    assert fsm.resume()
    assert fsm.state == ExperimentState.RUNNING
    print("  ✓ Resume → RUNNING")

    # Stop sequence
    assert fsm.stop()
    assert fsm.state == ExperimentState.STOPPING
    print("  ✓ Stop → STOPPING")

    assert fsm.complete()
    assert fsm.state == ExperimentState.COMPLETED
    print("  ✓ Complete → COMPLETED")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_experiment_fsm_trip():
    """Test ExperimentFSM trip handling."""
    print("\n=== Test: ExperimentFSM trip ===")

    fsm = ExperimentFSM()
    fsm.start(workflow_run_id=1)
    assert fsm.state == ExperimentState.RUNNING

    # Trip
    assert fsm.trip("Channel 3 tripped")
    assert fsm.state == ExperimentState.TRIPPED
    assert fsm.error == "Channel 3 tripped"
    print("  ✓ Trip → TRIPPED with error message")

    # Needs operator
    assert fsm.needs_operator()
    assert fsm.state == ExperimentState.NEEDS_OPERATOR
    print("  ✓ Needs operator → NEEDS_OPERATOR")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_task_fsm():
    """Test TaskFSM transitions."""
    print("\n=== Test: TaskFSM transitions ===")

    # Test HOLD mode (for stable_run)
    fsm = TaskFSM(pause_mode="hold")
    assert fsm.state == TaskState.PENDING
    print("  ✓ Initial state: PENDING (hold mode)")

    fsm.configure()
    assert fsm.state == TaskState.CONFIGURING
    print("  ✓ Configure → CONFIGURING")

    fsm.wait()
    assert fsm.state == TaskState.WAITING
    print("  ✓ Wait → WAITING")

    fsm.acquire()
    assert fsm.state == TaskState.ACQUIRING
    print("  ✓ Acquire → ACQUIRING")

    fsm.pause()
    assert fsm.state == TaskState.PAUSED_HOLD  # Hold mode
    print("  ✓ Pause → PAUSED_HOLD")

    fsm.resume()
    assert fsm.state == TaskState.ACQUIRING
    print("  ✓ Resume → ACQUIRING")

    fsm.finish()
    assert fsm.state == TaskState.FINISHED
    print("  ✓ Finish → FINISHED")

    # Test DISCARD mode (for scan tasks)
    fsm2 = TaskFSM(pause_mode="discard")
    fsm2.configure()
    fsm2.wait()
    fsm2.acquire()
    fsm2.pause()
    assert fsm2.state == TaskState.PAUSED_DISCARD  # Discard mode
    print("  ✓ Pause (discard mode) → PAUSED_DISCARD")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_resource_arbiter():
    """Test resource arbiter lock/unlock."""
    print("\n=== Test: Resource arbiter ===")

    arbiter = ResourceArbiter()

    # Acquire resources
    resources = {
        ("ps_channel", 1, 0, 3),
        ("ps_channel", 1, 0, 4),
        ("digitizer", 1),
    }

    success, conflicts = arbiter.acquire(resources, workflow_run_id=1, task_run_id=1)
    assert success
    assert len(conflicts) == 0
    print("  ✓ Acquired 3 resources for workflow 1, task 1")

    # Try to acquire conflicting resources
    conflicting = {
        ("ps_channel", 1, 0, 3),  # Already locked
        ("vme_module", 0, 0xEE000000),
    }
    success, conflicts = arbiter.acquire(conflicting, workflow_run_id=2, task_run_id=2)
    assert not success
    assert ("ps_channel", 1, 0, 3) in conflicts
    print(f"  ✓ Conflict detected: {conflicts}")

    # Release one resource
    arbiter.release({("ps_channel", 1, 0, 3)}, workflow_run_id=1, task_run_id=1)
    print("  ✓ Released 1 resource")

    # Now the conflicting acquisition should succeed
    success, conflicts = arbiter.acquire(conflicting, workflow_run_id=2, task_run_id=2)
    assert success
    print("  ✓ Re-acquired after release")

    # List locks
    locks = arbiter.list_locks()
    assert len(locks) == 4  # 2 from workflow 1 + 2 from workflow 2
    print(f"  ✓ {len(locks)} active locks")

    # Release all for workflow 1
    arbiter.release_all(workflow_run_id=1)
    locks = arbiter.list_locks()
    assert len(locks) == 2  # Only workflow 2's locks remain
    print("  ✓ Released all locks for workflow 1")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_sim_caen_ps():
    """Test simulated CAEN HV power supply."""
    print("\n=== Test: SimCaenPS ===")

    ps = SimCaenPS(n_channels=8, svmax=3000.0, ramp_rate=5000.0)  # Fast ramp for test

    # Set voltage
    ps.set_voltage(0, 0, 500.0)
    print("  ✓ Set VSet to 500V on channel 0")

    # Power on
    ps.power_on(0, 0)
    status = ps.read_status(0, 0)
    assert status["is_on"]
    print("  ✓ Powered on channel 0")

    # Read voltage (should be ramping toward 500V)
    vmon = ps.read_voltage(0, 0)
    assert 0 <= vmon <= 500.0
    print(f"  ✓ VMon = {vmon:.1f}V (ramping)")

    # Wait for ramp to complete
    for _ in range(100):
        vmon = ps.read_voltage(0, 0)
        if abs(vmon - 500.0) < 0.1:
            break
        await asyncio.sleep(0.01)

    vmon = ps.read_voltage(0, 0)
    assert abs(vmon - 500.0) < 1.0
    print(f"  ✓ VMon settled at {vmon:.1f}V")

    # Read current
    imon = ps.read_current(0, 0)
    assert imon >= 0
    print(f"  ✓ IMon = {imon*1000:.2f} mA")

    # Trip injection
    ps.inject_trip(0, 0)
    status = ps.read_status(0, 0)
    assert status["tripped"]
    assert not status["is_on"]
    print("  ✓ Trip injected and detected")

    ps.clear_trip(0, 0)
    status = ps.read_status(0, 0)
    assert not status["tripped"]
    print("  ✓ Trip cleared")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_sim_v1718_bridge():
    """Test simulated V1718 USB-VME bridge."""
    print("\n=== Test: SimV1718Bridge ===")

    bridge = SimV1718Bridge(link=0)

    # Register simulated V965 module
    v965 = SimV965(base_address=0xEE000000, model="V965", n_channels=16)
    bridge.register_module(0xEE000000, v965)
    print("  ✓ Registered SimV965 at 0xEE000000")

    # Open bridge
    bridge.open()
    print("  ✓ Bridge opened")

    # Trigger V965
    v965.trigger()
    assert v965.data_ready()
    print("  ✓ V965 triggered, data ready")

    # Read status register
    status = bridge.read16(0xEE000000 + 0x100E)
    assert status & 1  # data_ready bit
    print("  ✓ Status register shows data_ready")

    # Read event data via BLT
    words = bridge.blt_read(0xEE000000, n_words=100)
    assert len(words) > 0
    print(f"  ✓ Read {len(words)} words via BLT")

    # Verify no more data
    assert not v965.data_ready()
    print("  ✓ Data buffer cleared")

    bridge.close()
    print("  ✓ Bridge closed")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_sim_v965_word_format():
    """Test V965 event word format."""
    print("\n=== Test: SimV965 word format ===")

    v965 = SimV965(base_address=0xEE000000, model="V965", n_channels=16)
    v965.set_hit_probability(0.5)  # 50% hit probability

    v965.trigger()
    words = v965.blt_read(0, n_words=100)

    # Verify header (kind=2)
    header = words[0]
    kind = (header >> 24) & 0x7
    assert kind == 2, f"Expected header kind=2, got {kind}"
    print(f"  ✓ Header word: kind={kind}, geo={(header >> 27) & 0x1F}")

    # Verify data words (kind=0)
    data_words = [w for w in words[1:-1] if ((w >> 24) & 0x7) == 0]
    print(f"  ✓ {len(data_words)} data words (hits)")

    # Verify end-of-block (kind=4)
    eob = words[-1]
    kind = (eob >> 24) & 0x7
    assert kind == 4, f"Expected EOB kind=4, got {kind}"
    print(f"  ✓ End-of-block word: kind={kind}, counter={eob & 0xFFFFFF}")

    print("  ✓ PASSED\n")


@pytest.mark.asyncio
async def test_module_registry():
    """Test module registry."""
    print("\n=== Test: Module registry ===")

    registry = ModuleRegistry()

    # Create a dummy plugin
    class DummyPlugin(ModulePlugin):
        def config_schema(self):
            from pydantic import BaseModel
            class Config(BaseModel):
                value: int
            return Config

        def resource_keys(self, cfg):
            return {("dummy", cfg["value"])}

        def output_branches(self, cfg):
            return {}

        def create_driver(self, cfg, sim=False):
            return None

    # Register plugin
    plugin = DummyPlugin()
    registry.register("dummy", plugin)
    assert "dummy" in registry.list()
    print("  ✓ Registered 'dummy' plugin")

    # Get plugin
    retrieved = registry.get("dummy")
    assert retrieved is plugin
    print("  ✓ Retrieved plugin")

    # Test resource keys
    keys = plugin.resource_keys({"value": 42})
    assert ("dummy", 42) in keys
    print(f"  ✓ Resource keys: {keys}")

    print("  ✓ PASSED\n")


async def main():
    """Run all experiment layer tests."""
    await test_experiment_fsm_basic()
    await test_experiment_fsm_trip()
    await test_task_fsm()
    await test_resource_arbiter()
    await test_sim_caen_ps()
    await test_sim_v1718_bridge()
    await test_sim_v965_word_format()
    await test_module_registry()


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
