"""Internal operational endpoints (BE-2).

Secured endpoints for background maintenance and keep-alive pings.
"""

import hmac
import logging
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.api.task_agent import process_queued_agent_tasks
from app.api.workspaces import (
    CHAT_ATTACHMENTS_BUCKET,
    is_valid_workspace_storage_path,
    remove_storage_paths_with_retry,
)
from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.schemas.workspaces import StorageCleanupItem
from app.services.email import process_all_meeting_notifications, process_deadline_24h_reminders
from app.services.slack.outbox_worker import (
    process_slack_daily_digests,
    process_slack_outbox,
    process_slack_reminders,
)
from app.services.task_submissions import process_task_submissions

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Internal Maintenance"])


class WorkspaceStorageCleanupRetryRequest(BaseModel):
    workspace_id: UUID
    paths: list[StorageCleanupItem] = Field(..., min_length=1)


@router.post("/internal/tick", status_code=status.HTTP_200_OK)
def internal_tick(background_tasks: BackgroundTasks, x_tick_secret: Optional[str] = Header(None, alias="X-Tick-Secret")):
    """Keep-alive tick endpoint triggered by Supabase pg_cron.
    
    1. Authenticates request via X-Tick-Secret header (timing-safe comparison).
    2. Executes a trivial query against Supabase to prevent the free database from pausing.
    3. Keeps Render free web service awake.
    4. Dispatches scheduled pre-meeting reminders, post-meeting transcript nudges, and 24h deadline reminders.
    """
    if not settings.INTERNAL_TICK_SECRET or not x_tick_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or unconfigured tick secret."
        )

    if not hmac.compare_digest(x_tick_secret, settings.INTERNAL_TICK_SECRET):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tick secret."
        )

    # Perform trivial DB ping so Supabase marks database as active
    db_status = "connected"
    db = None
    try:
        db = get_supabase_client()
        # Query 1 row from profiles
        db.table("profiles").select("id").limit(1).execute()
    except Exception as exc:
        logger.warning("internal_tick: Database ping degraded: %s", exc)
        db_status = "degraded"

    if db_status == "connected":
        background_tasks.add_task(process_queued_agent_tasks, db)

    # Process background meeting notifications
    notification_stats = process_all_meeting_notifications()

    slack_stats: dict[str, object] = {}
    if settings.SLACK_INTEGRATION_ENABLED:
        try:
            slack_stats["outbox"] = process_slack_outbox(limit=50)
            slack_stats["reminders"] = process_slack_reminders()
            slack_stats["digests_queued"] = process_slack_daily_digests()
        except Exception as exc:
            logger.warning("internal_tick: Slack background processing error: %s", exc)
            slack_stats["error"] = type(exc).__name__

    return {
        "status": "active",
        "tick": "ok",
        "db": db_status,
        "notifications": notification_stats,
        "task_submission_emails_sent": process_task_submissions(db) if db_status == "connected" else 0,
        "slack": slack_stats,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@router.post("/internal/process-reminders", status_code=status.HTTP_200_OK)
def trigger_meeting_reminders(x_tick_secret: Optional[str] = Header(None, alias="X-Tick-Secret")):
    """Explicitly trigger pre-meeting reminders and post-meeting nudges."""
    if not settings.INTERNAL_TICK_SECRET or not x_tick_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or unconfigured tick secret."
        )

    if not hmac.compare_digest(x_tick_secret, settings.INTERNAL_TICK_SECRET):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tick secret."
        )

    stats = process_all_meeting_notifications()
    return {
        "status": "ok",
        "processed": stats,
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@router.post("/internal/process-deadline-reminders", status_code=status.HTTP_200_OK)
def trigger_deadline_reminders(x_tick_secret: Optional[str] = Header(None, alias="X-Tick-Secret")):
    """Explicitly trigger 24h task deadline reminders."""
    if not settings.INTERNAL_TICK_SECRET or not x_tick_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or unconfigured tick secret."
        )

    if not hmac.compare_digest(x_tick_secret, settings.INTERNAL_TICK_SECRET):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tick secret."
        )

    sent = process_deadline_24h_reminders()
    slack_reminders = {}
    if settings.SLACK_INTEGRATION_ENABLED:
        try:
            slack_reminders = process_slack_reminders()
        except Exception as exc:
            logger.warning("trigger_deadline_reminders: Slack reminder error: %s", exc)
    return {
        "status": "ok",
        "processed": {"deadline_24h_reminders_sent": sent, "slack_reminders": slack_reminders},
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@router.post("/internal/cleanup-workspace-storage", status_code=status.HTTP_200_OK)
def retry_workspace_storage_cleanup(
    payload: WorkspaceStorageCleanupRetryRequest,
    x_tick_secret: Optional[str] = Header(None, alias="X-Tick-Secret"),
):
    """Retry orphaned storage object cleanup for an already-deleted workspace."""
    if not settings.INTERNAL_TICK_SECRET or not x_tick_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or unconfigured tick secret.",
        )

    if not hmac.compare_digest(x_tick_secret, settings.INTERNAL_TICK_SECRET):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid tick secret.",
        )

    ws_id_str = str(payload.workspace_id)
    allowed_buckets = {settings.STORAGE_BUCKET_TRANSCRIPTS, CHAT_ATTACHMENTS_BUCKET}
    bucket_paths: dict[str, list[str]] = {}

    for item in payload.paths:
        if item.bucket not in allowed_buckets:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported storage bucket: {item.bucket}",
            )
        if not is_valid_workspace_storage_path(item.path, ws_id_str):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Storage path must be scoped to the deleted workspace.",
            )
        bucket_paths.setdefault(item.bucket, []).append(item.path)

    supabase = get_supabase_client()
    ws_check = supabase.table("workspaces").select("id").eq("id", ws_id_str).execute()
    if ws_check.data:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace still exists; delete the workspace before retrying storage cleanup.",
        )

    pending = remove_storage_paths_with_retry(supabase, bucket_paths)
    return {
        "workspace_id": ws_id_str,
        "storage_cleanup_ok": len(pending) == 0,
        "pending_storage_paths": [item.model_dump() for item in pending],
    }
