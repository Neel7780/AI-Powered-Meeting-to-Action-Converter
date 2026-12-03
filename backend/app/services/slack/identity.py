"""Workspace-scoped Slack member identity mapping (auto verified-email match + manual link codes)."""

import logging
import re
import secrets
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.core.supabase import get_supabase_client
from app.services.slack.client import (
    SlackApiError,
    SlackNotConnectedError,
    get_installation,
    get_installation_by_team,
    get_user_info,
    list_workspace_users,
    send_dm,
)
from app.services.slack.crypto import hash_secret

logger = logging.getLogger(__name__)

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
CODE_RE = re.compile(r"^[A-Z0-9]{6,12}$")


def _extract_slack_profile(member: dict[str, Any]) -> dict[str, str | None]:
    profile = member.get("profile") or {}
    display = (
        profile.get("display_name")
        or profile.get("real_name")
        or member.get("real_name")
        or member.get("name")
        or ""
    ).strip() or None
    username = (member.get("name") or "").strip() or None
    email = (profile.get("email") or "").strip().lower() or None
    return {
        "slack_user_id": str(member["id"]),
        "slack_username": username,
        "slack_display_name": display,
        "slack_email": email,
    }


def _eligible_slack_users_by_email(slack_users: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Return unique verified-email Slack users; ambiguous duplicate emails are excluded."""
    by_email: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for member in slack_users:
        if not member.get("id") or member.get("id") == "USLACKBOT":
            continue
        if member.get("deleted") or member.get("is_bot") or member.get("is_app_user"):
            continue
        # Require Slack-confirmed email assurance for automatic linking.
        if member.get("is_email_confirmed") is not True:
            continue
        email = ((member.get("profile") or {}).get("email") or "").strip().lower()
        if not email or "@" not in email:
            continue
        by_email[email].append(member)

    return {email: items[0] for email, items in by_email.items() if len(items) == 1}


def _upsert_member_mapping(
    workspace_id: str,
    user_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    db = get_supabase_client()
    existing = (
        db.table("slack_member_mappings")
        .select("id")
        .eq("workspace_id", workspace_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    row = {"workspace_id": workspace_id, "user_id": user_id, **payload}
    if existing:
        res = (
            db.table("slack_member_mappings")
            .update(row)
            .eq("workspace_id", workspace_id)
            .eq("user_id", user_id)
            .execute()
        )
    else:
        res = db.table("slack_member_mappings").insert(row).execute()
    return (res.data or [row])[0]


def auto_match_workspace_members(
    workspace_id: UUID | str,
    *,
    target_user_id: UUID | str | None = None,
    respect_unlinked: bool = True,
) -> dict[str, Any]:
    """Match workspace members to Slack users solely via unique verified email addresses."""
    ws_id = str(workspace_id)
    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        raise SlackNotConnectedError("Slack is not actively connected for this workspace.")
    team_id = installation["slack_team_id"]

    slack_users = list_workspace_users(ws_id)
    verified_by_email = _eligible_slack_users_by_email(slack_users)

    db = get_supabase_client()
    members_rows = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", ws_id)
        .execute()
        .data
        or []
    )
    member_ids = [str(r["user_id"]) for r in members_rows]
    if not member_ids:
        return {"matched": 0, "skipped": 0, "total_slack_users": len(slack_users)}

    profiles: list[dict[str, Any]] = []
    for offset in range(0, len(member_ids), 100):
        profiles.extend(
            db.table("profiles")
            .select("id, email, display_name")
            .in_("id", member_ids[offset:offset + 100])
            .execute()
            .data
            or []
        )

    ap_email_counts: dict[str, int] = defaultdict(int)
    profile_by_uid: dict[str, dict[str, Any]] = {}
    for prof in profiles:
        uid = str(prof["id"])
        profile_by_uid[uid] = prof
        em = (prof.get("email") or "").strip().lower()
        if em:
            ap_email_counts[em] += 1

    existing_rows = (
        db.table("slack_member_mappings")
        .select("*")
        .eq("workspace_id", ws_id)
        .execute()
        .data
        or []
    )
    mapping_by_uid = {str(r["user_id"]): r for r in existing_rows}
    taken_slack_ids = {
        str(r["slack_user_id"]): str(r["user_id"])
        for r in existing_rows
        if r.get("status") == "verified" and r.get("slack_user_id")
    }

    matched = 0
    skipped = 0
    candidate_uids = [str(target_user_id)] if target_user_id else member_ids
    now_iso = datetime.now(UTC).isoformat()

    for uid in candidate_uids:
        if uid not in profile_by_uid:
            skipped += 1
            continue
        current = mapping_by_uid.get(uid)
        if current:
            if current.get("status") == "verified":
                skipped += 1
                continue
            if respect_unlinked and current.get("status") == "unlinked":
                skipped += 1
                continue

        ap_email = (profile_by_uid[uid].get("email") or "").strip().lower()
        if not ap_email or ap_email_counts.get(ap_email, 0) != 1:
            skipped += 1
            continue

        slack_member = verified_by_email.get(ap_email)
        if not slack_member:
            skipped += 1
            continue

        s_uid = str(slack_member["id"])
        if s_uid in taken_slack_ids and taken_slack_ids[s_uid] != uid:
            skipped += 1
            continue

        extracted = _extract_slack_profile(slack_member)
        _upsert_member_mapping(
            ws_id,
            uid,
            {
                "slack_team_id": team_id,
                **extracted,
                "status": "verified",
                "match_source": "auto_email",
                "verified_at": now_iso,
            },
        )
        taken_slack_ids[s_uid] = uid
        matched += 1
        try:
            db.rpc("slack_audit", {
                "p_workspace_id": ws_id,
                "p_actor_id": uid,
                "p_action": "member_auto_matched",
                "p_target_id": uid,
                "p_details": {"slack_user_id": s_uid, "slack_team_id": team_id},
            }).execute()
        except Exception:
            pass

    return {"matched": matched, "skipped": skipped, "total_slack_users": len(slack_users)}


def start_manual_link(workspace_id: UUID | str, user_id: UUID | str) -> dict[str, Any]:
    ws_id = str(workspace_id)
    uid = str(user_id)
    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Slack must be connected to this workspace before linking your account.",
        )

    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    code_hash = hash_secret(code)
    db = get_supabase_client()
    expires_at = db.rpc(
        "slack_create_link_code",
        {
            "p_workspace_id": ws_id,
            "p_user_id": uid,
            "p_slack_team_id": installation["slack_team_id"],
            "p_code_hash": code_hash,
            "p_ttl_minutes": 10,
        },
    ).execute().data

    return {
        "code": code,
        "command": f"/actionpulse link {code}",
        "expires_at": str(expires_at),
        "workspace_id": ws_id,
        "slack_team_name": installation.get("slack_team_name") or "Slack Workspace",
    }


def complete_manual_link(
    slack_team_id: str,
    slack_user_id: str,
    raw_code: str,
) -> dict[str, Any]:
    code = (raw_code or "").strip().upper()
    if not CODE_RE.fullmatch(code):
        return {"ok": False, "error": "invalid_format", "message": "Invalid verification code format."}

    installation = get_installation_by_team(slack_team_id)
    if not installation:
        return {
            "ok": False,
            "error": "workspace_not_connected",
            "message": "This Slack workspace is not connected to an active ActionPulse workspace.",
        }

    db = get_supabase_client()
    res = db.rpc(
        "slack_consume_link_code",
        {
            "p_code_hash": hash_secret(code),
            "p_slack_team_id": slack_team_id,
            "p_slack_user_id": slack_user_id,
        },
    ).execute().data

    if not isinstance(res, dict) or not res.get("ok"):
        err = (res or {}).get("error", "invalid_or_expired")
        messages = {
            "invalid_or_expired": "Verification code is invalid or expired. Generate a new code in ActionPulse.",
            "not_a_member": "You are no longer an active member of that ActionPulse workspace.",
            "slack_user_already_linked": "This Slack account is already linked to another ActionPulse member.",
        }
        return {"ok": False, "error": err, "message": messages.get(err, "Could not link Slack account.")}

    ws_id = str(res["workspace_id"])
    uid = str(res["user_id"])

    slack_username = None
    slack_display_name = None
    slack_email = None
    try:
        info = get_user_info(ws_id, slack_user_id)
        if info:
            extracted = _extract_slack_profile(info)
            slack_username = extracted["slack_username"]
            slack_display_name = extracted["slack_display_name"]
            slack_email = extracted["slack_email"]
    except Exception as exc:
        logger.debug("Slack users.info enrichment skipped for %s: %s", slack_user_id, exc)

    now_iso = datetime.now(UTC).isoformat()
    _upsert_member_mapping(
        ws_id,
        uid,
        {
            "slack_team_id": slack_team_id,
            "slack_user_id": slack_user_id,
            "slack_username": slack_username,
            "slack_display_name": slack_display_name,
            "slack_email": slack_email,
            "status": "verified",
            "match_source": "manual_code",
            "verified_at": now_iso,
        },
    )
    try:
        db.rpc("slack_audit", {
            "p_workspace_id": ws_id,
            "p_actor_id": uid,
            "p_action": "member_linked",
            "p_target_id": uid,
            "p_details": {"slack_team_id": slack_team_id, "slack_user_id": slack_user_id},
        }).execute()
    except Exception:
        pass

    return {
        "ok": True,
        "workspace_id": ws_id,
        "user_id": uid,
        "slack_user_id": slack_user_id,
        "slack_display_name": slack_display_name or slack_username,
    }


def unlink_member(workspace_id: UUID | str, user_id: UUID | str) -> None:
    ws_id = str(workspace_id)
    uid = str(user_id)
    installation = get_installation(ws_id)
    team_id = installation["slack_team_id"] if installation else "unlinked"

    _upsert_member_mapping(
        ws_id,
        uid,
        {
            "slack_team_id": team_id,
            "slack_user_id": None,
            "slack_username": None,
            "slack_display_name": None,
            "slack_email": None,
            "status": "unlinked",
            "match_source": "unlinked",
            "verified_at": None,
        },
    )
    try:
        get_supabase_client().rpc("slack_audit", {
            "p_workspace_id": ws_id,
            "p_actor_id": uid,
            "p_action": "member_unlinked",
            "p_target_id": uid,
            "p_details": {},
        }).execute()
    except Exception:
        pass


def suggest_member_mapping(
    workspace_id: UUID | str,
    admin_user_id: UUID | str,
    target_user_id: UUID | str,
    slack_user_id: str,
) -> dict[str, Any]:
    """Allow admin to record a non-verified suggestion; member must still confirm via verification code."""
    ws_id = str(workspace_id)
    target_uid = str(target_user_id)
    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, "Slack is not connected for this workspace.")

    db = get_supabase_client()
    member_check = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", ws_id)
        .eq("user_id", target_uid)
        .execute()
        .data
        or []
    )
    if not member_check:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Target member not found in workspace.")

    existing = (
        db.table("slack_member_mappings")
        .select("status")
        .eq("workspace_id", ws_id)
        .eq("user_id", target_uid)
        .limit(1)
        .execute()
        .data
        or []
    )
    if existing and existing[0].get("status") == "verified":
        raise HTTPException(status.HTTP_409_CONFLICT, "Member already has a verified Slack link.")

    info = get_user_info(ws_id, slack_user_id.strip())
    if not info or info.get("deleted") or info.get("is_bot"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Selected Slack user is invalid or a bot.")
    extracted = _extract_slack_profile(info)
    saved = _upsert_member_mapping(
        ws_id,
        target_uid,
        {
            "slack_team_id": installation["slack_team_id"],
            **extracted,
            "status": "suggested",
            "match_source": "admin_suggested",
            "verified_at": None,
        },
    )
    return saved


def send_suggested_link_dm(workspace_id: UUID | str, user_id: UUID | str) -> dict[str, Any]:
    """Send a one-click Block Kit confirmation DM to a member's admin-suggested Slack account."""
    ws_id = str(workspace_id)
    uid = str(user_id)
    mapping = get_member_mapping(ws_id, uid)
    if not mapping or mapping.get("status") != "suggested" or not mapping.get("slack_user_id"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "No admin-suggested Slack account is pending confirmation for your profile.",
        )

    db = get_supabase_client()
    prof_rows = db.table("profiles").select("display_name, email").eq("id", uid).limit(1).execute().data or []
    ws_rows = db.table("workspaces").select("name").eq("id", ws_id).limit(1).execute().data or []
    prof = prof_rows[0] if prof_rows else {}
    ws_name = ws_rows[0]["name"] if ws_rows else "ActionPulse"
    requester = prof.get("display_name") or prof.get("email") or "A workspace member"
    requester_email = f" ({prof['email']})" if prof.get("email") else ""

    draft = start_manual_link(ws_id, uid)
    s_uid = str(mapping["slack_user_id"])
    fallback = f"Confirm linking your Slack account to {requester} in ActionPulse ({ws_name})."
    kit = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f":link: *{requester}*{requester_email} requested to link your Slack account "
                    f"(<@{s_uid}>) in ActionPulse workspace *{ws_name}*.\n"
                    "If you initiated this request, click *Confirm Link* below (valid for 10 minutes). "
                    "Otherwise, ignore this message."
                ),
            },
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Confirm Link"},
                    "style": "primary",
                    "action_id": "confirm_personal_link",
                    "value": draft["code"],
                }
            ],
        },
    ]
    try:
        send_dm(ws_id, s_uid, text=fallback, blocks=kit)
    except SlackApiError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not send Slack DM ({exc.error}).") from None

    return {
        "sent": True,
        "expires_at": draft["expires_at"],
        "command": draft["command"],
        "code": draft["code"],
    }


