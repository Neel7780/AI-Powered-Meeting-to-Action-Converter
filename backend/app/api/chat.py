"""Meeting Chatbot & Workspace Chat API Router."""

from datetime import datetime, timezone
import html
import ipaddress
import json
import logging
import re
import socket
from typing import Any, Iterator, Optional
from urllib.parse import urljoin, urlparse
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.deps import DEV_USER_ID, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.schemas.chat import (
    AddChannelMemberRequest,
    ChannelDiscoveryItem,
    ChannelMemberItem,
    ChannelMemberProfile,
    ChannelResponse,
    ChatMentionNotificationResponse,
    ChatMessageRecord,
    ChatMessageSearchResult,
    ChatRequest,
    ChatResponse,
    ChatSessionDetail,
    ChatSessionSummary,
    CreateGroupConversationRequest,
    CreateMessageMentionsResponse,
    CreateSessionRequest,
    GitHubChatAccess,
    GroupConversationResponse,
    MarkNotificationsReadRequest,
    PinMessageResponse,
    PinnedMessageItem,
    UpdateChannelRequest,
)
from app.services.github_chat import answer_github_question, chat_access, confirm_draft
from app.services.llm.chat_assistant import answer_workspace_chat, stream_workspace_chat
from app.services.llm.workspace_chat import answer_work_question

logger = logging.getLogger(__name__)

router = APIRouter()


def private_response(response: Response):
    response.headers["Cache-Control"] = "no-store"

MAX_REDIRECT_HOPS = 3
ENABLE_RICH_LINK_PREVIEWS: bool = False
MAX_PREVIEW_BYTES: int = 65536  # Bounded response size (64 KB)
CHAT_ATTACHMENTS_BUCKET = "chat-attachments"

class MeetingSummaryItem(BaseModel):
    id: UUID
    title: str
    starts_at: str
    status: str


class LinkPreviewResponse(BaseModel):
    url: str
    title: Optional[str] = None
    description: Optional[str] = None
    image: Optional[str] = None
    site_name: Optional[str] = None


class DeleteMessageResponse(BaseModel):
    message_id: UUID
    deleted: bool
    deleted_attachments_count: int = 0
    failed_attachments_count: int = 0
    storage_cleanup_ok: bool = True
    pending_storage_cleanup: bool = False
    detail: Optional[str] = None


def _clean_meta_text(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    decoded = html.unescape(raw).strip()
    return decoded or None


def _is_public_ip(ip_str: str) -> bool:
    ip_obj = ipaddress.ip_address(ip_str)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_reserved
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _sanitize_http_url(candidate: Optional[str], base_url: str) -> Optional[str]:
    if not candidate:
        return None
    trimmed = candidate.strip()
    if not trimmed:
        return None
    resolved = urljoin(base_url, trimmed)
    parsed = urlparse(resolved)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return resolved


def is_safe_url(target_url: str) -> bool:
    """SSRF guard: disallows loopback, private IPs (IPv4 & IPv6), link-local, multicast, and reserved networks."""
    try:
        parsed = urlparse(target_url)
        if parsed.scheme not in ("http", "https"):
            return False

        hostname = parsed.hostname
        if not hostname:
            return False

        if hostname.lower() in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
            return False

        # Resolve all IPv4 and IPv6 addresses and ensure every single one is public
        try:
            addr_infos = socket.getaddrinfo(hostname, None)
            if not addr_infos:
                return False
            for info in addr_infos:
                ip_str = info[4][0]
                if not _is_public_ip(ip_str):
                    return False
        except Exception:
            return False

        return True
    except Exception:
        return False


_STREAM_END = object()


def _next_stream_event(iterator: Iterator[dict[str, Any]]):
    return next(iterator, _STREAM_END)


async def _validate_chat_request(payload: ChatRequest, user: CurrentUser) -> tuple[str, dict | None]:
    """Enforce RBAC, meeting scoping visibility, non-empty query, and session ownership."""
    await run_in_threadpool(require_role, payload.workspace_id, WORKSPACE_ROLES, user)

    if payload.meeting_id:
        def _check_meeting_access():
            db = get_supabase_client()
            resp = (
                db.table("meetings")
                .select("id, workspace_id, visibility, organiser_id, lifecycle")
                .eq("id", str(payload.meeting_id))
                .execute()
            )
            data = resp.data or []
            if (
                not data
                or str(data[0]["workspace_id"]) != str(payload.workspace_id)
                or data[0].get("lifecycle", "active") != "active"
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Meeting not found or does not belong to specified workspace",
                )
            meeting_row = data[0]
            if meeting_row.get("visibility") == "private":
                uid = str(user.id)
                if str(meeting_row.get("organiser_id")) != uid:
                    part = (
                        db.table("meeting_participants")
                        .select("id")
                        .eq("meeting_id", str(payload.meeting_id))
                        .eq("user_id", uid)
                        .limit(1)
                        .execute()
                    )
                    if not (part.data and len(part.data) > 0):
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Meeting not found or does not belong to specified workspace",
                        )

        try:
            await run_in_threadpool(_check_meeting_access)
        except HTTPException:
            raise
        except Exception as exc:
            logger.debug("Meeting existence check fallback in dev: %s", exc)

    query_clean = payload.query.strip()
    if not query_clean:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Query cannot be empty or whitespace only",
        )

    session_row = None
    if payload.session_id:
        def _load_session():
            db = get_supabase_client()
            s_resp = (
                db.table("chat_sessions")
                .select("id, workspace_id, user_id, title")
                .eq("id", str(payload.session_id))
                .execute()
            )
            if not s_resp.data:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Chat session not found",
                )
            row = s_resp.data[0]
            if (
                str(row.get("user_id")) != str(user.id)
                or str(row.get("workspace_id")) != str(payload.workspace_id)
            ):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied to this chat session",
                )
            return row

        session_row = await run_in_threadpool(_load_session)

    return query_clean, session_row


def _persist_chat_turn(
    session_id: UUID | None,
    session_row: dict | None,
    query_clean: str,
    response: ChatResponse,
) -> None:
    """Persist user + assistant turn to Supabase chat_messages and update session metadata."""
    if not session_id:
        return
    response.session_id = session_id
    try:
        db = get_supabase_client()
        db.table("chat_messages").insert({
            "session_id": str(session_id),
            "role": "user",
            "content": query_clean,
        }).execute()

        citations_payload = [c.model_dump() for c in response.citations]
        db.table("chat_messages").insert({
            "session_id": str(session_id),
            "role": "assistant",
            "content": response.answer,
            "citations": citations_payload,
            "suggested_followups": response.suggested_followups,
        }).execute()

        if session_row and session_row.get("title") in ("New Conversation", "New Chat", ""):
            title_candidate = query_clean[:32] + ("..." if len(query_clean) > 32 else "")
            db.table("chat_sessions").update({
                "title": title_candidate,
                "updated_at": "now()",
            }).eq("id", str(session_id)).execute()
        else:
            db.table("chat_sessions").update({
                "updated_at": "now()",
            }).eq("id", str(session_id)).execute()
    except Exception as exc:
        logger.warning("Optional chat persistence skipped: %s", exc)


@router.post(
    "/message",
    response_model=ChatResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(private_response)],
    summary="Send a workspace, meeting, or GitHub chat message",
)
async def chat_message(
    payload: ChatRequest,
    user: CurrentUser = Depends(get_current_user),
) -> ChatResponse:
    """Submit a question to the workspace, meeting, or GitHub copilot.

    Enforces workspace RBAC: users can only query workspaces they belong to.
    Meeting queries are grounded in meeting transcripts, summaries, decisions, and confirmed tasks.
    """
    query_clean, session_row = await _validate_chat_request(payload, user)

    try:
        if payload.mode == "workspace":
            response = await run_in_threadpool(
                answer_work_question, payload.workspace_id, user.id, query_clean, payload.history,
            )
        elif payload.mode == "github":
            response = await answer_github_question(
                payload.workspace_id, user.id, payload.repository_id, query_clean,
            )
        else:
            response = await run_in_threadpool(
                answer_workspace_chat,
                workspace_id=payload.workspace_id,
                user_id=user.id,
                query=query_clean,
                history=payload.history,
                meeting_id=payload.meeting_id,
            )

        # If session_id provided in meetings mode, persist conversation turn in database
        if payload.session_id and payload.mode == "meetings":
            await run_in_threadpool(_persist_chat_turn, payload.session_id, session_row, query_clean, response)

        return response
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error answering chat query: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Chat processing failed. Please try again.",
        ) from exc


@router.post(
    "/message/stream",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(private_response)],
    summary="Stream grounded meeting copilot response progressively via Server-Sent Events",
)
async def chat_message_stream(
    payload: ChatRequest,
    user: CurrentUser = Depends(get_current_user),
) -> StreamingResponse:
    """Stream meeting copilot tokens via SSE so users see answers immediately."""
    query_clean, session_row = await _validate_chat_request(payload, user)
    if payload.mode != "meetings":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Streaming is only supported in meetings mode.",
        )

    event_iter = stream_workspace_chat(
        workspace_id=payload.workspace_id,
        user_id=user.id,
        query=query_clean,
        history=payload.history,
        meeting_id=payload.meeting_id,
    )
    first_event = await run_in_threadpool(_next_stream_event, event_iter)

    async def _event_generator():
        try:
            current = first_event
            while current is not _STREAM_END:
                if current.get("type") == "done":
                    final_resp: ChatResponse = current["response"]
                    await run_in_threadpool(
                        _persist_chat_turn,
                        payload.session_id,
                        session_row,
                        query_clean,
                        final_resp,
                    )
                    done_payload = {"type": "done", **final_resp.model_dump(mode="json")}
                    yield f"data: {json.dumps(done_payload)}\n\n"
                else:
                    yield f"data: {json.dumps(current)}\n\n"
                current = await run_in_threadpool(_next_stream_event, event_iter)
        except Exception as exc:
            logger.error("Error streaming chat query: %s", type(exc).__name__)
            yield f"data: {json.dumps({'type': 'error', 'detail': 'Chat processing failed. Please try again.'})}\n\n"

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/workspaces/{workspace_id}/github/access",
    response_model=GitHubChatAccess,
    dependencies=[Depends(private_response)],
)
def github_chat_access(workspace_id: UUID, user: CurrentUser = Depends(get_current_user)) -> GitHubChatAccess:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    return chat_access(workspace_id, user.id)


