import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError
from sqlite_supabase import SQLiteSupabase, _Query
from supabase_auth.errors import AuthApiError

import app.core.supabase as supabase_module
from app.services import task_submissions
from main import app


class SubmissionQuery(_Query):
    def eq(self, column, value):
        if self.table == "task_assignees" and column == "tasks.meeting_id":
            return self._filter("task_id IN (SELECT id FROM tasks WHERE meeting_id = ?)", value)
        return super().eq(column, value)

    @property
    def not_(self):
        return SimpleNamespace(is_=lambda column, _: self._filter(f"{column} IS NOT NULL"))

    def lt(self, column, value):
        return self._filter(f"{column} < ?", value)

    def range(self, start, end):
        self.tail += f" LIMIT {end - start + 1} OFFSET {start}"
        return self

    def order(self, col, desc=False):
        self.tail += f"{', ' if self.tail else ' ORDER BY '}{col}{' DESC' if desc else ''}"
        return self

    def upsert(self, row, **_kwargs):
        self.op, self.payload = "reserve", row
        return self

    def execute(self):
        if self.op == "reserve":
            serialized = {**self.payload}
            for key in ("attachments", "retained_attachment_ids"):
                if key in serialized:
                    serialized[key] = json.dumps(serialized[key])
            columns = ", ".join(serialized)
            marks = ", ".join("?" for _ in serialized)
            result = SimpleNamespace(data=self.db.run([
                (f"INSERT OR IGNORE INTO {self.table} ({columns}) VALUES ({marks}) RETURNING *",
                 list(serialized.values())),
            ]))
        else:
            result = super().execute()
        if self.table == "task_submissions":
            for row in result.data:
                row["attachments"] = json.loads(row["attachments"])
                row["retained_attachment_ids"] = json.loads(row["retained_attachment_ids"])
        return result


class SubmissionDatabase(SQLiteSupabase):
    def __init__(self):
        super().__init__()
        self.conn.executescript("""
            create table task_submissions(
              id text primary key, task_id text, submitted_by text, link_url text, attachments text,
              is_current integer default 0, replaces_submission_id text, retained_attachment_ids text default '[]',
              created_at text default (strftime('%Y-%m-%dT%H:%M:%S+00:00','now')), submitted_at text,
              email_attempts integer default 0, email_sent_at text,
              email_next_attempt_at text default (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))
            );
            create table task_work_done(task_id text, user_id text, primary key(task_id, user_id));
            create table task_submission_file_cleanup(path text, remove_after text);
        """)
        self.bucket = SimpleNamespace(
            create_signed_upload_url=lambda path: {"token": f"upload:{path}"},
            create_signed_url=lambda path, expires, options: {"signedURL": f"https://storage.example/{path}"},
        )
        self.storage = SimpleNamespace(from_=lambda name: self.bucket)
        self.uploaded = {}

    def table(self, name):
        return SubmissionQuery(self, name)

    def rpc(self, name, params):
        def execute():
            rows = self.table("task_submissions").eq("id", params["p_submission_id"]).execute().data
            row = rows[0] if rows else None
            if not row or (name == "finalize_task_submission" and (
                row["submitted_by"] != params["p_actor_id"] or row["task_id"] != params["p_task_id"]
            )):
                raise APIError({"code": "P0002", "message": "Submission not found."})
            missing = [f["path"] for f in row["attachments"] if self.uploaded.get(f["path"]) != f["size_bytes"]]
            if name == "get_task_submission_missing_uploads":
                return SimpleNamespace(data=missing)
            if row["submitted_at"]:
                return SimpleNamespace(data=False)
            if missing:
                raise APIError({"code": "22023", "message": "One or more files have not finished uploading."})
            previous = self.table("task_submissions").eq("task_id", row["task_id"]).eq(
                "submitted_by", row["submitted_by"]
            ).eq("is_current", True).execute().data
            if (previous[0]["id"] if previous else None) != row["replaces_submission_id"]:
                raise APIError({"code": "22023", "message": "There is a newer submission."})
            retained = [
                file for file in (previous[0]["attachments"] if previous else [])
                if file["id"] in row["retained_attachment_ids"]
            ]
            if previous:
                self.table("task_submissions").delete().eq("id", previous[0]["id"]).execute()
            now = datetime.now(UTC).isoformat()
            self.table("task_submissions").update({
                "submitted_at": now, "email_next_attempt_at": now, "is_current": True,
                "attachments": json.dumps(retained + row["attachments"]),
            }).eq("id", row["id"]).execute()
            return SimpleNamespace(data=True)

        return SimpleNamespace(execute=execute)


