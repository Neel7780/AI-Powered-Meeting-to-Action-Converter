"""Tasks mutation and dependency router (Sprint 2 - Task 6).

Provides authorized backend endpoints for managing task dependencies,
circular dependency validation, and workflow state transitions.
"""

import logging
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.api.meetings import _check_private_meeting_access
from app.core.deps import ORGANISER_ROLES, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.services import github
from app.services.github_chat import ensure_task_meeting_visible
from app.services.slack.events import enqueue_outbox_event, transition_task_status, workspace_has_active_slack
from app.services.slack.outbox_worker import process_slack_outbox, send_kanban_task_slack_dm

logger = logging.getLogger(__name__)

router = APIRouter()


class TaskDependencyUpdateRequest(BaseModel):
    blocked_by: UUID | None = Field(default=None, description="Prerequisite task UUID; null removes dependency")
    execution_type: Literal["human", "agent"] | None = Field(
        default=None, description="Execution routing: human team member or automated AI agent"
    )
    github_repository_id: int | None = Field(
        default=None, gt=0, le=2**53 - 1, description="Optional connected GitHub repository ID for AI agent tasks"
    )


class TaskDependencyUpdateResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    blocked_by: UUID | None
    status: str
    execution_type: str | None = None
    github_repository_id: int | None = None
    updated_at: str