@router.post(
    "/workspaces/{workspace_id}/github/drafts/{draft_id}/confirm",
    response_model=ChatResponse,
    dependencies=[Depends(private_response)],
)
async def confirm_github_draft(
    workspace_id: UUID, draft_id: UUID, user: CurrentUser = Depends(get_current_user)
) -> ChatResponse:
    await run_in_threadpool(require_role, workspace_id, WORKSPACE_ROLES, user)
    return await confirm_draft(workspace_id, user.id, draft_id)


@router.get(
    "/workspaces/{workspace_id}/meetings",
    response_model=list[MeetingSummaryItem],
    status_code=status.HTTP_200_OK,
    summary="List available meetings for chatbot scoping",
)
def list_chat_meetings(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> list[MeetingSummaryItem]:
    """Retrieve meetings in this workspace for the meeting selector dropdown."""
    require_role(workspace_id, WORKSPACE_ROLES, user)

    try:
        db = get_supabase_client()
        resp = (
            db.table("meetings")
            .select("id, title, starts_at, status, lifecycle")
            .eq("workspace_id", str(workspace_id))
            .neq("lifecycle", "deleted")
            .order("starts_at", desc=True)
            .limit(50)
            .execute()
        )
        raw = [m for m in (resp.data or []) if m.get("lifecycle", "active") == "active"]
        return [
            MeetingSummaryItem(
                id=UUID(m["id"]),
                title=m.get("title") or "Untitled Meeting",
                starts_at=str(m.get("starts_at") or ""),
                status=m.get("status") or "draft"
            )
            for m in raw
        ]
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error in list_chat_meetings: %s", exc)
        if settings.ENVIRONMENT == "development" and user.id == DEV_USER_ID:
            return [
                MeetingSummaryItem(
                    id=UUID("11111111-1111-1111-1111-111111111111"),
                    title="Sprint 1 Architecture & Action Item Sync",
                    starts_at="2026-10-24T10:00:00Z",
                    status="ready",
                ),
                MeetingSummaryItem(
                    id=UUID("22222222-2222-2222-2222-222222222222"),
                    title="Product Roadmap & AI Extraction Review",
                    starts_at="2026-10-22T14:30:00Z",
                    status="ready",
                ),
            ]
        return []


@router.get("/link-preview", response_model=LinkPreviewResponse)
def get_link_preview(
    url: str = Query(..., description="Target URL for link metadata preview"),
    user: CurrentUser = Depends(get_current_user),
):
    """Safely retrieves OpenGraph metadata (title, description, image) for rich link rendering in chat.

    Guarded against SSRF (including redirect-based and IPv6 SSRF) and internal network probing.
    """
    clean_url = url.strip()
    if not is_safe_url(clean_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="URL is invalid or resolves to a private/internal network",
        )

    # Security policy: Rich previews are kept disabled until connection-level
    # destination policy and bounded streaming response enforcement are active.
    # Plain links remain available and fully functional in chat.
    if not ENABLE_RICH_LINK_PREVIEWS:
        return LinkPreviewResponse(url=clean_url)

    headers = {
        "User-Agent": "ActionPulseBot/1.0 (+https://actionpulse.app)",
        "Accept": "text/html,application/xhtml+xml",
    }

    current_url = clean_url
    resp = None
    try:
        with httpx.Client(timeout=3.5, follow_redirects=False) as client:
            for _ in range(MAX_REDIRECT_HOPS + 1):
                resp = client.get(current_url, headers=headers)
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        return LinkPreviewResponse(url=clean_url)
                    next_url = urljoin(current_url, location.strip())
                    if not is_safe_url(next_url):
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Redirect URL is invalid or resolves to a private/internal network",
                        )
                    current_url = next_url
                    continue
                break
            else:
                return LinkPreviewResponse(url=clean_url)

            if resp is None or resp.status_code != 200:
                return LinkPreviewResponse(url=clean_url)

            content_type = resp.headers.get("content-type", "").lower()
            if "text/html" not in content_type and "xhtml" not in content_type:
                return LinkPreviewResponse(url=clean_url)

            # Bounded read: enforce MAX_PREVIEW_BYTES limit
            if hasattr(resp, "text") and isinstance(resp.text, str):
                page_html = resp.text[:MAX_PREVIEW_BYTES]
            elif hasattr(resp, "iter_bytes"):
                chunks = []
                total_bytes = 0
                for chunk in resp.iter_bytes(chunk_size=8192):
                    chunks.append(chunk)
                    total_bytes += len(chunk)
                    if total_bytes >= MAX_PREVIEW_BYTES:
                        break
                page_html = b"".join(chunks)[:MAX_PREVIEW_BYTES].decode("utf-8", errors="replace")
            else:
                page_html = ""

            # Extract OpenGraph / Meta tags with regex and safely decode HTML entities
            title_match = (
                re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\'](.*?)["\']', page_html, re.I)
                or re.search(r'<meta\s+name=["\']twitter:title["\']\s+content=["\'](.*?)["\']', page_html, re.I)
                or re.search(r"<title>(.*?)</title>", page_html, re.I)
            )
            title = _clean_meta_text(title_match.group(1)) if title_match else None

            desc_match = (
                re.search(r'<meta\s+property=["\']og:description["\']\s+content=["\'](.*?)["\']', page_html, re.I)
                or re.search(r'<meta\s+name=["\']twitter:description["\']\s+content=["\'](.*?)["\']', page_html, re.I)
                or re.search(r'<meta\s+name=["\']description["\']\s+content=["\'](.*?)["\']', page_html, re.I)
            )
            description = _clean_meta_text(desc_match.group(1)) if desc_match else None

            img_match = (
                re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\'](.*?)["\']', page_html, re.I)
                or re.search(r'<meta\s+name=["\']twitter:image["\']\s+content=["\'](.*?)["\']', page_html, re.I)
            )
            raw_image = _clean_meta_text(img_match.group(1)) if img_match else None
            image = _sanitize_http_url(raw_image, current_url)

            site_match = re.search(
                r'<meta\s+property=["\']og:site_name["\']\s+content=["\'](.*?)["\']',
                page_html,
                re.I,
            )
            site_name = _clean_meta_text(site_match.group(1)) if site_match else urlparse(current_url).hostname

            return LinkPreviewResponse(
                url=clean_url,
                title=title,
                description=description,
                image=image,
                site_name=site_name,
            )
    except HTTPException:
        raise
    except Exception:
        return LinkPreviewResponse(url=clean_url)


