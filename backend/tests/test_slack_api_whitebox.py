"""
Comprehensive white-box tests for app/api/slack.py.
Covers OAuth flow, callback errors, disconnect, channel sync, users, auto-match,
member suggestions, notification settings, test notification, flush, personal linking,
and signed slash/interaction/event webhooks.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.core.deps import CurrentUser, DEV_USER_ID, get_current_user
from app.main import app
from app.services.slack.client import SlackApiError, SlackNotConnectedError


client = TestClient(app)


def _q(data=None):
    q = MagicMock()
    for m in ("select", "eq", "in_", "order", "limit", "insert", "update", "delete"):
        getattr(q, m).return_value = q
    q.execute.return_value = MagicMock(data=data if data is not None else [])
    return q


class TestSlackApiWhiteBox:
    def test_overview_oauth_disconnect_channels_users_automatch_settings_and_me(self):
        wid, uid, mid = uuid4(), uuid4(), uuid4()

        # 1. DEV_USER_ID rejected by integration_user dependency (403)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=DEV_USER_ID, email="dev@e.com")
        try:
            assert client.get(f"/api/workspaces/{wid}/slack").status_code == 403
        finally:
            app.dependency_overrides.clear()

        user = CurrentUser(id=uid, email="adm@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # Non-admin member overview
            with patch("app.api.slack.require_role", return_value="member"), \
                 patch("app.api.slack.slack_is_configured", return_value=True), \
                 patch("app.api.slack.get_installation", return_value=None), \
                 patch("app.api.slack.get_member_mapping", return_value=None):
                r_mem = client.get(f"/api/workspaces/{wid}/slack")
                assert r_mem.status_code == 200 and r_mem.json()["can_manage"] is False

            # Admin overview with full installation & member mappings
            db = MagicMock()
            db.table.side_effect = lambda n: (
                _q([{"user_id": str(uid), "role": "admin"}]) if n == "workspace_members"
                else (_q([{"id": str(uid), "display_name": "Adm", "email": "adm@e.com"}]) if n == "profiles" else _q([]))
            )
            inst = {
                "id": str(uuid4()), "slack_team_id": "T1", "slack_team_name": "Team",
                "bot_user_id": "B1", "status": "active", "encrypted_refresh_token": "enc",
                "updated_at": "2026-12-01",
            }
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.slack_is_configured", return_value=True), \
                 patch("app.api.slack.get_installation", return_value=inst), \
                 patch("app.api.slack.get_member_mapping", return_value=None), \
                 patch("app.api.slack.get_workspace_slack_settings", return_value={"default_channel_id": "C1"}), \
                 patch("app.api.slack.get_supabase_client", return_value=db):
                r_adm = client.get(f"/api/workspaces/{wid}/slack")
                assert r_adm.status_code == 200 and r_adm.json()["installation"]["token_rotation_enabled"] is True

            # Connect: APIError 42501 -> 403 & other -> 503
            db.rpc.return_value.execute.side_effect = APIError({"code": "42501", "message": "denied"})
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.require_slack_configured"), \
                 patch("app.api.slack.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/slack/connect").status_code == 403

            db.rpc.return_value.execute.side_effect = APIError({"code": "XX000", "message": "err"})
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.require_slack_configured"), \
                 patch("app.api.slack.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/slack/connect").status_code == 503

            # OAuth callback all error & success redirects
            db.rpc.return_value.execute.side_effect = [RuntimeError("consume fail")]
            with patch("app.api.slack.get_supabase_client", return_value=db):
                r1 = client.get("/api/slack/oauth/callback?error=access_denied&state=s1", follow_redirects=False)
                r1b = client.get("/api/slack/oauth/callback?error=access_denied", follow_redirects=False)
                r2 = client.get("/api/slack/oauth/callback", follow_redirects=False)
                assert r1.status_code == 302 and "access_denied" in r1.headers["location"]
                assert r1b.status_code == 302
                assert r2.status_code == 302 and "missing_oauth_parameters" in r2.headers["location"]

            with patch("app.api.slack.get_supabase_client", return_value=db), \
                 patch("app.api.slack.require_slack_configured", side_effect=HTTPException(503, "unconfigured")):
                r3 = client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False)
                assert "unconfigured" in r3.headers["location"]

            db.rpc.return_value.execute.side_effect = APIError({"code": "42501", "message": "no"})
            with patch("app.api.slack.get_supabase_client", return_value=db), \
                 patch("app.api.slack.require_slack_configured"):
                assert "permission_revoked" in client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False).headers["location"]

            db.rpc.return_value.execute.side_effect = None
            db.rpc.return_value.execute.return_value = MagicMock(data=None)
            with patch("app.api.slack.get_supabase_client", return_value=db), \
                 patch("app.api.slack.require_slack_configured"):
                assert "invalid_or_expired_state" in client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False).headers["location"]

            db.rpc.return_value.execute.return_value = MagicMock(data={"workspace_id": str(wid), "user_id": str(uid)})
            with patch("app.api.slack.get_supabase_client", return_value=db), \
                 patch("app.api.slack.require_slack_configured"), \
                 patch("app.api.slack.exchange_oauth_code", side_effect=HTTPException(400, "bad code")):
                assert "bad" in client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False).headers["location"]

            with patch("app.api.slack.get_supabase_client", return_value=db), \
                 patch("app.api.slack.require_slack_configured"), \
                 patch("app.api.slack.exchange_oauth_code", return_value={"team": {}}):
                assert "incomplete_slack_token_response" in client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False).headers["location"]

            for code_err, expected in [("23505", "already_connected"), ("42501", "admin_permission_required"), ("99999", "database_save_failed")]:
                db.rpc.return_value.execute.side_effect = [
                    MagicMock(data={"workspace_id": str(wid), "user_id": str(uid)}),
                    APIError({"code": code_err, "message": "err"}),
                ]
                with patch("app.api.slack.get_supabase_client", return_value=db), \
                     patch("app.api.slack.require_slack_configured"), \
                     patch("app.api.slack.encrypt_token", return_value="enc"), \
                     patch("app.api.slack.exchange_oauth_code", return_value={"team": {"id": "T1", "name": "T"}, "access_token": "xoxb", "bot_user_id": "B1"}):
                    loc = client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False).headers["location"]
                    assert expected in loc

            db.rpc.return_value.execute.side_effect = [MagicMock(data={"workspace_id": str(wid), "user_id": str(uid)}), MagicMock(data=None)]
            with patch("app.api.slack.get_supabase_client", return_value=db), \
                 patch("app.api.slack.require_slack_configured"), \
                 patch("app.api.slack.encrypt_token", return_value="enc"), \
                 patch("app.api.slack.exchange_oauth_code", return_value={"team": {"id": "T1", "name": "T"}, "access_token": "xoxb", "bot_user_id": "B1"}), \
                 patch("app.api.slack.sync_workspace_channels", side_effect=RuntimeError("sync fail")):
                assert "slack_connected=1" in client.get("/api/slack/oauth/callback?code=c&state=s", follow_redirects=False).headers["location"]

            # Disconnect: missing 404, success with audit fail swallowed
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.get_installation", return_value=None):
                assert client.delete(f"/api/workspaces/{wid}/slack/connection").status_code == 404

            db.rpc.return_value.execute.side_effect = RuntimeError("audit fail")
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.get_installation", return_value=inst), \
                 patch("app.api.slack.revoke_bot_token_best_effort"), \
                 patch("app.api.slack.get_supabase_client", return_value=db):
                assert client.delete(f"/api/workspaces/{wid}/slack/connection").json()["disconnected"] is True

            # sync, users, auto-match, suggest
            with patch("app.api.slack.require_role", return_value="admin"):
                with patch("app.api.slack.sync_workspace_channels", side_effect=SlackNotConnectedError("no")):
                    assert client.post(f"/api/workspaces/{wid}/slack/channels/sync").status_code == 409
                with patch("app.api.slack.sync_workspace_channels", side_effect=SlackApiError("err")):
                    assert client.post(f"/api/workspaces/{wid}/slack/channels/sync").status_code == 502
                with patch("app.api.slack.sync_workspace_channels", return_value=[{"channel_id": "C1"}]):
                    assert client.post(f"/api/workspaces/{wid}/slack/channels/sync").json()["count"] == 1

                with patch("app.api.slack.list_workspace_users", side_effect=SlackNotConnectedError("no")):
                    assert client.get(f"/api/workspaces/{wid}/slack/users").status_code == 409
                with patch("app.api.slack.list_workspace_users", side_effect=SlackApiError("err")):
                    assert client.get(f"/api/workspaces/{wid}/slack/users").status_code == 502
                with patch("app.api.slack.list_workspace_users", return_value=[
                    {"id": "USLACKBOT"},
                    {"id": "U1", "name": "alice", "profile": {"display_name": "Alice", "email": "a@e.com"}, "is_email_confirmed": True},
                ]):
                    assert len(client.get(f"/api/workspaces/{wid}/slack/users").json()["users"]) == 1

                with patch("app.api.slack.auto_match_workspace_members", side_effect=SlackNotConnectedError("no")):
                    assert client.post(f"/api/workspaces/{wid}/slack/members/auto-match").status_code == 409
                with patch("app.api.slack.auto_match_workspace_members", side_effect=SlackApiError("err")):
                    assert client.post(f"/api/workspaces/{wid}/slack/members/auto-match").status_code == 502
                with patch("app.api.slack.auto_match_workspace_members", return_value={"matched": 1}):
                    assert client.post(f"/api/workspaces/{wid}/slack/members/auto-match").json()["matched"] == 1

                with patch("app.api.slack.suggest_member_mapping", return_value={"status": "suggested"}):
                    assert client.post(f"/api/workspaces/{wid}/slack/members/{mid}/suggest", json={"slack_user_id": "U1"}).status_code == 200

            # settings validation & insert/update, test 409/422/502/200, flush, me/link/unlink
            db_s = MagicMock()
            db_s.table.side_effect = lambda n: (
                _q([{"channel_id": "C_OK", "channel_name": "ok", "is_archived": False}, {"channel_id": "C_ARC", "channel_name": "arc", "is_archived": True}])
                if n == "slack_channel_mappings" else _q([])
            )
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.get_supabase_client", return_value=db_s), \
                 patch("app.api.slack.get_workspace_slack_settings", return_value={"default_channel_id": "C_OK"}):
                assert client.put(f"/api/workspaces/{wid}/slack/settings", json={"default_channel_id": "C_BAD"}).status_code == 422
                assert client.put(f"/api/workspaces/{wid}/slack/settings", json={"default_channel_id": "C_ARC"}).status_code == 422
                assert client.put(f"/api/workspaces/{wid}/slack/settings", json={"default_channel_id": "C_OK"}).status_code == 200

            db_s.table.side_effect = lambda n: _q([{"workspace_id": str(wid)}]) if n == "slack_notification_settings" else _q([])
            db_s.rpc.return_value.execute.side_effect = RuntimeError("audit fail")
            with patch("app.api.slack.require_role", return_value="admin"), \
                 patch("app.api.slack.get_supabase_client", return_value=db_s), \
                 patch("app.api.slack.get_workspace_slack_settings", return_value={"default_channel_id": "C_OK"}):
                assert client.put(f"/api/workspaces/{wid}/slack/settings", json={"default_channel_id": "C_OK"}).status_code == 200

            with patch("app.api.slack.require_role", return_value="admin"):
                with patch("app.api.slack.get_installation", return_value=None):
                    assert client.post(f"/api/workspaces/{wid}/slack/test").status_code == 409
                with patch("app.api.slack.get_installation", return_value=inst), \
                     patch("app.api.slack.get_workspace_slack_settings", return_value={}):
                    assert client.post(f"/api/workspaces/{wid}/slack/test").status_code == 422
                with patch("app.api.slack.get_installation", return_value=inst), \
                     patch("app.api.slack.get_workspace_slack_settings", return_value={"default_channel_id": "C1"}), \
                     patch("app.api.slack.enqueue_outbox_event"), \
                     patch("app.api.slack.process_slack_outbox", side_effect=[{"failed": 1}, {"sent": 1}, {"sent": 2}]):
                    assert client.post(f"/api/workspaces/{wid}/slack/test").status_code == 502
                    assert client.post(f"/api/workspaces/{wid}/slack/test").json()["sent"] is True
                    assert client.post(f"/api/workspaces/{wid}/slack/outbox/flush").json()["sent"] == 2

            with patch("app.api.slack.require_role", return_value="member"):
                with patch("app.api.slack.slack_is_configured", return_value=True), \
                     patch("app.api.slack.get_installation", return_value=None), \
                     patch("app.api.slack.get_member_mapping", return_value=None):
                    assert client.get(f"/api/workspaces/{wid}/slack/me").json()["workspace_connected"] is False
                with patch("app.api.slack.slack_is_configured", return_value=True), \
                     patch("app.api.slack.get_installation", return_value=inst), \
                     patch("app.api.slack.get_member_mapping", side_effect=[None, {"status": "verified"}]), \
                     patch("app.api.slack.auto_match_workspace_members"):
                    assert client.get(f"/api/workspaces/{wid}/slack/me").json()["status"] == "verified"
                with patch("app.api.slack.slack_is_configured", return_value=True), \
                     patch("app.api.slack.get_installation", return_value=inst), \
                     patch("app.api.slack.get_member_mapping", return_value=None), \
                     patch("app.api.slack.auto_match_workspace_members", side_effect=RuntimeError("err")):
                    assert client.get(f"/api/workspaces/{wid}/slack/me").json()["status"] == "none"
                with patch("app.api.slack.start_manual_link", return_value={"code": "ABC123", "expires_at": "2026-12-01", "command": "/actionpulse link ABC123", "workspace_id": str(wid), "slack_team_name": "Team"}):
                    assert client.post(f"/api/workspaces/{wid}/slack/link/start").json()["code"] == "ABC123"
                with patch("app.api.slack.send_suggested_link_dm", return_value={"sent": True}):
                    assert client.post(f"/api/workspaces/{wid}/slack/link/send-dm").json()["sent"] is True
                with patch("app.api.slack.auto_match_workspace_members", side_effect=SlackNotConnectedError("no")):
                    assert client.post(f"/api/workspaces/{wid}/slack/me/auto-match").status_code == 409
                with patch("app.api.slack.unlink_member"):
                    assert client.delete(f"/api/workspaces/{wid}/slack/me").json()["unlinked"] is True
        finally:
            app.dependency_overrides.clear()

    def test_signed_webhooks_oversized_malformed_and_dispatch(self):
        # Oversized body -> 413; malformed interaction & event JSON -> 400
        with patch("app.api.slack.MAX_SLACK_WEBHOOK_BYTES", 4):
            assert client.post("/api/slack/commands", content=b"12345").status_code == 413

        with patch("app.api.slack.verify_slack_signature"):
            assert client.post("/api/slack/interactions", data={"payload": "not-json"}).status_code == 400
            assert client.post("/api/slack/interactions", data={"payload": json.dumps([1, 2])}).status_code == 400
            assert client.post("/api/slack/events", content=b"not-json").status_code == 400
            assert client.post("/api/slack/events", json=[1, 2]).status_code == 400