def _load_accessible_task(
    client,
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser,
    *,
    select_fields: str,
) -> tuple[dict, dict]:
    """Fetch a workspace task, verify its active meeting exists, and check private access."""
    target_resp = (
        client.table("tasks")
        .select(select_fields)
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not target_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found in this workspace")
    target_task = target_resp.data[0]
    meeting_resp = (
        client.table("meetings")
        .select("id, visibility, organiser_id")
        .eq("id", target_task["meeting_id"])
        .eq("workspace_id", str(workspace_id))
        .eq("lifecycle", "active")
        .execute()
    )
    if not meeting_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    _check_private_meeting_access(client, meeting_resp.data[0], user)
    return target_task, meeting_resp.data[0]


@router.patch(
    "/{workspace_id}/tasks/{task_id}/dependency",
    response_model=TaskDependencyUpdateResponse,
    status_code=status.HTTP_200_OK,
    summary="Update task prerequisite dependency and execution mode with cycle prevention"
)
def update_task_dependency(
    workspace_id: UUID,
    task_id: UUID,
    payload: TaskDependencyUpdateRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
) -> TaskDependencyUpdateResponse:
    """Update task dependency in the workspace.

    Verifies workspace membership, checks that both tasks belong to the same workspace,
    prevents circular dependency chains, and automatically synchronizes task status:
    - If blocked_by is set to a task not yet 'done', marks this task as 'blocked'.
    - If blocked_by is cleared (or the prerequisite is already 'done'), restores to 'todo' if previously blocked.
    """
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    # 1. Fetch target task
    target_resp = (
        client.table("tasks")
        .select("id, workspace_id, meeting_id, created_by, status, blocked_by, execution_type, github_repository_id")
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not target_resp.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found in this workspace"
        )
    target_task = target_resp.data[0]

    blocked_by_id = payload.blocked_by
    new_status = target_task.get("status", "todo")

    # 2. If a prerequisite is provided, validate it
    if blocked_by_id:
        if blocked_by_id == task_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A task cannot depend on itself"
            )

        prereq_resp = (
            client.table("tasks")
            .select("id, workspace_id, status, blocked_by")
            .eq("id", str(blocked_by_id))
            .eq("workspace_id", str(workspace_id))
            .execute()
        )
        if not prereq_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Prerequisite task not found in this workspace"
            )
        prereq_task = prereq_resp.data[0]

        # Prevent circular dependency (prerequisite depending on target)
        if prereq_task.get("blocked_by") == str(task_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Circular dependency detected: the selected prerequisite already depends on this task"
            )

        # Transitive cycle check
        visited = {str(task_id), str(blocked_by_id)}
        curr_blocked = prereq_task.get("blocked_by")
        while curr_blocked:
            if curr_blocked == str(task_id):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Circular dependency detected across multi-step chain"
                )
            if curr_blocked in visited:
                break
            visited.add(curr_blocked)
            next_t = client.table("tasks").select("blocked_by").eq("id", curr_blocked).execute()
            curr_blocked = next_t.data[0].get("blocked_by") if next_t.data else None

        # Automatic status resolution
        if new_status != "done":
            if prereq_task.get("status") != "done":
                new_status = "blocked"
            elif new_status == "blocked":
                new_status = "todo"
    else:
        # Dependency removed: unblock if previously blocked
        if new_status == "blocked":
            new_status = "todo"

    now_iso = datetime.now(UTC).isoformat()
    update_payload: dict = {
        "blocked_by": str(blocked_by_id) if blocked_by_id else None,
        "status": new_status,
        "updated_at": now_iso,
    }

    effective_execution_type = target_task.get("execution_type") or payload.execution_type
    effective_repo_id = target_task.get("github_repository_id")
    if target_task.get("execution_type") == "agent" and payload.execution_type == "human":
        raise HTTPException(409, "Reassign this task in AI Assistant.")
    if payload.execution_type == "agent" or payload.github_repository_id is not None:
        if effective_execution_type != "agent":
            raise HTTPException(422, "Assign the AI Agent from the meeting assignment form or action item review.")
        if target_task.get("created_by") != str(user.id):
            raise HTTPException(403, "Only the person who assigned the AI Agent can select its repository.")
        meeting = ensure_task_meeting_visible(client, workspace_id, user.id, target_task)
        if not meeting or not meeting.get("ai_processing"):
            raise HTTPException(409, "AI processing is disabled for this task's meeting.")
        if payload.github_repository_id is not None:
            github.repository_context(workspace_id, user.id, payload.github_repository_id)
            update_payload["github_repository_id"] = payload.github_repository_id
            effective_repo_id = payload.github_repository_id

    try:
        updated_resp = client.table("tasks").update(update_payload).eq("id", str(task_id)).execute()
        if not updated_resp.data:
            raise RuntimeError("Database returned empty record on task update")
    except Exception as exc:
        logger.error("Failed to update task dependency: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update task dependency: {exc}"
        ) from exc

    previous_status = target_task.get("status", "todo")
    if previous_status != new_status and workspace_has_active_slack(workspace_id, db=client):
        ts_sec = now_iso[:19] + "Z"
        if new_status == "blocked":
            enqueue_outbox_event(
                workspace_id,
                "task_blocked",
                entity_type="task",
                entity_id=task_id,
                actor_user_id=user.id,
                payload={"task_id": str(task_id), "blocked_by": str(blocked_by_id) if blocked_by_id else None},
                idempotency_key=f"task_blocked:{task_id}:{ts_sec}",
                db=client,
            )
        elif previous_status == "blocked" and new_status == "todo":
            enqueue_outbox_event(
                workspace_id,
                "dependency_resolved",
                entity_type="task",
                entity_id=task_id,
                actor_user_id=user.id,
                payload={"task_id": str(task_id)},
                idempotency_key=f"dependency_resolved:{task_id}:{ts_sec}",
                db=client,
            )
        background_tasks.add_task(process_slack_outbox, workspace_id)

    return TaskDependencyUpdateResponse(
        id=task_id,
        workspace_id=workspace_id,
        blocked_by=blocked_by_id,
        status=new_status,
        execution_type=effective_execution_type,
        github_repository_id=effective_repo_id,
        updated_at=now_iso,
    )


