"""Run a single repository-scoped operation from a chat message."""

import logging
import re
from uuid import UUID

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from app.core.supabase import get_supabase_client
from app.schemas.chat import ChatResponse, GitHubChatAccess, GitHubChatLink, GitHubChatRepository, GitHubDraft
from app.services import github
from app.services.llm.bedrock import bedrock_is_configured
from app.services.llm.workspace_chat import HELP_PATTERN, GitHubIntent, parse_github_request, reserve_chat_turn

logger = logging.getLogger(__name__)

REPOSITORY_NAME = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+")
ACCESS_QUESTION = re.compile(
    r"(?:permissions|github permissions|show (?:me )?(?:my )?(?:github )?permissions|"
    r"what can i do(?: on github| here| with my current permissions)?|"
    r"what (?:github )?(?:access|permissions) do i have)[.!?\s]*",
    re.IGNORECASE,
)
NO_ACCESS = "You have no available GitHub actions in this workspace. Ask a workspace owner for repository access."
SELECT_REPOSITORY = "Select a GitHub repository to see your permissions and request an action."


def chat_access(workspace_id: UUID, user_id: UUID) -> GitHubChatAccess:
    if not github.configured():
        return GitHubChatAccess(configured=False, repositories=[])
    contexts = github.rpc("github_chat_repositories", p_workspace_id=str(workspace_id),
                          p_actor_id=str(user_id)) or []
    repositories = []
    for context in contexts:
        actions = [
            {"id": action, "label": github.ACTIONS[action]["label"], "mode": github.ACTIONS[action]["mode"]}
            for action in github.allowed_actions(context)
        ]
        if actions:
            repositories.append(GitHubChatRepository(
                repository_id=context["repository_id"], full_name=context["full_name"],
                level=context["level"], actions=actions,
            ))
    return GitHubChatAccess(configured=True, repositories=repositories)


def describe_access(context: dict) -> str:
    actions = github.allowed_actions(context)
    level = "Read only" if context["level"] == "read" else "Read and write"
    lines = [f"**{context['full_name']}** · {level}"]
    for action in actions:
        policy = github.ACTIONS[action]
        confirmation = " (requires confirmation)" if policy["mode"] == "write" else ""
        lines.append(f"- {policy['label']}{confirmation}")
    return "\n".join(lines) if actions else NO_ACCESS


async def answer_github_question(
    workspace_id: UUID, user_id: UUID, repository_id: int | None, query: str
) -> ChatResponse:
    if repository_id is None:
        access = await run_in_threadpool(chat_access, workspace_id, user_id)
        if not access.configured:
            return ChatResponse(answer="The GitHub App must be configured before you can use GitHub chat.")
        return ChatResponse(answer=SELECT_REPOSITORY if access.repositories else NO_ACCESS)

    context = await run_in_threadpool(github.repository_context, workspace_id, user_id, repository_id)
    actions = github.allowed_actions(context)
    if not actions or HELP_PATTERN.fullmatch(query) or ACCESS_QUESTION.fullmatch(query):
        return ChatResponse(answer=describe_access(context))
    github.require_configured()
    if not bedrock_is_configured():
        raise HTTPException(503, "GitHub chat requires Amazon Bedrock to interpret requests.")
    await run_in_threadpool(reserve_chat_turn, workspace_id, user_id)
    intent = await run_in_threadpool(parse_github_request, query, context["full_name"])

    fresh = await run_in_threadpool(github.repository_context, workspace_id, user_id, repository_id)
    ensure_same_repository(context, fresh)
    if intent.action == "unsupported":
        return ChatResponse(answer=f"I can handle one supported GitHub request at a time.\n\n{describe_access(fresh)}")
    if intent.action not in github.allowed_actions(fresh):
        policy = github.ACTIONS[intent.action]
        reason = "The GitHub App needs permission for this action."
        if policy["mode"] == "write" and fresh["level"] == "read":
            reason = "Your workspace grant is read only."
        elif intent.action in fresh["denied_actions"]:
            reason = "Your workspace grant restricts this action."
        return ChatResponse(
            answer=f"You don't have permission to **{policy['label'].lower()}**. {reason}\n\n{describe_access(fresh)}",
        )

    if github.ACTIONS[intent.action]["mode"] == "write":
        return await run_in_threadpool(save_draft, workspace_id, user_id, repository_id, fresh, intent)
    return await read_repository(workspace_id, user_id, repository_id, fresh, intent)


