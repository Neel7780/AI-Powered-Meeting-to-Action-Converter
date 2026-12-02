"""Slack OAuth v2 and Web API client (httpx, multi-tenant bot tokens, Fernet-encrypted)."""

import logging
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlparse
from uuid import UUID

import httpx
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.services.slack.crypto import decrypt_token, encrypt_token, require_slack_configured

logger = logging.getLogger(__name__)

SLACK_AUTHORIZE_URL = "https://slack.com/oauth/v2/authorize"
SLACK_API_BASE = "https://slack.com/api"
REVOKED_ERRORS = {"token_revoked", "invalid_auth", "account_inactive", "not_authed"}
PERMANENT_DELIVERY_ERRORS = {
    "channel_not_found",
    "not_in_channel",
    "is_archived",
    "msg_too_long",
    "cannot_dm_bot",
    "user_not_found",
    "invalid_blocks",
    "missing_scope",
    "restricted_action",
}


class SlackApiError(Exception):
    def __init__(
        self,
        error: str,
        *,
        status_code: int = 200,
        retry_after: int | None = None,
        permanent: bool = False,
    ):
        super().__init__(error)
        self.error = error
        self.status_code = status_code
        self.retry_after = retry_after
        self.permanent = permanent


class SlackTokenRevokedError(SlackApiError):
    def __init__(self, error: str = "token_revoked"):
        super().__init__(error, status_code=401, permanent=True)


class SlackRateLimitError(SlackApiError):
    def __init__(self, retry_after: int = 30):
        super().__init__("ratelimited", status_code=429, retry_after=retry_after, permanent=False)


class SlackNotConnectedError(Exception):
    pass


class StaleSlackInstallationError(Exception):
    pass


delivery_installation: ContextVar[tuple[str, str, int | None] | None] = ContextVar(
    "slack_delivery_installation", default=None
)


def build_authorize_url(state: str) -> str:
    require_slack_configured()
    params = {
        "client_id": settings.SLACK_CLIENT_ID.strip(),
        "scope": settings.SLACK_BOT_SCOPES.strip(),
        "redirect_uri": settings.SLACK_REDIRECT_URI.strip(),
        "state": state,
    }
    return f"{SLACK_AUTHORIZE_URL}?{urlencode(params)}"


def exchange_oauth_code(code: str) -> dict[str, Any]:
    require_slack_configured()
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            resp = client.post(
                f"{SLACK_API_BASE}/oauth.v2.access",
                data={
                    "client_id": settings.SLACK_CLIENT_ID.strip(),
                    "client_secret": settings.SLACK_CLIENT_SECRET.strip(),
                    "code": code,
                    "redirect_uri": settings.SLACK_REDIRECT_URI.strip(),
                },
            )
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Slack OAuth code exchange HTTP failure: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not reach Slack to verify authorization.",
        ) from None

    if resp.status_code != 200 or not data.get("ok"):
        err = str(data.get("error") or f"http_{resp.status_code}")
        logger.warning("Slack OAuth code exchange rejected: %s", err)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Slack authorization failed ({err}). Please try connecting again.",
        )
    return data


def _mark_installation_revoked(installation: dict[str, Any], error_code: str) -> None:
    workspace_id = str(installation["workspace_id"])
    try:
        db = get_supabase_client()
        result = db.table("slack_installations").update({
            "status": "revoked",
            "encrypted_bot_token": "",
            "encrypted_refresh_token": None,
            "last_error": error_code[:200],
            "updated_at": datetime.now(UTC).isoformat(),
        }).eq("workspace_id", workspace_id).eq("generation", installation["generation"]).eq(
            "status", "active"
        ).execute()
        if not result.data:
            return
        try:
            db.rpc("slack_audit", {
                "p_workspace_id": workspace_id,
                "p_actor_id": None,
                "p_action": "token_revoked",
                "p_target_id": None,
                "p_details": {"error": error_code},
            }).execute()
        except Exception:
            pass
    except Exception as exc:
        logger.warning("Failed to record revoked Slack installation for %s: %s", workspace_id, exc)


