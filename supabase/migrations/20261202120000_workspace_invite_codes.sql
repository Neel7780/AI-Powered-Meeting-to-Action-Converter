-- ==============================================================================
-- 20261202120000_workspace_invite_codes.sql
-- Classroom-style unique workspace invitation codes:
--   - Unique invite_code column + backfill + auto-generation trigger
--   - Shared transactional join & rotation helpers with row-level locking
--   - Authoritative server-side rate limiting on invalid join attempts
--   - Authenticated RPCs (browser) and service_role RPCs (FastAPI) sharing one path
-- ==============================================================================

-- 1. Helper: cryptographically random, human-readable invitation code generator
-- Format: ACTION-XXXXXX (6 chars from 32-char unambiguous alphabet; omits O/0/I/1)
create or replace function private.generate_workspace_invite_code()
returns text
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  c_alphabet constant text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
  v_bytes bytea;
  v_suffix text;
  v_candidate text;
  v_attempt integer := 0;
  v_i integer;
begin
  loop
    v_attempt := v_attempt + 1;
    if v_attempt > 30 then
      raise exception 'Could not generate a unique workspace invitation code';
    end if;

    -- Bytes 0..5 of a UUIDv4 are purely CSPRNG bits; 256 % 32 = 0 (zero modulo bias)
    v_bytes := pg_catalog.uuid_send(pg_catalog.gen_random_uuid());
    v_suffix := '';
    for v_i in 0..5 loop
      v_suffix := v_suffix || pg_catalog.substr(
        c_alphabet,
        (pg_catalog.get_byte(v_bytes, v_i) % 32) + 1,
        1
      );
    end loop;

    v_candidate := 'ACTION-' || v_suffix;

    exit when not exists (
      select 1
      from public.workspaces w
      where w.invite_code = v_candidate
    );
  end loop;

  return v_candidate;
end;
$$;

revoke execute on function private.generate_workspace_invite_code() from public, anon, authenticated;

-- 2. Add invite_code column to public.workspaces and backfill existing rows
alter table public.workspaces
  add column if not exists invite_code text;

do $$
declare
  v_ws record;
begin
  for v_ws in
    select id
    from public.workspaces
    where invite_code is null or pg_catalog.btrim(invite_code) = ''
  loop
    update public.workspaces
       set invite_code = private.generate_workspace_invite_code()
     where id = v_ws.id;
  end loop;
end $$;

update public.workspaces
   set invite_code = pg_catalog.upper(pg_catalog.btrim(invite_code))
 where invite_code <> pg_catalog.upper(pg_catalog.btrim(invite_code));

alter table public.workspaces
  alter column invite_code set not null;

alter table public.workspaces
  drop constraint if exists workspaces_invite_code_chk;

alter table public.workspaces
  add constraint workspaces_invite_code_chk check (
    invite_code = pg_catalog.upper(pg_catalog.btrim(invite_code))
    and pg_catalog.char_length(invite_code) between 6 and 32
  );

create unique index if not exists workspaces_invite_code_uq
  on public.workspaces (invite_code);

-- 3. Auto-assign a unique invite_code whenever a workspace is created
create or replace function private.assign_workspace_invite_code()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if new.invite_code is null or pg_catalog.btrim(new.invite_code) = '' then
    new.invite_code := private.generate_workspace_invite_code();
  else
    new.invite_code := pg_catalog.upper(pg_catalog.btrim(new.invite_code));
  end if;
  return new;
end;
$$;

revoke execute on function private.assign_workspace_invite_code() from public, anon, authenticated;

drop trigger if exists assign_workspace_invite_code on public.workspaces;
create trigger assign_workspace_invite_code
before insert on public.workspaces
for each row execute function private.assign_workspace_invite_code();

-- 4. Lock down direct table access to invite_code from authenticated clients.
--    Only workspace admins/owners may view or regenerate invite_code via RPCs.
revoke select, update on table public.workspaces from authenticated;
grant select (id, name, retention_days, created_by, created_at, updated_at)
  on table public.workspaces to authenticated;
grant update (name, retention_days)
  on table public.workspaces to authenticated;
grant select, insert, update, delete
  on table public.workspaces to service_role;

-- 5. Authoritative rate-limit tracking table for failed join-code attempts.
--    Lives in private schema so clients cannot query or tamper with attempt records.
create table if not exists private.workspace_join_attempts (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users(id) on delete cascade,
  attempted_at timestamptz not null default now()
);

create index if not exists workspace_join_attempts_user_time_idx
  on private.workspace_join_attempts (user_id, attempted_at desc);

