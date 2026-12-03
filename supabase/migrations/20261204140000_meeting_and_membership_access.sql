begin;

create or replace function private.user_can_view_meeting(p_meeting_id uuid)
returns boolean
language sql stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from public.meetings m
    where m.id = p_meeting_id
      and m.lifecycle = 'active'
      and private.user_has_workspace_role(m.workspace_id, null)
      and (
        m.visibility = 'workspace'
        or (
          m.visibility = 'private'
          and (
            m.organiser_id = (select auth.uid())
            or exists (
              select 1 from public.meeting_participants mp
              where mp.meeting_id = m.id and mp.user_id = (select auth.uid())
            )
            or exists (
              select 1
              from public.tasks t
              join public.task_assignees ta on ta.task_id = t.id
              where t.meeting_id = m.id and t.workspace_id = m.workspace_id
                and ta.user_id = (select auth.uid())
            )
          )
        )
      )
  );
$$;

revoke insert, update, delete on public.workspace_members from public, anon, authenticated;
grant select, insert, update, delete on public.workspace_members to service_role;
drop policy if exists workspace_members_insert_admin on public.workspace_members;
drop policy if exists workspace_members_update_admin on public.workspace_members;
drop policy if exists workspace_members_delete_admin on public.workspace_members;

create function public.remove_workspace_member(p_workspace_id uuid, p_target_user_id uuid)
returns void
language plpgsql
security definer
set search_path = ''
as $$
declare
  caller_id uuid := auth.uid();
  caller_role public.app_role;
  target_role public.app_role;
begin
  if caller_id is null or caller_id = p_target_user_id then
    raise exception using errcode = '42501', message = 'Use Leave Workspace to remove your own membership.';
  end if;

  -- Lock both memberships so concurrent role changes cannot invalidate authorization.
  perform user_id from public.workspace_members
    where workspace_id = p_workspace_id and user_id in (caller_id, p_target_user_id)
    order by user_id for update;

  select wm.role into caller_role from public.workspace_members wm
    where wm.workspace_id = p_workspace_id and wm.user_id = caller_id;
  if caller_role is null or caller_role not in ('owner', 'admin') then
    raise exception using errcode = '42501', message = 'Only workspace owners or admins can remove members.';
  end if;

  select wm.role into target_role from public.workspace_members wm
    where wm.workspace_id = p_workspace_id and wm.user_id = p_target_user_id;
  if target_role is null then
    return;
  end if;
  if target_role = 'owner' or (target_role = 'admin' and caller_role <> 'owner') then
    raise exception using errcode = '42501', message = 'You do not have permission to remove this member.';
  end if;

  delete from public.workspace_members
    where workspace_id = p_workspace_id and user_id = p_target_user_id;
end;
$$;

revoke execute on function public.remove_workspace_member(uuid, uuid) from public, anon;
grant execute on function public.remove_workspace_member(uuid, uuid) to authenticated;

commit;
