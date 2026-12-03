"""Tests for Calendar Integration API and Service."""

import asyncio
import base64
import hashlib
from datetime import datetime, timedelta, timezone

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.services.calendar import (
    decrypt_token,
    encrypt_token,
    generate_oauth_state,
    get_valid_access_token,
    read_calendar_refresh_token,
    verify_oauth_state,
)
from main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def calendar_secrets(monkeypatch):
    monkeypatch.setattr(settings, "CALENDAR_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(settings, "CALENDAR_OAUTH_STATE_SECRET", "test-oauth-state-key" * 2)


def test_token_encryption_decryption():
    """Verify symmetric token encryption and decryption."""
    raw_token = "1//04example_google_refresh_token_xyz_12345"
    encrypted = encrypt_token(raw_token)
    assert encrypted != raw_token
    decrypted = decrypt_token(encrypted)
    assert decrypted == raw_token
    assert encrypt_token(raw_token) != encrypted
    with pytest.raises(ValueError, match="reconnect"):
        decrypt_token("legacy-token")
    with pytest.raises(ValueError, match="reconnect"):
        decrypt_token(encrypted[:4] + "." + encrypted[5:])


def test_calendar_can_use_existing_google_configuration(monkeypatch):
    monkeypatch.setattr(settings, "CALENDAR_TOKEN_ENCRYPTION_KEY", "")
    monkeypatch.setattr(settings, "CALENDAR_OAUTH_STATE_SECRET", "")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "test-configured-google-secret-value")
    user_id, workspace_id = uuid4(), uuid4()
    assert decrypt_token(encrypt_token("token")) == "token"
    assert verify_oauth_state(generate_oauth_state(user_id, workspace_id)) == (user_id, workspace_id)


def test_legacy_connection_is_upgraded_after_successful_refresh(monkeypatch):
    legacy_secret = "previous-calendar-secret"
    monkeypatch.setattr(settings, "CALENDAR_ENCRYPTION_SECRET", legacy_secret)
    key = hashlib.sha256(legacy_secret.encode("utf-8")).digest()
    refresh_token = b"example-google-refresh-token"
    legacy_token = base64.urlsafe_b64encode(
        bytes(value ^ key[index % len(key)] for index, value in enumerate(refresh_token))
    ).decode("ascii")
    conn = {"id": str(uuid4()), "encrypted_refresh_token": legacy_token}
    client_db = MagicMock()
    expires = datetime.now(timezone.utc) + timedelta(hours=1)
    assert read_calendar_refresh_token(legacy_token) == refresh_token.decode("utf-8")
    with (
        patch("app.services.calendar.get_supabase_client", return_value=client_db),
        patch("app.services.calendar.refresh_google_access_token", new_callable=AsyncMock,
              return_value=("new-access", expires)) as refresh,
    ):
        assert asyncio.run(get_valid_access_token(conn)) == "new-access"
    refresh.assert_awaited_once_with(legacy_token)
    updates = client_db.table.return_value.update.call_args.args[0]
    assert decrypt_token(updates["encrypted_refresh_token"]) == refresh_token.decode("utf-8")
    assert decrypt_token(updates["access_token"]) == "new-access"


def test_state_generation_and_tampering():
    """Verify tamper detection on OAuth state parameter."""
    user_id = uuid4()
    workspace_id = uuid4()

    state = generate_oauth_state(user_id, workspace_id)
    recovered_uid, recovered_wid = verify_oauth_state(state)
    assert recovered_uid == user_id
    assert recovered_wid == workspace_id

    # Tampered state should raise ValueError
    tampered_state = state[:-4] + "abcd"
    with pytest.raises(ValueError):
        verify_oauth_state(tampered_state)


@pytest.mark.parametrize("role", ["organiser", "owner"])
def test_get_connect_url(role):
    """Verify GET /api/calendar/connect-url returns Google OAuth URL."""
    workspace_id = uuid4()
    user_id = uuid4()
    mock_user = CurrentUser(id=user_id, email="lead@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user

    mock_db = MagicMock()
    # Mock require_role check in workspace_members
    mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[{"role": role}])
    )

    with (
        patch("app.core.deps.get_supabase_client", return_value=mock_db),
        patch.object(settings, "GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com"),
        patch.object(settings, "GOOGLE_REDIRECT_URI", "http://localhost:5173/calendar/callback"),
    ):
        response = client.get(f"/api/calendar/connect-url?workspace_id={workspace_id}")
        assert response.status_code == 200
        data = response.json()
        assert "auth_url" in data
        assert "accounts.google.com" in data["auth_url"]
        assert "test-client-id" in data["auth_url"]

    app.dependency_overrides.clear()


def test_get_status_disconnected():
    """Verify status is connected=False when no row exists."""
    workspace_id = uuid4()
    user_id = uuid4()
    mock_user = CurrentUser(id=user_id, email="member@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user

    mock_db = MagicMock()
    # Mock require_role check
    mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[{"role": "member"}])
    )
    # Mock calendar_connections query returning empty
    mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[])
    )

    with patch("app.api.calendar.get_supabase_client", return_value=mock_db), patch(
        "app.core.deps.get_supabase_client", return_value=mock_db
    ):
        response = client.get(f"/api/calendar/status?workspace_id={workspace_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["connected"] is False

    app.dependency_overrides.clear()


def test_disconnect_calendar():
    """Verify DELETE /api/calendar/disconnect removes connection."""
    workspace_id = uuid4()
    user_id = uuid4()
    mock_user = CurrentUser(id=user_id, email="admin@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user

    mock_db = MagicMock()
    mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[{"role": "admin"}])
    )
    mock_db.table.return_value.delete.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value = (
        MagicMock(data=[])
    )

    with patch("app.api.calendar.get_supabase_client", return_value=mock_db), patch(
        "app.core.deps.get_supabase_client", return_value=mock_db
    ):
        response = client.delete(f"/api/calendar/disconnect?workspace_id={workspace_id}")
        assert response.status_code == 200
        assert response.json()["success"] is True

    app.dependency_overrides.clear()


def test_calendar_callback_persists_ciphertext_for_both_tokens():
    workspace_id = uuid4()
    user = CurrentUser(id=uuid4(), email="member@example.com")
    db = MagicMock()
    calendar = db.table.return_value
    calendar.upsert.return_value.execute.return_value.data = [{}]
    with (
        patch.dict(app.dependency_overrides, {get_current_user: lambda: user}),
        patch("app.api.calendar.require_role"),
        patch("app.api.calendar.get_supabase_client", return_value=db),
        patch("app.api.calendar.exchange_google_code", new_callable=AsyncMock,
              return_value={"refresh_token": "refresh-value", "access_token": "access-value"}),
        patch("app.api.calendar.get_google_user_email", new_callable=AsyncMock, return_value=user.email),
    ):
        response = client.post("/api/calendar/callback", json={
            "code": "test-code", "state": generate_oauth_state(user.id, workspace_id)
        })

    assert response.status_code == 200
    values = calendar.upsert.call_args.args[0]
    assert decrypt_token(values["encrypted_refresh_token"]) == "refresh-value"
    assert decrypt_token(values["access_token"]) == "access-value"
    assert "access-value" not in response.text