@router.delete(
    "/messages/{message_id}",
    response_model=DeleteMessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Soft-delete a workspace chat message and clean up its Storage attachments",
)
def delete_chat_message(
    message_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> DeleteMessageResponse:
    """Soft-delete a chat message and delete its underlying Storage objects using service_role.

    Enforces the exact same membership-based privacy and moderation rules as public.soft_delete_message:
    1. Caller must belong to the message's workspace.
    2. For private channels and DMs, caller MUST be an explicit conversation member
       (non-member workspace admins/owners receive 404 anti-enumeration).
    3. Caller must be the message sender OR a workspace owner/admin (otherwise 403).
    4. Message is soft-deleted first (immediately activating RLS blocks on attachments),
       then associated Storage objects strictly scoped to this message are removed.
       If Storage cleanup fails, the message remains soft-deleted, the error is logged,
       and calling DELETE again retries Storage cleanup cleanly.
    """
    db = get_supabase_client()
    msg_id_str = str(message_id)
    caller_id_str = str(user.id)

    # 1. Load target message
    msg_resp = (
        db.table("messages")
        .select("id, conversation_id, workspace_id, sender_id, deleted_at")
        .eq("id", msg_id_str)
        .execute()
    )
    msg_rows = msg_resp.data or []
    if not msg_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found or access denied",
        )

    msg = msg_rows[0]
    conv_id = str(msg["conversation_id"])
    ws_id = str(msg["workspace_id"])
    sender_id = str(msg["sender_id"])
    already_deleted = msg.get("deleted_at") is not None

    # 2. Load parent conversation
    conv_resp = (
        db.table("conversations")
        .select("id, workspace_id, type, is_private")
        .eq("id", conv_id)
        .execute()
    )
    conv_rows = conv_resp.data or []
    if not conv_rows or str(conv_rows[0]["workspace_id"]) != ws_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found or access denied",
        )
    conv = conv_rows[0]

    # 3. Verify workspace membership
    wm_resp = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", ws_id)
        .eq("user_id", caller_id_str)
        .execute()
    )
    wm_rows = wm_resp.data or []
    if not wm_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found or access denied",
        )
    caller_role = wm_rows[0].get("role")

    # 4. Membership-based privacy gate FIRST (non-member admins/owners cannot access private channels/DMs)
    if conv.get("is_private") or conv.get("type") == "dm":
        cm_resp = (
            db.table("conversation_members")
            .select("user_id")
            .eq("conversation_id", conv_id)
            .eq("user_id", caller_id_str)
            .execute()
        )
        if not (cm_resp.data or []):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Message not found or access denied",
            )

    # 5. Moderation authority gate SECOND
    is_sender = sender_id == caller_id_str
    is_workspace_admin = caller_role in ("owner", "admin")
    if not (is_sender or is_workspace_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unauthorized to delete this message",
        )

    # 6. Soft-delete message first (idempotent so partial Storage cleanup can be retried)
    if not already_deleted:
        now_iso = datetime.now(timezone.utc).isoformat()
        (
            db.table("messages")
            .update({
                "deleted_at": now_iso,
                "content": "This message was deleted.",
                "updated_at": now_iso,
            })
            .eq("id", msg_id_str)
            .execute()
        )

    # 7. Collect attachment storage paths strictly scoped to this message & conversation
    att_resp = (
        db.table("message_attachments")
        .select("id, storage_path")
        .eq("message_id", msg_id_str)
        .eq("conversation_id", conv_id)
        .eq("workspace_id", ws_id)
        .execute()
    )
    att_rows = att_resp.data or []
    expected_prefix = f"{ws_id}/{conv_id}/"
    storage_paths = list(
        dict.fromkeys(
            row["storage_path"]
            for row in att_rows
            if isinstance(row.get("storage_path"), str)
            and row["storage_path"].startswith(expected_prefix)
            and ".." not in row["storage_path"]
        )
    )

    # 8. Delete Storage objects per-path via service_role to immediately invalidate previously issued signed URLs.
    #    Removing per-path ensures one transient Storage error does not block other files from being cleaned up,
    #    and deleting message_attachments rows only for succeeded paths guarantees retries only process remaining files
    #    while RLS continues blocking any file still pending cleanup.
    deleted_paths: list[str] = []
    failed_paths: list[str] = []

    for path in storage_paths:
        try:
            remove_result = db.storage.from_(CHAT_ATTACHMENTS_BUCKET).remove([path])
            if isinstance(remove_result, dict) and remove_result.get("error"):
                raise RuntimeError(str(remove_result["error"]))
            deleted_paths.append(path)
        except Exception as exc:
            failed_paths.append(path)
            logger.error(
                "Soft-deleted message %s but failed to remove Storage attachment %s: %s",
                msg_id_str,
                path,
                exc,
            )

    # Remove metadata rows only for paths whose Storage cleanup succeeded (keep failed rows for retry + RLS protection)
    for path in deleted_paths:
        try:
            (
                db.table("message_attachments")
                .delete()
                .eq("message_id", msg_id_str)
                .eq("conversation_id", conv_id)
                .eq("workspace_id", ws_id)
                .eq("storage_path", path)
                .execute()
            )
        except Exception as exc:
            logger.error(
                "Removed Storage object %s for message %s but failed to delete attachment row: %s",
                path,
                msg_id_str,
                exc,
            )

    failed_count = len(failed_paths)
    storage_cleanup_ok = failed_count == 0
    pending_storage_cleanup = failed_count > 0
    detail = (
        f"Message deleted, but {failed_count} attachment(s) are pending Storage cleanup. "
        "Retry DELETE to finish cleanup."
        if pending_storage_cleanup
        else None
    )

    return DeleteMessageResponse(
        message_id=message_id,
        deleted=True,
        deleted_attachments_count=len(deleted_paths),
        failed_attachments_count=failed_count,
        storage_cleanup_ok=storage_cleanup_ok,
        pending_storage_cleanup=pending_storage_cleanup,
        detail=detail,
    )


# ==============================================================================
# Chat Session History CRUD Endpoints
# ==============================================================================

@router.get(
    "/sessions",
    response_model=list[ChatSessionSummary],
    status_code=status.HTTP_200_OK,
    summary="List past chat sessions for user in workspace"
)
def list_chat_sessions(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user)
) -> list[ChatSessionSummary]:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    try:
        db = get_supabase_client()
        resp = (
            db.table("chat_sessions")
            .select("id, workspace_id, title, selected_meeting_id, created_at, updated_at")
            .eq("workspace_id", str(workspace_id))
            .eq("user_id", str(user.id))
            .order("updated_at", desc=True)
            .limit(50)
            .execute()
        )
        return resp.data or []
    except Exception as exc:
        logger.warning("Error fetching chat sessions: %s", exc)
        return []


@router.post(
    "/sessions",
    response_model=ChatSessionSummary,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new chat session"
)
def create_chat_session(
    payload: CreateSessionRequest,
    user: CurrentUser = Depends(get_current_user)
) -> ChatSessionSummary:
    require_role(payload.workspace_id, WORKSPACE_ROLES, user)
    try:
        db = get_supabase_client()
        resp = (
            db.table("chat_sessions")
            .insert({
                "workspace_id": str(payload.workspace_id),
                "user_id": str(user.id),
                "title": payload.title,
                "selected_meeting_id": str(payload.selected_meeting_id) if payload.selected_meeting_id else None
            })
            .execute()
        )
        if resp.data and len(resp.data) > 0:
            return resp.data[0]
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to persist chat session in database"
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error creating chat session: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error creating chat session: {exc}"
        )


@router.get(
    "/sessions/{session_id}",
    response_model=ChatSessionDetail,
    status_code=status.HTTP_200_OK,
    summary="Get chat session details and message history"
)
def get_chat_session(
    session_id: UUID,
    user: CurrentUser = Depends(get_current_user)
) -> ChatSessionDetail:
    try:
        db = get_supabase_client()
        s_resp = (
            db.table("chat_sessions")
            .select("id, workspace_id, user_id, title, selected_meeting_id, created_at, updated_at")
            .eq("id", str(session_id))
            .execute()
        )
        if not s_resp.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found")

        session_data = s_resp.data[0]
        if str(session_data.get("user_id")) != str(user.id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to this chat session")

        # Enforce current workspace membership before returning content
        workspace_id = UUID(str(session_data["workspace_id"]))
        require_role(workspace_id, WORKSPACE_ROLES, user)

        m_resp = (
            db.table("chat_messages")
            .select("id, session_id, role, content, citations, suggested_followups, created_at")
            .eq("session_id", str(session_id))
            .order("created_at", desc=False)
            .execute()
        )
        session_data["messages"] = m_resp.data or []
        return session_data
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Error fetching chat session detail: %s", exc)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a chat session and all its messages"
)
def delete_chat_session(
    session_id: UUID,
    user: CurrentUser = Depends(get_current_user)
):
    try:
        db = get_supabase_client()
        s_resp = (
            db.table("chat_sessions")
            .select("id, workspace_id, user_id")
            .eq("id", str(session_id))
            .execute()
        )
        if not s_resp.data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found")

        session_data = s_resp.data[0]
        if str(session_data.get("user_id")) != str(user.id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied to this chat session")

        # Enforce current workspace membership before deletion
        workspace_id = UUID(str(session_data["workspace_id"]))
        require_role(workspace_id, WORKSPACE_ROLES, user)

        db.table("chat_sessions").delete().eq("id", str(session_id)).execute()
        return None
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error deleting chat session: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Database error deleting chat session: {exc}"
        )


# ==============================================================================
# Phase 1: Workspace Chat Channel & Membership Management Endpoints
# ==============================================================================

def _get_channel_or_404(db, channel_id: UUID, caller_id: UUID):
    """Retrieve channel and enforce workspace membership & anti-enumeration privacy checks."""
    c_resp = db.table("conversations").select("*").eq("id", str(channel_id)).execute()
    if not c_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")
    conv = c_resp.data[0]
    if conv.get("type") != "channel":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conversation is not a channel")

    ws_id = UUID(str(conv["workspace_id"]))
    wm_resp = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", str(ws_id))
        .eq("user_id", str(caller_id))
        .execute()
    )
    if not wm_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found or access denied")
    caller_role = wm_resp.data[0]["role"]

    # Check explicit channel membership
    cm_resp = (
        db.table("conversation_members")
        .select("user_id")
        .eq("conversation_id", str(channel_id))
        .eq("user_id", str(caller_id))
        .execute()
    )
    is_member = bool(cm_resp.data)

    # Privacy protection: non-members cannot access or enumerate private channels
    if conv.get("is_private") and not is_member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found or access denied")

    return conv, ws_id, caller_role, is_member


