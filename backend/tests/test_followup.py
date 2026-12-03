"""Unit tests for Meeting Follow-Up Drafting and Dispatch API."""

from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage

from app.api.followup import draft_followup, send_followup
from app.core.config import settings
from app.core.deps import CurrentUser
from app.schemas.followup import (
    DraftFollowUpRequest,
    FollowUpTone,
    SendFollowUpRequest,
)


def _meeting_context(meeting_id: UUID | str) -> dict:
    """Sample meeting context for follow-up tests."""
    return {
        "id": str(meeting_id),
        "title": "Sprint 2 Architecture & AI Staging Review",
        "starts_at": "2026-10-24T10:00:00Z",
        "timezone": "Asia/Kolkata",
        "organiser_name": "Madhav Chauhan",
        "ai_processing": True,
        "participants": [
            {"participant_id": "10000000-0000-0000-0000-000000000001", "user_id": "00000000-0000-0000-0000-000000000001", "name": "Arnav Pandita", "email": "arnav.pandita@workspace.io", "is_organiser": False, "is_attendee": True},
            {"participant_id": "10000000-0000-0000-0000-000000000002", "user_id": "00000000-0000-0000-0000-000000000002", "name": "Bharat Odedara", "email": "bharat.odedara@workspace.io", "is_organiser": False, "is_attendee": True},
            {"participant_id": "10000000-0000-0000-0000-000000000003", "user_id": "00000000-0000-0000-0000-000000000003", "name": "Yuvraj Katara", "email": "yuvraj.katara@workspace.io", "is_organiser": False, "is_attendee": True},
            {"participant_id": "10000000-0000-0000-0000-000000000004", "user_id": "00000000-0000-0000-0000-000000000004", "name": "Madhav Chauhan", "email": "madhav.chauhan@workspace.io", "is_organiser": True, "is_attendee": True},
            {"participant_id": "10000000-0000-0000-0000-000000000005", "user_id": "00000000-0000-0000-0000-000000000005", "name": "Harshil Patel", "email": "harshil.patel@workspace.io", "is_organiser": False, "is_attendee": True},
        ],
        "decisions": [
            {"text": "Confirmed zero-budget architecture using FastAPI, Supabase free tier, and Gemini 3.1 Flash-Lite.", "speaker": "Madhav Chauhan"},
            {"text": "All candidate action items require human organizer approval before publishing to Kanban.", "speaker": "Yuvraj Katara"},
            {"text": "WhatsApp sharing will use zero-cost wa.me prefilled URL links instead of paid Business API.", "speaker": "Harshil Patel"}
        ],
        "tasks": [
            {
                "id": "t-1",
                "title": "Build 1-Click WhatsApp share link generator",
                "owner_id": "00000000-0000-0000-0000-000000000005",
                "owner_name": "Harshil Patel",
                "deadline": "2026-11-02",
                "priority": "high",
                "quote": "Harshil will complete the wa.me URL generator component by Monday."
            },
            {
                "id": "t-2",
                "title": "Configure Brevo free SMTP and email delivery fallback",
                "owner_id": "00000000-0000-0000-0000-000000000002",
                "owner_name": "Bharat Odedara",
                "deadline": "2026-11-03",
                "priority": "urgent",
                "quote": "Bharat will wire up Brevo HTTPS API to bypass Render outbound SMTP blocks."
            },
            {
                "id": "t-3",
                "title": "Implement RLS database policies for workspace invites",
                "owner_id": "00000000-0000-0000-0000-000000000001",
                "owner_name": "Arnav Pandita",
                "deadline": "2026-11-04",
                "priority": "normal",
                "quote": "Arnav will write the migration for workspace_invites with RLS enforcement."
            }
        ],
        "transcript_summary": "The team reviewed the Sprint 2 deliverables, aligning on the staging review gate, email delivery constraints on Render, and Kanban task flow."
    }


