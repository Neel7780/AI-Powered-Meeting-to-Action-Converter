"""Production-style migration upgrade verification test.

Verifies:
1. Supabase migration history consistency: all migration versions are unique and monotonic.
2. The chat migration has a fresh, unique timestamp version (20261121000000) that does not
   collide with meeting speaker mapping (20261118000000) or any other migration on main.
3. The migration file has no explicit BEGIN/COMMIT statements, letting the Supabase runner
   manage the transaction and record the migration version atomically.
4. Simulates the Supabase CLI runner upgrade flow against the complete migration sequence.
"""

from pathlib import Path
import re
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "supabase" / "migrations"


def extract_migration_version(filename: str) -> str:
    match = re.match(r"^(\d+)_", filename)
    if not match:
        raise ValueError(f"Invalid migration filename format: {filename}")
    return match.group(1)


def test_migration_versions_unique_and_no_collision():
    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"), key=lambda p: p.name)
    assert len(migration_files) >= 10

    seen_versions: dict[str, str] = {}
    for mf in migration_files:
        version = extract_migration_version(mf.name)
        if version in seen_versions:
            pytest.fail(
                f"Duplicate migration version {version} detected in {mf.name} "
                f"and {seen_versions[version]}. Supabase schema_migrations will fail!"
            )
        seen_versions[version] = mf.name

    # Check chat migration specifically
    assert "20261121000000" in seen_versions, "20261121000000_slack_chat_system.sql must exist"
    assert seen_versions["20261121000000"] == "20261121000000_slack_chat_system.sql"

    # Check advanced chat features migration specifically
    assert "20261122000000" in seen_versions, "20261122000000_chat_advanced_features.sql must exist"
    assert seen_versions["20261122000000"] == "20261122000000_chat_advanced_features.sql"

    # Check mention notifications migration specifically
    assert "20261202000000" in seen_versions, "20261202000000_chat_mention_notifications.sql must exist"
    assert seen_versions["20261202000000"] == "20261202000000_chat_mention_notifications.sql"

    # Verify 20261118000000 is uniquely assigned to meeting_speaker_mapping
    assert seen_versions["20261118000000"] == "20261118000000_meeting_speaker_mapping.sql"


def test_chat_migration_runner_manages_transaction():
    for mig_filename in (
        "20261121000000_slack_chat_system.sql",
        "20261122000000_chat_advanced_features.sql",
        "20261202000000_chat_mention_notifications.sql",
    ):
        chat_mig = MIGRATIONS_DIR / mig_filename
        assert chat_mig.exists(), f"Chat migration missing at {chat_mig}"

        content = chat_mig.read_text(encoding="utf-8")
        content_lower = content.lower()

        # The runner must manage the transaction; standalone begin/commit must NOT be in the script
        assert "begin;" not in content_lower, f"Explicit 'begin;' found in {mig_filename}. Runner must manage transaction."
        assert "commit;" not in content_lower, f"Explicit 'commit;' found in {mig_filename}. Runner must manage transaction."


def test_chat_advanced_features_migration_helper_signature_and_security():
    """Verify 20261122000000_chat_advanced_features.sql uses the 1-argument helper and enforces constraints."""
    mig = MIGRATIONS_DIR / "20261122000000_chat_advanced_features.sql"
    assert mig.exists(), f"Missing {mig}"

    sql = mig.read_text(encoding="utf-8")
    sql_lower = sql.lower()

    # Blocker 1: Must use 1-argument helper matching Phase 0 definition (prevents SQLSTATE 42883)
    assert "private.user_can_access_conversation(conversation_id)" in sql_lower
    assert "private.user_can_access_conversation(conversation_id," not in sql_lower

    # Blocker 2: Direct writes revoked from authenticated role
    assert "revoke all on table public.conversation_pins from public, anon, authenticated;" in sql_lower
    assert "grant select on table public.conversation_pins to authenticated;" in sql_lower
    assert "grant all on table public.conversation_pins to service_role;" in sql_lower
    assert "create policy conversation_pins_insert" not in sql_lower
    assert "create policy conversation_pins_delete" not in sql_lower

    # Foreign key constraints linking message, conversation, and workspace
    assert "foreign key (conversation_id, workspace_id)" in sql_lower
    assert "references public.conversations(id, workspace_id)" in sql_lower
    assert "foreign key (message_id, conversation_id, workspace_id)" in sql_lower
    assert "references public.messages(id, conversation_id, workspace_id)" in sql_lower


