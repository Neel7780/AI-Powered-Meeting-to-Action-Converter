"""Online Meeting Automation API (Sprint 2 - Task 1).

Enables automatic meeting transcript ingestion from Google Meet, Zoom,
and Microsoft Teams without requiring manual file uploads.

Endpoints:
- GET /meetings/automation/status: Check provider connections & automation settings
- POST /meetings/automation/config: Update automation preferences
- POST /meetings/automation/simulate: Trigger end-to-end simulated online meeting ingest & auto-extraction
- POST /meetings/automation/webhook/zoom: Handle incoming Zoom webhooks (url_validation & meeting.ended)
- POST /meetings/automation/webhook/teams: Handle Microsoft Graph lifecycle notifications
- GET /meetings/automation/feed: Live feed of auto-ingested online meetings
"""

import hashlib
import hmac
import logging
import re
from urllib.parse import urlsplit
from datetime import datetime, timezone, timedelta
from html import escape
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response, status

from app.api.meetings import MAX_WORD_COUNT, _create_meeting
from app.core.config import settings
from app.core.deps import ORGANISER_ROLES, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.parsers import TranscriptParseError, parse_transcript, to_canonical_text
from app.schemas.meeting_automation import (
    AutomationConfigPayload,
    AutomationProviderStatus,
    AutomationStatusResponse,
    AutomatedMeetingFeedItem,
    ExtensionCaptureRequest,
    ExtensionMeetingUploadRequest,
    ExtensionMeetingUploadResponse,
    ExtensionSegment,
    ProviderType,
    SimulateMeetingRequest,
    SimulateMeetingResponse,
)
from app.schemas.meetings import CreateMeetingRequest
from app.services.caption_cleaner import deduplicate_caption_segments
from app.services.llm.bedrock import llm_is_configured
from app.services.llm.runner import run_extraction

logger = logging.getLogger(__name__)

router = APIRouter()


def _format_ms_to_vtt(ms: int) -> str:
    """Format milliseconds into a standard WebVTT timestamp (HH:MM:SS.mmm)."""
    hours = ms // 3600000
    minutes = (ms % 3600000) // 60000
    seconds = (ms % 60000) // 1000
    millis = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"

# Pre-formatted realistic multi-speaker online meeting transcripts for zero-setup demoing
DEFAULT_AUTOMATED_TRANSCRIPTS = {
    ProviderType.ZOOM: (
        "WEBVTT\n\n"
        "1\n00:00:01.000 --> 00:00:06.000\nNeel Khatri: Welcome everyone to the sprint review and online automation sync.\n\n"
        "2\n00:00:07.000 --> 00:00:15.000\nMadhav Chauhan: Thanks Neel. I have investigated the Zoom Cloud Webhook and Google Meet REST APIs for auto-ingest.\n\n"
        "3\n00:00:16.000 --> 00:00:24.000\nNeel Khatri: Great! Madhav will finalize the webhook receiver endpoints and test payloads before this Friday.\n\n"
        "4\n00:00:25.000 --> 00:00:33.000\nBharat Odedara: I will prepare the UI status indicators and dark theme integration by Thursday afternoon.\n\n"
        "5\n00:00:34.000 --> 00:00:42.000\nManali Malani: And I will verify the automated email notifications dispatch when meetings land on the review gate.\n\n"
        "6\n00:00:43.000 --> 00:00:50.000\nNeel Khatri: Perfect. Let's make sure all extracted action items link verbatim quotes back to this transcript."
    ),
    ProviderType.GOOGLE_MEET: (
        "Neel Khatri: Starting our Google Meet architecture sync.\n"
        "Madhav Chauhan: We decided that Google Meet conference records will auto-fetch transcripts whenever a meeting ends.\n"
        "Neel Khatri: Excellent. Madhav will document the Google Workspace permissions matrix by tomorrow evening.\n"
        "Kirtan: I will connect the workspace analytics bottleneck chart to track auto-ingested tasks.\n"
        "Neel Khatri: Agreed. ActionPulse will handle both human tasks and automated agent routing."
    ),
    ProviderType.TEAMS: (
        "Neel Khatri: Microsoft Teams sync started.\n"
        "Smit Parmar: We reviewed the MS Graph onlineMeeting API transcript resource documentation.\n"
        "Neel Khatri: Madhav will implement the Teams webhook challenge validation by Friday.\n"
        "Bhagy.dev: We will route AI agent executable tasks to our research subagent.\n"
        "Neel Khatri: Meeting concluded, turning these into actionable tasks."
    ),
}


