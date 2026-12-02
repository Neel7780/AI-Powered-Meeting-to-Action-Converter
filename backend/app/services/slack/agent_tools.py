"""Permission-aware Slack tools and human-confirmed drafts for GitHub Agent & Workspace Copilot."""

import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.core.deps import ORGANISER_ROLES
from app.core.supabase import get_supabase_client
from app.schemas.chat import ChatResponse, SlackDraft
from app.services.slack import blocks
from app.services.slack.client import SlackApiError, get_installation, post_message, send_dm
from app.services.slack.identity import get_verified_slack_user_ids
from app.services.slack.outbox_worker import _record_delivery, get_workspace_slack_settings

logger = logging.getLogger(__name__)

SLACK_AGENT_TOOL_NAMES = {
    "slack_list_allowed_channels",
    "slack_get_linked_member",
    "slack_draft_message",
    "slack_send_message",
    "slack_notify_member",
    "slack_publish_report",
}


class _NoArgs(BaseModel):
    pass


class _MemberLookupArgs(BaseModel):
    query: str = Field(min_length=1, max_length=120, description="Member display name, email, or ActionPulse user UUID")


class _DraftMessageArgs(BaseModel):
    destination: str = Field(
        min_length=1, max_length=120, description="Slack channel ID, #channel-name, or member name"
    )
    title: str | None = Field(default=None, max_length=160, description="Optional concise report heading")
    body: str = Field(min_length=1, max_length=3500, description="Draft Slack message content in markdown")


class _SendChannelMessageArgs(BaseModel):
    channel: str = Field(
        min_length=1, max_length=120, description="Allowed Slack channel ID (e.g. C123) or #channel-name"
    )
    body: str = Field(min_length=1, max_length=3500, description="Message body to propose for confirmation")


class _NotifyMemberArgs(BaseModel):
    member: str = Field(min_length=1, max_length=120, description="Workspace member user UUID, email, or display name")
    body: str = Field(min_length=1, max_length=3500, description="Direct message text to propose for confirmation")


class _PublishReportArgs(BaseModel):
    channel: str = Field(min_length=1, max_length=120, description="Allowed Slack channel ID or #channel-name")
    title: str = Field(min_length=1, max_length=160, description="Report title")
    body: str = Field(min_length=1, max_length=3500, description="Accurate grounded report summary")


def _noop_tool(**_kwargs: Any) -> str:
    return ""


def _caller_role(db: Any, workspace_id: str, user_id: str) -> str | None:
    rows = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", workspace_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    return str(rows[0]["role"]) if rows else None


def _can_disclose_to_channel(
    db: Any,
    workspace_id: str,
    user_id: str,
    *,
    is_github_context: bool,
) -> tuple[bool, str | None]:
    ws_settings = get_workspace_slack_settings(workspace_id, db=db)
    if not ws_settings.get("allow_agent_slack_posts", True):
        return False, "Workspace administrators have disabled AI-initiated Slack posts."
    role = _caller_role(db, workspace_id, user_id)
    if not role:
        return False, "You are not a member of this workspace."
    if is_github_context and role not in ORGANISER_ROLES:
        return (
            False,
            "Disclosing repository contents to Slack channels requires organiser, admin, or owner role.",
        )
    return True, None


def allowed_channels_for_workspace(workspace_id: UUID | str, db: Any | None = None) -> list[dict[str, Any]]:
    client = db or get_supabase_client()
    installation = get_installation(workspace_id)
    if not installation or installation.get("status") != "active":
        return []
    rows = (
        client.table("slack_channel_mappings")
        .select("channel_id, channel_name, is_private, is_member, is_archived")
        .eq("workspace_id", str(workspace_id))
        .eq("is_archived", False)
        .eq("is_member", True)
        .order("channel_name")
        .execute()
        .data
        or []
    )
    return [r for r in rows if isinstance(r, dict) and not r.get("is_archived") and r.get("is_member")]


