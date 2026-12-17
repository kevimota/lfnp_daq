from datetime import datetime, UTC

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import select

from ..routes.users import get_current_user
from ..core.config import config
from ..core.db import SessionDep
from ..core.detector_logic import (
    channel_key,
    derive_detector_state,
    validate_setpoint,
)
from ..models.detector import (
    Detector,
    DetectorApplyRequest,
    DetectorChannel,
    DetectorChannelCreate,
    DetectorChannelResponse,
    DetectorChannelUpdate,
    DetectorCreate,
    DetectorResponse,
    DetectorUpdate,
)

router = APIRouter(
    prefix="/detectors",
    dependencies=[Depends(get_current_user)],
    tags=["Detectors"],
)


def _get_detector(detector_id: int, session) -> Detector:
    detector = session.get(Detector, detector_id)
    if not detector:
        raise HTTPException(status_code=404, detail="Detector not found")
    return detector


def _channels_for(detector_id: int, session) -> list[DetectorChannel]:
    return list(
        session.exec(
            select(DetectorChannel)
            .where(DetectorChannel.detector_id == detector_id)
            .order_by(DetectorChannel.id)
        ).all()
    )


def _channel_response(channel: DetectorChannel) -> DetectorChannelResponse:
    return DetectorChannelResponse(**channel.model_dump())


def _detector_response(
    detector: Detector, channels: list[DetectorChannel]
) -> DetectorResponse:
    return DetectorResponse(
        id=detector.id,
        name=detector.name,
        description=detector.description,
        notes=detector.notes,
        created_at=detector.created_at,
        updated_at=detector.updated_at,
        channels=[_channel_response(ch) for ch in channels],
    )


def _validate_kind(kind: str) -> None:
    if kind not in ("hv", "lv"):
        raise HTTPException(
            status_code=400, detail="kind must be 'hv' or 'lv'"
        )


def _ensure_channel_free(
    power_supply_id: int,
    slot: int,
    channel: int,
    session,
    exclude_id: int | None = None,
) -> None:
    query = select(DetectorChannel).where(
        DetectorChannel.power_supply_id == power_supply_id,
        DetectorChannel.slot == slot,
        DetectorChannel.channel == channel,
    )
    if exclude_id is not None:
        query = query.where(DetectorChannel.id != exclude_id)
    if session.exec(query).first():
        raise HTTPException(
            status_code=409,
            detail=(
                "This power-supply channel is already attached to a detector"
            ),
        )


def _channel_refs(channels) -> list[dict]:
    return [
        {
            "power_supply_id": c.power_supply_id,
            "slot": c.slot,
            "channel": c.channel,
        }
        for c in channels
    ]


async def _daq_post(path: str, payload: dict, timeout: float = 30) -> dict:
    try:
        async with httpx.AsyncClient(
            timeout=timeout, verify=False, headers=config.DAQ_HEADERS
        ) as client:
            resp = await client.post(f"{config.DAQ_URL}{path}", json=payload)
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="DAQ service is unreachable")
    if resp.status_code != 200:
        detail = "DAQ error"
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        raise HTTPException(status_code=resp.status_code, detail=detail)
    return resp.json()


async def _limits_for(channels) -> dict:
    """Fetch the voltage limit (SVMax) from the DAQ for the given channels."""
    data = await _daq_post(
        "/daq/detector/limits", {"channels": _channel_refs(channels)}
    )
    limits = {}
    for channel, entry in zip(channels, data.get("channels", [])):
        key = channel_key(channel)
        if entry.get("error"):
            raise HTTPException(
                status_code=502,
                detail=(
                    "Cannot read hardware limits for power supply "
                    f"{channel.power_supply_id} slot {channel.slot} "
                    f"channel {channel.channel}: {entry['error']}"
                ),
            )
        limits[key] = entry
    return limits


def _check_setpoints(channels, limits) -> None:
    for channel in channels:
        vmax = limits[channel_key(channel)].get("vmax")
        for field in ("standby_value", "working_value"):
            error = validate_setpoint(getattr(channel, field), vmax)
            if error:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{field} for slot {channel.slot} "
                        f"channel {channel.channel}: {error}"
                    ),
                )


def _check_optional_values(channels) -> None:
    """I0Set/RUp/RDWn are optional; only reject negative values."""
    for channel in channels:
        for field in ("iset_value", "rup_value", "rdwn_value"):
            value = getattr(channel, field)
            if value is not None and value < 0:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{field} for slot {channel.slot} "
                        f"channel {channel.channel} is negative"
                    ),
                )


@router.get("", response_model=list[DetectorResponse])
def list_detectors(session: SessionDep):
    detectors = session.exec(select(Detector).order_by(Detector.name)).all()
    return [_detector_response(d, _channels_for(d.id, session)) for d in detectors]


