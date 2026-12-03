"""Unit and API tests for Part 4: Real-time & Persistent @Mention Notifications."""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient

from app.api.chat import extract_mentioned_user_ids
from app.core.deps import CurrentUser, get_current_user
from main import app

client = TestClient(app)


class _InMemoryTable:
    def __init__(self, name: str, rows: list[dict]):
        self.name = name
        self.rows = rows
        self._filters: list[tuple[str, str, object]] = []
        self._updates: dict | None = None
        self._limit: int | None = None
        self._desc: bool = False
        self._order_col: str | None = None

    def select(self, _cols: str = "*"):
        self._filters = []
        self._updates = None
        self._limit = None
        self._order_col = None
        return self

    def update(self, patch_data: dict):
        self._filters = []
        self._updates = dict(patch_data)
        self._limit = None
        return self

    def eq(self, col: str, val: object):
        self._filters.append(("eq", col, str(val)))
        return self

    def is_(self, col: str, val: object):
        self._filters.append(("is", col, val))
        return self

    def in_(self, col: str, vals: list):
        self._filters.append(("in", col, [str(v) for v in vals]))
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._desc = desc
        return self

    def limit(self, num: int):
        self._limit = num
        return self

    def insert(self, payload: dict | list[dict]):
        new_items = payload if isinstance(payload, list) else [payload]
        created: list[dict] = []
        for item in new_items:
            row = dict(item)
            if "id" not in row:
                row["id"] = str(uuid4())
            if "created_at" not in row:
                row["created_at"] = "2026-12-02T12:00:00Z"
            if self.name == "notifications" and row.get("idempotency_key"):
                if any(
                    existing.get("idempotency_key") == row["idempotency_key"]
                    for existing in self.rows
                ):
                    raise Exception("duplicate key value violates unique constraint (23505)")
            self.rows.append(row)
            created.append(row)
        mock_res = MagicMock()
        mock_res.data = created
        builder = MagicMock()
        builder.execute = MagicMock(return_value=mock_res)
        return builder

    def _matches(self, row: dict) -> bool:
        for op, col, val in self._filters:
            rv = row.get(col)
            if op == "eq" and str(rv) != val:
                return False
            if op == "is" and val == "null" and rv is not None:
                return False
            if op == "in" and str(rv) not in val:  # type: ignore[operator]
                return False
        return True

    def execute(self):
        if self._updates is not None:
            updated = []
            for row in self.rows:
                if self._matches(row):
                    row.update(self._updates)
                    updated.append(dict(row))
            res = MagicMock()
            res.data = updated
            return res

        filtered = [dict(r) for r in self.rows if self._matches(r)]
        if self._order_col:
            filtered.sort(key=lambda r: str(r.get(self._order_col) or ""), reverse=self._desc)
        if self._limit is not None:
            filtered = filtered[: self._limit]
        res = MagicMock()
        res.data = filtered
        return res


class _FakeDB:
    def __init__(self, tables: dict[str, list[dict]]):
        self.tables = tables

    def table(self, name: str):
        return _InMemoryTable(name, self.tables.setdefault(name, []))


def _make_user(uid: str, email: str = "u@team.io") -> CurrentUser:
    return CurrentUser(id=UUID(uid), email=email, raw_claims={"sub": uid})


@contextmanager
def _patch_db(fake_db: _FakeDB):
    with (
        patch("app.api.chat.get_supabase_client", return_value=fake_db),
        patch("app.core.deps.get_supabase_client", return_value=fake_db),
    ):
        yield