def test_simulate_production_migration_runner_upgrade():
    """Simulates Supabase CLI `supabase db push --include-all` migration runner."""
    schema_migrations_table: set[str] = set()

    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"), key=lambda p: p.name)

    # 1. Existing baseline migrations already recorded on production main
    baseline_versions = [
        "0001", "0002", "0003", "0004", "0005", "0006", "0007",
        "20261104170746", "20261114000000", "20261114000001",
        "20261117094527", "20261118000000", "20261118151500",
        "20261119000000"
    ]
    for bv in baseline_versions:
        schema_migrations_table.add(bv)

    # 2. Simulate upgrade push
    pending_to_apply = []
    for mf in migration_files:
        ver = extract_migration_version(mf.name)
        if ver not in schema_migrations_table:
            pending_to_apply.append(mf)

    # The chat migration must be in the pending list and successfully recordable
    chat_file = MIGRATIONS_DIR / "20261121000000_slack_chat_system.sql"
    assert chat_file in pending_to_apply

    for mf in pending_to_apply:
        ver = extract_migration_version(mf.name)
        # Runner executes migration inside a managed transaction:
        # BEGIN -> execute SQL -> INSERT INTO schema_migrations -> COMMIT
        sql = mf.read_text(encoding="utf-8")
        assert len(sql.strip()) > 0

        # Verify no duplicate key error on insert
        assert ver not in schema_migrations_table, f"Version {ver} collision during upgrade!"
        schema_migrations_table.add(ver)

    # Verify chat and workspace management migration versions were recorded successfully
    assert "20261121000000" in schema_migrations_table
    assert "20261122000000" in schema_migrations_table
    assert "20261201000000" in schema_migrations_table
    assert "20261202000000" in schema_migrations_table
    assert "20261202120000" in schema_migrations_table


def test_mention_notifications_migration_idempotency_and_no_swallow():
    """Verify trigger and API share exact idempotency_key format and trigger does not swallow DB errors."""
    mig = MIGRATIONS_DIR / "20261202000000_chat_mention_notifications.sql"
    assert mig.exists(), f"Missing {mig}"
    sql_lower = mig.read_text(encoding="utf-8").lower()

    assert "alter type public.notification_event add value if not exists 'chat_mention'" in sql_lower
    assert "alter publication supabase_realtime add table public.notifications" in sql_lower
    assert "'chat_mention:' || new.id::text || ':' || v_candidate.user_id::text" in sql_lower
    assert "on conflict (idempotency_key) do nothing" in sql_lower
    assert "as restrictive for all to authenticated" in sql_lower
    assert "or private.user_can_access_conversation(conversation_id)" in sql_lower
    assert "exception when others" not in sql_lower
    assert "exception\n  when others" not in sql_lower


def test_workspace_management_migration_reconciles_multi_owners_before_unique_index():
    ws_mig = MIGRATIONS_DIR / "20261201000000_workspace_management.sql"
    assert ws_mig.exists(), f"Workspace management migration missing at {ws_mig}"

    sql = ws_mig.read_text(encoding="utf-8")
    sql_lower = sql.lower()

    assert "begin;" not in sql_lower
    assert "commit;" not in sql_lower

    reconcile_pos = sql_lower.find("with ranked_owners as")
    unique_idx_pos = sql_lower.find("workspace_members_single_owner_uq")
    assert reconcile_pos != -1, "Missing multi-owner reconciliation before unique index"
    assert unique_idx_pos != -1, "Missing workspace_members_single_owner_uq index"
    assert reconcile_pos < unique_idx_pos, "Reconciliation must execute before creating unique index"

    assert "if p_new_role = 'owner' then" in sql_lower
    assert "if v_target_old_role = 'owner' and p_new_role <> 'owner' then" in sql_lower
    assert "if old.role = 'owner' then" in sql_lower
    assert "app.transferring_ownership_ws_id" in sql_lower
    assert "app.deleting_workspace_id" in sql_lower
    assert "revoke delete on public.workspaces from public, anon, authenticated;" in sql_lower
    assert "grant execute on function public.delete_workspace(uuid, uuid) to service_role;" in sql_lower
    assert "grant execute on function public.transfer_workspace_ownership(uuid, uuid, uuid) to service_role;" in sql_lower


def test_workspace_invite_codes_migration_security():
    """Verify 20261202120000_workspace_invite_codes.sql has no explicit begin/commit, locks rows, rate-limits, and shares one DB path."""
    mig = MIGRATIONS_DIR / "20261202120000_workspace_invite_codes.sql"
    assert mig.exists(), f"Missing {mig}"

    sql = mig.read_text(encoding="utf-8")
    sql_lower = sql.lower()

    assert "begin;" not in sql_lower
    assert "commit;" not in sql_lower
    assert "private.workspace_join_attempts" in sql_lower
    assert "private.join_workspace_by_code_for_user" in sql_lower
    assert "private.regenerate_workspace_invite_code_for_user" in sql_lower
    assert "private.get_workspace_invite_code_for_user" in sql_lower
    assert "for share" in sql_lower
    assert "for update" in sql_lower
    assert "pg_advisory_xact_lock" in sql_lower
    assert "revoke execute on function public.join_workspace_by_code(text) from public, anon;" in sql_lower
    assert "grant execute on function public.join_workspace_by_code(text) to authenticated;" in sql_lower
    assert "grant execute on function public.service_join_workspace_by_code(uuid, text) to service_role;" in sql_lower
    assert "grant execute on function public.service_get_workspace_invite_code(uuid, uuid) to service_role;" in sql_lower
    assert "grant execute on function public.service_regenerate_workspace_invite_code(uuid, uuid) to service_role;" in sql_lower


