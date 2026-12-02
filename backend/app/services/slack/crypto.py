"""Slack token encryption (Fernet), configuration checks, and webhook signature verification."""

import hashlib
import hmac
import time
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException, status

from app.core.config import settings

MAX_SIGNATURE_AGE_SECONDS = 300


def _fernet() -> Fernet:
    raw = (settings.SLACK_TOKEN_ENCRYPTION_KEY or "").strip()
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Slack token encryption key is not configured.",
        )
    try:
        return Fernet(raw.encode("utf-8"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Slack token encryption key is invalid.",
        ) from exc


def slack_is_configured() -> bool:
    if not settings.SLACK_INTEGRATION_ENABLED:
        return False
    required = (
        settings.SLACK_CLIENT_ID,
        settings.SLACK_CLIENT_SECRET,
        settings.SLACK_SIGNING_SECRET,
        settings.SLACK_REDIRECT_URI,
        settings.SLACK_TOKEN_ENCRYPTION_KEY,
    )
    if not all(str(v).strip() for v in required):
        return False
    redirect = urlparse(settings.SLACK_REDIRECT_URI)
    secure_redirect = redirect.scheme == "https" or (
        settings.ENVIRONMENT == "development"
        and redirect.scheme == "http"
        and redirect.hostname in {"localhost", "127.0.0.1"}
    )
    if not secure_redirect:
        return False
    try:
        Fernet(settings.SLACK_TOKEN_ENCRYPTION_KEY.strip().encode("utf-8"))
    except Exception:
        return False
    return True


def require_slack_configured() -> None:
    if not settings.SLACK_INTEGRATION_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Slack integration is disabled on the server.",
        )
    if not slack_is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Slack integration is not configured. Contact your administrator.",
        )


def encrypt_token(plaintext: str) -> str:
    if not plaintext:
        return ""
    return _fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_token(ciphertext: str) -> str:
    if not ciphertext:
        raise ValueError("Missing encrypted Slack token")
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored Slack token") from exc


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def verify_slack_signature(
    raw_body: bytes,
    timestamp: str | None,
    signature: str | None,
    *,
    now: float | None = None,
) -> None:
    """Verify incoming Slack HTTP request using X-Slack-Signature and X-Slack-Request-Timestamp."""
    secret = (settings.SLACK_SIGNING_SECRET or "").strip()
    if not settings.SLACK_INTEGRATION_ENABLED or not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Slack request verification is unavailable.",
        )
    if not timestamp or not signature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Slack signature headers.",
        )
    try:
        ts_int = int(timestamp.strip())
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Slack timestamp.",
        ) from None

    current_ts = time.time() if now is None else now
    if abs(current_ts - ts_int) > MAX_SIGNATURE_AGE_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Slack request timestamp expired.",
        )

    base = b"v0:" + str(ts_int).encode("utf-8") + b":" + raw_body
    expected = "v0=" + hmac.new(secret.encode("utf-8"), base, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip()):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Slack signature.",
        )