def test_extract_mentioned_user_ids_accuracy_and_boundaries():
    krishna_id = str(uuid4())
    manali_id = str(uuid4())
    ananya_id = str(uuid4())
    rohan_id = str(uuid4())

    members = [
        {"id": krishna_id, "display_name": "Krishna Patel", "email": "krishna@team.io"},
        {"id": manali_id, "display_name": "Manali Malani", "email": "manali.m@team.io"},
        {"id": ananya_id, "display_name": "Ananya Rao", "email": "ananya@team.io"},
        {"id": rohan_id, "display_name": "Rohan Dev", "email": "rohan@team.io"},
    ]

    # Single @Manali mention resolves Manali's user ID
    assert extract_mentioned_user_ids("Hey @Manali check this PR", members, krishna_id) == [manali_id]

    # Multiple mentions resolve all mentioned users once, excluding self (@Krishna)
    multi = extract_mentioned_user_ids(
        f"@Krishna @Manali and @[Ananya Rao] please review <@{rohan_id}> & ping @Manali again",
        members,
        krishna_id,
    )
    assert set(multi) == {manali_id, ananya_id, rohan_id}
    assert len(multi) == 3

    # Email addresses and partial substrings (@Man) must NEVER trigger false mentions
    assert (
        extract_mentioned_user_ids(
            "Email test@manali.com or say hi to @Man about sprint", members, krishna_id
        )
        == []
    )


def test_create_mention_notifications_persists_idempotently_and_excludes_self():
    ws_id = str(uuid4())
    conv_id = str(uuid4())
    msg_id = str(uuid4())
    krishna_id = str(uuid4())
    manali_id = str(uuid4())
    ananya_id = str(uuid4())

    tables = {
        "conversations": [
            {"id": conv_id, "workspace_id": ws_id, "type": "channel", "name": "general", "is_private": False}
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": krishna_id, "role": "admin"},
            {"workspace_id": ws_id, "user_id": manali_id, "role": "member"},
            {"workspace_id": ws_id, "user_id": ananya_id, "role": "member"},
        ],
        "conversation_members": [
            {"conversation_id": conv_id, "user_id": krishna_id},
        ],
        "profiles": [
            {"id": krishna_id, "display_name": "Krishna", "email": "krishna@team.io", "avatar_url": None},
            {"id": manali_id, "display_name": "Manali", "email": "manali@team.io", "avatar_url": None},
            {"id": ananya_id, "display_name": "Ananya", "email": "ananya@team.io", "avatar_url": None},
        ],
        "messages": [
            {
                "id": msg_id,
                "workspace_id": ws_id,
                "conversation_id": conv_id,
                "sender_id": krishna_id,
                "content": "Hey @Manali @Krishna and @Ananya check #general!",
                "is_sticker": False,
                "deleted_at": None,
            }
        ],
        "notifications": [],
    }
    fake_db = _FakeDB(tables)

    app.dependency_overrides[get_current_user] = lambda: _make_user(krishna_id, "krishna@team.io")
    try:
        with _patch_db(fake_db):
            # 1st call persists notifications for Manali & Ananya (NOT Krishna)
            r1 = client.post(f"/api/chat/messages/{msg_id}/mentions")
            assert r1.status_code == 200
            body1 = r1.json()
            assert set(body1["notified_user_ids"]) == {manali_id, ananya_id}
            assert len(tables["notifications"]) == 2
            for row in tables["notifications"]:
                assert row["event_type"] == "chat_mention"
                assert row["title"] == "Krishna mentioned you in #general"
                assert row["idempotency_key"] == f"chat_mention:{msg_id}:{row['user_id']}"

            # 2nd retry call must NOT create duplicate notifications
            r2 = client.post(f"/api/chat/messages/{msg_id}/mentions")
            assert r2.status_code == 200
            assert len(tables["notifications"]) == 2
    finally:
        app.dependency_overrides.clear()


