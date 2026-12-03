import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.api import meetings
from app.api import task_agent as api
from app.api import tasks as task_board
from app.core.deps import CurrentUser, get_current_user
from app.schemas.chat import ChatResponse, GitHubChatAccess, GitHubChatRepository
from app.schemas.meetings import ManualTaskCreateRequest
from app.services import github_chat
from app.services import task_agent as service
from main import app

WORKSPACE = uuid4()
ACTOR = uuid4()
TASK = {"id": str(uuid4()), "title": "Prepare the delivery notes"}


@pytest.fixture
def route_task(monkeypatch):
    route_model = Mock()
    monkeypatch.setattr(service, "bedrock_is_configured", lambda: True)
    monkeypatch.setattr(service, "reserve_chat_turn", Mock())
    monkeypatch.setattr(service, "create_copilot_model", Mock(return_value=route_model))
    repo = GitHubChatRepository(
        repository_id=10, full_name="team/app", level="read",
        actions=[{"id": "read_repository", "label": "Read", "mode": "read"}],
    )
    access = GitHubChatAccess(configured=True, repositories=[repo])
    monkeypatch.setattr(service, "chat_access", Mock(return_value=access))
    return route_model


@pytest.mark.parametrize(
    ("route", "repo", "answer", "expected"),
    [
        ("chat", None, "Draft delivery notes", "ready_for_review"),
        ("needs_input", None, "Share the source document.", "needs_input"),
        ("github_read", 999, "", "needs_input"),
        ("github_change", 10, "", "needs_input"),
    ],
)
def test_task_router_does_not_touch_github_without_a_valid_repo_and_grant(
    monkeypatch, route_task, route, repo, answer, expected,
):
    route_task.invoke.return_value = service.TaskRoute(route=route, repository_id=repo, answer=answer)
    github_agent = AsyncMock()
    monkeypatch.setattr(service, "run_github_agent", github_agent)
    state, response, repository = asyncio.run(service.work_on_task(WORKSPACE, ACTOR, TASK, "Start task", {}))
    assert state == expected
    assert response.answer
    assert repository is None
    github_agent.assert_not_called()


def test_repo_read_uses_task_conversation_and_disables_change_proposals(monkeypatch, route_task):
    route_task.invoke.return_value = service.TaskRoute(route="github_read", repository_id=10)
    authorization = Mock(return_value={"full_name": "team/app"})
    monkeypatch.setattr(service.github, "authorize_repository", authorization)
    agent = AsyncMock(return_value=ChatResponse(answer="The README explains setup."))
    monkeypatch.setattr(service, "run_github_agent", agent)
    thread = {"messages": [{"role": "user", "content": "Use team/app."}]}

    state, _, repo = asyncio.run(service.work_on_task(WORKSPACE, ACTOR, TASK, "Check the README.", thread))

    assert state == "ready_for_review"
    assert repo == 10
    authorization.assert_called_once_with(WORKSPACE, ACTOR, 10, "read_repository")
    assert agent.call_args.args[5][0].content == "Use team/app."
    assert agent.call_args.kwargs["propose_changes"] is False


def test_thread_access_follows_task_assignment_and_meeting_ai_mode(monkeypatch):
    user = CurrentUser(id=ACTOR, email="assignee@example.test")
    db = Mock()
    task = {"id": TASK["id"], "created_by": str(uuid4()), "execution_type": "agent"}
    db.table.return_value.select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [task]
    monkeypatch.setattr(api, "require_role", Mock())
    visibility = Mock(return_value={"ai_processing": False})
    monkeypatch.setattr(api, "ensure_task_meeting_visible", visibility)

    with pytest.raises(HTTPException) as denied:
        api._get_task(db, WORKSPACE, uuid4(), user)
    assert denied.value.status_code == 404
    visibility.assert_not_called()

    task["created_by"] = str(ACTOR)
    with pytest.raises(HTTPException) as disabled:
        api._get_task(db, WORKSPACE, uuid4(), user)
    assert disabled.value.status_code == 409

    task.update(execution_type="human", created_by=str(uuid4()))
    visibility.return_value = {"ai_processing": True}
    assert api._get_task(db, WORKSPACE, uuid4(), user)[0] is task


