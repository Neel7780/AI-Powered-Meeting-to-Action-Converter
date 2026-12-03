-- Reopen approvals where an earlier task insert failed. Keep deliberately deleted tasks retired.
update public.extracted_items as item
set review_status = 'needs_review', reviewed_by = null, reviewed_at = null
where item.type = 'action' and item.review_status = 'approved'
  and not exists (select 1 from public.tasks where extracted_item_id = item.id)
  and not exists (
    select 1 from audit.audit_log as log
    where log.target_table = 'public.tasks' and log.action_type = 'DELETE'
      and log.old_data ->> 'extracted_item_id' = item.id::text
  );

-- An earlier request could insert a human task and fail on its separate assignee write.
insert into public.task_assignees (task_id, user_id, is_primary)
select task.id, item.owner_user_id, true
from public.tasks as task
join public.extracted_items as item on item.id = task.extracted_item_id
join public.workspace_members as member
  on member.workspace_id = task.workspace_id and member.user_id = item.owner_user_id
join public.profiles as profile on profile.id = item.owner_user_id
where item.review_status = 'approved' and task.execution_type = 'human'
  and task.external_owner_label is null
  and not exists (select 1 from public.task_assignees where task_id = task.id)
on conflict do nothing;

create function public.service_approve_meeting_items(p_meeting_id uuid, p_actor_id uuid, p_items jsonb)
returns table (task_id uuid, created boolean, is_agent boolean)
language plpgsql set search_path = '' as $$
declare
  work_item jsonb;
  candidate public.extracted_items;
  task_row public.tasks;
  prerequisite_id uuid;
  prerequisite_status public.task_status;
begin
  perform set_config('app.audit_actor_id', p_actor_id::text, true);
  -- Lock in a fixed order for overlapping batches, then process prerequisites first.
  perform id from public.extracted_items
    where meeting_id = p_meeting_id
      and id in (select (value ->> 'id')::uuid from jsonb_array_elements(p_items))
    order by id for update;

  for work_item in select value from jsonb_array_elements(p_items) loop
    select * into candidate from public.extracted_items
      where meeting_id = p_meeting_id and id = (work_item ->> 'id')::uuid;
    if not found or candidate.review_status = 'rejected' then
      raise exception using errcode = 'PT409', message = 'An action has changed since you opened this review.';
    end if;

    if candidate.review_status = 'approved' then
      return query select t.id, false, t.execution_type = 'agent'
        from public.tasks as t where t.extracted_item_id = candidate.id;
      continue;
    end if;

    if not (work_item ? 'changes') then
      raise exception using errcode = 'PT409', message = 'An action has changed since you opened this review.';
    end if;

    candidate := jsonb_populate_record(candidate, work_item -> 'changes');
    update public.extracted_items set
      review_status = 'approved', reviewed_by = p_actor_id, reviewed_at = now(),
      task = candidate.task, owner_user_id = candidate.owner_user_id,
      deadline_utc = candidate.deadline_utc, deadline_timezone = candidate.deadline_timezone,
      priority = candidate.priority, rejection_reason = candidate.rejection_reason
    where id = candidate.id;

    if candidate.type <> 'action' then continue; end if;

    task_row := jsonb_populate_record(null::public.tasks, work_item -> 'task');
    prerequisite_id := (work_item ->> 'prerequisite_task_id')::uuid;
    if work_item ->> 'prerequisite_candidate_id' is not null then
      select id into prerequisite_id from public.tasks
        where extracted_item_id = (work_item ->> 'prerequisite_candidate_id')::uuid
          and meeting_id = p_meeting_id;
      if not found then
        raise exception using errcode = 'PT409', message = 'Approve the prerequisite action first or include it in this approval.';
      end if;
    end if;
    if prerequisite_id is not null then
      select status into prerequisite_status from public.tasks
        where id = prerequisite_id and workspace_id = task_row.workspace_id for share;
      if not found then
        raise exception using errcode = 'PT409', message = 'The prerequisite task is no longer available.';
      end if;
    end if;

    insert into public.tasks (
      workspace_id, meeting_id, extracted_item_id, title, description, deadline_utc, priority,
      status, blocked_by, source_excerpt, created_by, external_owner_label,
      execution_type, agent_run_status, github_repository_id
    ) values (
      task_row.workspace_id, p_meeting_id, candidate.id, task_row.title, task_row.description,
      candidate.deadline_utc, candidate.priority,
      (case when prerequisite_id is not null and prerequisite_status <> 'done' then 'blocked' else 'todo' end)::public.task_status,
      prerequisite_id, candidate.source_excerpt, p_actor_id, task_row.external_owner_label,
      task_row.execution_type, task_row.agent_run_status, task_row.github_repository_id
    ) returning id into task_id;

    if candidate.owner_user_id is not null and task_row.execution_type = 'human' then
      perform 1 from public.workspace_members
        where workspace_id = task_row.workspace_id and user_id = candidate.owner_user_id for key share;
      if not found then
        raise exception using errcode = 'PT422', message = 'The selected assignee is no longer a workspace member.';
      end if;
      insert into public.task_assignees (task_id, user_id, is_primary)
        values (task_id, candidate.owner_user_id, true);
    end if;

    created := true;
    is_agent := task_row.execution_type = 'agent';
    return next;
  end loop;
end;
$$;

revoke all on function public.service_approve_meeting_items(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.service_approve_meeting_items(uuid, uuid, jsonb) to service_role;
notify pgrst, 'reload schema';
