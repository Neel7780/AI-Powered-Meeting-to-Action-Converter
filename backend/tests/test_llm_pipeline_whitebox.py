"""White-box unit tests for app/services/llm/{bedrock,chain,runner,refine,validate}.py."""

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from app.core.config import settings
from app.services.llm.bedrock import (
    _create_gemini_model,
    _structured,
    create_chat_model,
    create_copilot_model,
    create_copilot_stream_model,
    create_structured_model,
    create_tool_model,
)
from app.services.llm.chain import LLMCall, _structured_model, refine
from app.services.llm.prompt import LLMExtraction, LLMItem
from app.services.llm.refine import _format_items_summary, run_refinement
from app.services.llm.runner import _load_members, run_extraction
from app.services.llm.validate import validate_items


class TestBedrockWhiteBox:
    def test_tool_stream_gemini_and_structured_wrappers(self, monkeypatch):
        monkeypatch.setattr(settings, "AWS_BEARER_TOKEN_BEDROCK", "tok")
        monkeypatch.setattr(settings, "AWS_REGION", "us-east-1")
        monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
        monkeypatch.setattr(settings, "GEMINI_API_KEY", "gem-key")
        monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-2.5-flash")
        monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["bedrock", "gemini"])

        fake_bedrock = MagicMock()
        fake_bedrock.bind_tools.return_value = "bound-model"
        with patch("app.services.llm.bedrock._create_bedrock_model", return_value=fake_bedrock):
            assert create_tool_model(["tool_a"]) == "bound-model"
            assert create_tool_model() is fake_bedrock

        stream_model = create_copilot_stream_model(temperature=0.2)
        assert stream_model is not None
        assert create_copilot_model(LLMExtraction) is not None

        with patch("langchain_google_genai.ChatGoogleGenerativeAI") as mock_gem_cls:
            _create_gemini_model(0.3)
            mock_gem_cls.assert_called_once()

        # Gemini-only paths for create_chat_model & create_structured_model
        monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["gemini"])
        with patch("app.services.llm.bedrock._create_gemini_model", return_value=fake_bedrock):
            assert create_chat_model() is fake_bedrock
            assert create_structured_model(LLMExtraction) is not None

        # Neither configured raises ValueError in create_structured_model
        monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", [])
        with pytest.raises(ValueError, match="must be configured"):
            create_structured_model(LLMExtraction)

        # _structured include_raw=True validation
        dummy_model = MagicMock()
        dummy_model.with_structured_output.side_effect = lambda schema, include_raw=False: RunnableLambda(
            lambda x: {"parsed": None, "raw": "bad"} if x == "fail" else {"parsed": {"ok": 1}, "raw": "good"}
        )
        chain = _structured(dummy_model, LLMExtraction, True, "bedrock", "nova")
        with pytest.raises(ValueError, match="did not match"):
            chain.invoke("fail")
        res = chain.invoke("ok")
        assert res["provider"] == "bedrock" and res["model_version"] == "nova"


class TestChainWhiteBox:
    def test_structured_model_double_schema_failure_and_refine(self, monkeypatch):
        with patch("app.services.llm.chain.create_structured_model", return_value="sm") as mock_csm:
            assert _structured_model() == "sm"
            mock_csm.assert_called_once_with(LLMExtraction, include_raw=True)

        raw = AIMessage(content="bad", usage_metadata={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7})
        fake_model = MagicMock()
        fake_model.invoke.return_value = {"raw": raw, "parsed": None, "parsing_error": "bad json"}
        with patch("app.services.llm.chain._structured_model", return_value=fake_model):
            res, calls = refine({
                "title": "Sync",
                "meeting_date": "2026-12-01",
                "weekday": "Tuesday",
                "timezone": "UTC",
                "roster": "M1: Alice",
                "approved_items": "None",
                "pending_items": "None",
                "manager_feedback": "Fix deadlines",
                "transcript": "Alice: Ship it.",
            })
        assert res is None
        assert len(calls) == 2
        assert all(c.error_code == "schema_mismatch" for c in calls)


