"""In-memory SQLite stand-in for the Supabase client, for end-to-end backend tests.

The schema below mirrors supabase/migrations/0001 + 0002 (+ 0006 audio transcripts) for the tables the backend writes:
same columns, CHECKs (enums become CHECK ... IN), UNIQUE keys, partial unique indexes, foreign keys,
updated_at, and the validate_task_source trigger. Not mirrored: RLS (the backend uses the
service-role key, which bypasses it), audit log, auth.users (profiles stands in for it).
The client answers only the query-builder calls the backend uses.
"""

import json
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

from postgrest.exceptions import APIError

NOW = "(strftime('%Y-%m-%dT%H:%M:%f', 'now') || '+00:00')"
TS = f"TEXT NOT NULL DEFAULT {NOW}"

SCHEMA = f"""
PRAGMA foreign_keys = ON;

CREATE TABLE profiles (
  id TEXT PRIMARY KEY,
  display_name TEXT CHECK (display_name IS NULL OR length(trim(display_name)) BETWEEN 1 AND 120),
  email TEXT,
  timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata' CHECK (trim(timezone) <> ''),
  mfa_enabled INTEGER NOT NULL DEFAULT 0,
  avatar_url TEXT,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE workspaces (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
  invite_code TEXT UNIQUE,
  retention_days INTEGER NOT NULL DEFAULT 90 CHECK (retention_days IN (30, 90, 180, 365)),
  created_by TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE workspace_members (
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('owner', 'admin', 'organiser', 'member')),
  created_at {TS}, updated_at {TS},
  PRIMARY KEY (workspace_id, user_id)
);

CREATE TABLE workspace_invites (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  email TEXT NOT NULL CHECK (email = lower(trim(email))),
  role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('organiser', 'member')),
  token_hash TEXT NOT NULL UNIQUE,
  invited_by TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  expires_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f', 'now', '+7 days') || '+00:00'),
  accepted_at TEXT,
  created_at {TS}
);
CREATE UNIQUE INDEX workspace_invites_one_pending ON workspace_invites(workspace_id, email) WHERE accepted_at IS NULL;

CREATE TABLE meetings (
  speaker_mapping_required BOOLEAN,
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 300),
  starts_at TEXT NOT NULL,
  duration_minutes INTEGER DEFAULT 30,
  description TEXT,
  timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata' CHECK (trim(timezone) <> ''),
  organiser_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE RESTRICT,
  ai_processing INTEGER NOT NULL DEFAULT 1,
  visibility TEXT NOT NULL DEFAULT 'workspace' CHECK (visibility IN ('workspace', 'private')),
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'processing', 'ready', 'failed', 'archived')),
  lifecycle TEXT NOT NULL DEFAULT 'active' CHECK (lifecycle IN ('active', 'pending_deletion', 'deleted')),
  retention_expires_at TEXT,
  calendar_event_id TEXT,
  calendar_provider TEXT,
  conference_url TEXT,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE calendar_connections (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  provider TEXT NOT NULL DEFAULT 'google',
  account_email TEXT NOT NULL,
  encrypted_refresh_token TEXT NOT NULL,
  access_token TEXT,
  token_expires_at TEXT,
  sync_enabled INTEGER NOT NULL DEFAULT 1,
  last_synced_at TEXT,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE meeting_participants (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  user_id TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  external_name TEXT,
  created_at {TS},
  CHECK (user_id IS NOT NULL OR nullif(trim(external_name), '') IS NOT NULL)
);
CREATE UNIQUE INDEX meeting_participants_user_uq ON meeting_participants(meeting_id, user_id) WHERE user_id IS NOT NULL;

CREATE TABLE transcripts (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL UNIQUE REFERENCES meetings(id) ON DELETE CASCADE,
  source TEXT NOT NULL CHECK (source IN ('paste', 'txt', 'vtt', 'srt', 'docx', 'audio')),
  storage_path TEXT, raw_text TEXT, canonical_text TEXT, file_name TEXT,
  file_size_bytes INTEGER CHECK (file_size_bytes IS NULL OR file_size_bytes BETWEEN 0 AND 52428800),
  mime_type TEXT,
  created_at {TS}, updated_at {TS},
  CHECK ((source = 'paste' AND canonical_text IS NOT NULL)
      OR (source IN ('txt', 'vtt', 'srt', 'docx', 'audio') AND (storage_path IS NOT NULL OR canonical_text IS NOT NULL)))
);

CREATE TABLE transcript_segments (
  id TEXT PRIMARY KEY,
  transcript_id TEXT NOT NULL REFERENCES transcripts(id) ON DELETE CASCADE,
  segment_index INTEGER NOT NULL CHECK (segment_index >= 0),
  speaker_name TEXT, speaker_label TEXT, start_ms INTEGER, end_ms INTEGER,
  text TEXT NOT NULL CHECK (length(trim(text)) > 0),
  created_at {TS},
  CHECK ((start_ms IS NULL AND end_ms IS NULL)
      OR (start_ms IS NOT NULL AND start_ms >= 0 AND end_ms IS NOT NULL AND end_ms >= start_ms)),
  UNIQUE (transcript_id, segment_index)
);

CREATE TABLE extracted_items (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  type TEXT NOT NULL CHECK (type IN ('action', 'decision', 'information')),
  task TEXT, owner_name TEXT,
  owner_user_id TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  owner_confidence REAL CHECK (owner_confidence IS NULL OR owner_confidence BETWEEN 0 AND 1),
  deadline_raw TEXT, deadline_utc TEXT, deadline_timezone TEXT,
  deadline_confidence REAL CHECK (deadline_confidence IS NULL OR deadline_confidence BETWEEN 0 AND 1),
  priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
  source_excerpt TEXT NOT NULL CHECK (length(trim(source_excerpt)) > 0),
  source_start_ms INTEGER, source_end_ms INTEGER,
  confidence REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
  uncertainty_flag INTEGER NOT NULL DEFAULT 0,
  review_status TEXT NOT NULL DEFAULT 'needs_review' CHECK (review_status IN ('needs_review', 'approved', 'rejected')),
  reviewed_by TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  reviewed_at TEXT, rejection_reason TEXT, provider TEXT, model_version TEXT,
  created_at {TS}, updated_at {TS},
  CHECK ((source_start_ms IS NULL AND source_end_ms IS NULL)
      OR (source_start_ms IS NOT NULL AND source_start_ms >= 0
          AND source_end_ms IS NOT NULL AND source_end_ms >= source_start_ms)),
  CHECK (type <> 'action' OR nullif(trim(task), '') IS NOT NULL),
  CHECK ((review_status = 'needs_review' AND reviewed_by IS NULL AND reviewed_at IS NULL)
      OR (review_status IN ('approved', 'rejected') AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
);

CREATE TABLE tasks (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE RESTRICT,
  extracted_item_id TEXT UNIQUE REFERENCES extracted_items(id) ON DELETE SET NULL,
  title TEXT NOT NULL CHECK (length(trim(title)) BETWEEN 1 AND 500),
  description TEXT, deadline_utc TEXT,
  priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
  status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'blocked', 'done')),
  blocked_by TEXT REFERENCES tasks(id) ON DELETE SET NULL CHECK (blocked_by IS NULL OR blocked_by <> id),
  external_owner_label TEXT,
  execution_type TEXT NOT NULL DEFAULT 'human' CHECK (execution_type IN ('human', 'agent')),
  github_repository_id INTEGER,
  github_pr_url TEXT,
  agent_run_status TEXT,
  slack_delivery_required INTEGER NOT NULL DEFAULT 0,
  slack_delivery_status TEXT,
  source_excerpt TEXT NOT NULL CHECK (length(trim(source_excerpt)) > 0),
  created_by TEXT NOT NULL REFERENCES profiles(id) ON DELETE RESTRICT,
  created_at {TS}, updated_at {TS}, completed_at TEXT
);

CREATE TABLE task_assignees (
  task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  is_primary INTEGER NOT NULL DEFAULT 0,
  assigned_at {TS},
  PRIMARY KEY (task_id, user_id)
);
CREATE UNIQUE INDEX task_one_primary_assignee_uq ON task_assignees(task_id) WHERE is_primary;

CREATE TABLE consents (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  attested_by TEXT NOT NULL REFERENCES profiles(id) ON DELETE RESTRICT,
  notice_version TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'attested' CHECK (status IN ('attested', 'revoked')),
  created_at {TS}, revoked_at TEXT,
  CHECK ((status = 'attested' AND revoked_at IS NULL) OR (status = 'revoked' AND revoked_at IS NOT NULL))
);
CREATE UNIQUE INDEX active_meeting_consent_uq ON consents(meeting_id) WHERE status = 'attested';

CREATE TABLE notifications (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  task_id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
  channel TEXT NOT NULL CHECK (channel IN ('in_app', 'email', 'push')),
  event_type TEXT NOT NULL CHECK (event_type IN ('task_assigned', 'deadline_24h', 'overdue', 'daily_digest')),
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'sent', 'failed', 'permanently_failed', 'deferred')),
  attempt INTEGER NOT NULL DEFAULT 0 CHECK (attempt BETWEEN 0 AND 3),
  next_attempt_at TEXT, sent_at TEXT, last_error TEXT,
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE llm_runs (
  id TEXT PRIMARY KEY,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  provider TEXT NOT NULL, model_version TEXT NOT NULL,
  input_tokens INTEGER CHECK (input_tokens IS NULL OR input_tokens >= 0),
  output_tokens INTEGER CHECK (output_tokens IS NULL OR output_tokens >= 0),
  latency_ms INTEGER CHECK (latency_ms IS NULL OR latency_ms >= 0),
  est_cost_inr REAL CHECK (est_cost_inr IS NULL OR est_cost_inr >= 0),
  payload_hash TEXT,
  success INTEGER NOT NULL DEFAULT 1,
  error_code TEXT,
  created_at {TS}
);

CREATE TABLE workspace_join_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  attempted_at REAL NOT NULL
);

CREATE TABLE slack_installations (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL UNIQUE REFERENCES workspaces(id) ON DELETE CASCADE,
  slack_team_id TEXT NOT NULL,
  slack_team_name TEXT NOT NULL,
  slack_enterprise_id TEXT,
  bot_user_id TEXT NOT NULL,
  app_id TEXT,
  scopes TEXT NOT NULL DEFAULT '',
  encrypted_bot_token TEXT NOT NULL DEFAULT '',
  encrypted_refresh_token TEXT,
  token_expires_at TEXT,
  generation INTEGER NOT NULL DEFAULT 1 CHECK (generation >= 1),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked', 'disconnected')),
  installed_by TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  authed_slack_user_id TEXT,
  last_error TEXT,
  last_verified_at TEXT,
  created_at {TS}, updated_at {TS}
);
CREATE UNIQUE INDEX slack_installations_active_team_uq ON slack_installations(slack_team_id) WHERE status = 'active';

CREATE TABLE slack_oauth_states (
  state_hash TEXT PRIMARY KEY CHECK (length(state_hash) = 64),
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  expires_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f', 'now', '+10 minutes') || '+00:00'),
  created_at {TS}
);

CREATE TABLE slack_member_mappings (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  slack_team_id TEXT NOT NULL,
  slack_user_id TEXT,
  slack_username TEXT,
  slack_display_name TEXT,
  slack_email TEXT,
  status TEXT NOT NULL DEFAULT 'verified' CHECK (status IN ('verified', 'suggested', 'unlinked')),
  match_source TEXT NOT NULL DEFAULT 'manual_code'
    CHECK (match_source IN ('auto_email', 'manual_code', 'admin_suggested', 'unlinked')),
  verified_at TEXT,
  created_at {TS}, updated_at {TS},
  UNIQUE (workspace_id, user_id),
  FOREIGN KEY (workspace_id, user_id) REFERENCES workspace_members(workspace_id, user_id) ON DELETE CASCADE,
  CHECK (status <> 'verified' OR (slack_user_id IS NOT NULL AND verified_at IS NOT NULL))
);
CREATE UNIQUE INDEX slack_member_mappings_verified_team_user_uq
  ON slack_member_mappings(workspace_id, slack_team_id, slack_user_id)
  WHERE slack_user_id IS NOT NULL AND status = 'verified';

CREATE TABLE slack_link_codes (
  id TEXT PRIMARY KEY,
  code_hash TEXT NOT NULL UNIQUE CHECK (length(code_hash) = 64),
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  slack_team_id TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed_at TEXT,
  created_at {TS}
);

CREATE TABLE slack_channel_mappings (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  slack_team_id TEXT NOT NULL,
  channel_id TEXT NOT NULL,
  channel_name TEXT NOT NULL,
  is_private INTEGER NOT NULL DEFAULT 0,
  is_member INTEGER NOT NULL DEFAULT 0,
  is_archived INTEGER NOT NULL DEFAULT 0,
  purpose TEXT,
  last_synced_at {TS},
  created_at {TS}, updated_at {TS},
  UNIQUE (workspace_id, channel_id)
);

CREATE TABLE slack_notification_settings (
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
  default_channel_id TEXT,
  default_channel_name TEXT,
  event_channels TEXT NOT NULL DEFAULT '{{}}',
  enabled_events TEXT NOT NULL DEFAULT '{{}}',
  event_destinations TEXT NOT NULL DEFAULT '{{}}',
  use_meeting_threads INTEGER NOT NULL DEFAULT 1,
  allow_agent_slack_posts INTEGER NOT NULL DEFAULT 1,
  daily_digest_enabled INTEGER NOT NULL DEFAULT 0,
  daily_digest_hour_utc INTEGER NOT NULL DEFAULT 9,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE slack_meeting_threads (
  meeting_id TEXT PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  slack_team_id TEXT NOT NULL,
  channel_id TEXT NOT NULL,
  thread_ts TEXT NOT NULL,
  summary_posted_at {TS},
  completion_posted_at TEXT,
  last_error TEXT,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE notification_outbox (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  event_type TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT,
  actor_user_id TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  target_user_id TEXT REFERENCES profiles(id) ON DELETE SET NULL,
  target_channel_id TEXT,
  slack_team_id TEXT,
  installation_generation INTEGER,
  payload TEXT NOT NULL DEFAULT '{{}}',
  idempotency_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'processing', 'sent', 'failed', 'permanently_failed', 'skipped')),
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  next_attempt_at {TS},
  locked_at TEXT,
  locked_by TEXT,
  last_error TEXT,
  processed_at TEXT,
  created_at {TS}, updated_at {TS}
);

CREATE TABLE slack_delivery_history (
  id TEXT PRIMARY KEY,
  outbox_id TEXT REFERENCES notification_outbox(id) ON DELETE SET NULL,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  slack_team_id TEXT,
  event_type TEXT NOT NULL,
  destination_type TEXT NOT NULL,
  destination_id TEXT NOT NULL,
  message_ts TEXT,
  thread_ts TEXT,
  status TEXT NOT NULL,
  error_code TEXT,
  error_message TEXT,
  http_status INTEGER,
  retry_after_seconds INTEGER,
  idempotency_key TEXT,
  created_at {TS}
);

CREATE TABLE slack_chat_drafts (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  action TEXT NOT NULL CHECK (action IN ('send_message', 'notify_member', 'publish_report')),
  channel_id TEXT,
  channel_name TEXT,
  target_user_id TEXT,
  target_label TEXT,
  title TEXT,
  body TEXT NOT NULL,
  repository_id INTEGER,
  task_id TEXT,
  expires_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f', 'now', '+5 minutes') || '+00:00'),
  created_at {TS}
);

CREATE TABLE slack_event_receipts (
  event_id TEXT PRIMARY KEY,
  slack_team_id TEXT NOT NULL,
  event_type TEXT NOT NULL,
  received_at {TS}
);

CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  workspace_id TEXT,
  actor_id TEXT,
  action_type TEXT NOT NULL,
  target_table TEXT NOT NULL,
  target_id TEXT,
  status TEXT,
  new_data TEXT,
  created_at {TS}
);
"""