def test_private_channel_and_workspace_permission_isolation():
    ws1_id = str(uuid4())
    ws2_id = str(uuid4())
    priv_conv_id = str(uuid4())
    msg_id = str(uuid4())
    krishna_id = str(uuid4())
    manali_id = str(uuid4())
    outsider_in_ws_id = str(uuid4())
    other_ws_user_id = str(uuid4())

    tables = {
        "conversations": [
            {"id": priv_conv_id, "workspace_id": ws1_id, "type": "channel", "name": "exec", "is_private": True}
        ],
        "workspace_members": [
            {"workspace_id": ws1_id, "user_id": krishna_id, "role": "admin"},
            {"workspace_id": ws1_id, "user_id": manali_id, "role": "member"},
            {"workspace_id": ws1_id, "user_id": outsider_in_ws_id, "role": "member"},
            {"workspace_id": ws2_id, "user_id": other_ws_user_id, "role": "member"},
        ],
        "conversation_members": [
            {"conversation_id": priv_conv_id, "user_id": krishna_id},
            {"conversation_id": priv_conv_id, "user_id": manali_id},
            # Note: outsider_in_ws_id is in ws1, NOT a member of private channel #exec
        ],
        "profiles": [
            {"id": krishna_id, "display_name": "Krishna", "email": "k@team.io"},
            {"id": manali_id, "display_name": "Manali", "email": "m@team.io"},
            {"id": outsider_in_ws_id, "display_name": "Outsider", "email": "o@team.io"},
            {"id": other_ws_user_id, "display_name": "OtherWs", "email": "x@other.io"},
        ],
        "messages": [
            {
                "id": msg_id,
                "workspace_id": ws1_id,
                "conversation_id": priv_conv_id,
                "sender_id": krishna_id,
                "content": "Sync @Manali @Outsider @OtherWs",
                "is_sticker": False,
                "deleted_at": None,
            }
        ],
        "notifications": [],
    }
    fake_db = _FakeDB(tables)

    app.dependency_overrides[get_current_user] = lambda: _make_user(krishna_id)
    try:
        with _patch_db(fake_db):
            resp = client.post(f"/api/chat/messages/{msg_id}/mentions")
            assert resp.status_code == 200
            # ONLY Manali receives a notification; non-channel member Outsider & other workspace OtherWs are excluded
            assert resp.json()["notified_user_ids"] == [manali_id]
            assert len(tables["notifications"]) == 1
    finally:
        app.dependency_overrides.clear()


