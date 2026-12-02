-- ==============================================================================
-- 20261202120000_workspace_invite_codes.sql
-- Classroom-style unique workspace invitation codes + secure join & regenerate RPCs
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

-- 5. RPC: View the workspace's invitation code (owner / admin only)
create or replace function public.get_workspace_invite_code(p_workspace_id uuid)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := auth.uid();
  v_code text;
begin
  if v_user_id is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;

  if p_workspace_id is null then
    raise exception 'Workspace ID is required' using errcode = '22023';
  end if;

  if not private.user_is_workspace_admin(p_workspace_id) then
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

revoke execute on function public.get_workspace_invite_code(uuid) from public, anon;
grant execute on function public.get_workspace_invite_code(uuid) to authenticated, service_role;

-- 6. RPC: Regenerate the workspace's invitation code (owner / admin only)
--    Immediately invalidates the previous code.
create or replace function public.regenerate_workspace_invite_code(p_workspace_id uuid)
returns text
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := auth.uid();
  v_new_code text;
begin
  if v_user_id is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;

  if p_workspace_id is null then
    raise exception 'Workspace ID is required' using errcode = '22023';
  end if;

  if not private.user_is_workspace_admin(p_workspace_id) then
    raise exception 'Only workspace administrators can regenerate the invitation code' using errcode = '42501';
  end if;

  v_new_code := private.generate_workspace_invite_code();

  update public.workspaces
     set invite_code = v_new_code,
         updated_at = now()
   where id = p_workspace_id
  returning invite_code into v_new_code;

  if not found then
    raise exception 'Workspace not found' using errcode = 'P0002';
  end if;

  return v_new_code;
end;
$$;

revoke execute on function public.regenerate_workspace_invite_code(uuid) from public, anon;
grant execute on function public.regenerate_workspace_invite_code(uuid) to authenticated, service_role;

-- 7. RPC: Join a workspace using an invitation code
--    Always assigns the default 'member' (Team Member) role; never accepts a role parameter.
create or replace function public.join_workspace_by_code(p_invite_code text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_user_id uuid := auth.uid();
  v_code text;
  v_workspace_id uuid;
  v_workspace_name text;
  v_existing_role public.app_role;
begin
  if v_user_id is null then
    raise exception 'Authentication required' using errcode = '28000';
  end if;

  v_code := pg_catalog.upper(pg_catalog.btrim(coalesce(p_invite_code, '')));
  if v_code = '' then
    raise exception 'Please enter a workspace invitation code' using errcode = '22023';
  end if;

  select w.id, w.name
    into v_workspace_id, v_workspace_name
    from public.workspaces w
   where w.invite_code = v_code;

  if not found then
    raise exception 'Invalid or expired workspace invitation code' using errcode = 'P0002';
  end if;

  select wm.role
    into v_existing_role
    from public.workspace_members wm
   where wm.workspace_id = v_workspace_id
     and wm.user_id = v_user_id;

  if found then
    raise exception 'You are already a member of this workspace' using errcode = '23505';
  end if;

  begin
    insert into public.workspace_members (workspace_id, user_id, role)
    values (v_workspace_id, v_user_id, 'member'::public.app_role);
  exception
    when unique_violation then
      raise exception 'You are already a member of this workspace' using errcode = '23505';
  end;

  return pg_catalog.jsonb_build_object(
    'workspace_id', v_workspace_id,
    'workspace_name', v_workspace_name,
    'role', 'member'
  );
end;
$$;

revoke execute on function public.join_workspace_by_code(text) from public, anon;
grant execute on function public.join_workspace_by_code(text) to authenticated;
