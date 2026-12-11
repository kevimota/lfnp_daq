from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import select
from typing import List

from ..routes.users import get_current_user
from ..core.config import config

from ..core.db import SessionDep
from ..models.hardware import (
    CaenPS,
    CaenPSCreate,
    CaenPSUpdate,
    CaenPSResponse,
    CaenDigitizer,
    CaenDigitizerCreate,
    CaenDigitizerUpdate,
    CaenDigitizerResponse,
    CaenDigitizerScan,
    CaenVMEBridge,
    CaenVMEBridgeCreate,
    CaenVMEBridgeUpdate,
    CaenVMEBridgeResponse,
)
from ..models.daq import DAQConfiguration
from ..models.detector import DetectorChannel

router = APIRouter(prefix="/hardware", dependencies=[Depends(get_current_user)], tags=["Hardware"])


async def _post_daq(path: str, payload: dict):
    import httpx

    url = f"{config.DAQ_URL}/daq{path}"
    async with httpx.AsyncClient(
        timeout=60, verify=False, headers=config.DAQ_HEADERS
    ) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise HTTPException(status_code=resp.status_code, detail=resp.text)
        return resp.json()


@router.post("/caen-ps", response_model=CaenPSResponse)
def create_caen_ps(ps: CaenPSCreate, session: SessionDep):
    db_ps = CaenPS(**ps.model_dump())
    session.add(db_ps)
    session.commit()
    session.refresh(db_ps)
    return db_ps


@router.get("/caen-ps", response_model=List[CaenPSResponse])
def list_caen_ps(session: SessionDep):
    return session.exec(select(CaenPS)).all()


@router.get("/caen-ps/{ps_id}", response_model=CaenPSResponse)
def get_caen_ps(ps_id: int, session: SessionDep):
    ps = session.get(CaenPS, ps_id)
    if not ps:
        raise HTTPException(status_code=404, detail="Power supply not found")
    return ps


@router.put("/caen-ps/{ps_id}", response_model=CaenPSResponse)
def update_caen_ps(ps_id: int, update: CaenPSUpdate, session: SessionDep):
    ps = session.get(CaenPS, ps_id)
    if not ps:
        raise HTTPException(status_code=404, detail="Power supply not found")
    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(ps, field, value)
    session.add(ps)
    session.commit()
    session.refresh(ps)
    return ps


@router.delete("/caen-ps/{ps_id}")
def delete_caen_ps(ps_id: int, session: SessionDep):
    ps = session.get(CaenPS, ps_id)
    if not ps:
        raise HTTPException(status_code=404, detail="Power supply not found")

    # Unlink this power supply from scan configurations so it can be removed
    # after a hardware failure. Configs keep their other settings.
    configs_using_ps = session.exec(
        select(DAQConfiguration).where(DAQConfiguration.power_supply == ps_id)
    ).all()
    for cfg in configs_using_ps:
        cfg.power_supply = None
        session.add(cfg)
    session.flush()

    # Detector channels keep their row but are marked orphaned so the detector
    # still shows what it was wired to.
    orphaned = session.exec(
        select(DetectorChannel).where(DetectorChannel.power_supply_id == ps_id)
    ).all()
    for channel in orphaned:
        channel.is_orphaned = True
        session.add(channel)
    session.flush()

    session.delete(ps)
    session.commit()
    return {"success": True, "message": "Power supply deleted"}


@router.post("/caen-digitizers", response_model=CaenDigitizerResponse)
def create_caen_digitizer(digitizer: CaenDigitizerCreate, session: SessionDep):
    db_digitizer = CaenDigitizer(**digitizer.model_dump())
    session.add(db_digitizer)
    session.commit()
    session.refresh(db_digitizer)
    return db_digitizer


@router.get("/caen-digitizers", response_model=List[CaenDigitizerResponse])
def list_caen_digitizers(session: SessionDep):
    return session.exec(select(CaenDigitizer)).all()


@router.get("/caen-digitizers/{digitizer_id}", response_model=CaenDigitizerResponse)
def get_caen_digitizer(digitizer_id: int, session: SessionDep):
    digitizer = session.get(CaenDigitizer, digitizer_id)
    if not digitizer:
        raise HTTPException(status_code=404, detail="Digitizer not found")
    return digitizer