# private.validate_task_source(), same rules and messages
for _event in ("INSERT", "UPDATE"):
    SCHEMA += f"""
CREATE TRIGGER validate_task_source_{_event.lower()} BEFORE {_event} ON tasks FOR EACH ROW BEGIN
  SELECT RAISE(ABORT, 'Referenced extracted item does not exist') WHERE NEW.extracted_item_id IS NOT NULL
    AND NOT EXISTS (SELECT 1 FROM extracted_items WHERE id = NEW.extracted_item_id);
  SELECT RAISE(ABORT, 'A task can only be created from an approved extracted item')
    FROM extracted_items WHERE id = NEW.extracted_item_id AND review_status <> 'approved';
  SELECT RAISE(ABORT, 'Task meeting does not match extracted item meeting')
    FROM extracted_items WHERE id = NEW.extracted_item_id AND meeting_id <> NEW.meeting_id;
  SELECT RAISE(ABORT, 'Task source excerpt must match the approved extracted item')
    FROM extracted_items WHERE id = NEW.extracted_item_id AND source_excerpt <> NEW.source_excerpt;
  SELECT RAISE(ABORT, 'Task workspace does not match meeting workspace')
    WHERE NOT EXISTS (SELECT 1 FROM meetings WHERE id = NEW.meeting_id AND workspace_id = NEW.workspace_id);
END;"""

