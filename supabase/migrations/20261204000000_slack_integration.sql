-- ==============================================================================
-- 20261204000000_slack_integration.sql
-- Multi-tenant workspace-level Slack OAuth, verified member identity mapping,
-- channel discovery, durable notification outbox, meeting threads, delivery
-- history, Slack agent drafts, and atomic task/membership outbox triggers.
-- All Slack tables are backend-only (service_role); credentials stay off-client.
-- ==============================================================================

-- 1. Extend public.tasks additively for optional Slack deliverable tracking
alter table public.tasks
  add column if not exists slack_delivery_required boolean not null default false,
  add column if not exists slack_delivery_status text
    check (slack_delivery_status is null or slack_delivery_status in ('pending', 'sent', 'failed'));

-- 2. Workspace-level Slack OAuth installations (1:1 per ActionPulse workspace)
create table if not exists public.slack_installations (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null unique references public.workspaces(id) on delete cascade,
  slack_team_id text not null,
  slack_team_name text not null,
  slack_enterprise_id text,
  bot_user_id text not null,
  app_id text,
  scopes text not null default '',
  encrypted_bot_token text not null default '',
  encrypted_refresh_token text,
  token_expires_at timestamptz,
  generation bigint not null default 1 check (generation >= 1),
  status text not null default 'active' check (status in ('active', 'revoked', 'disconnected')),
  installed_by uuid references auth.users(id) on delete set null,
  authed_slack_user_id text,
  last_error text,
  last_verified_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create unique index if not exists slack_installations_active_team_uq
  on public.slack_installations(slack_team_id)
  where status = 'active';

create index if not exists slack_installations_team_idx
  on public.slack_installations(slack_team_id);

-- 3. Short-lived single-use OAuth states bound to user + workspace
create table if not exists public.slack_oauth_states (
  state_hash text primary key check (length(state_hash) = 64),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  expires_at timestamptz not null default (now() + interval '10 minutes'),
  created_at timestamptz not null default now(),
  foreign key (workspace_id, user_id)
    references public.workspace_members(workspace_id, user_id) on delete cascade
);

create index if not exists slack_oauth_states_expires_idx
  on public.slack_oauth_states(expires_at);

-- 4. Workspace-scoped ActionPulse <-> Slack member identity mappings
create table if not exists public.slack_member_mappings (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  slack_team_id text not null,
  slack_user_id text,
  slack_username text,
  slack_display_name text,
  slack_email text,
  status text not null default 'verified' check (status in ('verified', 'suggested', 'unlinked')),
  match_source text not null default 'manual_code'
    check (match_source in ('auto_email', 'manual_code', 'admin_suggested', 'unlinked')),
  verified_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (workspace_id, user_id),
  foreign key (workspace_id, user_id)
    references public.workspace_members(workspace_id, user_id) on delete cascade,
  constraint slack_member_mappings_verified_chk check (
    status <> 'verified' or (slack_user_id is not null and verified_at is not null)
  )
);

create unique index if not exists slack_member_mappings_verified_team_user_uq
  on public.slack_member_mappings(workspace_id, slack_team_id, slack_user_id)
  where slack_user_id is not null and status = 'verified';

create index if not exists slack_member_mappings_team_user_idx
  on public.slack_member_mappings(slack_team_id, slack_user_id)
  where slack_user_id is not null;

-- 5. Short-lived single-use verification codes for `/actionpulse link CODE`
create table if not exists public.slack_link_codes (
  id uuid primary key default gen_random_uuid(),
  code_hash text not null unique check (length(code_hash) = 64),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  slack_team_id text not null,
  expires_at timestamptz not null default (now() + interval '10 minutes'),
  consumed_at timestamptz,
  created_at timestamptz not null default now(),
  foreign key (workspace_id, user_id)
    references public.workspace_members(workspace_id, user_id) on delete cascade
);

create index if not exists slack_link_codes_user_idx
  on public.slack_link_codes(workspace_id, user_id);

-- 6. Discovered Slack channels per workspace (respects private & bot membership)
create table if not exists public.slack_channel_mappings (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  slack_team_id text not null,
  channel_id text not null,
  channel_name text not null,
  is_private boolean not null default false,
  is_member boolean not null default false,
  is_archived boolean not null default false,
  purpose text,
  last_synced_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (workspace_id, channel_id)
);

create index if not exists slack_channel_mappings_ws_idx
  on public.slack_channel_mappings(workspace_id, is_archived, is_member);

-- 7. Workspace-level Slack notification routing & feature preferences
create table if not exists public.slack_notification_settings (
  workspace_id uuid primary key references public.workspaces(id) on delete cascade,
  default_channel_id text,
  default_channel_name text,
  event_channels jsonb not null default '{}'::jsonb,
  enabled_events jsonb not null default (
    '{"meeting_approved":true,"task_assigned":true,"task_started":true,"human_task_completed":true,'
    || '"ai_task_completed":true,"task_blocked":true,"task_reopened":true,"deadline_approaching":true,'
    || '"task_overdue":true,"dependency_resolved":true,"ai_execution_failed":true,'
    || '"all_meeting_tasks_completed":true,"daily_progress_digest":false}'
  )::jsonb,
  event_destinations jsonb not null default (
    '{"meeting_approved":"channel","task_assigned":"dm","task_started":"thread","human_task_completed":"thread",'
    || '"ai_task_completed":"thread","task_blocked":"both","task_reopened":"thread","deadline_approaching":"dm",'
    || '"task_overdue":"dm","dependency_resolved":"dm","ai_execution_failed":"both",'
    || '"all_meeting_tasks_completed":"thread","daily_progress_digest":"channel"}'
  )::jsonb,
  use_meeting_threads boolean not null default true,
  allow_agent_slack_posts boolean not null default true,
  daily_digest_enabled boolean not null default false,
  daily_digest_hour_utc smallint not null default 9 check (daily_digest_hour_utc between 0 and 23),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 8. Parent Slack message per approved meeting for thread_ts replies
create table if not exists public.slack_meeting_threads (
  meeting_id uuid primary key references public.meetings(id) on delete cascade,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  slack_team_id text not null,
  channel_id text not null,
  thread_ts text not null,
  summary_posted_at timestamptz not null default now(),
  completion_posted_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists slack_meeting_threads_ws_idx
  on public.slack_meeting_threads(workspace_id);

-- 9. Durable persistent notification & async event outbox
create table if not exists public.notification_outbox (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  event_type text not null,
  entity_type text not null,
  entity_id uuid,
  actor_user_id uuid references auth.users(id) on delete set null,
  target_user_id uuid references auth.users(id) on delete set null,
  target_channel_id text,
  slack_team_id text,
  installation_generation bigint,
  payload jsonb not null default '{}'::jsonb,
  idempotency_key text not null unique,
  status text not null default 'pending'
    check (status in ('pending', 'processing', 'sent', 'failed', 'permanently_failed', 'skipped')),
  attempts integer not null default 0 check (attempts >= 0),
  max_attempts integer not null default 5 check (max_attempts between 1 and 20),
  next_attempt_at timestamptz not null default now(),
  locked_at timestamptz,
  locked_by text,
  last_error text,
  processed_at timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists notification_outbox_due_idx
  on public.notification_outbox(next_attempt_at)
  where status in ('pending', 'failed');

create index if not exists notification_outbox_processing_idx
  on public.notification_outbox(locked_at)
  where status = 'processing';

create index if not exists notification_outbox_ws_idx
  on public.notification_outbox(workspace_id, created_at desc);

-- 10. Slack delivery audit & history log
create table if not exists public.slack_delivery_history (
  id uuid primary key default gen_random_uuid(),
  outbox_id uuid references public.notification_outbox(id) on delete set null,
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  slack_team_id text,
  event_type text not null,
  destination_type text not null check (destination_type in ('channel', 'thread', 'dm', 'ephemeral', 'response_url')),
  destination_id text not null,
  message_ts text,
  thread_ts text,
  status text not null check (status in ('sent', 'failed', 'skipped')),
  error_code text,
  error_message text,
  http_status integer,
  retry_after_seconds integer,
  idempotency_key text,
  created_at timestamptz not null default now()
);

create index if not exists slack_delivery_history_ws_idx
  on public.slack_delivery_history(workspace_id, created_at desc);

-- 11. Pending human-confirmed Slack drafts created by AI Copilot / GitHub Agent
create table if not exists public.slack_chat_drafts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  action text not null check (action in ('send_message', 'notify_member', 'publish_report')),
  channel_id text,
  channel_name text,
  target_user_id uuid references auth.users(id) on delete cascade,
  target_label text,
  title text,
  body text not null check (length(btrim(body)) between 1 and 4000),
  repository_id bigint,
  task_id uuid references public.tasks(id) on delete set null,
  expires_at timestamptz not null default (now() + interval '5 minutes'),
  created_at timestamptz not null default now(),
  foreign key (workspace_id, user_id)
    references public.workspace_members(workspace_id, user_id) on delete cascade
);

create index if not exists slack_chat_drafts_user_idx
  on public.slack_chat_drafts(workspace_id, user_id, expires_at);

-- 12. Deduplication receipts for incoming Slack Events API payloads
create table if not exists public.slack_event_receipts (
  event_id text primary key,
  slack_team_id text not null,
  event_type text not null,
  received_at timestamptz not null default now()
);

create index if not exists slack_event_receipts_received_idx
  on public.slack_event_receipts(received_at);

-- 13. Security: Enable RLS and lock all Slack tables to service_role only
do $$
declare t text;
begin
  foreach t in array array[
    'slack_installations',
    'slack_oauth_states',
    'slack_member_mappings',
    'slack_link_codes',
    'slack_channel_mappings',
    'slack_notification_settings',
    'slack_meeting_threads',
    'notification_outbox',
    'slack_delivery_history',
    'slack_chat_drafts',
    'slack_event_receipts'
  ]
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from public, anon, authenticated', t);
    execute format('grant all on public.%I to service_role', t);
  end loop;
end $$;

-- 14. Updated_at triggers
do $$
declare t text;
begin
  foreach t in array array[
    'slack_installations',
    'slack_member_mappings',
    'slack_channel_mappings',
    'slack_notification_settings',
    'slack_meeting_threads',
    'notification_outbox'
  ]
  loop
    execute format('drop trigger if exists %I_set_updated_at on public.%I', t, t);
    execute format(
      'create trigger %I_set_updated_at before update on public.%I for each row execute function private.set_updated_at()',
      t, t
    );
  end loop;
end $$;

-- 15. Service-role helper & transactional RPCs
create or replace function public.slack_assert_admin(p_workspace_id uuid, p_actor_id uuid)
returns void
language plpgsql
security invoker
set search_path = ''
as $$
begin
  perform 1
  from public.workspace_members
  where workspace_id = p_workspace_id
    and user_id = p_actor_id
    and role::text in ('owner', 'admin')
  for share;
  if not found then
    raise insufficient_privilege;
  end if;
end;
$$;

create or replace function public.slack_audit(
  p_workspace_id uuid,
  p_actor_id uuid,
  p_action text,
  p_target_id uuid default null,
  p_details jsonb default '{}'::jsonb
)
returns void
language sql
set search_path = ''
as $$
  insert into audit.audit_log(workspace_id, actor_id, action_type, target_table, target_id, status, new_data)
  values (
    p_workspace_id,
    p_actor_id,
    'slack.' || p_action,
    'slack_installations',
    p_target_id,
    'success',
    coalesce(p_details, '{}'::jsonb)
  );
$$;

create or replace function public.slack_begin_oauth_state(
  p_workspace_id uuid,
  p_actor_id uuid,
  p_state_hash text
)
returns void
language plpgsql
set search_path = ''
as $$
begin
  perform public.slack_assert_admin(p_workspace_id, p_actor_id);
  delete from public.slack_oauth_states where expires_at < clock_timestamp();
  insert into public.slack_oauth_states(state_hash, workspace_id, user_id)
  values (p_state_hash, p_workspace_id, p_actor_id);
end;
$$;

create or replace function public.slack_consume_oauth_state(p_state_hash text)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  s public.slack_oauth_states;
begin
  delete from public.slack_oauth_states
  where state_hash = p_state_hash
    and expires_at > clock_timestamp()
  returning * into s;
  if not found then
    return null;
  end if;
  perform public.slack_assert_admin(s.workspace_id, s.user_id);
  return to_jsonb(s);
end;
$$;

create or replace function public.slack_complete_installation(
  p_workspace_id uuid,
  p_actor_id uuid,
  p_slack_team_id text,
  p_slack_team_name text,
  p_slack_enterprise_id text,
  p_bot_user_id text,
  p_app_id text,
  p_scopes text,
  p_encrypted_bot_token text,
  p_encrypted_refresh_token text default null,
  p_token_expires_at timestamptz default null,
  p_authed_slack_user_id text default null
)
returns uuid
language plpgsql
set search_path = ''
as $$
declare
  v_install_id uuid;
  v_prev_team_id text;
begin
  perform pg_advisory_xact_lock(hashtext(p_slack_team_id));
  perform public.slack_assert_admin(p_workspace_id, p_actor_id);

  if exists (
    select 1 from public.slack_installations
    where slack_team_id = p_slack_team_id
      and status = 'active'
      and workspace_id <> p_workspace_id
  ) then
    raise exception 'This Slack workspace is already connected to another ActionPulse workspace.'
      using errcode = '23505';
  end if;

  select slack_team_id into v_prev_team_id
  from public.slack_installations
  where workspace_id = p_workspace_id;

  if v_prev_team_id is not null and v_prev_team_id <> p_slack_team_id then
    delete from public.slack_member_mappings where workspace_id = p_workspace_id;
    delete from public.slack_channel_mappings where workspace_id = p_workspace_id;
    delete from public.slack_meeting_threads where workspace_id = p_workspace_id;
    delete from public.slack_link_codes where workspace_id = p_workspace_id;
    delete from public.slack_chat_drafts where workspace_id = p_workspace_id;
    update public.slack_notification_settings
      set default_channel_id = null,
          default_channel_name = null,
          event_channels = '{}'::jsonb
      where workspace_id = p_workspace_id;
  end if;

  -- Cancel queued or retry-pending outbox jobs bound to any prior team or installation generation.
  update public.notification_outbox
    set status = 'skipped',
        last_error = 'installation_replaced',
        processed_at = clock_timestamp(),
        updated_at = clock_timestamp()
    where workspace_id = p_workspace_id
      and status in ('pending', 'failed');

  insert into public.slack_installations (
    workspace_id, slack_team_id, slack_team_name, slack_enterprise_id,
    bot_user_id, app_id, scopes, encrypted_bot_token, encrypted_refresh_token,
    token_expires_at, generation, status, installed_by, authed_slack_user_id, last_error, last_verified_at
  ) values (
    p_workspace_id, p_slack_team_id, p_slack_team_name, p_slack_enterprise_id,
    p_bot_user_id, p_app_id, p_scopes, p_encrypted_bot_token, p_encrypted_refresh_token,
    p_token_expires_at, 1, 'active', p_actor_id, p_authed_slack_user_id, null, clock_timestamp()
  )
  on conflict (workspace_id) do update set
    slack_team_id = excluded.slack_team_id,
    slack_team_name = excluded.slack_team_name,
    slack_enterprise_id = excluded.slack_enterprise_id,
    bot_user_id = excluded.bot_user_id,
    app_id = excluded.app_id,
    scopes = excluded.scopes,
    encrypted_bot_token = excluded.encrypted_bot_token,
    encrypted_refresh_token = excluded.encrypted_refresh_token,
    token_expires_at = excluded.token_expires_at,
    generation = public.slack_installations.generation + 1,
    status = 'active',
    installed_by = excluded.installed_by,
    authed_slack_user_id = excluded.authed_slack_user_id,
    last_error = null,
    last_verified_at = clock_timestamp(),
    updated_at = clock_timestamp()
  returning id into v_install_id;

  insert into public.slack_notification_settings(workspace_id)
  values (p_workspace_id)
  on conflict (workspace_id) do nothing;

  perform public.slack_audit(
    p_workspace_id,
    p_actor_id,
    'connected',
    v_install_id,
    jsonb_build_object('slack_team_id', p_slack_team_id, 'slack_team_name', p_slack_team_name)
  );

  return v_install_id;
end;
$$;

create or replace function public.slack_create_link_code(
  p_workspace_id uuid,
  p_user_id uuid,
  p_slack_team_id text,
  p_code_hash text,
  p_ttl_minutes integer default 10
)
returns timestamptz
language plpgsql
set search_path = ''
as $$
declare
  v_expires_at timestamptz := clock_timestamp() + make_interval(mins => greatest(1, least(coalesce(p_ttl_minutes, 10), 30)));
begin
  perform 1 from public.workspace_members
  where workspace_id = p_workspace_id and user_id = p_user_id for share;
  if not found then
    raise insufficient_privilege;
  end if;

  delete from public.slack_link_codes
  where (workspace_id = p_workspace_id and user_id = p_user_id)
     or expires_at < clock_timestamp();

  insert into public.slack_link_codes(code_hash, workspace_id, user_id, slack_team_id, expires_at)
  values (p_code_hash, p_workspace_id, p_user_id, p_slack_team_id, v_expires_at);

  return v_expires_at;
end;
$$;

create or replace function public.slack_consume_link_code(
  p_code_hash text,
  p_slack_team_id text,
  p_slack_user_id text
)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  v_code public.slack_link_codes;
  v_conflict_user uuid;
begin
  update public.slack_link_codes
  set consumed_at = clock_timestamp()
  where code_hash = p_code_hash
    and slack_team_id = p_slack_team_id
    and consumed_at is null
    and expires_at > clock_timestamp()
  returning * into v_code;

  if not found then
    return jsonb_build_object('ok', false, 'error', 'invalid_or_expired');
  end if;

  if not exists (
    select 1 from public.workspace_members
    where workspace_id = v_code.workspace_id and user_id = v_code.user_id
  ) then
    return jsonb_build_object('ok', false, 'error', 'not_a_member');
  end if;

  select user_id into v_conflict_user
  from public.slack_member_mappings
  where workspace_id = v_code.workspace_id
    and slack_team_id = p_slack_team_id
    and slack_user_id = p_slack_user_id
    and status = 'verified'
    and user_id <> v_code.user_id
  limit 1;

  if v_conflict_user is not null then
    return jsonb_build_object('ok', false, 'error', 'slack_user_already_linked');
  end if;

  return jsonb_build_object(
    'ok', true,
    'workspace_id', v_code.workspace_id,
    'user_id', v_code.user_id,
    'slack_team_id', v_code.slack_team_id
  );
end;
$$;

create or replace function public.slack_claim_outbox_batch(
  p_worker_id text,
  p_limit integer default 25,
  p_workspace_id uuid default null
)
returns setof public.notification_outbox
language plpgsql
set search_path = ''
as $$
begin
  return query
  with due as (
    select id
    from public.notification_outbox
    where (p_workspace_id is null or workspace_id = p_workspace_id)
      and (
        (status in ('pending', 'failed') and next_attempt_at <= clock_timestamp())
        or (status = 'processing' and locked_at < clock_timestamp() - interval '5 minutes')
      )
    order by next_attempt_at asc, created_at asc
    limit greatest(1, least(coalesce(p_limit, 25), 100))
    for update skip locked
  )
  update public.notification_outbox o
  set status = 'processing',
      locked_at = clock_timestamp(),
      locked_by = p_worker_id,
      updated_at = clock_timestamp()
  from due
  where o.id = due.id
  returning o.*;
end;
$$;

create or replace function public.slack_claim_chat_draft(
  p_workspace_id uuid,
  p_actor_id uuid,
  p_draft_id uuid
)
returns jsonb
language plpgsql
set search_path = ''
as $$
declare
  v_draft public.slack_chat_drafts;
begin
  delete from public.slack_chat_drafts
  where id = p_draft_id
    and workspace_id = p_workspace_id
    and user_id = p_actor_id
    and expires_at > clock_timestamp()
  returning * into v_draft;

  if not found then
    return null;
  end if;
  return to_jsonb(v_draft);
end;
$$;

do $$
declare f record;
begin
  for f in select oid::regprocedure as signature from pg_proc
    where pronamespace = 'public'::regnamespace and left(proname, 6) = 'slack_'
  loop
    execute format('revoke all on function %s from public, anon, authenticated', f.signature);
    execute format('grant execute on function %s to service_role', f.signature);
  end loop;
end $$;

-- 16. Atomic Postgres triggers for tasks & workspace_members
-- Ensures even direct RLS status updates from KanbanBoard emit durable outbox rows atomically.
create or replace function private.enqueue_task_lifecycle_outbox()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ts_sec text;
  v_event text;
  v_actor uuid := auth.uid();
  v_payload jsonb;
  v_slack_team_id text;
  v_install_gen bigint;
begin
  select si.slack_team_id, si.generation
  into v_slack_team_id, v_install_gen
  from public.slack_installations si
  where si.workspace_id = new.workspace_id and si.status = 'active'
  limit 1;

  if not found then
    return new;
  end if;

  v_ts_sec := to_char(date_trunc('second', coalesce(new.updated_at, clock_timestamp()) at time zone 'UTC'), 'YYYY-MM-DD"T"HH24:MI:SS"Z"');
  v_payload := jsonb_build_object(
    'task_id', new.id,
    'meeting_id', new.meeting_id,
    'workspace_id', new.workspace_id,
    'title', new.title,
    'status', new.status,
    'execution_type', coalesce(new.execution_type, 'human'),
    'blocked_by', new.blocked_by,
    'github_pr_url', new.github_pr_url,
    'agent_run_status', new.agent_run_status
  );

  if tg_op = 'UPDATE' then
    if old.status is distinct from new.status then
      if new.status = 'in_progress' then
        v_event := 'task_started';
      elsif new.status = 'done' then
        v_event := case when coalesce(new.execution_type, 'human') = 'agent'
          then 'ai_task_completed' else 'human_task_completed' end;
      elsif new.status = 'blocked' then
        v_event := 'task_blocked';
      elsif old.status = 'done' then
        v_event := 'task_reopened';
      else
        v_event := null;
      end if;

      if v_event is not null then
        insert into public.notification_outbox(
          workspace_id, event_type, entity_type, entity_id, actor_user_id,
          slack_team_id, installation_generation, payload, idempotency_key
        ) values (
          new.workspace_id,
          v_event,
          'task',
          new.id,
          v_actor,
          v_slack_team_id,
          v_install_gen,
          v_payload || jsonb_build_object('previous_status', old.status),
          v_event || ':' || new.id::text || ':' || v_ts_sec
        )
        on conflict (idempotency_key) do nothing;
      end if;

      if old.status = 'blocked' and new.status in ('todo', 'in_progress') and new.blocked_by is not null then
        if exists (select 1 from public.tasks pt where pt.id = new.blocked_by and pt.status = 'done') then
          insert into public.notification_outbox(
            workspace_id, event_type, entity_type, entity_id, actor_user_id,
            slack_team_id, installation_generation, payload, idempotency_key
          ) values (
            new.workspace_id,
            'dependency_resolved',
            'task',
            new.id,
            v_actor,
            v_slack_team_id,
            v_install_gen,
            v_payload || jsonb_build_object('prerequisite_task_id', new.blocked_by),
            'dependency_resolved:' || new.id::text || ':' || v_ts_sec
          )
          on conflict (idempotency_key) do nothing;
        end if;
      end if;
    end if;

    if old.agent_run_status is distinct from new.agent_run_status then
      if new.agent_run_status = 'failed' then
        insert into public.notification_outbox(
          workspace_id, event_type, entity_type, entity_id, actor_user_id,
          slack_team_id, installation_generation, payload, idempotency_key
        ) values (
          new.workspace_id,
          'ai_execution_failed',
          'task',
          new.id,
          v_actor,
          v_slack_team_id,
          v_install_gen,
          v_payload,
          'ai_execution_failed:' || new.id::text || ':' || v_ts_sec
        )
        on conflict (idempotency_key) do nothing;
      elsif new.agent_run_status = 'pr_opened' and new.status <> 'done' then
        insert into public.notification_outbox(
          workspace_id, event_type, entity_type, entity_id, actor_user_id,
          slack_team_id, installation_generation, payload, idempotency_key
        ) values (
          new.workspace_id,
          'ai_task_completed',
          'task',
          new.id,
          v_actor,
          v_slack_team_id,
          v_install_gen,
          v_payload || jsonb_build_object('pr_opened', true),
          'ai_task_pr_opened:' || new.id::text || ':' || v_ts_sec
        )
        on conflict (idempotency_key) do nothing;
      end if;
    end if;
  end if;

  return new;
end;
$$;

revoke execute on function private.enqueue_task_lifecycle_outbox() from public, anon, authenticated;

drop trigger if exists tasks_enqueue_slack_outbox on public.tasks;
create trigger tasks_enqueue_slack_outbox
  after insert or update on public.tasks
  for each row execute function private.enqueue_task_lifecycle_outbox();

create or replace function private.enqueue_member_joined_slack_match()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_min text := to_char(date_trunc('minute', clock_timestamp() at time zone 'UTC'), 'YYYY-MM-DD"T"HH24:MI"Z"');
  v_slack_team_id text;
  v_install_gen bigint;
begin
  select si.slack_team_id, si.generation
  into v_slack_team_id, v_install_gen
  from public.slack_installations si
  where si.workspace_id = new.workspace_id and si.status = 'active'
  limit 1;

  if found then
    insert into public.notification_outbox(
      workspace_id, event_type, entity_type, entity_id, target_user_id,
      slack_team_id, installation_generation, payload, idempotency_key
    ) values (
      new.workspace_id,
      'member_joined',
      'workspace',
      new.workspace_id,
      new.user_id,
      v_slack_team_id,
      v_install_gen,
      jsonb_build_object('workspace_id', new.workspace_id, 'user_id', new.user_id),
      'member_joined:' || new.workspace_id::text || ':' || new.user_id::text || ':' || v_min
    )
    on conflict (idempotency_key) do nothing;
  end if;
  return new;
end;
$$;

revoke execute on function private.enqueue_member_joined_slack_match() from public, anon, authenticated;

drop trigger if exists workspace_members_enqueue_slack_match on public.workspace_members;
create trigger workspace_members_enqueue_slack_match
  after insert on public.workspace_members
  for each row execute function private.enqueue_member_joined_slack_match();

notify pgrst, 'reload schema';