def get_installation(workspace_id: UUID | str) -> dict[str, Any] | None:
    db = get_supabase_client()
    rows = (
        db.table("slack_installations")
        .select("*")
        .eq("workspace_id", str(workspace_id))
        .limit(1)
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def get_installation_by_team(slack_team_id: str) -> dict[str, Any] | None:
    db = get_supabase_client()
    rows = (
        db.table("slack_installations")
        .select("*")
        .eq("slack_team_id", slack_team_id)
        .eq("status", "active")
        .limit(1)
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def _refresh_bot_token(installation: dict[str, Any]) -> str:
    ws_id = str(installation["workspace_id"])
    enc_refresh = installation.get("encrypted_refresh_token")
    if not enc_refresh:
        _mark_installation_revoked(installation, "token_expired")
        raise SlackTokenRevokedError("token_expired")

    refresh_token = decrypt_token(enc_refresh)
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            resp = client.post(
                f"{SLACK_API_BASE}/oauth.v2.access",
                data={
                    "client_id": settings.SLACK_CLIENT_ID.strip(),
                    "client_secret": settings.SLACK_CLIENT_SECRET.strip(),
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
            )
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SlackApiError(f"refresh_network_error:{type(exc).__name__}", status_code=502) from None

    if not data.get("ok") or not data.get("access_token"):
        err = str(data.get("error") or "refresh_failed")
        if err in REVOKED_ERRORS or err in {"invalid_refresh_token", "token_expired"}:
            _mark_installation_revoked(installation, err)
            raise SlackTokenRevokedError(err)
        raise SlackApiError(err, status_code=resp.status_code)

    new_access = str(data["access_token"])
    new_refresh = str(data.get("refresh_token") or refresh_token)
    expires_in = data.get("expires_in")
    expires_at = (
        (datetime.now(UTC) + timedelta(seconds=int(expires_in))).isoformat()
        if expires_in
        else None
    )

    db = get_supabase_client()
    db.table("slack_installations").update({
        "encrypted_bot_token": encrypt_token(new_access),
        "encrypted_refresh_token": encrypt_token(new_refresh),
        "token_expires_at": expires_at,
        "last_verified_at": datetime.now(UTC).isoformat(),
        "last_error": None,
    }).eq("workspace_id", ws_id).eq("generation", installation["generation"]).eq(
        "status", "active"
    ).execute()
    return new_access


def get_valid_bot_token(workspace_id: UUID | str) -> tuple[str, dict[str, Any]]:
    installation = get_installation(workspace_id)
    if not installation or installation.get("status") != "active":
        raise SlackNotConnectedError("Slack is not actively connected for this workspace.")
    binding = delivery_installation.get()
    if binding and binding[0] == str(workspace_id):
        _, team_id, generation = binding
        if installation.get("slack_team_id") != team_id or installation.get("generation") != generation:
            raise StaleSlackInstallationError("Slack installation changed before token lookup.")
    enc_bot = installation.get("encrypted_bot_token") or ""
    if not enc_bot:
        raise SlackNotConnectedError("Missing Slack bot token.")

    expires_at_raw = installation.get("token_expires_at")
    if expires_at_raw and installation.get("encrypted_refresh_token"):
        try:
            expires_at = datetime.fromisoformat(str(expires_at_raw).replace("Z", "+00:00"))
            if expires_at <= datetime.now(UTC) + timedelta(seconds=300):
                return _refresh_bot_token(installation), installation
        except SlackApiError:
            raise
        except Exception:
            pass

    return decrypt_token(enc_bot), installation


def slack_api_call(
    workspace_id: UUID | str,
    method: str,
    *,
    http_method: str = "POST",
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call Slack Web API with workspace bot token, rate-limit handling, and token refresh/revocation."""
    ws_id = str(workspace_id)
    token, installation = get_valid_bot_token(ws_id)

    for attempt in range(2):
        headers = {"Authorization": f"Bearer {token}"}
        try:
            with httpx.Client(timeout=10.0, follow_redirects=False) as client:
                if http_method.upper() == "GET":
                    resp = client.get(f"{SLACK_API_BASE}/{method}", headers=headers, params=params)
                elif json_body is not None:
                    resp = client.post(f"{SLACK_API_BASE}/{method}", headers=headers, json=json_body)
                else:
                    resp = client.post(f"{SLACK_API_BASE}/{method}", headers=headers, data=data or params)
        except httpx.HTTPError as exc:
            raise SlackApiError(f"network_error:{type(exc).__name__}", status_code=502) from None

        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "30") or 30)
            raise SlackRateLimitError(retry_after=max(1, retry_after))

        try:
            payload = resp.json()
        except ValueError:
            raise SlackApiError(f"invalid_json_http_{resp.status_code}", status_code=resp.status_code) from None

        if resp.status_code >= 500:
            raise SlackApiError(f"http_{resp.status_code}", status_code=resp.status_code)

        if payload.get("ok"):
            return payload

        err = str(payload.get("error") or f"http_{resp.status_code}")
        if err == "token_expired" and attempt == 0 and installation.get("encrypted_refresh_token"):
            token = _refresh_bot_token(installation)
            continue

        if err in REVOKED_ERRORS or err == "token_expired":
            _mark_installation_revoked(installation, err)
            raise SlackTokenRevokedError(err)

        raise SlackApiError(
            err,
            status_code=resp.status_code,
            permanent=err in PERMANENT_DELIVERY_ERRORS,
        )

    raise SlackTokenRevokedError("token_expired")


def revoke_bot_token_best_effort(workspace_id: UUID | str) -> None:
    try:
        token, _ = get_valid_bot_token(workspace_id)
    except Exception:
        return
    try:
        with httpx.Client(timeout=6.0, follow_redirects=False) as client:
            client.post(
                f"{SLACK_API_BASE}/auth.revoke",
                headers={"Authorization": f"Bearer {token}"},
            )
    except Exception:
        pass


def sync_workspace_channels(workspace_id: UUID | str) -> list[dict[str, Any]]:
    """Discover public and private channels visible to the bot and store metadata in DB."""
    ws_id = str(workspace_id)
    installation = get_installation(ws_id)
    if not installation or installation.get("status") != "active":
        raise SlackNotConnectedError("Slack is not connected for this workspace.")
    team_id = installation["slack_team_id"]

    channel_types = "public_channel,private_channel"
    discovered: list[dict[str, Any]] = []
    cursor: str | None = None

    for _ in range(20):
        params: dict[str, Any] = {
            "types": channel_types,
            "exclude_archived": "true",
            "limit": 200,
        }
        if cursor:
            params["cursor"] = cursor
        try:
            res = slack_api_call(ws_id, "conversations.list", http_method="GET", params=params)
        except SlackApiError as exc:
            if exc.error == "missing_scope" and channel_types != "public_channel":
                channel_types = "public_channel"
                cursor = None
                discovered = []
                continue
            raise

        for ch in res.get("channels") or []:
            if not ch.get("id") or not ch.get("name"):
                continue
            discovered.append({
                "workspace_id": ws_id,
                "slack_team_id": team_id,
                "channel_id": str(ch["id"]),
                "channel_name": str(ch["name"]),
                "is_private": bool(ch.get("is_private")),
                "is_member": bool(ch.get("is_member")),
                "is_archived": bool(ch.get("is_archived")),
                "purpose": ((ch.get("purpose") or {}).get("value") or "")[:300] or None,
                "last_synced_at": datetime.now(UTC).isoformat(),
            })

        cursor = ((res.get("response_metadata") or {}).get("next_cursor") or "").strip() or None
        if not cursor:
            break

    db = get_supabase_client()
    existing_rows = (
        db.table("slack_channel_mappings")
        .select("channel_id")
        .eq("workspace_id", ws_id)
        .execute()
        .data
        or []
    )
    existing_ids = {r["channel_id"] for r in existing_rows}
    discovered_ids = {c["channel_id"] for c in discovered}

    for ch in discovered:
        if ch["channel_id"] in existing_ids:
            (
                db.table("slack_channel_mappings")
                .update(ch)
                .eq("workspace_id", ws_id)
                .eq("channel_id", ch["channel_id"])
                .execute()
            )
        else:
            db.table("slack_channel_mappings").insert(ch).execute()

    stale_ids = list(existing_ids - discovered_ids)
    if stale_ids:
        db.table("slack_channel_mappings").delete().eq("workspace_id", ws_id).in_("channel_id", stale_ids).execute()

    return discovered


def post_message(
    workspace_id: UUID | str,
    channel_id: str,
    *,
    text: str,
    blocks: list[dict[str, Any]] | None = None,
    thread_ts: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "channel": channel_id,
        "text": text[:3900],
        "mrkdwn": True,
    }
    if blocks:
        body["blocks"] = blocks
    if thread_ts:
        body["thread_ts"] = thread_ts
    return slack_api_call(workspace_id, "chat.postMessage", json_body=body)


def post_ephemeral(
    workspace_id: UUID | str,
    channel_id: str,
    slack_user_id: str,
    *,
    text: str,
    blocks: list[dict[str, Any]] | None = None,
    thread_ts: str | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "channel": channel_id,
        "user": slack_user_id,
        "text": text[:3900],
    }
    if blocks:
        body["blocks"] = blocks
    if thread_ts:
        body["thread_ts"] = thread_ts
    return slack_api_call(workspace_id, "chat.postEphemeral", json_body=body)


def open_dm_channel(workspace_id: UUID | str, slack_user_id: str) -> str:
    res = slack_api_call(workspace_id, "conversations.open", json_body={"users": slack_user_id})
    ch_id = ((res.get("channel") or {}).get("id") or "").strip()
    if not ch_id:
        raise SlackApiError("cannot_open_dm", permanent=True)
    return ch_id


def send_dm(
    workspace_id: UUID | str,
    slack_user_id: str,
    *,
    text: str,
    blocks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    dm_channel_id = open_dm_channel(workspace_id, slack_user_id)
    res = post_message(workspace_id, dm_channel_id, text=text, blocks=blocks)
    return {"channel": dm_channel_id, **res}


def list_workspace_users(workspace_id: UUID | str) -> list[dict[str, Any]]:
    users: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(25):
        params: dict[str, Any] = {"limit": 200}
        if cursor:
            params["cursor"] = cursor
        res = slack_api_call(workspace_id, "users.list", http_method="GET", params=params)
        users.extend(res.get("members") or [])
        cursor = ((res.get("response_metadata") or {}).get("next_cursor") or "").strip() or None
        if not cursor:
            break
    return users


def get_user_info(workspace_id: UUID | str, slack_user_id: str) -> dict[str, Any]:
    res = slack_api_call(workspace_id, "users.info", http_method="GET", params={"user": slack_user_id})
    return res.get("user") or {}


def open_view(workspace_id: UUID | str, trigger_id: str, view: dict[str, Any]) -> dict[str, Any]:
    return slack_api_call(workspace_id, "views.open", json_body={"trigger_id": trigger_id, "view": view})


def post_response_url(response_url: str, payload: dict[str, Any]) -> None:
    parsed = urlparse(response_url)
    if parsed.scheme != "https" or parsed.hostname != "hooks.slack.com":
        raise ValueError("Invalid Slack response_url host")
    with httpx.Client(timeout=8.0, follow_redirects=False) as client:
        resp = client.post(response_url, json=payload)
        if resp.status_code >= 400:
            raise SlackApiError(f"response_url_http_{resp.status_code}", status_code=resp.status_code)
