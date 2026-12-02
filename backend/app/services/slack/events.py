"""Centralized Slack event dispatcher, durable outbox enqueueing, and shared task status transitions."""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.core.config import settings
from app.core.deps import ORGANISER_ROLES
from app.core.supabase import get_supabase_client

logger = logging.getLogger(__name__)


def _ts_second_key(raw_ts: str | None = None) -> str:
    if raw_ts:
        try:
            dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
            return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            pass
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _active_installation(workspace_id: UUID | str, db: Any | None = None) -> dict[str, Any] | None:
    if not settings.SLACK_INTEGRATION_ENABLED:
        return None
    client = db or get_supabase_client()
    try:
        rows = (
            client.table("slack_installations")
            .select("id, status, slack_team_id, generation")
            .eq("workspace_id", str(workspace_id))
            .eq("status", "active")
            .limit(1)
            .execute()
            .data
        )
        if isinstance(rows, list) and len(rows) > 0 and isinstance(rows[0], dict):
            return rows[0]
        return None
    except Exception:
        return None


def workspace_has_active_slack(workspace_id: UUID | str, db: Any | None = None) -> bool:
    return _active_installation(workspace_id, db=db) is not None


def enqueue_outbox_event(
    workspace_id: UUID | str,
    event_type: str,
    *,
    entity_type: str,
    entity_id: UUID | str | None = None,
    actor_user_id: UUID | str | None = None,
    target_user_id: UUID | str | None = None,
    target_channel_id: str | None = None,
    slack_team_id: str | None = None,
    installation_generation: int | None = None,
    payload: dict[str, Any] | None = None,
    idempotency_key: str,
    db: Any | None = None,
) -> bool:
    """Persist an outbox event idempotently bound to the active Slack team and installation generation."""
    client = db or get_supabase_client()
    installation = _active_installation(workspace_id, db=client)
    if not installation:
        return False

    bound_team_id = slack_team_id or (
        str(installation["slack_team_id"]) if installation.get("slack_team_id") else None
    )
    raw_gen = installation_generation if installation_generation is not None else installation.get("generation")
    bound_gen = int(raw_gen) if raw_gen is not None else None

    row: dict[str, Any] = {
        "workspace_id": str(workspace_id),
        "event_type": event_type,
        "entity_type": entity_type,
        "entity_id": str(entity_id) if entity_id else None,
        "actor_user_id": str(actor_user_id) if actor_user_id else None,
        "target_user_id": str(target_user_id) if target_user_id else None,
        "target_channel_id": target_channel_id,
        "slack_team_id": bound_team_id,
        "installation_generation": bound_gen,
        "payload": payload or {},
        "idempotency_key": idempotency_key,
        "status": "pending",
        "attempts": 0,
        "next_attempt_at": datetime.now(UTC).isoformat(),
    }
    try:
        client.table("notification_outbox").insert(row).execute()
        return True
    except Exception as exc:
        msg = str(exc).lower()
        if "unique" in msg or "duplicate" in msg or "23505" in msg or "conflict" in msg:
            return False
        logger.warning("Failed to enqueue Slack outbox event %s (%s): %s", event_type, idempotency_key, exc)
        return False


def emit_meeting_approved(
    meeting_id: UUID | str,
    workspace_id: UUID | str,
    actor_user_id: UUID | str,
    task_ids: list[UUID | str],
    db: Any | None = None,
) -> None:
    """Queue meeting_approved summary + individual task_assigned notifications atomically/safely."""
    try:
        client = db or get_supabase_client()
        if not workspace_has_active_slack(workspace_id, db=client):
            return
        m_id = str(meeting_id)
        ws_id = str(workspace_id)
        t_ids = [str(t) for t in task_ids]
        enqueue_outbox_event(
            ws_id,
            "meeting_approved",
            entity_type="meeting",
            entity_id=m_id,
            actor_user_id=actor_user_id,
            payload={"meeting_id": m_id, "task_ids": t_ids},
            idempotency_key=f"meeting_approved:{m_id}:{_ts_second_key()}",
            db=client,
        )
        emit_tasks_assigned(m_id, ws_id, t_ids, actor_user_id=actor_user_id, db=client)
    except Exception as exc:
        logger.warning("emit_meeting_approved failed cleanly for meeting %s: %s", meeting_id, exc)


