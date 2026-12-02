import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api import task_agent as api
from app.core.deps import CurrentUser
from app.schemas.chat import ChatResponse, GitHubChatAccess, GitHubChatRepository
from app.services import task_agent as service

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
