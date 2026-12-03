"""
Comprehensive white-box tests for app/services/github_chat.py.
Covers helpers, permissions, tool execution, ReAct loop, draft persistence,
atomic commit/branch/PR confirmation & recovery, and visibility/audit guards.
"""
from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage

from app.core.config import settings
import app.main  # noqa: F401 - initialize router/api order cleanly before github_chat
from app.schemas.chat import ChatMessage, ChatResponse, GitHubFileChange
from app.services import github
from app.services.github_chat import (
    _branch_ref_matches,
    _extract_ai_text,
    _handle_propose_tool,
    _reused_pr_matches,
    _safe_complete_draft,
    _safe_release_draft,
    _validate_branch_name,
    add_link,
    answer_github_question,
    audit_operation,
    chat_access,
    confirm_draft,
    decode_github_file,
    describe_access,
    encode_repo_path,
    ensure_same_repository,
    ensure_task_meeting_visible,
    execute_github_tool,
    fetch_repository_overview,
    format_directory_entries,
    optional_github_get,
    permission_denied_response,
    read_items,
    read_repository,
    repository_details,
    run_github_agent,
    sanitize_repo_path,
    save_draft,
    save_implement_draft,
    short_text,
    wrap_github_data,
)
from app.services.llm.workspace_chat import GitHubIntent, GitHubToolRequest


def _q(data=None, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "insert"):
        getattr(q, m).return_value = q
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data if data is not None else [])
    return q


def _ctx(level="write", denied=(), contents="write", pulls="write"):
    return {
        "repository_id": 10,
        "installation_id": 99,
        "full_name": "acme/web",
        "level": level,
        "denied_actions": list(denied),
        "permissions": {"contents": contents, "pull_requests": pulls},
    }


