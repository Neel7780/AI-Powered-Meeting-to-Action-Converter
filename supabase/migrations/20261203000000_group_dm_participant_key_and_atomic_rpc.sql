-- Migration 20261203000000: Database-backed Group DM Uniqueness & Atomic Creation RPC
-- Adds canonical sorted participant_key + unique index on public.conversations,
-- safe backfill for existing group DMs, and atomic transaction/rollback RPCs
-- for concurrency-safe group DM lookup/creation independent of custom names.

-- 1. Add canonical participant_key column for multi-user (3+) group DMs
alter table public.conversations
  add column if not exists participant_key text;

-- Enforce format when set: strictly lowercase sorted 3+ UUID list prefixed with 'gdm:' on private DMs
alter table public.conversations drop constraint if exists conversations_group_dm_participant_key_chk;
alter table public.conversations add constraint conversations_group_dm_participant_key_chk check (
  participant_key is null
  or (
    type = 'dm'
    and is_private = true
    and participant_key ~ '^gdm:[0-9a-f-]+(:[0-9a-f-]+){2,}$'
  )
);

-- 2. Immutable canonical key builder (sorted unique lowercase UUIDs, independent of topic/custom name)
create or replace function private.canonical_group_participant_key(p_user_ids uuid[])
returns text
language sql
immutable
as $$
  select case
    when array_length(sub.sorted_ids, 1) >= 3
      then 'gdm:' || array_to_string(sub.sorted_ids, ':')
    else null
  end
  from (
    select array_agg(distinct lower(u::text) order by lower(u::text)) as sorted_ids
      from unnest(coalesce(p_user_ids, '{}'::uuid[])) as u
     where u is not null
  ) sub;
$$;

revoke all on function private.canonical_group_participant_key(uuid[]) from public, anon, authenticated;

-- 3. Backfill participant_key safely for existing 3+ member group DMs (oldest row owns canonical key)
with computed_groups as (
  select
    c.id as conversation_id,
    c.workspace_id,
    'gdm:' || string_agg(distinct lower(cm.user_id::text), ':' order by lower(cm.user_id::text)) as computed_key,
    row_number() over (
      partition by c.workspace_id,
        'gdm:' || string_agg(distinct lower(cm.user_id::text), ':' order by lower(cm.user_id::text))
      order by c.created_at asc, c.id asc
    ) as rn
  from public.conversations c
  join public.conversation_members cm on cm.conversation_id = c.id
  where c.type = 'dm'
    and c.is_private = true
    and c.participant_key is null
  group by c.id, c.workspace_id, c.created_at
  having count(distinct cm.user_id) >= 3
)
update public.conversations c
   set participant_key = cg.computed_key
  from computed_groups cg
 where c.id = cg.conversation_id
   and cg.rn = 1
   and not exists (
     select 1
       from public.conversations existing
      where existing.workspace_id = cg.workspace_id
        and existing.type = 'dm'
        and existing.participant_key = cg.computed_key
   );

-- Database-level uniqueness guarantee per workspace + sorted participant set (independent of custom topic)
create unique index if not exists conversations_workspace_group_dm_participant_key_uq
  on public.conversations (workspace_id, participant_key)
  where type = 'dm' and participant_key is not null;

