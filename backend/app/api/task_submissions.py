"""Task work submission and authorised access to private attachments."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from postgrest.exceptions import APIError
from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from app.api.meetings import _check_private_meeting_access
from app.core.deps import ORGANISER_ROLES, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.services.slack.events import enqueue_outbox_event, workspace_has_active_slack
from app.services.slack.outbox_worker import process_slack_outbox
from app.services.task_submissions import SUBMISSIONS_BUCKET, send_submission_email

router = APIRouter(prefix="/{workspace_id}/tasks/{task_id}/submissions")
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
SUBMISSION_FIELDS = (
    "id, task_id, submitted_by, link_url, attachments, created_at, submitted_at, "
    "replaces_submission_id, retained_attachment_ids"
)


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
    replaces_submission_id: UUID | None = None
    retain_attachment_ids: list[UUID] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def check_contents(self):
        if not self.link and not self.files and not self.retain_attachment_ids:
            raise ValueError("Add a link or at least one file.")
        if self.retain_attachment_ids and not self.replaces_submission_id:
            raise ValueError("Existing files can only be kept when modifying a submission.")
        if (
            len(self.retain_attachment_ids) != len(set(self.retain_attachment_ids))
            or len(self.retain_attachment_ids) + len(self.files) > 5
        ):
            raise ValueError("Select up to five distinct attachments.")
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
    my_submission: Submission | None
    marked_done: bool
    done_without_files: list[str]


class MarkDoneRequest(BaseModel):
    done: bool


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
        ).eq("is_current", True)
        return query if self.can_review else query.eq("submitted_by", self.user_id)

    def current_submission(self) -> dict | None:
        rows = self.visible_submissions().eq("submitted_by", self.user_id).limit(1).execute().data
        return rows[0] if rows else None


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
    own = access.current_submission() if access.can_submit else None
    done_query = access.db.table("task_work_done").select("user_id").eq("task_id", access.task_id)
    marks = (done_query if access.can_review else done_query.eq("user_id", access.user_id)).execute().data
    mark_ids = {row["user_id"] for row in marks}
    with_work = (
        access.visible_submissions().in_("submitted_by", list(mark_ids)).execute().data
        if mark_ids else []
    )
    done_only = mark_ids - {row["submitted_by"] for row in with_work}
    submitters = {row["submitted_by"] for row in rows[:page_size] if row["submitted_by"]} | done_only
    if own:
        submitters.add(access.user_id)
    profiles = (
        access.db.table("profiles").select("id, display_name").in_("id", list(submitters)).execute().data
        if submitters else []
    )
    names = {profile["id"]: profile.get("display_name") for profile in profiles}
    def display(row):
        return Submission(submitter_name=names.get(row["submitted_by"]) or "Workspace member", **row)

    return SubmissionList(
        can_submit=access.can_submit,
        can_review=access.can_review,
        items=[display(row) for row in rows[:page_size]],
        has_more=len(rows) > page_size,
        my_submission=display(own) if own else None,
        marked_done=access.user_id in mark_ids,
        done_without_files=sorted(names.get(user_id) or "Workspace member" for user_id in done_only),
    )


@router.put("/mark-done", status_code=204)
def mark_task_work_done(
    workspace_id: UUID, task_id: UUID, payload: MarkDoneRequest,
    user: CurrentUser = Depends(get_current_user),
) -> None:
    access = TaskSubmissionAccess(workspace_id, task_id, user)
    access.require_assignee()
    table = access.db.table("task_work_done")
    if payload.done:
        try:
            table.upsert({"task_id": access.task_id, "user_id": access.user_id}, ignore_duplicates=True).execute()
        except APIError as exc:
            if exc.code == "23503":
                raise HTTPException(403, "Only assignees can mark work done.") from exc
            raise
    else:
        table.delete().eq("task_id", access.task_id).eq("user_id", access.user_id).execute()


@router.post("", response_model=PreparedSubmission)
def prepare_task_submission(
    workspace_id: UUID, task_id: UUID, payload: StartSubmission, response: Response,
    user: CurrentUser = Depends(get_current_user),
) -> PreparedSubmission:
    access = TaskSubmissionAccess(workspace_id, task_id, user)
    access.require_assignee()
    response.headers["Cache-Control"] = "no-store"
    submission_id = str(payload.id)
    replaces = str(payload.replaces_submission_id) if payload.replaces_submission_id else None
    retain = [str(file_id) for file_id in payload.retain_attachment_ids]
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
    def reservation():
        return access.db.table("task_submissions").select(SUBMISSION_FIELDS).eq("id", submission_id).eq(
            "task_id", access.task_id
        ).eq("submitted_by", access.user_id).execute().data

    rows = reservation()
    inserted = []
    if not rows:
        current = access.current_submission()
        if (current["id"] if current else None) != replaces:
            raise HTTPException(409, "Reload the task and choose Modify submission to update existing work.")
        retained_files = [item for item in (current["attachments"] if current else []) if item["id"] in retain]
        if len(retained_files) != len(retain):
            raise HTTPException(422, "A file being kept does not belong to the current submission.")
        if sum(item["size_bytes"] for item in [*retained_files, *attachments]) > MAX_TOTAL_BYTES:
            raise HTTPException(422, "Attachments must total 50 MB or less.")
        inserted = access.db.table("task_submissions").upsert({
            "id": submission_id,
            "task_id": access.task_id,
            "submitted_by": access.user_id,
            "link_url": link,
            "attachments": attachments,
            "replaces_submission_id": replaces,
            "retained_attachment_ids": retain,
        }, on_conflict="id", ignore_duplicates=True).execute().data
    if inserted:
        row = inserted[0]
        missing = {attachment["path"] for attachment in row["attachments"]}
    else:
        rows = rows or reservation()
        if not rows:
            raise HTTPException(409, "This submission ID is already in use.")
        row = rows[0]
        existing_files = [
            UploadFileRequest(name=item["name"], size_bytes=item["size_bytes"])
            for item in row["attachments"] if item["id"] not in retain
        ]
        if (
            link != row["link_url"] or payload.files != existing_files or replaces != row["replaces_submission_id"]
            or retain != row["retained_attachment_ids"]
        ):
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
        if workspace_has_active_slack(workspace_id, db=access.db):
            enqueue_outbox_event(
                workspace_id,
                "task_submitted",
                entity_type="task",
                entity_id=task_id,
                actor_user_id=user.id,
                payload={"task_id": str(task_id), "submission_id": str(submission_id)},
                idempotency_key=f"task_submitted:{submission_id}",
                db=access.db,
            )
            background.add_task(process_slack_outbox, workspace_id)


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
