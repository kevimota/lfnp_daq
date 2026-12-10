from datetime import datetime, UTC

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import select

from ..routes.users import get_current_user
from ..core.db import SessionDep
from ..models.detector import (
    Detector,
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


@router.get("", response_model=list[DetectorResponse])
def list_detectors(session: SessionDep):
    detectors = session.exec(select(Detector).order_by(Detector.name)).all()
    return [_detector_response(d, _channels_for(d.id, session)) for d in detectors]


@router.post("", response_model=DetectorResponse, status_code=201)
def create_detector(payload: DetectorCreate, session: SessionDep):
    if session.exec(select(Detector).where(Detector.name == payload.name)).first():
        raise HTTPException(
            status_code=409, detail="A detector with this name already exists"
        )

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
def add_channel(
    detector_id: int, payload: DetectorChannelCreate, session: SessionDep
):
    _get_detector(detector_id, session)
    _validate_kind(payload.kind)
    _ensure_channel_free(
        payload.power_supply_id, payload.slot, payload.channel, session
    )
    channel = DetectorChannel(detector_id=detector_id, **payload.model_dump())
    session.add(channel)
    session.commit()
    session.refresh(channel)
    return _channel_response(channel)


@router.put(
    "/{detector_id}/channels/{channel_id}",
    response_model=DetectorChannelResponse,
)
def update_channel(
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

    power_supply_id = data.get("power_supply_id", channel.power_supply_id)
    slot = data.get("slot", channel.slot)
    ch_index = data.get("channel", channel.channel)
    _ensure_channel_free(
        power_supply_id, slot, ch_index, session, exclude_id=channel_id
    )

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
