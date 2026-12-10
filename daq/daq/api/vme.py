from fastapi import APIRouter

from ..hardware.vme_bridge import scan_bridges, system_reset_bridge, test_bridge

router = APIRouter()


@router.post("/vme/scan")
async def scan_vme_bridges():
    return {"devices": scan_bridges()}


@router.post("/vme/test")
async def test_vme_bridge(req: dict):
    return test_bridge(int(req["link"]))


@router.post("/vme/system_reset")
async def system_reset_vme(req: dict):
    return system_reset_bridge(int(req["link"]))