def ensure_same_repository(original: dict, fresh: dict) -> None:
    if (fresh["installation_id"] != original["installation_id"]
            or fresh["full_name"].casefold() != original["full_name"].casefold()):
        raise HTTPException(409, "The repository connection changed. Refresh GitHub access and try again.")


async def check_operation(
    workspace_id: UUID, user_id: UUID, repository_id: int, action: str, context: dict
) -> None:
    fresh = await run_in_threadpool(github.authorize_repository, workspace_id, user_id, repository_id, action)
    ensure_same_repository(context, fresh)


async def repository_details(repository_id: int, token: str, context: dict) -> dict:
    data = await github.request("GET", f"/repositories/{repository_id}", token)
    name = data.get("full_name", "")
    if (data.get("id") != repository_id or not REPOSITORY_NAME.fullmatch(name)
            or name.rsplit("/", 1)[-1] in {".", ".."} or name.casefold() != context["full_name"].casefold()):
        raise HTTPException(409, "The repository changed on GitHub. Ask a workspace owner to sync access.")
    return data


def short_text(value: str | None, size: int) -> str:
    cleaned = " ".join((value or "").split())
    return cleaned if len(cleaned) <= size else f"{cleaned[:size].rstrip()}…"


async def read_repository(
    workspace_id: UUID, user_id: UUID, repository_id: int, context: dict, intent: GitHubIntent
) -> ChatResponse:
    action = intent.action
    token = await github.installation_token(context["installation_id"], repository_id, action=action)
    await check_operation(workspace_id, user_id, repository_id, action, context)
    details = await repository_details(repository_id, token, context)
    name = details["full_name"]
    if action == "read_repository":
        response = ChatResponse(
            answer=f"**{name}**\n\nDefault branch: `{details.get('default_branch') or 'Unknown'}`\n\n"
                   f"{short_text(details.get('description'), 350) or 'No description.'}",
            github_links=[GitHubChatLink(label="Open repository", url=f"https://github.com/{name}")],
        )
    else:
        await check_operation(workspace_id, user_id, repository_id, action, context)
        response = await read_items(name, token, intent)
    await check_operation(workspace_id, user_id, repository_id, action, context)
    await run_in_threadpool(audit_operation, workspace_id, user_id, repository_id, action)
    return response


async def read_items(name: str, token: str, intent: GitHubIntent) -> ChatResponse:
    is_pr = intent.action == "read_pull_requests"
    kind = "pull request" if is_pr else "issue"
    endpoint = f"/repos/{name}/{'pulls' if is_pr else 'issues'}"
    if intent.issue_number:
        item = await github.request("GET", f"{endpoint}/{intent.issue_number}", token)
        if not is_pr and "pull_request" in item:
            return ChatResponse(answer=f"#{intent.issue_number} is a pull request. Ask to read it as a pull request.")
        items = [item]
    else:
        items = await github.request("GET", endpoint, token, params={
            "state": intent.state, "per_page": 25, "sort": "updated", "direction": "desc",
        })
        if not is_pr:
            items = [item for item in items if "pull_request" not in item]
    if not items:
        return ChatResponse(answer=f"No matching {kind}s in the latest GitHub results for **{name}**.")

    lines = [f"**{name}**"]
    links = []
    for item in items[:8]:
        number = int(item["number"])
        title = short_text(item.get("title"), 160)
        state = "merged" if item.get("merged_at") else item.get("state", "unknown")
        summary = short_text(item.get("body"), 600 if intent.issue_number else 140)
        lines.append(f"- **#{number} {title}** ({state})" + (f" · {summary}" if summary else ""))
        path = "pull" if is_pr else "issues"
        links.append(GitHubChatLink(label=f"Open {kind} #{number}", url=f"https://github.com/{name}/{path}/{number}"))
    return ChatResponse(answer="\n".join(lines), github_links=links)