def test_one_to_one_dm_vs_group_dm_mentions_and_offline_read_flow():
    ws_id = str(uuid4())
    dm_1on1_id = str(uuid4())
    group_dm_id = str(uuid4())
    msg_1on1_id = str(uuid4())
    msg_group_id = str(uuid4())
    krishna_id = str(uuid4())
    manali_id = str(uuid4())
    ananya_id = str(uuid4())

    tables = {
        "conversations": [
            {
                "id": dm_1on1_id,
                "workspace_id": ws_id,
                "type": "dm",
                "name": f"dm:{krishna_id}:{manali_id}",
                "is_private": True,
            },
            {
                "id": group_dm_id,
                "workspace_id": ws_id,
                "type": "dm",
                "name": "gdm:abc123",
                "topic": "Release Squad",
                "is_private": True,
            },
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": krishna_id, "role": "owner"},
            {"workspace_id": ws_id, "user_id": manali_id, "role": "member"},
            {"workspace_id": ws_id, "user_id": ananya_id, "role": "member"},
        ],
        "conversation_members": [
            {"conversation_id": dm_1on1_id, "user_id": krishna_id},
            {"conversation_id": dm_1on1_id, "user_id": manali_id},
            {"conversation_id": group_dm_id, "user_id": krishna_id},
            {"conversation_id": group_dm_id, "user_id": manali_id},
            {"conversation_id": group_dm_id, "user_id": ananya_id},
        ],
        "profiles": [
            {"id": krishna_id, "display_name": "Krishna", "email": "k@team.io"},
            {"id": manali_id, "display_name": "Manali", "email": "m@team.io"},
            {"id": ananya_id, "display_name": "Ananya", "email": "a@team.io"},
        ],
        "messages": [
            {
                "id": msg_1on1_id,
                "workspace_id": ws_id,
                "conversation_id": dm_1on1_id,
                "sender_id": krishna_id,
                "content": "Hey @Manali quick ping",
                "is_sticker": False,
                "deleted_at": None,
            },
            {
                "id": msg_group_id,
                "workspace_id": ws_id,
                "conversation_id": group_dm_id,
                "sender_id": krishna_id,
                "content": "Hey @Manali ready to ship?",
                "is_sticker": False,
                "deleted_at": None,
            },
        ],
        "notifications": [],
    }
    fake_db = _FakeDB(tables)

    # 1. Sender triggers mentions
    app.dependency_overrides[get_current_user] = lambda: _make_user(krishna_id)
    try:
        with _patch_db(fake_db):
            dm_resp = client.post(f"/api/chat/messages/{msg_1on1_id}/mentions")
            assert dm_resp.status_code == 200
            assert dm_resp.json()["notified_user_ids"] == []

            grp_resp = client.post(f"/api/chat/messages/{msg_group_id}/mentions")
            assert grp_resp.status_code == 200
            assert grp_resp.json()["notified_user_ids"] == [manali_id]
            assert tables["notifications"][0]["title"] == "Krishna mentioned you in Release Squad"
    finally:
        app.dependency_overrides.clear()

    # 2. Offline recipient (Manali) returns and lists unread notifications, then marks read
    app.dependency_overrides[get_current_user] = lambda: _make_user(manali_id)
    try:
        with _patch_db(fake_db):
            list_resp = client.get(f"/api/chat/notifications?workspace_id={ws_id}&unread_only=true")
            assert list_resp.status_code == 200
            items = list_resp.json()
            assert len(items) == 1
            notif_id = items[0]["id"]
            assert items[0]["message_id"] == msg_group_id
            assert items[0]["conversation_id"] == group_dm_id
            assert items[0]["is_read"] is False

            read_resp = client.patch(f"/api/chat/notifications/{notif_id}/read")
            assert read_resp.status_code == 200
            unread_after = client.get(f"/api/chat/notifications?workspace_id={ws_id}&unread_only=true")
            assert unread_after.json() == []
    finally:
        app.dependency_overrides.clear()

    # 3. Another user cannot read or mark Manali's notification
    app.dependency_overrides[get_current_user] = lambda: _make_user(ananya_id)
    try:
        with _patch_db(fake_db):
            forbidden_mark = client.patch(f"/api/chat/notifications/{notif_id}/read")
            assert forbidden_mark.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_trigger_api_race_condition_recovers_on_23505_without_duplicates():
    """Simulates the SQL trigger inserting the row between FastAPI's pre-check SELECT and INSERT."""
    ws_id = str(uuid4())
    conv_id = str(uuid4())
    msg_id = str(uuid4())
    krishna_id = str(uuid4())
    manali_id = str(uuid4())

    trigger_row = {
        "id": str(uuid4()),
        "user_id": manali_id,
        "workspace_id": ws_id,
        "conversation_id": conv_id,
        "message_id": msg_id,
        "sender_id": krishna_id,
        "channel": "in_app",
        "event_type": "chat_mention",
        "status": "sent",
        "title": "Krishna mentioned you in #general",
        "body": "Hey @Manali check race condition",
        "sent_at": "2026-12-02T12:00:00Z",
        "read_at": None,
        "created_at": "2026-12-02T12:00:00Z",
        "idempotency_key": f"chat_mention:{msg_id}:{manali_id}",
    }

    tables = {
        "conversations": [
            {"id": conv_id, "workspace_id": ws_id, "type": "channel", "name": "general", "is_private": False}
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": krishna_id, "role": "admin"},
            {"workspace_id": ws_id, "user_id": manali_id, "role": "member"},
        ],
        "conversation_members": [{"conversation_id": conv_id, "user_id": krishna_id}],
        "profiles": [
            {"id": krishna_id, "display_name": "Krishna", "email": "k@team.io"},
            {"id": manali_id, "display_name": "Manali", "email": "m@team.io"},
        ],
        "messages": [
            {
                "id": msg_id,
                "workspace_id": ws_id,
                "conversation_id": conv_id,
                "sender_id": krishna_id,
                "content": "Hey @Manali check race condition",
                "is_sticker": False,
                "deleted_at": None,
            }
        ],
        "notifications": [],
    }
    fake_db = _FakeDB(tables)

    # Intercept notifications table: first SELECT returns empty (before trigger commits),
    # then trigger inserts the row right before FastAPI executes INSERT -> triggers 23505!
    original_table = fake_db.table
    select_calls = {"count": 0}

    class _RacingNotificationsTable(_InMemoryTable):
        def execute(self):
            if self._updates is None and any(col == "idempotency_key" for _, col, _ in self._filters):
                select_calls["count"] += 1
                if select_calls["count"] == 1:
                    # Simulate trigger not visible yet during pre-check, then lands before insert!
                    self.rows.append(dict(trigger_row))
                    res = MagicMock()
                    res.data = []
                    return res
            return super().execute()

    def racing_table(name: str):
        if name == "notifications":
            return _RacingNotificationsTable("notifications", tables["notifications"])
        return original_table(name)

    fake_db.table = racing_table  # type: ignore[method-assign]

    app.dependency_overrides[get_current_user] = lambda: _make_user(krishna_id)
    try:
        with _patch_db(fake_db):
            resp = client.post(f"/api/chat/messages/{msg_id}/mentions")
            assert resp.status_code == 200
            body = resp.json()
            assert body["notified_user_ids"] == [manali_id]
            assert len(body["notifications"]) == 1
            assert body["notifications"][0]["id"] == trigger_row["id"]
            assert len(tables["notifications"]) == 1
    finally:
        app.dependency_overrides.clear()