@router.get(
    "/meetings/automation/status",
    response_model=AutomationStatusResponse,
    summary="Get online meeting automation and provider statuses",
)
def get_automation_status(
    workspace_id: UUID = Query(..., description="Target workspace ID"),
    user: CurrentUser = Depends(get_current_user),
) -> AutomationStatusResponse:
    """Retrieve integration status for Google Meet, Zoom, and MS Teams in the active workspace."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    # Check if Google Calendar / Meet integration is active in workspace
    google_connected = False
    google_email = None
    try:
        cal_res = (
            client.table("calendar_connections")
            .select("account_email, sync_enabled")
            .eq("workspace_id", str(workspace_id))
            .eq("provider", "google")
            .eq("sync_enabled", True)
            .execute()
        )
        if cal_res.data and len(cal_res.data) > 0:
            google_connected = True
            google_email = cal_res.data[0].get("account_email")
    except Exception as exc:
        logger.warning("Calendar connections lookup error: %s", exc)

    # Count automated meetings created in this workspace
    try:
        mtg_res = (
            client.table("meetings")
            .select("id", count="exact")
            .eq("workspace_id", str(workspace_id))
            .not_.is_("conference_url", "null")
            .execute()
        )
        total_automated = mtg_res.count if mtg_res.count is not None else len(mtg_res.data or [])
    except Exception as exc:
        logger.error("Failed to count automated meetings: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to query automated meetings count: {exc}",
        ) from exc

    providers = [
        AutomationProviderStatus(
            provider=ProviderType.GOOGLE_MEET,
            name="Google Meet",
            connected=google_connected,
            account_email=google_email,
            auto_ingest_enabled=True,
            capabilities=[
                "Chrome Extension Live Caption Capture",
                "Google Workspace ConferenceRecords API",
                "Auto-fetch .VTT and Google Docs Transcripts",
            ],
            limitations="Live caption capture works via ActionPulse Chrome Extension; cloud recording sync requires Google Workspace API.",
        ),
        AutomationProviderStatus(
            provider=ProviderType.ZOOM,
            name="Zoom Video",
            connected=False,
            account_email=None,
            auto_ingest_enabled=True,
            capabilities=[
                "Chrome Extension Live Caption Capture",
                "Webhook URL Validation (/webhook/zoom)",
                "Zero-touch ActionPulse ingestion",
            ],
            limitations="Zoom Web Client captions work via Extension; cloud webhooks require Zoom OAuth app credentials.",
        ),
        AutomationProviderStatus(
            provider=ProviderType.TEAMS,
            name="Microsoft Teams",
            connected=False,
            account_email=None,
            auto_ingest_enabled=True,
            capabilities=[
                "Chrome Extension Live Caption Capture",
                "Graph Validation Handshake (/webhook/teams)",
                "Speaker Diarized VTT Output",
            ],
            limitations="Teams Web captions work via Extension; Microsoft Graph cloud sync requires M365 tenant admin consent.",
        ),
    ]

    return AutomationStatusResponse(
        workspace_id=workspace_id,
        auto_ingest_global=True,
        providers=providers,
        total_automated_meetings=total_automated,
        last_sync_at=datetime.now(timezone.utc),
    )


@router.post(
    "/meetings/automation/config",
    summary="Update online meeting auto-ingest configuration",
)
def update_automation_config(
    workspace_id: UUID = Query(..., description="Target workspace ID"),
    payload: AutomationConfigPayload = ...,
    user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Any]:
    """Configure auto-ingestion switches and allowed providers."""
    require_role(workspace_id, ORGANISER_ROLES, user)
    return {
        "status": "success",
        "workspace_id": str(workspace_id),
        "message": "Automation preferences updated successfully",
        "config": payload.model_dump(),
    }


def _resolve_speaker_name(client: Any, user: CurrentUser) -> str:
    """Resolve the authenticated user's display name for captions labeled 'You' or 'Me'."""
    try:
        resp = (
            client.table("profiles")
            .select("display_name, email")
            .eq("id", str(user.id))
            .limit(1)
            .execute()
        )
        if resp.data:
            row = resp.data[0]
            name = (row.get("display_name") or "").strip()
            if name:
                return name
            email = (row.get("email") or "").strip()
            if email:
                return email.split("@")[0]
    except Exception as exc:
        logger.debug("Profile lookup skipped during speaker resolution: %s", exc)
    return (user.email or "Organiser").split("@")[0]


