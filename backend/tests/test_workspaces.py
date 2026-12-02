import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock
from uuid import uuid4
from fastapi import HTTPException

# Assuming main.py exposes `app`
try:
    from main import app
except ImportError:
    # If main is in app.main
    from app.main import app

from app.core.deps import get_current_user, CurrentUser

client = TestClient(app)

def mock_get_current_user():
    return CurrentUser(id=uuid4(), email="admin@example.com")

def test_create_invite_non_admin_gets_403():
    app.dependency_overrides[get_current_user] = mock_get_current_user
    
    with patch("app.api.workspaces.require_role") as mock_req_role:
        mock_req_role.side_effect = HTTPException(status_code=403, detail="Insufficient permissions")
        
        ws_id = str(uuid4())
        response = client.post(f"/api/workspaces/{ws_id}/invites", json={
            "email": "test@example.com",
            "role": "member"
        })
        
        assert response.status_code == 403
        
    app.dependency_overrides.clear()

def test_create_invite_success():
    app.dependency_overrides[get_current_user] = mock_get_current_user
    
    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db, \
         patch("app.api.workspaces.send_invite_email") as mock_send_email:
        
        # Setup mock db
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        
        # User not in profile
        mock_db.table().select().eq().execute.return_value = MagicMock(data=[])
        
        # Rate limit count < 20
        mock_db.table().select().eq().gte().execute.return_value = MagicMock(count=0)
        
        # Insert success
        mock_db.table().insert().execute.return_value = MagicMock(data=[{
            "id": str(uuid4()),
            "role": "member",
            "expires_at": "2026-10-10T00:00:00Z"
        }])
        
        ws_id = str(uuid4())
        # Test with uppercase and extra space to verify normalization
        response = client.post(f"/api/workspaces/{ws_id}/invites", json={
            "email": "NewUser@example.com",
            "role": "member"
        })
        
        assert response.status_code == 201
        assert response.json()["email"] == "newuser@example.com"
        assert "id" in response.json()
        assert "token" not in response.json()  # Token must never be returned!
        
        mock_send_email.assert_called_once()
        
    app.dependency_overrides.clear()


def test_update_member_role_admin_cannot_make_admin():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        # Caller is an admin (not owner)
        mock_req_role.return_value = "admin"

        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        # Target member currently has role 'member'
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "member"}])

        ws_id = str(uuid4())
        member_id = str(uuid4())

        # Admin attempts to promote member to 'admin' -> MUST BE FORBIDDEN (403)
        response = client.patch(
            f"/api/workspaces/{ws_id}/members/{member_id}/role",
            json={"role": "admin"}
        )

        assert response.status_code == 403
        assert "owner" in response.json()["detail"].lower()

    app.dependency_overrides.clear()


def test_update_member_role_owner_can_make_admin():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        # Caller is the workspace owner
        mock_req_role.return_value = "owner"

        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        # Target member currently has role 'member'
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "member"}])
        # Update succeeds
        mock_db.table().update().eq().eq().execute.return_value = MagicMock(data=[{"role": "admin"}])

        ws_id = str(uuid4())
        member_id = str(uuid4())

        # Owner promotes member to 'admin' -> 200 OK
        response = client.patch(
            f"/api/workspaces/{ws_id}/members/{member_id}/role",
            json={"role": "admin"}
        )

        assert response.status_code == 200
        assert response.json()["role"] == "admin"
        assert response.json()["workspace_id"] == ws_id
        assert response.json()["user_id"] == member_id

    app.dependency_overrides.clear()


def test_update_member_role_admin_cannot_demote_admin():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        # Caller is an admin (not owner)
        mock_req_role.return_value = "admin"

        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        # Target member currently has role 'admin'
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "admin"}])

        ws_id = str(uuid4())
        member_id = str(uuid4())

        # Admin attempts to demote another admin to 'member' -> MUST BE FORBIDDEN (403)
        response = client.patch(
            f"/api/workspaces/{ws_id}/members/{member_id}/role",
            json={"role": "member"}
        )

        assert response.status_code == 403
        assert "owner" in response.json()["detail"].lower()

    app.dependency_overrides.clear()


