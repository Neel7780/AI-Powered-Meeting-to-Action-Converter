"""Unit tests for Meeting Follow-Up Drafting and Dispatch API."""

from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage

from app.api.followup import draft_followup, send_followup
from app.core.config import settings
from app.core.deps import CurrentUser, DEV_USER_ID
from app.schemas.followup import (
    DraftFollowUpRequest,
    FollowUpTone,
    SendFollowUpRequest,
)


@pytest.fixture(autouse=True)
def configured_bedrock(monkeypatch):
    monkeypatch.setattr(settings, "AWS_BEARER_TOKEN_BEDROCK", "test-key")
    monkeypatch.setattr(settings, "LLM_PROVIDER_ALLOWLIST", ["bedrock"])


def test_draft_followup_team_wide_success():
    """Admin or organiser can generate a team-wide follow-up draft."""
    meeting_id = uuid4()
    mock_user = CurrentUser(id=DEV_USER_ID, email="admin@actionpulse.app")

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
         patch("app.services.llm.followup_generator.get_supabase_client", side_effect=RuntimeError("offline")), \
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
    mock_user = CurrentUser(id=DEV_USER_ID, email="admin@actionpulse.app")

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
         patch("app.services.llm.followup_generator.get_supabase_client", side_effect=RuntimeError("offline")), \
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
    mock_user = CurrentUser(id=DEV_USER_ID, email="admin@actionpulse.app")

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
         patch("app.services.llm.followup_generator.get_supabase_client", side_effect=RuntimeError("offline")), \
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
    mock_user = CurrentUser(id=DEV_USER_ID, email="admin@actionpulse.app")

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


def test_send_followup_preserves_html_or_rerenders_edited_markdown():
    """Unedited drafts keep provided HTML; edited drafts get full branded HTML rendering."""
    meeting_id = uuid4()
    mock_user = CurrentUser(id=DEV_USER_ID, email="admin@actionpulse.app")
    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 3 Review",
        "status": "ready",
    }

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.api.followup.send_meeting_followup", return_value=(1, [])) as mock_send:
        send_followup(
            meeting_id=meeting_id,
            payload=SendFollowUpRequest(
                recipient_emails=["member@workspace.io"],
                subject="Recap",
                content_markdown="### Summary\nBody paragraph",
                content_html="<html><body>Branded HTML</body></html>",
            ),
            user=mock_user,
        )
        assert mock_send.call_args.kwargs["html_body"] == "<html><body>Branded HTML</body></html>"

        send_followup(
            meeting_id=meeting_id,
            payload=SendFollowUpRequest(
                recipient_emails=["member@workspace.io"],
                subject="Edited Recap",
                content_markdown="### Action Items\n| Task | Owner |\n| :--- | :--- |\n| **Ship fix** | Arnav |",
                content_html=None,
            ),
            user=mock_user,
        )
        rendered_html = mock_send.call_args.kwargs["html_body"]
        assert "ActionPulse" in rendered_html
        assert "<table" in rendered_html
        assert "<strong>Ship fix</strong>" in rendered_html
        assert "<h3" in rendered_html and "Body paragraph" not in rendered_html


def test_render_email_html_and_whatsapp_preserve_sections_and_tables():
    """Headings stay separate from lists/paragraphs and WhatsApp keeps action tables."""
    import urllib.parse
    from app.services.llm.followup_generator import (
        _build_deterministic_followup,
        _generate_whatsapp_url,
        _get_demo_meeting_data,
        _render_email_html,
    )

    ctx = _get_demo_meeting_data(uuid4())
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
    mock_user = CurrentUser(id=DEV_USER_ID, email="admin@actionpulse.app")
    meeting_record = {
        "id": str(meeting_id),
        "workspace_id": str(uuid4()),
        "title": "Sprint 2 Architecture Sync",
        "status": "ready",
    }

    with patch("app.api.followup.require_meeting_role", return_value=meeting_record), \
         patch("app.services.llm.followup_generator.get_supabase_client", side_effect=RuntimeError("offline")), \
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