@pytest.fixture
def scenario(monkeypatch):
    db = SubmissionDatabase()
    monkeypatch.setattr(supabase_module, "db", db)
    client = TestClient(app)
    workspace, meeting, task, owner, manager, alice, bob, stranger = [str(uuid4()) for _ in range(8)]
    users = [
        (owner, "Owner", "owner"), (manager, "Manager", "organiser"), (alice, "Alice", "member"),
        (bob, "Bob", "member"), (stranger, "Stranger", "member"),
    ]
    db.table("profiles").insert([
        {"id": user, "display_name": name, "email": f"{name.lower()}@example.com"} for user, name, role in users
    ]).execute()
    db.table("workspaces").insert({"id": workspace, "name": "Test", "created_by": owner}).execute()
    db.table("workspace_members").insert([
        {"workspace_id": workspace, "user_id": user, "role": role} for user, name, role in users
    ]).execute()
    db.table("meetings").insert({
        "id": meeting, "workspace_id": workspace, "title": "Sprint", "organiser_id": owner,
        "starts_at": "2026-10-05T10:00:00+05:30",
    }).execute()
    db.table("tasks").insert({
        "id": task, "workspace_id": workspace, "meeting_id": meeting, "title": "Release notes <v2>",
        "source_excerpt": "Write release notes", "created_by": manager,
    }).execute()
    db.table("task_assignees").insert([
        {"task_id": task, "user_id": alice, "is_primary": True}, {"task_id": task, "user_id": bob},
    ]).execute()
    messages = []
    monkeypatch.setattr(task_submissions.email, "send_email", lambda **kwargs: messages.append(kwargs))

    def call(method, user, suffix="", **kwargs):
        return client.request(
            method, f"/api/workspaces/{workspace}/tasks/{task}/submissions{suffix}",
            headers={"Authorization": f"Bearer {user}"}, **kwargs,
        )

    return SimpleNamespace(
        db=db, call=call, messages=messages, manager=manager, owner=owner, alice=alice,
        bob=bob, stranger=stranger, meeting=meeting, task=task,
    )


def test_submission_file_and_link_stay_private_until_finalized(scenario):
    s = scenario
    original = s.call("GET", s.manager).json()
    assert original == {
        "can_submit": False, "can_review": True, "items": [], "has_more": False,
        "my_submission": None, "marked_done": False, "done_without_files": [],
    }
    payload = {
        "id": str(uuid4()), "link": "https://example.org/work",
        "files": [{"name": "work.pdf", "size_bytes": 320}],
    }
    assert s.call("POST", s.stranger, json=payload).status_code == 403
    started = s.call("POST", s.alice, json=payload)
    assert started.status_code == 200, started.text
    uploads = started.json()["uploads"]
    assert len(uploads) == 1 and uploads[0]["index"] == 0
    [reserved] = s.db.table("task_submissions").execute().data
    [file] = reserved["attachments"]
    item = f"/{payload['id']}"
    download = f"{item}/files/{file['id']}"
    assert s.call("GET", s.manager, download).status_code == 404
    assert s.call("GET", s.owner).json()["items"] == []
    assert s.call("PATCH", s.alice, item).status_code == 409
    assert s.messages == []

    s.db.uploaded[uploads[0]["path"]] = 320
    assert s.call("POST", s.alice, json=payload).json()["uploads"] == []
    assert s.call("PATCH", s.bob, item).status_code == 404
    saved = s.call("PATCH", s.alice, item)
    assert saved.status_code == 204, saved.text
    assert s.call("PATCH", s.alice, item).status_code == 204
    assert len(s.messages) == 1
    assert s.messages[0]["to"] == "manager@example.com"
    assert f"/meetings/{s.meeting}?tab=tasks&submission_task={s.task}" in s.messages[0]["text_body"]
    assert "&lt;v2&gt;" in s.messages[0]["html_body"]

    manager_items = s.call("GET", s.manager).json()["items"]
    assert manager_items[0]["submitter_name"] == "Alice"
    assert manager_items[0]["link_url"] == payload["link"]
    assert manager_items[0]["attachments"] == [{"id": file["id"], "name": "work.pdf", "size_bytes": 320}]
    assert s.call("GET", s.alice).json()["items"] == manager_items
    assert s.call("GET", s.bob).json()["items"] == []
    assert s.call("GET", s.bob, download).status_code == 404
    response = s.call("GET", s.owner, download)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["url"].startswith("https://storage.example/")


@pytest.mark.parametrize("values", [
    {},
    {"link": "javascript:alert(1)"},
    {"link": "https://person:password@example.org/"},
    {"files": [{"name": "large.mp4", "size_bytes": 25 * 1024 * 1024 + 1}]},
    {"files": [{"name": f"{index}.mp4", "size_bytes": 20 * 1024 * 1024} for index in range(3)]},
])
def test_invalid_submission_is_rejected(scenario, values):
    response = scenario.call("POST", scenario.alice, json={"id": str(uuid4()), **values})
    assert response.status_code == 422


