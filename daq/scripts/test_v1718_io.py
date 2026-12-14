#!/usr/bin/env python3
"""V1718 bridge-only I/O test: pulsers and scaler.

Needs no VME module. By default it configures both pulsers and the scaler and
reads the settings back. With --loopback it routes Pulser A to O0, expects a
LEMO cable from O0 to IN0, and counts hits for --seconds.

    uv run python scripts/test_v1718_io.py --link 0
    uv run python scripts/test_v1718_io.py --link 0 --loopback --seconds 1

Exit code 0 on success; 1 on any failure.
"""
import argparse
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from caen_libs.caenvme import (  # noqa: E402
    IOSources,
    OutputSelect,
    PulserSelect,
    TimeUnits,
)
from daq.hardware.vme.v1718 import V1718Bridge  # noqa: E402

_LOG = logging.getLogger("v1718_io")

# Pulser A: 25 * 410 us = 10.25 ms period, 410 us width (~97 Hz).
PERIOD = 25
WIDTH = 1
UNIT = TimeUnits.T410_US
EXPECTED_HZ = 1e6 / (PERIOD * 410.0)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="V1718 pulser/scaler I/O test")
    p.add_argument("--link", type=int, default=0, help="V1718 USB link index (default: 0)")
    p.add_argument("--loopback", action="store_true",
                   help="route Pulser A to O0 and count it on IN0 (cable required)")
    p.add_argument("--seconds", type=float, default=1.0,
                   help="scaler gate time for --loopback (default: 1.0)")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args(argv)


def test_config(bridge: V1718Bridge) -> bool:
    """Configure the pulsers/scaler and verify the readback."""
    ok = True
    want = (PERIOD, WIDTH, UNIT, 0, IOSources.MANUAL_SW, IOSources.MANUAL_SW)
    for p in (PulserSelect.A, PulserSelect.B):
        bridge.configure_pulser(p, PERIOD, WIDTH, UNIT, 0,
                                IOSources.MANUAL_SW, IOSources.MANUAL_SW)
        got = bridge.get_pulser(p)
        if got != want:
            _LOG.error("pulser %s readback %s != %s", p.name, got, want)
            ok = False
        else:
            _LOG.info("pulser %s: %s", p.name, got)

    bridge.configure_scaler(1023, True, IOSources.INPUT_SRC_0,
                            IOSources.MANUAL_SW, IOSources.MANUAL_SW)
    got = bridge.get_scaler()
    want_scaler = (1023, True, IOSources.INPUT_SRC_0,
                   IOSources.MANUAL_SW, IOSources.MANUAL_SW)
    if (got[0], bool(got[1])) + got[2:] != want_scaler:
        _LOG.error("scaler readback %s != %s", got, want_scaler)
        ok = False
    else:
        _LOG.info("scaler: %s", got)
    return ok


def route_pulser_a(bridge: V1718Bridge) -> None:
    """Send Pulser A to O0."""
    # On the V1718, MISC_SIGNALS selects the pulser mux source (Table 4.1).
    bridge.configure_output(OutputSelect.O0, source=IOSources.MISC_SIGNALS)
    _LOG.info("O0: %s", bridge.get_output_conf(OutputSelect.O0))


def test_loopback(bridge: V1718Bridge, seconds: float) -> bool:
    """Count Pulser A fed back into IN0."""
    route_pulser_a(bridge)
    bridge.configure_scaler(1023, True, IOSources.INPUT_SRC_0,
                            IOSources.MANUAL_SW, IOSources.MANUAL_SW)
    bridge.reset_scaler_count()

    bridge.start_pulser(PulserSelect.A)
    try:
        bridge.enable_scaler_gate()
        time.sleep(seconds)
    finally:
        bridge.disable_scaler_gate()
        bridge.stop_pulser(PulserSelect.A)

    count = bridge.read_scaler_count() & 0x3FF
    expected = seconds * EXPECTED_HZ
    _LOG.info("scaler count after %.2fs: %d (expected ~%.0f)", seconds, count, expected)
    if count == 0:
        _LOG.error("no counts: check the O0 -> IN0 cable and the NIM/TTL DIP switches")
        return False
    if abs(count - expected) > max(5.0, expected * 0.2):
        _LOG.warning("count is more than 20%% from the expected rate")
    return True


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    try:
        with V1718Bridge(args.link) as bridge:
            _LOG.info("V1718 link %d opened (fw=%s)", args.link, bridge.fw_release())
            ok = test_config(bridge)
            if args.loopback:
                ok = test_loopback(bridge, args.seconds) and ok
    except Exception as e:
        _LOG.error("test failed: %s", e, exc_info=args.verbose)
        return 1
    _LOG.info("V1718 I/O TEST PASSED" if ok else "V1718 I/O TEST FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
