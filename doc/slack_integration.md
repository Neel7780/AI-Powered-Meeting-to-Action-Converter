# Slack Workspace & Identity Integration

Slack is an optional, multi-tenant communication layer for ActionPulse (`Meeting -> AI task extraction -> Human approval -> Human/AI execution -> Task completion -> Automatic Slack communication`). ActionPulse remains the single source of truth; workspaces without Slack continue operating unchanged.

## Architecture & Security Model

- **Workspace-Level Bot App:** Workspace owners and admins connect a Slack workspace via OAuth 2.0 using short-lived, single-use SHA-256 hashed states bound to `(workspace_id, user_id)`.
- **1:1 Active Mapping:** An active Slack workspace (`slack_team_id`) can be connected to at most one ActionPulse workspace at a time (`slack_installations_active_team_uq`). Disconnecting or switching frees the previous mapping.
- **No Exposed Secrets:** All Slack tables (`slack_installations`, `slack_oauth_states`, `slack_member_mappings`, `slack_link_codes`, `slack_channel_mappings`, `slack_notification_settings`, `slack_meeting_threads`, `notification_outbox`, `slack_delivery_history`, `slack_chat_drafts`, `slack_event_receipts`) have RLS enabled and access revoked from `public`, `anon`, and `authenticated`. Only the FastAPI backend (`service_role`) accesses them.
- **Token Encryption & Rotation:** Bot and refresh tokens are encrypted at rest with `Fernet` (`SLACK_TOKEN_ENCRYPTION_KEY`). When Slack token rotation is enabled (`refresh_token` + `expires_in`), tokens are automatically refreshed via `oauth.v2.access` (`grant_type=refresh_token`) before expiry or on `token_expired`. Note: when token rotation is enabled on Slack, rotated bot tokens expire every 12 hours unless refreshed; revoked installations automatically transition to `status='revoked'` and wipe stored tokens. Without token rotation enabled on Slack, long-lived `xoxb-*` bot tokens remain valid until revoked.
- **No Commercial Slack SDK:** Uses direct async/sync HTTP requests via `httpx` against Slack Web API, complying with ActionPulse zero-budget CI policies.

## Slack Developer Dashboard Configuration

Create a single publicly distributable Slack App in <https://api.slack.com/apps> using **HTTP endpoints** (do not enable Socket Mode; use Signing Secret instead of deprecated Verification Token):

1. **OAuth & Permissions**
   - **Redirect URL:** `https://ai-powered-meeting-to-action-converter-9k2z.onrender.com/api/slack/oauth/callback` (use your backend origin; local development with `ENVIRONMENT=development` also permits `http://localhost` / `http://127.0.0.1` tunnels/redirects).
   - **Bot Token Scopes (`SLACK_BOT_SCOPES`):**
     - `chat:write`
     - `channels:read`
     - `groups:read`
     - `users:read`
     - `users:read.email`
     - `im:write`
     - `commands`
     - `app_mentions:read`
   - *Optional:* Enable **Opt-In Token Rotation** under OAuth & Permissions if required; both non-rotating and rotating bot tokens are supported.
   - Under **Manage Distribution**, activate public distribution if distributing across multiple external Slack workspaces.

2. **Slash Commands**
   - Command: `/actionpulse`
   - **Request URL:** `https://ai-powered-meeting-to-action-converter-9k2z.onrender.com/api/slack/commands`
   - Short Description: `Link Slack identity, inspect assigned tasks, or check workspace status`
   - Usage Hint: `[link CODE | tasks | overdue | status | help]`

3. **Interactivity & Shortcuts**
   - Toggle **On**
   - **Request URL:** `https://ai-powered-meeting-to-action-converter-9k2z.onrender.com/api/slack/interactions`

4. **Event Subscriptions**
   - Toggle **On**
   - **Request URL:** `https://ai-powered-meeting-to-action-converter-9k2z.onrender.com/api/slack/events` (handles `url_verification` challenge after HMAC signature validation)
   - **Subscribe to Bot Events:**
     - `app_mention`
     - `app_uninstalled`
     - `tokens_revoked`

## Backend Environment Variables

Configure in `backend/.env` or Render Environment Settings (never place Slack secrets in frontend `VITE_*` variables):

