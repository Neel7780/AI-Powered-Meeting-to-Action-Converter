"""
Comprehensive white-box tests for Sub-batch A1 API routers:
- app/api/internal.py
- app/api/followup.py
- app/api/extraction.py
- app/api/auth.py
- app/api/audio.py
- app/api/analytics.py
- app/api/velocity.py
"""
from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.main import app


client = TestClient(app)


def _q(data=None, count=0, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "neq", "in_", "is_", "gte", "gt", "lt", "lte", "order", "limit", "range", "insert", "update", "delete"):
        getattr(q, m).return_value = q
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data if data is not None else [], count=count)
    return q


class TestInternalApiWhiteBox:
    def test_tick_and_reminder_auth_and_branches(self, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_TICK_SECRET", "top-secret")
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)

        # 401 when missing or mismatched secret across all endpoints
        for path, body in [
            ("/internal/tick", None),
            ("/internal/process-reminders", None),
            ("/internal/process-deadline-reminders", None),
            ("/internal/cleanup-workspace-storage", {"workspace_id": str(uuid4()), "paths": [{"bucket": "meeting-transcripts", "path": "a/b"}]}),
        ]:
            if body is None:
                assert client.post(path).status_code == 401
                assert client.post(path, headers={"X-Tick-Secret": "wrong"}).status_code == 401
            else:
                assert client.post(path, json=body).status_code == 401
                assert client.post(path, json=body, headers={"X-Tick-Secret": "wrong"}).status_code == 401

        hdr = {"X-Tick-Secret": "top-secret"}
        db = MagicMock()
        db.table.return_value = _q([{"id": str(uuid4())}])

        # Connected tick + Slack enabled + Slack raises (caught)
        with patch("app.api.internal.get_supabase_client", return_value=db), \
             patch("app.api.internal.process_queued_agent_tasks"), \
             patch("app.api.internal.process_all_meeting_notifications", return_value={"pre": 1}), \
             patch("app.api.internal.process_task_submissions", return_value=2), \
             patch("app.api.internal.process_slack_outbox", side_effect=RuntimeError("slack fail")):
            r = client.post("/internal/tick", headers=hdr)
            assert r.status_code == 200
            assert r.json()["db"] == "connected"
            assert r.json()["task_submission_emails_sent"] == 2
            assert r.json()["slack"]["error"] == "RuntimeError"

        # DB ping fails (degraded) + Slack succeeds
        with patch("app.api.internal.get_supabase_client", side_effect=RuntimeError("db down")), \
             patch("app.api.internal.process_all_meeting_notifications", return_value={"pre": 0}), \
             patch("app.api.internal.process_slack_outbox", return_value=1), \
             patch("app.api.internal.process_slack_reminders", return_value={"sent": 1}), \
             patch("app.api.internal.process_slack_daily_digests", return_value=1):
            r = client.post("/internal/tick", headers=hdr)
            assert r.status_code == 200
            assert r.json()["db"] == "degraded"
            assert r.json()["task_submission_emails_sent"] == 0

        # Slack disabled
        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", False)
        with patch("app.api.internal.get_supabase_client", return_value=db), \
             patch("app.api.internal.process_queued_agent_tasks"), \
             patch("app.api.internal.process_all_meeting_notifications", return_value={}), \
             patch("app.api.internal.process_task_submissions", return_value=0):
            assert client.post("/internal/tick", headers=hdr).json()["slack"] == {}

        # process-reminders + process-deadline-reminders (Slack disabled, enabled, enabled+error)
        with patch("app.api.internal.process_all_meeting_notifications", return_value={"n": 1}):
            assert client.post("/internal/process-reminders", headers=hdr).json()["processed"] == {"n": 1}

        with patch("app.api.internal.process_deadline_24h_reminders", return_value=3):
            assert client.post("/internal/process-deadline-reminders", headers=hdr).json()["processed"]["deadline_24h_reminders_sent"] == 3

        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        with patch("app.api.internal.process_deadline_24h_reminders", return_value=1), \
             patch("app.api.internal.process_slack_reminders", return_value={"s": 2}):
            assert client.post("/internal/process-deadline-reminders", headers=hdr).json()["processed"]["slack_reminders"] == {"s": 2}

        with patch("app.api.internal.process_deadline_24h_reminders", return_value=0), \
             patch("app.api.internal.process_slack_reminders", side_effect=RuntimeError("sl fail")):
            assert client.post("/internal/process-deadline-reminders", headers=hdr).json()["processed"]["slack_reminders"] == {}

    def test_cleanup_workspace_storage_branches(self, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_TICK_SECRET", "top-secret")
        hdr = {"X-Tick-Secret": "top-secret"}
        wid = str(uuid4())

        # Unsupported bucket -> 400
        assert client.post(
            "/internal/cleanup-workspace-storage",
            headers=hdr,
            json={"workspace_id": wid, "paths": [{"bucket": "bad-bucket", "path": f"{wid}/x.txt"}]},
        ).status_code == 400

        # Invalid path not scoped to workspace -> 400
        assert client.post(
            "/internal/cleanup-workspace-storage",
            headers=hdr,
            json={"workspace_id": wid, "paths": [{"bucket": settings.STORAGE_BUCKET_TRANSCRIPTS, "path": "other/x.txt"}]},
        ).status_code == 400

        # Workspace still exists -> 409
        db = MagicMock()
        db.table.return_value = _q([{"id": wid}])
        with patch("app.api.internal.get_supabase_client", return_value=db), \
             patch("app.api.internal.is_valid_workspace_storage_path", return_value=True):
            assert client.post(
                "/internal/cleanup-workspace-storage",
                headers=hdr,
                json={"workspace_id": wid, "paths": [{"bucket": settings.STORAGE_BUCKET_TRANSCRIPTS, "path": f"{wid}/m/a.txt"}]},
            ).status_code == 409

        # Workspace gone -> clean cleanup
        db.table.return_value = _q([])
        with patch("app.api.internal.get_supabase_client", return_value=db), \
             patch("app.api.internal.is_valid_workspace_storage_path", return_value=True), \
             patch("app.api.internal.remove_storage_paths_with_retry", return_value=[]):
            res = client.post(
                "/internal/cleanup-workspace-storage",
                headers=hdr,
                json={"workspace_id": wid, "paths": [{"bucket": settings.STORAGE_BUCKET_TRANSCRIPTS, "path": f"{wid}/m/a.txt"}]},
            )
            assert res.status_code == 200 and res.json()["storage_cleanup_ok"] is True


class TestFollowupAndExtractionWhiteBox:
    def test_followup_router_all_branches_and_markdown_helper(self):
        from app.api.followup import _markdown_to_simple_html

        assert "<div style=" in _markdown_to_simple_html("**Hello**")

        mid, uid = uuid4(), uuid4()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="o@e.com")
        try:
            # No-AI 409 on draft and send
            with patch("app.api.followup.require_meeting_role", return_value={"id": str(mid), "ai_processing": False, "visibility": "workspace"}), \
                 patch("app.api.followup._check_private_meeting_access"):
                assert client.post(f"/api/meetings/{mid}/draft-followup", json={"tone": "executive"}).status_code == 409
                assert client.post(
                    f"/api/meetings/{mid}/send-followup",
                    json={"recipient_emails": ["a@b.com"], "subject": "Hi", "content_markdown": "Body"},
                ).status_code == 409

            m_ok = {"id": str(mid), "title": "Sync", "ai_processing": True, "visibility": "workspace"}
            # Unexpected exception -> 500 on draft-followup
            with patch("app.api.followup.require_meeting_role", return_value=m_ok), \
                 patch("app.api.followup._check_private_meeting_access"), \
                 patch("app.api.followup.generate_meeting_followup", side_effect=RuntimeError("boom")):
                assert client.post(f"/api/meetings/{mid}/draft-followup", json={"tone": "executive"}).status_code == 500

            # Empty recipient_emails defensive check (bypass Pydantic min_length via model_construct)
            from types import SimpleNamespace
            from fastapi import HTTPException
            from app.api.followup import send_followup

            with patch("app.api.followup.require_meeting_role", return_value=m_ok), \
                 patch("app.api.followup._check_private_meeting_access"):
                try:
                    send_followup(
                        mid,
                        SimpleNamespace(recipient_emails=[], subject="Hi", content_markdown="Body"),
                        CurrentUser(id=uid, email="o@e.com"),
                    )
                    assert False
                except HTTPException as exc:
                    assert exc.status_code == 400

            # sent_count == 0 and failed -> 502 on send-followup
            with patch("app.api.followup.require_meeting_role", return_value=m_ok), \
                 patch("app.api.followup._check_private_meeting_access"), \
                 patch("app.api.followup.send_meeting_followup", return_value=(0, ["a@b.com"])):
                assert client.post(
                    f"/api/meetings/{mid}/send-followup",
                    json={"recipient_emails": ["a@b.com"], "subject": "Hi", "content_markdown": "Body"},
                ).status_code == 502
        finally:
            app.dependency_overrides.clear()

    def test_extract_speaker_mapping_required_409(self):
        mid, uid = uuid4(), uuid4()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="o@e.com")
        try:
            m = {"id": str(mid), "ai_processing": True, "speaker_mapping_required": True, "visibility": "workspace"}
            with patch("app.api.extraction.require_meeting_role", return_value=m), \
                 patch("app.api.extraction._check_private_meeting_access"):
                assert client.post(f"/api/meetings/{mid}/extract").status_code == 409
        finally:
            app.dependency_overrides.clear()


