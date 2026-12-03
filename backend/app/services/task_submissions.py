"""Notification delivery and storage cleanup for task work."""

import logging
from datetime import UTC, datetime, timedelta
from html import escape

from fastapi import HTTPException

from app.core.config import settings
from app.core.deps import ORGANISER_ROLES, CurrentUser
from app.core.supabase import get_supabase_client
from app.services import email

logger = logging.getLogger(__name__)
SUBMISSIONS_BUCKET = "task-submissions"
MAX_EMAIL_ATTEMPTS = 3


def _recipient(db, task, meeting, submitter_id):
    from app.api.meetings import _check_private_meeting_access

    organiser = meeting["organiser_id"]
    members = db.table("workspace_members").select("user_id, role").eq(
        "workspace_id", task["workspace_id"]
    ).in_("role", sorted(ORGANISER_ROLES)).execute().data
    managers = {row["user_id"]: row["role"] for row in members}
    if organiser not in managers:
        organiser_membership = db.table("workspace_members").select("user_id").eq(
            "workspace_id", task["workspace_id"]
        ).eq("user_id", organiser).limit(1).execute().data
        if organiser_membership:
            managers[organiser] = "organiser"

    fallback = sorted(managers, key=lambda user_id: (managers[user_id] not in {"owner", "admin"}, user_id))
    candidates = [user_id for user_id in dict.fromkeys([task["created_by"], organiser, *fallback])
                  if user_id in managers]
    # Prefer notifying another reviewer when a manager submits their own task.
    candidates.sort(key=lambda user_id: user_id == submitter_id)
    if not candidates:
        return None

    profile_ids = list(dict.fromkeys([*candidates, *([submitter_id] if submitter_id else [])]))
    profiles = db.table("profiles").select("id, email, display_name").in_("id", profile_ids).execute().data
    by_user = {profile["id"]: profile for profile in profiles}
    for user_id in candidates:
        address = (by_user.get(user_id, {}).get("email") or "").strip()
        if not address:
            continue
        try:
            _check_private_meeting_access(db, meeting, CurrentUser(id=user_id, email=address))
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            continue
        return address, by_user.get(submitter_id, {}).get("display_name") or "A workspace member"
    return None


def send_submission_email(submission_id: str) -> bool:
    """Claim a due email attempt before sending so workers cannot send it concurrently."""
    try:
        db = get_supabase_client()
        now = datetime.now(UTC)
        rows = (
            db.table("task_submissions").select("task_id, submitted_by, email_attempts, replaces_submission_id")
            .eq("id", submission_id).not_.is_("submitted_at", "null").is_("email_sent_at", "null")
            .lt("email_attempts", MAX_EMAIL_ATTEMPTS).lte("email_next_attempt_at", now.isoformat()).execute().data
        )
        if not rows:
            return False
        item = rows[0]
        attempts = item["email_attempts"]
        claimed = (
            db.table("task_submissions").update({
                "email_attempts": attempts + 1,
                "email_next_attempt_at": (now + timedelta(minutes=10)).isoformat(),
            }).eq("id", submission_id).eq("email_attempts", attempts).is_("email_sent_at", "null").execute().data
        )
        if not claimed:
            return False

        tasks = db.table("tasks").select("title, workspace_id, meeting_id, created_by").eq(
            "id", item["task_id"]
        ).execute().data
        if not tasks:
            return False
        task = tasks[0]
        meetings = db.table("meetings").select("id, visibility, organiser_id").eq(
            "id", task["meeting_id"]
        ).eq("workspace_id", task["workspace_id"]).eq("lifecycle", "active").execute().data
        if not meetings:
            return False
        recipient = _recipient(db, task, meetings[0], item["submitted_by"])
        if not recipient:
            logger.warning("No eligible manager email for task submission %s", submission_id)
            return False
        address, submitter = recipient
        route = (
            f"{settings.APP_URL.rstrip('/')}/meetings/{task['meeting_id']}"
            f"?tab=tasks&submission_task={item['task_id']}"
        )
        action = "updated the submission" if item["replaces_submission_id"] else "submitted work"
        text = f"{submitter} {action} for “{task['title']}”.\n\nReview the submission: {route}"
        email.send_email(
            to=address,
            subject="ActionPulse task submission updated" if item["replaces_submission_id"]
            else "Work submitted for an ActionPulse task",
            text_body=text,
            html_body=(
                f"<p>{escape(submitter)} {action} for <strong>{escape(task['title'])}</strong>.</p>"
                f'<p><a href="{escape(route, quote=True)}">Review submission</a></p>'
            ),
        )
        db.table("task_submissions").update({"email_sent_at": datetime.now(UTC).isoformat()}).eq(
            "id", submission_id
        ).execute()
        return True
    except Exception as exc:
        logger.warning("Submission email attempt failed for %s (%s)", submission_id, type(exc).__name__)
        return False


def process_task_submissions(db) -> int:
    """Retry due emails and remove files queued by deleted or abandoned submissions."""
    count = 0
    try:
        now = datetime.now(UTC)
        due = (
            db.table("task_submissions").select("id").not_.is_("submitted_at", "null")
            .is_("email_sent_at", "null").lt("email_attempts", MAX_EMAIL_ATTEMPTS)
            .lte("email_next_attempt_at", now.isoformat()).order("email_next_attempt_at").limit(10).execute().data
        )
        count = sum(send_submission_email(row["id"]) for row in due)
    except Exception as exc:
        logger.warning("Could not check for pending task submission emails (%s)", type(exc).__name__)

    try:
        now = datetime.now(UTC)
        abandoned = db.table("task_submissions").select("id").is_("submitted_at", "null").lt(
            "created_at", (now - timedelta(hours=24)).isoformat()
        ).limit(50).execute().data
        if abandoned:
            db.table("task_submissions").delete().is_("submitted_at", "null").in_(
                "id", [row["id"] for row in abandoned]
            ).execute()

        due_files = db.table("task_submission_file_cleanup").select("path").lte(
            "remove_after", now.isoformat()
        ).order("remove_after").limit(50).execute().data
        if due_files:
            paths = [row["path"] for row in due_files]
            db.storage.from_(SUBMISSIONS_BUCKET).remove(paths)
            db.table("task_submission_file_cleanup").delete().in_("path", paths).execute()
    except Exception as exc:
        logger.warning("Task submission storage cleanup failed (%s)", type(exc).__name__)
    return count
