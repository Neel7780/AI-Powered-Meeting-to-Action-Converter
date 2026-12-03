"""Pydantic schemas for Candidate Items Review and Approval API (BE-4)."""

from datetime import date, datetime, time
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class ApproveItemUpdate(BaseModel):
    id: UUID = Field(..., description="ID of the extracted_items candidate to approve")
    task: str | None = Field(default=None, description="Edited task title. If omitted, retains extracted value")
    description: str | None = Field(default=None, description="Detailed task description or source excerpt")
    owner_user_id: UUID | None = Field(
        default=None, description="Assigned workspace member UUID. Null clears the owner"
    )
    deadline_utc: datetime | None = Field(default=None, description="Explicit deadline in UTC")
    deadline_date: date | None = Field(default=None, description="Edited due date in the meeting timezone; null clears it")
    deadline_time: time | None = Field(default=None, description="Optional local clock time for deadline_date")
    priority: Literal["low", "normal", "high", "urgent"] | None = Field(
        default=None, description="Task priority (low, normal, high, urgent)"
    )
    blocked_by_id: UUID | None = Field(
        default=None, description="Prerequisite candidate item UUID or existing task UUID"
    )
    execution_type: Literal["human", "agent"] | None = Field(
        default=None, description="Execution routing: human team member or automated AI agent"
    )
    github_repository_id: int | None = Field(
        default=None, gt=0, le=2**53 - 1, description="Optional connected GitHub repository ID for AI agent tasks"
    )

    @model_validator(mode="after")
    def validate_agent_fields(self):
        if self.deadline_time is not None and (self.deadline_date is None or self.deadline_time.tzinfo is not None):
            raise ValueError("A local deadline time requires a due date and no time zone offset")
        if self.execution_type == "agent" and self.owner_user_id is not None:
            raise ValueError("AI agent tasks cannot have a human owner_user_id")
        if self.github_repository_id is not None and self.execution_type == "human":
            raise ValueError("Human tasks cannot set github_repository_id")
        return self


class ApproveRequest(BaseModel):
    items: list[ApproveItemUpdate] = Field(..., min_length=1, description="List of candidate items to approve")


class ApproveResponse(BaseModel):
    approved: int
    task_ids: list[UUID]


class RejectRequest(BaseModel):
    item_ids: list[UUID] = Field(..., min_length=1, description="List of candidate item IDs to reject")
    reason: str | None = Field(default=None, max_length=500, description="Optional rejection rationale")


class RejectResponse(BaseModel):
    rejected: int


class RefineRequest(BaseModel):
    feedback: str = Field(..., min_length=2, max_length=1500, description="Manager feedback prompt for refining candidate items")


class RefineResponse(BaseModel):
    success: bool
    meeting_id: UUID
    refined_count: int
    message: str