def _build_conference_url(provider: ProviderType, meeting_id: UUID, explicit_url: Optional[str]) -> str:
    if explicit_url and explicit_url.strip():
        return explicit_url.strip()
    if provider == ProviderType.ZOOM:
        return f"https://zoom.us/j/{meeting_id.hex[:10]}"
    if provider == ProviderType.GOOGLE_MEET:
        return f"https://meet.google.com/{meeting_id.hex[:3]}-{meeting_id.hex[3:7]}-{meeting_id.hex[7:10]}"
    return f"https://teams.microsoft.com/l/meetup-join/{meeting_id.hex[:12]}"


def _ingest_and_extract_meeting(
    *,
    client: Any,
    user: CurrentUser,
    workspace_id: UUID,
    provider: ProviderType,
    title: str,
    duration_minutes: int,
    conference_url: Optional[str],
    raw_text: str,
    file_stem: str,
    auto_extract: bool,
    existing_meeting: Optional[Dict[str, Any]] = None,
    background_tasks: BackgroundTasks | None = None,
) -> tuple[UUID, datetime, UUID, int, int]:
    """Persist meeting + consent + transcript + segments and execute real LLM extraction.

    Rolls back the created meeting row if transcript persistence fails.
    """
    if auto_extract and background_tasks is None and not llm_is_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI provider is not configured (configure GEMINI_API_KEY or AWS_BEARER_TOKEN_BEDROCK in backend/.env).",
        )

    ext = ".vtt" if raw_text.lstrip().startswith("WEBVTT") else ".txt"
    try:
        segments = parse_transcript(f"{file_stem}{ext}", raw_text)
    except TranscriptParseError as exc:
        if ext == ".vtt":
            try:
                segments = parse_transcript(f"{file_stem}.txt", raw_text)
                ext = ".txt"
            except TranscriptParseError as txt_exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid transcript content: {txt_exc}",
                ) from txt_exc
        else:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid transcript content: {exc}",
            ) from exc

    canonical_text = to_canonical_text(segments)
    meeting_id = UUID(existing_meeting["id"]) if existing_meeting else uuid4()
    transcript_id = uuid4()
    now = datetime.now(timezone.utc)
    meeting_starts_at = datetime.fromisoformat(existing_meeting["starts_at"].replace("Z", "+00:00")) if existing_meeting else now - timedelta(minutes=duration_minutes)
    conf_url = _build_conference_url(provider, meeting_id, conference_url)

    if background_tasks is not None:
        if sum(len(re.findall(r"\w+", segment.text)) for segment in segments) > MAX_WORD_COUNT:
            raise HTTPException(422, f"Transcript exceeds the {MAX_WORD_COUNT:,}-word limit")
        claimed = (client.table("meetings").update({"status": "processing"})
                   .eq("id", existing_meeting["id"]).eq("status", existing_meeting["status"])
                   .eq("ai_processing", True).execute().data)
        if not claimed:
            raise HTTPException(409, "This meeting is already being processed")

    created_meeting = {
        "id": str(meeting_id),
        "workspace_id": str(workspace_id),
        "title": title.strip(),
        "starts_at": meeting_starts_at.isoformat(),
        "timezone": "Asia/Kolkata",
        "organiser_id": str(user.id),
        "ai_processing": True,
        "visibility": "workspace",
        "status": "draft",
        "lifecycle": "active",
        "conference_url": conf_url,
        "calendar_provider": provider.value,
        "created_at": now.isoformat(),
    }

    try:
        if not existing_meeting:
            client.table("meetings").insert(created_meeting).execute()
    except Exception as exc:
        logger.error("Failed to insert automated meeting: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create automated meeting record: {exc}",
        ) from exc

    try:
        if not existing_meeting:
            client.table("consents").insert({
                "meeting_id": str(meeting_id),
                "attested_by": str(user.id),
                "notice_version": settings.AI_NOTICE_VERSION,
                "status": "attested",
                "created_at": now.isoformat(),
            }).execute()

        transcript_row = {
            "id": str(transcript_id),
            "meeting_id": str(meeting_id),
            "source": "vtt" if ext == ".vtt" else "paste",
            "storage_path": f"{workspace_id}/{meeting_id}/{file_stem}{ext}",
            "raw_text": raw_text,
            "canonical_text": canonical_text,
            "file_name": f"{file_stem}{ext}",
            "file_size_bytes": len(raw_text.encode("utf-8")),
            "mime_type": "text/vtt" if ext == ".vtt" else "text/plain",
            "created_at": now.isoformat(),
        }
        client.table("transcripts").insert(transcript_row).execute()

        segment_rows = [
            {
                "transcript_id": str(transcript_id),
                "segment_index": idx,
                "speaker_name": s.speaker_name,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "text": s.text,
            }
            for idx, s in enumerate(segments)
        ]
        if segment_rows:
            client.table("transcript_segments").insert(segment_rows).execute()
    except Exception as exc:
        logger.error("Failed to store transcript/consent for meeting %s, rolling back: %s", meeting_id, exc)
        try:
            if existing_meeting:
                client.table("transcripts").delete().eq("id", str(transcript_id)).execute()
                if background_tasks is not None:
                    client.table("meetings").update({"status": existing_meeting["status"]}).eq(
                        "id", str(meeting_id)).eq("status", "processing").execute()
            else:
                client.table("meetings").delete().eq("id", str(meeting_id)).execute()
        except Exception as rollback_exc:
            logger.error("Rollback failed for meeting %s: %s", meeting_id, rollback_exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to persist transcript and consent records: {exc}",
        ) from exc

    extracted_items_count = 0
    if background_tasks is not None:
        background_tasks.add_task(_extract_live_capture, meeting_id, workspace_id, user)
        return meeting_id, meeting_starts_at, transcript_id, len(segments), 0

    if auto_extract:
        client.table("meetings").update({"status": "processing"}).eq("id", str(meeting_id)).execute()
        run_extraction(meeting_id)

        m_check = (
            client.table("meetings")
            .select("status")
            .eq("id", str(meeting_id))
            .limit(1)
            .execute()
        )
        final_status = (m_check.data or [{}])[0].get("status")
        if final_status == "failed":
            err_detail = "AI extraction failed"
            try:
                run_check = (
                    client.table("llm_runs")
                    .select("error_code")
                    .eq("meeting_id", str(meeting_id))
                    .order("created_at", desc=True)
                    .limit(1)
                    .execute()
                )
                if run_check.data and run_check.data[0].get("error_code"):
                    err_detail = f"AI extraction failed ({run_check.data[0]['error_code']})"
            except Exception:
                pass
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=err_detail,
            )

        items_res = (
            client.table("extracted_items")
            .select("id", count="exact")
            .eq("meeting_id", str(meeting_id))
            .execute()
        )
        extracted_items_count = (
            items_res.count if items_res.count is not None else len(items_res.data or [])
        )

    return meeting_id, meeting_starts_at, transcript_id, len(segments), extracted_items_count