@pytest.fixture(autouse=True)
def configured_bedrock(monkeypatch):
    monkeypatch.setattr(settings, "AWS_BEARER_TOKEN_BEDROCK", "test-key")
    monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["bedrock"])


def test_draft_followup_team_wide_success():
    """Admin or organiser can generate a team-wide follow-up draft."""
    meeting_id = uuid4()
    mock_user = CurrentUser(id=uuid4(), email="admin@actionpulse.app")

    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 2 Architecture Sync",
        "status": "ready"
    }

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = AIMessage(
        content=[{"type": "text", "text": "SUBJECT: [ActionPulse] Follow-Up: Sprint 2 Architecture Sync\n---BODY---\n### Executive Summary\nThe team aligned on Sprint 2 milestones.\n- [ ] Configure Brevo"}]
    )

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.services.llm.followup_generator._load_meeting_context", side_effect=_meeting_context), \
         patch("app.services.llm.followup_generator.create_chat_model", return_value=mock_llm):
        res = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(tone=FollowUpTone.EXECUTIVE),
            user=mock_user
        )
        assert str(res.meeting_id) == str(meeting_id)
        assert res.tone == FollowUpTone.EXECUTIVE
        assert "Sprint 2" in res.subject
        assert len(res.content_markdown) > 0
        assert len(res.content_html) > 0
        assert res.whatsapp_share_url.startswith("https://wa.me/?text=")
        assert len(res.participants) > 0
        mock_llm.invoke.assert_called_once()


def test_draft_followup_personalized_member_success():
    """Generating personalized 1-to-1 follow-up targets specific member and scopes recipient email."""
    meeting_id = uuid4()
    target_user_id = UUID("00000000-0000-0000-0000-000000000002")
    mock_user = CurrentUser(id=uuid4(), email="admin@actionpulse.app")

    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 2 Architecture Sync",
        "status": "ready"
    }

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = AIMessage(
        content="SUBJECT: [ActionPulse] Follow-Up for Bharat Odedara: Sprint 2 Architecture Sync\n---BODY---\nHi Bharat Odedara,\nHere are your deliverables for this week:\n- [ ] Configure Brevo SMTP"
    )

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.services.llm.followup_generator._load_meeting_context", side_effect=_meeting_context), \
         patch("app.services.llm.followup_generator.create_chat_model", return_value=mock_llm):
        res = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(
                target_user_id=target_user_id,
                target_name="Bharat Odedara",
                tone=FollowUpTone.ACTION_FOCUSED
            ),
            user=mock_user
        )
        assert res.target_name == "Bharat Odedara"
        assert res.tone == FollowUpTone.ACTION_FOCUSED
        assert res.recipient_emails == ["bharat.odedara@workspace.io"]
        assert "Bharat Odedara" in res.content_markdown
        assert res.whatsapp_share_url.startswith("https://wa.me/?text=")


def test_draft_followup_chat_tone():
    """Chat tone produces Slack/WhatsApp formatted message with emojis and bullets."""
    meeting_id = uuid4()
    mock_user = CurrentUser(id=uuid4(), email="admin@actionpulse.app")

    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Product Design Huddle",
        "status": "ready"
    }

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = AIMessage(
        content="SUBJECT: [ActionPulse] Quick Sync Recap\n---BODY---\n👋 Quick recap from today's sync!\n- Deliverables: @Harshil on wa.me link"
    )

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.services.llm.followup_generator._load_meeting_context", side_effect=_meeting_context), \
         patch("app.services.llm.followup_generator.create_chat_model", return_value=mock_llm):
        res = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(tone=FollowUpTone.CHAT),
            user=mock_user
        )
        assert res.tone == FollowUpTone.CHAT
        assert "recap" in res.content_markdown.lower()
        assert "https://wa.me/?text=" in res.whatsapp_share_url