@router.get(
    "/workspaces/{workspace_id}/channels/discover",
    response_model=list[ChannelDiscoveryItem],
    status_code=status.HTTP_200_OK,
    summary="Browse and search public channels in the workspace",
)
def discover_public_channels(
    workspace_id: UUID,
    q: Optional[str] = Query(None, description="Optional search term for channel name or description"),
    user: CurrentUser = Depends(get_current_user),
) -> list[ChannelDiscoveryItem]:
    """List all public channels in the workspace with membership status and counts."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    db = get_supabase_client()
    try:
        # Strictly select ONLY public channels (is_private=False)
        c_resp = (
            db.table("conversations")
            .select("id, workspace_id, name, topic, description, is_private, created_at, created_by")
            .eq("workspace_id", str(workspace_id))
            .eq("type", "channel")
            .eq("is_private", False)
            .order("created_at", desc=False)
            .execute()
        )
        channels = c_resp.data or []

        if not channels:
            return []

        # Filter by search term if provided
        if q and q.strip():
            term = q.strip().lower()
            channels = [
                c for c in channels
                if term in (c.get("name") or "").lower()
                or term in (c.get("description") or "").lower()
                or term in (c.get("topic") or "").lower()
            ]

        channel_ids = [str(c["id"]) for c in channels]
        if not channel_ids:
            return []

        # Batch query conversation_members to calculate member count and is_member
        cm_resp = (
            db.table("conversation_members")
            .select("conversation_id, user_id")
            .in_("conversation_id", channel_ids)
            .execute()
        )
        all_members = cm_resp.data or []

        member_counts: dict[str, int] = {}
        joined_set: set[str] = set()

        for m in all_members:
            cid = str(m["conversation_id"])
            uid = str(m["user_id"])
            member_counts[cid] = member_counts.get(cid, 0) + 1
            if uid == str(user.id):
                joined_set.add(cid)

        result = []
        for c in channels:
            cid = str(c["id"])
            result.append(
                ChannelDiscoveryItem(
                    id=UUID(cid),
                    workspace_id=UUID(str(c["workspace_id"])),
                    name=c.get("name") or "",
                    topic=c.get("topic"),
                    description=c.get("description"),
                    is_private=bool(c.get("is_private")),
                    created_at=str(c.get("created_at") or ""),
                    created_by=UUID(str(c["created_by"])) if c.get("created_by") else None,
                    member_count=member_counts.get(cid, 0),
                    is_member=cid in joined_set,
                )
            )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error discovering channels: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to discover channels: {exc}",
        )


@router.patch(
    "/channels/{channel_id}",
    response_model=ChannelResponse,
    status_code=status.HTTP_200_OK,
    summary="Update channel name, topic, description, and privacy",
)
def update_channel_details(
    channel_id: UUID,
    payload: UpdateChannelRequest,
    user: CurrentUser = Depends(get_current_user),
) -> ChannelResponse:
    """Update channel details and privacy with strict RBAC."""
    db = get_supabase_client()
    conv, ws_id, caller_role, _ = _get_channel_or_404(db, channel_id, user.id)

    # Permission check: channel creator OR workspace admin/owner
    is_creator = str(conv.get("created_by")) == str(user.id)
    is_admin = caller_role in ("admin", "owner")
    if not (is_creator or is_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unauthorized: Only the channel creator or a workspace admin can edit channel settings",
        )

    updates: dict[str, object] = {}

    # 1. Update Name
    if payload.name is not None:
        clean_name = re.sub(r'[^a-z0-9_-]', '', re.sub(r'\s+', '-', payload.name.strip().lower()))
        if not clean_name or len(clean_name) > 80:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Channel name must be between 1 and 80 alphanumeric characters (or dashes/underscores)",
            )

        # Cannot rename #general
        if conv.get("name") == "general" and clean_name != "general":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The default #general channel cannot be renamed",
            )

        if clean_name != conv.get("name"):
            # Check duplicate
            dup = (
                db.table("conversations")
                .select("id")
                .eq("workspace_id", str(ws_id))
                .eq("type", "channel")
                .eq("name", clean_name)
                .neq("id", str(channel_id))
                .execute()
            )
            if dup.data:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Channel #{clean_name} already exists in this workspace",
                )
            updates["name"] = clean_name

    # 2. Update Topic
    if payload.topic is not None:
        updates["topic"] = payload.topic.strip() or None

    # 3. Update Description
    if payload.description is not None:
        updates["description"] = payload.description.strip() or None

    # 4. Update Privacy
    if payload.is_private is not None and payload.is_private != conv.get("is_private"):
        # Cannot make #general private
        if conv.get("name") == "general" and payload.is_private:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The default #general channel cannot be made private",
            )

        # When converting public -> private, ensure caller is a member (conflict-safe: ON CONFLICT DO NOTHING)
        if payload.is_private:
            db.table("conversation_members").upsert(
                {
                    "conversation_id": str(channel_id),
                    "user_id": str(user.id),
                },
                on_conflict="conversation_id,user_id",
                ignore_duplicates=True,
            ).execute()

        updates["is_private"] = payload.is_private

    if updates:
        now_iso = datetime.now(timezone.utc).isoformat()
        updates["updated_at"] = now_iso
        db.table("conversations").update(updates).eq("id", str(channel_id)).execute()

    # Re-fetch updated row
    updated_resp = db.table("conversations").select("*").eq("id", str(channel_id)).execute()
    row = updated_resp.data[0]
    return ChannelResponse(
        id=UUID(str(row["id"])),
        workspace_id=UUID(str(row["workspace_id"])),
        type=str(row["type"]),
        name=str(row["name"]),
        topic=row.get("topic"),
        description=row.get("description"),
        is_private=bool(row.get("is_private")),
        created_by=UUID(str(row["created_by"])) if row.get("created_by") else None,
        created_at=str(row.get("created_at")),
        updated_at=str(row.get("updated_at")),
    )


@router.get(
    "/channels/{channel_id}/members",
    response_model=list[ChannelMemberItem],
    status_code=status.HTTP_200_OK,
    summary="List members in a channel",
)
def get_channel_members(
    channel_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> list[ChannelMemberItem]:
    """Retrieve members of a channel. Caller must have channel access."""
    db = get_supabase_client()
    conv, ws_id, _, _ = _get_channel_or_404(db, channel_id, user.id)

    m_resp = (
        db.table("conversation_members")
        .select("conversation_id, user_id, joined_at, last_read_at, profiles(id, display_name, email, avatar_url)")
        .eq("conversation_id", str(channel_id))
        .order("joined_at", desc=False)
        .execute()
    )
    rows = m_resp.data or []
    creator_id_str = str(conv.get("created_by") or "")

    result = []
    for r in rows:
        prof = r.get("profiles") or {}
        uid = UUID(str(r["user_id"]))
        result.append(
            ChannelMemberItem(
                conversation_id=channel_id,
                user_id=uid,
                joined_at=str(r.get("joined_at") or ""),
                last_read_at=str(r.get("last_read_at") or ""),
                is_creator=(str(uid) == creator_id_str),
                profile=ChannelMemberProfile(
                    id=uid,
                    display_name=prof.get("display_name") or prof.get("email", "").split("@")[0] or "Member",
                    email=prof.get("email") or "",
                    avatar_url=prof.get("avatar_url"),
                ),
            )
        )
    return result


@router.post(
    "/channels/{channel_id}/members",
    status_code=status.HTTP_200_OK,
    summary="Invite or add a workspace member to a channel",
)
def add_channel_member(
    channel_id: UUID,
    payload: AddChannelMemberRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Add a verified workspace member to a channel."""
    db = get_supabase_client()
    conv, ws_id, caller_role, is_member = _get_channel_or_404(db, channel_id, user.id)

    # In private channels, caller must be a member to invite
    if conv.get("is_private") and not is_member:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unauthorized: You must be a member of this private channel to invite others",
        )

    # Verify target user is in the workspace
    target_wm = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", str(ws_id))
        .eq("user_id", str(payload.user_id))
        .execute()
    )
    if not target_wm.data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Target user is not a member of this workspace",
        )

    # Insert into conversation_members idempotently
    existing = (
        db.table("conversation_members")
        .select("user_id")
        .eq("conversation_id", str(channel_id))
        .eq("user_id", str(payload.user_id))
        .execute()
    )
    if existing.data:
        return {"status": "already_member", "user_id": payload.user_id}

    db.table("conversation_members").insert({
        "conversation_id": str(channel_id),
        "user_id": str(payload.user_id),
    }).execute()

    return {"status": "added", "user_id": payload.user_id}


@router.post(
    "/channels/{channel_id}/join",
    status_code=status.HTTP_200_OK,
    summary="Join an open public channel",
)
def join_public_channel(
    channel_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Join an open public channel in the workspace."""
    db = get_supabase_client()
    c_resp = db.table("conversations").select("*").eq("id", str(channel_id)).execute()
    if not c_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")
    conv = c_resp.data[0]
    if conv.get("type") != "channel":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conversation is not a channel")

    ws_id = UUID(str(conv["workspace_id"]))
    wm_resp = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", str(ws_id))
        .eq("user_id", str(user.id))
        .execute()
    )
    if not wm_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found or access denied")

    if conv.get("is_private"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot join a private channel without an invitation",
        )

    # Idempotent insert
    existing = (
        db.table("conversation_members")
        .select("user_id")
        .eq("conversation_id", str(channel_id))
        .eq("user_id", str(user.id))
        .execute()
    )
    if not existing.data:
        db.table("conversation_members").insert({
            "conversation_id": str(channel_id),
            "user_id": str(user.id),
        }).execute()

    return {"joined": True, "conversation_id": channel_id}


@router.delete(
    "/channels/{channel_id}/members/{target_user_id}",
    status_code=status.HTTP_200_OK,
    summary="Remove a member from a channel or leave the channel",
)
def remove_or_leave_channel_member(
    channel_id: UUID,
    target_user_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Remove a member from a channel, or leave the channel safely."""
    db = get_supabase_client()
    conv, ws_id, caller_role, is_member = _get_channel_or_404(db, channel_id, user.id)

    # Verify target user is in conversation_members
    tm_resp = (
        db.table("conversation_members")
        .select("user_id")
        .eq("conversation_id", str(channel_id))
        .eq("user_id", str(target_user_id))
        .execute()
    )
    if not tm_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User is not a member of this channel")

    is_self = str(target_user_id) == str(user.id)

    if is_self:
        # Leaving channel
        if conv.get("name") == "general":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Members cannot leave the default #general channel",
            )

        # In private channels, check if leaving creates an ownerless or empty channel
        if conv.get("is_private"):
            all_m = (
                db.table("conversation_members")
                .select("user_id")
                .eq("conversation_id", str(channel_id))
                .execute()
            )
            count = len(all_m.data or [])
            if count <= 1:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot leave channel as the sole remaining member. Archive or delete the channel instead.",
                )
    else:
        # Removing another member: caller must be creator or workspace admin/owner
        is_creator = str(conv.get("created_by")) == str(user.id)
        is_admin = caller_role in ("admin", "owner")
        if not (is_creator or is_admin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Unauthorized: Only the channel creator or a workspace admin can remove members",
            )

        # Cannot remove the channel creator
        if str(target_user_id) == str(conv.get("created_by")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove the channel creator",
            )

    # Execute removal
    db.table("conversation_members").delete().eq("conversation_id", str(channel_id)).eq("user_id", str(target_user_id)).execute()

    return {"deleted": True, "user_id": target_user_id, "is_self": is_self}


