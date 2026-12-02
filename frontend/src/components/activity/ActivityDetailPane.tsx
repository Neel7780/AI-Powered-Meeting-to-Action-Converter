import React, { useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  Bold,
  Calendar,
  CheckCircle2,
  Clock,
  Code,
  CornerDownRight,
  ExternalLink,
  Hash,
  Headphones,
  Italic,
  Link2,
  List,
  ListOrdered,
  MessageSquare,
  RefreshCw,
  Send,
  Smile,
  Star,
  Strikethrough,
  Users,
  Video,
} from 'lucide-react';
import type { ActivityItem, ActivityMessageItem } from '../../types/activity';
import { fetchActivityThread } from '../../services/activityService';
import { getTaskBoardStatus, taskBoardStatuses, taskBoardStatusLabels, type TaskBoardStatus } from '@/lib/taskBoardStatus';
import { isSupabaseConfigured } from '../../lib/supabase';
import { Button } from '../ui/button';

interface ActivityDetailPaneProps {
  activity: ActivityItem | null;
  onSendMessage?: (text: string) => Promise<ActivityMessageItem | void>;
  onUpdateTaskStatus?: (taskId: string, newStatus: TaskBoardStatus) => Promise<void>;
  onBackMobile?: () => void;
}

export const ActivityDetailPane: React.FC<ActivityDetailPaneProps> = ({
  activity,
  onSendMessage,
  onUpdateTaskStatus,
  onBackMobile,
}) => {
  const navigate = useNavigate();

  // Scoped draft state: keyed by conversation ID (or item ID) so drafts do not leak across conversations
  const draftScopeKey = activity?.meta?.conversationId || activity?.id || '';
  const [draftsByScope, setDraftsByScope] = useState<Record<string, string>>({});
  const replyText = draftScopeKey ? draftsByScope[draftScopeKey] || '' : '';

  const setReplyText = (valOrUpdater: string | ((prev: string) => string)) => {
    if (!draftScopeKey) return;
    setDraftsByScope((prev) => {
      const currentVal = prev[draftScopeKey] || '';
      const nextVal = typeof valOrUpdater === 'function' ? valOrUpdater(currentVal) : valOrUpdater;
      return {
        ...prev,
        [draftScopeKey]: nextVal,
      };
    });
  };

  const [isStarred, setIsStarred] = useState(false);
  const [showEmojiPicker, setShowEmojiPicker] = useState(false);

  // Scoped sending state per thread/conversation so in-flight sends on activity A do not block activity B
  const [sendingByScope, setSendingByScope] = useState<Record<string, boolean>>({});
  const sending = draftScopeKey ? Boolean(sendingByScope[draftScopeKey]) : false;

  // Scoped send error state per thread/conversation
  const [sendErrorsByScope, setSendErrorsByScope] = useState<Record<string, string | null>>({});
  const sendError = draftScopeKey ? sendErrorsByScope[draftScopeKey] || null : null;
  const setSendError = (msg: string | null) => {
    if (!draftScopeKey) return;
    setSendErrorsByScope((prev) => ({ ...prev, [draftScopeKey]: msg }));
  };

  const [updatingStatus, setUpdatingStatus] = useState(false);
  const [statusError, setStatusError] = useState<string | null>(null);

  // Local thread messages loaded on selection
  const [threadMessages, setThreadMessages] = useState<ActivityMessageItem[]>(
    () => activity?.meta?.messagesThread || []
  );
  const [threadLoadError, setThreadLoadError] = useState<string | null>(null);
  const [isLoadingThread, setIsLoadingThread] = useState(false);

  // Guard refs to keep async thread results and sends tied strictly to the active selection
  const currentActivityIdRef = useRef<string | null>(activity?.id || null);
  currentActivityIdRef.current = activity?.id || null;
  const activeThreadRequestIdRef = useRef<number>(0);

  // Clear errors when selected activity/conversation changes
  useEffect(() => {
    setStatusError(null);
    setThreadLoadError(null);
  }, [draftScopeKey]);

  // Load actual conversation thread when activity selection changes
  const loadThread = (act: ActivityItem) => {
    const reqId = ++activeThreadRequestIdRef.current;
    const targetActivityId = act.id;

    // When switching to an entry without a thread request (e.g. meeting, deadline, or no Supabase),
    // immediately clear loading and error states so spinners don't persist
    if (!act.meta?.conversationId || !isSupabaseConfigured) {
      setIsLoadingThread(false);
      setThreadLoadError(null);
      return;
    }

    setIsLoadingThread(true);
    setThreadLoadError(null);

    fetchActivityThread(act)
      .then((msgs) => {
        // Discard superseded responses from previous selection
        if (reqId !== activeThreadRequestIdRef.current || currentActivityIdRef.current !== targetActivityId) {
          return;
        }
        if (msgs && msgs.length > 0) {
          setThreadMessages(msgs);
        }
      })
      .catch((err) => {
        if (reqId !== activeThreadRequestIdRef.current || currentActivityIdRef.current !== targetActivityId) {
          return;
        }
        console.warn('[ActivityDetailPane] Failed to load full thread:', err);
        setThreadLoadError(err?.message || 'Could not load full thread');
      })
      .finally(() => {
        if (reqId === activeThreadRequestIdRef.current && currentActivityIdRef.current === targetActivityId) {
          setIsLoadingThread(false);
        }
      });
  };

  useEffect(() => {
    if (activity) {
      setThreadMessages(
        activity.meta?.messagesThread && activity.meta.messagesThread.length > 0
          ? activity.meta.messagesThread
          : [
              {
                id: activity.id,
                sender: activity.actor,
                time: activity.displayTime,
                dateGroup: activity.dateGroup,
                content: activity.content,
                replyCount: activity.repliesCount,
              },
            ]
      );

      loadThread(activity);
    }
  }, [activity?.id, activity?.meta?.conversationId, activity?.meta?.parentId]);

  // Keep thread in sync by merging any new messages by ID (without length comparison)
  useEffect(() => {
    if (!activity?.meta?.messagesThread) return;
    setThreadMessages((prev) => {
      const prevIds = new Set(prev.map((m) => m.id));
      const missing = activity.meta!.messagesThread!.filter((m) => !prevIds.has(m.id));
      if (missing.length === 0) return prev;
      return [...prev, ...missing];
    });
  }, [activity?.meta?.messagesThread]);

  if (!activity) {
    return (
      <div className="flex h-full flex-col items-center justify-center p-8 text-center text-neutral-400">
        <div className="flex size-14 items-center justify-center rounded-2xl border border-neutral-700/50 bg-neutral-800/40">
          <MessageSquare className="size-6 text-neutral-400" />
        </div>
        <h3 className="mt-4 text-base font-medium text-neutral-200">Select an activity to view details</h3>
        <p className="mt-1.5 max-w-sm text-xs text-neutral-400">
          Choose any chat mention, scheduled meeting, or task deadline from the feed on the left.
        </p>
      </div>
    );
  }

  const handleSend = async () => {
    const trimmed = replyText.trim();
    if (!trimmed || sending) return;

    const sendingActivityId = activity?.id;
    const sendingDraftKey = draftScopeKey;

    if (sendingDraftKey) {
      setSendingByScope((prev) => ({ ...prev, [sendingDraftKey]: true }));
      setSendErrorsByScope((prev) => ({ ...prev, [sendingDraftKey]: null }));
    }

    try {
      if (onSendMessage) {
        const sentMsg = await onSendMessage(trimmed);
        // Only append to the current preview if the user is still on the same activity
        if (sentMsg && currentActivityIdRef.current === sendingActivityId) {
          setThreadMessages((prev) => {
            if (prev.some((m) => m.id === sentMsg.id)) return prev;
            return [...prev, sentMsg];
          });
        }
      }
      // Only clear the draft for the scope key that sent it
      if (sendingDraftKey) {
        setDraftsByScope((prev) => ({
          ...prev,
          [sendingDraftKey]: '',
        }));
      }
    } catch (err: any) {
      if (sendingDraftKey) {
        setSendErrorsByScope((prev) => ({
          ...prev,
          [sendingDraftKey]: err?.message || 'Failed to deliver message. Draft retained.',
        }));
      }
    } finally {
      // Always release sending state for the thread/scope when that send settles
      if (sendingDraftKey) {
        setSendingByScope((prev) => ({
          ...prev,
          [sendingDraftKey]: false,
        }));
      }
    }
  };

  const handleStatusChange = async (st: TaskBoardStatus) => {
    if (!activity.meta?.taskId || updatingStatus) return;
    if (activity.meta.taskStatus === st) return;
    setUpdatingStatus(true);
    setStatusError(null);
    try {
      if (onUpdateTaskStatus) {
        await onUpdateTaskStatus(activity.meta.taskId, st);
      }
    } catch (err: any) {
      setStatusError(err?.message || 'Failed to update task status in database');
    } finally {
      setUpdatingStatus(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  // Helper to format message with mentions, code badges, and links
  const renderMessageContent = (content: string) => {
    const lines = content.split('\n');
    return (
      <div className="space-y-1.5 text-xs sm:text-sm leading-relaxed text-neutral-800 dark:text-neutral-200">
        {lines.map((line, lIndex) => {
          // Process bullet points
          const isBullet = line.trim().startsWith('•') || line.trim().startsWith('-');
          const cleanedLine = isBullet ? line.trim().replace(/^[•\-]\s*/, '') : line;

          // Split line into code tokens, mentions, and links
          const parts = cleanedLine.split(/(`[^`]+`|@[a-zA-Z0-9_\-\s]+?(?=[,.:;\s]|$)|https?:\/\/[^\s]+|github\.com\/[^\s]+)/g);

          const formattedLine = parts.map((part, pIndex) => {
            if (part.startsWith('`') && part.endsWith('`')) {
              return (
                <code
                  key={pIndex}
                  className="rounded bg-neutral-100 dark:bg-neutral-800 border border-neutral-300 dark:border-neutral-700/70 px-1.5 py-0.5 text-[11px] font-mono text-amber-700 dark:text-amber-300"
                >
                  {part.slice(1, -1)}
                </code>
              );
            }
            if (part.startsWith('@')) {
              return (
                <span
                  key={pIndex}
                  className="rounded bg-sky-500/15 px-1 py-0.5 font-medium text-sky-600 dark:bg-sky-500/20 dark:text-sky-400"
                >
                  {part}
                </span>
              );
            }
            if (part.startsWith('http') || part.startsWith('github.com')) {
              const url = part.startsWith('http') ? part : `https://${part}`;
              return (
                <a
                  key={pIndex}
                  href={url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium text-blue-600 dark:text-blue-400 underline decoration-blue-500/40 underline-offset-2 hover:decoration-blue-500 break-all"
                >
                  {part}
                </a>
              );
            }
            return <span key={pIndex}>{part}</span>;
          });

          if (isBullet) {
            return (
              <div key={lIndex} className="flex items-start gap-2 pl-2">
                <span className="text-neutral-400">•</span>
                <span className="flex-1">{formattedLine}</span>
              </div>
            );
          }

          return <p key={lIndex}>{formattedLine}</p>;
        })}
      </div>
    );
  };

  return (
    <div
      className="flex h-full flex-col"
      style={{
        backgroundColor: 'var(--dashboard-canvas, #17151a)',
        color: 'var(--dashboard-ink, #f4eef3)',
      }}
    >
      {/* Top Header */}
      <header
        className="flex h-14 shrink-0 items-center justify-between px-4 sm:px-6"
        style={{
          borderBottom: '1px solid var(--dashboard-line, #3c333e)',
          backgroundColor: 'var(--dashboard-subtle, #2b252e)',
        }}
      >
        <div className="flex min-w-0 items-center gap-2.5">
          {onBackMobile && (
            <button
              type="button"
              onClick={onBackMobile}
              className="mr-1 text-sm font-medium hover:opacity-80 sm:hidden"
              style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
            >
              ← Back
            </button>
          )}

          {activity.type === 'meeting' ? (
            <div className="flex items-center gap-2">
              <span className="flex size-7 items-center justify-center rounded-lg bg-emerald-500/20 text-emerald-400">
                <Video className="size-4" />
              </span>
              <span className="truncate text-sm sm:text-base font-bold" style={{ color: 'var(--dashboard-ink, #f4eef3)' }}>
                {activity.meta?.agenda || activity.title}
              </span>
            </div>
          ) : activity.type === 'deadline' ? (
            <div className="flex items-center gap-2">
              <span className="flex size-7 items-center justify-center rounded-lg bg-rose-500/20 text-rose-400">
                <Clock className="size-4" />
              </span>
              <span className="truncate text-sm sm:text-base font-bold" style={{ color: 'var(--dashboard-ink, #f4eef3)' }}>
                {activity.title}
              </span>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <Hash className="size-4" style={{ color: 'var(--dashboard-muted, #b4a6b3)' }} />
              <span className="truncate text-sm sm:text-base font-bold" style={{ color: 'var(--dashboard-ink, #f4eef3)' }}>
                {activity.meta?.channelName || activity.sourceContext.name}
              </span>
              <button
                type="button"
                onClick={() => setIsStarred(!isStarred)}
                className="p-1 hover:text-amber-400 transition-colors"
                style={{ color: isStarred ? '#f59e0b' : 'var(--dashboard-muted, #b4a6b3)' }}
                title={isStarred ? 'Unstar channel' : 'Star channel'}
              >
                <Star className="size-3.5" fill={isStarred ? 'currentColor' : 'none'} />
              </button>
            </div>
          )}

          {/* Members badge & call icon for chat */}
          {activity.type !== 'meeting' && activity.type !== 'deadline' && (
            <div className="hidden items-center gap-2 sm:flex">
              <span
                className="flex items-center gap-1 rounded px-2 py-0.5 text-xs"
                style={{
                  backgroundColor: 'var(--dashboard-inset, rgba(255, 255, 255, 0.06))',
                  color: 'var(--dashboard-copy, #d4c8d3)',
                }}
              >
                <Users className="size-3" style={{ color: 'var(--dashboard-muted, #b4a6b3)' }} />
                10
              </span>
              <button
                type="button"
                className="rounded p-1 hover:opacity-80 transition-opacity"
                style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
                title="Start Huddle"
              >
                <Headphones className="size-3.5" />
              </button>
            </div>
          )}
        </div>

        {/* Quick Navigate Actions */}
        <div className="flex items-center gap-2">
          {activity.type === 'meeting' && (
            <Button
              size="sm"
              variant="outline"
              className="gap-1.5 border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/10"
              onClick={() => navigate('/calendar')}
            >
              <Calendar className="size-3.5" />
              <span className="hidden sm:inline">Open in Calendar</span>
            </Button>
          )}

          {activity.type === 'deadline' && (
            <Button
              size="sm"
              variant="outline"
              className="gap-1.5 border-rose-500/40 text-rose-400 hover:bg-rose-500/10"
              onClick={() => navigate('/tasks')}
            >
              <CheckCircle2 className="size-3.5" />
              <span className="hidden sm:inline">Open in Kanban</span>
            </Button>
          )}

          {(activity.type === 'mention' || activity.type === 'chat' || activity.type === 'thread') && (
            <Button
              size="sm"
              variant="ghost"
              className="gap-1 text-xs hover:opacity-85"
              style={{ color: 'var(--dashboard-copy, #d4c8d3)' }}
              onClick={() => navigate('/workspace-chat')}
            >
              <span>Open in Chat</span>
              <ExternalLink className="size-3.5" />
            </Button>
          )}
        </div>
      </header>

      {/* Main Scrollable View */}
      <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-6">
        {/* If Meeting: Render Dedicated Meeting Card */}
        {activity.type === 'meeting' && (
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/20 p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-xs font-semibold text-emerald-300">
                  <span className="size-2 rounded-full bg-emerald-400 animate-pulse" />
                  Starts in 45m
                </span>
                <h4 className="mt-2 text-lg font-bold text-white">{activity.title}</h4>
                <p className="text-xs text-neutral-400">
                  {activity.meta?.startsAt
                    ? new Date(activity.meta.startsAt).toLocaleString([], {
                        dateStyle: 'full',
                        timeStyle: 'short',
                      })
                    : activity.displayTime}
                  {' • '}{activity.meta?.durationMinutes || 30} mins
                </p>
              </div>

              {activity.meta?.conferenceUrl && (
                <a
                  href={activity.meta.conferenceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-lg hover:bg-emerald-500 transition-colors"
                >
                  <Video className="size-4" />
                  Join Google Meet
                </a>
              )}
            </div>

            {activity.meta?.agenda && (
              <div className="rounded-lg border border-white/[0.06] bg-black/30 p-3.5">
                <h5 className="text-xs font-semibold text-neutral-300">Agenda & Topics:</h5>
                <p className="mt-1.5 whitespace-pre-line text-xs text-neutral-300 leading-relaxed">
                  {activity.meta.agenda}
                </p>
              </div>
            )}

            {activity.meta?.attendees && (
              <div>
                <h5 className="text-xs font-semibold text-neutral-400">Attendees:</h5>
                <div className="mt-2 flex flex-wrap gap-2">
                  {activity.meta.attendees.map((att, i) => (
                    <span
                      key={i}
                      className="inline-flex items-center gap-1.5 rounded-md border border-white/10 bg-white/[0.04] px-2.5 py-1 text-xs text-neutral-300"
                    >
                      <span className="size-2 rounded-full bg-emerald-400" />
                      {att.name}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* If Deadline: Render Dedicated Task Deadline Card */}
        {activity.type === 'deadline' && (
          <div className="rounded-xl border border-rose-500/30 bg-rose-950/20 p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <span className="rounded bg-rose-500/20 px-2 py-0.5 text-xs font-bold uppercase text-rose-300">
                    {activity.meta?.taskPriority || 'High'} Priority
                  </span>
                  <span className="text-xs text-neutral-400">
                    Due {activity.displayTime}
                  </span>
                </div>
                <h4 className="mt-2 text-lg font-bold text-white">{activity.title}</h4>
              </div>

              {/* Status Switcher Buttons */}
              <div className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-black/40 p-1">
                {taskBoardStatuses.map((st) => {
                  const isActive = getTaskBoardStatus(activity.meta?.taskStatus ?? 'todo') === st;
                  return (
                    <button
                      key={st}
                      type="button"
                      disabled={updatingStatus}
                      onClick={() => handleStatusChange(st)}
                      className={`rounded px-2.5 py-1 text-xs font-medium capitalize transition-all ${
                        isActive
                          ? st === 'blocked'
                            ? 'bg-amber-600 text-white shadow-sm'
                            : 'bg-rose-600 text-white shadow-sm'
                          : 'text-neutral-400 hover:text-white'
                      } ${updatingStatus ? 'opacity-50 cursor-not-allowed' : ''}`}
                    >
                      {taskBoardStatusLabels[st]}
                    </button>
                  );
                })}
              </div>
            </div>

            {statusError && (
              <div className="rounded bg-rose-500/15 border border-rose-500/30 px-3 py-1.5 text-xs text-rose-300">
                {statusError}
              </div>
            )}

            {activity.meta?.sourceExcerpt && (
              <div className="rounded-lg border border-white/[0.06] bg-black/30 p-3.5">
                <span className="text-[11px] font-semibold text-neutral-400">Meeting Transcript Source:</span>
                <p className="mt-1 text-xs italic text-neutral-300 leading-relaxed">
                  "{activity.meta.sourceExcerpt}"
                </p>
              </div>
            )}
          </div>
        )}

        {/* Thread Load Error Banner with Retry & Source Conversation Link */}
        {threadLoadError && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-200">
            <div className="flex items-center gap-2">
              <AlertCircle className="size-4 shrink-0 text-amber-400" />
              <span>Could not load full thread. Showing selected message.</span>
            </div>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => loadThread(activity)}
                className="font-medium underline hover:text-white"
              >
                Retry
              </button>
              {activity.meta?.conversationId && (
                <button
                  type="button"
                  onClick={() => navigate(`/workspace-chat/${activity.meta?.conversationId}`)}
                  className="flex items-center gap-1 font-medium underline hover:text-white"
                >
                  <span>Open in chat</span>
                  <ExternalLink className="size-3" />
                </button>
              )}
            </div>
          </div>
        )}

        {/* Loading Thread Indicator */}
        {isLoadingThread && (
          <div className="flex items-center gap-2 py-2 text-xs text-neutral-400">
            <RefreshCw className="size-3 animate-spin text-neutral-400" />
            <span>Loading thread...</span>
          </div>
        )}

        {/* Thread Messages List */}
        {threadMessages.map((msg, idx) => (
          <div key={msg.id || idx} className="space-y-3">
            {/* Date separator divider */}
            {msg.dateGroup && (
              <div className="relative my-4 flex items-center justify-center">
                <div className="absolute inset-0 flex items-center">
                  <div className="w-full border-t border-neutral-200 dark:border-white/[0.08]" />
                </div>
                <span className="relative rounded-full border border-neutral-200 dark:border-white/[0.08] bg-white dark:bg-[#1a171e] px-3 py-1 text-[11px] font-semibold text-neutral-600 dark:text-neutral-400 shadow-sm">
                  {msg.dateGroup}
                </span>
              </div>
            )}

            {/* Individual Message Bubble */}
            <div className="group flex items-start gap-3.5 rounded-lg p-2.5 hover:bg-neutral-100/60 dark:hover:bg-white/[0.02] transition-colors">
              <div
                className={`flex size-10 shrink-0 items-center justify-center rounded-lg text-sm font-bold shadow-sm ${
                  msg.sender.color || 'bg-amber-600 text-white'
                }`}
              >
                {msg.sender.avatarUrl ? (
                  <img
                    src={msg.sender.avatarUrl}
                    alt={msg.sender.name}
                    className="size-full rounded-lg object-cover"
                  />
                ) : (
                  msg.sender.initials || msg.sender.name.charAt(0).toUpperCase()
                )}
              </div>

              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-baseline gap-2">
                  <span className="text-xs sm:text-sm font-bold text-neutral-900 dark:text-neutral-100">
                    {msg.sender.name}
                  </span>
                  <span className="text-[11px] text-neutral-500">{msg.time}</span>
                </div>

                {/* Formatted body */}
                {renderMessageContent(msg.content)}

                {/* Replies count pill */}
                {msg.replyCount !== undefined && msg.replyCount > 0 && (
                  <div className="pt-1">
                    <span className="inline-flex items-center gap-1.5 rounded border border-neutral-200 dark:border-white/10 bg-neutral-100 dark:bg-white/[0.04] px-2 py-0.5 text-[11px] font-medium text-sky-600 dark:text-sky-400 hover:bg-neutral-200 dark:hover:bg-white/[0.08] cursor-pointer">
                      <CornerDownRight className="size-3 text-sky-500" />
                      {msg.replyCount} {msg.replyCount === 1 ? 'reply' : 'replies'}
                    </span>
                  </div>
                )}
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Slack-like Reply Composer at Bottom */}
      <footer
        className="p-3 sm:p-4"
        style={{
          borderTop: '1px solid var(--dashboard-line, #3c333e)',
          backgroundColor: 'var(--dashboard-subtle, #2b252e)',
        }}
      >
        <div
          className="rounded-lg shadow-inner transition-colors"
          style={{
            border: '1px solid var(--dashboard-line, #3c333e)',
            backgroundColor: 'var(--dashboard-inset, #28222a)',
          }}
        >
          {/* Formatting Bar */}
          <div
            className="flex items-center gap-1 px-2.5 py-1.5"
            style={{
              borderBottom: '1px solid var(--dashboard-line, #3c333e)',
              color: 'var(--dashboard-muted, #b4a6b3)',
            }}
          >
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Bold (Ctrl+B)"
              onClick={() => setReplyText((t) => `${t} **bold** `)}
            >
              <Bold className="size-3.5" />
            </button>
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Italic (Ctrl+I)"
              onClick={() => setReplyText((t) => `${t} _italic_ `)}
            >
              <Italic className="size-3.5" />
            </button>
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Strikethrough"
              onClick={() => setReplyText((t) => `${t} ~strike~ `)}
            >
              <Strikethrough className="size-3.5" />
            </button>
            <span className="h-3.5 w-px bg-white/10 mx-0.5" />
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Insert Link"
              onClick={() => setReplyText((t) => `${t} [link](url) `)}
            >
              <Link2 className="size-3.5" />
            </button>
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Ordered List"
              onClick={() => setReplyText((t) => `${t}\n1. `)}
            >
              <ListOrdered className="size-3.5" />
            </button>
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Bullet List"
              onClick={() => setReplyText((t) => `${t}\n• `)}
            >
              <List className="size-3.5" />
            </button>
            <button
              type="button"
              className="rounded p-1 hover:bg-white/10 hover:text-white"
              title="Inline Code"
              onClick={() => setReplyText((t) => `${t} \`code\` `)}
            >
              <Code className="size-3.5" />
            </button>
          </div>

          {/* Text Area */}
          <textarea
            value={replyText}
            onChange={(e) => setReplyText(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={`Reply in #${activity.meta?.channelName || activity.sourceContext.name}...`}
            rows={2}
            className="w-full resize-none bg-transparent px-3 py-2 text-xs sm:text-sm focus:outline-none"
            style={{ color: 'var(--dashboard-ink, #f4eef3)' }}
          />

          {showEmojiPicker && (
            <div
              className="flex items-center gap-2 px-3 py-1.5"
              style={{
                borderTop: '1px solid var(--dashboard-line, #3c333e)',
                backgroundColor: 'var(--dashboard-hover, rgba(255, 255, 255, 0.04))',
              }}
            >
              {['😀', '😂', '🔥', '🎉', '💡', '❤️', '🙌', '💯'].map((em) => (
                <button
                  key={em}
                  type="button"
                  onClick={() => {
                    setReplyText((t) => `${t} ${em} `);
                    setShowEmojiPicker(false);
                  }}
                  className="hover:scale-125 transition-transform text-sm"
                >
                  {em}
                </button>
              ))}
            </div>
          )}

          {sendError && (
            <div className="flex items-center justify-between px-3 py-1.5 bg-rose-500/10 border-t border-rose-500/20 text-xs text-rose-400">
              <span>{sendError}</span>
              <button
                type="button"
                onClick={() => setSendError(null)}
                className="text-[11px] underline hover:text-rose-300 ml-2"
              >
                Dismiss
              </button>
            </div>
          )}

          {/* Bottom Actions Bar */}
          <div
            className="flex items-center justify-between px-2.5 py-1.5"
            style={{ borderTop: '1px solid var(--dashboard-line, #3c333e)' }}
          >
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setShowEmojiPicker(!showEmojiPicker)}
                className="rounded p-1 text-neutral-400 hover:bg-white/10 hover:text-white"
                title="Add emoji"
              >
                <Smile className="size-4" />
              </button>

              {/* Quick reaction suggestions */}
              <div className="hidden sm:flex items-center gap-1">
                {['👍', '🚀', '✅', '👀'].map((emoji) => (
                  <button
                    key={emoji}
                    type="button"
                    onClick={() => setReplyText((t) => `${t} ${emoji} `)}
                    className="rounded px-1.5 py-0.5 text-xs hover:bg-white/10"
                  >
                    {emoji}
                  </button>
                ))}
              </div>
            </div>

            <div className="flex items-center gap-2">
              <span className="hidden sm:inline text-[10px] text-neutral-500">
                {sending ? 'Sending...' : 'Press Enter to send'}
              </span>
              <Button
                size="sm"
                onClick={handleSend}
                disabled={!replyText.trim() || sending}
                className="size-7 rounded-md bg-indigo-600 p-0 text-white hover:bg-indigo-500 disabled:opacity-40"
              >
                {sending ? (
                  <RefreshCw className="size-3.5 animate-spin" />
                ) : (
                  <Send className="size-3.5" />
                )}
              </Button>
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
};
