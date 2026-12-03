"""Candidate Items Review and Approval API (BE-4).

Endpoints:
- POST /meetings/{meeting_id}/approve: Approve candidate action items, creating tasks & assignees
- POST /meetings/{meeting_id}/reject: Reject candidate items with optional rationale
"""

import logging
from datetime import UTC, datetime
from graphlib import CycleError, TopologicalSorter
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from postgrest.exceptions import APIError

from app.api.meetings import _check_private_meeting_access
from app.core.deps import (
    ORGANISER_ROLES,
    CurrentUser,
    get_current_user,
    require_meeting_role,
)
from app.core.supabase import get_supabase_client
from app.schemas.review import (
    ApproveRequest,
    ApproveResponse,
    RefineRequest,
    RefineResponse,
    RejectRequest,
    RejectResponse,
)
from app.services import github
from app.services.email import notify_tasks_assigned
from app.services.llm.bedrock import llm_is_configured
from app.services.llm.refine import run_refinement
from app.services.slack.events import emit_meeting_approved, workspace_has_active_slack
from app.services.slack.outbox_worker import process_slack_outbox
from app.utils.dates import to_utc

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/meetings/{meeting_id}/approve",
    response_model=ApproveResponse,
    status_code=status.HTTP_200_OK,
    summary="Review gate: approve candidate items and convert actions to tasks"
)
def approve_items(
    meeting_id: UUID,
    payload: ApproveRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user)
) -> ApproveResponse:
    """Publish reviewed actions once, with their assignees, in a single transaction."""
    # 1. Enforce RBAC
    meeting = require_meeting_role(meeting_id, ORGANISER_ROLES, user)
    workspace_id = meeting["workspace_id"]

    client = get_supabase_client()
    _check_private_meeting_access(client, meeting, user)
    requested_ids = [str(item.id) for item in payload.items]
    if len(set(requested_ids)) != len(requested_ids):
        raise HTTPException(422, "Each action can only be approved once per request.")

    # 2. Fetch target candidate items from database
    items_resp = (
        client.table("extracted_items")
        .select("*")
        .eq("meeting_id", str(meeting_id))
        .in_("id", requested_ids)
        .execute()
    )
    items_by_id = {item["id"]: item for item in (items_resp.data or [])}

    # An approved item can appear in a stale tab or in a retried request.
    for item_update in payload.items:
        str_id = str(item_update.id)
        if str_id not in items_by_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Candidate item {str_id} does not exist or does not belong to meeting {meeting_id}"
            )
        db_item = items_by_id[str_id]
        cur_status = db_item.get("review_status")
        if cur_status not in ("needs_review", "approved"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An action has changed since you opened this review."
            )

    # 3. Validate that any assigned owner_user_id is an active workspace member
    candidate_owner_ids: set[str] = set()
    updates = {}
    deadlines = {}
    prerequisites: dict[str, str] = {}
    order: TopologicalSorter[str] = TopologicalSorter()
    for item_update in payload.items:
        candidate_id = str(item_update.id)
        db_item = items_by_id[candidate_id]
        order.add(candidate_id)
        if db_item.get("review_status") == "approved":
            continue
        if item_update.execution_type == "agent" and meeting.get("ai_processing") is False:
            raise HTTPException(409, "AI processing is disabled for this meeting.")
        if item_update.github_repository_id is not None:
            github.repository_context(UUID(str(workspace_id)), user.id, item_update.github_repository_id)
        dumped = item_update.model_dump(exclude_unset=True)
        updates[candidate_id] = dumped
        if db_item.get("type") == "action":
            reason = db_item.get("rejection_reason") or ""
            stored_dependency = reason.removeprefix("depends_on:") if reason.startswith("depends_on:") else None
            raw_prereq = dumped.get("blocked_by_id", stored_dependency)
            if raw_prereq:
                try:
                    prerequisite = str(UUID(str(raw_prereq)))
                except ValueError as exc:
                    raise HTTPException(422, "Invalid prerequisite action.") from exc
                prerequisites[candidate_id] = prerequisite
                if prerequisite in items_by_id:
                    if items_by_id[prerequisite].get("type") != "action":
                        raise HTTPException(422, "A prerequisite must be an action.")
                    order.add(candidate_id, prerequisite)
        final_deadline = dumped.get("deadline_utc", db_item.get("deadline_utc"))
        if "deadline_date" in dumped:
            date = item_update.deadline_date
            clock = item_update.deadline_time
            local_time = clock.isoformat(timespec="seconds") if clock else None
            final_deadline = to_utc(date.isoformat(), local_time, meeting["timezone"]) if date else None
            if date and final_deadline is None:
                raise HTTPException(422, "Invalid deadline for the meeting timezone.")
        deadlines[candidate_id] = final_deadline.isoformat() if isinstance(final_deadline, datetime) else final_deadline
        effective_owner = (
            None if dumped.get("execution_type") == "agent" else dumped.get("owner_user_id", db_item.get("owner_user_id"))
        )
        if effective_owner is not None:
            candidate_owner_ids.add(str(effective_owner))

    if candidate_owner_ids:
        members_resp = (
            client.table("workspace_members")
            .select("user_id")
            .eq("workspace_id", str(workspace_id))
            .in_("user_id", list(candidate_owner_ids))
            .execute()
        )
        active_member_ids = {m["user_id"] for m in (members_resp.data or [])}
        for owner_id in candidate_owner_ids:
            if owner_id not in active_member_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Assignee {owner_id} is not an active member of this workspace"
                )

    try:
        ordered_ids = list(order.static_order())
    except CycleError as exc:
        raise HTTPException(422, "Task prerequisites cannot form a cycle.") from exc

    # Resolve already approved prerequisites before making changes. Task IDs and candidate IDs
    # are both valid, but neither may link an action to a meeting the reviewer cannot access.
    external_ids = sorted(set(prerequisites.values()) - items_by_id.keys())
    prerequisite_tasks = {}
    if external_ids:
        for field in ("id", "extracted_item_id"):
            rows = (
                client.table("tasks").select("id, extracted_item_id, meeting_id")
                .eq("workspace_id", str(workspace_id)).in_(field, external_ids).execute().data or []
            )
            for row in rows:
                if row["meeting_id"] != str(meeting_id):
                    other_meeting = require_meeting_role(UUID(row["meeting_id"]), ORGANISER_ROLES, user)
                    _check_private_meeting_access(client, other_meeting, user)
                prerequisite_tasks[row[field]] = row["id"]
        if any(ref not in prerequisite_tasks for ref in external_ids):
            raise HTTPException(409, "Approve the prerequisite action first or include it in this approval.")

    work_items = []
    for candidate_id in ordered_ids:
        db_item = items_by_id[candidate_id]
        work_item: dict = {"id": candidate_id}
        work_items.append(work_item)
        if db_item.get("review_status") == "approved":
            continue

        dumped = updates[candidate_id]
        is_agent = dumped.get("execution_type") == "agent"
        final_owner = None if is_agent else dumped.get("owner_user_id", db_item.get("owner_user_id"))
        final_deadline = deadlines[candidate_id]
        prerequisite = prerequisites.get(candidate_id)
        changes = {"owner_user_id": str(final_owner) if final_owner else None}
        if "task" in dumped and dumped["task"] is not None:
            if db_item["type"] == "action" and not dumped["task"].strip():
                raise HTTPException(422, "An action needs a title before it can be approved.")
            changes["task"] = dumped["task"]
        if "deadline_utc" in dumped or "deadline_date" in dumped:
            changes["deadline_utc"] = final_deadline
            changes["deadline_timezone"] = meeting["timezone"] if final_deadline else None
        if "blocked_by_id" in dumped:
            changes["rejection_reason"] = f"depends_on:{prerequisite}" if prerequisite else None
        if dumped.get("priority") is not None:
            changes["priority"] = dumped["priority"]
        work_item["changes"] = changes

        if db_item["type"] == "action":
            external_owner = db_item.get("owner_name") if not final_owner else None
            work_item["task"] = {
                "workspace_id": str(workspace_id),
                "title": (changes.get("task") or db_item.get("task") or "Untitled Action")[:500].strip(),
                "description": dumped.get("description") or db_item.get("source_excerpt") or "",
                "external_owner_label": "AI Agent" if is_agent else external_owner,
                "execution_type": "agent" if is_agent else "human",
                "agent_run_status": "queued" if is_agent else None,
                "github_repository_id": dumped.get("github_repository_id") if is_agent else None,
            }
            if prerequisite:
                if prerequisite in items_by_id:
                    work_item["prerequisite_candidate_id"] = prerequisite
                else:
                    work_item["prerequisite_task_id"] = prerequisite_tasks[prerequisite]

    try:
        result = client.rpc("service_approve_meeting_items", {
            "p_meeting_id": str(meeting_id), "p_actor_id": str(user.id), "p_items": work_items,
        }).execute()
    except APIError as exc:
        if exc.code in ("PT409", "PT422"):
            raise HTTPException(int(exc.code[2:]), exc.message) from exc
        logger.exception("Could not approve meeting actions for %s", meeting_id)
        raise HTTPException(500, "Could not publish the actions. Please try again.") from exc

    tasks = result.data or []
    new_tasks = [row for row in tasks if row["created"]]
    new_task_ids = [UUID(row["task_id"]) for row in new_tasks]
    if any(row["is_agent"] for row in new_tasks):
        from app.api.task_agent import start_automatic_agent_task

        for row in new_tasks:
            if row["is_agent"]:
                background_tasks.add_task(
                    start_automatic_agent_task, UUID(str(workspace_id)), UUID(row["task_id"]), user.id,
                )

    if new_task_ids:
        background_tasks.add_task(notify_tasks_assigned, meeting_id, new_task_ids)
        if workspace_has_active_slack(workspace_id, db=client):
            emit_meeting_approved(meeting_id, workspace_id, user.id, new_task_ids, db=client)
            background_tasks.add_task(process_slack_outbox, workspace_id)

    return ApproveResponse(
        approved=len(payload.items),
        task_ids=[UUID(row["task_id"]) for row in tasks]
    )