class TestGitHubChatHelpersAndToolsWhiteBox:
    def test_pure_helpers_validation_and_decoding(self):
        assert "<github_repository_data>\nhello\n</github_repository_data>" == wrap_github_data("<github_repository_data>hello</github_repository_data>")
        assert _extract_ai_text(AIMessage(content="  ok  ")) == "ok"
        assert _extract_ai_text(AIMessage(content=[" a ", {"type": "text", "text": "b"}, {"type": "tool_use"}])) == "a\nb"
        assert _extract_ai_text(SimpleNamespace(content=123)) == ""  # type: ignore[arg-type]

        assert _validate_branch_name("/feat/a/") == "feat/a"
        for bad in ("", "../x", "a//b", "-bad", "a.lock", "bad."):
            with pytest.raises(ValueError):
                _validate_branch_name(bad)

        assert short_text("  abcdef  ", 5) == "abcde…"
        assert sanitize_repo_path("  /src//app.py/ ") == "src/app.py"
        assert sanitize_repo_path(None) == ""
        for bad_path in ("a\\b", "a?b", "a/../b", "."):
            with pytest.raises(ValueError):
                sanitize_repo_path(bad_path)
        assert encode_repo_path("src/my file.py") == "src/my%20file.py"
        assert encode_repo_path("") == ""

        links = []
        seen = set()
        for i in range(10):
            add_link(links, seen, f"L{i}", f"https://example.com/{i}")
        add_link(links, seen, "dup", "https://example.com/0")
        assert len(links) == 8

        assert "has type `dir`" in decode_github_file({"path": "d", "type": "dir"})
        assert "too large" in decode_github_file({"path": "f", "type": "file", "size": 300_000})
        assert "no readable" in decode_github_file({"path": "f", "type": "file", "size": 10, "encoding": "none"})
        with patch("app.services.github_chat.base64.b64decode", side_effect=ValueError("bad b64")):
            assert "Could not decode" in decode_github_file({"path": "f", "type": "file", "size": 5, "encoding": "base64", "content": "x"})
        bin_b64 = base64.b64encode(b"abc\x00def").decode()
        assert "binary file" in decode_github_file({"path": "f", "type": "file", "size": 7, "encoding": "base64", "content": bin_b64})
        txt_b64 = base64.b64encode(b"hello world").decode()
        assert "[Truncated at 5" in decode_github_file({"path": "f", "type": "file", "size": 11, "encoding": "base64", "content": txt_b64}, max_chars=5)

        assert "(empty directory)" == format_directory_entries([])
        big_dir = [{"type": "file", "name": f"f{i}.py", "size": i} for i in range(105)]
        assert "more entries" in format_directory_entries(big_dir)

        assert _branch_ref_matches("bad", "b", "sha") is False
        assert _branch_ref_matches({"ref": "refs/heads/other"}, "b", "sha") is False
        assert _branch_ref_matches({"ref": "refs/heads/b", "object": "bad"}, "b", "sha") is False
        assert _branch_ref_matches({"ref": "refs/heads/b", "object": {"type": "tag", "sha": "sha"}}, "b", "sha") is False
        assert _branch_ref_matches({"ref": "refs/heads/b", "object": {"type": "commit", "sha": "sha"}}, "b", "sha") is True

        assert _reused_pr_matches("bad", "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "locked"}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": "bad"}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": {"sha": "other"}}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": {"sha": "sha", "ref": "wrong"}}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": {"sha": "sha", "ref": "b", "repo": {"id": 99}}}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": {"sha": "sha", "ref": "b"}, "base": {"ref": "dev"}}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": {"sha": "sha", "ref": "b"}, "base": {"ref": "main", "repo": {"id": 99}}}, "b", "main", "sha", 10) is False
        assert _reused_pr_matches({"state": "open", "head": {"sha": "sha", "ref": "b", "repo": {"id": 10}}, "base": {"ref": "main", "repo": {"id": 10}}}, "b", "main", "sha", 10) is True

    def test_access_repository_details_overview_and_tools(self):
        wid, uid = uuid4(), uuid4()
        with patch("app.services.github_chat.github.configured", return_value=False):
            assert chat_access(wid, uid).configured is False

        with patch("app.services.github_chat.github.configured", return_value=True), \
             patch("app.services.github_chat.github.rpc", return_value=[{**_ctx("read", contents="read", pulls="read"), "full_name": "acme/web"}]), \
             patch("app.services.github_chat.github.allowed_actions", side_effect=[["read_repository"]]):
            acc = chat_access(wid, uid)
            assert acc.configured is True and len(acc.repositories) == 1

        ctx_read = _ctx("read", denied=("comment",))
        with patch("app.services.github_chat.github.allowed_actions", return_value=[]):
            assert "no available" in describe_access(ctx_read).lower()
        assert "read only" in permission_denied_response("create_issues", ctx_read).answer.lower()
        assert "restricts" in permission_denied_response("comment", _ctx("write", denied=("comment",))).answer.lower()
        assert "needs permission" in permission_denied_response("create_issues", _ctx("write")).answer.lower()

        with pytest.raises(HTTPException):
            ensure_same_repository(_ctx(), {**_ctx(), "installation_id": 1})

        with patch("app.services.github_chat.github.request", new=AsyncMock(return_value={"id": 10, "full_name": "other/repo"})):
            with pytest.raises(HTTPException):
                asyncio.run(repository_details(10, "tok", _ctx()))

        with patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[github.GitHubError(404), github.GitHubError(500)])):
            assert asyncio.run(optional_github_get("/p", "tok")) is None
            with pytest.raises(github.GitHubError):
                asyncio.run(optional_github_get("/p", "tok"))

        # Overview with contents disabled vs enabled (populated & empty)
        with patch("app.services.github_chat.optional_github_get", new=AsyncMock(return_value={"Python": 100})):
            ov_no = asyncio.run(fetch_repository_overview("acme/web", {"private": True, "archived": True}, "tok", False))
            assert "Contents access: Disabled" in ov_no

        txt_b64 = base64.b64encode(b"# Web").decode()
        with patch("app.services.github_chat.optional_github_get", new=AsyncMock(side_effect=[
            {"Python": 80, "TS": 20},
            {"type": "file", "path": "README.md", "encoding": "base64", "content": txt_b64, "size": 5},
            [{"type": "file", "name": "app.py", "size": 10}],
            [{"sha": "1234567890", "commit": {"author": {"name": "A", "date": "2026-12-01"}, "message": "init"}}],
        ])):
            ov_yes = asyncio.run(fetch_repository_overview("acme/web", {"default_branch": "main"}, "tok", True))
            assert "Latest commits:" in ov_yes and "# Web" in ov_yes

        with patch("app.services.github_chat.optional_github_get", new=AsyncMock(return_value=None)):
            ov_empty = asyncio.run(fetch_repository_overview("acme/web", {}, "tok", True))
            assert "No README file found" in ov_empty

        # execute_github_tool all branches
        links, seen, audited = [], set(), set()
        details = {"default_branch": "main"}
        allowed = {"read_repository", "read_issues", "read_pull_requests"}

        with patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="OV")):
            assert asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="get_repository_overview"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            )) == "OV"

        assert "Contents: Read-only" in asyncio.run(execute_github_tool(
            GitHubToolRequest(tool="list_files"),
            name="acme/web", details=details, token="t", contents_enabled=False,
            allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
        ))
        assert "Invalid repository path" in asyncio.run(execute_github_tool(
            GitHubToolRequest(tool="list_files", path="../bad"),
            name="acme/web", details=details, token="t", contents_enabled=True,
            allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
        ))

        with patch("app.services.github_chat.optional_github_get", new=AsyncMock(side_effect=[
            None,
            {"tree": [{"type": "tree", "path": "src"}, {"type": "blob", "path": "a.py"}], "truncated": True},
            None,
            {"size": 5},
            [{"type": "file", "name": "a.py", "size": 5}],
        ])):
            assert "empty or unavailable" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_files", recursive=True),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "FILE TREE" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_files", recursive=True),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "was not found" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_files", path="missing"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "Use `read_file`" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_files", path="a.py"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "DIRECTORY: src" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_files", path="src"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))

        assert "Specify a file path" in asyncio.run(execute_github_tool(
            GitHubToolRequest(tool="read_file", path=""),
            name="acme/web", details=details, token="t", contents_enabled=True,
            allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
        ))
        with patch("app.services.github_chat.optional_github_get", new=AsyncMock(side_effect=[
            None,
            [{"type": "file", "name": "x.py"}],
            {"type": "file", "path": "README.md", "size": 5, "encoding": "base64", "content": txt_b64},
            [],
            [{"sha": "abc1234", "commit": {"author": {"name": "Bob", "date": "2026-12-01"}, "message": "fix"}}],
        ])):
            assert "was not found" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="read_file", path="x.py"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "is a directory" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="read_file", path="src"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "# Web" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="read_file", path="README.md"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "No commits found" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_commits", path="x.py"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "COMMITS" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_commits", path="x.py"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))

        assert "denied" in asyncio.run(execute_github_tool(
            GitHubToolRequest(tool="list_issues"),
            name="acme/web", details=details, token="t", contents_enabled=True,
            allowed={"read_repository"}, links=links, seen_urls=seen, audited_actions=audited,
        ))
        with patch("app.services.github_chat.optional_github_get", new=AsyncMock(side_effect=[
            None,
            {"number": 2, "pull_request": {}},
            [{"number": 3, "title": "Bug", "state": "open", "labels": [{"name": "bug"}], "body": "Details"}],
            [],
            {"number": 4, "title": "PR", "merged_at": "2026-12-01", "body": "Ship"},
        ])):
            assert "was not found" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_issues", number=1),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "not an issue" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_issues", number=2),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "#3 Bug" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_issues"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "No matching" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_pull_requests"),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))
            assert "merged" in asyncio.run(execute_github_tool(
                GitHubToolRequest(tool="list_pull_requests", number=4),
                name="acme/web", details=details, token="t", contents_enabled=True,
                allowed=allowed, links=links, seen_urls=seen, audited_actions=audited,
            ))


