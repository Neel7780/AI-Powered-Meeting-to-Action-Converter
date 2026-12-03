"""Slack Block Kit message builders and safe mrkdwn formatting for ActionPulse."""

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import settings


def mrkdwn_escape(text: str | None) -> str:
    """Escape Slack mrkdwn special sequences so untrusted text cannot trigger mass mentions."""
    if not text:
        return ""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def mention_or_name(slack_user_id: str | None, fallback_name: str | None) -> str:
    if slack_user_id:
        return f"<@{slack_user_id}>"
    return mrkdwn_escape(fallback_name or "Unassigned")


def format_deadline(deadline_utc: str | None, tz_name: str = "Asia/Kolkata") -> str:
    if not deadline_utc:
        return "No deadline"
    try:
        dt = datetime.fromisoformat(str(deadline_utc).replace("Z", "+00:00"))
        try:
            tz = ZoneInfo(tz_name or "Asia/Kolkata")
        except Exception:
            tz = UTC
        return dt.astimezone(tz).strftime("%d %b %Y, %I:%M %p %Z")
    except Exception:
        return str(deadline_utc)


def task_url(task_id: str) -> str:
    return f"{settings.APP_URL.rstrip('/')}/tasks?task={task_id}"


def meeting_url(meeting_id: str) -> str:
    return f"{settings.APP_URL.rstrip('/')}/meetings/{meeting_id}"


def build_task_action_buttons(task: dict[str, Any]) -> dict[str, Any] | None:
    tid = str(task.get("id") or "")
    if not tid:
        return None
    status = task.get("status", "todo")
    exec_type = task.get("execution_type") or "human"
    elements: list[dict[str, Any]] = [
        {
            "type": "button",
            "text": {"type": "plain_text", "text": "View Task"},
            "url": task_url(tid),
            "action_id": "view_task",
        }
    ]
    if status == "todo":
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "Start Task"},
            "style": "primary",
            "action_id": "start_task",
            "value": tid,
        })
    if status in {"todo", "in_progress"}:
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "Mark Completed"},
            "style": "primary",
            "action_id": "mark_completed",
            "value": tid,
        })
    if status != "done":
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "Report Blocker"},
            "style": "danger",
            "action_id": "report_blocker",
            "value": tid,
        })
    if exec_type == "agent" and (task.get("github_pr_url") or task.get("agent_run_status")):
        elements.append({
            "type": "button",
            "text": {"type": "plain_text", "text": "View AI Result"},
            "action_id": "view_ai_result",
            "value": tid,
        })
    return {"type": "actions", "elements": elements[:5]}


def build_meeting_approved_message(
    meeting: dict[str, Any],
    tasks: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    slack_mentions: dict[str, str],
) -> tuple[str, list[dict[str, Any]]]:
    m_id = str(meeting["id"])
    title = mrkdwn_escape(meeting.get("title") or "Meeting")
    tz = meeting.get("timezone") or "Asia/Kolkata"
    fallback = f"Meeting approved: {title} ({len(tasks)} task(s))"

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Meeting Approved: {(meeting.get('title') or 'Meeting')[:130]}"},
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*{title}* · {len(tasks)} approved action item(s)"
                    + (f" · {len(decisions)} decision(s)" if decisions else "")
                    + f"\n<{meeting_url(m_id)}|Open in ActionPulse>"
                ),
            },
        },
    ]

    if decisions:
        dec_lines = [f"• {mrkdwn_escape(d.get('task') or d.get('source_excerpt'))[:180]}" for d in decisions[:5]]
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*Key Decisions:*\n" + "\n".join(dec_lines)},
        })

    if tasks:
        task_lines = []
        for t in tasks[:12]:
            uid = t.get("primary_assignee_id")
            owner = (
                "AI Agent"
                if t.get("execution_type") == "agent"
                else mention_or_name(slack_mentions.get(str(uid)) if uid else None, t.get("assignee_name"))
            )
            due = format_deadline(t.get("deadline_utc"), tz)
            prio = str(t.get("priority") or "normal").upper()
            task_lines.append(
                f"• *<{task_url(str(t['id']))}|{mrkdwn_escape(t.get('title'))[:140]}>* — {owner} · `{prio}` · {due}"
            )
        if len(tasks) > 12:
            task_lines.append(f"_…and {len(tasks) - 12} more task(s) in ActionPulse._")
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": "*Approved Tasks:*\n" + "\n".join(task_lines)},
        })

    return fallback, blocks