class TestRunnerWhiteBox:
    def test_load_members_empty(self):
        db = MagicMock()
        db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        assert _load_members(db, "ws-1") == []

    def test_run_extraction_all_branches(self):
        mid = str(uuid4())
        base_meeting = {
            "id": mid,
            "workspace_id": "ws-1",
            "title": "Meet - abc-defg-hij",
            "starts_at": "2026-12-01T10:00:00+00:00",
            "timezone": "Bad/Timezone",
        }

        def make_db(
            items_data=None,
            dep_fail=False,
            title_fail=False,
            crash_on_meeting=False,
            crash_on_fail_update=False,
        ):
            db = MagicMock()

            def table(name):
                t = MagicMock()
                sel = MagicMock()
                sel.eq.return_value = sel
                sel.in_.return_value = sel
                sel.order.return_value = sel
                t.select.return_value = sel
                ins = MagicMock()
                t.insert.return_value = ins
                upd = MagicMock()
                upd.eq.return_value = upd
                t.update.return_value = upd
                if name == "meetings":
                    if crash_on_meeting:
                        sel.execute.side_effect = RuntimeError("db down")
                        if crash_on_fail_update:
                            upd.execute.side_effect = RuntimeError("still down")
                    else:
                        sel.execute.return_value.data = [base_meeting]
                        if title_fail:
                            def update_side(payload):
                                u = MagicMock()
                                u.eq.return_value = u
                                if "title" in payload:
                                    u.execute.side_effect = RuntimeError("title err")
                                return u
                            t.update.side_effect = update_side
                elif name == "transcripts":
                    sel.execute.return_value.data = [{"id": "tr-1", "canonical_text": "Alice: Do A then Do B"}]
                elif name == "transcript_segments":
                    sel.execute.return_value.data = []
                elif name == "workspace_members":
                    sel.execute.return_value.data = []
                elif name == "extracted_items":
                    ins.execute.return_value.data = items_data or []
                    if dep_fail:
                        upd.execute.side_effect = RuntimeError("dep err")
                return t

            db.table.side_effect = table
            return db

        # 1. result is None -> marks failed
        db1 = make_db()
        with (
            patch("app.services.llm.runner.get_supabase_client", return_value=db1),
            patch("app.services.llm.runner.extract", return_value=(None, [LLMCall(1, 1, 10, "h", "err")])),
        ):
            run_extraction(mid)

        # 2. result valid but validate_items returns []
        db2 = make_db()
        with (
            patch("app.services.llm.runner.get_supabase_client", return_value=db2),
            patch("app.services.llm.runner.extract", return_value=(LLMExtraction(items=[], meeting_title="Sprint Review"), [LLMCall(1, 1, 10, "h")])),
            patch("app.services.llm.runner.validate_items", return_value=[]),
        ):
            run_extraction(mid)

        # 3. rows with depends_on_index + dep update failure + title update failure
        db3 = make_db(items_data=[{"id": "i1"}, {"id": "i2"}], dep_fail=True, title_fail=True)
        rows = [
            {"task": "Task A", "uncertainty_flag": False, "depends_on_index": None},
            {"task": "Task B", "uncertainty_flag": False, "depends_on_index": 0},
        ]
        with (
            patch("app.services.llm.runner.get_supabase_client", return_value=db3),
            patch("app.services.llm.runner.extract", return_value=(LLMExtraction(items=[], meeting_title="Release Sync"), [LLMCall(1, 1, 10, "h")])),
            patch("app.services.llm.runner.validate_items", return_value=rows),
        ):
            run_extraction(mid)

        # 4. outer crash + fail-status update succeeds, and fail-status update fails
        db4 = make_db(crash_on_meeting=True, crash_on_fail_update=False)
        with patch("app.services.llm.runner.get_supabase_client", return_value=db4):
            run_extraction(mid)

        db5 = make_db(crash_on_meeting=True, crash_on_fail_update=True)
        with patch("app.services.llm.runner.get_supabase_client", return_value=db5):
            run_extraction(mid)