@router.post(
    "/{workspace_id}/tasks/{task_id}/run-github-agent",
    status_code=status.HTTP_410_GONE,
    deprecated=True,
    summary="Retired task GitHub execution endpoint",
)
def run_task_github_agent(
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> None:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    raise HTTPException(410, "Start GitHub work from the task conversation in AI Assistant.")


class TaskStatusUpdateRequest(BaseModel):
    status: Literal["todo", "in_progress", "blocked", "done"] = Field(
        ..., description="New task status"
    )
    blocker_reason: str | None = Field(
        default=None, max_length=500, description="Optional blocker reason when marking task blocked"
    )


class TaskSlackNotifyRequest(BaseModel):
    target: Literal["auto", "assignee", "owner"] = Field(
        default="auto", description="Recipient role to DM on Slack"
    )
    message: str | None = Field(
        default=None, max_length=500, description="Optional custom note included in the Slack DM"
    )


class TaskSlackNotifyResponse(BaseModel):
    sent: bool
    recipients_notified: int
    recipient_names: list[str] = Field(default_factory=list)
    detail: str


class TaskStatusUpdateResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    status: str
    completed_at: str | None = None
    updated_at: str
    unblocked_tasks_count: int = 0
    reblocked_tasks_count: int = 0


def _load_accessible_task(
    client,
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser,
    *,
    select_fields: str,
) -> tuple[dict, dict]:
    """Fetch a workspace task, verify its active meeting exists, and check private access."""
    target_resp = (
        client.table("tasks")
        .select(select_fields)
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not target_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found in this workspace")
    target_task = target_resp.data[0]
    meeting_resp = (
        client.table("meetings")
        .select("id, visibility, organiser_id")
        .eq("id", target_task["meeting_id"])
        .eq("workspace_id", str(workspace_id))
        .eq("lifecycle", "active")
        .execute()
    )
    if not meeting_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    _check_private_meeting_access(client, meeting_resp.data[0], user)
    return target_task, meeting_resp.data[0]


@router.patch(
    "/{workspace_id}/tasks/{task_id}/status",
    response_model=TaskStatusUpdateResponse,
    status_code=status.HTTP_200_OK,
    summary="Update task status with automatic dependency cascading",
)
def update_task_status(
    workspace_id: UUID,
    task_id: UUID,
    payload: TaskStatusUpdateRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
) -> TaskStatusUpdateResponse:
    """Update task status in workspace.

    Allows workspace owners, admins, organisers and task assignees with meeting access.
    Checks prerequisites before advancing and automatically cascades downstream dependencies:
    - If status is 'done', any downstream task blocked_by this task is unblocked to 'todo'.
    - If status moves back from 'done', any downstream task is re-blocked.
    """
    role = require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()
    target_task, _ = _load_accessible_task(
        client,
        workspace_id,
        task_id,
        user,
        select_fields="id, meeting_id, status, blocked_by, execution_type",
    )

    if target_task.get("execution_type") == "agent":
        raise HTTPException(409, "Manage AI-assigned tasks in AI Assistant.")

    if role not in ORGANISER_ROLES:
        assignment = (
            client.table("task_assignees")
            .select("task_id")
            .eq("task_id", str(task_id))
            .eq("user_id", str(user.id))
            .execute()
        )
        if not assignment.data:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only workspace owners, admins, organisers or task assignees can move this task",
            )

    result = transition_task_status(
        workspace_id,
        task_id,
        payload.status,
        actor_user_id=user.id,
        actor_role=role,
        require_assignee_or_organiser=False,
        blocker_reason=(payload.blocker_reason or "").strip() or None,
        db=client,
    )
    if workspace_has_active_slack(workspace_id, db=client):
        background_tasks.add_task(process_slack_outbox, workspace_id)

    return TaskStatusUpdateResponse(
        id=result["id"],
        workspace_id=result["workspace_id"],
        status=result["status"],
        completed_at=result["completed_at"],
        updated_at=result["updated_at"],
        unblocked_tasks_count=result["unblocked_tasks_count"],
        reblocked_tasks_count=result["reblocked_tasks_count"],
    )


@router.post(
    "/{workspace_id}/tasks/{task_id}/slack-notify",
    response_model=TaskSlackNotifyResponse,
    status_code=status.HTTP_200_OK,
    summary="Send a personal Slack DM about a Kanban task",
)
def notify_task_on_slack(
    workspace_id: UUID,
    task_id: UUID,
    payload: TaskSlackNotifyRequest,
    user: CurrentUser = Depends(get_current_user),
) -> TaskSlackNotifyResponse:
    """Allow task assignees, creators, or workspace organisers/admins to send a task Slack DM."""
    role = require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()
    target_task, _ = _load_accessible_task(
        client,
        workspace_id,
        task_id,
        user,
        select_fields="id, meeting_id, created_by",
    )

    if role not in ORGANISER_ROLES and str(target_task.get("created_by") or "") != str(user.id):
        assignment = (
            client.table("task_assignees")
            .select("task_id")
            .eq("task_id", str(task_id))
            .eq("user_id", str(user.id))
            .execute()
        )
        if not assignment.data:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only workspace owners, admins, organisers, creators, or task assignees can notify on Slack",
            )

    res = send_kanban_task_slack_dm(
        workspace_id,
        task_id,
        user.id,
        target=payload.target,
        message=payload.message,
        db=client,
    )
    return TaskSlackNotifyResponse(**res)


