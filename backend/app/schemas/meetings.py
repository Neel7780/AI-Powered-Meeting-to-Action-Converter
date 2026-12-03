"""Pydantic schemas for Meetings API (BE-4)."""

from datetime import datetime
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class CreateMeetingRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300, description="Meeting title (1-300 characters)")
    starts_at: datetime = Field(..., description="Scheduled start time in ISO 8601 format")
    timezone: str = Field(default="Asia/Kolkata", description="IANA timezone name, e.g. Asia/Kolkata")
    participant_user_ids: list[UUID] = Field(
        default_factory=list, description="UUIDs of workspace members participating"
    )
    external_participants: list[str] = Field(default_factory=list, description="Names of external participants")
    ai_processing: bool = Field(default=True, description="Whether AI processing is requested")
    ai_attestation: bool = Field(
        default=False, description="Consent attestation required when AI processing is enabled"
    )
    visibility: str = Field(default="workspace", description="Meeting visibility: 'workspace' or 'private'")
    calendar_event_id: str | None = Field(default=None, description="External calendar event ID if linked")
    calendar_provider: str | None = Field(default=None, description="Calendar provider name, e.g. 'google'")
    conference_url: str | None = Field(default=None, description="External video conference URL")
    duration_minutes: int | None = Field(default=30, ge=5, le=1440, description="Meeting duration in minutes")
    description: str | None = Field(default=None, max_length=5000, description="Meeting agenda or description")


class ScheduleMeetingRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=300, description="Meeting title (1-300 characters)")
    starts_at: datetime = Field(..., description="Scheduled start time in ISO 8601 format")
    duration_minutes: int = Field(default=30, ge=5, le=1440, description="Meeting duration in minutes (5 to 1440)")
    timezone: str = Field(default="Asia/Kolkata", description="IANA timezone name, e.g. Asia/Kolkata")
    participant_user_ids: list[UUID] = Field(
        default_factory=list, description="UUIDs of workspace members participating"
    )
    external_participants: list[str] = Field(
        default_factory=list, description="Email addresses or names of external participants"
    )
    conference_url: str | None = Field(default=None, description="External video conference URL or location")
    description: str | None = Field(default=None, max_length=5000, description="Meeting agenda, goals, or description")
    notify_via_email: bool = Field(default=True, description="Whether to notify all participants via email")
    ai_processing: bool = Field(default=False, description="Whether AI processing is requested")
    ai_attestation: bool = Field(
        default=False, description="Consent attestation required when AI processing is enabled"
    )
    calendar_event_id: str | None = Field(default=None, description="External calendar event ID if linked")
    calendar_provider: str | None = Field(default=None, description="Calendar provider name, e.g. 'google'")


class ScheduleMeetingResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    starts_at: datetime
    duration_minutes: int = 30
    timezone: str
    organiser_id: UUID
    ai_processing: bool = False
    visibility: str = "workspace"
    lifecycle: str = "active"
    status: str = "draft"
    conference_url: str | None = None
    description: str | None = None
    calendar_event_id: str | None = None
    calendar_provider: str | None = None
    notifications_sent: int = 0
    notified_recipients: list[str] = Field(default_factory=list)
    google_calendar_url: str | None = None
    created_at: datetime


class SendMeetingInvitesResponse(BaseModel):
    meeting_id: UUID
    title: str
    notifications_sent: int
    recipients: list[str]
    message: str


class MeetingResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    starts_at: datetime
    timezone: str
    organiser_id: UUID
    ai_processing: bool
    visibility: str = "workspace"
    lifecycle: str = "active"
    calendar_event_id: str | None = None
    calendar_provider: str | None = None
    conference_url: str | None = None
    duration_minutes: int | None = 30
    description: str | None = None
    created_at: datetime


class MeetingParticipantResponse(BaseModel):
    id: UUID
    user_id: UUID | None = None
    external_name: str | None = None
    display_name: str | None = None
    email: str | None = None


class MeetingDetailResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    starts_at: datetime
    timezone: str
    organiser_id: UUID
    organiser_name: str | None = None
    ai_processing: bool
    status: str
    visibility: str = "workspace"
    lifecycle: str = "active"
    participants: list[MeetingParticipantResponse] = Field(default_factory=list)
    has_transcript: bool = False
    task_count: int = 0
    created_at: datetime


class TranscriptUploadResponse(BaseModel):
    transcript_id: UUID
    segment_count: int
    word_count: int