def test_run_requires_an_active_source_meeting_consent():
    db = Mock()
    query = db.table.return_value.select.return_value.eq.return_value.eq.return_value
    query.limit.return_value.execute.return_value.data = []
    with pytest.raises(HTTPException) as denied:
        api._check_can_run(db, {"status": "todo", "meeting_id": str(uuid4())})
    assert denied.value.status_code == 409


@pytest.mark.parametrize(
    ("role", "creator_active", "visible", "allowed"),
    [
        ("owner", False, True, True),
        ("admin", False, True, True),
        ("admin", True, True, False),
        ("member", False, True, False),
        ("owner", False, False, False),
    ],
)
def test_recovery_for_departed_delegator_hides_conversation(monkeypatch, role, creator_active, visible, allowed):
    user = CurrentUser(id=ACTOR, email="member@example.test")
    task_id = uuid4()
    meeting_id = uuid4()
    task = {
        "id": str(task_id), "meeting_id": str(meeting_id), "created_by": str(uuid4()),
        "title": "Orphaned task", "execution_type": "agent", "status": "todo",
    }
    tables = {"tasks": Mock(), "workspace_members": Mock()}
    tables["tasks"].select.return_value.eq.return_value.eq.return_value.execute.return_value.data = [task]
    members = tables["workspace_members"].select.return_value.eq.return_value.eq.return_value.limit.return_value
    members.execute.return_value.data = [{"user_id": task["created_by"]}] if creator_active else []
    db = Mock()
    db.table.side_effect = tables.__getitem__
    db.rpc.return_value.execute.return_value.data = True
    monkeypatch.setattr(api, "get_supabase_client", lambda: db)
    monkeypatch.setattr(api, "require_role", Mock(return_value=role))

    def meeting_visibility(*args):
        if not visible:
            raise HTTPException(404, "Meeting not found")
        return {"title": "Sprint planning", "ai_processing": True}

    monkeypatch.setattr(api, "ensure_task_meeting_visible", meeting_visibility)
    thread = Mock(side_effect=AssertionError("Recovery must not load any conversation"))
    monkeypatch.setattr(api, "_thread", thread)
    request = api.AgentManagement(action="reassign", assignee_id=uuid4())
    if allowed:
        response = api.get_agent_thread(WORKSPACE, task_id, user)
        assert response.recovery_only
        assert response.messages == []
        assert response.draft is None
        assert api.manage_agent_task(WORKSPACE, task_id, request, BackgroundTasks(), user) == {
            "action": "reassign",
        }
        assert db.rpc.call_args.args[0] == "task_agent_manage"
        with pytest.raises(HTTPException) as denied:
            api.manage_agent_task(
                WORKSPACE, task_id, api.AgentManagement(action="done"), BackgroundTasks(), user,
            )
        assert denied.value.status_code == 403
    else:
        with pytest.raises(HTTPException) as denied:
            api.manage_agent_task(WORKSPACE, task_id, request, BackgroundTasks(), user)
        assert denied.value.status_code == 404
        db.rpc.assert_not_called()
    thread.assert_not_called()


def test_legacy_start_is_retired_while_task_conversation_is_running(monkeypatch):
    user = CurrentUser(id=ACTOR, email="author@example.test")
    task_id = uuid4()
    task = {
        "id": str(task_id), "meeting_id": str(uuid4()), "execution_type": "agent",
        "title": "Update the documentation", "status": "todo",
    }
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setattr(task_board, "require_role", Mock(return_value="owner"))
    legacy_db = Mock(side_effect=AssertionError("The retired route must not access the task"))
    monkeypatch.setattr(task_board, "get_supabase_client", legacy_db)
    monkeypatch.setattr(api, "get_supabase_client", Mock())
    monkeypatch.setattr(api, "_get_task", Mock(return_value=(task, {"title": "Meeting"})))
    monkeypatch.setattr(api, "_check_can_run", Mock())
    claim = Mock(return_value={"messages": [{"role": "user", "content": "Start"}]})
    monkeypatch.setattr(api, "_claim", claim)
    monkeypatch.setattr(api, "_finish", Mock(return_value={"state": "ready_for_review"}))
    client = TestClient(app)

    async def run_both():
        started = asyncio.Event()
        release = asyncio.Event()

        async def run(*args):
            started.set()
            await release.wait()
            return "ready_for_review", ChatResponse(answer="Ready"), None

        monkeypatch.setattr(api, "work_on_task", run)
        active = asyncio.create_task(api.send_agent_message(WORKSPACE, task_id, api.AgentTurn(message="Start"), user))
        await started.wait()
        try:
            response = await asyncio.to_thread(
                client.post, f"/api/workspaces/{WORKSPACE}/tasks/{task_id}/run-github-agent",
                json={"repository_id": 10},
            )
            assert response.status_code == 410
            assert not active.done()
        finally:
            release.set()
            await active

    asyncio.run(run_both())
    claim.assert_called_once()
    legacy_db.assert_not_called()