# ------------------------------------------------------------------------------
# 2-Way Task Prerequisite Communication (Assignee <-> Manager)
# ------------------------------------------------------------------------------

class TaskCommunicationUser(BaseModel):
    id: UUID
    display_name: str | None = None
    email: str | None = None
    avatar_url: str | None = None


class TaskCommunicationItem(BaseModel):
    id: UUID
    task_id: UUID
    workspace_id: UUID
    sender_id: UUID
    recipient_id: UUID
    message_type: str
    content: str
    suggested_prerequisite_task_id: UUID | None = None
    suggested_prerequisite_task_title: str | None = None
    status: str
    created_at: str
    updated_at: str
    sender: TaskCommunicationUser | None = None
    recipient: TaskCommunicationUser | None = None


class TaskPrerequisiteInquiryRequest(BaseModel):
    content: str = Field(
        ..., min_length=1, max_length=2000, description="Question regarding task prerequisites"
    )


class TaskPrerequisiteReplyRequest(BaseModel):
    content: str = Field(
        ..., min_length=1, max_length=2000, description="Manager answer to prerequisite question"
    )
    suggested_prerequisite_task_id: UUID | None = Field(
        default=None, description="Optional task to immediately link as prerequisite"
    )
    mark_as_resolved: bool = Field(
        default=False, description="Whether this response fully resolves prerequisites"
    )


def _fetch_profile_map(client, user_ids: set[str]) -> dict[str, dict]:
    """Fetch profiles dictionary keyed by user_id string."""
    if not user_ids:
        return {}
    try:
        resp = (
            client.table("profiles")
            .select("id, display_name, email, avatar_url")
            .in_("id", list(user_ids))
            .execute()
        )
        data = getattr(resp, "data", None)
        if not isinstance(data, list):
            return {}
        return {str(p["id"]): p for p in data if isinstance(p, dict) and "id" in p}
    except Exception as exc:
        logger.warning("Could not fetch profiles for communications: %s", exc)
        return {}


