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


class TestCalendarServiceWhiteBox:
    def test_verify_oauth_state_malformed_and_expired(self):
        with pytest.raises(ValueError, match="Invalid"):
            verify_oauth_state("single-part")

        uid, wid = uuid4(), uuid4()
        with patch("app.services.calendar.time.time", return_value=1000):
            old_state = generate_oauth_state(uid, wid)
        with patch("app.services.calendar.time.time", return_value=2000):
            with pytest.raises(ValueError, match="expired"):
                verify_oauth_state(old_state, max_age_seconds=900)

    @pytest.mark.anyio
    async def test_exchange_userinfo_and_refresh_paths(self):
        from app.services.calendar import (
            exchange_google_code,
            get_google_user_email,
            refresh_google_access_token,
        )

        class FakeAsyncClient:
            def __init__(self, responses):
                self._responses = responses

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, data=None):
                return self._responses.pop(0)

            async def get(self, url, headers=None, params=None):
                return self._responses.pop(0)

        ok_tok = MagicMock(status_code=200)
        ok_tok.json.return_value = {"access_token": "acc-1", "refresh_token": "ref-1"}
        err_tok = MagicMock(status_code=400, text="bad code")
        with patch("app.services.calendar.httpx.AsyncClient", return_value=FakeAsyncClient([ok_tok, err_tok])):
            assert (await exchange_google_code("c1"))["access_token"] == "acc-1"
            with pytest.raises(ValueError, match="exchange authorization code"):
                await exchange_google_code("c2")

        ok_user = MagicMock(status_code=200)
        ok_user.json.return_value = {"email": "Alice@Example.COM"}
        err_user = MagicMock(status_code=401, text="unauth")
        with patch("app.services.calendar.httpx.AsyncClient", return_value=FakeAsyncClient([ok_user, err_user])):
            assert await get_google_user_email("acc-1") == "alice@example.com"
            with pytest.raises(ValueError, match="retrieve user profile"):
                await get_google_user_email("acc-1")

        ok_ref = MagicMock(status_code=200)
        ok_ref.json.return_value = {"access_token": "new-acc", "expires_in": 1800}
        err_ref = MagicMock(status_code=400, text="revoked")
        enc_ref = encrypt_token("ref-1")
        with patch("app.services.calendar.httpx.AsyncClient", return_value=FakeAsyncClient([ok_ref, err_ref])):
            tok, exp = await refresh_google_access_token(enc_ref)
            assert tok == "new-acc"
            assert exp is not None
            with pytest.raises(ValueError, match="Unable to refresh"):
                await refresh_google_access_token(enc_ref)

    @pytest.mark.anyio
    async def test_get_valid_access_token_cached_vs_refreshed(self):
        from datetime import datetime, timedelta, timezone
        from app.services.calendar import get_valid_access_token

        future_iso = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        assert await get_valid_access_token({"access_token": encrypt_token("cached"), "token_expires_at": future_iso}) == "cached"

        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        mock_db = MagicMock()
        with (
            patch("app.services.calendar.refresh_google_access_token", new=AsyncMock(return_value=("fresh", datetime.now(timezone.utc)))),
            patch("app.services.calendar.get_supabase_client", return_value=mock_db),
        ):
            tok = await get_valid_access_token({
                "id": "conn-1",
                "access_token": "old",
                "token_expires_at": "not-a-date",
                "encrypted_refresh_token": encrypt_token("refresh"),
            })
            assert tok == "fresh"
            tok2 = await get_valid_access_token({
                "id": "conn-1",
                "access_token": "old",
                "token_expires_at": past_iso,
                "encrypted_refresh_token": encrypt_token("refresh"),
            })
            assert tok2 == "fresh"
            tok3 = await get_valid_access_token({
                "id": "conn-1",
                "encrypted_refresh_token": encrypt_token("refresh"),
            })
            assert tok3 == "fresh"

    def test_extract_conference_url_variants(self):
        from app.services.calendar import _extract_conference_url

        assert _extract_conference_url({
            "conferenceData": {"entryPoints": [{"entryPointType": "phone", "uri": "tel:1"}, {"entryPointType": "video", "uri": "https://meet.google.com/abc-defg-hij"}]}
        }) == "https://meet.google.com/abc-defg-hij"
        assert _extract_conference_url({"hangoutLink": "https://meet.google.com/xyz-abcd-efg"}) == "https://meet.google.com/xyz-abcd-efg"
        assert _extract_conference_url({"description": "<p>Join at https://acme.zoom.us/j/123456?pwd=1.</p>"}) == "https://acme.zoom.us/j/123456?pwd=1"
        assert _extract_conference_url({"location": "Room 101"}) is None

    @pytest.mark.anyio
    async def test_fetch_calendar_events_full_branches(self):
        from app.services.calendar import fetch_calendar_events

        ws_id = uuid4()
        member_uid = uuid4()
        existing_mid = uuid4()

        class FakeAsyncClient:
            def __init__(self, resp):
                self._resp = resp

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url, headers=None, params=None):
                return self._resp

        err_resp = MagicMock(status_code=500, text="err")
        with (
            patch("app.services.calendar.get_valid_access_token", new=AsyncMock(return_value="tok")),
            patch("app.services.calendar.httpx.AsyncClient", return_value=FakeAsyncClient(err_resp)),
        ):
            with pytest.raises(ValueError, match="Failed to fetch events"):
                await fetch_calendar_events({}, ws_id)

        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = {
            "items": [
                {"id": "skip-cancel", "status": "cancelled"},
                {"id": "skip-nostart", "start": {}},
                {"id": "skip-badstart", "start": {"dateTime": "not-iso"}},
                {
                    "id": "ev-allday",
                    "summary": "All Day Sync",
                    "start": {"date": "2026-12-10"},
                    "end": {"date": "2026-12-11"},
                    "attendees": [{"email": ""}, {"email": "Alice@Team.io", "displayName": "Alice"}, {"email": "ext@guest.io"}],
                },
                {
                    "id": "ev-naive",
                    "summary": "Naive Event",
                    "start": {"dateTime": "2026-12-10T10:00:00", "timeZone": "UTC"},
                    "end": {"dateTime": "invalid-end"},
                    "hangoutLink": "https://meet.google.com/aaa-bbbb-ccc",
                },
                {
                    "id": "ev-valid-end",
                    "summary": "Valid End Event",
                    "start": {"dateTime": "2026-12-10T10:00:00Z"},
                    "end": {"dateTime": "2026-12-10T11:00:00"},
                },
                {
                    "id": "ev-no-end",
                    "summary": "No End Event",
                    "start": {"dateTime": "2026-12-10T12:00:00Z"},
                },
            ]
        }

        mock_db = MagicMock()
        def table_router(name):
            t = MagicMock()
            if name == "workspace_members":
                t.select.return_value.eq.return_value.execute.return_value.data = [
                    {"user_id": str(member_uid), "profiles": {"id": str(member_uid), "email": "alice@team.io"}},
                    {"user_id": str(uuid4()), "profiles": None},
                ]
            elif name == "meetings":
                t.select.return_value.eq.return_value.not_.is_.return_value.execute.return_value.data = [
                    {"id": str(existing_mid), "calendar_event_id": "ev-allday"},
                ]
            return t
        mock_db.table.side_effect = table_router

        with (
            patch("app.services.calendar.get_valid_access_token", new=AsyncMock(return_value="tok")),
            patch("app.services.calendar.httpx.AsyncClient", return_value=FakeAsyncClient(ok_resp)),
            patch("app.services.calendar.get_supabase_client", return_value=mock_db),
        ):
            events = await fetch_calendar_events({}, ws_id)

        assert len(events) == 4
        assert events[0].already_imported is True
        assert events[0].existing_meeting_id == existing_mid
        assert events[0].attendees[0].is_workspace_member is True
        assert events[0].attendees[1].is_workspace_member is False
        assert events[1].ends_at is None
        assert events[1].conference_url == "https://meet.google.com/aaa-bbbb-ccc"
        assert events[2].ends_at is not None
        assert events[3].ends_at is None