@router.put("/caen-digitizers/{digitizer_id}", response_model=CaenDigitizerResponse)
def update_caen_digitizer(digitizer_id: int, update: CaenDigitizerUpdate, session: SessionDep):
    digitizer = session.get(CaenDigitizer, digitizer_id)
    if not digitizer:
        raise HTTPException(status_code=404, detail="Digitizer not found")
    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(digitizer, field, value)
    session.add(digitizer)
    session.commit()
    session.refresh(digitizer)
    return digitizer


@router.delete("/caen-digitizers/{digitizer_id}")
def delete_caen_digitizer(digitizer_id: int, session: SessionDep):
    digitizer = session.get(CaenDigitizer, digitizer_id)
    if not digitizer:
        raise HTTPException(status_code=404, detail="Digitizer not found")

    # Unlink this digitizer from scan configurations so it can be removed
    # after a hardware failure. Configs keep their other settings.
    configs_using_digitizer = session.exec(
        select(DAQConfiguration).where(DAQConfiguration.digitizer_id == digitizer_id)
    ).all()
    for cfg in configs_using_digitizer:
        cfg.digitizer_id = None
        session.add(cfg)
    session.flush()

    session.delete(digitizer)
    session.commit()
    return {"success": True, "message": "Digitizer deleted"}


@router.post("/caen-digitizers/{digitizer_id}/test")
async def test_caen_digitizer(digitizer_id: int, session: SessionDep):
    digitizer = session.get(CaenDigitizer, digitizer_id)
    if not digitizer:
        raise HTTPException(status_code=404, detail="Digitizer not found")

    return await _post_daq("/digitizers/test", {"digitizer_id": digitizer_id})


@router.post("/caen-digitizers/{digitizer_id}/reset")
async def reset_caen_digitizer(digitizer_id: int, session: SessionDep):
    digitizer = session.get(CaenDigitizer, digitizer_id)
    if not digitizer:
        raise HTTPException(status_code=404, detail="Digitizer not found")

    return await _post_daq("/digitizers/reset", {"digitizer_id": digitizer_id})


@router.post("/caen-digitizers/scan")
async def scan_caen_digitizers(
    payload: CaenDigitizerScan,
):
    return await _post_daq("/digitizers/scan", payload.model_dump())


@router.post("/caen-vme-bridges", response_model=CaenVMEBridgeResponse)
def create_caen_vme_bridge(bridge: CaenVMEBridgeCreate, session: SessionDep):
    db_bridge = CaenVMEBridge(**bridge.model_dump())
    session.add(db_bridge)
    session.commit()
    session.refresh(db_bridge)
    return db_bridge


@router.get("/caen-vme-bridges", response_model=List[CaenVMEBridgeResponse])
def list_caen_vme_bridges(session: SessionDep):
    return session.exec(select(CaenVMEBridge)).all()


@router.get("/caen-vme-bridges/{bridge_id}", response_model=CaenVMEBridgeResponse)
def get_caen_vme_bridge(bridge_id: int, session: SessionDep):
    bridge = session.get(CaenVMEBridge, bridge_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="VME bridge not found")
    return bridge


@router.put("/caen-vme-bridges/{bridge_id}", response_model=CaenVMEBridgeResponse)
def update_caen_vme_bridge(bridge_id: int, update: CaenVMEBridgeUpdate, session: SessionDep):
    bridge = session.get(CaenVMEBridge, bridge_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="VME bridge not found")
    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(bridge, field, value)
    session.add(bridge)
    session.commit()
    session.refresh(bridge)
    return bridge


@router.delete("/caen-vme-bridges/{bridge_id}")
def delete_caen_vme_bridge(bridge_id: int, session: SessionDep):
    bridge = session.get(CaenVMEBridge, bridge_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="VME bridge not found")
    session.delete(bridge)
    session.commit()
    return {"success": True, "message": "VME bridge deleted"}


@router.post("/caen-vme-bridges/scan")
async def scan_caen_vme_bridges():
    return await _post_daq("/vme/scan", {})


@router.post("/caen-vme-bridges/{bridge_id}/test")
async def test_caen_vme_bridge(bridge_id: int, session: SessionDep):
    bridge = session.get(CaenVMEBridge, bridge_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="VME bridge not found")

    return await _post_daq("/vme/test", {"link": bridge.link})


@router.post("/caen-vme-bridges/{bridge_id}/system_reset")
async def system_reset_caen_vme_bridge(bridge_id: int, session: SessionDep):
    bridge = session.get(CaenVMEBridge, bridge_id)
    if not bridge:
        raise HTTPException(status_code=404, detail="VME bridge not found")

    return await _post_daq("/vme/system_reset", {"link": bridge.link})