def test_persistence_failure_returns_500_and_supports_idempotent_retry():
    ws_id = str(uuid4())
    conv_id = str(uuid4())
    msg_id = str(uuid4())
    krishna_id = str(uuid4())
    manali_id = str(uuid4())
    ananya_id = str(uuid4())

    tables = {
        "conversations": [
            {"id": conv_id, "workspace_id": ws_id, "type": "channel", "name": "general", "is_private": False}
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": krishna_id, "role": "admin"},
            {"workspace_id": ws_id, "user_id": manali_id, "role": "member"},
            {"workspace_id": ws_id, "user_id": ananya_id, "role": "member"},
        ],
        "conversation_members": [{"conversation_id": conv_id, "user_id": krishna_id}],
        "profiles": [
            {"id": krishna_id, "display_name": "Krishna", "email": "k@team.io"},
            {"id": manali_id, "display_name": "Manali", "email": "m@team.io"},
            {"id": ananya_id, "display_name": "Ananya", "email": "a@team.io"},
        ],
        "messages": [
            {
                "id": msg_id,
                "workspace_id": ws_id,
                "conversation_id": conv_id,
                "sender_id": krishna_id,
                "content": "Ping @Manali and @Ananya",
                "is_sticker": False,
                "deleted_at": None,
            }
        ],
        "notifications": [],
    }
    fake_db = _FakeDB(tables)
    original_table = fake_db.table
    fail_second_insert = {"active": True, "calls": 0}

    class _PartiallyFailingNotificationsTable(_InMemoryTable):
        def insert(self, payload):
            if fail_second_insert["active"]:
                fail_second_insert["calls"] += 1
                if fail_second_insert["calls"] == 2:
                    raise RuntimeError("transient connection reset")
            return super().insert(payload)

    def flaky_table(name: str):
        if name == "notifications":
            return _PartiallyFailingNotificationsTable("notifications", tables["notifications"])
        return original_table(name)

    fake_db.table = flaky_table  # type: ignore[method-assign]

    app.dependency_overrides[get_current_user] = lambda: _make_user(krishna_id)
    try:
        with _patch_db(fake_db):
            # 1st attempt partially fails -> must return 500 (never silently report 200 success)
            r_fail = client.post(f"/api/chat/messages/{msg_id}/mentions")
            assert r_fail.status_code == 500
            assert len(tables["notifications"]) == 1

            # Retry after transient DB recovery -> second recipient succeeds cleanly without duplicating first
            fail_second_insert["active"] = False
            r_retry = client.post(f"/api/chat/messages/{msg_id}/mentions")
            assert r_retry.status_code == 200
            assert set(r_retry.json()["notified_user_ids"]) == {manali_id, ananya_id}
            assert len(tables["notifications"]) == 2
    finally:
        app.dependency_overrides.clear()


