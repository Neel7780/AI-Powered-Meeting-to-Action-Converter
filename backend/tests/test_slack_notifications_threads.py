"""Tests for Slack Block Kit formatting, meeting threads, private guards, outbox retries, and reminders."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from app.core.config import settings
from app.services.slack import blocks, client, outbox_worker
from app.services.slack.client import SlackApiError, SlackRateLimitError
from app.services.slack.crypto import encrypt_token
from app.services.slack.events import (
    emit_ai_execution_event,
    emit_meeting_approved,
    enqueue_outbox_event,
    transition_task_status,
)
from tests.sqlite_supabase import SQLiteSupabase


def _patch_db(monkeypatch: pytest.MonkeyPatch, db: SQLiteSupabase) -> None:
    targets = [
        "app.core.supabase.get_supabase_client",
        "app.services.slack.client.get_supabase_client",
        "app.services.slack.identity.get_supabase_client",
        "app.services.slack.events.get_supabase_client",
        "app.services.slack.outbox_worker.get_supabase_client",
    ]
    for path in targets:
        monkeypatch.setattr(path, lambda: db)


def _setup_workspace(monkeypatch: pytest.MonkeyPatch, db: SQLiteSupabase):
    monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
    monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "111.222")
    monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", "sec")
    monkeypatch.setattr(settings, "SLACK_SIGNING_SECRET", "sign")
    monkeypatch.setattr(settings, "SLACK_REDIRECT_URI", "https://app.example.com/api/slack/oauth/callback")
    monkeypatch.setattr(settings, "SLACK_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setattr(settings, "APP_URL", "https://app.example.com")

    ws_id = str(uuid.uuid4())
    org_id = str(uuid.uuid4())
    dev_id = str(uuid.uuid4())
    fe_id = str(uuid.uuid4())

    for uid, name, email in [
        (org_id, "Organiser Nia", "nia@acme.com"),
        (dev_id, "Backend Raj", "raj@acme.com"),
        (fe_id, "Frontend Maya", "maya@acme.com"),
    ]:
        db.table("profiles").insert({"id": uid, "display_name": name, "email": email}).execute()

    db.table("workspaces").insert({"id": ws_id, "name": "Eng WS", "created_by": org_id}).execute()
    for uid, role in [(org_id, "owner"), (dev_id, "member"), (fe_id, "member")]:
        db.table("workspace_members").insert({"workspace_id": ws_id, "user_id": uid, "role": role}).execute()

    db.table("slack_installations").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_ENG",
        "slack_team_name": "Engineering",
        "bot_user_id": "U_BOT",
        "encrypted_bot_token": encrypt_token("xoxb-eng"),
        "status": "active",
        "installed_by": org_id,
    }).execute()
    db.table("slack_channel_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_ENG",
        "channel_id": "C_SPRINT",
        "channel_name": "sprint-updates",
        "is_private": False,
        "is_member": True,
        "is_archived": False,
    }).execute()
    db.table("slack_notification_settings").insert({
        "workspace_id": ws_id,
        "default_channel_id": "C_SPRINT",
        "default_channel_name": "sprint-updates",
        "event_channels": {},
        "enabled_events": {},
        "event_destinations": {},
        "use_meeting_threads": True,
        "allow_agent_slack_posts": True,
        "daily_digest_enabled": True,
        "daily_digest_hour_utc": 0,
    }).execute()

    for uid, suid in [(org_id, "U_NIA"), (dev_id, "U_RAJ"), (fe_id, "U_MAYA")]:
        db.table("slack_member_mappings").insert({
            "id": str(uuid.uuid4()),
            "workspace_id": ws_id,
            "user_id": uid,
            "slack_team_id": "T_ENG",
            "slack_user_id": suid,
            "status": "verified",
            "match_source": "manual_code",
            "verified_at": datetime.now(UTC).isoformat(),
        }).execute()

    return ws_id, org_id, dev_id, fe_id


def test_mrkdwn_escape_blocks_broadcast_injection():
    escaped = blocks.mrkdwn_escape("Fix <!channel> and <!here> & <script> bug")
    assert "<!channel>" not in escaped
    assert "<!here>" not in escaped
    assert "&amp;" in escaped
    assert "&lt;" in escaped


def test_meeting_thread_dependency_chain_and_all_tasks_completed(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, fe_id = _setup_workspace(monkeypatch, db)

    sent_posts: list[dict] = []
    sent_dms: list[dict] = []

    def _fake_post(_ws, channel_id, *, text, blocks=None, thread_ts=None):
        ts = f"170000.{len(sent_posts) + 1}"
        sent_posts.append({
            "channel": channel_id,
            "thread_ts": thread_ts,
            "text": text,
            "blocks": blocks,
            "ts": ts,
        })
        return {"ok": True, "ts": ts, "channel": channel_id}

    def _fake_dm(_ws, slack_user_id, *, text, blocks=None):
        ts = f"170001.{len(sent_dms) + 1}"
        sent_dms.append({"user": slack_user_id, "text": text, "blocks": blocks, "ts": ts})
        return {"ok": True, "ts": ts}

    monkeypatch.setattr(outbox_worker, "post_message", _fake_post)
    monkeypatch.setattr(outbox_worker, "send_dm", _fake_dm)

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Sprint <!channel> Kickoff",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "ai_processing": True,
        "status": "ready",
    }).execute()
    db.table("consents").insert({
        "id": str(uuid.uuid4()),
        "meeting_id": meeting_id,
        "attested_by": org_id,
        "notice_version": "v1",
        "status": "attested",
    }).execute()

    task_a = str(uuid.uuid4())
    task_b = str(uuid.uuid4())
    task_c = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": task_a,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Implement backend auth",
        "status": "todo",
        "execution_type": "human",
        "source_excerpt": "Raj will implement backend auth.",
        "created_by": org_id,
    }).execute()
    db.table("tasks").insert({
        "id": task_b,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Integrate frontend auth",
        "status": "blocked",
        "blocked_by": task_a,
        "execution_type": "human",
        "source_excerpt": "Maya will integrate frontend auth after backend auth.",
        "created_by": org_id,
    }).execute()
    db.table("tasks").insert({
        "id": task_c,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Add auth integration tests",
        "status": "blocked",
        "blocked_by": task_b,
        "execution_type": "agent",
        "source_excerpt": "AI agent will add integration tests.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": task_a, "user_id": dev_id, "is_primary": True}).execute()
    db.table("task_assignees").insert({"task_id": task_b, "user_id": fe_id, "is_primary": True}).execute()

    # 1. Approve meeting -> parent summary in C_SPRINT + DMs to Raj and Maya
    emit_meeting_approved(meeting_id, ws_id, org_id, [task_a, task_b, task_c], db=db)
    stats = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert stats["sent"] == 3  # meeting_approved + 2 human task assignments
    assert len(sent_posts) == 1
    parent_ts = sent_posts[0]["ts"]
    assert "<!channel>" not in sent_posts[0]["text"]
    assert {dm["user"] for dm in sent_dms} == {"U_RAJ", "U_MAYA"}

    # 2. Complete Task A -> thread reply + dependency_resolved DM to Maya for Task B
    sent_posts.clear()
    sent_dms.clear()
    transition_task_status(ws_id, task_a, "done", actor_user_id=dev_id, db=db)
    stats = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert stats["sent"] >= 2
    assert any(p["thread_ts"] == parent_ts and "Task Completed" in p["text"] for p in sent_posts)
    assert any(d["user"] == "U_MAYA" and "Integrate frontend auth" in d["text"] for d in sent_dms)

    # 3. Complete Task B -> dependency_resolved DM to Organiser Nia for AI Task C (ready on GitHub)
    sent_posts.clear()
    sent_dms.clear()
    transition_task_status(ws_id, task_b, "done", actor_user_id=fe_id, db=db)
    stats = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert any(d["user"] == "U_NIA" and "Add auth integration tests" in d["text"] for d in sent_dms)

    # 4. Complete AI Task C with PR opened -> PR event + all_meeting_tasks_completed thread summary
    sent_posts.clear()
    emit_ai_execution_event(
        ws_id,
        task_c,
        "ai_task_completed",
        actor_user_id=org_id,
        payload={"pr_opened": True, "pr_url": "https://github.com/org/repo/pull/42"},
        db=db,
    )
    transition_task_status(ws_id, task_c, "done", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert all(p["thread_ts"] == parent_ts for p in sent_posts)
    assert any("All tasks completed" in p["text"] for p in sent_posts)


def test_private_meeting_never_posts_to_channel_and_missing_thread_safe(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, _ = _setup_workspace(monkeypatch, db)

    posts: list[dict] = []
    dms: list[dict] = []

    def _fake_post(_ws, ch, *, text, blocks=None, thread_ts=None):
        if thread_ts == "170000.deleted":
            raise SlackApiError("thread_not_found", permanent=True)
        posts.append({"ch": ch, "thread_ts": thread_ts, "text": text})
        return {"ok": True, "ts": "170000.99"}

    monkeypatch.setattr(outbox_worker, "post_message", _fake_post)
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: dms.append({"u": suid, "text": text}) or {"ok": True, "ts": "1"},
    )

    priv_meeting = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": priv_meeting,
        "workspace_id": ws_id,
        "title": "Confidential 1:1",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "private",
        "ai_processing": False,
        "status": "ready",
    }).execute()
    priv_task = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": priv_task,
        "workspace_id": ws_id,
        "meeting_id": priv_meeting,
        "title": "Secret Comp Review",
        "status": "todo",
        "source_excerpt": "Review compensation privately.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": priv_task, "user_id": dev_id, "is_primary": True}).execute()

    emit_meeting_approved(priv_meeting, ws_id, org_id, [priv_task], db=db)
    transition_task_status(ws_id, priv_task, "done", actor_user_id=dev_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)

    # Zero channel posts for private meeting; personal assignment + completion DMs still deliver to participants
    assert posts == []
    assert {d["u"] for d in dms} == {"U_RAJ", "U_NIA"}
    assert any("New Task Assigned to You" in d["text"] and d["u"] == "U_RAJ" for d in dms)
    assert any("Task Completed" in d["text"] and d["u"] == "U_NIA" for d in dms)

    # Public meeting whose parent thread was deleted in Slack -> gracefully skipped without unconfigured fallback
    pub_meeting = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": pub_meeting,
        "workspace_id": ws_id,
        "title": "Public Thread Test",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()
    db.table("slack_meeting_threads").insert({
        "meeting_id": pub_meeting,
        "workspace_id": ws_id,
        "slack_team_id": "T_ENG",
        "channel_id": "C_SPRINT",
        "thread_ts": "170000.deleted",
    }).execute()
    pub_task = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": pub_task,
        "workspace_id": ws_id,
        "meeting_id": pub_meeting,
        "title": "Deploy v2",
        "status": "todo",
        "source_excerpt": "Deploy v2 today.",
        "created_by": org_id,
    }).execute()
    transition_task_status(ws_id, pub_task, "in_progress", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)

    assert posts == []
    hist = db.table("slack_delivery_history").select("*").eq("status", "skipped").execute().data
    assert any(h.get("error_code") == "thread_not_found" for h in hist)


def test_outbox_rate_limit_retry_idempotency_reminders_and_digest(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, _ = _setup_workspace(monkeypatch, db)

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Ops Sync",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()

    soon = (datetime.now(UTC) + timedelta(hours=6)).isoformat()
    overdue = (datetime.now(UTC) - timedelta(hours=6)).isoformat()
    t_soon = str(uuid.uuid4())
    t_over = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": t_soon,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Rotate Staging Keys",
        "status": "todo",
        "deadline_utc": soon,
        "source_excerpt": "Rotate staging keys soon.",
        "created_by": org_id,
    }).execute()
    db.table("tasks").insert({
        "id": t_over,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Patch Nginx",
        "status": "in_progress",
        "deadline_utc": overdue,
        "source_excerpt": "Patch nginx urgently.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": t_soon, "user_id": dev_id, "is_primary": True}).execute()
    db.table("task_assignees").insert({"task_id": t_over, "user_id": dev_id, "is_primary": True}).execute()

    # Duplicate idempotency key only enqueues once
    assert enqueue_outbox_event(ws_id, "slack_test", entity_type="workspace", idempotency_key="dup-key-1", db=db)
    assert not enqueue_outbox_event(ws_id, "slack_test", entity_type="workspace", idempotency_key="dup-key-1", db=db)

    attempts = {"count": 0}
    posts: list[dict] = []
    dms: list[dict] = []

    def _flaky_post(_ws, ch, *, text, blocks=None, thread_ts=None):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise SlackRateLimitError(retry_after=15)
        posts.append({"ch": ch, "text": text})
        return {"ok": True, "ts": "170000.55"}

    monkeypatch.setattr(outbox_worker, "post_message", _flaky_post)
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: dms.append({"u": suid, "text": text}) or {"ok": True, "ts": "2"},
    )

    first = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert first["failed"] == 1
    row = db.table("notification_outbox").select("*").eq("idempotency_key", "dup-key-1").execute().data[0]
    assert row["status"] == "failed"
    assert row["attempts"] == 1

    # Simulate Retry-After elapsing and re-run worker
    past = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
    db.table("notification_outbox").update({"next_attempt_at": past}).eq("id", row["id"]).execute()
    second = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert second["sent"] == 1

    # Reminders + daily digest
    rem = outbox_worker.process_slack_reminders()
    assert rem == {"deadline_approaching": 1, "task_overdue": 1}
    assert len(dms) == 2

    digests = outbox_worker.process_slack_daily_digests()
    assert digests == 1
    assert any("Daily ActionPulse Digest" in p["text"] for p in posts)


def test_event_override_disabled_and_reopened_prereq_skips(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, fe_id = _setup_workspace(monkeypatch, db)

    db.table("slack_channel_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_ENG",
        "channel_id": "C_OVERRIDE",
        "channel_name": "ai-releases",
        "is_private": False,
        "is_member": True,
        "is_archived": False,
    }).execute()
    db.table("slack_notification_settings").update({
        "use_meeting_threads": False,
        "event_channels": {"ai_task_completed": "C_OVERRIDE"},
        "event_destinations": {"ai_task_completed": "channel"},
        "enabled_events": {"task_started": False},
    }).eq("workspace_id", ws_id).execute()

    posts: list[dict] = []
    dms: list[dict] = []
    monkeypatch.setattr(
        outbox_worker,
        "post_message",
        lambda _ws, ch, *, text, blocks=None, thread_ts=None: posts.append({"ch": ch, "text": text})
        or {"ok": True, "ts": "170003.1"},
    )
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: dms.append({"u": suid, "text": text}) or {"ok": True, "ts": "170003.2"},
    )

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Override Sync",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()

    t_prereq = str(uuid.uuid4())
    t_dep = str(uuid.uuid4())
    t_ai = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": t_prereq,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Prereq Task",
        "status": "todo",
        "source_excerpt": "Complete prereq.",
        "created_by": org_id,
    }).execute()
    db.table("tasks").insert({
        "id": t_dep,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Dependent Task",
        "status": "todo",
        "blocked_by": t_prereq,
        "source_excerpt": "Complete dep.",
        "created_by": org_id,
    }).execute()
    db.table("tasks").insert({
        "id": t_ai,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "AI Override Task",
        "status": "todo",
        "execution_type": "agent",
        "source_excerpt": "AI runs task.",
        "created_by": org_id,
    }).execute()

    # Disabled task_started is skipped cleanly; override channel C_OVERRIDE receives ai_task_completed
    transition_task_status(ws_id, t_prereq, "in_progress", actor_user_id=dev_id, db=db)
    emit_ai_execution_event(ws_id, t_ai, "ai_task_completed", actor_user_id=org_id, payload={"pr_opened": True}, db=db)

    # Queue dependency_resolved for t_dep while prereq is still todo (stale) -> worker skips safely
    enqueue_outbox_event(
        ws_id,
        "dependency_resolved",
        entity_type="task",
        entity_id=t_dep,
        target_user_id=fe_id,
        payload={"task_id": t_dep, "prerequisite_title": "Prereq Task"},
        idempotency_key=f"stale-dep:{t_dep}",
        db=db,
    )

    stats = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert stats["sent"] == 1
    assert stats["skipped"] == 2
    assert len(posts) == 1 and posts[0]["ch"] == "C_OVERRIDE"
    assert dms == []


def test_outbox_delivery_refuses_stale_team_switch_and_claimed_jobs(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, _, _ = _setup_workspace(monkeypatch, db)

    posts: list[dict] = []
    dms: list[dict] = []
    monkeypatch.setattr(
        outbox_worker,
        "post_message",
        lambda _ws, ch, *, text, blocks=None, thread_ts=None: posts.append({"ch": ch, "text": text})
        or {"ok": True, "ts": "170004.1"},
    )
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: dms.append({"u": suid, "text": text}) or {"ok": True, "ts": "170004.2"},
    )

    # 1. Queue delivery for Team A (T_ENG, gen 1), including a retry-failed item
    assert enqueue_outbox_event(
        ws_id,
        "slack_test",
        entity_type="workspace",
        target_channel_id="C_SPRINT",
        idempotency_key="team-a-queued-1",
        db=db,
    )
    row_a = db.table("notification_outbox").select("*").eq("idempotency_key", "team-a-queued-1").execute().data[0]
    assert row_a["slack_team_id"] == "T_ENG"
    assert row_a["installation_generation"] == 1
    db.table("notification_outbox").update({
        "status": "failed",
        "attempts": 1,
        "next_attempt_at": (datetime.now(UTC) - timedelta(seconds=10)).isoformat(),
    }).eq("id", row_a["id"]).execute()

    # Switch workspace Slack connection to Team B (T_NEW_TEAM) and configure Team B's channel
    db.rpc("slack_complete_installation", {
        "p_workspace_id": ws_id,
        "p_actor_id": org_id,
        "p_slack_team_id": "T_NEW_TEAM",
        "p_slack_team_name": "New Team Slack",
        "p_slack_enterprise_id": None,
        "p_bot_user_id": "U_BOT_B",
        "p_app_id": "A_B",
        "p_scopes": "chat:write",
        "p_encrypted_bot_token": encrypt_token("xoxb-team-b"),
        "p_encrypted_refresh_token": None,
        "p_token_expires_at": None,
        "p_authed_slack_user_id": "U_NIA",
    }).execute()
    db.table("slack_channel_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_NEW_TEAM",
        "channel_id": "C_NEW_TEAM",
        "channel_name": "new-general",
        "is_private": False,
        "is_member": True,
        "is_archived": False,
    }).execute()
    db.table("slack_notification_settings").update({
        "default_channel_id": "C_NEW_TEAM",
        "default_channel_name": "new-general",
    }).eq("workspace_id", ws_id).execute()

    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert posts == [] and dms == []

    # 2. Queue and CLAIM a delivery for Team B (gen 2), then switch to Team C BEFORE send executes
    assert enqueue_outbox_event(
        ws_id,
        "slack_test",
        entity_type="workspace",
        idempotency_key="team-b-claimed-1",
        db=db,
    )
    claimed = db.rpc("slack_claim_outbox_batch", {
        "p_worker_id": "worker-race",
        "p_limit": 10,
        "p_workspace_id": ws_id,
    }).execute().data
    assert len(claimed) == 1
    assert claimed[0]["slack_team_id"] == "T_NEW_TEAM"
    assert claimed[0]["installation_generation"] == 2

    # Switch installation to Team C while claimed[0] is in-flight & configure Team C's default channel
    db.rpc("slack_complete_installation", {
        "p_workspace_id": ws_id,
        "p_actor_id": org_id,
        "p_slack_team_id": "T_THIRD_TEAM",
        "p_slack_team_name": "Third Team",
        "p_slack_enterprise_id": None,
        "p_bot_user_id": "U_BOT_C",
        "p_app_id": "A_C",
        "p_scopes": "chat:write",
        "p_encrypted_bot_token": encrypt_token("xoxb-team-c"),
        "p_encrypted_refresh_token": None,
        "p_token_expires_at": None,
        "p_authed_slack_user_id": "U_NIA",
    }).execute()
    db.table("slack_channel_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "slack_team_id": "T_THIRD_TEAM",
        "channel_id": "C_THIRD_TEAM",
        "channel_name": "third-general",
        "is_private": False,
        "is_member": True,
        "is_archived": False,
    }).execute()
    db.table("slack_notification_settings").update({
        "default_channel_id": "C_THIRD_TEAM",
        "default_channel_name": "third-general",
    }).eq("workspace_id", ws_id).execute()

    # Refuses already-claimed Team B job directly at send time and via stale-lock worker reclaim
    outcome = outbox_worker._deliver_outbox_item(db, claimed[0])
    assert outcome == "skipped"
    assert claimed[0].get("_skip_reason") == "stale_slack_installation"
    assert posts == [] and dms == []

    # Even if reclaimed as stale lock by process_slack_outbox, refuses delivery to Team C
    stale_time = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    db.table("notification_outbox").update({"locked_at": stale_time}).eq("id", claimed[0]["id"]).execute()
    worker_stats = outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert worker_stats["sent"] == 0
    assert worker_stats["skipped"] == 1
    assert posts == [] and dms == []

    refused_row = db.table("notification_outbox").select("*").eq("id", claimed[0]["id"]).execute().data[0]
    assert refused_row["status"] == "skipped"
    assert refused_row["last_error"] == "stale_slack_installation"
    hist = db.table("slack_delivery_history").select("*").eq("outbox_id", claimed[0]["id"]).execute().data
    assert any(h["error_code"] == "stale_slack_installation" for h in hist)

    # 3. Queue for Team C (gen 3), reconnect SAME team T_THIRD_TEAM (gen 4), claimed gen-3 job also refused
    assert enqueue_outbox_event(
        ws_id,
        "slack_test",
        entity_type="workspace",
        idempotency_key="team-c-gen3-1",
        db=db,
    )
    gen3_claimed = db.rpc("slack_claim_outbox_batch", {
        "p_worker_id": "worker-gen",
        "p_limit": 10,
        "p_workspace_id": ws_id,
    }).execute().data[0]
    assert gen3_claimed["installation_generation"] == 3

    db.rpc("slack_complete_installation", {
        "p_workspace_id": ws_id,
        "p_actor_id": org_id,
        "p_slack_team_id": "T_THIRD_TEAM",
        "p_slack_team_name": "Third Team Reconnected",
        "p_slack_enterprise_id": None,
        "p_bot_user_id": "U_BOT_C",
        "p_app_id": "A_C",
        "p_scopes": "chat:write",
        "p_encrypted_bot_token": encrypt_token("xoxb-team-c-2"),
        "p_encrypted_refresh_token": None,
        "p_token_expires_at": None,
        "p_authed_slack_user_id": "U_NIA",
    }).execute()
    assert outbox_worker._deliver_outbox_item(db, gen3_claimed) == "skipped"
    assert posts == [] and dms == []




def test_outbox_rejects_replaced_installation_at_token_lookup(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, _, _, _ = _setup_workspace(monkeypatch, db)
    assert enqueue_outbox_event(
        ws_id,
        "slack_test",
        entity_type="workspace",
        target_channel_id="C_SPRINT",
        idempotency_key="switch-before-token-lookup",
        db=db,
    )

    original = client.get_installation(ws_id)
    replacement = {
        **original,
        "slack_team_id": "T_NEW",
        "generation": original["generation"] + 1,
        "encrypted_bot_token": encrypt_token("xoxb-replacement"),
    }
    monkeypatch.setattr(client, "get_installation", lambda _ws: replacement)

    def unexpected_request(*args, **kwargs):
        pytest.fail("A delivery for a replaced installation must make no Slack request.")

    monkeypatch.setattr(client.httpx, "Client", unexpected_request)

    stats = outbox_worker.process_slack_outbox(ws_id)
    assert stats["skipped"] == 1
    row = db.table("notification_outbox").select("*").eq("workspace_id", ws_id).execute().data[0]
    assert row["last_error"] == "stale_slack_installation"


def test_kanban_personal_dms_for_blocked_completed_and_owner_approved(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, fe_id = _setup_workspace(monkeypatch, db)
    # Remove default channel & use private meeting so personal DMs prove they do not depend on a channel.
    db.table("slack_notification_settings").update({
        "default_channel_id": None,
        "use_meeting_threads": False,
    }).eq("workspace_id", ws_id).execute()

    posts: list[dict] = []
    dms: list[dict] = []
    monkeypatch.setattr(
        outbox_worker,
        "post_message",
        lambda _ws, ch, *, text, blocks=None, thread_ts=None: (
            posts.append({"ch": ch, "text": text}) or {"ok": True, "ts": "1"}
        ),
    )
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: (
            dms.append({"u": suid, "text": text, "blocks": blocks}) or {"ok": True, "ts": "2"}
        ),
    )

    priv_meeting = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": priv_meeting,
        "workspace_id": ws_id,
        "title": "Private Kanban Sync",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "private",
        "status": "ready",
    }).execute()

    task_a, task_b = str(uuid.uuid4()), str(uuid.uuid4())
    for tid, title in [(task_a, "Fix deployment"), (task_b, "Verify release")]:
        db.table("tasks").insert({
            "id": tid,
            "workspace_id": ws_id,
            "meeting_id": priv_meeting,
            "title": title,
            "status": "todo",
            "execution_type": "human",
            "source_excerpt": title,
            "created_by": org_id,
        }).execute()
    db.table("task_assignees").insert({"task_id": task_a, "user_id": dev_id, "is_primary": True}).execute()
    db.table("task_assignees").insert({"task_id": task_b, "user_id": fe_id, "is_primary": True}).execute()

    # 1. Assignee blocks task_a with blocker_reason -> organiser Nia gets personal DM
    transition_task_status(
        ws_id, task_a, "blocked", actor_user_id=dev_id, blocker_reason="Waiting on staging DB", db=db,
    )
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert any(d["u"] == "U_NIA" and "Task Blocked" in d["text"] and "Fix deployment" in d["text"] for d in dms)
    assert posts == []

    # 2. Owner blocks task_b -> assignee Maya gets personal DM
    dms.clear()
    transition_task_status(ws_id, task_b, "blocked", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert any(d["u"] == "U_MAYA" and "Task Blocked" in d["text"] and "Verify release" in d["text"] for d in dms)

    # 3. Assignee Raj marks task_a done -> organiser Nia gets personal DM
    dms.clear()
    transition_task_status(ws_id, task_a, "done", actor_user_id=dev_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert any(d["u"] == "U_NIA" and "Task Completed" in d["text"] and "Fix deployment" in d["text"] for d in dms)

    # 4. Owner Nia marks/approves task_b done -> assignee Maya gets personal approval DM
    dms.clear()
    transition_task_status(ws_id, task_b, "done", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert any(
        d["u"] == "U_MAYA" and "Task Approved &amp; Marked Done" in d["text"] and "Verify release" in d["text"]
        for d in dms
    )

    # 5. Work submission event -> organiser Nia gets personal review DM
    dms.clear()
    assert enqueue_outbox_event(
        ws_id,
        "task_submitted",
        entity_type="task",
        entity_id=task_a,
        actor_user_id=dev_id,
        payload={"task_id": task_a},
        idempotency_key=f"task_submitted:{task_a}",
        db=db,
    )
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert any(d["u"] == "U_NIA" and "Work Submitted for Review" in d["text"] for d in dms)


def test_kanban_slack_notify_endpoint(monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient

    from app.core.deps import CurrentUser, get_current_user
    from app.main import app

    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    monkeypatch.setattr("app.core.deps.get_supabase_client", lambda: db)
    monkeypatch.setattr("app.api.tasks.get_supabase_client", lambda: db)
    ws_id, org_id, dev_id, fe_id = _setup_workspace(monkeypatch, db)

    dms: list[dict] = []
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: (
            dms.append({"u": suid, "text": text, "blocks": blocks}) or {"ok": True, "ts": "99"}
        ),
    )

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Board Sync",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()
    task_id = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": task_id,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Update API docs",
        "status": "blocked",
        "execution_type": "human",
        "source_excerpt": "Raj updates API docs.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": task_id, "user_id": dev_id, "is_primary": True}).execute()

    active_user = {"user": CurrentUser(id=uuid.UUID(dev_id), email="raj@acme.com")}
    app.dependency_overrides[get_current_user] = lambda: active_user["user"]
    try:
        tc = TestClient(app)

        # Assignee pings owner with optional note
        res = tc.post(
            f"/api/workspaces/{ws_id}/tasks/{task_id}/slack-notify",
            json={"target": "owner", "message": "Need staging API key"},
        )
        assert res.status_code == 200
        assert res.json()["sent"] is True
        assert any(d["u"] == "U_NIA" and "Task Blocked" in d["text"] for d in dms)

        # Owner pings assignee
        dms.clear()
        active_user["user"] = CurrentUser(id=uuid.UUID(org_id), email="nia@acme.com")
        res_owner = tc.post(
            f"/api/workspaces/{ws_id}/tasks/{task_id}/slack-notify",
            json={"target": "assignee"},
        )
        assert res_owner.status_code == 200
        assert any(d["u"] == "U_RAJ" for d in dms)

        # Unrelated workspace member is denied
        active_user["user"] = CurrentUser(id=uuid.UUID(fe_id), email="maya@acme.com")
        res_denied = tc.post(
            f"/api/workspaces/{ws_id}/tasks/{task_id}/slack-notify",
            json={"target": "auto"},
        )
        assert res_denied.status_code == 403

        # Target without Slack mapping returns 409
        db.table("slack_member_mappings").delete().eq("user_id", dev_id).execute()
        active_user["user"] = CurrentUser(id=uuid.UUID(org_id), email="nia@acme.com")
        res_unlinked = tc.post(
            f"/api/workspaces/{ws_id}/tasks/{task_id}/slack-notify",
            json={"target": "assignee"},
        )
        assert res_unlinked.status_code == 409
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_private_meeting_dm_filters_unauthorized_creator_and_prereq_assignee(monkeypatch: pytest.MonkeyPatch):
    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, fe_id = _setup_workspace(monkeypatch, db)

    # Linked workspace member who is NOT a participant/assignee/organiser of the private meeting
    unauth_creator_id = str(uuid.uuid4())
    db.table("profiles").insert({
        "id": unauth_creator_id, "display_name": "Outside Creator", "email": "creator@acme.com",
    }).execute()
    db.table("workspace_members").insert({
        "workspace_id": ws_id, "user_id": unauth_creator_id, "role": "member",
    }).execute()
    db.table("slack_member_mappings").insert({
        "id": str(uuid.uuid4()),
        "workspace_id": ws_id,
        "user_id": unauth_creator_id,
        "slack_team_id": "T_ENG",
        "slack_user_id": "U_CREATOR",
        "status": "verified",
        "match_source": "manual_code",
        "verified_at": datetime.now(UTC).isoformat(),
    }).execute()

    dms: list[dict] = []
    monkeypatch.setattr(
        outbox_worker,
        "send_dm",
        lambda _ws, suid, *, text, blocks=None: (
            dms.append({"u": suid, "text": text, "blocks": blocks}) or {"ok": True, "ts": "77"}
        ),
    )

    other_meeting = str(uuid.uuid4())
    priv_meeting = str(uuid.uuid4())
    for mid, title, vis in [
        (other_meeting, "Other Meeting", "workspace"),
        (priv_meeting, "Private Executive Sync", "private"),
    ]:
        db.table("meetings").insert({
            "id": mid,
            "workspace_id": ws_id,
            "title": title,
            "starts_at": datetime.now(UTC).isoformat(),
            "organiser_id": org_id,
            "visibility": vis,
            "status": "ready",
        }).execute()

    # Prerequisite in another meeting assigned to Maya (no access to priv_meeting)
    prereq_task = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": prereq_task,
        "workspace_id": ws_id,
        "meeting_id": other_meeting,
        "title": "Done prereq in other meeting",
        "status": "done",
        "source_excerpt": "Maya finished prereq.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": prereq_task, "user_id": fe_id, "is_primary": True}).execute()

    # Private meeting task created by unauth_creator_id, linked to prereq_task, assigned to dev_id (Raj)
    priv_task = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": priv_task,
        "workspace_id": ws_id,
        "meeting_id": priv_meeting,
        "title": "Confidential Review",
        "status": "todo",
        "blocked_by": prereq_task,
        "source_excerpt": "Raj executes confidential review.",
        "created_by": unauth_creator_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": priv_task, "user_id": dev_id, "is_primary": True}).execute()

    # 1. Owner blocks -> authorized assignee Raj gets DM; creator & Maya get nothing
    transition_task_status(ws_id, priv_task, "blocked", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert [d["u"] for d in dms] == ["U_RAJ"]

    # 2. Manual notify by assignee targeting owner/prereq -> only organiser Nia gets DM
    dms.clear()
    outbox_worker.send_kanban_task_slack_dm(ws_id, priv_task, dev_id, target="owner", db=db)
    assert [d["u"] for d in dms] == ["U_NIA"]

    # 3. Submission + assignee completion -> only organiser Nia gets DM (creator filtered out)
    dms.clear()
    assert enqueue_outbox_event(
        ws_id,
        "task_submitted",
        entity_type="task",
        entity_id=priv_task,
        actor_user_id=dev_id,
        payload={"task_id": priv_task},
        idempotency_key=f"sub-priv:{priv_task}",
        db=db,
    )
    transition_task_status(ws_id, priv_task, "done", actor_user_id=dev_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert {d["u"] for d in dms} == {"U_NIA"}

    # 4. Owner approves/completes an assignee task -> only authorized assignee Raj gets DM
    dms.clear()
    priv_task_approved = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": priv_task_approved,
        "workspace_id": ws_id,
        "meeting_id": priv_meeting,
        "title": "Approve Audit Report",
        "status": "todo",
        "source_excerpt": "Raj prepares audit report.",
        "created_by": unauth_creator_id,
    }).execute()
    db.table("task_assignees").insert({
        "task_id": priv_task_approved, "user_id": dev_id, "is_primary": True,
    }).execute()
    transition_task_status(ws_id, priv_task_approved, "done", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert {d["u"] for d in dms} == {"U_RAJ"}

    # 5. Remove dev_id from workspace -> even an assigned task sends no DM after removal
    dms.clear()
    priv_task_2 = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": priv_task_2,
        "workspace_id": ws_id,
        "meeting_id": priv_meeting,
        "title": "Follow-up audit",
        "status": "todo",
        "source_excerpt": "Raj follows up.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": priv_task_2, "user_id": dev_id, "is_primary": True}).execute()
    db.table("workspace_members").delete().eq("workspace_id", ws_id).eq("user_id", dev_id).execute()
    transition_task_status(ws_id, priv_task_2, "blocked", actor_user_id=org_id, db=db)
    outbox_worker.process_slack_outbox(workspace_id=ws_id)
    assert dms == []


def test_manual_kanban_slack_notify_rejects_replaced_installation(monkeypatch: pytest.MonkeyPatch):
    from fastapi import HTTPException

    db = SQLiteSupabase()
    _patch_db(monkeypatch, db)
    ws_id, org_id, dev_id, _ = _setup_workspace(monkeypatch, db)

    meeting_id = str(uuid.uuid4())
    db.table("meetings").insert({
        "id": meeting_id,
        "workspace_id": ws_id,
        "title": "Board Sync",
        "starts_at": datetime.now(UTC).isoformat(),
        "organiser_id": org_id,
        "visibility": "workspace",
        "status": "ready",
    }).execute()
    task_id = str(uuid.uuid4())
    db.table("tasks").insert({
        "id": task_id,
        "workspace_id": ws_id,
        "meeting_id": meeting_id,
        "title": "Rotate Webhook Secret",
        "status": "blocked",
        "source_excerpt": "Raj rotates webhook secret.",
        "created_by": org_id,
    }).execute()
    db.table("task_assignees").insert({"task_id": task_id, "user_id": dev_id, "is_primary": True}).execute()

    original = client.get_installation(ws_id)
    replacement = {
        **original,
        "slack_team_id": "T_REPLACEMENT",
        "generation": (original.get("generation") or 1) + 1,
        "encrypted_bot_token": encrypt_token("xoxb-replacement"),
    }

    def unexpected_request(*_args, **_kwargs):
        pytest.fail("Manual send must not make a Slack HTTP call using a replacement installation's credentials.")

    monkeypatch.setattr(client.httpx, "Client", unexpected_request)
    # Simulate installation replacement right before client token lookup (send_dm path)
    monkeypatch.setattr(client, "get_installation", lambda _ws: replacement)

    with pytest.raises(HTTPException) as exc_info:
        outbox_worker.send_kanban_task_slack_dm(ws_id, task_id, org_id, target="assignee", db=db)
    assert exc_info.value.status_code == 409
    assert "Slack connection changed" in exc_info.value.detail

    hist = db.table("slack_delivery_history").select("*").eq("workspace_id", ws_id).execute().data
    assert any(h["error_code"] == "stale_slack_installation" and h["status"] == "skipped" for h in hist)

    # Also verify replacement caught at _assert_installation_binding before send_dm runs
    calls = {"n": 0}

    def _swap_on_second_lookup(_ws):
        calls["n"] += 1
        return original if calls["n"] == 1 else replacement

    monkeypatch.setattr(outbox_worker, "get_installation", _swap_on_second_lookup)
    with pytest.raises(HTTPException) as exc_info2:
        outbox_worker.send_kanban_task_slack_dm(ws_id, task_id, org_id, target="assignee", db=db)
    assert exc_info2.value.status_code == 409