class TestCalendarApiRoutesWhiteBox:
    def test_connect_url_unconfigured_returns_503(self):
        ws_id = uuid4()
        user = CurrentUser(id=uuid4(), email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch.object(settings, "GOOGLE_CLIENT_ID", ""),
            ):
                resp = client.get(f"/api/calendar/connect-url?workspace_id={ws_id}")
                assert resp.status_code == 503
        finally:
            app.dependency_overrides.clear()

    def test_oauth_callback_all_branches(self):
        uid, ws_id = uuid4(), uuid4()
        user = CurrentUser(id=uid, email="fallback@e.com")
        state = generate_oauth_state(uid, ws_id)
        other_state = generate_oauth_state(uuid4(), ws_id)
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Bad state -> 400
            r1 = client.post("/api/calendar/callback", json={"code": "c", "state": "bad"})
            assert r1.status_code == 400

            # 2. Wrong user -> 403
            r2 = client.post("/api/calendar/callback", json={"code": "c", "state": other_state})
            assert r2.status_code == 403

            # 3. Code exchange failure -> 400
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.exchange_google_code", new=AsyncMock(side_effect=ValueError("bad code"))),
            ):
                r3 = client.post("/api/calendar/callback", json={"code": "c", "state": state})
                assert r3.status_code == 400

            # 4. No refresh token & no existing row -> 400
            mock_db = MagicMock()
            mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = []
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.exchange_google_code", new=AsyncMock(return_value={"access_token": "acc"})),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
            ):
                r4 = client.post("/api/calendar/callback", json={"code": "c", "state": state})
                assert r4.status_code == 400

            # 5. No refresh token, reuses existing DB token, userinfo fails -> fallback email, upsert returns empty -> 500
            mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
                {"encrypted_refresh_token": encrypt_token("old-refresh")}
            ]
            mock_db.table.return_value.upsert.return_value.execute.return_value.data = []
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.exchange_google_code", new=AsyncMock(return_value={"access_token": "acc"})),
                patch("app.api.calendar.get_google_user_email", new=AsyncMock(side_effect=ValueError("no profile"))),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
            ):
                r5 = client.post("/api/calendar/callback", json={"code": "c", "state": state})
                assert r5.status_code == 500

            # 6. Full happy path with fresh refresh_token
            mock_db.table.return_value.upsert.return_value.execute.return_value.data = [{"id": "conn-1"}]
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.exchange_google_code", new=AsyncMock(return_value={"access_token": "acc", "refresh_token": "ref", "expires_in": 3600})),
                patch("app.api.calendar.get_google_user_email", new=AsyncMock(return_value="g@e.com")),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
            ):
                r6 = client.post("/api/calendar/callback", json={"code": "c", "state": state})
                assert r6.status_code == 200
                assert r6.json()["account_email"] == "g@e.com"
        finally:
            app.dependency_overrides.clear()

    def test_status_connected_and_events_endpoints(self):
        uid, ws_id = uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            mock_db = MagicMock()
            # Status connected=True
            mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
                {"provider": "google", "account_email": "g@e.com", "last_synced_at": "2026-12-01T00:00:00Z", "sync_enabled": True}
            ]
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
            ):
                rs = client.get(f"/api/calendar/status?workspace_id={ws_id}")
                assert rs.status_code == 200
                assert rs.json()["connected"] is True

            # Events: not connected -> 404
            mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = []
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
            ):
                re404 = client.get(f"/api/calendar/events?workspace_id={ws_id}")
                assert re404.status_code == 404

            # Events: refresh error disables sync (and swallows DB update error) -> 502
            mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value.eq.return_value.execute.return_value.data = [
                {"id": "conn-1", "sync_enabled": True}
            ]
            mock_db.table.return_value.update.return_value.eq.return_value.execute.side_effect = RuntimeError("db err")
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
                patch("app.api.calendar.fetch_calendar_events", new=AsyncMock(side_effect=ValueError("Please reconnect"))),
            ):
                re502 = client.get(f"/api/calendar/events?workspace_id={ws_id}")
                assert re502.status_code == 502

            # Events: non-refresh error -> 502 without disabling sync
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
                patch("app.api.calendar.fetch_calendar_events", new=AsyncMock(side_effect=ValueError("timeout"))),
            ):
                re502_b = client.get(f"/api/calendar/events?workspace_id={ws_id}")
                assert re502_b.status_code == 502

            # Events: success -> 200
            mock_db.table.return_value.update.return_value.eq.return_value.execute.side_effect = None
            with (
                patch("app.api.calendar.require_role", return_value="member"),
                patch("app.api.calendar.get_supabase_client", return_value=mock_db),
                patch("app.api.calendar.fetch_calendar_events", new=AsyncMock(return_value=[])),
            ):
                re200 = client.get(f"/api/calendar/events?workspace_id={ws_id}")
                assert re200.status_code == 200
                assert re200.json()["events"] == []
        finally:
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
