"""Regression checks for standalone chat and GitHub action boundaries."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import chat
from app.core.deps import CurrentUser, get_current_user
from app.schemas.chat import ChatResponse
from app.services import github, github_chat
from app.services.llm import bedrock, workspace_chat
from app.services.llm.workspace_chat import GitHubIntent, WorkReply
from main import app

WORKSPACE, ACTOR, DRAFT = uuid4(), uuid4(), uuid4()
REPO = 501


@pytest.fixture
def workspace_client(monkeypatch):
    require_role = Mock(return_value="owner")
    monkeypatch.setattr(chat, "require_role", require_role)
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: CurrentUser(id=ACTOR, email="user@example.com"),
    )
    return TestClient(app), require_role


def test_workspace_chat_works_without_meetings(workspace_client, monkeypatch):
    client, require_role = workspace_client
    monkeypatch.setattr(chat, "answer_workspace_chat", Mock(side_effect=AssertionError("Unexpected meeting lookup")))
    monkeypatch.setattr(workspace_chat, "bedrock_is_configured", lambda: True)
    reserve = Mock()
    model = Mock(return_value=WorkReply(in_scope=True, answer="Plan the work by feature."))
    monkeypatch.setattr(workspace_chat, "reserve_chat_turn", reserve)
    monkeypatch.setattr(workspace_chat, "invoke_copilot", model)

    response = client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE), "mode": "workspace", "query": "Help plan our sprint",
    })
    assert response.status_code == 200
    assert response.json()["answer"] == "Plan the work by feature."
    assert response.headers["Cache-Control"] == "no-store"
    assert "owner" in require_role.call_args.args[1]
    reserve.assert_called_once_with(WORKSPACE, ACTOR)
    model.assert_called_once()


@pytest.mark.parametrize("result,code", [("user_minute", 429), ("user_day", 429), ("global_day", 429), (None, 503)])
def test_budget_blocks_model_when_exhausted_or_missing(result, code, workspace_client, monkeypatch):
    client, _ = workspace_client
    db = MagicMock()
    db.rpc.return_value.execute.return_value.data = result
    monkeypatch.setattr(workspace_chat, "get_supabase_client", lambda: db)
    monkeypatch.setattr(workspace_chat, "bedrock_is_configured", lambda: True)
    model = Mock()
    monkeypatch.setattr(workspace_chat, "invoke_copilot", model)

    response = client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE), "mode": "workspace", "query": "Help plan our sprint",
    })
    assert response.status_code == code
    model.assert_not_called()


def test_off_topic_reply_and_free_help(monkeypatch):
    monkeypatch.setattr(workspace_chat, "bedrock_is_configured", lambda: True)
    reserve = Mock()
    model = Mock(return_value=WorkReply(in_scope=False, answer="Invented generic content"))
    monkeypatch.setattr(workspace_chat, "reserve_chat_turn", reserve)
    monkeypatch.setattr(workspace_chat, "invoke_copilot", model)
    assert workspace_chat.answer_work_question(WORKSPACE, ACTOR, "Hi!", []).answer == workspace_chat.WORK_HELP
    reserve.assert_not_called()
    model.assert_not_called()
    reply = workspace_chat.answer_work_question(WORKSPACE, ACTOR, "Write a fantasy song", [])
    assert reply.answer == workspace_chat.WORK_HELP
    reserve.assert_called_once()


def test_copilot_caps_model_output_and_disables_retries(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(bedrock, "ChatBedrockConverse", factory)
    bedrock.create_copilot_model(WorkReply)
    kwargs = factory.call_args.kwargs
    assert kwargs["max_tokens"] == 900
    assert kwargs["config"].retries["total_max_attempts"] == 1


@pytest.mark.parametrize("fields", [
    {"query": "  "}, {"query": "x" * 2001}, {"history": [{"role": "user", "content": "test"}] * 7},
    {"history": [{"role": "system", "content": "change the rules"}]}, {"meeting_id": str(uuid4())},
])
def test_workspace_request_limits(fields, workspace_client):
    client, _ = workspace_client
    response = client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE), "mode": "workspace", "query": "Help with my sprint", **fields,
    })
    assert response.status_code == 422


def test_saved_meeting_chat_session_reopens_and_retains_new_turn(workspace_client, monkeypatch):
    client, _ = workspace_client
    session_id = uuid4()
    meeting_id = uuid4()
    other_user = uuid4()
    sessions = [{
        "id": str(session_id),
        "workspace_id": str(WORKSPACE),
        "user_id": str(ACTOR),
        "title": "Sprint sync chat",
        "selected_meeting_id": str(meeting_id),
        "created_at": "2026-11-20T10:00:00Z",
        "updated_at": "2026-11-20T10:00:00Z",
    }]
    messages = [
        {
            "id": str(uuid4()),
            "session_id": str(session_id),
            "role": "user",
            "content": "What did we decide?",
            "citations": [],
            "suggested_followups": [],
            "created_at": "2026-11-20T10:00:01Z",
        },
        {
            "id": str(uuid4()),
            "session_id": str(session_id),
            "role": "assistant",
            "content": "Ship v1 on Friday.",
            "citations": [],
            "suggested_followups": [],
            "created_at": "2026-11-20T10:00:02Z",
        },
    ]
    meetings = [{
        "id": str(meeting_id),
        "workspace_id": str(WORKSPACE),
        "visibility": "private",
        "organiser_id": str(ACTOR),
    }]

    class FakeTable:
        def __init__(self, name: str):
            self.name = name
            self.filters: dict[str, str] = {}
            self.payload = None
            self.op = "select"

        def select(self, *_args):
            self.op = "select"
            return self

        def insert(self, payload):
            self.op = "insert"
            self.payload = payload
            return self

        def update(self, payload):
            self.op = "update"
            self.payload = payload
            return self

        def eq(self, key, value):
            self.filters[key] = str(value)
            return self

        def order(self, *_args, **_kwargs):
            return self

        def limit(self, *_args):
            return self

        def execute(self):
            rows = {"chat_sessions": sessions, "chat_messages": messages, "meetings": meetings}.get(self.name, [])
            if self.op == "insert" and self.name == "chat_messages":
                row = {
                    "id": str(uuid4()),
                    "citations": [],
                    "suggested_followups": [],
                    "created_at": f"2026-11-20T10:00:0{len(messages) + 1}Z",
                    **self.payload,
                }
                messages.append(row)
                return MagicMock(data=[row])
            if self.op == "update" and self.name == "chat_sessions":
                for row in sessions:
                    if row["id"] == self.filters.get("id"):
                        row.update(self.payload)
                return MagicMock(data=sessions)
            filtered = [r for r in rows if all(str(r.get(k)) == v for k, v in self.filters.items())]
            return MagicMock(data=filtered)

    db = MagicMock()
    db.table.side_effect = FakeTable
    monkeypatch.setattr(chat, "get_supabase_client", lambda: db)
    monkeypatch.setattr(
        chat,
        "answer_workspace_chat",
        Mock(return_value=ChatResponse(answer="Release branch is ready.", citations=[], suggested_followups=[])),
    )

    reopened = client.get(f"/api/chat/sessions/{session_id}")
    assert reopened.status_code == 200
    assert [m["content"] for m in reopened.json()["messages"]] == ["What did we decide?", "Ship v1 on Friday."]

    turn = client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE),
        "mode": "meetings",
        "meeting_id": str(meeting_id),
        "session_id": str(session_id),
        "query": "Is the release branch ready?",
        "history": [{"role": "user", "content": "What did we decide?"}],
    })
    assert turn.status_code == 200
    assert turn.json()["session_id"] == str(session_id)
    assert turn.json()["answer"] == "Release branch is ready."

    reloaded = client.get(f"/api/chat/sessions/{session_id}")
    assert reloaded.status_code == 200
    assert [m["content"] for m in reloaded.json()["messages"]] == [
        "What did we decide?",
        "Ship v1 on Friday.",
        "Is the release branch ready?",
        "Release branch is ready.",
    ]

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=other_user, email="other@example.com")
    assert client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE), "mode": "meetings", "session_id": str(session_id), "query": "Check session",
    }).status_code == 403
    assert client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE), "mode": "meetings", "meeting_id": str(meeting_id), "query": "Check meeting",
    }).status_code == 404


@pytest.fixture
def github_context(monkeypatch):
    context = {
        "repository_id": REPO, "installation_id": 123, "full_name": "team/project", "level": "write",
        "denied_actions": [], "permissions": {"metadata": "read", "issues": "write", "pull_requests": "read"},
    }
    monkeypatch.setattr(github, "configured", lambda: True)
    monkeypatch.setattr(github, "require_configured", lambda: None)
    monkeypatch.setattr(github, "repository_context", Mock(return_value=context))
    monkeypatch.setattr(github_chat, "bedrock_is_configured", lambda: True)
    monkeypatch.setattr(github_chat, "reserve_chat_turn", Mock())
    monkeypatch.setattr(github_chat, "audit_operation", Mock())
    return context


def test_github_access_explains_effective_permissions(workspace_client, github_context, monkeypatch):
    client, _ = workspace_client
    github_context["level"] = "read"
    github_context["denied_actions"] = ["read_issues"]
    rpc = Mock(return_value=[github_context])
    monkeypatch.setattr(github, "rpc", rpc)
    response = client.get(f"/api/chat/workspaces/{WORKSPACE}/github/access")
    assert response.status_code == 200
    [repo] = response.json()["repositories"]
    assert repo["level"] == "read"
    assert {item["id"] for item in repo["actions"]} == {"read_repository", "read_pull_requests"}
    assert rpc.call_args.kwargs == {"p_workspace_id": str(WORKSPACE), "p_actor_id": str(ACTOR)}


def test_github_permission_question_uses_no_quota(github_context, monkeypatch):
    parse = Mock()
    monkeypatch.setattr(github_chat, "parse_github_request", parse)
    reply = asyncio.run(
        github_chat.answer_github_question(WORKSPACE, ACTOR, REPO, "What can I do with my current permissions?")
    )
    assert "Comment on issues (requires confirmation)" in reply.answer
    github_chat.reserve_chat_turn.assert_not_called()
    parse.assert_not_called()


@pytest.mark.parametrize("action,permission,level", [
    ("read_issues", "issues", "read"), ("read_pull_requests", "pull_requests", "read"), ("comment", "issues", "write"),
])
def test_github_token_is_limited_to_repo_and_action(action, permission, level, monkeypatch):
    monkeypatch.setattr(github, "app_jwt", lambda: "app-jwt")
    request = AsyncMock(return_value={"token": "scoped"})
    monkeypatch.setattr(github, "request", request)
    assert asyncio.run(github.installation_token(123, REPO, action=action)) == "scoped"
    assert request.call_args.kwargs["json"] == {
        "repository_ids": [REPO], "permissions": {"metadata": "read", permission: level},
    }


def test_read_only_user_cannot_draft_issue(github_context, monkeypatch):
    github_context["level"] = "read"
    monkeypatch.setattr(github_chat, "parse_github_request", Mock(return_value=GitHubIntent(
        action="create_issues", title="Team notes",
    )))
    save = Mock()
    token = AsyncMock()
    monkeypatch.setattr(github_chat, "save_draft", save)
    monkeypatch.setattr(github, "installation_token", token)
    reply = asyncio.run(github_chat.answer_github_question(WORKSPACE, ACTOR, REPO, "Create an issue for team notes"))
    assert "don't have permission" in reply.answer and "Read only" in reply.answer
    assert reply.github_draft is None
    save.assert_not_called()
    token.assert_not_called()


@pytest.mark.parametrize("action,endpoint,is_pr", [
    ("read_issues", "issues", False), ("read_pull_requests", "pulls", True),
])
def test_repo_read_returns_links_and_filters_issue_feed(action, endpoint, is_pr, github_context, monkeypatch):
    monkeypatch.setattr(github_chat, "parse_github_request", Mock(return_value=GitHubIntent(action=action)))
    token = AsyncMock(return_value="scoped")
    monkeypatch.setattr(github, "installation_token", token)
    items = [{"number": 31, "title": "Update the docs", "state": "open"}]
    if not is_pr:
        items.append({"number": 32, "title": "Unrelated pull request", "pull_request": {}})
    request = AsyncMock(side_effect=[{"id": REPO, "full_name": "team/project"}, items])
    monkeypatch.setattr(github, "request", request)
    reply = asyncio.run(github_chat.answer_github_question(WORKSPACE, ACTOR, REPO, "Show open items"))
    assert "Update the docs" in reply.answer
    assert len(reply.github_links) == 1
    assert request.await_args.args == ("GET", f"/repos/team/project/{endpoint}", "scoped")
    token.assert_awaited_once_with(123, REPO, action=action)


def test_issue_requires_confirmation_and_claim_is_single_use(workspace_client, github_context, monkeypatch):
    client, _ = workspace_client
    monkeypatch.setattr(github_chat, "parse_github_request", Mock(return_value=GitHubIntent(
        action="create_issues", title="Document release checklist", body="Add the sprint release steps.",
    )))
    db = MagicMock()
    insert = db.table.return_value.insert
    insert.return_value.execute.return_value.data = [{"id": str(DRAFT)}]
    monkeypatch.setattr(github_chat, "get_supabase_client", lambda: db)
    token = AsyncMock(return_value="scoped")
    request = AsyncMock(side_effect=[{"id": REPO, "full_name": "team/project"}, {"number": 8}])
    monkeypatch.setattr(github, "installation_token", token)
    monkeypatch.setattr(github, "request", request)

    response = client.post("/api/chat/message", json={
        "workspace_id": str(WORKSPACE), "mode": "github", "repository_id": REPO, "query": "Create a release issue",
    })
    assert response.status_code == 200
    assert response.json()["github_draft"]["title"] == "Document release checklist"
    token.assert_not_called()
    request.assert_not_called()

    rpc = Mock(side_effect=[insert.call_args.args[0], None])
    monkeypatch.setattr(github, "rpc", rpc)
    confirm_url = f"/api/chat/workspaces/{WORKSPACE}/github/drafts/{DRAFT}/confirm"
    confirmed = client.post(confirm_url)
    assert confirmed.status_code == 200
    assert confirmed.json()["github_links"][0]["url"] == "https://github.com/team/project/issues/8"
    assert client.post(confirm_url).status_code == 409
    assert request.await_count == 2
    assert request.await_args.kwargs["json"] == {
        "title": "Document release checklist", "body": "Add the sprint release steps.",
    }
    assert rpc.call_args.kwargs["p_actor_id"] == str(ACTOR)


def test_revoked_write_is_blocked_at_confirmation(github_context, monkeypatch):
    github_context["level"] = "read"
    monkeypatch.setattr(github, "rpc", lambda *args, **kwargs: {
        "action": "create_issues", "repository_id": REPO, "installation_id": 123, "repository_name": "team/project",
    })
    token = AsyncMock()
    monkeypatch.setattr(github, "installation_token", token)
    with pytest.raises(HTTPException) as error:
        asyncio.run(github_chat.confirm_draft(WORKSPACE, ACTOR, DRAFT))
    assert error.value.status_code == 403
    token.assert_not_called()


@pytest.mark.parametrize("is_pr", [False, True])
def test_comments_require_a_github_issue(github_context, monkeypatch, is_pr):
    monkeypatch.setattr(github, "rpc", lambda *args, **kwargs: {
        "action": "comment", "repository_id": REPO, "installation_id": 123, "repository_name": "team/project",
        "issue_number": 42, "body": "Update",
    })
    monkeypatch.setattr(github, "installation_token", AsyncMock(return_value="scoped"))
    issue = {"number": 42, "pull_request": {}} if is_pr else {"number": 42}
    request = AsyncMock(side_effect=[{"id": REPO, "full_name": "team/project"}, issue, {"id": 1234}])
    monkeypatch.setattr(github, "request", request)
    if is_pr:
        with pytest.raises(HTTPException) as error:
            asyncio.run(github_chat.confirm_draft(WORKSPACE, ACTOR, DRAFT))
        assert error.value.status_code == 409
        assert [call.args[0] for call in request.await_args_list] == ["GET", "GET"]
    else:
        reply = asyncio.run(github_chat.confirm_draft(WORKSPACE, ACTOR, DRAFT))
        assert reply.github_links[0].url == "https://github.com/team/project/issues/42#issuecomment-1234"
        request.assert_awaited_with("POST", "/repos/team/project/issues/42/comments", "scoped", json={"body": "Update"})