class TestAuthWhiteBox:
    def test_forgot_password_action_link_fallback_and_email_failure_and_profile_branches(self):
        # 1. forgot-password without email_otp rewrites redirect_to and handles send_email error -> 500
        sb = MagicMock()
        sb.auth.admin.generate_link.return_value = MagicMock(
            properties=MagicMock(
                email_otp="",
                action_link="https://supa.local/verify?redirect_to=http://localhost:3000",
            )
        )
        with patch("app.api.auth.get_supabase_client", return_value=sb), \
             patch("app.api.auth.send_email") as mock_send:
            assert client.post("/api/auth/forgot-password", json={"email": "u@e.com"}).status_code == 200
            assert "redirect_to=" in mock_send.call_args.kwargs["text"]

        with patch("app.api.auth.get_supabase_client", return_value=sb), \
             patch("app.api.auth.send_email", side_effect=RuntimeError("smtp down")):
            assert client.post("/api/auth/forgot-password", json={"email": "u@e.com"}).status_code == 500

        # 2. Profile GET exception fallback & PATCH variants (empty updates, timezone-only, display_name-only)
        uid = uuid4()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="u@e.com")
        try:
            err_db = MagicMock()
            err_db.table.side_effect = RuntimeError("db err")
            with patch("app.api.auth.get_supabase_client", return_value=err_db):
                r = client.get("/api/auth/profile")
                assert r.status_code == 200 and r.json()["email"] == "u@e.com"

            ok_db = MagicMock()
            ok_db.table.return_value = _q([{"display_name": "N", "email": "u@e.com", "timezone": "UTC"}])
            with patch("app.api.auth.get_supabase_client", return_value=ok_db):
                assert client.patch("/api/auth/profile", json={}).status_code == 200
                assert client.patch("/api/auth/profile", json={"timezone": "UTC"}).status_code == 200
                assert client.patch("/api/auth/profile", json={"display_name": "New Name"}).status_code == 200
        finally:
            app.dependency_overrides.clear()


