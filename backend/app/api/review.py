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
    """Approve candidate items from meeting extraction.
    
    Allowed roles: admin, organiser.
    
    Processing flow:
    1. Validates each candidate item belongs to this meeting and has review_status='needs_review'.
    2. Validates that any assigned owner is an active member of the workspace.
    3. Atomically updates extracted_items to review_status='approved' with reviewed_by & reviewed_at.
    4. For items of type='action': creates a task row and primary task_assignee row.
    5. Dispatches task assignment email notification in background tasks.
    """
    # 1. Enforce RBAC
    meeting = require_meeting_role(meeting_id, ORGANISER_ROLES, user)
    workspace_id = meeting["workspace_id"]

    client = get_supabase_client()
    if any(item.execution_type == "agent" for item in payload.items):
        _check_private_meeting_access(client, meeting, user)
        if meeting.get("ai_processing") is False:
            raise HTTPException(409, "AI processing is disabled for this meeting.")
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

    # Verify all requested items exist, belong to this meeting, and are in 'needs_review' status
    for item_update in payload.items:
        str_id = str(item_update.id)
        if str_id not in items_by_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Candidate item {str_id} does not exist or does not belong to meeting {meeting_id}"
            )
        db_item = items_by_id[str_id]
        cur_status = db_item.get("review_status")
        if cur_status != "needs_review":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Candidate item {str_id} has status '{cur_status}', expected 'needs_review'"
            )

    # 3. Validate that any assigned owner_user_id is an active workspace member
    candidate_owner_ids: set[str] = set()
    updates = {}
    deadlines = {}
    prerequisites: dict[str, str] = {}
    order: TopologicalSorter[str] = TopologicalSorter()
    for item_update in payload.items:
        if item_update.github_repository_id is not None:
            github.repository_context(UUID(str(workspace_id)), user.id, item_update.github_repository_id)
        dumped = item_update.model_dump(exclude_unset=True)
        candidate_id = str(item_update.id)
        updates[candidate_id] = dumped
        db_item = items_by_id[candidate_id]
        order.add(candidate_id)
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
            final_deadline = (
                to_utc(date.isoformat(), clock.isoformat(timespec="seconds") if clock else None, meeting["timezone"])
                if date else None
            )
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
                client.table("tasks").select("id, extracted_item_id, meeting_id, status")
                .eq("workspace_id", str(workspace_id)).in_(field, external_ids).execute().data or []
            )
            for row in rows:
                if row["meeting_id"] != str(meeting_id):
                    other_meeting = require_meeting_role(UUID(row["meeting_id"]), ORGANISER_ROLES, user)
                    _check_private_meeting_access(client, other_meeting, user)
                prerequisite_tasks[row[field]] = (row["id"], row["status"])
        if any(ref not in prerequisite_tasks for ref in external_ids):
            raise HTTPException(409, "Approve the prerequisite action first or include it in this approval.")

    now_utc_str = datetime.now(UTC).isoformat()
    new_task_ids: list[UUID] = []
    agent_task_ids: list[UUID] = []

    # 4. Create prerequisites first so dependents start in the right board column.
    for str_id in ordered_ids:
        db_item = items_by_id[str_id]
        dumped = updates[str_id]

        final_task = dumped.get("task", db_item.get("task"))
        is_agent = dumped.get("execution_type") == "agent"
        final_owner = None if is_agent else dumped.get("owner_user_id", db_item.get("owner_user_id"))
        final_deadline = deadlines[str_id]
        final_priority = dumped.get("priority", db_item.get("priority") or "normal")

        # Step 4a: Update extracted_items (enforce extracted_review_chk: status + reviewed_by + reviewed_at)
        update_item_payload = {
            "review_status": "approved",
            "reviewed_by": str(user.id),
            "reviewed_at": now_utc_str,
        }
        if "task" in dumped:
            update_item_payload["task"] = dumped["task"]
        if "owner_user_id" in dumped:
            update_item_payload["owner_user_id"] = str(dumped["owner_user_id"]) if dumped["owner_user_id"] else None
        if "deadline_utc" in dumped or "deadline_date" in dumped:
            update_item_payload["deadline_utc"] = final_deadline
            update_item_payload["deadline_timezone"] = meeting["timezone"] if final_deadline else None
        if "blocked_by_id" in dumped:
            ref = prerequisites.get(str_id)
            update_item_payload["rejection_reason"] = f"depends_on:{ref}" if ref else None
        if "priority" in dumped:
            update_item_payload["priority"] = dumped["priority"]

        try:
            client.table("extracted_items").update(update_item_payload).eq("id", str_id).execute()
        except Exception as exc:
            logger.error("Failed to update extracted item %s: %s", str_id, exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to update extracted item: {exc}"
            ) from exc

        # Step 4b: If type == 'action', convert to task
        if db_item.get("type") == "action":
            prereq_task_id, prereq_status = prerequisite_tasks.get(prerequisites.get(str_id), (None, None))

            final_description = dumped.get("description") or db_item.get("source_excerpt") or ""
            task_insert = {
                "workspace_id": str(workspace_id),
                "meeting_id": str(meeting_id),
                "extracted_item_id": str_id,
                "title": (final_task or db_item.get("task") or "Untitled Action")[:500],
                "description": final_description,
                "deadline_utc": final_deadline,
                "priority": final_priority,
                "status": "blocked" if prereq_task_id and prereq_status != "done" else "todo",
                "blocked_by": prereq_task_id,
                "source_excerpt": db_item["source_excerpt"],  # Must match verbatim per validate_task_source trigger
                "created_by": str(user.id),
                "external_owner_label": (
                    "AI Agent" if is_agent
                    else (db_item.get("owner_name") if not final_owner else None)
                ),
            }
            if is_agent:
                task_insert.update(execution_type="agent", agent_run_status="idle")
                if dumped.get("github_repository_id") is not None:
                    task_insert["github_repository_id"] = dumped["github_repository_id"]

            try:
                t_resp = client.table("tasks").insert(task_insert).execute()
                if not t_resp.data:
                    raise RuntimeError("Database returned empty record on task insertion")
                task_record = t_resp.data[0]
                task_id = UUID(str(task_record["id"]))
                new_task_ids.append(task_id)
                if is_agent:
                    agent_task_ids.append(task_id)
                prerequisite_tasks[str_id] = (str(task_id), task_insert["status"])
            except Exception as exc:
                err_str = str(exc).lower()
                if "unique" in err_str or "conflict" in err_str or "extracted_item_id" in err_str:
                    logger.warning("Conflict creating task for extracted item %s: %s", str_id, exc)
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"A task has already been created for candidate item {str_id}"
                    ) from exc
                logger.error("Task creation failed for item %s: %s", str_id, exc)
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Failed to create task for approved action item: {exc}"
                ) from exc

            # If an assigned workspace member is specified, insert into task_assignees
            if final_owner:
                assignee_insert = {
                    "task_id": str(task_id),
                    "user_id": str(final_owner),
                    "is_primary": True,
                }
                try:
                    client.table("task_assignees").insert(assignee_insert).execute()
                except Exception as exc:
                    logger.error("Failed to insert task_assignee for task %s: %s", task_id, exc)
                    raise HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail=f"Failed to assign task: {exc}"
                    ) from exc

    if agent_task_ids:
        from app.api.task_agent import start_automatic_agent_task

        client.table("tasks").update({"agent_run_status": "queued"}).eq(
            "workspace_id", str(workspace_id),
        ).in_("id", [str(task_id) for task_id in agent_task_ids]).eq("agent_run_status", "idle").execute()
        for task_id in agent_task_ids:
            background_tasks.add_task(start_automatic_agent_task, UUID(str(workspace_id)), task_id, user.id)

    # 5. Dispatch task assignment email and Slack meeting/task notifications in background
    if new_task_ids:
        background_tasks.add_task(notify_tasks_assigned, meeting_id, new_task_ids)
    if workspace_has_active_slack(workspace_id, db=client):
        emit_meeting_approved(meeting_id, workspace_id, user.id, new_task_ids, db=client)
        background_tasks.add_task(process_slack_outbox, workspace_id)

    return ApproveResponse(
        approved=len(payload.items),
        task_ids=new_task_ids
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
            client.table("extracted_items").update(reject_update).eq("id", item_id).execute()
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