def test_send_followup_success():
    """Dispatching email calls zero-budget email service."""
    meeting_id = uuid4()
    mock_user = CurrentUser(id=uuid4(), email="admin@actionpulse.app")

    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 2 Architecture Sync",
        "status": "ready"
    }

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.api.followup.send_meeting_followup", return_value=(2, [])):
        res = send_followup(
            meeting_id=meeting_id,
            payload=SendFollowUpRequest(
                recipient_emails=["member1@workspace.io", "member2@workspace.io"],
                subject="[ActionPulse] Follow-Up: Sprint 2 Architecture Sync",
                content_markdown="## Meeting Follow-Up\nKey takeaways...",
                content_html="<p>Meeting Follow-Up</p>"
            ),
            user=mock_user
        )
        assert res.success is True
        assert res.recipients_count == 2


def test_send_followup_always_renders_server_html_from_final_markdown_and_subject():
    """Send endpoint always renders branded server HTML from final subject & Markdown (never trusts stale client HTML)."""
    meeting_id = uuid4()
    mock_user = CurrentUser(id=uuid4(), email="admin@actionpulse.app")
    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 3 Review",
        "status": "ready",
    }

    markdown_body = (
        "### Summary\n"
        "Aligned on release gates.\n\n"
        "### Action Items\n"
        "- [ ] **Verify staging**\n"
        "- Confirm rollout owner\n\n"
        "| Task | Owner |\n"
        "| :--- | :--- |\n"
        "| **Ship fix** | Arnav |"
    )

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.api.followup.send_meeting_followup", return_value=(1, [])) as mock_send:
        send_followup(
            meeting_id=meeting_id,
            payload=SendFollowUpRequest(
                recipient_emails=["member@workspace.io"],
                subject="Final Subject Line",
                content_markdown=markdown_body,
                content_html="<html><body>STALE CLIENT HTML</body></html>",
            ),
            user=mock_user,
        )
        sent_from_stale = mock_send.call_args.kwargs["html_body"]
        assert "STALE CLIENT HTML" not in sent_from_stale
        assert "<title>Final Subject Line</title>" in sent_from_stale
        assert "ActionPulse" in sent_from_stale
        assert "<h3" in sent_from_stale
        assert "<ul" in sent_from_stale and "<li" in sent_from_stale
        assert "<table" in sent_from_stale and "<th" in sent_from_stale
        assert "<strong>Ship fix</strong>" in sent_from_stale

        send_followup(
            meeting_id=meeting_id,
            payload=SendFollowUpRequest(
                recipient_emails=["member@workspace.io"],
                subject="Final Subject Line",
                content_markdown=markdown_body,
                content_html=None,
            ),
            user=mock_user,
        )
        sent_from_none = mock_send.call_args.kwargs["html_body"]
        assert sent_from_none == sent_from_stale


def test_render_email_html_and_whatsapp_preserve_sections_and_tables():
    """Headings stay separate from lists/paragraphs and WhatsApp keeps action tables."""
    import urllib.parse
    from app.services.llm.followup_generator import (
        _build_deterministic_followup,
        _generate_whatsapp_url,
        _render_email_html,
    )

    ctx = _meeting_context(uuid4())
    subj, exec_md = _build_deterministic_followup(ctx, None, None, FollowUpTone.EXECUTIVE)
    exec_html = _render_email_html(ctx["title"], subj, exec_md)

    assert "<h3>" not in exec_html
    assert "<h3 style=\"font-size:16px;" in exec_html
    assert "</h3>\n<ul " in exec_html
    assert "<strong>Decision:</strong>" in exec_html
    assert "- **Decision:**" not in exec_html

    action_subj, action_md = _build_deterministic_followup(ctx, None, None, FollowUpTone.ACTION_FOCUSED)
    wa_url = _generate_whatsapp_url(action_subj, action_md)
    decoded = urllib.parse.unquote_plus(wa_url.split("text=", 1)[1])
    assert "Build 1-Click WhatsApp share link generator" in decoded
    assert "Harshil Patel" in decoded


