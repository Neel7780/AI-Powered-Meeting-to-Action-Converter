"""Multi-tenant Slack OAuth, workspace settings, personal linking, and Slack webhook endpoints."""

import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlencode
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from postgrest.exceptions import APIError

from app.core.config import settings
from app.core.deps import ADMIN_ROLES, DEV_USER_ID, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.schemas.slack import (
    SlackLinkStartResponse,
    SlackNotificationSettingsUpdate,
    SlackPersonalStatusResponse,
    SlackSuggestMemberRequest,
    SlackTestNotificationRequest,
)
from app.services.slack.client import (
    SlackApiError,
    SlackNotConnectedError,
    build_authorize_url,
    exchange_oauth_code,
    get_installation,
    list_workspace_users,
    revoke_bot_token_best_effort,
    sync_workspace_channels,
)
from app.services.slack.crypto import (
    encrypt_token,
    hash_secret,
    require_slack_configured,
    slack_is_configured,
    verify_slack_signature,
)
from app.services.slack.events import enqueue_outbox_event
from app.services.slack.identity import (
    auto_match_workspace_members,
    get_member_mapping,
    send_suggested_link_dm,
    start_manual_link,
    suggest_member_mapping,
    unlink_member,
)
from app.services.slack.interactions import (
    handle_blocker_action_sync,
    handle_slash_command,
    process_interaction_background,
    process_slack_event_background,
    record_event_receipt_once,
)
from app.services.slack.outbox_worker import get_workspace_slack_settings, process_slack_outbox

logger = logging.getLogger(__name__)

MAX_SLACK_WEBHOOK_BYTES = 1024 * 1024