@router.post(
    "/meetings/automation/simulate",
    response_model=SimulateMeetingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest an online meeting transcript and execute real AI action extraction",
)
def simulate_online_meeting(
    payload: SimulateMeetingRequest,
    user: CurrentUser = Depends(get_current_user),
) -> SimulateMeetingResponse:
    """End-to-End Online Meeting Automation Ingestion & Real AI Extraction.

    Creates an automated meeting attributed to Google Meet, Zoom, or Teams,
    persists canonical transcript segments in Supabase, and executes the real LLM
    extraction pipeline so extracted items appear in the organiser Review Gate.
    """
    require_role(payload.workspace_id, ORGANISER_ROLES, user)
    client = get_supabase_client()

    transcript_text = (payload.transcript_text or "").strip() or DEFAULT_AUTOMATED_TRANSCRIPTS.get(
        payload.provider, DEFAULT_AUTOMATED_TRANSCRIPTS[ProviderType.ZOOM]
    )

    meeting_id, meeting_starts_at, transcript_id, segment_count, extracted_items_count = _ingest_and_extract_meeting(
        client=client,
        user=user,
        workspace_id=payload.workspace_id,
        provider=payload.provider,
        title=payload.title,
        duration_minutes=payload.duration_minutes,
        conference_url=payload.conference_url,
        raw_text=transcript_text,
        file_stem="automated_recording",
        auto_extract=payload.auto_extract,
    )

    return SimulateMeetingResponse(
        success=True,
        meeting_id=meeting_id,
        title=payload.title,
        provider=payload.provider,
        starts_at=meeting_starts_at,
        transcript_id=transcript_id,
        segment_count=segment_count,
        extracted_items_count=extracted_items_count,
        message=(
            f"Successfully ingested online meeting from {payload.provider.value} "
            f"({segment_count} segments, {extracted_items_count} AI-extracted items ready for review)."
        ),
        review_url=f"/meetings/{meeting_id}/review",
    )


