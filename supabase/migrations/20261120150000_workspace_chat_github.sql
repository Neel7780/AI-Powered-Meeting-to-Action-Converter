begin;

alter table public.github_repository_permissions
  drop constraint github_repository_permissions_denied_actions_check,
  add constraint github_repository_permissions_denied_actions_check check (denied_actions <@ array[
    'read_repository', 'read_issues', 'read_pull_requests', 'create_issues', 'comment',
    'create_branch', 'open_pull_request'
  ]::text[]);

create table public.chat_usage_windows (
  scope text not null check (scope in ('global_day', 'user_day', 'user_minute')),
  subject text not null,
  window_start timestamptz not null,
  used integer not null check (used > 0),
  primary key (scope, subject, window_start)
);

create table public.github_chat_drafts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  user_id uuid not null,
  repository_id bigint not null,
  installation_id bigint not null,
  repository_name text not null,
  action text not null check (action in ('create_issues', 'comment')),
  title text,
  issue_number bigint,
  body text not null check (length(body) <= 3000),
  expires_at timestamptz not null default (now() + interval '5 minutes'),
  foreign key (workspace_id, repository_id, user_id)
    references public.github_repository_permissions(workspace_id, repository_id, user_id) on delete cascade,
  check ((action = 'create_issues' and title is not null and length(title) between 1 and 160 and issue_number is null)
    or (action = 'comment' and title is null and issue_number is not null and issue_number > 0 and length(body) > 0))
);
create index github_chat_drafts_grant_idx on public.github_chat_drafts(workspace_id, repository_id, user_id);

alter table public.chat_usage_windows enable row level security;
alter table public.github_chat_drafts enable row level security;
revoke all on public.chat_usage_windows, public.github_chat_drafts from public, anon, authenticated;
grant select, insert, update, delete on public.chat_usage_windows, public.github_chat_drafts to service_role;

create function public.chat_reserve_turn(p_workspace_id uuid, p_actor_id uuid,
  p_user_daily_limit integer, p_global_daily_limit integer, p_user_minute_limit integer)
returns text language plpgsql set search_path = '' as $$
declare
  utc_day timestamptz := date_trunc('day', statement_timestamp(), 'UTC');
  current_minute timestamptz := date_trunc('minute', statement_timestamp());
  actor text := p_actor_id::text;
  global_used integer;
  user_used integer;
  minute_used integer;
begin
  if not exists (select 1 from public.workspace_members m
    where m.workspace_id = p_workspace_id and m.user_id = p_actor_id) then
    return 'denied';
  end if;

  -- Serialize the three checks and increments across workers and workspaces.
  perform pg_advisory_xact_lock(1306148324, 1);
  select used into global_used from public.chat_usage_windows
    where scope = 'global_day' and subject = '' and window_start = utc_day;
  select used into user_used from public.chat_usage_windows
    where scope = 'user_day' and subject = actor and window_start = utc_day;
  select used into minute_used from public.chat_usage_windows
    where scope = 'user_minute' and subject = actor and window_start = current_minute;

  if coalesce(global_used, 0) >= p_global_daily_limit then return 'global_day'; end if;
  if coalesce(user_used, 0) >= p_user_daily_limit then return 'user_day'; end if;
  if coalesce(minute_used, 0) >= p_user_minute_limit then return 'user_minute'; end if;

  if global_used is null then
    delete from public.chat_usage_windows where window_start < utc_day;
    delete from public.github_chat_drafts where expires_at <= statement_timestamp();
  end if;
  insert into public.chat_usage_windows as counters (scope, subject, window_start, used)
    values ('global_day', '', utc_day, 1), ('user_day', actor, utc_day, 1),
           ('user_minute', actor, current_minute, 1)
    on conflict (scope, subject, window_start) do update set used = counters.used + 1;
  return 'ok';
end $$;

create function public.github_chat_repositories(p_workspace_id uuid, p_actor_id uuid)
returns table (repository_id bigint, full_name text, level text, denied_actions text[], permissions jsonb)
language sql stable set search_path = '' as $$
  select r.repository_id, r.full_name, p.level, p.denied_actions, i.permissions
  from public.github_repository_permissions p
  join public.github_repositories r using (workspace_id, repository_id)
  join public.github_installations i on i.id = r.installation_id
  join public.workspace_members m on m.workspace_id = p.workspace_id and m.user_id = p.user_id
  where p.workspace_id = p_workspace_id and p.user_id = p_actor_id and r.connected and i.status = 'active'
  order by r.full_name, r.repository_id;
$$;

create or replace function public.github_repository_context(p_workspace_id uuid, p_actor_id uuid, p_repository_id bigint)
returns jsonb language sql stable set search_path = '' as $$
  select jsonb_build_object('installation_id', r.installation_id, 'full_name', r.full_name,
    'level', p.level, 'denied_actions', p.denied_actions, 'permissions', i.permissions)
  from public.github_repositories r join public.github_installations i on i.id = r.installation_id
  join public.github_repository_permissions p on p.workspace_id = r.workspace_id and p.repository_id = r.repository_id
  join public.workspace_members m on m.workspace_id = p.workspace_id and m.user_id = p.user_id
  where r.workspace_id = p_workspace_id and r.repository_id = p_repository_id and p.user_id = p_actor_id
    and r.connected and i.status = 'active';
$$;

create function public.github_chat_claim_draft(p_workspace_id uuid, p_actor_id uuid, p_draft_id uuid)
returns jsonb language plpgsql set search_path = '' as $$
declare draft public.github_chat_drafts;
begin
  delete from public.github_chat_drafts
  where id = p_draft_id and workspace_id = p_workspace_id and user_id = p_actor_id
    and expires_at > statement_timestamp()
  returning * into draft;
  if not found then return null; end if;
  return to_jsonb(draft);
end $$;

revoke all on function public.chat_reserve_turn(uuid, uuid, integer, integer, integer),
  public.github_chat_repositories(uuid, uuid), public.github_chat_claim_draft(uuid, uuid, uuid)
  from public, anon, authenticated;
grant execute on function public.chat_reserve_turn(uuid, uuid, integer, integer, integer),
  public.github_chat_repositories(uuid, uuid), public.github_chat_claim_draft(uuid, uuid, uuid)
  to service_role;

commit;