def emit_tasks_assigned(
    meeting_id: UUID | str,
    workspace_id: UUID | str,
    task_ids: list[UUID | str] | list[str],
    *,
    actor_user_id: UUID | str | None = None,
    db: Any | None = None,
) -> None:
    try:
        client = db or get_supabase_client()
        if not task_ids or not workspace_has_active_slack(workspace_id, db=client):
            return
        t_ids = [str(t) for t in task_ids]
        assignees = (
            client.table("task_assignees")
            .select("task_id, user_id, is_primary")
            .in_("task_id", t_ids)
            .execute()
            .data
            or []
        )
        if not isinstance(assignees, list):
            return
        for row in assignees:
            if not isinstance(row, dict) or not row.get("user_id") or not row.get("task_id"):
                continue
            tid = str(row["task_id"])
            uid = str(row["user_id"])
            enqueue_outbox_event(
                workspace_id,
                "task_assigned",
                entity_type="task",
                entity_id=tid,
                actor_user_id=actor_user_id,
                target_user_id=uid,
                payload={"task_id": tid, "meeting_id": str(meeting_id), "assignee_user_id": uid},
                idempotency_key=f"task_assigned:slack:{tid}:{uid}",
                db=client,
            )
    except Exception as exc:
        logger.warning("emit_tasks_assigned failed cleanly: %s", exc)


def emit_ai_execution_event(
    workspace_id: UUID | str,
    task_id: UUID | str,
    event_type: str,
    *,
    actor_user_id: UUID | str | None = None,
    payload: dict[str, Any] | None = None,
    updated_at: str | None = None,
    db: Any | None = None,
) -> None:
    try:
        client = db or get_supabase_client()
        ts_key = _ts_second_key(updated_at)
        is_pr_opened = event_type == "ai_task_completed" and (payload or {}).get("pr_opened")
        prefix = "ai_task_pr_opened" if is_pr_opened else event_type
        enqueue_outbox_event(
            workspace_id,
            event_type,
            entity_type="task",
            entity_id=task_id,
            actor_user_id=actor_user_id,
            payload={"task_id": str(task_id), **(payload or {})},
            idempotency_key=f"{prefix}:{task_id}:{ts_key}",
            db=client,
        )
    except Exception as exc:
        logger.warning("emit_ai_execution_event failed cleanly: %s", exc)


def _check_all_meeting_tasks_completed(
    client: Any,
    workspace_id: str,
    meeting_id: str | None,
    actor_user_id: UUID | str | None,
    ts_key: str,
) -> None:
    if not meeting_id:
        return
    try:
        rows = (
            client.table("tasks")
            .select("id, status")
            .eq("workspace_id", workspace_id)
            .eq("meeting_id", meeting_id)
            .execute()
            .data
        )
        if not isinstance(rows, list) or not rows:
            return
        if all(isinstance(r, dict) and r.get("status") == "done" for r in rows):
            enqueue_outbox_event(
                workspace_id,
                "all_meeting_tasks_completed",
                entity_type="meeting",
                entity_id=meeting_id,
                actor_user_id=actor_user_id,
                payload={"meeting_id": meeting_id, "task_count": len(rows)},
                idempotency_key=f"all_meeting_tasks_completed:{meeting_id}:{ts_key}",
                db=client,
            )
    except Exception as exc:
        logger.debug("Meeting completion check skipped: %s", exc)


