from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlmodel import select

from ..core.db import SessionDep
from ..models.settings import AppSetting
from .users import get_current_active_superuser

router = APIRouter(
    prefix="/settings",
    tags=["Settings"],
    dependencies=[],
)

# Settings that must never be exposed by the unauthenticated generic GET.
_PRIVATE_KEYS = {"notifications", "telegram"}


def _store(session, key: str, value: Any) -> None:
    setting = session.get(AppSetting, key)
    if setting:
        setting.value = value
        session.add(setting)
    else:
        session.add(AppSetting(key=key, value=value))


@router.get("")
def get_settings(
    session: SessionDep,
    key: Optional[str] = Query(None, description="Filter by setting key"),
):
    if key:
        if key in _PRIVATE_KEYS:
            raise HTTPException(status_code=403, detail="Use the dedicated endpoint for this setting")
        setting = session.get(AppSetting, key)
        return {key: setting.value if setting else {}}
    settings = session.exec(select(AppSetting)).all()
    return {s.key: s.value for s in settings if s.key not in _PRIVATE_KEYS}


@router.get("/notifications", dependencies=[Depends(get_current_active_superuser)])
def get_notification_settings(session: SessionDep):
    setting = session.get(AppSetting, "notifications")
    value = dict(setting.value or {}) if setting else {}
    # Never return the SMTP password; the UI only needs to know one is stored.
    value["smtp_password_set"] = bool(value.pop("smtp_password", None))
    return value


@router.put("/notifications", dependencies=[Depends(get_current_active_superuser)])
def put_notification_settings(session: SessionDep, value: dict = Body(...)):
    existing = session.get(AppSetting, "notifications")
    stored = dict(existing.value or {}) if existing else {}

    # A blank password means "keep the stored one"; only a non-empty value replaces it.
    if value.get("smtp_password"):
        stored["smtp_password"] = str(value["smtp_password"])
    # Fields the operator clears must actually be cleared.
    for field in ("smtp_host", "smtp_user", "smtp_from"):
        if field in value:
            stored[field] = str(value[field] or "").strip() or None
    if "smtp_port" in value:
        try:
            stored["smtp_port"] = int(value["smtp_port"] or 587)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="smtp_port must be an integer")
    if "use_tls" in value:
        stored["use_tls"] = bool(value["use_tls"])

    _store(session, "notifications", stored)
    session.commit()
    return get_notification_settings(session)


@router.post("/notifications/test", dependencies=[Depends(get_current_active_superuser)])
async def test_notification_settings(value: dict = Body(...)):
    """Send a test email through the DAQ notifier using the stored settings."""
    from .experiments import _daq_request

    email = str(value.get("email") or "").strip() or None
    if not email:
        raise HTTPException(status_code=422, detail="Provide an email to test")
    return await _daq_request("POST", "/notifications/test", {"email": email}, timeout=20.0)


@router.get("/telegram", dependencies=[Depends(get_current_active_superuser)])
def get_telegram_settings(session: SessionDep):
    setting = session.get(AppSetting, "telegram")
    value = dict(setting.value or {}) if setting else {}
    # Never return the bot token; the UI only needs to know one is stored.
    value["bot_token_set"] = bool(value.pop("bot_token", None))
    return value


@router.put("/telegram", dependencies=[Depends(get_current_active_superuser)])
def put_telegram_settings(session: SessionDep, value: dict = Body(...)):
    existing = session.get(AppSetting, "telegram")
    stored = dict(existing.value or {}) if existing else {}

    # A blank token means "keep the stored one"; only a non-empty value replaces it.
    if value.get("bot_token"):
        stored["bot_token"] = str(value["bot_token"]).strip()

    _store(session, "telegram", stored)
    session.commit()
    return get_telegram_settings(session)


@router.put("/{key}", dependencies=[Depends(get_current_active_superuser)])
def upsert_setting(key: str, session: SessionDep, value: Any = Body(...)):
    if key in _PRIVATE_KEYS:
        raise HTTPException(status_code=403, detail="Use the dedicated endpoint for this setting")
    _store(session, key, value)
    session.commit()
    return {key: value}