@router.get(
    "/{workspace_id}/tasks/{task_id}/communications",
    response_model=list[TaskCommunicationItem],
    status_code=status.HTTP_200_OK,
    summary="List prerequisite communication thread for a specific task",
)
def get_task_communications(
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> list[TaskCommunicationItem]:
    """Retrieve full conversation thread regarding prerequisites for a specific task."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    # Validate task belongs to workspace
    task_resp = (
        client.table("tasks")
        .select("id, workspace_id")
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not task_resp.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found in this workspace",
        )

    # Fetch communication rows
    try:
        comm_resp = (
            client.table("task_communications")
            .select(
                "id, task_id, workspace_id, sender_id, recipient_id, message_type, "
                "content, suggested_prerequisite_task_id, status, created_at, updated_at"
            )
            .eq("task_id", str(task_id))
            .eq("workspace_id", str(workspace_id))
            .order("created_at", desc=False)
            .execute()
        )
        c_data = getattr(comm_resp, "data", None)
        rows = c_data if isinstance(c_data, list) else []
    except Exception as exc:
        logger.error("Failed to query task_communications: %s", exc)
        return []

    if not rows:
        return []

    # Collect profile IDs and prerequisite task IDs for joined names
    user_ids = {str(r["sender_id"]) for r in rows if r.get("sender_id")}.union(
        {str(r["recipient_id"]) for r in rows if r.get("recipient_id")}
    )
    profile_map = _fetch_profile_map(client, user_ids)

    prereq_ids = [r["suggested_prerequisite_task_id"] for r in rows if r.get("suggested_prerequisite_task_id")]
    task_title_map: dict[str, str] = {}
    if prereq_ids:
        try:
            t_resp = (
                client.table("tasks")
                .select("id, title")
                .in_("id", prereq_ids)
                .execute()
            )
            t_data = getattr(t_resp, "data", None)
            if isinstance(t_data, list):
                for t in t_data:
                    if isinstance(t, dict) and "id" in t:
                        task_title_map[str(t["id"])] = t.get("title", "")
        except Exception as exc:
            logger.warning("Could not fetch prerequisite task titles: %s", exc)

    results: list[TaskCommunicationItem] = []
    for r in rows:
        sender_p = profile_map.get(str(r.get("sender_id")))
        recipient_p = profile_map.get(str(r.get("recipient_id")))
        prereq_task_id = r.get("suggested_prerequisite_task_id")

        results.append(
            TaskCommunicationItem(
                id=r["id"],
                task_id=r["task_id"],
                workspace_id=r["workspace_id"],
                sender_id=r["sender_id"],
                recipient_id=r["recipient_id"],
                message_type=r.get("message_type", "inquiry"),
                content=r.get("content", ""),
                suggested_prerequisite_task_id=prereq_task_id,
                suggested_prerequisite_task_title=task_title_map.get(str(prereq_task_id)) if prereq_task_id else None,
                status=r.get("status", "open"),
                created_at=str(r.get("created_at")),
                updated_at=str(r.get("updated_at")),
                sender=TaskCommunicationUser(
                    id=sender_p["id"],
                    display_name=sender_p.get("display_name"),
                    email=sender_p.get("email"),
                    avatar_url=sender_p.get("avatar_url"),
                ) if sender_p else None,
                recipient=TaskCommunicationUser(
                    id=recipient_p["id"],
                    display_name=recipient_p.get("display_name"),
                    email=recipient_p.get("email"),
                    avatar_url=recipient_p.get("avatar_url"),
                ) if recipient_p else None,
            )
        )

    return results


@router.post(
    "/{workspace_id}/tasks/{task_id}/prerequisite-inquiries",
    response_model=TaskCommunicationItem,
    status_code=status.HTTP_201_CREATED,
    summary="Assignee asks Manager about task prerequisites",
)
def create_prerequisite_inquiry(
    workspace_id: UUID,
    task_id: UUID,
    payload: TaskPrerequisiteInquiryRequest,
    user: CurrentUser = Depends(get_current_user),
) -> TaskCommunicationItem:
    """Submit an inquiry from the task assignee to the task creator/manager regarding prerequisites."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    # 1. Fetch task details (including creator / manager)
    task_resp = (
        client.table("tasks")
        .select("id, workspace_id, title, created_by")
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not task_resp.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found in this workspace",
        )
    task_record = task_resp.data[0]
    manager_id = task_record.get("created_by")

    # If task creator is missing, route to a workspace owner, admin, or organiser
    if not manager_id:
        admin_resp = (
            client.table("workspace_members")
            .select("user_id")
            .eq("workspace_id", str(workspace_id))
            .in_("role", sorted(ORGANISER_ROLES))
            .limit(1)
            .execute()
        )
        if admin_resp.data:
            manager_id = admin_resp.data[0]["user_id"]

    if not manager_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No workspace manager or task creator found to receive this inquiry",
        )

    now_iso = datetime.now(UTC).isoformat()
    comm_payload = {
        "task_id": str(task_id),
        "workspace_id": str(workspace_id),
        "sender_id": str(user.id),
        "recipient_id": str(manager_id),
        "message_type": "inquiry",
        "content": payload.content.strip(),
        "status": "open",
        "created_at": now_iso,
        "updated_at": now_iso,
    }

    try:
        inserted_resp = client.table("task_communications").insert(comm_payload).execute()
        if not inserted_resp.data:
            raise RuntimeError("Database returned empty record on inquiry insert")
        inserted_row = inserted_resp.data[0]
    except Exception as exc:
        logger.error("Failed to insert task communication: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to submit prerequisite inquiry: {exc}",
        ) from exc

    # 2. Trigger in-app notification for Manager (zero-budget in-app bell)
    try:
        notif_idemp = f"inq_{inserted_row['id']}_{now_iso}"
        notif_payload = {
            "user_id": str(manager_id),
            "task_id": str(task_id),
            "channel": "in_app",
            "event_type": "task_prerequisite_inquiry",
            "status": "sent",
            "sent_at": now_iso,
            "idempotency_key": notif_idemp,
        }
        client.table("notifications").insert(notif_payload).execute()
    except Exception as notif_exc:
        logger.warning("Notification insert error: %s", notif_exc)

    # Resolve profiles
    profile_map = _fetch_profile_map(client, {str(user.id), str(manager_id)})
    sender_p = profile_map.get(str(user.id))
    recipient_p = profile_map.get(str(manager_id))

    return TaskCommunicationItem(
        id=inserted_row["id"],
        task_id=task_id,
        workspace_id=workspace_id,
        sender_id=user.id,
        recipient_id=UUID(str(manager_id)),
        message_type="inquiry",
        content=inserted_row["content"],
        suggested_prerequisite_task_id=None,
        suggested_prerequisite_task_title=None,
        status="open",
        created_at=inserted_row.get("created_at", now_iso),
        updated_at=inserted_row.get("updated_at", now_iso),
        sender=TaskCommunicationUser(
            id=sender_p["id"],
            display_name=sender_p.get("display_name"),
            email=sender_p.get("email"),
            avatar_url=sender_p.get("avatar_url"),
        ) if sender_p else None,
        recipient=TaskCommunicationUser(
            id=recipient_p["id"],
            display_name=recipient_p.get("display_name"),
            email=recipient_p.get("email"),
            avatar_url=recipient_p.get("avatar_url"),
        ) if recipient_p else None,
    )


