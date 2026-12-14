#!/usr/bin/env python3
"""Standalone VME smoke test.

Exercises the full V1718 bridge open -> module identify -> configure -> readout
path against physical VME modules (V965 QDC, V1190/V1290 TDC) via USB-VME bridge.

Run on the machine with VME hardware connected (CAENUSBdrvB kernel module loaded):

    uv run python scripts/smoke_vme.py --link 0 --scan
    # specific module at known base address:
    uv run python scripts/smoke_vme.py --link 0 --v965 0xEE000000 --v1190 0xEE001000 --v1290 0xEE002000

Exit code 0 on success; 1 on any failure.
"""
import argparse
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from daq.hardware.vme.v1718 import V1718Bridge  # noqa: E402
from daq.hardware.vme.v965 import V965Driver  # noqa: E402
from daq.hardware.vme.v1x90 import V1190Driver, V1290Driver, Resolution, EdgeMode  # noqa: E402

_LOG = logging.getLogger("vme_smoke")


def _log_event(ev) -> None:
    _LOG.debug("  Event: geo=%s counter=%s hits=%d errors=%d",
               ev.geo, ev.counter, len(ev.hits), len(ev.errors))
    for hit in ev.hits:
        _LOG.debug(
            "    hit ch=%s tdc=%s trailing=%s time=%d ps raw=%d "
            "width=%s ps raw_width=%s word=0x%08X",
            hit.channel, hit.tdc, hit.trailing, hit.time_ps,
            hit.raw_measurement, hit.width_ps, hit.raw_width, hit.raw_word,
        )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="VME smoke test (V1718 + V965/V1190/V1290)")
    p.add_argument("--link", type=int, default=0, help="V1718 USB link index (default: 0)")
    p.add_argument("--scan", action="store_true", help="Scan common base addresses for modules")
    p.add_argument("--v965", type=lambda x: int(x, 0), help="V965 base address (e.g. 0xEE000000)")
    p.add_argument("--v1190", type=lambda x: int(x, 0), help="V1190 base address")
    p.add_argument("--v1290", type=lambda x: int(x, 0), help="V1290 base address")
    p.add_argument("--geo", type=int, help="Geographical address to set on TDCs")
    p.add_argument("--resolution", type=int, default=100, choices=[25, 100, 200, 800],
                   help="TDC resolution in ps (default: 100)")
    p.add_argument("--edge-mode", default="trailing",
                   choices=["pair", "trailing", "leading", "both"],
                   help="TDC edge detection mode (default: trailing)")
    p.add_argument("--pair-leading-resolution", type=int,
                   help="Pair-mode leading arrival resolution in ps (required for pair)")
    p.add_argument("--pair-width-resolution", type=int,
                   help="Pair-mode pulse-width resolution in ps (required for pair)")
    p.add_argument("--trigger-matching", action="store_true", default=True,
                   help="Use trigger matching mode (default: True)")
    p.add_argument("--continuous", action="store_true",
                   help="Use continuous storage mode instead of trigger matching")
    p.add_argument("--window-width", type=int, default=500, help="Trigger window width ns (default: 500)")
    p.add_argument("--window-offset", type=int, default=-1000, help="Trigger window offset ns (default: -1000)")
    p.add_argument("--read-events", type=int, default=10, help="Number of events to read per module (default: 10)")
    p.add_argument("--timeout", type=float, default=10.0, help="Readout timeout seconds (default: 10)")
    p.add_argument("--verbose", action="store_true")
    return p.parse_args(argv)


