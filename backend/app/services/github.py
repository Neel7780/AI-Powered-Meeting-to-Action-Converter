"""GitHub App credentials stay here; user OAuth is used only to prove installer access."""

import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import urlencode, urlparse

import httpx
import jwt
from fastapi import HTTPException
from postgrest.exceptions import APIError

from app.core.config import settings
from app.core.supabase import get_supabase_client

logger = logging.getLogger(__name__)

# Adding an action requires its own checked operation.
ACTIONS = {
    "read_repository": {
        "label": "Read repository details", "implemented": True, "permission": "metadata", "mode": "read"
    },
    "read_issues": {"label": "Read issues", "implemented": True, "permission": "issues", "mode": "read"},
    "read_pull_requests": {
        "label": "Read pull requests", "implemented": True, "permission": "pull_requests", "mode": "read"
    },
    "create_issues": {"label": "Create issues", "implemented": True, "permission": "issues", "mode": "write"},
    "comment": {"label": "Comment on issues", "implemented": True, "permission": "issues", "mode": "write"},
    "create_branch": {"label": "Create branches", "implemented": True, "permission": "contents", "mode": "write"},
    "open_pull_request": {
        "label": "Open pull requests", "implemented": True, "permission": "pull_requests", "mode": "write"
    },
}


def configured() -> bool:
    return all(getattr(settings, name) for name in (
        "GITHUB_APP_ID", "GITHUB_APP_SLUG", "GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET",
        "GITHUB_PRIVATE_KEY", "GITHUB_WEBHOOK_SECRET", "GITHUB_REDIRECT_URI",
    ))


def require_configured():
    redirect = urlparse(settings.GITHUB_REDIRECT_URI)
    secure_redirect = redirect.scheme == "https" or (
        settings.ENVIRONMENT == "development" and redirect.scheme == "http"
        and redirect.hostname in {"localhost", "127.0.0.1"}
    )
    if (not configured() or not secure_redirect or not settings.GITHUB_APP_ID.isdigit()
            or not re.fullmatch(r"[a-zA-Z0-9-]+", settings.GITHUB_APP_SLUG)):
        raise HTTPException(503, "GitHub integration is not configured. Contact your workspace administrator.")


def rpc(name: str, **params):
    try:
        return get_supabase_client().rpc(name, params).execute().data
    except APIError as exc:
        code = str(exc.code)
        if code == "42501":
            raise HTTPException(403, "GitHub access denied. Refresh your workspace permissions.") from None
        if code == "P0002":
            raise HTTPException(404, "GitHub connection or repository not found.") from None
        if code in {"22023", "23503", "23514"}:
            raise HTTPException(409, "GitHub connection changed. Refresh or reconnect and try again.") from None
        raise HTTPException(503, "GitHub settings could not be saved. Please retry.") from None


def database_rows(query) -> list[dict]:
    rows = []
    while True:
        batch = query.range(len(rows), len(rows) + 199).execute().data or []
        rows.extend(batch)
        if len(batch) < 200:
            return rows


def app_jwt() -> str:
    require_configured()
    now = int(time.time())
    try:
        return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": settings.GITHUB_CLIENT_ID},
                          settings.GITHUB_PRIVATE_KEY, algorithm="RS256")
    except (ValueError, jwt.PyJWTError):
        raise HTTPException(503, "GitHub App signing key is invalid.") from None


_GITHUB_ERROR_PATTERNS = (
    ("rate limit", "rate_limit"),
    ("archived", "archived"),
    ("issues are disabled", "issues_disabled"),
    ("reference already exists", "ref_exists"),
    ("repository rule", "ruleset"),
    ("rule violations", "ruleset"),
    ("verified signature", "signed_commits"),
    ("signed commits", "signed_commits"),
    ("not accessible to the integration", "not_accessible"),
    ("resource not accessible", "not_accessible"),
    ("permission", "permission"),
    ("bad credentials", "bad_credentials"),
    ("suspended", "suspended"),
    ("not found", "not_found"),
)