def test_update_member_role_cannot_demote_owner_without_transfer():
    owner_user = CurrentUser(id=uuid4(), email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: owner_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "owner"}])

        ws_id = str(uuid4())
        response = client.patch(
            f"/api/workspaces/{ws_id}/members/{owner_user.id}/role",
            json={"role": "admin"},
        )

        assert response.status_code == 400
        assert "transfer" in response.json()["detail"].lower()
        mock_db.table().update.assert_not_called()

    app.dependency_overrides.clear()


def test_get_workspace_details_success():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "member"
        ws_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().execute.return_value = MagicMock(data=[{
            "id": ws_id,
            "name": "Engineering",
            "retention_days": 90,
            "created_by": str(uuid4()),
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-10-01T00:00:00Z",
        }])

        response = client.get(f"/api/workspaces/{ws_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == ws_id
        assert data["name"] == "Engineering"
        assert data["retention_days"] == 90
        assert data["role"] == "member"

    app.dependency_overrides.clear()


def test_update_workspace_success():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().update().eq().execute.return_value = MagicMock(data=[{
            "id": ws_id,
            "name": "Platform Core",
            "retention_days": 180,
            "created_by": str(uuid4()),
            "created_at": "2026-10-01T00:00:00Z",
            "updated_at": "2026-12-01T00:00:00Z",
        }])

        response = client.patch(
            f"/api/workspaces/{ws_id}",
            json={"name": "  Platform Core  ", "retention_days": 180},
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Platform Core"
        assert response.json()["retention_days"] == 180
        mock_db.table().update.assert_called_with({"name": "Platform Core", "retention_days": 180})

    app.dependency_overrides.clear()


def test_update_workspace_non_admin_forbidden():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role:
        mock_req_role.side_effect = HTTPException(status_code=403, detail="Forbidden")
        ws_id = str(uuid4())
        response = client.patch(f"/api/workspaces/{ws_id}", json={"name": "New Name"})
        assert response.status_code == 403

    app.dependency_overrides.clear()


def test_update_workspace_blank_name_rejected():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        response = client.patch(f"/api/workspaces/{ws_id}", json={"name": "   "})
        assert response.status_code == 422

    app.dependency_overrides.clear()


def test_transfer_workspace_ownership_success():
    owner_user = CurrentUser(id=uuid4(), email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: owner_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        new_owner_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "admin"}])
        mock_db.rpc().execute.return_value = MagicMock(data=None)

        response = client.post(
            f"/api/workspaces/{ws_id}/transfer-ownership",
            json={"new_owner_id": new_owner_id},
        )
        assert response.status_code == 200
        assert response.json() == {
            "workspace_id": ws_id,
            "previous_owner_id": str(owner_user.id),
            "new_owner_id": new_owner_id,
            "role": "admin",
        }

    app.dependency_overrides.clear()


def test_transfer_workspace_ownership_non_owner_forbidden():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role:
        mock_req_role.side_effect = HTTPException(status_code=403, detail="Forbidden")
        ws_id = str(uuid4())
        response = client.post(
            f"/api/workspaces/{ws_id}/transfer-ownership",
            json={"new_owner_id": str(uuid4())},
        )
        assert response.status_code == 403

    app.dependency_overrides.clear()


def test_transfer_workspace_ownership_missing_migration_no_fallback():
    owner_user = CurrentUser(id=uuid4(), email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: owner_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        new_owner_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "admin"}])
        mock_db.rpc().execute.side_effect = RuntimeError(
            "PGRST202: Could not find the function public.transfer_workspace_ownership"
        )

        response = client.post(
            f"/api/workspaces/{ws_id}/transfer-ownership",
            json={"new_owner_id": new_owner_id},
        )
        assert response.status_code == 503
        mock_db.table().update.assert_not_called()

    app.dependency_overrides.clear()


