"""Tests for Slack signed webhooks, slash commands, Block Kit modals, Events API, and GitHub AI agent tools."""

import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.main import app
from app.schemas.chat import ChatCitation, ChatResponse
from app.services.slack import agent_tools, interactions
from app.services.slack.crypto import encrypt_token
from app.services.slack.events import transition_task_status
from app.services.slack.identity import start_manual_link
from tests.sqlite_supabase import SQLiteSupabase


def _patch_db(monkeypatch: pytest.MonkeyPatch, db: SQLiteSupabase) -> None:
    targets = [
        "app.core.supabase.get_supabase_client",
        "app.core.deps.get_supabase_client",
        "app.api.slack.get_supabase_client",
        "app.api.chat.get_supabase_client",
        "app.services.slack.client.get_supabase_client",
        "app.services.slack.identity.get_supabase_client",
        "app.services.slack.events.get_supabase_client",
        "app.services.slack.outbox_worker.get_supabase_client",
        "app.services.slack.interactions.get_supabase_client",
        "app.services.slack.agent_tools.get_supabase_client",
    ]
    for path in targets:
        monkeypatch.setattr(path, lambda: db)


_TEST_SIGNING_SECRET = secrets.token_hex(16)


def _slack_headers(
    raw_body: bytes, secret: str = _TEST_SIGNING_SECRET, ts: int | None = None
) -> dict[str, str]:
    req_ts = str(int(time.time()) if ts is None else ts)
    sig = "v0=" + hmac.new(
        secret.encode("utf-8"),
        f"v0:{req_ts}:".encode() + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return {"X-Slack-Request-Timestamp": req_ts, "X-Slack-Signature": sig}


def _setup_workspace(monkeypatch: pytest.MonkeyPatch, db: SQLiteSupabase):
    monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "111.222")
    monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", secrets.token_hex(12))
    monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", _TEST_SIGNING_SECRET)
    monkeypatch.setattr(settings, "SLACK_REDIRECT_URI", "https://app.example.com/api/slack/oauth/callback")
    monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(settings, "APP_URL", "https://app.example.com")

    ws_id = str(uuid.uuid4())
    org_id = str(uuid.uuid4())
    dev_id = str(uuid.uuid4())
    readonly_id = str(uuid.uuid4())

    for uid, name, email in [
        (org_id, "Organiser Alice", "alice@acme.com"),
        (dev_id, "Dev Bob", "bob@acme.com"),
        (readonly_id, "Member Eve", "eve@acme.com"),
    ]:
        db.table("profiles").insert({"id": uid, "display_name": name, "email": email}).execute()

    db.table("workspaces").insert({"id": ws_id, "name": "Acme Eng", "created_by": org_id}).execute()
    db.table("workspace_members").insert({"workspace_id": ws_id, "user_id": org_id, "role": "owner"}).execute()
    db.table("workspace_members").insert({"workspace_id": ws_id, "user_id": dev_id, "role": "organiser"}).execute()
    db.table("workspace_members").insert({"workspace_id": ws_id, "user_id": readonly_id, "role": "member"}).execute()

    db.table("slack_installations").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_ACME",
        "slack_team_name": "Acme Slack",
        "bot_user_id": "U_BOT",
        "encrypted_bot_token": encrypt_token("xoxb-acme"),
        "status": "active",
        "installed_by": org_id,
    }).execute()
    db.table("slack_channel_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_ACME",
        "channel_id": "C_ALLOWED",
        "channel_name": "eng-updates",
        "is_private": False,
        "is_member": True,
        "is_archived": False,
    }).execute()
    db.table("slack_channel_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_ACME",
        "channel_id": "C_UNJOINED",
        "channel_name": "secret-ops",
        "is_private": True,
        "is_member": False,
        "is_archived": False,
    }).execute()
    db.table("slack_notification_settings").insert({
        "workspace_id": ws_id,
        "default_channel_id": "C_ALLOWED",
        "default_channel_name": "eng-updates",
        "allow_agent_slack_posts": True,
    }).execute()

    for uid, suid in [(org_id, "U_ALICE"), (dev_id, "U_BOB")]:
        db.table("slack_member_mappings").insert({
            "id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "user_id": uid,
            "slack_team_id": "T_ACME",
            "slack_user_id": suid,
            "status": "verified",
            "match_source": "manual_code",
            "verified_at": datetime.now(UTC).isoformat(),
        }).execute()

    return ws_id, org_id, dev_id, readonly_id


