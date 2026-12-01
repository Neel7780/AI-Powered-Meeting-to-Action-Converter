-- ==============================================================================
-- 20261122000000_remove_owner_role.sql
-- Unify 'owner' and 'admin' into a single 'admin' role:
--   1. Drop owner-only hierarchy triggers/functions added in 20261114000001.
--   2. Promote all existing 'owner' rows in workspace_members to 'admin'.
--   3. Prevent 'owner' from being assigned in workspace_members/workspace_invites.
--   4. Default workspace creators to 'admin' in public.create_workspace().
--   5. Allow any workspace admin to update any participant's role (including 'admin').
--   6. Protect the last 'admin' via prevent_last_admin_removal().
-- ==============================================================================

begin;

-- 1. Drop owner-hierarchy triggers and helper functions
drop trigger if exists check_workspace_role_hierarchy on public.workspace_members;
drop trigger if exists prevent_owner_deletion on public.workspace_members;
drop function if exists private.enforce_workspace_role_hierarchy();
drop function if exists private.prevent_owner_removal();

-- 2. Migrate any existing 'owner' memberships (and any invites) to 'admin' / 'member'
alter table public.workspace_members disable trigger prevent_last_admin_demotion;

update public.workspace_members
set role = 'admin', updated_at = now()
where role::text = 'owner';

update public.workspace_invites
set role = 'member'
where role::text = 'owner';

alter table public.workspace_members enable trigger prevent_last_admin_demotion;

-- 3. Disallow 'owner' at the table constraint level
-- (Preserves public.app_role type dependencies across existing RLS/storage policies.)
alter table public.workspace_members
  drop constraint if exists workspace_members_no_owner_check;
alter table public.workspace_members
  add constraint workspace_members_no_owner_check
  check (role::text in ('admin', 'organiser', 'member'));

alter table public.workspace_invites
  drop constraint if exists workspace_invites_no_owner_check;
alter table public.workspace_invites
  add constraint workspace_invites_no_owner_check
  check (role::text <> 'owner');

-- 4. Update private role helper functions to use 'admin' only (drop user_is_workspace_owner)
create or replace function private.user_is_workspace_admin(p_workspace_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select private.user_has_workspace_role(
    p_workspace_id, array['admin'::public.app_role]
  );
$$;

drop function if exists private.user_is_workspace_owner(uuid);

create or replace function private.user_is_organiser_or_admin(p_workspace_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select private.user_has_workspace_role(
    p_workspace_id,
    array['admin'::public.app_role, 'organiser'::public.app_role]
  );
$$;

-- 5. Update last-admin guard to protect 'admin' (no separate 'owner' role)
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
    if old.role = 'admin' then
      select count(*) into v_admin_count
      from public.workspace_members
      where workspace_id = old.workspace_id
        and role = 'admin'
        and user_id <> old.user_id;
      if v_admin_count = 0 then
        raise exception 'A workspace must always have at least one admin';
      end if;
    end if;
    return old;
  end if;

  if old.role = 'admin' and new.role <> 'admin' then
    select count(*) into v_admin_count
    from public.workspace_members
    where workspace_id = old.workspace_id
      and role = 'admin'
      and user_id <> old.user_id;
    if v_admin_count = 0 then
      raise exception 'A workspace must always have at least one admin';
    end if;
  end if;
  return new;
end;
$$;

-- 6. Default workspace creator to 'admin'
create or replace function public.create_workspace(p_name text)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_workspace_id uuid;
  v_user_id uuid := auth.uid();
begin
  if v_user_id is null then
    raise exception 'Authentication required';
  end if;
  if p_name is null or char_length(btrim(p_name)) not between 1 and 120 then
    raise exception 'Workspace name must be between 1 and 120 characters';
  end if;

  insert into public.workspaces(name, created_by)
  values (btrim(p_name), v_user_id)
  returning id into v_workspace_id;

  insert into public.workspace_members(workspace_id, user_id, role)
  values (v_workspace_id, v_user_id, 'admin');

  return v_workspace_id;
end;
$$;

revoke execute on function public.create_workspace(text) from public, anon;
grant execute on function public.create_workspace(text) to authenticated;

-- 7. Allow any workspace admin to update any participant's role (including promoting to 'admin')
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
begin
  if v_caller is null then
    raise exception 'Authentication required';
  end if;

  if not private.user_is_workspace_admin(p_workspace_id) then
    raise exception 'Only workspace admins can change member roles';
  end if;

  if p_new_role::text = 'owner' then
    raise exception 'Role owner has been removed; use admin instead';
  end if;

  update public.workspace_members
  set role = p_new_role, updated_at = now()
  where workspace_id = p_workspace_id and user_id = p_target_user_id;

  if not found then
    raise exception 'Member not found in workspace';
  end if;
end;
$$;

revoke execute on function public.update_workspace_member_role(uuid, uuid, public.app_role) from public, anon;
grant execute on function public.update_workspace_member_role(uuid, uuid, public.app_role) to authenticated;

-- 8. Align github_assert_admin with unified 'admin' role
create or replace function public.github_assert_admin(p_workspace_id uuid, p_actor_id uuid)
returns void
language plpgsql
security invoker
set search_path = ''
as $$
begin
  perform 1 from public.workspace_members
    where workspace_id = p_workspace_id
      and user_id = p_actor_id
      and role::text = 'admin'
    for share;
  if not found then
    raise insufficient_privilege;
  end if;
end;
$$;

revoke all on function public.github_assert_admin(uuid, uuid) from public, anon, authenticated;
grant execute on function public.github_assert_admin(uuid, uuid) to service_role;

commit;