def test_transfer_workspace_ownership_overlapping_rejected_by_rpc():
    owner_user = CurrentUser(id=uuid4(), email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: owner_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        new_owner_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().eq().execute.return_value = MagicMock(data=[{"role": "member"}])
        mock_db.rpc().execute.side_effect = RuntimeError(
            "Only the workspace owner can transfer ownership"
        )

        response = client.post(
            f"/api/workspaces/{ws_id}/transfer-ownership",
            json={"new_owner_id": new_owner_id},
        )
        assert response.status_code == 403
        mock_db.table().update.assert_not_called()

    app.dependency_overrides.clear()


def test_delete_workspace_requires_matching_name():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().execute.return_value = MagicMock(data=[{
            "id": ws_id,
            "name": "Engineering Team",
        }])

        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Wrong Name"},
        )
        assert response.status_code == 400
        assert "match" in response.json()["detail"].lower()
        mock_db.rpc.assert_not_called()
        mock_db.storage.from_.assert_not_called()

    app.dependency_overrides.clear()


def test_delete_workspace_success_deletes_storage_after_commit():
    owner_user = CurrentUser(id=uuid4(), email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: owner_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        meeting_id = str(uuid4())
        call_order: list[str] = []

        mock_db = MagicMock()
        mock_get_db.return_value = mock_db

        def table_side_effect(table_name: str):
            tbl = MagicMock()
            if table_name == "workspaces":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{"id": ws_id, "name": "Engineering Team"}]
                )
            elif table_name == "meetings":
                def exec_meetings():
                    call_order.append("collect_meetings")
                    return MagicMock(data=[{"id": meeting_id}])
                tbl.select().eq().execute.side_effect = exec_meetings
            elif table_name == "transcripts":
                def exec_transcripts():
                    call_order.append("collect_transcripts")
                    return MagicMock(data=[{
                        "meeting_id": meeting_id,
                        "storage_path": f"{ws_id}/{meeting_id}/notes.vtt",
                    }])
                tbl.select().in_().execute.side_effect = exec_transcripts
            elif table_name == "conversations":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": "conv1"}])
            elif table_name == "message_attachments":
                def exec_attachments():
                    call_order.append("collect_attachments")
                    return MagicMock(data=[{
                        "conversation_id": "conv1",
                        "workspace_id": ws_id,
                        "storage_path": f"{ws_id}/conv1/spec.pdf",
                    }])
                tbl.select().eq().execute.side_effect = exec_attachments
            return tbl

        def rpc_side_effect(fn_name: str, params: dict):
            rpc_call = MagicMock()
            def exec_rpc():
                call_order.append(f"rpc:{fn_name}")
                assert params == {"p_workspace_id": ws_id, "p_actor_id": str(owner_user.id)}
                return MagicMock(data=None)
            rpc_call.execute.side_effect = exec_rpc
            return rpc_call

        def storage_from_side_effect(bucket: str):
            bucket_mock = MagicMock()
            def remove_paths(paths: list[str]):
                call_order.append(f"storage_remove:{bucket}")
                return []
            bucket_mock.remove.side_effect = remove_paths
            return bucket_mock

        mock_db.table.side_effect = table_side_effect
        mock_db.rpc.side_effect = rpc_side_effect
        mock_db.storage.from_.side_effect = storage_from_side_effect

        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Engineering Team"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "workspace_id": ws_id,
            "deleted": True,
            "name": "Engineering Team",
            "storage_cleanup_ok": True,
            "pending_storage_paths": [],
        }
        rpc_idx = call_order.index("rpc:delete_workspace")
        assert call_order.index("collect_meetings") < rpc_idx
        assert call_order.index("collect_transcripts") < rpc_idx
        assert call_order.index("collect_attachments") < rpc_idx
        assert call_order.index("storage_remove:meeting-transcripts") > rpc_idx
        assert call_order.index("storage_remove:chat-attachments") > rpc_idx

    app.dependency_overrides.clear()