def test_list_and_mark_read_errors_and_revoked_access():
    ws_id = str(uuid4())
    conv_priv_id = str(uuid4())
    msg_id = str(uuid4())
    manali_id = str(uuid4())
    notif_id = str(uuid4())

    tables = {
        "conversations": [
            {"id": conv_priv_id, "workspace_id": ws_id, "type": "channel", "name": "secret", "is_private": True}
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": manali_id, "role": "member"},
        ],
        # Manali was removed from private channel conv_priv_id after notification was created
        "conversation_members": [],
        "profiles": [{"id": manali_id, "display_name": "Manali", "email": "m@team.io"}],
        "notifications": [
            {
                "id": notif_id,
                "user_id": manali_id,
                "workspace_id": ws_id,
                "conversation_id": conv_priv_id,
                "message_id": msg_id,
                "sender_id": str(uuid4()),
                "channel": "in_app",
                "event_type": "chat_mention",
                "status": "sent",
                "title": "Krishna mentioned you in #secret",
                "body": "Private note",
                "read_at": None,
                "created_at": "2026-12-02T12:00:00Z",
                "idempotency_key": f"chat_mention:{msg_id}:{manali_id}",
            }
        ],
    }
    fake_db = _FakeDB(tables)

    app.dependency_overrides[get_current_user] = lambda: _make_user(manali_id)
    try:
        with _patch_db(fake_db):
            # User removed from private channel must NOT see its notification or mark it read
            list_resp = client.get(f"/api/chat/notifications?workspace_id={ws_id}")
            assert list_resp.status_code == 200
            assert list_resp.json() == []

            mark_resp = client.patch(f"/api/chat/notifications/{notif_id}/read")
            assert mark_resp.status_code == 404
    finally:
        app.dependency_overrides.clear()

    # Verify DB error raises HTTP 500 cleanly instead of fake success
    broken_db = MagicMock()
    broken_db.table.side_effect = RuntimeError("DB offline")
    app.dependency_overrides[get_current_user] = lambda: _make_user(manali_id)
    try:
        with _patch_db(broken_db):
            err_list = client.get("/api/chat/notifications")
            assert err_list.status_code == 500
            err_mark = client.patch(f"/api/chat/notifications/{notif_id}/read")
            assert err_mark.status_code == 500
            err_all = client.patch("/api/chat/notifications/read-all")
            assert err_all.status_code == 500
    finally:
        app.dependency_overrides.clear()


