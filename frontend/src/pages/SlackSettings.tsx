import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Bell,
  CheckCircle2,
  Hash,
  History,
  Lock,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Unplug,
  Users,
} from 'lucide-react';
import PersonalSlackLinkCard from '../components/slack/PersonalSlackLinkCard';
import { Button } from '../components/ui/button';
import { Notice } from '../components/ui/notice';
import WorkspaceSettingsTabs from '../components/workspace/WorkspaceSettingsTabs';
import { useWorkspace } from '../context/WorkspaceContext';
import {
  slackApi,
  type SlackDestination,
  type SlackDirectoryUser,
  type SlackNotificationSettings,
  type SlackWorkspaceOverview,
} from '../services/slackApi';

const selectClass =
  'h-10 w-full rounded-md border border-neutral-600 bg-neutral-950 px-3 text-sm text-white';

const EVENT_ROWS: Array<{
  key: string;
  label: string;
  description: string;
  defaultDest: SlackDestination;
}> = [
  { key: 'meeting_approved', label: 'Meeting approved', description: 'Parent summary & approved action list', defaultDest: 'channel' },
  { key: 'task_assigned', label: 'Task assigned / reassigned', description: 'Personal assignment alert to assignee', defaultDest: 'dm' },
  { key: 'task_started', label: 'Task started', description: 'When an assignee moves a task to In Progress', defaultDest: 'thread' },
  { key: 'task_submitted', label: 'Work submitted for review', description: 'Personal DM to owner when an assignee submits work', defaultDest: 'dm' },
  { key: 'human_task_completed', label: 'Human task completed / approved', description: 'Thread update and personal DM when done or approved by owner', defaultDest: 'both' },
  { key: 'ai_task_completed', label: 'AI task completed / approved', description: 'Authorized AI task & PR update plus personal DM', defaultDest: 'both' },
  { key: 'task_blocked', label: 'Task blocked', description: 'Personal DM & thread alert to organizer, assignee, or prerequisite owner', defaultDest: 'both' },
  { key: 'task_reopened', label: 'Task reopened', description: 'Alert when a Done task moves back', defaultDest: 'thread' },
  { key: 'dependency_resolved', label: 'Dependency resolved', description: 'Notify downstream assignee when ready', defaultDest: 'dm' },
  { key: 'deadline_approaching', label: 'Deadline approaching (<24h)', description: 'Personal reminder before due time', defaultDest: 'dm' },
  { key: 'task_overdue', label: 'Task overdue', description: 'Alert when deadline passes while open', defaultDest: 'dm' },
  { key: 'ai_execution_failed', label: 'AI execution failed', description: 'Alert organizer if AI agent run fails', defaultDest: 'both' },
  { key: 'all_meeting_tasks_completed', label: 'All meeting tasks completed', description: 'Final completion summary for meeting', defaultDest: 'thread' },
  { key: 'daily_progress_digest', label: 'Daily progress digest', description: 'Optional daily workspace summary', defaultDest: 'channel' },
];

