"""White-box unit tests covering all uncovered branches in app/services/llm/chat_assistant.py."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest

from app.core.config import settings
from app.core.deps import DEV_USER_ID
from app.schemas.chat import ChatMessage, ChatResponse
from app.services.llm import chat_assistant as ca


def _tbl(data=None, *, side_effect=None):
    t = MagicMock()
    for m in ("select", "eq", "neq", "in_", "order", "limit", "insert"):
        getattr(t, m).return_value = t
    if side_effect is not None:
        t.execute.side_effect = side_effect
    else:
        t.execute.return_value = MagicMock(data=data)
    return t


class TestDemoAndDataLoadingBranches:
    def test_demo_data_with_and_without_meeting_id(self):
        wid = uuid4()
        m1 = UUID("11111111-1111-1111-1111-111111111111")
        meetings, tasks, items, transcripts = ca._get_demo_meeting_data(wid, None)
        assert len(meetings) == 2 and len(tasks) == 4 and len(items) == 2 and len(transcripts) == 2

        scoped, *_ = ca._get_demo_meeting_data(wid, m1)
        assert len(scoped) == 1 and scoped[0]["id"] == str(m1)

        fallback, *_ = ca._get_demo_meeting_data(wid, uuid4())
        assert len(fallback) == 1

    def test_load_workspace_meeting_data_rbac_filtering_and_fallbacks(self, monkeypatch):
        wid, uid, other = uuid4(), uuid4(), uuid4()
        m_arch = {"id": "m-arch", "lifecycle": "archived", "visibility": "workspace"}
        m_priv_hide = {"id": "m-hide", "lifecycle": "active", "visibility": "private", "organiser_id": str(other)}
        m_priv_part = {"id": "m-part", "lifecycle": "active", "visibility": "private", "organiser_id": str(other), "ai_processing": True}
        m_no_ai = {"id": "m-noai", "lifecycle": "active", "visibility": "workspace", "ai_processing": False}

        # 1. Non-dev user when no AI meetings remain -> empty lists
        db_empty = MagicMock()
        db_empty.table.return_value = _tbl([])
        assert ca._load_workspace_meeting_data(db_empty, wid, None, uid) == ([], [], [], [])

        # 2. Dev user when no AI meetings remain -> demo fixtures
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        demo_res = ca._load_workspace_meeting_data(db_empty, wid, None, DEV_USER_ID)
        assert len(demo_res[0]) == 2

        # 3. Dev user when DB fails -> demo fixtures; non-dev user when DB fails -> empty
        db_err = MagicMock()
        db_err.table.side_effect = RuntimeError("db err")
        assert len(ca._load_workspace_meeting_data(db_err, wid, None, DEV_USER_ID)[0]) == 2
        assert ca._load_workspace_meeting_data(db_err, wid, None, uid) == ([], [], [], [])

        # 4. Full load with participants, external_owner_label, extracted item owner resolution, and empty tasks
        def router(name):
            if name == "meetings":
                return _tbl([m_arch, m_priv_hide, m_priv_part, m_no_ai])
            if name == "meeting_participants":
                return _tbl([
                    {"meeting_id": "m-part", "user_id": str(uid), "external_name": None},
                    {"meeting_id": "m-part", "user_id": None, "external_name": "Guest"},
                ])
            if name == "tasks":
                return _tbl([
                    {"id": "t1", "meeting_id": "m-part", "title": "Task", "external_owner_label": "Vendor"},
                ])
            if name == "extracted_items":
                return _tbl([
                    {"id": "it1", "meeting_id": "m-part", "type": "action", "owner_name": None, "owner_user_id": str(uid)},
                    {"id": "it2", "meeting_id": "m-part", "type": "decision", "owner_name": "Bob", "owner_user_id": None},
                ])
            if name == "transcripts":
                return _tbl([{"id": "tr1", "meeting_id": "m-part", "canonical_text": "Hello"}])
            if name == "task_assignees":
                return _tbl([
                    {"task_id": "t1", "user_id": str(uid), "is_primary": True},
                    {"task_id": "t1", "user_id": None, "is_primary": False},
                ])
            if name == "profiles":
                return _tbl([{"id": str(uid), "display_name": "Alice", "email": "a@b.com"}])
            return _tbl([])

        db_full = MagicMock()
        db_full.table.side_effect = router
        meetings, tasks, items, transcripts = ca._load_workspace_meeting_data(db_full, wid, uuid4(), uid)
        assert len(meetings) == 1
        assert "Vendor (external)" in tasks[0]["assignees"]
        assert items[0]["owner_name"] == "Alice"

        # 5. Empty tasks_ids skips task_assignees query and empty user_ids skips profiles query
        def router_notask(name):
            if name == "meetings":
                return _tbl([m_priv_part])
            if name == "meeting_participants":
                return _tbl([{"meeting_id": "m-part", "user_id": str(uid), "external_name": None}])
            if name in ("tasks", "extracted_items", "transcripts"):
                return _tbl([])
            return _tbl([])

        db_nt = MagicMock()
        db_nt.table.side_effect = router_notask
        m2, t2, i2, tr2 = ca._load_workspace_meeting_data(db_nt, wid, None, uid)
        assert len(m2) == 1 and t2 == []


class TestContextXmlAndFallbackBranches:
    def test_select_transcript_empty_and_no_query_tokens(self):
        m_list = [
            {"id": "m1", "title": "A"},
            {"id": "m2", "title": "B"},
        ]
        selected = ca._select_transcript_meeting_ids(
            m_list, {}, {}, {"m1": "", "m2": "Transcript B"}, query="what?"
        )
        assert selected == {"m2"}

    def test_build_context_xml_all_sections_and_truncation(self):
        meetings = [{
            "id": "m1",
            "title": "Sync",
            "starts_at": "2026-12-01T10:00:00Z",
            "participants": [{"resolved_name": "Alice"}],
        }]
        tasks = [{
            "id": "t1", "meeting_id": "m1", "title": "Ship", "status": "todo",
            "priority": "high", "assignees": ["Alice"], "source_excerpt": "Ship it",
        }]
        items = [
            {"id": "d1", "meeting_id": "m1", "type": "decision", "task": "Use Postgres", "owner_name": "Bob", "source_excerpt": "Bob: Use Postgres"},
            {"id": "a1", "meeting_id": "m1", "type": "action", "task": "Write docs", "owner_name": None, "review_status": "needs_review", "priority": "normal", "source_excerpt": "Write docs"},
        ]
        transcripts = [{"meeting_id": "m1", "canonical_text": "word " * 2000}]
        xml = ca._build_context_xml(meetings, tasks, items, transcripts, query="Postgres")
        assert "<participants>Alice</participants>" in xml
        assert "<decisions>" in xml
        assert "<extracted_action_items>" in xml
        assert "[transcript truncated]" in xml

        # _cap_context_xml returns None when single meeting exceeds 24KB without </meeting> inside slice
        assert ca._cap_context_xml("<workspace_meetings_data>" + ("x" * 25000) + "</meeting></workspace_meetings_data>") is None

    def test_fallback_answer_all_branches(self):
        # 1. No meetings
        r0 = ca._build_fallback_answer("anything", [], [], [])
        assert r0.meeting_context_count == 0

        meetings = [{"id": "m1", "title": "Sync", "starts_at": "2026-12-01T10:00:00Z"}]
        # 2. Pending tasks query when no pending tasks
        r_nopend = ca._build_fallback_answer("pending tasks?", meetings, [{"id": "t1", "status": "done"}], [])
        assert "no pending tasks" in r_nopend.answer.lower()

        # 3. Pending tasks query with task missing source_excerpt
        r_pend = ca._build_fallback_answer("open action items", meetings, [
            {"id": "t1", "title": "Do X", "status": "todo", "assignees": ["Alice"], "deadline_utc": None, "source_excerpt": ""},
        ], [])
        assert r_pend.citations == []

        # 4. Decisions query: with decisions and without decisions
        r_dec = ca._build_fallback_answer("what did we decide?", meetings, [], [
            {"meeting_id": "m1", "type": "decision", "task": "Adopt Vite", "owner_name": "Bob", "source_excerpt": "Use Vite"},
        ])
        assert "Adopt Vite" in r_dec.answer and len(r_dec.citations) == 1

        r_nodec = ca._build_fallback_answer("decisions?", meetings, [], [])
        assert "no formal decisions" in r_nodec.answer.lower()

        # 5. General fallback
        r_gen = ca._build_fallback_answer("tell me about the meeting", meetings, [], [])
        assert "Sync" in r_gen.answer


class TestScopedAccessHelpersAndChatFlows:
    def test_check_scoped_meeting_access_missing_allowed_and_exception(self):
        wid, mid, uid = uuid4(), uuid4(), uuid4()
        db_missing = MagicMock()
        db_missing.table.return_value = _tbl([])
        res = ca._check_scoped_meeting_access(db_missing, wid, mid, uid)
        assert res is not None and res.meeting_context_count == 0

        db_ok = MagicMock()
        db_ok.table.return_value = _tbl([{
            "id": str(mid), "workspace_id": str(wid), "lifecycle": "active",
            "visibility": "workspace", "ai_processing": True,
        }])
        assert ca._check_scoped_meeting_access(db_ok, wid, mid, uid) is None

        db_err = MagicMock()
        db_err.table.side_effect = RuntimeError("db err")
        assert ca._check_scoped_meeting_access(db_err, wid, mid, uid) is None

    def test_prepare_messages_record_llm_run_and_chunk_to_text(self):
        msgs = ca._prepare_chat_messages(
            "<workspace_meetings_data/>",
            "hello",
            [ChatMessage(role="user", content="hi"), ChatMessage(role="assistant", content="hey")],
            system_prompt="SYS",
        )
        assert len(msgs) == 5

        # _record_llm_run: no meetings, and insert exception
        db = MagicMock()
        ca._record_llm_run(db, [], {}, 10, "h")
        db.table.return_value.insert.return_value.execute.side_effect = RuntimeError("fail")
        ca._record_llm_run(db, [{"id": "m1"}], {"input_tokens": 1}, 10, "h")

        # _chunk_to_text variants
        assert ca._chunk_to_text(SimpleNamespace(content="abc")) == "abc"
        assert ca._chunk_to_text(SimpleNamespace(content=["a", {"type": "text", "text": "b"}, {"type": "other"}])) == "ab"
        assert ca._chunk_to_text(SimpleNamespace(content=123)) == ""

    def test_resolve_citations_and_followups_all_branches(self):
        meetings = [{"id": "m1", "title": "Sync"}, {"id": "m2", "title": "Retro"}]
        tasks = [
            {"id": "t1", "meeting_id": "m1", "title": "Deploy API", "status": "todo", "source_excerpt": "Deploy API today"},
            {"id": "t2", "meeting_id": "m1", "title": "Write Tests", "status": "todo", "source_excerpt": "Write Tests"},
        ]
        items = [{"meeting_id": "m2", "type": "decision", "source_excerpt": "Retro decision"}]

        # Bad JSON in meta + fallback title matching + meeting citation + empty meta
        cits, fups = ca._resolve_citations_and_followups(
            "We need to Deploy API soon.",
            "{bad-json}",
            meetings,
            tasks,
            items,
        )
        assert len(cits) == 1 and cits[0].task_id == "t1"
        assert fups == ca.DEFAULT_CHAT_FOLLOWUPS

        # Valid JSON with missing task_id, valid task_id, missing meeting_id, already cited meeting_id, new meeting_id
        meta = (
            '{"cited_task_ids":["missing","t1"],'
            '"cited_meeting_ids":["missing-m","m1","m2"],'
            '"suggested_followups":["Q1"]}'
        )
        cits2, fups2 = ca._resolve_citations_and_followups("Answer", meta, meetings, tasks, items)
        assert len(cits2) == 2
        assert fups2 == ["Q1"]

        # Blank meta_raw & answer with no matching task
        cits3, _ = ca._resolve_citations_and_followups("Nothing", "   ", meetings, tasks, items)
        assert cits3 == []

        # Non-JSON meta_raw + meeting with no excerpt items
        assert ca._resolve_citations_and_followups("Nothing", "no braces", meetings, tasks, items)[0] == []
        cits4, _ = ca._resolve_citations_and_followups(
            "Nothing",
            '{"cited_meeting_ids":["m1"]}',
            meetings,
            tasks,
            [],
        )
        assert cits4 == []

        # Cap at 6 citations and deduplicate identical citations
        many_tasks = [
            {"id": f"tx{i}", "meeting_id": "m1", "title": f"Task {i}", "status": "todo", "source_excerpt": f"Ex {i}"}
            for i in range(8)
        ]
        many_meta = '{"cited_task_ids":["tx0","tx0","tx1","tx2","tx3","tx4","tx5","tx6"]}'
        cits5, _ = ca._resolve_citations_and_followups("Answer", many_meta, meetings, many_tasks, [])
        assert len(cits5) == 6

    def test_answer_workspace_chat_all_branches(self):
        wid, uid, mid = uuid4(), uuid4(), uuid4()
        db = MagicMock()
        meetings = [{"id": str(mid), "title": "Sync", "starts_at": "2026-12-01T10:00:00Z", "participants": []}]

        # 1. Blocked by scoped meeting access
        blocked = ChatResponse(answer="Blocked")
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=blocked):
            assert ca.answer_workspace_chat(wid, uid, "q", [], meeting_id=mid).answer == "Blocked"

        # 2. No accessible meetings
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=([], [], [], [])):
            res_none = ca.answer_workspace_chat(wid, uid, "q", [])
            assert res_none.meeting_context_count == 0

        # 3. Bedrock not configured -> fallback
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=False):
            res_nobed = ca.answer_workspace_chat(wid, uid, "q", [])
            assert "Sync" in res_nobed.answer

        # 4. context_xml is None -> fallback
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant._cap_context_xml", return_value=None):
            res_cap = ca.answer_workspace_chat(wid, uid, "q", [])
            assert "Sync" in res_cap.answer

        # 5. parsed is None -> raises ValueError caught -> fallback; and valid parsed -> ChatResponse
        bad_llm = MagicMock()
        bad_llm.invoke.return_value = {"parsed": None}
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant.reserve_chat_turn"), \
             patch("app.services.llm.chat_assistant.update_conversation_summary", return_value="Summary"), \
             patch("app.services.llm.chat_assistant.create_copilot_model", return_value=bad_llm):
            res_fail = ca.answer_workspace_chat(wid, uid, "q", [])
            assert res_fail.conversation_summary == "Summary"

        good_llm = MagicMock()
        good_llm.invoke.return_value = {
            "parsed": ca.StructuredChatOutput(
                answer="All good",
                citations=[ca.StructuredCitation(source_type="meeting", excerpt="Ex")],
                suggested_followups=[],
            ),
            "raw": SimpleNamespace(usage_metadata={"input_tokens": 10, "output_tokens": 5}),
        }
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant.reserve_chat_turn"), \
             patch("app.services.llm.chat_assistant.update_conversation_summary", return_value=None), \
             patch("app.services.llm.chat_assistant.create_copilot_model", return_value=good_llm):
            res_ok = ca.answer_workspace_chat(wid, uid, "q", [])
            assert res_ok.answer == "All good"
            assert res_ok.suggested_followups == ca.DEFAULT_CHAT_FOLLOWUPS

    def test_stream_workspace_chat_remaining_branches(self):
        wid, uid, mid = uuid4(), uuid4(), uuid4()
        db = MagicMock()
        meetings = [{"id": str(mid), "title": "Sync", "starts_at": "2026-12-01T10:00:00Z", "participants": []}]

        # 1. No meetings
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=([], [], [], [])):
            evs = list(ca.stream_workspace_chat(wid, uid, "q", []))
            assert evs[-1]["type"] == "done" and evs[-1]["response"].meeting_context_count == 0

        # 2. Bedrock not configured
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=False):
            evs = list(ca.stream_workspace_chat(wid, uid, "q", []))
            assert "Sync" in evs[-1]["response"].answer

        # 3. _cap_context_xml is None
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant._cap_context_xml", return_value=None):
            evs = list(ca.stream_workspace_chat(wid, uid, "q", []))
            assert "Sync" in evs[-1]["response"].answer

        # 4. Short stream without metadata marker + empty chunk + usage_metadata + empty answer error
        short_model = MagicMock()
        short_model.stream.return_value = iter([
            SimpleNamespace(content="", usage_metadata={"input_tokens": 5}),
            SimpleNamespace(content="Short reply."),
        ])
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant.reserve_chat_turn"), \
             patch("app.services.llm.chat_assistant.create_copilot_stream_model", return_value=short_model):
            evs = list(ca.stream_workspace_chat(wid, uid, "q", []))
            assert evs[-1]["response"].answer == "Short reply."

        # 5. Stream with metadata marker at start (visible == "") and trailing metadata chunks
        meta_stream = MagicMock()
        meta_stream.stream.return_value = iter([
            SimpleNamespace(content=f"{ca.METADATA_MARKER}\n" + '{"suggested_followups":'),
            SimpleNamespace(content='["Next?"]}'),
        ])
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant.reserve_chat_turn"), \
             patch("app.services.llm.chat_assistant.create_copilot_stream_model", return_value=meta_stream):
            evs_m = list(ca.stream_workspace_chat(wid, uid, "q", []))
            assert "Sync" in evs_m[-1]["response"].answer

        empty_model = MagicMock()
        empty_model.stream.return_value = iter([SimpleNamespace(content="   ")])
        with patch("app.services.llm.chat_assistant.get_supabase_client", return_value=db), \
             patch("app.services.llm.chat_assistant._check_scoped_meeting_access", return_value=None), \
             patch("app.services.llm.chat_assistant._load_workspace_meeting_data", return_value=(meetings, [], [], [])), \
             patch("app.services.llm.chat_assistant.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.chat_assistant.reserve_chat_turn"), \
             patch("app.services.llm.chat_assistant.create_copilot_stream_model", return_value=empty_model):
            evs = list(ca.stream_workspace_chat(wid, uid, "q", []))
            assert "Sync" in evs[-1]["response"].answer
