-- Extend github_chat_drafts for end-to-end issue implementation (branch + commit + PR)
-- and add execution_type / GitHub PR fields to public.tasks.
begin;

-- 1. Extend public.github_chat_drafts
alter table public.github_chat_drafts
  add column if not exists branch_name text,
  add column if not exists base_branch text,
  add column if not exists pr_title text,
  add column if not exists changes jsonb,
  add column if not exists task_id uuid references public.tasks(id) on delete set null,
  add column if not exists branch_created boolean not null default false,
  add column if not exists expected_commit_sha text,
  add column if not exists in_flight_until timestamptz;

do $$
declare
  c record;
begin
  for c in
    select conname
    from pg_constraint
    where conrelid = 'public.github_chat_drafts'::regclass
      and contype = 'c'
      and conname <> 'github_chat_drafts_body_check'
  loop
    execute format('alter table public.github_chat_drafts drop constraint %I', c.conname);
  end loop;
end $$;

alter table public.github_chat_drafts
  add constraint github_chat_drafts_action_check
    check (action in ('create_issues', 'comment', 'implement_issue')),
  add constraint github_chat_drafts_payload_check
    check (
      (action = 'create_issues' and title is not null and length(title) between 1 and 160 and issue_number is null)
      or (action = 'comment' and title is null and issue_number is not null and issue_number > 0 and length(body) > 0)
      or (
        action = 'implement_issue'
        and branch_name is not null and length(btrim(branch_name)) between 1 and 200
        and base_branch is not null and length(btrim(base_branch)) between 1 and 200
        and pr_title is not null and length(btrim(pr_title)) between 1 and 200
        and jsonb_typeof(changes) = 'array'
        and jsonb_array_length(changes) between 1 and 25
      )
    ),
  add constraint github_chat_drafts_commit_sha_check
    check (
      (not branch_created and expected_commit_sha is null)
      or (
        branch_created
        and expected_commit_sha is not null
        and length(btrim(expected_commit_sha)) between 1 and 128
      )
    );

-- 2. Draft lifecycle RPCs: one-shot claim for issues/comments, lock/release/complete for PRs
create or replace function public.github_chat_acquire_draft(p_workspace_id uuid, p_actor_id uuid, p_draft_id uuid)
returns jsonb language plpgsql set search_path = '' as $$
declare draft public.github_chat_drafts;
begin
  delete from public.github_chat_drafts
  where id = p_draft_id and workspace_id = p_workspace_id and user_id = p_actor_id
    and action <> 'implement_issue'
    and expires_at > statement_timestamp()
  returning * into draft;
  if found then return to_jsonb(draft); end if;

  update public.github_chat_drafts
  set in_flight_until = statement_timestamp() + interval '2 minutes'
  where id = p_draft_id and workspace_id = p_workspace_id and user_id = p_actor_id
    and action = 'implement_issue'
    and expires_at > statement_timestamp()
    and (in_flight_until is null or in_flight_until <= statement_timestamp())
  returning * into draft;
  if not found then return null; end if;
  return to_jsonb(draft);
end $$;

drop function if exists public.github_chat_release_draft(uuid, uuid, uuid, boolean);

create or replace function public.github_chat_release_draft(
  p_workspace_id uuid,
  p_actor_id uuid,
  p_draft_id uuid,
  p_branch_created boolean default false,
  p_expected_commit_sha text default null
)
returns void language plpgsql set search_path = '' as $$
declare
  next_sha text := nullif(btrim(p_expected_commit_sha), '');
begin
  update public.github_chat_drafts
  set in_flight_until = null,
      expected_commit_sha = case
        when coalesce(p_branch_created, false) then coalesce(next_sha, expected_commit_sha)
        else null
      end,
      branch_created = coalesce(p_branch_created, false)
        and coalesce(next_sha, expected_commit_sha) is not null,
      expires_at = greatest(expires_at, statement_timestamp() + interval '5 minutes')
  where id = p_draft_id and workspace_id = p_workspace_id and user_id = p_actor_id;
end $$;

create or replace function public.github_chat_complete_draft(p_workspace_id uuid, p_actor_id uuid, p_draft_id uuid)
returns void language sql set search_path = '' as $$
  delete from public.github_chat_drafts
  where id = p_draft_id and workspace_id = p_workspace_id and user_id = p_actor_id;
$$;

revoke all on function public.github_chat_acquire_draft(uuid, uuid, uuid),
  public.github_chat_release_draft(uuid, uuid, uuid, boolean, text),
  public.github_chat_complete_draft(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.github_chat_acquire_draft(uuid, uuid, uuid),
  public.github_chat_release_draft(uuid, uuid, uuid, boolean, text),
  public.github_chat_complete_draft(uuid, uuid, uuid)
  to service_role;

-- 3. Extend public.tasks for AI-assigned execution & GitHub PR tracking
alter table public.tasks
  add column if not exists execution_type text not null default 'human'
    check (execution_type in ('human', 'agent')),
  add column if not exists github_repository_id bigint,
  add column if not exists github_pr_url text,
  add column if not exists agent_run_status text
    check (agent_run_status is null or agent_run_status in ('idle', 'drafted', 'running', 'pr_opened', 'failed'));

commit;