def scan_for_modules(bridge: V1718Bridge, addresses: list[int]) -> dict[int, str]:
    """Scan a list of base addresses for known VME modules.

    Returns dict of address -> module_type.
    """
    found = {}
    for addr in addresses:
        try:
            # Try reading board ID register for V1190/V1290 (0x4030 = vers, 0x4034/38/3C = board_id)
            # V1190 board_id = 0x04A6, V1290 board_id = 0x050A
            # V965 board_id at 0x803A/3E = 0x03C5
            board_id_low = bridge.read16(addr + 0x803E)
            board_id_high = bridge.read16(addr + 0x803A)
            board_id = (board_id_high << 8) | board_id_low

            if board_id == 0x03C5:
                found[addr] = "V965"
                _LOG.info("Found V965 at 0x%08X", addr)
            elif board_id in (0x04A6, 0x050A):
                # Need to check vers register at 0x4030 to distinguish V1190 vs V1290
                vers = bridge.read16(addr + 0x4030)
                if board_id == 0x04A6:
                    found[addr] = "V1190" if vers in (0x00, 0x01) else "V1190"
                    _LOG.info("Found V1190 (vers=0x%02X) at 0x%08X", vers, addr)
                else:
                    found[addr] = "V1290" if vers in (0x00, 0x02) else "V1290"
                    _LOG.info("Found V1290 (vers=0x%02X) at 0x%08X", vers, addr)
        except Exception as e:
            _LOG.debug("No module at 0x%08X: %s", addr, e)
    return found


def test_v965(bridge: V1718Bridge, addr: int, args) -> bool:
    """Test V965 QDC module."""
    _LOG.info("Testing V965 at 0x%08X", addr)
    try:
        driver = V965Driver(bridge, addr)
        info = driver.identify()
        _LOG.info("  Model: %s, Channels: %d", info["model"], info["n_channels"])

        # Configure with reasonable defaults
        driver.configure({
            "iped": 180,
            "fast_clear_us": 10.0,
            "window_us": 15.0,
            "threshold_step": 16,
            "channels": [
                {"channel": 0, "threshold_high": 100, "threshold_low": 20},
                {"channel": 1, "threshold_high": 100, "threshold_low": 20},
            ],
        })
        _LOG.info("  Configured successfully")

        # Try reading a few events (in continuous mode for testing)
        _LOG.info("  Reading %d events...", args.read_events)
        events_read = 0
        deadline = time.monotonic() + args.timeout
        while events_read < args.read_events and time.monotonic() < deadline:
            words = driver.read_raw_d32(1024)
            if words:
                events = driver.decode(words)
                events_read += len(events)
                _LOG.debug("  Read %d events, total=%d", len(events), events_read)
            else:
                time.sleep(0.01)
        _LOG.info("  Read %d events in %.2fs", events_read, args.timeout - (deadline - time.monotonic()))
        return True

    except Exception as e:
        _LOG.error("  V965 test FAILED: %s", e)
        return False


def test_v1190(bridge: V1718Bridge, addr: int, args) -> bool:
    """Test V1190 TDC module."""
    _LOG.info("Testing V1190 at 0x%08X", addr)
    try:
        driver = V1190Driver(bridge, addr)
        info = driver.identify()
        _LOG.info("  Model: %s, Channels: %d, TDCs: %d", info["model"], info["n_channels"], info["n_tdcs"])

        edge_mode = getattr(EdgeMode, args.edge_mode.upper())

        cfg = {
            "trigger_matching": args.trigger_matching,
            "resolution_ps": args.resolution,
            "edge_mode": edge_mode,
            "window_width_ns": args.window_width,
            "window_offset_ns": args.window_offset,
            "geo": args.geo,
        }
        if edge_mode == EdgeMode.PAIR:
            cfg["pair_leading_resolution_ps"] = args.pair_leading_resolution
            cfg["pair_width_resolution_ps"] = args.pair_width_resolution
        driver.configure(cfg)
        _LOG.info("  Configured: res=%dps edge=%s mode=%s",
                  args.resolution, args.edge_mode,
                  "trigger_matching" if args.trigger_matching else "continuous")

        # Read events
        _LOG.info("  Reading %d events...", args.read_events)
        events_read = 0
        deadline = time.monotonic() + args.timeout
        while events_read < args.read_events and time.monotonic() < deadline:
            try:
                events = driver.read_events(blt=True)
                if events:
                    events_read += len(events)
                    for ev in events:
                        _log_event(ev)
                else:
                    time.sleep(0.01)
            except Exception as e:
                _LOG.debug("  Read cycle: %s", e)
                time.sleep(0.01)
        _LOG.info("  Read %d events", events_read)
        return True

    except Exception as e:
        _LOG.error("  V1190 test FAILED: %s", e)
        return False