class MeetingChapterItem(BaseModel):
    id: str
    title: str
    timestamp: str
    start_seconds: int
    end_seconds: int = 0
    end_timestamp: str = ""
    duration_seconds: int = 0
    duration_str: str
    summary: str
    description: str = ""
    speakers: list[str] = Field(default_factory=list)
    key_points: list[str] = Field(default_factory=list)
    action_item_count: int = 0
    action_item_ids: list[str] = Field(default_factory=list)
    decision_count: int = 0


class MeetingChaptersResponse(BaseModel):
    meeting_id: UUID
    chapter_count: int
    chapters: list[MeetingChapterItem]


class SummaryDiscussionPointItem(BaseModel):
    topic: str
    points: list[str]
    timestamp: str | None = None
    speakers: list[str] = Field(default_factory=list)


class SummaryDecisionItem(BaseModel):
    id: str
    text: str
    timestamp: str
    speaker: str
    excerpt: str | None = None


class SpeakerInsightItem(BaseModel):
    speaker: str
    talk_percentage: float = 0.0
    duration_min: float = 0.0
    key_contribution: str = ""


class MeetingSummaryResponse(BaseModel):
    meeting_id: UUID
    overview: str
    key_discussion_points: list[SummaryDiscussionPointItem]
    decisions: list[SummaryDecisionItem]
    open_questions: list[str] = Field(default_factory=list)
    outcomes: list[str]
    next_steps: list[str]
    takeaways: list[str] = Field(default_factory=list)
    speaker_insights: list[SpeakerInsightItem] = Field(default_factory=list)
    generated_at: str
    model_used: str = "none"


class ParticipantOut(BaseModel):
    user_id: Optional[UUID] = None
    email: Optional[str] = None
    display_name: Optional[str] = None
    external_name: Optional[str] = None


class MeetingListItem(BaseModel):
    id: UUID
    title: str
    starts_at: datetime
    timezone: str
    visibility: str = "workspace"
    created_at: datetime
    organiser_id: UUID
    conference_url: Optional[str] = None
    ai_processing: bool = True
    transcript_source: str | None = None
    needs_speaker_mapping: bool = False
    open_task_count: int = 0
    overdue_task_count: int = 0
    blocked_task_count: int = 0
    pending_review_count: int = 0
    decision_count: int = 0
    has_summary: bool = Field(default=False, description="Whether a summary can be generated from the transcript.")


class MeetingDetail(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    starts_at: datetime
    timezone: str
    visibility: str
    created_at: datetime
    organiser_id: UUID
    conference_url: Optional[str] = None
    duration_minutes: Optional[int] = 30
    description: Optional[str] = None
    participants: List[ParticipantOut] = Field(default_factory=list)
    transcript_id: Optional[UUID] = None


class WorkspaceStatsResponse(BaseModel):
    meeting_count: int
    open_task_count: int
    member_count: int


class ManualTaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=500, description="Task title (1-500 chars)")
    description: str | None = Field(None, description="Task description or meeting context")
    assignee_user_id: UUID | None = Field(None, description="UUID of primary workspace assignee")
    execution_type: Literal["human", "agent"] = "human"
    github_repository_id: int | None = Field(
        default=None, gt=0, le=2**53 - 1, description="Optional connected GitHub repository ID for AI agent tasks"
    )
    priority: str = Field(default="normal", description="Task priority: low, normal, high, urgent")
    deadline_utc: datetime | None = Field(None, description="Task deadline in UTC")
    source_excerpt: str | None = Field(
        default="Manual task assignment",
        description="Source excerpt or context linking to discussion"
    )

    @model_validator(mode="after")
    def validate_agent_fields(self):
        if self.execution_type == "agent" and self.assignee_user_id is not None:
            raise ValueError("AI agent tasks cannot have a human assignee_user_id")
        if self.github_repository_id is not None and self.execution_type == "human":
            raise ValueError("Human tasks cannot set github_repository_id")
        return self


class ManualTaskResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    meeting_id: UUID
    title: str
    description: str | None = None
    priority: str
    status: str
    deadline_utc: datetime | None = None
    source_excerpt: str
    created_by: UUID
    assignee_user_id: UUID | None = None
    assignee_name: str | None = None
    assignee_email: str | None = None
    execution_type: Literal["human", "agent"] = "human"
    github_repository_id: int | None = None
    created_at: datetime


class ExtractMeetingResponse(BaseModel):
    meeting_id: UUID
    ai_processing: bool
    status: str
    message: str
