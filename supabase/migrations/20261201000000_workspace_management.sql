-- ==============================================================================
-- 20261201000000_workspace_management.sql
-- Keep destructive workspace mutations behind backend service_role RPCs,
-- serialize ownership & deletion with row-level workspace locks,
-- enforce single workspace owner, and keep audit_log valid on workspace delete.
-- ==============================================================================

-- 1. Keep workspace deletion strictly behind the confirmed FastAPI backend path
drop policy if exists workspaces_delete_owner on public.workspaces;
revoke delete on public.workspaces from public, anon, authenticated;
grant select, insert, update, delete on public.workspaces to service_role;

-- 2. Enforce at most one owner per workspace at the schema level
create unique index if not exists workspace_members_single_owner_uq
  on public.workspace_members(workspace_id)
  where role = 'owner';

-- 3. Update audit_row_change so workspace deletion remains auditable without
--    violating audit.audit_log.workspace_id -> public.workspaces(id) FK.
create or replace function private.audit_row_change()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_actor uuid := coalesce(
    auth.uid(),
    nullif(current_setting('app.audit_actor_id', true), '')::uuid
  );
  v_workspace_id uuid;
  v_target_id uuid;
  v_old jsonb;
  v_new jsonb;
  v_ip_text text;
  v_user_agent text;
  v_meeting_id uuid;
begin
  if tg_op = 'INSERT' then
    v_new := to_jsonb(new);
  elsif tg_op = 'UPDATE' then
    v_old := to_jsonb(old);
    v_new := to_jsonb(new);
  else
    v_old := to_jsonb(old);
  end if;

  v_target_id := nullif(coalesce(v_new ->> 'id', v_old ->> 'id'), '')::uuid;

  if tg_table_name = 'workspaces' then
    v_workspace_id := v_target_id;
  elsif tg_table_name = 'workspace_members' then
    v_workspace_id := nullif(coalesce(v_new ->> 'workspace_id', v_old ->> 'workspace_id'), '')::uuid;
  elsif tg_table_name = 'meetings' then
    v_workspace_id := nullif(coalesce(v_new ->> 'workspace_id', v_old ->> 'workspace_id'), '')::uuid;
  elsif tg_table_name = 'tasks' then
    v_workspace_id := nullif(coalesce(v_new ->> 'workspace_id', v_old ->> 'workspace_id'), '')::uuid;
  elsif tg_table_name = 'extracted_items' then
    v_meeting_id := nullif(coalesce(v_new ->> 'meeting_id', v_old ->> 'meeting_id'), '')::uuid;
    select workspace_id into v_workspace_id from public.meetings where id = v_meeting_id;
  end if;

  -- After-delete triggers fire after the deleted row (or cascaded parent workspace)
  -- is removed. Preserve the deleted workspace UUID in target_id / old_data while
  -- setting audit_log.workspace_id to NULL so audit_log_workspace_id_fkey stays valid.
  if tg_op = 'DELETE' and v_workspace_id is not null then
    if (tg_table_schema = 'public' and tg_table_name = 'workspaces')
       or current_setting('app.deleting_workspace_id', true) = v_workspace_id::text
       or not exists (select 1 from public.workspaces where id = v_workspace_id) then
      v_workspace_id := null;
    end if;
  end if;

  v_ip_text := split_part(
    current_setting('request.headers', true)::json ->> 'x-forwarded-for', ',', 1
  );
  v_user_agent := current_setting('request.headers', true)::json ->> 'user-agent';

  insert into audit.audit_log(
    workspace_id, actor_id, action_type, target_table, target_id,
    status, old_data, new_data, client_ip, user_agent
  ) values (
    v_workspace_id,
    v_actor,
    tg_op,
    tg_table_schema || '.' || tg_table_name,
    v_target_id,
    case when tg_op = 'DELETE' then 'deleted' else 'success' end,
    v_old,
    v_new,
    case when v_ip_text ~ '^[0-9a-fA-F:.]+$' then v_ip_text::inet else null end,
    v_user_agent
  );

  if tg_op = 'DELETE' then return old; end if;
  return new;
end;
$$;

revoke execute on function private.audit_row_change() from public, anon, authenticated;