revoke all on table private.workspace_join_attempts from public, anon, authenticated;

-- 6. Authoritative private helpers (shared by both authenticated & service_role RPCs)

create or replace function private.get_workspace_invite_code_for_user(
  p_workspace_id uuid,
  p_actor_id uuid
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_code text;
begin
  if p_actor_id is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;

  if p_workspace_id is null then
    raise exception 'Workspace ID is required' using errcode = '22023';
  end if;

  if not exists (
    select 1
    from public.workspace_members wm
    where wm.workspace_id = p_workspace_id
      and wm.user_id = p_actor_id
      and wm.role in ('owner'::public.app_role, 'admin'::public.app_role)
  ) then
    raise exception 'Only workspace administrators can view the invitation code' using errcode = '42501';
  end if;

  select w.invite_code
    into v_code
    from public.workspaces w
   where w.id = p_workspace_id;

  if not found then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;

  return v_code;
end;
$$;

revoke execute on function private.get_workspace_invite_code_for_user(uuid, uuid) from public, anon, authenticated;

create or replace function private.regenerate_workspace_invite_code_for_user(
  p_workspace_id uuid,
  p_actor_id uuid
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ws_id uuid;
  v_new_code text;
begin
  if p_actor_id is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;

  if p_workspace_id is null then
    raise exception 'Workspace ID is required' using errcode = '22023';
  end if;

  -- Pre-check membership before acquiring FOR UPDATE lock on the workspace row
  if not exists (
    select 1
    from public.workspace_members wm
    where wm.workspace_id = p_workspace_id
      and wm.user_id = p_actor_id
      and wm.role in ('owner'::public.app_role, 'admin'::public.app_role)
  ) then
    raise exception 'Only workspace administrators can regenerate the invitation code' using errcode = '42501';
  end if;

  -- Lock workspace row exclusively to serialize against concurrent joins & rotations
  select w.id
    into v_ws_id
    from public.workspaces w
   where w.id = p_workspace_id
     for update;

  if not found then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;

  -- Re-verify admin/owner role after acquiring the lock
  if not exists (
    select 1
    from public.workspace_members wm
    where wm.workspace_id = p_workspace_id
      and wm.user_id = p_actor_id
      and wm.role in ('owner'::public.app_role, 'admin'::public.app_role)
  ) then
    raise exception 'Only workspace administrators can regenerate the invitation code' using errcode = '42501';
  end if;

  perform pg_catalog.set_config('app.audit_actor_id', p_actor_id::text, true);

  v_new_code := private.generate_workspace_invite_code();

  update public.workspaces
     set invite_code = v_new_code,
         updated_at = now()
   where id = p_workspace_id
  returning invite_code into v_new_code;

  return v_new_code;
end;
$$;

revoke execute on function private.regenerate_workspace_invite_code_for_user(uuid, uuid) from public, anon, authenticated;

create or replace function private.join_workspace_by_code_for_user(
  p_user_id uuid,
  p_invite_code text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  c_max_attempts constant integer := 5;
  c_window constant interval := interval '15 minutes';
  v_now timestamptz := clock_timestamp();
  v_window_start timestamptz := v_now - c_window;
  v_code text;
  v_recent_failures integer := 0;
  v_oldest_attempt timestamptz;
  v_retry_after integer;
  v_workspace_id uuid;
  v_workspace_name text;
  v_existing_role public.app_role;
begin
  if p_user_id is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;

  v_code := pg_catalog.upper(pg_catalog.btrim(coalesce(p_invite_code, '')));
  if v_code = '' then
    return pg_catalog.jsonb_build_object(
      'ok', false,
      'error_code', 'validation',
      'message', 'Please enter a workspace invitation code'
    );
  end if;

  -- Serialize join attempts per user so concurrent requests cannot bypass the rate limit
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtext('ws_join:' || p_user_id::text)
  );

  delete from private.workspace_join_attempts
   where user_id = p_user_id
     and attempted_at < v_window_start;

  select count(*)::integer, min(attempted_at)
    into v_recent_failures, v_oldest_attempt
    from private.workspace_join_attempts
   where user_id = p_user_id
     and attempted_at >= v_window_start;

  if v_recent_failures >= c_max_attempts then
    v_retry_after := greatest(
      1,
      ceil(extract(epoch from ((v_oldest_attempt + c_window) - v_now)))::integer
    );
    return pg_catalog.jsonb_build_object(
      'ok', false,
      'error_code', 'rate_limited',
      'message', 'Too many invalid invitation code attempts. Please wait before trying again.',
      'retry_after_seconds', v_retry_after
    );
  end if;

  -- Lock matched workspace row FOR SHARE so code validation and membership insert
  -- execute in one transaction coordinated with FOR UPDATE code rotation / deletion.
  select w.id, w.name
    into v_workspace_id, v_workspace_name
    from public.workspaces w
   where w.invite_code = v_code
     for share;

  if not found then
    insert into private.workspace_join_attempts (user_id, attempted_at)
    values (p_user_id, v_now);

    return pg_catalog.jsonb_build_object(
      'ok', false,
      'error_code', 'invalid_code',
      'message', 'Invalid or expired workspace invitation code',
      'attempts_remaining', greatest(0, c_max_attempts - (v_recent_failures + 1))
    );
  end if;

  select wm.role
    into v_existing_role
    from public.workspace_members wm
   where wm.workspace_id = v_workspace_id
     and wm.user_id = p_user_id;

  if found then
    return pg_catalog.jsonb_build_object(
      'ok', false,
      'error_code', 'already_member',
      'message', 'You are already a member of this workspace',
      'workspace_id', v_workspace_id,
      'workspace_name', v_workspace_name
    );
  end if;

  perform pg_catalog.set_config('app.audit_actor_id', p_user_id::text, true);

  begin
    insert into public.workspace_members (workspace_id, user_id, role)
    values (v_workspace_id, p_user_id, 'member'::public.app_role);
  exception
    when unique_violation then
      return pg_catalog.jsonb_build_object(
        'ok', false,
        'error_code', 'already_member',
        'message', 'You are already a member of this workspace',
        'workspace_id', v_workspace_id,
        'workspace_name', v_workspace_name
      );
  end;

  return pg_catalog.jsonb_build_object(
    'ok', true,
    'workspace_id', v_workspace_id,
    'workspace_name', v_workspace_name,
    'role', 'member'
  );
end;
$$;

revoke execute on function private.join_workspace_by_code_for_user(uuid, text) from public, anon, authenticated;

-- 7. Authenticated RPCs (called directly by browser Supabase client)

create or replace function public.get_workspace_invite_code(p_workspace_id uuid)
returns text
language plpgsql
security definer
set search_path = ''
as $$
begin
  return private.get_workspace_invite_code_for_user(p_workspace_id, auth.uid());
end;
$$;

revoke execute on function public.get_workspace_invite_code(uuid) from public, anon;
grant execute on function public.get_workspace_invite_code(uuid) to authenticated;

create or replace function public.regenerate_workspace_invite_code(p_workspace_id uuid)
returns text
language plpgsql
security definer
set search_path = ''
as $$
begin
  return private.regenerate_workspace_invite_code_for_user(p_workspace_id, auth.uid());
end;
$$;

revoke execute on function public.regenerate_workspace_invite_code(uuid) from public, anon;
grant execute on function public.regenerate_workspace_invite_code(uuid) to authenticated;

create or replace function public.join_workspace_by_code(p_invite_code text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  return private.join_workspace_by_code_for_user(auth.uid(), p_invite_code);
end;
$$;

revoke execute on function public.join_workspace_by_code(text) from public, anon;
grant execute on function public.join_workspace_by_code(text) to authenticated;

-- 8. Service-role RPCs (called by FastAPI backend on behalf of verified CurrentUser)

create or replace function public.service_get_workspace_invite_code(
  p_workspace_id uuid,
  p_actor_id uuid
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
begin
  return private.get_workspace_invite_code_for_user(p_workspace_id, p_actor_id);
end;
$$;

revoke execute on function public.service_get_workspace_invite_code(uuid, uuid) from public, anon, authenticated;
grant execute on function public.service_get_workspace_invite_code(uuid, uuid) to service_role;

create or replace function public.service_regenerate_workspace_invite_code(
  p_workspace_id uuid,
  p_actor_id uuid
)
returns text
language plpgsql
security definer
set search_path = ''
as $$
begin
  return private.regenerate_workspace_invite_code_for_user(p_workspace_id, p_actor_id);
end;
$$;

revoke execute on function public.service_regenerate_workspace_invite_code(uuid, uuid) from public, anon, authenticated;
grant execute on function public.service_regenerate_workspace_invite_code(uuid, uuid) to service_role;

create or replace function public.service_join_workspace_by_code(
  p_user_id uuid,
  p_invite_code text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
begin
  return private.join_workspace_by_code_for_user(p_user_id, p_invite_code);
end;
$$;

revoke execute on function public.service_join_workspace_by_code(uuid, text) from public, anon, authenticated;
grant execute on function public.service_join_workspace_by_code(uuid, text) to service_role;

notify pgrst, 'reload schema';
