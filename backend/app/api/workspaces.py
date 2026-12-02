import secrets
import hashlib
import logging
from datetime import datetime, timezone, timedelta
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, status

from app.core.supabase import get_supabase_client
from app.core.deps import (
    ADMIN_ROLES,
    DEV_USER_ID,
    OWNER_ROLES,
    WORKSPACE_ROLES,
    CurrentUser,
    get_current_user,
    require_role,
)
from app.schemas.workspaces import (
    DEFAULT_EMPLOYEE_PERFORMANCE_VISIBILITY,
    InviteCreateRequest,
    InviteCreateResponse,
    JoinWorkspaceRequest,
    JoinWorkspaceResponse,
    MemberRoleUpdateRequest,
    MemberRoleUpdateResponse,
    StorageCleanupItem,
    WorkspaceDeleteRequest,
    WorkspaceDeleteResponse,
    WorkspaceDetailResponse,
    WorkspaceInviteCodeResponse,
    WorkspaceTransferOwnershipRequest,
    WorkspaceTransferOwnershipResponse,
    WorkspaceUpdateRequest,
)
from app.services.email import send_invite_email
from app.services.slack.events import workspace_has_active_slack
from app.services.slack.identity import auto_match_workspace_members
from app.core.config import settings

router = APIRouter()
logger = logging.getLogger(__name__)

CHAT_ATTACHMENTS_BUCKET = "chat-attachments"


def _is_missing_rpc_error(exc: Exception, fn_name: str) -> bool:
    msg = str(exc).lower()
    return fn_name.lower() in msg and (
        "could not find the function" in msg
        or "does not exist" in msg
        or "pgrst202" in msg
    )


def is_valid_workspace_storage_path(
    path: Any,
    workspace_id: str,
    parent_id: str | None = None,
) -> bool:
    """Verify storage_path is strictly scoped to workspace_id (and parent meeting/conversation)."""
    if not isinstance(path, str) or not path or "\\" in path or path.startswith("/"):
        return False
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if len(parts) < 3 or parts[0] != workspace_id:
        return False
    if parent_id is not None and parts[1] != parent_id:
        return False
    return True


def _collect_workspace_storage_paths(db: Any, workspace_id: str) -> dict[str, list[str]]:
    """Collect and validate storage object paths for a workspace before deleting DB records."""
    bucket_paths: dict[str, list[str]] = {
        settings.STORAGE_BUCKET_TRANSCRIPTS: [],
        CHAT_ATTACHMENTS_BUCKET: [],
    }

    meetings_res = (
        db.table("meetings")
        .select("id")
        .eq("workspace_id", workspace_id)
        .execute()
    )
    meeting_ids = [str(m["id"]) for m in (meetings_res.data or []) if m.get("id")]
    meeting_id_set = set(meeting_ids)
    if meeting_ids:
        transcripts_res = (
            db.table("transcripts")
            .select("meeting_id, storage_path")
            .in_("meeting_id", meeting_ids)
            .execute()
        )
        valid_transcript_paths: list[str] = []
        for row in transcripts_res.data or []:
            storage_path = row.get("storage_path")
            if not storage_path:
                continue
            meeting_id = str(row.get("meeting_id") or "")
            if meeting_id in meeting_id_set and is_valid_workspace_storage_path(
                storage_path, workspace_id, meeting_id
            ):
                valid_transcript_paths.append(storage_path)
            else:
                logger.warning(
                    "Skipping invalid transcript storage path for workspace %s meeting %s: %s",
                    workspace_id,
                    meeting_id,
                    storage_path,
                )
        bucket_paths[settings.STORAGE_BUCKET_TRANSCRIPTS] = list(
            dict.fromkeys(valid_transcript_paths)
        )

    conversations_res = (
        db.table("conversations")
        .select("id")
        .eq("workspace_id", workspace_id)
        .execute()
    )
    conversation_id_set = {
        str(c["id"]) for c in (conversations_res.data or []) if c.get("id")
    }

    attachments_res = (
        db.table("message_attachments")
        .select("conversation_id, workspace_id, storage_path")
        .eq("workspace_id", workspace_id)
        .execute()
    )
    valid_attachment_paths: list[str] = []
    for row in attachments_res.data or []:
        storage_path = row.get("storage_path")
        if not storage_path:
            continue
        conv_id = str(row.get("conversation_id") or "")
        row_ws_id = str(row.get("workspace_id") or workspace_id)
        if (
            row_ws_id == workspace_id
            and conv_id in conversation_id_set
            and is_valid_workspace_storage_path(storage_path, workspace_id, conv_id)
        ):
            valid_attachment_paths.append(storage_path)
        else:
            logger.warning(
                "Skipping invalid attachment storage path for workspace %s conversation %s: %s",
                workspace_id,
                conv_id,
                storage_path,
            )
    bucket_paths[CHAT_ATTACHMENTS_BUCKET] = list(dict.fromkeys(valid_attachment_paths))
    return bucket_paths


