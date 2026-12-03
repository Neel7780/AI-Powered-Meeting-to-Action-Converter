import { useState } from 'react';
import { Hash, Loader2 } from 'lucide-react';
import { slackApi } from '@/services/slackApi';

export interface SlackNotifyButtonProps {
  workspaceId: string;
  taskId: string;
  target?: 'auto' | 'assignee' | 'owner';
  message?: string;
  label?: string;
  compact?: boolean;
  className?: string;
}

export function SlackNotifyButton({
  workspaceId,
  taskId,
  target = 'auto',
  message,
  label = 'Notify on Slack',
  compact = false,
  className = '',
}: SlackNotifyButtonProps) {
  const [sending, setSending] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean } | null>(null);

  async function handleNotify() {
    if (!workspaceId || sending) return;
    setSending(true);
    setFeedback(null);
    try {
      const res = await slackApi.notifyTask(workspaceId, taskId, {
        target,
        message: message?.trim() || undefined,
      });
      setFeedback({ text: res.detail || 'Sent Slack DM.' });
    } catch (err: unknown) {
      setFeedback({
        text: err instanceof Error ? err.message : 'Could not send Slack notification.',
        error: true,
      });
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="inline-flex flex-col items-end gap-1">
      <button
        type="button"
        disabled={sending || !workspaceId}
        onClick={(event) => {
          event.stopPropagation();
          void handleNotify();
        }}
        title="Send a personal Slack DM for this task"
        aria-label={label}
        className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-lg border font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50
          border-[#4A154B]/25 bg-[#4A154B]/10 text-[#4A154B] hover:bg-[#4A154B]/15
          dark:border-fuchsia-400/30 dark:bg-fuchsia-500/15 dark:text-fuchsia-200 dark:hover:bg-fuchsia-500/25
          focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500
          ${compact ? 'px-2.5 py-1.5 text-[10px]' : 'px-3 py-1.5 text-xs'} ${className}`}
      >
        {sending ? (
          <Loader2 aria-hidden="true" className={compact ? 'size-3 animate-spin' : 'size-3.5 animate-spin'} />
        ) : (
          <Hash aria-hidden="true" className={compact ? 'size-3' : 'size-3.5'} />
        )}
        <span>{sending ? 'Sending…' : label}</span>
      </button>
      {feedback && (
        <p
          role={feedback.error ? 'alert' : 'status'}
          className={`max-w-[240px] text-right text-[11px] leading-snug ${
            feedback.error ? 'text-amber-700 dark:text-amber-300' : 'text-emerald-700 dark:text-emerald-300'
          }`}
        >
          {feedback.text}
        </p>
      )}
    </div>
  );
}

export default SlackNotifyButton;
