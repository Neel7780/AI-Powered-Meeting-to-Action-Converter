"""White-box unit tests covering all uncovered branches of app/api/meetings.py."""

import io
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.deps import CurrentUser, get_current_user
from main import app

client = TestClient(app)


def _q(data=None, *, count=None, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "neq", "in_", "is_", "order", "limit", "insert", "update", "delete"):
        getattr(q, m).return_value = q
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data, count=count)
    return q


class TestMeetingsCreationSchedulingAndInvites:
    def test_create_meeting_validation_rollback_and_blank_external(self):
        wid, uid = uuid4(), uuid4()
        user = CurrentUser(id=uid, email="org@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            base = {
                "title": "   ",
                "starts_at": "2026-12-01T10:00:00Z",
                "timezone": "UTC",
                "ai_processing": False,
                "ai_attestation": False,
            }
            with patch("app.api.meetings.require_role", return_value="organiser"):
                assert client.post(f"/api/workspaces/{wid}/meetings", json=base).status_code == 422

            # Non-member participant -> 422
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/meetings", json={
                    **base, "title": "Sync", "participant_user_ids": [str(uuid4())],
                }).status_code == 422

            # Empty insert return -> 500
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/meetings", json={**base, "title": "Sync"}).status_code == 500

            # Participants insert fails & rollback delete also fails -> 500
            m_row = {
                "id": str(uuid4()), "workspace_id": str(wid), "title": "Sync",
                "starts_at": "2026-12-01T10:00:00Z", "timezone": "UTC",
                "organiser_id": str(uid), "ai_processing": True, "status": "draft",
                "created_at": "2026-12-01T00:00:00Z",
            }
            m_tbl = MagicMock()
            m_tbl.insert.return_value.execute.return_value = MagicMock(data=[m_row])
            m_tbl.delete.return_value.eq.return_value.execute.side_effect = RuntimeError("del fail")
            db.table.side_effect = lambda n: m_tbl if n == "meetings" else _q(side_effect=RuntimeError("part fail"))
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/meetings", json={
                    **base, "title": "Sync", "ai_processing": True, "ai_attestation": True,
                    "external_participants": ["   ", "Guest"],
                }).status_code == 500

            # Blank external participant only -> skips empty & succeeds
            db.table.side_effect = lambda n: _q([m_row]) if n == "meetings" else _q([{"id": "1"}])
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/meetings", json={
                    **base, "title": "Sync", "external_participants": ["   "],
                }).status_code == 201
        finally:
            app.dependency_overrides.clear()

    def test_private_access_schedule_and_send_invites_branches(self):
        from app.api.meetings import _check_private_meeting_access

        wid, mid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="org@e.com")
        with patch("app.api.meetings.get_supabase_client", return_value=MagicMock(table=lambda _n: _q([{"id": "1"}]))):
            _check_private_meeting_access(None, {"id": str(mid), "visibility": "private", "organiser_id": str(uuid4())}, user)

        app.dependency_overrides[get_current_user] = lambda: user
        try:
            sched = {
                "title": "   ", "starts_at": "2026-12-10T10:00:00Z",
                "timezone": "UTC", "ai_processing": False, "ai_attestation": False,
            }
            with patch("app.api.meetings.require_role", return_value="organiser"):
                assert client.post(f"/api/workspaces/{wid}/meetings/schedule", json=sched).status_code == 422
                assert client.post(f"/api/workspaces/{wid}/meetings/schedule", json={**sched, "title": "S", "timezone": "Bad/TZ"}).status_code == 422

            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/meetings/schedule", json={
                    **sched, "title": "S", "participant_user_ids": [str(uuid4())],
                }).status_code == 422
                assert client.post(f"/api/workspaces/{wid}/meetings/schedule", json={**sched, "title": "S"}).status_code == 500

            m_row = {
                "id": str(mid), "workspace_id": str(wid), "title": "S",
                "starts_at": "2026-12-10T10:00:00+00:00", "timezone": "UTC",
                "organiser_id": str(uid), "ai_processing": True, "status": "draft",
                "created_at": "2026-12-01T00:00:00+00:00",
            }
            m_tbl = MagicMock()
            m_tbl.insert.return_value.execute.return_value = MagicMock(data=[m_row])
            m_tbl.delete.return_value.eq.return_value.execute.side_effect = RuntimeError("del err")
            db.table.side_effect = lambda n: m_tbl if n == "meetings" else _q(side_effect=RuntimeError("cons err"))
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/meetings/schedule", json={
                    **sched, "title": "S", "ai_processing": True, "ai_attestation": True,
                    "external_participants": ["  ", "G"],
                }).status_code == 500

            # Mail error swallowed in schedule_meeting
            db.table.side_effect = lambda n: _q([m_row]) if n == "meetings" else _q([{"id": "1"}])
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db), \
                 patch("app.api.meetings.send_meeting_schedule_invitations", side_effect=RuntimeError("smtp down")):
                assert client.post(f"/api/workspaces/{wid}/meetings/schedule", json={
                    **sched, "title": "S", "notify_via_email": True, "external_participants": ["   "],
                }).status_code == 201

            # send_meeting_invites not found -> 404
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/send-invites").status_code == 404
        finally:
            app.dependency_overrides.clear()


