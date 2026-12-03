"""Pydantic schemas for ActionPulse Slack integration endpoints."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

SlackDestination = Literal["channel", "thread", "dm", "both"]


class SlackNotificationSettingsUpdate(BaseModel):
    default_channel_id: str | None = Field(default=None, max_length=64)
    default_channel_name: str | None = Field(default=None, max_length=120)
    event_channels: dict[str, str | None] = Field(default_factory=dict)
    enabled_events: dict[str, bool] = Field(default_factory=dict)
    event_destinations: dict[str, SlackDestination] = Field(default_factory=dict)
    use_meeting_threads: bool = True
    allow_agent_slack_posts: bool = True
    daily_digest_enabled: bool = False
    daily_digest_hour_utc: int = Field(default=9, ge=0, le=23)


class SlackTestNotificationRequest(BaseModel):
    channel_id: str | None = Field(default=None, max_length=64)


class SlackSuggestMemberRequest(BaseModel):
    slack_user_id: str = Field(..., min_length=2, max_length=64)


class SlackLinkStartResponse(BaseModel):
    code: str
    command: str
    expires_at: str
    workspace_id: UUID
    slack_team_name: str


class SlackPersonalStatusResponse(BaseModel):
    configured: bool
    workspace_connected: bool
    slack_team_id: str | None = None
    slack_team_name: str | None = None
    status: Literal["verified", "suggested", "unlinked", "none"] = "none"
    slack_user_id: str | None = None
    slack_username: str | None = None
    slack_display_name: str | None = None
    slack_email: str | None = None
    match_source: str | None = None
    verified_at: str | None = None