_GITHUB_ERROR_MESSAGES: dict[tuple[int, str], str] = {
    (403, "rate_limit"): "GitHub API rate limit reached (403). Wait a few minutes and retry.",
    (429, "rate_limit"): "GitHub API rate limit reached (429). Wait a few minutes and retry.",
    (403, "archived"): "This GitHub repository is archived (read-only).",
    (403, "not_accessible"): (
        "GitHub denied access (403: integration lacks permission for this repository). "
        "Accept permissions on GitHub, click Sync access, and retry."
    ),
    (403, "permission"): (
        "GitHub denied access (403: missing integration permission). "
        "Accept permissions on GitHub, click Sync access, and retry."
    ),
    (422, "ref_exists"): "That branch already exists on GitHub (422). Ask the agent to use a new branch name.",
    (422, "ruleset"): (
        "GitHub repository rules blocked this write (422). "
        "Check branch protection/rulesets or add the GitHub App as a bypass actor."
    ),
    (422, "signed_commits"): (
        "GitHub repository rules require signed commits or blocked this commit (422). "
        "Add the GitHub App to the ruleset bypass list or adjust the rule."
    ),
    (422, "not_accessible"): (
        "GitHub could not issue a write token for this repository (422). "
        "Verify repository selection and accepted permissions on GitHub, then click Sync access."
    ),
    (422, "permission"): (
        "GitHub rejected the requested permission scope (422). "
        "Verify app permissions on GitHub, then click Sync access."
    ),
}

_GITHUB_STATUS_DEFAULTS: dict[int, str] = {
    401: "GitHub authorization failed (401). Sync or reconnect GitHub, then retry.",
    403: "GitHub denied this operation (403). Verify app permissions, repository rules, and Sync access, then retry.",
    404: "GitHub resource or base branch was not found (404). Sync access and check repository/branch settings.",
    410: "This GitHub feature (such as Issues) is disabled on the repository (410).",
    422: "GitHub rejected this change (422). Verify branch rules, app permissions, and repository state.",
    429: "GitHub API rate limit reached (429). Wait a few minutes and retry.",
}


def _classify_github_error(response: httpx.Response) -> str:
    """Classify a GitHub API error into a fixed, secret-free diagnostic code."""
    headers = getattr(response, "headers", None) or {}
    if response.status_code in {403, 429} and headers.get("x-ratelimit-remaining") == "0":
        return "rate_limit"
    try:
        payload = response.json() if response.content else {}
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    parts = [str(payload.get("message") or "")]
    for err in payload.get("errors") or []:
        if isinstance(err, dict):
            parts.extend(str(err.get(k) or "") for k in ("code", "field", "message"))
    text = " ".join(parts).lower()
    for needle, reason in _GITHUB_ERROR_PATTERNS:
        if needle in text:
            return reason
    return ""


class GitHubError(HTTPException):
    def __init__(self, upstream_status: int, reason: str = ""):
        self.upstream_status = upstream_status
        self.reason = reason
        if upstream_status in _GITHUB_STATUS_DEFAULTS:
            detail = _GITHUB_ERROR_MESSAGES.get(
                (upstream_status, reason), _GITHUB_STATUS_DEFAULTS[upstream_status]
            )
            super().__init__(409, detail)
        else:
            super().__init__(502, "GitHub is temporarily unavailable. Please retry.")


async def request(method: str, path: str, token: str, **kwargs):
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            response = await client.request(method, f"https://api.github.com{path}", headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2026-03-10",
            }, **kwargs)
        if not 200 <= response.status_code < 300:
            reason = _classify_github_error(response)
            logger.warning(
                "GitHub API %s %s failed with HTTP %s (reason=%s)",
                method,
                path.split("?", 1)[0],
                response.status_code,
                reason or "unknown",
            )
            raise GitHubError(response.status_code, reason)
        return response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Could not reach GitHub. Please retry.") from None


async def paginate(path: str, token: str, key: str) -> list[dict]:
    rows = []
    for page in range(1, 101):
        data = await request("GET", path, token, params={"per_page": 100, "page": page})
        batch = data[key]
        rows.extend(batch)
        if len(batch) < 100:
            return rows
    # shortcut: at most 10,000 repositories per installation, add background pagination above that scale.
    raise HTTPException(502, "GitHub installation is too large to synchronize in one request.")


