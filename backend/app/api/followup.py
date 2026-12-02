"""Meeting Follow-Up Drafting and Dispatch API."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.meetings import _check_private_meeting_access
from app.core.config import settings
from app.core.deps import (
    DEV_USER_ID,
    ORGANISER_ROLES,
    CurrentUser,
    get_current_user,
    require_meeting_role,
)
from app.core.supabase import get_supabase_client
from app.schemas.followup import (
    DraftFollowUpRequest,
    DraftFollowUpResponse,
    SendFollowUpRequest,
    SendFollowUpResponse,
)
from app.services.email import send_meeting_followup
from app.services.llm.followup_generator import (
    MeetingContextLoadError,
    MeetingNotFoundError,
    UnresolvedFollowUpTargetError,
    _render_email_html,
    _render_markdown_body_html,
    generate_meeting_followup,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/{meeting_id}/draft-followup",
    response_model=DraftFollowUpResponse,
    status_code=status.HTTP_200_OK,
    summary="1-Click personalized follow-up generation"
)
def draft_followup(
    meeting_id: UUID,
    payload: DraftFollowUpRequest,
    user: CurrentUser = Depends(get_current_user)
) -> DraftFollowUpResponse:
    """Generate a personalized follow-up draft from a meeting.
    
    Synthesizes transcript segments, confirmed tasks, and key decisions.
    Supports targeting a specific member or the whole team, with tone presets:
    'executive' (brief), 'action_focused' (task grid), or 'chat' (Slack/WhatsApp).
    """
    meeting = require_meeting_role(meeting_id, ORGANISER_ROLES, user)
    _check_private_meeting_access(None, meeting, user)

    if not meeting.get("ai_processing", True):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI processing is disabled for this private meeting (No-AI mode)."
        )

    allow_demo_fallback = settings.ENVIRONMENT == "development" and user.id == DEV_USER_ID

    try:
        response = generate_meeting_followup(
            meeting_id=meeting_id,
            target_user_id=payload.target_user_id,
            target_name=payload.target_name,
            tone=payload.tone,
            target_participant_id=payload.target_participant_id,
            allow_demo_fallback=allow_demo_fallback,
        )
        return response
    except MeetingNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc)
        ) from exc
    except MeetingContextLoadError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc)
        ) from exc
    except UnresolvedFollowUpTargetError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc)
        ) from exc
    except Exception as exc:
        logger.error("Failed to generate follow-up draft for meeting %s: %s", meeting_id, exc, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Follow-up generation failed: {exc}"
        ) from exc


def _markdown_to_simple_html(md_text: str) -> str:
    """Convert basic markdown syntax to email-safe HTML for follow-up emails."""
    body_inner = _render_markdown_body_html(md_text)
    return (
        "<div style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;"
        f"font-size:14px;line-height:1.6;color:#18181b;max-width:650px;'>{body_inner}</div>"
    )


@router.post(
    "/{meeting_id}/send-followup",
    response_model=SendFollowUpResponse,
    status_code=status.HTTP_200_OK,
    summary="Dispatch finalized follow-up via email"
)
def send_followup(
    meeting_id: UUID,
    payload: SendFollowUpRequest,
    user: CurrentUser = Depends(get_current_user)
) -> SendFollowUpResponse:
    """Dispatch the follow-up email to specified recipient addresses.
    
    Uses zero-budget Brevo HTTPS API or standard smtplib.
    """
    meeting = require_meeting_role(meeting_id, ORGANISER_ROLES, user)
    _check_private_meeting_access(None, meeting, user)

    if not meeting.get("ai_processing", True):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI processing is disabled for this private meeting (No-AI mode)."
        )

    if not payload.recipient_emails:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one recipient email address must be provided"
        )

    html_content = _render_email_html(
        meeting_title=meeting.get("title") or "Meeting",
        subject=payload.subject,
        markdown_content=payload.content_markdown,
    )

    sent_count, failed = send_meeting_followup(
        to_emails=payload.recipient_emails,
        subject=payload.subject,
        html_body=html_content,
        text_body=payload.content_markdown,
        meeting_id=meeting_id
    )

    if sent_count == 0 and failed:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to deliver follow-up email to: {', '.join(failed)}"
        )

    return SendFollowUpResponse(
        success=True,
        recipients_count=sent_count,
        message=f"Follow-up successfully delivered to {sent_count} recipient(s).",
        failed_recipients=failed
    )