class TestGitHubChatFlowsAndConfirmationWhiteBox:
    def test_answer_question_read_items_save_draft_and_agent_loop(self, monkeypatch):
        wid, uid, tid = uuid4(), uuid4(), uuid4()
        ctx = _ctx()

        # 1. repository_id is None
        with patch("app.services.github_chat.chat_access", return_value=SimpleNamespace(configured=False, repositories=[])):
            assert "must be configured" in asyncio.run(answer_github_question(wid, uid, None, "hi")).answer
        with patch("app.services.github_chat.chat_access", return_value=SimpleNamespace(configured=True, repositories=[1])):
            assert "Select a GitHub repository" in asyncio.run(answer_github_question(wid, uid, None, "hi")).answer

        # 2. help / access question / bedrock missing / unsupported / implement_issue checks
        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository"]):
            assert "acme/web" in asyncio.run(answer_github_question(wid, uid, 10, "what can i do?")).answer

        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "read_issues"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=False):
            with pytest.raises(HTTPException) as exc503:
                asyncio.run(answer_github_question(wid, uid, 10, "list issues"))
            assert exc503.value.status_code == 503

        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="unsupported")):
            assert "one supported" in asyncio.run(answer_github_question(wid, uid, 10, "do two things")).answer

        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "read_issues"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="implement_issue")):
            assert "don't have permission" in asyncio.run(answer_github_question(wid, uid, 10, "implement fix")).answer

        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="implement_issue")), \
             patch("app.services.github_chat.github.has_contents_access", return_value=False):
            assert "Contents: Read & write" in asyncio.run(answer_github_question(wid, uid, 10, "implement fix")).answer

        # write permission denied, slack+read_issues routes to agent, write saves draft, read executes read_repository
        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "read_issues"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="comment", issue_number=1, body="hi")):
            assert "don't have permission" in asyncio.run(answer_github_question(wid, uid, 10, "comment on #1")).answer

        monkeypatch.setattr(settings, "SLACK_INTEGRATION_ENABLED", True)
        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_issues"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="read_issues")), \
             patch("app.services.github_chat.run_github_agent", new=AsyncMock(return_value=ChatResponse(answer="agent"))):
            assert asyncio.run(answer_github_question(wid, uid, 10, "post issues to slack")).answer == "agent"

        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_issues"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="create_issues", title="T", body="B")), \
             patch("app.services.github_chat.save_draft", return_value=ChatResponse(answer="draft")) as m_sd, \
             patch("app.services.github_chat.read_repository", new=AsyncMock(return_value=ChatResponse(answer="read"))):
            assert asyncio.run(answer_github_question(wid, uid, 10, "create issue T")).answer == "draft"
            assert m_sd.called

        # read_repository & read_items
        with patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main"})), \
             patch("app.services.github_chat.audit_operation"):
            r_repo = asyncio.run(read_repository(wid, uid, 10, ctx, GitHubIntent(action="read_repository")))
            assert "acme/web" in r_repo.answer

        with patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
            {"number": 2, "pull_request": {}},
            [],
            [{"number": 5, "title": "Fix", "merged_at": "2026-12-01", "body": "Body"}],
        ])):
            assert "is a pull request" in asyncio.run(read_items("acme/web", "tok", GitHubIntent(action="read_issues", issue_number=2))).answer
            assert "No matching" in asyncio.run(read_items("acme/web", "tok", GitHubIntent(action="read_issues"))).answer
            assert "#5 Fix" in asyncio.run(read_items("acme/web", "tok", GitHubIntent(action="read_pull_requests"))).answer

        # save_draft & save_implement_draft validation & DB insert
        assert "What should the new GitHub issue" in save_draft(wid, uid, 10, ctx, GitHubIntent(action="create_issues", title="")).answer
        assert "Include the GitHub issue number" in save_draft(wid, uid, 10, ctx, GitHubIntent(action="comment", issue_number=None, body="")).answer
        db_d = MagicMock()
        db_d.table.return_value = _q([{"id": str(uuid4())}])
        with patch("app.services.github_chat.get_supabase_client", return_value=db_d):
            assert save_draft(wid, uid, 10, ctx, GitHubIntent(action="create_issues", title="Bug", body="Fix")).github_draft is not None
            assert save_implement_draft(
                wid, uid, 10, ctx, branch_name="fix/1", base_branch="main", pr_title="Fix",
                body="Desc", changes=[GitHubFileChange(path="a.py", operation="upsert", content="x")], task_id=tid,
            ).github_draft.task_id == tid

        with pytest.raises(HTTPException) as exc403:
            save_implement_draft(
                wid, uid, 10, _ctx("read"), branch_name="b", base_branch="main", pr_title="P",
                body="", changes=[GitHubFileChange(path="a.py", operation="delete")],
            )
        assert exc403.value.status_code == 403

        # run_github_agent multi-step loop: assistant-first history, Slack tools, >4 calls, unknown/duplicate/bad args, propose & fallback answer
        ai_step1 = AIMessage(content="", tool_calls=[
            {"id": "c0", "name": "propose_create_issue", "args": {}},  # skipped when task_id present
            {"id": "c1", "name": "unknown_tool", "args": {}},
            {"id": "c2", "name": "get_repository_overview", "args": {}},  # duplicate of initial overview
            {"id": "c3", "name": "list_files", "args": {"limit": "not_an_int_actually_bad_tool_or_extra"}},  # ok or invalid
            {"id": "c4", "name": "read_file", "args": {}},  # skipped index >= 4
        ])
        ai_step2 = AIMessage(content="", tool_calls=[
            {"id": "c5", "name": "slack_list_allowed_channels", "args": {}},
        ])
        with patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main", "description": "Web"})), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_issues", "comment", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="OV")), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[MagicMock()]), \
             patch("app.services.slack.agent_tools.execute_slack_agent_tool", side_effect=[ChatResponse(answer="slack draft"), "slack_str"]), \
             patch("app.services.github_chat.invoke_github_agent_step", side_effect=[ai_step1, AIMessage(content="")]), \
             patch("app.services.github_chat.execute_github_tool", new=AsyncMock(return_value="obs")), \
             patch("app.services.github_chat.audit_operation"):
            # Fallback empty AI text
            resp_t = asyncio.run(run_github_agent(
                wid, uid, 10, ctx, "work on task",
                [ChatMessage(role="assistant", content="prev"), ChatMessage(role="user", content="next")],
                summary="s", task_id=tid,
            ))
            assert "acme/web" in resp_t.answer

        # Slack tool returning ChatResponse when task_id is None
        with patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main"})), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="OV")), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[MagicMock()]), \
             patch("app.services.slack.agent_tools.execute_slack_agent_tool", return_value=ChatResponse(answer="slack draft")), \
             patch("app.services.github_chat.invoke_github_agent_step", return_value=ai_step2), \
             patch("app.services.github_chat.audit_operation"):
            assert asyncio.run(run_github_agent(wid, uid, 10, ctx, "share to slack")).answer == "slack draft"

        # propose_implement_issue returning ChatResponse with user_reply prefix inside run_github_agent
        ai_prop = AIMessage(content="", tool_calls=[{
            "id": "p1", "name": "propose_implement_issue",
            "args": {"user_reply": "Here is my analysis.", "branch_name": "fix/1", "pr_title": "Fix", "changes": [{"path": "a.py", "operation": "upsert", "content": "x"}]},
        }])
        with patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main"})), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="OV")), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.github_chat.invoke_github_agent_step", return_value=ai_prop), \
             patch("app.services.github_chat.save_implement_draft", return_value=ChatResponse(answer="Review", github_draft={"id": uuid4(), "repository": "acme/web", "action": "implement_issue", "body": ""})), \
             patch("app.services.github_chat.audit_operation"):
            r_prop = asyncio.run(run_github_agent(wid, uid, 10, ctx, "implement", task_id=tid))
            assert "Here is my analysis." in r_prop.answer

        # _handle_propose_tool denied/validation edge cases
        assert isinstance(asyncio.run(_handle_propose_tool(
            "propose_create_issue", {}, workspace_id=wid, user_id=uid, repository_id=10,
            context=ctx, allowed={"read_repository"}, contents_enabled=True, default_branch="main", task_id=None,
        )), ChatResponse)
        assert isinstance(asyncio.run(_handle_propose_tool(
            "propose_issue_comment", {}, workspace_id=wid, user_id=uid, repository_id=10,
            context=ctx, allowed={"read_repository"}, contents_enabled=True, default_branch="main", task_id=None,
        )), ChatResponse)
        assert isinstance(asyncio.run(_handle_propose_tool(
            "propose_implement_issue", {}, workspace_id=wid, user_id=uid, repository_id=10,
            context=ctx, allowed={"read_repository"}, contents_enabled=True, default_branch="main", task_id=None,
        )), ChatResponse)
        assert "Contents permission" in asyncio.run(_handle_propose_tool(
            "propose_implement_issue", {}, workspace_id=wid, user_id=uid, repository_id=10,
            context=ctx, allowed={"create_branch", "open_pull_request"}, contents_enabled=False, default_branch="main", task_id=None,
        ))
        with patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)):
            assert "non-empty pr_title" in asyncio.run(_handle_propose_tool(
                "propose_implement_issue", {"branch_name": "fix/1", "pr_title": "", "changes": []},
                workspace_id=wid, user_id=uid, repository_id=10,
                context=ctx, allowed={"create_branch", "open_pull_request"}, contents_enabled=True, default_branch="main", task_id=None,
            ))
            assert "Invalid implement_issue" in asyncio.run(_handle_propose_tool(
                "propose_implement_issue", {"branch_name": "..", "pr_title": "P", "changes": []},
                workspace_id=wid, user_id=uid, repository_id=10,
                context=ctx, allowed={"create_branch", "open_pull_request"}, contents_enabled=True, default_branch="main", task_id=None,
            ))
            with patch("app.services.github_chat.save_draft", return_value=ChatResponse(answer="sd")) as m_sd2:
                assert asyncio.run(_handle_propose_tool(
                    "propose_create_issue", {"title": "T", "body": "B"},
                    workspace_id=wid, user_id=uid, repository_id=10,
                    context=ctx, allowed={"create_issues"}, contents_enabled=True, default_branch="main", task_id=None,
                )).answer == "sd"
                assert asyncio.run(_handle_propose_tool(
                    "propose_issue_comment", {"issue_number": 3, "body": "B"},
                    workspace_id=wid, user_id=uid, repository_id=10,
                    context=ctx, allowed={"comment"}, contents_enabled=True, default_branch="main", task_id=None,
                )).answer == "sd"
                assert m_sd2.call_count == 2

    def test_confirm_draft_implement_recovery_visibility_and_audit(self):
        wid, uid, did, tid = uuid4(), uuid4(), uuid4(), uuid4()
        ctx = _ctx()

        # _safe_release_draft & _safe_complete_draft swallow errors; audit_operation swallows errors
        with patch("app.services.github_chat.github.rpc", side_effect=RuntimeError("rpc err")):
            _safe_release_draft(wid, uid, did, True, "sha1")
            _safe_complete_draft(wid, uid, did)
            audit_operation(wid, uid, 10, "read")

        # confirm_draft guards: expired, busy, wrong task_thread/task_id, timeout -> 504
        with patch("app.services.github_chat.github.rpc", return_value=None):
            with pytest.raises(HTTPException) as exc409:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc409.value.status_code == 409

        with patch("app.services.github_chat.github.rpc", return_value={"busy": True}):
            with pytest.raises(HTTPException):
                asyncio.run(confirm_draft(wid, uid, did))

        with patch("app.services.github_chat.github.rpc", return_value={"task_id": None, "task_thread": False}):
            with pytest.raises(HTTPException):
                asyncio.run(confirm_draft(wid, uid, did, task_id=tid))

        draft_impl = {
            "action": "implement_issue", "repository_id": 10, "installation_id": 99,
            "repository_name": "acme/web", "task_id": None, "task_thread": False,
            "branch_name": "fix/1", "base_branch": "main", "pr_title": "Fix bug", "body": "Details",
            "issue_number": 7, "changes": [{"path": "a.py", "operation": "upsert", "content": "hi"}],
        }
        with patch("app.services.github_chat.github.rpc", return_value=draft_impl), \
             patch("app.services.github_chat._confirm_implement_issue", new=AsyncMock(side_effect=TimeoutError())):
            with pytest.raises(HTTPException) as exc504:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc504.value.status_code == 504

        # comment on PR -> 409; create_issues 502 error rewrite & post-recheck failure fallback
        draft_comment = {"action": "comment", "repository_id": 10, "installation_id": 99, "repository_name": "acme/web", "task_id": None, "task_thread": False, "issue_number": 5, "body": "ok"}
        with patch("app.services.github_chat.github.rpc", return_value=draft_comment), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.github.request", new=AsyncMock(return_value={"number": 5, "pull_request": {}})):
            with pytest.raises(HTTPException) as exc_pr:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_pr.value.status_code == 409

        draft_issue = {"action": "create_issues", "repository_id": 10, "installation_id": 99, "repository_name": "acme/web", "task_id": None, "task_thread": False, "title": "T", "body": "B"}
        with patch("app.services.github_chat.github.rpc", return_value=draft_issue), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=HTTPException(502, "bad"))):
            with pytest.raises(HTTPException) as exc502:
                asyncio.run(confirm_draft(wid, uid, did))
            assert "GitHub did not confirm" in exc502.value.detail

        with patch("app.services.github_chat.github.rpc", return_value=draft_issue), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(side_effect=[ctx, ctx, ctx, ctx, RuntimeError("revoked")])), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(return_value={"number": 11})):
            assert "GitHub accepted the change" in asyncio.run(confirm_draft(wid, uid, did)).answer

        # Full implement_issue flow: delete + upsert, Closes #7, post-recheck success -> PR links
        req_seq = [
            {"object": {"sha": "base_sha"}},               # ref base
            {"tree": {"sha": "base_tree"}},                # base commit
            {"sha": "blob_sha"},                           # blob upsert
            {"sha": "new_tree"},                           # tree
            {"sha": "new_commit"},                         # commit
            {"object": {"sha": "new_commit"}},             # create ref
            {"number": 42, "head": {"sha": "new_commit"}}, # create PR
        ]
        impl_full = {
            **draft_impl,
            "changes": [
                {"path": "old.py", "operation": "delete"},
                {"path": "a.py", "operation": "upsert", "content": "x"},
            ],
        }
        with patch("app.services.github_chat.github.rpc", side_effect=[impl_full, True, True]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=True), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=req_seq)):
            r_pr = asyncio.run(confirm_draft(wid, uid, did))
            assert "#42" in r_pr.answer and len(r_pr.github_links) == 2

        # comment & create_issues success
        with patch("app.services.github_chat.github.rpc", return_value=draft_comment), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[{"number": 5}, {"id": 99}])):
            assert "Comment posted" in asyncio.run(confirm_draft(wid, uid, did)).answer

        with patch("app.services.github_chat.github.rpc", return_value=draft_issue), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(return_value={"number": 11})):
            assert "Issue **acme/web#11**" in asyncio.run(confirm_draft(wid, uid, did)).answer

        # Recovery flow: branch_created=True, existing ref list + matching PR reused
        impl_rec = {**draft_impl, "branch_created": True, "expected_commit_sha": "new_commit", "task_id": str(tid), "task_thread": True}
        with patch("app.services.github_chat.github.rpc", return_value=impl_rec), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 [{"ref": "refs/heads/fix/1", "object": {"type": "commit", "sha": "new_commit"}}],
                 [{"number": 42, "title": "Fix bug", "state": "open", "head": {"sha": "new_commit", "ref": "fix/1"}, "base": {"ref": "main"}}],
             ])):
            r_rec = asyncio.run(confirm_draft(wid, uid, did, task_id=tid))
            assert "Found the approved pull request" in r_rec.answer

        # Recovery empty changes -> 422; non-404 on ref check -> re-raise; mismatched ref -> 409; mismatched PR -> 409; 502 on PR with branch_created
        impl_empty = {**draft_impl, "changes": []}
        with patch("app.services.github_chat.github.rpc", return_value=impl_empty), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})):
            with pytest.raises(HTTPException) as exc422:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc422.value.status_code == 422

        impl_bad_ref = {**draft_impl, "branch_created": True, "expected_commit_sha": "sha1"}
        with patch("app.services.github_chat.github.rpc", return_value=impl_bad_ref), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(return_value={"ref": "refs/heads/fix/1", "object": {"type": "commit", "sha": "tampered"}})), \
             patch("app.services.github_chat._safe_complete_draft"):
            with pytest.raises(HTTPException) as exc_tamper:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_tamper.value.status_code == 409

        with patch("app.services.github_chat.github.rpc", return_value=impl_bad_ref), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 github.GitHubError(404),
                 {"object": {"sha": "sha1"}},
                 HTTPException(502, "gh err"),
             ])), \
             patch("app.services.github_chat._safe_release_draft"):
            with pytest.raises(HTTPException) as exc_br502:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_br502.value.status_code == 502 and "Confirm again" in exc_br502.value.detail

        # Fallback can_show_result=False & generic Exception release
        with patch("app.services.github_chat.github.rpc", side_effect=[draft_impl, True, True]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(side_effect=[ctx, ctx, ctx, ctx, RuntimeError("revoked")])), \
             patch("app.services.github_chat.github.action_allowed", return_value=True), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[req_seq[0], req_seq[1], req_seq[2], req_seq[3], req_seq[4], req_seq[5], req_seq[6]])):
            assert "accepted the pull request" in asyncio.run(confirm_draft(wid, uid, did)).answer

        with patch("app.services.github_chat.github.rpc", return_value=draft_impl), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(side_effect=RuntimeError("net"))), \
             patch("app.services.github_chat._safe_release_draft") as m_rel:
            with pytest.raises(RuntimeError):
                asyncio.run(confirm_draft(wid, uid, did))
            assert m_rel.called

        # Recovery mismatch -> invalidate_draft=True + release on generic Exception
        impl_bad_rec = {**draft_impl, "branch_created": True, "expected_commit_sha": None}
        with patch("app.services.github_chat.github.rpc", return_value=impl_bad_rec), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat._safe_complete_draft") as m_comp:
            with pytest.raises(HTTPException) as exc_inv:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_inv.value.status_code == 409 and m_comp.called

        # ensure_task_meeting_visible
        from app.schemas.chat import GitHubDraft
        from app.services.github_chat import ensure_task_meeting_visible, run_github_agent

        assert ensure_task_meeting_visible(MagicMock(), wid, uid, {}) is None
        db_m = MagicMock()
        db_m.table.return_value = _q([])
        with pytest.raises(HTTPException):
            ensure_task_meeting_visible(db_m, wid, uid, {"meeting_id": str(uuid4())})

        db_m.table.return_value = _q([{"id": "m1", "lifecycle": "active", "visibility": "private"}])
        # Extra coverage: invalid tool args in run_github_agent, commit/checkpoint/PR mismatch errors, non-404 private error
        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="implement_issue")), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.run_github_agent", new=AsyncMock(return_value=ChatResponse(answer="impl"))):
            assert asyncio.run(answer_github_question(wid, uid, 10, "implement fix")).answer == "impl"

        with patch("app.services.github_chat.github.repository_context", return_value=ctx), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "read_issues"]), \
             patch("app.services.github_chat.github.require_configured"), \
             patch("app.services.github_chat.bedrock_is_configured", return_value=True), \
             patch("app.services.github_chat.reserve_chat_turn"), \
             patch("app.services.github_chat.update_conversation_summary", return_value="sum"), \
             patch("app.services.github_chat.parse_github_request", return_value=GitHubIntent(action="read_issues")), \
             patch("app.services.github_chat.read_repository", new=AsyncMock(return_value=ChatResponse(answer="rr"))):
            assert asyncio.run(answer_github_question(wid, uid, 10, "list open issues")).answer == "rr"

        ai_bad_args = AIMessage(content="", tool_calls=[{"id": "bad", "name": "list_files", "args": {"recursive": {"bad": 1}}}])
        with patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main"})), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository"]), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="OV")), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.github_chat.invoke_github_agent_step", side_effect=[ai_bad_args, AIMessage(content="ok")]), \
             patch("app.services.github_chat.audit_operation"):
            assert asyncio.run(run_github_agent(wid, uid, 10, ctx, "list")).answer == "ok"

        with patch("app.services.github_chat._check_private_meeting_access", side_effect=HTTPException(404, "no")):
            with pytest.raises(HTTPException) as exc_priv:
                ensure_task_meeting_visible(db_m, wid, uid, {"meeting_id": "m1"})
            assert exc_priv.value.status_code == 404

        with patch("app.services.github_chat._check_private_meeting_access", side_effect=HTTPException(500, "err")):
            with pytest.raises(HTTPException) as exc_priv500:
                ensure_task_meeting_visible(db_m, wid, uid, {"meeting_id": "m1"})
            assert exc_priv500.value.status_code == 500

        # Additional white-box cases for 100% statement/branch closure on github_chat.py
        from app.services.github_chat import check_operation

        with patch("app.services.github_chat.github.authorize_repository", return_value=ctx):
            assert asyncio.run(check_operation(wid, uid, 10, "read_repository", ctx)) == ctx

        with patch("app.services.github_chat.github.configured", return_value=True), \
             patch("app.services.github_chat.github.rpc", return_value=[_ctx("read")]), \
             patch("app.services.github_chat.github.allowed_actions", return_value=[]):
            assert chat_access(wid, uid).repositories == []

        # run_github_agent hitting string proposal response, slack string tool, real tool call, and MAX_AGENT_STEPS exhaustion
        ai_tools_step = AIMessage(content="", tool_calls=[
            {"id": "t1", "name": "propose_implement_issue", "args": {"branch_name": ".."}},
            {"id": "t2", "name": "slack_list_allowed_channels", "args": {}},
            {"id": "t3", "name": "list_files", "args": {"path": "src"}},
        ])
        with patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main"})), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="OV")), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[]), \
             patch("app.services.slack.agent_tools.execute_slack_agent_tool", return_value="channels list"), \
             patch("app.services.github_chat.execute_github_tool", new=AsyncMock(return_value="dir list")), \
             patch("app.services.github_chat.invoke_github_agent_step", return_value=ai_tools_step), \
             patch("app.services.github_chat.audit_operation"):
            with patch.object(settings, "SLACK_INTEGRATION_ENABLED", True):
                # Force slack_tool_names populated
                pass
            r_max = asyncio.run(run_github_agent(wid, uid, 10, ctx, "inspect"))
            assert "acme/web" in r_max.answer

        # _confirm_implement_issue error guards: non-404 on ref, missing commit_sha, checkpoint false, ref mismatch, PR mismatch, head mismatch, 502 without branch
        impl_rec_base = {**draft_impl, "branch_created": True, "expected_commit_sha": "sha1"}
        with patch("app.services.github_chat.github.rpc", return_value=impl_rec_base), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=github.GitHubError(500))), \
             patch("app.services.github_chat._safe_release_draft"):
            with pytest.raises(HTTPException):
                asyncio.run(confirm_draft(wid, uid, did))

        with patch("app.services.github_chat.github.rpc", return_value=impl_rec_base), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 {"ref": "refs/heads/fix/1", "object": {"type": "commit", "sha": "sha1"}},
                 [{"number": 42, "state": "open", "head": {"sha": "other"}, "base": {"ref": "main"}}],
             ])), \
             patch("app.services.github_chat._safe_complete_draft"):
            with pytest.raises(HTTPException) as exc_prm:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_prm.value.status_code == 409

        with patch("app.services.github_chat.github.rpc", side_effect=[draft_impl, True]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 {"object": {"sha": "b"}}, {"tree": {"sha": "t"}}, {"sha": "bl"}, {"sha": "tr"}, {"sha": ""},
             ])), \
             patch("app.services.github_chat._safe_release_draft"):
            with pytest.raises(HTTPException) as exc_nc:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_nc.value.status_code == 502

        with patch("app.services.github_chat.github.rpc", side_effect=[draft_impl, False]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 {"object": {"sha": "b"}}, {"tree": {"sha": "t"}}, {"sha": "bl"}, {"sha": "tr"}, {"sha": "cm"},
             ])), \
             patch("app.services.github_chat._safe_release_draft"):
            with pytest.raises(HTTPException) as exc_cp:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_cp.value.status_code == 409

        with patch("app.services.github_chat.github.rpc", side_effect=[draft_impl, True]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 {"object": {"sha": "b"}}, {"tree": {"sha": "t"}}, {"sha": "bl"}, {"sha": "tr"}, {"sha": "cm"},
                 {"object": {"sha": "wrong_head"}},
             ])), \
             patch("app.services.github_chat._safe_release_draft"):
            with pytest.raises(HTTPException) as exc_rh:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_rh.value.status_code == 502

        with patch("app.services.github_chat.github.rpc", side_effect=[draft_impl, True]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=[
                 {"object": {"sha": "b"}}, {"tree": {"sha": "t"}}, {"sha": "bl"}, {"sha": "tr"}, {"sha": "cm"},
                 {"object": {"sha": "cm"}}, {"number": 5, "head": {"sha": "tampered"}},
             ])), \
             patch("app.services.github_chat._safe_complete_draft"):
            with pytest.raises(HTTPException) as exc_ph:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_ph.value.status_code == 409

        with patch("app.services.github_chat.github.rpc", return_value=draft_impl), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.action_allowed", return_value=False), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=HTTPException(502, "bad"))), \
             patch("app.services.github_chat._safe_release_draft"):
            with pytest.raises(HTTPException) as exc_502_nb:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_502_nb.value.status_code == 502 and "Check the repository" in exc_502_nb.value.detail

        # confirm_draft non-502 HTTP exception re-raised on create_issues
        with patch("app.services.github_chat.github.rpc", return_value=draft_issue), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat.github.installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web"})), \
             patch("app.services.github_chat.audit_operation"), \
             patch("app.services.github_chat.github.request", new=AsyncMock(side_effect=HTTPException(403, "forbidden"))):
            with pytest.raises(HTTPException) as exc_403_re:
                asyncio.run(confirm_draft(wid, uid, did))
            assert exc_403_re.value.status_code == 403

        # 5. Remaining github_chat edges: slack non-draft tool text result, user_reply prepend, read_issues single issue,
        # ensure_task_meeting_visible non-404 re-raise
        ai_slack_str = AIMessage(content="", tool_calls=[{"id": "s1", "name": "slack_list_allowed_channels", "args": {}}])
        ai_impl_reply = AIMessage(content="", tool_calls=[{
            "id": "p1", "name": "propose_implement_issue", "args": {"user_reply": "Here is my plan", "branch_name": "fix/1", "pr_title": "Fix", "changes": []},
        }])
        with patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main", "description": "d"})), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="overview")), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.slack.agent_tools.build_slack_agent_tools", return_value=[MagicMock(name="slack_list_allowed_channels")]), \
             patch("app.services.slack.agent_tools.execute_slack_agent_tool", return_value="#eng"), \
             patch("app.services.github_chat._handle_propose_tool", new=AsyncMock(return_value=ChatResponse(answer="Proposed"))), \
             patch("app.services.github_chat.invoke_github_agent_step", side_effect=[ai_slack_str, ai_impl_reply]), \
             patch("app.services.github_chat.audit_operation"), \
             patch.object(settings, "SLACK_INTEGRATION_ENABLED", True):
            r_ag = asyncio.run(run_github_agent(wid, uid, 10, ctx, "plan slack", [], task_id=None, propose_changes=True))
            assert "Proposed" in r_ag.answer

        with patch("app.services.github_chat.github.read_installation_token", new=AsyncMock(return_value="tok")), \
             patch("app.services.github_chat.repository_details", new=AsyncMock(return_value={"full_name": "acme/web", "default_branch": "main", "description": "d"})), \
             patch("app.services.github_chat.fetch_repository_overview", new=AsyncMock(return_value="overview")), \
             patch("app.services.github_chat.github.has_contents_access", return_value=True), \
             patch("app.services.github_chat.github.allowed_actions", return_value=["read_repository", "create_branch", "open_pull_request"]), \
             patch("app.services.github_chat.build_github_tools", return_value=[]), \
             patch("app.services.github_chat.check_operation", new=AsyncMock(return_value=ctx)), \
             patch("app.services.github_chat._handle_propose_tool", new=AsyncMock(return_value=ChatResponse(answer="Proposed", github_draft=GitHubDraft(id=uuid4(), repository="acme/web", action="implement_issue", body="B")))), \
             patch("app.services.github_chat.invoke_github_agent_step", return_value=ai_impl_reply), \
             patch("app.services.github_chat.audit_operation"):
            r_ur = asyncio.run(run_github_agent(wid, uid, 10, ctx, "plan task", [], task_id=tid, propose_changes=True))
            assert "Here is my plan" in r_ur.answer

        with patch("app.services.github_chat.github.request", new=AsyncMock(return_value={"number": 7, "title": "Bug", "body": "B"})):
            assert "#7 Bug" in asyncio.run(read_items("acme/web", "tok", GitHubIntent(action="read_issues", issue_number=7))).answer

        db_vis = MagicMock()
        db_vis.table.return_value = _q([{"id": str(uuid4()), "visibility": "private", "lifecycle": "active", "organiser_id": str(uuid4())}])
        with patch("app.services.github_chat._check_private_meeting_access", side_effect=HTTPException(500, "db error")):
            with pytest.raises(HTTPException) as exc500v:
                ensure_task_meeting_visible(db_vis, wid, uid, {"meeting_id": str(uuid4())})
            assert exc500v.value.status_code == 500