def test_v1290(bridge: V1718Bridge, addr: int, args) -> bool:
    """Test V1290 TDC module."""
    _LOG.info("Testing V1290 at 0x%08X", addr)
    try:
        driver = V1290Driver(bridge, addr)
        info = driver.identify()
        _LOG.info("  Model: %s, Channels: %d, TDCs: %d", info["model"], info["n_channels"], info["n_tdcs"])

        edge_mode = getattr(EdgeMode, args.edge_mode.upper())

        cfg = {
            "trigger_matching": args.trigger_matching,
            "resolution_ps": args.resolution,
            "edge_mode": edge_mode,
            "window_width_ns": args.window_width,
            "window_offset_ns": args.window_offset,
            "geo": args.geo,
        }
        if edge_mode == EdgeMode.PAIR:
            cfg["pair_leading_resolution_ps"] = args.pair_leading_resolution
            cfg["pair_width_resolution_ps"] = args.pair_width_resolution
        driver.configure(cfg)
        _LOG.info("  Configured: res=%dps edge=%s mode=%s",
                  args.resolution, args.edge_mode,
                  "trigger_matching" if args.trigger_matching else "continuous")

        # Read events
        _LOG.info("  Reading %d events...", args.read_events)
        events_read = 0
        deadline = time.monotonic() + args.timeout
        while events_read < args.read_events and time.monotonic() < deadline:
            try:
                events = driver.read_events(blt=True)
                if events:
                    events_read += len(events)
                    for ev in events:
                        _log_event(ev)
                else:
                    time.sleep(0.01)
            except Exception as e:
                _LOG.debug("  Read cycle: %s", e)
                time.sleep(0.01)
        _LOG.info("  Read %d events", events_read)
        return True

    except Exception as e:
        _LOG.error("  V1290 test FAILED: %s", e)
        return False


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    # Default addresses to scan if --scan is used
    default_addresses = [
        0xEE000000, 0xEE001000, 0xEE002000, 0xEE003000,
        0xEE010000, 0xEE020000, 0xEE030000,
        0xEF000000, 0xEF001000,
    ]

    try:
        bridge = V1718Bridge(args.link).open()
        _LOG.info("V1718 bridge opened: link=%d fw=%s", args.link, bridge.fw_release())

        # Determine which modules to test
        test_modules = {}

        if args.scan:
            _LOG.info("Scanning for modules...")
            found = scan_for_modules(bridge, default_addresses)
            for addr, mtype in found.items():
                if mtype == "V965":
                    test_modules["v965"] = (addr, mtype)
                elif mtype == "V1190":
                    test_modules["v1190"] = (addr, mtype)
                elif mtype == "V1290":
                    test_modules["v1290"] = (addr, mtype)

        # Explicit addresses override scan
        if args.v965:
            test_modules["v965"] = (args.v965, "V965")
        if args.v1190:
            test_modules["v1190"] = (args.v1190, "V1190")
        if args.v1290:
            test_modules["v1290"] = (args.v1290, "V1290")

        if not test_modules:
            _LOG.error("No modules to test. Use --scan or specify --v965/--v1190/--v1290")
            return 1

        # Adjust trigger_matching if --continuous specified
        if args.continuous:
            args.trigger_matching = False

        if args.edge_mode == "pair":
            missing = [flag for flag, value in (
                ("--pair-leading-resolution", args.pair_leading_resolution),
                ("--pair-width-resolution", args.pair_width_resolution),
            ) if value is None]
            if missing:
                _LOG.error("--edge-mode pair requires %s", " and ".join(missing))
                return 1

        # Run tests
        all_passed = True
        if "v965" in test_modules:
            addr, _ = test_modules["v965"]
            if not test_v965(bridge, addr, args):
                all_passed = False

        if "v1190" in test_modules:
            addr, _ = test_modules["v1190"]
            if not test_v1190(bridge, addr, args):
                all_passed = False

        if "v1290" in test_modules:
            addr, _ = test_modules["v1290"]
            if not test_v1290(bridge, addr, args):
                all_passed = False

        bridge.close()
        _LOG.info("Bridge closed")

        if all_passed:
            _LOG.info("SMOKE TEST PASSED")
            return 0
        else:
            _LOG.error("SMOKE TEST FAILED")
            return 1

    except Exception as e:
        _LOG.error("Smoke test failed with exception: %s", e, exc_info=args.verbose)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())