def test_link_submission_survives_email_failure_and_is_retried(scenario, monkeypatch):
    s = scenario
    submission_id = str(uuid4())
    response = s.call("POST", s.alice, json={"id": submission_id, "link": "https://example.org/"})
    assert response.json() == {"uploads": [], "submitted": False}

    def fail(**_kwargs):
        raise RuntimeError("Provider unavailable")

    monkeypatch.setattr(task_submissions.email, "send_email", fail)
    assert s.call("PATCH", s.alice, f"/{submission_id}").status_code == 204
    assert len(s.call("GET", s.manager).json()["items"]) == 1
    s.db.table("task_submissions").update({"email_next_attempt_at": "2000-01-01T00:00:00+00:00"}).eq(
        "id", submission_id
    ).execute()

    monkeypatch.setattr(task_submissions.email, "send_email", lambda **kwargs: s.messages.append(kwargs))
    assert task_submissions.process_task_submissions(s.db) == 1
    assert task_submissions.process_task_submissions(s.db) == 0
    assert len(s.messages) == 1


def test_private_meeting_notifies_a_manager_who_can_review(scenario):
    s = scenario
    s.db.table("meetings").update({"visibility": "private"}).eq("id", s.meeting).execute()
    submission_id = str(uuid4())
    assert s.call("POST", s.alice, json={"id": submission_id, "link": "https://example.org/"}).status_code == 200
    assert s.call("PATCH", s.alice, f"/{submission_id}").status_code == 204
    assert s.call("GET", s.manager).status_code == 404
    assert len(s.call("GET", s.owner).json()["items"]) == 1
    assert [message["to"] for message in s.messages] == ["owner@example.com"]


def test_edit_replaces_current_work_and_keeps_selected_attachments(scenario):
    s = scenario
    first = str(uuid4())
    initial = {"id": first, "files": [{"name": "proof.pdf", "size_bytes": 25}]}
    uploads = s.call("POST", s.alice, json=initial).json()["uploads"]
    s.db.uploaded[uploads[0]["path"]] = 25
    assert s.call("PATCH", s.alice, f"/{first}").status_code == 204
    [attachment] = s.call("GET", s.alice).json()["my_submission"]["attachments"]

    fresh = {"id": str(uuid4()), "link": "https://example.com/updated"}
    assert s.call("POST", s.alice, json=fresh).status_code == 409
    edit = {**fresh, "replaces_submission_id": first, "retain_attachment_ids": [attachment["id"]]}
    assert s.call("POST", s.bob, json=edit).status_code == 409
    assert s.call("POST", s.alice, json=edit).json() == {"submitted": False, "uploads": []}
    assert s.call("GET", s.manager).json()["items"][0]["id"] == first

    assert s.call("PATCH", s.alice, f"/{fresh['id']}").status_code == 204
    assert s.call("POST", s.alice, json=edit).json() == {"submitted": True, "uploads": []}
    [current] = s.call("GET", s.manager).json()["items"]
    assert current["id"] == fresh["id"]
    assert current["link_url"] == fresh["link"]
    assert current["attachments"] == [attachment]
    assert len(s.messages) == 2


def test_done_toggle_without_files_shows_manager_the_status(scenario):
    s = scenario
    assert s.call("PUT", s.stranger, "/mark-done", json={"done": True}).status_code == 403
    assert s.call("PUT", s.alice, "/mark-done", json={"done": True}).status_code == 204
    assert s.call("PUT", s.alice, "/mark-done", json={"done": True}).status_code == 204
    assert s.call("GET", s.manager).json()["done_without_files"] == ["Alice"]
    assert s.call("GET", s.alice).json()["marked_done"] is True
    assert s.call("GET", s.bob).json()["done_without_files"] == []
    assert s.call("PUT", s.alice, "/mark-done", json={"done": False}).status_code == 204
    assert s.call("GET", s.manager).json()["done_without_files"] == []
    assert s.call("GET", s.alice).json()["marked_done"] is False


@pytest.mark.parametrize(("auth_error", "expected"), [
    (AuthApiError("JWT expired", 401, "bad_jwt"), 401),
    (AuthApiError("Rate limited", 429, None), 503),
    (TimeoutError("Auth backend times out"), 503),
])
def test_manager_auth_errors_distinguish_expiry_from_provider_failure(scenario, monkeypatch, auth_error, expected):
    def fail(_token):
        raise auth_error

    monkeypatch.setattr(scenario.db.auth, "get_user", fail)
    response = scenario.call("GET", scenario.manager)
    assert response.status_code == expected
