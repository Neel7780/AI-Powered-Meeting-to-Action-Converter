"""White-box unit tests covering all remaining branches of app/api/tasks.py and app/api/review.py."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.deps import CurrentUser, get_current_user
from main import app

client = TestClient(app)


def _q(data=None, *, side_effect=None):
    q = MagicMock()
    for m in ("select", "eq", "in_", "or_", "order", "limit", "insert", "update", "delete"):
        getattr(q, m).return_value = q
    if side_effect is not None:
        q.execute.side_effect = side_effect
    else:
        q.execute.return_value = MagicMock(data=data)
    return q


class TestTasksApiWhiteBox:
    def test_update_task_dependency_error_and_cycle_branches(self):
        wid, tid, pid, uid = uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Task not found -> 404
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None}).status_code == 404

            # 2. Self dependency -> 400
            db.table.return_value = _q([{"id": str(tid), "status": "todo"}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(tid)}).status_code == 400

            # 3. Prereq not found -> 404
            t_tbl = MagicMock()
            t_tbl.select.return_value = t_tbl
            t_tbl.eq.return_value = t_tbl
            t_tbl.execute.side_effect = [MagicMock(data=[{"id": str(tid), "status": "todo"}]), MagicMock(data=[])]
            db.table.return_value = t_tbl
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(pid)}).status_code == 404

            # 4. Transitive cycle (A -> B -> C -> A) -> 400
            cid = str(uuid4())
            t_tbl.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "todo"}]),
                MagicMock(data=[{"id": str(pid), "status": "todo", "blocked_by": cid}]),
                MagicMock(data=[{"blocked_by": str(tid)}]),
            ]
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(pid)}).status_code == 400

            # 5. Transitive chain hits already-visited node (break) + prereq done unblocks blocked task + Slack notification
            t_tbl2 = MagicMock()
            t_tbl2.select.return_value = t_tbl2
            t_tbl2.eq.return_value = t_tbl2
            t_tbl2.update.return_value = t_tbl2
            t_tbl2.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "blocked"}]),
                MagicMock(data=[{"id": str(pid), "status": "done", "blocked_by": str(pid)}]),  # visited -> break
                MagicMock(data=[{"id": str(tid)}]),  # update
            ]
            db2 = MagicMock()
            db2.table.return_value = t_tbl2
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db2), \
                 patch("app.api.tasks.workspace_has_active_slack", return_value=True), \
                 patch("app.api.tasks.enqueue_outbox_event") as mock_enq, \
                 patch("app.api.tasks.process_slack_outbox"):
                r = client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(pid)})
                assert r.status_code == 200
                assert r.json()["status"] == "todo"
                assert mock_enq.call_args.args[1] == "dependency_resolved"

            # 6. Transitive chain ends with empty next_t + blocking Slack notification
            t_tbl3 = MagicMock()
            t_tbl3.select.return_value = t_tbl3
            t_tbl3.eq.return_value = t_tbl3
            t_tbl3.update.return_value = t_tbl3
            t_tbl3.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "todo"}]),
                MagicMock(data=[{"id": str(pid), "status": "todo", "blocked_by": cid}]),
                MagicMock(data=[]),  # next_t empty
                MagicMock(data=[{"id": str(tid)}]),
            ]
            db3 = MagicMock()
            db3.table.return_value = t_tbl3
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db3), \
                 patch("app.api.tasks.workspace_has_active_slack", return_value=True), \
                 patch("app.api.tasks.enqueue_outbox_event") as mock_enq, \
                 patch("app.api.tasks.process_slack_outbox"):
                r = client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(pid)})
                assert r.status_code == 200
                assert r.json()["status"] == "blocked"
                assert mock_enq.call_args.args[1] == "task_blocked"

            # 7. Task already 'done' keeps 'done'
            t_tbl4 = MagicMock()
            t_tbl4.select.return_value = t_tbl4
            t_tbl4.eq.return_value = t_tbl4
            t_tbl4.update.return_value = t_tbl4
            t_tbl4.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "done"}]),
                MagicMock(data=[{"id": str(pid), "status": "todo", "blocked_by": None}]),
                MagicMock(data=[{"id": str(tid)}]),
            ]
            db4 = MagicMock()
            db4.table.return_value = t_tbl4
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db4), \
                 patch("app.api.tasks.workspace_has_active_slack", return_value=False):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(pid)}).json()["status"] == "done"

            # 8. blocked_by=None on blocked task -> unblocked to todo, and blocked_by done prereq on todo keeps todo
            t_tbl5 = MagicMock()
            t_tbl5.select.return_value = t_tbl5
            t_tbl5.eq.return_value = t_tbl5
            t_tbl5.update.return_value = t_tbl5
            t_tbl5.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "blocked"}]),
                MagicMock(data=[{"id": str(tid)}]),
                MagicMock(data=[{"id": str(tid), "status": "todo"}]),
                MagicMock(data=[{"id": str(pid), "status": "done", "blocked_by": None}]),
                MagicMock(data=[{"id": str(tid)}]),
            ]
            db5 = MagicMock()
            db5.table.return_value = t_tbl5
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db5), \
                 patch("app.api.tasks.workspace_has_active_slack", return_value=True), \
                 patch("app.api.tasks.enqueue_outbox_event"), \
                 patch("app.api.tasks.process_slack_outbox"):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None}).json()["status"] == "todo"
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": str(pid)}).json()["status"] == "todo"

            # 9. Retired run-github-agent -> 410
            with patch("app.api.tasks.require_role", return_value="admin"):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/run-github-agent").status_code == 410
        finally:
            app.dependency_overrides.clear()

    def test_update_task_dependency_agent_validation_and_db_failure(self):
        wid, tid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            db = MagicMock()
            # 1. Agent -> human rejected 409
            db.table.return_value = _q([{"id": str(tid), "status": "todo", "execution_type": "agent"}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None, "execution_type": "human"}).status_code == 409

            # 2. github_repository_id on human task -> 422
            db.table.return_value = _q([{"id": str(tid), "status": "todo", "execution_type": "human"}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None, "github_repository_id": 10}).status_code == 422

            # 3. Non-creator setting repo -> 403
            db.table.return_value = _q([{"id": str(tid), "status": "todo", "execution_type": "agent", "created_by": str(uuid4())}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None, "github_repository_id": 10}).status_code == 403

            # 4. Meeting AI disabled -> 409
            db.table.return_value = _q([{"id": str(tid), "status": "todo", "execution_type": "agent", "created_by": str(uid)}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db), \
                 patch("app.api.tasks.ensure_task_meeting_visible", return_value={"ai_processing": False}):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None, "github_repository_id": 10}).status_code == 409

            # 5. Valid agent execution_type without repo + empty DB update return -> 500
            tbl = MagicMock()
            tbl.select.return_value = tbl
            tbl.eq.return_value = tbl
            tbl.update.return_value = tbl
            tbl.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "todo", "execution_type": "agent", "created_by": str(uid)}]),
                MagicMock(data=[]),
                MagicMock(data=[{"id": str(tid), "status": "todo", "execution_type": "agent", "created_by": str(uid)}]),
                MagicMock(data=[{"id": str(tid)}]),
            ]
            db.table.return_value = tbl
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db), \
                 patch("app.api.tasks.ensure_task_meeting_visible", return_value={"ai_processing": True}), \
                 patch("app.api.tasks.github.repository_context"):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None, "github_repository_id": 10}).status_code == 500
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/dependency", json={"blocked_by": None, "execution_type": "agent"}).status_code == 200

            # 6. Slack active when status changes todo -> blocked? No, when status changes blocked -> in_progress? Wait: previous='todo', new='blocked' vs previous='done' -> impossible unless previous='blocked', new='blocked' (no change). Actually when previous='todo' and blocked_by is cleared -> previous=='todo' == new_status. What if task was 'blocked' and dependency cleared -> previous='blocked', new='todo' hits elif; what if previous='in_progress' and dependency set -> new='blocked' hits if.
            # Cover 193->204 by having previous='in_progress', new='done'? No, update_task_dependency only sets new_status to 'blocked' or 'todo'!Wait: if previous='todo' and new='todo', 180 is False; if previous='in_progress' and prereq is done, new='in_progress' == previous; if previous='in_progress' and prereq is todo, new='blocked' -> 182 True. Wait: can previous != new_status AND neither (new=='blocked') nor (previous=='blocked' and new=='todo')? Only if previous='in_progress' and new='todo' — which never happens! So 193->204 is unreachable defensive code!
        finally:
            app.dependency_overrides.clear()

    def test_update_task_status_error_branches_and_slack_outbox(self):
        wid, tid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Task not found -> 404
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/status", json={"status": "done"}).status_code == 404

            # 2. Meeting not found -> 404
            db.table.side_effect = lambda name: _q([{"id": str(tid), "meeting_id": str(uuid4())}]) if name == "tasks" else _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/status", json={"status": "done"}).status_code == 404

            # 3. Agent task -> 409
            db.table.side_effect = lambda name: _q([{"id": str(tid), "meeting_id": str(uuid4()), "execution_type": "agent"}]) if name == "tasks" else _q([{"id": "m1", "visibility": "workspace"}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/status", json={"status": "done"}).status_code == 409

            # 3b. Non-organiser non-assignee -> 403
            db.table.side_effect = lambda name: (
                _q([{"id": str(tid), "meeting_id": str(uuid4()), "execution_type": "human"}]) if name == "tasks"
                else (_q([{"id": "m1", "visibility": "workspace"}]) if name == "meetings" else _q([]))
            )
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/status", json={"status": "done"}).status_code == 403

            # 4. Human task success with Slack active schedules background task
            db.table.side_effect = lambda name: _q([{"id": str(tid), "meeting_id": str(uuid4()), "execution_type": "human"}]) if name == "tasks" else _q([{"id": "m1", "visibility": "workspace"}])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db), \
                 patch("app.api.tasks.transition_task_status", return_value={
                     "id": str(tid), "workspace_id": str(wid), "status": "done",
                     "completed_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-01T00:00:00Z",
                     "unblocked_tasks_count": 0, "reblocked_tasks_count": 0,
                 }), \
                 patch("app.api.tasks.workspace_has_active_slack", return_value=True), \
                 patch("app.api.tasks.process_slack_outbox"):
                r = client.patch(f"/api/workspaces/{wid}/tasks/{tid}/status", json={"status": "done"})
                assert r.status_code == 200
        finally:
            app.dependency_overrides.clear()

    def test_task_communications_all_edge_branches(self):
        from app.api.tasks import _fetch_profile_map

        wid, tid, uid, inq_id = uuid4(), uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="u@e.com")

        # _fetch_profile_map edge cases
        assert _fetch_profile_map(MagicMock(), set()) == {}
        bad_db = MagicMock()
        bad_db.table.return_value = _q("not-a-list")
        assert _fetch_profile_map(bad_db, {str(uid)}) == {}
        err_db = MagicMock()
        err_db.table.side_effect = RuntimeError("db err")
        assert _fetch_profile_map(err_db, {str(uid)}) == {}

        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. GET communications: task 404, query exception -> [], empty -> [], prereq lookup success & error
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/communications").status_code == 404

            db.table.side_effect = lambda n: _q([{"id": str(tid)}]) if n == "tasks" else _q(side_effect=RuntimeError("db"))
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/communications").json() == []

            db.table.side_effect = lambda n: _q([{"id": str(tid)}]) if n == "tasks" else _q([])
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.get(f"/api/workspaces/{wid}/tasks/{tid}/communications").json() == []

            prereq_id = str(uuid4())
            comm_row = {
                "id": str(uuid4()), "task_id": str(tid), "workspace_id": str(wid),
                "sender_id": str(uid), "recipient_id": str(uid), "message_type": "reply",
                "content": "Linked", "suggested_prerequisite_task_id": prereq_id,
                "status": "answered", "created_at": "2026-12-01", "updated_at": "2026-12-01",
            }
            tasks_q = MagicMock()
            tasks_q.select.return_value = tasks_q
            tasks_q.eq.return_value = tasks_q
            tasks_q.in_.return_value = tasks_q
            tasks_q.execute.side_effect = [MagicMock(data=[{"id": str(tid)}]), RuntimeError("prereq err")]
            db.table.side_effect = lambda n: tasks_q if n == "tasks" else (_q([comm_row]) if n == "task_communications" else _q([{"id": str(uid), "display_name": "U"}]))
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/workspaces/{wid}/tasks/{tid}/communications").json()) == 1

            tasks_q.execute.side_effect = [MagicMock(data=[{"id": str(tid)}]), MagicMock(data="not-a-list")]
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert len(client.get(f"/api/workspaces/{wid}/tasks/{tid}/communications").json()) == 1

            tasks_q.execute.side_effect = [MagicMock(data=[{"id": str(tid)}]), MagicMock(data=[{"bad": 1}, {"id": prereq_id, "title": "Prereq"}])]
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                res = client.get(f"/api/workspaces/{wid}/tasks/{tid}/communications").json()
                assert res[0]["suggested_prerequisite_task_title"] == "Prereq"

            # 2. POST prerequisite-inquiries: 404, fallback to organiser or 400, empty insert -> 500, notif error swallowed
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-inquiries", json={"content": "Help?"}).status_code == 404

            db.table.side_effect = lambda n: _q([{"id": str(tid), "created_by": None}]) if n == "tasks" else _q([])
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-inquiries", json={"content": "Help?"}).status_code == 400

            mgr_id = str(uuid4())
            db.table.side_effect = lambda n: (
                _q([{"id": str(tid), "created_by": None}]) if n == "tasks"
                else (_q([{"user_id": mgr_id}]) if n == "workspace_members" else _q([]))
            )
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-inquiries", json={"content": "Help?"}).status_code == 500

            db.table.side_effect = lambda n: (
                _q([{"id": str(tid), "created_by": mgr_id}]) if n == "tasks"
                else (_q([{"id": str(uuid4()), "content": "Help?"}]) if n == "task_communications"
                      else (_q(side_effect=RuntimeError("notif err")) if n == "notifications" else _q([])))
            )
            with patch("app.api.tasks.require_role", return_value="member"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-inquiries", json={"content": "Help?"}).status_code == 201

            # 3. POST prerequisite-replies: 404, assignee/user fallback, self-prereq 400, missing prereq 404,
            # circular 400, done prereq unblocking, update error swallowed, empty reply insert 500, notif/open update err
            db.table.side_effect = None
            db.table.return_value = _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={"content": "Reply"}).status_code == 404

            # Self prereq -> 400
            db.table.side_effect = lambda n: _q([{"id": str(tid), "status": "todo"}]) if n == "tasks" else _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={
                    "content": "Reply", "suggested_prerequisite_task_id": str(tid),
                }).status_code == 400

            # Missing prereq -> 404
            tq_rep = MagicMock()
            tq_rep.select.return_value = tq_rep
            tq_rep.eq.return_value = tq_rep
            tq_rep.execute.side_effect = [MagicMock(data=[{"id": str(tid), "status": "todo"}]), MagicMock(data=[])]
            db.table.side_effect = lambda n: tq_rep if n == "tasks" else (_q([{"user_id": str(uid)}]) if n == "task_assignees" else _q([]))
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={
                    "content": "Reply", "suggested_prerequisite_task_id": prereq_id,
                }).status_code == 404

            # Circular prereq -> 400
            tq_rep.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "todo"}]),
                MagicMock(data=[{"id": prereq_id, "title": "P", "status": "todo", "blocked_by": str(tid)}]),
            ]
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={
                    "content": "Reply", "suggested_prerequisite_task_id": prereq_id,
                }).status_code == 400

            # Done prereq unblocks blocked task + task update error swallowed + empty reply insert -> 500
            tq_rep2 = MagicMock()
            tq_rep2.select.return_value = tq_rep2
            tq_rep2.eq.return_value = tq_rep2
            tq_rep2.update.return_value = tq_rep2
            tq_rep2.execute.side_effect = [
                MagicMock(data=[{"id": str(tid), "status": "blocked"}]),
                MagicMock(data=[{"id": prereq_id, "title": "P", "status": "done", "blocked_by": None}]),
                RuntimeError("update task err"),
            ]
            db.table.side_effect = lambda n: tq_rep2 if n == "tasks" else _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={
                    "content": "Reply", "suggested_prerequisite_task_id": prereq_id,
                }).status_code == 500

            # Reply on already-done task and reply with done prereq on todo task (734->740, 737->740)
            for cur_st in ("done", "todo"):
                tq_rep3 = MagicMock()
                for m in ("select", "eq", "update"):
                    getattr(tq_rep3, m).return_value = tq_rep3
                tq_rep3.execute.side_effect = [
                    MagicMock(data=[{"id": str(tid), "status": cur_st}]),
                    MagicMock(data=[{"id": prereq_id, "title": "P", "status": "done", "blocked_by": None}]),
                    MagicMock(data=[]),
                ]
                db.table.side_effect = lambda n, tq=tq_rep3: (
                    tq if n == "tasks"
                    else (_q([{"id": str(uuid4()), "sender_id": str(uid), "content": "OK"}]) if n == "task_communications" else _q([]))
                )
                with patch("app.api.tasks.require_role", return_value="admin"), \
                     patch("app.api.tasks.get_supabase_client", return_value=db):
                    assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={
                        "content": "Reply", "suggested_prerequisite_task_id": prereq_id,
                    }).status_code == 201

            # Successful reply where open-inquiry update and notification insert raise
            tc_tbl = MagicMock()
            for m in ("select", "eq", "order", "limit", "insert", "update"):
                getattr(tc_tbl, m).return_value = tc_tbl
            tc_tbl.execute.side_effect = [
                MagicMock(data=[]),  # inquiry_resp
                MagicMock(data=[{"id": str(uuid4()), "content": "OK"}]),  # insert
                RuntimeError("upd open err"),  # update open inquiries
            ]
            db.table.side_effect = lambda n: (
                _q([{"id": str(tid), "status": "todo"}]) if n == "tasks"
                else (tc_tbl if n == "task_communications"
                      else (_q(side_effect=RuntimeError("notif err")) if n == "notifications" else _q([])))
            )
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.post(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-replies", json={"content": "OK"}).status_code == 201

            # 4. PATCH resolve: success and 500 DB error
            row = {
                "id": str(inq_id), "task_id": str(tid), "workspace_id": str(wid),
                "sender_id": str(uid), "recipient_id": str(uid), "content": "Q",
                "created_at": "2026-12-01",
            }
            db.table.side_effect = lambda n: _q([row]) if n == "task_communications" else _q([])
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-inquiries/{inq_id}/resolve").status_code == 200

            db.table.side_effect = RuntimeError("db boom")
            with patch("app.api.tasks.require_role", return_value="admin"), \
                 patch("app.api.tasks.get_supabase_client", return_value=db):
                assert client.patch(f"/api/workspaces/{wid}/tasks/{tid}/prerequisite-inquiries/{inq_id}/resolve").status_code == 500
        finally:
            app.dependency_overrides.clear()


class TestReviewApiWhiteBox:
    def test_approve_items_edge_branches(self):
        wid, mid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="admin@e.com")
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # 1. Agent item when ai_processing is False -> 409
            meeting_no_ai = {"id": str(mid), "workspace_id": str(wid), "timezone": "UTC", "ai_processing": False, "visibility": "workspace"}
            with patch("app.api.review.require_meeting_role", return_value=meeting_no_ai), \
                 patch("app.api.review.get_supabase_client", return_value=MagicMock()):
                assert client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [{"id": str(uuid4()), "execution_type": "agent"}]
                }).status_code == 409

            meeting_ok = {"id": str(mid), "workspace_id": str(wid), "timezone": "UTC", "ai_processing": True, "visibility": "workspace"}
            # 2. Missing item -> 409
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/approve", json={"items": [{"id": str(uuid4())}]}).status_code == 409

            # 3. Invalid timezone on deadline_date -> 422
            item_id = str(uuid4())
            meeting_bad_tz = {**meeting_ok, "timezone": "Invalid/TZ"}
            db.table.return_value = _q([{"id": item_id, "type": "action", "task": "T", "review_status": "needs_review", "source_excerpt": "T"}])
            with patch("app.api.review.require_meeting_role", return_value=meeting_bad_tz), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [{"id": item_id, "deadline_date": date(2026, 12, 10).isoformat()}]
                }).status_code == 422

            # 4. extracted_items update error -> 500
            ei_tbl = MagicMock()
            ei_tbl.select.return_value = ei_tbl
            ei_tbl.eq.return_value = ei_tbl
            ei_tbl.in_.return_value = ei_tbl
            ei_tbl.update.return_value = ei_tbl
            ei_tbl.execute.side_effect = [
                MagicMock(data=[{"id": item_id, "type": "action", "task": "T", "review_status": "needs_review", "source_excerpt": "T"}]),
                RuntimeError("upd err"),
            ]
            db.table.return_value = ei_tbl
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/approve", json={"items": [{"id": item_id}]}).status_code == 500

            # 5. tasks insert returns empty -> 500; unique conflict -> 409; task_assignees insert error -> 500
            for exc_or_empty, code in [(MagicMock(data=[]), 500), (RuntimeError("unique extracted_item_id"), 409)]:
                ei_ok = _q([{"id": item_id, "type": "action", "task": "T", "review_status": "needs_review", "source_excerpt": "T"}])
                t_tbl = _q(side_effect=exc_or_empty if isinstance(exc_or_empty, Exception) else None)
                if not isinstance(exc_or_empty, Exception):
                    t_tbl.insert.return_value.execute.return_value = exc_or_empty
                db.table.side_effect = lambda n, e=ei_ok, t=t_tbl: e if n == "extracted_items" else t
                with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                     patch("app.api.review.get_supabase_client", return_value=db):
                    assert client.post(f"/api/meetings/{mid}/approve", json={"items": [{"id": item_id}]}).status_code == code

            ei_ok = _q([{"id": item_id, "type": "action", "task": "T", "owner_user_id": str(uid), "review_status": "needs_review", "source_excerpt": "T"}])
            t_ok = _q([{"id": str(uuid4())}])
            ta_err = _q(side_effect=RuntimeError("ta fail"))
            db.table.side_effect = lambda n: (
                ei_ok if n == "extracted_items"
                else (t_ok if n == "tasks" else (ta_err if n == "task_assignees" else _q([{"user_id": str(uid)}])))
            )
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/approve", json={"items": [{"id": item_id}]}).status_code == 500

            # 6. Full agent item + depends_on resolution (topological order + external prereq check) + Slack outbox
            id1, id2 = str(uuid4()), str(uuid4())
            tid1, tid2 = str(uuid4()), str(uuid4())
            ei_batch = _q([
                {"id": id1, "type": "action", "task": "T1", "review_status": "needs_review", "source_excerpt": "T1"},
                {"id": id2, "type": "action", "task": "T2", "review_status": "needs_review", "source_excerpt": "T2", "rejection_reason": f"depends_on:{id1}"},
            ])
            t_batch = MagicMock()
            for m in ("select", "eq", "in_", "or_", "limit", "insert", "update"):
                getattr(t_batch, m).return_value = t_batch
            t_batch.execute.side_effect = [
                MagicMock(data=[{"id": tid1}]),   # insert 1
                MagicMock(data=[{"id": tid2}]),   # insert 2 (with blocked_by=tid1 inline)
                MagicMock(data=[]),               # agent queued update
            ]
            db.table.side_effect = lambda n: ei_batch if n == "extracted_items" else t_batch
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db), \
                 patch("app.api.review.github.repository_context", return_value={"id": 77, "repo_full_name": "o/r"}), \
                 patch("app.api.task_agent.start_automatic_agent_task"), \
                 patch("app.api.review.workspace_has_active_slack", return_value=True), \
                 patch("app.api.review.emit_meeting_approved"), \
                 patch("app.api.review.process_slack_outbox"):
                resp = client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [
                        {"id": id1, "execution_type": "agent", "github_repository_id": 77, "priority": "high", "deadline_date": None},
                        {"id": id2},
                    ]
                })
                assert resp.status_code == 200
                assert resp.json()["approved"] == 2

            # External prereq lookup (found by id on first query, found by extracted_item_id on second, missing -> 409)
            ei_ext = _q([{"id": id1, "type": "action", "task": "T1", "review_status": "needs_review", "source_excerpt": "T1"}])
            t_ext = MagicMock()
            for m in ("select", "eq", "in_", "or_", "limit", "insert", "update"):
                getattr(t_ext, m).return_value = t_ext
            ext_task_id = str(uuid4())
            t_ext.execute.side_effect = [
                MagicMock(data=[{"id": ext_task_id, "extracted_item_id": None, "meeting_id": str(mid), "status": "todo"}]),  # lookup by id
                MagicMock(data=[]),  # lookup by extracted_item_id
                MagicMock(data=[{"id": tid1}]),  # task insert
            ]
            db.table.side_effect = lambda n: ei_ext if n == "extracted_items" else t_ext
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db), \
                 patch("app.api.review.workspace_has_active_slack", return_value=False):
                assert client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [{"id": id1, "blocked_by_id": ext_task_id}]
                }).status_code == 200

            ext_item_id = str(uuid4())
            t_ext.execute.side_effect = [
                MagicMock(data=[]),  # id lookup empty
                MagicMock(data=[{"id": tid2, "extracted_item_id": ext_item_id, "meeting_id": str(mid), "status": "done"}]),
                MagicMock(data=[{"id": tid1}]),
            ]
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db), \
                 patch("app.api.review.workspace_has_active_slack", return_value=False):
                assert client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [{"id": id1, "blocked_by_id": ext_item_id}]
                }).status_code == 200

            t_ext.execute.side_effect = [MagicMock(data=[]), MagicMock(data=[])]
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [{"id": id1, "blocked_by_id": str(uuid4())}]
                }).status_code == 409
        finally:
            app.dependency_overrides.clear()

    def test_reject_and_refine_error_branches(self):
        wid, mid, uid = uuid4(), uuid4(), uuid4()
        user = CurrentUser(id=uid, email="admin@e.com")
        meeting_ok = {"id": str(mid), "workspace_id": str(wid), "timezone": "UTC", "ai_processing": True}
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            # Reject: missing item -> 409; already approved -> 409; DB update err -> 500
            db = MagicMock()
            db.table.return_value = _q([])
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/reject", json={"item_ids": [str(uuid4())]}).status_code == 409

            iid = str(uuid4())
            db.table.return_value = _q([{"id": iid, "review_status": "approved"}])
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/reject", json={"item_ids": [iid]}).status_code == 409

            ei_rej = MagicMock()
            for m in ("select", "eq", "in_", "update"):
                getattr(ei_rej, m).return_value = ei_rej
            ei_rej.execute.side_effect = [MagicMock(data=[{"id": iid, "review_status": "needs_review"}]), RuntimeError("db err")]
            db.table.return_value = ei_rej
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db):
                assert client.post(f"/api/meetings/{mid}/reject", json={"item_ids": [iid]}).status_code == 500

            # Refine: ai_processing=False -> 409; llm not configured -> 503; ValueError -> 404; Exception -> 500
            with patch("app.api.review.require_meeting_role", return_value={**meeting_ok, "ai_processing": False}):
                assert client.post(f"/api/meetings/{mid}/refine", json={"feedback": "fix this"}).status_code == 409

            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.llm_is_configured", return_value=False):
                assert client.post(f"/api/meetings/{mid}/refine", json={"feedback": "fix this"}).status_code == 503

            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.llm_is_configured", return_value=True), \
                 patch("app.api.review.run_refinement", side_effect=ValueError("missing")):
                assert client.post(f"/api/meetings/{mid}/refine", json={"feedback": "fix this"}).status_code == 404

            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.llm_is_configured", return_value=True), \
                 patch("app.api.review.run_refinement", side_effect=RuntimeError("boom")):
                assert client.post(f"/api/meetings/{mid}/refine", json={"feedback": "fix this"}).status_code == 500

            # Approve agent item without github_repository_id -> covers review.py 213->216
            ei_id = str(uuid4())
            tk_id = str(uuid4())
            cand_row = {"id": ei_id, "meeting_id": str(mid), "workspace_id": str(wid), "review_status": "needs_review", "title": "Docs AI", "description": None, "deadline_at": None, "priority": "normal", "owner_user_id": None, "owner_name": None, "source_excerpt": "Handle docs"}
            db.table.side_effect = lambda n: (
                _q([cand_row]) if n == "extracted_items"
                else (_q([{"id": tk_id, "workspace_id": str(wid), "meeting_id": str(mid), "title": "Docs AI", "source_excerpt": "Handle docs", "created_by": str(uid), "created_at": "2026-12-01"}]) if n == "tasks" else _q([]))
            )
            with patch("app.api.review.require_meeting_role", return_value=meeting_ok), \
                 patch("app.api.review.get_supabase_client", return_value=db), \
                 patch("app.api.task_agent.start_automatic_agent_task"):
                assert client.post(f"/api/meetings/{mid}/approve", json={
                    "items": [{"id": ei_id, "execution_type": "agent", "github_repository_id": None}]
                }).status_code == 200
        finally:
            app.dependency_overrides.clear()
