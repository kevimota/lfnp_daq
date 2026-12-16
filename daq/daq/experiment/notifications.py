"""External notifications for experiment events (design §8.4, Milestone 7).

CRITICAL events (HV trip, DAQ restart during a run, disk <2%) always deliver.
WARNING/INFO are rate-limited per experiment (default 1 per 5 minutes;
subsequent events in the window are coalesced away — shortcut: upgrade to a
digest queue when operators miss detail). Transports: stdlib ``smtplib`` for
email and the Telegram Bot API (admin-configured bot token in
``app_settings.telegram`` + per-experiment ``telegram_chat_id``; ``SMTP_*`` /
``TELEGRAM_BOT_TOKEN`` env vars are the fallback). Email recipients are the
experiment members with ``notify_email`` enabled.
"""

from __future__ import annotations

import inspect
import logging
import os
import time
from email.message import EmailMessage
from typing import Any, Callable, Optional

_LOG = logging.getLogger("daq.experiment.notifications")

CRITICAL = "critical"
WARNING = "warning"
INFO = "info"

_WARNING_STATUSES = {"stale_sensor_hold", "formula_error", "write_failed"}


def classify_event(event_type: str, payload: Optional[dict] = None) -> Optional[str]:
    """Map an internal event to a notification category (or None to skip)."""
    payload = payload or {}
    status = str(payload.get("status") or "")
    if event_type in ("hv_trip", "trip_alert") or status == "tripped":
        return CRITICAL
    if event_type == "disk_warning":
        free_fraction = payload.get("free_fraction")
        try:
            if free_fraction is not None and float(free_fraction) < 0.02:
                return CRITICAL
        except (TypeError, ValueError):
            pass
        return WARNING
    if event_type == "hv_adjustment" and status in _WARNING_STATUSES:
        return WARNING
    if event_type in ("calibration_proposed", "workflow_finished"):
        return INFO
    if event_type == "workflow_failed":
        return WARNING
    return None


