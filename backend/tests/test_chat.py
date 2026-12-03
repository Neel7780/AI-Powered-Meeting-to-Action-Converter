"""Unit tests for Meeting Chatbot API, Assistant Service, and Workspace Chat Link Preview."""

import socket
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from app.api.chat import get_link_preview, is_safe_url
from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.schemas.chat import ChatResponse
from app.services.llm.chat_assistant import StructuredChatOutput, answer_workspace_chat
from main import app

client = TestClient(app)


def _addrinfo(ip: str, family: int = socket.AF_INET):
    return [(family, socket.SOCK_STREAM, 6, "", (ip, 0))]


# ============================================================
# MEETING CHATBOT API & ASSISTANT SERVICE TESTS
# ============================================================


@pytest.mark.parametrize("allowed, valid_response", [(True, True), (True, False), (False, True)])
def test_bedrock_chat_usage_fallback_and_provider_allowlist(monkeypatch, allowed, valid_response):
    monkeypatch.setattr(settings, "AWS_BEARER_TOKEN_BEDROCK", "test-key")
    monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["bedrock"] if allowed else [])
    db = MagicMock()
    model = MagicMock()
    model.invoke.return_value = {
        "raw": AIMessage(content="", usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}),
        "parsed": StructuredChatOutput(answer="Grounded answer") if valid_response else None,
        "parsing_error": None,
    }
    with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
         patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(
             [{"id": str(uuid4()), "title": "Sprint sync"}], [], [], [],
         )), \
         patch("app.services.llm.chat_assistant._build_context_xml", return_value="<workspace_meetings_data />"), \
         patch("app.services.llm.chat_assistant.reserve_chat_turn") as reserve, \
         patch("app.services.llm.chat_assistant.create_copilot_model", return_value=model) as factory, \
         patch("app.services.llm.chat_assistant._build_fallback_answer", return_value="fallback"):
        response = answer_workspace_chat(uuid4(), uuid4(), "What did we decide?", [])

    if allowed and valid_response:
        assert response.answer == "Grounded answer"
        [run] = db.table.return_value.insert.call_args.args[0]
        assert run["provider"] == "bedrock"
        assert run["model_version"] == settings.BEDROCK_MODEL_ID
        assert run["input_tokens"] == 100 and run["output_tokens"] == 20
        assert run["est_cost_inr"] is None
    else:
        assert response == "fallback"
        db.table.assert_not_called()
    if not allowed:
        factory.assert_not_called()
        reserve.assert_not_called()
    else:
        factory.assert_called_once_with(StructuredChatOutput, include_raw=True)
        reserve.assert_called_once()


def test_chat_message_unauthenticated():
    """Missing or invalid token returns 401 or 403."""
    res = client.post("/api/chat/message", json={
        "workspace_id": str(uuid4()),
        "query": "What did we decide?",
    })
    assert res.status_code in (401, 403)


def test_chat_message_non_member_forbidden():
    """User not in workspace gets 404 (anti-enumeration)."""
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="outsider@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[])  # Not a member

    db.table.side_effect = lambda t: wm_mock if t == "workspace_members" else MagicMock()

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db):
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_id),
                "query": "Which tasks are pending?",
            })
            assert res.status_code == 404
            assert "access denied" in res.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_chat_message_pending_tasks_grounded():
    """Grounded query about pending tasks returns tasks, assignees, and citations."""
    workspace_id = uuid4()
    caller_id = uuid4()
    meeting_id = uuid4()
    task_id = uuid4()

    mock_user = CurrentUser(id=caller_id, email="member@example.com")

    db = MagicMock()

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.neq.return_value = meetings_mock
    meetings_mock.order.return_value = meetings_mock
    meetings_mock.limit.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "title": "Sprint 1 Architecture Review",
        "starts_at": "2026-10-20T10:00:00Z",
        "timezone": "Asia/Kolkata",
        "organiser_id": str(caller_id),
        "visibility": "workspace",
        "status": "ready",
        "lifecycle": "active",
    }])

    tasks_mock = MagicMock()
    tasks_mock.select.return_value = tasks_mock
    tasks_mock.eq.return_value = tasks_mock
    tasks_mock.in_.return_value = tasks_mock
    tasks_mock.order.return_value = tasks_mock
    tasks_mock.execute.return_value = MagicMock(data=[{
        "id": str(task_id),
        "meeting_id": str(meeting_id),
        "title": "Configure Brevo SMTP credentials",
        "description": "Set up Brevo API key in Render environment",
        "deadline_utc": "2026-10-25T18:00:00Z",
        "priority": "high",
        "status": "todo",
        "source_excerpt": "Bharat will configure Brevo credentials by Friday evening.",
        "external_owner_label": None,
        "created_at": "2026-10-20T11:00:00Z",
    }])

    ta_mock = MagicMock()
    ta_mock.select.return_value = ta_mock
    ta_mock.in_.return_value = ta_mock
    ta_mock.execute.return_value = MagicMock(data=[{
        "task_id": str(task_id),
        "user_id": str(caller_id),
        "is_primary": True,
    }])

    profiles_mock = MagicMock()
    profiles_mock.select.return_value = profiles_mock
    profiles_mock.in_.return_value = profiles_mock
    profiles_mock.execute.return_value = MagicMock(data=[{
        "id": str(caller_id),
        "display_name": "Bharat Odedara",
        "email": "bharat@example.com",
    }])

    ei_mock = MagicMock()
    ei_mock.select.return_value = ei_mock
    ei_mock.in_.return_value = ei_mock
    ei_mock.execute.return_value = MagicMock(data=[])

    tr_mock = MagicMock()
    tr_mock.select.return_value = tr_mock
    tr_mock.in_.return_value = tr_mock
    tr_mock.execute.return_value = MagicMock(data=[{
        "id": str(uuid4()),
        "meeting_id": str(meeting_id),
        "canonical_text": "Bharat will configure Brevo credentials by Friday evening.",
    }])

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "meetings":
            return meetings_mock
        if table_name == "tasks":
            return tasks_mock
        if table_name == "task_assignees":
            return ta_mock
        if table_name == "profiles":
            return profiles_mock
        if table_name == "extracted_items":
            return ei_mock
        if table_name == "transcripts":
            return tr_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=False):
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_id),
                "query": "Which tasks are still pending?",
            })
            assert res.status_code == 200
            data = res.json()
            assert "answer" in data
            assert "Configure Brevo SMTP" in data["answer"]
            assert len(data["citations"]) > 0
            assert data["citations"][0]["task_title"] == "Configure Brevo SMTP credentials"
            assert data["meeting_context_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_list_chat_meetings():
    """Lists meetings available for chatbot filter dropdown."""
    workspace_id = uuid4()
    caller_id = uuid4()
    meeting_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="user@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.order.return_value = meetings_mock
    meetings_mock.limit.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "title": "Sprint 1 Retrospective",
        "starts_at": "2026-10-22T14:00:00Z",
        "status": "ready",
    }, {
        "id": str(uuid4()),
        "title": "Hidden meeting",
        "visibility": "private",
        "organiser_id": str(uuid4()),
    }, {
        "id": str(uuid4()),
        "title": "Private meeting I attend",
        "visibility": "private",
        "organiser_id": str(uuid4()),
        "meeting_participants": [{"user_id": str(caller_id)}],
    }])

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "meetings":
            return meetings_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):
            res = client.get(f"/api/chat/workspaces/{workspace_id}/meetings")
            assert res.status_code == 200
            items = res.json()
            assert [item["title"] for item in items] == [
                "Sprint 1 Retrospective", "Private meeting I attend",
            ]
    finally:
        app.dependency_overrides.clear()


