"""Live captions must finish the meeting created in the shared UI, without duplicates."""
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.services.llm.chain import LLMCall
from app.services.llm.prompt import LLMExtraction, LLMItem
from test_e2e_sqlite import world  # noqa: F401

CALL_URL = "https://meet.google.com/abc-defg-hij"


def scheduled(world, *, ai=True):
    mid = world.create_meeting(ai_processing=ai)
    world.db.table("meetings").update({
        "starts_at": datetime.now(UTC).isoformat(), "conference_url": CALL_URL,
    }).eq("id", mid).execute()
    return mid


def upload(world):
    return world.post("/meetings/automation/extension-upload", world.priya, json={
        "workspace_id": world.workspace, "provider": "google_meet",
        "conference_url": CALL_URL + "?authuser=1", "title": "Browser call title",
        "transcript_text": "Priya: We agreed to review the launch checklist.",
        "auto_extract": False,
    })


def test_captions_attach_to_scheduled_meeting_and_preserve_details(world):  # noqa: F811
    mid = scheduled(world)
    response = upload(world)
    assert response.status_code == 201, response.text
    assert response.json()["meeting_id"] == mid
    assert response.json()["title"] == "Sprint sync"
    assert len(world.db.rows("meetings")) == 1
    assert len(world.db.rows("consents", meeting_id=mid)) == 1
    assert len(world.db.rows("meeting_participants", meeting_id=mid)) == 3
    assert world.db.rows("transcripts", meeting_id=mid)[0]["canonical_text"]


@pytest.mark.parametrize("missing_consent", [False, True])
def test_scheduled_meeting_cannot_bypass_no_ai_or_consent(world, missing_consent):  # noqa: F811
    mid = scheduled(world, ai=missing_consent)
    if missing_consent:
        world.db.table("consents").delete().eq("meeting_id", mid).execute()
    response = upload(world)
    assert response.status_code == 409, response.text
    assert not world.db.rows("transcripts")
    assert len(world.db.rows("meetings")) == 1


def test_ambiguous_repeated_call_does_not_guess_or_create_another_meeting(world):  # noqa: F811
    scheduled(world)
    scheduled(world)
    response = upload(world)
    assert response.status_code == 409, response.text
    assert not world.db.rows("transcripts")
    assert len(world.db.rows("meetings")) == 2


@pytest.mark.parametrize("meeting_status", ["draft", "processing", "ready", "failed"])
def test_repeated_caption_upload_preserves_saved_transcript(world, meeting_status):  # noqa: F811
    mid = scheduled(world)
    first = upload(world)
    assert first.status_code == 201, first.text
    transcript_id = first.json()["transcript_id"]
    world.db.table("meetings").update({"status": meeting_status}).eq("id", mid).execute()

    repeated = upload(world)

    assert repeated.status_code == 409, repeated.text
    assert len(world.db.rows("meetings")) == 1
    assert [row["id"] for row in world.db.rows("transcripts")] == [transcript_id]


@pytest.mark.parametrize("enable_ai", [False, True])
def test_calendar_scheduler_requires_opt_in_for_caption_ingestion(world, enable_ai):  # noqa: F811
    ai_fields = {"ai_processing": True, "ai_attestation": True} if enable_ai else {}
    response = world.post(f"/workspaces/{world.workspace}/meetings/schedule", world.priya, json={
        "title": "Calendar meeting",
        "starts_at": datetime.now(UTC).isoformat(),
        "duration_minutes": 45,
        "description": "Review the launch checklist",
        "conference_url": CALL_URL,
        "notify_via_email": False,
        **ai_fields,
    })
    assert response.status_code == 201, response.text
    meeting = response.json()
    assert meeting["ai_processing"] is enable_ai
    assert len(world.db.rows("consents", meeting_id=meeting["id"])) == int(enable_ai)

    captions = upload(world)
    if enable_ai:
        assert captions.status_code == 201, captions.text
        assert captions.json()["meeting_id"] == meeting["id"]
    else:
        assert captions.status_code == 409, captions.text
        assert not world.db.rows("transcripts", meeting_id=meeting["id"])
    assert len(world.db.rows("meetings")) == 1


def capture_payload(world, **overrides):
    return {
        "capture_id": str(uuid4()),
        "workspace_id": world.workspace,
        "provider": "google_meet",
        "conference_url": CALL_URL + "?authuser=1",
        "title": "Live project sync",
        "ai_attestation": True,
        **overrides,
    }