def save_draft(
    workspace_id: UUID, user_id: UUID, repository_id: int, context: dict, intent: GitHubIntent
) -> ChatResponse:
    body = (intent.body or "").strip()
    title = (intent.title or "").strip() if intent.action == "create_issues" else None
    issue_number = intent.issue_number if intent.action == "comment" else None
    if intent.action == "create_issues" and not title:
        return ChatResponse(answer="What should the new GitHub issue be about?")
    if intent.action == "comment" and (not issue_number or not body):
        return ChatResponse(answer="Include the GitHub issue number and what you want the comment to say.")

    rows = get_supabase_client().table("github_chat_drafts").insert({
        "workspace_id": str(workspace_id), "user_id": str(user_id), "repository_id": repository_id,
        "installation_id": context["installation_id"], "repository_name": context["full_name"],
        "action": intent.action, "title": title, "issue_number": issue_number, "body": body,
    }).execute().data
    draft = GitHubDraft(
        id=rows[0]["id"], repository=context["full_name"], action=intent.action,
        title=title, issue_number=issue_number, body=body,
    )
    return ChatResponse(answer="Review the GitHub change below. This draft expires in 5 minutes.", github_draft=draft)


async def confirm_draft(workspace_id: UUID, user_id: UUID, draft_id: UUID) -> ChatResponse:
    draft = await run_in_threadpool(
        github.rpc, "github_chat_claim_draft", p_workspace_id=str(workspace_id),
        p_actor_id=str(user_id), p_draft_id=str(draft_id),
    )
    if not draft:
        raise HTTPException(409, "This draft has expired or already been used. Check GitHub before creating another.")
    action, repository_id = draft["action"], draft["repository_id"]
    context = {"installation_id": draft["installation_id"], "full_name": draft["repository_name"]}
    await check_operation(workspace_id, user_id, repository_id, action, context)
    token = await github.installation_token(context["installation_id"], repository_id, action=action)
    await check_operation(workspace_id, user_id, repository_id, action, context)
    details = await repository_details(repository_id, token, context)
    name = details["full_name"]
    endpoint = f"/repos/{name}/issues"
    payload = {"body": draft["body"]}
    if action == "comment":
        number = int(draft["issue_number"])
        issue = await github.request("GET", f"{endpoint}/{number}", token)
        if "pull_request" in issue or issue.get("number") != number:
            raise HTTPException(409, "This action requires a GitHub issue. Check the issue number and try again.")
        endpoint = f"{endpoint}/{number}/comments"
    else:
        payload["title"] = draft["title"]

    await check_operation(workspace_id, user_id, repository_id, action, context)
    await run_in_threadpool(audit_operation, workspace_id, user_id, repository_id, f"{action}_attempted")
    await check_operation(workspace_id, user_id, repository_id, action, context)
    try:
        item = await github.request("POST", endpoint, token, json=payload)
    except HTTPException as exc:
        if exc.status_code == 502:
            raise HTTPException(
                502, "GitHub did not confirm the change. Check the repository before trying again."
            ) from None
        raise
    await run_in_threadpool(audit_operation, workspace_id, user_id, repository_id, action)
    try:
        await check_operation(workspace_id, user_id, repository_id, action, context)
    except Exception as exc:
        logger.info("GitHub write succeeded but its result could not be shown: %s", type(exc).__name__)
        return ChatResponse(answer="GitHub accepted the change. Your repository access could not be verified again.")
    if action == "comment":
        url = f"https://github.com/{name}/issues/{number}#issuecomment-{int(item['id'])}"
        answer, label = f"Comment posted to **{name}#{number}**.", "Open comment"
    else:
        number = int(item["number"])
        url = f"https://github.com/{name}/issues/{number}"
        answer, label = f"Issue **{name}#{number}** created.", "Open issue"
    return ChatResponse(answer=answer, github_links=[GitHubChatLink(label=label, url=url)])


def audit_operation(workspace_id: UUID, user_id: UUID, repository_id: int, action: str) -> None:
    try:
        github.rpc("github_audit", p_workspace_id=str(workspace_id), p_actor_id=str(user_id),
                   p_action=f"chat_{action}", p_repository_id=repository_id)
    except Exception as exc:
        logger.warning("Could not record GitHub chat audit event for %s: %s", action, type(exc).__name__)