def test_chat_owner_role_allowed():
    """Workspace owner role is permitted to query chat and list meetings."""
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="owner@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "owner"}])

    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.neq.return_value = meetings_mock
    meetings_mock.order.return_value = meetings_mock
    meetings_mock.limit.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[])

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "meetings":
            return meetings_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):
            res = client.get(f"/api/chat/workspaces/{workspace_id}/meetings")
            assert res.status_code == 200
            assert res.json() == []  # Empty workspace correctly returns []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("lookup_fails", [False, True])
def test_chat_requires_successful_meeting_access_lookup(lookup_fails):
    """A missing meeting or failed access lookup prevents a chat response."""
    workspace_id = uuid4()
    caller_id = uuid4()
    missing_meeting_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="user@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[])
    if lookup_fails:
        meetings_mock.execute.side_effect = RuntimeError("Meetings lookup unavailable")

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "meetings":
            return meetings_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_id),
                "meeting_id": str(missing_meeting_id),
                "query": "What did we decide?"
            })
            expected = (503, "Could not verify meeting access") if lookup_fails else (404, "Meeting not found")
            assert res.status_code == expected[0]
            assert expected[1] in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()


# ============================================================
# CHAT SESSION HISTORY & PERSISTENCE TESTS
# ============================================================

def test_chat_session_rejected_access_regressions():
    """Verify regressions for rejected access: cross-user, cross-workspace, non-existent, and non-member access."""
    workspace_a = uuid4()
    workspace_b = uuid4()
    user_a = CurrentUser(id=uuid4(), email="user_a@example.com")
    user_b = CurrentUser(id=uuid4(), email="user_b@example.com")
    session_a = uuid4()

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    cs_mock = MagicMock()
    cs_mock.select.return_value = cs_mock
    cs_mock.eq.return_value = cs_mock

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "chat_sessions":
            return cs_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: user_a
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):

            # 1. Non-existent session_id in POST /api/chat/message returns 404
            cs_mock.execute.return_value = MagicMock(data=[])
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_a),
                "query": "What are our deliverables?",
                "session_id": str(session_a),
            })
            assert res.status_code == 404
            assert "Chat session not found" in res.json()["detail"]

            # 2. Session owned by another user (user_b) returns 403 Forbidden
            cs_mock.execute.return_value = MagicMock(data=[{
                "id": str(session_a),
                "workspace_id": str(workspace_a),
                "user_id": str(user_b.id),
                "title": "Other user chat"
            }])
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_a),
                "query": "Can I hijack this session?",
                "session_id": str(session_a),
            })
            assert res.status_code == 403
            assert "Access denied" in res.json()["detail"]

            # 3. Session belongs to a different workspace (workspace_b) returns 403 Forbidden
            cs_mock.execute.return_value = MagicMock(data=[{
                "id": str(session_a),
                "workspace_id": str(workspace_b),
                "user_id": str(user_a.id),
                "title": "Cross-workspace chat"
            }])
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_a),
                "query": "Cross-workspace query?",
                "session_id": str(session_a),
            })
            assert res.status_code == 403
            assert "Access denied" in res.json()["detail"]

            # 4. GET /api/chat/sessions/{session_id} for another user's session returns 403 Forbidden
            cs_mock.execute.return_value = MagicMock(data=[{
                "id": str(session_a),
                "workspace_id": str(workspace_a),
                "user_id": str(user_b.id),
                "title": "Private Chat"
            }])
            res = client.get(f"/api/chat/sessions/{session_a}")
            assert res.status_code == 403
            assert "Access denied" in res.json()["detail"]

            # 5. DELETE /api/chat/sessions/{session_id} for another user's session returns 403 Forbidden
            res = client.delete(f"/api/chat/sessions/{session_a}")
            assert res.status_code == 403
            assert "Access denied" in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_chat_session_authorized_persistence_regressions():
    """Verify regressions for authorized persistence: create session, save turn with citations, get detail, delete."""
    workspace_id = uuid4()
    caller = CurrentUser(id=uuid4(), email="owner@example.com")
    session_id = uuid4()

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "owner"}])

    cs_mock = MagicMock()
    cs_mock.select.return_value = cs_mock
    cs_mock.eq.return_value = cs_mock
    cs_mock.order.return_value = cs_mock
    cs_mock.limit.return_value = cs_mock
    cs_mock.delete.return_value = cs_mock
    cs_mock.update.return_value = cs_mock

    # Initial session row
    cs_mock.execute.return_value = MagicMock(data=[{
        "id": str(session_id),
        "workspace_id": str(workspace_id),
        "user_id": str(caller.id),
        "title": "New Conversation",
        "selected_meeting_id": None,
        "created_at": "2026-11-18T12:00:00Z",
        "updated_at": "2026-11-18T12:00:00Z",
    }])

    cm_mock = MagicMock()
    cm_mock.select.return_value = cm_mock
    cm_mock.eq.return_value = cm_mock
    cm_mock.order.return_value = cm_mock
    cm_mock.insert.return_value = cm_mock
    cm_mock.execute.return_value = MagicMock(data=[{
        "id": str(uuid4()),
        "session_id": str(session_id),
        "role": "user",
        "content": "What did we decide?",
        "citations": [],
        "suggested_followups": [],
        "created_at": "2026-11-18T12:01:00Z"
    }])

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "chat_sessions":
            return cs_mock
        if table_name == "chat_messages":
            return cm_mock
        return MagicMock()

    db.table.side_effect = table_router

    mock_chat_response = ChatResponse(
        answer="The team decided to use PostgreSQL and Docker.",
        citations=[],
        suggested_followups=["Who will setup Docker?"],
        meeting_context_count=2,
    )

    app.dependency_overrides[get_current_user] = lambda: caller
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db), \
             patch("app.api.chat.answer_workspace_chat", return_value=mock_chat_response):

            # 1. POST /api/chat/message with valid session_id persists and returns answer + session_id
            res = client.post("/api/chat/message", json={
                "workspace_id": str(workspace_id),
                "query": "What did we decide?",
                "session_id": str(session_id)
            })
            assert res.status_code == 200
            data = res.json()
            assert data["answer"] == "The team decided to use PostgreSQL and Docker."
            assert data["session_id"] == str(session_id)
            assert cm_mock.insert.call_count >= 2

            # 2. GET /api/chat/sessions/{session_id} returns session and its messages
            res = client.get(f"/api/chat/sessions/{session_id}")
            assert res.status_code == 200
            detail = res.json()
            assert detail["id"] == str(session_id)
            assert len(detail["messages"]) >= 1

            # 3. DELETE /api/chat/sessions/{session_id} successfully deletes
            res = client.delete(f"/api/chat/sessions/{session_id}")
            assert res.status_code == 204
            cs_mock.delete.assert_called()
    finally:
        app.dependency_overrides.clear()


