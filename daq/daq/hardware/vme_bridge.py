"""CAEN V1718 USB-VME bridge operations for the hardware page."""

import logging

from caen_libs.caenvme import Error

from .digitizer_interface import LINK_SCAN_LIMIT
from .vme import V1718Bridge

_LOG = logging.getLogger("daq.vme")


def _describe(bridge: V1718Bridge) -> dict:
    return {
        "link": bridge.link,
        "fw_release": bridge.fw_release(),
        "driver_release": bridge.driver_release(),
        "status": bridge.read_status(),
        "rotary_switches": bridge.read_rotary_switches(),
    }


def scan_bridges(max_links: int = LINK_SCAN_LIMIT) -> list[dict]:
    bridges: list[dict] = []
    for link in range(max_links):
        try:
            with V1718Bridge(link) as bridge:
                bridges.append(_describe(bridge))
        except (Error, RuntimeError):
            continue
    return bridges


def test_bridge(link: int) -> dict:
    try:
        with V1718Bridge(link) as bridge:
            return {"success": True, **_describe(bridge)}
    except (Error, RuntimeError) as e:
        return {"success": False, "error": str(e)}


def system_reset_bridge(link: int) -> dict:
    try:
        with V1718Bridge(link) as bridge:
            bridge.system_reset()
        return {"success": True, "message": "VME SYSRES asserted"}
    except (Error, RuntimeError) as e:
        return {"success": False, "error": str(e)}