class TestRefineAndValidateWhiteBox:
    def test_format_items_summary_branches(self):
        assert _format_items_summary([], {}) == "None"
        uid = str(uuid4())
        out = _format_items_summary(
            [{"task": "Audit", "owner_user_id": uid, "source_excerpt": "Do audit"}],
            {uid: "Alice"},
        )
        assert "Owner: Alice" in out

    def test_run_refinement_error_and_edge_branches(self):
        mid = str(uuid4())
        db = MagicMock()

        # 1. Meeting not found
        db.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        with patch("app.services.llm.refine.get_supabase_client", return_value=db):
            with pytest.raises(ValueError, match="not found"):
                run_refinement(mid, "feedback")

        # 2. Transcript not found
        def tbl_no_tr(name):
            t = MagicMock()
            t.select.return_value = t
            t.eq.return_value = t
            t.execute.return_value.data = [{"id": mid, "workspace_id": "w1"}] if name == "meetings" else []
            return t

        db.table.side_effect = tbl_no_tr
        with patch("app.services.llm.refine.get_supabase_client", return_value=db):
            with pytest.raises(ValueError, match="No transcript"):
                run_refinement(mid, "feedback")

        # 3. Bad timezone + llm_runs insert fails + result is None -> RuntimeError
        def tbl_full(name, *, result_rows=None, dep_fail=False):
            t = MagicMock()
            sel = MagicMock()
            sel.eq.return_value = sel
            sel.in_.return_value = sel
            sel.order.return_value = sel
            t.select.return_value = sel
            del_q = MagicMock()
            del_q.eq.return_value = del_q
            t.delete.return_value = del_q
            upd_q = MagicMock()
            upd_q.eq.return_value = upd_q
            t.update.return_value = upd_q
            ins_q = MagicMock()
            t.insert.return_value = ins_q
            if name == "meetings":
                sel.execute.return_value.data = [{
                    "id": mid, "workspace_id": "w1", "title": "Sync",
                    "timezone": "Invalid/TZ", "starts_at": "2026-12-01T10:00:00+00:00",
                }]
            elif name == "transcripts":
                sel.execute.return_value.data = [{"id": "tr-1", "canonical_text": "Alice: Ship"}]
            elif name == "transcript_segments":
                sel.execute.return_value.data = []
            elif name == "workspace_members":
                sel.execute.return_value.data = []
            elif name == "extracted_items":
                sel.execute.return_value.data = []
                ins_q.execute.return_value.data = result_rows or []
                if dep_fail:
                    upd_q.execute.side_effect = RuntimeError("dep fail")
            elif name == "llm_runs":
                ins_q.execute.side_effect = RuntimeError("log fail")
            return t

        db.table.side_effect = lambda n: tbl_full(n)
        with (
            patch("app.services.llm.refine.get_supabase_client", return_value=db),
            patch("app.services.llm.refine.refine", return_value=(None, [LLMCall(1, 1, 5, "h", "err")])),
        ):
            with pytest.raises(RuntimeError, match="AI refinement failed"):
                run_refinement(mid, "feedback")

        # 4. Empty calls + empty validated rows -> returns 0
        with (
            patch("app.services.llm.refine.get_supabase_client", return_value=db),
            patch("app.services.llm.refine.refine", return_value=(LLMExtraction(items=[]), [])),
            patch("app.services.llm.refine.validate_items", return_value=[]),
        ):
            assert run_refinement(mid, "feedback") == 0

        # 5. Rows with depends_on_index + dep update failure
        db.table.side_effect = lambda n: tbl_full(n, result_rows=[{"id": "i1"}, {"id": "i2"}], dep_fail=True)
        rows = [
            {"task": "A", "depends_on_index": None},
            {"task": "B", "depends_on_index": 0},
        ]
        with (
            patch("app.services.llm.refine.get_supabase_client", return_value=db),
            patch("app.services.llm.refine.refine", return_value=(LLMExtraction(items=[]), [])),
            patch("app.services.llm.refine.validate_items", return_value=rows),
        ):
            assert run_refinement(mid, "feedback") == 2

    def test_validate_items_weak_owner_clear_and_dependency_index(self):
        items = [
            LLMItem(
                type="action",
                task="Build API",
                owner_name="Alice",
                owner_ref="M99",
                source_excerpt="We will build the API tomorrow.",
                confidence=0.9,
            ),
            LLMItem(
                type="action",
                task="Test API",
                owner_name="Alice",
                owner_ref="M1",
                source_excerpt="Alice will test the API tomorrow.",
                confidence=0.9,
                depends_on_task_index=0,
            ),
            LLMItem(
                type="action",
                task="Automate docs",
                owner_name="copilot",
                owner_ref=None,
                deadline_date="2026-12-02",
                source_excerpt="The AI copilot will automate docs tomorrow.",
                confidence=0.9,
                owner_confidence=0.9,
            ),
        ]
        rows = validate_items(
            items,
            canonical_text=(
                "Bob: We will build the API tomorrow.\n"
                "Alice: Alice will test the API tomorrow.\n"
                "Alice: The AI copilot will automate docs tomorrow."
            ),
            segments=[
                {"speaker_name": "Bob", "text": "We will build the API tomorrow.", "start_ms": 0, "end_ms": 1000},
                {"speaker_name": "Alice", "text": "Alice will test the API tomorrow.", "start_ms": 1000, "end_ms": 2000},
                {"speaker_name": "Alice", "text": "The AI copilot will automate docs tomorrow.", "start_ms": 2000, "end_ms": 3000},
            ],
            roster_refs={"M1": "uid-alice"},
            roster_names={"M1": "Alice"},
            timezone="UTC",
            meeting_starts_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        assert rows[0]["owner_user_id"] is None
        assert rows[1]["owner_user_id"] == "uid-alice"
        assert rows[1]["depends_on_index"] == 0
        assert rows[2]["owner_name"] == "AI Agent"
        assert rows[2]["uncertainty_flag"] is False
