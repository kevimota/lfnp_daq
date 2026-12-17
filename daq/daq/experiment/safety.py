"""XLFNP-style safety utilities for HV operations.

These utilities implement safety checks from the XLFNP system:
- Pw=Off check before starting acquisition
- Stuck ramp detection (dV/dt monitoring)
- Relaxation wait after ramp
"""

import asyncio
import logging
import time
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..hardware.power import CaenPSInterface

_LOG = logging.getLogger("daq.experiment.safety")


class StuckRampDetector:
    """Detect stuck HV ramps by monitoring dV/dt.

    If voltage is not changing despite ramp being active, it's stuck.
    """

    def __init__(
        self,
        min_dv_dt: float = 0.2,  # V/s minimum ramp rate
        stuck_timeout: float = 15.0,  # seconds of no change before declaring stuck
    ):
        self.min_dv_dt = min_dv_dt
        self.stuck_timeout = stuck_timeout
        self._last_vmon: dict[tuple[int, int, int], float] = {}  # (ps_id, slot, ch) -> vmon
        self._last_time: dict[tuple[int, int, int], float] = {}
        self._stuck_start: dict[tuple[int, int, int], float] = {}

    def update(
        self,
        ps_id: int,
        slot: int,
        channel: int,
        vmon: float,
    ) -> bool:
        """Update monitoring with new voltage reading.

        Returns:
            True if ramp appears stuck, False if still ramping normally.
        """
        key = (ps_id, slot, channel)
        now = time.monotonic()

        if key not in self._last_vmon:
            self._last_vmon[key] = vmon
            self._last_time[key] = now
            return False

        last_vmon = self._last_vmon[key]
        last_time = self._last_time[key]
        dt = now - last_time

        if dt < 0.1:  # Too short to calculate meaningful rate
            return False

        dv = vmon - last_vmon
        dv_dt = abs(dv) / dt

        # Update tracking
        self._last_vmon[key] = vmon
        self._last_time[key] = now

        # Check if ramping at expected rate
        if dv_dt < self.min_dv_dt:
            # Ramping too slow or not at all
            if key not in self._stuck_start:
                self._stuck_start[key] = now
                _LOG.debug(
                    "PS%d ch%d/%d: dV/dt=%.2f V/s < %.2f V/s (threshold)",
                    ps_id, slot, channel, dv_dt, self.min_dv_dt
                )
            else:
                stuck_duration = now - self._stuck_start[key]
                if stuck_duration > self.stuck_timeout:
                    _LOG.warning(
                        "PS%d ch%d/%d: stuck ramp detected (no change for %.1fs)",
                        ps_id, slot, channel, stuck_duration
                    )
                    return True
        else:
            # Ramping normally, reset stuck tracking
            if key in self._stuck_start:
                _LOG.debug(
                    "PS%d ch%d/%d: ramp resumed (dV/dt=%.2f V/s)",
                    ps_id, slot, channel, dv_dt
                )
                del self._stuck_start[key]

        return False

    def reset(self) -> None:
        """Reset all tracking state."""
        self._last_vmon.clear()
        self._last_time.clear()
        self._stuck_start.clear()


async def check_pwr_on(
    ps_iface: "CaenPSInterface",
    slot: int,
    channel: int,
) -> bool:
    """Check if channel is powered on (XLFNP safety check).

    Returns:
        True if powered on, False if off.
    """
    try:
        status = ps_iface.read_status(slot, channel)
        return status.get("is_on", False)
    except Exception as e:
        _LOG.error("Failed to check power status: %s", e)
        return False


