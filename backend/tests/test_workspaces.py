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


def test_workspace_invite_code_lifecycle_with_sqlite(monkeypatch):
    """Test invite code fetch, join (default member role), duplicate rejection, regeneration invalidating old code, and non-admin denial."""
    from sqlite_supabase import SQLiteSupabase
    import app.core.supabase as supabase_module

    db = SQLiteSupabase()
    monkeypatch.setattr(supabase_module, "get_supabase_client", lambda: db)
    monkeypatch.setattr("app.api.workspaces.get_supabase_client", lambda: db)
    monkeypatch.setattr("app.core.deps.get_supabase_client", lambda: db)

    owner_id = str(uuid4())
    joiner_id = str(uuid4())
    ws1_id = str(uuid4())
    ws2_id = str(uuid4())

    db.table("profiles").insert([
        {"id": owner_id, "display_name": "Owner", "email": "owner@example.com"},
        {"id": joiner_id, "display_name": "Joiner", "email": "joiner@example.com"},
    ]).execute()
    db.table("workspaces").insert([
        {"id": ws1_id, "name": "Alpha Team", "invite_code": "ACTION-7K9P2X", "created_by": owner_id},
        {"id": ws2_id, "name": "Beta Team", "invite_code": "ACTION-8M4Q5Z", "created_by": owner_id},
    ]).execute()
    db.table("workspace_members").insert([
        {"workspace_id": ws1_id, "user_id": owner_id, "role": "owner"},
        {"workspace_id": ws2_id, "user_id": owner_id, "role": "owner"},
    ]).execute()

    # 1. Owner fetches invite code
    res = client.get(f"/api/workspaces/{ws1_id}/invite-code", headers={"Authorization": f"Bearer {owner_id}"})
    assert res.status_code == 200
    assert res.json()["invite_code"] == "ACTION-7K9P2X"

    # 2. Invalid code is rejected
    bad_res = client.post(
        "/api/workspaces/join",
        json={"invite_code": "ACTION-INVALID"},
        headers={"Authorization": f"Bearer {joiner_id}"},
    )
    assert bad_res.status_code == 404

    # 3. Joiner joins ws1 with lowercase/whitespace code -> always gets role 'member'
    join_res = client.post(
        "/api/workspaces/join",
        json={"invite_code": "  action-7k9p2x  "},
        headers={"Authorization": f"Bearer {joiner_id}"},
    )
    assert join_res.status_code == 200
    assert join_res.json() == {
        "workspace_id": ws1_id,
        "workspace_name": "Alpha Team",
        "role": "member",
    }

    # 4. Duplicate join is rejected with 409
    dup_res = client.post(
        "/api/workspaces/join",
        json={"invite_code": "ACTION-7K9P2X"},
        headers={"Authorization": f"Bearer {joiner_id}"},
    )
    assert dup_res.status_code == 409

    # 5. Regular member cannot view or regenerate invite code
    mem_view = client.get(f"/api/workspaces/{ws1_id}/invite-code", headers={"Authorization": f"Bearer {joiner_id}"})
    assert mem_view.status_code == 403
    mem_regen = client.post(
        f"/api/workspaces/{ws1_id}/invite-code/regenerate",
        headers={"Authorization": f"Bearer {joiner_id}"},
    )
    assert mem_regen.status_code == 403

    # 6. Owner regenerates code -> new code has no O/0/I/1 and old code immediately stops working
    regen_res = client.post(
        f"/api/workspaces/{ws1_id}/invite-code/regenerate",
        headers={"Authorization": f"Bearer {owner_id}"},
    )
    assert regen_res.status_code == 200
    new_code = regen_res.json()["invite_code"]
    assert new_code != "ACTION-7K9P2X"
    assert new_code.startswith("ACTION-")
    suffix = new_code.split("-", 1)[1]
    assert len(suffix) == 6
    assert not any(ch in suffix for ch in "O0I1")

    third_user_id = str(uuid4())
    db.table("profiles").insert({"id": third_user_id, "display_name": "Third", "email": "third@example.com"}).execute()

    old_code_res = client.post(
        "/api/workspaces/join",
        json={"invite_code": "ACTION-7K9P2X"},
        headers={"Authorization": f"Bearer {third_user_id}"},
    )
    assert old_code_res.status_code == 404

    new_code_res = client.post(
        "/api/workspaces/join",
        json={"invite_code": new_code},
        headers={"Authorization": f"Bearer {third_user_id}"},
    )
    assert new_code_res.status_code == 200
    assert new_code_res.json()["role"] == "member"

    # 7. Joiner can join multiple workspaces (ws2)
    ws2_join = client.post(
        "/api/workspaces/join",
        json={"invite_code": "ACTION-8M4Q5Z"},
        headers={"Authorization": f"Bearer {joiner_id}"},
    )
    assert ws2_join.status_code == 200
    memberships = db.rows("workspace_members", user_id=joiner_id)
    assert {m["workspace_id"] for m in memberships} == {ws1_id, ws2_id}
    assert all(m["role"] == "member" for m in memberships)