def test_chat_migration_grants_for_service_role_and_authenticated():
    """Regression test: migration must grant table privileges to service_role and authenticated."""
    from pathlib import Path
    migration_path = Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "20261118151500_chat_history_sessions.sql"
    assert migration_path.exists(), f"Migration file missing at {migration_path}"
    content = migration_path.read_text(encoding="utf-8").upper()

    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE PUBLIC.CHAT_SESSIONS TO AUTHENTICATED, SERVICE_ROLE;" in content or \
           ("GRANT SELECT" in content and "CHAT_SESSIONS" in content and "SERVICE_ROLE" in content)
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE PUBLIC.CHAT_MESSAGES TO AUTHENTICATED, SERVICE_ROLE;" in content or \
           ("GRANT SELECT" in content and "CHAT_MESSAGES" in content and "SERVICE_ROLE" in content)


def test_chat_session_creation_failure_returns_500():
    """Regression test: Session creation failure surfaces 500 and does not return fallback fake UUID."""
    workspace_id = uuid4()
    caller = CurrentUser(id=uuid4(), email="member@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    cs_mock = MagicMock()
    cs_mock.insert.return_value.execute.side_effect = Exception("Database connection failed")

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "chat_sessions":
            return cs_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: caller
    try:
        with patch("app.core.supabase.get_supabase_client", return_value=db), \
             patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):

            res = client.post(
                "/api/chat/sessions",
                json={
                    "workspace_id": str(workspace_id),
                    "title": "Should Fail"
                }
            )
            assert res.status_code == 500
            assert "database error" in res.json()["detail"].lower() or "failed" in res.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_chat_session_deletion_failure_returns_500():
    """Regression test: Session deletion failure surfaces 500 instead of reporting 204 success."""
    workspace_id = uuid4()
    caller_id = uuid4()
    caller = CurrentUser(id=caller_id, email="member@example.com")
    session_id = uuid4()

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    cs_mock = MagicMock()
    cs_mock.select.return_value = cs_mock
    cs_mock.eq.return_value = cs_mock
    cs_mock.execute.return_value = MagicMock(data=[{
        "id": str(session_id),
        "workspace_id": str(workspace_id),
        "user_id": str(caller_id)
    }])
    cs_mock.delete.return_value.eq.return_value.execute.side_effect = Exception("DB delete lock error")

    def table_router(table_name: str):
        if table_name == "workspace_members":
            return wm_mock
        if table_name == "chat_sessions":
            return cs_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: caller
    try:
        with patch("app.core.supabase.get_supabase_client", return_value=db), \
             patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):

            res = client.delete(f"/api/chat/sessions/{session_id}")
            assert res.status_code == 500
            assert "database error" in res.json()["detail"].lower() or "failed" in res.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


# ============================================================
# WORKSPACE CHAT LINK PREVIEW & SSRF GUARD TESTS
# ============================================================


def test_is_safe_url_blocks_ssrf():
    assert is_safe_url("http://localhost:8000") is False
    assert is_safe_url("http://127.0.0.1:8000") is False
    assert is_safe_url("http://0.0.0.0") is False
    assert is_safe_url("http://[::1]:8000") is False
    assert is_safe_url("http://192.168.1.1") is False
    assert is_safe_url("http://10.0.0.1") is False
    assert is_safe_url("http://169.254.169.254") is False
    assert is_safe_url("ftp://example.com") is False
    assert is_safe_url("javascript:alert(1)") is False
    assert is_safe_url("not-a-url") is False


def test_is_safe_url_blocks_private_ipv6_and_mixed_dns():
    with patch("socket.getaddrinfo", return_value=_addrinfo("fc00::1", socket.AF_INET6)):
        assert is_safe_url("https://internal6.example") is False

    with patch("socket.getaddrinfo", return_value=_addrinfo("::ffff:127.0.0.1", socket.AF_INET6)):
        assert is_safe_url("https://mapped-loopback.example") is False

    mixed_records = _addrinfo("93.184.216.34") + _addrinfo("10.0.0.5")
    with patch("socket.getaddrinfo", return_value=mixed_records):
        assert is_safe_url("https://rebind.example") is False


def test_is_safe_url_allows_public_ip():
    with patch("socket.getaddrinfo", return_value=_addrinfo("140.82.121.4")):
        assert is_safe_url("https://github.com") is True


def test_get_link_preview_blocks_ssrf():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")
    with pytest.raises(HTTPException) as excinfo:
        get_link_preview(url="http://127.0.0.1:8000/secret", user=mock_user)
    assert excinfo.value.status_code == 400
    assert "private" in excinfo.value.detail.lower()


def test_get_link_preview_disabled_by_default_returns_plain_link():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")
    with patch("socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")):
        data = get_link_preview(url="https://example.com/some/article", user=mock_user)
        assert data.url == "https://example.com/some/article"
        assert data.title is None
        assert data.description is None
        assert data.image is None
        assert data.site_name is None


def test_get_link_preview_blocks_redirect_ssrf():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")

    redirect_resp = MagicMock()
    redirect_resp.status_code = 302
    redirect_resp.headers = {"location": "http://169.254.169.254/latest/meta-data/"}

    def fake_getaddrinfo(host, port):
        if host == "public.example":
            return _addrinfo("93.184.216.34")
        return _addrinfo("169.254.169.254")

    with patch("app.api.chat.ENABLE_RICH_LINK_PREVIEWS", True), \
         patch("socket.getaddrinfo", side_effect=fake_getaddrinfo), \
         patch("httpx.Client.get", return_value=redirect_resp):
        with pytest.raises(HTTPException) as excinfo:
            get_link_preview(url="https://public.example/go", user=mock_user)
        assert excinfo.value.status_code == 400
        assert "redirect" in excinfo.value.detail.lower()


def test_get_link_preview_parses_og_metadata_and_sanitizes_image():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")

    mock_html = """
    <html>
      <head>
        <meta property="og:title" content="ActionPulse - Meeting Converter" />
        <meta property="og:description" content="AI-Powered meeting to action converter." />
        <meta property="og:image" content="https://example.com/logo.png" />
      </head>
      <body>Hello</body>
    </html>
    """

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-type": "text/html"}
    mock_resp.text = mock_html

    with patch("app.api.chat.ENABLE_RICH_LINK_PREVIEWS", True), \
         patch("socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")), \
         patch("httpx.Client.get", return_value=mock_resp):
        data = get_link_preview(url="https://example.com", user=mock_user)
        assert data.title == "ActionPulse - Meeting Converter"
        assert data.description == "AI-Powered meeting to action converter."
        assert data.image == "https://example.com/logo.png"


