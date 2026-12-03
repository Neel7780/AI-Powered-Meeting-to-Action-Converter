"""Task-scoped conversations and review actions for AI Assistant."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from anyio import CancelScope
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool

from app.core.deps import ADMIN_ROLES, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.schemas.chat import ChatResponse, GitHubChatLink, GitHubDraft
from app.services.email import notify_tasks_assigned
from app.services.github import database_rows
from app.services.github_chat import confirm_draft, ensure_task_meeting_visible
from app.services.task_agent import work_on_task

router = APIRouter()
logger = logging.getLogger(__name__)
PATH = "/{workspace_id}/agent-tasks"
START_TASK_MESSAGE = "Work on this task. Produce the requested deliverable or ask me for the details you need."
TASK_FIELDS = (
    "id,workspace_id,meeting_id,created_by,title,description,status,execution_type,"
    "github_repository_id,source_excerpt,agent_run_status"
)
Prompt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class AgentMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    links: list[GitHubChatLink] = Field(default_factory=list)


class AgentTask(BaseModel):
    id: UUID
    title: str
    description: str | None = None
    meeting_id: UUID
    meeting_title: str
    execution_type: str
    status: str
    agent_state: str
    recovery_only: bool = False


class AgentThread(AgentTask):
    messages: list[AgentMessage] = Field(default_factory=list)
    draft: GitHubDraft | None = None


class AgentTurn(BaseModel):
    message: Prompt


class AgentConfirmation(BaseModel):
    draft_id: UUID


class AgentManagement(BaseModel):
    action: Literal["done", "edit", "reassign", "delete"]
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] | None = None
    description: str | None = Field(default=None, max_length=10000)
    assignee_id: UUID | None = None

    @model_validator(mode="after")
    def validate_action(self):
        if self.action == "edit" and self.title is None:
            raise ValueError("Enter a task title.")
        if self.action == "reassign" and self.assignee_id is None:
            raise ValueError("Choose a workspace member.")
        return self


def _thread(db, task_id: UUID, actor_id: UUID) -> dict:
    rows = (
        db.table("task_agent_threads")
        .select("*")
        .eq("task_id", str(task_id))
        .eq("actor_id", str(actor_id))
        .execute()
        .data
    )
    return rows[0] if rows else {}


def _state(thread: dict) -> str:
    expiry = thread.get("lease_until")
    if expiry and datetime.fromisoformat(expiry) <= datetime.now(UTC):
        return "queued" if thread.get("lease") == thread.get("automatic_lease") and thread.get("lease") else "failed"
    return thread.get("state", "idle")


def _get_task(
    db,
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser,
    *,
    allow_recovery: bool = False,
) -> tuple[dict, dict]:
    role = require_role(workspace_id, WORKSPACE_ROLES, user)
    rows = (
        db.table("tasks")
        .select(TASK_FIELDS)
        .eq("id", str(task_id))
        .eq("workspace_id", str(workspace_id))
        .execute()
        .data
    )
    if not rows:
        raise HTTPException(404, "Task not found.")
    task = rows[0]
    if task["execution_type"] == "agent":
        authorized = task["created_by"] == str(user.id)
        if not authorized and allow_recovery and role in ADMIN_ROLES:
            creator = (
                db.table("workspace_members")
                .select("user_id")
                .eq(
                    "workspace_id",
                    str(workspace_id),
                )
                .eq("user_id", task["created_by"])
                .limit(1)
                .execute()
            )
            if not creator.data:
                task = {**task, "recovery_only": True}
                authorized = True
    else:
        authorized = bool(
            db.table("task_assignees")
            .select("task_id")
            .eq(
                "task_id",
                str(task_id),
            )
            .eq("user_id", str(user.id))
            .execute()
            .data
        )
    if not authorized:
        raise HTTPException(404, "Task not found.")
    meeting = ensure_task_meeting_visible(db, workspace_id, user.id, task)
    if not meeting or (not meeting.get("ai_processing") and not task.get("recovery_only")):
        raise HTTPException(409, "AI processing is disabled for this task's meeting.")
    return task, meeting


def _summary(task: dict, meeting: dict, thread: dict) -> AgentTask:
    state = _state(thread)
    if not task.get("recovery_only") and task.get("agent_run_status") == "queued":
        state = "queued"
    return AgentTask(**task, meeting_title=meeting["title"], agent_state=state)


def _detail(task: dict, meeting: dict, thread: dict) -> AgentThread:
    return AgentThread(
        **_summary(task, meeting, thread).model_dump(),
        messages=thread.get("messages", []),
        draft=thread.get("draft"),
    )


@router.get(PATH, response_model=list[AgentTask])
def list_agent_tasks(workspace_id: UUID, user: CurrentUser = Depends(get_current_user)) -> list[AgentTask]:
    role = require_role(workspace_id, WORKSPACE_ROLES, user)
    db = get_supabase_client()
    uid = str(user.id)
    fields = f"{TASK_FIELDS},meetings!inner(id,title,ai_processing,lifecycle,visibility,organiser_id)"
    workspace = str(workspace_id)
    direct_query = (
        db.table("tasks")
        .select(fields)
        .eq("workspace_id", workspace)
        .eq("execution_type", "agent")
        .eq("meetings.lifecycle", "active")
        .order("id")
    )
    if role in ADMIN_ROLES:
        members = database_rows(
            db.table("workspace_members").select("user_id").eq("workspace_id", workspace).order("user_id")
        )
        active_members = {member["user_id"] for member in members}
        direct = []
        for task in database_rows(direct_query):
            if task["created_by"] == uid:
                if task["meetings"]["ai_processing"]:
                    direct.append(task)
            elif task["created_by"] not in active_members:
                direct.append({**task, "recovery_only": True})
    else:
        direct = database_rows(direct_query.eq("created_by", uid).eq("meetings.ai_processing", True))
    assigned = database_rows(
        db.table("tasks")
        .select(f"{fields},task_assignees!inner(user_id)")
        .eq("workspace_id", workspace)
        .eq("execution_type", "human")
        .eq("task_assignees.user_id", uid)
        .eq("meetings.ai_processing", True)
        .eq("meetings.lifecycle", "active")
        .order("id")
    )
    threads = database_rows(
        db.table("task_agent_threads")
        .select("task_id,state,lease,lease_until,automatic_lease,tasks!inner(workspace_id)")
        .eq("tasks.workspace_id", workspace)
        .eq("actor_id", uid)
        .order("task_id")
    )
    by_task = {thread["task_id"]: thread for thread in threads}
    visible = []
    for task in direct + assigned:
        meeting = task["meetings"]
        # Human assignees already have source meeting access through their assignment.
        if task["execution_type"] == "agent" and meeting["visibility"] == "private":
            try:
                ensure_task_meeting_visible(db, workspace_id, user.id, task)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                continue
        thread = {} if task.get("recovery_only") else by_task.get(task["id"], {})
        visible.append(_summary(task, meeting, thread))
    return visible


@router.get(PATH + "/{task_id}", response_model=AgentThread)
def get_agent_thread(workspace_id: UUID, task_id: UUID, user: CurrentUser = Depends(get_current_user)) -> AgentThread:
    db = get_supabase_client()
    task, meeting = _get_task(db, workspace_id, task_id, user, allow_recovery=True)
    thread = {} if task.get("recovery_only") else _thread(db, task_id, user.id)
    return _detail(task, meeting, thread)


def _check_can_run(db, task: dict) -> None:
    if task["status"] in {"blocked", "done"}:
        raise HTTPException(409, "This task is blocked or already done.")
    consent = (
        db.table("consents")
        .select("id")
        .eq("meeting_id", task["meeting_id"])
        .eq("status", "attested")
        .limit(1)
        .execute()
    )
    if not consent.data:
        raise HTTPException(409, "The source meeting needs active AI consent.")


def _claim(
    db,
    task_id: UUID,
    actor_id: UUID,
    lease: UUID,
    message: str | None,
    *,
    automatic: bool = False,
) -> dict:
    claimed = (
        db.rpc(
            "task_agent_claim_automatic" if automatic else "task_agent_claim",
            {
                "p_task": str(task_id),
                "p_actor": str(actor_id),
                "p_lease": str(lease),
                "p_message": message,
            },
        )
        .execute()
        .data
    )
    if not claimed:
        raise HTTPException(409, "The task changed or the agent is already working on it. Refresh and try again.")
    return _thread(db, task_id, actor_id)


def _finish(
    db,
    task_id: UUID,
    actor_id: UUID,
    lease: UUID,
    state: str,
    response: ChatResponse,
    repository_id: int | None,
    pr_url: str | None = None,
) -> dict:
    finished = (
        db.rpc(
            "task_agent_finish",
            {
                "p_task": str(task_id),
                "p_actor": str(actor_id),
                "p_lease": str(lease),
                "p_state": state,
                "p_message": {
                    "role": "assistant",
                    "content": response.answer,
                    "links": [link.model_dump() for link in response.github_links],
                },
                "p_draft": response.github_draft.model_dump(mode="json") if response.github_draft else None,
                "p_repository": repository_id,
                "p_pr_url": pr_url,
            },
        )
        .execute()
        .data
    )
    if not finished:
        raise HTTPException(409, "This agent run was superseded. Refresh the task conversation.")
    return _thread(db, task_id, actor_id)


@router.post(PATH + "/{task_id}/messages", response_model=AgentThread)
async def send_agent_message(
    workspace_id: UUID,
    task_id: UUID,
    payload: AgentTurn,
    user: CurrentUser = Depends(get_current_user),
) -> AgentThread:
    return await _run_agent_turn(workspace_id, task_id, user, payload.message)


async def start_automatic_agent_task(workspace_id: UUID, task_id: UUID, actor_id: UUID) -> None:
    """Start the first turn after assignment, or resume it after an interrupted worker."""
    try:
        await _run_agent_turn(
            workspace_id,
            task_id,
            CurrentUser(id=actor_id, email=""),
            START_TASK_MESSAGE,
            automatic=True,
        )
    except HTTPException as exc:
        if exc.status_code not in {403, 404, 409}:
            logger.warning("Could not start queued agent task %s (%s)", task_id, exc.status_code)
    except Exception:
        logger.exception("Could not start queued agent task %s", task_id)


async def process_queued_agent_tasks(db) -> None:
    """Recover persisted assignments through the existing maintenance tick."""
    try:
        rows = await run_in_threadpool(lambda: db.rpc("task_agent_pending", {"p_limit": 4}).execute().data)
        await asyncio.gather(
            *(
                start_automatic_agent_task(UUID(row["workspace_id"]), UUID(row["task_id"]), UUID(row["actor_id"]))
                for row in rows or []
            )
        )
    except Exception:
        logger.exception("Failed to process queued agent tasks")


async def _run_agent_turn(
    workspace_id: UUID,
    task_id: UUID,
    user: CurrentUser,
    message: str,
    *,
    automatic: bool = False,
) -> AgentThread:
    db = get_supabase_client()
    task, meeting = await run_in_threadpool(_get_task, db, workspace_id, task_id, user)
    if not automatic:
        await run_in_threadpool(_check_can_run, db, task)
    lease = uuid4()
    thread = await run_in_threadpool(_claim, db, task_id, user.id, lease, message, automatic=automatic)
    thread["messages"] = thread["messages"][:-1]
    try:
        task, meeting = await run_in_threadpool(_get_task, db, workspace_id, task_id, user)
        await run_in_threadpool(_check_can_run, db, task)
        async with asyncio.timeout(180):
            state, reply, repository_id = await work_on_task(workspace_id, user.id, task, message, thread)
    except Exception as exc:
        logger.warning("Agent task %s failed (%s)", task_id, type(exc).__name__)
        message = (
            exc.detail if isinstance(exc, HTTPException) else "The agent could not finish this turn. Please try again."
        )
        state, reply, repository_id = "failed", ChatResponse(answer=message), thread.get("repository_id")
    updated = await run_in_threadpool(
        _finish,
        db,
        task_id,
        user.id,
        lease,
        state,
        reply,
        repository_id or thread.get("repository_id"),
    )
    return _detail(task, meeting, updated)


@router.post(PATH + "/{task_id}/confirm", response_model=AgentThread)
async def confirm_agent_draft(
    workspace_id: UUID,
    task_id: UUID,
    payload: AgentConfirmation,
    user: CurrentUser = Depends(get_current_user),
) -> AgentThread:
    db = get_supabase_client()
    task, meeting = await run_in_threadpool(_get_task, db, workspace_id, task_id, user)
    await run_in_threadpool(_check_can_run, db, task)
    current = await run_in_threadpool(_thread, db, task_id, user.id)
    if (current.get("draft") or {}).get("id") != str(payload.draft_id):
        raise HTTPException(409, "This draft was replaced or already confirmed.")
    lease = uuid4()
    thread = await run_in_threadpool(_claim, db, task_id, user.id, lease, None)
    draft_data = thread.get("draft")
    draft = GitHubDraft.model_validate(draft_data) if draft_data else None
    pr_url = None
    cancellation = None
    try:
        if not draft or draft.id != payload.draft_id or draft.task_id != task_id:
            raise HTTPException(409, "This draft was replaced or already confirmed.")
        task, meeting = await run_in_threadpool(_get_task, db, workspace_id, task_id, user)
        await run_in_threadpool(_check_can_run, db, task)
        reply = await confirm_draft(workspace_id, user.id, draft.id, task_id=task_id)
        pr_url = next((link.url for link in reply.github_links if link.label.startswith("Open PR #")), None)
        state = "pr_opened"
    except asyncio.CancelledError as exc:
        cancellation = exc
        reply = ChatResponse(
            answer="Confirmation was interrupted. Confirm again to check for the pull request.", github_draft=draft
        )
        state = "failed"
    except Exception as exc:
        logger.warning("Agent task %s confirmation failed (%s)", task_id, type(exc).__name__)
        message = (
            exc.detail
            if isinstance(exc, HTTPException)
            else "GitHub did not confirm the result. Check the repository before retrying."
        )
        expired = isinstance(exc, HTTPException) and exc.status_code == 409 and "expired" in str(exc.detail)
        reply = ChatResponse(answer=message, github_draft=None if expired else draft)
        state = "failed"
    with CancelScope(shield=True):
        updated = await run_in_threadpool(
            _finish,
            db,
            task_id,
            user.id,
            lease,
            state,
            reply,
            thread.get("repository_id"),
            pr_url,
        )
    if cancellation is not None:
        raise cancellation
    return _detail(task, meeting, updated)


@router.post(PATH + "/{task_id}/manage")
def manage_agent_task(
    workspace_id: UUID,
    task_id: UUID,
    payload: AgentManagement,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    db = get_supabase_client()
    task, _ = _get_task(db, workspace_id, task_id, user, allow_recovery=True)
    if task["execution_type"] != "agent":
        raise HTTPException(403, "This task is assigned to a workspace member.")
    if task.get("recovery_only") and payload.action not in {"delete", "reassign"}:
        raise HTTPException(403, "Workspace recovery only supports reassignment or deletion.")
    changed = (
        db.rpc(
            "task_agent_manage",
            {
                "p_task": str(task_id),
                "p_actor": str(user.id),
                "p_action": payload.action,
                "p_title": payload.title,
                "p_description": payload.description,
                "p_assignee": str(payload.assignee_id) if payload.assignee_id else None,
            },
        )
        .execute()
        .data
    )
    if not changed:
        raise HTTPException(409, "The task is busy, blocked, or the selected assignee is unavailable.")
    if payload.action == "reassign":
        background_tasks.add_task(notify_tasks_assigned, UUID(task["meeting_id"]), [task_id])
    return {"action": payload.action}