def new_state(workspace_id, user_id, phase="install", installation_id=None) -> str:
    state = secrets.token_urlsafe(32)
    rpc("github_begin_state", p_workspace_id=str(workspace_id), p_actor_id=str(user_id),
        p_state_hash=hashlib.sha256(state.encode()).hexdigest(), p_phase=phase, p_installation_id=installation_id)
    return state


def consume_state(state: str, user_id, phase: str) -> dict:
    row = rpc("github_consume_state", p_state_hash=hashlib.sha256(state.encode()).hexdigest(),
              p_actor_id=str(user_id), p_phase=phase)
    if not row:
        raise HTTPException(400, "GitHub connection expired or was already used. Start Connect GitHub again.")
    return row


def verifier(state: str) -> str:
    return base64.urlsafe_b64encode(hmac.digest(
        settings.GITHUB_CLIENT_SECRET.encode(), state.encode(), "sha256"
    )).rstrip(b"=").decode()


def authorization_url(state: str, *, choose_account: bool = False) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier(state).encode()).digest()).rstrip(b"=").decode()
    params = {
        "client_id": settings.GITHUB_CLIENT_ID, "redirect_uri": settings.GITHUB_REDIRECT_URI,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    }
    if choose_account:
        params["prompt"] = "select_account"
    return "https://github.com/login/oauth/authorize?" + urlencode(params)


