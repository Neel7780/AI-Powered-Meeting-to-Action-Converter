"""Pydantic schemas for Meeting Chatbot API."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.github import GitHubAction

GitHubID = Annotated[int, Field(gt=0, le=2**53 - 1)]
GitHubWrite = Literal["create_issues", "comment", "implement_issue"]


def _clean_repo_path(path: str) -> str:
    raw = (path or "").strip().strip("/")
    if not raw or any(ch in raw for ch in ("\\", "?", "#", "%", "\x00", "\n", "\r")):
        raise ValueError("Invalid repository path")
    segments = [seg for seg in raw.split("/") if seg]
    if not segments or any(seg in {".", ".."} for seg in segments):
        raise ValueError("Invalid repository path")
    return "/".join(segments)


class GitHubFileChange(BaseModel):
    path: str = Field(min_length=1, max_length=300)
    operation: Literal["upsert", "delete"] = "upsert"
    content: str | None = Field(default=None, max_length=100_000)

    @model_validator(mode="after")
    def validate_change(self):
        self.path = _clean_repo_path(self.path)
        if self.operation == "upsert" and self.content is None:
            raise ValueError("Upsert file changes require content.")
        if self.operation == "delete":
            self.content = None
        return self


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: UUID = Field(..., description="Target workspace ID")
    mode: Literal["workspace", "meetings", "github"] = "meetings"
    meeting_id: UUID | None = Field(default=None, description="Optional meeting ID to scope search")
    repository_id: GitHubID | None = None
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    history: list[ChatMessage] = Field(default_factory=list, max_length=6)
    summary: str | None = Field(default=None, max_length=2000)
    overflow_history: list[ChatMessage] = Field(default_factory=list, max_length=20)
    session_id: UUID | None = Field(default=None, description="Optional chat session ID for persistent history")

    @model_validator(mode="after")
    def validate_scope(self):
        if self.mode != "meetings" and self.meeting_id is not None:
            raise ValueError("Select Meetings to use a meeting.")
        if self.mode != "github" and self.repository_id is not None:
            raise ValueError("Select GitHub to use a repository.")
        return self


class GitHubChatAction(BaseModel):
    id: GitHubAction
    label: str
    mode: Literal["read", "write"]


class GitHubChatRepository(BaseModel):
    repository_id: GitHubID
    full_name: str
    level: Literal["read", "write"]
    actions: list[GitHubChatAction]


class GitHubChatAccess(BaseModel):
    configured: bool
    repositories: list[GitHubChatRepository]


class GitHubDraft(BaseModel):
    id: UUID
    repository: str
    action: GitHubWrite
    title: str | None = None
    issue_number: int | None = None
    body: str
    branch_name: str | None = None
    base_branch: str | None = None
    pr_title: str | None = None
    changes: list[GitHubFileChange] | None = None
    task_id: UUID | None = None


class GitHubChatLink(BaseModel):
    label: str
    url: str


class SlackDraft(BaseModel):
    id: UUID
    action: Literal["send_message", "notify_member", "publish_report"]
    channel_id: str | None = None
    channel_name: str | None = None
    target_user_id: UUID | None = None
    target_label: str | None = None
    title: str | None = None
    body: str
    repository_id: GitHubID | None = None
    task_id: UUID | None = None


class ChatCitation(BaseModel):
    source_type: str = Field(..., description="'meeting', 'transcript', 'decision', 'action', 'task'")
    meeting_id: str | None = Field(default=None, description="Referenced meeting UUID if applicable")
    meeting_title: str | None = Field(default=None, description="Title of the referenced meeting")
    task_id: str | None = Field(default=None, description="Referenced task UUID if applicable")
    task_title: str | None = Field(default=None, description="Title of the referenced task")
    task_status: str | None = Field(default=None, description="Status of the task (todo, in_progress, blocked, done)")
    speaker: str | None = Field(default=None, description="Speaker name from transcript if available")
    excerpt: str = Field(..., description="Verbatim quote or factual grounding text")


class ChatResponse(BaseModel):
    answer: str = Field(..., description="Assistant answer formatted in markdown")
    citations: list[ChatCitation] = Field(default_factory=list, description="Supporting citations and excerpts")
    suggested_followups: list[str] = Field(default_factory=list, description="Suggested follow-up questions")
    meeting_context_count: int = Field(default=0, description="Number of meetings included in context")
    session_id: UUID | None = Field(default=None, description="Active session ID if persisted")
    github_draft: GitHubDraft | None = None
    slack_draft: SlackDraft | None = None
    github_links: list[GitHubChatLink] = Field(default_factory=list)
    conversation_summary: str | None = None


class ChatSessionSummary(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    selected_meeting_id: UUID | None = None
    created_at: str
    updated_at: str


class ChatMessageRecord(BaseModel):
    id: UUID
    session_id: UUID
    role: str
    content: str
    citations: list[ChatCitation] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    created_at: str


class ChatSessionDetail(BaseModel):
    id: UUID
    workspace_id: UUID
    title: str
    selected_meeting_id: UUID | None = None
    created_at: str
    updated_at: str
    messages: list[ChatMessageRecord] = Field(default_factory=list)


class CreateSessionRequest(BaseModel):
    workspace_id: UUID
    title: str = "New Conversation"
    selected_meeting_id: UUID | None = None


class UpdateSessionRequest(BaseModel):
    title: str | None = None
    selected_meeting_id: UUID | None = None


# ==============================================================================
# Phase 1: Workspace Chat Channel & Membership Management Schemas
# ==============================================================================

class UpdateChannelRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80, description="New channel name (slugified)")
    topic: str | None = Field(default=None, max_length=250, description="Channel topic")
    description: str | None = Field(default=None, max_length=1000, description="Channel description")
    is_private: bool | None = Field(default=None, description="Change channel privacy (public <-> private)")


class ChannelResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    type: str
    name: str
    topic: str | None = None
    description: str | None = None
    is_private: bool
    created_by: UUID | None = None
    created_at: str
    updated_at: str


class ChannelDiscoveryItem(BaseModel):
    id: UUID
    workspace_id: UUID
    name: str
    topic: str | None = None
    description: str | None = None
    is_private: bool
    created_at: str
    created_by: UUID | None = None
    member_count: int = 0
    is_member: bool = False


class AddChannelMemberRequest(BaseModel):
    user_id: UUID = Field(..., description="Target workspace user ID to add to channel")


class ChannelMemberProfile(BaseModel):
    id: UUID
    display_name: str
    email: str
    avatar_url: str | None = None


class ChannelMemberItem(BaseModel):
    conversation_id: UUID
    user_id: UUID
    joined_at: str
    last_read_at: str
    is_creator: bool = False
    profile: ChannelMemberProfile


# ==============================================================================
# Phases 2–4: Workspace Search, Group Conversations, and Pinning Schemas
# ==============================================================================

class ChatMessageSearchResult(BaseModel):
    id: UUID
    conversation_id: UUID
    conversation_name: str
    conversation_type: str = "channel"
    is_private: bool = False
    sender_id: UUID
    sender_name: str
    sender_avatar: str | None = None
    content: str
    created_at: str


class CreateGroupConversationRequest(BaseModel):
    participant_ids: list[UUID] = Field(..., min_length=2, max_length=50, description="List of workspace user IDs (at least 2 others)")
    name: str | None = Field(default=None, max_length=100, description="Optional custom display name for group chat")


class GroupConversationResponse(BaseModel):
    id: UUID
    workspace_id: UUID
    type: str = "dm"
    name: str | None = None
    is_private: bool = True
    participant_ids: list[UUID]
    created_by: UUID | None = None
    created_at: str


class PinMessageResponse(BaseModel):
    id: UUID
    conversation_id: UUID
    message_id: UUID
    pinned_by: UUID
    created_at: str


class PinnedMessageItem(BaseModel):
    id: UUID
    conversation_id: UUID
    message_id: UUID
    pinned_by: UUID
    pinned_by_name: str | None = None
    pinned_at: str
    message_content: str
    message_sender_id: UUID
    message_sender_name: str
    message_created_at: str
    is_sticker: bool = False


class ChatMentionNotificationResponse(BaseModel):
    id: UUID
    user_id: UUID
    workspace_id: UUID | None = None
    conversation_id: UUID | None = None
    conversation_name: str | None = None
    conversation_type: str | None = None
    message_id: UUID | None = None
    sender_id: UUID | None = None
    sender_name: str | None = None
    sender_avatar: str | None = None
    event_type: str = "chat_mention"
    title: str
    body: str | None = None
    is_read: bool = False
    read_at: str | None = None
    created_at: str


class CreateMessageMentionsResponse(BaseModel):
    message_id: UUID
    notified_user_ids: list[UUID] = Field(default_factory=list)
    notifications: list[ChatMentionNotificationResponse] = Field(default_factory=list)


class MarkNotificationsReadRequest(BaseModel):
    workspace_id: UUID | None = None
