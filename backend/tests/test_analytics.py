"""Unit and integration tests for Workspace Analytics (Sprint 2 - Task 7).

Verifies workspace KPIs, cycle times, bottleneck detection,
and RBAC employee performance evaluation restrictions.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core.deps import CurrentUser, get_current_user
from main import app

client = TestClient(app)


def mock_user_admin():
    return CurrentUser(id=uuid4(), email="admin@actionpulse.io")


def mock_user_member():
    return CurrentUser(id=uuid4(), email="member@actionpulse.io")


@pytest.mark.parametrize(("visibility", "allowed_roles"), [
    ("admins", {"owner", "admin"}),
    ("organisers", {"owner", "admin", "organiser"}),
    ("members", {"owner", "admin", "organiser", "member"}),
])
@pytest.mark.parametrize("role", ["organiser", "admin", "owner", "member"])
def test_get_analytics_returns_blocker_names_and_restricts_member_evaluations(visibility, allowed_roles, role):
    """All workspace members see blocker names, while the setting controls access to scorecards."""
    app.dependency_overrides[get_current_user] = mock_user_admin
    ws_id = str(uuid4())
    user_id_1 = str(uuid4())
    user_id_2 = str(uuid4())
    meeting_id = str(uuid4())

    now = datetime.now(UTC)
    t1_created = (now - timedelta(days=5)).isoformat()
    t1_completed = (now - timedelta(days=3)).isoformat()
    t1_deadline = (now - timedelta(days=2)).isoformat()  # Finished before deadline: on time!

    t2_created = (now - timedelta(days=4)).isoformat()
    t2_deadline = (now - timedelta(days=1)).isoformat()  # Still in progress & past deadline: overdue!

    t3_created = (now - timedelta(days=2)).isoformat()
    t3_deadline = now + timedelta(days=1)
    prerequisite_deadline = now - timedelta(days=3)

    tasks_mock_data = [
        {
            "id": "task-1",
            "title": "Build Auth",
            "status": "done",
            "priority": "high",
            "deadline_utc": t1_deadline,
            "blocked_by": None,
            "created_at": t1_created,
            "completed_at": t1_completed,
            "meeting_id": meeting_id,
            "external_owner_label": None,
        },
        {
            "id": "task-2",
            "title": "Database Optimization",
            "status": "in_progress",
            "priority": "urgent",
            "deadline_utc": t2_deadline,
            "blocked_by": "task-1",
            "created_at": t2_created,
            "completed_at": None,
            "meeting_id": meeting_id,
            "external_owner_label": None,
        },
        {
            "id": "task-3",
            "title": "Write Unit Tests",
            "status": "blocked",
            "priority": "normal",
            "deadline_utc": t3_deadline.isoformat(),
            "blocked_by": "earlier-task",
            "created_at": t3_created,
            "completed_at": None,
            "meeting_id": meeting_id,
            "external_owner_label": None,
        },
    ]

    for task, user_id in zip(tasks_mock_data, (user_id_1, user_id_1, user_id_2)):
        task["task_assignees"] = [{"user_id": user_id, "is_primary": True}]

    tasks_mock_data[2]["task_assignees"].insert(0, {"user_id": user_id_1, "is_primary": False})

    members_mock_data = [
        {"user_id": user_id_1, "role": "member"},
        {"user_id": user_id_2, "role": "member"},
    ]

    profiles_mock_data = [
        {"id": user_id_1, "display_name": "Alice Developer", "email": "alice@team.com", "avatar_url": None},
        {"id": user_id_2, "display_name": "Bob Tester", "email": "bob@team.com", "avatar_url": None},
    ]

    meetings_mock_data = [
        {"id": meeting_id, "title": "Sprint 2 Kickoff", "starts_at": (now - timedelta(days=6)).isoformat(),
         "visibility": "workspace", "lifecycle": "active"}
    ]

    with patch("app.core.deps.get_supabase_client") as mock_role_db, \
         patch("app.api.analytics.get_supabase_client") as mock_db_getter:

        query = mock_role_db.return_value.table.return_value.select.return_value
        query.eq.return_value.eq.return_value.execute.return_value.data = [{"role": role}]
        mock_db = MagicMock()
        mock_db_getter.return_value = mock_db

        table_mocks = {}

        def mock_table(name: str):
            table_mock = table_mocks.setdefault(name, MagicMock())
            if name == "workspaces":
                query = table_mock.select.return_value.eq.return_value
                query.execute.return_value.data = [{"employee_performance_visibility": visibility}]
            elif name == "tasks":
                query = table_mock.select.return_value.eq.return_value.in_.return_value.gte.return_value
                query.order.return_value.range.return_value.execute.return_value.data = tasks_mock_data
                lookup = table_mock.select.return_value.eq.return_value.in_.return_value
                lookup.execute.return_value.data = [{
                    "id": "earlier-task",
                    "title": "Review database design",
                    "meeting_id": meeting_id,
                    "deadline_utc": prerequisite_deadline.isoformat(),
                }]
            elif name == "meetings":
                m_mock = table_mock.select.return_value.eq.return_value.order.return_value.range.return_value
                m_mock.execute.return_value = MagicMock(data=meetings_mock_data)
            elif name == "workspace_members":
                members_query = table_mock.select.return_value.eq.return_value.order.return_value
                members_query.range.return_value.execute.return_value.data = members_mock_data
            elif name == "profiles":
                table_mock.select.return_value.in_.return_value.execute.return_value = MagicMock(
                    data=profiles_mock_data
                )
            return table_mock

        mock_db.table.side_effect = mock_table

        resp = client.get(f"/api/workspaces/{ws_id}/analytics?timeframe=30d")
        assert resp.status_code == 200
        assert resp.headers["Cache-Control"] == "private, no-store"
        data = resp.json()

        # Check KPIs
        assert data["user_role"] == role
        assert data["kpis"]["total_tasks"] == 3
        assert data["kpis"]["completed_tasks"] == 1
        assert data["kpis"]["currently_overdue"] == 1  # task-2 is past deadline
        assert data["kpis"]["currently_blocked"] == 1
        assert data["kpis"]["completion_rate"] == 33.3

        # Check Bottleneck Analysis
        assert len(data["bottlenecks"]) == 1
        blocked_item = next(b for b in data["bottlenecks"] if b["title"] == "Write Unit Tests")
        assert datetime.fromisoformat(blocked_item["deadline_utc"]) == t3_deadline
        assert blocked_item["blocked_by_title"] == "Review database design"
        assert datetime.fromisoformat(blocked_item["blocked_by_deadline_utc"]) == prerequisite_deadline
        assert blocked_item["assignee_name"] == "Bob Tester"
        table_mocks["tasks"].select.return_value.eq.return_value.in_.assert_any_call("id", ["earlier-task"])
        if role not in allowed_roles:
            assert data["member_evaluations"] is None
            table_mocks["profiles"].select.assert_called_once_with("id, display_name")
            table_mocks["profiles"].select.return_value.in_.assert_called_once_with("id", [user_id_2])

    if role in allowed_roles:
        assert data["member_evaluations"] is not None
        assert len(data["member_evaluations"]) == 2

        alice = next(m for m in data["member_evaluations"] if m["display_name"] == "Alice Developer")
        assert alice["total_assigned"] == 3
        assert alice["completed_total"] == 1
        assert alice["completed_on_time"] == 1
        assert alice["currently_overdue"] == 1
        assert alice["on_time_rate"] == 100.0

    app.dependency_overrides.clear()


def test_get_analytics_as_member_restricts_employee_evaluations():
    """Regular members should see team KPIs, but NOT individual employee scorecards."""
    app.dependency_overrides[get_current_user] = mock_user_member
    ws_id = str(uuid4())

    with patch("app.api.analytics.require_role", return_value="member"), \
         patch("app.api.analytics.get_supabase_client") as mock_db_getter:

        mock_db = MagicMock()
        mock_db_getter.return_value = mock_db

        def mock_table(name: str):
            table_mock = MagicMock()
            if name == "workspaces":
                query = table_mock.select.return_value.eq.return_value
                query.execute.return_value.data = []
            elif name == "meetings":
                m_mock = table_mock.select.return_value.eq.return_value.order.return_value.range.return_value
                m_mock.execute.return_value = MagicMock(data=[])
            return table_mock

        mock_db.table.side_effect = mock_table

        resp = client.get(f"/api/workspaces/{ws_id}/analytics")
        assert resp.status_code == 200
        data = resp.json()

        assert data["user_role"] == "member"
        assert data["kpis"]["total_tasks"] == 0
        # Crucial RBAC privacy check:
        assert data["member_evaluations"] is None

    app.dependency_overrides.clear()


def test_get_analytics_non_member_returns_404():
    """Users not in workspace should receive 404 (preventing workspace enumeration)."""
    app.dependency_overrides[get_current_user] = mock_user_member
    ws_id = str(uuid4())

    with patch("app.api.analytics.require_role") as mock_role:
        mock_role.side_effect = HTTPException(status_code=404, detail="Workspace not found or access denied")

        resp = client.get(f"/api/workspaces/{ws_id}/analytics")
        assert resp.status_code == 404

    app.dependency_overrides.clear()


@pytest.mark.parametrize("access", ["none", "participant", "organiser", "assignee"])
def test_get_analytics_scopes_paginated_tasks_and_recent_meetings(access):
    workspace_id, public_id, private_id = (str(uuid4()) for _ in range(3))
    caller = mock_user_member()
    meeting_defaults = {"lifecycle": "active", "organiser_id": str(uuid4())}
    public = dict(meeting_defaults, id=public_id, visibility="workspace", title="Public planning")
    private = dict(
        meeting_defaults, id=private_id, visibility="private", title="Private planning",
        starts_at="2026-01-01T00:00:00Z",
    )
    if access == "organiser":
        private["organiser_id"] = str(caller.id)
    tasks = [
        {"id": f"{index:03}", "status": "todo", "meeting_id": public_id}
        for index in range(200)
    ]
    tasks[0].update(status="blocked", blocked_by="201", title="Public blocker")
    private_deadline = datetime(2030, 1, 1, tzinfo=UTC)
    tasks.extend([
        {"id": "200", "status": "done", "meeting_id": public_id},
        {
            "id": "201", "status": "blocked", "meeting_id": private_id,
            "title": "Private blocker", "deadline_utc": private_deadline.isoformat(),
        },
    ])

    def paged_query(rows):
        query = MagicMock()
        query.range.side_effect = lambda start, end: MagicMock(
            **{"execute.return_value.data": rows[start:end + 1]}
        )
        return query

    with patch.dict(app.dependency_overrides, {get_current_user: lambda: caller}), \
         patch("app.api.analytics.require_role", return_value="member"), \
         patch("app.api.analytics.get_supabase_client") as mock_db_getter:
        tables = {name: MagicMock() for name in ("tasks", "meetings", "meeting_participants", "workspaces")}
        mock_db_getter.return_value.table.side_effect = tables.__getitem__
        visibility_query = tables["workspaces"].select.return_value.eq.return_value
        visibility_query.execute.return_value.data = [{"employee_performance_visibility": "organisers"}]
        meeting_query = tables["meetings"].select.return_value.eq.return_value
        meeting_query.order.return_value = paged_query([public, private])
        meeting_query.eq.return_value.order.return_value = paged_query([private])

        participants = tables["meeting_participants"].select.return_value.eq.return_value.in_.return_value
        participants.execute.return_value.data = [{"meeting_id": private_id}] if access == "participant" else []

        def scope_tasks(column, ids):
            scoped = MagicMock()
            if column == "id":
                scoped.execute.return_value.data = [task for task in tasks if task["id"] in ids]
                return scoped
            assert column == "meeting_id"
            scoped.order.return_value = paged_query([task for task in tasks if task["meeting_id"] in ids])
            return scoped

        task_query = tables["tasks"].select.return_value.eq.return_value
        task_query.in_.side_effect = scope_tasks
        assignments = task_query.eq.return_value.in_.return_value
        assignments.order.return_value = paged_query([{"meeting_id": private_id}] if access == "assignee" else [])

        endpoint = f"/api/workspaces/{workspace_id}/analytics?timeframe=all"
        response = client.get(endpoint)
        filtered = client.get(f"{endpoint}&meeting_id={private_id}")

    assert response.status_code == filtered.status_code == 200
    assert response.json()["kpis"]["completed_tasks"] == 1
    public_blocker = next(item for item in response.json()["bottlenecks"] if item["title"] == "Public blocker")
    assert public_blocker["blocked_by_title"] == (None if access == "none" else "Private blocker")
    if access == "none":
        assert public_blocker["blocked_by_deadline_utc"] is None
        assert response.json()["kpis"]["total_tasks"] == 201
        assert "Private" not in response.text
        assert filtered.json()["kpis"]["total_tasks"] == 0
        assert filtered.json()["meeting_yield"] == []
    else:
        assert datetime.fromisoformat(public_blocker["blocked_by_deadline_utc"]) == private_deadline
        assert response.json()["kpis"]["total_tasks"] == 202
        assert "Private planning" in response.text
        assert "Private blocker" in response.text
        assert filtered.json()["kpis"]["total_tasks"] == 1
        assert [item["meeting_id"] for item in filtered.json()["meeting_yield"]] == [private_id]