```env
SLACK_CLIENT_ID=<Slack App Client ID>
SLACK_CLIENT_SECRET=<Slack App Client Secret>
SLACK_SIGNING_SECRET=<Slack Signing Secret (used for HMAC-SHA256 v0 verification)>
SLACK_REDIRECT_URI=https://ai-powered-meeting-to-action-converter-9k2z.onrender.com/api/slack/oauth/callback
SLACK_BOT_SCOPES=chat:write,channels:read,groups:read,users:read,users:read.email,im:write,commands,app_mentions:read
SLACK_TOKEN_ENCRYPTION_KEY=<Fernet key from: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())">
SLACK_INTEGRATION_ENABLED=true
```

Keep `SLACK_INTEGRATION_ENABLED=false` where Slack is disabled; workspaces continue operating normally.

## Database Migration & Rollback

- **Forward Migration:** `supabase/migrations/20261204000000_slack_integration.sql`
  - Additively adds `slack_delivery_required` and `slack_delivery_status` to `public.tasks`.
  - Creates the 11 service-role Slack tables, indexes, RLS policies, RPCs (`slack_assert_admin`, `slack_audit`, `slack_begin_oauth_state`, `slack_consume_oauth_state`, `slack_complete_installation`, `slack_create_link_code`, `slack_consume_link_code`, `slack_claim_outbox_batch`, `slack_claim_chat_draft`), and atomic triggers on `public.tasks` and `public.workspace_members`.
- **Safe Rollback SQL** (only if removing Slack tables completely before production launch):

```sql
drop trigger if exists workspace_members_enqueue_slack_match on public.workspace_members;
drop trigger if exists tasks_enqueue_slack_outbox on public.tasks;
drop function if exists private.enqueue_member_joined_slack_match();
drop function if exists private.enqueue_task_lifecycle_outbox();
drop function if exists public.slack_claim_chat_draft(uuid, uuid, uuid);
drop function if exists public.slack_claim_outbox_batch(text, integer, uuid);
drop function if exists public.slack_consume_link_code(text, text, text);
drop function if exists public.slack_create_link_code(uuid, uuid, text, text, integer);
drop function if exists public.slack_complete_installation(uuid, uuid, text, text, text, text, text, text, text, text, timestamptz, text);
drop function if exists public.slack_consume_oauth_state(text);
drop function if exists public.slack_begin_oauth_state(uuid, uuid, text);
drop function if exists public.slack_audit(uuid, uuid, text, uuid, jsonb);
drop function if exists public.slack_assert_admin(uuid, uuid);
drop table if exists public.slack_event_receipts cascade;
drop table if exists public.slack_chat_drafts cascade;
drop table if exists public.slack_delivery_history cascade;
drop table if exists public.notification_outbox cascade;
drop table if exists public.slack_meeting_threads cascade;
drop table if exists public.slack_notification_settings cascade;
drop table if exists public.slack_channel_mappings cascade;
drop table if exists public.slack_link_codes cascade;
drop table if exists public.slack_member_mappings cascade;
drop table if exists public.slack_oauth_states cascade;
drop table if exists public.slack_installations cascade;
alter table public.tasks
  drop column if exists slack_delivery_status,
  drop column if exists slack_delivery_required;
```

## API Reference

### Workspace OAuth & Admin Settings (`owner` / `admin`)
- `GET /api/workspaces/{workspace_id}/slack`: Overview (installation metadata, notification preferences, channels, member mappings, delivery history, pending outbox). Members receive connection status and their personal mapping only.
- `POST /api/workspaces/{workspace_id}/slack/connect`: Creates single-use OAuth state and returns Slack authorize URL.
- `GET /api/slack/oauth/callback`: Validates state, exchanges `oauth.v2.access`, encrypts/stores installation, triggers channel discovery & verified-email matching, redirects to `{APP_URL}/settings/slack`.
- `DELETE /api/workspaces/{workspace_id}/slack/connection`: Revokes bot token best-effort and marks installation `disconnected`.
- `POST /api/workspaces/{workspace_id}/slack/channels/sync`: Refreshes public/private channels visible to the bot (`conversations.list`).
- `GET /api/workspaces/{workspace_id}/slack/users`: Lists workspace Slack users for admin review/hints.
- `POST /api/workspaces/{workspace_id}/slack/members/auto-match`: Matches workspace members solely by unique Slack-confirmed email (`is_email_confirmed === true`), respecting explicitly unlinked users.
- `POST /api/workspaces/{workspace_id}/slack/members/{member_id}/suggest`: Records an unverified admin suggestion (`status='suggested'`) without bypassing user verification.
- `PUT /api/workspaces/{workspace_id}/slack/settings`: Updates default channel, per-event channel overrides, enabled events, destination modes (`channel|thread|dm|both`), meeting threads toggle, AI agent disclosure toggle, and daily digest schedule.
- `POST /api/workspaces/{workspace_id}/slack/test`: Enqueues and dispatches a Block Kit test notification.
- `POST /api/workspaces/{workspace_id}/slack/outbox/flush`: Manually flushes due outbox notifications.