async def exchange_code(code: str, state: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
            response = await client.post("https://github.com/login/oauth/access_token", headers={
                "Accept": "application/json",
            }, json={"client_id": settings.GITHUB_CLIENT_ID, "client_secret": settings.GITHUB_CLIENT_SECRET,
                     "redirect_uri": settings.GITHUB_REDIRECT_URI, "code": code, "code_verifier": verifier(state)})
        data = response.json()
        if response.status_code != 200 or not data.get("access_token") or data.get("error"):
            raise HTTPException(400, "GitHub authorization failed or expired. Start Connect GitHub again.")
        return data["access_token"]
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Could not verify GitHub authorization. Start Connect GitHub again.") from None


async def installation_token(
    installation_id: int,
    repository_id: int | None = None,
    *,
    action: str = "read_repository",
    extra_permissions: dict[str, str] | None = None,
) -> str:
    # Enumeration needs installation-wide metadata; workspace operations always pass one repository ID.
    payload = {"permissions": {"metadata": "read"}}
    if repository_id is not None:
        payload["repository_ids"] = [repository_id]
    if action == "implement_issue":
        if repository_id is None:
            raise ValueError("Invalid installation token scope")
        payload["permissions"].update({"contents": "write", "pull_requests": "write"})
    else:
        policy = ACTIONS[action]
        if not policy["implemented"] or (repository_id is None and action != "read_repository"):
            raise ValueError("Invalid installation token scope")
        payload["permissions"][policy["permission"]] = policy["mode"]
    if extra_permissions:
        payload["permissions"].update(extra_permissions)
    data = await request("POST", f"/app/installations/{installation_id}/access_tokens", app_jwt(), json=payload)
    return data["token"]


def has_contents_access(context: dict) -> bool:
    return (
        action_allowed("read_repository", context["level"], context["denied_actions"], context["permissions"])
        and context["permissions"].get("contents") in {"read", "write"}
    )


async def read_installation_token(installation_id: int, repository_id: int, context: dict) -> str:
    """Create a single-repository read-only token scoped to the member's allowed GitHub permissions."""
    allowed = set(allowed_actions(context))
    if "read_repository" not in allowed:
        raise HTTPException(403, "This GitHub action is not allowed for this repository.")
    permissions = {"metadata": "read"}
    if has_contents_access(context):
        permissions["contents"] = "read"
    if "read_issues" in allowed:
        permissions["issues"] = "read"
    if "read_pull_requests" in allowed:
        permissions["pull_requests"] = "read"
    payload = {"repository_ids": [repository_id], "permissions": permissions}
    data = await request("POST", f"/app/installations/{installation_id}/access_tokens", app_jwt(), json=payload)
    return data["token"]


def installation_record(data: dict, observed_at: str) -> dict:
    return {
        "id": data["id"], "account_id": data["account"]["id"], "account_login": data["account"]["login"],
        "account_type": data["account"]["type"], "permissions": data.get("permissions", {}),
        "status": "suspended" if data.get("suspended_at") else "active", "observed_at": observed_at,
    }


def repository_records(rows: list[dict]) -> list[dict]:
    return [{"repository_id": r["id"], "full_name": r["full_name"], "private": r["private"]} for r in rows]


async def discover_installations(code: str, state: str) -> dict:
    user_token = await exchange_code(code, state)
    identity = await request("GET", "/user", user_token)
    installations = await paginate("/user/installations", user_token, "installations")
    return {
        "github_login": identity["login"],
        "installations": [
            {"id": item["id"], "account_login": item["account"]["login"], "account_type": item["account"]["type"]}
            for item in installations
            if str(item["app_id"]) == settings.GITHUB_APP_ID and not item.get("suspended_at") and item.get("account")
        ],
    }


async def verify_installer(installation_id: int, code: str, state: str) -> tuple[dict, list[dict]]:
    observed_at = datetime.now(UTC).isoformat()
    user_token = await exchange_code(code, state)
    # This token is never used for workspace operations or stored, including its refresh token.
    installations = await paginate("/user/installations", user_token, "installations")
    if not any(i["id"] == installation_id and str(i["app_id"]) == settings.GITHUB_APP_ID for i in installations):
        raise HTTPException(403, "The authorizing GitHub account cannot access this installation.")
    repos = await paginate(f"/user/installations/{installation_id}/repositories", user_token, "repositories")
    repos = [r for r in repos if r.get("permissions", {}).get("admin") is True]
    if not repos:
        raise HTTPException(403, "You need GitHub administrator access to at least one selected repository.")
    data = await request("GET", f"/app/installations/{installation_id}", app_jwt())
    if str(data["app_id"]) != settings.GITHUB_APP_ID or data.get("suspended_at"):
        raise HTTPException(409, "GitHub installation is suspended or belongs to another app.")
    return installation_record(data, observed_at), repository_records(repos)


async def snapshot(installation_id: int) -> tuple[dict, list[dict]]:
    observed_at = datetime.now(UTC).isoformat()
    try:
        data = await request("GET", f"/app/installations/{installation_id}", app_jwt())
    except GitHubError as exc:
        if exc.upstream_status != 404:
            raise
        return {"id": installation_id, "status": "deleted", "observed_at": observed_at}, []
    record = installation_record(data, observed_at)
    if record["status"] != "active":
        return record, []
    token = await installation_token(installation_id)
    repos = await paginate("/installation/repositories", token, "repositories")
    return record, repository_records(repos)


def action_allowed(action: str, level: str, denied: list[str], permissions: dict) -> bool:
    policy = ACTIONS.get(action)
    if not policy or not policy["implemented"] or level not in {"read", "write"} or action in denied:
        return False
    granted = permissions.get(policy["permission"])
    return (policy["mode"] == "read" and granted in {"read", "write"}) or (
        policy["mode"] == "write" and level == "write" and granted == "write"
    )


def allowed_actions(context: dict) -> list[str]:
    return [
        action for action in ACTIONS
        if action_allowed(action, context["level"], context["denied_actions"], context["permissions"])
    ]


def repository_context(workspace_id, user_id, repository_id: int) -> dict:
    context = rpc("github_repository_context", p_workspace_id=str(workspace_id), p_actor_id=str(user_id),
                  p_repository_id=repository_id)
    if not context:
        raise HTTPException(404, "Repository not found or access denied.")
    return context


def authorize_repository(workspace_id, user_id, repository_id: int, action="read_repository") -> dict:
    context = repository_context(workspace_id, user_id, repository_id)
    if not action_allowed(action, context["level"], context["denied_actions"], context["permissions"]):
        raise HTTPException(403, "This GitHub action is not allowed for this repository.")
    return context


def verify_signature(body: bytes, signature: str):
    if not settings.GITHUB_WEBHOOK_SECRET:
        raise HTTPException(503, "GitHub webhook is not configured.")
    expected = "sha256=" + hmac.new(settings.GITHUB_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not re.fullmatch(r"sha256=[0-9a-f]{64}", signature) or not hmac.compare_digest(expected, signature):
        raise HTTPException(401, "Invalid GitHub webhook signature.")