def test_extension_capture_creates_once_and_uploads_to_the_reserved_meeting(world, monkeypatch):  # noqa: F811
    payload = capture_payload(world)
    for _ in range(2):
        started = world.post("/meetings/automation/extension-capture", world.priya, json=payload)
        assert started.status_code == 201, started.text
        assert started.json()["meeting_id"] == payload["capture_id"]

    mid = payload["capture_id"]
    assert [row["conference_url"] for row in world.db.rows("meetings")] == [CALL_URL]
    assert len(world.db.rows("consents", meeting_id=mid)) == 1

    processed = []

    def extract(inputs):
        assert world.db.rows("meetings", id=mid)[0]["status"] == "processing"
        assert "Priya Nair: I'll review\nPriya Nair: the launch checklist" in inputs["transcript"]
        assert "Aman Shah: Someone should publish the Q&A" in inputs["transcript"]
        processed.append(mid)
        return LLMExtraction(items=[
            LLMItem(
                type="action", task="Review the launch checklist",
                source_excerpt="I'll review the launch checklist.", confidence=0.99,
            ),
            LLMItem(
                type="action", task="Publish the Q&A",
                source_excerpt="Someone should publish the Q&A.", confidence=0.85,
            ),
            LLMItem(
                type="action", task="Test the demo",
                source_excerpt="I will test the demo.", confidence=0.94,
            ),
        ]), [LLMCall(100, 30, 15, "hash")]

    monkeypatch.setattr("app.services.llm.runner.extract", extract)
    body = {
        "meeting_id": mid,
        "workspace_id": world.workspace,
        "segments": [
            {"speaker": "You", "text": "I'll review", "start_ms": 0, "end_ms": 2000},
            {"speaker": "Priya Nair", "text": "the launch checklist", "start_ms": 2000, "end_ms": 3000},
            {"speaker": "Aman Shah", "text": "Someone should publish the Q&A", "start_ms": 3500, "end_ms": 6500},
            {"speaker": "Speaker", "text": "I will send it tomorrow.", "start_ms": 7000, "end_ms": 8500},
            {"speaker": "Rahul", "text": "I will test the demo.", "start_ms": 9000, "end_ms": 10500},
        ],
    }
    for _ in range(2):
        result = world.post("/meetings/automation/extension-upload", world.priya, json=body)
        assert result.status_code == 201, result.text
        assert result.json()["meeting_id"] == mid
    assert processed == [mid]
    [transcript] = world.db.rows("transcripts", meeting_id=mid)
    assert "Priya Nair: I'll review\nPriya Nair: the launch checklist" in transcript["canonical_text"]
    assert "Aman Shah: Someone should publish the Q&A" in transcript["canonical_text"]
    assert "Speaker:" in transcript["canonical_text"]
    review, unassigned, demo = sorted(
        world.db.rows("extracted_items", meeting_id=mid), key=lambda row: row["source_start_ms"],
    )
    assert review["source_excerpt"] == "I'll review the launch checklist"
    assert review["source_end_ms"] == 3000 and review["owner_user_id"] == world.priya
    assert unassigned["owner_user_id"] is None and unassigned["uncertainty_flag"]
    assert demo["owner_user_id"] == world.rahul
    assert all(item["review_status"] == "needs_review" for item in (review, unassigned, demo))
    assert not world.db.rows("tasks", meeting_id=mid)

    # Publishing uses the saved owner without a manager choosing a member again.
    response = world.post(f"/meetings/{mid}/approve", world.priya, json={
        "items": [{"id": review["id"]}, {"id": demo["id"]}],
    })
    assert response.status_code == 200, response.text
    tasks = {task["extracted_item_id"]: task["id"] for task in world.db.rows("tasks", meeting_id=mid)}
    assignees = {row["task_id"]: row["user_id"] for row in world.db.rows("task_assignees")}
    assert assignees == {tasks[review["id"]]: world.priya, tasks[demo["id"]]: world.rahul}

    progress = world.client.get(
        f"/api/meetings/automation/extension-capture/{mid}",
        headers={"Authorization": f"Bearer {world.priya}"},
        params={"workspace_id": world.workspace},
    )
    assert progress.json() == {"status": "ready"}


def test_extension_capture_respects_manager_roles_and_consent(world):  # noqa: F811
    path = "/meetings/automation/extension-capture"
    assert world.post(path, world.aman, json=capture_payload(world)).status_code == 403
    assert world.post(path, world.priya, json=capture_payload(world, ai_attestation=False)).status_code == 422
    assert not world.db.rows("meetings")

    mid = scheduled(world, ai=False)
    assert world.post(path, world.priya, json=capture_payload(world)).status_code == 409
    assert world.post("/meetings/automation/extension-upload", world.priya, json={
        "meeting_id": mid, "workspace_id": world.workspace, "transcript_text": "No AI.",
    }).status_code == 409
    assert not world.db.rows("transcripts")


def test_extension_capture_reuses_a_scheduled_meeting(world):  # noqa: F811
    mid = scheduled(world)
    result = world.post("/meetings/automation/extension-capture", world.priya, json=capture_payload(world))
    assert result.status_code == 201, result.text
    assert result.json() == {"meeting_id": mid, "title": "Sprint sync"}
    assert len(world.db.rows("meetings")) == 1