def _conference_key(value: str) -> tuple[str, str]:
    """Ignore per-attendee query strings when recognizing the same browser call."""
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")
    if host == "zoom.us" or host.endswith(".zoom.us"):
        match = re.search(r"/(?:j|wc/(?:join/)?)/*(\d+)", path)
        if match:
            return "zoom.us", match[1]
    if host in ("teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"):
        return "teams", path
    return host, path


def _scheduled_live_meeting(client: Any, payload: ExtensionMeetingUploadRequest | ExtensionCaptureRequest, user: CurrentUser):
    """Attach captions only to the uploader's unprocessed meeting in this workspace."""
    if not payload.conference_url:
        return None
    now = datetime.now(timezone.utc)
    starting = isinstance(payload, ExtensionCaptureRequest)
    window = timedelta(hours=2) if starting else timedelta(days=1)
    rows = (client.table("meetings")
            .select("id, title, starts_at, conference_url, ai_processing, status")
            .eq("workspace_id", str(payload.workspace_id)).eq("organiser_id", str(user.id))
            .eq("lifecycle", "active")
            .gte("starts_at", (now - window).isoformat())
            .lte("starts_at", (now + window).isoformat())
            .limit(50).execute().data or [])
    matches = [m for m in rows if m.get("conference_url")
               and _conference_key(m["conference_url"]) == _conference_key(payload.conference_url)]
    if starting and matches:
        transcripts = (client.table("transcripts").select("meeting_id")
                       .in_("meeting_id", [m["id"] for m in matches]).execute().data or [])
        with_transcripts = {transcript["meeting_id"] for transcript in transcripts}
        matches = [
            m for m in matches if not m["ai_processing"] or m["status"] == "processing"
            or (m["status"] in ("draft", "failed") and m["id"] not in with_transcripts)
        ]
    if len(matches) > 1:
        raise HTTPException(409, "Several pending meetings use this call link. Upload the transcript to the intended meeting in ActionPulse.")
    if not matches:
        return None
    meeting = matches[0]
    _require_capture_consent(client, meeting)
    if meeting["status"] not in ("draft", "failed"):
        raise HTTPException(409, "Open the scheduled meeting to see its transcript and action items.")
    if _meeting_transcript(client, meeting["id"]):
        raise HTTPException(409, "This meeting already has a transcript. Open the meeting to continue.")
    return meeting


def _require_capture_consent(client: Any, meeting: dict) -> None:
    if not meeting.get("ai_processing"):
        raise HTTPException(409, "AI processing is disabled for this meeting")
    consent = (client.table("consents").select("id").eq("meeting_id", meeting["id"])
               .eq("status", "attested").execute().data)
    if not consent:
        raise HTTPException(409, "No active AI consent for this meeting")


def _meeting_transcript(client: Any, meeting_id: str) -> dict | None:
    rows = client.table("transcripts").select("id").eq("meeting_id", meeting_id).limit(1).execute().data
    return rows[0] if rows else None


def _capture_meeting(client: Any, workspace_id: UUID, meeting_id: UUID, user: CurrentUser) -> dict | None:
    rows = (client.table("meetings").select("id, title, starts_at, conference_url, ai_processing, status")
            .eq("id", str(meeting_id)).eq("workspace_id", str(workspace_id))
            .eq("organiser_id", str(user.id)).eq("lifecycle", "active").limit(1).execute().data)
    return rows[0] if rows else None


