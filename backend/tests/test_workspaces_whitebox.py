"""White-box unit tests covering all remaining branches of app/api/workspaces.py."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import DEV_USER_ID, CurrentUser, get_current_user
from main import app

client = TestClient(app)


def _q(data=None, *, count=None, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "in_", "is_", "gte", "insert", "update", "delete"):
        getattr(q, m).return_value = q
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data, count=count)
    return q


class TestWorkspacesHelpersAndStorageCleanup:
    def test_storage_path_validation_and_collection(self):
        from app.api.workspaces import (
            CHAT_ATTACHMENTS_BUCKET,
            _collect_workspace_storage_paths,
            _remove_bucket_paths,
            is_valid_workspace_storage_path,
        )

        assert is_valid_workspace_storage_path("ws/m1/a.txt", "ws", "m1") is True
        assert is_valid_workspace_storage_path("ws/../a.txt", "ws") is False
        assert is_valid_workspace_storage_path(123, "ws") is False
        assert is_valid_workspace_storage_path("ws/m2/a.txt", "ws", "m1") is False

        db = MagicMock()
        db.table.side_effect = lambda n: (
            _q([{"id": "m1"}]) if n == "meetings"
            else (_q([{"meeting_id": "m1", "storage_path": None}, {"meeting_id": "m1", "storage_path": "evil/path/a.txt"}]) if n == "transcripts"
                  else (_q([{"id": "c1"}]) if n == "conversations"
                        else _q([{"conversation_id": "c1", "workspace_id": "ws", "storage_path": None}, {"conversation_id": "c1", "workspace_id": "other", "storage_path": "ws/c1/x"}])))
        )
        paths = _collect_workspace_storage_paths(db, "ws")
        assert paths[settings.STORAGE_BUCKET_TRANSCRIPTS] == []
        assert paths[CHAT_ATTACHMENTS_BUCKET] == []

        from app.api.workspaces import remove_storage_paths_with_retry
        assert remove_storage_paths_with_retry(db, {"b": []}) == []

        # _remove_bucket_paths error dict -> RuntimeError
        db.storage.from_.return_value.remove.return_value = {"error": "forbidden"}
        try:
            _remove_bucket_paths(db, "b", ["p"])
            assert False, "Expected RuntimeError"
        except RuntimeError:
            pass


class TestWorkspacesRoutesWhiteBox:
    def test_join_invite_code_and_regenerate_error_branches(self):
        wid, uid = uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Blank invite code -> 400
            assert client.post("/api/workspaces/join", json={"invite_code": "   "}).status_code == 400

            db = MagicMock()
            # 2. RPC exceptions: missing RPC (503), auth required (401), generic (500)
            for msg, code in [
                ("Could not find the function service_join_workspace_by_code", 503),
                ("Authentication required", 401),
                ("unexpected crash", 500),
            ]:
                db.rpc.return_value.execute.side_effect = RuntimeError(msg)
                with patch("app.api.workspaces.get_supabase_client", return_value=db):
                    assert client.post("/api/workspaces/join", json={"invite_code": "ACT123"}).status_code == code

            # 3. RPC error_code == validation -> 400, unknown -> 500, ok with active Slack -> background match
            db.rpc.return_value.execute.side_effect = None
            for payload, code in [
                ({"ok": False, "error_code": "validation", "message": "bad"}, 400),
                ({"ok": False, "error_code": "other", "message": "err"}, 500),
            ]:
                db.rpc.return_value.execute.return_value = MagicMock(data=payload)
                with patch("app.api.workspaces.get_supabase_client", return_value=db):
                    assert client.post("/api/workspaces/join", json={"invite_code": "ACT123"}).status_code == code

            db.rpc.return_value.execute.return_value = MagicMock(data={"ok": True, "workspace_id": str(wid), "workspace_name": "Team"})
            with patch("app.api.workspaces.get_supabase_client", return_value=db), \
                 patch("app.api.workspaces.workspace_has_active_slack", return_value=True), \
                 patch("app.api.workspaces.auto_match_workspace_members"):
                assert client.post("/api/workspaces/join", json={"invite_code": "ACT123"}).status_code == 200

            # 4. GET invite-code RPC errors & empty result
            for msg, code in [
                ("pgrst202 service_get_workspace_invite_code", 503),
                ("Only workspace administrators", 403),
                ("Workspace not found", 404),
                ("other", 500),
            ]:
                db.rpc.return_value.execute.side_effect = RuntimeError(msg)
                with patch("app.api.workspaces.require_role", return_value="admin"), \
                     patch("app.api.workspaces.get_supabase_client", return_value=db):
                    assert client.get(f"/api/workspaces/{wid}/invite-code").status_code == code

            db.rpc.return_value.execute.side_effect = None
            db.rpc.return_value.execute.return_value = MagicMock(data=None)
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/invite-code").status_code == 404

            # 5. POST invite-code/regenerate RPC errors & empty result
            for msg, code in [
                ("does not exist service_regenerate_workspace_invite_code", 503),
                ("Only workspace administrators", 403),
                ("Workspace not found", 404),
                ("other", 500),
            ]:
                db.rpc.return_value.execute.side_effect = RuntimeError(msg)
                with patch("app.api.workspaces.require_role", return_value="admin"), \
                     patch("app.api.workspaces.get_supabase_client", return_value=db):
                    assert client.post(f"/api/workspaces/{wid}/invite-code/regenerate").status_code == code

            db.rpc.return_value.execute.side_effect = None
            db.rpc.return_value.execute.return_value = MagicMock(data=None)
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/invite-code/regenerate").status_code == 500
        finally:
            app.dependency_overrides.clear()

    def test_workspace_crud_transfer_delete_invites_and_roles(self, monkeypatch):
        wid, uid, other_id = uuid4(), uuid4(), uuid4()
        dev_user = CurrentUser(id=DEV_USER_ID, email="dev@e.com")
        real_user = CurrentUser(id=uid, email="owner@e.com")

        # 1. Dev user shortcuts on GET, PATCH, DELETE
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        app.dependency_overrides[get_current_user] = lambda: dev_user
        try:
            with patch("app.api.workspaces.require_role", return_value="owner"):
                assert client.get(f"/api/workspaces/{wid}").status_code == 200
                assert client.patch(f"/api/workspaces/{wid}", json={"name": "Dev WS"}).status_code == 200
                assert client.delete(f"/api/workspaces/{wid}?confirm_name=Dev+WS").status_code == 200
        finally:
            app.dependency_overrides.clear()

        # 2. Real user branches
        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        app.dependency_overrides[get_current_user] = lambda: real_user
        try:
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.workspaces.require_role", return_value="owner"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}").status_code == 404
                assert client.patch(f"/api/workspaces/{wid}", json={}).status_code == 400
                assert client.patch(f"/api/workspaces/{wid}", json={"name": "New"}).status_code == 404

            # transfer-ownership branches
            with patch("app.api.workspaces.require_role", return_value="owner"):
                assert client.post(f"/api/workspaces/{wid}/transfer-ownership", json={"new_owner_id": str(uid)}).status_code == 400

            with patch("app.api.workspaces.require_role", return_value="owner"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/transfer-ownership", json={"new_owner_id": str(other_id)}).status_code == 404

            db.table.return_value = _q([{"role": "admin"}])
            for msg, code in [
                ("not a member", 404),
                ("already the workspace owner", 400),
                ("unexpected", 500),
            ]:
                db.rpc.return_value.execute.side_effect = RuntimeError(msg)
                with patch("app.api.workspaces.require_role", return_value="owner"), \
                     patch("app.api.workspaces.get_supabase_client", return_value=db):
                    assert client.post(f"/api/workspaces/{wid}/transfer-ownership", json={"new_owner_id": str(other_id)}).status_code == code

            # delete_workspace branches
            with patch("app.api.workspaces.require_role", return_value="owner"):
                assert client.delete(f"/api/workspaces/{wid}").status_code == 400

            db.table.return_value = _q([])
            with patch("app.api.workspaces.require_role", return_value="owner"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.delete(f"/api/workspaces/{wid}?confirm_name=WS").status_code == 404

            db.table.return_value = _q([{"id": str(wid), "name": "WS"}])
            with patch("app.api.workspaces.require_role", return_value="owner"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db), \
                 patch("app.api.workspaces._collect_workspace_storage_paths", side_effect=RuntimeError("scan fail")):
                assert client.delete(f"/api/workspaces/{wid}?confirm_name=WS").status_code == 500

            for msg, code in [("only the workspace owner", 403), ("workspace not found", 404)]:
                db.rpc.return_value.execute.side_effect = RuntimeError(msg)
                with patch("app.api.workspaces.require_role", return_value="owner"), \
                     patch("app.api.workspaces.get_supabase_client", return_value=db), \
                     patch("app.api.workspaces._collect_workspace_storage_paths", return_value={}):
                    assert client.delete(f"/api/workspaces/{wid}?confirm_name=WS").status_code == code

            # create_invite branches: already member -> 409; inviter display_name + dev email fail swallowed -> 201
            db.rpc.return_value.execute.side_effect = None
            db.table.side_effect = lambda n: (
                _q([{"id": str(other_id)}]) if n == "profiles"
                else (_q([{"role": "member"}]) if n == "workspace_members" else _q([]))
            )
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/invites", json={"email": "mem@e.com", "role": "member"}).status_code == 409

            monkeypatch.setattr(settings, "ENVIRONMENT", "development")
            prof_dev = MagicMock()
            for m in ("select", "eq"):
                getattr(prof_dev, m).return_value = prof_dev
            prof_dev.execute.side_effect = [MagicMock(data=[]), MagicMock(data=[{"display_name": "Inviter"}])]
            db.table.side_effect = lambda n: (
                _q([{"id": str(uuid4()), "role": "member", "expires_at": "2026-12-10"}]) if n == "workspace_invites"
                else (_q([{"name": "Team"}]) if n == "workspaces"
                      else (prof_dev if n == "profiles" else _q([])))
            )
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db), \
                 patch("app.api.workspaces.send_invite_email", side_effect=RuntimeError("dev smtp err")):
                assert client.post(f"/api/workspaces/{wid}/invites", json={"email": "dev@e.com", "role": "member"}).status_code == 201
            monkeypatch.setattr(settings, "ENVIRONMENT", "production")

            db.table.side_effect = lambda n: (
                _q([{"id": str(other_id)}]) if n == "profiles"
                else (_q([]) if n == "workspace_members" else _q([], count=20))
            )
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/invites", json={"email": "new@e.com", "role": "member"}).status_code == 429

            db.table.side_effect = lambda n: _q([], count=0)
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/invites", json={"email": "new@e.com", "role": "member"}).status_code == 500

            monkeypatch.setattr(settings, "BREVO_API_KEY", "xkeysib-1")
            db.table.side_effect = lambda n: (
                _q([{"id": str(uuid4()), "role": "member", "expires_at": "2026-12-10"}]) if n == "workspace_invites"
                else (_q([{"name": "Team"}]) if n == "workspaces" else _q([]))
            )
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db), \
                 patch("app.api.workspaces.send_invite_email", side_effect=RuntimeError("smtp down")):
                assert client.post(f"/api/workspaces/{wid}/invites", json={"email": "new@e.com", "role": "member"}).status_code == 502

            # update_member_role: member not found -> 404, non-admin promotion, empty update -> 500
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.workspaces.require_role", return_value="owner"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/members/{other_id}/role", json={"role": "member"}).status_code == 404

            wm_q = MagicMock()
            wm_q.select.return_value = wm_q
            wm_q.eq.return_value = wm_q
            wm_q.update.return_value = wm_q
            wm_q.execute.side_effect = [MagicMock(data=[{"role": "member"}]), MagicMock(data=[])]
            db.table.return_value = wm_q
            with patch("app.api.workspaces.require_role", return_value="admin"), \
                 patch("app.api.workspaces.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/members/{other_id}/role", json={"role": "organiser"}).status_code == 500
        finally:
            app.dependency_overrides.clear()
