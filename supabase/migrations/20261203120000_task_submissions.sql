-- Task work uses a private bucket. Only FastAPI can reserve paths or sign access.
insert into storage.buckets (id, name, public, file_size_limit)
values ('task-submissions', 'task-submissions', false, 26214400)
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit;

create table public.task_submissions (
  id uuid primary key,
  task_id uuid not null references public.tasks(id) on delete cascade,
  submitted_by uuid references auth.users(id) on delete set null,
  link_url text,
  attachments jsonb not null default '[]',
  created_at timestamptz not null default now(),
  submitted_at timestamptz,
  email_attempts smallint not null default 0 check (email_attempts between 0 and 3),
  email_next_attempt_at timestamptz not null default now(),
  email_sent_at timestamptz,
  constraint task_submission_attachments_chk check (
    jsonb_typeof(attachments) = 'array' and jsonb_array_length(attachments) <= 5
  ),
  constraint task_submission_content_chk check (
    link_url is not null or jsonb_array_length(attachments) > 0
  ),
  constraint task_submission_link_chk check (
    link_url is null or (length(link_url) <= 2048 and link_url ~ '^https?://')
  )
);

create index task_submissions_task_idx
  on public.task_submissions (task_id, submitted_at desc) where submitted_at is not null;
create index task_submissions_email_idx
  on public.task_submissions (email_next_attempt_at)
  where submitted_at is not null and email_sent_at is null and email_attempts < 3;
create index task_submissions_drafts_idx
  on public.task_submissions (created_at) where submitted_at is null;

create table public.task_submission_file_cleanup (
  path text primary key,
  remove_after timestamptz not null
);
create index task_submission_file_cleanup_due_idx on public.task_submission_file_cleanup (remove_after);

alter table public.task_submissions enable row level security;
alter table public.task_submission_file_cleanup enable row level security;
revoke all on public.task_submissions, public.task_submission_file_cleanup from public, anon, authenticated;
grant select, insert, update, delete on public.task_submissions, public.task_submission_file_cleanup to service_role;

-- Wait until issued upload tokens have expired before removing any files. This also
-- runs when a task or workspace is deleted and its submissions are cascaded.
create function private.queue_task_submission_file_cleanup()
returns trigger
language plpgsql security definer set search_path = ''
as $$
begin
  insert into public.task_submission_file_cleanup (path, remove_after)
  select attachment ->> 'path', now() + interval '3 hours'
  from jsonb_array_elements(old.attachments) as attachment
  on conflict (path) do nothing;
  return old;
end;
$$;

revoke execute on function private.queue_task_submission_file_cleanup() from public, anon, authenticated;
create trigger task_submissions_queue_file_cleanup
after delete on public.task_submissions
for each row execute function private.queue_task_submission_file_cleanup();

create function private.missing_task_submission_uploads(p_attachments jsonb)
returns setof text
language sql stable set search_path = ''
as $$
  select attachment ->> 'path'
  from jsonb_array_elements(p_attachments) as attachment
  where not exists (
    select 1 from storage.objects as object
    where object.bucket_id = 'task-submissions'
      and object.name = attachment ->> 'path'
      and object.metadata ->> 'size' = attachment ->> 'size_bytes'
  );
$$;

revoke execute on function private.missing_task_submission_uploads(jsonb) from public, anon, authenticated;

create function public.get_task_submission_missing_uploads(p_submission_id uuid)
returns setof text
language sql stable security definer set search_path = ''
as $$
  select missing.path
  from public.task_submissions as submission
  cross join lateral private.missing_task_submission_uploads(submission.attachments) as missing(path)
  where submission.id = p_submission_id and submission.submitted_at is null;
$$;

revoke execute on function public.get_task_submission_missing_uploads(uuid) from public, anon, authenticated;
grant execute on function public.get_task_submission_missing_uploads(uuid) to service_role;

-- Submit exactly once, after verifying the actor and all Storage objects. The
-- timestamp also queues the notification so a process restart cannot lose it.
create function public.finalize_task_submission(p_submission_id uuid, p_task_id uuid, p_actor_id uuid)
returns boolean
language plpgsql security definer set search_path = ''
as $$
declare
  submission public.task_submissions;
begin
  select s.* into submission
  from public.task_submissions as s
  join public.task_assignees as a on a.task_id = s.task_id and a.user_id = p_actor_id
  join public.tasks as t on t.id = s.task_id
  join public.workspace_members as wm on wm.workspace_id = t.workspace_id and wm.user_id = p_actor_id
  join public.meetings as m on m.id = t.meeting_id and m.lifecycle = 'active'
  where s.id = p_submission_id and s.task_id = p_task_id and s.submitted_by = p_actor_id
  for update of s;

  if not found then
    raise sqlstate 'P0002' using message = 'Submission not found.';
  end if;
  if submission.submitted_at is not null then
    return false;
  end if;
  if submission.created_at <= now() - interval '24 hours' then
    raise sqlstate '22023' using message = 'This upload has expired. Select your files and start again.';
  end if;
  if exists (select 1 from private.missing_task_submission_uploads(submission.attachments)) then
    raise sqlstate '22023' using message = 'One or more files have not finished uploading. Retry the submission.';
  end if;

  update public.task_submissions
  set submitted_at = now(), email_next_attempt_at = now()
  where id = p_submission_id;
  return true;
end;
$$;

revoke execute on function public.finalize_task_submission(uuid, uuid, uuid) from public, anon, authenticated;
grant execute on function public.finalize_task_submission(uuid, uuid, uuid) to service_role;