def test_webhook_signature_and_slash_commands(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, eve_id = _setup_workspace(monkeypatch, db)

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Standup",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()
    t1 = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": t1,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Ship OAuth callback",
        "status": "todo",
        "deadline_utc": "2020-01-01T00:00:00+00:00",
        "source_excerpt": "Bob will ship OAuth callback.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": t1, "user_id": dev_id, "is_primary": True}).execute()

    tc = TestClient(app)

    # Invalid / expired signatures rejected
    raw = urlencode({"team_id": "T_ACME", "user_id": "U_BOB", "text": "tasks"}).encode()
    assert tc.post("/api/slack/commands", content=raw).status_code == 401
    assert tc.post(
        "/api/slack/commands",
        content=raw,
        headers=_slack_headers(raw, ts=int(time.time()) - 400),
    ).status_code == 401

    # Valid /actionpulse tasks & overdue & status -> ephemeral
    res_tasks = tc.post("/api/slack/commands", content=raw, headers=_slack_headers(raw))
    assert res_tasks.status_code == 200
    assert res_tasks.json()["response_type"] == "ephemeral"
    assert "Ship OAuth callback" in res_tasks.json()["text"]

    raw_over = urlencode({"team_id": "T_ACME", "user_id": "U_BOB", "text": "overdue"}).encode()
    res_over = tc.post("/api/slack/commands", content=raw_over, headers=_slack_headers(raw_over))
    assert "Ship OAuth callback" in res_over.json()["text"]

    raw_status = urlencode({"team_id": "T_ACME", "user_id": "U_BOB", "text": "status"}).encode()
    res_status = tc.post("/api/slack/commands", content=raw_status, headers=_slack_headers(raw_status))
    assert "Overdue: `1`" in res_status.json()["text"]

    # Eve links her account via /actionpulse link CODE
    monkeypatch.setattr("app.services.slack.identity.get_user_info", lambda _w, _u: None)
    code = start_manual_link(ws_id, eve_id)["code"]
    raw_link = urlencode({"team_id": "T_ACME", "user_id": "U_EVE", "text": f"link {code}"}).encode()
    res_link = tc.post("/api/slack/commands", content=raw_link, headers=_slack_headers(raw_link))
    assert res_link.json()["response_type"] == "ephemeral"
    assert "verified and linked" in res_link.json()["text"]


def test_interactive_buttons_and_blocker_modal(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, _ = _setup_workspace(monkeypatch, db)

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Arch Review",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()
    prereq = str(uuid.uuid4())
    task_b = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": prereq,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Setup DB schema",
        "status": "todo",
        "source_excerpt": "Alice sets up DB schema.",
        "created_by": org_id,
    }).execute()
    db.table("tasks").insert({
        "id": task_b,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Build API endpoint",
        "status": "blocked",
        "blocked_by": prereq,
        "source_excerpt": "Bob builds API endpoint.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": task_b, "user_id": dev_id, "is_primary": True}).execute()

    ephemerals: list[str] = []
    opened_views: list[dict] = []
    monkeypatch.setattr(
        interactions,
        "_send_ephemeral_feedback",
        lambda _w, _c, _u, _r, text: ephemerals.append(text),
    )
    monkeypatch.setattr(interactions, "open_view", lambda _w, tid, view: opened_views.append(view) or {"ok": True})
    monkeypatch.setattr(interactions, "process_slack_outbox", lambda **_kw: {"sent": 0})

    tc = TestClient(app)

    # Blocked task cannot be started yet
    payload_blocked = {
        "type": "block_actions",
        "team": {"id": "T_ACME"},
        "user": {"id": "U_BOB"},
        "channel": {"id": "C_ALLOWED"},
        "response_url": "https://hooks.slack.com/actions/1",
        "actions": [{"action_id": "start_task", "value": task_b}],
    }
    raw = urlencode({"payload": json.dumps(payload_blocked)}).encode()
    assert tc.post("/api/slack/interactions", content=raw, headers=_slack_headers(raw)).status_code == 200
    assert any("prerequisite is not completed" in msg for msg in ephemerals)

    # Complete prerequisite -> Bob can start task_b and report blocker via modal
    transition_task_status(ws_id, prereq, "done", actor_user_id=org_id, db=db)
    ephemerals.clear()
    assert tc.post("/api/slack/interactions", content=raw, headers=_slack_headers(raw)).status_code == 200
    assert db.table("tasks").select("status").eq("id", task_b).execute().data[0]["status"] == "in_progress"

    # Clicking report_blocker opens modal synchronously
    modal_trigger = {
        "type": "block_actions",
        "team": {"id": "T_ACME"},
        "user": {"id": "U_BOB"},
        "channel": {"id": "C_ALLOWED"},
        "trigger_id": "12345.trig",
        "response_url": "https://hooks.slack.com/actions/2",
        "actions": [{"action_id": "report_blocker", "value": task_b}],
    }
    raw_trig = urlencode({"payload": json.dumps(modal_trigger)}).encode()
    assert tc.post("/api/slack/interactions", content=raw_trig, headers=_slack_headers(raw_trig)).status_code == 200
    assert len(opened_views) == 1
    assert opened_views[0]["callback_id"] == "report_blocker_modal"

    # Submitting modal marks task blocked with reason
    modal_submit = {
        "type": "view_submission",
        "team": {"id": "T_ACME"},
        "user": {"id": "U_BOB"},
        "view": {
            "callback_id": "report_blocker_modal",
            "private_metadata": f"{task_b}|https://hooks.slack.com/actions/2",
            "state": {"values": {"blocker_reason_block": {"reason": {"value": "Waiting on VPC peering"}}}},
        },
    }
    raw_sub = urlencode({"payload": json.dumps(modal_submit)}).encode()
    assert tc.post("/api/slack/interactions", content=raw_sub, headers=_slack_headers(raw_sub)).status_code == 200
    assert db.table("tasks").select("status").eq("id", task_b).execute().data[0]["status"] == "blocked"