def test_delete_workspace_db_failure_keeps_storage_intact():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        meeting_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db

        def table_side_effect(table_name: str):
            tbl = MagicMock()
            if table_name == "workspaces":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{"id": ws_id, "name": "Engineering Team"}]
                )
            elif table_name == "meetings":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": meeting_id}])
            elif table_name == "transcripts":
                tbl.select().in_().execute.return_value = MagicMock(
                    data=[{
                        "meeting_id": meeting_id,
                        "storage_path": f"{ws_id}/{meeting_id}/notes.vtt",
                    }]
                )
            elif table_name == "conversations":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": "conv1"}])
            elif table_name == "message_attachments":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{
                        "conversation_id": "conv1",
                        "workspace_id": ws_id,
                        "storage_path": f"{ws_id}/conv1/spec.pdf",
                    }]
                )
            return tbl

        mock_db.table.side_effect = table_side_effect
        mock_db.rpc().execute.side_effect = RuntimeError("simulated database failure")

        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Engineering Team"},
        )
        assert response.status_code == 500
        mock_db.storage.from_.assert_not_called()

    app.dependency_overrides.clear()


def test_delete_workspace_missing_migration_returns_503_and_keeps_storage():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db

        def table_side_effect(table_name: str):
            tbl = MagicMock()
            if table_name == "workspaces":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{"id": ws_id, "name": "Engineering Team"}]
                )
            elif table_name == "meetings":
                tbl.select().eq().execute.return_value = MagicMock(data=[])
            elif table_name == "conversations":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": "conv1"}])
            elif table_name == "message_attachments":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{
                        "conversation_id": "conv1",
                        "workspace_id": ws_id,
                        "storage_path": f"{ws_id}/conv1/spec.pdf",
                    }]
                )
            return tbl

        mock_db.table.side_effect = table_side_effect
        mock_db.rpc().execute.side_effect = RuntimeError(
            "PGRST202: Could not find the function public.delete_workspace"
        )

        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Engineering Team"},
        )
        assert response.status_code == 503
        mock_db.storage.from_.assert_not_called()

    app.dependency_overrides.clear()


def test_delete_workspace_retries_storage_cleanup_and_reports_pending():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        meeting_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db

        def table_side_effect(table_name: str):
            tbl = MagicMock()
            if table_name == "workspaces":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{"id": ws_id, "name": "Engineering Team"}]
                )
            elif table_name == "meetings":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": meeting_id}])
            elif table_name == "transcripts":
                tbl.select().in_().execute.return_value = MagicMock(
                    data=[{
                        "meeting_id": meeting_id,
                        "storage_path": f"{ws_id}/{meeting_id}/notes.vtt",
                    }]
                )
            elif table_name == "conversations":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": "conv1"}])
            elif table_name == "message_attachments":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{
                        "conversation_id": "conv1",
                        "workspace_id": ws_id,
                        "storage_path": f"{ws_id}/conv1/spec.pdf",
                    }]
                )
            return tbl

        mock_db.table.side_effect = table_side_effect
        mock_db.rpc().execute.return_value = MagicMock(data=None)

        transcript_attempts = 0
        def storage_from_side_effect(bucket: str):
            bucket_mock = MagicMock()
            def remove_paths(paths: list[str]):
                nonlocal transcript_attempts
                if bucket == "meeting-transcripts":
                    transcript_attempts += 1
                    if transcript_attempts == 1:
                        raise RuntimeError("transient storage error")
                    return []
                raise RuntimeError("persistent storage outage")
            bucket_mock.remove.side_effect = remove_paths
            return bucket_mock

        mock_db.storage.from_.side_effect = storage_from_side_effect

        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Engineering Team"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["deleted"] is True
        assert body["storage_cleanup_ok"] is False
        assert body["pending_storage_paths"] == [
            {"bucket": "chat-attachments", "path": f"{ws_id}/conv1/spec.pdf"}
        ]
        assert transcript_attempts == 2

    app.dependency_overrides.clear()


