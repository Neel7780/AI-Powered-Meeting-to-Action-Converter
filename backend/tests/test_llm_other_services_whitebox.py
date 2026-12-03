"""White-box unit tests for workspace_chat, summary_service, and followup_generator."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage

from app.core.config import settings
from app.schemas.chat import ChatMessage, ChatResponse
from app.schemas.followup import FollowUpTone
from app.services.llm import followup_generator as fg
from app.services.llm import summary_service as ss
from app.services.llm import workspace_chat as wc


class TestWorkspaceChatWhiteBox:
    def test_reserve_chat_turn_all_outcomes(self):
        wid, uid = uuid4(), uuid4()
        db = MagicMock()

        db.rpc.return_value.execute.side_effect = RuntimeError("rpc down")
        with patch("app.services.llm.workspace_chat.get_supabase_client", return_value=db):
            with pytest.raises(HTTPException) as exc:
                wc.reserve_chat_turn(wid, uid)
            assert exc.value.status_code == 503

        db.rpc.return_value.execute.side_effect = None
        db.rpc.return_value.execute.return_value.data = "denied"
        with patch("app.services.llm.workspace_chat.get_supabase_client", return_value=db):
            with pytest.raises(HTTPException) as exc:
                wc.reserve_chat_turn(wid, uid)
            assert exc.value.status_code == 404

        db.rpc.return_value.execute.return_value.data = "ok"
        with patch("app.services.llm.workspace_chat.get_supabase_client", return_value=db):
            wc.reserve_chat_turn(wid, uid)

    def test_update_conversation_summary_exception_falls_back(self, monkeypatch):
        monkeypatch.setattr(settings, "AWS_BEARER_TOKEN_BEDROCK", "tok")
        monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["bedrock"])
        with patch("app.services.llm.workspace_chat.create_copilot_model", side_effect=RuntimeError("boom")):
            out = wc.update_conversation_summary(
                "<conversation_summary>Prior note</conversation_summary>",
                [ChatMessage(role="user", content="msg")],
            )
        assert out == "Prior note"

    def test_answer_work_question_unconfigured_slack_tools_and_summary(self, monkeypatch):
        wid, uid = uuid4(), uuid4()

        monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", [])
        with pytest.raises(HTTPException) as exc:
            wc.answer_work_question(wid, uid, "Explain sprint velocity", [])
        assert exc.value.status_code == 503

        monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["bedrock"])
        monkeypatch.setattr(settings, "AWS_BEARER_TOKEN_BEDROCK", "tok")
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)

        # 1. Slack tool loop: unknown tool, string tool output, final text answer
        step1 = AIMessage(
            content="",
            tool_calls=[
                {"id": "c1", "name": "unknown_tool", "args": {}},
                {"id": "c2", "name": "slack_list_allowed_channels", "args": {}},
            ],
        )
        step2 = AIMessage(content="Channels: #general", tool_calls=[])
        with (
            patch("app.services.llm.workspace_chat.reserve_chat_turn"),
            patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=["tool"]),
            patch("app.services.llm.workspace_chat.invoke_github_agent_step", side_effect=[step1, step2]),
            patch("app.services.slack.agent_tools.execute_slack_agent_tool", return_value='{"channels":[]}'),
        ):
            res = wc.answer_work_question(
                wid,
                uid,
                "Check slack channels",
                [ChatMessage(role="assistant", content="prev")],
                summary="Rolling memory",
            )
        assert res.answer == "Channels: #general"
        assert res.conversation_summary == "Rolling memory"

        # 2. Slack tool returns ChatResponse directly + empty final_msg falls back to WorkReply
        direct_resp = ChatResponse(answer="Direct Slack reply")
        step_direct = AIMessage(
            content="",
            tool_calls=[{"id": "c1", "name": "slack_list_allowed_channels", "args": {}}],
        )
        with (
            patch("app.services.llm.workspace_chat.reserve_chat_turn"),
            patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=["tool"]),
            patch("app.services.llm.workspace_chat.invoke_github_agent_step", return_value=step_direct),
            patch("app.services.slack.agent_tools.execute_slack_agent_tool", return_value=direct_resp),
        ):
            res_direct = wc.answer_work_question(wid, uid, "slack status", [])
        assert res_direct.answer == "Direct Slack reply"

        empty_final = AIMessage(content="   ", tool_calls=[])
        with (
            patch("app.services.llm.workspace_chat.reserve_chat_turn"),
            patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=["tool"]),
            patch("app.services.llm.workspace_chat.invoke_github_agent_step", return_value=empty_final),
            patch("app.services.llm.workspace_chat.invoke_copilot", return_value=wc.WorkReply(in_scope=True, answer="Fallback work")),
        ):
            assert wc.answer_work_question(wid, uid, "slack empty answer", []).answer == "Fallback work"

        # 3. Slack tool step raises HTTPException -> propagated; generic Exception -> falls back to WorkReply
        with (
            patch("app.services.llm.workspace_chat.reserve_chat_turn"),
            patch("app.services.slack.agent_tools.build_slack_agent_tools", side_effect=HTTPException(429, "limit")),
        ):
            with pytest.raises(HTTPException) as exc:
                wc.answer_work_question(wid, uid, "slack limit", [])
            assert exc.value.status_code == 429

        with (
            patch("app.services.llm.workspace_chat.reserve_chat_turn"),
            patch("app.services.slack.agent_tools.build_slack_agent_tools", side_effect=RuntimeError("oops")),
            patch("app.services.llm.workspace_chat.invoke_copilot", return_value=wc.WorkReply(in_scope=True, answer="Work reply")),
        ):
            res_fb = wc.answer_work_question(wid, uid, "slack fallback", [], summary="Mem")
            assert res_fb.answer == "Work reply"

        # 4. Slack tools empty -> falls through to WorkReply
        with (
            patch("app.services.llm.workspace_chat.reserve_chat_turn"),
            patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[]),
            patch("app.services.llm.workspace_chat.invoke_copilot", return_value=wc.WorkReply(in_scope=True, answer="Normal")),
        ):
            assert wc.answer_work_question(wid, uid, "slack empty", []).answer == "Normal"

    def test_tools_noop_parse_and_invoke_wrappers(self):
        assert wc._noop_tool(x=1) == ""
        assert wc.build_github_tools(set(), False, include_writes=False) == []
        full_tools = wc.build_github_tools(
            {"read_repository", "read_issues", "read_pull_requests", "create_issues", "comment", "create_branch", "open_pull_request"},
            True,
            include_writes=True,
        )
        assert len(full_tools) == 9
        partial_writes = wc.build_github_tools({"read_repository"}, False, include_writes=True)
        assert len(partial_writes) == 1

        with patch("app.services.llm.workspace_chat.invoke_copilot", return_value=wc.GitHubIntent(action="read_repository")) as mock_ic:
            assert wc.parse_github_request("info", "org/repo").action == "read_repository"
            mock_ic.assert_called_once()

        good_tool_model = MagicMock()
        good_tool_model.invoke.return_value = AIMessage(content="ok")
        with patch("app.services.llm.workspace_chat.create_tool_model", return_value=good_tool_model):
            assert wc.invoke_github_agent_step([HumanMessage(content="hi")]).content == "ok"

        bad_tool_model = MagicMock()
        bad_tool_model.invoke.return_value = "not-ai-message"
        with patch("app.services.llm.workspace_chat.create_tool_model", return_value=bad_tool_model):
            with pytest.raises(HTTPException) as exc:
                wc.invoke_github_agent_step([HumanMessage(content="hi")])
            assert exc.value.status_code == 503

        good_cop = MagicMock()
        good_cop.invoke.return_value = wc.WorkReply(in_scope=True, answer="yes")
        with patch("app.services.llm.workspace_chat.create_copilot_model", return_value=good_cop):
            assert wc.invoke_copilot(wc.WorkReply, [HumanMessage(content="hi")]).answer == "yes"

        bad_cop = MagicMock()
        bad_cop.invoke.return_value = {"wrong": True}
        with patch("app.services.llm.workspace_chat.create_copilot_model", return_value=bad_cop):
            with pytest.raises(HTTPException) as exc:
                wc.invoke_copilot(wc.WorkReply, [HumanMessage(content="hi")])
            assert exc.value.status_code == 503


class TestSummaryServiceWhiteBox:
    def test_speaker_insights_and_llm_helpers(self):
        assert ss.calculate_real_speaker_insights([], []) == []
        insights = ss.calculate_real_speaker_insights(
            [{"speaker_name": "Alice", "start_ms": None, "end_ms": None, "text": "Short note"}],
            [],
        )
        assert insights[0].key_contribution.startswith("Contributed")

        with patch("app.services.llm.summary_service.llm_is_configured", return_value=False):
            assert ss._try_llm_summary_and_chapters("T", "2026-01-01", "Alice: hi") is None

        mock_sm = MagicMock()
        mock_sm.invoke.return_value = "not-summary-model"
        with (
            patch("app.services.llm.summary_service.llm_is_configured", return_value=True),
            patch("app.services.llm.summary_service.create_structured_model", return_value=mock_sm),
        ):
            assert ss._try_llm_summary_and_chapters("T", "2026-01-01", "Alice: hi") is None

        good_bundle = ss.LLMSummaryAndChapters(overview="Done")
        mock_sm.invoke.return_value = good_bundle
        with (
            patch("app.services.llm.summary_service.llm_is_configured", return_value=True),
            patch("app.services.llm.summary_service.create_structured_model", return_value=mock_sm),
        ):
            assert ss._try_llm_summary_and_chapters("T", "2026-01-01", "Alice: hi") is good_bundle

        mock_sm.invoke.side_effect = RuntimeError("bedrock down")
        with (
            patch("app.services.llm.summary_service.llm_is_configured", return_value=True),
            patch("app.services.llm.summary_service.create_structured_model", return_value=mock_sm),
        ):
            assert ss._try_llm_summary_and_chapters("T", "2026-01-01", "Alice: hi") is None

        assert ss._build_canonical_text(None, [{"speaker_name": "Bob", "text": "Ready"}]) == "Bob: Ready"

    def test_summary_and_chapters_deterministic_edge_branches(self):
        mid = str(uuid4())
        meeting = {"id": mid, "title": "Sync"}
        # Canonical text only, no segments -> hits `not segments` branches & empty takeaways fallback
        sum_only_text = ss._build_summary_from_llm(
            meeting, {"canonical_text": "Alice: Hello"}, [], [], None
        )
        assert "Reviewed meeting discussion" in sum_only_text.takeaways[0]

        # Segments with action items, no decisions -> hits line 302 outcomes fallback
        segs = [{"speaker_name": "Alice", "text": "Do task", "start_ms": 5000, "end_ms": 3000}]
        sum_act = ss._build_summary_from_llm(
            meeting, None, segs, [{"id": "a1", "type": "action", "task": "Do task"}], None
        )
        assert "action item(s) captured" in sum_act.outcomes[0]

        # Chapters with empty segments -> 0 chapters
        assert ss._build_chapters_from_llm(meeting, [], [], None).chapter_count == 0

        # Chapters with items lacking source_start_ms and last_s <= start_s (411)
        chaps = ss._build_chapters_from_llm(
            meeting,
            segs,
            [{"id": "a1", "type": "action", "source_start_ms": None}],
            None,
        )
        assert chaps.chapter_count == 1
        assert chaps.chapters[0].duration_seconds == 30

        # generate_summary_and_chapters_bundle when ai_processing=False
        s_res, c_res, heading = ss.generate_summary_and_chapters_bundle(
            {**meeting, "ai_processing": False},
            {"canonical_text": "Alice: Hello"},
            segs,
            [],
        )
        assert heading is None and s_res.model_used == "deterministic-grounded" and c_res.chapter_count == 1


class TestFollowupGeneratorWhiteBox:
    def test_load_meeting_context_demo_and_error_paths(self):
        mid = uuid4()
        db = MagicMock()
        db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []

        with patch("app.services.llm.followup_generator.get_supabase_client", return_value=db):
            demo_ctx = fg._load_meeting_context(mid, allow_demo_fallback=True)
            assert demo_ctx["id"] == str(mid)

            with pytest.raises(fg.MeetingNotFoundError):
                fg._load_meeting_context(mid, allow_demo_fallback=False)

        db_err = MagicMock()
        db_err.table.side_effect = RuntimeError("db crash")
        with patch("app.services.llm.followup_generator.get_supabase_client", return_value=db_err):
            assert fg._load_meeting_context(mid, allow_demo_fallback=True)["id"] == str(mid)
            with pytest.raises(fg.MeetingContextLoadError):
                fg._load_meeting_context(mid, allow_demo_fallback=False)

        # Non-attending assignee + task_ids empty branch
        def router_non_att(name):
            t = MagicMock()
            for m in ("select", "eq", "in_", "limit"):
                getattr(t, m).return_value = t
            if name == "meetings":
                t.execute.return_value.data = [{"id": str(mid), "title": "Sync", "organiser_id": "u-org"}]
            elif name == "meeting_participants":
                t.execute.return_value.data = [{"id": "mp1", "user_id": "u-org", "external_name": None}]
            elif name == "tasks":
                t.execute.return_value.data = [{"id": "t1", "title": "Fix bug"}]
            elif name == "task_assignees":
                t.execute.return_value.data = [
                    {"task_id": "t1", "user_id": "u-non-att", "is_primary": True},
                    {"task_id": "t2", "user_id": None, "is_primary": True},
                ]
            elif name == "profiles":
                t.execute.return_value.data = [
                    {"id": "u-org", "display_name": "Org", "email": "org@e.com"},
                    {"id": "u-non-att", "display_name": "NonAtt", "email": "na@e.com"},
                ]
            else:
                t.execute.return_value.data = []
            return t

        db_na = MagicMock()
        db_na.table.side_effect = router_non_att
        with patch("app.services.llm.followup_generator.get_supabase_client", return_value=db_na):
            ctx = fg._load_meeting_context(mid)
        assert any(p["is_attendee"] is False for p in ctx["participants"])

        # ACTION_FOCUSED & CHAT tones in _build_deterministic_followup
        _, action_body = fg._build_deterministic_followup(ctx, None, None, FollowUpTone.ACTION_FOCUSED)
        assert "Deliverables & Action Matrix" in action_body
        _, chat_body = fg._build_deterministic_followup(ctx, None, None, FollowUpTone.CHAT)
        assert "Who's doing what" in chat_body

    def test_deterministic_formatting_markdown_extract_and_whatsapp(self):
        ctx = {
            "title": "Sync",
            "participants": [{"user_id": "u1", "name": "Alice"}],
            "tasks": [],
            "decisions": [],
        }
        sub, body = fg._build_deterministic_followup(ctx, UUID("11111111-1111-1111-1111-111111111111"), None, FollowUpTone.EXECUTIVE)
        # No matching user_id in ctx -> target stays None, no tasks -> "No open action items"
        assert "No open action items" in body

        sub2, body2 = fg._build_deterministic_followup(
            {"title": "Sync", "participants": [{"user_id": "00000000-0000-0000-0000-000000000001", "name": "Alice"}], "tasks": [], "decisions": []},
            UUID("00000000-0000-0000-0000-000000000001"),
            None,
            FollowUpTone.EXECUTIVE,
        )
        assert "Alice" in sub2

        # Markdown HTML rendering for H1 and other blocks
        rendered = fg._render_markdown_body_html("# Top Heading\n\n---\n- [x] Done")
        assert "<h1 " in rendered and "<hr " in rendered

        # _extract_llm_text list / dict / non-str / literal \n
        assert fg._extract_llm_text(["Hi ", {"type": "text", "text": "there"}, {"text": "!"}, {"other": 1}]) == "Hi there!"
        assert fg._extract_llm_text(123) == "123"
        assert fg._extract_llm_text("line1\\nline2") == "line1\nline2"

        # _parse_subject_and_body branches
        assert fg._parse_subject_and_body("SUBJECT: Custom\n---BODY---\nHello", "M") == ("Custom", "Hello")
        assert fg._parse_subject_and_body("Subject: Line1\nBody", "M") == ("Line1", "Body")
        assert fg._parse_subject_and_body("Short Title\nLine 2\nLine 3", "M") == ("Short Title", "Line 2\nLine 3")
        assert fg._parse_subject_and_body("# Markdown Heading", "M")[0] == "[ActionPulse] Follow-Up: M"

        # _generate_whatsapp_url checkboxes, dividers & empty-labeled table row
        wa = fg._generate_whatsapp_url("Sub", "---\n- [x] Done\n- Bullet\nPlain\n| H1 |\n| --- |\n|  |")
        assert "wa.me" in wa

        # targeted by target_name not matching raises UnresolvedFollowUpTargetError
        with patch("app.services.llm.followup_generator._load_meeting_context", return_value={"id": str(uuid4()), "title": "S", "participants": []}):
            with pytest.raises(fg.UnresolvedFollowUpTargetError):
                fg.generate_meeting_followup(uuid4(), target_name="Nobody")

    def test_generate_meeting_followup_targeted_name_non_attendee_and_no_ai(self):
        mid = uuid4()
        ctx = {
            "id": str(mid),
            "title": "Sync",
            "ai_processing": False,
            "participants": [
                {"participant_id": None, "user_id": "u1", "name": "Alice", "email": "a@e.com", "is_attendee": False},
                {"participant_id": "mp2", "user_id": "u2", "name": "Bob", "email": "b@e.com", "is_attendee": True},
                {"participant_id": "mp3", "user_id": "u3", "name": "Bob Dup", "email": "b@e.com", "is_attendee": True},
            ],
            "tasks": [{"owner_id": "u1", "title": "Task", "owner_name": "Alice", "deadline": "None", "priority": "normal"}],
            "decisions": [],
        }
        with patch("app.services.llm.followup_generator._load_meeting_context", return_value=ctx):
            # Targeted by target_name
            r1 = fg.generate_meeting_followup(mid, target_name="Alice")
            assert r1.recipient_emails == ["a@e.com"]

            # Team-wide deduplicates email and skips non-attendees
            r2 = fg.generate_meeting_followup(mid)
            assert r2.recipient_emails == ["b@e.com"]

            # CHAT fallback with decisions populated (covers followup_generator.py line 316)
            ctx_chat = {**ctx, "decisions": [{"text": "Ship on Friday"}]}
            with patch("app.services.llm.followup_generator._load_meeting_context", return_value=ctx_chat):
                r3 = fg.generate_meeting_followup(mid, tone=fg.FollowUpTone.CHAT)
                assert "Ship on Friday" in r3.content_markdown

    def test_workspace_chat_slack_tool_edges_and_summary(self, monkeypatch):
        from langchain_core.messages import AIMessage
        from app.schemas.chat import ChatMessage
        from app.core.config import settings
        import app.services.llm.workspace_chat as wc_mod
        from app.services.llm.workspace_chat import (
            ConversationSummaryOutput,
            WorkReply,
            answer_work_question,
            update_conversation_summary,
        )

        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        monkeypatch.setattr(wc_mod.settings, "SLACK_INTEGRATION_ENABLED", True)
        wid, uid = uuid4(), uuid4()
        # Non-empty summary returned vs empty
        with patch("app.services.llm.workspace_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.workspace_chat.create_copilot_model") as m_cm:
            m_cm.return_value.invoke.return_value = ConversationSummaryOutput(summary="Condensed context")
            assert update_conversation_summary("old", [ChatMessage(role="user", content="hello")]) == "Condensed context"

        # Slack tool loop: unknown tool, multi-step text answer & empty answer fallback
        with patch("app.services.llm.workspace_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.workspace_chat.reserve_chat_turn"), \
             patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[MagicMock(name="t")]), \
             patch("app.services.llm.workspace_chat.invoke_github_agent_step", side_effect=[
                 AIMessage(content="", tool_calls=[{"id": "1", "name": "bogus", "args": {}}, {"id": "2", "name": "slack_draft_message", "args": {"destination": "#eng"}}]),
                 AIMessage(content="Posted preview."),
             ]), \
             patch("app.services.slack.agent_tools.execute_slack_agent_tool", return_value="Preview"):
            res = answer_work_question(wid, uid, "check slack channels", [], summary="Prev summary")
            assert "Posted preview" in res.answer

        # Empty final answer falls back to structured model
        with patch("app.services.llm.workspace_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.llm.workspace_chat.reserve_chat_turn"), \
             patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[MagicMock(name="t")]), \
             patch("app.services.llm.workspace_chat.invoke_github_agent_step", return_value=AIMessage(content="")), \
             patch("app.services.llm.workspace_chat.create_copilot_model") as m_cm2:
            m_cm2.return_value.invoke.return_value = WorkReply(in_scope=True, answer="Fallback answer")
            res2 = answer_work_question(wid, uid, "slack help", [])
            assert "Fallback answer" in res2.answer