def test_draft_followup_rejects_unresolved_individual_targets():
    """Stale target IDs or unknown names raise a clear validation error with no fallback to team emails."""
    from app.services.llm.followup_generator import (
        UnresolvedFollowUpTargetError,
        generate_meeting_followup,
    )

    meeting_id = uuid4()
    mock_user = CurrentUser(id=uuid4(), email="admin@actionpulse.app")
    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 2 Architecture Sync",
        "status": "ready",
    }

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.services.llm.followup_generator._load_meeting_context", side_effect=_meeting_context), \
         patch("app.services.llm.followup_generator.create_chat_model") as mock_model:
        # 1. Stale UUID even with matching display name is rejected with HTTP 422
        with pytest.raises(HTTPException) as exc_stale:
            draft_followup(
                meeting_id=meeting_id,
                payload=DraftFollowUpRequest(
                    target_user_id=uuid4(),
                    target_name="Bharat Odedara",
                    tone=FollowUpTone.EXECUTIVE,
                ),
                user=mock_user,
            )
        assert exc_stale.value.status_code == 422
        assert "could not be resolved" in exc_stale.value.detail

        # 2. Unknown external name is rejected with HTTP 422
        with pytest.raises(HTTPException) as exc_unknown:
            draft_followup(
                meeting_id=meeting_id,
                payload=DraftFollowUpRequest(
                    target_user_id=None,
                    target_name="Unknown Recipient",
                    tone=FollowUpTone.EXECUTIVE,
                ),
                user=mock_user,
            )
        assert exc_unknown.value.status_code == 422

        # 3. Direct service call raises UnresolvedFollowUpTargetError (ValueError) without LLM calls
        with pytest.raises(UnresolvedFollowUpTargetError):
            generate_meeting_followup(
                meeting_id=meeting_id,
                target_user_id=None,
                target_name="Alex Nonexistent",
                tone=FollowUpTone.EXECUTIVE,
            )
        mock_model.assert_not_called()


def _make_mock_supabase_for_meeting(
    *,
    meeting: dict | None,
    meeting_participants: list[dict],
    tasks: list[dict],
    task_assignees: list[dict],
    profiles: list[dict],
    extracted_items: list[dict] | None = None,
    transcripts: list[dict] | None = None,
):
    """Build a minimal chainable Supabase mock keyed by table name."""
    table_rows = {
        "meetings": [meeting] if meeting is not None else [],
        "meeting_participants": meeting_participants,
        "tasks": tasks,
        "task_assignees": task_assignees,
        "profiles": profiles,
        "extracted_items": extracted_items or [],
        "transcripts": transcripts or [],
    }

    def table(name: str):
        q = MagicMock()
        q.select.return_value = q
        q.eq.return_value = q
        q.in_.return_value = q
        q.limit.return_value = q
        q.execute.return_value = MagicMock(data=table_rows.get(name, []))
        return q

    db = MagicMock()
    db.table.side_effect = table
    return db