def private_response(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter()


def integration_user(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.id == DEV_USER_ID:
        raise HTTPException(403, "Sign in with a real account to manage Slack connections.")
    return user


def _settings_redirect(params: dict[str, str]) -> RedirectResponse:
    url = f"{settings.APP_URL.rstrip('/')}/settings/slack?{urlencode(params)}"
    resp = RedirectResponse(url=url, status_code=status.HTTP_302_FOUND)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


async def _read_verified_slack_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_SLACK_WEBHOOK_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Slack request payload too large.")
    raw = bytes(body)
    verify_slack_signature(
        raw,
        request.headers.get("X-Slack-Request-Timestamp"),
        request.headers.get("X-Slack-Signature"),
    )
    return raw


# ------------------------------------------------------------------------------
# Workspace-level OAuth & Admin/Owner Settings
# ------------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/slack", dependencies=[Depends(private_response)])
def get_slack_workspace_overview(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    role = require_role(workspace_id, WORKSPACE_ROLES, user)
    ws_id = str(workspace_id)
    can_manage = role in ADMIN_ROLES
    configured = slack_is_configured()
    installation = get_installation(ws_id)
    safe_install = None
    if installation:
        safe_install = {
            "id": installation["id"],
            "slack_team_id": installation["slack_team_id"],
            "slack_team_name": installation["slack_team_name"],
            "bot_user_id": installation["bot_user_id"],
            "scopes": installation.get("scopes", ""),
            "status": installation["status"],
            "last_error": installation.get("last_error"),
            "last_verified_at": installation.get("last_verified_at"),
            "updated_at": installation.get("updated_at"),
            "token_rotation_enabled": bool(installation.get("encrypted_refresh_token")),
        }

    personal = get_member_mapping(ws_id, user.id)
    if not can_manage:
        return {
            "enabled": settings.SLACK_INTEGRATION_ENABLED,
            "configured": configured,
            "can_manage": False,
            "installation": safe_install,
            "personal_mapping": personal,
        }

    db = get_supabase_client()
    ws_settings = get_workspace_slack_settings(ws_id, db=db)
    channels = (
        db.table("slack_channel_mappings")
        .select("*")
        .eq("workspace_id", ws_id)
        .order("channel_name")
        .execute()
        .data
        or []
    )
    members_rows = (
        db.table("workspace_members")
        .select("user_id, role")
        .eq("workspace_id", ws_id)
        .order("user_id")
        .execute()
        .data
        or []
    )
    member_ids = [str(m["user_id"]) for m in members_rows]
    profiles = (
        db.table("profiles").select("id, display_name, email").in_("id", member_ids).execute().data
        if member_ids else []
    ) or []
    prof_by_id = {str(p["id"]): p for p in profiles}
    mappings = (
        db.table("slack_member_mappings")
        .select("*")
        .eq("workspace_id", ws_id)
        .execute()
        .data
        or []
    )
    map_by_id = {str(m["user_id"]): m for m in mappings}

    member_mappings = []
    for m in members_rows:
        uid = str(m["user_id"])
        prof = prof_by_id.get(uid, {})
        mapping = map_by_id.get(uid)
        member_mappings.append({
            "user_id": uid,
            "role": m["role"],
            "display_name": prof.get("display_name"),
            "email": prof.get("email"),
            "mapping": mapping,
        })

    history = (
        db.table("slack_delivery_history")
        .select("*")
        .eq("workspace_id", ws_id)
        .order("created_at", desc=True)
        .limit(40)
        .execute()
        .data
        or []
    )
    outbox_pending = (
        db.table("notification_outbox")
        .select("id, event_type, status, attempts, last_error, next_attempt_at, created_at")
        .eq("workspace_id", ws_id)
        .in_("status", ["pending", "failed", "permanently_failed"])
        .order("created_at", desc=True)
        .limit(20)
        .execute()
        .data
        or []
    )

    return {
        "enabled": settings.SLACK_INTEGRATION_ENABLED,
        "configured": configured,
        "can_manage": True,
        "installation": safe_install,
        "settings": ws_settings,
        "channels": channels,
        "member_mappings": member_mappings,
        "personal_mapping": personal,
        "delivery_history": history,
        "pending_outbox": outbox_pending,
    }


@router.post("/workspaces/{workspace_id}/slack/connect", dependencies=[Depends(private_response)])
def start_slack_oauth(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, str]:
    require_role(workspace_id, ADMIN_ROLES, user)
    require_slack_configured()
    state = secrets.token_urlsafe(32)
    db = get_supabase_client()
    try:
        db.rpc("slack_begin_oauth_state", {
            "p_workspace_id": str(workspace_id),
            "p_actor_id": str(user.id),
            "p_state_hash": hash_secret(state),
        }).execute()
    except APIError as exc:
        if str(exc.code) == "42501":
            raise HTTPException(403, "Only workspace owners or admins can connect Slack.") from None
        raise HTTPException(503, "Could not start Slack connection.") from None
    return {"url": build_authorize_url(state)}


@router.get("/slack/oauth/callback")
def slack_oauth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    db = get_supabase_client()
    if error:
        if state:
            try:
                db.rpc("slack_consume_oauth_state", {"p_state_hash": hash_secret(state)}).execute()
            except Exception:
                pass
        return _settings_redirect({"slack_error": error[:60]})

    if not code or not state:
        return _settings_redirect({"slack_error": "missing_oauth_parameters"})

    try:
        require_slack_configured()
        state_row = db.rpc("slack_consume_oauth_state", {"p_state_hash": hash_secret(state)}).execute().data
    except HTTPException as exc:
        return _settings_redirect({"slack_error": exc.detail[:100]})
    except APIError:
        return _settings_redirect({"slack_error": "permission_revoked"})

    if not isinstance(state_row, dict) or not state_row.get("workspace_id"):
        return _settings_redirect({"slack_error": "invalid_or_expired_state"})

    ws_id = str(state_row["workspace_id"])
    actor_id = str(state_row["user_id"])

    try:
        oauth_data = exchange_oauth_code(code)
    except HTTPException as exc:
        return _settings_redirect({"slack_error": exc.detail[:120], "workspace_id": ws_id})

    team = oauth_data.get("team") or {}
    team_id = str(team.get("id") or "").strip()
    team_name = str(team.get("name") or "Slack Workspace").strip()
    bot_token = str(oauth_data.get("access_token") or "").strip()
    bot_user_id = str(oauth_data.get("bot_user_id") or "").strip()
    if not team_id or not bot_token or not bot_user_id:
        return _settings_redirect({"slack_error": "incomplete_slack_token_response", "workspace_id": ws_id})

    refresh_token = str(oauth_data.get("refresh_token") or "").strip() or None
    expires_in = oauth_data.get("expires_in")
    expires_at = (
        (datetime.now(UTC) + timedelta(seconds=int(expires_in))).isoformat()
        if expires_in
        else None
    )

    try:
        db.rpc("slack_complete_installation", {
            "p_workspace_id": ws_id,
            "p_actor_id": actor_id,
            "p_slack_team_id": team_id,
            "p_slack_team_name": team_name,
            "p_slack_enterprise_id": ((oauth_data.get("enterprise") or {}).get("id")),
            "p_bot_user_id": bot_user_id,
            "p_app_id": oauth_data.get("app_id"),
            "p_scopes": str(oauth_data.get("scope") or ""),
            "p_encrypted_bot_token": encrypt_token(bot_token),
            "p_encrypted_refresh_token": encrypt_token(refresh_token) if refresh_token else None,
            "p_token_expires_at": expires_at,
            "p_authed_slack_user_id": ((oauth_data.get("authed_user") or {}).get("id")),
        }).execute()
    except APIError as exc:
        if str(exc.code) == "23505":
            return _settings_redirect({"slack_error": "slack_workspace_already_connected", "workspace_id": ws_id})
        if str(exc.code) == "42501":
            return _settings_redirect({"slack_error": "admin_permission_required", "workspace_id": ws_id})
        logger.warning("Failed to save Slack installation: %s", exc)
        return _settings_redirect({"slack_error": "database_save_failed", "workspace_id": ws_id})

    try:
        sync_workspace_channels(ws_id)
        auto_match_workspace_members(ws_id)
    except Exception as exc:
        logger.warning("Initial Slack channel/member sync incomplete for %s: %s", ws_id, exc)

    return _settings_redirect({
        "slack_connected": "1",
        "workspace_id": ws_id,
        "team_name": team_name[:80],
    })


@router.delete("/workspaces/{workspace_id}/slack/connection", dependencies=[Depends(private_response)])
def disconnect_slack(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    ws_id = str(workspace_id)
    installation = get_installation(ws_id)
    if not installation:
        raise HTTPException(404, "Slack is not connected to this workspace.")

    revoke_bot_token_best_effort(ws_id)
    db = get_supabase_client()
    db.table("slack_installations").update({
        "status": "disconnected",
        "encrypted_bot_token": "",
        "encrypted_refresh_token": None,
        "token_expires_at": None,
        "last_error": None,
    }).eq("workspace_id", ws_id).execute()
    db.table("slack_link_codes").delete().eq("workspace_id", ws_id).execute()
    try:
        db.rpc("slack_audit", {
            "p_workspace_id": ws_id,
            "p_actor_id": str(user.id),
            "p_action": "disconnected",
            "p_target_id": installation["id"],
            "p_details": {"slack_team_id": installation["slack_team_id"]},
        }).execute()
    except Exception:
        pass
    return {"disconnected": True}


@router.post("/workspaces/{workspace_id}/slack/channels/sync", dependencies=[Depends(private_response)])
def sync_channels_endpoint(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    try:
        channels = sync_workspace_channels(workspace_id)
    except SlackNotConnectedError as exc:
        raise HTTPException(409, str(exc)) from None
    except SlackApiError as exc:
        raise HTTPException(502, f"Slack channel sync failed ({exc.error}).") from None
    return {"channels": channels, "count": len(channels)}


@router.get("/workspaces/{workspace_id}/slack/users", dependencies=[Depends(private_response)])
def list_slack_users_for_admin(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    try:
        raw_users = list_workspace_users(workspace_id)
    except SlackNotConnectedError as exc:
        raise HTTPException(409, str(exc)) from None
    except SlackApiError as exc:
        raise HTTPException(502, f"Could not load Slack users ({exc.error}).") from None

    filtered = []
    for u in raw_users:
        if u.get("deleted") or u.get("is_bot") or u.get("is_app_user") or u.get("id") == "USLACKBOT":
            continue
        prof = u.get("profile") or {}
        filtered.append({
            "slack_user_id": u["id"],
            "username": u.get("name"),
            "display_name": prof.get("display_name") or prof.get("real_name") or u.get("real_name") or u.get("name"),
            "email": prof.get("email"),
            "is_email_confirmed": bool(u.get("is_email_confirmed")),
        })
    return {"users": filtered}


@router.post("/workspaces/{workspace_id}/slack/members/auto-match", dependencies=[Depends(private_response)])
def trigger_auto_match(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    try:
        return auto_match_workspace_members(workspace_id, respect_unlinked=True)
    except SlackNotConnectedError as exc:
        raise HTTPException(409, str(exc)) from None
    except SlackApiError as exc:
        raise HTTPException(502, f"Slack member discovery failed ({exc.error}).") from None


@router.post(
    "/workspaces/{workspace_id}/slack/members/{member_id}/suggest",
    dependencies=[Depends(private_response)],
)
def admin_suggest_member(
    workspace_id: UUID,
    member_id: UUID,
    payload: SlackSuggestMemberRequest,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    return suggest_member_mapping(workspace_id, user.id, member_id, payload.slack_user_id)


@router.put("/workspaces/{workspace_id}/slack/settings", dependencies=[Depends(private_response)])
def update_slack_settings(
    workspace_id: UUID,
    payload: SlackNotificationSettingsUpdate,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    ws_id = str(workspace_id)
    db = get_supabase_client()

    # Validate selected channels belong to this workspace if channel list has been synced.
    synced = {
        r["channel_id"]: r
        for r in (
            db.table("slack_channel_mappings")
            .select("channel_id, channel_name, is_archived")
            .eq("workspace_id", ws_id)
            .execute()
            .data
            or []
        )
    }
    chosen_ids = [payload.default_channel_id, *payload.event_channels.values()]
    for cid in chosen_ids:
        if cid and synced and cid not in synced:
            raise HTTPException(422, f"Channel '{cid}' does not belong to this workspace's connected Slack team.")
        if cid and cid in synced and synced[cid].get("is_archived"):
            raise HTTPException(422, f"Channel '{cid}' is archived in Slack.")

    resolved_default_name = payload.default_channel_name
    if payload.default_channel_id and payload.default_channel_id in synced:
        resolved_default_name = synced[payload.default_channel_id]["channel_name"]

    clean_event_channels = {k: v for k, v in payload.event_channels.items() if v}
    record = {
        "workspace_id": ws_id,
        "default_channel_id": payload.default_channel_id or None,
        "default_channel_name": resolved_default_name,
        "event_channels": clean_event_channels,
        "enabled_events": payload.enabled_events,
        "event_destinations": payload.event_destinations,
        "use_meeting_threads": payload.use_meeting_threads,
        "allow_agent_slack_posts": payload.allow_agent_slack_posts,
        "daily_digest_enabled": payload.daily_digest_enabled,
        "daily_digest_hour_utc": payload.daily_digest_hour_utc,
    }
    existing = (
        db.table("slack_notification_settings")
        .select("workspace_id")
        .eq("workspace_id", ws_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    if existing:
        db.table("slack_notification_settings").update(record).eq("workspace_id", ws_id).execute()
    else:
        db.table("slack_notification_settings").insert(record).execute()

    try:
        db.rpc("slack_audit", {
            "p_workspace_id": ws_id,
            "p_actor_id": str(user.id),
            "p_action": "settings_updated",
            "p_target_id": None,
            "p_details": {"default_channel_id": record["default_channel_id"]},
        }).execute()
    except Exception:
        pass
    return get_workspace_slack_settings(ws_id, db=db)


@router.post("/workspaces/{workspace_id}/slack/test", dependencies=[Depends(private_response)])
def send_test_notification(
    workspace_id: UUID,
    payload: SlackTestNotificationRequest | None = None,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, ADMIN_ROLES, user)
    ws_id = str(workspace_id)
    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        raise HTTPException(409, "Slack is not actively connected for this workspace.")
    ws_settings = get_workspace_slack_settings(ws_id)
    channel_id = (payload.channel_id if payload else None) or ws_settings.get("default_channel_id")
    if not channel_id:
        raise HTTPException(422, "Select a default or target Slack channel before sending a test notification.")

    key = f"slack_test:{ws_id}:{secrets.token_hex(8)}"
    enqueue_outbox_event(
        ws_id,
        "slack_test",
        entity_type="workspace",
        entity_id=ws_id,
        actor_user_id=user.id,
        target_channel_id=channel_id,
        payload={"channel_id": channel_id},
        idempotency_key=key,
    )
    stats = process_slack_outbox(workspace_id=ws_id, limit=10)
    if stats.get("failed"):
        raise HTTPException(
            502,
            "Slack test notification failed. Check bot membership in the selected channel and delivery history.",
        )
    return {"sent": stats.get("sent", 0) > 0, "channel_id": channel_id}


@router.post("/workspaces/{workspace_id}/slack/outbox/flush", dependencies=[Depends(private_response)])
def flush_workspace_outbox(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, int]:
    require_role(workspace_id, ADMIN_ROLES, user)
    return process_slack_outbox(workspace_id=workspace_id, limit=50)


# ------------------------------------------------------------------------------
# Personal Member Slack Identity Linking (All Workspace Members)
# ------------------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/slack/me",
    response_model=SlackPersonalStatusResponse,
    dependencies=[Depends(private_response)],
)
def get_my_slack_link(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> SlackPersonalStatusResponse:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    ws_id = str(workspace_id)
    configured = slack_is_configured()
    installation = get_installation(ws_id)
    ws_connected = bool(installation and installation.get("status") == "active")
    mapping = get_member_mapping(ws_id, user.id)
    if not mapping and ws_connected:
        # Opportunistically check verified-email match on first visit if not explicitly unlinked
        try:
            auto_match_workspace_members(ws_id, target_user_id=user.id, respect_unlinked=True)
            mapping = get_member_mapping(ws_id, user.id)
        except Exception:
            pass

    return SlackPersonalStatusResponse(
        configured=configured,
        workspace_connected=ws_connected,
        slack_team_id=installation.get("slack_team_id") if installation else None,
        slack_team_name=installation.get("slack_team_name") if installation else None,
        status=(mapping.get("status") if mapping else "none"),
        slack_user_id=mapping.get("slack_user_id") if mapping else None,
        slack_username=mapping.get("slack_username") if mapping else None,
        slack_display_name=mapping.get("slack_display_name") if mapping else None,
        slack_email=mapping.get("slack_email") if mapping else None,
        match_source=mapping.get("match_source") if mapping else None,
        verified_at=str(mapping["verified_at"]) if mapping and mapping.get("verified_at") else None,
    )


@router.post(
    "/workspaces/{workspace_id}/slack/link/start",
    response_model=SlackLinkStartResponse,
    dependencies=[Depends(private_response)],
)
def start_my_slack_link(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> SlackLinkStartResponse:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    res = start_manual_link(workspace_id, user.id)
    return SlackLinkStartResponse(**res)


@router.post("/workspaces/{workspace_id}/slack/link/send-dm", dependencies=[Depends(private_response)])
def send_my_suggested_link_dm(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    return send_suggested_link_dm(workspace_id, user.id)


@router.post("/workspaces/{workspace_id}/slack/me/auto-match", dependencies=[Depends(private_response)])
def retry_my_email_match(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, Any]:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    try:
        return auto_match_workspace_members(workspace_id, target_user_id=user.id, respect_unlinked=False)
    except SlackNotConnectedError as exc:
        raise HTTPException(409, str(exc)) from None


@router.delete("/workspaces/{workspace_id}/slack/me", dependencies=[Depends(private_response)])
def unlink_my_slack_account(
    workspace_id: UUID,
    user: CurrentUser = Depends(integration_user),
) -> dict[str, bool]:
    require_role(workspace_id, WORKSPACE_ROLES, user)
    unlink_member(workspace_id, user.id)
    return {"unlinked": True}


# ------------------------------------------------------------------------------
# Signed Slack HTTP Endpoints (Slash Commands, Interactivity, Events API)
# ------------------------------------------------------------------------------


@router.post("/slack/commands")
async def slack_commands_webhook(request: Request) -> dict[str, Any]:
    raw = await _read_verified_slack_body(request)
    parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
    form_data = {k: (v[0] if v else "") for k, v in parsed.items()}
    return handle_slash_command(form_data)


@router.post("/slack/interactions")
async def slack_interactions_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    raw = await _read_verified_slack_body(request)
    parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
    raw_payload = (parsed.get("payload") or [""])[0]
    try:
        payload = json.loads(raw_payload)
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Malformed Slack interaction payload.") from None

    actions = payload.get("actions") or []
    action_id = str((actions[0] or {}).get("action_id") or "") if actions else ""
    if payload.get("type") == "block_actions" and action_id == "report_blocker":
        handle_blocker_action_sync(payload)
        return {}

    background_tasks.add_task(process_interaction_background, payload)
    return {}


@router.post("/slack/events")
async def slack_events_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict[str, Any]:
    raw = await _read_verified_slack_body(request)
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Malformed Slack event payload.") from None

    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge", "")}

    team_id = str(payload.get("team_id") or "")
    event_id = str(payload.get("event_id") or "") or None
    event_type = str((payload.get("event") or {}).get("type") or "")
    if not record_event_receipt_once(event_id, team_id, event_type):
        return {"ok": True, "duplicate": True}

    background_tasks.add_task(process_slack_event_background, payload)
    return {"ok": True}