def test_events_api_dedup_private_mention_and_revoke(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, _, _ = _setup_workspace(monkeypatch, db)

    priv_meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": priv_meeting_id,
        "workspace_id": ws_id,
        "title": "Confidential Review",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "private",
        "status": "ready",
    }).execute()

    ephemeral_posts: list[str] = []
    public_posts: list[str] = []
    monkeypatch.setattr(interactions, "bedrock_is_configured", lambda: True)
    monkeypatch.setattr(
        interactions,
        "answer_workspace_chat",
        lambda **_kw: ChatResponse(
            answer="Confidential salary notes were approved.",
            citations=[
                ChatCitation(
                    source_type="meeting",
                    meeting_id=priv_meeting_id,
                    meeting_title="Confidential Review",
                    excerpt="Salary review approved",
                )
            ],
        ),
    )
    monkeypatch.setattr(
        interactions,
        "post_ephemeral",
        lambda _w, _c, _u, *, text, thread_ts=None: ephemeral_posts.append(text) or {"ok": True},
    )
    monkeypatch.setattr(
        interactions,
        "post_message",
        lambda _w, _c, *, text, thread_ts=None: public_posts.append(text) or {"ok": True},
    )

    tc = TestClient(app)

    # URL verification challenge
    chal = json.dumps({"type": "url_verification", "challenge": "abc-challenge"}).encode()
    r_chal = tc.post("/api/slack/events", content=chal, headers=_slack_headers(chal))
    assert r_chal.status_code == 200
    assert r_chal.json() == {"challenge": "abc-challenge"}

    # App mention in shared channel citing private meeting -> ephemeral ONLY (no public post!)
    evt = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_001",
        "event": {
            "type": "app_mention",
            "user": "U_ALICE",
            "channel": "C_ALLOWED",
            "channel_type": "channel",
            "ts": "170000.1",
            "text": "<@U_BOT> What was decided in confidential review?",
        },
    }).encode()
    r1 = tc.post("/api/slack/events", content=evt, headers=_slack_headers(evt))
    assert r1.status_code == 200
    assert r1.json().get("ok") is True
    assert len(ephemeral_posts) == 1
    assert public_posts == []

    # Duplicate event_id ignored cleanly
    r2 = tc.post("/api/slack/events", content=evt, headers=_slack_headers(evt))
    assert r2.json() == {"ok": True, "duplicate": True}

    # tokens_revoked event disconnects installation cleanly
    rev = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_002",
        "event": {"type": "tokens_revoked"},
    }).encode()
    tc.post("/api/slack/events", content=rev, headers=_slack_headers(rev))
    inst = (
        db.table("slack_installations")
        .select("status, encrypted_bot_token")
        .eq("workspace_id", ws_id)
        .execute()
        .data
    )
    assert inst[0]["status"] == "revoked"
    assert inst[0]["encrypted_bot_token"] == ""