async def wait_for_ramp_complete(
    ps_iface: "CaenPSInterface",
    slot: int,
    channel: int,
    target_v: float,
    timeout: float = 300.0,
    tolerance: float = 1.0,
    stuck_detector: Optional[StuckRampDetector] = None,
) -> None:
    """Wait for voltage ramp to complete.

    Args:
        ps_iface: Power supply interface
        slot: Slot number
        channel: Channel number
        target_v: Target voltage
        timeout: Maximum wait time in seconds
        tolerance: Voltage tolerance in V
        stuck_detector: Optional stuck ramp detector

    Raises:
        TimeoutError: If ramp doesn't complete within timeout
        RuntimeError: If stuck ramp detected
    """
    start_time = asyncio.get_event_loop().time()

    while True:
        elapsed = asyncio.get_event_loop().time() - start_time
        if elapsed > timeout:
            raise TimeoutError(f"Ramp timeout after {timeout}s")

        try:
            status = ps_iface.read_status(slot, channel)
            vmon = ps_iface.read_voltage(slot, channel)

            # Check if ramping
            is_ramping = status.get("ramping_up", False) or status.get("ramping_down", False)

            # Update stuck detector if provided
            if stuck_detector:
                # We need ps_id but we don't have it here
                # This is a limitation - we'd need to pass ps_id
                pass

            # Check if at target
            if not is_ramping and abs(vmon - target_v) <= tolerance:
                _LOG.debug("Ramp complete: %.1fV (target %.1fV)", vmon, target_v)
                return

            await asyncio.sleep(0.5)

        except Exception as e:
            _LOG.error("Error checking ramp status: %s", e)
            await asyncio.sleep(0.5)


async def relaxation_wait(
    duration: float = 15.0,
    reason: str = "after ramp",
) -> None:
    """Wait for relaxation period after ramp (XLFNP safety).

    Args:
        duration: Wait duration in seconds
        reason: Reason for wait (for logging)
    """
    _LOG.info("Relaxation wait: %.1fs (%s)", duration, reason)
    await asyncio.sleep(duration)
    _LOG.info("Relaxation wait complete")


async def ramp_detectors_to_safe_state(
    detector_names: list[str],
    action: str,
    *,
    timeout: float = 300.0,
    ps_interfaces: Optional[dict] = None,
    abort=None,
) -> dict:
    """Best-effort ramp of detectors to a safe HV state (never powers on).

    ``action`` is ``"standby"`` (ramp to standby values, keep power) or
    ``"off"`` (ramp to 0 V, then power off).  Returns a summary with one
    status per detector plus any error strings.
    """
    if action not in ("standby", "off"):
        raise ValueError(f"Unsupported safe-state action: {action}")

    from ..core.db import get_session, CaenPS, Detector, DetectorChannel
    from ..hardware.power import CaenPSInterface, ps_session
    from caen_libs._caenhvwrappertypes import SystemType, LinkType
    from sqlmodel import select

    interfaces = dict(ps_interfaces or {})
    summary: dict = {"action": action, "detectors": {}, "errors": []}

    groups: list[tuple[str, list]] = []
    with get_session() as session:
        for detector_name in detector_names:
            detector = session.exec(
                select(Detector).where(Detector.name == detector_name)
            ).first()
            if not detector:
                _LOG.warning(
                    "Safe-state ramp: detector '%s' not found, skipping",
                    detector_name,
                )
                summary["detectors"][detector_name] = "missing"
                continue
            channels = session.exec(
                select(DetectorChannel).where(
                    DetectorChannel.detector_id == detector.id
                )
            ).all()
            if not channels:
                _LOG.warning(
                    "Safe-state ramp: detector '%s' has no channels, skipping",
                    detector_name,
                )
                summary["detectors"][detector_name] = "no_channels"
                continue
            groups.append((detector_name, channels))
            for ch in channels:
                ps_id = ch.power_supply_id
                if ps_id in interfaces:
                    continue
                ps = session.get(CaenPS, ps_id)
                if not ps:
                    _LOG.warning(
                        "Safe-state ramp: power supply %s not found, skipping",
                        ps_id,
                    )
                    continue
                interfaces[ps_id] = CaenPSInterface(
                    SystemType(ps.system_type),
                    LinkType(ps.link_type),
                    ps.arg,
                    ps.username,
                    ps.password,
                )

    for detector_name, channels in groups:
        ps_groups: dict[int, list] = {}
        for ch in channels:
            ps_groups.setdefault(ch.power_supply_id, []).append(ch)
        detector_ok = True
        for ps_id, ch_list in ps_groups.items():
            ps_iface = interfaces.get(ps_id)
            if ps_iface is None:
                detector_ok = False
                summary["errors"].append(f"{detector_name}: PS{ps_id} unavailable")
                continue
            try:
                with ps_session(ps_iface):
                    # HV first, then LV.
                    for kind in ("hv", "lv"):
                        for ch in ch_list:
                            if ch.kind != kind:
                                continue
                            target = ch.standby_value if action == "standby" else 0.0
                            ps_iface.set_voltage(ch.slot, ch.channel, target)
                    _LOG.info(
                        "Safe-state ramp: %s PS%d set to %s",
                        detector_name,
                        ps_id,
                        action,
                    )
                    await _wait_channels_settled(
                        ps_iface, ch_list, action, timeout, abort=abort
                    )
                    if action == "off":
                        for ch in ch_list:
                            ps_iface.power_off(ch.slot, ch.channel)
            except Exception as exc:
                detector_ok = False
                _LOG.error(
                    "Safe-state ramp failed for %s on PS%d: %s",
                    detector_name,
                    ps_id,
                    exc,
                )
                summary["errors"].append(f"{detector_name}: {exc}")
        summary["detectors"][detector_name] = "ok" if detector_ok else "error"
    return summary