class TestTranscriptSummaryChaptersAndDetails:
    def test_submit_transcript_all_file_types_and_error_branches(self):
        wid, mid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="org@e.com")
        meeting = {"id": str(mid), "workspace_id": str(wid), "status": "draft", "speaker_mapping_required": True}
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Missing both text and file -> 422
            with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                 patch("app.api.meetings.get_supabase_client", return_value=MagicMock()):
                assert client.post(f"/api/meetings/{mid}/transcript", data={"text": "   "}).status_code == 422

            # 2. File > 10MB -> 413
            big_bytes = b"a" * (10 * 1024 * 1024 + 1)
            with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                 patch("app.api.meetings.get_supabase_client", return_value=MagicMock()):
                assert client.post(
                    f"/api/meetings/{mid}/transcript",
                    files={"file": ("big.txt", io.BytesIO(big_bytes), "text/plain")},
                ).status_code == 413

            # 3. File read error -> 422
            with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                 patch("app.api.meetings.get_supabase_client", return_value=MagicMock()), \
                 patch("tempfile.SpooledTemporaryFile.read", side_effect=OSError("io fail")):
                assert client.post(
                    f"/api/meetings/{mid}/transcript",
                    files={"file": ("notes.txt", io.BytesIO(b"hi"), "text/plain")},
                ).status_code == 422

            # 4. TranscriptParseError & generic parser Exception -> 422
            from app.parsers import TranscriptParseError
            for exc in (TranscriptParseError("bad"), RuntimeError("boom")):
                with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                     patch("app.api.meetings.get_supabase_client", return_value=MagicMock()), \
                     patch("app.api.meetings.parse_transcript", side_effect=exc):
                    assert client.post(f"/api/meetings/{mid}/transcript", data={"text": "Alice: hi"}).status_code == 422

            # 5. Word limit > 15000 -> 422
            with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                 patch("app.api.meetings.get_supabase_client", return_value=MagicMock()):
                assert client.post(
                    f"/api/meetings/{mid}/transcript",
                    data={"text": "Alice: " + ("word " * 15001)},
                ).status_code == 422

            # 6. Storage upload failure -> 500
            db = MagicMock()
            db.storage.from_.return_value.upload.side_effect = RuntimeError("storage down")
            with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(
                    f"/api/meetings/{mid}/transcript",
                    files={"file": ("notes.txt", io.BytesIO(b"Alice: Hello world"), "text/plain")},
                ).status_code == 500

            # 7. .srt / .docx mime types + empty transcript insert -> 500
            db.storage.from_.return_value.upload.side_effect = None
            db.table.return_value = _q([])
            for fname, fake_segs in [
                ("n.srt", [MagicMock(speaker_name="A", start_ms=0, end_ms=1, text="Hi")]),
                ("n.docx", [MagicMock(speaker_name="A", start_ms=0, end_ms=1, text="Hi")]),
            ]:
                with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                     patch("app.api.meetings.get_supabase_client", return_value=db), \
                     patch("app.api.meetings.parse_transcript", return_value=fake_segs):
                    assert client.post(
                        f"/api/meetings/{mid}/transcript",
                        files={"file": (fname, io.BytesIO(b"data"), "application/octet-stream")},
                    ).status_code == 500

            # 8. Successful save clears speaker_mapping_required and catches summary cache clear error
            tr_tbl = _q([{"id": str(uuid4())}])
            m_tbl = MagicMock()
            m_tbl.update.return_value.eq.return_value.execute.side_effect = [MagicMock(data=[]), RuntimeError("clear err")]
            db.table.side_effect = lambda n: m_tbl if n == "meetings" else tr_tbl
            with patch("app.api.meetings.require_meeting_role", return_value=meeting), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/transcript", data={"text": "Alice: Ready"}).status_code == 201
        finally:
            app.dependency_overrides.clear()

    def test_summary_chapters_cache_upgrade_and_error_branches(self):
        from app.api.meetings import _persist_bundle_cache, _upgrade_cached_generic_title

        mid = str(uuid4())
        db = MagicMock()
        # Non-generic title returns immediately; generic title swallows DB update exception
        _upgrade_cached_generic_title(db, {"title": "Real Sprint Sync"}, mid)
        db.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.side_effect = RuntimeError("db err")
        _upgrade_cached_generic_title(db, {
            "title": "Meet - abc-defg-hij",
            "summary": {"key_discussion_points": [{"topic": "Sprint Architecture Alignment"}]},
        }, mid)

        # _persist_bundle_cache swallows DB error
        _persist_bundle_cache(
            db, {"title": "Meet"}, mid, True, {"canonical_text": "Alice: Ship"}, [], [],
            MagicMock(model_dump=lambda mode="json": {}),
            MagicMock(chapters=[], model_dump=lambda mode="json": {}),
            "Custom Title",
        )

        # GET summary & chapters when cached payload is invalid -> falls back to regenerating
        uid = uuid4()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="u@e.com")
        try:
            bad_cached = {
                "id": mid, "workspace_id": str(uuid4()), "title": "Sync",
                "ai_processing": True, "visibility": "workspace",
                "summary": {"bad": "data"}, "chapters": {"bad": "data"},
            }
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_meeting_role", return_value=bad_cached), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/meetings/{mid}/summary").status_code == 200
                assert client.get(f"/api/meetings/{mid}/chapters").status_code == 200
        finally:
            app.dependency_overrides.clear()

    def test_list_get_detail_manual_tasks_and_delete_branches(self):
        wid, mid, uid, tid = uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. list_meetings & _meeting_list_items with generic title + no derived heading
            m_row = {
                "id": str(mid), "workspace_id": str(wid), "title": "Meet",
                "starts_at": "2026-12-01T10:00:00+00:00", "timezone": "UTC",
                "visibility": "workspace", "status": "ready", "organiser_id": str(uid),
                "created_at": "2026-12-01T00:00:00+00:00",
                "tasks": [], "extracted_items": [], "transcripts": None,
            }
            db = MagicMock()
            db.table.return_value = _q([m_row])
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/meetings").status_code == 200

            # 2. _resolve_display_title_for_meeting DB error fallback
            from app.api.meetings import _resolve_display_title_for_meeting
            err_db = MagicMock()
            err_db.table.side_effect = RuntimeError("db err")
            assert _resolve_display_title_for_meeting(err_db, {"id": str(mid), "title": "Meet"}) == "Meet"

            # 3. get_meeting (404 and 200)
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/meetings/{mid}").status_code == 404

            db.table.side_effect = lambda n: (
                _q([m_row]) if n == "meetings"
                else (_q([{"user_id": str(uid), "external_name": None}]) if n == "meeting_participants"
                      else (_q([{"id": str(uuid4()), "canonical_text": "Alice: ok"}]) if n == "transcripts" else _q([])))
            )
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/meetings/{mid}").status_code == 200

            # 4. get_meeting_details DB exception fallbacks (organiser/participants/transcript/tasks)
            def router_err(n):
                if n == "meetings":
                    return _q([m_row])
                if n == "meeting_participants":
                    return _q(side_effect=RuntimeError("part err"))
                if n == "profiles":
                    return _q(side_effect=RuntimeError("prof err"))
                if n == "transcripts":
                    return _q(side_effect=RuntimeError("tr err"))
                if n == "tasks":
                    return _q(side_effect=RuntimeError("t err"))
                return _q([])

            db.table.side_effect = router_err
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                r_det = client.get(f"/api/meetings/{mid}")
                assert r_det.status_code == 200

            # get_meeting_details normal participants + profiles
            db.table.side_effect = lambda n: (
                _q([m_row]) if n == "meetings"
                else (_q([{"id": str(uuid4()), "user_id": str(uid), "external_name": None}]) if n == "meeting_participants"
                      else (_q([{"id": str(uid), "display_name": "U", "email": "u@e.com"}]) if n == "profiles" else _q([])))
            )
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/meetings/{mid}").status_code == 200

            # 5. create_manual_task validation & error branches
            m_ok = {**m_row, "ai_processing": True}
            m_no_ai = {**m_row, "ai_processing": False}
            with patch("app.api.meetings.require_meeting_role", return_value=m_no_ai), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "execution_type": "agent"}).status_code == 409

            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "execution_type": "agent", "assignee_user_id": str(uid)}).status_code == 422
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "execution_type": "human", "github_repository_id": 1}).status_code == 422
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "   "}).status_code == 422
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "priority": "bad"}).status_code == 422

            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "assignee_user_id": str(uid)}).status_code == 422
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T"}).status_code == 500

            # Assignee insert failure triggers rollback delete (which also raises -> swallowed) -> 500
            t_ins = MagicMock()
            t_ins.insert.return_value.execute.return_value = MagicMock(data=[{"id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid), "title": "T", "source_excerpt": "S", "created_by": str(uid), "created_at": "2026-12-01"}])
            t_ins.delete.return_value.eq.return_value.execute.side_effect = RuntimeError("del fail")
            db.table.side_effect = lambda n: (
                _q([{"user_id": str(uid)}]) if n == "workspace_members"
                else (_q(side_effect=RuntimeError("prof fail")) if n == "profiles"
                      else (t_ins if n == "tasks" else _q(side_effect=RuntimeError("ta fail"))))
            )
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "assignee_user_id": str(uid)}).status_code == 500

            # Manual task success with Slack active
            t_ok = _q([{"id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid), "title": "T", "source_excerpt": "S", "created_by": str(uid), "created_at": "2026-12-01"}])
            db.table.side_effect = lambda n: (
                _q([{"user_id": str(uid)}]) if n == "workspace_members"
                else (_q([{"display_name": "U", "email": "u@e.com"}]) if n == "profiles"
                      else (t_ok if n == "tasks" else _q([{"id": "1"}])))
            )
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db), \
                 patch("app.api.meetings.workspace_has_active_slack", return_value=True), \
                 patch("app.api.meetings.emit_tasks_assigned"), \
                 patch("app.api.meetings.process_slack_outbox"):
                assert client.post(f"/api/meetings/{mid}/tasks", json={"title": "T", "assignee_user_id": str(uid)}).status_code == 201

            # 6. get_meeting_tasks empty & populated, delete_meeting_task 404 & 409
            db.table.side_effect = lambda n: _q([m_ok]) if n == "meetings" else _q([])
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/meetings/{mid}/tasks").json() == []

            db.table.side_effect = lambda n: (
                _q([m_ok]) if n == "meetings"
                else (_q([{"id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid), "title": "T", "created_by": str(uid), "created_at": "2026-12-01", "extracted_item_id": None}]) if n == "tasks"
                      else (_q([{"task_id": str(tid), "user_id": str(uid), "is_primary": True}]) if n == "task_assignees"
                            else _q([{"id": str(uid), "display_name": "U", "email": "u@e.com"}])))
            )
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/meetings/{mid}/tasks").json()) == 1

            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.delete(f"/api/meetings/{mid}/tasks/{tid}").status_code == 404

            db.table.return_value = _q([{"id": str(tid), "execution_type": "agent"}])
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.delete(f"/api/meetings/{mid}/tasks/{tid}").status_code == 409

            db.table.return_value = _q([{"id": str(tid), "execution_type": "human", "extracted_item_id": str(uuid4())}])
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.delete(f"/api/meetings/{mid}/tasks/{tid}").status_code == 400

            db.table.return_value = _q([{"id": str(tid), "execution_type": "human", "extracted_item_id": None}])
            with patch("app.api.meetings.require_meeting_role", return_value=m_ok), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.delete(f"/api/meetings/{mid}/tasks/{tid}").status_code == 200
        finally:
            app.dependency_overrides.clear()

    def test_remaining_private_stats_agent_task_and_delete_branches(self):
        from app.api.meetings import (
            _check_private_meeting_access,
            _resolve_display_title_for_meeting,
            _upgrade_cached_generic_title,
        )

        wid, mid, uid, other_uid, tid = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")

        # 1. _check_private_meeting_access via db=None + task_assignees fallback
        priv_m = {"id": str(mid), "visibility": "private", "organiser_id": str(other_uid)}
        db_priv = MagicMock()
        db_priv.table.side_effect = lambda n: _q([{"task_id": str(tid)}]) if n == "task_assignees" else _q([])
        with patch("app.api.meetings.get_supabase_client", return_value=db_priv):
            _check_private_meeting_access(None, priv_m, user)

        # 2. _upgrade_cached_generic_title with no upgradable text & _resolve_display_title_for_meeting non-generic
        _upgrade_cached_generic_title(MagicMock(), {"title": "Meet - xyz"}, str(mid))
        assert _resolve_display_title_for_meeting(MagicMock(), {"id": str(mid), "title": "Explicit Roadmap Review"}) == "Explicit Roadmap Review"

        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 3. Cached valid summary/chapters + disabled ai_processing -> 409
            cached_summary = {
                "meeting_id": str(mid),
                "overview": "Synced",
                "key_discussion_points": [],
                "decisions": [],
                "outcomes": [],
                "next_steps": [],
                "generated_at": "2026-12-01T00:00:00Z",
            }
            cached_chapters = {
                "meeting_id": str(mid),
                "chapter_count": 1,
                "chapters": [{"id": "c1", "title": "Intro", "timestamp": "00:00", "start_seconds": 0, "duration_str": "1m", "summary": "Kickoff"}],
            }
            m_cached = {
                "id": str(mid), "workspace_id": str(wid), "title": "Meet - abc",
                "ai_processing": True, "visibility": "workspace",
                "summary": cached_summary, "chapters": cached_chapters,
            }
            _upgrade_cached_generic_title(MagicMock(), {"title": "Meet - xyz", "summary": {}, "chapters": {}}, str(mid))
            m_no_ai = {**m_cached, "ai_processing": False}
            with patch("app.api.meetings.require_meeting_role", return_value=m_no_ai), \
                 patch("app.api.meetings.get_supabase_client", return_value=MagicMock()):
                assert client.get(f"/api/meetings/{mid}/summary").status_code == 409
                assert client.get(f"/api/meetings/{mid}/chapters").status_code == 409

            with patch("app.api.meetings.require_meeting_role", return_value=m_cached), \
                 patch("app.api.meetings.get_supabase_client", return_value=MagicMock()):
                assert client.get(f"/api/meetings/{mid}/summary").status_code == 200
                assert client.get(f"/api/meetings/{mid}/chapters").status_code == 200

            # 4. _meeting_list_items with derived heading from summary/tasks
            m_row_derived = {
                "id": str(mid), "workspace_id": str(wid), "title": "Meet",
                "starts_at": "2026-12-01T10:00:00+00:00", "timezone": "UTC",
                "visibility": "workspace", "status": "ready", "organiser_id": str(uid),
                "created_at": "2026-12-01T00:00:00+00:00",
                "summary": {"key_discussion_points": [{"topic": "Payment Retry Hardening"}]},
                "tasks": [{"title": "Add jitter backoff", "status": "open", "deadline_utc": None}],
                "extracted_items": [], "transcripts": [],
            }
            db = MagicMock()
            db.table.return_value = _q([m_row_derived])
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                items = client.get(f"/api/workspaces/{wid}/meetings").json()
                assert items[0]["title"] != "Meet"

            # 5. delete_meeting 404 when missing, get_meeting_details with external participant & no profs
            db.table.return_value = _q([])
            with patch("app.api.meetings.require_role", return_value="organiser"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.delete(f"/api/workspaces/{wid}/meetings/{mid}").status_code == 404

            db.table.side_effect = lambda n: (
                _q([m_row_derived]) if n == "meetings"
                else (_q([{"id": str(uuid4()), "user_id": None, "external_name": "Guest"}]) if n == "meeting_participants" else _q([]))
            )
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert client.get(f"/api/meetings/{mid}").status_code == 200

            # 6. create_manual_task agent with github_repository_id + slack disabled human assignee w/ missing profile
            m_agent = {**m_row_derived, "ai_processing": True}
            db.table.side_effect = lambda n: (
                _q([{"id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid), "title": "Fix CI", "source_excerpt": "S", "created_by": str(uid), "created_at": "2026-12-01"}])
                if n == "tasks" else _q([])
            )
            with patch("app.api.meetings.require_meeting_role", return_value=m_agent), \
                 patch("app.api.meetings.get_supabase_client", return_value=db), \
                 patch("app.api.meetings.github.authorize_repository"), \
                 patch("app.api.task_agent.start_automatic_agent_task"):
                assert client.post(f"/api/meetings/{mid}/tasks", json={
                    "title": "Fix CI", "execution_type": "agent", "github_repository_id": 77,
                }).status_code == 201
                assert client.post(f"/api/meetings/{mid}/tasks", json={
                    "title": "Fix Docs", "execution_type": "agent", "github_repository_id": None,
                }).status_code == 201

            db.table.side_effect = lambda n: (
                _q([{"user_id": str(uid)}]) if n == "workspace_members"
                else (_q([]) if n == "profiles"
                      else (_q([{"id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid), "title": "H", "source_excerpt": "S", "created_by": str(uid), "created_at": "2026-12-01"}]) if n == "tasks" else _q([{"id": "1"}])))
            )
            with patch("app.api.meetings.require_meeting_role", return_value=m_agent), \
                 patch("app.api.meetings.get_supabase_client", return_value=db), \
                 patch("app.api.meetings.workspace_has_active_slack", return_value=False):
                assert client.post(f"/api/meetings/{mid}/tasks", json={
                    "title": "H", "assignee_user_id": str(uid),
                }).status_code == 201

            # 7. get_workspace_stats & get_meeting_tasks with non-primary assignee only
            stats_q = _q([], count=3)
            db.table.side_effect = None
            db.table.return_value = stats_q
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                st = client.get(f"/api/workspaces/{wid}/stats")
                assert st.status_code == 200 and st.json() == {"meeting_count": 3, "open_task_count": 3, "member_count": 3}

            db.table.side_effect = lambda n: (
                _q([m_agent]) if n == "meetings"
                else (_q([{"id": str(tid), "workspace_id": str(wid), "meeting_id": str(mid), "title": "T", "created_by": str(uid), "created_at": "2026-12-01"}]) if n == "tasks"
                      else (_q([{"task_id": str(tid), "user_id": str(uid), "is_primary": False}]) if n == "task_assignees" else _q([])))
            )
            with patch("app.api.meetings.require_role", return_value="member"), \
                 patch("app.api.meetings.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/meetings/{mid}/tasks").json()) == 1
        finally:
            app.dependency_overrides.clear()
