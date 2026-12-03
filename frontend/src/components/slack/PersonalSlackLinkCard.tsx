import { useCallback, useEffect, useState } from 'react';
import { Check, Copy, Link2, Loader2, RefreshCw, Send, ShieldCheck, Unlink } from 'lucide-react';
import { Button } from '../ui/button';
import { Notice } from '../ui/notice';
import { slackApi, type SlackLinkStartResult, type SlackPersonalStatus } from '../../services/slackApi';

const draftStorageKey = (workspaceId: string) => `actionpulse_slack_link_draft:${workspaceId}`;

function readStoredLinkDraft(workspaceId: string): SlackLinkStartResult | null {
  try {
    const raw = window.sessionStorage.getItem(draftStorageKey(workspaceId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SlackLinkStartResult;
    if (!parsed?.code || !parsed?.expires_at || new Date(parsed.expires_at).getTime() <= Date.now()) {
      window.sessionStorage.removeItem(draftStorageKey(workspaceId));
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

function saveStoredLinkDraft(workspaceId: string, draft: SlackLinkStartResult | null) {
  try {
    if (!draft) {
      window.sessionStorage.removeItem(draftStorageKey(workspaceId));
    } else {
      window.sessionStorage.setItem(draftStorageKey(workspaceId), JSON.stringify(draft));
    }
  } catch {
    // Ignore storage quota errors cleanly
  }
}

interface PersonalSlackLinkCardProps {
  workspaceId?: string;
  workspaceName?: string;
  onStatusChanged?: () => void;
}

export default function PersonalSlackLinkCard({
  workspaceId,
  workspaceName,
  onStatusChanged,
}: PersonalSlackLinkCardProps) {
  const [statusData, setStatusData] = useState<SlackPersonalStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [linkDraft, setLinkDraft] = useState<SlackLinkStartResult | null>(null);
  const [secondsLeft, setSecondsLeft] = useState<number>(0);
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'success' | 'error' | 'warning'; text: string } | null>(null);

  const loadStatus = useCallback(async () => {
    if (!workspaceId) return;
    setLoading(true);
    try {
      const res = await slackApi.myStatus(workspaceId);
      setStatusData(res);
      if (res.status === 'verified') {
        setLinkDraft(null);
        saveStoredLinkDraft(workspaceId, null);
      } else if (res.workspace_connected) {
        const stored = readStoredLinkDraft(workspaceId);
        if (stored && (!res.slack_team_name || stored.slack_team_name === res.slack_team_name)) {
          setLinkDraft(stored);
        }
      }
    } catch (err) {
      setNotice({
        tone: 'error',
        text: err instanceof Error ? err.message : 'Could not load Slack link status.',
      });
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  // Countdown + gentle polling while a verification code is pending
  useEffect(() => {
    if (!linkDraft || !workspaceId) return;
    const expiresMs = new Date(linkDraft.expires_at).getTime();
    const updateTimer = () => {
      const remaining = Math.max(0, Math.floor((expiresMs - Date.now()) / 1000));
      setSecondsLeft(remaining);
      if (remaining === 0) {
        setLinkDraft(null);
        saveStoredLinkDraft(workspaceId, null);
      }
    };
    updateTimer();
    const timerId = window.setInterval(updateTimer, 1000);
    const pollId = window.setInterval(async () => {
      try {
        const fresh = await slackApi.myStatus(workspaceId);
        if (fresh.status === 'verified') {
          setStatusData(fresh);
          setLinkDraft(null);
          saveStoredLinkDraft(workspaceId, null);
          setNotice({ tone: 'success', text: 'Your Slack account has been verified and linked!' });
          onStatusChanged?.();
        }
      } catch {
        // Ignore transient poll errors
      }
    }, 4000);

    return () => {
      window.clearInterval(timerId);
      window.clearInterval(pollId);
    };
  }, [linkDraft, workspaceId, onStatusChanged]);

  const handleStartLink = async () => {
    if (!workspaceId) return;
    setBusy(true);
    setNotice(null);
    try {
      const started = await slackApi.startLink(workspaceId);
      setLinkDraft(started);
      saveStoredLinkDraft(workspaceId, started);
    } catch (err) {
      setNotice({
        tone: 'error',
        text: err instanceof Error ? err.message : 'Failed to generate Slack verification code.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleUnlink = async () => {
    if (!workspaceId) return;
    setBusy(true);
    setNotice(null);
    try {
      await slackApi.unlinkMe(workspaceId);
      setLinkDraft(null);
      saveStoredLinkDraft(workspaceId, null);
      await loadStatus();
      setNotice({ tone: 'success', text: 'Your personal Slack account has been unlinked from this workspace.' });
      onStatusChanged?.();
    } catch (err) {
      setNotice({
        tone: 'error',
        text: err instanceof Error ? err.message : 'Could not unlink Slack account.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleRetryEmailMatch = async () => {
    if (!workspaceId) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await slackApi.retryMyEmailMatch(workspaceId);
      await loadStatus();
      if (res.matched > 0) {
        setNotice({ tone: 'success', text: 'Matched your Slack account via verified email!' });
        onStatusChanged?.();
      } else {
        setNotice({
          tone: 'warning',
          text: 'No unique verified email match found. Use "Link My Slack Account" to verify manually.',
        });
      }
    } catch (err) {
      setNotice({
        tone: 'error',
        text: err instanceof Error ? err.message : 'Email match failed.',
      });
    } finally {
      setBusy(false);
    }
  };

  const handleSendVerificationDm = async () => {
    if (!workspaceId || !statusData) return;
    setBusy(true);
    setNotice(null);
    try {
      const res = await slackApi.sendLinkDm(workspaceId);
      const nextDraft: SlackLinkStartResult = {
        code: res.code,
        command: res.command,
        expires_at: res.expires_at,
        workspace_id: workspaceId,
        slack_team_name: statusData.slack_team_name || 'Slack Workspace',
      };
      setLinkDraft(nextDraft);
      saveStoredLinkDraft(workspaceId, nextDraft);
      setNotice({
        tone: 'success',
        text: 'Sent a one-click confirmation button to your suggested Slack DM. Open Slack and click Confirm Link!',
      });
    } catch (err) {
      setNotice({
        tone: 'error',
        text: err instanceof Error ? err.message : 'Could not send Slack verification DM.',
      });
    } finally {
      setBusy(false);
    }
  };

  const copyCommand = (text?: string) => {
    if (!linkDraft) return;
    navigator.clipboard.writeText(text ?? linkDraft.command);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };

  const formatTimer = (secs: number) => {
    const mins = Math.floor(secs / 60);
    const rem = secs % 60;
    return `${mins}:${String(rem).padStart(2, '0')}`;
  };

  return (
    <section className="rounded-xl border border-white/10 bg-neutral-900/60 p-6 backdrop-blur">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
        <div className="flex items-center gap-3">
          <div className="grid size-9 place-items-center rounded-lg bg-neutral-800 text-white">
            <Link2 className="size-4" />
          </div>
          <div>
            <h2 className="text-base font-medium text-white">Personal Linked Accounts — Slack</h2>
            <p className="text-xs text-neutral-400">
              Link your personal Slack identity for {workspaceName || 'this workspace'} to receive personal DMs, mentions, and interactive task actions.
            </p>
          </div>
        </div>
        {loading && <Loader2 className="size-4 animate-spin text-neutral-400" />}
      </div>

      <div className="mt-5 space-y-4">
        {notice && <Notice tone={notice.tone}>{notice.text}</Notice>}

        {!workspaceId ? (
          <p className="text-sm text-neutral-400">Select a workspace to manage your personal Slack link.</p>
        ) : statusData && !statusData.workspace_connected ? (
          <div className="rounded-lg border border-white/10 bg-neutral-950/60 p-4 text-sm text-neutral-300">
            This workspace has not connected Slack yet. Once a workspace owner or admin connects Slack, you can link your personal Slack identity here.
          </div>
        ) : statusData ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-white/10 bg-neutral-950/60 p-4">
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-white">
                    {statusData.slack_team_name || 'Connected Slack Workspace'}
                  </span>
                  {statusData.status === 'verified' ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-xs font-medium text-emerald-300">
                      <ShieldCheck className="size-3.5" />
                      Linked &amp; Verified
                    </span>
                  ) : statusData.status === 'suggested' ? (
                    <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-xs font-medium text-amber-300">
                      Suggested (Confirmation Required)
                    </span>
                  ) : statusData.status === 'unlinked' ? (
                    <span className="rounded-full bg-neutral-700/60 px-2.5 py-0.5 text-xs text-neutral-300">
                      Explicitly Unlinked
                    </span>
                  ) : (
                    <span className="rounded-full bg-neutral-800 px-2.5 py-0.5 text-xs text-neutral-400">
                      Not Linked
                    </span>
                  )}
                </div>

                {statusData.status === 'verified' && statusData.slack_user_id ? (
                  <p className="text-xs text-neutral-300">
                    Slack identity:{' '}
                    <span className="font-medium text-white">
                      {statusData.slack_display_name || statusData.slack_username || statusData.slack_user_id}
                    </span>
                    {statusData.slack_username && (
                      <span className="text-neutral-400"> (@{statusData.slack_username})</span>
                    )}{' '}
                    · <code className="text-neutral-400">{statusData.slack_user_id}</code>
                    {statusData.match_source && (
                      <span className="text-neutral-500"> · matched via {statusData.match_source.replace('_', ' ')}</span>
                    )}
                  </p>
                ) : statusData.status === 'suggested' ? (
                  <p className="text-xs text-amber-300/90">
                    Suggested Slack account: {statusData.slack_display_name || statusData.slack_user_id}. Complete verification below to enable DMs and mentions.
                  </p>
                ) : (
                  <p className="text-xs text-neutral-400">
                    Works even if your Slack email differs from your ActionPulse account email.
                  </p>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  disabled={busy}
                  onClick={() => void handleStartLink()}
                >
                  {statusData.status === 'verified' ? 'Relink Slack Account' : 'Link My Slack Account'}
                </Button>
                {statusData.status === 'suggested' && statusData.slack_user_id && (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={busy}
                    onClick={() => void handleSendVerificationDm()}
                  >
                    <Send className="size-3.5" />
                    Send Confirm DM
                  </Button>
                )}
                {statusData.status !== 'verified' && (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={busy}
                    onClick={() => void handleRetryEmailMatch()}
                  >
                    Match by Email
                  </Button>
                )}
                {statusData.status === 'verified' && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="text-rose-300 hover:text-rose-200"
                    disabled={busy}
                    onClick={() => void handleUnlink()}
                  >
                    <Unlink className="size-3.5" />
                    Unlink
                  </Button>
                )}
              </div>
            </div>

            {linkDraft && (
              <div className="space-y-3 rounded-lg border border-indigo-500/30 bg-indigo-500/10 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-medium text-white">
                    Run this command inside <span className="text-indigo-200">{linkDraft.slack_team_name}</span>
                  </p>
                  <span className="font-mono text-xs text-indigo-200">
                    Expires in {formatTimer(secondsLeft)}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <code className="flex-1 rounded-md border border-white/10 bg-neutral-950 px-3 py-2 font-mono text-sm text-emerald-300">
                    {linkDraft.command}
                  </code>
                  <Button type="button" size="sm" variant="secondary" onClick={() => copyCommand(linkDraft.command)}>
                    {copied ? <Check className="size-3.5 text-emerald-400" /> : <Copy className="size-3.5" />}
                    {copied ? 'Copied' : 'Copy'}
                  </Button>
                  <Button type="button" size="sm" variant="ghost" onClick={() => void loadStatus()}>
                    <RefreshCw className="size-3.5" />
                    Check Status
                  </Button>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-neutral-300">
                  <span>
                    Or if Slack restricts slash commands in your conversation, mention the bot in any channel with it:{' '}
                    <code className="rounded bg-neutral-950 px-1.5 py-0.5 font-mono text-indigo-200">
                      @ActionPulse link {linkDraft.code}
                    </code>
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-7 px-2 text-xs"
                    onClick={() => copyCommand(`@ActionPulse link ${linkDraft.code}`)}
                  >
                    Copy @mention
                  </Button>
                </div>
              </div>
            )}
          </>
        ) : null}
      </div>
    </section>
  );
}