def test_draft_followup_resolves_same_name_guests_and_no_email_guest():
    """Guests resolve strictly by meeting_participants.id within the meeting and empty email yields []."""
    meeting_id = uuid4()
    organiser_id = uuid4()
    guest1_pid = str(uuid4())
    guest2_pid = str(uuid4())
    no_email_pid = str(uuid4())
    other_meeting_pid = str(uuid4())
    real_user = CurrentUser(id=organiser_id, email="org@workspace.io")

    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Client Onboarding Sync",
        "organiser_id": str(organiser_id),
        "ai_processing": True,
    }
    db = _make_mock_supabase_for_meeting(
        meeting=meeting_row,
        meeting_participants=[
            {"id": guest1_pid, "user_id": None, "external_name": "Alex Guest <alex.one@client.io>"},
            {"id": guest2_pid, "user_id": None, "external_name": "Alex Guest <alex.two@client.io>"},
            {"id": no_email_pid, "user_id": None, "external_name": "Offline Guest"},
        ],
        tasks=[],
        task_assignees=[],
        profiles=[{"id": str(organiser_id), "display_name": "Organiser", "email": "org@workspace.io"}],
    )

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = AIMessage(
        content="SUBJECT: [ActionPulse] Follow-Up\n---BODY---\nHi Alex Guest,\nThanks for joining."
    )

    with patch("app.api.followup.require_meeting_role", return_value=meeting_row), \
         patch("app.services.llm.followup_generator.get_supabase_client", return_value=db), \
         patch("app.services.llm.followup_generator.create_chat_model", return_value=mock_llm):
        # 1. Selecting the second same-name guest gets only their own address
        res_guest2 = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(
                target_participant_id=guest2_pid,
                target_user_id=None,
                target_name="Alex Guest",
                tone=FollowUpTone.EXECUTIVE,
            ),
            user=real_user,
        )
        assert res_guest2.target_participant_id == guest2_pid
        assert res_guest2.recipient_emails == ["alex.two@client.io"]

        # 2. Selecting a guest with no email returns empty recipient_emails so Send stays disabled
        res_no_email = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(
                target_participant_id=no_email_pid,
                target_name="Offline Guest",
                tone=FollowUpTone.EXECUTIVE,
            ),
            user=real_user,
        )
        assert res_no_email.target_participant_id == no_email_pid
        assert res_no_email.recipient_emails == []

        # 3. Participant ID from another meeting fails validation with HTTP 422
        with pytest.raises(HTTPException) as exc_other:
            draft_followup(
                meeting_id=meeting_id,
                payload=DraftFollowUpRequest(
                    target_participant_id=other_meeting_pid,
                    tone=FollowUpTone.EXECUTIVE,
                ),
                user=real_user,
            )
        assert exc_other.value.status_code == 422


def test_draft_followup_all_attendees_excludes_non_attending_assignee():
    """All Attendees omits non-attending task assignees while keeping them selectable individually."""
    meeting_id = uuid4()
    attendee_uid = str(uuid4())
    assignee_uid = str(uuid4())
    attendee_pid = str(uuid4())
    task_id = str(uuid4())
    real_user = CurrentUser(id=UUID(attendee_uid), email="attendee@workspace.io")

    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Weekly Engineering Sync",
        "organiser_id": attendee_uid,
        "ai_processing": True,
    }
    db = _make_mock_supabase_for_meeting(
        meeting=meeting_row,
        meeting_participants=[
            {"id": attendee_pid, "user_id": attendee_uid, "external_name": None},
        ],
        tasks=[
            {
                "id": task_id,
                "title": "Audit database indexes",
                "deadline_utc": "2026-12-05T10:00:00Z",
                "priority": "high",
                "source_excerpt": "Assign index audit to Priya.",
            }
        ],
        task_assignees=[{"task_id": task_id, "user_id": assignee_uid, "is_primary": True}],
        profiles=[
            {"id": attendee_uid, "display_name": "Attending Lead", "email": "attendee@workspace.io"},
            {"id": assignee_uid, "display_name": "Priya Assignee", "email": "priya@workspace.io"},
        ],
    )

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = AIMessage(
        content="SUBJECT: [ActionPulse] Recap\n---BODY---\nSummary body"
    )

    with patch("app.api.followup.require_meeting_role", return_value=meeting_row), \
         patch("app.services.llm.followup_generator.get_supabase_client", return_value=db), \
         patch("app.services.llm.followup_generator.create_chat_model", return_value=mock_llm):
        # 1. All Attendees draft sends only to actual meeting attendees
        res_all = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(tone=FollowUpTone.EXECUTIVE),
            user=real_user,
        )
        assert res_all.recipient_emails == ["attendee@workspace.io"]
        non_attending = [p for p in res_all.participants if str(p.user_id) == assignee_uid]
        assert len(non_attending) == 1
        assert non_attending[0].is_attendee is False
        assert non_attending[0].task_count == 1

        # 2. Non-attending assignee can still be targeted individually
        res_individual = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(
                target_user_id=assignee_uid,
                target_name="Priya Assignee",
                tone=FollowUpTone.EXECUTIVE,
            ),
            user=real_user,
        )
        assert res_individual.recipient_emails == ["priya@workspace.io"]
        assert res_individual.target_name == "Priya Assignee"


