"""Pure detector-state helpers (no hardware, no database imports).

Kept dependency-free so the state derivation can be unit-tested without a
running DAQ or PostgreSQL.
"""

from __future__ import annotations

#: A channel counts as "at setpoint" when the measured value is within the
#: larger of these bounds. The power supply does the actual regulation; this is
#: only used to label the detector Standby / Working / Mixed for the operator.
TOLERANCE_ABS = 1.0
TOLERANCE_REL = 0.01


def _get(channel, name):
    return channel[name] if isinstance(channel, dict) else getattr(channel, name)


def _close(measured: float, target: float) -> bool:
    return abs(measured - target) <= max(TOLERANCE_ABS, abs(target) * TOLERANCE_REL)


def channel_key(channel) -> tuple[int, int, int]:
    return (
        _get(channel, "power_supply_id"),
        _get(channel, "slot"),
        _get(channel, "channel"),
    )


def validate_setpoint(value: float, vmax: float | None) -> str | None:
    """Return an error message when ``value`` is outside the channel limits."""
    if value < 0:
        return f"setpoint {value} is negative"
    if vmax is None:
        return None
    if vmax > 0 and value > vmax:
        return f"setpoint {value} exceeds SVMax {vmax}"
    return None


def derive_detector_state(channels, readings) -> str:
    """Derive one detector state from channel metadata and live readings.

    ``channels`` is an iterable of objects/dicts exposing ``power_supply_id``,
    ``slot``, ``channel``, ``standby_value`` and ``working_value``.
    ``readings`` maps ``(power_supply_id, slot, channel)`` to a dict with
    ``vmon``, ``ramping``, ``tripped`` and optional ``error``.
    """
    channels = list(channels)
    if not channels:
        return "unknown"

    at_standby = True
    at_working = True
    for channel in channels:
        reading = readings.get(channel_key(channel))
        if not reading or reading.get("error"):
            return "unknown"
        if reading.get("tripped"):
            return "error"
        if reading.get("ramping"):
            return "ramping"
        vmon = reading.get("vmon")
        if vmon is None:
            return "unknown"
        if not _close(vmon, _get(channel, "standby_value")):
            at_standby = False
        if not _close(vmon, _get(channel, "working_value")):
            at_working = False

    if at_standby:
        return "standby"
    if at_working:
        return "working"
    return "mixed"