for _table in ("profiles", "workspaces", "workspace_members", "meetings", "transcripts",
               "extracted_items", "tasks", "notifications"):
    SCHEMA += f"""
CREATE TRIGGER {_table}_set_updated_at AFTER UPDATE ON {_table} FOR EACH ROW
WHEN NEW.updated_at = OLD.updated_at BEGIN
  UPDATE {_table} SET updated_at = {NOW} WHERE rowid = NEW.rowid;
END;"""

BOOL_COLUMNS = {
    "ai_processing", "is_primary", "uncertainty_flag", "success", "mfa_enabled",
    "is_private", "is_member", "is_archived", "use_meeting_threads",
    "allow_agent_slack_posts", "daily_digest_enabled", "slack_delivery_required",
}
JSON_COLUMNS = {"event_channels", "enabled_events", "event_destinations", "payload"}


def _value(v):
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    if isinstance(v, UUID):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    return v


class _Query:
    def __init__(self, db: "SQLiteSupabase", table: str):
        self.db, self.table = db, table
        self.where: list[str] = []
        self.params: list = []
        self.tail = ""
        self.op, self.payload, self.count = "select", None, None

    def _filter(self, clause: str, *params):
        self.where.append(clause)
        self.params.extend(_value(p) for p in params)
        return self

    def select(self, _columns: str = "*", count: str | None = None):
        self.count = count
        return self  # always returns every column; extra columns are harmless to callers

    def eq(self, col, val):
        return self._filter(f"{col} = ?", val)

    def neq(self, col, val):
        return self._filter(f"{col} <> ?", val)

    def gte(self, col, val):
        return self._filter(f"{col} >= ?", val)

    def lte(self, col, val):
        return self._filter(f"{col} <= ?", val)

    def in_(self, col, vals):
        vals = list(vals)
        return self._filter(f"{col} IN ({', '.join('?' * len(vals))})", *vals) if vals else self._filter("0")

    def is_(self, col, val):
        assert val in ("null", None), "only is_(col, 'null') is supported"
        return self._filter(f"{col} IS NULL")

    def order(self, col, desc=False):
        self.tail += f" ORDER BY {col}{' DESC' if desc else ''}"
        return self

    def limit(self, n):
        self.tail += f" LIMIT {int(n)}"
        return self

    def insert(self, data):
        self.op, self.payload = "insert", data
        return self

    def update(self, data):
        self.op, self.payload = "update", data
        return self

    def delete(self):
        self.op = "delete"
        return self

    def execute(self):
        where = f" WHERE {' AND '.join(self.where)}" if self.where else ""
        if self.op == "select":
            rows = self.db.run([(f"SELECT * FROM {self.table}{where}{self.tail}", self.params)])
        elif self.op == "insert":
            statements = []
            for row in self.payload if isinstance(self.payload, list) else [self.payload]:
                row = {k: _value(v) for k, v in row.items()}
                if "id" in self.db.columns(self.table):
                    row.setdefault("id", str(uuid.uuid4()))
                cols = ", ".join(row)
                marks = ", ".join("?" * len(row))
                sql = f"INSERT INTO {self.table} ({cols}) VALUES ({marks}) RETURNING *"
                statements.append((sql, list(row.values())))
            rows = self.db.run(statements)  # one transaction, like a PostgREST bulk insert
        elif self.op == "update":
            sets = ", ".join(f"{k} = ?" for k in self.payload)
            params = [_value(v) for v in self.payload.values()] + self.params
            rows = self.db.run([(f"UPDATE {self.table} SET {sets}{where} RETURNING *", params)])
        else:
            rows = self.db.run([(f"DELETE FROM {self.table}{where} RETURNING *", self.params)])
        return SimpleNamespace(data=rows, count=len(rows) if self.count else None)