def transition_task_status(
    workspace_id: UUID | str,
    task_id: UUID | str,
    new_status: str,
    *,
    actor_user_id: UUID | str | None = None,
    actor_role: str | None = None,
    require_assignee_or_organiser: bool = False,
    blocker_reason: str | None = None,
    db: Any | None = None,
) -> dict[str, Any]:
    """Single authoritative task status transition + dependency cascade + Slack outbox enqueue."""
    client = db or get_supabase_client()
    ws_id = str(workspace_id)
    t_id = str(task_id)

    target_resp = (
        client.table("tasks")
        .select(
            "id, workspace_id, meeting_id, title, status, blocked_by, "
            "execution_type, github_repository_id, github_pr_url, agent_run_status"
        )
        .eq("id", t_id)
        .eq("workspace_id", ws_id)
        .execute()
    )
    target_rows = target_resp.data if isinstance(target_resp.data, list) else []
    if not target_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found in this workspace",
        )
    target_task = target_rows[0]
    previous_status = target_task.get("status", "todo")

    if require_assignee_or_organiser and actor_user_id is not None:
        uid_str = str(actor_user_id)
        is_org = actor_role in ORGANISER_ROLES
        is_assignee = False
        if not is_org:
            assign_rows = (
                client.table("task_assignees")
                .select("user_id")
                .eq("task_id", t_id)
                .eq("user_id", uid_str)
                .execute()
                .data
            )
            is_assignee = isinstance(assign_rows, list) and len(assign_rows) > 0
        if not (is_org or is_assignee):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only task assignees or workspace organisers/admins can update this task.",
            )

        # Enforce private meeting visibility before allowing task mutations
        m_id = target_task.get("meeting_id")
        if m_id:
            m_rows = (
                client.table("meetings")
                .select("id, visibility, organiser_id, lifecycle")
                .eq("id", str(m_id))
                .execute()
                .data
            )
            if isinstance(m_rows, list) and m_rows and isinstance(m_rows[0], dict):
                meeting = m_rows[0]
                if meeting.get("lifecycle", "active") != "active":
                    raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found in this workspace")
                is_private = meeting.get("visibility") == "private"
                if is_private and str(meeting.get("organiser_id")) != uid_str and not is_assignee:
                    parts = (
                        client.table("meeting_participants")
                        .select("id")
                        .eq("meeting_id", str(m_id))
                        .eq("user_id", uid_str)
                        .execute()
                        .data
                    )
                    if not (isinstance(parts, list) and parts):
                        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found in this workspace")

    if new_status in ("todo", "in_progress", "done") and target_task.get("blocked_by"):
        prereq_id = target_task.get("blocked_by")
        prereq_resp = client.table("tasks").select("status").eq("id", str(prereq_id)).execute()
        prereq_rows = prereq_resp.data if isinstance(prereq_resp.data, list) else []
        if prereq_rows and prereq_rows[0].get("status") != "done":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot advance task: prerequisite is not completed yet",
            )

    now_iso = datetime.now(UTC).isoformat()
    completed_at = now_iso if new_status == "done" else None
    update_payload = {
        "status": new_status,
        "completed_at": completed_at,
        "updated_at": now_iso,
    }

    try:
        updated_resp = client.table("tasks").update(update_payload).eq("id", t_id).execute()
        if not updated_resp.data:
            raise RuntimeError("Database returned empty record on task update")
        first_row = updated_resp.data[0] if isinstance(updated_resp.data, list) else None
        updated_row = first_row if isinstance(first_row, dict) else {}
    except Exception as exc:
        logger.error("Failed to update task status: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update task status: {exc}",
        ) from exc

    effective_updated_at = updated_row.get("updated_at") or now_iso
    ts_key = _ts_second_key(effective_updated_at)

    unblocked_rows: list[dict[str, Any]] = []
    reblocked_rows: list[dict[str, Any]] = []

    if new_status == "done":
        try:
            unblock_resp = (
                client.table("tasks")
                .update({"status": "todo", "updated_at": now_iso})
                .eq("workspace_id", ws_id)
                .eq("blocked_by", t_id)
                .eq("status", "blocked")
                .execute()
            )
            if isinstance(unblock_resp.data, list):
                unblocked_rows = [r for r in unblock_resp.data if isinstance(r, dict)]
        except Exception as exc:
            logger.warning("Downstream unblock warning: %s", exc)
    elif previous_status == "done" and new_status != "done":
        try:
            reblock_resp = (
                client.table("tasks")
                .update({"status": "blocked", "updated_at": now_iso})
                .eq("workspace_id", ws_id)
                .eq("blocked_by", t_id)
                .neq("status", "blocked")
                .execute()
            )
            if isinstance(reblock_resp.data, list):
                reblocked_rows = [r for r in reblock_resp.data if isinstance(r, dict)]
        except Exception as exc:
            logger.warning("Downstream reblock warning: %s", exc)

    # Emit Slack outbox events (idempotent with Postgres triggers).
    if previous_status != new_status and workspace_has_active_slack(ws_id, db=client):
        event_name: str | None = None
        if new_status == "in_progress":
            event_name = "task_started"
        elif new_status == "done":
            event_name = "ai_task_completed" if target_task.get("execution_type") == "agent" else "human_task_completed"
        elif new_status == "blocked":
            event_name = "task_blocked"
        elif previous_status == "done":
            event_name = "task_reopened"

        if event_name:
            enqueue_outbox_event(
                ws_id,
                event_name,
                entity_type="task",
                entity_id=t_id,
                actor_user_id=actor_user_id,
                payload={
                    "task_id": t_id,
                    "meeting_id": target_task.get("meeting_id"),
                    "title": target_task.get("title"),
                    "status": new_status,
                    "previous_status": previous_status,
                    "execution_type": target_task.get("execution_type") or "human",
                    "blocked_by": target_task.get("blocked_by"),
                    "github_pr_url": target_task.get("github_pr_url"),
                    "blocker_reason": blocker_reason,
                },
                idempotency_key=f"{event_name}:{t_id}:{ts_key}",
                db=client,
            )

        for dep in unblocked_rows:
            dep_id = str(dep.get("id") or "")
            if not dep_id:
                continue
            dep_ts = _ts_second_key(dep.get("updated_at") or now_iso)
            enqueue_outbox_event(
                ws_id,
                "dependency_resolved",
                entity_type="task",
                entity_id=dep_id,
                actor_user_id=actor_user_id,
                payload={
                    "task_id": dep_id,
                    "prerequisite_task_id": t_id,
                    "prerequisite_title": target_task.get("title"),
                },
                idempotency_key=f"dependency_resolved:{dep_id}:{dep_ts}",
                db=client,
            )

        for reb in reblocked_rows:
            reb_id = str(reb.get("id") or "")
            if not reb_id:
                continue
            reb_ts = _ts_second_key(reb.get("updated_at") or now_iso)
            enqueue_outbox_event(
                ws_id,
                "task_blocked",
                entity_type="task",
                entity_id=reb_id,
                actor_user_id=actor_user_id,
                payload={
                    "task_id": reb_id,
                    "blocked_by": t_id,
                    "blocker_reason": f"Prerequisite '{target_task.get('title')}' was reopened.",
                },
                idempotency_key=f"task_blocked:{reb_id}:{reb_ts}",
                db=client,
            )

        if new_status == "done":
            _check_all_meeting_tasks_completed(
                client,
                ws_id,
                str(target_task["meeting_id"]) if target_task.get("meeting_id") else None,
                actor_user_id,
                ts_key,
            )

    return {
        "id": UUID(t_id),
        "workspace_id": UUID(ws_id),
        "status": new_status,
        "completed_at": completed_at,
        "updated_at": now_iso,
        "unblocked_tasks_count": len(unblocked_rows),
        "reblocked_tasks_count": len(reblocked_rows),
        "task_title": target_task.get("title"),
        "meeting_id": target_task.get("meeting_id"),
    }