def test_mass_mentions_everyone_and_all_permissions_and_dedup():
    from pathlib import Path

    ws_id = str(uuid4())
    public_conv_id = str(uuid4())
    private_conv_id = str(uuid4())
    dm_conv_id = str(uuid4())
    pub_msg_id = str(uuid4())
    priv_msg_id = str(uuid4())
    dm_msg_id = str(uuid4())

    krishna_id = str(uuid4())
    manali_id = str(uuid4())
    ananya_id = str(uuid4())
    rohan_id = str(uuid4())

    profiles = [
        {"id": krishna_id, "display_name": "Krishna Patel", "email": "krishna@team.io", "avatar_url": None},
        {"id": manali_id, "display_name": "Manali Malani", "email": "manali@team.io", "avatar_url": None},
        {"id": ananya_id, "display_name": "Ananya Rao", "email": "ananya@team.io", "avatar_url": None},
        {"id": rohan_id, "display_name": "Rohan Dev", "email": "rohan@team.io", "avatar_url": None},
    ]

    # 1. Helper unit assertions for @everyone and @all boundaries, dedupe, emails, and 1:1 guard
    everyone_ids = extract_mentioned_user_ids(
        "Standup in 5 min @everyone and @Manali!", profiles, krishna_id
    )
    assert set(everyone_ids) == {manali_id, ananya_id, rohan_id}
    assert len(everyone_ids) == 3

    all_ids = extract_mentioned_user_ids("@ALL please check the deploy notes", profiles, krishna_id)
    assert set(all_ids) == {manali_id, ananya_id, rohan_id}

    # Partial words & email domains must not trigger mass mention
    assert (
        extract_mentioned_user_ids(
            "Email ops@everyone.com or join @allhands and @everyone2", profiles, krishna_id
        )
        == []
    )
    assert (
        extract_mentioned_user_ids(
            "Hey @everyone", profiles, krishna_id, allow_mass_mention=False
        )
        == []
    )

    # 2. Endpoint tests: public channel notifies all workspace peers once, private channel scopes to members, 1:1 DM ignored
    tables = {
        "conversations": [
            {"id": public_conv_id, "workspace_id": ws_id, "type": "channel", "name": "general", "is_private": False},
            {"id": private_conv_id, "workspace_id": ws_id, "type": "channel", "name": "leads", "is_private": True},
            {"id": dm_conv_id, "workspace_id": ws_id, "type": "dm", "name": f"dm:{krishna_id}:{manali_id}", "is_private": True},
        ],
        "workspace_members": [
            {"workspace_id": ws_id, "user_id": krishna_id, "role": "admin"},
            {"workspace_id": ws_id, "user_id": manali_id, "role": "member"},
            {"workspace_id": ws_id, "user_id": ananya_id, "role": "member"},
            {"workspace_id": ws_id, "user_id": rohan_id, "role": "member"},
        ],
        "conversation_members": [
            # Private channel only includes Krishna and Manali
            {"conversation_id": private_conv_id, "user_id": krishna_id},
            {"conversation_id": private_conv_id, "user_id": manali_id},
            # 1:1 DM only includes Krishna and Manali
            {"conversation_id": dm_conv_id, "user_id": krishna_id},
            {"conversation_id": dm_conv_id, "user_id": manali_id},
        ],
        "profiles": profiles,
        "messages": [
            {
                "id": pub_msg_id,
                "workspace_id": ws_id,
                "conversation_id": public_conv_id,
                "sender_id": krishna_id,
                "content": "Hey @everyone and @Manali please review PR",
                "is_sticker": False,
                "deleted_at": None,
            },
            {
                "id": priv_msg_id,
                "workspace_id": ws_id,
                "conversation_id": private_conv_id,
                "sender_id": krishna_id,
                "content": "Update for @all in leads",
                "is_sticker": False,
                "deleted_at": None,
            },
            {
                "id": dm_msg_id,
                "workspace_id": ws_id,
                "conversation_id": dm_conv_id,
                "sender_id": krishna_id,
                "content": "Hey @everyone in a 1:1 DM",
                "is_sticker": False,
                "deleted_at": None,
            },
        ],
        "notifications": [],
    }
    fake_db = _FakeDB(tables)

    app.dependency_overrides[get_current_user] = lambda: _make_user(krishna_id)
    try:
        with _patch_db(fake_db):
            pub_resp = client.post(f"/api/chat/messages/{pub_msg_id}/mentions")
            assert pub_resp.status_code == 200
            assert set(pub_resp.json()["notified_user_ids"]) == {manali_id, ananya_id, rohan_id}
            assert len(tables["notifications"]) == 3

            # Calling again must not create duplicates
            pub_resp_2 = client.post(f"/api/chat/messages/{pub_msg_id}/mentions")
            assert pub_resp_2.status_code == 200
            assert len(tables["notifications"]) == 3

            priv_resp = client.post(f"/api/chat/messages/{priv_msg_id}/mentions")
            assert priv_resp.status_code == 200
            assert priv_resp.json()["notified_user_ids"] == [manali_id]

            dm_resp = client.post(f"/api/chat/messages/{dm_msg_id}/mentions")
            assert dm_resp.status_code == 200
            assert dm_resp.json()["notified_user_ids"] == []
    finally:
        app.dependency_overrides.clear()

    # 3. Migration SQL trigger parity check
    sql_path = Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "20261202000000_chat_mention_notifications.sql"
    sql_text = sql_path.read_text(encoding="utf-8")
    assert "v_has_mass_mention" in sql_text
    assert "@(everyone|all)" in sql_text