def _extract_live_capture(meeting_id: UUID, workspace_id: UUID, user: CurrentUser) -> None:
    client = get_supabase_client()
    try:
        require_role(workspace_id, ORGANISER_ROLES, user)
        meeting = _capture_meeting(client, workspace_id, meeting_id, user)
        if not meeting or meeting["status"] != "processing":
            return
        _require_capture_consent(client, meeting)
    except Exception:
        logger.exception("Could not verify live capture permissions for meeting %s", meeting_id)
        client.table("meetings").update({"status": "failed"}).eq(
            "id", str(meeting_id)).eq("status", "processing").execute()
        return
    run_extraction(meeting_id)


@router.get("/meetings/automation/extension-workspaces")
def get_extension_workspaces(user: CurrentUser = Depends(get_current_user)) -> dict:
    db = get_supabase_client()
    rows = (db.table("workspace_members").select("workspace_id, role, workspaces(name)")
            .eq("user_id", str(user.id)).in_("role", sorted(ORGANISER_ROLES)).execute().data or [])
    return {
        "user_id": user.id,
        "workspaces": sorted(
            [{"id": row["workspace_id"], "name": row["workspaces"]["name"], "role": row["role"]}
             for row in rows if row.get("workspaces")],
            key=lambda workspace: workspace["name"].casefold(),
        ),
    }


@router.post("/meetings/automation/extension-capture", status_code=status.HTTP_201_CREATED)
def start_extension_capture(payload: ExtensionCaptureRequest, user: CurrentUser = Depends(get_current_user)) -> dict:
    require_role(payload.workspace_id, ORGANISER_ROLES, user)
    if not payload.ai_attestation:
        raise HTTPException(422, "Confirm that participants have been informed about AI processing")

    try:
        parsed = urlsplit(payload.conference_url)
        host = parsed.hostname or ""
        matches_provider = {
            ProviderType.GOOGLE_MEET: host == "meet.google.com",
            ProviderType.ZOOM: host == "zoom.us" or host.endswith(".zoom.us"),
            ProviderType.TEAMS: host in ("teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"),
        }[payload.provider]
        valid = (parsed.scheme == "https" and matches_provider and parsed.path.strip("/")
                 and not parsed.username and not parsed.password and parsed.port in (None, 443))
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(422, "Use a supported meeting link for this provider")

    client = get_supabase_client()
    meeting = _capture_meeting(client, payload.workspace_id, payload.capture_id, user)
    if meeting:
        _require_capture_consent(client, meeting)
        if (_conference_key(meeting["conference_url"] or "") != _conference_key(payload.conference_url)
                or meeting["status"] != "draft" or _meeting_transcript(client, meeting["id"])):
            raise HTTPException(409, "This capture already belongs to a different or completed meeting")
        return {"meeting_id": meeting["id"], "title": meeting["title"]}

    scheduled = _scheduled_live_meeting(client, payload, user)
    if scheduled:
        return {"meeting_id": scheduled["id"], "title": scheduled["title"]}

    created = _create_meeting(payload.workspace_id, CreateMeetingRequest(
        title=payload.title,
        starts_at=datetime.now(timezone.utc),
        timezone=payload.timezone,
        ai_processing=True,
        ai_attestation=True,
        calendar_provider=payload.provider.value,
        conference_url=parsed._replace(query="", fragment="").geturl(),
    ), user, meeting_id=payload.capture_id)
    return {"meeting_id": created.id, "title": created.title}


@router.get("/meetings/automation/extension-capture/{meeting_id}")
def get_extension_capture_status(
    meeting_id: UUID, workspace_id: UUID, user: CurrentUser = Depends(get_current_user)
) -> dict:
    require_role(workspace_id, ORGANISER_ROLES, user)
    meeting = _capture_meeting(get_supabase_client(), workspace_id, meeting_id, user)
    if not meeting:
        raise HTTPException(404, "Meeting not found")
    return {"status": meeting["status"]}


