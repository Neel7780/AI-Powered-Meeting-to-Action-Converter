"""Task work submission and authorised access to private attachments."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from app.api.meetings import _check_private_meeting_access
from app.core.deps import ORGANISER_ROLES, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.services.task_submissions import SUBMISSIONS_BUCKET, send_submission_email

router = APIRouter(prefix="/{workspace_id}/tasks/{task_id}/submissions")
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
SUBMISSION_FIELDS = "id, task_id, submitted_by, link_url, attachments, created_at, submitted_at"


class UploadFileRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0, le=MAX_FILE_BYTES)

    @field_validator("name")
    @classmethod
    def clean_name(cls, name: str) -> str:
        name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
        if not name or name in (".", "..") or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ValueError("Provide a valid file name.")
        return name


class StartSubmission(BaseModel):
    id: UUID
    link: HttpUrl | None = None
    files: list[UploadFileRequest] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def check_contents(self):
        if not self.link and not self.files:
            raise ValueError("Add a link or at least one file.")
        if self.link and (self.link.username is not None or self.link.password is not None):
            raise ValueError("Use a link without embedded credentials.")
        if sum(file.size_bytes for file in self.files) > MAX_TOTAL_BYTES:
            raise ValueError("Attachments must total 50 MB or less.")
        return self


class Attachment(BaseModel):
    id: UUID
    name: str
    size_bytes: int


class Submission(BaseModel):
    id: UUID
    submitted_by: UUID | None
    submitter_name: str
    submitted_at: datetime
    link_url: str | None
    attachments: list[Attachment]


class SubmissionList(BaseModel):
    can_submit: bool
    can_review: bool
    items: list[Submission]
    has_more: bool


class PendingUpload(BaseModel):
    index: int
    path: str
    token: str


class PreparedSubmission(BaseModel):
    uploads: list[PendingUpload]
    submitted: bool


class TaskSubmissionAccess:
    def __init__(self, workspace_id: UUID, task_id: UUID, user: CurrentUser):
        role = require_role(workspace_id, WORKSPACE_ROLES, user)
        self.db = get_supabase_client()
        self.task_id = str(task_id)
        self.user_id = str(user.id)
        task = self.db.table("tasks").select("meeting_id").eq("id", self.task_id).eq(
            "workspace_id", str(workspace_id)
        ).execute().data
        if not task:
            raise HTTPException(404, "Task not found.")
        meeting = self.db.table("meetings").select("id, visibility, organiser_id").eq(
            "id", task[0]["meeting_id"]
        ).eq("workspace_id", str(workspace_id)).eq("lifecycle", "active").execute().data
        if not meeting:
            raise HTTPException(404, "Task not found.")
        _check_private_meeting_access(self.db, meeting[0], user)
        self.can_review = role in ORGANISER_ROLES or meeting[0]["organiser_id"] == self.user_id
        self.can_submit = bool(
            self.db.table("task_assignees").select("task_id").eq("task_id", self.task_id).eq(
                "user_id", self.user_id
            ).limit(1).execute().data
        )

    def require_assignee(self):
        if not self.can_submit:
            raise HTTPException(403, "Only assignees can submit work for this task.")

    def visible_submissions(self):
        query = self.db.table("task_submissions").select(SUBMISSION_FIELDS).eq(
            "task_id", self.task_id
        ).not_.is_("submitted_at", "null")
        return query if self.can_review else query.eq("submitted_by", self.user_id)


@router.get("", response_model=SubmissionList)
def list_task_submissions(
    workspace_id: UUID, task_id: UUID, offset: int = 0, user: CurrentUser = Depends(get_current_user),
) -> SubmissionList:
    access = TaskSubmissionAccess(workspace_id, task_id, user)
    if offset < 0:
        raise HTTPException(422, "Invalid submission offset.")
    page_size = 30
    rows = access.visible_submissions().order("submitted_at", desc=True).order("id", desc=True).range(
        offset, offset + page_size
    ).execute().data
    submitters = {row["submitted_by"] for row in rows[:page_size] if row["submitted_by"]}
    profiles = (
        access.db.table("profiles").select("id, display_name").in_("id", list(submitters)).execute().data
        if submitters else []
    )
    names = {profile["id"]: profile.get("display_name") for profile in profiles}
    return SubmissionList(
        can_submit=access.can_submit,
        can_review=access.can_review,
        items=[
            Submission(submitter_name=names.get(row["submitted_by"]) or "Workspace member", **row)
            for row in rows[:page_size]
        ],
        has_more=len(rows) > page_size,
    )


@router.post("", response_model=PreparedSubmission)
def prepare_task_submission(
    workspace_id: UUID, task_id: UUID, payload: StartSubmission, response: Response,
    user: CurrentUser = Depends(get_current_user),
) -> PreparedSubmission:
    access = TaskSubmissionAccess(workspace_id, task_id, user)
    access.require_assignee()
    response.headers["Cache-Control"] = "no-store"
    submission_id = str(payload.id)
    link = str(payload.link) if payload.link else None
    if link and len(link) > 2048:
        raise HTTPException(422, "The link must be 2048 characters or fewer.")
    attachments = []
    for file in payload.files:
        attachment_id = uuid4()
        attachments.append({
            **file.model_dump(),
            "id": str(attachment_id),
            "path": f"{workspace_id}/{task_id}/{submission_id}/{attachment_id}",
        })
    # Do not overwrite an existing reservation when a request is retried.
    inserted = access.db.table("task_submissions").upsert({
        "id": submission_id,
        "task_id": access.task_id,
        "submitted_by": access.user_id,
        "link_url": link,
        "attachments": attachments,
    }, on_conflict="id", ignore_duplicates=True).execute().data
    if inserted:
        row = inserted[0]
        missing = {attachment["path"] for attachment in row["attachments"]}
    else:
        rows = access.db.table("task_submissions").select(SUBMISSION_FIELDS).eq("id", submission_id).eq(
            "task_id", access.task_id
        ).eq("submitted_by", access.user_id).execute().data
        if not rows:
            raise HTTPException(409, "This submission ID is already in use.")
        row = rows[0]
        existing_files = [
            UploadFileRequest(name=item["name"], size_bytes=item["size_bytes"]) for item in row["attachments"]
        ]
        if link != row["link_url"] or payload.files != existing_files:
            raise HTTPException(409, "The submission changed. Start a new upload.")
        if row["submitted_at"]:
            return PreparedSubmission(uploads=[], submitted=True)
        created_at = datetime.fromisoformat(row["created_at"])
        if datetime.now(UTC) - created_at >= timedelta(hours=24):
            raise HTTPException(410, "This upload expired. Select your files and start again.")
        missing = set(access.db.rpc("get_task_submission_missing_uploads", {
            "p_submission_id": submission_id,
        }).execute().data)

    bucket = access.db.storage.from_(SUBMISSIONS_BUCKET)
    uploads = [
        PendingUpload(index=index, path=item["path"], token=bucket.create_signed_upload_url(item["path"])["token"])
        for index, item in enumerate(row["attachments"])
        if item["path"] in missing
    ]
    return PreparedSubmission(uploads=uploads, submitted=False)


@router.patch("/{submission_id}", status_code=204)
def finalize_task_submission(
    workspace_id: UUID, task_id: UUID, submission_id: UUID, background: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
) -> None:
    access = TaskSubmissionAccess(workspace_id, task_id, user)
    access.require_assignee()
    try:
        changed = access.db.rpc("finalize_task_submission", {
            "p_submission_id": str(submission_id),
            "p_task_id": access.task_id,
            "p_actor_id": access.user_id,
        }).execute().data
    except APIError as exc:
        if exc.code == "P0002":
            raise HTTPException(404, exc.message) from exc
        if exc.code == "22023":
            raise HTTPException(409, exc.message) from exc
        raise
    if changed:
        background.add_task(send_submission_email, str(submission_id))


@router.get("/{submission_id}/files/{attachment_id}")
def get_submission_download(
    workspace_id: UUID, task_id: UUID, submission_id: UUID, attachment_id: UUID, response: Response,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, str]:
    access = TaskSubmissionAccess(workspace_id, task_id, user)
    row = access.visible_submissions().eq("id", str(submission_id)).limit(1).execute().data
    attachments = row[0]["attachments"] if row else []
    attachment = next((file for file in attachments if file["id"] == str(attachment_id)), None)
    if not attachment:
        raise HTTPException(404, "Attachment not found.")
    response.headers["Cache-Control"] = "no-store"
    url = access.db.storage.from_(SUBMISSIONS_BUCKET).create_signed_url(
        attachment["path"], 300, {"download": attachment["name"]},
    )
    if not url["signedURL"]:
        raise HTTPException(404, "The stored file could not be found.")
    return {"url": url["signedURL"]}