def test_group_dm_participant_key_and_atomic_rpc_migration():
    """Verify 20261203000000 migration adds canonical key, unique index, advisory lock, atomic inserts, and least-privilege grants."""
    mig = MIGRATIONS_DIR / "20261203000000_group_dm_participant_key_and_atomic_rpc.sql"
    assert mig.exists(), f"Missing {mig}"

    sql_lower = mig.read_text(encoding="utf-8").lower()
    assert "begin;" not in sql_lower
    assert "commit;" not in sql_lower
    assert "add column if not exists participant_key text" in sql_lower
    assert "create unique index if not exists conversations_workspace_group_dm_participant_key_uq" in sql_lower
    assert "on public.conversations (workspace_id, participant_key)" in sql_lower
    assert "private.canonical_group_participant_key" in sql_lower
    assert "private.get_or_create_group_dm_for_user" in sql_lower
    assert "pg_advisory_xact_lock" in sql_lower
    assert "on conflict (workspace_id, participant_key)" in sql_lower
    assert "grant  execute on function public.get_or_create_group_dm_conversation(uuid, uuid[], text) to authenticated, service_role;" in sql_lower
    assert "revoke execute on function public.service_get_or_create_group_dm_conversation(uuid, uuid, uuid[], text) from public, anon, authenticated;" in sql_lower
    assert "grant  execute on function public.service_get_or_create_group_dm_conversation(uuid, uuid, uuid[], text) to service_role;" in sql_lower
    # Custom topic must not be included in participant_key
    assert "v_participant_key := 'gdm:' || array_to_string(v_sorted_texts, ':');" in sql_lower
    # Both backfill and legacy RPC lookup must filter on is_private = true to match CHECK constraint
    assert "and c.is_private = true\n    and c.participant_key is null" in sql_lower
    assert "and c.type = 'dm'\n     and c.is_private = true" in sql_lower


def test_github_agent_migration_persists_expected_commit_sha():
    mig = MIGRATIONS_DIR / "20261203100000_github_agent_ai_tasks.sql"
    assert mig.exists(), f"Missing {mig}"

    sql_lower = mig.read_text(encoding="utf-8").lower()
    assert "add column if not exists expected_commit_sha text" in sql_lower
    assert "github_chat_drafts_commit_sha_check" in sql_lower
    assert "p_expected_commit_sha text default null" in sql_lower
    assert "public.github_chat_release_draft(uuid, uuid, uuid, boolean, text)" in sql_lower
    assert "from public, anon, authenticated;" in sql_lower
    assert "to service_role;" in sql_lower


def test_slack_integration_migration_security_and_constraints():
    mig = MIGRATIONS_DIR / "20261204000000_slack_integration.sql"
    assert mig.exists(), f"Missing {mig}"

    raw_sql = mig.read_text(encoding="utf-8")
    sql_lower = raw_sql.lower()
    assert "\nbegin;" not in sql_lower and not sql_lower.startswith("begin;")
    assert "\ncommit;" not in sql_lower

    for table in (
        "slack_installations",
        "slack_oauth_states",
        "slack_member_mappings",
        "slack_link_codes",
        "slack_channel_mappings",
        "slack_notification_settings",
        "slack_meeting_threads",
        "notification_outbox",
        "slack_delivery_history",
        "slack_chat_drafts",
        "slack_event_receipts",
    ):
        assert f"'{table}'" in sql_lower or f"public.{table}" in sql_lower

    assert "enable row level security" in sql_lower
    assert "revoke all on public.%i from public, anon, authenticated" in sql_lower
    assert "grant all on public.%i to service_role" in sql_lower
    assert "revoke all on function %s from public, anon, authenticated" in sql_lower
    assert "grant execute on function %s to service_role" in sql_lower
    assert "on delete cascade" in sql_lower
    assert "add column if not exists slack_delivery_required boolean" in sql_lower
    assert "add column if not exists slack_delivery_status text" in sql_lower
    assert "generation bigint not null default 1" in sql_lower
    assert "slack_team_id text," in sql_lower
    assert "installation_generation bigint," in sql_lower
    assert "tasks_enqueue_slack_outbox" in sql_lower
    assert "workspace_members_enqueue_slack_match" in sql_lower