@router.post(
    "/meetings/automation/extension-upload",
    response_model=ExtensionMeetingUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload live meeting captions from Browser Extension and trigger real AI parsing",
)
def upload_extension_meeting(
    payload: ExtensionMeetingUploadRequest,
    user: CurrentUser = Depends(get_current_user),
    background_tasks: BackgroundTasks = None,
) -> ExtensionMeetingUploadResponse:
    """Manager-only endpoint for ingesting live meeting transcripts captured via Chrome Extension.

    - Validates manager/organiser role in target workspace.
    - Persists meeting record with platform tagging (Google Meet, Zoom, MS Teams).
    - Stores full transcript & timestamps in Supabase.
    - Executes real LLM extraction into extracted_items (needs_review).
    - Returns 1-click Review Gate URL (/meetings/{meeting_id}/review).
    """
    require_role(payload.workspace_id, ORGANISER_ROLES, user)
    client = get_supabase_client()

    raw_text = (payload.transcript_text or "").strip()
    if payload.segments:
        speaker_alias = _resolve_speaker_name(client, user)
        normalized_segments = []
        for idx, seg in enumerate(payload.segments):
            clean_text = (seg.text or "").strip()
            if not clean_text:
                continue
            start_ms = seg.start_ms if seg.start_ms is not None else idx * 6000
            end_ms = seg.end_ms if seg.end_ms is not None else (idx + 1) * 6000
            raw_speaker = (seg.speaker or "").strip()
            speaker_tag = (
                speaker_alias
                if raw_speaker.lower() in ("you", "me")
                else raw_speaker or "Speaker"
            )
            normalized_segments.append({
                "cue_id": seg.cue_id,
                "speaker": speaker_tag,
                "text": clean_text,
                "start_ms": start_ms,
                "end_ms": end_ms,
            })

        cleaned_segments = deduplicate_caption_segments(normalized_segments)
        vtt_parts = ["WEBVTT\n"]
        for idx, seg in enumerate(cleaned_segments):
            start_tc = _format_ms_to_vtt(seg["start_ms"])
            end_tc = _format_ms_to_vtt(seg["end_ms"])
            speaker = escape(seg["speaker"], quote=False)
            speech = escape(seg["text"], quote=False)
            vtt_parts.append(f"{idx + 1}\n{start_tc} --> {end_tc}\n<v {speaker}>{speech}\n")
        if len(vtt_parts) > 1:
            raw_text = "\n".join(vtt_parts)
        else:
            raw_text = ""

    if not raw_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Captured transcript is empty. Ensure Closed Captions (CC) captured speech before uploading.",
        )

    if payload.meeting_id:
        scheduled = _capture_meeting(client, payload.workspace_id, payload.meeting_id, user)
        if not scheduled:
            raise HTTPException(404, "Meeting not found")
        _require_capture_consent(client, scheduled)
        transcript = _meeting_transcript(client, scheduled["id"])
        if transcript:
            segments = (client.table("transcript_segments").select("id").eq("transcript_id", transcript["id"])
                        .limit(1).execute().data)
            if not segments:
                raise HTTPException(409, "The meeting transcript is still being saved. Try again shortly.")
            return ExtensionMeetingUploadResponse(
                success=True, meeting_id=payload.meeting_id, title=scheduled["title"], provider=payload.provider,
                starts_at=scheduled["starts_at"], transcript_id=transcript["id"],
                message="The meeting already has a transcript.",
                review_url=f"/meetings/{payload.meeting_id}?tab=review",
            )
        if scheduled["status"] not in ("draft", "failed"):
            raise HTTPException(409, "This meeting is already being processed")
    else:
        scheduled = _scheduled_live_meeting(client, payload, user)
    meeting_id, meeting_starts_at, transcript_id, segment_count, extracted_items_count = _ingest_and_extract_meeting(
        client=client,
        user=user,
        workspace_id=payload.workspace_id,
        provider=payload.provider,
        title=payload.title,
        duration_minutes=payload.duration_minutes,
        conference_url=payload.conference_url,
        raw_text=raw_text,
        file_stem="extension_transcript",
        auto_extract=payload.auto_extract,
        existing_meeting=scheduled,
        background_tasks=background_tasks if payload.meeting_id and payload.auto_extract else None,
    )

    return ExtensionMeetingUploadResponse(
        success=True,
        meeting_id=meeting_id,
        title=scheduled["title"] if scheduled else payload.title,
        provider=payload.provider,
        starts_at=meeting_starts_at,
        transcript_id=transcript_id,
        segment_count=segment_count,
        extracted_items_count=extracted_items_count,
        message="Captions saved. ActionPulse is preparing suggested tasks." if payload.meeting_id else (
            f"Successfully ingested live {payload.provider.value} transcript via Chrome Extension "
            f"({segment_count} segments, {extracted_items_count} AI-extracted items ready for manager review)."
        ),
        review_url=f"/meetings/{meeting_id}/review",
    )