def test_draft_followup_db_failure_fails_safely_and_model_fallback_still_works():
    """Simulated DB failures never return demo fixtures; model failures still use deterministic fallback."""
    from app.services.llm.followup_generator import (
        MeetingContextLoadError,
        generate_meeting_followup,
    )

    meeting_id = uuid4()
    real_user_id = uuid4()
    real_user = CurrentUser(id=real_user_id, email="real.organiser@workspace.io")
    meeting_row = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Real Production Meeting",
        "organiser_id": str(real_user_id),
        "ai_processing": True,
    }

    # 1. Direct DB failure must raise MeetingContextLoadError (no demo fixture draft)
    with patch("app.services.llm.followup_generator.get_supabase_client", side_effect=RuntimeError("DB down")):
        with pytest.raises(MeetingContextLoadError):
            generate_meeting_followup(meeting_id=meeting_id)

    # 2. Endpoint DB failure for a real user returns retryable HTTP 503 (no demo recipients)
    with patch("app.api.followup.require_meeting_role", return_value=meeting_row), \
         patch("app.services.llm.followup_generator.get_supabase_client", side_effect=RuntimeError("DB down")):
        with pytest.raises(HTTPException) as exc_db:
            draft_followup(
                meeting_id=meeting_id,
                payload=DraftFollowUpRequest(tone=FollowUpTone.EXECUTIVE),
                user=real_user,
            )
        assert exc_db.value.status_code == 503

    # 3. Missing meeting returns HTTP 404 for a real user
    empty_db = _make_mock_supabase_for_meeting(
        meeting=None, meeting_participants=[], tasks=[], task_assignees=[], profiles=[]
    )
    with patch("app.api.followup.require_meeting_role", return_value=meeting_row), \
         patch("app.services.llm.followup_generator.get_supabase_client", return_value=empty_db):
        with pytest.raises(HTTPException) as exc_missing:
            draft_followup(
                meeting_id=meeting_id,
                payload=DraftFollowUpRequest(tone=FollowUpTone.EXECUTIVE),
                user=real_user,
            )
        assert exc_missing.value.status_code == 404

    # 4. Loaded real meeting + model invocation failure still produces deterministic fallback
    real_db = _make_mock_supabase_for_meeting(
        meeting=meeting_row,
        meeting_participants=[{"id": str(uuid4()), "user_id": str(real_user_id), "external_name": None}],
        tasks=[],
        task_assignees=[],
        profiles=[{"id": str(real_user_id), "display_name": "Real Organiser", "email": "real.organiser@workspace.io"}],
    )
    failing_llm = MagicMock()
    failing_llm.invoke.side_effect = RuntimeError("Bedrock timeout")
    with patch("app.api.followup.require_meeting_role", return_value=meeting_row), \
         patch("app.services.llm.followup_generator.get_supabase_client", return_value=real_db), \
         patch("app.services.llm.followup_generator.create_chat_model", return_value=failing_llm):
        res = draft_followup(
            meeting_id=meeting_id,
            payload=DraftFollowUpRequest(tone=FollowUpTone.EXECUTIVE),
            user=real_user,
        )
        assert res.meeting_title == "Real Production Meeting"
        assert res.recipient_emails == ["real.organiser@workspace.io"]
        assert "Real Production Meeting" in res.content_markdown
