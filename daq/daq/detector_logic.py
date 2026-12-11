"""Pure detector-control helpers (no CAEN, no database imports).

Unit-tested without hardware. The hardware calls live in ``api/detectors.py``.
"""

from __future__ import annotations

#: Safety ordering. Power up low voltage first, power down high voltage first.
ORDER_TO_ON = ("lv", "hv")
ORDER_TO_STANDBY = ("hv", "lv")


def kind_order(direction: str) -> tuple[str, str]:
    return ORDER_TO_STANDBY if direction == "to_standby" else ORDER_TO_ON


def validate_setpoint(value: float, vmax: float | None) -> str | None:
    """Return an error message when ``value`` is outside the channel limits."""
    if value < 0:
        return f"target {value} is negative"
    if vmax is not None and vmax > 0 and value > vmax:
        return f"target {value} exceeds SVMax {vmax}"
    return None

