import { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import type { CSSProperties, KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from 'react';
import {
  AlertCircle,
  CheckCheck,
  ChevronDown,
  RefreshCw,
  Search,
  Sparkles,
} from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import { useAuth } from '../context/AuthContext';
import type { ActivityItem, ActivityMessageItem, ActivityTabFilter } from '../types/activity';
import {
  fetchWorkspaceActivities,
  markActivityAsRead,
  markAllActivitiesAsRead,
  updateActivityTaskStatus,
} from '../services/activityService';
import * as chatService from '../services/chatService';
import { isSupabaseConfigured } from '../lib/supabase';
import { ActivityFeedItem } from '../components/activity/ActivityFeedItem';
import { ActivityDetailPane } from '../components/activity/ActivityDetailPane';

const ACTIVITY_LIST_WIDTH_STORAGE_KEY = 'actionpulse:activity-list-width';
const DEFAULT_ACTIVITY_LIST_WIDTH = 400;
const MIN_ACTIVITY_LIST_WIDTH = 280;
const MAX_ACTIVITY_LIST_WIDTH = 720;
const MIN_DETAIL_PANE_WIDTH = 320;

function clampActivityListWidth(width: number, containerWidth?: number): number {
  const maxAllowed =
    containerWidth && containerWidth > 0
      ? Math.max(MIN_ACTIVITY_LIST_WIDTH, Math.min(MAX_ACTIVITY_LIST_WIDTH, containerWidth - MIN_DETAIL_PANE_WIDTH))
      : MAX_ACTIVITY_LIST_WIDTH;
  return Math.min(maxAllowed, Math.max(MIN_ACTIVITY_LIST_WIDTH, Math.round(width)));
}

export default function ActivityPage() {
  const { currentWorkspace } = useWorkspace();
  const { user } = useAuth();

  const [activities, setActivities] = useState<ActivityItem[]>([]);
  const [selectedActivityId, setSelectedActivityId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<ActivityTabFilter>('all');
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [isDemoMode, setIsDemoMode] = useState<boolean>(() => {
    return typeof window !== 'undefined' && window.location.search.includes('demo=1');
  });
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);
  const [feedWidth, setFeedWidth] = useState<number>(() => {
    if (typeof window === 'undefined') return DEFAULT_ACTIVITY_LIST_WIDTH;
    try {
      const saved = window.localStorage.getItem(ACTIVITY_LIST_WIDTH_STORAGE_KEY);
      if (saved) {
        const parsed = Number(saved);
        if (Number.isFinite(parsed)) {
          return clampActivityListWidth(parsed);
        }
      }
    } catch {
      // Ignore storage access errors
    }
    return DEFAULT_ACTIVITY_LIST_WIDTH;
  });
  const [isResizing, setIsResizing] = useState(false);

  const splitContainerRef = useRef<HTMLDivElement>(null);
  const dragStateRef = useRef<{ startX: number; startWidth: number } | null>(null);

  // Active request counter to avoid race conditions when switching workspaces
  const activeRequestIdRef = useRef<number>(0);

  const updateFeedWidth = useCallback((nextWidth: number) => {
    const containerWidth = splitContainerRef.current?.getBoundingClientRect().width;
    const clamped = clampActivityListWidth(nextWidth, containerWidth);
    setFeedWidth(clamped);
    try {
      window.localStorage.setItem(ACTIVITY_LIST_WIDTH_STORAGE_KEY, String(clamped));
    } catch {
      // Ignore storage access errors
    }
  }, []);

  useEffect(() => {
    if (!isResizing) return;

    const handlePointerMove = (event: PointerEvent) => {
      if (!dragStateRef.current) return;
      const deltaX = event.clientX - dragStateRef.current.startX;
      updateFeedWidth(dragStateRef.current.startWidth + deltaX);
    };

    const stopResizing = () => {
      dragStateRef.current = null;
      setIsResizing(false);
    };

    const prevCursor = document.body.style.cursor;
    const prevUserSelect = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', stopResizing);
    window.addEventListener('pointercancel', stopResizing);

    return () => {
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevUserSelect;
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', stopResizing);
      window.removeEventListener('pointercancel', stopResizing);
    };
  }, [isResizing, updateFeedWidth]);

  useEffect(() => {
    const handleWindowResize = () => {
      const containerWidth = splitContainerRef.current?.getBoundingClientRect().width;
      if (!containerWidth) return;
      setFeedWidth((prev) => clampActivityListWidth(prev, containerWidth));
    };

    window.addEventListener('resize', handleWindowResize);
    return () => window.removeEventListener('resize', handleWindowResize);
  }, []);

  const handleResizeStart = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    dragStateRef.current = { startX: event.clientX, startWidth: feedWidth };
    setIsResizing(true);
  };

  const handleResizeKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 48 : 16;
    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      updateFeedWidth(feedWidth - step);
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      updateFeedWidth(feedWidth + step);
    } else if (event.key === 'Home') {
      event.preventDefault();
      updateFeedWidth(MIN_ACTIVITY_LIST_WIDTH);
    } else if (event.key === 'End') {
      event.preventDefault();
      updateFeedWidth(MAX_ACTIVITY_LIST_WIDTH);
    }
  };

  // Load activities on mount and whenever currentWorkspace or isDemoMode changes
  const loadActivities = async (refresh = false) => {
    const requestId = ++activeRequestIdRef.current;
    const targetWorkspaceId = currentWorkspace?.id;

    if (!refresh) {
      // Immediately clear previous feed and selection on workspace switch
      setActivities([]);
      setSelectedActivityId(null);
      setIsLoading(true);
    } else {
      setIsRefreshing(true);
    }
    setLoadError(null);

    try {
      const data = await fetchWorkspaceActivities(targetWorkspaceId, {
        includeDemo: isDemoMode,
        currentUser: user,
      });

      // Discard slower/stale response if another request has started
      if (requestId !== activeRequestIdRef.current) {
        return;
      }

      setActivities(data);
      if (data.length > 0) {
        if (!selectedActivityId || !data.some((d) => d.id === selectedActivityId)) {
          setSelectedActivityId(data[0].id);
        }
      } else {
        setSelectedActivityId(null);
      }
    } catch (err: any) {
      // Discard stale error if workspace changed in the meantime
      if (requestId !== activeRequestIdRef.current) {
        return;
      }

      console.error('[ActivityPage] Failed to load activities:', err);
      setLoadError(err?.message || 'Failed to load workspace activity');
      setActivities([]);
      setSelectedActivityId(null);
    } finally {
      if (requestId === activeRequestIdRef.current) {
        setIsLoading(false);
        setIsRefreshing(false);
      }
    }
  };

  useEffect(() => {
    loadActivities();
  }, [currentWorkspace?.id, isDemoMode, user?.id]);

  // Handle item selection & mark as read
  const handleSelectActivity = (item: ActivityItem) => {
    setSelectedActivityId(item.id);
    setMobileDetailOpen(true);

    if (!item.isRead) {
      markActivityAsRead(item.id);
      setActivities((prev) =>
        prev.map((a) => (a.id === item.id ? { ...a, isRead: true } : a))
      );
    }
  };

  // Mark all as read
  const handleMarkAllAsRead = () => {
    const unreadIds = activities.filter((a) => !a.isRead).map((a) => a.id);
    markAllActivitiesAsRead(unreadIds);
    setActivities((prev) => prev.map((a) => ({ ...a, isRead: true })));
  };

  // Handle reply sending through real chatService
  const handleSendMessage = async (text: string): Promise<ActivityMessageItem | void> => {
    if (!selectedActivity) return;

    // Lock target activity to the selection when the send was initiated
    const targetActivity = selectedActivity;
    const targetActivityId = targetActivity.id;
    const conversationId = targetActivity.meta?.conversationId;
    const workspaceId = currentWorkspace?.id;
    const senderId = user?.id;

    if (workspaceId && conversationId && senderId && isSupabaseConfigured) {
      // Use the exact same thread root as the loader:
      // When opening a reply activity, parentId is the thread root. If not a reply, messageId is the thread root.
      const threadRootId =
        targetActivity.meta?.parentId ||
        targetActivity.meta?.messageId ||
        (targetActivity.id.startsWith('db-msg-') ? targetActivity.id.replace('db-msg-', '') : null);

      const savedMsg = await chatService.sendMessage({
        workspaceId,
        conversationId,
        senderId,
        content: text,
        parentId: threadRootId,
      });

      if (!savedMsg) {
        throw new Error('Message could not be saved to conversation');
      }

      const senderName = user?.user_metadata?.display_name || user?.user_metadata?.full_name || 'You';
      const newMsg: ActivityMessageItem = {
        id: savedMsg.id,
        sender: {
          id: senderId,
          name: senderName,
          initials: senderName.charAt(0).toUpperCase(),
          color: 'bg-indigo-600 text-white',
        },
        time: new Date(savedMsg.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        dateGroup: 'Today',
        content: savedMsg.content,
      };

      setActivities((prev) =>
        prev.map((act) => {
          if (act.id === targetActivityId) {
            const existingThread = act.meta?.messagesThread || [];
            const merged = existingThread.some((m) => m.id === newMsg.id)
              ? existingThread
              : [...existingThread, newMsg];
            return {
              ...act,
              repliesCount: (act.repliesCount || 0) + 1,
              meta: {
                ...act.meta,
                messagesThread: merged,
              },
            };
          }
          return act;
        })
      );

      return newMsg;
    } else if (isDemoMode) {
      const senderName = user?.user_metadata?.display_name || user?.user_metadata?.full_name || 'You';
      const newMsg: ActivityMessageItem = {
        id: `reply-${Date.now()}`,
        sender: {
          id: user?.id || 'me',
          name: senderName,
          initials: senderName.charAt(0).toUpperCase(),
          color: 'bg-blue-600 text-white',
        },
        time: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        dateGroup: 'Today',
        content: text,
      };

      setActivities((prev) =>
        prev.map((act) => {
          if (act.id === targetActivityId) {
            const existingThread = act.meta?.messagesThread || [];
            const merged = existingThread.some((m) => m.id === newMsg.id)
              ? existingThread
              : [...existingThread, newMsg];
            return {
              ...act,
              repliesCount: (act.repliesCount || 0) + 1,
              meta: {
                ...act.meta,
                messagesThread: merged,
              },
            };
          }
          return act;
        })
      );

      return newMsg;
    } else {
      throw new Error('No active conversation associated with this item to deliver reply');
    }
  };

  // Handle task status update with confirmation
  const handleUpdateTaskStatus = async (
    taskId: string,
    newStatus: 'todo' | 'in_progress' | 'blocked' | 'done'
  ): Promise<void> => {
    // Single live write path: if rejected, this throws, detail pane renders error feedback, and state remains unchanged
    const savedResult = await updateActivityTaskStatus(currentWorkspace?.id, taskId, newStatus);
    const confirmedStatus = (savedResult?.status as 'todo' | 'in_progress' | 'blocked' | 'done') || newStatus;

    // Apply saved result only after confirmed success, and update downstream dependent tasks
    setActivities((prev) => {
      const target = prev.find((act) => act.meta?.taskId === taskId);
      const prevStatus = target?.meta?.taskStatus;

      return prev.map((act) => {
        if (act.meta?.taskId === taskId) {
          return {
            ...act,
            meta: {
              ...act.meta,
              taskStatus: confirmedStatus,
            },
          };
        }
        // Auto-unblock downstream tasks if completed
        if (confirmedStatus === 'done' && act.meta?.blockedBy === taskId && act.meta?.taskStatus === 'blocked') {
          return {
            ...act,
            meta: {
              ...act.meta,
              taskStatus: 'todo',
            },
          };
        }
        // Re-block downstream tasks if previously done task was moved back
        if (prevStatus === 'done' && confirmedStatus !== 'done' && act.meta?.blockedBy === taskId) {
          return {
            ...act,
            meta: {
              ...act.meta,
              taskStatus: 'blocked',
            },
          };
        }
        return act;
      });
    });
  };

  // Filter activities by tab, unread status, and search query
  const filteredActivities = useMemo(() => {
    return activities.filter((item) => {
      // Tab filter
      if (activeTab === 'mention') {
        if (item.type !== 'mention' && !item.meta?.isMention) return false;
      } else if (activeTab === 'chat') {
        // DMs tab: strictly DMs
        if (item.type !== 'chat') return false;
      } else if (activeTab === 'thread') {
        // Threads tab: replies
        if (item.type !== 'thread' && !item.meta?.parentId) return false;
      } else if (activeTab === 'meeting') {
        if (item.type !== 'meeting') return false;
      } else if (activeTab === 'deadline') {
        if (item.type !== 'deadline') return false;
      }

      // Unread filter
      if (unreadOnly && item.isRead) return false;

      // Search query
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        const matchesContent = item.content.toLowerCase().includes(q);
        const matchesActor = item.actor.name.toLowerCase().includes(q);
        const matchesContext = item.sourceContext.label.toLowerCase().includes(q);
        const matchesTitle = item.title.toLowerCase().includes(q);
        if (!matchesContent && !matchesActor && !matchesContext && !matchesTitle) {
          return false;
        }
      }

      return true;
    });
  }, [activities, activeTab, unreadOnly, searchQuery]);

  // Group activities chronologically
  const groupedActivities = useMemo(() => {
    const groups: { [group: string]: ActivityItem[] } = {};
    for (const act of filteredActivities) {
      const g = act.dateGroup || 'Earlier';
      if (!groups[g]) groups[g] = [];
      groups[g].push(act);
    }
    return groups;
  }, [filteredActivities]);

  const selectedActivity = useMemo(() => {
    return activities.find((a) => a.id === selectedActivityId) || null;
  }, [activities, selectedActivityId]);

  const unreadCount = useMemo(() => {
    return activities.filter((a) => !a.isRead).length;
  }, [activities]);

  return (
    <div
      ref={splitContainerRef}
      className="flex h-[calc(100dvh-60px)] w-full overflow-hidden"
      style={{
        backgroundColor: 'var(--dashboard-canvas, #17151a)',
        color: 'var(--dashboard-ink, #f4eef3)',
      }}
    >
      {/* Left Column: Activity Feed List */}
      <aside
        className={`${
          mobileDetailOpen ? 'hidden' : 'flex'
        } w-full flex-col md:flex md:w-[var(--activity-feed-width)] shrink-0`}
        style={
          {
            '--activity-feed-width': `${feedWidth}px`,
            backgroundColor: 'var(--dashboard-paper, #211e24)',
          } as CSSProperties
        }
      >
        {/* Demo banner indicator if in demo mode */}
        {isDemoMode && (
          <div className="flex items-center justify-between px-4 py-1.5 bg-amber-500/10 border-b border-amber-500/20 text-[11px] text-amber-300">
            <span>Viewing sample demo feed</span>
            <button
              type="button"
              onClick={() => setIsDemoMode(false)}
              className="underline hover:text-white"
            >
              Switch to live workspace
            </button>
          </div>
        )}

        {/* Top Header with Activity title */}
        <div
          className="px-4 pt-4 pb-2.5 space-y-3"
          style={{
            borderBottom: '1px solid var(--dashboard-line, #3c333e)',
            backgroundColor: 'var(--dashboard-subtle, #2b252e)',
          }}
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <h1 className="text-xl font-bold tracking-tight" style={{ color: 'var(--dashboard-ink, #f4eef3)' }}>
                Activity
              </h1>
              {unreadCount > 0 && (
                <span className="flex size-5 items-center justify-center rounded-full bg-indigo-600 text-[11px] font-bold text-white shadow-sm">
                  {unreadCount}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => loadActivities(true)}
                className="rounded p-1.5 transition-colors"
                style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
                title="Refresh Activity"
              >
                <RefreshCw className={`size-3.5 ${isRefreshing ? 'animate-spin' : ''}`} />
              </button>
              <button
                type="button"
                onClick={handleMarkAllAsRead}
                className="flex items-center gap-1 rounded px-2 py-1 text-xs transition-colors"
                style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
                title="Mark all as read"
              >
                <CheckCheck className="size-3.5" />
                <span className="hidden sm:inline text-[11px]">Mark all read</span>
              </button>
            </div>
          </div>

          {/* Filter Pills matching Slack design */}
          <div className="flex items-center gap-1 overflow-x-auto pb-1 text-xs scrollbar-none">
            {(
              [
                { id: 'all', label: 'All' },
                { id: 'mention', label: '@ Mentions' },
                { id: 'chat', label: 'DMs' },
                { id: 'meeting', label: 'Meetings' },
                { id: 'deadline', label: 'Deadlines' },
                { id: 'thread', label: 'Threads' },
              ] as const
            ).map((tab) => {
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className="rounded-full px-3 py-1 font-medium transition-colors shrink-0"
                  style={{
                    backgroundColor: isActive
                      ? 'var(--dashboard-accent-soft, rgba(255, 255, 255, 0.12))'
                      : 'transparent',
                    color: isActive
                      ? 'var(--dashboard-accent, #e2b3d5)'
                      : 'var(--dashboard-copy, #d4c8d3)',
                  }}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>

          {/* Subfilter Bar: Unreads dropdown & Search */}
          <div className="flex items-center gap-2 pt-1">
            {/* Unreads Dropdown Toggle */}
            <button
              type="button"
              onClick={() => setUnreadOnly(!unreadOnly)}
              className="flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-colors"
              style={{
                border: '1px solid var(--dashboard-line, #3c333e)',
                backgroundColor: unreadOnly
                  ? 'var(--dashboard-accent-soft, rgba(226, 179, 213, 0.15))'
                  : 'var(--dashboard-inset, #28222a)',
                color: unreadOnly
                  ? 'var(--dashboard-accent, #e2b3d5)'
                  : 'var(--dashboard-copy, #d4c8d3)',
              }}
            >
              <span>{unreadOnly ? 'Unreads only' : 'All activity'}</span>
              <ChevronDown className="size-3" style={{ color: 'var(--dashboard-muted, #b4a6b3)' }} />
            </button>

            {/* Search Input */}
            <div className="relative flex-1">
              <Search
                className="absolute left-2.5 top-1/2 -translate-y-1/2 size-3.5"
                style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
              />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search updates..."
                className="w-full rounded-md py-1 pl-8 pr-2.5 text-xs focus:outline-none"
                style={{
                  border: '1px solid var(--dashboard-line, #3c333e)',
                  backgroundColor: 'var(--dashboard-inset, #28222a)',
                  color: 'var(--dashboard-ink, #f4eef3)',
                }}
              />
            </div>
          </div>
        </div>

        {/* Scrollable Feed List */}
        <div className="flex-1 overflow-y-auto">
          {isLoading ? (
            <div
              className="flex h-40 items-center justify-center text-xs"
              style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
            >
              <RefreshCw className="mr-2 size-4 animate-spin text-indigo-400" />
              Loading updates...
            </div>
          ) : loadError ? (
            <div className="p-4 m-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs space-y-2">
              <div className="flex items-center gap-2 font-semibold">
                <AlertCircle className="size-4 text-rose-400" />
                <span>Unable to load workspace activity</span>
              </div>
              <p className="text-[11px] opacity-90">{loadError}</p>
              <button
                type="button"
                onClick={() => loadActivities(true)}
                className="inline-flex items-center gap-1.5 rounded px-2.5 py-1 bg-rose-600 text-white hover:bg-rose-500 transition-colors font-medium text-[11px]"
              >
                <RefreshCw className="size-3" />
                Retry
              </button>
            </div>
          ) : filteredActivities.length === 0 ? (
            <div
              className="flex h-56 flex-col items-center justify-center p-6 text-center"
              style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
            >
              <Sparkles className="size-7 opacity-60" />
              <p
                className="mt-2.5 text-xs font-semibold"
                style={{ color: 'var(--dashboard-copy, #d4c8d3)' }}
              >
                No activity yet in this workspace
              </p>
              <p className="mt-1 text-[11px] max-w-xs opacity-75">
                Updates from team conversations, scheduled meetings, and upcoming deadlines will appear here.
              </p>
              {!isDemoMode && (
                <button
                  type="button"
                  onClick={() => setIsDemoMode(true)}
                  className="mt-3.5 inline-flex items-center gap-1 text-[11px] font-medium text-sky-400 hover:text-sky-300 underline underline-offset-2"
                >
                  Explore sample preview feed
                </button>
              )}
            </div>
          ) : (
            Object.entries(groupedActivities).map(([dateGroup, items]) => (
              <div key={dateGroup}>
                {/* Date Divider Header */}
                <div
                  className="sticky top-0 z-10 px-4 py-1.5 text-[11px] font-semibold tracking-wider backdrop-blur-md"
                  style={{
                    backgroundColor: 'var(--dashboard-subtle, #2b252e)',
                    borderBottom: '1px solid var(--dashboard-line, #3c333e)',
                    color: 'var(--dashboard-muted, #b4a6b3)',
                  }}
                >
                  {dateGroup}
                </div>

                {/* Items in this group */}
                <div>
                  {items.map((item) => (
                    <ActivityFeedItem
                      key={item.id}
                      item={item}
                      isSelected={selectedActivityId === item.id}
                      onSelect={handleSelectActivity}
                    />
                  ))}
                </div>
              </div>
            ))
          )}
        </div>
      </aside>

      {/* Resizable Divider */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize activity feed and detail panes"
        aria-valuemin={MIN_ACTIVITY_LIST_WIDTH}
        aria-valuemax={MAX_ACTIVITY_LIST_WIDTH}
        aria-valuenow={feedWidth}
        tabIndex={0}
        onPointerDown={handleResizeStart}
        onDoubleClick={() => updateFeedWidth(DEFAULT_ACTIVITY_LIST_WIDTH)}
        onKeyDown={handleResizeKeyDown}
        title="Drag to resize pane (double-click to reset)"
        className="group relative hidden md:flex w-1.5 -mx-[2px] shrink-0 cursor-col-resize items-center justify-center z-20 focus:outline-none"
      >
        <div
          className={`h-full w-px transition-colors ${
            isResizing
              ? 'bg-indigo-400'
              : 'bg-[var(--dashboard-line,#3c333e)] group-hover:bg-indigo-400/70 group-focus-visible:bg-indigo-400'
          }`}
        />
        <div
          className={`pointer-events-none absolute h-8 w-1 rounded-full transition-opacity ${
            isResizing
              ? 'bg-indigo-400 opacity-100'
              : 'bg-indigo-400/80 opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100'
          }`}
        />
      </div>

      {/* Right Column: Activity Details / Preview Pane */}
      <main
        className={`${
          mobileDetailOpen ? 'flex' : 'hidden'
        } flex-1 min-w-0 flex-col overflow-hidden md:flex`}
      >
        <ActivityDetailPane
          activity={selectedActivity}
          onSendMessage={handleSendMessage}
          onUpdateTaskStatus={handleUpdateTaskStatus}
          onBackMobile={() => setMobileDetailOpen(false)}
        />
      </main>
    </div>
  );
}
