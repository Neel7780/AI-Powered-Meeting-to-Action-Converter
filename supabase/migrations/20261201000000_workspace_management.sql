-- ==============================================================================
-- 20261201000000_workspace_management.sql
-- Add safe workspace deletion, ownership transfer, and owner DELETE RLS policy.
-- ==============================================================================

-- 1. Allow workspace owners to delete their workspace under RLS
drop policy if exists workspaces_delete_owner on public.workspaces;
create policy workspaces_delete_owner
on public.workspaces for delete to authenticated
using (private.user_is_workspace_owner(id));

grant delete on public.workspaces to authenticated;
grant select, insert, update, delete on public.workspaces to service_role;

-- 2. Update prevent_last_admin_removal so full-workspace deletion is allowed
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

-- 3. RPC: Safely delete a workspace and all dependent records in FK-safe order
--    (tasks.meeting_id references meetings.id ON DELETE RESTRICT, so tasks must be deleted before meetings).
create or replace function public.delete_workspace(p_workspace_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_caller uuid := auth.uid();
begin
  if p_workspace_id is null then
    raise exception 'Workspace ID is required';
  end if;

  if not exists (select 1 from public.workspaces where id = p_workspace_id) then
    raise exception 'Workspace not found';
  end if;

  if v_caller is not null and not private.user_is_workspace_owner(p_workspace_id) then
    raise exception 'Only the workspace owner can delete this workspace';
  end if;

  perform set_config('app.deleting_workspace_id', p_workspace_id::text, true);

  delete from public.tasks
  where workspace_id = p_workspace_id;

  delete from public.meetings
  where workspace_id = p_workspace_id;

  delete from public.workspaces
  where id = p_workspace_id;
end;
$$;

revoke execute on function public.delete_workspace(uuid) from public, anon;
grant execute on function public.delete_workspace(uuid) to authenticated, service_role;

-- 4. RPC: Atomically transfer workspace ownership to another member (old owner becomes admin)
create or replace function public.transfer_workspace_ownership(
  p_workspace_id uuid,
  p_new_owner_id uuid,
  p_current_owner_id uuid default null
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_caller uuid := auth.uid();
  v_actor uuid;
  v_actor_role public.app_role;
begin
  if p_workspace_id is null or p_new_owner_id is null then
    raise exception 'Workspace ID and new owner ID are required';
  end if;

  if v_caller is not null then
    if not private.user_is_workspace_owner(p_workspace_id) then
      raise exception 'Only the workspace owner can transfer ownership';
    end if;
    v_actor := v_caller;
  else
    if p_current_owner_id is null then
      raise exception 'Current owner ID is required';
    end if;
    select role into v_actor_role
    from public.workspace_members
    where workspace_id = p_workspace_id
      and user_id = p_current_owner_id;
    if not found or v_actor_role <> 'owner' then
      raise exception 'Only the workspace owner can transfer ownership';
    end if;
    v_actor := p_current_owner_id;
  end if;

  if p_new_owner_id = v_actor then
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

  -- Promote target first so the workspace never has zero owners/admins during swap
  update public.workspace_members
  set role = 'owner', updated_at = now()
  where workspace_id = p_workspace_id
    and user_id = p_new_owner_id;

  update public.workspace_members
  set role = 'admin', updated_at = now()
  where workspace_id = p_workspace_id
    and user_id = v_actor;
end;
$$;

revoke execute on function public.transfer_workspace_ownership(uuid, uuid, uuid) from public, anon;
grant execute on function public.transfer_workspace_ownership(uuid, uuid, uuid) to authenticated, service_role;

notify pgrst, 'reload schema';
