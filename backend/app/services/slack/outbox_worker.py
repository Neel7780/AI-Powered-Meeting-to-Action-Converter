"""Durable Slack notification outbox worker, reminders, daily digests, and thread tracking."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.services.slack import blocks
from app.services.slack.client import (
    SlackApiError,
    SlackNotConnectedError,
    SlackRateLimitError,
    SlackTokenRevokedError,
    StaleSlackInstallationError,
    delivery_installation,
    get_installation,
    post_message,
    send_dm,
)
from app.services.slack.events import enqueue_outbox_event
from app.services.slack.identity import (
    auto_match_workspace_members,
    get_verified_slack_user_ids,
)

logger = logging.getLogger(__name__)

def _assert_installation_binding(
    workspace_id: str,
    *,
    expected_team_id: str | None,
    expected_generation: int | None,
) -> dict[str, Any]:
    """Verify the workspace's active Slack installation still matches the job's bound team/generation."""
    installation = get_installation(workspace_id)
    if not installation or installation.get("status") != "active":
        raise StaleSlackInstallationError("Slack installation is no longer active.")
    live_team = str(installation.get("slack_team_id") or "")
    if expected_team_id and live_team != str(expected_team_id):
        raise StaleSlackInstallationError("Slack team changed after notification was queued.")
    if expected_generation is not None and installation.get("generation") is not None:
        if int(installation["generation"]) != int(expected_generation):
            raise StaleSlackInstallationError("Slack installation was replaced after notification was queued.")
    return installation

DEFAULT_ENABLED_EVENTS: dict[str, bool] = {
    "meeting_approved": True,
    "task_assigned": True,
    "task_started": True,
    "task_submitted": True,
    "human_task_completed": True,
    "ai_task_completed": True,
    "task_blocked": True,
    "task_reopened": True,
    "deadline_approaching": True,
    "task_overdue": True,
    "dependency_resolved": True,
    "ai_execution_failed": True,
    "all_meeting_tasks_completed": True,
    "daily_progress_digest": False,
}

DEFAULT_EVENT_DESTINATIONS: dict[str, str] = {
    "meeting_approved": "channel",
    "task_assigned": "dm",
    "task_started": "thread",
    "task_submitted": "dm",
    "human_task_completed": "both",
    "ai_task_completed": "both",
    "task_blocked": "both",
    "task_reopened": "thread",
    "deadline_approaching": "dm",
    "task_overdue": "dm",
    "dependency_resolved": "dm",
    "ai_execution_failed": "both",
    "all_meeting_tasks_completed": "thread",
    "daily_progress_digest": "channel",
}


def get_workspace_slack_settings(workspace_id: str, db: Any | None = None) -> dict[str, Any]:
    client = db or get_supabase_client()
    rows = (
        client.table("slack_notification_settings")
        .select("*")
        .eq("workspace_id", workspace_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    row = rows[0] if rows else {}
    raw_hour = row.get("daily_digest_hour_utc")
    return {
        "workspace_id": workspace_id,
        "default_channel_id": row.get("default_channel_id"),
        "default_channel_name": row.get("default_channel_name"),
        "event_channels": row.get("event_channels") or {},
        "enabled_events": {**DEFAULT_ENABLED_EVENTS, **(row.get("enabled_events") or {})},
        "event_destinations": {**DEFAULT_EVENT_DESTINATIONS, **(row.get("event_destinations") or {})},
        "use_meeting_threads": bool(row.get("use_meeting_threads", True)),
        "allow_agent_slack_posts": bool(row.get("allow_agent_slack_posts", True)),
        "daily_digest_enabled": bool(row.get("daily_digest_enabled", False)),
        "daily_digest_hour_utc": int(raw_hour) if raw_hour is not None else 9,
    }


def _record_delivery(
    client: Any,
    *,
    outbox_id: str | None,
    workspace_id: str,
    slack_team_id: str | None,
    event_type: str,
    destination_type: str,
    destination_id: str,
    status: str,
    message_ts: str | None = None,
    thread_ts: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    http_status: int | None = None,
    retry_after_seconds: int | None = None,
    idempotency_key: str | None = None,
) -> None:
    try:
        client.table("slack_delivery_history").insert({
            "outbox_id": outbox_id,
            "workspace_id": workspace_id,
            "slack_team_id": slack_team_id,
            "event_type": event_type,
            "destination_type": destination_type,
            "destination_id": destination_id,
            "message_ts": message_ts,
            "thread_ts": thread_ts,
            "status": status,
            "error_code": error_code[:120] if error_code else None,
            "error_message": error_message[:500] if error_message else None,
            "http_status": http_status,
            "retry_after_seconds": retry_after_seconds,
            "idempotency_key": idempotency_key,
        }).execute()
    except Exception as exc:
        logger.debug("Could not write slack_delivery_history: %s", exc)


def _resolve_channel_id(
    client: Any,
    workspace_id: str,
    event_type: str,
    ws_settings: dict[str, Any],
    explicit_channel: str | None = None,
) -> str | None:
    channel_id = (
        explicit_channel
        or (ws_settings.get("event_channels") or {}).get(event_type)
        or ws_settings.get("default_channel_id")
    )
    if not channel_id:
        return None
    # Verify channel mapping if cached (never post to archived channels)
    rows = (
        client.table("slack_channel_mappings")
        .select("channel_id, is_archived")
        .eq("workspace_id", workspace_id)
        .eq("channel_id", channel_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    if rows and rows[0].get("is_archived"):
        return None
    return str(channel_id)


def _get_meeting_thread(client: Any, meeting_id: str | None) -> dict[str, Any] | None:
    if not meeting_id:
        return None
    rows = (
        client.table("slack_meeting_threads")
        .select("*")
        .eq("meeting_id", str(meeting_id))
        .limit(1)
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def _profile_name_map(client: Any, user_ids: list[str]) -> dict[str, dict[str, Any]]:
    clean = list({uid for uid in user_ids if uid})
    if not clean:
        return {}
    rows = client.table("profiles").select("id, display_name, email, timezone").in_("id", clean).execute().data or []
    return {str(r["id"]): r for r in rows}


def _display_name(profile: dict[str, Any] | None, fallback: str = "Member") -> str:
    if not profile:
        return fallback
    return (
        (profile.get("display_name") or "").strip()
        or ((profile.get("email") or "").split("@")[0] if profile.get("email") else "")
        or fallback
    )


def _load_task_context(client: Any, task_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[str]]:
    t_rows = client.table("tasks").select("*").eq("id", task_id).limit(1).execute().data or []
    if not t_rows:
        return None, None, []
    task = t_rows[0]
    meeting = None
    if task.get("meeting_id"):
        m_rows = client.table("meetings").select("*").eq("id", str(task["meeting_id"])).limit(1).execute().data or []
        meeting = m_rows[0] if m_rows else None
    assignees = (
        client.table("task_assignees")
        .select("user_id, is_primary")
        .eq("task_id", task_id)
        .execute()
        .data
        or []
    )
    assignee_ids = [str(a["user_id"]) for a in assignees if a.get("user_id")]
    return task, meeting, assignee_ids


def _post_to_channel_or_thread(
    client: Any,
    *,
    outbox_id: str | None,
    workspace_id: str,
    team_id: str,
    event_type: str,
    channel_id: str,
    thread_ts: str | None,
    text: str,
    blocks_payload: list[dict[str, Any]],
    idempotency_key: str | None,
) -> dict[str, Any]:
    """Post to channel/thread; handles deleted parent thread_ts gracefully without unauthorized fallbacks."""
    dest_type = "thread" if thread_ts else "channel"
    binding = delivery_installation.get()
    expected_gen = binding[2] if binding and binding[0] == workspace_id else None
    _assert_installation_binding(workspace_id, expected_team_id=team_id, expected_generation=expected_gen)
    try:
        res = post_message(workspace_id, channel_id, text=text, blocks=blocks_payload, thread_ts=thread_ts)
    except SlackApiError as exc:
        if thread_ts and exc.error in {"thread_not_found", "message_not_found"}:
            # Parent message was deleted/missing: record cleanly and never post to unconfigured fallback channels.
            _record_delivery(
                client,
                outbox_id=outbox_id,
                workspace_id=workspace_id,
                slack_team_id=team_id,
                event_type=event_type,
                destination_type="thread",
                destination_id=channel_id,
                thread_ts=thread_ts,
                status="skipped",
                error_code=exc.error,
                error_message="Parent meeting thread message no longer exists in Slack.",
                idempotency_key=idempotency_key,
            )
            return {"skipped_missing_thread": True}
        _record_delivery(
            client,
            outbox_id=outbox_id,
            workspace_id=workspace_id,
            slack_team_id=team_id,
            event_type=event_type,
            destination_type=dest_type,
            destination_id=channel_id,
            thread_ts=thread_ts,
            status="failed",
            error_code=exc.error,
            error_message=str(exc),
            http_status=exc.status_code,
            retry_after_seconds=exc.retry_after,
            idempotency_key=idempotency_key,
        )
        raise

    _record_delivery(
        client,
        outbox_id=outbox_id,
        workspace_id=workspace_id,
        slack_team_id=team_id,
        event_type=event_type,
        destination_type=dest_type,
        destination_id=channel_id,
        message_ts=res.get("ts"),
        thread_ts=thread_ts,
        status="sent",
        idempotency_key=idempotency_key,
    )
    return res


def _send_dm_logged(
    client: Any,
    *,
    outbox_id: str | None,
    workspace_id: str,
    team_id: str,
    event_type: str,
    target_user_id: str,
    slack_user_id: str | None,
    text: str,
    blocks_payload: list[dict[str, Any]],
    idempotency_key: str | None,
) -> bool:
    if not slack_user_id:
        _record_delivery(
            client,
            outbox_id=outbox_id,
            workspace_id=workspace_id,
            slack_team_id=team_id,
            event_type=event_type,
            destination_type="dm",
            destination_id=target_user_id,
            status="skipped",
            error_code="member_not_linked",
            error_message="Recipient has no verified Slack identity mapping.",
            idempotency_key=idempotency_key,
        )
        return False
    binding = delivery_installation.get()
    expected_gen = binding[2] if binding and binding[0] == workspace_id else None
    _assert_installation_binding(workspace_id, expected_team_id=team_id, expected_generation=expected_gen)
    try:
        res = send_dm(workspace_id, slack_user_id, text=text, blocks=blocks_payload)
    except SlackApiError as exc:
        _record_delivery(
            client,
            outbox_id=outbox_id,
            workspace_id=workspace_id,
            slack_team_id=team_id,
            event_type=event_type,
            destination_type="dm",
            destination_id=slack_user_id,
            status="failed",
            error_code=exc.error,
            error_message=str(exc),
            http_status=exc.status_code,
            retry_after_seconds=exc.retry_after,
            idempotency_key=idempotency_key,
        )
        raise

    _record_delivery(
        client,
        outbox_id=outbox_id,
        workspace_id=workspace_id,
        slack_team_id=team_id,
        event_type=event_type,
        destination_type="dm",
        destination_id=slack_user_id,
        message_ts=res.get("ts"),
        status="sent",
        idempotency_key=idempotency_key,
    )
    return True


def _filter_dm_recipients(
    client: Any,
    workspace_id: str,
    meeting: dict[str, Any] | None,
    candidates: list[str],
) -> list[str]:
    """Keep only active workspace members who currently hold access to the source meeting."""
    deduped = list(dict.fromkeys(str(uid) for uid in candidates if uid))
    if not deduped:
        return []
    if not meeting or meeting.get("lifecycle", "active") != "active":
        return []

    wm_rows = (
        client.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", workspace_id)
        .in_("user_id", deduped)
        .execute()
        .data
        or []
    )
    active_members = {str(r["user_id"]) for r in wm_rows if r.get("user_id")}
    eligible = [uid for uid in deduped if uid in active_members]
    if not eligible or meeting.get("visibility") != "private":
        return eligible

    mid = str(meeting["id"])
    allowed: set[str] = set()
    org_id = str(meeting.get("organiser_id") or "")
    if org_id:
        allowed.add(org_id)

    remaining = [uid for uid in eligible if uid not in allowed]
    if remaining:
        parts = (
            client.table("meeting_participants")
            .select("user_id")
            .eq("meeting_id", mid)
            .in_("user_id", remaining)
            .execute()
            .data
            or []
        )
        allowed.update(str(row["user_id"]) for row in parts if row.get("user_id"))

    remaining = [uid for uid in eligible if uid not in allowed]
    if remaining:
        meeting_tasks = (
            client.table("tasks")
            .select("id")
            .eq("meeting_id", mid)
            .execute()
            .data
            or []
        )
        m_task_ids = [str(row["id"]) for row in meeting_tasks if row.get("id")]
        if m_task_ids:
            assigned = (
                client.table("task_assignees")
                .select("user_id")
                .in_("task_id", m_task_ids)
                .in_("user_id", remaining)
                .execute()
                .data
                or []
            )
            allowed.update(str(row["user_id"]) for row in assigned if row.get("user_id"))

    return [uid for uid in eligible if uid in allowed]


def _deliver_task_update_event(
    client: Any,
    *,
    outbox_id: str | None,
    ws_id: str,
    team_id: str,
    event_type: str,
    dest_mode: str,
    post_channel: str | None,
    post_ts: str | None,
    meeting: dict[str, Any] | None,
    dm_recipients: list[str],
    mentions: dict[str, str],
    fallback: str,
    kit: list[dict[str, Any]],
    idempotency_key: str | None,
) -> tuple[bool, bool, dict[str, Any]]:
    """Send configured personal Slack DMs (re-checking access) and/or channel/thread message."""
    sent_dm = False
    if dest_mode in {"dm", "both"}:
        authorized = _filter_dm_recipients(client, ws_id, meeting, dm_recipients)
        for r_uid in authorized:
            sent_dm = _send_dm_logged(
                client,
                outbox_id=outbox_id,
                workspace_id=ws_id,
                team_id=team_id,
                event_type=event_type,
                target_user_id=r_uid,
                slack_user_id=mentions.get(r_uid),
                text=fallback,
                blocks_payload=kit,
                idempotency_key=idempotency_key,
            ) or sent_dm
    posted = False
    res: dict[str, Any] = {}
    if dest_mode in {"channel", "both", "thread"} and post_channel:
        res = _post_to_channel_or_thread(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            team_id=team_id,
            event_type=event_type,
            channel_id=post_channel,
            thread_ts=post_ts if dest_mode in {"thread", "both"} else None,
            text=fallback,
            blocks_payload=kit,
            idempotency_key=idempotency_key,
        )
        posted = not res.get("skipped_missing_thread")
    return sent_dm, posted, res


def _deliver_outbox_item(client: Any, item: dict[str, Any]) -> str:
    """Process one claimed outbox item. Returns terminal status ('sent' or 'skipped')."""
    outbox_id = str(item["id"])
    ws_id = str(item["workspace_id"])
    event_type = str(item["event_type"])
    idempotency_key = item.get("idempotency_key")
    bound_team_id = str(item["slack_team_id"]) if item.get("slack_team_id") else None
    bound_gen = int(item["installation_generation"]) if item.get("installation_generation") is not None else None
    recorded_team = bound_team_id

    try:
        installation = _assert_installation_binding(
            ws_id,
            expected_team_id=bound_team_id,
            expected_generation=bound_gen,
        )
        team_id = installation["slack_team_id"]
        recorded_team = bound_team_id or team_id
        effective_gen = (
            bound_gen
            if bound_gen is not None
            else (int(installation["generation"]) if installation.get("generation") is not None else None)
        )
        token = delivery_installation.set((ws_id, team_id, effective_gen))
        try:
            return _deliver_bound_outbox_item(client, item, installation)
        finally:
            delivery_installation.reset(token)
    except StaleSlackInstallationError as exc:
        _record_delivery(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            slack_team_id=recorded_team,
            event_type=event_type,
            destination_type="channel",
            destination_id=str(item.get("target_channel_id") or "stale"),
            status="skipped",
            error_code="stale_slack_installation",
            error_message=str(exc),
            idempotency_key=idempotency_key,
        )
        item["_skip_reason"] = "stale_slack_installation"
        return "skipped"


def _deliver_bound_outbox_item(
    client: Any,
    item: dict[str, Any],
    installation: dict[str, Any],
) -> str:
    outbox_id = str(item["id"])
    ws_id = str(item["workspace_id"])
    event_type = str(item["event_type"])
    payload = item.get("payload") or {}
    idempotency_key = item.get("idempotency_key")
    team_id = installation["slack_team_id"]

    if event_type == "member_joined":
        uid = item.get("target_user_id") or payload.get("user_id")
        if uid:
            auto_match_workspace_members(ws_id, target_user_id=uid, respect_unlinked=True)
        return "sent"

    ws_settings = get_workspace_slack_settings(ws_id, db=client)
    if (
        event_type not in {"slack_test", "daily_progress_digest"}
        and not ws_settings["enabled_events"].get(event_type, True)
    ):
        _record_delivery(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            slack_team_id=team_id,
            event_type=event_type,
            destination_type="channel",
            destination_id=ws_settings.get("default_channel_id") or "disabled",
            status="skipped",
            error_code="event_disabled",
            error_message=f"Notification event '{event_type}' is disabled in workspace settings.",
            idempotency_key=idempotency_key,
        )
        return "skipped"

    dest_mode = ws_settings["event_destinations"].get(event_type, "channel")
    explicit_channel = item.get("target_channel_id") or payload.get("channel_id")
    channel_id = _resolve_channel_id(client, ws_id, event_type, ws_settings, explicit_channel)

    if event_type == "slack_test":
        if not channel_id:
            raise SlackApiError("no_channel_configured", permanent=True)
        res = _post_to_channel_or_thread(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            team_id=team_id,
            event_type="slack_test",
            channel_id=channel_id,
            thread_ts=None,
            text="ActionPulse Slack connection test succeeded!",
            blocks_payload=[{
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        ":white_check_mark: *ActionPulse Slack Integration Connected*\n"
                        "Test notification delivered successfully from your ActionPulse workspace."
                    ),
                },
            }],
            idempotency_key=idempotency_key,
        )
        return "sent" if res else "skipped"

    if event_type == "meeting_approved":
        m_id = str(item.get("entity_id") or payload.get("meeting_id") or "")
        m_rows = client.table("meetings").select("*").eq("id", m_id).limit(1).execute().data or []
        if not m_rows:
            return "skipped"
        meeting = m_rows[0]
        # Never broadcast private meeting details to a public/shared Slack channel.
        if meeting.get("visibility") == "private" or not channel_id:
            _record_delivery(
                client,
                outbox_id=outbox_id,
                workspace_id=ws_id,
                slack_team_id=team_id,
                event_type=event_type,
                destination_type="channel",
                destination_id=channel_id or "none",
                status="skipped",
                error_code="private_meeting_or_no_channel",
                error_message="Meeting summary skipped for private meeting or unconfigured channel.",
                idempotency_key=idempotency_key,
            )
            return "skipped"

        t_ids = payload.get("task_ids") or []
        tasks_rows = (
            client.table("tasks").select("*").in_("id", t_ids).execute().data
            if t_ids else client.table("tasks").select("*").eq("meeting_id", m_id).execute().data
        ) or []
        task_ids = [str(t["id"]) for t in tasks_rows]
        assignees = (
            client.table("task_assignees")
            .select("task_id, user_id, is_primary")
            .in_("task_id", task_ids)
            .execute()
            .data
            if task_ids else []
        ) or []
        primary_map = {str(a["task_id"]): str(a["user_id"]) for a in assignees if a.get("user_id")}
        profiles = _profile_name_map(client, list(primary_map.values()))
        mentions = get_verified_slack_user_ids(ws_id, list(primary_map.values()))
        enriched_tasks = []
        for t in tasks_rows:
            uid = primary_map.get(str(t["id"]))
            enriched_tasks.append({
                **t,
                "primary_assignee_id": uid,
                "assignee_name": (
                    _display_name(profiles.get(uid)) if uid else (t.get("external_owner_label") or "Unassigned")
                ),
            })
        decisions = (
            client.table("extracted_items")
            .select("*")
            .eq("meeting_id", m_id)
            .eq("type", "decision")
            .eq("review_status", "approved")
            .execute()
            .data
            or []
        )
        fallback, kit = blocks.build_meeting_approved_message(meeting, enriched_tasks, decisions, mentions)
        res = _post_to_channel_or_thread(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            team_id=team_id,
            event_type=event_type,
            channel_id=channel_id,
            thread_ts=None,
            text=fallback,
            blocks_payload=kit,
            idempotency_key=idempotency_key,
        )
        if res.get("ts"):
            existing_thread = _get_meeting_thread(client, m_id)
            thread_row = {
                "meeting_id": m_id,
                "workspace_id": ws_id,
                "slack_team_id": team_id,
                "channel_id": channel_id,
                "thread_ts": str(res["ts"]),
                "summary_posted_at": datetime.now(UTC).isoformat(),
                "last_error": None,
            }
            if existing_thread:
                client.table("slack_meeting_threads").update(thread_row).eq("meeting_id", m_id).execute()
            else:
                client.table("slack_meeting_threads").insert(thread_row).execute()
        return "sent"

    if event_type == "daily_progress_digest":
        digest_on = ws_settings.get("daily_digest_enabled") or ws_settings["enabled_events"].get(
            "daily_progress_digest"
        )
        if not channel_id or not digest_on:
            return "skipped"
        ws_rows = client.table("workspaces").select("name").eq("id", ws_id).limit(1).execute().data or []
        ws_name = ws_rows[0]["name"] if ws_rows else "Workspace"
        t_rows = client.table("tasks").select("status, deadline_utc").eq("workspace_id", ws_id).execute().data or []
        now = datetime.now(UTC)
        soon = now + timedelta(hours=24)
        stats = {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0, "overdue": 0, "due_24h": 0}
        for t in t_rows:
            st = t.get("status", "todo")
            if st in stats:
                stats[st] += 1
            if st != "done" and t.get("deadline_utc"):
                try:
                    dl = datetime.fromisoformat(str(t["deadline_utc"]).replace("Z", "+00:00"))
                    if dl < now:
                        stats["overdue"] += 1
                    elif dl <= soon:
                        stats["due_24h"] += 1
                except Exception:
                    pass
        fallback, kit = blocks.build_daily_digest_message(ws_name, stats)
        _post_to_channel_or_thread(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            team_id=team_id,
            event_type=event_type,
            channel_id=channel_id,
            thread_ts=None,
            text=fallback,
            blocks_payload=kit,
            idempotency_key=idempotency_key,
        )
        return "sent"

    if event_type == "all_meeting_tasks_completed":
        m_id = str(item.get("entity_id") or payload.get("meeting_id") or "")
        m_rows = client.table("meetings").select("*").eq("id", m_id).limit(1).execute().data or []
        if not m_rows:
            return "skipped"
        meeting = m_rows[0]
        if meeting.get("visibility") == "private":
            return "skipped"
        t_rows = client.table("tasks").select("*").eq("meeting_id", m_id).execute().data or []
        if not t_rows or not all(t.get("status") == "done" for t in t_rows):
            return "skipped"

        thread_row = _get_meeting_thread(client, m_id) if ws_settings["use_meeting_threads"] else None
        target_ch = thread_row["channel_id"] if thread_row else channel_id
        target_ts = thread_row["thread_ts"] if thread_row else None
        if not target_ch:
            return "skipped"
        fallback, kit = blocks.build_all_meeting_tasks_completed_message(meeting, t_rows)
        _post_to_channel_or_thread(
            client,
            outbox_id=outbox_id,
            workspace_id=ws_id,
            team_id=team_id,
            event_type=event_type,
            channel_id=target_ch,
            thread_ts=target_ts,
            text=fallback,
            blocks_payload=kit,
            idempotency_key=idempotency_key,
        )
        if thread_row:
            client.table("slack_meeting_threads").update({
                "completion_posted_at": datetime.now(UTC).isoformat(),
            }).eq("meeting_id", m_id).execute()
        return "sent"

    # Task-scoped events
    task_id = str(item.get("entity_id") or payload.get("task_id") or "")
    task, meeting, assignee_ids = _load_task_context(client, task_id)
    if not task or not meeting or meeting.get("lifecycle", "active") != "active":
        return "skipped"
    if str(task["workspace_id"]) != ws_id:
        return "skipped"

    is_private_meeting = bool(meeting and meeting.get("visibility") == "private")
    meeting_title = meeting.get("title") if meeting else None
    tz_name = (meeting or {}).get("timezone") or "Asia/Kolkata"

    actor_id = str(item["actor_user_id"]) if item.get("actor_user_id") else None
    organiser_id = (
        str(meeting["organiser_id"])
        if meeting and meeting.get("organiser_id")
        else str(task.get("created_by") or "")
    )
    target_uid = str(
        item.get("target_user_id")
        or payload.get("assignee_user_id")
        or (assignee_ids[0] if assignee_ids else "")
    )

    prereq_owner_ids: list[str] = []
    if task.get("blocked_by"):
        pa = (
            client.table("task_assignees")
            .select("user_id")
            .eq("task_id", str(task["blocked_by"]))
            .execute()
            .data
            or []
        )
        prereq_owner_ids = [str(r["user_id"]) for r in pa if r.get("user_id")]

    creator_id = str(task.get("created_by") or "")
    all_uid_candidates = list({
        uid for uid in [*assignee_ids, actor_id, organiser_id, creator_id, target_uid, *prereq_owner_ids] if uid
    })
    profiles = _profile_name_map(client, all_uid_candidates)
    mentions = get_verified_slack_user_ids(ws_id, all_uid_candidates)

    primary_uid = target_uid or (assignee_ids[0] if assignee_ids else "")
    fallback_owner = task.get("external_owner_label") or "Unassigned"
    assignee_label = (
        "AI Agent"
        if task.get("execution_type") == "agent"
        else blocks.mention_or_name(
            mentions.get(primary_uid),
            _display_name(profiles.get(primary_uid), fallback_owner),
        )
    )
    actor_label = (
        blocks.mention_or_name(mentions.get(actor_id), _display_name(profiles.get(actor_id)))
        if actor_id
        else None
    )

    thread_row = _get_meeting_thread(client, task.get("meeting_id")) if ws_settings["use_meeting_threads"] else None
    thread_ch = thread_row["channel_id"] if thread_row else None
    thread_ts = thread_row["thread_ts"] if thread_row else None
    post_channel = (None if is_private_meeting else (thread_ch or channel_id))
    post_ts = thread_ts if (post_channel and thread_ch == post_channel) else None

    if event_type in {"task_assigned", "deadline_approaching", "task_overdue"}:
        headings = {
            "task_assigned": "New Task Assigned to You",
            "deadline_approaching": "Upcoming Task Deadline (< 24h)",
            "task_overdue": "Overdue Action Item",
        }
        user_tz = (profiles.get(primary_uid) or {}).get("timezone") or tz_name
        fallback, kit = blocks.build_task_dm_message(
            heading=headings[event_type],
            task=task,
            meeting_title=meeting_title,
            tz_name=user_tz,
        )
        sent_any = False
        if dest_mode in {"dm", "both"} and primary_uid:
            for r_uid in _filter_dm_recipients(client, ws_id, meeting, [primary_uid]):
                sent_any = _send_dm_logged(
                    client,
                    outbox_id=outbox_id,
                    workspace_id=ws_id,
                    team_id=team_id,
                    event_type=event_type,
                    target_user_id=r_uid,
                    slack_user_id=mentions.get(r_uid),
                    text=fallback,
                    blocks_payload=kit,
                    idempotency_key=idempotency_key,
                ) or sent_any
        if dest_mode in {"channel", "both", "thread"} and post_channel:
            _post_to_channel_or_thread(
                client,
                outbox_id=outbox_id,
                workspace_id=ws_id,
                team_id=team_id,
                event_type=event_type,
                channel_id=post_channel,
                thread_ts=post_ts if dest_mode == "thread" else None,
                text=fallback,
                blocks_payload=kit,
                idempotency_key=idempotency_key,
            )
            sent_any = True
        return "sent" if sent_any else "skipped"

    if event_type == "dependency_resolved":
        # Re-verify prerequisites & current status before notifying ready.
        if task.get("status") == "done":
            return "skipped"
        if task.get("blocked_by"):
            p_rows = (
                client.table("tasks")
                .select("status")
                .eq("id", str(task["blocked_by"]))
                .limit(1)
                .execute()
                .data
                or []
            )
            if p_rows and p_rows[0].get("status") != "done":
                return "skipped"

        is_agent = task.get("execution_type") == "agent"
        prereq_title = payload.get("prerequisite_title")
        if is_agent:
            eligible = bool(meeting and meeting.get("ai_processing"))
            if eligible and meeting:
                consents = (
                    client.table("consents")
                    .select("id")
                    .eq("meeting_id", str(meeting["id"]))
                    .eq("status", "attested")
                    .execute()
                    .data
                    or []
                )
                eligible = bool(consents)
            note = (
                "Prerequisites are completed. This AI task is now ready to run on GitHub from ActionPulse."
                if eligible
                else "Prerequisites are completed, but AI execution requires active AI consent and repository binding."
            )
            recipient_uid = organiser_id
            heading = "AI Task Ready for Execution"
        else:
            note = (
                f"Prerequisite '{prereq_title}' is completed. This task is now ready to start!"
                if prereq_title
                else "All prerequisites are completed. This task is now ready to start!"
            )
            recipient_uid = primary_uid or organiser_id
            heading = "Dependency Resolved — Task Ready"

        fallback, kit = blocks.build_task_dm_message(
            heading=heading,
            task=task,
            meeting_title=meeting_title,
            tz_name=tz_name,
            extra_note=note,
            include_actions=not is_agent,
        )
        sent_any = False
        if dest_mode in {"dm", "both"} and recipient_uid:
            for r_uid in _filter_dm_recipients(client, ws_id, meeting, [recipient_uid]):
                sent_any = _send_dm_logged(
                    client,
                    outbox_id=outbox_id,
                    workspace_id=ws_id,
                    team_id=team_id,
                    event_type=event_type,
                    target_user_id=r_uid,
                    slack_user_id=mentions.get(r_uid),
                    text=fallback,
                    blocks_payload=kit,
                    idempotency_key=idempotency_key,
                ) or sent_any
        if dest_mode in {"channel", "both", "thread"} and post_channel:
            _post_to_channel_or_thread(
                client,
                outbox_id=outbox_id,
                workspace_id=ws_id,
                team_id=team_id,
                event_type=event_type,
                channel_id=post_channel,
                thread_ts=post_ts,
                text=fallback,
                blocks_payload=kit,
                idempotency_key=idempotency_key,
            )
            sent_any = True
        return "sent" if sent_any else "skipped"

    if event_type in {"task_blocked", "ai_execution_failed"}:
        label = "Task Blocked" if event_type == "task_blocked" else "AI Task Execution Failed"
        extra: list[str] = []
        if payload.get("blocker_reason"):
            extra.append(f"*Reason:* {blocks.mrkdwn_escape(payload['blocker_reason'])}")
        fallback, kit = blocks.build_task_update_message(
            event_label=label,
            task=task,
            assignee_mention=assignee_label,
            actor_mention=actor_label,
            meeting_title=meeting_title,
            extra_lines=extra,
            include_actions=True,
        )
        raw_recipients = [organiser_id, creator_id]
        if event_type == "task_blocked":
            raw_recipients.extend(prereq_owner_ids)
            raw_recipients.extend(assignee_ids)
        dm_recipients = [
            uid for uid in dict.fromkeys(u for u in raw_recipients if u)
            if event_type == "ai_execution_failed" or uid != actor_id
        ]
        sent_dm, posted, _ = _deliver_task_update_event(
            client,
            outbox_id=outbox_id,
            ws_id=ws_id,
            team_id=team_id,
            event_type=event_type,
            dest_mode=dest_mode,
            post_channel=post_channel,
            post_ts=post_ts,
            meeting=meeting,
            dm_recipients=dm_recipients,
            mentions=mentions,
            fallback=fallback,
            kit=kit,
            idempotency_key=idempotency_key,
        )
        return "sent" if (sent_dm or posted) else "skipped"

    # task_started, task_submitted, human_task_completed, ai_task_completed, task_reopened
    approved_by_owner = (
        event_type in {"human_task_completed", "ai_task_completed"}
        and actor_id is not None
        and bool(assignee_ids)
        and actor_id not in assignee_ids
    )
    labels = {
        "task_started": "Task Started",
        "task_submitted": "Work Submitted for Review",
        "human_task_completed": "Task Approved & Marked Done" if approved_by_owner else "Task Completed",
        "ai_task_completed": (
            "AI Task Approved & Done"
            if approved_by_owner
            else ("AI Task Result Ready" if payload.get("pr_opened") else "AI Task Completed")
        ),
        "task_reopened": "Task Reopened",
    }
    extra_lines: list[str] = []
    if event_type == "task_submitted" and payload.get("note"):
        extra_lines.append(blocks.mrkdwn_escape(str(payload["note"])))
    fallback, kit = blocks.build_task_update_message(
        event_label=labels.get(event_type, "Task Updated"),
        task=task,
        assignee_mention=assignee_label,
        actor_mention=actor_label,
        meeting_title=meeting_title,
        extra_lines=extra_lines or None,
        include_actions=True,
    )
    dm_candidates: list[str] = []
    if approved_by_owner:
        dm_candidates.extend(assignee_ids)
    else:
        if organiser_id:
            dm_candidates.append(organiser_id)
        if creator_id:
            dm_candidates.append(creator_id)
        if event_type == "task_reopened":
            dm_candidates.extend(assignee_ids)
    dm_recipients = [uid for uid in dict.fromkeys(u for u in dm_candidates if u) if uid != actor_id]

    sent_dm, posted, res = _deliver_task_update_event(
        client,
        outbox_id=outbox_id,
        ws_id=ws_id,
        team_id=team_id,
        event_type=event_type,
        dest_mode=dest_mode,
        post_channel=post_channel,
        post_ts=post_ts,
        meeting=meeting,
        dm_recipients=dm_recipients,
        mentions=mentions,
        fallback=fallback,
        kit=kit,
        idempotency_key=idempotency_key,
    )
    if event_type == "ai_task_completed" and task.get("slack_delivery_required") and (sent_dm or res.get("ts")):
        client.table("tasks").update({"slack_delivery_status": "sent"}).eq("id", task_id).execute()
    return "sent" if (sent_dm or posted) else "skipped"


def _claim_due_outbox_rows(client: Any, worker_id: str, limit: int, workspace_id: str | None) -> list[dict[str, Any]]:
    try:
        res = client.rpc("slack_claim_outbox_batch", {
            "p_worker_id": worker_id,
            "p_limit": limit,
            "p_workspace_id": workspace_id,
        }).execute()
        if isinstance(res.data, list):
            return res.data
    except Exception:
        pass

    # Fallback for SQLite / environments without RPC
    now_iso = datetime.now(UTC).isoformat()
    q = client.table("notification_outbox").select("*")
    if workspace_id:
        q = q.eq("workspace_id", workspace_id)
    rows = (
        q.in_("status", ["pending", "failed"])
        .lte("next_attempt_at", now_iso)
        .order("next_attempt_at")
        .limit(limit)
        .execute()
        .data
        or []
    )
    claimed: list[dict[str, Any]] = []
    for row in rows:
        updated = (
            client.table("notification_outbox")
            .update({"status": "processing", "locked_at": now_iso, "locked_by": worker_id})
            .eq("id", row["id"])
            .execute()
            .data
        )
        if updated:
            claimed.append(updated[0])
    return claimed


def process_slack_outbox(workspace_id: UUID | str | None = None, limit: int = 25) -> dict[str, int]:
    """Process due notification_outbox records with retry, backoff, and rate-limit support."""
    if not settings.SLACK_INTEGRATION_ENABLED:
        return {"processed": 0, "sent": 0, "failed": 0, "skipped": 0}

    client = get_supabase_client()
    worker_id = f"worker-{uuid4().hex[:8]}"
    ws_id = str(workspace_id) if workspace_id else None
    batch = _claim_due_outbox_rows(client, worker_id, limit, ws_id)

    stats = {"processed": len(batch), "sent": 0, "failed": 0, "skipped": 0}
    for item in batch:
        oid = str(item["id"])
        now = datetime.now(UTC)
        try:
            outcome = _deliver_outbox_item(client, item)
            client.table("notification_outbox").update({
                "status": outcome,
                "processed_at": now.isoformat(),
                "locked_at": None,
                "locked_by": None,
                "last_error": item.get("_skip_reason"),
            }).eq("id", oid).execute()
            stats[outcome] = stats.get(outcome, 0) + 1
        except (SlackTokenRevokedError, SlackNotConnectedError) as exc:
            client.table("notification_outbox").update({
                "status": "permanently_failed",
                "attempts": int(item.get("attempts") or 0) + 1,
                "locked_at": None,
                "locked_by": None,
                "last_error": str(exc)[:400],
            }).eq("id", oid).execute()
            stats["failed"] += 1
        except SlackApiError as exc:
            attempts = int(item.get("attempts") or 0) + 1
            max_attempts = int(item.get("max_attempts") or 5)
            is_perm = exc.permanent or attempts >= max_attempts
            delay_s = (
                exc.retry_after
                if isinstance(exc, SlackRateLimitError) and exc.retry_after
                else min(1800, 30 * (2 ** (attempts - 1)))
            )
            client.table("notification_outbox").update({
                "status": "permanently_failed" if is_perm else "failed",
                "attempts": attempts,
                "next_attempt_at": (now + timedelta(seconds=delay_s)).isoformat(),
                "locked_at": None,
                "locked_by": None,
                "last_error": str(exc)[:400],
            }).eq("id", oid).execute()
            stats["failed"] += 1
        except Exception as exc:
            logger.error("Slack outbox delivery failed for %s: %s", oid, exc, exc_info=True)
            attempts = int(item.get("attempts") or 0) + 1
            max_attempts = int(item.get("max_attempts") or 5)
            delay_s = min(1800, 30 * (2 ** (attempts - 1)))
            client.table("notification_outbox").update({
                "status": "permanently_failed" if attempts >= max_attempts else "failed",
                "attempts": attempts,
                "next_attempt_at": (now + timedelta(seconds=delay_s)).isoformat(),
                "locked_at": None,
                "locked_by": None,
                "last_error": str(exc)[:400],
            }).eq("id", oid).execute()
            stats["failed"] += 1

    return stats


def process_slack_reminders() -> dict[str, int]:
    """Enqueue and process 24h approaching deadlines and overdue task Slack alerts."""
    if not settings.SLACK_INTEGRATION_ENABLED:
        return {"deadline_approaching": 0, "task_overdue": 0}

    client = get_supabase_client()
    installations = (
        client.table("slack_installations")
        .select("workspace_id")
        .eq("status", "active")
        .execute()
        .data
        or []
    )
    if not installations:
        return {"deadline_approaching": 0, "task_overdue": 0}

    ws_ids = [str(i["workspace_id"]) for i in installations]
    now = datetime.now(UTC)
    window_end = now + timedelta(hours=24)
    day_key = now.strftime("%Y-%m-%d")
    queued_soon = 0
    queued_overdue = 0

    for ws_id in ws_ids:
        tasks = (
            client.table("tasks")
            .select("id, workspace_id, meeting_id, deadline_utc, status, execution_type")
            .eq("workspace_id", ws_id)
            .neq("status", "done")
            .execute()
            .data
            or []
        )
        due_tasks = [t for t in tasks if t.get("deadline_utc") and t.get("execution_type") != "agent"]
        if not due_tasks:
            continue
        t_ids = [str(t["id"]) for t in due_tasks]
        assignees = (
            client.table("task_assignees")
            .select("task_id, user_id")
            .in_("task_id", t_ids)
            .execute()
            .data
            or []
        )
        by_task: dict[str, list[str]] = {}
        for a in assignees:
            by_task.setdefault(str(a["task_id"]), []).append(str(a["user_id"]))

        for t in due_tasks:
            try:
                dl = datetime.fromisoformat(str(t["deadline_utc"]).replace("Z", "+00:00"))
            except Exception:
                continue
            tid = str(t["id"])
            uid_list = by_task.get(tid) or [None]
            if dl < now:
                for uid in uid_list:
                    if enqueue_outbox_event(
                        ws_id,
                        "task_overdue",
                        entity_type="task",
                        entity_id=tid,
                        target_user_id=uid,
                        payload={"task_id": tid, "assignee_user_id": uid, "deadline_utc": t["deadline_utc"]},
                        idempotency_key=f"slack_overdue:{tid}:{uid or 'none'}:{day_key}",
                        db=client,
                    ):
                        queued_overdue += 1
            elif dl <= window_end:
                for uid in uid_list:
                    if not uid:
                        continue
                    if enqueue_outbox_event(
                        ws_id,
                        "deadline_approaching",
                        entity_type="task",
                        entity_id=tid,
                        target_user_id=uid,
                        payload={"task_id": tid, "assignee_user_id": uid, "deadline_utc": t["deadline_utc"]},
                        idempotency_key=f"slack_deadline_24h:{tid}:{uid}:{t['deadline_utc']}",
                        db=client,
                    ):
                        queued_soon += 1

    if queued_soon or queued_overdue:
        process_slack_outbox(limit=50)
    return {"deadline_approaching": queued_soon, "task_overdue": queued_overdue}


def process_slack_daily_digests() -> int:
    """Queue and deliver optional daily workspace progress digests once per UTC day."""
    if not settings.SLACK_INTEGRATION_ENABLED:
        return 0
    client = get_supabase_client()
    now = datetime.now(UTC)
    day_key = now.strftime("%Y-%m-%d")
    settings_rows = (
        client.table("slack_notification_settings")
        .select("workspace_id, daily_digest_enabled, daily_digest_hour_utc")
        .eq("daily_digest_enabled", True)
        .execute()
        .data
        or []
    )
    queued = 0
    for row in settings_rows:
        raw_hour = row.get("daily_digest_hour_utc")
        digest_hour = int(raw_hour) if raw_hour is not None else 9
        if now.hour < digest_hour:
            continue
        ws_id = str(row["workspace_id"])
        if enqueue_outbox_event(
            ws_id,
            "daily_progress_digest",
            entity_type="workspace",
            entity_id=ws_id,
            payload={"workspace_id": ws_id, "date_utc": day_key},
            idempotency_key=f"daily_digest:{ws_id}:{day_key}",
            db=client,
        ):
            queued += 1
    if queued:
        process_slack_outbox(limit=25)
    return queued


def _resolve_kanban_dm_recipients(
    client: Any,
    workspace_id: str,
    task: dict[str, Any],
    meeting: dict[str, Any] | None,
    assignee_ids: list[str],
    caller_id: str,
    target: str,
) -> list[str]:
    organiser_id = str(meeting["organiser_id"]) if meeting and meeting.get("organiser_id") else ""
    creator_id = str(task.get("created_by") or "")
    prereq_owners: list[str] = []
    if task.get("blocked_by") and (target == "owner" or task.get("status") == "blocked"):
        pa = (
            client.table("task_assignees")
            .select("user_id")
            .eq("task_id", str(task["blocked_by"]))
            .execute()
            .data
            or []
        )
        prereq_owners = [str(r["user_id"]) for r in pa if r.get("user_id")]

    managers = list(dict.fromkeys(u for u in (creator_id, organiser_id, *prereq_owners) if u))
    if target == "assignee":
        base = assignee_ids or managers
        raw = [u for u in base if u != caller_id] or base
    elif target == "owner":
        raw = [u for u in managers if u != caller_id] or managers
    elif caller_id in assignee_ids:
        raw = [u for u in managers if u != caller_id] or assignee_ids
    elif assignee_ids:
        raw = assignee_ids
    else:
        raw = managers
    return _filter_dm_recipients(client, workspace_id, meeting, raw)


def send_kanban_task_slack_dm(
    workspace_id: UUID | str,
    task_id: UUID | str,
    caller_user_id: UUID | str,
    *,
    target: str = "auto",
    message: str | None = None,
    db: Any | None = None,
) -> dict[str, Any]:
    """Send an on-demand personal Slack DM from a Kanban task card/modal."""
    if not settings.SLACK_INTEGRATION_ENABLED:
        raise HTTPException(409, "Slack integration is disabled on this server.")
    ws_id = str(workspace_id)
    t_id = str(task_id)
    caller_id = str(caller_user_id)
    try:
        installation = _assert_installation_binding(ws_id, expected_team_id=None, expected_generation=None)
    except StaleSlackInstallationError:
        raise HTTPException(
            409,
            "Slack is not connected in this workspace. Connect Slack in Workspace Settings first.",
        ) from None

    team_id = str(installation.get("slack_team_id") or "")
    effective_gen = int(installation["generation"]) if installation.get("generation") is not None else None
    client = db or get_supabase_client()
    token = delivery_installation.set((ws_id, team_id, effective_gen))
    try:
        task, meeting, assignee_ids = _load_task_context(client, t_id)
        if not task or not meeting or meeting.get("lifecycle", "active") != "active" or str(task["workspace_id"]) != ws_id:
            raise HTTPException(404, "Task not found in this workspace")

        recipients = _resolve_kanban_dm_recipients(client, ws_id, task, meeting, assignee_ids, caller_id, target)
        if not recipients:
            raise HTTPException(409, "No recipient is available to notify for this task.")

        mentions = get_verified_slack_user_ids(ws_id, recipients)
        linked_recipients = [uid for uid in recipients if mentions.get(uid)]
        if not linked_recipients:
            if recipients == [caller_id]:
                raise HTTPException(409, "Link your Slack account in Account Settings first to receive Slack DMs.")
            raise HTTPException(
                409,
                "Target member has not linked their Slack account yet. Ask them to link Slack in Account Settings.",
            )

        # Re-verify current workspace membership and meeting access immediately before sending.
        authorized_recipients = _filter_dm_recipients(client, ws_id, meeting, linked_recipients)
        if not authorized_recipients:
            raise HTTPException(409, "No authorized recipient has access to this task's meeting.")

        profiles = _profile_name_map(client, [*authorized_recipients, caller_id])
        sender_name = _display_name(profiles.get(caller_id), "Workspace member")
        note_text = (message or "").strip()
        extra_note = f"Note from {sender_name}: {note_text}" if note_text else f"Sent from Kanban by {sender_name}."
        status_headings = {
            "blocked": "Task Blocked — Attention Needed",
            "done": "Task Approved / Completed",
        }
        heading = status_headings.get(str(task.get("status") or ""), "Task Update from Kanban Board")
        tz_name = (meeting or {}).get("timezone") or "Asia/Kolkata"
        fallback, kit = blocks.build_task_dm_message(
            heading=heading,
            task=task,
            meeting_title=meeting.get("title") if meeting else None,
            tz_name=tz_name,
            extra_note=extra_note,
            include_actions=task.get("execution_type") != "agent",
        )

        notified_names: list[str] = []
        last_error: SlackApiError | None = None
        for r_uid in authorized_recipients:
            slack_uid = mentions[r_uid]
            try:
                _send_dm_logged(
                    client,
                    outbox_id=None,
                    workspace_id=ws_id,
                    team_id=team_id,
                    event_type="kanban_task_notify",
                    target_user_id=r_uid,
                    slack_user_id=slack_uid,
                    text=fallback,
                    blocks_payload=kit,
                    idempotency_key=None,
                )
                notified_names.append(_display_name(profiles.get(r_uid), "Slack member"))
            except StaleSlackInstallationError as exc:
                _record_delivery(
                    client,
                    outbox_id=None,
                    workspace_id=ws_id,
                    slack_team_id=team_id,
                    event_type="kanban_task_notify",
                    destination_type="dm",
                    destination_id=slack_uid,
                    status="skipped",
                    error_code="stale_slack_installation",
                    error_message=str(exc),
                )
                raise HTTPException(409, "Slack connection changed while sending. Refresh and try again.") from None
            except (SlackNotConnectedError, SlackTokenRevokedError) as exc:
                raise HTTPException(409, str(exc)) from None
            except SlackApiError as exc:
                last_error = exc

        if not notified_names:
            err_code = last_error.error if last_error else "slack_delivery_failed"
            raise HTTPException(502, f"Slack could not deliver the message ({err_code}).")

        try:
            client.rpc("slack_audit", {
                "p_workspace_id": ws_id,
                "p_actor_id": caller_id,
                "p_action": "kanban_task_notified",
                "p_target_id": t_id,
                "p_details": {"target": target, "recipients": len(notified_names)},
            }).execute()
        except Exception:
            pass

        return {
            "sent": True,
            "recipients_notified": len(notified_names),
            "recipient_names": notified_names,
            "detail": f"Sent Slack DM to {', '.join(notified_names)}.",
        }
    finally:
        delivery_installation.reset(token)
