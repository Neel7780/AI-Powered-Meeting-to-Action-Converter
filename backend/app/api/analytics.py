"""Workspace Analytics API (Sprint 2 - Task 7).

Endpoints:
- GET /workspaces/{workspace_id}/analytics: Retrieve workspace progress, duration metrics,
  bottleneck analysis, meeting yields, and role-restricted employee performance evaluations.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status

from app.core.deps import ADMIN_ROLES, ORGANISER_ROLES, WORKSPACE_ROLES, CurrentUser, get_current_user, require_role
from app.core.supabase import get_supabase_client
from app.schemas.analytics import (
    BottleneckTask,
    MeetingYieldItem,
    MemberPerformanceItem,
    TaskPriorityBreakdown,
    TaskStatusBreakdown,
    WorkspaceAnalyticsResponse,
    WorkspaceKpiSummary,
)

logger = logging.getLogger(__name__)

router = APIRouter()
PAGE_SIZE = 200


def _paged_rows(query) -> list[dict]:
    rows = []
    while True:
        offset = len(rows)
        page = query.range(offset, offset + PAGE_SIZE - 1).execute().data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            return rows


def _visible_meetings(client, workspace_id: str, user_id: str, meeting_id: UUID | None) -> list[dict]:
    """Apply the meeting SELECT policy before reading report data with service-role access."""
    query = (
        client.table("meetings")
        .select("id, title, starts_at, lifecycle, visibility, organiser_id")
        .eq("workspace_id", workspace_id)
    )
    if meeting_id:
        query = query.eq("id", str(meeting_id))
    meetings = _paged_rows(query.order("id"))
    visible_ids = {
        m["id"] for m in meetings
        if m["visibility"] == "workspace"
        or (m["visibility"] == "private" and m["organiser_id"] == user_id)
    }
    private_ids = [m["id"] for m in meetings if m["visibility"] == "private" and m["id"] not in visible_ids]
    for offset in range(0, len(private_ids), PAGE_SIZE):
        batch = private_ids[offset:offset + PAGE_SIZE]
        participants = (
            client.table("meeting_participants")
            .select("meeting_id")
            .eq("user_id", user_id)
            .in_("meeting_id", batch)
            .execute().data or []
        )
        participant_ids = {row["meeting_id"] for row in participants}
        visible_ids.update(participant_ids)
        remaining = [identifier for identifier in batch if identifier not in participant_ids]
        if remaining:
            assigned_tasks = (
                client.table("tasks")
                .select("meeting_id, task_assignees!inner(user_id)")
                .eq("workspace_id", workspace_id)
                .eq("task_assignees.user_id", user_id)
                .in_("meeting_id", remaining)
                .order("id")
            )
            # Assignment grants access even if the assigned task predates the report window.
            visible_ids.update(row["meeting_id"] for row in _paged_rows(assigned_tasks))
    return [m for m in meetings if m["id"] in visible_ids]


def _parse_utc_datetime(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        # Handles ISO-8601 strings like "2026-10-12T14:30:00+00:00" or "...Z"
        clean = val.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except Exception:
        return None


@router.get(
    "/{workspace_id}/analytics",
    response_model=WorkspaceAnalyticsResponse,
    status_code=status.HTTP_200_OK,
    summary="Get Workspace Analytics and Permitted Employee Evaluations"
)
def get_workspace_analytics(
    workspace_id: UUID,
    response: Response,
    timeframe: str = Query("30d", pattern="^(7d|30d|90d|all)$"),
    meeting_id: UUID | None = Query(None, description="Optional meeting filter"),
    user: CurrentUser = Depends(get_current_user)
) -> WorkspaceAnalyticsResponse:
    """Retrieve workspace metrics and scorecards permitted by the workspace settings."""
    # 1. Enforce Workspace Membership & Retrieve User Role
    user_role = require_role(workspace_id, WORKSPACE_ROLES, user)
    client = get_supabase_client()
    response.headers["Cache-Control"] = "private, no-store"
    can_view_employee_scorecards = user_role in ADMIN_ROLES
    if not can_view_employee_scorecards:
        workspaces = (
            client.table("workspaces")
            .select("employee_performance_visibility")
            .eq("id", str(workspace_id))
            .execute().data or []
        )
        if workspaces:
            visibility = workspaces[0]["employee_performance_visibility"]
            can_view_employee_scorecards = visibility == "members" or (
                visibility == "organisers" and user_role in ORGANISER_ROLES
            )
    now = datetime.now(UTC)

    # Calculate timeframe boundary
    timeframe_start: datetime | None = None
    if timeframe == "7d":
        timeframe_start = now - timedelta(days=7)
    elif timeframe == "30d":
        timeframe_start = now - timedelta(days=30)
    elif timeframe == "90d":
        timeframe_start = now - timedelta(days=90)

    meetings = _visible_meetings(client, str(workspace_id), str(user.id), meeting_id)
    visible_ids = [meeting["id"] for meeting in meetings]
    tasks_data: list[dict] = []
    for offset in range(0, len(visible_ids), PAGE_SIZE):
        tasks_query = (
            client.table("tasks")
            .select(
                "id, title, status, priority, deadline_utc, blocked_by, "
                "created_at, completed_at, meeting_id, external_owner_label, "
                "task_assignees(user_id, is_primary)"
            )
            .eq("workspace_id", str(workspace_id))
            .in_("meeting_id", visible_ids[offset:offset + PAGE_SIZE])
        )
        if timeframe_start:
            tasks_query = tasks_query.gte("created_at", timeframe_start.isoformat())
        tasks_data.extend(_paged_rows(tasks_query.order("id")))

    blocked_tasks = [task for task in tasks_data if task.get("status") == "blocked"]
    primary_assignees = {}
    for task in blocked_tasks:
        assignees = task.get("task_assignees") or []
        if assignees:
            assignee = min(assignees, key=lambda row: (not row["is_primary"], row["user_id"]))
            primary_assignees[task["id"]] = assignee["user_id"]

    # Only resolve identities visible to current members of this workspace.
    members_data = []
    if can_view_employee_scorecards or primary_assignees:
        members_query = (
            client.table("workspace_members")
            .select("user_id, role")
            .eq("workspace_id", str(workspace_id))
            .order("user_id")
        )
        members_data = _paged_rows(members_query)

    profile_ids = {member["user_id"] for member in members_data}
    if not can_view_employee_scorecards:
        profile_ids.intersection_update(primary_assignees.values())
    profile_ids = sorted(profile_ids)
    profile_columns = "id, display_name, email, avatar_url" if can_view_employee_scorecards else "id, display_name"
    profiles_map = {}
    for offset in range(0, len(profile_ids), PAGE_SIZE):
        profiles = (
            client.table("profiles")
            .select(profile_columns)
            .in_("id", profile_ids[offset:offset + PAGE_SIZE])
            .execute().data or []
        )
        profiles_map.update((profile["id"], profile) for profile in profiles)

    # A prerequisite can predate the selected timeframe. Keep its lookup workspace-scoped.
    visible_meeting_ids = set(visible_ids)
    visible_tasks = {task["id"]: task for task in tasks_data}
    missing_prerequisites = sorted({
        task["blocked_by"] for task in blocked_tasks
        if task.get("blocked_by") and task["blocked_by"] not in visible_tasks
    })
    for offset in range(0, len(missing_prerequisites), PAGE_SIZE):
        prerequisites = (
            client.table("tasks")
            .select("id, title, meeting_id, deadline_utc")
            .eq("workspace_id", str(workspace_id))
            .in_("id", missing_prerequisites[offset:offset + PAGE_SIZE])
            .execute().data or []
        )
        visible_tasks.update(
            (task["id"], task) for task in prerequisites
            if task["meeting_id"] in visible_meeting_ids
        )

    # 4. Compute High-Level Workspace KPIs
    total_tasks = len(tasks_data)
    status_counts = {"todo": 0, "in_progress": 0, "blocked": 0, "done": 0}
    priority_counts = {"urgent": 0, "high": 0, "normal": 0, "low": 0}

    completed_tasks = 0
    currently_overdue = 0
    on_time_completions = 0
    late_completions = 0
    cycle_time_durations_sec: list[float] = []

    bottleneck_list: list[BottleneckTask] = []

    for t in tasks_data:
        st = t.get("status", "todo")
        status_counts[st] = status_counts.get(st, 0) + 1

        pr = t.get("priority", "normal")
        priority_counts[pr] = priority_counts.get(pr, 0) + 1

        created_at = _parse_utc_datetime(t.get("created_at"))
        completed_at = _parse_utc_datetime(t.get("completed_at"))
        deadline_utc = _parse_utc_datetime(t.get("deadline_utc"))

        # Overdue check for open tasks
        if st != "done":
            if deadline_utc and deadline_utc < now:
                currently_overdue += 1

        # Completed tasks analytics
        if st == "done":
            completed_tasks += 1
            if completed_at and created_at:
                dur_sec = max(0.0, (completed_at - created_at).total_seconds())
                cycle_time_durations_sec.append(dur_sec)

            if deadline_utc and completed_at:
                if completed_at <= deadline_utc:
                    on_time_completions += 1
                else:
                    late_completions += 1
            else:
                # No deadline or completed without deadline set
                on_time_completions += 1

        if st == "blocked":
            blocked_by_id = t.get("blocked_by")
            prerequisite = visible_tasks.get(blocked_by_id, {})
            assignee_user_id = primary_assignees.get(t["id"])
            if assignee_user_id:
                profile = profiles_map.get(assignee_user_id, {})
                assignee_display = profile.get("display_name") or "Name unavailable"
            else:
                assignee_display = t.get("external_owner_label") or "Unassigned"

            days_open = max(0, (now - created_at).days) if created_at else 0

            bottleneck_list.append(
                BottleneckTask(
                    task_id=str(t["id"]),
                    title=t["title"],
                    status=st,
                    priority=pr,
                    deadline_utc=deadline_utc,
                    blocked_by_id=str(blocked_by_id) if blocked_by_id else None,
                    blocked_by_title=prerequisite.get("title"),
                    blocked_by_deadline_utc=_parse_utc_datetime(prerequisite.get("deadline_utc")),
                    assignee_name=assignee_display,
                    days_open=days_open,
                )
            )

    completion_rate = round((completed_tasks / total_tasks * 100.0), 1) if total_tasks > 0 else 0.0
    on_time_rate = (
        round((on_time_completions / (on_time_completions + late_completions) * 100.0), 1)
        if (on_time_completions + late_completions) > 0
        else 0.0
    )
    avg_cycle_time_hours = (
        round(sum(cycle_time_durations_sec) / len(cycle_time_durations_sec) / 3600.0, 1)
        if cycle_time_durations_sec
        else None
    )

    kpi_summary = WorkspaceKpiSummary(
        total_tasks=total_tasks,
        completed_tasks=completed_tasks,
        completion_rate=completion_rate,
        currently_overdue=currently_overdue,
        currently_blocked=len(blocked_tasks),
        on_time_completions=on_time_completions,
        late_completions=late_completions,
        on_time_completion_rate=on_time_rate,
        avg_cycle_time_hours=avg_cycle_time_hours,
        status_breakdown=TaskStatusBreakdown(
            todo=status_counts["todo"],
            in_progress=status_counts["in_progress"],
            blocked=status_counts["blocked"],
            done=status_counts["done"],
            total=total_tasks,
        ),
        priority_breakdown=TaskPriorityBreakdown(
            urgent=priority_counts["urgent"],
            high=priority_counts["high"],
            normal=priority_counts["normal"],
            low=priority_counts["low"],
        ),
    )

    # 5. Compute Meeting Yield
    recent_meetings = sorted(
        (meeting for meeting in meetings if meeting["lifecycle"] == "active"),
        key=lambda meeting: _parse_utc_datetime(meeting.get("starts_at")) or datetime.min.replace(tzinfo=UTC),
        reverse=True,
    )[:10]
    meeting_yield: list[MeetingYieldItem] = []
    for m in recent_meetings:
        mid = m["id"]
        m_tasks = [t for t in tasks_data if t.get("meeting_id") == mid]
        m_total = len(m_tasks)
        m_done = sum(1 for t in m_tasks if t.get("status") == "done")
        m_rate = round((m_done / m_total * 100.0), 1) if m_total > 0 else 0.0
        meeting_yield.append(
            MeetingYieldItem(
                meeting_id=str(mid),
                meeting_title=m["title"],
                starts_at=_parse_utc_datetime(m.get("starts_at")),
                total_tasks=m_total,
                completed_tasks=m_done,
                completion_rate=m_rate,
            )
        )

    # 6. Compute individual scorecards for permitted viewers.
    member_evaluations: list[MemberPerformanceItem] | None = None

    if can_view_employee_scorecards:
        member_evaluations = []
        for m in members_data:
            uid = m["user_id"]
            prof = profiles_map.get(uid, {})
            name = prof.get("display_name") or prof.get("email") or "Name unavailable"
            email = prof.get("email") or ""
            avatar = prof.get("avatar_url")

            # Find all tasks assigned to this member
            assigned_tasks = [
                t for t in tasks_data
                if any(a["user_id"] == uid for a in (t.get("task_assignees") or []))
            ]

            m_total = len(assigned_tasks)
            m_completed = 0
            m_on_time = 0
            m_late = 0
            m_overdue = 0
            m_in_prog = 0
            m_todo = 0
            m_blocked = 0
            m_cycle_seconds: list[float] = []

            for t in assigned_tasks:
                st = t.get("status", "todo")
                created_at = _parse_utc_datetime(t.get("created_at"))
                completed_at = _parse_utc_datetime(t.get("completed_at"))
                deadline_utc = _parse_utc_datetime(t.get("deadline_utc"))

                if st == "done":
                    m_completed += 1
                    if completed_at and created_at:
                        m_cycle_seconds.append(max(0.0, (completed_at - created_at).total_seconds()))

                    if deadline_utc and completed_at:
                        if completed_at <= deadline_utc:
                            m_on_time += 1
                        else:
                            m_late += 1
                    else:
                        m_on_time += 1
                else:
                    if st == "in_progress":
                        m_in_prog += 1
                    elif st == "blocked":
                        m_blocked += 1
                    elif st == "todo":
                        m_todo += 1

                    if deadline_utc and deadline_utc < now:
                        m_overdue += 1

            m_on_time_rate = (
                round((m_on_time / (m_on_time + m_late) * 100.0), 1)
                if (m_on_time + m_late) > 0
                else (100.0 if m_total == 0 else 0.0)
            )
            m_avg_cycle = (
                round(sum(m_cycle_seconds) / len(m_cycle_seconds) / 3600.0, 1)
                if m_cycle_seconds
                else None
            )

            member_evaluations.append(
                MemberPerformanceItem(
                    user_id=str(uid),
                    display_name=name,
                    email=email,
                    avatar_url=avatar,
                    role=m.get("role", "member"),
                    total_assigned=m_total,
                    completed_total=m_completed,
                    completed_on_time=m_on_time,
                    completed_late=m_late,
                    currently_overdue=m_overdue,
                    in_progress=m_in_prog,
                    pending_todo=m_todo,
                    blocked=m_blocked,
                    on_time_rate=m_on_time_rate,
                    avg_cycle_time_hours=m_avg_cycle,
                )
            )

        # Sort members by total assigned tasks descending
        member_evaluations.sort(key=lambda x: x.total_assigned, reverse=True)

    return WorkspaceAnalyticsResponse(
        workspace_id=str(workspace_id),
        user_role=user_role,
        timeframe=timeframe,
        kpis=kpi_summary,
        bottlenecks=bottleneck_list,
        meeting_yield=meeting_yield,
        member_evaluations=member_evaluations,
    )