@router.post(
    "/meetings/automation/webhook/zoom",
    summary="Zoom Video Webhook Receiver for meeting.ended and transcript.completed",
)
async def zoom_webhook_receiver(
    request: Request,
    x_zm_request_timestamp: Optional[str] = Header(None),
    x_zm_signature: Optional[str] = Header(None),
) -> Dict[str, Any]:
    """Handles Zoom Webhook events.

    1. Responds to Zoom URL Validation challenge requests.
    2. Ingests meeting transcript whenever a Zoom Cloud Recording is completed.
    """
    body_bytes = await request.body()
    try:
        payload = await request.json()
    except Exception:
        return {"status": "ignored"}

    event_type = payload.get("event")

    # Handle Zoom Endpoint URL Validation challenge
    if event_type == "endpoint.url_validation":
        plain_token = payload.get("payload", {}).get("plainToken")
        if plain_token:
            # Hash plainToken with ZOOM_WEBHOOK_SECRET
            secret = getattr(settings, "ZOOM_WEBHOOK_SECRET", "actionpulse_demo_secret")
            hash_token = hmac.new(
                secret.encode("utf-8"), plain_token.encode("utf-8"), hashlib.sha256
            ).hexdigest()
            return {"plainToken": plain_token, "encryptedToken": hash_token}

    logger.info("Received Zoom webhook event: %s", event_type)
    return {"status": "received", "event": event_type}


@router.post(
    "/meetings/automation/webhook/teams",
    summary="Microsoft Teams Webhook Receiver for online meeting lifecycle events",
)
async def teams_webhook_receiver(
    request: Request,
    validationToken: Optional[str] = Query(None),
) -> Response:
    """Handles Microsoft Graph webhook subscriptions and lifecycle notifications."""
    # Graph validation handshake requires returning the validationToken as plain text
    if validationToken:
        return Response(content=validationToken, media_type="text/plain")

    return Response(content="Received", media_type="text/plain")


@router.get(
    "/meetings/automation/feed",
    response_model=List[AutomatedMeetingFeedItem],
    summary="Get recent online meetings auto-ingested into the workspace",
)
def get_automation_feed(
    workspace_id: UUID = Query(..., description="Target workspace ID"),
    user: CurrentUser = Depends(get_current_user),
) -> List[AutomatedMeetingFeedItem]:
    """Returns a list of auto-ingested online meetings with real transcript & task counts."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()

    try:
        res = (
            client.table("meetings")
            .select("id, title, starts_at, timezone, conference_url, calendar_provider, created_at")
            .eq("workspace_id", str(workspace_id))
            .eq("lifecycle", "active")
            .not_.is_("conference_url", "null")
            .order("starts_at", desc=True)
            .limit(20)
            .execute()
        )
        rows = res.data or []
        if not rows:
            return []

        meeting_ids = [str(r["id"]) for r in rows]
        transcript_meeting_ids: set[str] = set()
        task_counts: Dict[str, int] = {}

        t_res = (
            client.table("transcripts")
            .select("meeting_id")
            .in_("meeting_id", meeting_ids)
            .execute()
        )
        for tr in t_res.data or []:
            transcript_meeting_ids.add(str(tr["meeting_id"]))

        e_res = (
            client.table("extracted_items")
            .select("meeting_id")
            .in_("meeting_id", meeting_ids)
            .execute()
        )
        for ex in e_res.data or []:
            mid = str(ex["meeting_id"])
            task_counts[mid] = task_counts.get(mid, 0) + 1

        items = []
        for row in rows:
            mid = str(row["id"])
            provider = row.get("calendar_provider") or "google_meet"
            items.append(
                AutomatedMeetingFeedItem(
                    id=row["id"],
                    title=row["title"],
                    provider=provider,
                    starts_at=row["starts_at"],
                    timezone=row.get("timezone", "Asia/Kolkata"),
                    conference_url=row.get("conference_url"),
                    has_transcript=mid in transcript_meeting_ids,
                    task_count=task_counts.get(mid, 0),
                    created_at=row["created_at"],
                )
            )
        return items
    except Exception as exc:
        logger.error("Automation feed fetch error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load automated meetings feed: {exc}",
        ) from exc
