alter table public.tasks drop constraint tasks_agent_run_status_check;
alter table public.tasks add constraint tasks_agent_run_status_check check (
  agent_run_status in ('idle', 'queued', 'running', 'needs_input', 'drafted', 'ready_for_review', 'pr_opened', 'failed')
);

alter table public.task_agent_threads add column automatic_lease uuid;

create index tasks_automatic_agent_work_idx on public.tasks (created_at, id)
  where execution_type = 'agent' and agent_run_status in ('queued', 'running');

-- The task-wide claim serializes automatic starts, retries, and chat turns.
create function public.task_agent_claim_automatic(p_task uuid, p_actor uuid, p_lease uuid, p_message text)
returns boolean language plpgsql set search_path = '' as $$
declare
  task public.tasks;
  recovering boolean;
begin
  select * into task from public.tasks where id = p_task for update;
  if not found or task.execution_type <> 'agent' or task.created_by <> p_actor
    or task.status in ('blocked', 'done')
    or exists (select 1 from public.tasks where id = task.blocked_by and status <> 'done')
    then return false; end if;

  recovering := exists (
    select 1 from public.task_agent_threads where task_id = p_task and actor_id = p_actor
      and state = 'running' and lease = automatic_lease and lease_until <= now()
  );
  if task.agent_run_status is distinct from 'queued' and not recovering then return false; end if;
  if not public.task_agent_claim(p_task, p_actor, p_lease, case when recovering then null else p_message end)
    then return false; end if;

  update public.task_agent_threads set automatic_lease = p_lease
    where task_id = p_task and actor_id = p_actor and lease = p_lease;
  return true;
end;
$$;

create function public.task_agent_pending(p_limit int)
returns table (task_id uuid, workspace_id uuid, actor_id uuid)
language sql stable set search_path = '' as $$
  select t.id, t.workspace_id, t.created_by from public.tasks t
    join public.meetings m on m.id = t.meeting_id
    join public.workspace_members w on w.workspace_id = t.workspace_id and w.user_id = t.created_by
    left join public.task_agent_threads r on r.task_id = t.id and r.actor_id = t.created_by
    where t.execution_type = 'agent' and t.status not in ('done', 'blocked')
      and m.lifecycle = 'active' and m.ai_processing
      and (
        m.visibility = 'workspace' or m.organiser_id = t.created_by
        or exists (select 1 from public.meeting_participants p where p.meeting_id = m.id and p.user_id = t.created_by)
        or exists (
          select 1 from public.tasks mt join public.task_assignees a on a.task_id = mt.id
            where mt.meeting_id = m.id and a.user_id = t.created_by
        )
      )
      and not exists (select 1 from public.tasks where id = t.blocked_by and status <> 'done')
      and (t.agent_run_status = 'queued' or (
        t.agent_run_status = 'running' and r.state = 'running'
        and r.lease = r.automatic_lease and r.lease_until <= now()
      ))
    order by t.created_at, t.id limit greatest(0, least(p_limit, 20));
$$;

revoke all on function public.task_agent_claim_automatic(uuid, uuid, uuid, text),
  public.task_agent_pending(int) from public, anon, authenticated;
grant execute on function public.task_agent_claim_automatic(uuid, uuid, uuid, text),
  public.task_agent_pending(int) to service_role;
