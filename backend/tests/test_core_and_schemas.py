"""White-box unit tests for app/core/*, app/schemas/*, app/services/caption_cleaner.py, and main.py."""

import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from app.core.deps import (
    CurrentUser,
    get_current_user,
    require_meeting_role,
    require_role,
)
from app.schemas.chat import ChatRequest, GitHubFileChange, _clean_repo_path
from app.schemas.review import ApproveItemUpdate
from app.services.caption_cleaner import _strip_leading_words


class TestCoreSupabase:
    def test_supabase_module_init_and_get_client_paths(self, monkeypatch):
        import app.core.supabase as sb_mod
        from app.core.config import settings

        orig_url = settings.SUPABASE_URL
        orig_key = settings.SUPABASE_SERVICE_ROLE_KEY
        orig_db = sb_mod.db

        try:
            # Missing credentials raises RuntimeError when db is None
            sb_mod.db = None
            monkeypatch.setattr(settings, "SUPABASE_URL", "")
            monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "")
            with pytest.raises(RuntimeError, match="SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY"):
                sb_mod.get_supabase_client()

            # Valid credentials lazily construct client
            fake_client = MagicMock()
            monkeypatch.setattr(settings, "SUPABASE_URL", "https://example.supabase.co")
            monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key")
            with patch.object(sb_mod, "create_client", return_value=fake_client) as mock_create:
                assert sb_mod.get_supabase_client() is fake_client
                mock_create.assert_called_once_with("https://example.supabase.co", "service-key")
                # Cached singleton branch (19->23)
                assert sb_mod.get_supabase_client() is fake_client
                assert mock_create.call_count == 1

            # Reload module with valid credentials (lines 7-8) and with failing create_client (lines 9-10)
            with patch("supabase.create_client", return_value=fake_client):
                importlib.reload(sb_mod)
                assert sb_mod.db is fake_client

            with patch("supabase.create_client", side_effect=RuntimeError("boom")):
                importlib.reload(sb_mod)
                assert sb_mod.db is None
        finally:
            monkeypatch.setattr(settings, "SUPABASE_URL", orig_url)
            monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", orig_key)
            sb_mod.db = orig_db


class TestCoreConfig:
    def test_config_loads_backend_env_when_present(self, tmp_path):
        import app.core.config as cfg_mod

        orig_settings = cfg_mod.settings
        fake_env = tmp_path / ".env"
        fake_env.write_text("ENVIRONMENT=development\n", encoding="utf-8")
        try:
            with patch("pathlib.Path.exists", return_value=True), patch("dotenv.load_dotenv") as mock_load:
                importlib.reload(cfg_mod)
                assert mock_load.called
        finally:
            cfg_mod.settings = orig_settings


