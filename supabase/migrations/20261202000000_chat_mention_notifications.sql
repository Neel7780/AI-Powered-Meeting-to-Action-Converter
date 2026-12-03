-- ============================================================
-- Migration 20261202000000: Persistent Real-Time Chat @Mention Notifications
-- Extends public.notifications for workspace chat @mentions, adds
-- server-side idempotent mention extraction trigger, and enables Realtime.
-- ============================================================

-- 1. Extend notification_event enum with chat_mention
alter type public.notification_event add value if not exists 'chat_mention';

-- 2. Extend public.notifications with workspace chat metadata & read state
alter table public.notifications
  add column if not exists workspace_id uuid references public.workspaces(id) on delete cascade,
  add column if not exists conversation_id uuid references public.conversations(id) on delete cascade,
  add column if not exists message_id uuid references public.messages(id) on delete cascade,
  add column if not exists sender_id uuid references auth.users(id) on delete set null,
  add column if not exists title text,
  add column if not exists body text,
  add column if not exists read_at timestamptz;

create index if not exists notifications_user_ws_unread_idx
  on public.notifications(user_id, workspace_id, created_at desc)
  where read_at is null;

create index if not exists notifications_message_idx
  on public.notifications(message_id)
  where message_id is not null;

-- 3. Enable Supabase Realtime publication for public.notifications idempotently
do $$
begin
  if exists (
    select 1 from pg_publication
    where pubname = 'supabase_realtime'
      and not puballtables
  ) and not exists (
    select 1 from pg_publication_tables
    where pubname = 'supabase_realtime'
      and schemaname = 'public'
      and tablename = 'notifications'
  ) then
    alter publication supabase_realtime add table public.notifications;
  end if;
end $$;

-- 4. Server-side idempotent @mention notification trigger on public.messages
create or replace function private.handle_chat_message_mentions()
returns trigger
language plpgsql
security definer
set search_path = public, private, pg_temp
as $$
declare
  v_conv record;
  v_dm_member_count integer := 0;
  v_sender_name text := 'A teammate';
  v_conv_label text := 'chat';
  v_sanitized_content text;
  v_has_mass_mention boolean := false;
  v_candidate record;
  v_display_name text;
  v_first_name text;
  v_email_local text;
  v_matched boolean;
  v_idemp_key text;
