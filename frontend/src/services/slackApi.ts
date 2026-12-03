import { requestApi } from '../lib/api';

export type SlackDestination = 'channel' | 'thread' | 'dm' | 'both';

export interface SlackInstallation {
  id: string;
  slack_team_id: string;
  slack_team_name: string;
  bot_user_id: string;
  scopes: string;
  status: 'active' | 'revoked' | 'disconnected';
  last_error?: string | null;
  last_verified_at?: string | null;
  updated_at?: string | null;
  token_rotation_enabled?: boolean;
}

export interface SlackChannelMapping {
  id?: string;
  workspace_id: string;
  slack_team_id: string;
  channel_id: string;
  channel_name: string;
  is_private: boolean;
  is_member: boolean;
  is_archived: boolean;
  purpose?: string | null;
  last_synced_at?: string;
}

export interface SlackMemberMapping {
  id?: string;
  workspace_id: string;
  user_id: string;
  slack_team_id: string;
  slack_user_id?: string | null;
  slack_username?: string | null;
  slack_display_name?: string | null;
  slack_email?: string | null;
  status: 'verified' | 'suggested' | 'unlinked';
  match_source: string;
  verified_at?: string | null;
}

export interface SlackWorkspaceMemberEntry {
  user_id: string;
  role: string;
  display_name?: string | null;
  email?: string | null;
  mapping?: SlackMemberMapping | null;
}

export interface SlackNotificationSettings {
  workspace_id: string;
  default_channel_id?: string | null;
  default_channel_name?: string | null;
  event_channels: Record<string, string | null>;
  enabled_events: Record<string, boolean>;
  event_destinations: Record<string, SlackDestination>;
  use_meeting_threads: boolean;
  allow_agent_slack_posts: boolean;
  daily_digest_enabled: boolean;
  daily_digest_hour_utc: number;
}

export interface SlackDeliveryHistoryItem {
  id: string;
  event_type: string;
  destination_type: string;
  destination_id: string;
  message_ts?: string | null;
  thread_ts?: string | null;
  status: 'sent' | 'failed' | 'skipped';
  error_code?: string | null;
  error_message?: string | null;
  created_at: string;
}

export interface SlackOutboxItem {
  id: string;
  event_type: string;
  status: string;
  attempts: number;
  last_error?: string | null;
  next_attempt_at: string;
  created_at: string;
}

export interface SlackWorkspaceOverview {
  enabled: boolean;
  configured: boolean;
  can_manage: boolean;
  installation: SlackInstallation | null;
  settings?: SlackNotificationSettings;
  channels?: SlackChannelMapping[];
  member_mappings?: SlackWorkspaceMemberEntry[];
  personal_mapping?: SlackMemberMapping | null;
  delivery_history?: SlackDeliveryHistoryItem[];
  pending_outbox?: SlackOutboxItem[];
}

export interface SlackPersonalStatus {
  configured: boolean;
  workspace_connected: boolean;
  slack_team_id?: string | null;
  slack_team_name?: string | null;
  status: 'verified' | 'suggested' | 'unlinked' | 'none';
  slack_user_id?: string | null;
  slack_username?: string | null;
  slack_display_name?: string | null;
  slack_email?: string | null;
  match_source?: string | null;
  verified_at?: string | null;
}

export interface SlackLinkStartResult {
  code: string;
  command: string;
  expires_at: string;
  workspace_id: string;
  slack_team_name: string;
}

export interface SlackDirectoryUser {
  slack_user_id: string;
  username?: string | null;
  display_name?: string | null;
  email?: string | null;
  is_email_confirmed: boolean;
}

export interface SlackTaskNotifyResult {
  sent: boolean;
  recipients_notified: number;
  recipient_names: string[];
  detail: string;
}

const base = (ws: string) => `/api/workspaces/${ws}/slack`;

export const slackApi = {
  overview: (ws: string) => requestApi<SlackWorkspaceOverview>(base(ws)),
  connect: (ws: string) => requestApi<{ url: string }>(`${base(ws)}/connect`, { method: 'POST' }),
  disconnect: (ws: string) => requestApi<{ disconnected: boolean }>(`${base(ws)}/connection`, { method: 'DELETE' }),
  syncChannels: (ws: string) =>
    requestApi<{ channels: SlackChannelMapping[]; count: number }>(`${base(ws)}/channels/sync`, { method: 'POST' }),
  listSlackUsers: (ws: string) =>
    requestApi<{ users: SlackDirectoryUser[] }>(`${base(ws)}/users`),
  autoMatchMembers: (ws: string) =>
    requestApi<{ matched: number; skipped: number; total_slack_users: number }>(
      `${base(ws)}/members/auto-match`,
      { method: 'POST' },
    ),
  suggestMember: (ws: string, memberId: string, slackUserId: string) =>
    requestApi<SlackMemberMapping>(`${base(ws)}/members/${memberId}/suggest`, {
      method: 'POST',
      body: JSON.stringify({ slack_user_id: slackUserId }),
    }),
  updateSettings: (ws: string, payload: Omit<SlackNotificationSettings, 'workspace_id'>) =>
    requestApi<SlackNotificationSettings>(`${base(ws)}/settings`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  sendTest: (ws: string, channelId?: string | null) =>
    requestApi<{ sent: boolean; channel_id: string }>(`${base(ws)}/test`, {
      method: 'POST',
      body: JSON.stringify({ channel_id: channelId || null }),
    }),
  flushOutbox: (ws: string) =>
    requestApi<Record<string, number>>(`${base(ws)}/outbox/flush`, { method: 'POST' }),
  myStatus: (ws: string) => requestApi<SlackPersonalStatus>(`${base(ws)}/me`),
  startLink: (ws: string) => requestApi<SlackLinkStartResult>(`${base(ws)}/link/start`, { method: 'POST' }),
  sendLinkDm: (ws: string) =>
    requestApi<{ sent: boolean; expires_at: string; command: string; code: string }>(
      `${base(ws)}/link/send-dm`,
      { method: 'POST' },
    ),
  retryMyEmailMatch: (ws: string) =>
    requestApi<{ matched: number; skipped: number }>(`${base(ws)}/me/auto-match`, { method: 'POST' }),
  unlinkMe: (ws: string) => requestApi<{ unlinked: boolean }>(`${base(ws)}/me`, { method: 'DELETE' }),
  notifyTask: (
    ws: string,
    taskId: string,
    payload: { target?: 'auto' | 'assignee' | 'owner'; message?: string } = {},
  ) =>
    requestApi<SlackTaskNotifyResult>(`/api/workspaces/${ws}/tasks/${taskId}/slack-notify`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