def test_agent_slack_tools_permissions_injection_and_draft_confirm(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, _, readonly_id = _setup_workspace(monkeypatch, db)

    # Read-only member in GitHub context cannot access channel disclosure tools
    ro_tools = agent_tools.build_slack_agent_tools(ws_id, readonly_id, is_github_context=True)
    ro_names = {t.name for t in ro_tools}
    assert "slack_send_message" not in ro_names
    assert "slack_publish_report" not in ro_names

    denied = agent_tools.execute_slack_agent_tool(
        "slack_publish_report",
        {"channel": "#eng-updates", "title": "Code", "body": "Leaked code"},
        workspace_id=uuid.UUID(ws_id),
        user_id=uuid.UUID(readonly_id),
        is_github_context=True,
    )
    assert "Permission denied" in str(denied)

    # Organiser cannot post to unjoined channel C_UNJOINED (bot is_member=False)
    bad_ch = agent_tools.execute_slack_agent_tool(
        "slack_send_message",
        {"channel": "C_UNJOINED", "body": "Hello"},
        workspace_id=uuid.UUID(ws_id),
        user_id=uuid.UUID(org_id),
        is_github_context=True,
    )
    assert "not in the workspace's allowed channel list" in str(bad_ch)

    # AI task with required Slack deliverable stays pending until confirmed draft is sent
    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Release Prep",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()
    ai_task_id = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": ai_task_id,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Draft release summary to Slack",
        "status": "in_progress",
        "execution_type": "agent",
        "slack_delivery_required": True,
        "slack_delivery_status": "pending",
        "source_excerpt": "AI drafts release summary.",
        "created_by": org_id,
    }).execute()

    sent_payloads: list[dict] = []
    monkeypatch.setattr(
        agent_tools,
        "post_message",
        lambda _ws, ch, *, text, blocks=None: sent_payloads.append({"ch": ch, "text": text})
        or {"ok": True, "ts": "170002.1"},
    )

    draft_resp = agent_tools.execute_slack_agent_tool(
        "slack_publish_report",
        {"channel": "#eng-updates", "title": "Release Ready", "body": "All checks passed"},
        workspace_id=uuid.UUID(ws_id),
        user_id=uuid.UUID(org_id),
        is_github_context=True,
        repository_id=99,
        task_id=uuid.UUID(ai_task_id),
    )
    assert isinstance(draft_resp, ChatResponse)
    assert draft_resp.slack_draft is not None
    # Must NOT have sent before human confirmation
    assert sent_payloads == []

    draft_id = str(draft_resp.slack_draft.id)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=org_id, email="alice@acme.com")
    try:
        tc = TestClient(app)
        conf = tc.post(f"/api/chat/workspaces/{ws_id}/slack/drafts/{draft_id}/confirm")
        assert conf.status_code == 200
        assert "#eng-updates" in conf.json()["answer"]
        assert len(sent_payloads) == 1
        assert db.table("tasks").select("slack_delivery_status").eq("id", ai_task_id).execute().data[0][
            "slack_delivery_status"
        ] == "sent"
    finally:
        app.dependency_overrides.clear()