def _remove_bucket_paths(db: Any, bucket: str, paths: list[str]) -> None:
    res = db.storage.from_(bucket).remove(paths)
    if isinstance(res, dict) and res.get("error"):
        raise RuntimeError(str(res["error"]))


def remove_storage_paths_with_retry(
    db: Any,
    bucket_paths: dict[str, list[str]],
    max_attempts: int = 3,
) -> list[StorageCleanupItem]:
    """Delete collected storage paths after DB commit with retries and per-path fallback."""
    pending: list[StorageCleanupItem] = []

    for bucket, paths in bucket_paths.items():
        unique_paths = list(dict.fromkeys(p for p in paths if p))
        if not unique_paths:
            continue

        batch_succeeded = False
        for attempt in range(1, max_attempts + 1):
            try:
                _remove_bucket_paths(db, bucket, unique_paths)
                batch_succeeded = True
                break
            except Exception as exc:
                logger.warning(
                    "Storage cleanup attempt %d/%d failed for bucket %s: %s",
                    attempt,
                    max_attempts,
                    bucket,
                    exc,
                )

        if batch_succeeded:
            continue

        # Fall back to per-object removal so one failing path doesn't block others
        for path in unique_paths:
            try:
                _remove_bucket_paths(db, bucket, [path])
            except Exception as exc:
                logger.error(
                    "Storage cleanup exhausted retries for %s/%s: %s",
                    bucket,
                    path,
                    exc,
                )
                pending.append(StorageCleanupItem(bucket=bucket, path=path))

    return pending


@router.post("/join", response_model=JoinWorkspaceResponse)
def join_workspace_by_code(
    payload: JoinWorkspaceRequest,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
):
    """Join a workspace via its invitation code using the authoritative transactional DB RPC."""
    code = (payload.invite_code or "").strip().upper()
    if not code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a workspace invitation code",
        )

    db = get_supabase_client()
    try:
        res = db.rpc(
            "service_join_workspace_by_code",
            {
                "p_user_id": str(user.id),
                "p_invite_code": code,
            },
        ).execute()
    except Exception as exc:
        if _is_missing_rpc_error(exc, "service_join_workspace_by_code"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workspace invitation codes require the latest database migration to be applied.",
            ) from exc

        msg = str(exc).lower()
        if "authentication required" in msg:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            ) from exc

        logger.error("Join workspace RPC failed for user %s: %s", user.id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to join workspace",
        ) from exc

    data = res.data if isinstance(res.data, dict) else {}
    if not data.get("ok"):
        error_code = data.get("error_code")
        message = data.get("message") or "Unable to join workspace"

        if error_code == "rate_limited":
            retry_after = int(data.get("retry_after_seconds") or 60)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=message,
                headers={"Retry-After": str(retry_after)},
            )
        if error_code == "already_member":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=message,
            )
        if error_code == "invalid_code":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=message,
            )
        if error_code == "validation":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=message,
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=message,
        )

    ws_joined = str(data["workspace_id"])
    if workspace_has_active_slack(ws_joined, db=db):
        background_tasks.add_task(auto_match_workspace_members, ws_joined, target_user_id=user.id)

    return JoinWorkspaceResponse(
        workspace_id=ws_joined,
        workspace_name=str(data["workspace_name"]),
        role="member",
    )