def build_task_dm_message(
    *,
    heading: str,
    task: dict[str, Any],
    meeting_title: str | None,
    tz_name: str = "Asia/Kolkata",
    extra_note: str | None = None,
    include_actions: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    title = mrkdwn_escape(task.get("title") or "Untitled Task")
    due = format_deadline(task.get("deadline_utc"), tz_name)
    prio = str(task.get("priority") or "normal").upper()
    status_lbl = str(task.get("status") or "todo").replace("_", " ").title()
    lines = [
        f"*{mrkdwn_escape(heading)}*",
        f"*<{task_url(str(task['id']))}|{title}>*",
        f"*Status:* `{status_lbl}` · *Priority:* `{prio}` · *Deadline:* {due}",
    ]
    if meeting_title:
        lines.append(f"*Meeting:* {mrkdwn_escape(meeting_title)}")
    if extra_note:
        lines.append(mrkdwn_escape(extra_note))
    if task.get("source_excerpt"):
        lines.append(f"> _{mrkdwn_escape(task['source_excerpt'][:240])}_")

    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}}]
    if include_actions:
        actions = build_task_action_buttons(task)
        if actions:
            blocks.append(actions)
    return f"{mrkdwn_escape(heading)}: {title}", blocks


def build_task_update_message(
    *,
    event_label: str,
    task: dict[str, Any],
    assignee_mention: str | None = None,
    actor_mention: str | None = None,
    meeting_title: str | None = None,
    extra_lines: list[str] | None = None,
    include_actions: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    title = mrkdwn_escape(task.get("title") or "Untitled Task")
    status_lbl = str(task.get("status") or "").replace("_", " ").title()
    lines = [f"*{mrkdwn_escape(event_label)}:* *<{task_url(str(task['id']))}|{title}>* (`{status_lbl}`)"]
    meta: list[str] = []
    if assignee_mention:
        meta.append(f"Owner: {assignee_mention}")
    if actor_mention:
        meta.append(f"Updated by: {actor_mention}")
    if meeting_title:
        meta.append(f"Meeting: {mrkdwn_escape(meeting_title)}")
    if meta:
        lines.append(" · ".join(meta))
    if task.get("github_pr_url"):
        lines.append(f"GitHub PR: <{task['github_pr_url']}|View Pull Request>")
    if extra_lines:
        lines.extend(extra_lines)

    blocks: list[dict[str, Any]] = [{"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}}]
    if include_actions:
        actions = build_task_action_buttons(task)
        if actions:
            blocks.append(actions)
    return f"{mrkdwn_escape(event_label)}: {title}", blocks


def build_all_meeting_tasks_completed_message(
    meeting: dict[str, Any],
    tasks: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    m_id = str(meeting["id"])
    title = mrkdwn_escape(meeting.get("title") or "Meeting")
    human_cnt = sum(1 for t in tasks if t.get("execution_type") != "agent")
    ai_cnt = sum(1 for t in tasks if t.get("execution_type") == "agent")
    text = (
        f"*All Meeting Tasks Completed!* :tada:\n"
        f"Every approved task from *{title}* ({len(tasks)} total — {human_cnt} human, {ai_cnt} AI) is now *Done*.\n"
        f"<{meeting_url(m_id)}|Review meeting summary in ActionPulse>"
    )
    return (
        f"All tasks completed for {title}",
        [{"type": "section", "text": {"type": "mrkdwn", "text": text}}],
    )


def build_daily_digest_message(
    workspace_name: str,
    stats: dict[str, int],
) -> tuple[str, list[dict[str, Any]]]:
    ws_esc = mrkdwn_escape(workspace_name)
    board_url = f"{settings.APP_URL.rstrip('/')}/tasks"
    text = (
        f"*Daily ActionPulse Progress Digest — {ws_esc}*\n"
        f"• *To Do:* {stats.get('todo', 0)} · *In Progress:* {stats.get('in_progress', 0)} "
        f"· *Blocked:* {stats.get('blocked', 0)} · *Done:* {stats.get('done', 0)}\n"
        f"• *Overdue:* {stats.get('overdue', 0)} · *Due within 24h:* {stats.get('due_24h', 0)}\n"
        f"<{board_url}|Open Kanban Board>"
    )
    return (
        f"Daily ActionPulse Digest for {ws_esc}",
        [{"type": "section", "text": {"type": "mrkdwn", "text": text}}],
    )


def build_blocker_modal(task_id: str, task_title: str, response_url: str | None = None) -> dict[str, Any]:
    return {
        "type": "modal",
        "callback_id": "report_blocker_modal",
        "private_metadata": f"{task_id}|{response_url or ''}",
        "title": {"type": "plain_text", "text": "Report Task Blocker"},
        "submit": {"type": "plain_text", "text": "Mark Blocked"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"Task: *{mrkdwn_escape(task_title)[:180]}*"},
            },
            {
                "type": "input",
                "block_id": "blocker_reason_block",
                "optional": True,
                "label": {"type": "plain_text", "text": "Blocker details"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": "reason",
                    "multiline": True,
                    "max_length": 500,
                    "placeholder": {"type": "plain_text", "text": "Explain what is blocking this task..."},
                },
            },
        ],
    }