# ==============================================================================
# Phases 2–4: Workspace Search, Group Conversations, and Pinning Endpoints
# ==============================================================================

_RAW_CONV_ID_RE = re.compile(
    r"^(?:dm:|gdm:)|^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _profile_label(profile: dict | None) -> str | None:
    if not profile:
        return None
    display = str(profile.get("display_name") or "").strip()
    if display and not _RAW_CONV_ID_RE.match(display):
        return display
    email = str(profile.get("email") or "").strip()
    if "@" in email:
        local = email.split("@", 1)[0].strip()
        if local and not _RAW_CONV_ID_RE.match(local):
            return local
    return None


def _resolve_dm_label(conv: dict, participant_profiles: list[dict], caller_id: str) -> str:
    topic = str(conv.get("topic") or "").strip()
    if topic and not _RAW_CONV_ID_RE.match(topic):
        return topic

    others = [p for p in participant_profiles if str(p.get("id") or "") != str(caller_id)]
    names = [name for p in others if (name := _profile_label(p))]
    if names:
        return ", ".join(names)

    raw_name = str(conv.get("name") or "").strip()
    if raw_name and not _RAW_CONV_ID_RE.match(raw_name):
        return raw_name

    is_group = len(others) > 1 or raw_name.lower().startswith("gdm:")
    return "Group Conversation" if is_group else "Direct Message"


def _get_conversation_or_404(db, conversation_id: UUID, caller_id: UUID) -> tuple[dict, UUID, str, bool]:
    """Retrieve conversation (channel or DM) and enforce workspace membership & privacy checks."""
    c_resp = db.table("conversations").select("*").eq("id", str(conversation_id)).execute()
    if not c_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    conv = c_resp.data[0]
    ws_id = UUID(str(conv["workspace_id"]))

    wm_resp = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", str(ws_id))
        .eq("user_id", str(caller_id))
        .execute()
    )
    if not wm_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found or access denied")
    caller_role = wm_resp.data[0]["role"]

    cm_resp = (
        db.table("conversation_members")
        .select("user_id")
        .eq("conversation_id", str(conversation_id))
        .eq("user_id", str(caller_id))
        .execute()
    )
    is_member = bool(cm_resp.data)

    # Privacy protection: non-members cannot access or enumerate private channels or DMs
    if (conv.get("is_private") or conv.get("type") == "dm") and not is_member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found or access denied")

    return conv, ws_id, caller_role, is_member


@router.get(
    "/workspaces/{workspace_id}/search",
    response_model=list[ChatMessageSearchResult],
    status_code=status.HTTP_200_OK,
    summary="Search workspace chat messages with authoritative access control",
)
def search_workspace_messages(
    workspace_id: UUID,
    q: str = Query(..., min_length=1, max_length=100, description="Search query string"),
    conversation_id: Optional[UUID] = Query(None, description="Optional conversation scope"),
    limit: int = Query(30, ge=1, le=100, description="Max results"),
    user: CurrentUser = Depends(get_current_user),
) -> list[ChatMessageSearchResult]:
    """Authoritative search across accessible workspace messages respecting private conversation RLS."""
    require_role(workspace_id, WORKSPACE_ROLES, user)
    clean_q = q.strip()
    if not clean_q:
        return []

    db = get_supabase_client()
    ws_id_str = str(workspace_id)
    caller_id_str = str(user.id)

    # Determine accessible conversation IDs
    if conversation_id is not None:
        conv, conv_ws_id, _, _ = _get_conversation_or_404(db, conversation_id, user.id)
        if conv_ws_id != workspace_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found in this workspace")
        allowed_conv_ids = [str(conversation_id)]
        conv_map = {str(conversation_id): conv}
    else:
        # All public channels in this workspace
        pub_resp = (
            db.table("conversations")
            .select("id, name, topic, type, is_private")
            .eq("workspace_id", ws_id_str)
            .eq("type", "channel")
            .eq("is_private", False)
            .execute()
        )
        pub_convs = pub_resp.data or []

        # All private channels & DMs where caller is an explicit member
        member_resp = (
            db.table("conversation_members")
            .select("conversation_id")
            .eq("user_id", caller_id_str)
            .execute()
        )
        member_conv_ids = [r["conversation_id"] for r in (member_resp.data or [])]
        priv_convs = []
        if member_conv_ids:
            p_resp = (
                db.table("conversations")
                .select("id, name, topic, type, is_private")
                .eq("workspace_id", ws_id_str)
                .in_("id", member_conv_ids)
                .execute()
            )
            priv_convs = p_resp.data or []

        all_accessible = {c["id"]: c for c in (pub_convs + priv_convs)}
        if not all_accessible:
            return []
        allowed_conv_ids = list(all_accessible.keys())
        conv_map = all_accessible

    # Search messages
    m_resp = (
        db.table("messages")
        .select("id, conversation_id, sender_id, content, created_at, is_sticker")
        .eq("workspace_id", ws_id_str)
        .in_("conversation_id", allowed_conv_ids)
        .is_("deleted_at", "null")
        .eq("is_sticker", False)
        .ilike("content", f"%{clean_q}%")
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
    )
    raw_msgs = m_resp.data or []
    if not raw_msgs:
        return []

    # Fetch senders profiles for names/avatars
    sender_ids = list({m["sender_id"] for m in raw_msgs})
    prof_map = {}
    if sender_ids:
        prof_resp = (
            db.table("profiles")
            .select("id, display_name, email, avatar_url")
            .in_("id", sender_ids)
            .execute()
        )
        for p in (prof_resp.data or []):
            prof_map[p["id"]] = p

    # Resolve readable DM/group conversation names for search results
    dm_conv_ids = [
        cid for cid, c in conv_map.items()
        if c.get("type") == "dm"
        and (
            not str(c.get("topic") or "").strip()
            or _RAW_CONV_ID_RE.match(str(c.get("topic") or "").strip())
        )
    ]
    dm_profiles_by_conv: dict[str, list[dict]] = {}
    if dm_conv_ids:
        dm_m_resp = (
            db.table("conversation_members")
            .select("conversation_id, user_id")
            .in_("conversation_id", dm_conv_ids)
            .execute()
        )
        dm_member_rows = dm_m_resp.data or []
        dm_user_ids = list({str(r["user_id"]) for r in dm_member_rows if r.get("user_id")})
        dm_prof_map: dict[str, dict] = {}
        if dm_user_ids:
            dm_p_resp = (
                db.table("profiles")
                .select("id, display_name, email")
                .in_("id", dm_user_ids)
                .execute()
            )
            for row in (dm_p_resp.data or []):
                dm_prof_map[str(row["id"])] = row
        for row in dm_member_rows:
            cid_key = str(row["conversation_id"])
            uid_key = str(row["user_id"])
            if uid_key in dm_prof_map:
                dm_profiles_by_conv.setdefault(cid_key, []).append(dm_prof_map[uid_key])
            else:
                dm_profiles_by_conv.setdefault(cid_key, []).append({"id": uid_key})

    results = []
    for m in raw_msgs:
        cid = str(m["conversation_id"])
        conv_info = conv_map.get(cid, {})
        sender_info = prof_map.get(m["sender_id"], {})
        s_name = sender_info.get("display_name") or (sender_info.get("email", "").split("@")[0] if sender_info.get("email") else "User")
        if conv_info.get("type") == "dm":
            c_name = _resolve_dm_label(conv_info, dm_profiles_by_conv.get(cid, []), caller_id_str)
        else:
            raw_chan_name = str(conv_info.get("name") or "").strip()
            c_name = raw_chan_name if raw_chan_name and not _RAW_CONV_ID_RE.match(raw_chan_name) else "channel"
        results.append(
            ChatMessageSearchResult(
                id=UUID(m["id"]),
                conversation_id=UUID(cid),
                conversation_name=c_name,
                conversation_type=conv_info.get("type", "channel"),
                is_private=bool(conv_info.get("is_private", False)),
                sender_id=UUID(m["sender_id"]),
                sender_name=s_name,
                sender_avatar=sender_info.get("avatar_url"),
                content=m["content"],
                created_at=m["created_at"],
            )
        )
    return results