def test_unlinked_mention_and_private_ai_result_access(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, _, readonly_id = _setup_workspace(monkeypatch, db)

    priv_meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": priv_meeting_id,
        "workspace_id": ws_id,
        "title": "Private AI Meeting",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "private",
        "status": "ready",
    }).execute()
    ai_task = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": ai_task,
        "workspace_id": ws_id,
        "meeting_id": priv_meeting_id,
        "title": "Secret AI PR",
        "status": "in_progress",
        "execution_type": "agent",
        "github_pr_url": "https://github.com/acme/repo/pull/7",
        "agent_run_status": "pr_opened",
        "source_excerpt": "Private AI PR.",
        "created_by": org_id,
    }).execute()
    db.table("slack_member_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "user_id": readonly_id,
        "slack_team_id": "T_ACME",
        "slack_user_id": "U_EVE",
        "status": "verified",
        "match_source": "manual_code",
        "verified_at": datetime.now(UTC).isoformat(),
    }).execute()

    ephemerals: list[str] = []
    monkeypatch.setattr(
        interactions,
        "post_ephemeral",
        lambda _w, _c, _u, *, text, thread_ts=None: ephemerals.append(text) or {"ok": True},
    )
    monkeypatch.setattr(
        interactions,
        "_send_ephemeral_feedback",
        lambda _w, _c, _u, _r, text: ephemerals.append(text),
    )

    tc = TestClient(app)

    # Unlinked Slack user mentioning @ActionPulse receives link prompt privately
    evt = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_UNLINKED",
        "event": {
            "type": "app_mention",
            "user": "U_UNKNOWN",
            "channel": "C_ALLOWED",
            "ts": "170000.9",
            "text": "<@U_BOT> summarize tasks",
        },
    }).encode()
    assert tc.post("/api/slack/events", content=evt, headers=_slack_headers(evt)).status_code == 200
    assert any("Link your Slack identity" in msg for msg in ephemerals)

    # Non-participant linked member clicking view_ai_result on private meeting gets Access denied
    ephemerals.clear()
    view_payload = {
        "type": "block_actions",
        "team": {"id": "T_ACME"},
        "user": {"id": "U_EVE"},
        "channel": {"id": "C_ALLOWED"},
        "response_url": "https://hooks.slack.com/actions/3",
        "actions": [{"action_id": "view_ai_result", "value": ai_task}],
    }
    raw = urlencode({"payload": json.dumps(view_payload)}).encode()
    assert tc.post("/api/slack/interactions", content=raw, headers=_slack_headers(raw)).status_code == 200
    assert ephemerals == ["Access denied."]

    # Organiser Alice can view AI PR details
    ephemerals.clear()
    view_payload["user"] = {"id": "U_ALICE"}
    raw_alice = urlencode({"payload": json.dumps(view_payload)}).encode()
    assert tc.post("/api/slack/interactions", content=raw_alice, headers=_slack_headers(raw_alice)).status_code == 200
    assert any("https://github.com/acme/repo/pull/7" in msg for msg in ephemerals)


def test_app_mention_channel_scoping_and_im_privacy(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, _, _ = _setup_workspace(monkeypatch, db)

    ws_meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": ws_meeting_id,
        "workspace_id": ws_id,
        "title": "Public Sprint Sync",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()

    ephemerals: list[dict] = []
    public_posts: list[dict] = []
    monkeypatch.setattr(interactions, "bedrock_is_configured", lambda: True)
    monkeypatch.setattr(
        interactions,
        "post_ephemeral",
        lambda _w, ch, u, *, text, thread_ts=None: ephemerals.append({"ch": ch, "u": u, "text": text})
        or {"ok": True},
    )
    monkeypatch.setattr(
        interactions,
        "post_message",
        lambda _w, ch, *, text, thread_ts=None: public_posts.append({"ch": ch, "text": text}) or {"ok": True},
    )

    tc = TestClient(app)

    # 1. Channel mention with workspace-visible meeting citation -> ephemeral only (never shared in channel)
    monkeypatch.setattr(
        interactions,
        "answer_workspace_chat",
        lambda **_kw: ChatResponse(
            answer="Backend tasks are due Friday.",
            citations=[
                ChatCitation(
                    source_type="meeting",
                    meeting_id=ws_meeting_id,
                    meeting_title="Public Sprint Sync",
                    excerpt="Backend tasks due Friday",
                )
            ],
        ),
    )
    evt_ws = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_WS_CITED",
        "event": {
            "type": "app_mention",
            "user": "U_ALICE",
            "channel": "C_ALLOWED",
            "channel_type": "channel",
            "ts": "170001.1",
            "text": "<@U_BOT> What is due Friday?",
        },
    }).encode()
    assert tc.post("/api/slack/events", content=evt_ws, headers=_slack_headers(evt_ws)).status_code == 200
    assert len(ephemerals) == 1
    assert ephemerals[0]["u"] == "U_ALICE"
    assert "Backend tasks are due Friday." in ephemerals[0]["text"]
    assert public_posts == []

    # 2. Channel mention with NO meeting citations (workspace fallback) -> also ephemeral only
    ephemerals.clear()
    monkeypatch.setattr(
        interactions,
        "answer_workspace_chat",
        lambda **_kw: ChatResponse(answer="Was not discussed or found in meetings.", citations=[]),
    )
    monkeypatch.setattr(
        interactions,
        "answer_work_question",
        lambda *_args: ChatResponse(answer="Here is a sprint plan overview without citations.", citations=[]),
    )
    evt_no_cite = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_NO_CITE",
        "event": {
            "type": "app_mention",
            "user": "U_ALICE",
            "channel": "C_ALLOWED",
            "channel_type": "channel",
            "ts": "170001.2",
            "text": "<@U_BOT> Give me a sprint plan update",
        },
    }).encode()
    assert tc.post("/api/slack/events", content=evt_no_cite, headers=_slack_headers(evt_no_cite)).status_code == 200
    assert len(ephemerals) == 1
    assert "sprint plan overview without citations" in ephemerals[0]["text"]
    assert public_posts == []

    # 3. Direct 1:1 IM mention -> stays private inside that DM channel via post_message
    ephemerals.clear()
    evt_im = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_IM_DM",
        "event": {
            "type": "app_mention",
            "user": "U_ALICE",
            "channel": "D_ALICE_IM",
            "channel_type": "im",
            "ts": "170001.3",
            "text": "<@U_BOT> Give me a sprint plan update",
        },
    }).encode()
    assert tc.post("/api/slack/events", content=evt_im, headers=_slack_headers(evt_im)).status_code == 200
    assert ephemerals == []
    assert len(public_posts) == 1 and public_posts[0]["ch"] == "D_ALICE_IM"