def test_interrupted_task_confirmation_releases_task_lease_and_keeps_draft(monkeypatch):
    user = CurrentUser(id=ACTOR, email="author@example.test")
    task_id, draft_id = uuid4(), uuid4()
    task = {
        "id": str(task_id), "meeting_id": str(uuid4()), "execution_type": "agent",
        "title": "Update the documentation", "status": "todo",
    }
    draft = {
        "id": str(draft_id), "task_id": str(task_id), "repository": "team/project",
        "action": "implement_issue", "body": "Update the README",
    }
    thread = {"draft": draft, "repository_id": 10}
    monkeypatch.setattr(api, "get_supabase_client", Mock())
    monkeypatch.setattr(api, "_get_task", Mock(return_value=(task, {"title": "Meeting"})))
    monkeypatch.setattr(api, "_check_can_run", Mock())
    monkeypatch.setattr(api, "_thread", Mock(return_value=thread))
    monkeypatch.setattr(api, "_claim", Mock(return_value=thread))
    confirm = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(api, "confirm_draft", confirm)
    finish = Mock(return_value=thread)
    monkeypatch.setattr(api, "_finish", finish)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(api.confirm_agent_draft(WORKSPACE, task_id, api.AgentConfirmation(draft_id=draft_id), user))
    confirm.assert_awaited_once_with(WORKSPACE, ACTOR, draft_id, task_id=task_id)
    assert finish.call_args.args[4] == "failed"
    assert finish.call_args.args[5].github_draft.id == draft_id


def test_task_router_explains_app_write_permissions_when_repo_grant_is_write(monkeypatch, route_task):
    repo = GitHubChatRepository(
        repository_id=10, full_name="team/app", level="write",
        actions=[{"id": "read_repository", "label": "Read", "mode": "read"}],
    )
    monkeypatch.setattr(
        service, "chat_access", Mock(return_value=GitHubChatAccess(configured=True, repositories=[repo]))
    )
    route_task.invoke.return_value = service.TaskRoute(route="github_change", repository_id=10)
    state, response, repository = asyncio.run(service.work_on_task(WORKSPACE, ACTOR, TASK, "Update README", {}))
    assert state == "needs_input"
    assert repository is None
    assert "Contents: Read & write" in response.answer
    assert "Pull requests: Read & write" in response.answer