class TestAudioWhiteBox:
    def test_audio_helpers_and_route_edge_branches(self):
        from fastapi import HTTPException
        from app.api.audio import _participants, _transcript

        db = MagicMock()
        # _participants with external-only participant -> no user_ids query
        db.table.return_value = _q([{"id": str(uuid4()), "user_id": None, "external_name": "Guest"}])
        assert _participants(db, "m1")[0]["is_external"] is True

        # _transcript raises 404 on missing or non-audio transcript
        db.table.return_value = _q([{"id": "t1", "source": "text"}])
        try:
            _transcript(db, "m1")
            assert False
        except HTTPException as exc:
            assert exc.status_code == 404

        uid, mid, wid = uuid4(), uuid4(), uuid4()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="o@e.com")
        try:
            base_m = {"id": str(mid), "workspace_id": str(wid), "status": "draft", "ai_processing": True}

            with patch("app.api.audio.require_meeting_role", return_value={**base_m, "ai_processing": False}):
                assert client.post(f"/api/meetings/{mid}/audio", files={"file": ("a.mp3", b"x", "audio/mpeg")}).status_code == 409

            with patch("app.api.audio.require_meeting_role", return_value={**base_m, "status": "ready"}):
                assert client.post(f"/api/meetings/{mid}/audio", files={"file": ("a.mp3", b"x", "audio/mpeg")}).status_code == 409

            # Empty audio -> 422, oversized audio -> 413, no participants -> 409, upload failure -> 500
            with patch("app.api.audio.require_meeting_role", return_value=base_m), \
                 patch("app.api.audio.diarization.is_configured", return_value=True):
                assert client.post(f"/api/meetings/{mid}/audio", files={"file": ("a.mp3", b"", "audio/mpeg")}).status_code == 422

                with patch("app.api.audio.MAX_AUDIO_BYTES", 4):
                    assert client.post(f"/api/meetings/{mid}/audio", files={"file": ("a.mp3", b"12345", "audio/mpeg")}).status_code == 413

                db.table.return_value = _q([])
                with patch("app.api.audio.get_supabase_client", return_value=db):
                    assert client.post(f"/api/meetings/{mid}/audio", files={"file": ("a.mp3", b"123", "audio/mpeg")}).status_code == 409

                db.table.side_effect = lambda n: _q([{"id": str(uuid4()), "user_id": str(uid)}]) if n == "meeting_participants" else _q([])
                db.storage.from_.return_value.upload.side_effect = RuntimeError("storage boom")
                with patch("app.api.audio.get_supabase_client", return_value=db):
                    assert client.post(f"/api/meetings/{mid}/audio", files={"file": ("a.mp3", b"123", "audio/mpeg")}).status_code == 500

            # get_speakers ignores segments without speaker_label
            db.table.side_effect = lambda n: (
                _q([{"id": "t1", "source": "audio"}]) if n == "transcripts"
                else (_q([
                    {"speaker_label": "", "speaker_name": None, "start_ms": 0, "end_ms": 10, "text": "skip"},
                    {"speaker_label": "SPEAKER_00", "speaker_name": "Speaker 1", "start_ms": 10, "end_ms": 20, "text": "keep"},
                ]) if n == "transcript_segments" else _q([]))
            )
            with patch("app.api.audio.require_meeting_role", return_value=base_m), \
                 patch("app.api.audio.get_supabase_client", return_value=db):
                r = client.get(f"/api/meetings/{mid}/speakers")
                assert r.status_code == 200 and len(r.json()["speakers"]) == 1

            # update_speakers: processing 409, duplicate speaker_label 422, partial mapping (subset != known)
            with patch("app.api.audio.require_meeting_role", return_value={**base_m, "status": "processing"}):
                assert client.put(f"/api/meetings/{mid}/speakers", json={"mappings": [{"speaker_label": "S1", "participant_id": None}]}).status_code == 409

            with patch("app.api.audio.require_meeting_role", return_value=base_m), \
                 patch("app.api.audio.get_supabase_client", return_value=db):
                assert client.put(
                    f"/api/meetings/{mid}/speakers",
                    json={"mappings": [{"speaker_label": "S1", "participant_id": None}, {"speaker_label": "S1", "participant_id": None}]},
                ).status_code == 422

                db.table.side_effect = lambda n: (
                    _q([{"id": "t1", "source": "audio"}]) if n == "transcripts"
                    else (_q([
                        {"id": "s1", "segment_index": 0, "speaker_label": "SPEAKER_00", "speaker_name": "Speaker 1", "text": "a"},
                        {"id": "s2", "segment_index": 1, "speaker_label": "SPEAKER_01", "speaker_name": "Speaker 2", "text": "b"},
                    ]) if n == "transcript_segments" else _q([]))
                )
                r = client.put(
                    f"/api/meetings/{mid}/speakers",
                    json={"mappings": [{"speaker_label": "SPEAKER_00", "participant_id": None}]},
                )
                assert r.status_code == 200
        finally:
            app.dependency_overrides.clear()