def build_slack_agent_tools(
    workspace_id: UUID | str,
    user_id: UUID | str,
    *,
    is_github_context: bool = False,
) -> list[StructuredTool]:
    """Return typed Slack tools only when workspace has an active Slack installation."""
    ws_id = str(workspace_id)
    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        return []
    ws_settings = get_workspace_slack_settings(ws_id)
    if not ws_settings.get("allow_agent_slack_posts", True):
        return []

    tools: list[StructuredTool] = [
        StructuredTool.from_function(
            func=_noop_tool,
            name="slack_list_allowed_channels",
            description=(
                "List Slack channels in this workspace where the ActionPulse bot is a member and permitted to post."
            ),
            args_schema=_NoArgs,
        ),
        StructuredTool.from_function(
            func=_noop_tool,
            name="slack_get_linked_member",
            description="Check whether a workspace member has a verified Slack identity link for mentions or DMs.",
            args_schema=_MemberLookupArgs,
        ),
        StructuredTool.from_function(
            func=_noop_tool,
            name="slack_draft_message",
            description="Format a preview Slack message or report without sending it.",
            args_schema=_DraftMessageArgs,
        ),
        StructuredTool.from_function(
            func=_noop_tool,
            name="slack_notify_member",
            description=(
                "Propose a direct Slack message to a verified workspace member "
                "(requires user confirmation before sending)."
            ),
            args_schema=_NotifyMemberArgs,
        ),
    ]

    db = get_supabase_client()
    allowed_channel_post, _ = _can_disclose_to_channel(
        db, ws_id, str(user_id), is_github_context=is_github_context
    )
    if allowed_channel_post:
        tools.extend([
            StructuredTool.from_function(
                func=_noop_tool,
                name="slack_send_message",
                description=(
                    "Propose sending a message to an allowed workspace Slack channel (requires user confirmation)."
                ),
                args_schema=_SendChannelMessageArgs,
            ),
            StructuredTool.from_function(
                func=_noop_tool,
                name="slack_publish_report",
                description=(
                    "Propose publishing a grounded report to an allowed workspace Slack channel "
                    "(requires user confirmation)."
                ),
                args_schema=_PublishReportArgs,
            ),
        ])
    return tools


def _resolve_allowed_channel(db: Any, workspace_id: str, raw_channel: str) -> dict[str, Any] | None:
    target = (raw_channel or "").strip().lstrip("#").lower()
    if not target:
        return None
    channels = allowed_channels_for_workspace(workspace_id, db=db)
    for ch in channels:
        if ch["channel_id"].lower() == target or ch["channel_name"].lower() == target:
            return ch
    # Check default channel mapping if "default" requested
    if target in {"default", "general"}:
        ws_settings = get_workspace_slack_settings(workspace_id, db=db)
        def_id = ws_settings.get("default_channel_id")
        if def_id:
            for ch in channels:
                if ch["channel_id"] == def_id:
                    return ch
    return None


def _resolve_workspace_member(db: Any, workspace_id: str, query: str) -> dict[str, Any] | None:
    needle = (query or "").strip().lower()
    if not needle:
        return None
    wm_rows = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", workspace_id)
        .execute()
        .data
        or []
    )
    member_ids = [str(r["user_id"]) for r in wm_rows if r.get("user_id")]
    if not member_ids:
        return None
    profiles = (
        db.table("profiles")
        .select("id, display_name, email")
        .in_("id", member_ids)
        .execute()
        .data
        or []
    )
    matches = []
    for p in profiles:
        uid = str(p["id"])
        name = (p.get("display_name") or "").strip().lower()
        email = (p.get("email") or "").strip().lower()
        if uid.lower() == needle or email == needle or name == needle or (needle in name and len(needle) >= 2):
            matches.append(p)
    if len(matches) != 1:
        return None
    prof = matches[0]
    uid = str(prof["id"])
    slack_map = get_verified_slack_user_ids(workspace_id, [uid])
    return {
        "user_id": uid,
        "display_name": prof.get("display_name") or prof.get("email") or uid,
        "slack_user_id": slack_map.get(uid),
    }


def _save_slack_draft(
    db: Any,
    *,
    workspace_id: str,
    user_id: str,
    action: str,
    channel_id: str | None = None,
    channel_name: str | None = None,
    target_user_id: str | None = None,
    target_label: str | None = None,
    title: str | None = None,
    body: str,
    repository_id: int | None = None,
    task_id: UUID | None = None,
) -> ChatResponse:
    rows = db.table("slack_chat_drafts").insert({
        "workspace_id": workspace_id,
        "user_id": user_id,
        "action": action,
        "channel_id": channel_id,
        "channel_name": channel_name,
        "target_user_id": target_user_id,
        "target_label": target_label,
        "title": title[:160] if title else None,
        "body": body.strip()[:4000],
        "repository_id": repository_id,
        "task_id": str(task_id) if task_id else None,
    }).execute().data or []
    draft_row = rows[0]
    draft = SlackDraft(
        id=draft_row["id"],
        action=action,
        channel_id=channel_id,
        channel_name=channel_name,
        target_user_id=UUID(target_user_id) if target_user_id else None,
        target_label=target_label,
        title=title,
        body=body.strip()[:4000],
        repository_id=repository_id,
        task_id=task_id,
    )
    dest_desc = f"#{channel_name}" if channel_name else (target_label or "Slack")
    return ChatResponse(
        answer=f"Review the proposed Slack message for **{dest_desc}** below. Confirm to publish through ActionPulse.",
        slack_draft=draft,
    )