-- 4. Internal atomic transactional group DM get-or-create helper
create or replace function private.get_or_create_group_dm_for_user(
  p_workspace_id uuid,
  p_creator_id uuid,
  p_participant_ids uuid[],
  p_custom_name text default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_sorted_uuids uuid[];
  v_sorted_texts text[];
  v_participant_count integer;
  v_valid_count integer;
  v_participant_key text;
  v_internal_name text;
  v_custom_topic text;
  v_existing record;
  v_created boolean := false;
begin
  if p_creator_id is null then
    raise exception 'Authentication required';
  end if;

  if p_workspace_id is null then
    raise exception 'Workspace is required';
  end if;

  -- Verify caller is a workspace member
  if not exists (
    select 1
      from public.workspace_members wm
     where wm.workspace_id = p_workspace_id
       and wm.user_id = p_creator_id
  ) then
    raise exception 'Unauthorized for workspace';
  end if;

  if cardinality(p_participant_ids) > 51 or char_length(p_custom_name) > 100 then
    raise exception 'Group conversation exceeds the participant or name limit';
  end if;

  -- Build deduplicated, lexicographically sorted participant arrays (including creator)
  select
    array_agg(distinct lower(u::text)::uuid order by lower(u::text)::uuid),
    array_agg(distinct lower(u::text) order by lower(u::text))
    into v_sorted_uuids, v_sorted_texts
    from unnest(array_append(coalesce(p_participant_ids, '{}'::uuid[]), p_creator_id)) as u
   where u is not null;

  v_participant_count := coalesce(array_length(v_sorted_uuids, 1), 0);
  if v_participant_count < 3 then
    raise exception 'A group conversation requires at least 2 other workspace members (3 members total)';
  end if;

  -- Lock memberships until creation completes so workspace removal cannot race it.
  select count(*) into v_valid_count
    from (
      select wm.user_id
        from public.workspace_members wm
       where wm.workspace_id = p_workspace_id
         and wm.user_id = any(v_sorted_uuids)
       order by wm.user_id
       for key share
    ) members;

  if v_valid_count <> v_participant_count then
    raise exception 'Some participants are not members of this workspace';
  end if;

  -- Canonical key depends strictly on sorted unique user IDs, NEVER on custom group name
  v_participant_key := 'gdm:' || array_to_string(v_sorted_texts, ':');
  -- The canonical key can be reused after removal. The historical DM keeps its name.
  v_internal_name := 'gdm:' || gen_random_uuid()::text;
  v_custom_topic := nullif(btrim(coalesce(p_custom_name, '')), '');

  -- Serialize concurrent creation attempts for the identical workspace + participant set
  perform pg_advisory_xact_lock(hashtext(p_workspace_id::text || '|' || v_participant_key));

  -- 1. Return existing group DM matching canonical participant_key OR legacy exact member set
  select
    c.id,
    c.workspace_id,
    c.type,
    c.name,
    c.topic,
    c.is_private,
    c.created_by,
    c.created_at,
    c.participant_key
    into v_existing
    from public.conversations c
   where c.workspace_id = p_workspace_id
     and c.type = 'dm'
     and c.is_private = true
     and (c.participant_key is null or c.participant_key = v_participant_key)
     and (
       select array_agg(lower(cm.user_id::text) order by lower(cm.user_id::text))
         from public.conversation_members cm
        where cm.conversation_id = c.id
     ) = v_sorted_texts
   order by (c.participant_key = v_participant_key) desc, c.created_at asc, c.id asc
   limit 1;

  if found then
    -- Stamp participant_key on legacy group row if not yet backfilled
    if v_existing.participant_key is null then
      update public.conversations
         set participant_key = v_participant_key
       where id = v_existing.id
         and participant_key is null;
    end if;

    return jsonb_build_object(
      'id', v_existing.id,
      'workspace_id', v_existing.workspace_id,
      'type', v_existing.type::text,
      'name', v_existing.name,
      'topic', v_existing.topic,
      'is_private', v_existing.is_private,
      'created_by', v_existing.created_by,
      'created_at', v_existing.created_at,
      'participant_key', v_participant_key,
      'participant_ids', to_jsonb(v_sorted_texts),
      'deduplicated', true
    );
  end if;

  -- 2. Insert conversation + all members atomically inside this PL/pgSQL transaction.
  -- Any failure during conversation_members insert rolls back the entire function.
  insert into public.conversations (
    workspace_id,
    type,
    name,
    topic,
    is_private,
    created_by,
    participant_key
  ) values (
    p_workspace_id,
    'dm',
    v_internal_name,
    v_custom_topic,
    true,
    p_creator_id,
    v_participant_key
  )
  on conflict (workspace_id, participant_key)
    where type = 'dm' and participant_key is not null
  do nothing
  returning id, workspace_id, type, name, topic, is_private, created_by, created_at, participant_key
    into v_existing;

  if not found then
    select
      c.id,
      c.workspace_id,
      c.type,
      c.name,
      c.topic,
      c.is_private,
      c.created_by,
      c.created_at,
      c.participant_key
      into v_existing
      from public.conversations c
     where c.workspace_id = p_workspace_id
       and c.type = 'dm'
       and c.participant_key = v_participant_key
       and (
         select array_agg(lower(cm.user_id::text) order by lower(cm.user_id::text))
           from public.conversation_members cm
          where cm.conversation_id = c.id
       ) = v_sorted_texts
     limit 1;

    if not found then
      raise exception using errcode = '40001', message = 'Group membership changed. Retry creating the group.';
    end if;

    return jsonb_build_object(
      'id', v_existing.id,
      'workspace_id', v_existing.workspace_id,
      'type', v_existing.type::text,
      'name', v_existing.name,
      'topic', v_existing.topic,
      'is_private', v_existing.is_private,
      'created_by', v_existing.created_by,
      'created_at', v_existing.created_at,
      'participant_key', coalesce(v_existing.participant_key, v_participant_key),
      'participant_ids', to_jsonb(v_sorted_texts),
      'deduplicated', true
    );
  end if;

  v_created := true;

  insert into public.conversation_members (conversation_id, user_id)
  select v_existing.id, u
    from unnest(v_sorted_uuids) as u
  on conflict (conversation_id, user_id) do nothing;

  return jsonb_build_object(
    'id', v_existing.id,
    'workspace_id', v_existing.workspace_id,
    'type', v_existing.type::text,
    'name', v_existing.name,
    'topic', v_existing.topic,
    'is_private', v_existing.is_private,
    'created_by', v_existing.created_by,
    'created_at', v_existing.created_at,
    'participant_key', v_participant_key,
    'participant_ids', to_jsonb(v_sorted_texts),
    'deduplicated', not v_created
  );
end;
$$;

revoke all on function private.get_or_create_group_dm_for_user(uuid, uuid, uuid[], text) from public, anon, authenticated;

-- 5. Authenticated client RPC wrapper (uses auth.uid())
create or replace function public.get_or_create_group_dm_conversation(
  p_workspace_id uuid,
  p_participant_ids uuid[],
  p_custom_name text default null
)
returns jsonb
language sql
security definer
set search_path = ''
as $$
  select private.get_or_create_group_dm_for_user(
    p_workspace_id,
    auth.uid(),
    p_participant_ids,
    p_custom_name
  );
$$;

revoke execute on function public.get_or_create_group_dm_conversation(uuid, uuid[], text) from public, anon;
grant  execute on function public.get_or_create_group_dm_conversation(uuid, uuid[], text) to authenticated, service_role;

-- 6. Backend service_role RPC wrapper (passes validated caller ID)
create or replace function public.service_get_or_create_group_dm_conversation(
  p_workspace_id uuid,
  p_creator_id uuid,
  p_participant_ids uuid[],
  p_custom_name text default null
)
returns jsonb
language sql
security definer
set search_path = ''
as $$
  select private.get_or_create_group_dm_for_user(
    p_workspace_id,
    p_creator_id,
    p_participant_ids,
    p_custom_name
  );
$$;

revoke execute on function public.service_get_or_create_group_dm_conversation(uuid, uuid, uuid[], text) from public, anon, authenticated;
grant  execute on function public.service_get_or_create_group_dm_conversation(uuid, uuid, uuid[], text) to service_role;


-- A changed roster no longer owns the old key, but its history remains private.
create or replace function private.clear_group_dm_key_on_member_removal()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.conversations
     set participant_key = null
   where id = old.conversation_id and participant_key is not null;
  return old;
end;
$$;

revoke execute on function private.clear_group_dm_key_on_member_removal() from public, anon, authenticated;

create trigger clear_group_dm_key_on_member_removal
after delete or update of user_id, conversation_id on public.conversation_members
for each row execute function private.clear_group_dm_key_on_member_removal();
