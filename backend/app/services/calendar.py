"""Calendar Service for ActionPulse.

Handles Google Calendar OAuth 2.0 flow, token encryption/refreshing,
and event retrieval/normalization.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlencode
from uuid import UUID

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.schemas.calendar import CalendarAttendee, CalendarEventItem

logger = logging.getLogger(__name__)

GOOGLE_AUTH_BASE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GOOGLE_CALENDAR_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]


TOKEN_PREFIX = "v1:"


class CalendarConfigurationError(ValueError):
    """Calendar credentials or OAuth state signing are unavailable."""


def _derive_calendar_key(purpose: bytes) -> bytes:
    secret = settings.GOOGLE_CLIENT_SECRET.strip().encode("utf-8")
    if len(secret) < 24:
        raise CalendarConfigurationError("Calendar credentials require a configured Google OAuth client secret.")
    return hmac.digest(secret, b"actionpulse/google-calendar/v1/" + purpose, "sha256")


def _token_cipher() -> Fernet:
    configured = settings.CALENDAR_TOKEN_ENCRYPTION_KEY.strip()
    try:
        key = configured.encode("ascii") if configured else base64.urlsafe_b64encode(_derive_calendar_key(b"tokens"))
        return Fernet(key)
    except CalendarConfigurationError:
        raise
    except ValueError as exc:
        raise CalendarConfigurationError("Calendar token encryption requires a valid Fernet key.") from exc


def _state_key() -> bytes:
    key = settings.CALENDAR_OAUTH_STATE_SECRET.strip().encode("utf-8")
    if not key:
        return _derive_calendar_key(b"oauth-state")
    if len(key) < 32 or key == settings.CALENDAR_TOKEN_ENCRYPTION_KEY.strip().encode("utf-8"):
        raise CalendarConfigurationError("Calendar OAuth state requires a separate secret of at least 32 bytes.")
    return key


def require_calendar_credentials() -> None:
    _token_cipher()
    _state_key()


def encrypt_token(plain_token: str) -> str:
    return TOKEN_PREFIX + _token_cipher().encrypt(plain_token.encode("utf-8")).decode("ascii")


def decrypt_token(cipher_token: str) -> str:
    if not cipher_token.startswith(TOKEN_PREFIX):
        raise ValueError("Please reconnect your calendar.")
    try:
        return _token_cipher().decrypt(cipher_token[len(TOKEN_PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError) as exc:
        raise ValueError("Please reconnect your calendar.") from exc


def generate_oauth_state(user_id: UUID, workspace_id: UUID) -> str:
    """Generate a tamper-proof state parameter with HMAC signature."""
    payload = {
        "uid": str(user_id),
        "wid": str(workspace_id),
        "ts": int(time.time()),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    encoded_payload = base64.urlsafe_b64encode(raw).decode("ascii")
    
    key = _state_key()
    signature = hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded_payload}.{signature}"


def verify_oauth_state(state: str, max_age_seconds: int = 900) -> tuple[UUID, UUID]:
    """Verify HMAC signature and timestamp of state parameter.
    
    Returns (user_id, workspace_id) if valid; raises ValueError if invalid.
    """
    try:
        parts = state.split(".")
        if len(parts) != 2:
            raise ValueError("Malformed state parameter")
        
        encoded_payload, signature = parts
        key = _state_key()
        expected_sig = hmac.new(key, encoded_payload.encode("ascii"), hashlib.sha256).hexdigest()
        
        if not hmac.compare_digest(signature, expected_sig):
            raise ValueError("Invalid state signature")
        
        payload_bytes = base64.urlsafe_b64decode(encoded_payload.encode("ascii"))
        payload = json.loads(payload_bytes.decode("utf-8"))
        
        if not 0 <= time.time() - payload["ts"] <= max_age_seconds:
            raise ValueError("OAuth state expired (over 15 minutes old)")
        
        return UUID(payload["uid"]), UUID(payload["wid"])
    except CalendarConfigurationError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid or expired OAuth state.") from exc


def get_google_auth_url(user_id: UUID, workspace_id: UUID, redirect_uri: Optional[str] = None) -> str:
    """Construct Google OAuth 2.0 authorization URL."""
    state = generate_oauth_state(user_id, workspace_id)
    r_uri = redirect_uri or settings.GOOGLE_REDIRECT_URI
    
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": r_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"{GOOGLE_AUTH_BASE_URL}?{urlencode(params)}"


async def exchange_google_code(code: str, redirect_uri: Optional[str] = None) -> dict[str, Any]:
    """Exchange authorization code with Google for tokens."""
    r_uri = redirect_uri or settings.GOOGLE_REDIRECT_URI
    data = {
        "code": code,
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "redirect_uri": r_uri,
        "grant_type": "authorization_code",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(GOOGLE_TOKEN_URL, data=data)
        if resp.status_code != 200:
            logger.error("Google token exchange failed (%s)", resp.status_code)
            raise ValueError("Failed to exchange authorization code with Google")
        return resp.json()


async def get_google_user_email(access_token: str) -> str:
    """Fetch user's email using the Google access token."""
    headers = {"Authorization": f"Bearer {access_token}"}
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(GOOGLE_USERINFO_URL, headers=headers)
        if resp.status_code != 200:
            logger.error(f"Google userinfo failed ({resp.status_code}): {resp.text}")
            raise ValueError("Failed to retrieve user profile from Google")
        data = resp.json()
        return data.get("email", "").lower()


