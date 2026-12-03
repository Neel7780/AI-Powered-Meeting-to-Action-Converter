"""Slack slash commands, Block Kit interactive actions, modal submissions, and Events API handlers."""

import logging
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app.core.config import settings
from app.core.supabase import get_supabase_client
from app.services.llm.bedrock import bedrock_is_configured
from app.services.llm.chat_assistant import answer_workspace_chat
from app.services.llm.workspace_chat import answer_work_question
from app.services.slack import blocks
from app.services.slack.client import (
    get_installation_by_team,
    open_view,
    post_ephemeral,
    post_message,
    post_response_url,
)
from app.services.slack.events import transition_task_status
from app.services.slack.identity import complete_manual_link, resolve_actionpulse_user
from app.services.slack.outbox_worker import process_slack_outbox

logger = logging.getLogger(__name__)

BOT_MENTION_RE = re.compile(r"<@[A-Za-z0-9_]+(?:\|[^>]+)?>")
LINK_MENTION_RE = re.compile(r"^(?:@actionpulse\s+|/)?(?:actionpulse\s+)?link\s+([A-Za-z0-9]{6,12})$", re.IGNORECASE)


def _ephemeral(text: str, kit: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"response_type": "ephemeral", "text": text}
    if kit:
        payload["blocks"] = kit
    return payload


def _send_ephemeral_feedback(
    workspace_id: str | None,
    channel_id: str | None,
    slack_user_id: str,
    response_url: str | None,
    text: str,
) -> None:
    if response_url:
        try:
            post_response_url(
                response_url,
                {"response_type": "ephemeral", "replace_original": False, "text": text},
            )
            return
        except Exception as exc:
            logger.debug("Slack response_url fallback needed: %s", exc)
    if workspace_id and channel_id:
        try:
            post_ephemeral(workspace_id, channel_id, slack_user_id, text=text)
        except Exception as exc:
            logger.debug("Slack post_ephemeral failed cleanly: %s", exc)


