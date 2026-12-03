"""Tests for BE-4 Meetings and Transcript Ingestion API."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.services.llm.summary_service import (
    LLMChapter,
    LLMDiscussionPoint,
    LLMSummaryAndChapters,
)
from main import app

client = TestClient(app)


@pytest.mark.parametrize(
    ("method", "resource", "payload"),
    [
        ("GET", "summary", {}),
        ("GET", "chapters", {}),
        ("GET", "speakers", {}),
        ("PUT", "speakers", {"json": {"mappings": [{"speaker_label": "Speaker 1"}]}}),
        ("POST", "transcript", {"data": {"text": "Private notes"}}),
        ("POST", "audio", {"files": {"file": ("test.wav", b"audio")}}),
        ("POST", "refine", {"json": {"feedback": "Clarify this task"}}),
    ],
)
def test_private_meeting_access_requires_more_than_workspace_role(method, resource, payload):
    meeting_id = uuid4()
    user = CurrentUser(id=uuid4(), email="organiser@example.com")
    meeting = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "visibility": "private",
        "organiser_id": str(uuid4()),
        "status": "draft",
    }
    db = MagicMock()

    def table(name):
        query = MagicMock()
        query.select.return_value = query
        query.eq.return_value = query
        query.limit.return_value = query
        query.execute.return_value.data = {
            "meetings": [meeting],
            "workspace_members": [{"role": "organiser"}],
        }.get(name, [])
        return query

    db.table.side_effect = table
    with patch.dict(app.dependency_overrides, {get_current_user: lambda: user}), \
         patch("app.core.deps.get_supabase_client", return_value=db):
        response = client.request(method, f"/api/meetings/{meeting_id}/{resource}", **payload)

    assert response.status_code == 404
    assert response.json()["detail"] == "Meeting not found"


def test_create_meeting_success():
    workspace_id = uuid4()
    caller_id = uuid4()
    participant_id = uuid4()

    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    # DB mocks
    db = MagicMock()

    # workspace_members check for caller
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.in_.return_value = wm_mock
    # 1st call for require_role -> role='admin'
    # 2nd call for participants check -> participant_id in active members
    wm_mock.execute.side_effect = [
        MagicMock(data=[{"role": "admin"}]),
        MagicMock(data=[{"user_id": str(participant_id)}]),
    ]

    # meetings insert
    meetings_mock = MagicMock()
    meetings_mock.insert.return_value = meetings_mock
    meeting_record = {
        "id": str(uuid4()),
        "workspace_id": str(workspace_id),
        "title": "Sprint 1 Kickoff",
        "starts_at": "2026-10-15T10:00:00Z",
        "timezone": "Asia/Kolkata",
        "organiser_id": str(caller_id),
        "ai_processing": True,
        "visibility": "workspace",
        "status": "draft",
        "lifecycle": "active",
        "created_at": "2026-10-12T00:00:00Z",
    }
    meetings_mock.execute.return_value = MagicMock(data=[meeting_record])

    # participants and consents inserts
    mp_mock = MagicMock()
    mp_mock.insert.return_value = mp_mock
    mp_mock.execute.return_value = MagicMock(data=[])

    consents_mock = MagicMock()
    consents_mock.insert.return_value = consents_mock
    consents_mock.execute.return_value = MagicMock(data=[])

    def table_router(name):
        if name == "workspace_members":
            return wm_mock
        if name == "meetings":
            return meetings_mock
        if name == "meeting_participants":
            return mp_mock
        if name == "consents":
            return consents_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):

            payload = {
                "title": "Sprint 1 Kickoff",
                "starts_at": "2026-10-15T10:00:00Z",
                "timezone": "Asia/Kolkata",
                "participant_user_ids": [str(participant_id)],
                "external_participants": ["Vendor Partner"],
                "ai_processing": True,
                "ai_attestation": True,
            }
            resp = client.post(f"/api/workspaces/{workspace_id}/meetings", json=payload)
            assert resp.status_code == 201
            data = resp.json()
            assert data["title"] == "Sprint 1 Kickoff"
            assert "status" not in data
            assert meetings_mock.insert.call_args.args[0]["status"] == "draft"
            assert data["ai_processing"] is True
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_schedule_meeting_success():
    workspace_id = uuid4()
    caller_id = uuid4()
    participant_id = uuid4()

    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.in_.return_value = wm_mock
    wm_mock.execute.side_effect = [
        MagicMock(data=[{"role": "admin"}]),
        MagicMock(data=[{"user_id": str(participant_id)}]),
    ]

    meeting_record = {
        "id": str(uuid4()),
        "workspace_id": str(workspace_id),
        "title": "Future Strategy Session",
        "starts_at": "2026-11-25T14:00:00Z",
        "duration_minutes": 45,
        "timezone": "Asia/Kolkata",
        "organiser_id": str(caller_id),
        "ai_processing": True,
        "visibility": "workspace",
        "status": "draft",
        "lifecycle": "active",
        "conference_url": "https://meet.google.com/abc-defg-hij",
        "description": "Align on Q1 priorities and review roadmap",
        "created_at": "2026-11-20T00:00:00Z",
    }
    meetings_mock = MagicMock()
    meetings_mock.insert.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[meeting_record])

    mp_mock = MagicMock()
    mp_mock.insert.return_value = mp_mock
    mp_mock.execute.return_value = MagicMock(data=[])

    consents_mock = MagicMock()
    consents_mock.insert.return_value = consents_mock
    consents_mock.execute.return_value = MagicMock(data=[])

    def table_router(name):
        if name == "workspace_members":
            return wm_mock
        if name == "meetings":
            return meetings_mock
        if name == "meeting_participants":
            return mp_mock
        if name == "consents":
            return consents_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db), \
             patch("app.api.meetings.send_meeting_schedule_invitations", return_value=(2, ["admin@example.com", "guest@example.com"])) as mock_send_invites:

            payload = {
                "title": "Future Strategy Session",
                "starts_at": "2026-11-25T14:00:00Z",
                "duration_minutes": 45,
                "timezone": "Asia/Kolkata",
                "participant_user_ids": [str(participant_id)],
                "external_participants": ["guest@example.com"],
                "conference_url": "https://meet.google.com/abc-defg-hij",
                "description": "Align on Q1 priorities and review roadmap",
                "notify_via_email": True,
                "ai_processing": True,
                "ai_attestation": True,
            }
            resp = client.post(f"/api/workspaces/{workspace_id}/meetings/schedule", json=payload)
            assert resp.status_code == 201
            data = resp.json()
            assert data["title"] == "Future Strategy Session"
            assert data["duration_minutes"] == 45
            assert data["ai_processing"] is True
            assert data["description"] == "Align on Q1 priorities and review roadmap"
            assert data["conference_url"] == "https://meet.google.com/abc-defg-hij"
            assert data["notifications_sent"] == 2
            assert "guest@example.com" in data["notified_recipients"]
            assert data["google_calendar_url"] is not None
            assert "calendar.google.com" in data["google_calendar_url"]
            assert mock_send_invites.called
            assert consents_mock.insert.called
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_schedule_meeting_requires_attestation_when_ai_enabled():
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])
    db.table.return_value = wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):

            payload = {
                "title": "Future Strategy Session",
                "starts_at": "2026-11-25T14:00:00Z",
                "timezone": "Asia/Kolkata",
                "ai_processing": True,
                "ai_attestation": False,
            }
            resp = client.post(f"/api/workspaces/{workspace_id}/meetings/schedule", json=payload)
            assert resp.status_code == 422
            assert "attestation required" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_send_invites_reuses_persisted_duration_and_agenda():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    participant_id = uuid4()

    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()

    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Product Roadmap Sync",
        "starts_at": "2026-11-25T14:00:00Z",
        "timezone": "Asia/Kolkata",
        "duration_minutes": 45,
        "description": "Review Q1 deliverables and milestones",
        "organiser_id": str(caller_id),
        "visibility": "workspace",
        "conference_url": "https://meet.google.com/abc-defg-hij",
    }

    m_query = MagicMock()
    m_query.select.return_value = m_query
    m_query.eq.return_value = m_query
    m_query.limit.return_value = m_query
    m_query.execute.return_value = MagicMock(data=[meeting_record])

    wm_query = MagicMock()
    wm_query.select.return_value = wm_query
    wm_query.eq.return_value = wm_query
    wm_query.execute.return_value = MagicMock(data=[{"role": "organiser"}])

    mp_query = MagicMock()
    mp_query.select.return_value = mp_query
    mp_query.eq.return_value = mp_query
    mp_query.execute.return_value = MagicMock(data=[
        {"user_id": str(participant_id), "external_name": None},
        {"user_id": None, "external_name": "contractor@example.com"},
    ])

    def table_router(name):
        if name == "meetings":
            return m_query
        if name == "workspace_members":
            return wm_query
        if name == "meeting_participants":
            return mp_query
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db), \
             patch("app.api.meetings.send_meeting_schedule_invitations", return_value=(2, ["participant@example.com", "contractor@example.com"])) as mock_send_invites:

            resp = client.post(f"/api/meetings/{meeting_id}/send-invites")
            assert resp.status_code == 200
            data = resp.json()
            assert data["meeting_id"] == str(meeting_id)
            assert data["notifications_sent"] == 2
            assert mock_send_invites.called

            kwargs = mock_send_invites.call_args.kwargs
            assert kwargs["duration_minutes"] == 45
            assert kwargs["description"] == "Review Q1 deliverables and milestones"
            assert kwargs["title"] == "Product Roadmap Sync"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_send_invites_blocks_private_meeting_for_unauthorized_user():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    other_organiser_id = uuid4()

    mock_user = CurrentUser(id=caller_id, email="other-organiser@example.com")

    db = MagicMock()

    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Private 1-on-1",
        "starts_at": "2026-11-25T14:00:00Z",
        "timezone": "Asia/Kolkata",
        "duration_minutes": 30,
        "description": "Confidential discussion",
        "organiser_id": str(other_organiser_id),
        "visibility": "private",
        "conference_url": None,
    }

    m_query = MagicMock()
    m_query.select.return_value = m_query
    m_query.eq.return_value = m_query
    m_query.limit.return_value = m_query
    m_query.execute.return_value = MagicMock(data=[meeting_record])

    wm_query = MagicMock()
    wm_query.select.return_value = wm_query
    wm_query.eq.return_value = wm_query
    wm_query.execute.return_value = MagicMock(data=[{"role": "organiser"}])

    mp_query = MagicMock()
    mp_query.select.return_value = mp_query
    mp_query.eq.return_value = mp_query
    mp_query.limit.return_value = mp_query
    mp_query.execute.return_value = MagicMock(data=[])

    ta_query = MagicMock()
    ta_query.select.return_value = ta_query
    ta_query.eq.return_value = ta_query
    ta_query.limit.return_value = ta_query
    ta_query.execute.return_value = MagicMock(data=[])

    def table_router(name):
        if name == "meetings":
            return m_query
        if name == "workspace_members":
            return wm_query
        if name == "meeting_participants":
            return mp_query
        if name == "task_assignees":
            return ta_query
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):

            resp = client.post(f"/api/meetings/{meeting_id}/send-invites")
            assert resp.status_code == 404
            assert resp.json()["detail"] == "Meeting not found"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_create_meeting_requires_attestation():
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])
    db.table.return_value = wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):

            payload = {
                "title": "Sprint 1 Planning",
                "starts_at": "2026-10-15T10:00:00Z",
                "timezone": "Asia/Kolkata",
                "ai_processing": True,
                "ai_attestation": False,  # Missing required attestation!
            }
            resp = client.post(f"/api/workspaces/{workspace_id}/meetings", json=payload)
            assert resp.status_code == 422
            assert "attestation required" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_create_meeting_forbidden_for_regular_member():
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="member@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])  # Only member role!
    db.table.return_value = wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db):
            payload = {
                "title": "Unauthorized Meeting",
                "starts_at": "2026-10-15T10:00:00Z",
                "timezone": "Asia/Kolkata",
                "ai_processing": False,
                "ai_attestation": False,
            }
            resp = client.post(f"/api/workspaces/{workspace_id}/meetings", json=payload)
            assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_create_meeting_invalid_timezone():
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])
    db.table.return_value = wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db):
            payload = {
                "title": "Invalid TZ Meeting",
                "starts_at": "2026-10-15T10:00:00Z",
                "timezone": "Mars/Olympus_Mons",
                "ai_processing": False,
                "ai_attestation": False,
            }
            resp = client.post(f"/api/workspaces/{workspace_id}/meetings", json=payload)
            assert resp.status_code == 422
            assert "invalid timezone" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_submit_transcript_paste_success():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()

    # require_meeting_role mocks:
    # 1) select * from meetings where id = meeting_id
    # 2) select role from workspace_members
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "status": "draft"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])

    transcripts_mock = MagicMock()
    transcripts_mock.delete.return_value = transcripts_mock
    transcripts_mock.eq.return_value = transcripts_mock
    transcripts_mock.insert.return_value = transcripts_mock
    transcripts_mock.execute.return_value = MagicMock(data=[{"id": str(uuid4())}])

    segments_mock = MagicMock()
    segments_mock.insert.return_value = segments_mock
    segments_mock.execute.return_value = MagicMock(data=[])

    def table_router(name):
        if name == "meetings":
            return meetings_mock
        if name == "workspace_members":
            return wm_mock
        if name == "transcripts":
            return transcripts_mock
        if name == "transcript_segments":
            return segments_mock
        return MagicMock()

    db.table.side_effect = table_router

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):

            pasted_text = (
                "Priya: Let's start the sprint review.\n"
                "Rahul: I will fix the login bug by Wednesday.\n"
                "Aman: I will prepare the onboarding flow by Friday."
            )
            resp = client.post(
                f"/api/meetings/{meeting_id}/transcript",
                data={"text": pasted_text}
            )
            assert resp.status_code == 201
            data = resp.json()
            assert data["segment_count"] == 3
            assert data["word_count"] > 10
            assert "transcript_id" in data
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_submit_transcript_conflict_on_ready_status():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "status": "ready"  # Already processed!
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])

    db.table.side_effect = lambda name: meetings_mock if name == "meetings" else wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db):
            resp = client.post(
                f"/api/meetings/{meeting_id}/transcript",
                data={"text": "Priya: Hello"}
            )
            assert resp.status_code == 409
            assert "before processing starts" in resp.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_submit_transcript_file_upload_vtt():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "status": "draft"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])

    transcripts_mock = MagicMock()
    transcripts_mock.delete.return_value = transcripts_mock
    transcripts_mock.eq.return_value = transcripts_mock
    transcripts_mock.insert.return_value = transcripts_mock
    transcripts_mock.execute.return_value = MagicMock(data=[{"id": str(uuid4())}])

    segments_mock = MagicMock()
    segments_mock.insert.return_value = segments_mock
    segments_mock.execute.return_value = MagicMock(data=[])

    db.table.side_effect = lambda name: {
        "meetings": meetings_mock,
        "workspace_members": wm_mock,
        "transcripts": transcripts_mock,
        "transcript_segments": segments_mock,
    }.get(name, MagicMock())

    storage_mock = MagicMock()
    db.storage.from_.return_value = storage_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):

            vtt_content = (
                "WEBVTT\n\n"
                "00:00:01.000 --> 00:00:04.000\n"
                "<v Priya>Hello team, let's start the demo.\n\n"
                "00:00:05.000 --> 00:00:08.000\n"
                "<v Rahul>I will fix the bug by tomorrow.\n"
            )

            resp = client.post(
                f"/api/meetings/{meeting_id}/transcript",
                files={"file": ("meeting.vtt", vtt_content.encode("utf-8"), "text/vtt")}
            )
            assert resp.status_code == 201
            data = resp.json()
            assert data["segment_count"] == 2
            storage_mock.upload.assert_called_once()
            call_kwargs = storage_mock.upload.call_args[1]
            assert call_kwargs["path"] == f"{workspace_id}/{meeting_id}/meeting.vtt"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_submit_transcript_unsupported_file_extension():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="admin@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "status": "draft"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])

    db.table.side_effect = lambda name: meetings_mock if name == "meetings" else wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.post(
                f"/api/meetings/{meeting_id}/transcript",
                files={"file": ("notes.xlsx", b"PK\x03\x04...", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
            )
            assert resp.status_code == 422
            assert "unsupported file format" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("role", ["member", "owner"])
def test_get_meeting_summary_success(role):
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="member@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Design Sprint Review",
        "status": "ready",
        "created_at": "2026-10-22T10:00:00Z",
        "updated_at": "2026-10-22T11:00:00Z"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": role}])

    transcripts_mock = MagicMock()
    transcripts_mock.select.return_value = transcripts_mock
    transcripts_mock.eq.return_value = transcripts_mock
    transcripts_mock.order.return_value = transcripts_mock
    transcripts_mock.limit.return_value = transcripts_mock
    transcripts_mock.execute.return_value = MagicMock(data=[{
        "id": "trans-101",
        "canonical_text": "Karthik: Welcome everyone. Asha: Let's discuss action items."
    }])

    segments_mock = MagicMock()
    segments_mock.select.return_value = segments_mock
    segments_mock.eq.return_value = segments_mock
    segments_mock.order.return_value = segments_mock
    segments_mock.execute.return_value = MagicMock(data=[
        {"id": "seg-1", "speaker_name": "Karthik", "text": "Welcome to the sprint review.", "start_ms": 0, "end_ms": 285000, "segment_index": 0},
        {"id": "seg-2", "speaker_name": "Asha", "text": "We need a dedicated action items tab.", "start_ms": 312000, "end_ms": 760000, "segment_index": 1},
    ])

    decisions_mock = MagicMock()
    decisions_mock.select.return_value = decisions_mock
    decisions_mock.eq.return_value = decisions_mock
    decisions_mock.execute.return_value = MagicMock(data=[{
        "id": "dec-101",
        "task": "Adopt teal accent theme",
        "type": "decision",
        "source_excerpt": "Adopt teal accent theme",
        "source_start_ms": 145000,
        "owner_name": "Karthik"
    }])

    def table_mock(name: str):
        if name == "meetings":
            return meetings_mock
        if name == "workspace_members":
            return wm_mock
        if name == "transcripts":
            return transcripts_mock
        if name == "transcript_segments":
            return segments_mock
        if name == "extracted_items":
            return decisions_mock
        return MagicMock()

    db.table.side_effect = table_mock

    mock_llm_summary = LLMSummaryAndChapters(
        overview="Design Sprint Review: team reviewed sidebar redesign and confirmed action items.",
        key_discussion_points=[
            LLMDiscussionPoint(
                topic="Sidebar Redesign",
                points=["Adopt teal accent theme", "Improve navigation hierarchy"],
                timestamp="00:00",
                speakers=["Karthik", "Asha"],
            )
        ],
        outcomes=["Adopted teal accent theme"],
        next_steps=["Asha: complete action items tab"],
        chapters=[],
    )

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db), \
             patch("app.services.llm.summary_service._try_llm_summary_and_chapters", return_value=mock_llm_summary):
            resp = client.get(f"/api/meetings/{meeting_id}/summary")
            assert resp.status_code == 200
            data = resp.json()
            assert data["meeting_id"] == str(meeting_id)
            assert "Design Sprint Review" in data["overview"]
            assert len(data["key_discussion_points"]) > 0
            assert data["key_discussion_points"][0]["topic"] == "Sidebar Redesign"
            assert len(data["decisions"]) == 1
            assert data["decisions"][0]["id"] == "dec-101"
            assert data["decisions"][0]["speaker"] == "Karthik"
            assert len(data["speaker_insights"]) == 2
            assert data["speaker_insights"][0]["speaker"] in ["Karthik", "Asha"]
            assert data["model_used"] == settings.BEDROCK_MODEL_ID
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_get_meeting_summary_empty_transcript():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="member@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Empty Transcript Meeting",
        "status": "ready"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    empty_mock = MagicMock()
    empty_mock.select.return_value = empty_mock
    empty_mock.eq.return_value = empty_mock
    empty_mock.order.return_value = empty_mock
    empty_mock.limit.return_value = empty_mock
    empty_mock.execute.return_value = MagicMock(data=[])

    def table_mock(name: str):
        if name == "meetings":
            return meetings_mock
        if name == "workspace_members":
            return wm_mock
        return empty_mock

    db.table.side_effect = table_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.get(f"/api/meetings/{meeting_id}/summary")
            assert resp.status_code == 200
            data = resp.json()
            assert data["meeting_id"] == str(meeting_id)
            assert "No transcript has been submitted yet" in data["overview"]
            assert data["key_discussion_points"] == []
            assert data["decisions"] == []
            assert data["outcomes"] == []
            assert data["speaker_insights"] == []
            assert data["model_used"] == "none"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_get_meeting_summary_forbidden_for_non_member():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="stranger@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Private Strategic Review",
        "status": "ready"
    }])

    # Not a member of the workspace -> returns 404 to avoid leaking workspace existence
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[])

    db.table.side_effect = lambda name: meetings_mock if name == "meetings" else wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.get(f"/api/meetings/{meeting_id}/summary")
            assert resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_get_meeting_summary_forbidden_for_guest_role():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="guest@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Private Strategic Review",
        "status": "ready"
    }])

    # Member exists, but role="guest" is not allowed (allowed: admin, organiser, member)
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "guest"}])

    db.table.side_effect = lambda name: meetings_mock if name == "meetings" else wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.get(f"/api/meetings/{meeting_id}/summary")
            assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("role", ["member", "owner"])
def test_get_meeting_chapters_success(role):
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="member@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Design Sprint Review",
        "status": "ready"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": role}])

    transcripts_mock = MagicMock()
    transcripts_mock.select.return_value = transcripts_mock
    transcripts_mock.eq.return_value = transcripts_mock
    transcripts_mock.order.return_value = transcripts_mock
    transcripts_mock.limit.return_value = transcripts_mock
    transcripts_mock.execute.return_value = MagicMock(data=[{
        "id": "trans-101",
        "canonical_text": "Karthik: Intro. Asha: Sidebar design. Vikram: API latency."
    }])

    segments_mock = MagicMock()
    segments_mock.select.return_value = segments_mock
    segments_mock.eq.return_value = segments_mock
    segments_mock.order.return_value = segments_mock
    segments_mock.execute.return_value = MagicMock(data=[
        {"id": "seg-1", "speaker_name": "Karthik", "text": "Welcome to the sprint review.", "start_ms": 0, "end_ms": 300000, "segment_index": 0},
        {"id": "seg-2", "speaker_name": "Asha", "text": "Here is the sidebar redesign.", "start_ms": 312000, "end_ms": 750000, "segment_index": 1},
        {"id": "seg-3", "speaker_name": "Vikram", "text": "API response is sub-second.", "start_ms": 760000, "end_ms": 1200000, "segment_index": 2},
    ])

    items_mock = MagicMock()
    items_mock.select.return_value = items_mock
    items_mock.eq.return_value = items_mock
    items_mock.execute.return_value = MagicMock(data=[
        {
            "id": "ai-101",
            "task": "Update accent styling",
            "type": "action",
            "source_excerpt": "Update accent styling",
            "source_start_ms": 320000,
            "owner_name": "Karthik"
        }
    ])

    def table_mock(name: str):
        if name == "meetings":
            return meetings_mock
        if name == "workspace_members":
            return wm_mock
        if name == "transcripts":
            return transcripts_mock
        if name == "transcript_segments":
            return segments_mock
        if name == "extracted_items":
            return items_mock
        return MagicMock()

    db.table.side_effect = table_mock

    mock_llm_chapters = LLMSummaryAndChapters(
        overview="Design Sprint Review overview",
        chapters=[
            LLMChapter(
                title="Introduction & Sprint Goals",
                summary="Welcome team and set sprint goals.",
                key_points=["Welcome to the sprint review."],
                start_seconds=0,
                duration_seconds=300,
                speakers=["Karthik"],
            ),
            LLMChapter(
                title="Sidebar Redesign & Styling",
                summary="Review of sidebar redesign and accent styling updates.",
                key_points=["Update accent styling", "Sidebar layout review"],
                start_seconds=300,
                duration_seconds=450,
                speakers=["Asha"],
            ),
            LLMChapter(
                title="API Latency Benchmarks",
                summary="Evaluation of backend response times and latency.",
                key_points=["API response is sub-second."],
                start_seconds=750,
                duration_seconds=450,
                speakers=["Vikram"],
            ),
        ],
    )

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db), \
             patch("app.services.llm.summary_service._try_llm_summary_and_chapters", return_value=mock_llm_chapters):
            resp = client.get(f"/api/meetings/{meeting_id}/chapters")
            assert resp.status_code == 200
            data = resp.json()
            assert data["meeting_id"] == str(meeting_id)
            assert data["chapter_count"] == 3
            assert len(data["chapters"]) == 3
            assert data["chapters"][0]["title"] == "Introduction & Sprint Goals"
            assert data["chapters"][0]["timestamp"] == "00:00"
            assert data["chapters"][0]["action_item_count"] == 0
            assert data["chapters"][1]["title"] == "Sidebar Redesign & Styling"
            assert data["chapters"][1]["timestamp"] == "05:00"
            assert data["chapters"][1]["action_item_count"] == 1
            assert "ai-101" in data["chapters"][1]["action_item_ids"]
            assert data["chapters"][2]["title"] == "API Latency Benchmarks"
            assert data["chapters"][2]["timestamp"] == "12:30"
            # Action item at 320000ms (5m20s) should link to the corresponding chapter
            all_linked_actions = [ai for ch in data["chapters"] for ai in ch["action_item_ids"]]
            assert "ai-101" in all_linked_actions
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_get_meeting_chapters_empty_transcript():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="member@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Empty Chapters Meeting",
        "status": "ready"
    }])

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "member"}])

    empty_mock = MagicMock()
    empty_mock.select.return_value = empty_mock
    empty_mock.eq.return_value = empty_mock
    empty_mock.order.return_value = empty_mock
    empty_mock.limit.return_value = empty_mock
    empty_mock.execute.return_value = MagicMock(data=[])

    def table_mock(name: str):
        if name == "meetings":
            return meetings_mock
        if name == "workspace_members":
            return wm_mock
        return empty_mock

    db.table.side_effect = table_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.get(f"/api/meetings/{meeting_id}/chapters")
            assert resp.status_code == 200
            data = resp.json()
            assert data["meeting_id"] == str(meeting_id)
            assert data["chapter_count"] == 0
            assert data["chapters"] == []
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_get_meeting_chapters_forbidden_for_non_member():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="outsider@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Restricted Meeting",
        "status": "ready"
    }])

    # Not a member of the workspace -> returns 404 to avoid leaking workspace existence
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[])

    db.table.side_effect = lambda name: meetings_mock if name == "meetings" else wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.get(f"/api/meetings/{meeting_id}/chapters")
            assert resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_get_meeting_chapters_forbidden_for_guest_role():
    meeting_id = uuid4()
    workspace_id = uuid4()
    caller_id = uuid4()
    mock_user = CurrentUser(id=caller_id, email="guest@example.com")

    db = MagicMock()
    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[{
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Restricted Meeting",
        "status": "ready"
    }])

    # Member exists, but role="guest" is not allowed (allowed: admin, organiser, member)
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "guest"}])

    db.table.side_effect = lambda name: meetings_mock if name == "meetings" else wm_mock

    app.dependency_overrides[get_current_user] = lambda: mock_user
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.get(f"/api/meetings/{meeting_id}/chapters")
            assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def _mock_delete_db(
    role: str | None,
    meeting_row: dict | None,
    *,
    is_participant: bool = False,
    has_task_assignment: bool = False,
):
    db = MagicMock()

    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": role}] if role else [])

    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.update.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[meeting_row] if meeting_row else [])

    mp_mock = MagicMock()
    mp_mock.select.return_value = mp_mock
    mp_mock.eq.return_value = mp_mock
    mp_mock.limit.return_value = mp_mock
    mp_mock.execute.return_value = MagicMock(data=[{"id": "mp-1"}] if is_participant else [])

    ta_mock = MagicMock()
    ta_mock.select.return_value = ta_mock
    ta_mock.eq.return_value = ta_mock
    ta_mock.limit.return_value = ta_mock
    ta_mock.execute.return_value = MagicMock(data=[{"task_id": "t-1"}] if has_task_assignment else [])

    def table_router(name: str):
        if name == "workspace_members":
            return wm_mock
        if name == "meetings":
            return meetings_mock
        if name == "meeting_participants":
            return mp_mock
        if name == "task_assignees":
            return ta_mock
        return MagicMock()

    db.table.side_effect = table_router
    return db, meetings_mock


@pytest.mark.parametrize("role", ["owner", "admin"])
def test_delete_meeting_allows_owner_and_admin(role):
    workspace_id = uuid4()
    meeting_id = uuid4()
    caller_id = uuid4()
    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "organiser_id": str(uuid4()),
        "visibility": "workspace",
        "lifecycle": "active",
    }
    db, meetings_mock = _mock_delete_db(role, meeting_row)

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=caller_id, email=f"{role}@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.delete(f"/api/workspaces/{workspace_id}/meetings/{meeting_id}")
            assert resp.status_code == 204
            meetings_mock.eq.assert_any_call("lifecycle", "active")
            meetings_mock.update.assert_called_once_with({"lifecycle": "deleted"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("role", ["organiser", "member"])
def test_delete_meeting_forbidden_for_non_admin_roles(role):
    workspace_id = uuid4()
    meeting_id = uuid4()
    caller_id = uuid4()
    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "organiser_id": str(caller_id),
        "visibility": "workspace",
        "lifecycle": "active",
    }
    db, meetings_mock = _mock_delete_db(role, meeting_row)

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=caller_id, email=f"{role}@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.delete(f"/api/workspaces/{workspace_id}/meetings/{meeting_id}")
            assert resp.status_code == 403
            meetings_mock.update.assert_not_called()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_delete_meeting_denied_for_other_workspace_admin():
    workspace_id = uuid4()
    meeting_id = uuid4()
    caller_id = uuid4()
    db, meetings_mock = _mock_delete_db(None, None)

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=caller_id, email="other-admin@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.delete(f"/api/workspaces/{workspace_id}/meetings/{meeting_id}")
            assert resp.status_code == 404
            meetings_mock.update.assert_not_called()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_delete_meeting_denied_for_private_meeting_without_access():
    workspace_id = uuid4()
    meeting_id = uuid4()
    caller_id = uuid4()
    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "organiser_id": str(uuid4()),
        "visibility": "private",
        "lifecycle": "active",
    }
    db, meetings_mock = _mock_delete_db(
        "admin",
        meeting_row,
        is_participant=False,
        has_task_assignment=False,
    )

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=caller_id, email="admin@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.delete(f"/api/workspaces/{workspace_id}/meetings/{meeting_id}")
            assert resp.status_code == 404
            meetings_mock.update.assert_not_called()
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_delete_meeting_allowed_for_private_meeting_participant_admin():
    workspace_id = uuid4()
    meeting_id = uuid4()
    caller_id = uuid4()
    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "organiser_id": str(uuid4()),
        "visibility": "private",
        "lifecycle": "active",
    }
    db, meetings_mock = _mock_delete_db("admin", meeting_row, is_participant=True)

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=caller_id, email="admin@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db):
            resp = client.delete(f"/api/workspaces/{workspace_id}/meetings/{meeting_id}")
            assert resp.status_code == 204
            meetings_mock.update.assert_called_once_with({"lifecycle": "deleted"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_deleted_meeting_blocked_from_detail_summary_chapters_and_chat():
    workspace_id = uuid4()
    meeting_id = uuid4()
    caller_id = uuid4()
    deleted_meeting = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": "Deleted Sync",
        "starts_at": "2026-10-05T10:00:00Z",
        "timezone": "UTC",
        "organiser_id": str(caller_id),
        "visibility": "workspace",
        "status": "ready",
        "lifecycle": "deleted",
        "created_at": "2026-10-05T09:00:00Z",
    }

    db = MagicMock()
    wm_mock = MagicMock()
    wm_mock.select.return_value = wm_mock
    wm_mock.eq.return_value = wm_mock
    wm_mock.execute.return_value = MagicMock(data=[{"role": "admin"}])

    meetings_mock = MagicMock()
    meetings_mock.select.return_value = meetings_mock
    meetings_mock.eq.return_value = meetings_mock
    meetings_mock.neq.return_value = meetings_mock
    meetings_mock.order.return_value = meetings_mock
    meetings_mock.limit.return_value = meetings_mock
    meetings_mock.execute.return_value = MagicMock(data=[deleted_meeting])

    db.table.side_effect = lambda name: wm_mock if name == "workspace_members" else meetings_mock

    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=caller_id, email="admin@example.com")
    try:
        with patch("app.core.deps.get_supabase_client", return_value=db), \
             patch("app.api.meetings.get_supabase_client", return_value=db), \
             patch("app.api.chat.get_supabase_client", return_value=db):
            assert client.get(f"/api/meetings/{meeting_id}").status_code == 404
            assert client.get(f"/api/meetings/{meeting_id}/tasks").status_code == 404
            assert client.get(f"/api/meetings/{meeting_id}/summary").status_code == 404
            assert client.get(f"/api/meetings/{meeting_id}/chapters").status_code == 404
            assert client.post(
                "/api/chat/message",
                json={"workspace_id": str(workspace_id), "meeting_id": str(meeting_id), "query": "Summary?"},
            ).status_code == 404
            chat_list = client.get(f"/api/chat/workspaces/{workspace_id}/meetings")
            assert chat_list.status_code == 200
            assert chat_list.json() == []
    finally:
        app.dependency_overrides.pop(get_current_user, None)





def test_transcript_rejects_oversized_declared_body_before_parsing():
    response = client.post(
        f"/api/meetings/{uuid4()}/transcript",
        content=b"",
        headers={"Content-Length": str(20 * 1024 * 1024)},
    )
    assert response.status_code == 413


def test_transcript_rejects_oversized_streaming_multipart_body():
    boundary = "test-upload"
    prefix = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        'filename="notes.txt"\r\nContent-Type: text/plain\r\n\r\n'
    ).encode()
    body = (chunk for chunk in [prefix, *(b"x" * 1024 * 1024 for _ in range(12))])
    response = client.post(
        f"/api/meetings/{uuid4()}/transcript",
        content=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert response.status_code == 413