def read_calendar_refresh_token(stored_token: str) -> str:
    """Read old refresh tokens during rollout. All new writes use Fernet."""
    if stored_token.startswith(TOKEN_PREFIX):
        return decrypt_token(stored_token)
    legacy_secret = settings.CALENDAR_ENCRYPTION_SECRET or settings.SUPABASE_SERVICE_ROLE_KEY
    if not stored_token or not legacy_secret:
        raise ValueError("Please reconnect your calendar.")
    try:
        key = hashlib.sha256(legacy_secret.encode("utf-8")).digest()
        raw = base64.b64decode(stored_token.encode("ascii"), altchars=b"-_", validate=True)
        return bytes(value ^ key[index % len(key)] for index, value in enumerate(raw)).decode("utf-8")
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Please reconnect your calendar.") from exc


async def refresh_google_access_token(encrypted_refresh_token: str) -> tuple[str, datetime]:
    """Use the refresh token to get a new access token."""
    refresh_token = read_calendar_refresh_token(encrypted_refresh_token)
    data = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(GOOGLE_TOKEN_URL, data=data)
        if resp.status_code != 200:
            logger.error("Google token refresh failed (%s)", resp.status_code)
            raise ValueError("Unable to refresh Google access token. Please reconnect your calendar.")
        res = resp.json()
        access_token = res["access_token"]
        expires_in = int(res.get("expires_in", 3600))
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        return access_token, expires_at


