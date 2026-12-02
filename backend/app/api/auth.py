"""Authentication helper endpoints for ActionPulse.

Endpoints:
- POST /api/auth/forgot-password: Generate and dispatch password recovery link via email.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from app.core.supabase import get_supabase_client
from app.services.email import send_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Auth"])


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    redirect_to: str | None = None


class ForgotPasswordResponse(BaseModel):
    success: bool
    message: str


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    status_code=status.HTTP_200_OK,
)
async def request_password_reset(payload: ForgotPasswordRequest):
    """Generate a password recovery link and dispatch it via ActionPulse email service.

    Sends a direct 1-click recovery link that takes the user directly to the
    password reset screen on their active frontend domain.
    """
    email = payload.email.strip().lower()
    redirect_url = payload.redirect_to or f"{settings.APP_URL.rstrip('/')}/reset-password"

    client = get_supabase_client()

    try:
        link_res = client.auth.admin.generate_link({
            "type": "recovery",
            "email": email,
            "options": {"redirect_to": redirect_url},
        })
    except Exception as exc:
        logger.warning(f"Failed to generate recovery link for email {email}: {exc}")
        # Return generic message to avoid user enumeration while failing gracefully
        return ForgotPasswordResponse(
            success=True,
            message=f"If an account with {email} exists, a password reset link has been sent.",
        )

    otp = getattr(link_res.properties, "email_otp", "")
    raw_action_link = getattr(link_res.properties, "action_link", redirect_url)

    # Construct direct reset URL pointing straight to the frontend reset-password route
    if otp:
        reset_link = f"{redirect_url}?token={otp}&email={email}&flow=reset"
    else:
        # Fallback to Supabase action_link with redirect_to rewritten to active frontend
        reset_link = raw_action_link.replace(
            "redirect_to=http%3A%2F%2Flocalhost%3A3000",
            f"redirect_to={redirect_url}",
        ).replace("redirect_to=http://localhost:3000", f"redirect_to={redirect_url}")

    card_style = (
        "max-width: 520px; margin: 0 auto; background: #111827; border-radius: 16px; "
        "border: 1px solid rgba(255, 255, 255, 0.1); overflow: hidden; "
        "box-shadow: 0 10px 25px rgba(0,0,0,0.5);"
    )
    header_style = "padding: 28px 32px 20px; text-align: center; background: linear-gradient(135deg, #0284c7, #0369a1);"
    btn_style = (
        "display: inline-block; background: #0284c7; color: #ffffff; text-decoration: none; "
        "padding: 12px 28px; border-radius: 8px; font-size: 14px; font-weight: 600; "
        "box-shadow: 0 4px 12px rgba(2, 132, 199, 0.4);"
    )

    html_body = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <title>Reset Your ActionPulse Password</title>
</head>
<body style="font-family: -apple-system, sans-serif; background: #090d16; margin: 0; padding: 24px 16px;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="{card_style}">
    <tr>
      <td style="{header_style}">
        <h1 style="color: #ffffff; margin: 0; font-size: 22px; font-weight: 700;">ActionPulse</h1>
        <p style="color: #e0f2fe; margin: 4px 0 0; font-size: 13px;">AI-Powered Meeting-to-Action Converter</p>
      </td>
    </tr>
    <tr>
      <td style="padding: 32px;">
        <h2 style="font-size: 18px; color: #ffffff; margin-top: 0; font-weight: 600;">Password Reset Request</h2>
        <p style="font-size: 14px; color: #94a3b8; line-height: 1.6; margin-bottom: 24px;">
          We received a request to reset the password for your account (<strong>{email}</strong>).
          Click the button below to choose a new password:
        </p>

        <div style="text-align: center; margin: 32px 0;">
          <a href="{reset_link}" style="{btn_style}">
            Reset Your Password &rarr;
          </a>
        </div>

        <p style="font-size: 13px; color: #64748b; line-height: 1.5; margin-bottom: 24px;">
          This link will expire in 1 hour. If you did not make this request, you can safely ignore this email.
        </p>

        <div style="padding-top: 20px; border-top: 1px solid rgba(255, 255, 255, 0.1);">
          <p style="font-size: 11px; color: #475569; word-break: break-all; margin: 0;">
            If the button doesn&apos;t work, copy and paste this link into your browser:<br>
            <a href="{reset_link}" style="color: #38bdf8;">{reset_link}</a>
          </p>
        </div>
      </td>
    </tr>
  </table>
</body>
</html>"""

    text_body = f"""ActionPulse - Password Reset

We received a request to reset your password for {email}.

To reset your password, click the link below:
{reset_link}

This link will expire in 1 hour. If you did not make this request, you can safely ignore this email."""

    try:
        send_email(
            to=email,
            subject="ActionPulse - Password Reset Link",
            html=html_body,
            text=text_body,
        )
    except Exception as mail_exc:
        logger.error(f"Failed to dispatch password reset email to {email}: {mail_exc}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send password reset email: {mail_exc}",
        ) from mail_exc

    return ForgotPasswordResponse(
        success=True,
        message=f"Password reset link sent to {email}",
    )