def _member_role(db: Any, workspace_id: str, user_id: str) -> str | None:
    rows = (
        db.table("workspace_members")
        .select("role")
        .eq("workspace_id", workspace_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    return rows[0]["role"] if rows else None


def _user_assigned_tasks(db: Any, workspace_id: str, user_id: str) -> list[dict[str, Any]]:
    assign_rows = (
        db.table("task_assignees")
        .select("task_id")
        .eq("user_id", user_id)
        .execute()
        .data
        or []
    )
    task_ids = [str(r["task_id"]) for r in assign_rows if r.get("task_id")]
    if not task_ids:
        return []
    tasks = (
        db.table("tasks")
        .select("*")
        .eq("workspace_id", workspace_id)
        .in_("id", task_ids)
        .neq("status", "done")
        .execute()
        .data
        or []
    )
    return sorted(tasks, key=lambda t: t.get("deadline_utc") or "9999-12-31")


def handle_slash_command(form_data: dict[str, str]) -> dict[str, Any]:
    """Handle `/actionpulse <subcommand>` synchronously with private ephemeral output."""
    team_id = (form_data.get("team_id") or "").strip()
    slack_user_id = (form_data.get("user_id") or "").strip()
    raw_text = (form_data.get("text") or "").strip()

    parts = raw_text.split()
    sub = parts[0].lower() if parts else "help"

    if sub == "help" or not raw_text:
        return _ephemeral(
            "ActionPulse Slack Commands:\n"
            "• `/actionpulse link <CODE>` — Link your Slack identity to your ActionPulse account\n"
            "• `/actionpulse tasks` — Privately list your open assigned tasks\n"
            "• `/actionpulse overdue` — Privately list your overdue tasks\n"
            "• `/actionpulse status` — View workspace task progress & link status\n"
            "• `/actionpulse help` — Show this command reference"
        )

    if sub == "link":
        if len(parts) < 2:
            return _ephemeral(
                "Usage: `/actionpulse link <CODE>`. Generate a code from Account Settings in ActionPulse."
            )
        result = complete_manual_link(team_id, slack_user_id, parts[1])
        if result.get("ok"):
            return _ephemeral(":white_check_mark: Your Slack account is now verified and linked to ActionPulse!")
        return _ephemeral(f":warning: {result.get('message') or 'Could not link account.'}")

    if sub not in {"tasks", "overdue", "status"}:
        return _ephemeral(
            f"Unknown subcommand `{blocks.mrkdwn_escape(sub)}`. Try `/actionpulse help`."
        )

    resolved = resolve_actionpulse_user(team_id, slack_user_id)
    if not resolved:
        account_url = f"{settings.APP_URL.rstrip('/')}/settings/account"
        return _ephemeral(
            ":lock: Your Slack account is not linked to this workspace yet. "
            f"Open <{account_url}|Account Settings> and click *Link My Slack Account*."
        )
    ws_id, user_id = resolved
    db = get_supabase_client()

    if sub == "status":
        ws_rows = db.table("workspaces").select("name").eq("id", ws_id).limit(1).execute().data or []
        ws_name = ws_rows[0]["name"] if ws_rows else "Workspace"
        t_rows = db.table("tasks").select("status, deadline_utc").eq("workspace_id", ws_id).execute().data or []
        counts = {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0}
        now = datetime.now(UTC)
        overdue = 0
        for t in t_rows:
            st = t.get("status", "todo")
            if st in counts:
                counts[st] += 1
            if st != "done" and t.get("deadline_utc"):
                try:
                    if datetime.fromisoformat(str(t["deadline_utc"]).replace("Z", "+00:00")) < now:
                        overdue += 1
                except Exception:
                    pass
        return _ephemeral(
            f"*{blocks.mrkdwn_escape(ws_name)} Status* (linked as <@{slack_user_id}>)\n"
            f"• To Do: `{counts['todo']}` · In Progress: `{counts['in_progress']}` "
            f"· Blocked: `{counts['blocked']}` · Done: `{counts['done']}` · Overdue: `{overdue}`"
        )

    tasks = _user_assigned_tasks(db, ws_id, user_id)
    if sub == "overdue":
        now = datetime.now(UTC)
        overdue_tasks = []
        for t in tasks:
            if not t.get("deadline_utc"):
                continue
            try:
                if datetime.fromisoformat(str(t["deadline_utc"]).replace("Z", "+00:00")) < now:
                    overdue_tasks.append(t)
            except Exception:
                pass
        if not overdue_tasks:
            return _ephemeral(":tada: You have no overdue tasks in this workspace.")
        lines = [
            f"• *<{blocks.task_url(str(t['id']))}|{blocks.mrkdwn_escape(t['title'])}>* "
            f"(`{t['status']}`) — Due {blocks.format_deadline(t.get('deadline_utc'))}"
            for t in overdue_tasks[:12]
        ]
        return _ephemeral("*Your Overdue Tasks:*\n" + "\n".join(lines))

    # sub == "tasks"
    if not tasks:
        return _ephemeral(":white_check_mark: You have no open tasks assigned in this workspace.")
    lines = [
        f"• *<{blocks.task_url(str(t['id']))}|{blocks.mrkdwn_escape(t['title'])}>* "
        f"(`{t['status'].replace('_', ' ').title()}` · {str(t.get('priority') or 'normal').upper()})"
        + (f" — Due {blocks.format_deadline(t.get('deadline_utc'))}" if t.get("deadline_utc") else "")
        for t in tasks[:12]
    ]
    return _ephemeral("*Your Open Tasks:*\n" + "\n".join(lines))


def handle_blocker_action_sync(payload: dict[str, Any]) -> None:
    """Open the Report Blocker modal immediately (before Slack's 3-second trigger_id expires)."""
    team_id = str((payload.get("team") or {}).get("id") or "")
    slack_user_id = str((payload.get("user") or {}).get("id") or "")
    channel_id = str((payload.get("channel") or {}).get("id") or "")
    response_url = payload.get("response_url")
    trigger_id = payload.get("trigger_id")
    actions = payload.get("actions") or []
    task_id = str((actions[0] or {}).get("value") or "") if actions else ""

    resolved = resolve_actionpulse_user(team_id, slack_user_id)
    if not resolved:
        _send_ephemeral_feedback(
            None, channel_id, slack_user_id, response_url,
            ":lock: Link your Slack account in ActionPulse first to update tasks.",
        )
        return
    ws_id, user_id = resolved
    db = get_supabase_client()
    role = _member_role(db, ws_id, user_id)
    rows = (
        db.table("tasks")
        .select("id, title, workspace_id, meeting_id")
        .eq("id", task_id)
        .eq("workspace_id", ws_id)
        .limit(1)
        .execute()
        .data
        or []
    )
    if not rows:
        _send_ephemeral_feedback(ws_id, channel_id, slack_user_id, response_url, "Task not found in this workspace.")
        return

    is_org = role in {"owner", "admin", "organiser"}
    if not is_org:
        assign = (
            db.table("task_assignees")
            .select("user_id")
            .eq("task_id", task_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not assign:
            _send_ephemeral_feedback(
                ws_id, channel_id, slack_user_id, response_url,
                "Only task assignees or workspace organisers/admins can report a blocker.",
            )
            return

    if trigger_id:
        open_view(ws_id, trigger_id, blocks.build_blocker_modal(task_id, rows[0]["title"], response_url))


def process_interaction_background(payload: dict[str, Any]) -> None:
    """Process Block Kit button clicks and modal submissions durably in the background."""
    ptype = payload.get("type")
    team_id = str((payload.get("team") or {}).get("id") or "")
    slack_user_id = str((payload.get("user") or {}).get("id") or "")
    channel_id = str((payload.get("channel") or {}).get("id") or "")
    response_url = payload.get("response_url")

    if ptype == "block_actions":
        actions = payload.get("actions") or []
        first = (actions[0] or {}) if actions else {}
        if first.get("action_id") == "confirm_personal_link":
            res = complete_manual_link(team_id, slack_user_id, str(first.get("value") or ""))
            msg = (
                ":white_check_mark: Your Slack account is now verified and linked to ActionPulse!"
                if res.get("ok")
                else f":warning: {res.get('message') or 'Could not link Slack account.'}"
            )
            _send_ephemeral_feedback(None, channel_id, slack_user_id, response_url, msg)
            return

    resolved = resolve_actionpulse_user(team_id, slack_user_id)
    if not resolved:
        _send_ephemeral_feedback(
            None, channel_id, slack_user_id, response_url,
            ":lock: Link your Slack account in ActionPulse Account Settings before updating tasks.",
        )
        return
    ws_id, user_id = resolved
    db = get_supabase_client()
    role = _member_role(db, ws_id, user_id)

    if ptype == "view_submission":
        view = payload.get("view") or {}
        if view.get("callback_id") != "report_blocker_modal":
            return
        meta = str(view.get("private_metadata") or "")
        task_id, _, saved_resp_url = meta.partition("|")
        values = ((view.get("state") or {}).get("values") or {})
        reason = ((values.get("blocker_reason_block") or {}).get("reason") or {}).get("value")
        try:
            res = transition_task_status(
                ws_id,
                task_id,
                "blocked",
                actor_user_id=user_id,
                actor_role=role,
                require_assignee_or_organiser=True,
                blocker_reason=(reason or "").strip() or None,
                db=db,
            )
            try:
                db.rpc("slack_audit", {
                    "p_workspace_id": ws_id,
                    "p_actor_id": user_id,
                    "p_action": "interactive_task_updated",
                    "p_target_id": task_id,
                    "p_details": {"status": "blocked", "source": "slack_modal"},
                }).execute()
            except Exception:
                pass
            process_slack_outbox(workspace_id=ws_id)
            _send_ephemeral_feedback(
                ws_id, channel_id, slack_user_id, saved_resp_url or response_url,
                f":octagonal_sign: Marked *{blocks.mrkdwn_escape(res.get('task_title'))}* as *Blocked*.",
            )
        except HTTPException as exc:
            _send_ephemeral_feedback(
                ws_id,
                channel_id,
                slack_user_id,
                saved_resp_url or response_url,
                f":warning: {exc.detail}",
            )
        return

    actions = payload.get("actions") or []
    if not actions:
        return
    action = actions[0] or {}
    action_id = str(action.get("action_id") or "")
    task_id = str(action.get("value") or "")
    if action_id == "view_task" or not task_id:
        return

    if action_id == "view_ai_result":
        rows = (
            db.table("tasks")
            .select("id, title, description, meeting_id, execution_type, github_pr_url, agent_run_status")
            .eq("id", task_id)
            .eq("workspace_id", ws_id)
            .limit(1)
            .execute()
            .data
            or []
        )
        if not rows:
            _send_ephemeral_feedback(ws_id, channel_id, slack_user_id, response_url, "Task not found.")
            return
        task = rows[0]
        if task.get("meeting_id"):
            m_rows = (
                db.table("meetings")
                .select("visibility, organiser_id")
                .eq("id", str(task["meeting_id"]))
                .limit(1)
                .execute()
                .data
                or []
            )
            if m_rows and m_rows[0].get("visibility") == "private" and str(m_rows[0].get("organiser_id")) != user_id:
                assign = (
                    db.table("task_assignees")
                    .select("user_id")
                    .eq("task_id", task_id)
                    .eq("user_id", user_id)
                    .execute()
                    .data
                )
                part = (
                    db.table("meeting_participants")
                    .select("id")
                    .eq("meeting_id", str(task["meeting_id"]))
                    .eq("user_id", user_id)
                    .execute()
                    .data
                )
                if not assign and not part:
                    _send_ephemeral_feedback(ws_id, channel_id, slack_user_id, response_url, "Access denied.")
                    return
        pr_line = f"\n• *Pull Request:* <{task['github_pr_url']}|Open PR>" if task.get("github_pr_url") else ""
        status_line = f"\n• *Agent Status:* `{task.get('agent_run_status') or 'idle'}`"
        _send_ephemeral_feedback(
            ws_id,
            channel_id,
            slack_user_id,
            response_url,
            f"*AI Task Details — {blocks.mrkdwn_escape(task['title'])}*{status_line}{pr_line}",
        )
        return

    target_status_map = {
        "start_task": "in_progress",
        "mark_completed": "done",
    }
    target_status = target_status_map.get(action_id)
    if not target_status:
        return

    try:
        res = transition_task_status(
            ws_id,
            task_id,
            target_status,
            actor_user_id=user_id,
            actor_role=role,
            require_assignee_or_organiser=True,
            db=db,
        )
        try:
            db.rpc("slack_audit", {
                "p_workspace_id": ws_id,
                "p_actor_id": user_id,
                "p_action": "interactive_task_updated",
                "p_target_id": task_id,
                "p_details": {"status": target_status, "action_id": action_id},
            }).execute()
        except Exception:
            pass
        process_slack_outbox(workspace_id=ws_id)
        label = "In Progress" if target_status == "in_progress" else "Done"
        extra = (
            f" ({res['unblocked_tasks_count']} dependent task(s) unblocked)"
            if res.get("unblocked_tasks_count")
            else ""
        )
        _send_ephemeral_feedback(
            ws_id,
            channel_id,
            slack_user_id,
            response_url,
            f":white_check_mark: Updated *{blocks.mrkdwn_escape(res.get('task_title'))}* to *{label}*{extra}.",
        )
    except HTTPException as exc:
        _send_ephemeral_feedback(ws_id, channel_id, slack_user_id, response_url, f":warning: {exc.detail}")


def record_event_receipt_once(event_id: str | None, team_id: str, event_type: str) -> bool:
    if not event_id:
        return True
    try:
        get_supabase_client().table("slack_event_receipts").insert({
            "event_id": event_id,
            "slack_team_id": team_id,
            "event_type": event_type,
        }).execute()
        return True
    except Exception:
        return False


def process_slack_event_background(payload: dict[str, Any]) -> None:
    """Process Slack Events API callbacks (`app_mention`, `app_uninstalled`, `tokens_revoked`)."""
    team_id = str(payload.get("team_id") or "")
    event = payload.get("event") or {}
    event_type = str(event.get("type") or "")
    if not team_id or not event_type:
        return

    db = get_supabase_client()
    installation = get_installation_by_team(team_id)
    if not installation:
        return
    ws_id = str(installation["workspace_id"])

    if event_type in {"app_uninstalled", "tokens_revoked"}:
        new_status = "disconnected" if event_type == "app_uninstalled" else "revoked"
        db.table("slack_installations").update({
            "status": new_status,
            "encrypted_bot_token": "",
            "encrypted_refresh_token": None,
            "last_error": event_type,
        }).eq("workspace_id", ws_id).execute()
        try:
            db.rpc("slack_audit", {
                "p_workspace_id": ws_id,
                "p_actor_id": None,
                "p_action": "token_revoked" if new_status == "revoked" else "disconnected",
                "p_target_id": None,
                "p_details": {"event": event_type},
            }).execute()
        except Exception:
            pass
        return

    if event_type != "app_mention":
        return

    # Ignore bot messages to avoid feedback loops
    if event.get("bot_id"):
        return

    slack_user_id = str(event.get("user") or "")
    channel_id = str(event.get("channel") or "")
    thread_ts = str(event.get("thread_ts") or event.get("ts") or "")
    channel_type = str(event.get("channel_type") or "")
    query = BOT_MENTION_RE.sub("", str(event.get("text") or "")).strip()

    if not slack_user_id or not channel_id:
        return

    link_match = LINK_MENTION_RE.fullmatch(query)
    if link_match:
        result = complete_manual_link(team_id, slack_user_id, link_match.group(1))
        reply = (
            ":white_check_mark: Your Slack account is now verified and linked to ActionPulse!"
            if result.get("ok")
            else f":warning: {result.get('message') or 'Could not link Slack account.'}"
        )
        try:
            if channel_type == "im":
                post_message(ws_id, channel_id, text=reply, thread_ts=thread_ts or None)
            else:
                post_ephemeral(ws_id, channel_id, slack_user_id, text=reply, thread_ts=thread_ts or None)
        except Exception as exc:
            logger.debug("Slack link mention reply failed cleanly: %s", exc)
        return

    resolved = resolve_actionpulse_user(team_id, slack_user_id)
    if not resolved:
        try:
            post_ephemeral(
                ws_id,
                channel_id,
                slack_user_id,
                text=(
                    ":lock: Link your Slack identity in ActionPulse Account Settings first so I can check "
                    "your workspace permissions before answering."
                ),
                thread_ts=thread_ts or None,
            )
        except Exception:
            pass
        return

    resolved_ws_id, user_id = resolved
    if not query:
        query = "What can you help me with?"

    try:
        if not bedrock_is_configured():
            post_ephemeral(
                resolved_ws_id,
                channel_id,
                slack_user_id,
                text="ActionPulse Copilot requires Amazon Bedrock configuration on the backend.",
                thread_ts=thread_ts or None,
            )
            return

        # Route meeting/task queries through existing grounded meeting copilot; fallback to workspace assistant
        resp = answer_workspace_chat(
            workspace_id=UUID(resolved_ws_id),
            user_id=UUID(user_id),
            query=query,
            history=(),
        )
        answer_text = resp.answer
        if "was not discussed or found" in answer_text.lower() and any(
            kw in query.lower() for kw in ("plan", "sprint", "help", "update")
        ):
            work_resp = answer_work_question(UUID(resolved_ws_id), UUID(user_id), query, ())
            answer_text = work_resp.answer

        # Shared/multi-member channel mentions must reply ephemerally only:
        # Copilot access is scoped to the requester, and channel members may lack ActionPulse access.
        # Reserve channel publishing exclusively for explicit Copilot/Agent draft confirmation.
        if channel_type == "im":
            post_message(
                resolved_ws_id,
                channel_id,
                text=answer_text,
                thread_ts=thread_ts or None,
            )
        else:
            post_ephemeral(
                resolved_ws_id,
                channel_id,
                slack_user_id,
                text=f":lock: _(Visible only to you)_\n\n{answer_text}",
                thread_ts=thread_ts or None,
            )
    except HTTPException as exc:
        try:
            post_ephemeral(
                resolved_ws_id,
                channel_id,
                slack_user_id,
                text=f":warning: {exc.detail}",
                thread_ts=thread_ts or None,
            )
        except Exception:
            pass
    except Exception as exc:
        logger.warning("app_mention handling failed cleanly: %s", exc)
