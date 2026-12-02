"""Unit tests for smart meeting headings and single-pass summary/chapters caching."""

from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from app.api.meetings import _meeting_list_items
from app.services.llm.summary_service import (
    LLMChapter,
    LLMDiscussionPoint,
    LLMSummaryAndChapters,
    generate_summary_and_chapters_bundle,
)
from app.services.llm.title_service import (
    derive_deterministic_meeting_heading,
    is_generic_meeting_title,
    resolve_meeting_heading,
)


def test_is_generic_meeting_title_detects_meet_codes_and_preserves_real_titles():
    assert is_generic_meeting_title("Meet") is True
    assert is_generic_meeting_title("Meet - hfz-wyuf-vup") is True
    assert is_generic_meeting_title("Meet – mrs-rshq-dha") is True
    assert is_generic_meeting_title("yzb-bswk-msg") is True
    assert is_generic_meeting_title("Google Meet meeting") is True
    assert is_generic_meeting_title("Zoom meeting") is True
    assert is_generic_meeting_title("Untitled Meeting") is True
    assert is_generic_meeting_title("") is True

    assert is_generic_meeting_title("Sprint sync") is False
    assert is_generic_meeting_title("Design Sprint Review") is False
    assert is_generic_meeting_title("Zoom: Product Launch") is False
    assert is_generic_meeting_title("Medical Project Backend Kickoff") is False


def test_derive_deterministic_meeting_heading_strips_fillers_and_prefers_topics():
    heading_from_items = derive_deterministic_meeting_heading(
        extracted_items=[
            {"task": "Fix webhook headers validation", "review_status": "approved"},
            {"task": "Assign backend content tasks", "review_status": "needs_review"},
        ]
    )
    assert heading_from_items == "Fix webhook headers validation & Assign backend content tasks"
    assert derive_deterministic_meeting_heading(
        extracted_items=[{"task": "Software Release Planning", "review_status": "approved"}]
    ) == "Software Release Planning"

    heading_from_transcript = derive_deterministic_meeting_heading(
        segments=[
            {"speaker_name": "Madhav", "text": "Hello, hello. Am I available?"},
            {"speaker_name": "Madhav", "text": "Hi, I have a medical project and need to assign backend tasks."},
        ]
    )
    assert heading_from_transcript is not None
    assert "hello" not in heading_from_transcript.lower()
    assert "medical project" in heading_from_transcript.lower()


def test_resolve_meeting_heading_preserves_custom_titles_and_upgrades_generic():
    assert resolve_meeting_heading("Q4 Architecture Sync", llm_heading="Something Else") is None
    upgraded = resolve_meeting_heading("Meet - hfz-wyuf-vup", llm_heading="Medical Project Task Alignment")
    assert upgraded == "Medical Project Task Alignment"


def test_meeting_list_items_upgrades_generic_meet_titles():
    now = datetime(2026, 12, 2, tzinfo=UTC)
    organiser = str(uuid4())
    rows = [
        {
            "id": str(uuid4()),
            "title": "Meet - hfz-wyuf-vup",
            "starts_at": "2026-11-12T13:56:00+00:00",
            "created_at": "2026-11-12T13:56:00+00:00",
            "timezone": "UTC",
            "status": "ready",
            "organiser_id": organiser,
            "tasks": [{"title": "Medical Project Backend Assignment", "status": "todo", "deadline_utc": None}],
            "extracted_items": [],
        },
        {
            "id": str(uuid4()),
            "title": "Meet",
            "starts_at": "2026-11-12T12:00:00+00:00",
            "created_at": "2026-11-12T12:00:00+00:00",
            "timezone": "UTC",
            "status": "ready",
            "organiser_id": organiser,
            "summary": {"key_discussion_points": [{"topic": "Webhook Headers Security Review"}]},
            "tasks": [],
            "extracted_items": [],
        },
        {
            "id": str(uuid4()),
            "title": "Custom Architecture Sync",
            "starts_at": "2026-11-12T10:00:00+00:00",
            "created_at": "2026-11-12T10:00:00+00:00",
            "timezone": "UTC",
            "status": "ready",
            "organiser_id": organiser,
            "tasks": [{"title": "Should not override", "status": "todo", "deadline_utc": None}],
            "extracted_items": [],
        },
    ]
    result = _meeting_list_items(rows, organiser, now)
    assert result[0].title == "Medical Project Backend Assignment"
    assert result[1].title == "Webhook Headers Security Review"
    assert result[2].title == "Custom Architecture Sync"


def test_generate_summary_and_chapters_bundle_runs_single_llm_call():
    meeting = {"id": str(uuid4()), "title": "Meet - hfz-wyuf-vup", "starts_at": "2026-11-12T10:00:00Z", "ai_processing": True}
    segments = [{"speaker_name": "Madhav", "text": "Assign the medical project backend task.", "start_ms": 0, "end_ms": 30000}]
    mock_bundle = LLMSummaryAndChapters(
        meeting_title="Medical Project Task Assignment",
        overview="Assigned backend tasks for the medical project.",
        key_discussion_points=[LLMDiscussionPoint(topic="Task Assignment", points=["Assigned backend task"])],
        chapters=[
            LLMChapter(
                title="Project Task Assignment",
                summary="Task allocation for medical project.",
                key_points=["Backend task assigned"],
                start_seconds=0,
                duration_seconds=30,
                end_seconds=30,
                speakers=["Madhav"],
            )
        ],
    )
    with patch("app.services.llm.summary_service._try_llm_summary_and_chapters", return_value=mock_bundle) as mock_llm:
        summary_res, chapters_res, heading = generate_summary_and_chapters_bundle(
            meeting, {"canonical_text": "Madhav: Assign the medical project backend task."}, segments, []
        )

    mock_llm.assert_called_once()
    assert heading == "Medical Project Task Assignment"
    assert summary_res.overview == "Assigned backend tasks for the medical project."
    assert chapters_res.chapter_count == 1
    assert chapters_res.chapters[0].title == "Project Task Assignment"