-- 4. Update prevent_last_admin_removal so full-workspace deletion is allowed
--    while normal member removal and leave_workspace remain strictly protected.
create or replace function private.prevent_last_admin_removal()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_admin_count integer;
begin
  if tg_op = 'DELETE' then
    if current_setting('app.deleting_workspace_id', true) = old.workspace_id::text
       or not exists (select 1 from public.workspaces where id = old.workspace_id) then
      return old;
    end if;

    if old.role in ('owner', 'admin') then
      select count(*) into v_admin_count
      from public.workspace_members
      where workspace_id = old.workspace_id
        and role in ('owner', 'admin')
        and user_id <> old.user_id;
      if v_admin_count = 0 then
        raise exception 'A workspace must always have at least one owner or admin';
      end if;
    end if;
    return old;
  end if;

  if old.role in ('owner', 'admin') and new.role not in ('owner', 'admin') then
    select count(*) into v_admin_count
    from public.workspace_members
    where workspace_id = old.workspace_id
      and role in ('owner', 'admin')
      and user_id <> old.user_id;
    if v_admin_count = 0 then
      raise exception 'A workspace must always have at least one owner or admin';
    end if;
  end if;
  return new;
end;
$$;

revoke execute on function private.prevent_last_admin_removal() from public, anon, authenticated;

-- 5. RPC (service_role only): Lock workspace, verify current owner, and delete in one transaction.
drop function if exists public.delete_workspace(uuid);

create or replace function public.delete_workspace(
  p_workspace_id uuid,
  p_actor_id uuid
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ws_id uuid;
  v_actor_role public.app_role;
begin
  if p_workspace_id is null or p_actor_id is null then
    raise exception 'Workspace ID and actor ID are required';
  end if;

  -- Lock the workspace row first to serialize against concurrent ownership transfers/deletes
  select id into v_ws_id
  from public.workspaces
  where id = p_workspace_id
  for update;

  if not found then
    raise exception 'Workspace not found';
  end if;

  select role into v_actor_role
  from public.workspace_members
  where workspace_id = p_workspace_id
    and user_id = p_actor_id;

  if not found or v_actor_role <> 'owner' then
    raise exception 'Only the workspace owner can delete this workspace';
  end if;

  perform set_config('app.deleting_workspace_id', p_workspace_id::text, true);
  perform set_config('app.audit_actor_id', p_actor_id::text, true);

  -- Delete tasks before meetings due to tasks.meeting_id ON DELETE RESTRICT
  delete from public.tasks
  where workspace_id = p_workspace_id;

  delete from public.meetings
  where workspace_id = p_workspace_id;

  delete from public.workspaces
  where id = p_workspace_id;
end;
$$;

revoke execute on function public.delete_workspace(uuid, uuid) from public, anon, authenticated;
grant execute on function public.delete_workspace(uuid, uuid) to service_role;

-- 6. RPC (service_role only): Lock workspace, verify current owner, and transfer ownership atomically.
create or replace function public.transfer_workspace_ownership(
  p_workspace_id uuid,
  p_new_owner_id uuid,
  p_current_owner_id uuid
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ws_id uuid;
  v_actor_role public.app_role;
begin
  if p_workspace_id is null or p_new_owner_id is null or p_current_owner_id is null then
    raise exception 'Workspace ID, new owner ID, and current owner ID are required';
  end if;

  -- Lock the workspace row first so overlapping transfer requests serialize cleanly
  select id into v_ws_id
  from public.workspaces
  where id = p_workspace_id
  for update;

  if not found then
    raise exception 'Workspace not found';
  end if;

  select role into v_actor_role
  from public.workspace_members
  where workspace_id = p_workspace_id
    and user_id = p_current_owner_id;

  if not found or v_actor_role <> 'owner' then
    raise exception 'Only the workspace owner can transfer ownership';
  end if;

  if p_new_owner_id = p_current_owner_id then
    raise exception 'Selected member is already the workspace owner';
  end if;

  if not exists (
    select 1
    from public.workspace_members
    where workspace_id = p_workspace_id
      and user_id = p_new_owner_id
  ) then
    raise exception 'Target user is not a member of this workspace';
  end if;

  perform set_config('app.audit_actor_id', p_current_owner_id::text, true);

  -- Demote current owner to admin first (satisfies prevent_last_admin_demotion
  -- and respects workspace_members_single_owner_uq), then promote new owner.
  update public.workspace_members
  set role = 'admin', updated_at = now()
  where workspace_id = p_workspace_id
    and user_id = p_current_owner_id;

  update public.workspace_members
  set role = 'owner', updated_at = now()
  where workspace_id = p_workspace_id
    and user_id = p_new_owner_id;
end;
$$;

revoke execute on function public.transfer_workspace_ownership(uuid, uuid, uuid) from public, anon, authenticated;
grant execute on function public.transfer_workspace_ownership(uuid, uuid, uuid) to service_role;

notify pgrst, 'reload schema';