def test_member_link_via_app_mention_and_suggested_confirm_dm(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, _, _, member_id = _setup_workspace(monkeypatch, db)

    monkeypatch.setattr("app.services.slack.identity.get_user_info", lambda _w, _u: None)
    monkeypatch.setattr(
        "app.services.slack.identity.send_dm",
        lambda _w, suid, *, text, blocks=None: sent_dm_payloads.append({"u": suid, "blocks": blocks})
        or {"ok": True, "ts": "1"},
    )
    sent_dm_payloads: list[dict] = []
    ephemerals: list[str] = []
    monkeypatch.setattr(
        interactions,
        "post_ephemeral",
        lambda _w, _c, _u, *, text, thread_ts=None: ephemerals.append(text) or {"ok": True},
    )
    monkeypatch.setattr(
        interactions,
        "_send_ephemeral_feedback",
        lambda _w, _c, _u, _r, text: ephemerals.append(text),
    )

    tc = TestClient(app)

    # 1. Unlinked member verifies via @ActionPulse link CODE mention in channel
    code = start_manual_link(ws_id, member_id)["code"]
    evt_link = json.dumps({
        "type": "event_callback",
        "team_id": "T_ACME",
        "event_id": "Ev_LINK_MENTION",
        "event": {
            "type": "app_mention",
            "user": "U_EVE",
            "channel": "C_ALLOWED",
            "channel_type": "channel",
            "ts": "170002.1",
            "text": f"<@U_BOT> link {code}",
        },
    }).encode()
    assert tc.post("/api/slack/events", content=evt_link, headers=_slack_headers(evt_link)).status_code == 200
    assert any("verified and linked" in msg for msg in ephemerals)
    row = (
        db.table("slack_member_mappings")
        .select("status, slack_user_id")
        .eq("workspace_id", ws_id)
        .eq("user_id", member_id)
        .execute()
        .data[0]
    )
    assert row["status"] == "verified"
    assert row["slack_user_id"] == "U_EVE"

    # 2. Reset member to admin-suggested state -> Send Confirm DM -> one-click Confirm Link button
    db.table("slack_member_mappings").update({
        "status": "suggested",
        "match_source": "admin_suggested",
        "verified_at": None,
    }).eq("workspace_id", ws_id).eq("user_id", member_id).execute()

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=member_id, email="eve@acme.com")
    try:
        dm_res = tc.post(f"/api/workspaces/{ws_id}/slack/link/send-dm")
        assert dm_res.status_code == 200
        assert dm_res.json()["sent"] is True
        btn_code = dm_res.json()["code"]
        assert len(sent_dm_payloads) == 1 and sent_dm_payloads[0]["u"] == "U_EVE"

        ephemerals.clear()
        btn_payload = {
            "type": "block_actions",
            "team": {"id": "T_ACME"},
            "user": {"id": "U_EVE"},
            "channel": {"id": "D_EVE_DM"},
            "response_url": "https://hooks.slack.com/actions/link",
            "actions": [{"action_id": "confirm_personal_link", "value": btn_code}],
        }
        raw_btn = urlencode({"payload": json.dumps(btn_payload)}).encode()
        assert tc.post("/api/slack/interactions", content=raw_btn, headers=_slack_headers(raw_btn)).status_code == 200
        assert any("verified and linked" in msg for msg in ephemerals)
        verified_row = (
            db.table("slack_member_mappings")
            .select("status")
            .eq("workspace_id", ws_id)
            .eq("user_id", member_id)
            .execute()
            .data[0]
        )
        assert verified_row["status"] == "verified"
    finally:
        app.dependency_overrides.clear()