async def get_valid_access_token(conn_row: dict[str, Any]) -> str:
    """Return cached access token or refresh if missing/expired."""
    access_token = conn_row.get("access_token")
    expires_at_str = conn_row.get("token_expires_at")
    
    needs_refresh = True
    if access_token and expires_at_str:
        try:
            expires_at = datetime.fromisoformat(expires_at_str.replace("Z", "+00:00"))
            # If token is valid for at least another 2 minutes, keep it
            if expires_at > datetime.now(timezone.utc) + timedelta(seconds=120):
                needs_refresh = False
        except Exception:
            needs_refresh = True

    if not needs_refresh and access_token:
        try:
            return decrypt_token(access_token)
        except CalendarConfigurationError:
            raise
        except ValueError:
            pass  # Retry with the refresh token when a cached token cannot be read.

    previous_refresh = conn_row["encrypted_refresh_token"]
    new_token, expires_at = await refresh_google_access_token(previous_refresh)
    updates = {
        "access_token": encrypt_token(new_token),
        "token_expires_at": expires_at.isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if not previous_refresh.startswith(TOKEN_PREFIX):
        updates["encrypted_refresh_token"] = encrypt_token(read_calendar_refresh_token(previous_refresh))

    client = get_supabase_client()
    client.table("calendar_connections").update(updates).eq("id", conn_row["id"]).eq(
        "encrypted_refresh_token", previous_refresh
    ).execute()

    return new_token


def _extract_conference_url(item: dict[str, Any]) -> Optional[str]:
    """Extract Google Meet or external video call link from event metadata."""
    # 1. Google Meet conference data
    conf_data = item.get("conferenceData") or {}
    entry_points = conf_data.get("entryPoints") or []
    for ep in entry_points:
        if ep.get("entryPointType") == "video" and ep.get("uri"):
            return ep.get("uri")
    
    # 2. hangoutLink
    if item.get("hangoutLink"):
        return item.get("hangoutLink")
    
    # 3. Regex search for Zoom / Teams / Meet in location or description
    text_content = f"{item.get('location', '')} {item.get('description', '')}"
    # Strip HTML tags so attributes/quotes don't attach to URL
    clean_text = re.sub(r"<[^>]+>", " ", text_content)
    meet_match = re.search(
        r"https:\/\/(meet\.google\.com\/[a-z]{3}-[a-z]{4}-[a-z]{3}|[a-zA-Z0-9.\-]+\.zoom\.us\/j\/\d+(\?[^\s\"'<>]+)?|teams\.microsoft\.com\/l\/meetup-join\/[^\s\"'<>]+)",
        clean_text,
    )
    if meet_match:
        return meet_match.group(0).rstrip(".,;\")'>")
    
    return None


async def fetch_calendar_events(
    conn_row: dict[str, Any],
    workspace_id: UUID,
    days_ahead: int = 14
) -> list[CalendarEventItem]:
    """Fetch upcoming events from Google Calendar and normalize them for ActionPulse."""
    access_token = await get_valid_access_token(conn_row)
    now = datetime.now(timezone.utc)
    time_min = (now - timedelta(hours=2)).isoformat()
    time_max = (now + timedelta(days=days_ahead)).isoformat()
    
    params = {
        "timeMin": time_min,
        "timeMax": time_max,
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": 30,
    }
    headers = {"Authorization": f"Bearer {access_token}"}
    
    async with httpx.AsyncClient(timeout=15.0) as http_client:
        resp = await http_client.get(GOOGLE_CALENDAR_EVENTS_URL, headers=headers, params=params)
        if resp.status_code != 200:
            logger.error(f"Google Calendar API error ({resp.status_code}): {resp.text}")
            raise ValueError("Failed to fetch events from Google Calendar")
        data = resp.json()
    
    # Fetch existing workspace members to cross-reference attendees
    supabase_client = get_supabase_client()
    members_resp = (
        supabase_client.table("workspace_members")
        .select("user_id, profiles(id, email, display_name)")
        .eq("workspace_id", str(workspace_id))
        .execute()
    )
    
    member_email_map: dict[str, UUID] = {}
    for m in (members_resp.data or []):
        prof = m.get("profiles") or {}
        email = prof.get("email")
        if email:
            member_email_map[email.lower()] = UUID(prof["id"])
    
    # Fetch already imported calendar event IDs in this workspace
    meetings_resp = (
        supabase_client.table("meetings")
        .select("id, calendar_event_id")
        .eq("workspace_id", str(workspace_id))
        .not_.is_("calendar_event_id", "null")
        .execute()
    )
    imported_events_map = {
        row["calendar_event_id"]: UUID(row["id"])
        for row in (meetings_resp.data or [])
        if row.get("calendar_event_id")
    }
    
    normalized_events: list[CalendarEventItem] = []
    
    for item in data.get("items", []):
        # Skip cancelled or deleted events
        if item.get("status") == "cancelled":
            continue

        event_id = item.get("id")
        title = item.get("summary", "(Untitled Event)").strip()
        description = item.get("description")
        
        # Determine start time & timezone
        start_data = item.get("start", {})
        end_data = item.get("end", {})
        
        start_str = start_data.get("dateTime") or start_data.get("date")
        end_str = end_data.get("dateTime") or end_data.get("date")
        
        if not start_str:
            continue
            
        try:
            # Handle all-day dates or ISO strings
            if "T" not in start_str:
                starts_at = datetime.fromisoformat(f"{start_str}T00:00:00+00:00")
            else:
                parsed_dt = datetime.fromisoformat(start_str.replace("Z", "+00:00"))
                starts_at = parsed_dt if parsed_dt.tzinfo else parsed_dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue

        ends_at: Optional[datetime] = None
        if end_str:
            try:
                if "T" not in end_str:
                    ends_at = datetime.fromisoformat(f"{end_str}T00:00:00+00:00")
                else:
                    parsed_end = datetime.fromisoformat(end_str.replace("Z", "+00:00"))
                    ends_at = parsed_end if parsed_end.tzinfo else parsed_end.replace(tzinfo=timezone.utc)
            except Exception:
                ends_at = None

        tz = start_data.get("timeZone") or "Asia/Kolkata"
        conference_url = _extract_conference_url(item)
        
        # Process attendees
        attendees: list[CalendarAttendee] = []
        for att in item.get("attendees", []):
            att_email = (att.get("email") or "").lower().strip()
            if not att_email:
                continue
            matched_uid = member_email_map.get(att_email)
            attendees.append(CalendarAttendee(
                email=att_email,
                name=att.get("displayName"),
                matched_user_id=matched_uid,
                is_workspace_member=matched_uid is not None,
            ))
            
        is_imported = event_id in imported_events_map
        existing_id = imported_events_map.get(event_id)
        
        normalized_events.append(CalendarEventItem(
            id=event_id,
            title=title,
            description=description,
            starts_at=starts_at,
            ends_at=ends_at,
            timezone=tz,
            conference_url=conference_url,
            attendees=attendees,
            already_imported=is_imported,
            existing_meeting_id=existing_id,
        ))
        
    return normalized_events
