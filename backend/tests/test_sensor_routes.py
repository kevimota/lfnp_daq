"""Sensor ingest + registry tests (sqlite + overridden session)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import JSON
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import config
from app.core.db import get_db
from app.models.sensor import SensorData  # noqa: F401  (registers tables)
from app.routes import sensor as sensor_routes


def _make_client(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for table in SQLModel.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)

    monkeypatch.setattr(config, "SENSOR_API_KEY", "test-key")
    app = FastAPI()
    app.include_router(sensor_routes.router)
    app.dependency_overrides[get_db] = lambda: (yield session)
    return TestClient(app), session


def test_sensor_registry_tracks_latest_reading(monkeypatch):
    client, session = _make_client(monkeypatch)
    headers = {"X-API-Key": "test-key"}

    for payload in (
        {"name": "lab-esp32-1", "data": {"temperature": 21.5, "humidity": 40}},
        {"name": "lab-esp32-1", "data": {"temperature": 22.0}},
        {"name": "lab-esp32-2", "data": {"pressure": 1.0}},
    ):
        resp = client.post("/sensor", json=payload, headers=headers)
        assert resp.status_code == 200, resp.text

    resp = client.get("/sensor/names")
    assert resp.status_code == 200
    assert resp.json() == [
        {"name": "lab-esp32-1", "attributes": ["temperature"]},
        {"name": "lab-esp32-2", "attributes": ["pressure"]},
    ]
    # Full history is still recorded.
    assert len(session.exec(select(SensorData)).all()) == 3


def test_sensor_post_requires_api_key(monkeypatch):
    client, _session = _make_client(monkeypatch)
    assert client.post("/sensor", json={"name": "x", "data": {}}).status_code == 401
    assert (
        client.post(
            "/sensor", json={"name": "x", "data": {}}, headers={"X-API-Key": "wrong"}
        ).status_code
        == 403
    )
