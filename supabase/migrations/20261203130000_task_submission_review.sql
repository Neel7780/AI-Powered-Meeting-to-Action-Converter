alter table public.task_submissions
  add column is_current boolean not null default false,
  add column replaces_submission_id uuid,
  add column retained_attachment_ids uuid[] not null default '{}';

-- Keep submitted work from before this migration. If an assignee sent multiple
-- submissions, their latest is the one the board shows and allows them to edit.
with latest as (
  select distinct on (task_id, submitted_by) id
  from public.task_submissions
  where submitted_at is not null and submitted_by is not null
  order by task_id, submitted_by, submitted_at desc, id desc
)
update public.task_submissions s set is_current = true from latest where s.id = latest.id;
update public.task_submissions set is_current = true where submitted_at is not null and submitted_by is null;

create unique index task_submission_one_current_per_assignee
  on public.task_submissions (task_id, submitted_by) where is_current and submitted_by is not null;

alter table public.task_submissions drop constraint task_submission_content_chk;
alter table public.task_submissions add constraint task_submission_content_chk check (
  link_url is not null or jsonb_array_length(attachments) > 0 or cardinality(retained_attachment_ids) > 0
);

create table public.task_work_done (
  task_id uuid not null,
  user_id uuid not null,
  marked_at timestamptz not null default now(),
  primary key (task_id, user_id),
  foreign key (task_id, user_id) references public.task_assignees(task_id, user_id) on delete cascade
);

alter table public.task_work_done enable row level security;
revoke all on public.task_work_done from public, anon, authenticated;
grant select, insert, update, delete on public.task_work_done to service_role;

-- Files retained by an edit still belong to the replacement submission.
create or replace function private.queue_task_submission_file_cleanup()
returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  insert into public.task_submission_file_cleanup (path, remove_after)
  select attachment ->> 'path', now() + interval '3 hours'
  from jsonb_array_elements(old.attachments) as attachment
  where not exists (
    select 1 from public.task_submissions as remaining
    where remaining.task_id = old.task_id
      and remaining.is_current
      and remaining.attachments @> jsonb_build_array(jsonb_build_object('path', attachment ->> 'path'))
  )
  on conflict (path) do nothing;
  return old;
end;
$$;

create or replace function public.finalize_task_submission(p_submission_id uuid, p_task_id uuid, p_actor_id uuid)
returns boolean
language plpgsql security definer set search_path = ''
as $$
declare
  submission public.task_submissions;
  previous public.task_submissions;
  kept jsonb;
begin
  -- Serialize initial submissions and edits by the same assignee.
  perform 1
  from public.task_assignees a
  join public.tasks t on t.id = a.task_id
  join public.workspace_members wm on wm.workspace_id = t.workspace_id and wm.user_id = a.user_id
  join public.meetings m on m.id = t.meeting_id and m.lifecycle = 'active'
  where a.task_id = p_task_id and a.user_id = p_actor_id
  for update of a;
  if not found then
    raise sqlstate 'P0002' using message = 'Submission not found.';
  end if;

  select s.* into submission
  from public.task_submissions s
  where s.id = p_submission_id and s.task_id = p_task_id and s.submitted_by = p_actor_id
  for update;
  if not found then
    raise sqlstate 'P0002' using message = 'Submission not found.';
  end if;
  if submission.submitted_at is not null then
    return false;
  end if;
  if submission.created_at <= now() - interval '24 hours' then
    raise sqlstate '22023' using message = 'This upload has expired. Select your files and start again.';
  end if;

  select s.* into previous
  from public.task_submissions s
  where s.task_id = p_task_id and s.submitted_by = p_actor_id and s.is_current;
  if previous.id is distinct from submission.replaces_submission_id then
    raise sqlstate '22023' using message = 'There is a newer submission. Reload and choose Modify submission.';
  end if;
  if exists (select 1 from private.missing_task_submission_uploads(submission.attachments)) then
    raise sqlstate '22023' using message = 'One or more files have not finished uploading. Retry the submission.';
  end if;

  select coalesce(jsonb_agg(attachment order by position), '[]'::jsonb) into kept
  from jsonb_array_elements(coalesce(previous.attachments, '[]')) with ordinality as files(attachment, position)
  where (attachment ->> 'id')::uuid = any(submission.retained_attachment_ids);

  if jsonb_array_length(kept) <> cardinality(submission.retained_attachment_ids) then
    raise sqlstate '22023' using message = 'A file being kept no longer belongs to the current submission.';
  end if;

  update public.task_submissions set is_current = false where id = previous.id;
  update public.task_submissions
  set submitted_at = now(), email_next_attempt_at = now(), is_current = true,
      attachments = kept || submission.attachments
  where id = p_submission_id;
  -- Queue only replaced files once the new version holds references to kept files.
  delete from public.task_submissions where id = previous.id;
  return true;
end;
$$;

create function public.get_task_work_summary(p_workspace_id uuid)
returns table(task_id uuid, submitted_by_me boolean, review_count integer, latest_at timestamptz)
language sql stable security definer set search_path = ''
as $$
  with viewer as (
    select wm.user_id, wm.role
    from public.workspace_members wm
    where wm.workspace_id = p_workspace_id and wm.user_id = (select auth.uid())
  ), ready as (
    select s.task_id, s.submitted_by as user_id, s.submitted_at as ready_at
    from public.task_submissions s
    join public.tasks t on t.id = s.task_id
    where t.workspace_id = p_workspace_id and s.is_current
    union all
    select d.task_id, d.user_id, d.marked_at
    from public.task_work_done d
    join public.tasks t on t.id = d.task_id
    where t.workspace_id = p_workspace_id
  ), visible as (
    select r.*, v.user_id as viewer_id,
      (v.role in ('owner', 'admin', 'organiser') or m.organiser_id = v.user_id) as reviewer
    from ready r
    join public.tasks t on t.id = r.task_id
    join public.meetings m on m.id = t.meeting_id and m.lifecycle = 'active'
    cross join viewer v
    where (r.user_id = v.user_id or v.role in ('owner', 'admin', 'organiser') or m.organiser_id = v.user_id)
      and private.user_can_view_meeting(m.id)
  )
  select v.task_id, coalesce(bool_or(v.user_id = v.viewer_id), false),
    (count(distinct v.user_id) filter (where v.reviewer)
      + count(*) filter (where v.reviewer and v.user_id is null))::integer,
    max(v.ready_at)
  from visible v
  group by v.task_id
  order by v.task_id;
$$;

revoke execute on function public.get_task_work_summary(uuid) from public, anon;
grant execute on function public.get_task_work_summary(uuid) to authenticated;