@router.get("/{workspace_id}/invite-code", response_model=WorkspaceInviteCodeResponse)
def get_workspace_invite_code(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Retrieve the active workspace invitation code (owner/admin only)."""
    require_role(workspace_id, ADMIN_ROLES, user)

    db = get_supabase_client()
    try:
        res = db.rpc(
            "service_get_workspace_invite_code",
            {
                "p_workspace_id": str(workspace_id),
                "p_actor_id": str(user.id),
            },
        ).execute()
    except Exception as exc:
        if _is_missing_rpc_error(exc, "service_get_workspace_invite_code"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workspace invitation codes require the latest database migration to be applied.",
            ) from exc

        msg = str(exc).lower()
        if "only workspace administrators" in msg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only workspace administrators can view the invitation code",
            ) from exc
        if "workspace not found" in msg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found",
            ) from exc

        logger.error("Get invite code RPC failed for workspace %s: %s", workspace_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load invitation code",
        ) from exc

    invite_code = res.data if isinstance(res.data, str) else None
    if not invite_code:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    return WorkspaceInviteCodeResponse(
        workspace_id=str(workspace_id),
        invite_code=invite_code,
    )


@router.post("/{workspace_id}/invite-code/regenerate", response_model=WorkspaceInviteCodeResponse)
def regenerate_workspace_invite_code(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Rotate the workspace invitation code in a single locked transaction (owner/admin only)."""
    require_role(workspace_id, ADMIN_ROLES, user)

    db = get_supabase_client()
    try:
        res = db.rpc(
            "service_regenerate_workspace_invite_code",
            {
                "p_workspace_id": str(workspace_id),
                "p_actor_id": str(user.id),
            },
        ).execute()
    except Exception as exc:
        if _is_missing_rpc_error(exc, "service_regenerate_workspace_invite_code"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workspace invitation codes require the latest database migration to be applied.",
            ) from exc

        msg = str(exc).lower()
        if "only workspace administrators" in msg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only workspace administrators can regenerate the invitation code",
            ) from exc
        if "workspace not found" in msg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found",
            ) from exc

        logger.error("Regenerate invite code RPC failed for workspace %s: %s", workspace_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to regenerate invitation code",
        ) from exc

    new_code = res.data if isinstance(res.data, str) else None
    if not new_code:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to regenerate invitation code",
        )

    return WorkspaceInviteCodeResponse(
        workspace_id=str(workspace_id),
        invite_code=new_code,
    )


@router.get("/{workspace_id}", response_model=WorkspaceDetailResponse)
def get_workspace_details(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
):
    """Fetch workspace metadata and settings for an authenticated workspace member."""
    caller_role = require_role(workspace_id, WORKSPACE_ROLES, user)

    if settings.ENVIRONMENT == "development" and user.id == DEV_USER_ID:
        return WorkspaceDetailResponse(
            id=str(workspace_id),
            name="ActionPulse Engineering Workspace",
            retention_days=90,
            created_by=str(DEV_USER_ID),
            created_at=None,
            updated_at=None,
            role=caller_role,
        )

    db = get_supabase_client()
    ws_res = (
        db.table("workspaces")
        .select("id, name, retention_days, employee_performance_visibility, created_by, created_at, updated_at")
        .eq("id", str(workspace_id))
        .execute()
    )
    if not ws_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    ws = ws_res.data[0]
    return WorkspaceDetailResponse(
        id=str(ws["id"]),
        name=ws["name"],
        retention_days=int(ws.get("retention_days") or 90),
        employee_performance_visibility=ws["employee_performance_visibility"],
        created_by=str(ws["created_by"]) if ws.get("created_by") else None,
        created_at=ws.get("created_at"),
        updated_at=ws.get("updated_at"),
        role=caller_role,
    )