@router.post(
    "/workspaces/{workspace_id}/group-conversations",
    response_model=GroupConversationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a multi-user direct/group conversation",
)
def create_group_conversation(
    workspace_id: UUID,
    payload: CreateGroupConversationRequest,
    user: CurrentUser = Depends(get_current_user),
) -> GroupConversationResponse:
    """Create a private group direct message conversation between 3+ workspace members."""
    from uuid import uuid4
    require_role(workspace_id, WORKSPACE_ROLES, user)
    db = get_supabase_client()
    ws_id_str = str(workspace_id)

    # Clean & deduplicate participant IDs, ensuring caller is included
    all_member_ids = list({str(user.id)} | {str(pid) for pid in payload.participant_ids})
    if len(all_member_ids) < 3:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A group conversation requires at least 2 other workspace members (3 members total)",
        )

    # Verify all participants belong to this workspace
    wm_resp = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", ws_id_str)
        .in_("user_id", all_member_ids)
        .execute()
    )
    valid_members = {r["user_id"] for r in (wm_resp.data or [])}
    missing_members = set(all_member_ids) - valid_members
    if missing_members:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Some participants are not members of this workspace: {list(missing_members)}",
        )

    group_name = f"gdm:{uuid4().hex[:16]}"
    custom_topic = payload.name.strip() if payload.name and payload.name.strip() else None
    target_member_set = set(all_member_ids)

    # Prevent duplicate group DMs for the exact same set of participants in this workspace
    existing_dms_resp = (
        db.table("conversations")
        .select("id, workspace_id, type, name, topic, is_private, created_by, created_at")
        .eq("workspace_id", ws_id_str)
        .eq("type", "dm")
        .execute()
    )
    existing_dm_rows = existing_dms_resp.data or []
    if existing_dm_rows:
        existing_dm_ids = [str(r["id"]) for r in existing_dm_rows]
        existing_cm_resp = (
            db.table("conversation_members")
            .select("conversation_id, user_id")
            .in_("conversation_id", existing_dm_ids)
            .execute()
        )
        members_by_conv: dict[str, set[str]] = {}
        for row in (existing_cm_resp.data or []):
            members_by_conv.setdefault(str(row["conversation_id"]), set()).add(str(row["user_id"]))
        for existing_conv in existing_dm_rows:
            cid_existing = str(existing_conv["id"])
            if members_by_conv.get(cid_existing) == target_member_set:
                p_resp = (
                    db.table("profiles")
                    .select("id, display_name, email")
                    .in_("id", all_member_ids)
                    .execute()
                )
                return GroupConversationResponse(
                    id=UUID(cid_existing),
                    workspace_id=workspace_id,
                    type="dm",
                    name=_resolve_dm_label(existing_conv, p_resp.data or [], str(user.id)),
                    is_private=True,
                    participant_ids=[UUID(uid) for uid in all_member_ids],
                    created_by=UUID(str(existing_conv.get("created_by") or user.id)),
                    created_at=existing_conv["created_at"],
                )

    # Insert conversation
    c_resp = (
        db.table("conversations")
        .insert({
            "workspace_id": ws_id_str,
            "type": "dm",
            "name": group_name,
            "topic": custom_topic,
            "is_private": True,
            "created_by": str(user.id),
        })
        .execute()
    )
    if not c_resp.data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create group conversation",
        )
    new_conv = c_resp.data[0]
    conv_id = new_conv["id"]

    # Insert all conversation members
    member_rows = [
        {"conversation_id": conv_id, "user_id": uid}
        for uid in all_member_ids
    ]
    db.table("conversation_members").insert(member_rows).execute()

    p_resp = (
        db.table("profiles")
        .select("id, display_name, email")
        .in_("id", all_member_ids)
        .execute()
    )
    resolved_name = _resolve_dm_label(
        {"topic": custom_topic, "name": group_name},
        p_resp.data or [],
        str(user.id),
    )

    return GroupConversationResponse(
        id=UUID(conv_id),
        workspace_id=workspace_id,
        type="dm",
        name=resolved_name,
        is_private=True,
        participant_ids=[UUID(uid) for uid in all_member_ids],
        created_by=user.id,
        created_at=new_conv["created_at"],
    )


