"""
Comprehensive white-box tests for Slack backend services:
- app/services/slack/crypto.py
- app/services/slack/blocks.py
- app/services/slack/client.py
- app/services/slack/identity.py
- app/services/slack/events.py
- app/services/slack/agent_tools.py
- app/services/slack/interactions.py
- app/services/slack/outbox_worker.py
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.core.config import settings


def _q(data=None, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "neq", "in_", "is_", "lt", "lte", "gte", "order", "limit", "insert", "update", "upsert", "delete"):
        getattr(q, m).return_value = q
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data if data is not None else [])
    return q


class TestSlackCryptoBlocksAndClientWhiteBox:
    def test_crypto_all_validation_branches(self, monkeypatch):
        from app.services.slack.crypto import (
            decrypt_token,
            encrypt_token,
            hash_secret,
            require_slack_configured,
            slack_is_configured,
            verify_slack_signature,
        )

        # Disabled -> False and 503
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", False)
        assert slack_is_configured() is False
        with pytest.raises(HTTPException) as e503:
            require_slack_configured()
        assert e503.value.status_code == 503

        # Enabled but missing keys -> False and 503
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "")
        assert slack_is_configured() is False
        with pytest.raises(HTTPException):
            require_slack_configured()

        key = Fernet.generate_key().decode("ascii")
        monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "cid")
        monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", "csec")
        monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", "ssec")
        monkeypatch.setattr(settings, "SLACK_REDIRECT_URI", "http://localhost:8000/cb")
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", key)
        assert slack_is_configured() is False  # insecure http in production

        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", "not-valid-fernet")
        assert slack_is_configured() is False

        # Encryption / decryption guards
        monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", "")
        assert encrypt_token("") == ""
        with pytest.raises(HTTPException):
            encrypt_token("tok")
        monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", "bad-key")
        with pytest.raises(HTTPException):
            encrypt_token("tok")

        monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", key)
        assert slack_is_configured() is True
        enc = encrypt_token("xoxb-secret")
        assert decrypt_token(enc) == "xoxb-secret"
        with pytest.raises(ValueError):
            decrypt_token("")
        with pytest.raises(ValueError):
            decrypt_token("not-a-token")
        assert len(hash_secret("abc")) == 64

        # verify_slack_signature: disabled/empty secret 503, missing headers 401, bad ts 401, expired 401, wrong sig 401, valid
        with pytest.raises(HTTPException) as e401_1:
            verify_slack_signature(b"body", None, None)
        assert e401_1.value.status_code == 401
        with pytest.raises(HTTPException) as e401_2:
            verify_slack_signature(b"body", "abc", "v0=1")
        assert e401_2.value.status_code == 401
        with pytest.raises(HTTPException) as e401_3:
            verify_slack_signature(b"body", "100", "v0=1", now=1000.0)
        assert e401_3.value.status_code == 401
        with pytest.raises(HTTPException) as e401_4:
            verify_slack_signature(b"body", "1000", "v0=bad", now=1000.0)
        assert e401_4.value.status_code == 401

        sig = "v0=" + hmac.new(b"ssec", b"v0:1000:body", hashlib.sha256).hexdigest()
        verify_slack_signature(b"body", "1000", sig, now=1000.0)

        monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", "")
        with pytest.raises(HTTPException) as e_nos:
            verify_slack_signature(b"body", "1000", sig, now=1000.0)
        assert e_nos.value.status_code == 503

    def test_blocks_all_builders_and_edge_branches(self):
        from app.services.slack.blocks import (
            build_all_meeting_tasks_completed_message,
            build_meeting_approved_message,
            build_task_action_buttons,
            build_task_dm_message,
            build_task_update_message,
            format_deadline,
            mrkdwn_escape,
        )

        assert mrkdwn_escape(None) == ""
        assert mrkdwn_escape("a<b&c>d") == "a&lt;b&amp;c&gt;d"
        assert format_deadline("2026-12-01T10:00:00Z", "Invalid/Zone").endswith("UTC")
        assert format_deadline("not-iso") == "not-iso"
        assert build_task_action_buttons({}) is None

        agent_btns = build_task_action_buttons({"id": "t1", "status": "done", "execution_type": "agent", "github_pr_url": "https://gh/pr/1"})
        assert any(el["action_id"] == "view_ai_result" for el in agent_btns["elements"])

        # >12 tasks + decisions + non-agent + agent task + no tasks
        many_tasks = [
            {"id": f"t{i}", "title": f"Task {i}", "execution_type": "agent" if i == 0 else "human", "priority": "high", "primary_assignee_id": "u1"}
            for i in range(14)
        ]
        _, blks = build_meeting_approved_message(
            {"id": "m1", "title": "Sprint"}, many_tasks, [{"task": "Decided"}], {"u1": "U1"},
        )
        assert any("more task(s)" in str(b) for b in blks)
        _, blks_empty = build_meeting_approved_message({"id": "m1", "title": "Sprint"}, [], [], {})
        assert len(blks_empty) == 2

        # build_task_dm_message without actions / meeting / extra / excerpt
        _, dm_plain = build_task_dm_message(heading="Hi", task={"id": "t1"}, meeting_title=None, include_actions=False)
        assert len(dm_plain) == 1
        # build_task_update_message with actor_mention, github_pr_url, extra_lines, include_actions=False
        _, upd_plain = build_task_update_message(
            event_label="Done",
            task={"id": "t1", "status": "done", "github_pr_url": "https://gh/pr/1"},
            actor_mention="<@U2>",
            extra_lines=["Line 1"],
            include_actions=False,
        )
        assert len(upd_plain) == 1 and "View Pull Request" in str(upd_plain)
        # build_all_meeting_tasks_completed_message without id / >10 tasks
        _, comp = build_all_meeting_tasks_completed_message({"id": "m1", "title": "Sync"}, many_tasks)
        assert "14 total" in str(comp)
        _, comp_empty = build_all_meeting_tasks_completed_message({"id": "m1", "title": "Sync"}, [])
        assert len(comp_empty) == 1

    def test_client_oauth_refresh_revocation_sync_and_api_helpers(self, monkeypatch):
        from app.services.slack.client import (
            SlackApiError,
            SlackNotConnectedError,
            SlackRateLimitError,
            SlackTokenRevokedError,
            StaleSlackInstallationError,
            _mark_installation_revoked,
            _refresh_bot_token,
            delivery_installation,
            exchange_oauth_code,
            get_user_info,
            get_valid_bot_token,
            list_workspace_users,
            open_dm_channel,
            open_view,
            post_ephemeral,
            post_message,
            post_response_url,
            revoke_bot_token_best_effort,
            slack_api_call,
            sync_workspace_channels,
        )
        from app.services.slack.crypto import encrypt_token

        key = Fernet.generate_key().decode("ascii")
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", key)
        monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "cid")
        monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", "csec")
        monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", "ssec")
        monkeypatch.setattr(settings, "SLACK_REDIRECT_URI", "https://app.test/cb")

        # 1. exchange_oauth_code HTTP error -> 502 & Slack ok=False -> 400
        http_c = MagicMock()
        http_c.__enter__.return_value = http_c
        http_c.post.side_effect = httpx.ConnectError("down")
        with patch("app.services.slack.client.httpx.Client", return_value=http_c):
            with pytest.raises(HTTPException) as exc502:
                exchange_oauth_code("code1")
            assert exc502.value.status_code == 502

        http_c.post.side_effect = None
        http_c.post.return_value = MagicMock(status_code=200, json=lambda: {"ok": False, "error": "invalid_code"})
        with patch("app.services.slack.client.httpx.Client", return_value=http_c):
            with pytest.raises(HTTPException) as exc400:
                exchange_oauth_code("code1")
            assert exc400.value.status_code == 400

        # 2. _mark_installation_revoked: empty update -> return; audit & DB error swallowed
        db_rev = MagicMock()
        db_rev.table.return_value = _q([])
        with patch("app.services.slack.client.get_supabase_client", return_value=db_rev):
            _mark_installation_revoked({"workspace_id": "w1", "generation": 1}, "token_revoked")
        db_rev.table.return_value = _q([{"id": "1"}])
        db_rev.rpc.return_value.execute.side_effect = RuntimeError("audit fail")
        with patch("app.services.slack.client.get_supabase_client", return_value=db_rev):
            _mark_installation_revoked({"workspace_id": "w1", "generation": 1}, "token_revoked")
        with patch("app.services.slack.client.get_supabase_client", side_effect=RuntimeError("db fail")):
            _mark_installation_revoked({"workspace_id": "w1", "generation": 1}, "token_revoked")

        # 3. _refresh_bot_token: missing refresh token, network error, revoked error, generic error, success
        inst = {"workspace_id": "w1", "generation": 2, "slack_team_id": "T1", "status": "active", "encrypted_bot_token": encrypt_token("xoxb-old")}
        with patch("app.services.slack.client._mark_installation_revoked"):
            with pytest.raises(SlackTokenRevokedError):
                _refresh_bot_token(inst)

        inst_ref = {**inst, "encrypted_refresh_token": encrypt_token("xoxe-ref")}
        http_c.post.side_effect = httpx.ReadTimeout("slow")
        with patch("app.services.slack.client.httpx.Client", return_value=http_c):
            with pytest.raises(SlackApiError):
                _refresh_bot_token(inst_ref)

        http_c.post.side_effect = None
        http_c.post.return_value = MagicMock(status_code=200, json=lambda: {"ok": False, "error": "invalid_refresh_token"})
        with patch("app.services.slack.client.httpx.Client", return_value=http_c), \
             patch("app.services.slack.client._mark_installation_revoked"):
            with pytest.raises(SlackTokenRevokedError):
                _refresh_bot_token(inst_ref)

        http_c.post.return_value = MagicMock(status_code=400, json=lambda: {"ok": False, "error": "temporary_err"})
        with patch("app.services.slack.client.httpx.Client", return_value=http_c):
            with pytest.raises(SlackApiError):
                _refresh_bot_token(inst_ref)

        http_c.post.return_value = MagicMock(status_code=200, json=lambda: {"ok": True, "access_token": "xoxb-new", "expires_in": 3600})
        db_rev.table.return_value = _q([{"id": "1"}])
        with patch("app.services.slack.client.httpx.Client", return_value=http_c), \
             patch("app.services.slack.client.get_supabase_client", return_value=db_rev):
            assert _refresh_bot_token(inst_ref) == "xoxb-new"

        # 4. get_valid_bot_token: not active, stale binding, empty bot token, expiring token refresh
        with patch("app.services.slack.client.get_installation", return_value=None):
            with pytest.raises(SlackNotConnectedError):
                get_valid_bot_token("w1")

        ctx_tok = delivery_installation.set(("w1", "T_OTHER", 2))
        try:
            with patch("app.services.slack.client.get_installation", return_value=inst):
                with pytest.raises(StaleSlackInstallationError):
                    get_valid_bot_token("w1")
        finally:
            delivery_installation.reset(ctx_tok)

        with patch("app.services.slack.client.get_installation", return_value={**inst, "encrypted_bot_token": ""}):
            with pytest.raises(SlackNotConnectedError):
                get_valid_bot_token("w1")

        expiring = {**inst_ref, "token_expires_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat()}
        with patch("app.services.slack.client.get_installation", return_value=expiring), \
             patch("app.services.slack.client._refresh_bot_token", return_value="refreshed"):
            assert get_valid_bot_token("w1")[0] == "refreshed"

        # 5. slack_api_call: network err, 429, invalid json, 500, token_expired refresh retry, revoked, api error
        with patch("app.services.slack.client.get_valid_bot_token", return_value=("tok", inst_ref)), \
             patch("app.services.slack.client.httpx.Client", return_value=http_c):
            http_c.post.side_effect = httpx.HTTPError("net")
            with pytest.raises(SlackApiError):
                slack_api_call("w1", "chat.postMessage", data={"a": "1"})

            http_c.post.side_effect = None
            http_c.post.return_value = MagicMock(status_code=429, headers={"Retry-After": "12"})
            with pytest.raises(SlackRateLimitError) as rl:
                slack_api_call("w1", "chat.postMessage", json_body={"a": 1})
            assert rl.value.retry_after == 12

            bad_json = MagicMock(status_code=502)
            bad_json.json.side_effect = ValueError("not json")
            http_c.post.return_value = bad_json
            with pytest.raises(SlackApiError):
                slack_api_call("w1", "chat.postMessage", json_body={"a": 1})

            http_c.post.return_value = MagicMock(status_code=503, json=lambda: {"ok": False})
            with pytest.raises(SlackApiError):
                slack_api_call("w1", "chat.postMessage", json_body={"a": 1})

            http_c.post.side_effect = [
                MagicMock(status_code=200, json=lambda: {"ok": False, "error": "token_expired"}),
                MagicMock(status_code=200, json=lambda: {"ok": True, "ts": "1.2"}),
            ]
            with patch("app.services.slack.client._refresh_bot_token", return_value="tok2"):
                assert slack_api_call("w1", "chat.postMessage", json_body={"a": 1})["ts"] == "1.2"

            http_c.post.side_effect = None
            http_c.post.return_value = MagicMock(status_code=200, json=lambda: {"ok": False, "error": "account_inactive"})
            with patch("app.services.slack.client._mark_installation_revoked"):
                with pytest.raises(SlackTokenRevokedError):
                    slack_api_call("w1", "chat.postMessage", json_body={"a": 1})

            http_c.post.return_value = MagicMock(status_code=200, json=lambda: {"ok": False, "error": "not_in_channel"})
            with pytest.raises(SlackApiError) as api_err:
                slack_api_call("w1", "chat.postMessage", json_body={"a": 1})
            assert api_err.value.permanent is True

        # 6. revoke_bot_token_best_effort, sync_workspace_channels (missing_scope fallback + insert/update/delete), post/dm/users/open_view/response_url
        with patch("app.services.slack.client.get_valid_bot_token", side_effect=SlackNotConnectedError("no")):
            revoke_bot_token_best_effort("w1")
        with patch("app.services.slack.client.get_valid_bot_token", return_value=("t", inst)), \
             patch("app.services.slack.client.httpx.Client", return_value=http_c):
            http_c.post.side_effect = RuntimeError("ignore")
            revoke_bot_token_best_effort("w1")
        http_c.post.side_effect = None

        with patch("app.services.slack.client.get_installation", return_value=None):
            with pytest.raises(SlackNotConnectedError):
                sync_workspace_channels("w1")

        db_ch = MagicMock()
        db_ch.table.return_value = _q([{"channel_id": "C_EXISTING"}, {"channel_id": "C_STALE"}])
        with patch("app.services.slack.client.get_installation", return_value=inst), \
             patch("app.services.slack.client.slack_api_call", side_effect=[
                 SlackApiError("missing_scope"),
                 {"ok": True, "channels": [{"id": ""}, {"id": "C_EXISTING", "name": "general"}, {"id": "C_NEW", "name": "eng"}], "response_metadata": {"next_cursor": "c1"}},
                 {"ok": True, "channels": [], "response_metadata": {}},
             ]), \
             patch("app.services.slack.client.get_supabase_client", return_value=db_ch):
            ch_res = sync_workspace_channels("w1")
            assert len(ch_res) == 2

        with patch("app.services.slack.client.slack_api_call", side_effect=[
            {"ok": True, "ts": "1"},
            {"ok": True, "message_ts": "2"},
            {"ok": True, "channel": {}},
            {"ok": True, "members": [{"id": "U1"}], "response_metadata": {"next_cursor": "n1"}},
            {"ok": True, "members": [{"id": "U2"}], "response_metadata": {}},
            {"ok": True, "user": {"id": "U1"}},
            {"ok": True, "view": {"id": "V1"}},
        ]):
            assert post_message("w1", "C1", text="hi", blocks=[{"type": "section"}], thread_ts="0")["ts"] == "1"
            assert post_ephemeral("w1", "C1", "U1", text="hi", blocks=[{"type": "section"}], thread_ts="0")["ok"] is True
            with pytest.raises(SlackApiError):
                open_dm_channel("w1", "U1")
            assert len(list_workspace_users("w1")) == 2
            assert get_user_info("w1", "U1")["id"] == "U1"
            assert open_view("w1", "trig", {"type": "modal"})["view"]["id"] == "V1"

        with pytest.raises(ValueError):
            post_response_url("http://evil.com/x", {})
        http_c.post.return_value = MagicMock(status_code=500)
        with patch("app.services.slack.client.httpx.Client", return_value=http_c):
            with pytest.raises(SlackApiError):
                post_response_url("https://hooks.slack.com/actions/123", {"text": "x"})


class TestSlackIdentityEventsAgentInteractionsAndWorkerWhiteBox:
    def test_identity_events_and_agent_tools(self, monkeypatch):
        from app.services.slack.identity import (
            auto_match_workspace_members,
            send_suggested_link_dm,
            start_manual_link,
            suggest_member_mapping,
            unlink_member,
        )
        from app.services.slack.events import (
            _ts_second_key,
            emit_ai_execution_event,
            emit_meeting_approved,
            emit_tasks_assigned,
            enqueue_outbox_event,
            transition_task_status,
            workspace_has_active_slack,
        )
        from app.services.slack.agent_tools import (
            _caller_role,
            _resolve_allowed_channel,
            _resolve_workspace_member,
            allowed_channels_for_workspace,
            build_slack_agent_tools,
            confirm_slack_draft,
            execute_slack_agent_tool,
        )
        from app.services.slack.client import SlackApiError, SlackNotConnectedError

        # 1. Identity edge branches
        with patch("app.services.slack.identity.get_installation", return_value=None):
            with pytest.raises(SlackNotConnectedError):
                auto_match_workspace_members("w1")
            with pytest.raises(HTTPException):
                start_manual_link("w1", "u1")
            with pytest.raises(HTTPException):
                suggest_member_mapping("w1", "adm", "u1", "U1")

        db_id = MagicMock()
        inst = {"workspace_id": "w1", "status": "active", "slack_team_id": "T1"}
        # Empty workspace_members
        db_id.table.return_value = _q([])
        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity.list_workspace_users", return_value=[{"id": "USLACKBOT"}, {"id": "U_BAD_EM", "is_email_confirmed": True, "profile": {"email": "bad"}}]), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_id):
            assert auto_match_workspace_members("w1")["matched"] == 0

        # Auto-match loops: target_user missing, verified, respect_unlinked, no email/dup email, no slack match, taken slack id
        slack_users = [
            {"id": "U1", "is_email_confirmed": True, "profile": {"email": "a@e.com"}},
            {"id": "U2", "is_email_confirmed": True, "profile": {"email": "taken@e.com"}},
        ]
        wm_rows = [{"user_id": "u_miss"}, {"user_id": "u_ver"}, {"user_id": "u_unl"}, {"user_id": "u_dup1"}, {"user_id": "u_dup2"}, {"user_id": "u_noslack"}, {"user_id": "u_taken"}]
        profs = [
            {"id": "u_ver", "email": "v@e.com"},
            {"id": "u_unl", "email": "a@e.com"},
            {"id": "u_dup1", "email": "d@e.com"},
            {"id": "u_dup2", "email": "d@e.com"},
            {"id": "u_noslack", "email": "x@e.com"},
            {"id": "u_taken", "email": "taken@e.com"},
        ]
        existing_maps = [
            {"user_id": "u_ver", "status": "verified", "slack_user_id": "U9"},
            {"user_id": "u_unl", "status": "unlinked"},
            {"user_id": "u_other", "status": "verified", "slack_user_id": "U2"},
        ]
        db_id.table.side_effect = lambda n: (
            _q(wm_rows) if n == "workspace_members"
            else (_q(profs) if n == "profiles" else _q(existing_maps))
        )
        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity.list_workspace_users", return_value=slack_users), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_id):
            res_am = auto_match_workspace_members("w1", respect_unlinked=True)
            assert res_am["skipped"] == 7

        # unlink_member audit error swallowed; suggest_member_mapping 404/409/422; send_suggested_link_dm 409
        db_id.rpc.return_value.execute.side_effect = RuntimeError("audit fail")
        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity._upsert_member_mapping"), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_id):
            unlink_member("w1", "u1")

        db_id.table.side_effect = lambda n: _q([])
        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_id):
            with pytest.raises(HTTPException) as exc404:
                suggest_member_mapping("w1", "adm", "u1", "U1")
            assert exc404.value.status_code == 404

        db_id.table.side_effect = lambda n: _q([{"user_id": "u1"}]) if n == "workspace_members" else _q([{"status": "verified"}])
        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_id):
            with pytest.raises(HTTPException) as exc409:
                suggest_member_mapping("w1", "adm", "u1", "U1")
            assert exc409.value.status_code == 409

        db_id.table.side_effect = lambda n: _q([{"user_id": "u1"}]) if n == "workspace_members" else _q([])
        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_id), \
             patch("app.services.slack.identity.get_user_info", return_value={"id": "U1", "is_bot": True}):
            with pytest.raises(HTTPException) as exc422:
                suggest_member_mapping("w1", "adm", "u1", "U1")
            assert exc422.value.status_code == 422

        with patch("app.services.slack.identity.get_member_mapping", return_value=None):
            with pytest.raises(HTTPException):
                send_suggested_link_dm("w1", "u1")

        # 2. Events edge branches
        assert len(_ts_second_key("bad-ts")) == 20
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", False)
        assert workspace_has_active_slack("w1") is False
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)

        db_ev = MagicMock()
        db_ev.table.side_effect = RuntimeError("db err")
        assert workspace_has_active_slack("w1", db=db_ev) is False

        db_ev2 = MagicMock()
        db_ev2.table.side_effect = lambda n: (
            _q([{"id": "i1", "status": "active", "slack_team_id": "T1", "generation": 1}]) if n == "slack_installations"
            else _q(side_effect=RuntimeError("unique 23505"))
        )
        assert enqueue_outbox_event("w1", "t", entity_type="task", idempotency_key="k1", db=db_ev2) is False
        db_ev2.table.side_effect = lambda n: (
            _q([{"id": "i1", "status": "active", "slack_team_id": "T1", "generation": 1}]) if n == "slack_installations"
            else _q(side_effect=RuntimeError("other error"))
        )
        assert enqueue_outbox_event("w1", "t", entity_type="task", idempotency_key="k1", db=db_ev2) is False

        # emit_* exception safety & private/blocked branches
        with patch("app.services.slack.events.workspace_has_active_slack", side_effect=RuntimeError("fail")):
            emit_meeting_approved("m1", "w1", "u1", ["t1"])
        emit_tasks_assigned("m1", "w1", [])
        with patch("app.services.slack.events.workspace_has_active_slack", side_effect=RuntimeError("fail")):
            emit_tasks_assigned("m1", "w1", ["t1"], actor_user_id="u1")
        with patch("app.services.slack.events.enqueue_outbox_event", side_effect=RuntimeError("fail")):
            emit_ai_execution_event("w1", "t1", "ai_task_completed", payload={"pr_opened": True})

        # transition_task_status 404/403/400/500 & unblock/reblock warning paths
        db_tr = MagicMock()
        db_tr.table.return_value = _q([])
        with pytest.raises(HTTPException) as exc_t404:
            transition_task_status("w1", "t1", "in_progress", db=db_tr)
        assert exc_t404.value.status_code == 404

        db_tr.table.side_effect = lambda n: _q([{"id": "t1", "status": "todo", "meeting_id": "m1"}]) if n == "tasks" else _q([])
        with pytest.raises(HTTPException) as exc_t403:
            transition_task_status("w1", "t1", "in_progress", actor_user_id="u1", actor_role="member", require_assignee_or_organiser=True, db=db_tr)
        assert exc_t403.value.status_code == 403

        db_tr.table.side_effect = lambda n: (
            _q([{"id": "t1", "status": "todo", "meeting_id": "m1"}]) if n == "tasks"
            else _q([{"id": "m1", "visibility": "private", "lifecycle": "deleted"}])
        )
        with pytest.raises(HTTPException) as exc_m404:
            transition_task_status("w1", "t1", "in_progress", actor_user_id="u1", actor_role="organiser", require_assignee_or_organiser=True, db=db_tr)
        assert exc_m404.value.status_code == 404

        t_blk = MagicMock()
        for m in ("select", "eq"):
            getattr(t_blk, m).return_value = t_blk
        t_blk.execute.side_effect = [
            MagicMock(data=[{"id": "t1", "status": "todo", "blocked_by": "p1"}]),
            MagicMock(data=[{"status": "todo"}]),
        ]
        db_tr.table.side_effect = lambda n: t_blk
        with pytest.raises(HTTPException) as exc_blk:
            transition_task_status("w1", "t1", "in_progress", db=db_tr)
        assert exc_blk.value.status_code == 400

        # 3. Agent tools: _caller_role, allowed_channels, _resolve_channel, _resolve_member, build, execute, confirm_slack_draft
        db_ag = MagicMock()
        db_ag.table.return_value = _q([])
        assert _caller_role(db_ag, "w1", "u1") is None
        assert _resolve_allowed_channel(db_ag, "w1", "") is None
        assert _resolve_workspace_member(db_ag, "w1", "") is None

        db_ag.table.side_effect = lambda n: (
            _q([{"user_id": str(uuid4()), "role": "organiser"}]) if n == "workspace_members"
            else (_q([{"id": str(uuid4()), "display_name": "Alice", "email": "a@e.com"}]) if n == "profiles" else _q([]))
        )
        with patch("app.services.slack.agent_tools.get_verified_slack_user_ids", return_value={}):
            assert _resolve_workspace_member(db_ag, "w1", "alice") is not None

        from app.services.slack.agent_tools import (
            _can_disclose_to_channel,
            _noop_tool,
        )
        assert _noop_tool() == ""

        with patch("app.services.slack.agent_tools.get_installation", return_value=None):
            assert build_slack_agent_tools(uuid4(), uuid4()) == []
            assert allowed_channels_for_workspace(uuid4(), db=db_ag) == []

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_workspace_slack_settings", return_value={"allow_agent_slack_posts": False}):
            assert build_slack_agent_tools(uuid4(), uuid4()) == []
            ok_d, msg_d = _can_disclose_to_channel(db_ag, "w1", "u1", is_github_context=False)
            assert ok_d is False and "disabled" in msg_d

        db_empty = MagicMock()
        db_empty.table.return_value = _q([])
        with patch("app.services.slack.agent_tools.get_workspace_slack_settings", return_value={"allow_agent_slack_posts": True}):
            ok_nm, msg_nm = _can_disclose_to_channel(db_empty, "w1", "u1", is_github_context=False)
            assert ok_nm is False and "not a member" in msg_nm

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_ag), \
             patch("app.services.slack.outbox_worker.get_supabase_client", return_value=db_ag):
            assert len(build_slack_agent_tools(uuid4(), uuid4(), is_github_context=True)) == 6

        # _resolve_allowed_channel default/general + _resolve_workspace_member ambiguous & empty
        db_ch = MagicMock()
        db_ch.table.return_value = _q([{"channel_id": "C_DEF", "channel_name": "eng", "is_member": True, "is_archived": False, "is_private": True}])
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_workspace_slack_settings", return_value={"default_channel_id": "C_DEF"}):
            assert _resolve_allowed_channel(db_ch, "w1", "default")["channel_id"] == "C_DEF"
            assert _resolve_allowed_channel(db_ch, "w1", "general")["channel_id"] == "C_DEF"
            assert _resolve_allowed_channel(db_ch, "w1", "missing") is None
        with patch("app.services.slack.agent_tools.get_workspace_slack_settings", return_value={"default_channel_id": None}), \
             patch("app.services.slack.agent_tools.allowed_channels_for_workspace", return_value=[]):
            assert _resolve_allowed_channel(db_ch, "w1", "default") is None

        assert _resolve_workspace_member(db_empty, "w1", "alice") is None
        db_amb = MagicMock()
        db_amb.table.side_effect = lambda n: (
            _q([{"user_id": "u1"}, {"user_id": "u2"}]) if n == "workspace_members"
            else _q([{"id": "u1", "display_name": "Alice A", "email": "a1@e.com"}, {"id": "u2", "display_name": "Alice B", "email": "a2@e.com"}, {"id": "u3", "display_name": "Bob", "email": "b@e.com"}])
        )
        assert _resolve_workspace_member(db_amb, "w1", "alice") is None

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_ch):
            res_lst = execute_slack_agent_tool("slack_list_allowed_channels", {}, workspace_id=uuid4(), user_id=uuid4())
            assert "#eng" in res_lst and "private" in res_lst

        with patch("app.services.slack.agent_tools.get_installation", return_value=None), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_ag):
            assert "not actively connected" in execute_slack_agent_tool("slack_list_allowed_channels", {}, workspace_id=uuid4(), user_id=uuid4())

        db_ag.table.side_effect = None
        db_ag.table.return_value = _q([])
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_ag):
            assert "No Slack channels" in execute_slack_agent_tool("slack_list_allowed_channels", {}, workspace_id=uuid4(), user_id=uuid4())
            assert "No unique workspace" in execute_slack_agent_tool("slack_get_linked_member", {"query": "nobody"}, workspace_id=uuid4(), user_id=uuid4())
            assert "Draft preview" in execute_slack_agent_tool("slack_draft_message", {"destination": "#eng", "title": "T", "body": "Hi"}, workspace_id=uuid4(), user_id=uuid4())
            assert "non-empty body" in execute_slack_agent_tool("slack_draft_message", {"destination": "#eng", "body": ""}, workspace_id=uuid4(), user_id=uuid4())
            assert "body cannot be empty" in execute_slack_agent_tool("slack_notify_member", {"member": "a", "body": ""}, workspace_id=uuid4(), user_id=uuid4())
            assert "Could not uniquely" in execute_slack_agent_tool("slack_notify_member", {"member": "a", "body": "hi"}, workspace_id=uuid4(), user_id=uuid4())
            assert "Permission denied" in execute_slack_agent_tool("bad_tool", {}, workspace_id=uuid4(), user_id=uuid4())

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_ag), \
             patch("app.services.slack.agent_tools._resolve_workspace_member", return_value={"user_id": "u1", "display_name": "Alice", "slack_user_id": None}):
            assert "has not linked" in execute_slack_agent_tool("slack_get_linked_member", {"query": "alice"}, workspace_id=uuid4(), user_id=uuid4())
            assert "has not linked" in execute_slack_agent_tool("slack_notify_member", {"member": "alice", "body": "hi"}, workspace_id=uuid4(), user_id=uuid4())

        u_target = str(uuid4())
        db_draft = MagicMock()
        db_draft.table.return_value = _q([{"id": str(uuid4())}])
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_draft), \
             patch("app.services.slack.agent_tools._resolve_workspace_member", return_value={"user_id": u_target, "display_name": "Alice", "slack_user_id": "U1"}):
            assert "verified and linked" in execute_slack_agent_tool("slack_get_linked_member", {"query": "alice"}, workspace_id=uuid4(), user_id=uuid4())
            assert getattr(execute_slack_agent_tool("slack_notify_member", {"member": "alice", "body": "hi"}, workspace_id=uuid4(), user_id=uuid4()), "slack_draft", None) is not None

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_draft), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(True, None)), \
             patch("app.services.slack.agent_tools._resolve_allowed_channel", return_value=None):
            assert "not in the workspace" in execute_slack_agent_tool("slack_send_message", {"channel": "#nope", "body": "hi"}, workspace_id=uuid4(), user_id=uuid4())

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_draft), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(True, None)), \
             patch("app.services.slack.agent_tools._resolve_allowed_channel", return_value={"channel_id": "C1", "channel_name": "eng"}):
            assert "body cannot be empty" in execute_slack_agent_tool("slack_send_message", {"channel": "#eng", "body": ""}, workspace_id=uuid4(), user_id=uuid4())
            assert getattr(execute_slack_agent_tool("slack_publish_report", {"channel": "#eng", "title": "R", "body": "Report"}, workspace_id=uuid4(), user_id=uuid4()), "slack_draft", None) is not None

        # confirm_slack_draft branches (inactive, expired, dm/channel fail 502, success + task/audit update)
        wid, uid, did = uuid4(), uuid4(), uuid4()
        with patch("app.services.slack.agent_tools.get_installation", return_value=None), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_ag):
            with pytest.raises(HTTPException):
                confirm_slack_draft(wid, uid, did)

        db_sd = MagicMock()
        db_sd.rpc.return_value.execute.side_effect = RuntimeError("no rpc")
        db_sd.table.return_value = _q([])
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd):
            with pytest.raises(HTTPException) as exc_exp:
                confirm_slack_draft(wid, uid, did)
            assert exc_exp.value.status_code == 409

        draft_dm = {"id": str(did), "action": "notify_member", "target_user_id": str(uid), "target_label": "Alice", "body": "Hello", "title": "T", "task_id": str(uuid4())}
        db_sd.rpc.return_value.execute.side_effect = None
        db_sd.rpc.return_value.execute.return_value = MagicMock(data=draft_dm)
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools.get_verified_slack_user_ids", return_value={}):
            with pytest.raises(HTTPException) as exc_nl:
                confirm_slack_draft(wid, uid, did)
            assert exc_nl.value.status_code == 409

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools.get_verified_slack_user_ids", return_value={str(uid): "U1"}), \
             patch("app.services.slack.agent_tools.send_dm", side_effect=SlackApiError("cant_dm")):
            with pytest.raises(HTTPException) as exc502_dm:
                confirm_slack_draft(wid, uid, did)
            assert exc502_dm.value.status_code == 502

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools.get_verified_slack_user_ids", return_value={str(uid): "U1"}), \
             patch("app.services.slack.agent_tools.send_dm", return_value={"ts": "8.8"}):
            res_dm_ok = confirm_slack_draft(wid, uid, did)
            assert "Alice" in res_dm_ok.answer

        draft_ch_missing = {"id": str(did), "action": "send_message", "channel_id": "C_BAD", "body": "Hi"}
        db_sd.rpc.return_value.execute.return_value = MagicMock(data=draft_ch_missing)
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(False, "Denied")):
            with pytest.raises(HTTPException) as exc403:
                confirm_slack_draft(wid, uid, did)
            assert exc403.value.status_code == 403

        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(True, None)), \
             patch("app.services.slack.agent_tools._resolve_allowed_channel", return_value=None):
            with pytest.raises(HTTPException) as exc409_ch:
                confirm_slack_draft(wid, uid, did)
            assert exc409_ch.value.status_code == 409

        draft_ch = {"id": str(did), "action": "send_message", "channel_id": "C1", "body": "Update", "task_id": str(uuid4())}
        db_sd.rpc.return_value.execute.side_effect = [MagicMock(data=draft_ch), RuntimeError("audit err")]
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(True, None)), \
             patch("app.services.slack.agent_tools._resolve_allowed_channel", return_value={"channel_id": "C1", "channel_name": "eng"}), \
             patch("app.services.slack.agent_tools.post_message", side_effect=SlackApiError("channel_not_found")):
            with pytest.raises(HTTPException) as exc502_ch:
                confirm_slack_draft(wid, uid, did)
            assert exc502_ch.value.status_code == 502

        db_sd.rpc.return_value.execute.side_effect = [MagicMock(data=draft_ch), RuntimeError("audit err")]
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_sd), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(True, None)), \
             patch("app.services.slack.agent_tools._resolve_allowed_channel", return_value={"channel_id": "C1", "channel_name": "eng"}), \
             patch("app.services.slack.agent_tools.post_message", return_value={"ts": "9.9"}):
            res_ch = confirm_slack_draft(wid, uid, did)
            assert "#eng" in res_ch.answer

    def test_interactions_and_outbox_worker_branches(self, monkeypatch):
        from app.services.slack.interactions import (
            _send_ephemeral_feedback,
            handle_blocker_action_sync,
            handle_slash_command,
            process_interaction_background,
            process_slack_event_background,
            record_event_receipt_once,
        )
        from app.services.slack.outbox_worker import (
            _assert_installation_binding,
            _claim_due_outbox_rows,
            _post_to_channel_or_thread,
            process_slack_daily_digests,
            process_slack_outbox,
            process_slack_reminders,
        )
        from app.services.slack.client import SlackApiError, SlackRateLimitError, SlackTokenRevokedError, StaleSlackInstallationError

        # 1. Interactions: _send_ephemeral_feedback fallback, slash command variants, blocker action guards
        with patch("app.services.slack.interactions.post_response_url", side_effect=RuntimeError("url fail")), \
             patch("app.services.slack.interactions.post_ephemeral", side_effect=RuntimeError("eph fail")):
            _send_ephemeral_feedback("w1", "C1", "U1", "https://hooks.slack.com/r", "hi")

        assert "ActionPulse Slack Commands" in handle_slash_command({"text": "help"})["text"]
        assert "Usage:" in handle_slash_command({"text": "link"})["text"]
        assert "Unknown subcommand" in handle_slash_command({"text": "bogus"})["text"]

        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=None):
            assert "not linked" in handle_slash_command({"team_id": "T1", "user_id": "U1", "text": "tasks"})["text"]
            handle_blocker_action_sync({"team": {"id": "T1"}, "user": {"id": "U1"}, "channel": {"id": "C1"}})

        db_i = MagicMock()
        db_i.table.return_value = _q([])
        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_i), \
             patch("app.services.slack.interactions.post_ephemeral"):
            assert "no open tasks" in handle_slash_command({"team_id": "T1", "user_id": "U1", "text": "tasks"})["text"].lower()
            assert "no overdue" in handle_slash_command({"team_id": "T1", "user_id": "U1", "text": "overdue"})["text"].lower()
            handle_blocker_action_sync({"team": {"id": "T1"}, "user": {"id": "U1"}, "channel": {"id": "C1"}, "actions": [{"value": "t1"}]})

        # Confirm personal link failure, view_submission non-blocker/error, view_ai_result missing & denied
        with patch("app.services.slack.interactions.complete_manual_link", return_value={"ok": False, "message": "Expired"}), \
             patch("app.services.slack.interactions._send_ephemeral_feedback") as m_fb:
            process_interaction_background({"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"}, "actions": [{"action_id": "confirm_personal_link", "value": "BAD"}]})
            assert "Expired" in m_fb.call_args.args[4]

        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_i):
            process_interaction_background({"type": "view_submission", "view": {"callback_id": "other"}})
            process_interaction_background({"type": "block_actions", "actions": []})
            process_interaction_background({"type": "block_actions", "actions": [{"action_id": "view_task", "value": "t1"}]})
            process_interaction_background({"type": "block_actions", "actions": [{"action_id": "unknown", "value": "t1"}]})

        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_i), \
             patch("app.services.slack.interactions.transition_task_status", side_effect=HTTPException(403, "Denied")), \
             patch("app.services.slack.interactions._send_ephemeral_feedback") as m_fb2:
            process_interaction_background({
                "type": "view_submission",
                "team": {"id": "T1"}, "user": {"id": "U1"},
                "view": {"callback_id": "report_blocker_modal", "private_metadata": "t1|https://hooks.slack.com/x", "state": {"values": {}}},
            })
            assert "Denied" in m_fb2.call_args.args[4]

        # record_event_receipt_once & process_slack_event_background guards
        assert record_event_receipt_once(None, "T1", "app_mention") is True
        db_i.table.side_effect = RuntimeError("dup")
        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_i):
            assert record_event_receipt_once("ev1", "T1", "app_mention") is False
        db_i.table.side_effect = None

        process_slack_event_background({"team_id": "", "event": {}})
        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_i), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value=None):
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention"}})
        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_i), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": "w1"}):
            process_slack_event_background({"team_id": "T1", "event": {"type": "other_event"}})
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "bot_id": "B1", "user": "U1", "channel": "C1"}})

        # 2. Outbox worker edge branches: binding, _claim_due_outbox_rows fallback, _deliver outcomes & retries, reminders, daily digests
        with patch("app.services.slack.outbox_worker.get_installation", return_value={"status": "active", "slack_team_id": "T2", "generation": 1}):
            with pytest.raises(StaleSlackInstallationError):
                _assert_installation_binding("w1", expected_team_id="T1", expected_generation=1)
        with patch("app.services.slack.outbox_worker.get_installation", return_value={"status": "active", "slack_team_id": "T1", "generation": 2}):
            with pytest.raises(StaleSlackInstallationError):
                _assert_installation_binding("w1", expected_team_id="T1", expected_generation=1)

        db_w = MagicMock()
        db_w.rpc.return_value.execute.side_effect = RuntimeError("no rpc")
        db_w.table.return_value = _q([{"id": "o1", "workspace_id": "w1", "event_type": "daily_progress_digest", "payload": {}}])
        claimed = _claim_due_outbox_rows(db_w, "worker-1", 10, "w1")
        assert len(claimed) == 1

        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", False)
        assert process_slack_outbox()["processed"] == 0
        assert process_slack_reminders()["overdue" if False else "task_overdue"] == 0
        assert process_slack_daily_digests() == 0

        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        with patch("app.services.slack.outbox_worker.get_supabase_client", return_value=db_w), \
             patch("app.services.slack.outbox_worker._claim_due_outbox_rows", return_value=[{"id": "o1"}, {"id": "o2"}, {"id": "o3"}]), \
             patch("app.services.slack.outbox_worker._deliver_outbox_item", side_effect=[
                 SlackTokenRevokedError("revoked"),
                 SlackRateLimitError(retry_after=10),
                 RuntimeError("unexpected"),
             ]):
            st = process_slack_outbox("w1")
            assert st["failed"] == 3

        # process_slack_reminders with inactive vs overdue/due_24h tasks
        db_rem = MagicMock()
        now = datetime.now(UTC)
        db_rem.table.side_effect = lambda n: (
            _q([{"workspace_id": "w1"}]) if n == "slack_installations"
            else (_q([
                {"id": "t_over", "workspace_id": "w1", "deadline_utc": (now - timedelta(hours=2)).isoformat(), "status": "todo", "execution_type": "human"},
                {"id": "t_soon", "workspace_id": "w1", "deadline_utc": (now + timedelta(hours=2)).isoformat(), "status": "todo", "execution_type": "human"},
                {"id": "t_bad", "workspace_id": "w1", "deadline_utc": "bad-date", "status": "todo", "execution_type": "human"},
            ]) if n == "tasks"
            else (_q([{"task_id": "t_soon", "user_id": "u1"}]) if n == "task_assignees" else _q([])))
        )
        with patch("app.services.slack.outbox_worker.get_supabase_client", return_value=db_rem), \
             patch("app.services.slack.outbox_worker.enqueue_outbox_event", return_value=True), \
             patch("app.services.slack.outbox_worker.process_slack_outbox"):
            rem = process_slack_reminders()
            assert rem["deadline_approaching"] == 1 and rem["task_overdue"] == 1

        # process_slack_daily_digests
        db_dig = MagicMock()
        db_dig.table.return_value = _q([{"workspace_id": "w1", "daily_digest_enabled": True, "daily_digest_hour_utc": 0}])
        with patch("app.services.slack.outbox_worker.get_supabase_client", return_value=db_dig), \
             patch("app.services.slack.outbox_worker.enqueue_outbox_event", return_value=True), \
             patch("app.services.slack.outbox_worker.process_slack_outbox"):
            assert process_slack_daily_digests() == 1

    def test_deliver_outbox_variants_interactions_events_and_client_remaining_edges(self, monkeypatch):
        from app.services.slack.events import transition_task_status
        from app.services.slack.interactions import process_interaction_background, process_slack_event_background
        from app.services.slack.outbox_worker import _deliver_outbox_item

        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        inst = {"id": "i1", "workspace_id": "w1", "status": "active", "slack_team_id": "T1", "generation": 1}

        # 1. _deliver_outbox_item variants: member_joined, event_disabled, daily_progress_digest, all_meeting_tasks_completed,
        # dependency_resolved (agent + human), task_blocked (prereq owners), ai_execution_failed, ai_task_completed (slack_delivery_required)
        db = MagicMock()
        with patch("app.services.slack.outbox_worker._assert_installation_binding", return_value=inst), \
             patch("app.services.slack.outbox_worker.auto_match_workspace_members") as m_am:
            assert _deliver_outbox_item(db, {"id": "o1", "workspace_id": "w1", "event_type": "member_joined", "target_user_id": "u1"}) == "sent"
            assert m_am.called

        with patch("app.services.slack.outbox_worker._assert_installation_binding", return_value=inst), \
             patch("app.services.slack.outbox_worker.get_workspace_slack_settings", return_value={
                 "default_channel_id": "C1", "event_channels": {},
                 "enabled_events": {"task_started": False, "daily_progress_digest": True, "all_meeting_tasks_completed": True, "dependency_resolved": True, "task_blocked": True, "ai_execution_failed": True, "ai_task_completed": True},
                 "event_destinations": {"dependency_resolved": "both", "task_blocked": "both", "ai_execution_failed": "both", "ai_task_completed": "thread"},
                 "use_meeting_threads": True,
             }):
            assert _deliver_outbox_item(db, {"id": "o2", "workspace_id": "w1", "event_type": "task_started"}) == "skipped"

        now = datetime.now(UTC)
        db.table.side_effect = lambda n: (
            _q([{"name": "Team"}]) if n == "workspaces"
            else (_q([
                {"id": "t1", "status": "todo", "deadline_utc": (now - timedelta(hours=1)).isoformat(), "meeting_id": "m1"},
                {"id": "t2", "status": "done", "deadline_utc": None, "meeting_id": "m1"},
                {"id": "t3", "status": "in_progress", "deadline_utc": (now + timedelta(hours=3)).isoformat(), "meeting_id": "m1"},
            ]) if n == "tasks"
            else (_q([{"channel_id": "C1", "is_archived": False}]) if n == "slack_channel_mappings" else _q([])))
        )
        ws_set_on = {
            "default_channel_id": "C1", "event_channels": {}, "daily_digest_enabled": True, "use_meeting_threads": True,
            "enabled_events": {"daily_progress_digest": True, "all_meeting_tasks_completed": True, "dependency_resolved": True, "task_blocked": True, "ai_execution_failed": True, "ai_task_completed": True, "task_started": True},
            "event_destinations": {"dependency_resolved": "both", "task_blocked": "both", "ai_execution_failed": "both", "ai_task_completed": "thread", "task_started": "thread"},
        }
        with patch("app.services.slack.outbox_worker._assert_installation_binding", return_value=inst), \
             patch("app.services.slack.outbox_worker.get_workspace_slack_settings", return_value=ws_set_on), \
             patch("app.services.slack.outbox_worker._post_to_channel_or_thread", return_value={"ts": "1.1"}), \
             patch("app.services.slack.outbox_worker._send_dm_logged", return_value=True):
            assert _deliver_outbox_item(db, {"id": "o3", "workspace_id": "w1", "event_type": "daily_progress_digest"}) == "sent"

        # dependency_resolved agent + consents
        db_dep = MagicMock()
        db_dep.table.return_value = _q([{"id": "c1"}])
        with patch("app.services.slack.outbox_worker._assert_installation_binding", return_value=inst), \
             patch("app.services.slack.outbox_worker.get_workspace_slack_settings", return_value=ws_set_on), \
             patch("app.services.slack.outbox_worker._load_task_context", return_value=(
                 {"id": "t1", "workspace_id": "w1", "title": "Fix", "status": "todo", "execution_type": "agent", "slack_delivery_required": True, "blocked_by": None, "meeting_id": "m1"},
                 {"id": "m1", "lifecycle": "active", "title": "Sync", "visibility": "workspace", "ai_processing": True, "organiser_id": "org1", "timezone": "UTC"},
                 ["u1"],
             )), \
             patch("app.services.slack.outbox_worker.get_verified_slack_user_ids", return_value={"u1": "U1", "org1": "U_ORG"}), \
             patch("app.services.slack.outbox_worker._get_meeting_thread", return_value={"channel_id": "C1", "thread_ts": "1.0"}), \
             patch("app.services.slack.outbox_worker._post_to_channel_or_thread", return_value={"ts": "2.2"}), \
             patch("app.services.slack.outbox_worker._send_dm_logged", return_value=True):
            assert _deliver_outbox_item(db_dep, {"id": "o4", "workspace_id": "w1", "event_type": "dependency_resolved", "entity_id": "t1", "payload": {"prerequisite_title": "Setup"}}) == "sent"
            assert _deliver_outbox_item(db_dep, {"id": "o5", "workspace_id": "w1", "event_type": "task_blocked", "entity_id": "t1", "payload": {"blocker_reason": "Blocked by CI"}}) == "sent"
            assert _deliver_outbox_item(db_dep, {"id": "o6", "workspace_id": "w1", "event_type": "ai_execution_failed", "entity_id": "t1", "payload": {"blocker_reason": "Timeout"}}) == "sent"
            assert _deliver_outbox_item(db_dep, {"id": "o7", "workspace_id": "w1", "event_type": "ai_task_completed", "entity_id": "t1", "payload": {"pr_opened": True}}) == "sent"

        # 2. Interactions: view_ai_result access denied & allowed + app_mention (link + bedrock disabled + copilot + HTTPException)
        db_int = MagicMock()
        db_int.table.side_effect = lambda n: (
            _q([{"id": "t1", "title": "AI", "meeting_id": "m1", "execution_type": "agent", "github_pr_url": "https://gh/pr/1", "agent_run_status": "pr_opened"}]) if n == "tasks"
            else (_q([{"visibility": "private", "organiser_id": "org1"}]) if n == "meetings"
                  else (_q([{"role": "member"}]) if n == "workspace_members" else _q([])))
        )
        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_int), \
             patch("app.services.slack.interactions._send_ephemeral_feedback") as m_fb:
            process_interaction_background({"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"}, "actions": [{"action_id": "view_ai_result", "value": "t1"}]})
            assert "Access denied" in m_fb.call_args.args[4]

        db_int.table.side_effect = lambda n: (
            _q([{"id": "t1", "title": "AI", "meeting_id": "m1", "execution_type": "agent", "github_pr_url": "https://gh/pr/1", "agent_run_status": "pr_opened"}]) if n == "tasks"
            else (_q([{"visibility": "workspace", "organiser_id": "org1"}]) if n == "meetings"
                  else (_q([{"role": "member"}]) if n == "workspace_members" else _q([])))
        )
        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_int), \
             patch("app.services.slack.interactions._send_ephemeral_feedback") as m_fb2:
            process_interaction_background({"type": "block_actions", "team": {"id": "T1"}, "user": {"id": "U1"}, "actions": [{"action_id": "view_ai_result", "value": "t1"}]})
            assert "Open PR" in m_fb2.call_args.args[4]

        # app_mention: link command, unlinked user, bedrock off, copilot+fallback, HTTPException
        wid_s, uid_s = str(uuid4()), str(uuid4())
        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_int), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": wid_s}), \
             patch("app.services.slack.interactions.complete_manual_link", return_value={"ok": True}), \
             patch("app.services.slack.interactions.post_message"):
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "user": "U1", "channel": "D1", "channel_type": "im", "text": "<@B1> link ABC12345"}})

        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_int), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": wid_s}), \
             patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=None), \
             patch("app.services.slack.interactions.post_ephemeral"):
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "user": "U1", "channel": "C1", "text": "<@B1> hello"}})

        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_int), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": wid_s}), \
             patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=(wid_s, uid_s)), \
             patch("app.services.slack.interactions.bedrock_is_configured", return_value=True), \
             patch("app.services.slack.interactions.answer_workspace_chat", return_value=MagicMock(answer="This topic was not discussed or found.")), \
             patch("app.services.slack.interactions.answer_work_question", return_value=MagicMock(answer="Sprint plan OK")), \
             patch("app.services.slack.interactions.post_ephemeral"):
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "user": "U1", "channel": "C1", "text": "<@B1> help sprint plan"}})

        # 3. events.py unblock + reblock + all_meeting_tasks_completed trigger paths
        w_uuid, m_uuid, t1_uuid, t2_uuid = str(uuid4()), str(uuid4()), str(uuid4()), str(uuid4())
        t_unblk = MagicMock()
        for m in ("select", "eq", "neq", "update"):
            getattr(t_unblk, m).return_value = t_unblk
        t_unblk.execute.side_effect = [
            MagicMock(data=[{"id": t1_uuid, "status": "in_progress", "meeting_id": m_uuid, "execution_type": "human", "title": "Auth"}]),
            MagicMock(data=[{"id": t1_uuid, "updated_at": "2026-12-01T10:00:00+00:00"}]),
            MagicMock(data=[{"id": t2_uuid, "updated_at": "2026-12-01T10:00:00+00:00"}]),
            MagicMock(data=[{"id": t1_uuid, "status": "done"}, {"id": t2_uuid, "status": "done"}]),
        ]
        db_tr2 = MagicMock()
        db_tr2.table.side_effect = lambda n: (
            t_unblk if n == "tasks"
            else (_q([{"id": m_uuid, "visibility": "workspace", "organiser_id": "u1", "lifecycle": "active"}]) if n == "meetings"
                  else (_q([{"id": "i1", "status": "active", "slack_team_id": "T1", "generation": 1}]) if n == "slack_installations" else _q([])))
        )
        res_tr = transition_task_status(w_uuid, t1_uuid, "done", db=db_tr2)
        assert res_tr["unblocked_tasks_count"] == 1

        # 4. Remaining edges across blocks, agent_tools, identity, client, events, interactions, outbox_worker
        from app.services.slack.blocks import build_task_dm_message, build_task_update_message
        from app.services.slack.agent_tools import confirm_slack_draft
        from app.services.slack.identity import (
            _eligible_slack_users_by_email,
            auto_match_workspace_members,
            complete_manual_link,
            get_verified_slack_user_ids,
            resolve_actionpulse_user,
            send_suggested_link_dm,
        )
        from app.services.slack.client import (
            SlackApiError,
            SlackNotConnectedError,
            StaleSlackInstallationError,
            delivery_installation,
            get_valid_bot_token,
            list_workspace_users,
            open_dm_channel,
            post_ephemeral,
            post_response_url,
            revoke_bot_token_best_effort,
            sync_workspace_channels,
        )
        from app.services.slack.events import _check_all_meeting_tasks_completed, emit_meeting_approved, emit_tasks_assigned

        # blocks.py include_actions=False & no meta
        _, b_dm = build_task_dm_message(heading="H", task={"id": "t1", "title": "T"}, meeting_title=None, include_actions=False)
        assert len(b_dm) == 1
        _, b_up = build_task_update_message(event_label="Updated", task={"id": "t1", "title": "T", "status": "todo"}, include_actions=False)
        assert len(b_up) == 1

        # agent_tools: fallback DB table delete + confirm_slack_draft without task_id + tasks update error swallowed
        did2, wid2, uid2 = uuid4(), uuid4(), uuid4()
        db_fb = MagicMock()
        db_fb.rpc.return_value.execute.side_effect = [RuntimeError("no rpc"), RuntimeError("no audit")]
        db_fb.table.side_effect = lambda n: (
            _q([{"id": str(did2), "action": "send_message", "channel_id": "C1", "body": "Hi", "task_id": str(uuid4())}])
            if n == "slack_chat_drafts"
            else (_q(side_effect=RuntimeError("tasks update fail")) if n == "tasks" else _q([]))
        )
        with patch("app.services.slack.agent_tools.get_installation", return_value=inst), \
             patch("app.services.slack.agent_tools.get_supabase_client", return_value=db_fb), \
             patch("app.services.slack.agent_tools._can_disclose_to_channel", return_value=(True, None)), \
             patch("app.services.slack.agent_tools._resolve_allowed_channel", return_value={"channel_id": "C1", "channel_name": "eng"}), \
             patch("app.services.slack.agent_tools.post_message", return_value={"ts": "1.2"}):
            assert "#eng" in confirm_slack_draft(wid2, uid2, did2).answer

        # client.py: stale binding, refresh before expiry, SlackApiError re-raised, revoke_bot_token_best_effort,
        # sync_workspace_channels missing_scope fallback, post_ephemeral w/ blocks+thread_ts, open_dm_channel error,
        # list_workspace_users cursor loop, post_response_url error
        tok_ctx = delivery_installation.set(("w1", "T_WRONG", 1))
        try:
            with patch("app.services.slack.client.get_installation", return_value={"status": "active", "slack_team_id": "T1", "generation": 1}):
                with pytest.raises(StaleSlackInstallationError):
                    get_valid_bot_token("w1")
        finally:
            delivery_installation.reset(tok_ctx)

        past_iso = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        with patch("app.services.slack.client.get_installation", return_value={"status": "active", "slack_team_id": "T1", "generation": 1, "encrypted_bot_token": "enc", "encrypted_refresh_token": "ref", "token_expires_at": past_iso}), \
             patch("app.services.slack.client._refresh_bot_token", return_value="new_tok"):
            assert get_valid_bot_token("w1")[0] == "new_tok"

        with patch("app.services.slack.client.get_installation", return_value={"status": "active", "slack_team_id": "T1", "generation": 1, "encrypted_bot_token": "enc", "encrypted_refresh_token": "ref", "token_expires_at": past_iso}), \
             patch("app.services.slack.client._refresh_bot_token", side_effect=SlackApiError("refresh_bad")):
            with pytest.raises(SlackApiError):
                get_valid_bot_token("w1")

        with patch("app.services.slack.client.get_valid_bot_token", side_effect=RuntimeError("no")):
            revoke_bot_token_best_effort("w1")

        with patch("app.services.slack.client.get_valid_bot_token", return_value=("tok", {})), \
             patch("app.services.slack.client.httpx.Client") as m_hc:
            m_hc.return_value.__enter__.return_value.post.side_effect = RuntimeError("net fail")
            revoke_bot_token_best_effort("w1")

        _q_db = MagicMock()
        _q_db.table.return_value = _q([])
        with patch("app.services.slack.client.get_installation", return_value={"status": "active", "slack_team_id": "T1"}), \
             patch("app.services.slack.client.slack_api_call", side_effect=[
                 SlackApiError("missing_scope"),
                 {"channels": [{"id": "C1", "name": "general"}, {"id": ""}], "response_metadata": {"next_cursor": "c2"}},
                 {"channels": [], "response_metadata": {}},
             ]), \
             patch("app.services.slack.client.get_supabase_client", return_value=_q_db):
            assert len(sync_workspace_channels("w1")) == 1

        with patch("app.services.slack.client.slack_api_call", return_value={"ts": "1"}) as m_call:
            post_ephemeral("w1", "C1", "U1", text="hi", blocks=[{"type": "divider"}], thread_ts="1.0")
            assert m_call.call_args.kwargs["json_body"]["thread_ts"] == "1.0"

        with patch("app.services.slack.client.slack_api_call", return_value={"channel": {}}):
            with pytest.raises(SlackApiError):
                open_dm_channel("w1", "U1")

        with patch("app.services.slack.client.slack_api_call", side_effect=[
            {"members": [{"id": "U1"}], "response_metadata": {"next_cursor": "next"}},
            {"members": [{"id": "U2"}], "response_metadata": {}},
        ]):
            assert len(list_workspace_users("w1")) == 2

        with patch("app.services.slack.client.httpx.Client") as m_pr:
            m_pr.return_value.__enter__.return_value.post.return_value = MagicMock(status_code=500)
            with pytest.raises(SlackApiError):
                post_response_url("https://hooks.slack.com/actions/x", {})

        # identity.py missing edges
        assert _eligible_slack_users_by_email([{"id": "U1", "is_bot": True}]) == {}
        assert get_verified_slack_user_ids("w1", []) == {}
        db_none_m = MagicMock()
        db_none_m.table.return_value = _q([])
        with patch("app.services.slack.identity.get_supabase_client", return_value=db_none_m):
            assert get_verified_slack_user_ids("w1", ["u1"]) == {}
        with patch("app.services.slack.identity.get_installation_by_team", return_value=None):
            assert resolve_actionpulse_user("T1", "U1") is None
            assert complete_manual_link("T1", "U1", "ABCDEF12")["error"] == "workspace_not_connected"
        assert complete_manual_link("T1", "U1", "!")["error"] == "invalid_format"
        db_nm = MagicMock()
        db_nm.table.side_effect = lambda n: _q([{"user_id": "u1"}]) if n == "slack_member_mappings" else _q([])
        with patch("app.services.slack.identity.get_installation_by_team", return_value={"workspace_id": "w1"}), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_nm):
            assert resolve_actionpulse_user("T1", "U1") is None

        with patch("app.services.slack.identity.get_installation", return_value=inst), \
             patch("app.services.slack.identity.get_member_mapping", return_value={"slack_user_id": "U1", "status": "suggested"}), \
             patch("app.services.slack.identity.get_supabase_client", return_value=db_nm), \
             patch("app.services.slack.identity.send_dm", side_effect=SlackApiError("err")):
            db_nm.rpc.return_value.execute.return_value = MagicMock(data={"code": "ABC12345", "expires_at": "x", "command": "/a"})
            with pytest.raises(HTTPException) as exc502_s:
                send_suggested_link_dm("w1", "u1")
            assert exc502_s.value.status_code == 502

        # events.py inactive/private/DB error/reopen/reblock warning branches
        with patch("app.services.slack.events.get_supabase_client", return_value=db_nm), \
             patch("app.services.slack.events.workspace_has_active_slack", return_value=False):
            emit_meeting_approved("m1", "w1", "u1", ["t1"])
            emit_tasks_assigned("m1", "w1", ["t1"])
        _check_all_meeting_tasks_completed(MagicMock(), "w1", None, "u1", "k")
        db_ev_e = MagicMock()
        db_ev_e.table.return_value = _q([])
        _check_all_meeting_tasks_completed(db_ev_e, "w1", "m1", "u1", "k")
        db_ev_e.table.side_effect = RuntimeError("fail")
        _check_all_meeting_tasks_completed(db_ev_e, "w1", "m1", "u1", "k")

        # transition_task_status private meeting not-participant 404, update empty->500, reopen->task_reopened+reblock warning
        db_pr_nf = MagicMock()
        db_pr_nf.table.side_effect = lambda n: (
            _q([{"id": t1_uuid, "status": "todo", "meeting_id": m_uuid}]) if n == "tasks"
            else (_q([{"id": m_uuid, "visibility": "private", "organiser_id": "org_other", "lifecycle": "active"}]) if n == "meetings"
                  else _q([]))
        )
        with pytest.raises(HTTPException) as exc_pnf:
            transition_task_status(w_uuid, t1_uuid, "in_progress", actor_user_id="org2", actor_role="organiser", require_assignee_or_organiser=True, db=db_pr_nf)
        assert exc_pnf.value.status_code == 404

        t_reop = MagicMock()
        for m in ("select", "eq", "neq", "update"):
            getattr(t_reop, m).return_value = t_reop
        t_reop.execute.side_effect = [
            MagicMock(data=[{"id": t1_uuid, "status": "done", "meeting_id": m_uuid, "execution_type": "human", "title": "Auth"}]),
            MagicMock(data=[{"id": t1_uuid, "updated_at": "2026-12-01T10:00:00+00:00"}]),
            RuntimeError("reblock warn"),
        ]
        db_reop = MagicMock()
        db_reop.table.side_effect = lambda n: t_reop if n == "tasks" else _q([{"id": "i1", "status": "active"}])
        assert transition_task_status(w_uuid, t1_uuid, "todo", db=db_reop)["status"] == "todo"

        t_uemp = MagicMock()
        for m in ("select", "eq", "update"):
            getattr(t_uemp, m).return_value = t_uemp
        t_uemp.execute.side_effect = [MagicMock(data=[{"id": t1_uuid, "status": "todo"}]), MagicMock(data=[])]
        db_uemp = MagicMock()
        db_uemp.table.side_effect = lambda n: t_uemp
        with pytest.raises(HTTPException) as exc500_u:
            transition_task_status(w_uuid, t1_uuid, "in_progress", db=db_uemp)
        assert exc500_u.value.status_code == 500

        # interactions.py /status, /overdue w/ due + bad date, handle_blocker_action_sync, app_mention errors
        from app.services.slack.interactions import handle_blocker_action_sync, handle_slash_command

        db_sl = MagicMock()
        now_dt = datetime.now(UTC)
        db_sl.table.side_effect = lambda n: (
            _q([{"name": "Team"}]) if n == "workspaces"
            else (_q([
                {"id": t1_uuid, "title": "Late", "status": "todo", "priority": "high", "deadline_utc": (now_dt - timedelta(hours=2)).isoformat()},
                {"id": t2_uuid, "title": "Bad", "status": "blocked", "priority": "low", "deadline_utc": "bad-date"},
            ]) if n == "tasks" else _q([]))
        )
        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_sl), \
             patch("app.services.slack.interactions._user_assigned_tasks", return_value=[
                 {"id": t1_uuid, "title": "Late", "status": "todo", "priority": "high", "deadline_utc": (now_dt - timedelta(hours=2)).isoformat()},
                 {"id": t2_uuid, "title": "Bad", "status": "blocked", "priority": "low", "deadline_utc": "bad-date"},
             ]):
            assert "Team Status" in handle_slash_command({"team_id": "T1", "user_id": "U1", "text": "status"})["text"]
            assert "Late" in handle_slash_command({"team_id": "T1", "user_id": "U1", "text": "overdue"})["text"]

        db_blk2 = MagicMock()
        db_blk2.table.side_effect = lambda n: (
            _q([{"role": "member"}]) if n == "workspace_members"
            else (_q([{"id": "t1", "title": "T"}]) if n == "tasks" else _q([]))
        )
        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", return_value=db_blk2), \
             patch("app.services.slack.interactions._send_ephemeral_feedback") as m_fb_blk:
            handle_blocker_action_sync({"team": {"id": "T1"}, "user": {"id": "U1"}, "channel": {"id": "C1"}, "actions": [{"value": "t1"}]})
            assert "Only task assignees" in m_fb_blk.call_args.args[4]

        with patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=("w1", "u1")), \
             patch("app.services.slack.interactions.get_supabase_client", side_effect=lambda: db_blk2), \
             patch("app.services.slack.interactions._member_role", return_value="organiser"), \
             patch("app.services.slack.interactions.open_view") as m_ov:
            handle_blocker_action_sync({"team": {"id": "T1"}, "user": {"id": "U1"}, "channel": {"id": "C1"}, "trigger_id": "TRG1", "actions": [{"value": "t1"}]})
            assert m_ov.called

        # app_mention: bedrock disabled + HTTPException + unexpected Exception
        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_sl), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": wid_s}), \
             patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=(wid_s, uid_s)), \
             patch("app.services.slack.interactions.bedrock_is_configured", return_value=False), \
             patch("app.services.slack.interactions.post_ephemeral") as m_pe:
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "user": "U1", "channel": "C1", "text": "<@B1>"}})
            assert "Bedrock" in m_pe.call_args.kwargs["text"]

        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_sl), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": wid_s}), \
             patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=(wid_s, uid_s)), \
             patch("app.services.slack.interactions.bedrock_is_configured", return_value=True), \
             patch("app.services.slack.interactions.answer_workspace_chat", side_effect=HTTPException(429, "Limit")), \
             patch("app.services.slack.interactions.post_ephemeral") as m_pe2:
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "user": "U1", "channel": "C1", "text": "<@B1> hi"}})
            assert "Limit" in m_pe2.call_args.kwargs["text"]

        with patch("app.services.slack.interactions.get_supabase_client", return_value=db_sl), \
             patch("app.services.slack.interactions.get_installation_by_team", return_value={"workspace_id": wid_s}), \
             patch("app.services.slack.interactions.resolve_actionpulse_user", return_value=(wid_s, uid_s)), \
             patch("app.services.slack.interactions.bedrock_is_configured", side_effect=RuntimeError("boom")):
            process_slack_event_background({"team_id": "T1", "event": {"type": "app_mention", "user": "U1", "channel": "C1", "text": "<@B1> hi"}})

        # outbox_worker extra branches: digest skipped when disabled, all_meeting_tasks_completed skipped (private/missing/incomplete)
        ws_set_off = {**ws_set_on, "daily_digest_enabled": False, "enabled_events": {"daily_progress_digest": False, "all_meeting_tasks_completed": True}}
        with patch("app.services.slack.outbox_worker._assert_installation_binding", return_value=inst), \
             patch("app.services.slack.outbox_worker.get_workspace_slack_settings", return_value=ws_set_off):
            assert _deliver_outbox_item(db, {"id": "o8", "workspace_id": "w1", "event_type": "daily_progress_digest"}) == "skipped"

        db_amc = MagicMock()
        db_amc.table.return_value = _q([])
        with patch("app.services.slack.outbox_worker._assert_installation_binding", return_value=inst), \
             patch("app.services.slack.outbox_worker.get_workspace_slack_settings", return_value=ws_set_on):
            assert _deliver_outbox_item(db_amc, {"id": "o9", "workspace_id": "w1", "event_type": "all_meeting_tasks_completed", "entity_id": "m1"}) == "skipped"
            db_amc.table.side_effect = lambda n: _q([{"id": "m1", "visibility": "private"}]) if n == "meetings" else _q([])
            assert _deliver_outbox_item(db_amc, {"id": "o10", "workspace_id": "w1", "event_type": "all_meeting_tasks_completed", "entity_id": "m1"}) == "skipped"
            db_amc.table.side_effect = lambda n: _q([{"id": "m1", "visibility": "workspace"}]) if n == "meetings" else _q([{"id": "t1", "status": "todo"}])
            assert _deliver_outbox_item(db_amc, {"id": "o11", "workspace_id": "w1", "event_type": "all_meeting_tasks_completed", "entity_id": "m1"}) == "skipped"