@router.patch("/{workspace_id}", response_model=WorkspaceDetailResponse)
def update_workspace(
    workspace_id: UUID,
    payload: WorkspaceUpdateRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Update workspace settings. Owner or Admin only."""
    caller_role = require_role(workspace_id, ADMIN_ROLES, user)

    updates: dict[str, Any] = {}
    if payload.name is not None:
        trimmed_name = payload.name.strip()
        if not (1 <= len(trimmed_name) <= 120):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Workspace name must be between 1 and 120 characters.",
            )
        updates["name"] = trimmed_name

    if payload.retention_days is not None:
        updates["retention_days"] = payload.retention_days

    if payload.employee_performance_visibility is not None:
        updates["employee_performance_visibility"] = payload.employee_performance_visibility

    if not updates:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No workspace updates provided.",
        )

    if settings.ENVIRONMENT == "development" and user.id == DEV_USER_ID:
        return WorkspaceDetailResponse(
            id=str(workspace_id),
            name=updates.get("name", "ActionPulse Engineering Workspace"),
            retention_days=int(updates.get("retention_days", 90)),
            employee_performance_visibility=updates.get(
                "employee_performance_visibility", DEFAULT_EMPLOYEE_PERFORMANCE_VISIBILITY
            ),
            created_by=str(DEV_USER_ID),
            created_at=None,
            updated_at=datetime.now(timezone.utc).isoformat(),
            role=caller_role,
        )

    db = get_supabase_client()
    update_res = (
        db.table("workspaces")
        .update(updates)
        .eq("id", str(workspace_id))
        .execute()
    )
    if not update_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    ws = update_res.data[0]
    return WorkspaceDetailResponse(
        id=str(ws["id"]),
        name=ws["name"],
        retention_days=int(ws.get("retention_days") or 90),
        employee_performance_visibility=ws["employee_performance_visibility"],
        created_by=str(ws["created_by"]) if ws.get("created_by") else None,
        created_at=ws.get("created_at"),
        updated_at=ws.get("updated_at"),
        role=caller_role,
    )


@router.post("/{workspace_id}/transfer-ownership", response_model=WorkspaceTransferOwnershipResponse)
def transfer_workspace_ownership(
    workspace_id: UUID,
    payload: WorkspaceTransferOwnershipRequest,
    user: CurrentUser = Depends(get_current_user),
):
    """Transfer workspace ownership to another member. Current owner becomes admin."""
    require_role(workspace_id, OWNER_ROLES, user)

    if payload.new_owner_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected member is already the workspace owner.",
        )

    db = get_supabase_client()
    target_res = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", str(workspace_id))
        .eq("user_id", str(payload.new_owner_id))
        .execute()
    )
    if not target_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user is not a member of this workspace.",
        )

    try:
        db.rpc(
            "transfer_workspace_ownership",
            {
                "p_workspace_id": str(workspace_id),
                "p_new_owner_id": str(payload.new_owner_id),
                "p_current_owner_id": str(user.id),
            },
        ).execute()
    except Exception as exc:
        if _is_missing_rpc_error(exc, "transfer_workspace_ownership"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workspace ownership transfer requires the latest database migration to be applied.",
            ) from exc

        msg = str(exc).lower()
        if "only the workspace owner" in msg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the workspace owner can transfer ownership.",
            ) from exc
        if "not a member" in msg or "workspace not found" in msg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace or target member not found.",
            ) from exc
        if "already the workspace owner" in msg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected member is already the workspace owner.",
            ) from exc

        logger.error("Ownership transfer RPC failed for workspace %s: %s", workspace_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to transfer workspace ownership.",
        ) from exc

    return WorkspaceTransferOwnershipResponse(
        workspace_id=str(workspace_id),
        previous_owner_id=str(user.id),
        new_owner_id=str(payload.new_owner_id),
        role="admin",
    )


@router.delete("/{workspace_id}", response_model=WorkspaceDeleteResponse)
def delete_workspace(
    workspace_id: UUID,
    payload: WorkspaceDeleteRequest | None = Body(default=None),
    confirm_name: str | None = Query(default=None),
    user: CurrentUser = Depends(get_current_user),
):
    """Permanently delete a workspace and all associated data. Owner only."""
    require_role(workspace_id, OWNER_ROLES, user)

    provided_name = (payload.confirm_name if payload else confirm_name) or ""
    provided_name = provided_name.strip()
    if not provided_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Workspace name confirmation is required.",
        )

    if settings.ENVIRONMENT == "development" and user.id == DEV_USER_ID:
        return WorkspaceDeleteResponse(
            workspace_id=str(workspace_id),
            deleted=True,
            name=provided_name,
        )

    db = get_supabase_client()
    ws_res = (
        db.table("workspaces")
        .select("id, name")
        .eq("id", str(workspace_id))
        .execute()
    )
    if not ws_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )

    actual_name = (ws_res.data[0].get("name") or "").strip()
    if provided_name != actual_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation name does not match the workspace name.",
        )

    # Collect storage paths BEFORE deleting DB records, and only remove files
    # after the transactional delete_workspace RPC succeeds.
    try:
        bucket_paths = _collect_workspace_storage_paths(db, str(workspace_id))
    except Exception as exc:
        logger.error("Failed to collect storage paths for workspace %s: %s", workspace_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to inspect workspace files before deletion.",
        ) from exc

    try:
        db.rpc(
            "delete_workspace",
            {
                "p_workspace_id": str(workspace_id),
                "p_actor_id": str(user.id),
            },
        ).execute()
    except Exception as exc:
        if _is_missing_rpc_error(exc, "delete_workspace"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Workspace deletion requires the latest database migration to be applied.",
            ) from exc

        msg = str(exc).lower()
        if "only the workspace owner" in msg:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the workspace owner can delete this workspace.",
            ) from exc
        if "workspace not found" in msg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Workspace not found",
            ) from exc

        logger.error("Workspace deletion RPC failed for %s: %s", workspace_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete workspace.",
        ) from exc

    pending_paths = remove_storage_paths_with_retry(db, bucket_paths)

    return WorkspaceDeleteResponse(
        workspace_id=str(workspace_id),
        deleted=True,
        name=actual_name,
        storage_cleanup_ok=len(pending_paths) == 0,
        pending_storage_paths=pending_paths,
    )


@router.post("/{workspace_id}/invites", response_model=InviteCreateResponse, status_code=status.HTTP_201_CREATED)
def create_invite(
    workspace_id: UUID,
    invite_req: InviteCreateRequest,
    user: CurrentUser = Depends(get_current_user)
):
    # 1. Require Admin or Owner Role
    require_role(workspace_id, ADMIN_ROLES, user)
    
    clean_email = str(invite_req.email).strip().lower()
    
    db = get_supabase_client()
    
    # Check if the user is already a member of the workspace
    # We query the `profiles` table to find the user's ID by email, 
    # then check `workspace_members`
    profile_res = db.table("profiles").select("id").eq("email", clean_email).execute()
    if profile_res.data:
        member_id = profile_res.data[0]["id"]
        member_check = (
            db.table("workspace_members")
            .select("role")
            .eq("workspace_id", str(workspace_id))
            .eq("user_id", member_id)
            .execute()
        )
        if member_check.data:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, 
                detail="User is already a member of this workspace"
            )
    
    # 2. Rate limit: check if > 20 invites in the last 24 hours for this workspace
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    recent_invites = (
        db.table("workspace_invites")
        .select("id", count="exact")
        .eq("workspace_id", str(workspace_id))
        .gte("created_at", yesterday)
        .execute()
    )
    if recent_invites.count and recent_invites.count >= 20:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, 
            detail="Too many invites created in the last 24 hours"
        )
        
    # 3. Delete any pending invite for the same email (re-invitation logic)
    (
        db.table("workspace_invites")
        .delete()
        .eq("workspace_id", str(workspace_id))
        .eq("email", clean_email)
        .is_("accepted_at", "null")
        .execute()
    )
    
    # 4. Generate token and insert new invite
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    
    insert_res = db.table("workspace_invites").insert({
        "workspace_id": str(workspace_id),
        "email": clean_email,
        "role": invite_req.role,
        "token_hash": token_hash,
        "invited_by": str(user.id)
    }).execute()
    
    if not insert_res.data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, 
            detail="Failed to create invite"
        )
        
    new_invite = insert_res.data[0]
    invite_id = new_invite["id"]
    expires_at = new_invite["expires_at"]
    
    # Fetch workspace name to use in the email
    ws_res = db.table("workspaces").select("name").eq("id", str(workspace_id)).execute()
    workspace_name = ws_res.data[0]["name"] if ws_res.data else "the workspace"
    
    # Fetch inviter name from profile, fallback to email handle
    inviter_res = db.table("profiles").select("display_name").eq("id", str(user.id)).execute()
    inviter_name = None
    if inviter_res.data:
        inviter_name = inviter_res.data[0].get("display_name")
    if not inviter_name:
        inviter_name = user.email.split("@")[0]
        
    invite_link = f"{settings.APP_URL.rstrip('/')}/invite/{raw_token}"
    
    # 5. Send email
    try:
        send_invite_email(
            to=clean_email,
            workspace_name=workspace_name,
            inviter_name=inviter_name,
            link=invite_link
        )
    except Exception as e:
        logger.warning("Failed to send invite email to %s: %s", clean_email, e)
        logger.info("[INVITE LINK] %s", invite_link)
        # In production when email provider is explicitly configured, rollback and 502
        if settings.ENVIRONMENT == "production" and (settings.BREVO_API_KEY or settings.SMTP_HOST):
            db.table("workspace_invites").delete().eq("id", invite_id).execute()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to send invite email"
            )
        # Otherwise keep the invite row in DB so teammates can still join via invite link
        
    return InviteCreateResponse(
        id=invite_id,
        email=clean_email,
        role=new_invite["role"],
        expires_at=expires_at
    )


@router.patch("/{workspace_id}/members/{member_id}/role", response_model=MemberRoleUpdateResponse)
def update_member_role(
    workspace_id: UUID,
    member_id: UUID,
    payload: MemberRoleUpdateRequest,
    user: CurrentUser = Depends(get_current_user)
):
    caller_role = require_role(workspace_id, ADMIN_ROLES, user)

    db = get_supabase_client()

    # Check target member exists
    target_res = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", str(workspace_id))
        .eq("user_id", str(member_id))
        .execute()
    )
    if not target_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Member not found in workspace"
        )
    target_current_role = target_res.data[0]["role"]

    if target_current_role == "owner":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Transfer workspace ownership before changing the owner's role.",
        )

    # Owner restriction: Only the workspace owner can make a member admin or modify an admin/owner
    if payload.role == "admin" or target_current_role in ("admin", "owner"):
        if caller_role != "owner":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only the workspace owner can make a member admin or modify an admin role."
            )

    # Update role
    update_res = (
        db.table("workspace_members")
        .update({"role": payload.role})
        .eq("workspace_id", str(workspace_id))
        .eq("user_id", str(member_id))
        .execute()
    )
    if not update_res.data:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update member role"
        )

    return MemberRoleUpdateResponse(
        workspace_id=str(workspace_id),
        user_id=str(member_id),
        role=payload.role
    )
