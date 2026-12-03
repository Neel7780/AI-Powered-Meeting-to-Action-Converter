"""
Comprehensive white-box tests for:
- app/services/task_submissions.py
- app/api/task_submissions.py
- app/services/task_agent.py
- app/api/task_agent.py
"""
from __future__ import annotations

import asyncio
from concurrent.futures import CancelledError as FutureCancelledError
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.core.deps import CurrentUser, get_current_user
from app.main import app
from app.schemas.chat import ChatResponse, GitHubChatLink, GitHubDraft


client = TestClient(app)


def _q(data=None, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "neq", "in_", "is_", "lt", "lte", "gte", "order", "range", "limit", "insert", "update", "upsert", "delete"):
        getattr(q, m).return_value = q
    not_proxy = MagicMock()
    for m in ("is_", "eq", "in_"):
        getattr(not_proxy, m).return_value = q
    q.not_ = not_proxy
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data if data is not None else [])
    return q


class TestTaskSubmissionsServiceAndApiWhiteBox:
    def test_submission_service_recipient_send_and_cleanup_branches(self):
        from app.services.task_submissions import _recipient, process_task_submissions, send_submission_email

        org_id = str(uuid4())
        task = {"workspace_id": "w1", "created_by": "u1", "title": "Fix"}
        meeting = {"id": "m1", "visibility": "workspace", "organiser_id": org_id}

        # 1. Organiser not in ORGANISER_ROLES -> looked up in workspace_members, candidate with blank email skipped, private non-404 re-raised
        wm_q = MagicMock()
        for m in ("select", "eq", "in_", "limit"):
            getattr(wm_q, m).return_value = wm_q
        wm_q.execute.side_effect = [MagicMock(data=[]), MagicMock(data=[{"user_id": org_id}])]
        db = MagicMock()
        db.table.side_effect = lambda n: (
            wm_q if n == "workspace_members"
            else (_q([{"id": org_id, "email": " ", "display_name": "Org"}]) if n == "profiles" else _q([]))
        )
        assert _recipient(db, task, meeting, "sub1") is None

        # Non-404 HTTPException from _check_private_meeting_access re-raises
        wm_q2 = MagicMock()
        for m in ("select", "eq", "in_", "limit"):
            getattr(wm_q2, m).return_value = wm_q2
        wm_q2.execute.side_effect = [MagicMock(data=[{"user_id": org_id, "role": "organiser"}])]
        db.table.side_effect = lambda n: (
            wm_q2 if n == "workspace_members"
            else (_q([{"id": org_id, "email": "o@e.com", "display_name": "Org"}]) if n == "profiles" else _q([]))
        )
        with patch("app.api.meetings._check_private_meeting_access", side_effect=HTTPException(500, "db")):
            with pytest.raises(HTTPException) as exc:
                _recipient(db, task, meeting, "sub1")
            assert exc.value.status_code == 500

        # Empty candidates -> None
        db.table.side_effect = lambda n: _q([])
        assert _recipient(db, task, meeting, "sub1") is None

        # 2. send_submission_email early False exits + exception caught
        db.table.side_effect = None
        db.table.return_value = _q([])
        with patch("app.services.task_submissions.get_supabase_client", return_value=db):
            assert send_submission_email("s1") is False

        ts_claim_empty = MagicMock()
        for m in ("select", "eq", "lt", "lte", "update"):
            getattr(ts_claim_empty, m).return_value = ts_claim_empty
        ts_claim_empty.not_ = ts_claim_empty
        ts_claim_empty.is_.return_value = ts_claim_empty
        ts_claim_empty.execute.side_effect = [
            MagicMock(data=[{"task_id": "t1", "submitted_by": "u1", "email_attempts": 0, "replaces_submission_id": None}]),
            MagicMock(data=[]),
        ]
        db.table.side_effect = None
        db.table.return_value = ts_claim_empty
        with patch("app.services.task_submissions.get_supabase_client", return_value=db):
            assert send_submission_email("s1") is False

        def make_claimed_tbl():
            tbl = MagicMock()
            for m in ("select", "eq", "lt", "lte", "update"):
                getattr(tbl, m).return_value = tbl
            tbl.not_ = tbl
            tbl.is_.return_value = tbl
            tbl.execute.side_effect = [
                MagicMock(data=[{"task_id": "t1", "submitted_by": "u1", "email_attempts": 0, "replaces_submission_id": None}]),
                MagicMock(data=[{"id": "s1"}]),
            ]
            return tbl

        # Missing task -> False
        db.table.side_effect = lambda n: make_claimed_tbl() if n == "task_submissions" else _q([])
        with patch("app.services.task_submissions.get_supabase_client", return_value=db):
            assert send_submission_email("s1") is False

        # Missing meeting -> False
        db.table.side_effect = lambda n: (
            make_claimed_tbl() if n == "task_submissions"
            else (_q([{"title": "T", "workspace_id": "w1", "meeting_id": "m1", "created_by": "u1"}]) if n == "tasks" else _q([]))
        )
        with patch("app.services.task_submissions.get_supabase_client", return_value=db):
            assert send_submission_email("s1") is False

        # No eligible recipient -> False
        db.table.side_effect = lambda n: (
            make_claimed_tbl() if n == "task_submissions"
            else (_q([{"title": "T", "workspace_id": "w1", "meeting_id": "m1", "created_by": "u1"}]) if n == "tasks"
                  else (_q([{"id": "m1", "visibility": "workspace", "organiser_id": "org1"}]) if n == "meetings" else _q([])))
        )
        with patch("app.services.task_submissions.get_supabase_client", return_value=db), \
             patch("app.services.task_submissions._recipient", return_value=None):
            assert send_submission_email("s1") is False

        # Unexpected exception -> False
        with patch("app.services.task_submissions.get_supabase_client", side_effect=RuntimeError("boom")):
            assert send_submission_email("s1") is False

        # 3. process_task_submissions: first block throws, second block cleans abandoned drafts & due files (and storage remove error caught)
        db2 = MagicMock()
        ts_p = MagicMock()
        for m in ("select", "eq", "is_", "lt", "lte", "in_", "order", "limit", "delete"):
            getattr(ts_p, m).return_value = ts_p
        ts_p.not_ = ts_p
        ts_p.execute.side_effect = [
            RuntimeError("due fail"),
            MagicMock(data=[{"id": "old1"}]),
            MagicMock(data=[]),
        ]
        db2.table.side_effect = lambda n: (
            ts_p if n == "task_submissions"
            else (_q([{"path": "p/1"}]) if n == "task_submission_file_cleanup" else _q([]))
        )
        assert process_task_submissions(db2) == 0

        db2.storage.from_.return_value.remove.side_effect = RuntimeError("storage fail")
        ts_p.execute.side_effect = [MagicMock(data=[]), MagicMock(data=[]), MagicMock(data=[])]
        assert process_task_submissions(db2) == 0

    def test_submission_api_validation_idempotency_expiry_and_error_branches(self):
        from app.api.task_submissions import StartSubmission, UploadFileRequest

        # Schema validator error branches
        with pytest.raises(ValueError):
            UploadFileRequest(name=".", size_bytes=10)
        with pytest.raises(ValueError):
            StartSubmission(id=uuid4(), files=[UploadFileRequest(name="a.txt", size_bytes=10)], retain_attachment_ids=[uuid4()])
        uid_dup = uuid4()
        with pytest.raises(ValueError):
            StartSubmission(id=uuid4(), replaces_submission_id=uuid4(), retain_attachment_ids=[uid_dup, uid_dup])

        wid, tid, mid, uid, sub_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="m@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Task 404 & inactive meeting 404
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.task_submissions.require_role", return_value="member"), \
                 patch("app.api.task_submissions.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/submissions").status_code == 404

            db.table.side_effect = lambda n: _q([{"meeting_id": str(mid)}]) if n == "tasks" else _q([])
            with patch("app.api.task_submissions.require_role", return_value="member"), \
                 patch("app.api.task_submissions.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/submissions").status_code == 404

            # 2. Negative offset -> 422
            def ok_access(n):
                if n == "tasks":
                    return _q([{"meeting_id": str(mid)}])
                if n == "meetings":
                    return _q([{"id": str(mid), "visibility": "workspace", "organiser_id": str(uuid4())}])
                if n == "task_assignees":
                    return _q([{"task_id": str(tid)}])
                return _q([])

            db.table.side_effect = ok_access
            with patch("app.api.task_submissions.require_role", return_value="member"), \
                 patch("app.api.task_submissions.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/submissions?offset=-1").status_code == 422

            # 3. mark_task_work_done APIError 23503 -> 403 and non-23503 -> re-raise
            for code in ("23503", "XX000"):
                def err_done(n, c=code):
                    if n == "task_work_done":
                        q = MagicMock()
                        q.upsert.return_value.execute.side_effect = APIError({"code": c, "message": "fk"})
                        return q
                    return ok_access(n)

                db.table.side_effect = err_done
                with patch("app.api.task_submissions.require_role", return_value="member"), \
                     patch("app.api.task_submissions.get_supabase_client", return_value=db):
                    if code == "23503":
                        assert client.put(f"/api/workspaces/{wid}/tasks/{tid}/submissions/mark-done", json={"done": True}).status_code == 403
                    else:
                        with pytest.raises(APIError):
                            client.put(f"/api/workspaces/{wid}/tasks/{tid}/submissions/mark-done", json={"done": True})

            # 4. prepare_task_submission: >2048 link (422), missing retained file (422), >50MB retained+new (422),
            # upsert conflict empty (409), changed retry (409), expired >=24h (410)
            with patch("app.api.task_submissions.require_role", return_value="member"), \
                 patch("app.api.task_submissions.get_supabase_client", return_value=db):
                db.table.side_effect = ok_access
                long_url = "https://example.com/" + ("a" * 2040)
                assert client.post(
                    f"/api/workspaces/{wid}/tasks/{tid}/submissions",
                    json={"id": str(sub_id), "link": long_url},
                ).status_code == 422

                cur_id, att_id = str(uuid4()), str(uuid4())
                ts_ret = MagicMock()
                for m in ("select", "eq", "limit", "upsert"):
                    getattr(ts_ret, m).return_value = ts_ret
                ts_ret.execute.side_effect = [
                    MagicMock(data=[]),
                    MagicMock(data=[{"id": cur_id, "submitted_by": str(uid), "submitted_at": "2026-12-01", "attachments": [{"id": att_id, "name": "a.pdf", "size_bytes": 50_000_000}], "link_url": None, "replaces_submission_id": None, "retained_attachment_ids": [], "created_at": "2026-12-01"}]),
                ]
                db.table.side_effect = lambda n: ts_ret if n == "task_submissions" else ok_access(n)
                assert client.post(
                    f"/api/workspaces/{wid}/tasks/{tid}/submissions",
                    json={"id": str(sub_id), "replaces_submission_id": cur_id, "retain_attachment_ids": [str(uuid4())]},
                ).status_code == 422

                ts_ret.execute.side_effect = [
                    MagicMock(data=[]),
                    MagicMock(data=[{"id": cur_id, "submitted_by": str(uid), "submitted_at": "2026-12-01", "attachments": [{"id": att_id, "name": "a.pdf", "size_bytes": 52_000_000}], "link_url": None, "replaces_submission_id": None, "retained_attachment_ids": [], "created_at": "2026-12-01"}]),
                ]
                assert client.post(
                    f"/api/workspaces/{wid}/tasks/{tid}/submissions",
                    json={"id": str(sub_id), "replaces_submission_id": cur_id, "retain_attachment_ids": [att_id], "files": [{"name": "b.pdf", "size_bytes": 1_000_000}]},
                ).status_code == 422

                # Empty reservation after empty upsert -> 409
                ts_conflict = MagicMock()
                for m in ("select", "eq", "limit", "upsert"):
                    getattr(ts_conflict, m).return_value = ts_conflict
                ts_conflict.execute.side_effect = [MagicMock(data=[]), MagicMock(data=[]), MagicMock(data=[]), MagicMock(data=[])]
                db.table.side_effect = lambda n: ts_conflict if n == "task_submissions" else ok_access(n)
                assert client.post(
                    f"/api/workspaces/{wid}/tasks/{tid}/submissions",
                    json={"id": str(sub_id), "link": "https://example.com"},
                ).status_code == 409

                # Payload mismatch on retry -> 409
                ts_retry = MagicMock()
                for m in ("select", "eq", "limit", "upsert"):
                    getattr(ts_retry, m).return_value = ts_retry
                ts_retry.execute.return_value = MagicMock(data=[{
                    "id": str(sub_id), "submitted_by": str(uid), "submitted_at": None,
                    "created_at": datetime.now(UTC).isoformat(), "link_url": "https://other.example/",
                    "attachments": [], "replaces_submission_id": None, "retained_attachment_ids": [],
                }])
                db.table.side_effect = lambda n: ts_retry if n == "task_submissions" else ok_access(n)
                assert client.post(
                    f"/api/workspaces/{wid}/tasks/{tid}/submissions",
                    json={"id": str(sub_id), "link": "https://example.com/"},
                ).status_code == 409

                # Expired upload -> 410
                ts_retry.execute.return_value = MagicMock(data=[{
                    "id": str(sub_id), "submitted_by": str(uid), "submitted_at": None,
                    "created_at": (datetime.now(UTC) - timedelta(hours=25)).isoformat(),
                    "link_url": "https://example.com/", "attachments": [],
                    "replaces_submission_id": None, "retained_attachment_ids": [],
                }])
                assert client.post(
                    f"/api/workspaces/{wid}/tasks/{tid}/submissions",
                    json={"id": str(sub_id), "link": "https://example.com/"},
                ).status_code == 410

            # 5. finalize_task_submission unexpected APIError re-raises; download missing signedURL -> 404
            db.table.side_effect = ok_access
            db.rpc.return_value.execute.side_effect = APIError({"code": "XX001", "message": "boom"})
            with patch("app.api.task_submissions.require_role", return_value="member"), \
                 patch("app.api.task_submissions.get_supabase_client", return_value=db):
                with pytest.raises(APIError):
                    client.patch(f"/api/workspaces/{wid}/tasks/{tid}/submissions/{sub_id}")

            att_uid = str(uuid4())
            db.rpc.return_value.execute.side_effect = None
            db.table.side_effect = lambda n: (
                _q([{"id": str(sub_id), "submitted_by": str(uid), "submitted_at": "2026-12-01", "attachments": [{"id": att_uid, "name": "f.txt", "size_bytes": 5, "path": "p/1"}], "link_url": None}])
                if n == "task_submissions" else ok_access(n)
            )
            db.storage.from_.return_value.create_signed_url.return_value = {"signedURL": ""}
            with patch("app.api.task_submissions.require_role", return_value="member"), \
                 patch("app.api.task_submissions.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/submissions/{sub_id}/files/{att_uid}").status_code == 404
        finally:
            app.dependency_overrides.clear()