begin
  if NEW.is_sticker or NEW.deleted_at is not null or NEW.content is null then
    return NEW;
  end if;

  if position('@' in NEW.content) = 0 then
    return NEW;
  end if;

  select id, workspace_id, type, name, topic, is_private
    into v_conv
    from public.conversations
   where id = NEW.conversation_id;

  if not found then
    return NEW;
  end if;

  -- 1:1 DMs continue generating normal DM notifications rather than @mention notifications;
  -- channels and multi-user group DMs (3+ members) generate @mention notifications.
  if v_conv.type = 'dm' then
    select count(*) into v_dm_member_count
      from public.conversation_members
     where conversation_id = NEW.conversation_id;
    if v_dm_member_count < 3 then
      return NEW;
    end if;
  end if;

  select coalesce(
           nullif(btrim(p.display_name), ''),
           nullif(split_part(coalesce(p.email, ''), '@', 1), ''),
           'A teammate'
         )
    into v_sender_name
    from public.profiles p
   where p.id = NEW.sender_id;

  if v_conv.type = 'channel' then
    v_conv_label := '#' || coalesce(nullif(btrim(v_conv.name), ''), 'channel');
  elsif v_conv.topic is not null and btrim(v_conv.topic) <> '' and v_conv.topic !~* '^(dm:|gdm:)' then
    v_conv_label := btrim(v_conv.topic);
  else
    v_conv_label := 'group conversation';
  end if;

  -- Strip email addresses so domain tokens like user@example.com do not trigger @example
  v_sanitized_content := regexp_replace(
    NEW.content,
    '[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',
    ' ',
    'g'
  );
  v_has_mass_mention := v_sanitized_content ~* '(^|[^a-zA-Z0-9._+-])@(everyone|all)($|[^a-zA-Z0-9_.-])';

  for v_candidate in
    select distinct
      wm.user_id,
      coalesce(btrim(p.display_name), '') as display_name,
      coalesce(btrim(p.email), '') as email
    from public.workspace_members wm
    join public.profiles p on p.id = wm.user_id
    where wm.workspace_id = NEW.workspace_id
      and wm.user_id <> NEW.sender_id
      and (
        (v_conv.type = 'channel' and coalesce(v_conv.is_private, false) = false)
        or exists (
          select 1
            from public.conversation_members cm
           where cm.conversation_id = NEW.conversation_id
             and cm.user_id = wm.user_id
        )
      )
  loop
    v_matched := v_has_mass_mention;
    v_display_name := v_candidate.display_name;
    v_first_name := split_part(v_display_name, ' ', 1);
    v_email_local := case
      when position('@' in v_candidate.email) > 1 then split_part(v_candidate.email, '@', 1)
      else ''
    end;

    -- Explicit <@uuid> mention token
    if v_sanitized_content ~* ('<@' || regexp_replace(v_candidate.user_id::text, '([.^$*+?()[\]{}|\\])', '\\\1', 'g') || '>') then
      v_matched := true;
    end if;

    -- @[Full Name] or @Full Name
    if not v_matched and char_length(v_display_name) >= 2 then
      if v_sanitized_content ~* (
        '(^|[^a-zA-Z0-9._+-])@(\[' ||
        regexp_replace(v_display_name, '([.^$*+?()[\]{}|\\])', '\\\1', 'g') ||
        '\]|' ||
        regexp_replace(v_display_name, '([.^$*+?()[\]{}|\\])', '\\\1', 'g') ||
        ')($|[^a-zA-Z0-9_.-])'
      ) then
        v_matched := true;
      end if;
    end if;

    -- @FirstName (boundary-checked so @man does not match Manali)
    if not v_matched and char_length(v_first_name) >= 2 and lower(v_first_name) <> lower(v_display_name) then
      if v_sanitized_content ~* (
        '(^|[^a-zA-Z0-9._+-])@' ||
        regexp_replace(v_first_name, '([.^$*+?()[\]{}|\\])', '\\\1', 'g') ||
        '($|[^a-zA-Z0-9_.-])'
      ) then
        v_matched := true;
      end if;
    end if;

    -- @email_local_part
    if not v_matched and char_length(v_email_local) >= 2 then
      if v_sanitized_content ~* (
        '(^|[^a-zA-Z0-9._+-])@' ||
        regexp_replace(v_email_local, '([.^$*+?()[\]{}|\\])', '\\\1', 'g') ||
        '($|[^a-zA-Z0-9_.-])'
      ) then
        v_matched := true;
      end if;
    end if;

    if v_matched then
      if v_conv.type = 'dm' and (v_conv.topic is null or btrim(v_conv.topic) = '' or v_conv.topic ~* '^(dm:|gdm:)') then
        select coalesce(
                 nullif(string_agg(
                   coalesce(
                     nullif(btrim(p2.display_name), ''),
                     nullif(split_part(coalesce(p2.email, ''), '@', 1), ''),
                     'Member'
                   ),
                   ', ' order by p2.id
                 ), ''),
                 'group conversation'
               )
          into v_conv_label
          from public.conversation_members cm2
          join public.profiles p2 on p2.id = cm2.user_id
         where cm2.conversation_id = NEW.conversation_id
           and cm2.user_id <> v_candidate.user_id;
      end if;

      v_idemp_key := 'chat_mention:' || NEW.id::text || ':' || v_candidate.user_id::text;
      insert into public.notifications (
        user_id,
        workspace_id,
        conversation_id,
        message_id,
        sender_id,
        channel,
        event_type,
        status,
        title,
        body,
        sent_at,
        idempotency_key
      ) values (
        v_candidate.user_id,
        NEW.workspace_id,
        NEW.conversation_id,
        NEW.id,
        NEW.sender_id,
        'in_app',
        'chat_mention',
        'sent',
        v_sender_name || ' mentioned you in ' || v_conv_label,
        left(NEW.content, 240),
        now(),
        v_idemp_key
      )
      on conflict (idempotency_key) do nothing;
    end if;
  end loop;

  return NEW;
end;
$$;

revoke execute on function private.handle_chat_message_mentions() from public, anon, authenticated;

drop trigger if exists messages_create_mention_notifications on public.messages;
create trigger messages_create_mention_notifications
  after insert on public.messages
  for each row execute function private.handle_chat_message_mentions();

-- Keep the existing recipient policy, and enforce current conversation access
-- for mention rows read directly or delivered by Supabase Realtime.
create policy notifications_chat_mention_access
on public.notifications as restrictive for all to authenticated
using (
  event_type::text <> 'chat_mention'
  or private.user_can_access_conversation(conversation_id)
)
with check (
  event_type::text <> 'chat_mention'
  or private.user_can_access_conversation(conversation_id)
);
