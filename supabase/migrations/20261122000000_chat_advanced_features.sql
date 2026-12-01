-- ============================================================
-- Migration 20261122000000: Advanced Workspace Chat Features
-- Covers: Conversation Pins, Group DMs Support, and Indexing
-- ============================================================

-- 1. CONVERSATION PINS TABLE
create table if not exists public.conversation_pins (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null,
  conversation_id uuid not null,
  message_id uuid not null,
  pinned_by uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  constraint conversation_pins_conv_msg_uq unique (conversation_id, message_id),
  -- Foreign key ensuring conversation belongs to the workspace
  constraint conversation_pins_conv_ws_fk
    foreign key (conversation_id, workspace_id)
    references public.conversations(id, workspace_id)
    on delete cascade,
  -- Foreign key ensuring message belongs to the exact conversation and workspace
  constraint conversation_pins_msg_conv_ws_fk
    foreign key (message_id, conversation_id, workspace_id)
    references public.messages(id, conversation_id, workspace_id)
    on delete cascade,
  -- Profile foreign key
  constraint conversation_pins_pinned_by_profiles_fkey
    foreign key (pinned_by) references public.profiles(id) on delete cascade
);

create index if not exists conversation_pins_conv_idx
  on public.conversation_pins(conversation_id);

create index if not exists conversation_pins_msg_idx
  on public.conversation_pins(message_id);

create index if not exists conversation_pins_ws_idx
  on public.conversation_pins(workspace_id);

-- Enable RLS
alter table public.conversation_pins enable row level security;

-- Revoke all default & direct write privileges from public, anon, and authenticated:
-- Pin creation, update, and deletion must only be executed through the authenticated FastAPI endpoints (service_role)
revoke all on table public.conversation_pins from public, anon, authenticated;

-- Allow authenticated users to read pinned messages subject to RLS
grant select on table public.conversation_pins to authenticated;
grant all on table public.conversation_pins to service_role;

-- RLS Policies
-- Drop any legacy or write policies if present
drop policy if exists conversation_pins_insert on public.conversation_pins;
drop policy if exists conversation_pins_update on public.conversation_pins;
drop policy if exists conversation_pins_delete on public.conversation_pins;

-- SELECT: Members with access to the conversation can view pins
-- Uses one-argument helper defined in Phase 0: private.user_can_access_conversation(uuid)
drop policy if exists conversation_pins_select on public.conversation_pins;
create policy conversation_pins_select
  on public.conversation_pins for select to authenticated
  using (private.user_can_access_conversation(conversation_id));

-- Realtime publication for conversation_pins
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
      and tablename = 'conversation_pins'
  ) then
    alter publication supabase_realtime add table public.conversation_pins;
  end if;
end $$;
