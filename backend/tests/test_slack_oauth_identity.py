"""Tests for Slack Fernet crypto, multi-tenant OAuth v2 flow, token refresh/revocation, and identity mapping."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import DEV_USER_ID, CurrentUser, get_current_user
from app.main import app
from app.services.slack import client as slack_client
from app.services.slack import identity as slack_identity
from app.services.slack.crypto import decrypt_token, encrypt_token, slack_is_configured
from tests.sqlite_supabase import SQLiteSupabase


def _patch_db(monkeypatch: pytest.MonkeyPatch, db: SQLiteSupabase) -> None:
    targets = [
        "app.core.supabase.get_supabase_client",
        "app.core.deps.get_supabase_client",
        "app.api.slack.get_supabase_client",
        "app.api.workspaces.get_supabase_client",
        "app.services.slack.client.get_supabase_client",
        "app.services.slack.identity.get_supabase_client",
        "app.services.slack.events.get_supabase_client",
        "app.services.slack.outbox_worker.get_supabase_client",
        "app.services.slack.interactions.get_supabase_client",
        "app.services.slack.agent_tools.get_supabase_client",
    ]
    for path in targets:
        monkeypatch.setattr(path, lambda: db)


def _configure_slack(monkeypatch: pytest.MonkeyPatch, enabled: bool = True) -> None:
    monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", enabled)
    monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "111.222")
    monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", secrets.token_hex(12))
    monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", secrets.token_hex(16))
    monkeypatch.setattr(settings, "SLACK_REDIRECT_URI", "https://app.example.com/api/slack/oauth/callback")
    monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(settings, "APP_URL", "https://frontend.example.com")


def _seed_workspace(db: SQLiteSupabase):
    ws1 = str(uuid.uuid4())
    ws2 = str(uuid.uuid4())
    owner_id = str(uuid.uuid4())
    member_id = str(uuid.uuid4())
    other_admin_id = str(uuid.uuid4())

    for uid, name, email in [
        (owner_id, "Owner Alice", "alice@acme.com"),
        (member_id, "Bob Member", "bob@personal.org"),
        (other_admin_id, "Carol Admin", "carol@beta.com"),
    ]:
        db.table("profiles").insert({"id": uid, "display_name": name, "email": email}).execute()

    db.table("workspaces").insert({"id": ws1, "name": "Acme WS", "created_by": owner_id}).execute()
    db.table("workspaces").insert({"id": ws2, "name": "Beta WS", "created_by": other_admin_id}).execute()

    db.table("workspace_members").insert({"workspace_id": ws1, "user_id": owner_id, "role": "owner"}).execute()
    db.table("workspace_members").insert({"workspace_id": ws1, "user_id": member_id, "role": "member"}).execute()
    db.table("workspace_members").insert({"workspace_id": ws2, "user_id": other_admin_id, "role": "owner"}).execute()
    return ws1, ws2, owner_id, member_id, other_admin_id


class _FakeHttpxResp:
    def __init__(self, status_code: int, payload: dict, headers: dict | None = None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


def test_fernet_roundtrip_and_config_guards(monkeypatch: pytest.MonkeyPatch):
    _configure_slack(monkeypatch, enabled=True)
    assert slack_is_configured() is True

    token = "xoxb-123456-super-secret"
    cipher = encrypt_token(token)
    assert cipher != token
    assert decrypt_token(cipher) == token

    with pytest.raises(ValueError):
        decrypt_token(cipher[:-4] + "AAAA")

    monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", False)
    assert slack_is_configured() is False

    monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "SLACK_REDIRECT_URI", "http://localhost:8000/api/slack/oauth/callback")
    assert slack_is_configured() is False


def test_disabled_slack_preserves_workspace_cleanly(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    _configure_slack(monkeypatch, enabled=False)
    ws1, _, owner_id, _, _ = _seed_workspace(db)

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=owner_id, email="alice@acme.com")
    try:
        tc = TestClient(app)
        overview = tc.get(f"/api/workspaces/{ws1}/slack")
        assert overview.status_code == 200
        body = overview.json()
        assert body["enabled"] is False
        assert body["installation"] is None

        connect_res = tc.post(f"/api/workspaces/{ws1}/slack/connect")
        assert connect_res.status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_oauth_flow_permissions_1to1_lock_and_disconnect(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    _configure_slack(monkeypatch, enabled=True)
    ws1, ws2, owner_id, member_id, other_admin_id = _seed_workspace(db)

    current = {"user": CurrentUser(id=member_id, email="bob@personal.org")}
    app.dependency_overrides[get_current_user] = lambda: current["user"]

    class _FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url: str, data=None, headers=None, json=None):
            if url.endswith("/oauth.v2.access"):
                return _FakeHttpxResp(200, {
                    "ok": True,
                    "access_token": "xoxb-team1-token",
                    "refresh_token": "xoxe-1-refresh-1",
                    "expires_in": 43200,
                    "bot_user_id": "U_BOT_1",
                    "app_id": "A_APP_1",
                    "scope": "chat:write,users:read,users:read.email",
                    "team": {"id": "T_ACME", "name": "Acme Slack"},
                    "authed_user": {"id": "U_ALICE"},
                })
            if url.endswith("/auth.revoke"):
                return _FakeHttpxResp(200, {"ok": True, "revoked": True})
            return _FakeHttpxResp(200, {"ok": True})

        def get(self, url: str, headers=None, params=None):
            if url.endswith("/conversations.list"):
                return _FakeHttpxResp(200, {
                    "ok": True,
                    "channels": [
                        {"id": "C_GEN", "name": "general", "is_private": False, "is_member": True},
                        {"id": "C_PRIV", "name": "exec-notes", "is_private": True, "is_member": False},
                    ],
                })
            if url.endswith("/users.list"):
                return _FakeHttpxResp(200, {
                    "ok": True,
                    "members": [
                        {
                            "id": "U_ALICE",
                            "name": "alice_s",
                            "is_email_confirmed": True,
                            "profile": {"email": "alice@acme.com", "display_name": "Alice S"},
                        },
                        {
                            "id": "U_BOB",
                            "name": "bobby",
                            "is_email_confirmed": True,
                            "profile": {"email": "bob@acme.com", "display_name": "Bob S"},
                        },
                    ],
                })
            return _FakeHttpxResp(200, {"ok": True})

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    try:
        tc = TestClient(app)

        # DEV_USER_ID and regular member cannot connect Slack
        current["user"] = CurrentUser(id=DEV_USER_ID, email="dev@local.dev")
        assert tc.post(f"/api/workspaces/{ws1}/slack/connect").status_code == 403

        current["user"] = CurrentUser(id=member_id, email="bob@personal.org")
        assert tc.post(f"/api/workspaces/{ws1}/slack/connect").status_code == 403

        # Owner starts OAuth
        current["user"] = CurrentUser(id=owner_id, email="alice@acme.com")
        res = tc.post(f"/api/workspaces/{ws1}/slack/connect")
        assert res.status_code == 200
        auth_url = res.json()["url"]
        state = parse_qs(urlparse(auth_url).query)["state"][0]

        # Callback installs encrypted tokens, syncs channels, auto-matches Alice (same verified email)
        cb = tc.get(f"/api/slack/oauth/callback?code=auth-code-1&state={state}", follow_redirects=False)
        assert cb.status_code == 302
        assert "slack_connected=1" in cb.headers["location"]
        assert cb.headers.get("cache-control") == "no-store"

        # Single-use state replay rejected
        replay = tc.get(f"/api/slack/oauth/callback?code=auth-code-1&state={state}", follow_redirects=False)
        assert replay.status_code == 302
        assert "invalid_or_expired_state" in replay.headers["location"]

        overview = tc.get(f"/api/workspaces/{ws1}/slack").json()
        assert overview["installation"]["slack_team_id"] == "T_ACME"
        assert overview["installation"]["token_rotation_enabled"] is True
        assert "encrypted_bot_token" not in overview["installation"]
        assert overview["personal_mapping"]["slack_user_id"] == "U_ALICE"
        assert len(overview["channels"]) == 2

        # Cross-workspace 1:1 guard: Beta WS cannot connect the already-active T_ACME workspace
        current["user"] = CurrentUser(id=other_admin_id, email="carol@beta.com")
        state2 = parse_qs(urlparse(tc.post(f"/api/workspaces/{ws2}/slack/connect").json()["url"]).query)["state"][0]
        conflict = tc.get(f"/api/slack/oauth/callback?code=auth-code-2&state={state2}", follow_redirects=False)
        assert conflict.status_code == 302
        assert "slack_workspace_already_connected" in conflict.headers["location"]

        # Disconnecting ws1 frees T_ACME and wipes stored tokens
        current["user"] = CurrentUser(id=owner_id, email="alice@acme.com")
        del_res = tc.delete(f"/api/workspaces/{ws1}/slack/connection")
        assert del_res.status_code == 200
        inst_row = db.table("slack_installations").select("*").eq("workspace_id", ws1).execute().data[0]
        assert inst_row["status"] == "disconnected"
        assert inst_row["encrypted_bot_token"] == ""
    finally:
        app.dependency_overrides.clear()


def test_token_rotation_and_revoked_token_recovery(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    _configure_slack(monkeypatch, enabled=True)
    ws1, _, owner_id, _, _ = _seed_workspace(db)

    soon = (datetime.now(UTC) + timedelta(seconds=60)).isoformat()
    db.table("slack_installations").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws1,
        "slack_team_id": "T_ROT",
        "slack_team_name": "Rot Team",
        "bot_user_id": "U_BOT",
        "encrypted_bot_token": encrypt_token("xoxb-old"),
        "encrypted_refresh_token": encrypt_token("xoxe-old-refresh"),
        "token_expires_at": soon,
        "status": "active",
        "installed_by": owner_id,
    }).execute()

    calls = {"mode": "refresh"}

    class _FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url: str, data=None, headers=None, json=None):
            if url.endswith("/oauth.v2.access"):
                return _FakeHttpxResp(200, {
                    "ok": True,
                    "access_token": "xoxb-rotated-new",
                    "refresh_token": "xoxe-rotated-refresh",
                    "expires_in": 43200,
                })
            if calls["mode"] == "revoked":
                return _FakeHttpxResp(200, {"ok": False, "error": "token_revoked"})
            assert headers["Authorization"] == "Bearer xoxb-rotated-new"
            return _FakeHttpxResp(200, {"ok": True, "ts": "1700000000.1"})

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    res = slack_client.post_message(ws1, "C_GEN", text="hello")
    assert res["ok"] is True

    inst = db.table("slack_installations").select("*").eq("workspace_id", ws1).execute().data[0]
    assert decrypt_token(inst["encrypted_bot_token"]) == "xoxb-rotated-new"
    assert decrypt_token(inst["encrypted_refresh_token"]) == "xoxe-rotated-refresh"

    calls["mode"] = "revoked"
    with pytest.raises(slack_client.SlackTokenRevokedError):
        slack_client.post_message(ws1, "C_GEN", text="after revoke")

    inst_after = db.table("slack_installations").select("*").eq("workspace_id", ws1).execute().data[0]
    assert inst_after["status"] == "revoked"
    assert inst_after["encrypted_bot_token"] == ""


def test_identity_auto_match_manual_code_suggest_unlink_relink(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    _configure_slack(monkeypatch, enabled=True)
    ws1, _, owner_id, member_id, _ = _seed_workspace(db)
    unverified_uid = str(uuid.uuid4())
    dup_uid = str(uuid.uuid4())
    for uid, name, email in [
        (unverified_uid, "Dan Unverified", "dan@acme.com"),
        (dup_uid, "Eve Dup", "eve@acme.com"),
    ]:
        db.table("profiles").insert({"id": uid, "display_name": name, "email": email}).execute()
        db.table("workspace_members").insert({"workspace_id": ws1, "user_id": uid, "role": "member"}).execute()

    db.table("slack_installations").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws1,
        "slack_team_id": "T_ACME",
        "slack_team_name": "Acme",
        "bot_user_id": "U_BOT",
        "encrypted_bot_token": encrypt_token("xoxb-valid"),
        "status": "active",
        "installed_by": owner_id,
    }).execute()

    slack_users = [
        {"id": "U_ALICE", "name": "alice", "is_email_confirmed": True, "profile": {"email": "alice@acme.com"}},
        # Unconfirmed email must NEVER auto-link
        {"id": "U_DAN", "name": "dan", "is_email_confirmed": False, "profile": {"email": "dan@acme.com"}},
        # Duplicate Slack emails must NEVER auto-link
        {"id": "U_EVE1", "name": "eve1", "is_email_confirmed": True, "profile": {"email": "eve@acme.com"}},
        {"id": "U_EVE2", "name": "eve2", "is_email_confirmed": True, "profile": {"email": "eve@acme.com"}},
        # Different email Bob
        {"id": "U_BOB", "name": "bob_slack", "is_email_confirmed": True, "profile": {"email": "bob@acme.com"}},
    ]
    monkeypatch.setattr(slack_identity, "list_workspace_users", lambda _ws: slack_users)
    monkeypatch.setattr(
        slack_identity,
        "get_user_info",
        lambda _ws, s_uid: next((u for u in slack_users if u["id"] == s_uid), None),
    )

    stats = slack_identity.auto_match_workspace_members(ws1)
    assert stats["matched"] == 1
    assert slack_identity.get_verified_slack_user_ids(ws1, [owner_id, member_id, unverified_uid, dup_uid]) == {
        owner_id: "U_ALICE"
    }

    # Admin suggestion creates unverified hint only — never verified without user action
    suggested = slack_identity.suggest_member_mapping(ws1, owner_id, unverified_uid, "U_DAN")
    assert suggested["status"] == "suggested"
    assert unverified_uid not in slack_identity.get_verified_slack_user_ids(ws1, [unverified_uid])

    # Manual verification flow for Bob (different email)
    start = slack_identity.start_manual_link(ws1, member_id)
    code = start["code"]

    # Another user trying Bob's code succeeds only for Bob's code, not duplicate Slack ID U_ALICE
    dup_conflict = slack_identity.complete_manual_link("T_ACME", "U_ALICE", code)
    assert dup_conflict["ok"] is False
    assert dup_conflict["error"] == "slack_user_already_linked"

    # Re-generate fresh code because consume is single-use only if valid? Note U_ALICE failed before consume!
    # Wait: slack_consume_link_code sets consumed_at atomically, so generate a fresh code cleanly:
    start2 = slack_identity.start_manual_link(ws1, member_id)
    linked = slack_identity.complete_manual_link("T_ACME", "U_BOB", start2["code"])
    assert linked["ok"] is True
    assert slack_identity.get_verified_slack_user_ids(ws1, [member_id]) == {member_id: "U_BOB"}

    # Replay of consumed code rejected
    replay = slack_identity.complete_manual_link("T_ACME", "U_BOB", start2["code"])
    assert replay["ok"] is False

    # Expired code rejected
    exp_code = "EXPIRED9"
    db.table("slack_link_codes").insert({
        "id": str(uuid.uuid4()),
        "code_hash": hashlib.sha256(exp_code.encode()).hexdigest(),
        "workspace_id": ws1,
        "user_id": unverified_uid,
        "slack_team_id": "T_ACME",
        "expires_at": (datetime.now(UTC) - timedelta(minutes=2)).isoformat(),
    }).execute()
    exp_res = slack_identity.complete_manual_link("T_ACME", "U_DAN", exp_code)
    assert exp_res["ok"] is False

    # Unlink respects explicit unlink during subsequent auto-match
    slack_identity.unlink_member(ws1, owner_id)
    assert slack_identity.get_verified_slack_user_ids(ws1, [owner_id]) == {}
    after_unlink_auto = slack_identity.auto_match_workspace_members(ws1, respect_unlinked=True)
    assert after_unlink_auto["matched"] == 0
    assert slack_identity.get_verified_slack_user_ids(ws1, [owner_id]) == {}

    # Relink explicitly via manual code succeeds
    relink_start = slack_identity.start_manual_link(ws1, owner_id)
    relinked = slack_identity.complete_manual_link("T_ACME", "U_ALICE", relink_start["code"])
    assert relinked["ok"] is True
    assert slack_identity.get_verified_slack_user_ids(ws1, [owner_id]) == {owner_id: "U_ALICE"}
