from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from datetime import datetime, UTC
from typing import Optional
from sqlmodel import select

from ..core.config import config
from ..core.db import SessionDep
from ..models.sensor import Sensor, SensorData, SensorDataCreate

router = APIRouter(prefix="/sensor", tags=["Sensor"])

MAX_SENSOR_BODY_BYTES = 1_000_000
MAX_SENSOR_LIMIT = 10_000


async def verify_sensor_api_key(
    x_api_key: str | None = Header(None, alias="X-API-Key"),
) -> None:
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing API key")
    if x_api_key != config.SENSOR_API_KEY:
        raise HTTPException(status_code=403, detail="Invalid API key")


async def limit_sensor_body_size(request: Request) -> None:
    # Check Content-Length header first for a fast reject.
    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_SENSOR_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Sensor payload too large")

    # Read the actual body to enforce the limit regardless of headers
    # (chunked transfer encoding omits Content-Length).
    body = await request.body()
    if len(body) > MAX_SENSOR_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Sensor payload too large")

    # Re-inject the body so FastAPI can parse it again for the route handler.
    # Starlette caches the body on request._body after the first read.
    request._body = body


@router.post(
    "",
    dependencies=[Depends(verify_sensor_api_key), Depends(limit_sensor_body_size)],
)
def post_sensor_data(req: SensorDataCreate, session: SessionDep):
    now = datetime.now(UTC)
    record = SensorData(name=req.name, data=req.data, timestamp=now)
    session.add(record)
    attributes = sorted(req.data.keys()) if req.data else []
    sensor = session.get(Sensor, req.name)
    if sensor is None:
        # shortcut: a concurrent first reading could race on the primary key;
        # the sender can retry in that case.
        session.add(Sensor(name=req.name, attributes=attributes, last_seen=now))
    else:
        sensor.attributes = attributes
        sensor.last_seen = now
        session.add(sensor)
    session.commit()
    session.refresh(record)
    return record


@router.get("/names")
def get_sensor_names(session: SessionDep):
    sensors = session.exec(select(Sensor).order_by(Sensor.name)).all()
    return [
        {"name": sensor.name, "attributes": list(sensor.attributes or [])}
        for sensor in sensors
    ]


@router.get("")
def get_sensor_data(
    session: SessionDep,
    name: Optional[str] = Query(None, description="Filter by sensor name"),
    from_: Optional[datetime] = Query(None, alias="from", description="Start of time range"),
    to: Optional[datetime] = Query(None, description="End of time range"),
    limit: Optional[int] = Query(None, ge=1, description="Max results (default 100, hard cap 10000)"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
):
    now = datetime.now(UTC)
    if from_ and from_ > now:
        raise HTTPException(status_code=422, detail="'from' cannot be in the future")
    if to and to > now:
        raise HTTPException(status_code=422, detail="'to' cannot be in the future")
    if from_ and to and to <= from_:
        raise HTTPException(status_code=422, detail="'to' must be later than 'from'")

    if limit is None:
        limit = 100 if (from_ is None and to is None) else MAX_SENSOR_LIMIT
    else:
        limit = min(limit, MAX_SENSOR_LIMIT)

    query = select(SensorData)

    if name:
        query = query.where(SensorData.name == name)
    if from_:
        query = query.where(SensorData.timestamp >= from_)
    if to:
        query = query.where(SensorData.timestamp <= to)

    if order == "desc":
        query = query.order_by(SensorData.timestamp.desc())
    else:
        query = query.order_by(SensorData.timestamp.asc())

    if limit is not None:
        query = query.limit(limit)
    return session.exec(query).all()