@router.post(
    "/meetings/{meeting_id}/reject",
    response_model=RejectResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject candidate extracted items"
)
def reject_items(
    meeting_id: UUID,
    payload: RejectRequest,
    user: CurrentUser = Depends(get_current_user)
) -> RejectResponse:
    """Reject candidate items from meeting extraction with optional reason.
    
    Allowed roles: admin, organiser.
    """
    # 1. Enforce RBAC
    require_meeting_role(meeting_id, ORGANISER_ROLES, user)

    client = get_supabase_client()
    requested_ids = [str(item_id) for item_id in payload.item_ids]

    # 2. Fetch items to verify existence and status
    items_resp = (
        client.table("extracted_items")
        .select("id, review_status")
        .eq("meeting_id", str(meeting_id))
        .in_("id", requested_ids)
        .execute()
    )
    items_by_id = {item["id"]: item for item in (items_resp.data or [])}

    for item_id in requested_ids:
        if item_id not in items_by_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Candidate item {item_id} does not exist or does not belong to meeting {meeting_id}"
            )
        db_item = items_by_id[item_id]
        if db_item.get("review_status") != "needs_review":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Candidate item {item_id} has status '{db_item.get('review_status')}', expected 'needs_review'"
            )

    now_utc_str = datetime.now(UTC).isoformat()
    reject_update = {
        "review_status": "rejected",
        "reviewed_by": str(user.id),
        "reviewed_at": now_utc_str,
        "rejection_reason": payload.reason,
    }

    try:
        for item_id in requested_ids:
            result = client.table("extracted_items").update(reject_update).eq("id", item_id) \
                .eq("review_status", "needs_review").execute()
            if not result.data:
                raise HTTPException(409, "An action has changed since you opened this review.")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Failed to reject items for meeting %s: %s", meeting_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update candidate items to rejected: {exc}"
        ) from exc

    return RejectResponse(rejected=len(payload.item_ids))