class NotificationService:
    """Send rate-limited email and Telegram notifications for an experiment."""

    def __init__(
        self,
        *,
        smtp_host: Optional[str] = None,
        smtp_port: int = 587,
        smtp_user: Optional[str] = None,
        smtp_password: Optional[str] = None,
        smtp_from: Optional[str] = None,
        use_tls: bool = True,
        telegram_bot_token: Optional[str] = None,
        rate_limit_seconds: float = 300.0,
        session_factory: Any = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        send_email_fn: Optional[Callable[[str, str, str, str], Any]] = None,
        post_telegram_fn: Optional[Callable[[str, dict], Any]] = None,
    ):
        self.smtp_host = smtp_host if smtp_host is not None else os.getenv("SMTP_HOST") or None
        self.smtp_port = int(smtp_port or os.getenv("SMTP_PORT") or 587)
        self.smtp_user = smtp_user if smtp_user is not None else os.getenv("SMTP_USER") or None
        self.smtp_password = smtp_password if smtp_password is not None else os.getenv("SMTP_PASSWORD") or None
        self.smtp_from = smtp_from or os.getenv("SMTP_FROM") or self.smtp_user
        self.use_tls = use_tls
        self.telegram_bot_token = telegram_bot_token if telegram_bot_token is not None else os.getenv("TELEGRAM_BOT_TOKEN") or None
        self.rate_limit_seconds = float(rate_limit_seconds)
        self._session_factory = session_factory
        self._monotonic = monotonic_fn
        self._send_email_fn = send_email_fn or self._smtp_send
        self._post_telegram_fn = post_telegram_fn or self._httpx_post
        self._last_sent: dict[tuple[int, str], float] = {}

    def _apply_db_settings(self) -> None:
        """Admin-configured transport settings win over env.

        SMTP comes from ``app_settings.notifications``, the Telegram bot token
        from ``app_settings.telegram``. Env vars remain the fallback for
        deployments that never opened the admin settings pages.
        """
        try:
            from ..core.db import AppSetting, get_session

            factory = self._session_factory or get_session
            with factory() as session:
                setting = session.get(AppSetting, "notifications")
                telegram = session.get(AppSetting, "telegram")
        except Exception as exc:
            _LOG.debug("Could not load notification settings: %s", exc)
            return
        if setting is not None:
            value = setting.value or {}
            self.smtp_host = value.get("smtp_host") or None
            try:
                self.smtp_port = int(value.get("smtp_port") or 587)
            except (TypeError, ValueError):
                self.smtp_port = 587
            self.smtp_user = value.get("smtp_user") or None
            self.smtp_password = value.get("smtp_password") or None
            self.smtp_from = value.get("smtp_from") or self.smtp_user
            self.use_tls = bool(value.get("use_tls", True))
        if telegram is not None:
            self.telegram_bot_token = (telegram.value or {}).get("bot_token") or None

    def _experiment_chat_id(self, experiment_id: int) -> Optional[str]:
        try:
            from ..core.db import Experiment, get_session

            factory = self._session_factory or get_session
            with factory() as session:
                experiment = session.get(Experiment, int(experiment_id))
            return getattr(experiment, "telegram_chat_id", None) or None
        except Exception as exc:
            _LOG.debug("Could not load Telegram chat ID for experiment %s: %s", experiment_id, exc)
            return None

    # -- recipients --------------------------------------------------

    def _recipients(self, experiment_id: int) -> list[dict]:
        try:
            from sqlmodel import select

            from ..core.db import ExperimentMember, User, get_session

            factory = self._session_factory or get_session
            recipients = []
            with factory() as session:
                members = session.exec(
                    select(ExperimentMember).where(ExperimentMember.experiment_id == int(experiment_id))
                ).all()
                for member in members:
                    email = None
                    if member.notify_email:
                        user = session.get(User, member.user_id)
                        email = getattr(user, "email", None) if user else None
                    recipients.append({"email": email, "role": member.role})
            return recipients
        except Exception as exc:
            _LOG.warning("Failed to load notification recipients for experiment %s: %s", experiment_id, exc)
            return []

    # -- transports --------------------------------------------------

    def _smtp_send(self, to_addr: str, subject: str, body: str, from_addr: str) -> None:
        import smtplib

        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = from_addr or ""
        message["To"] = to_addr
        message.set_content(body)
        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=10) as smtp:
            if self.use_tls:
                smtp.starttls()
            if self.smtp_user:
                smtp.login(self.smtp_user, self.smtp_password or "")
            smtp.send_message(message)

    async def _httpx_post(self, url: str, payload: dict) -> None:
        import httpx

        async with httpx.AsyncClient(timeout=10, verify=False) as client:
            await client.post(url, json=payload)

    async def _send_telegram(self, chat_id: str, subject: str, message: str) -> bool:
        url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
        payload = {"chat_id": chat_id, "text": f"{subject}\n{message}"}
        try:
            result = self._post_telegram_fn(url, payload)
            if inspect.isawaitable(result):
                await result
            return True
        except Exception as exc:
            _LOG.warning("Failed to send Telegram notification: %s", exc)
            return False

    # -- main entry point --------------------------------------------

    async def notify(self, experiment_id: int, category: str, subject: str, message: str) -> bool:
        """Send to members respecting category rate limits. Returns True if sent."""
        if category not in (CRITICAL, WARNING, INFO):
            raise ValueError(f"Unknown notification category: {category}")
        self._apply_db_settings()
        now = self._monotonic()
        if category != CRITICAL:
            key = (int(experiment_id), category)
            last = self._last_sent.get(key)
            if last is not None and now - last < self.rate_limit_seconds:
                _LOG.debug("Notification coalesced (%s, exp %s)", category, experiment_id)
                return False
            self._last_sent[key] = now

        recipients = self._recipients(experiment_id)
        sent = False
        for recipient in recipients:
            email = recipient.get("email")
            if email and self.smtp_host:
                try:
                    result = self._send_email_fn(email, subject, message, self.smtp_from or "")
                    if inspect.isawaitable(result):
                        await result
                    sent = True
                except Exception as exc:
                    _LOG.warning("Failed to send notification email to %s: %s", email, exc)
        chat_id = self._experiment_chat_id(experiment_id)
        if self.telegram_bot_token and chat_id:
            sent = await self._send_telegram(chat_id, subject, message) or sent
        return sent

    async def notify_event(self, experiment_id: int, event_type: str, subject: str, message: str, payload: Optional[dict] = None) -> bool:
        category = classify_event(event_type, payload)
        if category is None:
            return False
        return await self.notify(experiment_id, category, subject, message)