@router.post("", response_model=DetectorResponse, status_code=201)
async def create_detector(payload: DetectorCreate, session: SessionDep):
    if session.exec(select(Detector).where(Detector.name == payload.name)).first():
        raise HTTPException(
            status_code=409, detail="A detector with this name already exists"
        )

    for item in payload.channels:
        _validate_kind(item.kind)
        _ensure_channel_free(
            item.power_supply_id, item.slot, item.channel, session
        )
    if payload.channels:
        seen = set()
        for item in payload.channels:
            key = (item.power_supply_id, item.slot, item.channel)
            if key in seen:
                raise HTTPException(
                    status_code=409,
                    detail="Duplicate channel in detector payload",
                )
            seen.add(key)
        _check_optional_values(payload.channels)
        _check_setpoints(payload.channels, await _limits_for(payload.channels))

    detector = Detector(
        name=payload.name,
        description=payload.description,
        notes=payload.notes,
    )
    session.add(detector)
    session.flush()

    channels = []
    for item in payload.channels:
        _validate_kind(item.kind)
        _ensure_channel_free(
            item.power_supply_id, item.slot, item.channel, session
        )
        channel = DetectorChannel(detector_id=detector.id, **item.model_dump())
        session.add(channel)
        channels.append(channel)

    session.commit()
    session.refresh(detector)
    for channel in channels:
        session.refresh(channel)
    return _detector_response(detector, channels)


@router.get("/{detector_id}", response_model=DetectorResponse)
def get_detector(detector_id: int, session: SessionDep):
    detector = _get_detector(detector_id, session)
    return _detector_response(detector, _channels_for(detector_id, session))


@router.put("/{detector_id}", response_model=DetectorResponse)
def update_detector(detector_id: int, payload: DetectorUpdate, session: SessionDep):
    detector = _get_detector(detector_id, session)

    data = payload.model_dump(exclude_unset=True)
    if "name" in data:
        existing = session.exec(
            select(Detector).where(
                Detector.name == data["name"], Detector.id != detector_id
            )
        ).first()
        if existing:
            raise HTTPException(
                status_code=409, detail="A detector with this name already exists"
            )
    for field, value in data.items():
        setattr(detector, field, value)
    detector.updated_at = datetime.now(UTC)

    session.add(detector)
    session.commit()
    session.refresh(detector)
    return _detector_response(detector, _channels_for(detector_id, session))


@router.delete("/{detector_id}")
def delete_detector(detector_id: int, session: SessionDep):
    detector = _get_detector(detector_id, session)
    for channel in _channels_for(detector_id, session):
        session.delete(channel)
    session.flush()
    session.delete(detector)
    session.commit()
    return {"success": True, "message": "Detector deleted"}


@router.post(
    "/{detector_id}/channels",
    response_model=DetectorChannelResponse,
    status_code=201,
)
async def add_channel(
    detector_id: int, payload: DetectorChannelCreate, session: SessionDep
):
    _get_detector(detector_id, session)
    _validate_kind(payload.kind)
    _ensure_channel_free(
        payload.power_supply_id, payload.slot, payload.channel, session
    )
    _check_optional_values([payload])
    _check_setpoints([payload], await _limits_for([payload]))
    channel = DetectorChannel(detector_id=detector_id, **payload.model_dump())
    session.add(channel)
    session.commit()
    session.refresh(channel)
    return _channel_response(channel)


@router.put(
    "/{detector_id}/channels/{channel_id}",
    response_model=DetectorChannelResponse,
)
async def update_channel(
    detector_id: int,
    channel_id: int,
    payload: DetectorChannelUpdate,
    session: SessionDep,
):
    channel = session.get(DetectorChannel, channel_id)
    if not channel or channel.detector_id != detector_id:
        raise HTTPException(status_code=404, detail="Detector channel not found")

    data = payload.model_dump(exclude_unset=True)
    if "kind" in data:
        _validate_kind(data["kind"])

    merged = DetectorChannel(**{**channel.model_dump(), **data})
    _ensure_channel_free(
        merged.power_supply_id,
        merged.slot,
        merged.channel,
        session,
        exclude_id=channel_id,
    )
    _check_optional_values([merged])
    _check_setpoints([merged], await _limits_for([merged]))

    for field, value in data.items():
        setattr(channel, field, value)
    session.add(channel)
    session.commit()
    session.refresh(channel)
    return _channel_response(channel)


@router.delete("/{detector_id}/channels/{channel_id}")
def delete_channel(detector_id: int, channel_id: int, session: SessionDep):
    channel = session.get(DetectorChannel, channel_id)
    if not channel or channel.detector_id != detector_id:
        raise HTTPException(status_code=404, detail="Detector channel not found")
    session.delete(channel)
    session.commit()
    return {"success": True, "message": "Detector channel deleted"}


# ── Control (proxy to the DAQ) ──────────────────────────────────


def _usable_channels(detector_id: int, session) -> list[DetectorChannel]:
    channels = [
        ch
        for ch in _channels_for(detector_id, session)
        if not ch.is_orphaned
    ]
    if not channels:
        raise HTTPException(
            status_code=400, detail="Detector has no usable channels"
        )
    return channels


