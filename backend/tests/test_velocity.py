"""Unit tests for Sprint Velocity & Meeting Progress Tracker (Sprint 3).

Verifies workspace velocity calculation, meeting diffs, chronic spillover detection,
and privileged task rollover across meetings.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.deps import CurrentUser, get_current_user
from main import app

client = TestClient(app)


def mock_user():
    return CurrentUser(id=uuid4(), email="lead@actionpulse.io")


def test_get_sprint_velocity_success():
    app.dependency_overrides[get_current_user] = mock_user
    ws_id = str(uuid4())
    m1_id = str(uuid4())
    m2_id = str(uuid4())
    deleted_id = str(uuid4())

    now = datetime.now(UTC)
    m1_time = (now - timedelta(days=7)).isoformat()
    m2_time = (now - timedelta(days=1)).isoformat()

    meetings_mock = [
        {"id": m1_id, "title": "Sprint 1 Kickoff", "starts_at": m1_time, "created_at": m1_time},
        {"id": m2_id, "title": "Sprint 1 Review", "starts_at": m2_time, "created_at": m2_time},
        {"id": deleted_id, "title": "Deleted meeting", "lifecycle": "deleted"},
    ]

    t1_created = (now - timedelta(days=10)).isoformat()
    tasks_mock = [
        {
            "id": str(uuid4()),
            "meeting_id": m1_id,
            "title": "Task Done",
            "description": "Completed work",
            "status": "done",
            "priority": "normal",
            "deadline_utc": None,
            "completed_at": (now - timedelta(days=3)).isoformat(),
            "created_at": t1_created,
            "blocked_by": None,
            "external_owner_label": "Bharat",
            "source_excerpt": "Quote 1",
        },
        {
            "id": str(uuid4()),
            "meeting_id": m1_id,
            "title": "Task Spillover",
            "description": "Still open",
            "status": "in_progress",
            "priority": "high",
            "deadline_utc": None,
            "completed_at": None,
            "created_at": t1_created,
            "blocked_by": None,
            "external_owner_label": "Bharat",
            "source_excerpt": "Quote 2",
        },
        {
            "id": str(uuid4()),
            "meeting_id": m2_id,
            "title": "Task New",
            "description": "New in review",
            "status": "todo",
            "priority": "urgent",
            "deadline_utc": None,
            "completed_at": None,
            "created_at": m2_time,
            "blocked_by": None,
            "external_owner_label": "Neel",
            "source_excerpt": "Quote 3",
        },
        {
            "id": str(uuid4()),
            "meeting_id": deleted_id,
            "title": "Unfinished task from a deleted meeting",
            "status": "todo",
            "created_at": t1_created,
        },
    ]

    def mock_table(table_name: str):
        mock = MagicMock()
        if table_name == "meetings":
            mock.select.return_value.eq.return_value.order.return_value.execute.return_value = MagicMock(
                data=meetings_mock
            )
        elif table_name == "tasks":
            mock.select.return_value.eq.return_value.execute.return_value = MagicMock(
                data=tasks_mock
            )
        return mock

    mock_db = MagicMock()
    mock_db.table.side_effect = mock_table

    with patch("app.api.velocity.require_role") as mock_role, \
         patch("app.api.velocity.get_supabase_client", return_value=mock_db):
        resp = client.get(f"/api/workspaces/{ws_id}/velocity")

    app.dependency_overrides.clear()
    assert resp.status_code == 200
    data = resp.json()

    assert data["workspace_id"] == ws_id
    assert len(data["available_meetings"]) == 2
    assert data["selected_diff"] is not None
    assert data["selected_diff"]["base_meeting"]["id"] == m1_id
    assert data["selected_diff"]["current_meeting"]["id"] == m2_id
    assert len(data["selected_diff"]["completed_tasks"]) == 1
    assert len(data["selected_diff"]["carried_over_tasks"]) == 1
    assert len(data["selected_diff"]["new_action_items"]) == 1
    assert data["selected_diff"]["velocity_score"] == 50.0
    assert [task["title"] for task in data["chronic_spillovers"]] == ["Task Spillover"]
    assert data["kpis"]["overall_spillover_rate"] == 66.7
    assert data["kpis"]["total_meetings_analyzed"] == 2
    assert data["kpis"]["avg_turnaround_days"] == 7.0


def test_get_sprint_velocity_private_meeting_visibility():
    ws_id = str(uuid4())
    pub_m_id = str(uuid4())
    priv_m_id = str(uuid4())
    organiser_id = str(uuid4())
    participant_id = uuid4()
    outsider_id = uuid4()

    now = datetime.now(UTC)
    m1_time = (now - timedelta(days=5)).isoformat()
    m2_time = (now - timedelta(days=2)).isoformat()

    meetings_mock = [
        {
            "id": pub_m_id,
            "title": "Public Standup",
            "starts_at": m1_time,
            "created_at": m1_time,
            "visibility": "public",
            "organiser_id": organiser_id,
        },
        {
            "id": priv_m_id,
            "title": "Private Exec Sync",
            "starts_at": m2_time,
            "created_at": m2_time,
            "visibility": "private",
            "organiser_id": organiser_id,
        },
    ]

    priv_task_id = str(uuid4())
    tasks_mock = [
        {
            "id": str(uuid4()),
            "meeting_id": pub_m_id,
            "title": "Public Task",
            "description": "Visible to all",
            "status": "todo",
            "priority": "normal",
            "deadline_utc": None,
            "completed_at": None,
            "created_at": m1_time,
            "blocked_by": priv_task_id,
            "external_owner_label": "Bharat",
            "source_excerpt": "Public quote",
        },
        {
            "id": priv_task_id,
            "meeting_id": priv_m_id,
            "title": "Secret Executive Action",
            "description": "Private only",
            "status": "done",
            "priority": "urgent",
            "deadline_utc": None,
            "completed_at": now.isoformat(),
            "created_at": m2_time,
            "blocked_by": None,
            "external_owner_label": "Neel",
            "source_excerpt": "Secret quote",
        },
    ]

    def make_mock_db(caller_has_access: bool):
        def mock_table(table_name: str):
            mock = MagicMock()
            if table_name == "meetings":
                mock.select.return_value.eq.return_value.order.return_value.execute.return_value = MagicMock(
                    data=meetings_mock
                )
            elif table_name == "tasks":
                mock.select.return_value.eq.return_value.execute.return_value = MagicMock(
                    data=tasks_mock
                )
            elif table_name == "meeting_participants":
                rows = [{"meeting_id": priv_m_id}] if caller_has_access else []
                mock.select.return_value.eq.return_value.in_.return_value.execute.return_value = MagicMock(
                    data=rows
                )
            elif table_name == "task_assignees":
                mock.select.return_value.eq.return_value.in_.return_value.execute.return_value = MagicMock(
                    data=[]
                )
            return mock

        db = MagicMock()
        db.table.side_effect = mock_table
        return db

    # 1. Workspace member WITHOUT private-meeting access
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=outsider_id, email="member@actionpulse.io")
    with patch("app.api.velocity.require_role"), \
         patch("app.api.velocity.get_supabase_client", return_value=make_mock_db(False)):
        outsider_resp = client.get(f"/api/workspaces/{ws_id}/velocity")
    assert outsider_resp.status_code == 200
    outsider_data = outsider_resp.json()
    assert outsider_data["kpis"]["total_meetings_analyzed"] == 1
    assert [m["id"] for m in outsider_data["available_meetings"]] == [pub_m_id]
    assert outsider_data["kpis"]["total_completed_tasks"] == 0
    assert outsider_data["kpis"]["avg_turnaround_days"] is None
    assert outsider_data["selected_diff"]["new_action_items"][0]["blocked_by_title"] is None

    # 2. Private-meeting participant WITH access
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(id=participant_id, email="exec@actionpulse.io")
    with patch("app.api.velocity.require_role"), \
         patch("app.api.velocity.get_supabase_client", return_value=make_mock_db(True)):
        part_resp = client.get(f"/api/workspaces/{ws_id}/velocity")
    app.dependency_overrides.clear()
    assert part_resp.status_code == 200
    part_data = part_resp.json()
    assert part_data["kpis"]["total_meetings_analyzed"] == 2
    assert {m["id"] for m in part_data["available_meetings"]} == {pub_m_id, priv_m_id}
    assert part_data["kpis"]["total_completed_tasks"] == 1
    assert part_data["kpis"]["avg_turnaround_days"] == 2.0
    assert part_data["selected_diff"]["carried_over_tasks"][0]["blocked_by_title"] == "Secret Executive Action"


@pytest.mark.parametrize("source_is_workspace_visible", [True, False])
def test_rollover_task_requires_workspace_visible_source(source_is_workspace_visible):
    app.dependency_overrides[get_current_user] = mock_user
    workspace_id = str(uuid4())
    task_id = str(uuid4())
    source_id = str(uuid4())
    target_id = str(uuid4())

    db = MagicMock()
    tasks = MagicMock()
    meetings = MagicMock()
    db.table.side_effect = {"tasks": tasks, "meetings": meetings}.__getitem__
    tasks.select.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"meeting_id": source_id, "status": "todo"}]
    )
    meeting_query = meetings.select.return_value.eq.return_value.eq.return_value.eq.return_value
    meeting_query.in_.return_value.execute.return_value = MagicMock(
        data=[{"id": target_id}, *([{"id": source_id}] if source_is_workspace_visible else [])]
    )
    task_update = tasks.update.return_value.eq.return_value.eq.return_value.eq.return_value
    task_update.neq.return_value.execute.return_value = MagicMock(data=[{"id": task_id}])

    try:
        with (
            patch("app.api.velocity.require_role"),
            patch("app.api.velocity.get_supabase_client", return_value=db),
        ):
            response = client.post(
                f"/api/workspaces/{workspace_id}/tasks/{task_id}/rollover",
                json={"target_meeting_id": target_id},
            )
    finally:
        app.dependency_overrides.clear()

    meetings.select.return_value.eq.return_value.eq.return_value.eq.assert_called_once_with(
        "visibility", "workspace"
    )
    meeting_query.in_.assert_called_once_with("id", [source_id, target_id])
    if source_is_workspace_visible:
        assert response.status_code == 200, response.text
        assert response.json() == {"success": True, "task_id": task_id, "target_meeting_id": target_id}
    else:
        assert response.status_code == 404, response.text
        tasks.update.assert_not_called()