### Personal Member Identity Linking (All Workspace Members)
- `GET /api/workspaces/{workspace_id}/slack/me`: Returns personal linking status (opportunistically checks verified-email auto-match once if not unlinked).
- `POST /api/workspaces/{workspace_id}/slack/link/start`: Issues an 8-char single-use code (10-minute TTL) for `/actionpulse link <CODE>` or `@ActionPulse link <CODE>`.
- `POST /api/workspaces/{workspace_id}/slack/link/send-dm`: Sends a one-click Block Kit confirmation DM button (`confirm_personal_link`) to an admin-suggested Slack account.
- `POST /api/workspaces/{workspace_id}/slack/me/auto-match`: Re-runs verified-email matching for the caller.
- `DELETE /api/workspaces/{workspace_id}/slack/me`: Unlinks Slack identity (`status='unlinked'`), preventing future automatic relinking until the user relinks manually.

### Slack Incoming Webhooks & Chat Confirmation
- `POST /api/slack/commands`: HMAC-SHA256 verified handler for `/actionpulse link|tasks|overdue|status|help` (ephemeral responses).
- `POST /api/slack/interactions`: HMAC-SHA256 verified handler for Block Kit actions (`start_task`, `mark_completed`, `report_blocker`, `view_ai_result`) and blocker modal submissions.
- `POST /api/slack/events`: HMAC-SHA256 verified handler for `url_verification`, `event_id` deduplication, `app_mention` (replies ephemerally in channels so Copilot answers remain scoped to the requester; keeps 1:1 DM replies private), `app_uninstalled`, and `tokens_revoked`.
- `POST /api/chat/workspaces/{workspace_id}/slack/drafts/{draft_id}/confirm`: Claims human-confirmed Slack AI drafts atomically and posts via ActionPulse bot.

### Background Scheduling (`/api/internal/tick`)
- Existing `pg_cron` / Render scheduled calls to `/api/internal/tick` automatically drain `notification_outbox` and evaluate daily progress digests; `/api/internal/process-deadline-reminders` triggers 24h approaching & overdue Slack reminders alongside email/in-app reminders.

## Deployment & End-to-End Verification Checklist

1. **Staging / Local Verification**
   - Apply `20261204000000_slack_integration.sql` to staging Supabase before production.
   - Generate a Fernet key and configure all `SLACK_*` environment variables on Render.
   - For local testing against live Slack webhooks, expose `http://127.0.0.1:8000` with HTTPS tunnel (`cloudflared`/`ngrok`), set `ENVIRONMENT=development`, and update Slack App URLs accordingly.
2. **E2E Sanity Checklist**
   - Non-Slack workspace can upload transcripts, approve items, move Kanban cards, and use Copilot without error.
   - Admin connects Slack from **Settings -> Slack Integration** and confirms OAuth callback succeeds; non-admin receives 403 on connect/disconnect.
   - Admin syncs channels and selects a default channel; clicks **Send Test** and sees the Block Kit card in Slack.
   - Member with different email links via **Account Settings -> Link My Slack Account** -> `/actionpulse link <CODE>` in Slack -> status flips to `verified`.
   - Approving a workspace-visible meeting posts the parent summary message + DMs linked assignees; completing prerequisite Task A updates the meeting thread and DMs downstream Task B's owner (`dependency_resolved`).
   - Completing all meeting tasks posts the completion summary in the meeting thread.
   - Interactive buttons (`Start Task`, `Mark Completed`, `Report Blocker`) update Kanban status and reject blocked prerequisites cleanly.
   - Private meetings and non-participant queries never post details to shared Slack channels.
   - In GitHub / Copilot chat, `slack_publish_report` prompts user confirmation first and respects member/channel permissions.