class SQLiteSupabase:
    """Drop-in for the service-role supabase client: set `app.core.supabase.db` to an instance.

    Auth: a Bearer token is just a profiles.id. Storage uploads are kept in `.uploads`.
    """

    def __init__(self):
        self.conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.lock = threading.Lock()
        self._columns: dict[str, set[str]] = {}
        self.uploads: dict[str, bytes] = {}
        self.auth = SimpleNamespace(get_user=self._get_user)
        self.storage = SimpleNamespace(from_=lambda bucket: SimpleNamespace(
            upload=lambda path, file, file_options=None: self.uploads.__setitem__(f"{bucket}/{path}", file)))

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def rpc(self, fn_name: str, params: dict | None = None):
        params = params or {}

        def _execute():
            if fn_name == "service_approve_meeting_items":
                return SimpleNamespace(data=self._rpc_approve_meeting_items(params))
            if fn_name == "service_join_workspace_by_code":
                return SimpleNamespace(data=self._rpc_join_workspace_by_code(
                    params.get("p_user_id"),
                    params.get("p_invite_code"),
                ))
            if fn_name == "service_get_workspace_invite_code":
                return SimpleNamespace(data=self._rpc_get_workspace_invite_code(
                    params.get("p_workspace_id"),
                    params.get("p_actor_id"),
                ))
            if fn_name == "service_regenerate_workspace_invite_code":
                return SimpleNamespace(data=self._rpc_regenerate_workspace_invite_code(
                    params.get("p_workspace_id"),
                    params.get("p_actor_id"),
                ))
            if fn_name == "slack_audit":
                with self.lock:
                    self.conn.execute(
                        "INSERT INTO audit_log("
                        "workspace_id, actor_id, action_type, target_table, target_id, status, new_data"
                        ") VALUES (?, ?, ?, ?, ?, 'success', ?)",
                        (
                            params.get("p_workspace_id"),
                            params.get("p_actor_id"),
                            f"slack.{params.get('p_action')}",
                            "slack_installations",
                            params.get("p_target_id"),
                            json.dumps(params.get("p_details") or {}),
                        ),
                    )
                return SimpleNamespace(data=None)
            if fn_name == "slack_begin_oauth_state":
                return SimpleNamespace(data=self._rpc_slack_begin_state(params))
            if fn_name == "slack_consume_oauth_state":
                return SimpleNamespace(data=self._rpc_slack_consume_state(params))
            if fn_name == "slack_complete_installation":
                return SimpleNamespace(data=self._rpc_slack_complete_install(params))
            if fn_name == "slack_create_link_code":
                return SimpleNamespace(data=self._rpc_slack_create_link_code(params))
            if fn_name == "slack_consume_link_code":
                return SimpleNamespace(data=self._rpc_slack_consume_link_code(params))
            if fn_name == "slack_claim_outbox_batch":
                return SimpleNamespace(data=self._rpc_slack_claim_outbox_batch(params))
            if fn_name == "slack_claim_chat_draft":
                return SimpleNamespace(data=self._rpc_slack_claim_chat_draft(params))
            raise RuntimeError(f"Could not find the function public.{fn_name} in the schema cache (PGRST202)")

        return SimpleNamespace(execute=_execute)

    def _rpc_get_workspace_invite_code(self, workspace_id: str | None, actor_id: str | None) -> str:
        with self.lock:
            member = self.conn.execute(
                "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (workspace_id, actor_id),
            ).fetchone()
            if not member or member["role"] not in ("owner", "admin"):
                raise RuntimeError("Only workspace administrators can view the invitation code")
            ws = self.conn.execute(
                "SELECT invite_code FROM workspaces WHERE id = ?",
                (workspace_id,),
            ).fetchone()
            if not ws:
                raise RuntimeError("Workspace not found")
            return ws["invite_code"]

    def _rpc_regenerate_workspace_invite_code(self, workspace_id: str | None, actor_id: str | None) -> str:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                member = self.conn.execute(
                    "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                    (workspace_id, actor_id),
                ).fetchone()
                if not member or member["role"] not in ("owner", "admin"):
                    raise RuntimeError("Only workspace administrators can regenerate the invitation code")
                ws = self.conn.execute(
                    "SELECT id FROM workspaces WHERE id = ?",
                    (workspace_id,),
                ).fetchone()
                if not ws:
                    raise RuntimeError("Workspace not found")

                new_code = ""
                for _ in range(20):
                    candidate = "ACTION-" + "".join(secrets.choice(alphabet) for _ in range(6))
                    exists = self.conn.execute(
                        "SELECT 1 FROM workspaces WHERE invite_code = ?",
                        (candidate,),
                    ).fetchone()
                    if not exists:
                        new_code = candidate
                        break
                if not new_code:
                    raise RuntimeError("Could not generate a unique workspace invitation code")

                self.conn.execute(
                    "UPDATE workspaces SET invite_code = ? WHERE id = ?",
                    (new_code, workspace_id),
                )
                self.conn.execute("COMMIT")
                return new_code
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def _rpc_join_workspace_by_code(self, user_id: str | None, invite_code: str | None) -> dict:
        if not user_id:
            raise RuntimeError("Authentication required")
        code = (invite_code or "").strip().upper()
        if not code:
            return {
                "ok": False,
                "error_code": "validation",
                "message": "Please enter a workspace invitation code",
            }

        max_attempts = 5
        window_seconds = 15 * 60
        now = time.time()
        window_start = now - window_seconds

        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "DELETE FROM workspace_join_attempts WHERE user_id = ? AND attempted_at < ?",
                    (user_id, window_start),
                )
                row = self.conn.execute(
                    "SELECT COUNT(*) AS cnt, MIN(attempted_at) AS oldest FROM workspace_join_attempts WHERE user_id = ? AND attempted_at >= ?",
                    (user_id, window_start),
                ).fetchone()
                recent_failures = int(row["cnt"] or 0)
                if recent_failures >= max_attempts:
                    retry_after = max(1, int((float(row["oldest"]) + window_seconds) - now))
                    self.conn.execute("COMMIT")
                    return {
                        "ok": False,
                        "error_code": "rate_limited",
                        "message": "Too many invalid invitation code attempts. Please wait before trying again.",
                        "retry_after_seconds": retry_after,
                    }

                ws = self.conn.execute(
                    "SELECT id, name FROM workspaces WHERE invite_code = ?",
                    (code,),
                ).fetchone()
                if not ws:
                    self.conn.execute(
                        "INSERT INTO workspace_join_attempts (user_id, attempted_at) VALUES (?, ?)",
                        (user_id, now),
                    )
                    self.conn.execute("COMMIT")
                    return {
                        "ok": False,
                        "error_code": "invalid_code",
                        "message": "Invalid or expired workspace invitation code",
                        "attempts_remaining": max(0, max_attempts - (recent_failures + 1)),
                    }

                existing = self.conn.execute(
                    "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                    (ws["id"], user_id),
                ).fetchone()
                if existing:
                    self.conn.execute("COMMIT")
                    return {
                        "ok": False,
                        "error_code": "already_member",
                        "message": "You are already a member of this workspace",
                        "workspace_id": ws["id"],
                        "workspace_name": ws["name"],
                    }

                self.conn.execute(
                    "INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (?, ?, 'member')",
                    (ws["id"], user_id),
                )
                self.conn.execute("COMMIT")
                return {
                    "ok": True,
                    "workspace_id": ws["id"],
                    "workspace_name": ws["name"],
                    "role": "member",
                }
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def columns(self, table: str) -> set[str]:
        if table not in self._columns:
            self._columns[table] = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
        return self._columns[table]

    def run(self, statements: list[tuple[str, list]]) -> list[dict]:
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                rows = [r for sql, params in statements for r in self.conn.execute(sql, params).fetchall()]
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        return [
            {
                k: (
                    bool(r[k])
                    if k in BOOL_COLUMNS
                    else (json.loads(r[k]) if k in JSON_COLUMNS and isinstance(r[k], str) else r[k])
                )
                for k in r.keys()
            }
            for r in rows
        ]

    def _rpc_approve_meeting_items(self, params: dict) -> list[dict]:
        meeting = params["p_meeting_id"]
        actor = params["p_actor_id"]
        now = datetime.now(UTC).isoformat()
        result = []

        def fetch(sql, args):
            return self.conn.execute(sql, args).fetchone()

        def insert(table, values):
            columns = ", ".join(values)
            placeholders = ", ".join("?" for _ in values)
            self.conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})", tuple(values.values()))

        with self.lock, self.conn:
            self.conn.execute("BEGIN")
            for work_item in params["p_items"]:
                candidate_id = work_item["id"]
                candidate = fetch("SELECT * FROM extracted_items WHERE meeting_id = ? AND id = ?", (meeting, candidate_id))
                if not candidate or candidate["review_status"] == "rejected":
                    raise APIError({"code": "PT409", "message": "An action has changed since you opened this review."})
                if candidate["review_status"] == "approved":
                    task = fetch("SELECT * FROM tasks WHERE extracted_item_id = ?", (candidate_id,))
                    if task:
                        result.append({"task_id": task["id"], "created": False, "is_agent": task["execution_type"] == "agent"})
                    continue

                changes = dict(work_item["changes"], review_status="approved", reviewed_at=now, reviewed_by=actor)
                assignments = ", ".join(f"{name} = ?" for name in changes)
                self.conn.execute(f"UPDATE extracted_items SET {assignments} WHERE id = ?", (*changes.values(), candidate_id))
                candidate = dict(candidate) | changes
                if candidate["type"] != "action":
                    continue

                prerequisite = None
                if work_item.get("prerequisite_candidate_id"):
                    prerequisite = fetch("SELECT * FROM tasks WHERE extracted_item_id = ?", (work_item["prerequisite_candidate_id"],))
                elif work_item.get("prerequisite_task_id"):
                    prerequisite = fetch("SELECT * FROM tasks WHERE id = ?", (work_item["prerequisite_task_id"],))
                task_id = str(uuid.uuid4())
                task = dict(
                    work_item["task"], id=task_id, meeting_id=meeting, extracted_item_id=candidate_id,
                    deadline_utc=candidate["deadline_utc"], priority=candidate["priority"],
                    source_excerpt=candidate["source_excerpt"], created_by=actor,
                    blocked_by=prerequisite["id"] if prerequisite else None,
                    status="blocked" if prerequisite and prerequisite["status"] != "done" else "todo",
                )
                insert("tasks", task)
                is_agent = task["execution_type"] == "agent"
                if candidate["owner_user_id"] and not is_agent:
                    insert("task_assignees", {"task_id": task_id, "user_id": candidate["owner_user_id"], "is_primary": True})
                result.append({"task_id": task_id, "created": True, "is_agent": is_agent})
        return result

    def _slack_assert_admin(self, workspace_id: str | None, actor_id: str | None) -> None:
        row = self.conn.execute(
            "SELECT role FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
            (workspace_id, actor_id),
        ).fetchone()
        if not row or row["role"] not in ("owner", "admin"):
            raise APIError({"code": "42501", "message": "insufficient_privilege"})

    def _rpc_slack_begin_state(self, params: dict) -> None:
        with self.lock:
            self._slack_assert_admin(params.get("p_workspace_id"), params.get("p_actor_id"))
            now = datetime.now(UTC).isoformat()
            self.conn.execute("DELETE FROM slack_oauth_states WHERE expires_at < ?", (now,))
            exp = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
            self.conn.execute(
                "INSERT INTO slack_oauth_states(state_hash, workspace_id, user_id, expires_at) VALUES (?, ?, ?, ?)",
                (params["p_state_hash"], params["p_workspace_id"], params["p_actor_id"], exp),
            )

    def _rpc_slack_consume_state(self, params: dict) -> dict | None:
        with self.lock:
            now = datetime.now(UTC).isoformat()
            row = self.conn.execute(
                "DELETE FROM slack_oauth_states WHERE state_hash = ? AND expires_at > ? RETURNING *",
                (params.get("p_state_hash"), now),
            ).fetchone()
            if not row:
                return None
            self._slack_assert_admin(row["workspace_id"], row["user_id"])
            return dict(row)

    def _rpc_slack_complete_install(self, params: dict) -> str:
        ws_id = params["p_workspace_id"]
        actor_id = params["p_actor_id"]
        team_id = params["p_slack_team_id"]
        with self.lock:
            self._slack_assert_admin(ws_id, actor_id)
            conflict = self.conn.execute(
                "SELECT workspace_id FROM slack_installations "
                "WHERE slack_team_id = ? AND status = 'active' AND workspace_id <> ?",
                (team_id, ws_id),
            ).fetchone()
            if conflict:
                raise APIError({"code": "23505", "message": "Slack workspace already connected"})
            prev = self.conn.execute(
                "SELECT slack_team_id FROM slack_installations WHERE workspace_id = ?",
                (ws_id,),
            ).fetchone()
            if prev and prev["slack_team_id"] != team_id:
                for tbl in (
                    "slack_member_mappings",
                    "slack_channel_mappings",
                    "slack_meeting_threads",
                    "slack_link_codes",
                    "slack_chat_drafts",
                ):
                    self.conn.execute(f"DELETE FROM {tbl} WHERE workspace_id = ?", (ws_id,))
            self.conn.execute(
                "UPDATE notification_outbox "
                "SET status = 'skipped', last_error = 'installation_replaced', processed_at = ? "
                "WHERE workspace_id = ? AND status IN ('pending', 'failed')",
                (datetime.now(UTC).isoformat(), ws_id),
            )
            install_id = str(uuid.uuid4())
            now = datetime.now(UTC).isoformat()
            self.conn.execute(
                """INSERT INTO slack_installations(
                     id, workspace_id, slack_team_id, slack_team_name, slack_enterprise_id,
                     bot_user_id, app_id, scopes, encrypted_bot_token, encrypted_refresh_token,
                     token_expires_at, generation, status, installed_by, authed_slack_user_id, last_verified_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'active', ?, ?, ?)
                   ON CONFLICT(workspace_id) DO UPDATE SET
                     slack_team_id = excluded.slack_team_id,
                     slack_team_name = excluded.slack_team_name,
                     slack_enterprise_id = excluded.slack_enterprise_id,
                     bot_user_id = excluded.bot_user_id,
                     app_id = excluded.app_id,
                     scopes = excluded.scopes,
                     encrypted_bot_token = excluded.encrypted_bot_token,
                     encrypted_refresh_token = excluded.encrypted_refresh_token,
                     token_expires_at = excluded.token_expires_at,
                     generation = slack_installations.generation + 1,
                     status = 'active',
                     installed_by = excluded.installed_by,
                     authed_slack_user_id = excluded.authed_slack_user_id,
                     last_error = NULL,
                     last_verified_at = excluded.last_verified_at""",
                (
                    install_id, ws_id, team_id, params["p_slack_team_name"], params.get("p_slack_enterprise_id"),
                    params["p_bot_user_id"], params.get("p_app_id"), params.get("p_scopes", ""),
                    params["p_encrypted_bot_token"], params.get("p_encrypted_refresh_token"),
                    params.get("p_token_expires_at"), actor_id, params.get("p_authed_slack_user_id"), now,
                ),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO slack_notification_settings(workspace_id) VALUES (?)",
                (ws_id,),
            )
            row = self.conn.execute("SELECT id FROM slack_installations WHERE workspace_id = ?", (ws_id,)).fetchone()
            return row["id"]

    def _rpc_slack_create_link_code(self, params: dict) -> str:
        ws_id = params["p_workspace_id"]
        uid = params["p_user_id"]
        with self.lock:
            member = self.conn.execute(
                "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (ws_id, uid),
            ).fetchone()
            if not member:
                raise APIError({"code": "42501", "message": "insufficient_privilege"})
            now = datetime.now(UTC).isoformat()
            self.conn.execute(
                "DELETE FROM slack_link_codes WHERE (workspace_id = ? AND user_id = ?) OR expires_at < ?",
                (ws_id, uid, now),
            )
            exp = (datetime.now(UTC) + timedelta(minutes=int(params.get("p_ttl_minutes") or 10))).isoformat()
            self.conn.execute(
                "INSERT INTO slack_link_codes(id, code_hash, workspace_id, user_id, slack_team_id, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), params["p_code_hash"], ws_id, uid, params["p_slack_team_id"], exp),
            )
            return exp

    def _rpc_slack_consume_link_code(self, params: dict) -> dict:
        with self.lock:
            now = datetime.now(UTC).isoformat()
            row = self.conn.execute(
                "UPDATE slack_link_codes SET consumed_at = ? "
                "WHERE code_hash = ? AND slack_team_id = ? AND consumed_at IS NULL AND expires_at > ? "
                "RETURNING *",
                (now, params["p_code_hash"], params["p_slack_team_id"], now),
            ).fetchone()
            if not row:
                return {"ok": False, "error": "invalid_or_expired"}
            member = self.conn.execute(
                "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (row["workspace_id"], row["user_id"]),
            ).fetchone()
            if not member:
                return {"ok": False, "error": "not_a_member"}
            conflict = self.conn.execute(
                "SELECT user_id FROM slack_member_mappings "
                "WHERE workspace_id = ? AND slack_team_id = ? AND slack_user_id = ? "
                "AND status = 'verified' AND user_id <> ?",
                (row["workspace_id"], params["p_slack_team_id"], params["p_slack_user_id"], row["user_id"]),
            ).fetchone()
            if conflict:
                return {"ok": False, "error": "slack_user_already_linked"}
            return {
                "ok": True,
                "workspace_id": row["workspace_id"],
                "user_id": row["user_id"],
                "slack_team_id": row["slack_team_id"],
            }

    def _rpc_slack_claim_outbox_batch(self, params: dict) -> list[dict]:
        with self.lock:
            now = datetime.now(UTC).isoformat()
            stale = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
            ws_id = params.get("p_workspace_id")
            limit = int(params.get("p_limit") or 25)
            sql = """SELECT id FROM notification_outbox
                     WHERE (? IS NULL OR workspace_id = ?)
                       AND ((status IN ('pending', 'failed') AND next_attempt_at <= ?)
                         OR (status = 'processing' AND locked_at < ?))
                     ORDER BY next_attempt_at ASC, created_at ASC LIMIT ?"""
            due = self.conn.execute(sql, (ws_id, ws_id, now, stale, limit)).fetchall()
            claimed = []
            for d in due:
                row = self.conn.execute(
                    "UPDATE notification_outbox SET status = 'processing', locked_at = ?, locked_by = ? "
                    "WHERE id = ? RETURNING *",
                    (now, params["p_worker_id"], d["id"]),
                ).fetchone()
                if row:
                    item = dict(row)
                    if isinstance(item.get("payload"), str):
                        item["payload"] = json.loads(item["payload"])
                    claimed.append(item)
            return claimed

    def _rpc_slack_claim_chat_draft(self, params: dict) -> dict | None:
        with self.lock:
            now = datetime.now(UTC).isoformat()
            row = self.conn.execute(
                "DELETE FROM slack_chat_drafts WHERE id = ? AND workspace_id = ? AND user_id = ? AND expires_at > ? "
                "RETURNING *",
                (params["p_draft_id"], params["p_workspace_id"], params["p_actor_id"], now),
            ).fetchone()
            return dict(row) if row else None

    def _get_user(self, token: str):
        rows = self.table("profiles").eq("id", token).execute().data
        return SimpleNamespace(user=SimpleNamespace(id=rows[0]["id"], email=rows[0]["email"]) if rows else None)

    def rows(self, table: str, **eq) -> list[dict]:
        """Test helper: SELECT * FROM table WHERE k = v ..."""
        q = self.table(table)
        for k, v in eq.items():
            q = q.eq(k, v)
        return q.execute().data