def get_member_mapping(workspace_id: UUID | str, user_id: UUID | str) -> dict[str, Any] | None:
    rows = (
        get_supabase_client()
        .table("slack_member_mappings")
        .select("*")
        .eq("workspace_id", str(workspace_id))
        .eq("user_id", str(user_id))
        .limit(1)
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def get_verified_slack_user_ids(workspace_id: UUID | str, user_ids: list[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    db = get_supabase_client()
    active_members = {
        str(r["user_id"])
        for r in (
            db.table("workspace_members")
            .select("user_id")
            .eq("workspace_id", str(workspace_id))
            .in_("user_id", user_ids)
            .execute()
            .data
            or []
        )
    }
    if not active_members:
        return {}
    rows = (
        db.table("slack_member_mappings")
        .select("user_id, slack_user_id, status")
        .eq("workspace_id", str(workspace_id))
        .in_("user_id", list(active_members))
        .eq("status", "verified")
        .execute()
        .data
        or []
    )
    return {
        str(r["user_id"]): str(r["slack_user_id"])
        for r in rows
        if r.get("slack_user_id")
    }


def resolve_actionpulse_user(slack_team_id: str, slack_user_id: str) -> tuple[str, str] | None:
    """Resolve verified (workspace_id, user_id) for an incoming Slack interaction/command."""
    installation = get_installation_by_team(slack_team_id)
    if not installation:
        return None
    ws_id = str(installation["workspace_id"])
    db = get_supabase_client()
    rows = (
        db.table("slack_member_mappings")
        .select("user_id")
        .eq("workspace_id", ws_id)
        .eq("slack_team_id", slack_team_id)
        .eq("slack_user_id", slack_user_id)
        .eq("status", "verified")
        .limit(1)
        .execute()
        .data
        or []
    )
    if not rows:
        return None
    uid = str(rows[0]["user_id"])
    member = (
        db.table("workspace_members")
        .select("user_id")
        .eq("workspace_id", ws_id)
        .eq("user_id", uid)
        .limit(1)
        .execute()
        .data
        or []
    )
    if not member:
        return None
    return ws_id, uid
