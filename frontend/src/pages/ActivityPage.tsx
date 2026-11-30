import { useState, useEffect, useMemo } from 'react';
import {
  CheckCheck,
  ChevronDown,
  RefreshCw,
  Search,
  Sparkles,
} from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import { useAuth } from '../context/AuthContext';
import type { ActivityItem, ActivityTabFilter } from '../types/activity';
import {
  fetchWorkspaceActivities,
  markActivityAsRead,
  markAllActivitiesAsRead,
  updateActivityTaskStatus,
} from '../services/activityService';
import { ActivityFeedItem } from '../components/activity/ActivityFeedItem';
import { ActivityDetailPane } from '../components/activity/ActivityDetailPane';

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
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);

  // Load activities on mount and whenever currentWorkspace changes
  const loadActivities = async (refresh = false) => {
    if (refresh) setIsRefreshing(true);
    else setIsLoading(true);

    try {
      const data = await fetchWorkspaceActivities(currentWorkspace?.id);
      setActivities(data);
      // Auto-select first item if none selected or if invalid
      if (!selectedActivityId && data.length > 0) {
        setSelectedActivityId(data[0].id);
      }
    } catch (err) {
      console.error('[ActivityPage] Failed to load activities:', err);
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  };

  useEffect(() => {
    loadActivities();
  }, [currentWorkspace?.id]);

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

  // Handle reply sending
  const handleSendMessage = (text: string) => {
    if (!selectedActivityId) return;

    const senderName = user?.user_metadata?.display_name || user?.user_metadata?.full_name || 'You';
    const newMsg = {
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
        if (act.id === selectedActivityId) {
          const thread = act.meta?.messagesThread ? [...act.meta.messagesThread, newMsg] : [newMsg];
          return {
            ...act,
            repliesCount: (act.repliesCount || 0) + 1,
            meta: {
              ...act.meta,
              messagesThread: thread,
            },
          };
        }
        return act;
      })
    );
  };

  // Handle task status update
  const handleUpdateTaskStatus = async (
    taskId: string,
    newStatus: 'todo' | 'in_progress' | 'blocked' | 'done'
  ) => {
    await updateActivityTaskStatus(taskId, newStatus);
    setActivities((prev) =>
      prev.map((act) => {
        if (act.meta?.taskId === taskId) {
          return {
            ...act,
            meta: {
              ...act.meta,
              taskStatus: newStatus,
            },
          };
        }
        return act;
      })
    );
  };

  // Filter activities by tab, unread status, and search query
  const filteredActivities = useMemo(() => {
    return activities.filter((item) => {
      // Tab filter
      if (activeTab === 'mention' && item.type !== 'mention') return false;
      if (activeTab === 'chat' && item.type !== 'chat') return false;
      if (activeTab === 'meeting' && item.type !== 'meeting') return false;
      if (activeTab === 'deadline' && item.type !== 'deadline') return false;
      if (activeTab === 'thread' && item.type !== 'thread') return false;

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
        } w-full flex-col md:flex md:w-[380px] lg:w-[420px] shrink-0`}
        style={{
          backgroundColor: 'var(--dashboard-paper, #211e24)',
          borderRight: '1px solid var(--dashboard-line, #3c333e)',
        }}
      >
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
          ) : filteredActivities.length === 0 ? (
            <div
              className="flex h-48 flex-col items-center justify-center p-6 text-center"
              style={{ color: 'var(--dashboard-muted, #b4a6b3)' }}
            >
              <Sparkles className="size-6 opacity-60" />
              <p
                className="mt-2 text-xs font-medium"
                style={{ color: 'var(--dashboard-copy, #d4c8d3)' }}
              >
                No activity found
              </p>
              <p className="mt-1 text-[11px] opacity-75">
                {unreadOnly
                  ? 'You are all caught up on unread updates!'
                  : 'No updates match the selected filters.'}
              </p>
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

      {/* Right Column: Activity Details / Preview Pane */}
      <main
        className={`${
          mobileDetailOpen ? 'flex' : 'hidden'
        } flex-1 flex-col overflow-hidden md:flex`}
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