@router.post("/{detector_id}/apply")
async def apply_detector_state(
    detector_id: int, payload: DetectorApplyRequest, session: SessionDep
):
    if payload.state not in ("standby", "on"):
        raise HTTPException(
            status_code=400, detail="state must be 'standby' or 'on'"
        )
    _get_detector(detector_id, session)
    channels = _usable_channels(detector_id, session)
    value_field = (
        "standby_value" if payload.state == "standby" else "working_value"
    )
    targets = [
        {
            "power_supply_id": ch.power_supply_id,
            "slot": ch.slot,
            "channel": ch.channel,
            "kind": ch.kind,
            "target_value": getattr(ch, value_field),
            "iset_value": ch.iset_value,
            "rup_value": ch.rup_value,
            "rdwn_value": ch.rdwn_value,
        }
        for ch in channels
    ]
    return await _daq_post(
        "/daq/detector/apply",
        {"channels": targets, "direction": f"to_{payload.state}"},
    )


@router.post("/{detector_id}/off")
async def switch_off_detector(detector_id: int, session: SessionDep):
    _get_detector(detector_id, session)
    channels = _usable_channels(detector_id, session)
    refs = [
        {
            "power_supply_id": ch.power_supply_id,
            "slot": ch.slot,
            "channel": ch.channel,
            "kind": ch.kind,
        }
        for ch in channels
    ]
    return await _daq_post("/daq/detector/off", {"channels": refs})


async def _daq_readings(
    live: list[DetectorChannel],
) -> tuple[dict[tuple[int, int, int], dict], str | None]:
    """Read channel state for all live channels in one DAQ request."""
    readings: dict[tuple[int, int, int], dict] = {}
    daq_error = None
    if not live:
        return readings, daq_error
    try:
        data = await _daq_post(
            "/daq/detector/status",
            {"channels": _channel_refs(live)},
            timeout=60,
        )
        for entry in data.get("channels", []):
            key = (
                entry.get("power_supply_id"),
                entry.get("slot"),
                entry.get("channel"),
            )
            readings[key] = entry
    except HTTPException as exc:
        daq_error = exc.detail
    return readings, daq_error


def _status_payload(
    detector_id: int,
    channels: list[DetectorChannel],
    readings: dict[tuple[int, int, int], dict],
    daq_error: str | None,
) -> dict:
    def channel_entry(channel: DetectorChannel) -> dict:
        entry = {
            "id": channel.id,
            "label": channel.label,
            "kind": channel.kind,
            "power_supply_id": channel.power_supply_id,
            "slot": channel.slot,
            "channel": channel.channel,
            "standby_value": channel.standby_value,
            "working_value": channel.working_value,
            "unit": channel.unit,
            "is_orphaned": channel.is_orphaned,
            "vset": None,
            "vmon": None,
            "iset": None,
            "imon": None,
            "is_on": None,
            "ramping": None,
            "tripped": None,
            "status_raw": None,
            "error": None,
        }
        if channel.is_orphaned:
            entry["error"] = "power supply deleted"
            return entry
        if daq_error:
            entry["error"] = daq_error
            return entry
        reading = readings.get(channel_key(channel), {})
        if reading.get("error"):
            entry["error"] = reading["error"]
            return entry
        for key in (
            "vset",
            "vmon",
            "iset",
            "imon",
            "is_on",
            "ramping",
            "tripped",
            "status_raw",
        ):
            entry[key] = reading.get(key)
        return entry

    live = [ch for ch in channels if not ch.is_orphaned]
    return {
        "detector_id": detector_id,
        "state": derive_detector_state(live, readings),
        "error": daq_error,
        "channels": [channel_entry(ch) for ch in channels],
    }


@router.get("/{detector_id}/status")
async def detector_status(detector_id: int, session: SessionDep):
    _get_detector(detector_id, session)
    channels = _channels_for(detector_id, session)
    readings, daq_error = await _daq_readings(
        [ch for ch in channels if not ch.is_orphaned]
    )
    return _status_payload(detector_id, channels, readings, daq_error)


class DetectorStatusRequest(BaseModel):
    detector_ids: list[int] = []


@router.post("/status")
async def detector_status_batch(req: DetectorStatusRequest, session: SessionDep):
    """Status for several detectors with a single DAQ request."""
    channels_by_id: dict[int, list[DetectorChannel]] = {}
    live: list[DetectorChannel] = []
    for detector_id in req.detector_ids:
        _get_detector(detector_id, session)
        channels = _channels_for(detector_id, session)
        channels_by_id[detector_id] = channels
        live.extend(ch for ch in channels if not ch.is_orphaned)
    readings, daq_error = await _daq_readings(live)
    return {
        "detectors": {
            str(detector_id): _status_payload(
                detector_id, channels, readings, daq_error
            )
            for detector_id, channels in channels_by_id.items()
        }
    }