def test_get_link_preview_strips_unsafe_og_image_scheme():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")

    mock_html = """
    <html>
      <head>
        <meta property="og:title" content="Malicious Card" />
        <meta property="og:image" content="javascript:alert(1)" />
      </head>
    </html>
    """

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-type": "text/html"}
    mock_resp.text = mock_html

    with patch("app.api.chat.ENABLE_RICH_LINK_PREVIEWS", True), \
         patch("socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")), \
         patch("httpx.Client.get", return_value=mock_resp):
        data = get_link_preview(url="https://example.com", user=mock_user)
        assert data.title == "Malicious Card"
        assert data.image is None


def test_get_link_preview_decodes_html_entities():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")

    mock_html = """
    <html>
      <head>
        <meta property="og:title" content="R&amp;D &quot;Sprint&quot; &#39;Notes&#39;" />
        <meta property="og:description" content="Compare A &lt; B &amp; C &gt; D" />
        <meta property="og:site_name" content="Docs &amp; Co" />
        <meta property="og:image" content="https://cdn.example.com/img.png?w=400&amp;h=300" />
      </head>
    </html>
    """

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-type": "text/html"}
    mock_resp.text = mock_html

    with patch("app.api.chat.ENABLE_RICH_LINK_PREVIEWS", True), \
         patch("socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")), \
         patch("httpx.Client.get", return_value=mock_resp):
        data = get_link_preview(url="https://example.com/docs", user=mock_user)
        assert data.title == 'R&D "Sprint" \'Notes\''
        assert data.description == "Compare A < B & C > D"
        assert data.site_name == "Docs & Co"
        assert data.image == "https://cdn.example.com/img.png?w=400&h=300"


def test_get_link_preview_enforces_bounded_response_size():
    mock_user = CurrentUser(id=uuid4(), email="tester@example.com")

    # Generate a payload larger than 64 KB limit
    large_payload = ("<meta property='og:title' content='Bounded Title'>\n" + "x" * 100000).encode("utf-8")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-type": "text/html"}
    mock_resp.iter_bytes.return_value = [large_payload[i:i + 8192] for i in range(0, len(large_payload), 8192)]

    with patch("app.api.chat.ENABLE_RICH_LINK_PREVIEWS", True), \
         patch("socket.getaddrinfo", return_value=_addrinfo("93.184.216.34")), \
         patch("httpx.Client.get", return_value=mock_resp):
        data = get_link_preview(url="https://example.com/huge", user=mock_user)
        assert data.title == "Bounded Title"


# ============================================================
# WORKSPACE CHAT DELETE MESSAGE + STORAGE CLEANUP TESTS (OPTION B)
# ============================================================


class _FakeQuery:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self._filters: list[tuple[str, object]] = []
        self._update_payload: dict | None = None
        self._is_delete: bool = False

    def select(self, *_args, **_kwargs):
        return self

    def update(self, payload: dict):
        self._update_payload = payload
        return self

    def delete(self):
        self._is_delete = True
        return self

    def eq(self, col: str, val: object):
        self._filters.append((col, val))
        return self

    def execute(self):
        matched = [
            row for row in self._rows
            if all(str(row.get(col)) == str(val) for col, val in self._filters)
        ]
        if self._is_delete:
            for row in matched:
                if row in self._rows:
                    self._rows.remove(row)
        elif self._update_payload is not None:
            for row in matched:
                row.update(self._update_payload)
        return MagicMock(data=matched)


class _FakeStorageBucket:
    def __init__(
        self,
        objects: set[str],
        fail_on_remove: bool = False,
        fail_paths: set[str] | None = None,
    ):
        self.objects = objects
        self.fail_on_remove = fail_on_remove
        self.fail_paths: set[str] = set(fail_paths or set())
        self.removed_calls: list[list[str]] = []

    def remove(self, paths: list[str]):
        self.removed_calls.append(list(paths))
        if self.fail_on_remove or any(p in self.fail_paths for p in paths):
            raise RuntimeError("Simulated Storage timeout")
        removed = []
        for p in paths:
            if p in self.objects:
                self.objects.discard(p)
                removed.append({"name": p})
        return removed


class _FakeChatDeleteDB:
    def __init__(
        self,
        *,
        tables: dict[str, list[dict]],
        storage_objects: set[str],
        fail_storage: bool = False,
        fail_paths: set[str] | None = None,
    ):
        self.tables = tables
        self.bucket = _FakeStorageBucket(
            storage_objects,
            fail_on_remove=fail_storage,
            fail_paths=fail_paths,
        )
        self.storage = MagicMock()
        self.storage.from_.return_value = self.bucket

    def table(self, name: str):
        return _FakeQuery(self.tables.setdefault(name, []))


def _build_delete_fixture(*, conv_type: str = "channel", is_private: bool = False, fail_storage: bool = False):
    ws_id = str(uuid4())
    conv_id = str(uuid4())
    msg_id = str(uuid4())
    sibling_msg_id = str(uuid4())
    owner_id = str(uuid4())
    admin_id = str(uuid4())
    sender_id = str(uuid4())
    other_member_id = str(uuid4())
    outsider_id = str(uuid4())

    target_path_1 = f"{ws_id}/{conv_id}/1001_secret.pdf"
    target_path_2 = f"{ws_id}/{conv_id}/1002_photo.png"
    sibling_path = f"{ws_id}/{conv_id}/1003_sibling.png"

    tables = {
        "conversations": [
            {
                "id": conv_id,
                "workspace_id": ws_id,
                "type": conv_type,
                "is_private": is_private,
            }
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": owner_id, "role": "owner"},
            {"workspace_id": ws_id, "user_id": admin_id, "role": "admin"},
            {"workspace_id": ws_id, "user_id": sender_id, "role": "member"},
            {"workspace_id": ws_id, "user_id": other_member_id, "role": "member"},
        ],
        "conversation_members": [
            {"conversation_id": conv_id, "user_id": sender_id},
            {"conversation_id": conv_id, "user_id": other_member_id},
        ],
        "messages": [
            {
                "id": msg_id,
                "conversation_id": conv_id,
                "workspace_id": ws_id,
                "sender_id": sender_id,
                "content": "Confidential attachment",
                "deleted_at": None,
                "updated_at": "2026-11-18T10:00:00Z",
            },
            {
                "id": sibling_msg_id,
                "conversation_id": conv_id,
                "workspace_id": ws_id,
                "sender_id": other_member_id,
                "content": "Keep this attachment",
                "deleted_at": None,
                "updated_at": "2026-11-18T10:01:00Z",
            },
        ],
        "message_attachments": [
            {
                "id": str(uuid4()),
                "message_id": msg_id,
                "conversation_id": conv_id,
                "workspace_id": ws_id,
                "storage_path": target_path_1,
            },
            {
                "id": str(uuid4()),
                "message_id": msg_id,
                "conversation_id": conv_id,
                "workspace_id": ws_id,
                "storage_path": target_path_2,
            },
            {
                "id": str(uuid4()),
                "message_id": sibling_msg_id,
                "conversation_id": conv_id,
                "workspace_id": ws_id,
                "storage_path": sibling_path,
            },
        ],
    }

    db = _FakeChatDeleteDB(
        tables=tables,
        storage_objects={target_path_1, target_path_2, sibling_path},
        fail_storage=fail_storage,
    )
    return {
        "db": db,
        "ws_id": ws_id,
        "conv_id": conv_id,
        "msg_id": msg_id,
        "owner_id": owner_id,
        "admin_id": admin_id,
        "sender_id": sender_id,
        "other_member_id": other_member_id,
        "outsider_id": outsider_id,
        "target_paths": [target_path_1, target_path_2],
        "sibling_path": sibling_path,
    }