@router.post(
    "/meetings/{meeting_id}/refine",
    response_model=RefineResponse,
    status_code=status.HTTP_200_OK,
    summary="Refine pending candidate items using manager feedback while preserving approved tasks"
)
def refine_items(
    meeting_id: UUID,
    payload: RefineRequest,
    user: CurrentUser = Depends(get_current_user),
) -> RefineResponse:
    """Allowed roles: admin, organiser.

    - Approved items remain locked on the taskboard and are never modified or dropped.
    - Only pending (needs_review) items are updated or replaced based on manager feedback.
    """
    meeting = require_meeting_role(meeting_id, ORGANISER_ROLES, user)
    if not meeting.get("ai_processing"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI processing is disabled for this meeting"
        )

    if not llm_is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI provider is not configured"
        )

    clean_feedback = payload.feedback.strip()
    if len(clean_feedback) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Feedback prompt cannot be empty"
        )

    try:
        refined_count = run_refinement(meeting_id=meeting_id, feedback=clean_feedback)
    except ValueError as val_err:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(val_err)) from val_err
    except Exception as exc:
        logger.error("Refinement failed for meeting %s: %s", meeting_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Refinement processing failed: {exc}"
        ) from exc

    return RefineResponse(
        success=True,
        meeting_id=meeting_id,
        refined_count=refined_count,
        message=f"Successfully refined candidate items based on manager feedback ({refined_count} pending items ready for review)."
    )

