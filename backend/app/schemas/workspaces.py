from typing import Literal
from uuid import UUID
from pydantic import BaseModel, EmailStr, Field

RetentionDays = Literal[30, 90, 180, 365]
EmployeePerformanceVisibility = Literal["admins", "organisers", "members"]
DEFAULT_EMPLOYEE_PERFORMANCE_VISIBILITY = "organisers"


class InviteCreateRequest(BaseModel):
    email: EmailStr
    role: Literal["member", "organiser"]


class InviteCreateResponse(BaseModel):
    id: str
    email: EmailStr
    role: str
    expires_at: str


class MemberRoleUpdateRequest(BaseModel):
    role: Literal["admin", "organiser", "member"]


class MemberRoleUpdateResponse(BaseModel):
    workspace_id: str
    user_id: str
    role: str


class JoinWorkspaceRequest(BaseModel):
    invite_code: str


class JoinWorkspaceResponse(BaseModel):
    workspace_id: str
    workspace_name: str
    role: Literal["member"]


class WorkspaceInviteCodeResponse(BaseModel):
    workspace_id: str
    invite_code: str


class WorkspaceDetailResponse(BaseModel):
    id: str
    name: str
    retention_days: int = 90
    employee_performance_visibility: EmployeePerformanceVisibility = DEFAULT_EMPLOYEE_PERFORMANCE_VISIBILITY
    created_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    role: str


class WorkspaceUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    retention_days: RetentionDays | None = None
    employee_performance_visibility: EmployeePerformanceVisibility | None = None


class WorkspaceTransferOwnershipRequest(BaseModel):
    new_owner_id: UUID


class WorkspaceTransferOwnershipResponse(BaseModel):
    workspace_id: str
    previous_owner_id: str
    new_owner_id: str
    role: str = "admin"


class WorkspaceDeleteRequest(BaseModel):
    confirm_name: str = Field(..., min_length=1, max_length=120)


class StorageCleanupItem(BaseModel):
    bucket: str
    path: str


class WorkspaceDeleteResponse(BaseModel):
    workspace_id: str
    deleted: bool = True
    name: str
    storage_cleanup_ok: bool = True
    pending_storage_paths: list[StorageCleanupItem] = Field(default_factory=list)
