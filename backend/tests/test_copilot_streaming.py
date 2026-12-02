"""Unit tests for AI Copilot SSE streaming and context latency optimization."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.deps import CurrentUser, get_current_user
from app.schemas.chat import ChatResponse
from app.services.llm.chat_assistant import (
    _build_context_xml,
    _cap_context_xml,
    stream_workspace_chat,
)
from main import app

client = TestClient(app)


def test_build_context_xml_limits_transcript_bloat_and_caps_at_24kb():
    meetings = [
        {"id": f"00000000-0000-0000-0000-0000000000{i:02d}", "title": f"Meeting {i}", "starts_at": "2026-11-01T10:00:00Z", "participants": []}
        for i in range(10)
    ]
    transcripts = [
        {
            "meeting_id": meetings[i]["id"],
            "canonical_text": ("webhook header validation " if i == 8 else "routine sync ") + ("x" * 3000),
        }
        for i in range(10)
    ]
    xml = _build_context_xml(meetings, [], [], transcripts, query="webhook header status")
    assert xml.count("<transcript_snippet>") == 5
    assert "webhook header validation" in xml
    capped = _cap_context_xml(xml + ("<!-- pad -->\n" * 2000))
    assert capped is not None
    assert len(capped.encode()) <= 24500


def test_stream_workspace_chat_streams_tokens_and_reserves_budget_once():
    wid, uid, mid, tid = uuid4(), uuid4(), uuid4(), uuid4()
    meetings = [{"id": str(mid), "title": "Webhook Sync", "starts_at": "2026-11-12T10:00:00Z", "participants": []}]
    tasks = [{
        "id": str(tid),
        "meeting_id": str(mid),
        "title": "Fix webhook headers validation",
        "description": "Validate HMAC signature",
        "deadline_utc": "2026-11-13T18:29:59+00:00",
        "priority": "high",
        "status": "todo",
        "source_excerpt": "Madhav will fix webhook headers validation by Nov 13.",
        "assignees": ["Madhav"],
    }]

    mock_chunks = [
        SimpleNamespace(content="The task **Fix webhook headers "),
        SimpleNamespace(content="validation** is assigned to "),
        SimpleNamespace(content="Madhav.\n---COPILOT_"),
        SimpleNamespace(content='METADATA---\n{"cited_task_ids":["' + str(tid) + '"],"cited_meeting_ids":["' + str(mid) + '"],"suggested_followups":["Any blockers?"]}'),
    ]
    mock_model = MagicMock()
    mock_model.stream.return_value = iter(mock_chunks)

    db = MagicMock()
    with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
         patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, tasks, [], [])), \
         patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
         patch("app.services.llm.chat_assistant.reserve_chat_turn") as reserve, \
         patch("app.services.llm.chat_assistant.create_copilot_stream_model", return_value=mock_model):
        events = list(stream_workspace_chat(wid, uid, "Who fixes webhook headers?", []))

    reserve.assert_called_once_with(wid, uid)
    token_deltas = [ev["delta"] for ev in events if ev["type"] == "token"]
    streamed_text = "".join(token_deltas)
    assert "COPILOT_METADATA" not in streamed_text
    assert streamed_text.strip() == "The task **Fix webhook headers validation** is assigned to Madhav."

    done_events = [ev for ev in events if ev["type"] == "done"]
    assert len(done_events) == 1
    final_resp = done_events[0]["response"]
    assert final_resp.meeting_context_count == 1
    assert len(final_resp.citations) == 1
    assert final_resp.citations[0].task_title == "Fix webhook headers validation"
    assert final_resp.suggested_followups == ["Any blockers?"]


@pytest.mark.parametrize("rpc_result,expected_code", [
    ("user_minute", 429),
    ("user_day", 429),
    ("global_day", 429),
    (None, 503),
])
def test_stream_budget_rejection_sends_no_model_request(rpc_result, expected_code):
    wid, uid, mid = uuid4(), uuid4(), uuid4()
    mock_user = CurrentUser(id=uid, email="member@example.com")

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    rpc_db = MagicMock()
    rpc_db.rpc.return_value.execute.return_value.data = rpc_result

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=MagicMock(table=lambda t: wm_mock)), \
             patch("app.services.llm.workspace_chat.get_supabase_client", return_value=rpc_db), \
             patch("app.services.llm.chat_assistant.get_supabase_client", return_value=MagicMock()), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(
                 [{"id": str(mid), "title": "Sprint Sync", "starts_at": "2026-11-12T10:00:00Z", "participants": []}],
                 [], [], [],
             )), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant.create_copilot_stream_model") as model_factory:
            res = client.post("/api/chat/message/stream", json={
                "workspace_id": str(wid),
                "mode": "meetings",
                "query": "Summarize recent tasks",
            })

        assert res.status_code == expected_code
        model_factory.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("after_token", [False, True])
def test_stream_fallback_does_not_reserve_twice(after_token):
    wid, uid, mid = uuid4(), uuid4(), uuid4()
    meetings = [{"id": str(mid), "title": "Sprint Sync", "starts_at": "2026-11-12T10:00:00Z", "participants": []}]
    tasks = [{
        "id": str(uuid4()),
        "meeting_id": str(mid),
        "title": "Fix stream error recovery",
        "description": "Fallback cleanly",
        "deadline_utc": None,
        "priority": "high",
        "status": "todo",
        "source_excerpt": "Team will fix stream error recovery.",
        "assignees": ["Neel"],
    }]
    partial_answer = "This answer only contains some of the model's response."

    def fail_midstream(_messages):
        if after_token:
            yield partial_answer
        raise RuntimeError("Bedrock stream failure")

    failing_model = MagicMock()
    failing_model.stream.side_effect = fail_midstream

    with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=MagicMock()), \
         patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, tasks, [], [])), \
         patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
         patch("app.services.llm.chat_assistant.reserve_chat_turn") as reserve, \
         patch("app.services.llm.chat_assistant.create_copilot_stream_model", return_value=failing_model):
        events = list(stream_workspace_chat(wid, uid, "Which tasks are pending?", []))

    reserve.assert_called_once_with(wid, uid)
    done_ev = [e for e in events if e["type"] == "done"][0]
    assert "pending task" in done_ev["response"].answer.lower()
    assert partial_answer not in done_ev["response"].answer
    assert any(e["type"] == "token" for e in events)


def test_streamed_meeting_turn_persists_and_reopens_in_saved_history():
    wid, uid, mid, sid = uuid4(), uuid4(), uuid4(), uuid4()
    mock_user = CurrentUser(id=uid, email="admin@example.com")

    sessions = [{
        "id": str(sid),
        "workspace_id": str(wid),
        "user_id": str(uid),
        "title": "New Conversation",
        "selected_meeting_id": str(mid),
        "created_at": "2026-11-20T10:00:00Z",
        "updated_at": "2026-11-20T10:00:00Z",
    }]
    messages: list[dict] = []
    meetings = [{
        "id": str(mid),
        "workspace_id": str(wid),
        "title": "Sprint Sync",
        "visibility": "private",
        "organiser_id": str(uid),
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
            if self.name == "workspace_members":
                return MagicMock(data=[{"role": "admin"}])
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
            rows = {"chat_sessions": sessions, "chat_messages": messages, "meetings": meetings}.get(self.name, [])
            filtered = [r for r in rows if all(str(r.get(k)) == v for k, v in self.filters.items())]
            return MagicMock(data=filtered)

    db = MagicMock()
    db.table.side_effect = FakeTable

    streamed_events = [
        {"type": "token", "delta": "Release is "},
        {"type": "token", "delta": "ready."},
        {
            "type": "done",
            "response": ChatResponse(
                answer="Release is ready.",
                citations=[],
                suggested_followups=["Follow up?"],
                meeting_context_count=1,
            ),
        },
    ]

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db), \
             patch("app.api.chat.stream_workspace_chat", return_value=iter(streamed_events)):
            res = client.post("/api/chat/message/stream", json={
                "workspace_id": str(wid),
                "mode": "meetings",
                "meeting_id": str(mid),
                "query": "Is release ready?",
                "session_id": str(sid),
            })

            assert res.status_code == 200
            assert "text/event-stream" in res.headers["content-type"]
            assert res.headers.get("Cache-Control") == "no-store"
            parsed_events = [
                json.loads(line[6:])
                for line in res.text.splitlines()
                if line.startswith("data: ")
            ]
            assert [e["type"] for e in parsed_events] == ["token", "token", "done"]
            assert parsed_events[2]["session_id"] == str(sid)

            reopened = client.get(f"/api/chat/sessions/{sid}")
            assert reopened.status_code == 200
            assert [m["content"] for m in reopened.json()["messages"]] == [
                "Is release ready?",
                "Release is ready.",
            ]
    finally:
        app.dependency_overrides.clear()


def test_stream_workspace_chat_respects_no_ai_and_private_meeting_rules():
    wid, owner_id, outsider_id, mid = uuid4(), uuid4(), uuid4(), uuid4()

    # 1. No-AI meeting: zero reserve_chat_turn, zero model calls
    no_ai_row = {
        "id": str(mid),
        "workspace_id": str(wid),
        "ai_processing": False,
        "visibility": "workspace",
        "organiser_id": str(owner_id),
    }
    m_chk = MagicMock()
    m_chk.select.return_value = m_chk
    m_chk.eq.return_value = m_chk
    m_chk.execute.return_value = MagicMock(data=[no_ai_row])
    db = MagicMock()
    db.table.return_value = m_chk

    with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
         patch("app.services.llm.chat_assistant.reserve_chat_turn") as reserve, \
         patch("app.services.llm.chat_assistant.create_copilot_stream_model") as mock_factory:
        events = list(stream_workspace_chat(wid, owner_id, "What was discussed?", [], meeting_id=mid))

    reserve.assert_not_called()
    mock_factory.assert_not_called()
    done_ev = [e for e in events if e["type"] == "done"][0]
    assert "no-ai mode" in done_ev["response"].answer.lower()
    assert done_ev["response"].meeting_context_count == 0

    # 2. Private meeting accessed by non-participant/non-organiser: anti-enumeration, zero model calls
    private_row = {
        "id": str(mid),
        "workspace_id": str(wid),
        "ai_processing": True,
        "visibility": "private",
        "organiser_id": str(owner_id),
    }
    p_chk = MagicMock()
    p_chk.select.return_value = p_chk
    p_chk.eq.return_value = p_chk
    p_chk.limit.return_value = p_chk
    p_chk.execute.side_effect = [MagicMock(data=[private_row]), MagicMock(data=[])]
    private_db = MagicMock()
    private_db.table.return_value = p_chk

    with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=private_db), \
         patch("app.services.llm.chat_assistant.reserve_chat_turn") as reserve, \
         patch("app.services.llm.chat_assistant.create_copilot_stream_model") as mock_factory:
        private_events = list(stream_workspace_chat(wid, outsider_id, "What was discussed?", [], meeting_id=mid))

    reserve.assert_not_called()
    mock_factory.assert_not_called()
    private_done = [e for e in private_events if e["type"] == "done"][0]
    assert "no accessible meetings" in private_done["response"].answer.lower()

    # 3. Endpoint enforces private meeting 404 for outsider on /message/stream
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    m_api_chk = MagicMock()
    m_api_chk.select.return_value = m_api_chk
    m_api_chk.eq.return_value = m_api_chk
    m_api_chk.limit.return_value = m_api_chk
    m_api_chk.execute.side_effect = [MagicMock(data=[private_row]), MagicMock(data=[])]

    api_db = MagicMock()
    api_db.table.side_effect = lambda t: wm_mock if t == "workspace_members" else m_api_chk

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=outsider_id, email="outsider@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=api_db), \
             patch("app.api.chat.get_supabase_client", return_value=api_db), \
             patch("app.api.chat.stream_workspace_chat") as stream_fn:
            res = client.post("/api/chat/message/stream", json={
                "workspace_id": str(wid),
                "mode": "meetings",
                "meeting_id": str(mid),
                "query": "Secret meeting",
            })
        assert res.status_code == 404
        stream_fn.assert_not_called()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("mode,handler_name", [
    ("workspace", "answer_work_question"),
    ("github", "answer_github_question"),
])
def test_stream_rejects_non_meeting_modes_while_message_routes_them(mode, handler_name):
    wid, uid = uuid4(), uuid4()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="user@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=MagicMock(table=lambda t: wm_mock)), \
             patch("app.api.chat.stream_workspace_chat") as stream_fn:
            stream_res = client.post("/api/chat/message/stream", json={
                "workspace_id": str(wid),
                "mode": mode,
                "repository_id": 501 if mode == "github" else None,
                "query": "Route check",
            })
        assert stream_res.status_code == 400
        stream_fn.assert_not_called()

        expected = ChatResponse(answer=f"Handled by {mode}")
        target = f"app.api.chat.{handler_name}"
        patch_obj = patch(target, new=AsyncMock(return_value=expected)) if mode == "github" else patch(target, return_value=expected)
        with patch("app.core.deps.get_supabase_client", return_value=MagicMock(table=lambda t: wm_mock)), \
             patch("app.api.chat.answer_workspace_chat") as meeting_fn, \
             patch_obj as routed_fn:
            msg_res = client.post("/api/chat/message", json={
                "workspace_id": str(wid),
                "mode": mode,
                "repository_id": 501 if mode == "github" else None,
                "query": "Route check",
            })
        assert msg_res.status_code == 200
        assert msg_res.json()["answer"] == f"Handled by {mode}"
        meeting_fn.assert_not_called()
        if mode == "github":
            routed_fn.assert_awaited_once()
        else:
            routed_fn.assert_called_once()
    finally:
        app.dependency_overrides.clear()