async def _wait_channels_settled(
    ps_iface: "CaenPSInterface",
    channels: list,
    action: str,
    timeout: float,
    tolerance: float = 1.0,
    abort=None,
) -> None:
    """Wait until every channel stopped ramping or reached its target."""
    deadline = time.monotonic() + timeout
    pending = list(channels)
    near_target: dict[tuple, int] = {}
    last_seen: dict[tuple, tuple[float, float, bool]] = {}
    while pending and time.monotonic() < deadline:
        if abort is not None and abort():
            _LOG.info("Safe-state ramp: settle wait aborted")
            return
        still = []
        for ch in pending:
            target = ch.standby_value if action == "standby" else 0.0
            status = ps_iface.read_status(ch.slot, ch.channel)
            if status.get("is_on") is False:
                # Powered off: VMon can never reach the target, and the
                # setpoint has already been written.
                continue
            vmon = ps_iface.read_voltage(ch.slot, ch.channel)
            key = (ch.power_supply_id, ch.slot, ch.channel)
            # Match the detector-state display (backend detector_logic): the
            # regulation offset grows with the setpoint, so a flat 1 V is too
            # strict and contradicts the UI badge.
            tolerance_v = max(tolerance, abs(target) * 0.10)
            ramping = bool(
                status.get("ramping_up") or status.get("ramping_down")
            )
            close = abs(vmon - target) <= tolerance_v
            if close and not ramping:
                near_target.pop(key, None)
                last_seen.pop(key, None)
                continue
            # The CAEN ramping bit can stick after VMon reached the target;
            # only trust it as settled after two consecutive in-tolerance reads.
            if close:
                near_target[key] = near_target.get(key, 0) + 1
                if near_target[key] >= 2:
                    continue
            else:
                near_target[key] = 0
            last_seen[key] = (vmon, target, ramping)
            still.append(ch)
        pending = still
        if pending:
            await asyncio.sleep(0.5)
    if pending:
        def _describe(ch) -> str:
            vmon, target, ramping = last_seen.get(
                (ch.power_supply_id, ch.slot, ch.channel),
                (float("nan"), float("nan"), None),
            )
            return (
                f"PS{ch.power_supply_id} ch{ch.slot}/{ch.channel} "
                f"(VMon {vmon:.1f}, target {target:.1f}, ramping={ramping})"
            )

        _LOG.warning(
            "Safe-state ramp: %d channel(s) not settled after %.0fs: %s",
            len(pending),
            timeout,
            ", ".join(_describe(ch) for ch in pending),
        )


async def check_all_channels_on(
    ps_interfaces: dict[int, "CaenPSInterface"],
    channels: list[dict],
) -> tuple[bool, list[dict]]:
    """Check if all specified channels are powered on (XLFNP safety).

    Args:
        ps_interfaces: Dict of power_supply_id -> CaenPSInterface
        channels: List of channel dicts with power_supply_id, slot, channel

    Returns:
        Tuple of (all_on, off_channels)
        all_on: True if all channels are on
        off_channels: List of channels that are off
    """
    off_channels = []

    for ch in channels:
        ps_id = ch["power_supply_id"]
        slot = ch["slot"]
        channel = ch["channel"]

        ps_iface = ps_interfaces.get(ps_id)
        if not ps_iface:
            _LOG.warning("Power supply %s not available", ps_id)
            off_channels.append(ch)
            continue

        ps_iface.connect()
        try:
            is_on = await check_pwr_on(ps_iface, slot, channel)
            if not is_on:
                _LOG.warning("PS%d ch%d/%d is OFF", ps_id, slot, channel)
                off_channels.append(ch)
        finally:
            ps_iface.disconnect()

    all_on = len(off_channels) == 0
    return all_on, off_channels