def test_delete_chat_message_unauthenticated():
    res = client.delete(f"/api/chat/messages/{uuid4()}")
    assert res.status_code in (401, 403)


def test_delete_chat_message_non_member_returns_404():
    fx = _build_delete_fixture(conv_type="channel", is_private=False)
    mock_user = CurrentUser(id=fx["outsider_id"], email="outsider@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            res = client.delete(f"/api/chat/messages/{fx['msg_id']}")
            assert res.status_code == 404
            assert fx["db"].tables["messages"][0]["deleted_at"] is None
            assert set(fx["target_paths"]).issubset(fx["db"].bucket.objects)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("conv_type,is_private", [("channel", True), ("dm", True)])
@pytest.mark.parametrize("role_key", ["admin_id", "owner_id"])
def test_delete_chat_message_non_member_admin_or_owner_denied_on_private_conv(
    conv_type: str, is_private: bool, role_key: str
):
    """Workspace admins and owners who are NOT members of a private channel or DM receive 404."""
    fx = _build_delete_fixture(conv_type=conv_type, is_private=is_private)
    mock_user = CurrentUser(id=fx[role_key], email=f"{role_key}@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            res = client.delete(f"/api/chat/messages/{fx['msg_id']}")
            assert res.status_code == 404
            assert "access denied" in res.json()["detail"].lower()
            assert fx["db"].tables["messages"][0]["deleted_at"] is None
            assert fx["db"].bucket.removed_calls == []
    finally:
        app.dependency_overrides.clear()


def test_delete_chat_message_unauthorized_member_returns_403():
    """Another regular member in the same conversation cannot delete someone else's message."""
    fx = _build_delete_fixture(conv_type="channel", is_private=False)
    mock_user = CurrentUser(id=fx["other_member_id"], email="other@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            res = client.delete(f"/api/chat/messages/{fx['msg_id']}")
            assert res.status_code == 403
            assert fx["db"].tables["messages"][0]["deleted_at"] is None
            assert fx["db"].bucket.removed_calls == []
    finally:
        app.dependency_overrides.clear()


def test_delete_chat_message_sender_deletes_and_cleans_only_target_attachments():
    """Authorized sender soft-deletes message and deletes ONLY that message's Storage objects."""
    fx = _build_delete_fixture(conv_type="dm", is_private=True)
    mock_user = CurrentUser(id=fx["sender_id"], email="sender@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            res = client.delete(f"/api/chat/messages/{fx['msg_id']}")
            assert res.status_code == 200
            body = res.json()
            assert body["deleted"] is True
            assert body["deleted_attachments_count"] == 2
            assert body["failed_attachments_count"] == 0
            assert body["storage_cleanup_ok"] is True
            assert body["pending_storage_cleanup"] is False
            assert body["detail"] is None

            # Message is soft-deleted
            target_msg = fx["db"].tables["messages"][0]
            assert target_msg["deleted_at"] is not None
            assert target_msg["content"] == "This message was deleted."

            # Target attachments removed from Storage and metadata table; sibling message attachment untouched
            fx["db"].storage.from_.assert_called_with("chat-attachments")
            assert fx["db"].bucket.removed_calls == [[p] for p in fx["target_paths"]]
            for p in fx["target_paths"]:
                assert p not in fx["db"].bucket.objects
            assert fx["sibling_path"] in fx["db"].bucket.objects
            assert [row["storage_path"] for row in fx["db"].tables["message_attachments"]] == [
                fx["sibling_path"]
            ]
    finally:
        app.dependency_overrides.clear()


def test_delete_chat_message_admin_member_can_moderate_private_channel():
    """Workspace admin who IS a member of the private channel can moderate and clean up Storage."""
    fx = _build_delete_fixture(conv_type="channel", is_private=True)
    fx["db"].tables["conversation_members"].append(
        {"conversation_id": fx["conv_id"], "user_id": fx["admin_id"]}
    )
    mock_user = CurrentUser(id=fx["admin_id"], email="admin@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            res = client.delete(f"/api/chat/messages/{fx['msg_id']}")
            assert res.status_code == 200
            body = res.json()
            assert body["deleted"] is True
            assert body["storage_cleanup_ok"] is True
            assert body["deleted_attachments_count"] == 2
            assert fx["sibling_path"] in fx["db"].bucket.objects
    finally:
        app.dependency_overrides.clear()


def test_delete_chat_message_partial_storage_failure_is_logged_and_retryable(caplog):
    """If Storage cleanup fails, message stays soft-deleted, error is logged, and retry cleans Storage."""
    fx = _build_delete_fixture(conv_type="channel", is_private=False, fail_storage=True)
    mock_user = CurrentUser(id=fx["sender_id"], email="sender@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            with caplog.at_level("ERROR", logger="app.api.chat"):
                first_res = client.delete(f"/api/chat/messages/{fx['msg_id']}")

            assert first_res.status_code == 200
            first_body = first_res.json()
            assert first_body["deleted"] is True
            assert first_body["storage_cleanup_ok"] is False
            assert first_body["pending_storage_cleanup"] is True
            assert first_body["deleted_attachments_count"] == 0
            assert first_body["failed_attachments_count"] == 2
            assert "pending storage cleanup" in first_body["detail"].lower()
            # Message is already soft-deleted despite Storage failure
            assert fx["db"].tables["messages"][0]["deleted_at"] is not None
            assert any("failed to remove" in rec.message.lower() for rec in caplog.records)

            # Storage recovers; retrying DELETE on the already-soft-deleted message completes cleanup
            fx["db"].bucket.fail_on_remove = False
            retry_res = client.delete(f"/api/chat/messages/{fx['msg_id']}")
            assert retry_res.status_code == 200
            retry_body = retry_res.json()
            assert retry_body["deleted"] is True
            assert retry_body["storage_cleanup_ok"] is True
            assert retry_body["pending_storage_cleanup"] is False
            assert retry_body["deleted_attachments_count"] == 2
            assert retry_body["failed_attachments_count"] == 0
            assert retry_body["detail"] is None
            for p in fx["target_paths"]:
                assert p not in fx["db"].bucket.objects
            assert fx["sibling_path"] in fx["db"].bucket.objects
    finally:
        app.dependency_overrides.clear()


def test_delete_chat_message_partial_subset_storage_failure_retries_only_remaining_files(caplog):
    """If Storage fails for only 1 of 2 files, file 1 is cleaned up immediately and retry cleans ONLY file 2."""
    fx = _build_delete_fixture(conv_type="channel", is_private=False)
    path_1, path_2 = fx["target_paths"]
    fx["db"].bucket.fail_paths.add(path_2)
    mock_user = CurrentUser(id=fx["sender_id"], email="sender@example.com")

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=fx["db"]):
            with caplog.at_level("ERROR", logger="app.api.chat"):
                first_res = client.delete(f"/api/chat/messages/{fx['msg_id']}")

            assert first_res.status_code == 200
            first_body = first_res.json()
            assert first_body["deleted"] is True
            assert first_body["deleted_attachments_count"] == 1
            assert first_body["failed_attachments_count"] == 1
            assert first_body["storage_cleanup_ok"] is False
            assert first_body["pending_storage_cleanup"] is True
            assert "1 attachment(s) are pending storage cleanup" in first_body["detail"].lower()

            # File 1 already removed from Storage and metadata table; file 2 retained for retry & RLS block
            assert path_1 not in fx["db"].bucket.objects
            assert path_2 in fx["db"].bucket.objects
            assert fx["sibling_path"] in fx["db"].bucket.objects
            assert sorted(row["storage_path"] for row in fx["db"].tables["message_attachments"]) == sorted(
                [path_2, fx["sibling_path"]]
            )

            # Clear transient failure on file 2 and retry DELETE on the already-soft-deleted message
            fx["db"].bucket.fail_paths.clear()
            fx["db"].bucket.removed_calls.clear()
            retry_res = client.delete(f"/api/chat/messages/{fx['msg_id']}")

            assert retry_res.status_code == 200
            retry_body = retry_res.json()
            assert retry_body["deleted"] is True
            assert retry_body["deleted_attachments_count"] == 1
            assert retry_body["failed_attachments_count"] == 0
            assert retry_body["storage_cleanup_ok"] is True
            assert retry_body["pending_storage_cleanup"] is False
            assert retry_body["detail"] is None

            # Retry ONLY touched path_2 (never re-touched path_1 or sibling_path)
            assert fx["db"].bucket.removed_calls == [[path_2]]
            assert path_2 not in fx["db"].bucket.objects
            assert fx["sibling_path"] in fx["db"].bucket.objects
            assert [row["storage_path"] for row in fx["db"].tables["message_attachments"]] == [
                fx["sibling_path"]
            ]
    finally:
        app.dependency_overrides.clear()


class _DmTestQuery:
    def __init__(self, rows: list[dict]):
        self._rows = rows
        self._eq_filters: list[tuple[str, object]] = []
        self._in_filters: list[tuple[str, set[str]]] = []
        self._is_filters: list[tuple[str, object]] = []
        self._ilike_filters: list[tuple[str, str]] = []
        self._insert_payload = None

    def select(self, *_args, **_kwargs):
        return self

    def insert(self, payload):
        self._insert_payload = payload
        return self

    def eq(self, col: str, val: object):
        self._eq_filters.append((col, val))
        return self

    def in_(self, col: str, vals):
        self._in_filters.append((col, {str(v) for v in vals}))
        return self

    def is_(self, col: str, val: object):
        self._is_filters.append((col, val))
        return self

    def ilike(self, col: str, pattern: str):
        self._ilike_filters.append((col, pattern.strip("%").lower()))
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        if self._insert_payload is not None:
            items = self._insert_payload if isinstance(self._insert_payload, list) else [self._insert_payload]
            inserted = []
            for item in items:
                row = dict(item)
                row.setdefault("id", str(uuid4()))
                row.setdefault("created_at", "2026-12-02T00:00:00Z")
                self._rows.append(row)
                inserted.append(row)
            return MagicMock(data=inserted)

        matched = []
        for row in self._rows:
            if any(str(row.get(c)) != str(v) for c, v in self._eq_filters):
                continue
            if any(str(row.get(c)) not in vals for c, vals in self._in_filters):
                continue
            if any((row.get(c) is not None if v == "null" else row.get(c) != v) for c, v in self._is_filters):
                continue
            if any(needle not in str(row.get(c) or "").lower() for c, needle in self._ilike_filters):
                continue
            matched.append(row)
        return MagicMock(data=matched)


class _DmTestDB:
    def __init__(
        self,
        tables: dict[str, list[dict]],
        *,
        fail_on_member_user_id: str | None = None,
        rpc_barrier=None,
    ):
        import threading

        self.tables = tables
        self._lock = threading.Lock()
        self.fail_on_member_user_id = fail_on_member_user_id
        self.rpc_barrier = rpc_barrier
        self.rpc_calls: list[tuple[str, dict]] = []

    def table(self, name: str):
        return _DmTestQuery(self.tables.setdefault(name, []))

    def rpc(self, name: str, params: dict):
        return _DmTestRpc(self, name, params)


class _DmTestRpc:
    def __init__(self, db: _DmTestDB, name: str, params: dict):
        self._db = db
        self._name = name
        self._params = params

    def execute(self):
        import hashlib

        if self._name != "service_get_or_create_group_dm_conversation":
            raise RuntimeError(f"Unexpected RPC {self._name}")

        if self._db.rpc_barrier is not None:
            self._db.rpc_barrier.wait(timeout=5)

        with self._db._lock:
            self._db.rpc_calls.append((self._name, dict(self._params)))
            ws_id = str(self._params["p_workspace_id"])
            creator_id = str(self._params["p_creator_id"]).lower()
            raw_ids = list(self._params.get("p_participant_ids") or [])
            sorted_ids = sorted({creator_id} | {str(uid).strip().lower() for uid in raw_ids if str(uid).strip()})
            if len(sorted_ids) < 3:
                raise RuntimeError("A group conversation requires at least 2 other workspace members (3 members total)")

            participant_key = "gdm:" + ":".join(sorted_ids)
            custom_name = (self._params.get("p_custom_name") or "").strip() or None

            convs = self._db.tables.setdefault("conversations", [])
            members = self._db.tables.setdefault("conversation_members", [])

            # Check existing canonical participant_key or legacy exact member set match
            existing = None
            target_set = set(sorted_ids)
            for conv in convs:
                if str(conv.get("workspace_id")) != ws_id or conv.get("type") != "dm":
                    continue
                if conv.get("participant_key") == participant_key:
                    existing = conv
                    break
                if conv.get("participant_key") is None:
                    cid = str(conv["id"])
                    conv_member_ids = {
                        str(m["user_id"]).lower() for m in members if str(m["conversation_id"]) == cid
                    }
                    if conv_member_ids == target_set:
                        conv["participant_key"] = participant_key
                        existing = conv
                        break

            if existing is not None:
                return MagicMock(
                    data={
                        "id": existing["id"],
                        "workspace_id": existing["workspace_id"],
                        "type": existing["type"],
                        "name": existing["name"],
                        "topic": existing.get("topic"),
                        "is_private": existing.get("is_private", True),
                        "created_by": existing.get("created_by"),
                        "created_at": existing["created_at"],
                        "participant_key": existing.get("participant_key", participant_key),
                        "participant_ids": sorted_ids,
                        "deduplicated": True,
                    }
                )

            # Enforce unique index (workspace_id, participant_key) atomically with full rollback on member error
            conv_snapshot = [dict(r) for r in convs]
            member_snapshot = [dict(r) for r in members]
            try:
                for conv in convs:
                    if (
                        str(conv.get("workspace_id")) == ws_id
                        and conv.get("type") == "dm"
                        and conv.get("participant_key") == participant_key
                    ):
                        raise RuntimeError("duplicate key value violates unique constraint")

                new_conv_id = str(uuid4())
                new_conv = {
                    "id": new_conv_id,
                    "workspace_id": ws_id,
                    "type": "dm",
                    "name": "gdm:" + hashlib.md5(participant_key.encode()).hexdigest()[:16],
                    "topic": custom_name,
                    "is_private": True,
                    "created_by": creator_id,
                    "created_at": "2026-12-02T12:00:00Z",
                    "participant_key": participant_key,
                }
                convs.append(new_conv)

                for uid in sorted_ids:
                    if self._db.fail_on_member_user_id and uid == str(self._db.fail_on_member_user_id).lower():
                        raise RuntimeError(f"Simulated FK failure inserting member {uid}")
                    members.append({"conversation_id": new_conv_id, "user_id": uid})
            except Exception:
                # PostgreSQL transaction rollback semantics: no partial conversation or member rows remain
                self._db.tables["conversations"][:] = conv_snapshot
                self._db.tables["conversation_members"][:] = member_snapshot
                raise

            return MagicMock(
                data={
                    **new_conv,
                    "participant_ids": sorted_ids,
                    "deduplicated": False,
                }
            )


def test_group_dm_dedup_and_search_never_expose_raw_dm_or_gdm_ids():
    """Verify group creation deduplicates identical participant sets and resolves readable labels in search/group APIs."""
    ws_id = str(uuid4())
    me_id = str(uuid4())
    alice_id = str(uuid4())
    bob_id = str(uuid4())
    existing_gdm_id = str(uuid4())
    one_to_one_id = str(uuid4())

    db = _DmTestDB(
        {
            "workspace_members": [
                {"workspace_id": ws_id, "user_id": me_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": alice_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": bob_id, "role": "member"},
            ],
            "profiles": [
                {"id": me_id, "display_name": "Krish", "email": "krish@example.com", "avatar_url": None},
                {"id": alice_id, "display_name": "Alice", "email": "alice@example.com", "avatar_url": None},
                {"id": bob_id, "display_name": "Bob", "email": "bob@example.com", "avatar_url": None},
            ],
            "conversations": [
                {
                    "id": one_to_one_id,
                    "workspace_id": ws_id,
                    "type": "dm",
                    "name": f"dm:{me_id}:{alice_id}",
                    "topic": None,
                    "is_private": True,
                    "created_by": me_id,
                    "created_at": "2026-12-01T00:00:00Z",
                },
                {
                    "id": existing_gdm_id,
                    "workspace_id": ws_id,
                    "type": "dm",
                    "name": "gdm:1234567890abcdef",
                    "topic": None,
                    "is_private": True,
                    "created_by": me_id,
                    "created_at": "2026-12-01T01:00:00Z",
                },
            ],
            "conversation_members": [
                {"conversation_id": one_to_one_id, "user_id": me_id},
                {"conversation_id": one_to_one_id, "user_id": alice_id},
                {"conversation_id": existing_gdm_id, "user_id": me_id},
                {"conversation_id": existing_gdm_id, "user_id": alice_id},
                {"conversation_id": existing_gdm_id, "user_id": bob_id},
            ],
            "messages": [
                {
                    "id": str(uuid4()),
                    "conversation_id": one_to_one_id,
                    "workspace_id": ws_id,
                    "sender_id": alice_id,
                    "content": "Syncing on sprint demo",
                    "created_at": "2026-12-02T10:00:00Z",
                    "is_sticker": False,
                    "deleted_at": None,
                },
                {
                    "id": str(uuid4()),
                    "conversation_id": existing_gdm_id,
                    "workspace_id": ws_id,
                    "sender_id": bob_id,
                    "content": "Group sprint update",
                    "created_at": "2026-12-02T10:05:00Z",
                    "is_sticker": False,
                    "deleted_at": None,
                },
            ],
        }
    )

    mock_user = CurrentUser(id=me_id, email="krish@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=db), patch(
            "app.api.chat.require_role", return_value="member"
        ):
            res_dup = client.post(
                f"/api/chat/workspaces/{ws_id}/group-conversations",
                json={"participant_ids": [bob_id, alice_id]},
            )
            assert res_dup.status_code == 201
            dup_body = res_dup.json()
            assert dup_body["id"] == existing_gdm_id
            assert "gdm:" not in dup_body["name"]
            assert "Alice" in dup_body["name"] and "Bob" in dup_body["name"]
            # Verify legacy group was stamped with canonical sorted participant_key
            existing_row = next(c for c in db.tables["conversations"] if c["id"] == existing_gdm_id)
            assert existing_row["participant_key"] == "gdm:" + ":".join(sorted([me_id, alice_id, bob_id]))

            res_search = client.get(f"/api/chat/workspaces/{ws_id}/search?q=sprint")
            assert res_search.status_code == 200
            search_names = {r["conversation_id"]: r["conversation_name"] for r in res_search.json()}
            assert search_names[one_to_one_id] == "Alice"
            assert "gdm:" not in search_names[existing_gdm_id]
            assert "Alice" in search_names[existing_gdm_id]
    finally:
        app.dependency_overrides.clear()


def test_group_dm_concurrent_creation_resolves_single_unique_group():
    """Simultaneous requests for the same participant set resolve to one unique group DM via atomic DB RPC."""
    import concurrent.futures
    import threading
    from uuid import UUID
    from app.api.chat import _canonical_group_participant_key, create_group_conversation
    from app.schemas.chat import CreateGroupConversationRequest

    ws_id = uuid4()
    me_id = str(uuid4())
    alice_id = str(uuid4())
    bob_id = str(uuid4())
    barrier = threading.Barrier(6)

    db = _DmTestDB(
        {
            "workspace_members": [
                {"workspace_id": str(ws_id), "user_id": me_id, "role": "member"},
                {"workspace_id": str(ws_id), "user_id": alice_id, "role": "member"},
                {"workspace_id": str(ws_id), "user_id": bob_id, "role": "member"},
            ],
            "profiles": [
                {"id": me_id, "display_name": "Krish", "email": "krish@example.com"},
                {"id": alice_id, "display_name": "Alice", "email": "alice@example.com"},
                {"id": bob_id, "display_name": "Bob", "email": "bob@example.com"},
            ],
            "conversations": [],
            "conversation_members": [],
        },
        rpc_barrier=barrier,
    )

    mock_user = CurrentUser(id=me_id, email="krish@example.com")
    payloads = [
        CreateGroupConversationRequest(participant_ids=[UUID(alice_id), UUID(bob_id)], name="Sync Alpha"),
        CreateGroupConversationRequest(participant_ids=[UUID(bob_id), UUID(alice_id)], name="Sync Beta"),
        CreateGroupConversationRequest(participant_ids=[UUID(alice_id), UUID(bob_id)], name=None),
        CreateGroupConversationRequest(participant_ids=[UUID(bob_id), UUID(alice_id)], name="Sync Gamma"),
        CreateGroupConversationRequest(participant_ids=[UUID(alice_id), UUID(bob_id), UUID(alice_id)], name="Sync Delta"),
        CreateGroupConversationRequest(participant_ids=[UUID(bob_id), UUID(alice_id), UUID(me_id)], name="Sync Epsilon"),
    ]

    with patch("app.api.chat.get_supabase_client", return_value=db), patch(
        "app.api.chat.require_role", return_value="member"
    ):
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as executor:
            futures = [
                executor.submit(create_group_conversation, ws_id, p, mock_user)
                for p in payloads
            ]
            results = [f.result(timeout=10) for f in futures]

    returned_ids = {str(r.id) for r in results}
    assert len(returned_ids) == 1
    assert len(db.tables["conversations"]) == 1
    expected_key = _canonical_group_participant_key([me_id, alice_id, bob_id])
    assert db.tables["conversations"][0]["participant_key"] == expected_key
    assert len(db.tables["conversation_members"]) == 3


def test_group_dm_membership_failure_rolls_back_atomically():
    """If inserting any participant into conversation_members fails, no partial conversation or member row remains."""
    ws_id = str(uuid4())
    me_id = str(uuid4())
    alice_id = str(uuid4())
    bob_id = str(uuid4())

    db = _DmTestDB(
        {
            "workspace_members": [
                {"workspace_id": ws_id, "user_id": me_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": alice_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": bob_id, "role": "member"},
            ],
            "profiles": [
                {"id": me_id, "display_name": "Krish", "email": "krish@example.com"},
                {"id": alice_id, "display_name": "Alice", "email": "alice@example.com"},
                {"id": bob_id, "display_name": "Bob", "email": "bob@example.com"},
            ],
            "conversations": [],
            "conversation_members": [],
        },
        fail_on_member_user_id=bob_id,
    )

    mock_user = CurrentUser(id=me_id, email="krish@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=db), patch(
            "app.api.chat.require_role", return_value="member"
        ):
            res = client.post(
                f"/api/chat/workspaces/{ws_id}/group-conversations",
                json={"participant_ids": [alice_id, bob_id], "name": "Rollback Check"},
            )
            assert res.status_code == 500
            assert db.tables["conversations"] == []
            assert db.tables["conversation_members"] == []
    finally:
        app.dependency_overrides.clear()


def test_group_dm_custom_names_do_not_affect_participant_set_deduplication():
    """Custom display name is stored on topic cleanly and never determines participant-set deduplication identity."""
    ws_id = str(uuid4())
    me_id = str(uuid4())
    alice_id = str(uuid4())
    bob_id = str(uuid4())

    db = _DmTestDB(
        {
            "workspace_members": [
                {"workspace_id": ws_id, "user_id": me_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": alice_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": bob_id, "role": "member"},
            ],
            "profiles": [
                {"id": me_id, "display_name": "Krish", "email": "krish@example.com"},
                {"id": alice_id, "display_name": "Alice", "email": "alice@example.com"},
                {"id": bob_id, "display_name": "Bob", "email": "bob@example.com"},
            ],
            "conversations": [],
            "conversation_members": [],
        }
    )

    mock_user = CurrentUser(id=me_id, email="krish@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=db), patch(
            "app.api.chat.require_role", return_value="member"
        ):
            r1 = client.post(
                f"/api/chat/workspaces/{ws_id}/group-conversations",
                json={"participant_ids": [alice_id, bob_id], "name": "Sprint Planning"},
            )
            assert r1.status_code == 201
            b1 = r1.json()
            assert b1["name"] == "Sprint Planning"

            # Reordered participants + different custom name -> still returns the exact same group DM
            r2 = client.post(
                f"/api/chat/workspaces/{ws_id}/group-conversations",
                json={"participant_ids": [bob_id, alice_id], "name": "Completely Different Title"},
            )
            assert r2.status_code == 201
            b2 = r2.json()
            assert b2["id"] == b1["id"]
            assert b2["name"] == "Sprint Planning"

            # Empty/None custom name -> still deduplicates cleanly to the same group
            r3 = client.post(
                f"/api/chat/workspaces/{ws_id}/group-conversations",
                json={"participant_ids": [bob_id, alice_id]},
            )
            assert r3.status_code == 201
            assert r3.json()["id"] == b1["id"]
            assert len(db.tables["conversations"]) == 1
    finally:
        app.dependency_overrides.clear()


def test_group_dm_missing_migration_returns_503():
    """If the DB RPC migration is missing, return 503 instead of falling back to non-atomic writes."""
    ws_id = str(uuid4())
    me_id = str(uuid4())
    alice_id = str(uuid4())
    bob_id = str(uuid4())

    db = _DmTestDB(
        {
            "workspace_members": [
                {"workspace_id": ws_id, "user_id": me_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": alice_id, "role": "member"},
                {"workspace_id": ws_id, "user_id": bob_id, "role": "member"},
            ],
            "conversations": [],
            "conversation_members": [],
        }
    )

    def _missing_rpc(name, _params):
        raise RuntimeError(f"Could not find the function public.{name} (PGRST202)")

    db.rpc = _missing_rpc  # type: ignore[method-assign]

    mock_user = CurrentUser(id=me_id, email="krish@example.com")
    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.api.chat.get_supabase_client", return_value=db), patch(
            "app.api.chat.require_role", return_value="member"
        ):
            res = client.post(
                f"/api/chat/workspaces/{ws_id}/group-conversations",
                json={"participant_ids": [alice_id, bob_id], "name": "Test"},
            )
            assert res.status_code == 503
            assert db.tables["conversations"] == []
            assert db.tables["conversation_members"] == []
    finally:
        app.dependency_overrides.clear()