def execute_slack_agent_tool(
    tool_name: str,
    args: dict[str, Any],
    *,
    workspace_id: UUID,
    user_id: UUID,
    repository_id: int | None = None,
    task_id: UUID | None = None,
    is_github_context: bool = False,
) -> str | ChatResponse:
    """Execute read-only Slack tools or create confirmation-gated Slack drafts."""
    ws_id = str(workspace_id)
    uid = str(user_id)
    db = get_supabase_client()

    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        return "Slack is not actively connected for this workspace."

    if tool_name == "slack_list_allowed_channels":
        channels = allowed_channels_for_workspace(ws_id, db=db)
        if not channels:
            return (
                "No Slack channels are available where the ActionPulse bot is a member. "
                "Ask an admin to invite the bot and sync channels."
            )
        lines = ["Allowed Slack channels (bot is a member):"]
        for ch in channels[:30]:
            vis = "private" if ch.get("is_private") else "public"
            lines.append(f"- #{ch['channel_name']} (id={ch['channel_id']}, {vis})")
        return "\n".join(lines)

    if tool_name == "slack_get_linked_member":
        q = str(args.get("query") or "")
        member = _resolve_workspace_member(db, ws_id, q)
        if not member:
            return f"No unique workspace member matched '{q}'."
        if not member.get("slack_user_id"):
            return (
                f"Member '{member['display_name']}' is in the workspace "
                "but has not linked a verified Slack identity."
            )
        return f"Member '{member['display_name']}' is verified and linked in Slack (can be notified via DM)."

    if tool_name == "slack_draft_message":
        dest = str(args.get("destination") or "")
        title = str(args.get("title") or "").strip() or None
        body = str(args.get("body") or "").strip()
        if not body:
            return "Provide non-empty body text for slack_draft_message."
        preview = f"*{blocks.mrkdwn_escape(title)}*\n\n{body}" if title else body
        return f"Draft preview for `{dest}`:\n\n{preview}"

    if tool_name == "slack_notify_member":
        member_q = str(args.get("member") or "")
        body = str(args.get("body") or "").strip()
        if not body:
            return "Message body cannot be empty."
        member = _resolve_workspace_member(db, ws_id, member_q)
        if not member:
            return f"Could not uniquely identify workspace member '{member_q}'."
        if not member.get("slack_user_id"):
            return f"Member '{member['display_name']}' has not linked their Slack account yet."
        return _save_slack_draft(
            db,
            workspace_id=ws_id,
            user_id=uid,
            action="notify_member",
            target_user_id=member["user_id"],
            target_label=member["display_name"],
            body=body,
            repository_id=repository_id,
            task_id=task_id,
        )

    # Channel posts: slack_send_message / slack_publish_report
    allowed_post, deny_reason = _can_disclose_to_channel(
        db, ws_id, uid, is_github_context=is_github_context
    )
    if not allowed_post:
        return f"Permission denied: {deny_reason}"

    raw_channel = str(args.get("channel") or "")
    ch = _resolve_allowed_channel(db, ws_id, raw_channel)
    if not ch:
        return (
            f"Channel '{raw_channel}' is not in the workspace's allowed channel list "
            "or the ActionPulse bot is not a member."
        )
    body = str(args.get("body") or "").strip()
    title = str(args.get("title") or "").strip() or None if tool_name == "slack_publish_report" else None
    if not body:
        return "Message body cannot be empty."

    return _save_slack_draft(
        db,
        workspace_id=ws_id,
        user_id=uid,
        action="publish_report" if tool_name == "slack_publish_report" else "send_message",
        channel_id=ch["channel_id"],
        channel_name=ch["channel_name"],
        title=title,
        body=body,
        repository_id=repository_id,
        task_id=task_id,
    )