class TestAnalyticsAndVelocityWhiteBox:
    def test_analytics_datetime_timeframes_and_late_member_tasks(self):
        from app.api.analytics import _parse_utc_datetime

        naive = _parse_utc_datetime("2026-12-01T10:00:00")
        assert naive is not None and naive.tzinfo == UTC
        assert _parse_utc_datetime("not-a-date") is None

        wid, uid, mid = uuid4(), uuid4(), uuid4()
        now = datetime.now(UTC)
        tasks = [
            # completed late, with created_at
            {
                "id": str(uuid4()), "title": "Late", "status": "done", "priority": "high",
                "deadline_utc": (now - timedelta(days=2)).isoformat(),
                "completed_at": (now - timedelta(days=1)).isoformat(),
                "created_at": (now - timedelta(days=3)).isoformat(),
                "blocked_by": None, "meeting_id": str(mid), "external_owner_label": None,
                "task_assignees": [{"user_id": str(uid), "is_primary": True}],
            },
            # completed without created_at or deadline_utc
            {
                "id": str(uuid4()), "title": "NoTS", "status": "done", "priority": "normal",
                "deadline_utc": None, "completed_at": now.isoformat(), "created_at": None,
                "blocked_by": None, "meeting_id": str(mid), "external_owner_label": None,
                "task_assignees": [{"user_id": str(uid), "is_primary": True}],
            },
            # todo & blocked
            {
                "id": str(uuid4()), "title": "Todo", "status": "todo", "priority": "low",
                "deadline_utc": None, "completed_at": None, "created_at": now.isoformat(),
                "blocked_by": None, "meeting_id": str(mid), "external_owner_label": None,
                "task_assignees": [{"user_id": str(uid), "is_primary": True}],
            },
            {
                "id": str(uuid4()), "title": "Blk", "status": "blocked", "priority": "low",
                "deadline_utc": None, "completed_at": None, "created_at": now.isoformat(),
                "blocked_by": None, "meeting_id": str(mid), "external_owner_label": None,
                "task_assignees": [{"user_id": str(uid), "is_primary": True}],
            },
            {
                "id": str(uuid4()), "title": "Other", "status": "other_state", "priority": "low",
                "deadline_utc": None, "completed_at": None, "created_at": now.isoformat(),
                "blocked_by": None, "meeting_id": str(mid), "external_owner_label": None,
                "task_assignees": [{"user_id": str(uid), "is_primary": True}],
            },
        ]
        db = MagicMock()
        db.table.side_effect = lambda n: (
            _q([{"id": str(mid), "title": "Sprint", "lifecycle": "active", "visibility": "workspace", "organiser_id": str(uid)}]) if n == "meetings"
            else (_q(tasks) if n == "tasks"
                  else (_q([{"user_id": str(uid), "role": "member"}]) if n == "workspace_members"
                        else (_q([{"id": str(uid), "display_name": "Alice", "email": "a@e.com"}]) if n == "profiles" else _q([]))))
        )
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=uid, email="a@e.com")
        try:
            with patch("app.api.analytics.require_role", return_value="admin"), \
                 patch("app.api.analytics.get_supabase_client", return_value=db):
                r7 = client.get(f"/api/workspaces/{wid}/analytics?timeframe=7d")
                r90 = client.get(f"/api/workspaces/{wid}/analytics?timeframe=90d")
                assert r7.status_code == 200 and r7.json()["kpis"]["late_completions"] == 1
                assert r90.status_code == 200 and len(r90.json()["member_evaluations"]) == 1
        finally:
            app.dependency_overrides.clear()

    def test_velocity_helpers_filters_empty_and_rollover_errors(self):
        from app.api.velocity import _compute_avg_turnaround_days, _filter_visible_meetings, _parse_iso

        assert _parse_iso("2026-12-01T10:00:00").tzinfo == UTC
        assert _parse_iso("invalid-iso") is None

        uid, mid1, mid2, tid = uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        meetings = [{"id": str(mid1), "visibility": "private", "organiser_id": str(uuid4())}]
        # Empty private_task_to_meeting
        db_vis = MagicMock()
        db_vis.table.side_effect = lambda n: _q([])
        assert _filter_visible_meetings(db_vis, meetings, [], user) == []

        # Non-empty private_task_to_meeting with both unknown tid and matching tid
        tasks_v = [{"id": str(tid), "meeting_id": str(mid1)}]
        db_vis.table.side_effect = lambda n: (
            _q([{"task_id": "unknown"}, {"task_id": str(tid)}]) if n == "task_assignees" else _q([])
        )
        assert len(_filter_visible_meetings(db_vis, meetings, tasks_v, user)) == 1

        assert _compute_avg_turnaround_days([{"status": "done", "completed_at": None, "created_at": None}]) is None

        wid = uuid4()
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 0 meetings -> selected_diff is None
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.velocity.require_role", return_value="member"), \
                 patch("app.api.velocity.get_supabase_client", return_value=db):
                rv0 = client.get(f"/api/workspaces/{wid}/velocity")
                assert rv0.status_code == 200 and rv0.json()["selected_diff"] is None

            # 2 meetings + explicit non-matching then matching base/current query params
            m_rows = [
                {"id": str(mid1), "title": "M1", "starts_at": "2026-12-01T10:00:00Z", "visibility": "workspace", "organiser_id": str(uid)},
                {"id": str(mid2), "title": "M2", "starts_at": "2026-12-05T10:00:00Z", "visibility": "workspace", "organiser_id": str(uid)},
            ]
            db.table.side_effect = lambda n: _q(m_rows) if n == "meetings" else _q([])
            with patch("app.api.velocity.require_role", return_value="member"), \
                 patch("app.api.velocity.get_supabase_client", return_value=db):
                r_nomatch = client.get(f"/api/workspaces/{wid}/velocity?base_meeting_id={uuid4()}&current_meeting_id={uuid4()}")
                r_match = client.get(f"/api/workspaces/{wid}/velocity?base_meeting_id={mid1}&current_meeting_id={mid2}")
                assert r_nomatch.status_code == 200 and r_match.status_code == 200

            # rollover_task 404 missing task, 409 done task, 409 empty update
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.velocity.require_role", return_value="member"), \
                 patch("app.api.velocity.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/rollover", json={"target_meeting_id": str(mid2)}).status_code == 404

            db.table.side_effect = lambda n: (
                _q([{"meeting_id": str(mid1), "status": "done"}]) if n == "tasks"
                else _q([{"id": str(mid1)}, {"id": str(mid2)}])
            )
            with patch("app.api.velocity.require_role", return_value="member"), \
                 patch("app.api.velocity.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/rollover", json={"target_meeting_id": str(mid2)}).status_code == 409

            t_roll = MagicMock()
            for m in ("select", "eq", "neq", "update"):
                getattr(t_roll, m).return_value = t_roll
            t_roll.execute.side_effect = [MagicMock(data=[{"meeting_id": str(mid1), "status": "todo"}]), MagicMock(data=[])]
            db.table.side_effect = lambda n: t_roll if n == "tasks" else _q([{"id": str(mid1)}, {"id": str(mid2)}])
            with patch("app.api.velocity.require_role", return_value="member"), \
                 patch("app.api.velocity.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/rollover", json={"target_meeting_id": str(mid2)}).status_code == 409
        finally:
            app.dependency_overrides.clear()