@router.post(
    "/{workspace_id}/tasks/{task_id}/prerequisite-replies",
    response_model=TaskCommunicationItem,
    status_code=status.HTTP_201_CREATED,
    summary="Manager replies to Assignee with prerequisite clarifications and optional dependency linkage",
)
def create_prerequisite_reply(
    workspace_id: UUID,
    task_id: UUID,
    payload: TaskPrerequisiteReplyRequest,
    user: CurrentUser = Depends(get_current_user),
) -> TaskCommunicationItem:
    """Submit a reply from the manager to the task assignee, with optional prerequisite linking."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    # 1. Fetch task
    task_resp = (
        client.table("tasks")
        .select("id, workspace_id, title, status, blocked_by, created_by")
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not task_resp.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found in this workspace",
        )
    task_record = task_resp.data[0]

    # 2. Determine Recipient (Assignee):
    # Check latest inquiry sender or primary assignee
    recipient_id: str | None = None
    inquiry_resp = (
        client.table("task_communications")
        .select("sender_id")
        .eq("task_id", str(task_id))
        .eq("message_type", "inquiry")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if inquiry_resp.data:
        recipient_id = str(inquiry_resp.data[0]["sender_id"])
    else:
        # Fall back to task assignee
        assignee_resp = (
            client.table("task_assignees")
            .select("user_id")
            .eq("task_id", str(task_id))
            .limit(1)
            .execute()
        )
        if assignee_resp.data:
            recipient_id = str(assignee_resp.data[0]["user_id"])
        else:
            # Fall back to user or creator
            recipient_id = str(user.id)

    # 3. If manager specified a prerequisite task to link, validate and link it
    prereq_title: str | None = None
    if payload.suggested_prerequisite_task_id:
        prereq_id = payload.suggested_prerequisite_task_id
        if prereq_id == task_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A task cannot depend on itself as a prerequisite",
            )
        p_resp = (
            client.table("tasks")
            .select("id, workspace_id, title, status, blocked_by")
            .eq("id", str(prereq_id))
            .eq("workspace_id", str(workspace_id))
            .execute()
        )
        if not p_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Prerequisite task not found in this workspace",
            )
        prereq_row = p_resp.data[0]
        prereq_title = prereq_row.get("title")

        # Circular dependency validation
        if prereq_row.get("blocked_by") == str(task_id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Circular dependency: prerequisite task already depends on this task",
            )

        # Update task's blocked_by and status
        now_ts = datetime.now(UTC).isoformat()
        new_status = task_record.get("status", "todo")
        if new_status != "done":
            if prereq_row.get("status") != "done":
                new_status = "blocked"
            elif new_status == "blocked":
                new_status = "todo"

        try:
            client.table("tasks").update({
                "blocked_by": str(prereq_id),
                "status": new_status,
                "updated_at": now_ts,
            }).eq("id", str(task_id)).execute()
        except Exception as update_err:
            logger.error("Failed to link prerequisite on reply: %s", update_err)

    # 4. Insert communication record
    status_val = "resolved" if payload.mark_as_resolved else "answered"
    now_iso = datetime.now(UTC).isoformat()
    reply_payload = {
        "task_id": str(task_id),
        "workspace_id": str(workspace_id),
        "sender_id": str(user.id),
        "recipient_id": str(recipient_id),
        "message_type": "reply",
        "content": payload.content.strip(),
        "suggested_prerequisite_task_id": str(payload.suggested_prerequisite_task_id) if payload.suggested_prerequisite_task_id else None,
        "status": status_val,
        "created_at": now_iso,
        "updated_at": now_iso,
    }

    try:
        inserted_resp = client.table("task_communications").insert(reply_payload).execute()
        if not inserted_resp.data:
            raise RuntimeError("Database returned empty record on reply insert")
        inserted_row = inserted_resp.data[0]
    except Exception as exc:
        logger.error("Failed to insert prerequisite reply: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to submit prerequisite reply: {exc}",
        ) from exc

    # 5. Mark previous open inquiries as answered or resolved
    try:
        client.table("task_communications").update({
            "status": status_val,
            "updated_at": now_iso,
        }).eq("task_id", str(task_id)).eq("status", "open").execute()
    except Exception as upd_comm_exc:
        logger.warning("Could not update open inquiry statuses: %s", upd_comm_exc)

    # 6. Trigger in-app notification for the Assignee
    try:
        notif_idemp = f"rep_{inserted_row['id']}_{now_iso}"
        notif_payload = {
            "user_id": str(recipient_id),
            "task_id": str(task_id),
            "channel": "in_app",
            "event_type": "task_prerequisite_reply",
            "status": "sent",
            "sent_at": now_iso,
            "idempotency_key": notif_idemp,
        }
        client.table("notifications").insert(notif_payload).execute()
    except Exception as notif_exc:
        logger.warning("Notification insert error for assignee: %s", notif_exc)

    # Resolve profiles
    profile_map = _fetch_profile_map(client, {str(user.id), str(recipient_id)})
    sender_p = profile_map.get(str(user.id))
    recipient_p = profile_map.get(str(recipient_id))

    return TaskCommunicationItem(
        id=inserted_row["id"],
        task_id=task_id,
        workspace_id=workspace_id,
        sender_id=user.id,
        recipient_id=UUID(str(recipient_id)),
        message_type="reply",
        content=inserted_row["content"],
        suggested_prerequisite_task_id=payload.suggested_prerequisite_task_id,
        suggested_prerequisite_task_title=prereq_title,
        status=status_val,
        created_at=inserted_row.get("created_at", now_iso),
        updated_at=inserted_row.get("updated_at", now_iso),
        sender=TaskCommunicationUser(
            id=sender_p["id"],
            display_name=sender_p.get("display_name"),
            email=sender_p.get("email"),
            avatar_url=sender_p.get("avatar_url"),
        ) if sender_p else None,
        recipient=TaskCommunicationUser(
            id=recipient_p["id"],
            display_name=recipient_p.get("display_name"),
            email=recipient_p.get("email"),
            avatar_url=recipient_p.get("avatar_url"),
        ) if recipient_p else None,
    )


def _load_accessible_task(
    client,
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser,
    *,
    select_fields: str,
) -> tuple[dict, dict]:
    """Fetch a workspace task, verify its active meeting exists, and check private access."""
    target_resp = (
        client.table("tasks")
        .select(select_fields)
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    if not target_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found in this workspace")
    target_task = target_resp.data[0]
    meeting_resp = (
        client.table("meetings")
        .select("id, visibility, organiser_id")
        .eq("id", target_task["meeting_id"])
        .eq("workspace_id", str(workspace_id))
        .eq("lifecycle", "active")
        .execute()
    )
    if not meeting_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    _check_private_meeting_access(client, meeting_resp.data[0], user)
    return target_task, meeting_resp.data[0]


@router.patch(
    "/{workspace_id}/tasks/{task_id}/prerequisite-inquiries/{inquiry_id}/resolve",
    response_model=TaskCommunicationItem,
    status_code=status.HTTP_200_OK,
    summary="Mark a prerequisite inquiry thread as resolved",
)
def resolve_prerequisite_inquiry(
    workspace_id: UUID,
    task_id: UUID,
    inquiry_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> TaskCommunicationItem:
    """Mark a prerequisite communication or entire task thread as resolved."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    now_iso = datetime.now(UTC).isoformat()
    try:
        comm_resp = (
            client.table("task_communications")
            .select(
                "id, task_id, workspace_id, sender_id, recipient_id, message_type, "
                "content, suggested_prerequisite_task_id, status, created_at, updated_at"
            )
            .eq("id", str(inquiry_id))
            .eq("task_id", str(task_id))
            .eq("workspace_id", str(workspace_id))
            .execute()
        )
        if not comm_resp.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Communication record not found",
            )
        row = comm_resp.data[0]
        client.table("task_communications").update({
            "status": "resolved",
            "updated_at": now_iso,
        }).eq("task_id", str(task_id)).eq("workspace_id", str(workspace_id)).execute()
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Failed to resolve communication: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to resolve communication: {exc}",
        ) from exc

    profile_map = _fetch_profile_map(client, {str(row["sender_id"]), str(row["recipient_id"])})
    sender_p = profile_map.get(str(row["sender_id"]))
    recipient_p = profile_map.get(str(row["recipient_id"]))

    return TaskCommunicationItem(
        id=row["id"],
        task_id=task_id,
        workspace_id=workspace_id,
        sender_id=row["sender_id"],
        recipient_id=row["recipient_id"],
        message_type=row.get("message_type", "resolution"),
        content=row.get("content", ""),
        suggested_prerequisite_task_id=row.get("suggested_prerequisite_task_id"),
        suggested_prerequisite_task_title=None,
        status="resolved",
        created_at=str(row.get("created_at")),
        updated_at=now_iso,
        sender=TaskCommunicationUser(
            id=sender_p["id"],
            display_name=sender_p.get("display_name"),
            email=sender_p.get("email"),
            avatar_url=sender_p.get("avatar_url"),
        ) if sender_p else None,
        recipient=TaskCommunicationUser(
            id=recipient_p["id"],
            display_name=recipient_p.get("display_name"),
            email=recipient_p.get("email"),
            avatar_url=recipient_p.get("avatar_url"),
        ) if recipient_p else None,
    )
