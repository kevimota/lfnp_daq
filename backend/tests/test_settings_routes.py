"""Admin notification-settings routes (sqlite + overridden auth)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import JSON
from sqlmodel import Session, SQLModel, create_engine

from app.core.db import get_db
from app.models.settings import AppSetting
from app.routes import settings as settings_routes
from app.routes.users import get_current_active_superuser


def _make_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    for table in SQLModel.metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    SQLModel.metadata.create_all(engine)
    session = Session(engine)

    def override_db():
        yield session

    app = FastAPI()
    app.include_router(settings_routes.router)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_active_superuser] = lambda: object()
    return TestClient(app), session


def test_notification_settings_password_roundtrip_and_redaction():
    client, session = _make_client()

    resp = client.put(
        "/settings/notifications",
        json={
            "smtp_host": "smtp.example.com",
            "smtp_port": "2525",
            "smtp_user": "daq@example.com",
            "smtp_password": "secret",
            "smtp_from": "",
            "use_tls": False,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "smtp_password" not in body
    assert body["smtp_password_set"] is True
    assert body["smtp_port"] == 2525
    assert body["smtp_from"] is None  # cleared -> falls back to SMTP user in DAQ
    assert body["use_tls"] is False

    # Blank password keeps the stored secret instead of wiping it.
    resp = client.put("/settings/notifications", json={"smtp_password": ""})
    assert resp.status_code == 200
    stored = session.get(AppSetting, "notifications")
    assert stored.value["smtp_password"] == "secret"
    assert stored.value["smtp_host"] == "smtp.example.com"

    # Invalid port is rejected and leaves the stored value untouched.
    assert client.put("/settings/notifications", json={"smtp_port": "abc"}).status_code == 422
    assert session.get(AppSetting, "notifications").value["smtp_port"] == 2525


def test_notification_settings_hidden_from_generic_get():
    client, session = _make_client()
    client.put("/settings/notifications", json={"smtp_password": "secret"})
    session.add(AppSetting(key="overview_sensors", value=[{"sensor": "T"}]))
    session.commit()

    listed = client.get("/settings")
    assert listed.status_code == 200
    assert "notifications" not in listed.json()
    assert listed.json()["overview_sensors"]
    assert client.get("/settings", params={"key": "notifications"}).status_code == 403
    assert client.put("/settings/notifications", json={"smtp_password": "x"}).status_code == 200


def test_notification_test_proxy(monkeypatch):
    from app.routes import experiments as exp_routes

    client, _session = _make_client()
    calls = []

    async def fake_daq_request(method, path, payload=None, timeout=15.0):
        calls.append((method, path, payload))
        return {"email_sent": True, "telegram_sent": False}

    monkeypatch.setattr(exp_routes, "_daq_request", fake_daq_request)

    resp = client.post("/settings/notifications/test", json={"email": " op@example.com "})
    assert resp.status_code == 200, resp.text
    assert resp.json()["email_sent"] is True
    assert calls == [("POST", "/notifications/test", {"email": "op@example.com"})]
    assert client.post("/settings/notifications/test", json={}).status_code == 422


def test_telegram_settings_token_roundtrip_and_redaction():
    client, session = _make_client()

    resp = client.put("/settings/telegram", json={"bot_token": "123:ABC"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "bot_token" not in body
    assert body["bot_token_set"] is True

    # Blank token keeps the stored one.
    assert client.put("/settings/telegram", json={"bot_token": ""}).status_code == 200
    assert session.get(AppSetting, "telegram").value["bot_token"] == "123:ABC"

    # Hidden from the generic (unauthenticated) settings GET.
    assert "telegram" not in client.get("/settings").json()
    assert client.get("/settings", params={"key": "telegram"}).status_code == 403