@router.post(
    "/messages/{message_id}/pin",
    response_model=PinMessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Pin a message to its conversation",
)
def pin_chat_message(
    message_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> PinMessageResponse:
    """Pin a message in a conversation. Enforces caller conversation access and message validity."""
    db = get_supabase_client()
    msg_id_str = str(message_id)

    # Look up message
    m_resp = (
        db.table("messages")
        .select("id, conversation_id, workspace_id, deleted_at")
        .eq("id", msg_id_str)
        .execute()
    )
    if not m_resp.data or m_resp.data[0].get("deleted_at") is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found or deleted")
    msg = m_resp.data[0]
    conv_id = UUID(str(msg["conversation_id"]))
    ws_id = UUID(str(msg["workspace_id"]))

    # Verify caller access to conversation
    _, auth_ws_id, _, _ = _get_conversation_or_404(db, conv_id, user.id)
    if auth_ws_id != ws_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found or access denied")

    # Check if already pinned
    pin_resp = (
        db.table("conversation_pins")
        .select("id, conversation_id, message_id, pinned_by, created_at")
        .eq("workspace_id", str(auth_ws_id))
        .eq("conversation_id", str(conv_id))
        .eq("message_id", msg_id_str)
        .execute()
    )
    if pin_resp.data:
        p = pin_resp.data[0]
        return PinMessageResponse(
            id=UUID(p["id"]),
            conversation_id=UUID(p["conversation_id"]),
            message_id=UUID(p["message_id"]),
            pinned_by=UUID(p["pinned_by"]),
            created_at=p["created_at"],
        )

    # Insert pin
    ins_resp = (
        db.table("conversation_pins")
        .insert({
            "workspace_id": str(auth_ws_id),
            "conversation_id": str(conv_id),
            "message_id": msg_id_str,
            "pinned_by": str(user.id),
        })
        .execute()
    )
    if not ins_resp.data:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to pin message")
    p = ins_resp.data[0]
    return PinMessageResponse(
        id=UUID(p["id"]),
        conversation_id=UUID(p["conversation_id"]),
        message_id=UUID(p["message_id"]),
        pinned_by=UUID(p["pinned_by"]),
        created_at=p["created_at"],
    )


@router.delete(
    "/messages/{message_id}/pin",
    status_code=status.HTTP_200_OK,
    summary="Unpin a message from its conversation",
)
def unpin_chat_message(
    message_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Unpin a message from a conversation."""
    db = get_supabase_client()
    msg_id_str = str(message_id)

    # Look up message to get conversation and workspace
    m_resp = (
        db.table("messages")
        .select("id, conversation_id, workspace_id")
        .eq("id", msg_id_str)
        .execute()
    )
    if not m_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    msg = m_resp.data[0]
    conv_id = UUID(str(msg["conversation_id"]))
    ws_id = UUID(str(msg["workspace_id"]))

    # Verify caller access to conversation
    _, auth_ws_id, _, _ = _get_conversation_or_404(db, conv_id, user.id)
    if auth_ws_id != ws_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found or access denied")

    # Delete pin scoped to authorized workspace and conversation
    (
        db.table("conversation_pins")
        .delete()
        .eq("workspace_id", str(auth_ws_id))
        .eq("conversation_id", str(conv_id))
        .eq("message_id", msg_id_str)
        .execute()
    )
    return {"unpinned": True, "message_id": message_id}


@router.get(
    "/conversations/{conversation_id}/pins",
    response_model=list[PinnedMessageItem],
    status_code=status.HTTP_200_OK,
    summary="List all pinned messages in a conversation",
)
def list_conversation_pins(
    conversation_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> list[PinnedMessageItem]:
    """List all pinned messages in a conversation with sender details and message excerpts."""
    db = get_supabase_client()
    _, auth_ws_id, _, _ = _get_conversation_or_404(db, conversation_id, user.id)

    # Query pins scoped to both authorized conversation and workspace
    pin_resp = (
        db.table("conversation_pins")
        .select("id, workspace_id, conversation_id, message_id, pinned_by, created_at")
        .eq("conversation_id", str(conversation_id))
        .eq("workspace_id", str(auth_ws_id))
        .order("created_at", desc=True)
        .execute()
    )
    pins = [
        p for p in (pin_resp.data or [])
        if str(p.get("conversation_id")) == str(conversation_id)
        and str(p.get("workspace_id")) == str(auth_ws_id)
    ]
    if not pins:
        return []

    msg_ids = [p["message_id"] for p in pins]
    pinned_by_ids = list({p["pinned_by"] for p in pins})

    # Fetch messages - strictly scoped to BOTH authorized conversation_id AND workspace_id
    msg_resp = (
        db.table("messages")
        .select("id, workspace_id, conversation_id, sender_id, content, created_at, is_sticker, deleted_at")
        .eq("conversation_id", str(conversation_id))
        .eq("workspace_id", str(auth_ws_id))
        .in_("id", msg_ids)
        .execute()
    )
    raw_msgs = [
        m for m in (msg_resp.data or [])
        if str(m.get("conversation_id")) == str(conversation_id)
        and str(m.get("workspace_id")) == str(auth_ws_id)
    ]
    msg_map = {m["id"]: m for m in raw_msgs}

    # Fetch senders and pinners profiles
    all_user_ids = list(set(pinned_by_ids) | {m["sender_id"] for m in msg_map.values()})
    prof_map = {}
    if all_user_ids:
        p_resp = (
            db.table("profiles")
            .select("id, display_name, email")
            .in_("id", all_user_ids)
            .execute()
        )
        for row in (p_resp.data or []):
            prof_map[row["id"]] = row

    items = []
    for p in pins:
        mid = p["message_id"]
        msg = msg_map.get(mid)
        if not msg or msg.get("deleted_at") is not None:
            continue
        pinner = prof_map.get(p["pinned_by"], {})
        pinner_name = pinner.get("display_name") or (pinner.get("email", "").split("@")[0] if pinner.get("email") else "User")
        sender = prof_map.get(msg["sender_id"], {})
        sender_name = sender.get("display_name") or (sender.get("email", "").split("@")[0] if sender.get("email") else "User")
        items.append(
            PinnedMessageItem(
                id=UUID(p["id"]),
                conversation_id=UUID(p["conversation_id"]),
                message_id=UUID(mid),
                pinned_by=UUID(p["pinned_by"]),
                pinned_by_name=pinner_name,
                pinned_at=p["created_at"],
                message_content=msg["content"],
                message_sender_id=UUID(msg["sender_id"]),
                message_sender_name=sender_name,
                message_created_at=msg["created_at"],
                is_sticker=bool(msg.get("is_sticker", False)),
            )
        )
    return items


# ==============================================================================
# Part 4: Real-Time @Mention Persistent Notifications Endpoints
# ==============================================================================

_EMAIL_ADDRESS_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_INTERNAL_CONV_ID_RE = re.compile(r"^(?:dm:|gdm:)", re.IGNORECASE)
_UUID_ONLY_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


def _display_name_from_profile(profile: dict | None, fallback: str = "Member") -> str:
    if not profile:
        return fallback
    display = str(profile.get("display_name") or "").strip()
    if display:
        return display
    email = str(profile.get("email") or "").strip()
    if "@" in email:
        local = email.split("@", 1)[0].strip()
        if local:
            return local
    return fallback


_MASS_MENTION_RE = re.compile(
    r"(?:^|[^a-zA-Z0-9._+-])@(?:everyone|all)(?:$|[^a-zA-Z0-9_.-])",
    re.IGNORECASE,
)


def extract_mentioned_user_ids(
    content: str,
    candidate_profiles: list[dict],
    sender_id: str,
    allow_mass_mention: bool = True,
) -> list[str]:
    """Resolve @mention tokens in message content into unique permitted user IDs.

    Supports `<@uuid>`, `@[Display Name]`, `@Display Name`, `@FirstName`,
    `@email_local`, and `@everyone` / `@all` (when `allow_mass_mention` is True).
    Ignores email addresses, substring partial matches, and self-mentions (`sender_id`).
    """
    if not content or "@" not in content:
        return []

    sanitized_content = _EMAIL_ADDRESS_RE.sub(" ", content)
    has_mass_mention = bool(allow_mass_mention and _MASS_MENTION_RE.search(sanitized_content))
    matched_ids: list[str] = []
    seen_ids: set[str] = set()

    for profile in candidate_profiles:
        uid = str(profile.get("id") or "").strip()
        if not uid or uid == str(sender_id) or uid in seen_ids:
            continue

        if has_mass_mention:
            seen_ids.add(uid)
            matched_ids.append(uid)
            continue

        # 1. Explicit <@uuid> mention token
        if re.search(rf"<@{re.escape(uid)}>", sanitized_content, re.IGNORECASE):
            seen_ids.add(uid)
            matched_ids.append(uid)
            continue

        # Build aliases ordered longest-first
        aliases: list[str] = []
        display_name = str(profile.get("display_name") or "").strip()
        email = str(profile.get("email") or "").strip()

        if len(display_name) >= 2:
            aliases.append(display_name)
            first_word = display_name.split()[0].strip()
            if len(first_word) >= 2 and first_word.lower() != display_name.lower():
                aliases.append(first_word)

        if "@" in email:
            local_part = email.split("@", 1)[0].strip()
            if len(local_part) >= 2:
                aliases.append(local_part)

        # Deduplicate aliases case-insensitively while preserving longest first
        unique_aliases: list[str] = []
        seen_alias: set[str] = set()
        for alias in sorted(aliases, key=len, reverse=True):
            lowered = alias.lower()
            if lowered not in seen_alias:
                seen_alias.add(lowered)
                unique_aliases.append(alias)

        for alias in unique_aliases:
            escaped = re.escape(alias)
            pattern = (
                rf"(?:^|[^a-zA-Z0-9._+-])@"
                rf"(?:\[{escaped}\]|{escaped})"
                rf"(?:$|[^a-zA-Z0-9_.-])"
            )
            if re.search(pattern, sanitized_content, re.IGNORECASE):
                seen_ids.add(uid)
                matched_ids.append(uid)
                break

    return matched_ids


def _format_mention_conversation_label(
    conv: dict,
    participant_profiles: list[dict],
    recipient_id: str,
) -> tuple[str, str]:
    conv_type = str(conv.get("type") or "channel")
    if conv_type == "channel":
        safe_name = str(conv.get("name") or "").strip()
        if not safe_name or _INTERNAL_CONV_ID_RE.match(safe_name) or _UUID_ONLY_RE.match(safe_name):
            safe_name = "channel"
        return f"#{safe_name}", safe_name

    topic = str(conv.get("topic") or "").strip()
    if topic and not _INTERNAL_CONV_ID_RE.match(topic) and not _UUID_ONLY_RE.match(topic):
        return topic, topic

    raw_name = str(conv.get("name") or "").strip()
    if raw_name and not _INTERNAL_CONV_ID_RE.match(raw_name) and not _UUID_ONLY_RE.match(raw_name):
        return raw_name, raw_name

    other_names = [
        _display_name_from_profile(p, "")
        for p in participant_profiles
        if str(p.get("id")) != str(recipient_id)
    ]
    clean_names = [n for n in other_names if n]
    label = ", ".join(clean_names) if clean_names else "group conversation"
    return label, label


def _notification_row_to_response(
    row: dict,
    conv_name: str | None = None,
    conv_type: str | None = None,
    sender_profile: dict | None = None,
) -> ChatMentionNotificationResponse:
    sender_name = _display_name_from_profile(sender_profile, "Teammate") if sender_profile else None
    read_at = row.get("read_at")
    return ChatMentionNotificationResponse(
        id=UUID(str(row["id"])),
        user_id=UUID(str(row["user_id"])),
        workspace_id=UUID(str(row["workspace_id"])) if row.get("workspace_id") else None,
        conversation_id=UUID(str(row["conversation_id"])) if row.get("conversation_id") else None,
        conversation_name=conv_name,
        conversation_type=conv_type,
        message_id=UUID(str(row["message_id"])) if row.get("message_id") else None,
        sender_id=UUID(str(row["sender_id"])) if row.get("sender_id") else None,
        sender_name=sender_name,
        sender_avatar=sender_profile.get("avatar_url") if sender_profile else None,
        event_type=str(row.get("event_type") or "chat_mention"),
        title=str(row.get("title") or "You were mentioned"),
        body=row.get("body"),
        is_read=bool(read_at),
        read_at=str(read_at) if read_at else None,
        created_at=str(row.get("created_at") or datetime.now(timezone.utc).isoformat()),
    )


@router.post(
    "/messages/{message_id}/mentions",
    response_model=CreateMessageMentionsResponse,
    status_code=status.HTTP_200_OK,
    summary="Resolve @mentions in a chat message and persist idempotent notifications",
)
def create_message_mention_notifications(
    message_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> CreateMessageMentionsResponse:
    """Create persistent, permission-checked, idempotent notifications for users @mentioned in a message."""
    db = get_supabase_client()
    msg_id_str = str(message_id)

    m_resp = (
        db.table("messages")
        .select("id, workspace_id, conversation_id, sender_id, content, is_sticker, deleted_at, created_at")
        .eq("id", msg_id_str)
        .execute()
    )
    if not m_resp.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    msg = m_resp.data[0]
    if msg.get("deleted_at") is not None:
        return CreateMessageMentionsResponse(message_id=message_id)

    conv, ws_id, caller_role, _ = _get_conversation_or_404(
        db, UUID(str(msg["conversation_id"])), user.id
    )
    sender_id_str = str(msg["sender_id"])
    if str(user.id) != sender_id_str and caller_role not in ("admin", "owner"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the message sender or workspace admins can trigger mention notifications",
        )

    content = str(msg.get("content") or "")
    if msg.get("is_sticker") or not content.strip() or "@" not in content:
        return CreateMessageMentionsResponse(message_id=message_id)

    ws_id_str = str(ws_id)
    conv_id_str = str(conv["id"])

    # Determine workspace members cleanly
    wm_resp = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", ws_id_str)
        .execute()
    )
    ws_member_ids = {str(r["user_id"]) for r in (wm_resp.data or []) if r.get("user_id")}

    conv_type = str(conv.get("type") or "channel")
    is_private = bool(conv.get("is_private", False))

    if conv_type == "dm" or is_private:
        cm_resp = (
            db.table("conversation_members")
            .select("user_id")
            .eq("conversation_id", conv_id_str)
            .execute()
        )
        conv_member_ids = [str(r["user_id"]) for r in (cm_resp.data or []) if r.get("user_id")]
        # 1:1 DMs keep ordinary new-message DM alerts; channels and 3+ group DMs generate @mentions
        if conv_type == "dm" and len(set(conv_member_ids)) < 3:
            return CreateMessageMentionsResponse(message_id=message_id)
        eligible_ids = [uid for uid in set(conv_member_ids) if uid in ws_member_ids]
    else:
        eligible_ids = list(ws_member_ids)

    profile_ids = list(set(eligible_ids) | {sender_id_str})
    prof_map: dict[str, dict] = {}
    if profile_ids:
        p_resp = (
            db.table("profiles")
            .select("id, display_name, email, avatar_url")
            .in_("id", profile_ids)
            .execute()
        )
        for p in (p_resp.data or []):
            prof_map[str(p["id"])] = p

    eligible_profiles = [prof_map[uid] for uid in eligible_ids if uid in prof_map]
    mentioned_ids = extract_mentioned_user_ids(content, eligible_profiles, sender_id_str)
    if not mentioned_ids:
        return CreateMessageMentionsResponse(message_id=message_id)

    sender_profile = prof_map.get(sender_id_str)
    sender_name = _display_name_from_profile(sender_profile, "Teammate")
    now_iso = datetime.now(timezone.utc).isoformat()
    created_responses: list[ChatMentionNotificationResponse] = []
    persisted_recipient_ids: list[str] = []
    failed_recipient_ids: list[str] = []

    for recipient_id in mentioned_ids:
        idemp_key = f"chat_mention:{msg_id_str}:{recipient_id}"
        conv_label, clean_conv_name = _format_mention_conversation_label(
            conv, eligible_profiles, recipient_id
        )
        title = f"{sender_name} mentioned you in {conv_label}"
        body = content[:240]

        existing_resp = (
            db.table("notifications")
            .select("*")
            .eq("idempotency_key", idemp_key)
            .execute()
        )
        if existing_resp.data:
            persisted_recipient_ids.append(recipient_id)
            created_responses.append(
                _notification_row_to_response(
                    existing_resp.data[0],
                    conv_name=clean_conv_name,
                    conv_type=conv_type,
                    sender_profile=sender_profile,
                )
            )
            continue

        payload = {
            "user_id": recipient_id,
            "workspace_id": ws_id_str,
            "conversation_id": conv_id_str,
            "message_id": msg_id_str,
            "sender_id": sender_id_str,
            "channel": "in_app",
            "event_type": "chat_mention",
            "status": "sent",
            "title": title,
            "body": body,
            "sent_at": now_iso,
            "idempotency_key": idemp_key,
        }
        try:
            ins_resp = db.table("notifications").insert(payload).execute()
            if ins_resp.data:
                persisted_recipient_ids.append(recipient_id)
                created_responses.append(
                    _notification_row_to_response(
                        ins_resp.data[0],
                        conv_name=clean_conv_name,
                        conv_type=conv_type,
                        sender_profile=sender_profile,
                    )
                )
            else:
                failed_recipient_ids.append(recipient_id)
                logger.error(
                    "Empty insert result persisting chat mention notification for message=%s recipient=%s",
                    msg_id_str,
                    recipient_id,
                )
        except Exception as exc:
            err_str = str(exc).lower()
            if "duplicate" in err_str or "23505" in err_str or "unique" in err_str:
                dup_resp = (
                    db.table("notifications")
                    .select("*")
                    .eq("idempotency_key", idemp_key)
                    .execute()
                )
                if dup_resp.data:
                    persisted_recipient_ids.append(recipient_id)
                    created_responses.append(
                        _notification_row_to_response(
                            dup_resp.data[0],
                            conv_name=clean_conv_name,
                            conv_type=conv_type,
                            sender_profile=sender_profile,
                        )
                    )
                else:
                    failed_recipient_ids.append(recipient_id)
                    logger.error(
                        "Duplicate conflict lookup returned no row for idempotency_key=%s",
                        idemp_key,
                    )
            else:
                failed_recipient_ids.append(recipient_id)
                logger.error(
                    "Failed to persist chat mention notification for message=%s recipient=%s: %s",
                    msg_id_str,
                    recipient_id,
                    exc,
                )

    if failed_recipient_ids:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=(
                f"Failed to persist mention notifications for {len(failed_recipient_ids)} "
                f"recipient(s); {len(persisted_recipient_ids)} succeeded and can be safely retried."
            ),
        )

    return CreateMessageMentionsResponse(
        message_id=message_id,
        notified_user_ids=[UUID(uid) for uid in persisted_recipient_ids],
        notifications=created_responses,
    )


@router.get(
    "/notifications",
    response_model=list[ChatMentionNotificationResponse],
    status_code=status.HTTP_200_OK,
    summary="List persistent workspace chat @mention notifications for the caller",
)
def list_chat_mention_notifications(
    workspace_id: Optional[UUID] = Query(None, description="Optional workspace scope"),
    unread_only: bool = Query(False, description="Only return unread notifications"),
    limit: int = Query(30, ge=1, le=100, description="Max notifications"),
    user: CurrentUser = Depends(get_current_user),
) -> list[ChatMentionNotificationResponse]:
    """Return persistent chat @mention notifications scoped strictly to accessible conversations."""
    if workspace_id is not None:
        require_role(workspace_id, WORKSPACE_ROLES, user)

    db = get_supabase_client()
    uid_str = str(user.id)

    try:
        query = (
            db.table("notifications")
            .select("*")
            .eq("user_id", uid_str)
            .eq("event_type", "chat_mention")
        )
        if workspace_id is not None:
            query = query.eq("workspace_id", str(workspace_id))
        if unread_only:
            query = query.is_("read_at", "null")
        n_resp = query.order("created_at", desc=True).limit(limit).execute()
        rows = n_resp.data or []
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("list_chat_mention_notifications error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to fetch chat mention notifications",
        ) from exc

    if not rows:
        return []

    # Verify active workspace & conversation membership before returning any notification
    wm_resp = (
        db.table("workspace_members")
        .select("workspace_id")
        .eq("user_id", uid_str)
        .execute()
    )
    allowed_ws = {str(r["workspace_id"]) for r in (wm_resp.data or []) if r.get("workspace_id")}

    cm_resp = (
        db.table("conversation_members")
        .select("conversation_id")
        .eq("user_id", uid_str)
        .execute()
    )
    member_convs = {str(r["conversation_id"]) for r in (cm_resp.data or []) if r.get("conversation_id")}

    conv_ids = list({str(r["conversation_id"]) for r in rows if r.get("conversation_id")})
    conv_map: dict[str, dict] = {}
    if conv_ids:
        c_resp = (
            db.table("conversations")
            .select("id, workspace_id, type, name, topic, is_private")
            .in_("id", conv_ids)
            .execute()
        )
        for c in (c_resp.data or []):
            conv_map[str(c["id"])] = c

    sender_ids = list({str(r["sender_id"]) for r in rows if r.get("sender_id")})
    sender_map: dict[str, dict] = {}
    if sender_ids:
        p_resp = (
            db.table("profiles")
            .select("id, display_name, email, avatar_url")
            .in_("id", sender_ids)
            .execute()
        )
        for p in (p_resp.data or []):
            sender_map[str(p["id"])] = p

    items: list[ChatMentionNotificationResponse] = []
    for row in rows:
        row_ws_id = str(row.get("workspace_id") or "")
        row_conv_id = str(row.get("conversation_id") or "")
        if not row_ws_id or row_ws_id not in allowed_ws:
            continue
        conv = conv_map.get(row_conv_id)
        if not conv or str(conv.get("workspace_id")) != row_ws_id:
            continue
        if (conv.get("is_private") or conv.get("type") == "dm") and row_conv_id not in member_convs:
            continue

        conv_type = str(conv.get("type") or "channel")
        _, clean_conv_name = _format_mention_conversation_label(conv, [], uid_str)
        sender_profile = sender_map.get(str(row.get("sender_id") or ""))
        items.append(
            _notification_row_to_response(
                row,
                conv_name=clean_conv_name,
                conv_type=conv_type,
                sender_profile=sender_profile,
            )
        )
    return items


@router.patch(
    "/notifications/read-all",
    status_code=status.HTTP_200_OK,
    summary="Mark all unread chat @mention notifications as read for the caller",
)
def mark_all_chat_notifications_read(
    payload: Optional[MarkNotificationsReadRequest] = None,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    db = get_supabase_client()
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        query = (
            db.table("notifications")
            .update({"read_at": now_iso})
            .eq("user_id", str(user.id))
            .eq("event_type", "chat_mention")
            .is_("read_at", "null")
        )
        if payload and payload.workspace_id is not None:
            require_role(payload.workspace_id, WORKSPACE_ROLES, user)
            query = query.eq("workspace_id", str(payload.workspace_id))
        resp = query.execute()
        return {"updated": len(resp.data or [])}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("mark_all_chat_notifications_read error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to mark notifications as read",
        ) from exc


@router.patch(
    "/notifications/{notification_id}/read",
    status_code=status.HTTP_200_OK,
    summary="Mark a specific chat @mention notification as read",
)
def mark_chat_notification_read(
    notification_id: UUID,
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    db = get_supabase_client()
    notif_id_str = str(notification_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        existing = (
            db.table("notifications")
            .select("id, user_id, workspace_id, conversation_id, event_type, read_at")
            .eq("id", notif_id_str)
            .eq("user_id", str(user.id))
            .eq("event_type", "chat_mention")
            .execute()
        )
        if not existing.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Notification not found",
            )
        row = existing.data[0]
        if row.get("workspace_id"):
            require_role(UUID(str(row["workspace_id"])), WORKSPACE_ROLES, user)
        if row.get("conversation_id"):
            _get_conversation_or_404(db, UUID(str(row["conversation_id"])), user.id)
        if row.get("read_at"):
            return {"id": notif_id_str, "read_at": str(row["read_at"])}

        upd_resp = (
            db.table("notifications")
            .update({"read_at": now_iso})
            .eq("id", notif_id_str)
            .eq("user_id", str(user.id))
            .execute()
        )
        if not upd_resp.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update notification read status",
            )
        return {"id": notif_id_str, "read_at": now_iso}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("mark_chat_notification_read error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update notification read status",
        ) from exc
