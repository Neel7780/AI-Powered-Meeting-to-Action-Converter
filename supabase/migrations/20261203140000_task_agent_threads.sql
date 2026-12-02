begin;

create table public.task_agent_threads (
  task_id uuid not null references public.tasks(id) on delete cascade,
  actor_id uuid not null references auth.users(id) on delete cascade,
  state text not null default 'idle'
    check (state in ('idle', 'running', 'needs_input', 'drafted', 'ready_for_review', 'pr_opened', 'failed')),
  messages jsonb not null default '[]'::jsonb,
  draft jsonb,
  repository_id bigint,
  lease uuid,
  lease_until timestamptz,
  primary key (task_id, actor_id)
);

alter table public.task_agent_threads enable row level security;
revoke all on public.task_agent_threads from public, anon, authenticated;
grant select, insert, update, delete on public.task_agent_threads to service_role;

alter table public.github_chat_drafts add column task_thread boolean not null default false;
alter table public.tasks drop constraint tasks_agent_run_status_check;
alter table public.tasks add constraint tasks_agent_run_status_check check (
  agent_run_status in ('idle', 'running', 'needs_input', 'drafted', 'ready_for_review', 'pr_opened', 'failed')
);

create function public.task_agent_claim(p_task uuid, p_actor uuid, p_lease uuid, p_message text)
returns boolean language plpgsql set search_path = '' as $$
declare
  task public.tasks;
begin
  select * into task from public.tasks where id = p_task for update;
  if not found or task.status in ('blocked', 'done') or not exists (
    select 1 from public.meetings m where m.id = task.meeting_id and m.lifecycle = 'active'
      and m.ai_processing
  ) or not (
    (task.execution_type = 'agent' and task.created_by = p_actor)
    or (task.execution_type = 'human' and exists (
      select 1 from public.task_assignees a where a.task_id = p_task and a.user_id = p_actor
    ))
  ) then
    return false;
  end if;

  insert into public.task_agent_threads as thread (task_id, actor_id, state, lease, lease_until, messages)
  values (p_task, p_actor, 'running', p_lease, now() + interval '4 minutes',
    case when p_message is null then '[]'::jsonb else
      jsonb_build_array(jsonb_build_object('role', 'user', 'content', p_message)) end)
  on conflict (task_id, actor_id) do update
    set state = 'running', lease = excluded.lease, lease_until = excluded.lease_until,
      messages = thread.messages || excluded.messages
    where thread.lease_until is null or thread.lease_until <= now();
  if not found then return false; end if;

  if task.execution_type = 'agent' then
    update public.tasks set agent_run_status = 'running' where id = p_task;
  end if;
  return true;
end;
$$;

create function public.task_agent_finish(
  p_task uuid, p_actor uuid, p_lease uuid, p_state text, p_message jsonb,
  p_draft jsonb, p_repository bigint, p_pr_url text
) returns boolean language plpgsql set search_path = '' as $$
declare
  task public.tasks;
begin
  select * into task from public.tasks where id = p_task for update;
  if not found then return false; end if;

  update public.task_agent_threads
    set state = p_state, lease = null, lease_until = null,
      messages = messages || jsonb_build_array(p_message),
      draft = p_draft, repository_id = p_repository
    where task_id = p_task and actor_id = p_actor and lease = p_lease;
  if not found then return false; end if;

  if task.execution_type = 'agent' and task.created_by = p_actor then
    update public.tasks set agent_run_status = p_state,
      github_pr_url = coalesce(p_pr_url, github_pr_url)
      where id = p_task;
  end if;
  return true;
end;
$$;

create function public.task_agent_manage(
  p_task uuid, p_actor uuid, p_action text, p_title text, p_description text, p_assignee uuid
) returns boolean language plpgsql set search_path = '' as $$
declare
  task public.tasks;
begin
  select * into task from public.tasks where id = p_task for update;
  if not found or task.execution_type <> 'agent' or task.created_by <> p_actor then return false; end if;
  if exists (
    select 1 from public.task_agent_threads where task_id = p_task and lease_until > now()
  ) then return false; end if;

  case p_action
    when 'done' then
      if task.status = 'blocked' or (task.blocked_by is not null and exists (
        select 1 from public.tasks where id = task.blocked_by and status <> 'done'
      )) then return false; end if;
      update public.tasks set status = 'done', completed_at = coalesce(completed_at, now()) where id = p_task;
      update public.tasks set status = 'todo'
        where workspace_id = task.workspace_id and blocked_by = p_task and status = 'blocked';
      update public.task_agent_threads set draft = null, lease = null, lease_until = null where task_id = p_task;
    when 'edit' then
      update public.tasks set title = p_title, description = p_description,
        agent_run_status = case when status = 'done' then agent_run_status else 'idle' end
        where id = p_task;
      update public.task_agent_threads set draft = null, lease = null, lease_until = null,
        state = case when task.status = 'done' then state else 'idle' end where task_id = p_task;
    when 'delete' then
      update public.tasks set status = 'todo'
        where workspace_id = task.workspace_id and blocked_by = p_task and status = 'blocked';
      delete from public.tasks where id = p_task;
    when 'reassign' then
      if not exists (
        select 1 from public.workspace_members where workspace_id = task.workspace_id and user_id = p_assignee
      ) then return false; end if;
      delete from public.task_assignees where task_id = p_task;
      insert into public.task_assignees (task_id, user_id, is_primary) values (p_task, p_assignee, true);
      update public.tasks set execution_type = 'human', external_owner_label = null,
        agent_run_status = null, github_repository_id = null where id = p_task;
      update public.task_agent_threads set draft = null, lease = null, lease_until = null where task_id = p_task;
    else return false;
  end case;
  return true;
end;
$$;

revoke all on function public.task_agent_claim(uuid, uuid, uuid, text),
  public.task_agent_finish(uuid, uuid, uuid, text, jsonb, jsonb, bigint, text),
  public.task_agent_manage(uuid, uuid, text, text, text, uuid) from public, anon, authenticated;
grant execute on function public.task_agent_claim(uuid, uuid, uuid, text),
  public.task_agent_finish(uuid, uuid, uuid, text, jsonb, jsonb, bigint, text),
  public.task_agent_manage(uuid, uuid, text, text, text, uuid) to service_role;

create function public.prevent_client_agent_status_update()
returns trigger language plpgsql set search_path = '' as $$
begin
  if current_user in ('anon', 'authenticated') and old.execution_type = 'agent'
    and new.status is distinct from old.status then
    raise insufficient_privilege using message = 'Manage AI-assigned tasks in AI Assistant.';
  end if;
  return new;
end;
$$;

create trigger tasks_agent_status_guard before update of status on public.tasks
for each row execute function public.prevent_client_agent_status_update();

commit;
