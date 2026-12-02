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

-- 2. Reconcile any existing workspaces that have multiple owners (e.g. legacy workspaces
--    where update_workspace_member_role granted 'owner' a second time) BEFORE adding
--    the single-owner unique index. Keeps created_by (if owner) or earliest owner,
--    and demotes extra owners to 'admin'.
with ranked_owners as (
  select
    wm.workspace_id,
    wm.user_id,
    row_number() over (
      partition by wm.workspace_id
      order by
        case when wm.user_id = w.created_by then 0 else 1 end,
        wm.created_at asc,
        wm.user_id asc
    ) as rn
  from public.workspace_members wm
  join public.workspaces w on w.id = wm.workspace_id
  where wm.role = 'owner'
)
update public.workspace_members wm
set role = 'admin', updated_at = now()
from ranked_owners ro
where wm.workspace_id = ro.workspace_id
  and wm.user_id = ro.user_id
  and ro.rn > 1;

-- Enforce at most one owner per workspace at the schema level
create unique index if not exists workspace_members_single_owner_uq
  on public.workspace_members(workspace_id)
  where role = 'owner';

-- Prevent update_workspace_member_role from granting a second 'owner' role directly;
-- ownership changes must go through transfer_workspace_ownership.
create or replace function public.update_workspace_member_role(
  p_workspace_id uuid,
  p_target_user_id uuid,
  p_new_role public.app_role
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_caller uuid := auth.uid();
  v_target_old_role public.app_role;
  v_is_owner boolean;
  v_is_admin boolean;
begin
  if v_caller is null then
    raise exception 'Authentication required';
  end if;

  if p_new_role = 'owner' then
    raise exception 'Use transfer_workspace_ownership to change the workspace owner';
  end if;

  v_is_owner := private.user_is_workspace_owner(p_workspace_id);
  v_is_admin := private.user_is_workspace_admin(p_workspace_id);

  if not v_is_admin and not v_is_owner then
    raise exception 'Only workspace administrators or owner can change member roles';
  end if;

  select role into v_target_old_role
  from public.workspace_members
  where workspace_id = p_workspace_id and user_id = p_target_user_id;

  if not found then
    raise exception 'Member not found in workspace';
  end if;

  -- Only owner can grant or revoke admin / owner role
  if v_target_old_role = 'owner' and p_new_role <> 'owner' then
    raise exception 'Transfer workspace ownership before changing the owner''s role';
  end if;

  if (p_new_role in ('owner', 'admin') or v_target_old_role in ('owner', 'admin')) and not v_is_owner then
    raise exception 'Only the workspace owner can make a member admin or modify admin roles';
  end if;

  update public.workspace_members
  set role = p_new_role, updated_at = now()
  where workspace_id = p_workspace_id and user_id = p_target_user_id;
end;
$$;

revoke execute on function public.update_workspace_member_role(uuid, uuid, public.app_role) from public, anon;
grant execute on function public.update_workspace_member_role(uuid, uuid, public.app_role) to authenticated;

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

-- 4. Update prevent_last_admin_removal so:
--    - Full-workspace deletion is allowed (via app.deleting_workspace_id or deleted parent).
--    - Sole owner cannot leave, be removed, or be demoted without transferring ownership first
--      (except inside transactional transfer_workspace_ownership via app.transferring_ownership_ws_id).
--    - Normal member removal and leave_workspace still require at least one owner or admin.
create or replace function private.prevent_last_admin_removal()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_admin_count integer;
  v_owner_count integer;
begin
  if tg_op = 'DELETE' then
    if coalesce(current_setting('app.deleting_workspace_id', true), '') = old.workspace_id::text
       or not exists (select 1 from public.workspaces where id = old.workspace_id) then
      return old;
    end if;

    if old.role = 'owner' then
      select count(*) into v_owner_count
      from public.workspace_members
      where workspace_id = old.workspace_id
        and role = 'owner'
        and user_id <> old.user_id;
      if v_owner_count = 0 then
        raise exception 'Transfer workspace ownership before leaving or removing the workspace owner';
      end if;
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

  if old.role = 'owner' and new.role <> 'owner' then
    if current_setting('app.transferring_ownership_ws_id', true) is distinct from old.workspace_id::text then
      select count(*) into v_owner_count
      from public.workspace_members
      where workspace_id = old.workspace_id
        and role = 'owner'
        and user_id <> old.user_id;
      if v_owner_count = 0 then
        raise exception 'Transfer workspace ownership before changing the owner''s role';
      end if;
    end if;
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
  perform set_config('app.transferring_ownership_ws_id', p_workspace_id::text, true);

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
