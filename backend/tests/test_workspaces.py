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

    app.dependency_overrides.clear()


def test_delete_workspace_success():
    app.dependency_overrides[get_current_user] = mock_get_current_user

    with patch("app.api.workspaces.require_role") as mock_req_role, \
         patch("app.api.workspaces.get_supabase_client") as mock_get_db, \
         patch("app.api.workspaces._cleanup_workspace_storage") as mock_cleanup:
        mock_req_role.return_value = "owner"
        ws_id = str(uuid4())
        mock_db = MagicMock()
        mock_get_db.return_value = mock_db
        mock_db.table().select().eq().execute.return_value = MagicMock(data=[{
            "id": ws_id,
            "name": "Engineering Team",
        }])
        mock_db.rpc().execute.return_value = MagicMock(data=None)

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
        }
        mock_cleanup.assert_called_once_with(mock_db, ws_id)

    app.dependency_overrides.clear()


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