def confirm_slack_draft(workspace_id: UUID, user_id: UUID, draft_id: UUID) -> ChatResponse:
    """Atomically claim and execute a human-confirmed Slack draft."""
    ws_id = str(workspace_id)
    uid = str(user_id)
    db = get_supabase_client()

    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        raise HTTPException(409, "Slack is not actively connected for this workspace.")
    team_id = installation["slack_team_id"]

    draft: dict[str, Any] | None = None
    try:
        draft = db.rpc("slack_claim_chat_draft", {
            "p_workspace_id": ws_id,
            "p_actor_id": uid,
            "p_draft_id": str(draft_id),
        }).execute().data
    except Exception:
        rows = (
            db.table("slack_chat_drafts")
            .select("*")
            .eq("id", str(draft_id))
            .eq("workspace_id", ws_id)
            .eq("user_id", uid)
            .limit(1)
            .execute()
            .data
            or []
        )
        if rows:
            db.table("slack_chat_drafts").delete().eq("id", str(draft_id)).execute()
            draft = rows[0]

    if not draft:
        raise HTTPException(409, "This Slack draft has expired or was already used.")

    action = draft["action"]
    body = str(draft["body"])
    title = draft.get("title")
    formatted = f"*{blocks.mrkdwn_escape(title)}*\n\n{body}" if title else body
    kit = [{"type": "section", "text": {"type": "mrkdwn", "text": formatted[:2900]}}]

    if action == "notify_member":
        target_uid = str(draft.get("target_user_id") or "")
        slack_map = get_verified_slack_user_ids(ws_id, [target_uid])
        s_uid = slack_map.get(target_uid)
        if not s_uid:
            raise HTTPException(409, "Target member is no longer verified in Slack.")
        try:
            res = send_dm(ws_id, s_uid, text=formatted, blocks=kit)
        except SlackApiError as exc:
            _record_delivery(
                db,
                outbox_id=None,
                workspace_id=ws_id,
                slack_team_id=team_id,
                event_type="agent_report",
                destination_type="dm",
                destination_id=s_uid,
                status="failed",
                error_code=exc.error,
                error_message=str(exc),
                http_status=exc.status_code,
            )
            raise HTTPException(502, f"Slack DM failed: {exc.error}") from None

        _record_delivery(
            db,
            outbox_id=None,
            workspace_id=ws_id,
            slack_team_id=team_id,
            event_type="agent_report",
            destination_type="dm",
            destination_id=s_uid,
            message_ts=res.get("ts"),
            status="sent",
        )
        answer = f"Sent Slack DM to **{draft.get('target_label') or 'member'}**."
    else:
        allowed_post, deny_reason = _can_disclose_to_channel(
            db, ws_id, uid, is_github_context=bool(draft.get("repository_id"))
        )
        if not allowed_post:
            raise HTTPException(403, deny_reason or "Slack channel posting is not permitted.")
        ch_id = str(draft.get("channel_id") or "")
        ch = _resolve_allowed_channel(db, ws_id, ch_id)
        if not ch:
            raise HTTPException(409, "Target Slack channel is no longer allowed or bot is not a member.")
        try:
            res = post_message(ws_id, ch_id, text=formatted, blocks=kit)
        except SlackApiError as exc:
            _record_delivery(
                db,
                outbox_id=None,
                workspace_id=ws_id,
                slack_team_id=team_id,
                event_type="agent_report",
                destination_type="channel",
                destination_id=ch_id,
                status="failed",
                error_code=exc.error,
                error_message=str(exc),
                http_status=exc.status_code,
            )
            raise HTTPException(502, f"Slack message failed: {exc.error}") from None

        _record_delivery(
            db,
            outbox_id=None,
            workspace_id=ws_id,
            slack_team_id=team_id,
            event_type="agent_report",
            destination_type="channel",
            destination_id=ch_id,
            message_ts=res.get("ts"),
            status="sent",
        )
        answer = f"Published to Slack channel **#{ch['channel_name']}**."

    if draft.get("task_id"):
        try:
            (
                db.table("tasks")
                .update({"slack_delivery_status": "sent"})
                .eq("id", str(draft["task_id"]))
                .eq("workspace_id", ws_id)
                .execute()
            )
        except Exception:
            pass

    try:
        db.rpc("slack_audit", {
            "p_workspace_id": ws_id,
            "p_actor_id": uid,
            "p_action": "agent_message_sent",
            "p_target_id": str(draft["id"]),
            "p_details": {"action": action, "channel_id": draft.get("channel_id")},
        }).execute()
    except Exception:
        pass

    return ChatResponse(answer=answer)