def test_delete_workspace_validates_storage_paths_and_skips_invalid():
    owner_user = CurrentUser(id=uuid4(), email="owner@example.com")
    app.dependency_overrides[get_current_user] = lambda: owner_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        other_ws_id = str(uuid4())
        meeting_id = str(uuid4())
        other_meeting_id = str(uuid4())
        conv_id = str(uuid4())
        other_conv_id = str(uuid4())

        mock_db = MagicMock()
        mock_get_db.return_value = mock_db

        valid_transcript = f"{ws_id}/{meeting_id}/notes.vtt"
        valid_attachment = f"{ws_id}/{conv_id}/spec.pdf"
        removed_by_bucket: dict[str, list[str]] = {}

        def table_side_effect(table_name: str):
            tbl = MagicMock()
            if table_name == "workspaces":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[{"id": ws_id, "name": "Engineering Team"}]
                )
            elif table_name == "meetings":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": meeting_id}])
            elif table_name == "transcripts":
                tbl.select().in_().execute.return_value = MagicMock(
                    data=[
                        {"meeting_id": meeting_id, "storage_path": valid_transcript},
                        # Invalid paths: other workspace, other meeting, traversal
                        {"meeting_id": meeting_id, "storage_path": f"{other_ws_id}/{meeting_id}/leak.vtt"},
                        {"meeting_id": meeting_id, "storage_path": f"{ws_id}/{other_meeting_id}/wrong.vtt"},
                        {"meeting_id": meeting_id, "storage_path": f"{ws_id}/{meeting_id}/../escape.vtt"},
                    ]
                )
            elif table_name == "conversations":
                tbl.select().eq().execute.return_value = MagicMock(data=[{"id": conv_id}])
            elif table_name == "message_attachments":
                tbl.select().eq().execute.return_value = MagicMock(
                    data=[
                        {"conversation_id": conv_id, "workspace_id": ws_id, "storage_path": valid_attachment},
                        # Invalid paths: other workspace, unowned conversation, traversal
                        {"conversation_id": conv_id, "workspace_id": ws_id, "storage_path": f"{other_ws_id}/{conv_id}/leak.pdf"},
                        {"conversation_id": other_conv_id, "workspace_id": ws_id, "storage_path": f"{ws_id}/{other_conv_id}/wrong.pdf"},
                        {"conversation_id": conv_id, "workspace_id": ws_id, "storage_path": f"{ws_id}/{conv_id}/../../escape.pdf"},
                    ]
                )
            return tbl

        def storage_from_side_effect(bucket: str):
            bucket_mock = MagicMock()
            def remove_paths(paths: list[str]):
                removed_by_bucket.setdefault(bucket, []).extend(paths)
                return []
            bucket_mock.remove.side_effect = remove_paths
            return bucket_mock

        mock_db.table.side_effect = table_side_effect
        mock_db.rpc().execute.return_value = MagicMock(data=None)
        mock_db.storage.from_.side_effect = storage_from_side_effect

        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Engineering Team"},
        )
        assert response.status_code == 200
        assert removed_by_bucket == {
            "meeting-transcripts": [valid_transcript],
            "chat-attachments": [valid_attachment],
        }

    app.dependency_overrides.clear()


def test_internal_cleanup_workspace_storage_retry_succeeds():
    ws_id = str(uuid4())
    mock_db = MagicMock()
    mock_db.table().select().eq().execute.return_value = MagicMock(data=[])
    mock_db.storage.from_().remove.return_value = []

    with patch("app.api.internal.get_supabase_client", return_value=mock_db), \
         patch("app.api.internal.settings.INTERNAL_TICK_SECRET", "test-secret"):
        response = client.post(
            "/internal/cleanup-workspace-storage",
            headers={"X-Tick-Secret": "test-secret"},
            json={
                "workspace_id": ws_id,
                "paths": [
                    {"bucket": "chat-attachments", "path": f"{ws_id}/conv1/spec.pdf"}
                ],
            },
        )
        assert response.status_code == 200
        assert response.json() == {
            "workspace_id": ws_id,
            "storage_cleanup_ok": True,
            "pending_storage_paths": [],
        }


def test_delete_workspace_non_owner_forbidden():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role:
        mock_req_role.side_effect = HTTPException(status_code=403, detail="Forbidden")
        ws_id = str(uuid4())
        response = client.request(
            "DELETE",
            f"/api/workspaces/{ws_id}",
            json={"confirm_name": "Engineering Team"},
        )
        assert response.status_code == 403

    app.dependency_overrides.clear()