@pytest.mark.parametrize("pull_request_access", ["read", "write"])
def test_task_permission_retry_restores_pr_draft_tool(monkeypatch, route_task, pull_request_access):
    context = {
        "repository_id": 10, "installation_id": 42, "full_name": "team/app", "level": "write",
        "denied_actions": [],
        "permissions": {"metadata": "read", "contents": "write", "pull_requests": pull_request_access},
    }
    monkeypatch.setattr(service, "chat_access", github_chat.chat_access)
    monkeypatch.setattr(service.github, "configured", lambda: True)
    monkeypatch.setattr(service.github, "rpc", Mock(return_value=[context]))
    monkeypatch.setattr(service.github, "repository_context", Mock(return_value=context))
    read_token = AsyncMock(return_value="read-token")
    monkeypatch.setattr(service.github, "read_installation_token", read_token)
    request = AsyncMock(side_effect=AssertionError("Drafting must not write to GitHub"))
    monkeypatch.setattr(service.github, "request", request)
    monkeypatch.setattr(github_chat, "repository_details", AsyncMock(return_value={"full_name": "team/app"}))
    monkeypatch.setattr(github_chat, "fetch_repository_overview", AsyncMock(return_value="README.md"))
    monkeypatch.setattr(github_chat, "execute_github_tool", AsyncMock(return_value="# README\n"))
    monkeypatch.setattr(github_chat, "MAX_AGENT_STEPS", 2)
    db = Mock()
    drafts = db.table.return_value.insert
    drafts.return_value.execute.return_value.data = [{"id": str(uuid4())}]
    monkeypatch.setattr(github_chat, "get_supabase_client", lambda: db)

    tools_by_step = []

    def agent_step(_messages, tools):
        tools_by_step.append({tool.name for tool in tools})
        if len(tools_by_step) == 1:
            return AIMessage(content="", tool_calls=[{
                "id": "read", "name": "read_file", "args": {"path": "README.md"},
            }])
        return AIMessage(content="", tool_calls=[{
            "id": "draft", "name": "propose_implement_issue", "args": {
                "branch_name": "docs/readme", "pr_title": "Update README",
                "changes": [{"path": "README.md", "content": "# README\n\nSetup instructions"}],
            },
        }])

    monkeypatch.setattr(github_chat, "invoke_github_agent_step", agent_step)
    route_task.invoke.return_value = service.TaskRoute(route="github_read", repository_id=10)
    thread = {"repository_id": 10, "messages": [
        {"role": "user", "content": "Update the README with setup instructions."},
        {"role": "assistant", "content": "My tools can only read the repository."},
    ]}
    state, response, repository = asyncio.run(service.work_on_task(
        WORKSPACE, ACTOR, TASK, "Check again, i ve given permissions", thread,
    ))

    request.assert_not_called()
    if pull_request_access == "read":
        assert state == "needs_input" and repository is None
        assert "Pull requests: Read & write" in response.answer
        assert not tools_by_step
        read_token.assert_not_called()
        drafts.assert_not_called()
    else:
        assert state == "drafted" and repository == 10
        assert response.github_draft is not None
        assert "propose_implement_issue" in tools_by_step[0]
        assert tools_by_step[1] == {"propose_implement_issue"}
        read_token.assert_awaited_once_with(42, 10, context)
        assert drafts.call_args.args[0]["task_id"] == TASK["id"]


def test_manual_task_request_rejects_github_repository_on_human_task():
    from app.schemas.meetings import ManualTaskCreateRequest

    with pytest.raises(ValueError):
        ManualTaskCreateRequest(title="Human task", execution_type="human", github_repository_id=55)


@pytest.mark.parametrize(
    ("message", "route", "repo_id"),
    [
        ("Start task", "needs_input", None),
        ("The repository is team/PROJECT", "needs_input", None),
        ("The repo is https://github.com/team/project.git", "github_change", 20),
        ("`team/project`", "needs_input", None),
    ],
)
def test_readme_task_uses_granted_repository_even_when_router_asks(monkeypatch, route_task, message, route, repo_id):
    repo = GitHubChatRepository(
        repository_id=10, full_name="Team/Project", level="write",
        actions=[
            {"id": "read_repository", "label": "Read", "mode": "read"},
            {"id": "create_branch", "label": "Branch", "mode": "write"},
            {"id": "open_pull_request", "label": "Open PR", "mode": "write"},
        ],
    )
    repos = [repo]
    if repo_id:
        repos.append(repo.model_copy(update={"repository_id": 20, "full_name": "Team/Other"}))
    monkeypatch.setattr(
        service, "chat_access", Mock(return_value=GitHubChatAccess(configured=True, repositories=repos)),
    )
    route_task.invoke.return_value = service.TaskRoute(
        route=route, repository_id=repo_id, answer="Which repository should I use?",
    )
    context = Mock(return_value={"full_name": repo.full_name})
    monkeypatch.setattr(service.github, "authorize_repository", context)
    response = ChatResponse(answer="README summary", github_draft={
        "id": str(uuid4()), "task_id": TASK["id"], "action": "implement_issue",
        "repository": repo.full_name, "body": "Append the requested text",
    })
    agent = AsyncMock(return_value=response)
    monkeypatch.setattr(service, "run_github_agent", agent)

    task = {**TASK, "title": "Summarize the README and add a line at the end"}
    state, reply, used_repo = asyncio.run(service.work_on_task(WORKSPACE, ACTOR, task, message, {}))

    assert state == "drafted"
    assert reply.github_draft is not None
    assert used_repo == 10
    context.assert_called_once_with(WORKSPACE, ACTOR, 10, "read_repository")
    assert agent.call_args.kwargs["propose_changes"] is True