export default function SlackSettings() {
  const { currentWorkspace, loading: workspaceLoading, switchWorkspace } = useWorkspace();
  const [searchParams] = useSearchParams();
  const workspaceId = currentWorkspace?.id;

  const [data, setData] = useState<SlackWorkspaceOverview | null>(null);
  const [slackUsers, setSlackUsers] = useState<SlackDirectoryUser[]>([]);
  const [suggestSelection, setSuggestSelection] = useState<Record<string, string>>({});
  const [draftSettings, setDraftSettings] = useState<SlackNotificationSettings | null>(null);
  const [testChannelId, setTestChannelId] = useState<string>('');

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  // Handle OAuth callback query parameters once on mount
  useEffect(() => {
    const callbackWsId = searchParams.get('workspace_id');
    if (callbackWsId && callbackWsId !== workspaceId) {
      switchWorkspace(callbackWsId);
    }
    if (searchParams.get('slack_connected') === '1') {
      const team = searchParams.get('team_name');
      setSuccess(`Connected Slack workspace${team ? ` (${team})` : ''}. Choose your default channel below.`);
      window.history.replaceState(null, '', window.location.pathname);
    } else if (searchParams.get('slack_error')) {
      setError(`Slack connection error: ${searchParams.get('slack_error')?.replace(/_/g, ' ')}`);
      window.history.replaceState(null, '', window.location.pathname);
    }
  }, [searchParams, switchWorkspace, workspaceId]);

  const load = useCallback(async () => {
    if (!workspaceId) return;
    const overview = await slackApi.overview(workspaceId);
    setData(overview);
    if (overview.settings) {
      setDraftSettings(overview.settings);
      setTestChannelId((prev) => prev || overview.settings?.default_channel_id || '');
    }
    if (overview.can_manage && overview.installation?.status === 'active') {
      slackApi.listSlackUsers(workspaceId).then((res) => setSlackUsers(res.users)).catch(() => undefined);
    } else {
      setSlackUsers([]);
    }
  }, [workspaceId]);

  useEffect(() => {
    if (workspaceLoading) return;
    let active = true;
    setLoading(true);
    setError('');
    void load()
      .catch((err: unknown) => {
        if (active) setError(err instanceof Error ? err.message : 'Could not load Slack settings.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [load, workspaceLoading]);

  const runAction = async (task: () => Promise<unknown>, okMessage: string) => {
    setBusy(true);
    setError('');
    setSuccess('');
    try {
      await task();
      await load();
      if (okMessage) setSuccess(okMessage);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Slack update failed.');
    } finally {
      setBusy(false);
    }
  };

  const channels = useMemo(() => data?.channels ?? [], [data?.channels]);
  const installation = data?.installation ?? null;
  const isActive = installation?.status === 'active';

  const handleSaveSettings = async () => {
    if (!workspaceId || !draftSettings) return;
    await runAction(
      () =>
        slackApi.updateSettings(workspaceId, {
          default_channel_id: draftSettings.default_channel_id || null,
          default_channel_name:
            channels.find((c) => c.channel_id === draftSettings.default_channel_id)?.channel_name ?? null,
          event_channels: draftSettings.event_channels,
          enabled_events: draftSettings.enabled_events,
          event_destinations: draftSettings.event_destinations,
          use_meeting_threads: draftSettings.use_meeting_threads,
          allow_agent_slack_posts: draftSettings.allow_agent_slack_posts,
          daily_digest_enabled: draftSettings.daily_digest_enabled,
          daily_digest_hour_utc: draftSettings.daily_digest_hour_utc,
        }),
      'Slack notification preferences saved.',
    );
  };

  if (workspaceLoading || loading) {
    return (
      <p className="p-6 text-sm text-neutral-300" role="status">
        Loading Slack integration settings…
      </p>
    );
  }
  if (!workspaceId) {
    return <p className="p-6 text-sm text-neutral-300">Select a workspace to configure Slack.</p>;
  }

  return (
    <div className="mx-auto max-w-6xl space-y-8 p-4 text-white sm:p-6 lg:p-8" data-ui>
      <header className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-medium tracking-tight">Slack integration</h1>
            <p className="mt-1 text-sm text-neutral-300">
              {currentWorkspace?.name} · Workspace Slack OAuth, notifications, member identity mapping, and copilot tools
            </p>
          </div>
          {data?.can_manage && (
            <div className="flex flex-wrap gap-2">
              <Button
                disabled={busy || !data.configured}
                onClick={() =>
                  void runAction(async () => {
                    const res = await slackApi.connect(workspaceId);
                    window.location.assign(res.url);
                  }, '')
                }
              >
                {isActive ? 'Reconnect Slack' : 'Connect Slack'}
              </Button>
              {isActive && (
                <Button
                  variant="ghost"
                  className="text-rose-300 hover:text-rose-200"
                  disabled={busy}
                  onClick={() => {
                    if (window.confirm(`Disconnect Slack (${installation?.slack_team_name}) from ${currentWorkspace?.name}?`)) {
                      void runAction(() => slackApi.disconnect(workspaceId), 'Slack disconnected from this workspace.');
                    }
                  }}
                >
                  <Unplug className="size-4" />
                  Disconnect
                </Button>
              )}
            </div>
          )}
        </div>
        <WorkspaceSettingsTabs />
      </header>

      {error && <Notice tone="error">{error}</Notice>}
      {success && <Notice tone="success">{success}</Notice>}

      {data && !data.enabled && (
        <Notice tone="warning">
          Slack integration is currently disabled on the server (<code>SLACK_INTEGRATION_ENABLED=false</code>). Non-Slack workspace features continue operating normally.
        </Notice>
      )}
      {data && data.enabled && !data.configured && (
        <Notice tone="warning">
          Slack OAuth credentials or <code>SLACK_TOKEN_ENCRYPTION_KEY</code> are not configured on the backend yet.
        </Notice>
      )}

      {/* Workspace-Level OAuth Installation (Admin/Owner Only) */}
      {data?.can_manage ? (
        <>
          <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
              <div>
                <h2 className="text-base font-medium text-white">Workspace Slack Installation (Admin / Owner)</h2>
                <p className="text-xs text-neutral-400">
                  Connects one Slack workspace to this ActionPulse workspace using the ActionPulse bot identity.
                </p>
              </div>
              {installation ? (
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium ${
                    installation.status === 'active'
                      ? 'bg-emerald-500/15 text-emerald-300'
                      : installation.status === 'revoked'
                        ? 'bg-rose-500/15 text-rose-300'
                        : 'bg-neutral-800 text-neutral-300'
                  }`}
                >
                  {installation.status === 'active' ? <CheckCircle2 className="size-3.5" /> : <ShieldAlert className="size-3.5" />}
                  {installation.status === 'revoked' ? 'Revoked — Reconnect Required' : installation.status}
                </span>
              ) : (
                <span className="rounded-full bg-neutral-800 px-3 py-1 text-xs text-neutral-400">Not connected</span>
              )}
            </div>

            {installation ? (
              <div className="grid gap-4 sm:grid-cols-3 text-sm">
                <div className="rounded-lg bg-neutral-950/70 p-3.5">
                  <p className="text-xs text-neutral-400">Slack Workspace</p>
                  <p className="mt-1 font-medium text-white">{installation.slack_team_name}</p>
                  <p className="mt-0.5 font-mono text-xs text-neutral-400">{installation.slack_team_id}</p>
                </div>
                <div className="rounded-lg bg-neutral-950/70 p-3.5">
                  <p className="text-xs text-neutral-400">Bot Identity &amp; Rotation</p>
                  <p className="mt-1 font-mono text-xs text-neutral-200">{installation.bot_user_id}</p>
                  <p className="mt-1 text-xs text-neutral-400">
                    Token rotation: {installation.token_rotation_enabled ? 'Enabled (auto-refresh)' : 'Static bot token'}
                  </p>
                </div>
                <div className="rounded-lg bg-neutral-950/70 p-3.5">
                  <p className="text-xs text-neutral-400">Scopes &amp; Health</p>
                  <p className="mt-1 break-words text-xs text-neutral-300">{installation.scopes || 'Default bot scopes'}</p>
                  {installation.last_error && (
                    <p className="mt-1 text-xs text-rose-300">Last error: {installation.last_error}</p>
                  )}
                </div>
              </div>
            ) : (
              <p className="text-sm text-neutral-300">
                No Slack workspace is connected yet. Click <strong>Connect Slack</strong> above to authorize the ActionPulse Slack app.
              </p>
            )}
          </section>

          {/* Channel Discovery & Notification Routing */}
          {draftSettings && (
            <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 space-y-6">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
                <div className="flex items-center gap-3">
                  <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
                    <Bell className="size-4" />
                  </div>
                  <div>
                    <h2 className="text-base font-medium text-white">Channels &amp; Notification Preferences</h2>
                    <p className="text-xs text-neutral-400">
                      Discover channels, choose the default channel, configure meeting threads, and customize per-event destinations.
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={busy || !isActive}
                    onClick={() => void runAction(() => slackApi.syncChannels(workspaceId), 'Slack channels synchronized.')}
                  >
                    <RefreshCw className="size-3.5" />
                    Sync Channels
                  </Button>
                  <Button type="button" size="sm" disabled={busy} onClick={() => void handleSaveSettings()}>
                    Save Settings
                  </Button>
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label htmlFor="slack-default-channel" className="block text-xs font-medium text-neutral-300">
                    Default Notification Channel
                  </label>
                  <select
                    id="slack-default-channel"
                    className={`${selectClass} mt-1.5`}
                    value={draftSettings.default_channel_id ?? ''}
                    disabled={busy}
                    onChange={(e) =>
                      setDraftSettings((prev) => (prev ? { ...prev, default_channel_id: e.target.value || null } : prev))
                    }
                  >
                    <option value="">None selected</option>
                    {channels.map((ch) => (
                      <option key={ch.channel_id} value={ch.channel_id}>
                        {ch.is_private ? '🔒 ' : '#'}
                        {ch.channel_name}
                        {!ch.is_member ? ' (invite bot to post)' : ''}
                      </option>
                    ))}
                  </select>
                  <p className="mt-1 text-xs text-neutral-400">
                    Bot must be invited (<code>/invite @ActionPulse</code>) to private channels and some public channels before posting.
                  </p>
                </div>

                <div className="space-y-2.5 rounded-lg border border-white/10 bg-neutral-950/60 p-4 text-sm">
                  <label className="flex items-center gap-2.5 text-neutral-200">
                    <input
                      type="checkbox"
                      className="size-4 accent-indigo-500"
                      checked={draftSettings.use_meeting_threads}
                      onChange={(e) =>
                        setDraftSettings((prev) => (prev ? { ...prev, use_meeting_threads: e.target.checked } : prev))
                      }
                    />
                    <span>Post task updates inside each meeting&apos;s Slack thread (<code>thread_ts</code>)</span>
                  </label>
                  <label className="flex items-center gap-2.5 text-neutral-200">
                    <input
                      type="checkbox"
                      className="size-4 accent-indigo-500"
                      checked={draftSettings.allow_agent_slack_posts}
                      onChange={(e) =>
                        setDraftSettings((prev) => (prev ? { ...prev, allow_agent_slack_posts: e.target.checked } : prev))
                      }
                    />
                    <span>Allow AI Copilot / GitHub Agent to draft Slack reports (with confirmation)</span>
                  </label>
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="flex items-center gap-2.5 text-neutral-200">
                      <input
                        type="checkbox"
                        className="size-4 accent-indigo-500"
                        checked={draftSettings.daily_digest_enabled}
                        onChange={(e) =>
                          setDraftSettings((prev) => (prev ? { ...prev, daily_digest_enabled: e.target.checked } : prev))
                        }
                      />
                      <span>Daily workspace progress digest</span>
                    </label>
                    <select
                      aria-label="Daily digest UTC hour"
                      className="h-8 rounded border border-neutral-700 bg-neutral-900 px-2 text-xs text-white"
                      value={draftSettings.daily_digest_hour_utc}
                      onChange={(e) =>
                        setDraftSettings((prev) =>
                          prev ? { ...prev, daily_digest_hour_utc: Number(e.target.value) } : prev,
                        )
                      }
                    >
                      {Array.from({ length: 24 }, (_, h) => (
                        <option key={h} value={h}>
                          {String(h).padStart(2, '0')}:00 UTC
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>

              {/* Discovered Channels Summary */}
              {channels.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {channels.slice(0, 20).map((ch) => (
                    <span
                      key={ch.channel_id}
                      className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-neutral-950 px-3 py-1 text-xs text-neutral-200"
                    >
                      {ch.is_private ? <Lock className="size-3 text-amber-300" /> : <Hash className="size-3 text-neutral-400" />}
                      <span>{ch.channel_name}</span>
                      <span className={ch.is_member ? 'text-emerald-400' : 'text-amber-300'}>
                        {ch.is_member ? '· Bot joined' : '· Bot not in channel'}
                      </span>
                    </span>
                  ))}
                </div>
              )}

              {/* Event Preferences & Channel Overrides */}
              <div className="overflow-x-auto rounded-lg border border-white/10">
                <table className="w-full text-left text-xs">
                  <thead className="bg-neutral-950 text-neutral-400">
                    <tr>
                      <th className="p-3 font-medium">Event</th>
                      <th className="p-3 font-medium">Enabled</th>
                      <th className="p-3 font-medium">Destination</th>
                      <th className="p-3 font-medium">Channel Override</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/5">
                    {EVENT_ROWS.map((ev) => {
                      const enabled = draftSettings.enabled_events[ev.key] ?? true;
                      const dest = draftSettings.event_destinations[ev.key] ?? ev.defaultDest;
                      const overrideCh = draftSettings.event_channels[ev.key] ?? '';
                      return (
                        <tr key={ev.key} className="bg-neutral-900/40">
                          <td className="p-3">
                            <p className="font-medium text-white">{ev.label}</p>
                            <p className="text-neutral-400">{ev.description}</p>
                          </td>
                          <td className="p-3">
                            <input
                              type="checkbox"
                              aria-label={`Enable ${ev.label}`}
                              className="size-4 accent-indigo-500"
                              checked={enabled}
                              onChange={(e) =>
                                setDraftSettings((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        enabled_events: { ...prev.enabled_events, [ev.key]: e.target.checked },
                                      }
                                    : prev,
                                )
                              }
                            />
                          </td>
                          <td className="p-3">
                            <select
                              aria-label={`${ev.label} destination`}
                              className="h-8 rounded border border-neutral-700 bg-neutral-950 px-2 text-xs text-white"
                              value={dest}
                              onChange={(e) =>
                                setDraftSettings((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        event_destinations: {
                                          ...prev.event_destinations,
                                          [ev.key]: e.target.value as SlackDestination,
                                        },
                                      }
                                    : prev,
                                )
                              }
                            >
                              <option value="channel">Channel</option>
                              <option value="thread">Meeting Thread</option>
                              <option value="dm">Personal DM</option>
                              <option value="both">DM + Channel/Thread</option>
                            </select>
                          </td>
                          <td className="p-3">
                            <select
                              aria-label={`${ev.label} channel override`}
                              className="h-8 rounded border border-neutral-700 bg-neutral-950 px-2 text-xs text-white"
                              value={overrideCh}
                              onChange={(e) =>
                                setDraftSettings((prev) =>
                                  prev
                                    ? {
                                        ...prev,
                                        event_channels: {
                                          ...prev.event_channels,
                                          [ev.key]: e.target.value || null,
                                        },
                                      }
                                    : prev,
                                )
                              }
                            >
                              <option value="">Use default channel</option>
                              {channels.map((ch) => (
                                <option key={ch.channel_id} value={ch.channel_id}>
                                  {ch.is_private ? '🔒 ' : '#'}
                                  {ch.channel_name}
                                </option>
                              ))}
                            </select>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Test Notification */}
              <div className="flex flex-wrap items-end gap-3 border-t border-white/10 pt-4">
                <div className="min-w-[240px] flex-1">
                  <label htmlFor="slack-test-channel" className="block text-xs font-medium text-neutral-300">
                    Test Notification Channel
                  </label>
                  <select
                    id="slack-test-channel"
                    className={`${selectClass} mt-1.5`}
                    value={testChannelId}
                    disabled={busy || !isActive}
                    onChange={(e) => setTestChannelId(e.target.value)}
                  >
                    <option value="">Use default channel</option>
                    {channels.map((ch) => (
                      <option key={ch.channel_id} value={ch.channel_id}>
                        {ch.is_private ? '🔒 ' : '#'}
                        {ch.channel_name}
                      </option>
                    ))}
                  </select>
                </div>
                <Button
                  type="button"
                  variant="secondary"
                  disabled={busy || !isActive}
                  onClick={() =>
                    void runAction(
                      () => slackApi.sendTest(workspaceId, testChannelId || draftSettings.default_channel_id),
                      'Test Slack notification sent!',
                    )
                  }
                >
                  <Send className="size-3.5" />
                  Send Test Notification
                </Button>
              </div>
            </section>
          )}

          {/* Member Mapping Dashboard */}
          <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
              <div className="flex items-center gap-3">
                <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
                  <Users className="size-4" />
                </div>
                <div>
                  <h2 className="text-base font-medium text-white">Member Identity Mapping Dashboard</h2>
                  <p className="text-xs text-neutral-400">
                    Verified-email auto-matching respects explicit unlinks. Admins can suggest mappings, but members must confirm via <code>/actionpulse link</code>.
                  </p>
                </div>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={busy || !isActive}
                onClick={() =>
                  void runAction(
                    () => slackApi.autoMatchMembers(workspaceId),
                    'Verified-email Slack matching complete.',
                  )
                }
              >
                <Sparkles className="size-3.5" />
                Auto-Match Verified Emails
              </Button>
            </div>

            <div className="space-y-3">
              {(data.member_mappings ?? []).map((entry) => {
                const map = entry.mapping;
                const statusLabel =
                  map?.status === 'verified'
                    ? 'Verified'
                    : map?.status === 'suggested'
                      ? 'Suggested'
                      : map?.status === 'unlinked'
                        ? 'Unlinked by member'
                        : 'Not linked';
                return (
                  <div
                    key={entry.user_id}
                    className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-white/10 bg-neutral-950/60 p-3.5 text-sm"
                  >
                    <div className="min-w-0">
                      <p className="font-medium text-white">
                        {entry.display_name || entry.email || entry.user_id}{' '}
                        <span className="text-xs capitalize text-neutral-400">· {entry.role}</span>
                      </p>
                      <p className="text-xs text-neutral-400">{entry.email || 'No email'}</p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs ${
                          map?.status === 'verified'
                            ? 'bg-emerald-500/15 text-emerald-300'
                            : map?.status === 'suggested'
                              ? 'bg-amber-500/15 text-amber-300'
                              : 'bg-neutral-800 text-neutral-300'
                        }`}
                      >
                        {statusLabel}
                        {map?.slack_user_id ? ` (${map.slack_display_name || map.slack_username || map.slack_user_id})` : ''}
                      </span>

                      {isActive && map?.status !== 'verified' && slackUsers.length > 0 && (
                        <div className="flex items-center gap-1.5">
                          <select
                            aria-label={`Suggest Slack user for ${entry.display_name || entry.user_id}`}
                            className="h-8 rounded border border-neutral-700 bg-neutral-900 px-2 text-xs text-white"
                            value={suggestSelection[entry.user_id] ?? ''}
                            onChange={(e) =>
                              setSuggestSelection((prev) => ({ ...prev, [entry.user_id]: e.target.value }))
                            }
                          >
                            <option value="">Suggest Slack user…</option>
                            {slackUsers.map((su) => (
                              <option key={su.slack_user_id} value={su.slack_user_id}>
                                {su.display_name || su.username || su.slack_user_id}
                                {su.email ? ` (${su.email})` : ''}
                              </option>
                            ))}
                          </select>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            disabled={busy || !suggestSelection[entry.user_id]}
                            onClick={() =>
                              void runAction(
                                () =>
                                  slackApi.suggestMember(
                                    workspaceId,
                                    entry.user_id,
                                    suggestSelection[entry.user_id],
                                  ),
                                'Suggested Slack identity recorded (member confirmation still required).',
                              )
                            }
                          >
                            Suggest
                          </Button>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Delivery History & Outbox Errors */}
          <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
              <div className="flex items-center gap-3">
                <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
                  <History className="size-4" />
                </div>
                <div>
                  <h2 className="text-base font-medium text-white">Delivery History &amp; Outbox Queue</h2>
                  <p className="text-xs text-neutral-400">
                    Recent Slack deliveries, skips, rate-limit retries, and integration errors.
                  </p>
                </div>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={busy}
                onClick={() => void runAction(() => slackApi.flushOutbox(workspaceId), 'Outbox retry flush completed.')}
              >
                <RefreshCw className="size-3.5" />
                Retry Pending
              </Button>
            </div>

            {(data.pending_outbox ?? []).length > 0 && (
              <div className="space-y-2">
                <p className="text-xs font-medium text-amber-300">Pending / Failed Outbox Items</p>
                {(data.pending_outbox ?? []).map((ob) => (
                  <div
                    key={ob.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-amber-500/20 bg-amber-500/5 px-3 py-2 text-xs"
                  >
                    <span>
                      <strong>{ob.event_type}</strong> · {ob.status} (attempt {ob.attempts})
                    </span>
                    <span className="text-neutral-300">{ob.last_error || `Next try: ${new Date(ob.next_attempt_at).toLocaleString()}`}</span>
                  </div>
                ))}
              </div>
            )}

            {(data.delivery_history ?? []).length === 0 ? (
              <p className="text-sm text-neutral-400">No Slack delivery records yet.</p>
            ) : (
              <div className="overflow-x-auto rounded-lg border border-white/10">
                <table className="w-full text-left text-xs">
                  <thead className="bg-neutral-950 text-neutral-400">
                    <tr>
                      <th className="p-2.5">Event</th>
                      <th className="p-2.5">Destination</th>
                      <th className="p-2.5">Status</th>
                      <th className="p-2.5">Details</th>
                      <th className="p-2.5">Time</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/5">
                    {(data.delivery_history ?? []).map((h) => (
                      <tr key={h.id} className="bg-neutral-900/40">
                        <td className="p-2.5 font-medium text-white">{h.event_type}</td>
                        <td className="p-2.5 font-mono text-neutral-300">
                          {h.destination_type}:{h.destination_id}
                        </td>
                        <td className="p-2.5">
                          <span
                            className={
                              h.status === 'sent'
                                ? 'text-emerald-300'
                                : h.status === 'failed'
                                  ? 'text-rose-300'
                                  : 'text-neutral-400'
                            }
                          >
                            {h.status}
                          </span>
                        </td>
                        <td className="p-2.5 text-neutral-300">{h.error_message || h.error_code || 'OK'}</td>
                        <td className="p-2.5 text-neutral-400">{new Date(h.created_at).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      ) : (
        <Notice tone="warning">
          Workspace Slack installation and notification routing are managed by workspace owners and admins. Use the personal linking section below to link your Slack account.
        </Notice>
      )}

      {/* Personal Member Account Linking (All Members) */}
      <PersonalSlackLinkCard
        workspaceId={workspaceId}
        workspaceName={currentWorkspace?.name}
        onStatusChanged={() => void load()}
      />
    </div>
  );
}
