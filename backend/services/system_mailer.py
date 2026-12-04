"""Transactional account emails (verification, password reset).

In mock/local_mock mode nothing leaves the machine: messages go to an in-memory
outbox and the dev log, so flows can be exercised without SMTP credentials.
"""
from __future__ import annotations

from email.mime.multipart import MIMEMultipart
import logging
from urllib.parse import quote

from backend.core.config import settings

logger = logging.getLogger(__name__)
outbox: list[dict] = []  # newest last; only filled in mock modes
_MOCK_MODES = {"mock", "local_mock"}


def _frontend_link(fragment_key: str, token: str) -> str:
    return f"{settings.oauth_frontend_url.rstrip('/')}/#{fragment_key}={quote(token)}"


def send_system_email(to: str, subject: str, body: str) -> bool:
    if settings.email_dispatch_mode in _MOCK_MODES:
        outbox.append({"to": to, "subject": subject, "body": body})
        del outbox[:-50]
        logger.info("[mock mailer] to=%s subject=%s\n%s", to, subject, body)
        return True
    from backend.services.email_service import EmailService  # avoid import cycle at module load
    state, error = EmailService._send_smtp(MIMEMultipart(), [to], subject, body)
    if error:
        logger.error("Account email to %s failed: %s", to, error)
    return error is None


def send_verification_email(to: str, name: str, token: str) -> bool:
    return send_system_email(
        to,
        "Confirm your WorkspaceAI email address",
        f"Hi {name},\n\nConfirm your email address to finish setting up your account:\n"
        f"{_frontend_link('verify_email', token)}\n\nThis link expires in 15 minutes. "
        "If you did not create an account, you can ignore this message.\n",
    )


def send_password_reset_email(to: str, name: str, token: str) -> bool:
    return send_system_email(
        to,
        "Reset your WorkspaceAI password",
        f"Hi {name},\n\nUse this link to choose a new password:\n"
        f"{_frontend_link('reset_password', token)}\n\nThis link expires in 15 minutes and can be used once. "
        "If you did not ask for this, ignore this message; your password has not changed.\n",
    )