class TestTaskAgentServiceAndApiWhiteBox:
    def test_agent_service_missing_repo_mentions_bound_and_blank_answer(self):
        from app.schemas.chat import GitHubChatRepository
        from app.services.task_agent import _missing_repository, _repository_mentions, work_on_task

        repo = GitHubChatRepository(repository_id=1, full_name="acme/web", level="read", actions=[])
        assert "unavailable" in _missing_repository(False, [], {}).answer
        assert "check the repository" in _missing_repository(True, [repo], {"x/y": "x/y"}).answer.lower()
        assert "accessible repositories" not in _missing_repository(True, [], {"x/y": "x/y"}).answer.lower()
        assert "no readable" in _missing_repository(True, [], {}).answer.lower()
        assert "other/repo" not in _repository_mentions("see other/repo now", {"acme/web"})

        wid, uid, tid = uuid4(), uuid4(), uuid4()
        # bedrock not configured -> 503
        with patch("app.services.task_agent.bedrock_is_configured", return_value=False):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(work_on_task(wid, uid, {"id": str(tid), "title": "Fix"}, "hi", {}))
            assert exc.value.status_code == 503

        repo_rw = GitHubChatRepository(
            repository_id=7, full_name="acme/api", level="write",
            actions=[
                {"id": "read_repository", "label": "Read", "mode": "read"},
                {"id": "create_branch", "label": "Branch", "mode": "write"},
                {"id": "open_pull_request", "label": "PR", "mode": "write"},
            ],
        )
        access = SimpleNamespace(configured=True, repositories=[repo_rw])

        # Prior draft + blank chat answer -> default fallback question (non-retry prompt)
        fake_model = MagicMock()
        fake_model.invoke.return_value = SimpleNamespace(route="chat", answer="   ", repository_id=None)
        with patch("app.services.task_agent.bedrock_is_configured", return_value=True), \
             patch("app.services.task_agent.reserve_chat_turn"), \
             patch("app.services.task_agent.chat_access", return_value=access), \
             patch("app.services.task_agent.create_copilot_model", return_value=fake_model):
            st, rep, rid = asyncio.run(work_on_task(
                wid, uid,
                {"id": str(tid), "title": "Discuss plan", "github_repository_id": 7},
                "clarify deliverables",
                {"messages": [{"role": "user", "content": "plain message"}], "draft": {"repository": "acme/api", "pr_title": "T", "body": "B", "changes": [{"path": "a.py"}]}},
            ))
            assert st == "needs_input" and "What deliverable" in rep.answer and rid is None

        # Bound repository missing from accessible repos -> needs_input
        fake_model.invoke.return_value = SimpleNamespace(route="github_read", answer="", repository_id=None)
        with patch("app.services.task_agent.bedrock_is_configured", return_value=True), \
             patch("app.services.task_agent.reserve_chat_turn"), \
             patch("app.services.task_agent.chat_access", return_value=access), \
             patch("app.services.task_agent.create_copilot_model", return_value=fake_model):
            st, rep, _ = asyncio.run(work_on_task(
                wid, uid,
                {"id": str(tid), "title": "Fix bug", "github_repository_id": 999},
                "inspect code",
                {"messages": []},
            ))
            assert st == "needs_input" and "previously selected repository" in rep.answer

        # Matching prior proposal changes forwarded into run_github_agent on draft retry
        draft_payload = {
            "id": str(uuid4()),
            "action": "implement_issue",
            "repository": "acme/api",
            "pr_title": "T",
            "body": "B",
            "changes": [{"path": "a.py", "content": "x"}],
        }
        with patch("app.services.task_agent.bedrock_is_configured", return_value=True), \
             patch("app.services.task_agent.reserve_chat_turn"), \
             patch("app.services.task_agent.chat_access", return_value=access), \
             patch("app.services.task_agent.create_copilot_model", return_value=fake_model), \
             patch("app.services.task_agent.github.authorize_repository", return_value={"id": 7}), \
             patch("app.services.task_agent.run_github_agent", new=AsyncMock(return_value=ChatResponse(answer="done", github_draft=draft_payload))) as m_gh:
            st, _, rid = asyncio.run(work_on_task(
                wid, uid,
                {"id": str(tid), "title": "Fix bug", "github_repository_id": 7},
                "continue",
                {"messages": [{"role": "user", "content": "open a pr"}], "draft": {"repository": "acme/api", "pr_title": "T", "body": "B", "changes": [{"path": "a.py"}]}},
            ))
            assert st == "drafted" and rid == 7
            assert "previous_proposal_changes" in m_gh.call_args.args[4]

    def test_task_agent_api_state_list_turns_confirm_recovery_and_manage_branches(self):
        from app.api.task_agent import (
            AgentManagement,
            _check_can_run,
            _finish,
            _state,
            _summary,
            process_queued_agent_tasks,
            start_automatic_agent_task,
        )

        # Validators & _state/_summary
        with pytest.raises(ValueError):
            AgentManagement(action="edit", title=None)
        with pytest.raises(ValueError):
            AgentManagement(action="reassign", assignee_id=None)

        past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        assert _state({"lease_until": past, "lease": "a", "automatic_lease": "a"}) == "queued"
        assert _state({"lease_until": past, "lease": "a", "automatic_lease": "b"}) == "failed"
        assert _summary(
            {"id": uuid4(), "workspace_id": uuid4(), "meeting_id": uuid4(), "title": "T", "status": "todo", "priority": "normal", "execution_type": "agent", "agent_run_status": "queued"},
            {"title": "M"},
            {},
        ).agent_state == "queued"

        # _check_can_run blocked/done -> 409; consent present -> ok
        with pytest.raises(HTTPException):
            _check_can_run(MagicMock(), {"status": "done", "meeting_id": str(uuid4())})
        db_con = MagicMock()
        db_con.table.return_value = _q([{"id": "c1"}])
        _check_can_run(db_con, {"status": "todo", "meeting_id": str(uuid4())})

        # _get_task missing -> 404
        from app.api.task_agent import _get_task
        db_empty = MagicMock()
        db_empty.table.return_value = _q([])
        with patch("app.api.task_agent.require_role", return_value="member"):
            with pytest.raises(HTTPException) as exc_nf:
                _get_task(db_empty, uuid4(), uuid4(), CurrentUser(id=uuid4(), email="a@e.com"))
            assert exc_nf.value.status_code == 404

        # _finish raises 409 when rpc returns empty
        db_fin = MagicMock()
        db_fin.rpc.return_value.execute.return_value = MagicMock(data=[])
        with pytest.raises(HTTPException) as exc_f:
            _finish(db_fin, uuid4(), uuid4(), uuid4(), "ready_for_review", ChatResponse(answer="ok"), None)
        assert exc_f.value.status_code == 409

        # start_automatic_agent_task & process_queued_agent_tasks exception/error handling
        with patch("app.api.task_agent._run_agent_turn", new=AsyncMock(side_effect=HTTPException(500, "err"))):
            asyncio.run(start_automatic_agent_task(uuid4(), uuid4(), uuid4()))
        with patch("app.api.task_agent._run_agent_turn", new=AsyncMock(side_effect=RuntimeError("boom"))):
            asyncio.run(start_automatic_agent_task(uuid4(), uuid4(), uuid4()))

        db_q = MagicMock()
        db_q.rpc.return_value.execute.return_value = MagicMock(data=[{"workspace_id": str(uuid4()), "task_id": str(uuid4()), "actor_id": str(uuid4())}])
        with patch("app.api.task_agent.start_automatic_agent_task", new=AsyncMock()):
            asyncio.run(process_queued_agent_tasks(db_q))
        db_q.rpc.return_value.execute.side_effect = RuntimeError("rpc fail")
        asyncio.run(process_queued_agent_tasks(db_q))

        wid, mid, tid, uid, other_uid = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="a@e.com")
        try:
            # list_agent_tasks: admin sees own + orphaned recovery_only + filters private 404 + propagates non-404
            t_base = {
                "id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid),
                "title": "Fix", "status": "todo", "priority": "normal", "execution_type": "agent",
                "agent_run_status": None, "deadline_utc": None, "description": None, "external_owner_label": "AI Agent",
                "created_by": str(uid), "created_at": "2026-12-01", "github_repository_id": None, "github_pr_url": None,
            }
            other_active = uuid4()
            tasks_list = [
                {**t_base, "meetings": {"id": str(mid), "title": "M1", "ai_processing": True, "lifecycle": "active", "visibility": "workspace", "organiser_id": str(uid)}},
                {**t_base, "meetings": {"id": str(mid), "title": "M1noai", "ai_processing": False, "lifecycle": "active", "visibility": "workspace", "organiser_id": str(uid)}},
                {**t_base, "id": str(uuid4()), "created_by": str(other_active), "meetings": {"id": str(mid), "title": "Mact", "ai_processing": True, "lifecycle": "active", "visibility": "workspace", "organiser_id": str(other_active)}},
                {**t_base, "id": str(uuid4()), "created_by": str(other_uid), "meetings": {"id": str(mid), "title": "M2", "ai_processing": True, "lifecycle": "active", "visibility": "private", "organiser_id": str(other_uid)}},
            ]
            t_tbl = MagicMock()
            for m in ("select", "eq", "order", "range"):
                getattr(t_tbl, m).return_value = t_tbl
            t_tbl.execute.side_effect = [MagicMock(data=tasks_list), MagicMock(data=[])]
            db_list = MagicMock()
            db_list.table.side_effect = lambda n: (
                t_tbl if n == "tasks"
                else (_q([{"user_id": str(uid)}, {"user_id": str(other_active)}]) if n == "workspace_members" else _q([]))
            )
            with patch("app.api.task_agent.require_role", return_value="admin"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_list), \
                 patch("app.api.task_agent.ensure_task_meeting_visible", side_effect=HTTPException(404, "no")):
                res = client.get(f"/api/workspaces/{wid}/agent-tasks")
                assert res.status_code == 200 and len(res.json()) == 1

            # Non-admin member path + non-404 visibility error propagation
            t_tbl.execute.side_effect = [MagicMock(data=[tasks_list[3] | {"created_by": str(uid)}]), MagicMock(data=[])]
            with patch("app.api.task_agent.require_role", return_value="member"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_list), \
                 patch("app.api.task_agent.ensure_task_meeting_visible", side_effect=HTTPException(500, "err")):
                assert client.get(f"/api/workspaces/{wid}/agent-tasks").status_code == 500

            # messages: turn exception caught and finished as failed
            draft_id = uuid4()
            db_turn = MagicMock()
            db_turn.rpc.return_value.execute.side_effect = [
                MagicMock(data=[{"id": "ok"}]),
                MagicMock(data=[{"id": "ok"}]),
            ]
            db_turn.table.side_effect = lambda n: (
                _q([{"messages": [{"role": "user", "content": "hi"}], "draft": None, "repository_id": None}])
                if n == "task_agent_threads" else _q([{"id": "c1"}])
            )
            with patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M", "ai_processing": True})), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_turn), \
                 patch("app.api.task_agent.work_on_task", new=AsyncMock(side_effect=HTTPException(502, "bad gw"))):
                r_msg = client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/messages", json={"message": "go"})
                assert r_msg.status_code == 200

            # confirm: stale draft 409, PR opened success, expired/error failure, CancelledError
            draft_dict = {
                "id": str(draft_id), "task_id": str(tid), "repository": "acme/api", "action": "implement_issue",
                "base_branch": "main", "branch_name": "fix/1", "pr_title": "Fix", "body": "Body",
                "changes": [{"path": "a.py", "operation": "upsert", "content": "x"}],
            }
            db_conf = MagicMock()
            db_conf.table.return_value = _q([])
            with patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M", "ai_processing": True})), \
                 patch("app.api.task_agent._check_can_run"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_conf):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/confirm", json={"draft_id": str(draft_id)}).status_code == 409

            db_conf.table.return_value = _q([{"draft": draft_dict, "messages": [], "repository_id": 7}])
            db_conf.rpc.return_value.execute.return_value = MagicMock(data=[{"ok": True}])
            with patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M", "ai_processing": True})), \
                 patch("app.api.task_agent._check_can_run"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._claim", return_value={"draft": {**draft_dict, "id": str(uuid4())}, "repository_id": 7}), \
                 patch("app.api.task_agent._finish", return_value={"messages": [], "draft": None}):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/confirm", json={"draft_id": str(draft_id)}).status_code == 200

            with patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M", "ai_processing": True})), \
                 patch("app.api.task_agent._check_can_run"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._claim", return_value={"draft": draft_dict, "repository_id": 7}), \
                 patch("app.api.task_agent.confirm_draft", new=AsyncMock(return_value=ChatResponse(answer="PR opened", github_links=[GitHubChatLink(label="Open PR #1", url="https://github.com/acme/api/pull/1")]))), \
                 patch("app.api.task_agent._finish", return_value={"messages": [], "draft": None}):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/confirm", json={"draft_id": str(draft_id)}).status_code == 200

            with patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M", "ai_processing": True})), \
                 patch("app.api.task_agent._check_can_run"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._claim", return_value={"draft": draft_dict, "repository_id": 7}), \
                 patch("app.api.task_agent.confirm_draft", new=AsyncMock(side_effect=HTTPException(409, "draft expired"))), \
                 patch("app.api.task_agent._finish", return_value={"messages": [], "draft": None}):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/confirm", json={"draft_id": str(draft_id)}).status_code == 200

            with patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M", "ai_processing": True})), \
                 patch("app.api.task_agent._check_can_run"), \
                 patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._claim", return_value={"draft": draft_dict, "repository_id": 7}), \
                 patch("app.api.task_agent.confirm_draft", new=AsyncMock(side_effect=asyncio.CancelledError())), \
                 patch("app.api.task_agent._finish", return_value={"messages": [], "draft": None}):
                with pytest.raises((asyncio.CancelledError, FutureCancelledError)):
                    client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/confirm", json={"draft_id": str(draft_id)})

            # manage_agent_task: human task 403, recovery_only non-delete 403, busy/409, done success (no background notify)
            with patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._get_task", return_value=({**t_base, "execution_type": "human"}, {"title": "M"})):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/manage", json={"action": "done"}).status_code == 403

            with patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._get_task", return_value=({**t_base, "recovery_only": True}, {"title": "M"})):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/manage", json={"action": "done"}).status_code == 403

            db_conf.rpc.return_value.execute.return_value = MagicMock(data=False)
            with patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M"})):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/manage", json={"action": "done"}).status_code == 409

            db_conf.rpc.return_value.execute.return_value = MagicMock(data=True)
            with patch("app.api.task_agent.get_supabase_client", return_value=db_conf), \
                 patch("app.api.task_agent._get_task", return_value=(t_base, {"title": "M"})):
                assert client.post(f"/api/workspaces/{wid}/agent-tasks/{tid}/manage", json={"action": "done"}).status_code == 200
        finally:
            app.dependency_overrides.clear()