def test_ungranted_named_repo_does_not_fall_back_to_a_different_repo(monkeypatch, route_task):
    route_task.invoke.return_value = service.TaskRoute(route="github_read", repository_id=10)
    agent = AsyncMock()
    monkeypatch.setattr(service, "run_github_agent", agent)

    state, reply, repo = asyncio.run(service.work_on_task(
        WORKSPACE, ACTOR, TASK, "Read the README in https://github.com/team/private-project", {},
    ))

    assert state == "needs_input"
    assert "team/private-project" in reply.answer
    assert "member grant" in reply.answer
    assert repo is None
    agent.assert_not_called()


def test_automatic_turn_uses_the_durable_claim_and_existing_task_execution(monkeypatch):
    task_id = uuid4()
    task = {
        "id": str(task_id), "meeting_id": str(uuid4()), "execution_type": "agent",
        "title": "Update the README", "status": "todo",
    }
    db = Mock()
    db.rpc.return_value.execute.return_value.data = True
    monkeypatch.setattr(api, "get_supabase_client", Mock(return_value=db))
    monkeypatch.setattr(api, "_get_task", Mock(return_value=(task, {"title": "Meeting"})))
    monkeypatch.setattr(api, "_check_can_run", Mock())
    monkeypatch.setattr(api, "_thread", Mock(return_value={
        "messages": [{"role": "user", "content": api.START_TASK_MESSAGE}],
    }))
    work = AsyncMock(return_value=("ready_for_review", ChatResponse(answer="Ready"), 10))
    finish = Mock(return_value={"state": "ready_for_review"})
    monkeypatch.setattr(api, "work_on_task", work)
    monkeypatch.setattr(api, "_finish", finish)

    asyncio.run(api.start_automatic_agent_task(WORKSPACE, task_id, ACTOR))

    name, args = db.rpc.call_args.args
    assert name == "task_agent_claim_automatic"
    assert args["p_task"] == str(task_id)
    assert args["p_message"] == api.START_TASK_MESSAGE
    assert work.call_args.args[2:4] == (task, api.START_TASK_MESSAGE)
    assert work.call_args.args[4]["messages"] == []
    assert finish.call_args.args[4] == "ready_for_review"

    db.rpc.return_value.execute.return_value.data = False
    asyncio.run(api.start_automatic_agent_task(WORKSPACE, task_id, ACTOR))
    work.assert_awaited_once()



def test_manual_delegation_queues_agent_and_binds_granted_repository(monkeypatch):
    user = CurrentUser(id=ACTOR, email="author@example.test")
    meeting_id, task_id = uuid4(), uuid4()
    db = Mock()
    insert = db.table.return_value.insert
    insert.return_value.execute.return_value.data = [{
        "id": str(task_id), "workspace_id": str(WORKSPACE), "meeting_id": str(meeting_id),
        "created_by": str(ACTOR), "created_at": "2026-12-03T08:00:00Z",
        "title": "Update the README", "source_excerpt": "Manual task assignment",
        "github_repository_id": 10,
    }]
    monkeypatch.setattr(meetings, "get_supabase_client", Mock(return_value=db))
    monkeypatch.setattr(meetings, "require_meeting_role", Mock(return_value={
        "workspace_id": str(WORKSPACE), "visibility": "workspace", "ai_processing": True,
    }))
    authorize = Mock()
    monkeypatch.setattr(meetings.github, "authorize_repository", authorize)

    background = BackgroundTasks()
    result = meetings.create_manual_task(
        meeting_id,
        ManualTaskCreateRequest(title="Update the README", execution_type="agent", github_repository_id=10),
        background,
        user,
    )

    authorize.assert_called_once_with(WORKSPACE, ACTOR, 10)
    assert result.id == task_id
    assert result.github_repository_id == 10
    assert insert.call_args.args[0]["agent_run_status"] == "queued"
    assert insert.call_args.args[0]["github_repository_id"] == 10
    assert [job.func for job in background.tasks] == [api.start_automatic_agent_task]
    assert background.tasks[0].args == (WORKSPACE, task_id, ACTOR)