class ProfileResponse(BaseModel):
    id: UUID
    email: str
    display_name: str | None = None
    timezone: str = "Asia/Kolkata"
    avatar_url: str | None = None
    auth_metadata_synced: bool = True


class UpdateProfileRequest(BaseModel):
    display_name: str | None = None
    timezone: str | None = None


@router.get(
    "/profile",
    response_model=ProfileResponse,
    status_code=status.HTTP_200_OK,
)
async def get_current_user_profile(user: CurrentUser = Depends(get_current_user)):
    """Fetch current user's profile details."""
    client = get_supabase_client()
    try:
        resp = (
            client.table("profiles")
            .select("id, display_name, email, timezone, avatar_url")
            .eq("id", str(user.id))
            .limit(1)
            .execute()
        )
        row = resp.data[0] if resp.data else {}
    except Exception as exc:
        logger.warning("Failed to query profile table for user %s: %s", user.id, exc)
        row = {}

    return ProfileResponse(
        id=user.id,
        email=row.get("email") or user.email,
        display_name=row.get("display_name"),
        timezone=row.get("timezone") or "Asia/Kolkata",
        avatar_url=row.get("avatar_url"),
        auth_metadata_synced=True,
    )


@router.patch(
    "/profile",
    response_model=ProfileResponse,
    status_code=status.HTTP_200_OK,
)
async def update_current_user_profile(
    payload: UpdateProfileRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Update current user's mutable profile details (e.g. display_name, timezone)."""
    updates: dict = {}

    if payload.display_name is not None:
        trimmed_name = payload.display_name.strip()
        if not trimmed_name or len(trimmed_name) > 120:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Display name must be between 1 and 120 characters",
            )
        updates["display_name"] = trimmed_name

    if payload.timezone is not None:
        trimmed_tz = payload.timezone.strip()
        if not trimmed_tz:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Timezone cannot be empty",
            )
        updates["timezone"] = trimmed_tz

    client = get_supabase_client()
    auth_metadata_synced = True

    if updates:
        try:
            client.table("profiles").update(updates).eq("id", str(user.id)).execute()
        except Exception as exc:
            logger.error("Failed to update profile for user %s: %s", user.id, exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to update profile: {exc}",
            )

        if "display_name" in updates:
            try:
                client.auth.admin.update_user_by_id(
                    str(user.id),
                    {"user_metadata": {"display_name": updates["display_name"], "full_name": updates["display_name"]}},
                )
            except Exception as auth_err:
                logger.warning(
                    "Failed to sync display_name to auth user_metadata for user %s: %s",
                    user.id,
                    auth_err,
                )
                auth_metadata_synced = False

    profile = await get_current_user_profile(user)
    return ProfileResponse(
        id=profile.id,
        email=profile.email,
        display_name=profile.display_name or updates.get("display_name"),
        timezone=profile.timezone or updates.get("timezone", "Asia/Kolkata"),
        avatar_url=profile.avatar_url,
        auth_metadata_synced=auth_metadata_synced,
    )
