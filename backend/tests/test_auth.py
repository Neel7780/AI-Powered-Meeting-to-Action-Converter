"""Unit tests for ActionPulse Authentication helper endpoints."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

# Only stub if packages are genuinely NOT installed in the environment (e.g. lightweight local dev)
for _pkg in ["langchain_core", "botocore", "boto3", "langchain_aws", "langchain_google_genai"]:
    try:
        __import__(_pkg)
    except ImportError:
        import sys
        import types
        class _MockMsg:
            def __init__(self, content="", **kwargs):
                self.content = content
        class _MockModule(types.ModuleType):
            def __getattr__(self, name: str):
                if name in ("HumanMessage", "SystemMessage", "AIMessage", "BaseMessage"):
                    return _MockMsg
                val = MagicMock()
                setattr(self, name, val)
                return val
        if _pkg not in sys.modules:
            sys.modules[_pkg] = _MockModule(_pkg)

for _mod in [
    "langchain_core.messages", "langchain_core.prompts", "langchain_core.runnables",
    "botocore.config", "botocore.stub"
]:
    try:
        __import__(_mod)
    except ImportError:
        import sys
        if _mod not in sys.modules:
            sys.modules[_mod] = _MockModule(_mod)

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.deps import CurrentUser, get_current_user
from main import app

client = TestClient(app)


@pytest.mark.parametrize("environment", ["production", "development"])
def test_legacy_dev_credential_requires_supabase_verification(monkeypatch, environment):
    monkeypatch.setattr(settings, "ENVIRONMENT", environment)
    supabase = MagicMock()
    supabase.auth.get_user.return_value.user = None
    monkeypatch.setattr("app.core.deps.get_supabase_client", lambda: supabase)

    response = client.get("/api/auth/profile", headers={"Authorization": "Bearer dev-token"})

    assert response.status_code == 401
    supabase.auth.get_user.assert_called_once_with("dev-token")


class TestForgotPasswordEndpoint:
    """Tests for POST /api/auth/forgot-password."""

    @patch("app.api.auth.send_email")
    @patch("app.api.auth.get_supabase_client")
    def test_forgot_password_success(self, mock_get_supabase, mock_send_email):
        # Mock Supabase generate_link response
        mock_client = MagicMock()
        mock_link_res = MagicMock()
        mock_link_res.properties.email_otp = "482910"
        mock_link_res.properties.action_link = "http://localhost:5173/reset-password#access_token=test"
        mock_client.auth.admin.generate_link.return_value = mock_link_res
        mock_get_supabase.return_value = mock_client

        expected_link = "http://localhost:5173/reset-password?token=482910&email=user@example.com&flow=reset"

        response = client.post(
            "/api/auth/forgot-password",
            json={"email": "user@example.com", "redirect_to": "http://localhost:5173/reset-password"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert "user@example.com" in data["message"]

        # Verify send_email was called with the direct reset link
        mock_send_email.assert_called_once()
        call_kwargs = mock_send_email.call_args.kwargs
        assert call_kwargs["to"] == "user@example.com"
        assert expected_link in call_kwargs["html"]
        assert expected_link in call_kwargs["text"]

    @patch("app.api.auth.send_email")
    @patch("app.api.auth.get_supabase_client")
    def test_forgot_password_handles_supabase_error_gracefully(self, mock_get_supabase, mock_send_email):
        mock_client = MagicMock()
        mock_client.auth.admin.generate_link.side_effect = Exception("User not found")
        mock_get_supabase.return_value = mock_client

        response = client.post(
            "/api/auth/forgot-password",
            json={"email": "nonexistent@example.com"},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        mock_send_email.assert_not_called()

    def test_forgot_password_invalid_email(self):
        response = client.post(
            "/api/auth/forgot-password",
            json={"email": "not-an-email"},
        )
        assert response.status_code == 422


class TestProfileEndpoints:
    """Tests for GET & PATCH /api/auth/profile."""

    def test_get_profile_unauthenticated(self):
        response = client.get("/api/auth/profile")
        assert response.status_code == 401

    @patch("app.api.auth.get_supabase_client")
    def test_get_profile_authenticated(self, mock_get_supabase):
        user_id = uuid4()
        mock_user = CurrentUser(id=user_id, email="alice@example.com")
        mock_client = MagicMock()
        mock_profiles = MagicMock()
        mock_profiles.select.return_value = mock_profiles
        mock_profiles.eq.return_value = mock_profiles
        mock_profiles.limit.return_value = mock_profiles
        mock_profiles.execute.return_value = MagicMock(data=[{
            "id": str(user_id),
            "display_name": "Alice Wonderland",
            "email": "alice@example.com",
            "timezone": "Asia/Kolkata",
            "avatar_url": None,
        }])
        mock_client.table.return_value = mock_profiles
        mock_get_supabase.return_value = mock_client

        app.dependency_overrides[get_current_user] = lambda: mock_user
        try:
            response = client.get("/api/auth/profile")
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == str(user_id)
            assert data["display_name"] == "Alice Wonderland"
            assert data["email"] == "alice@example.com"
            assert data["timezone"] == "Asia/Kolkata"
        finally:
            app.dependency_overrides.clear()

    @patch("app.api.auth.get_supabase_client")
    def test_update_profile_display_name_success(self, mock_get_supabase):
        user_id = uuid4()
        mock_user = CurrentUser(id=user_id, email="alice@example.com")
        mock_client = MagicMock()
        mock_profiles = MagicMock()
        mock_profiles.update.return_value = mock_profiles
        mock_profiles.select.return_value = mock_profiles
        mock_profiles.eq.return_value = mock_profiles
        mock_profiles.limit.return_value = mock_profiles
        mock_profiles.execute.return_value = MagicMock(data=[{
            "id": str(user_id),
            "display_name": "Alice Cooper",
            "email": "alice@example.com",
            "timezone": "UTC",
            "avatar_url": None,
        }])
        mock_client.table.return_value = mock_profiles
        mock_get_supabase.return_value = mock_client

        app.dependency_overrides[get_current_user] = lambda: mock_user
        try:
            response = client.patch(
                "/api/auth/profile",
                json={"display_name": "Alice Cooper", "timezone": "UTC"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["display_name"] == "Alice Cooper"
            assert data["timezone"] == "UTC"
            assert data["auth_metadata_synced"] is True
            mock_profiles.update.assert_called_once_with({"display_name": "Alice Cooper", "timezone": "UTC"})
            mock_client.auth.admin.update_user_by_id.assert_called_once_with(
                str(user_id),
                {"user_metadata": {"display_name": "Alice Cooper", "full_name": "Alice Cooper"}},
            )
        finally:
            app.dependency_overrides.clear()

    @patch("app.api.auth.get_supabase_client")
    def test_update_profile_database_write_failure(self, mock_get_supabase):
        """When database update fails, returns 500 and does not attempt auth metadata sync."""
        user_id = uuid4()
        mock_user = CurrentUser(id=user_id, email="alice@example.com")
        mock_client = MagicMock()
        mock_profiles = MagicMock()
        mock_profiles.update.return_value = mock_profiles
        mock_profiles.eq.return_value = mock_profiles
        mock_profiles.execute.side_effect = Exception("Database connection timeout")
        mock_client.table.return_value = mock_profiles
        mock_get_supabase.return_value = mock_client

        app.dependency_overrides[get_current_user] = lambda: mock_user
        try:
            response = client.patch(
                "/api/auth/profile",
                json={"display_name": "New Name", "timezone": "UTC"},
            )
            assert response.status_code == 500
            assert "Failed to update profile" in response.json()["detail"]
            mock_client.auth.admin.update_user_by_id.assert_not_called()
        finally:
            app.dependency_overrides.clear()

    @patch("app.api.auth.get_supabase_client")
    def test_update_profile_auth_metadata_sync_failure(self, mock_get_supabase):
        """When auth metadata sync fails after DB save, profile is saved with auth_metadata_synced=False."""
        user_id = uuid4()
        mock_user = CurrentUser(id=user_id, email="alice@example.com")
        mock_client = MagicMock()
        mock_profiles = MagicMock()
        mock_profiles.update.return_value = mock_profiles
        mock_profiles.select.return_value = mock_profiles
        mock_profiles.eq.return_value = mock_profiles
        mock_profiles.limit.return_value = mock_profiles
        mock_profiles.execute.return_value = MagicMock(data=[{
            "id": str(user_id),
            "display_name": "Alice Cooper",
            "email": "alice@example.com",
            "timezone": "UTC",
            "avatar_url": None,
        }])
        mock_client.table.return_value = mock_profiles
        mock_client.auth.admin.update_user_by_id.side_effect = Exception("Supabase Auth admin timeout")
        mock_get_supabase.return_value = mock_client

        app.dependency_overrides[get_current_user] = lambda: mock_user
        try:
            response = client.patch(
                "/api/auth/profile",
                json={"display_name": "Alice Cooper", "timezone": "UTC"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["display_name"] == "Alice Cooper"
            assert data["timezone"] == "UTC"
            assert data["auth_metadata_synced"] is False
            mock_profiles.update.assert_called_once_with({"display_name": "Alice Cooper", "timezone": "UTC"})
            mock_client.auth.admin.update_user_by_id.assert_called_once_with(
                str(user_id),
                {"user_metadata": {"display_name": "Alice Cooper", "full_name": "Alice Cooper"}},
            )
        finally:
            app.dependency_overrides.clear()

    @patch("app.api.auth.get_supabase_client")
    def test_update_profile_display_name_validation(self, mock_get_supabase):
        user_id = uuid4()
        mock_user = CurrentUser(id=user_id, email="alice@example.com")
        mock_get_supabase.return_value = MagicMock()
        app.dependency_overrides[get_current_user] = lambda: mock_user
        try:
            # Empty display name
            res_empty = client.patch("/api/auth/profile", json={"display_name": "   "})
            assert res_empty.status_code == 422
            assert "between 1 and 120" in res_empty.json()["detail"]

            # Exceeding length display name
            res_long = client.patch("/api/auth/profile", json={"display_name": "A" * 121})
            assert res_long.status_code == 422
            assert "between 1 and 120" in res_long.json()["detail"]

            # Empty timezone
            res_tz_empty = client.patch("/api/auth/profile", json={"timezone": "   "})
            assert res_tz_empty.status_code == 422
            assert "Timezone cannot be empty" in res_tz_empty.json()["detail"]
        finally:
            app.dependency_overrides.clear()