class TestCoreDepsBranches:
    def test_get_current_user_missing_token_raises_401(self):
        with pytest.raises(HTTPException) as exc:
            get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=""))
        assert exc.value.status_code == 401

        with pytest.raises(HTTPException) as exc2:
            get_current_user(None)  # type: ignore[arg-type]
        assert exc2.value.status_code == 401

    def test_dev_token_requires_supabase_auth_even_in_development(self, monkeypatch):
        from app.core.config import settings

        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        fake_client = MagicMock()
        fake_client.auth.get_user.return_value = SimpleNamespace(user=None)
        with patch("app.core.deps.get_supabase_client", return_value=fake_client):
            with pytest.raises(HTTPException) as exc:
                get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="dev-token-123"))
        assert exc.value.status_code == 401
        fake_client.auth.get_user.assert_called_once_with("dev-token-123")

    def test_get_current_user_empty_user_id_raises_401(self, monkeypatch):
        from app.core.config import settings

        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        fake_client = MagicMock()
        fake_client.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(id=None, email="x@y.com"))
        with patch("app.core.deps.get_supabase_client", return_value=fake_client):
            with pytest.raises(HTTPException) as exc:
                get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="bad-jwt"))
            assert exc.value.status_code == 401

    def test_deps_production_auth_and_roles(self, monkeypatch):
        from supabase_auth.errors import AuthApiError
        from app.core.config import settings

        monkeypatch.setattr(settings, "ENVIRONMENT", "production")
        uid = uuid4()
        fake_client = MagicMock()
        fake_client.auth.get_user.return_value = SimpleNamespace(
            user=SimpleNamespace(id=str(uid), email="user@example.com")
        )
        with patch("app.core.deps.get_supabase_client", return_value=fake_client):
            cu = get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="valid-jwt"))
            assert cu.id == uid
            assert cu.email == "user@example.com"

        for err_status, expected_code in [(401, 401), (500, 503)]:
            fake_client.auth.get_user.side_effect = AuthApiError("err", status=err_status, code=None)
            with patch("app.core.deps.get_supabase_client", return_value=fake_client):
                with pytest.raises(HTTPException) as exc:
                    get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="jwt"))
                assert exc.value.status_code == expected_code

        fake_client.auth.get_user.side_effect = RuntimeError("network")
        with patch("app.core.deps.get_supabase_client", return_value=fake_client):
            with pytest.raises(HTTPException) as exc:
                get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials="jwt"))
            assert exc.value.status_code == 503

        # require_role paths
        user = CurrentUser(id=uid, email="user@example.com")
        ws_id = uuid4()
        mock_db = MagicMock()
        q = mock_db.table.return_value.select.return_value.eq.return_value.eq.return_value
        q.execute.return_value = SimpleNamespace(data=[])
        with patch("app.core.deps.get_supabase_client", return_value=mock_db):
            with pytest.raises(HTTPException) as exc:
                require_role(ws_id, {"member"}, user)
            assert exc.value.status_code == 404

        q.execute.return_value = SimpleNamespace(data=[{"role": "member"}])
        with patch("app.core.deps.get_supabase_client", return_value=mock_db):
            with pytest.raises(HTTPException) as exc:
                require_role(ws_id, {"admin"}, user)
            assert exc.value.status_code == 403

        q.execute.return_value = SimpleNamespace(data=[{"role": "owner"}])
        with patch("app.core.deps.get_supabase_client", return_value=mock_db):
            assert require_role(ws_id, {"admin"}, user) == "owner"

        # require_meeting_role paths
        m_id = uuid4()
        mq = mock_db.table.return_value.select.return_value.eq.return_value
        mq.execute.return_value = SimpleNamespace(data=[{"id": str(m_id), "lifecycle": "archived", "workspace_id": str(ws_id)}])
        with patch("app.core.deps.get_supabase_client", return_value=mock_db):
            with pytest.raises(HTTPException) as exc:
                require_meeting_role(m_id, {"member"}, user)
            assert exc.value.status_code == 404

        mq.execute.return_value = SimpleNamespace(data=[{"id": str(m_id), "lifecycle": "active", "workspace_id": str(ws_id)}])
        with patch("app.core.deps.get_supabase_client", return_value=mock_db), patch(
            "app.core.deps.require_role", return_value="owner"
        ):
            m = require_meeting_role(m_id, {"admin"}, user)
            assert m["id"] == str(m_id)


class TestSchemasAndCaptionCleaner:
    def test_chat_schema_validation_branches(self):
        with pytest.raises(ValueError, match="Invalid repository path"):
            _clean_repo_path("   ")
        with pytest.raises(ValueError, match="Invalid repository path"):
            _clean_repo_path("src/../secret.py")
        assert _clean_repo_path("/src/app/main.py/") == "src/app/main.py"

        with pytest.raises(ValidationError):
            GitHubFileChange(path="src/a.py", operation="upsert", content=None)

        upserted = GitHubFileChange(path="src/a.py", operation="upsert", content="print(1)")
        assert upserted.content == "print(1)"

        deleted = GitHubFileChange(path="src/a.py", operation="delete", content="ignored")
        assert deleted.content is None

        with pytest.raises(ValidationError, match="Select Meetings to use a meeting"):
            ChatRequest(workspace_id=uuid4(), mode="workspace", meeting_id=uuid4(), query="hello")

        with pytest.raises(ValidationError, match="Select GitHub to use a repository"):
            ChatRequest(workspace_id=uuid4(), mode="meetings", repository_id=123, query="hello")

        valid_req = ChatRequest(workspace_id=uuid4(), mode="github", repository_id=123, query="check repo")
        assert valid_req.repository_id == 123

    def test_review_schema_agent_validation_branches(self):
        with pytest.raises(ValidationError, match="human owner_user_id"):
            ApproveItemUpdate(id=uuid4(), execution_type="agent", owner_user_id=uuid4())

        with pytest.raises(ValidationError, match="github_repository_id"):
            ApproveItemUpdate(id=uuid4(), execution_type="human", github_repository_id=42)

        valid_item = ApproveItemUpdate(id=uuid4(), execution_type="agent", github_repository_id=42)
        assert valid_item.github_repository_id == 42

    def test_strip_leading_words_zero_count(self):
        assert _strip_leading_words("  hello   world ", 0) == "hello world"
