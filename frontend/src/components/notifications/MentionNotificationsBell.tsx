import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AtSign, Bell, CheckCheck, Loader2, RefreshCw } from 'lucide-react';
import type { RealtimeChannel } from '@supabase/supabase-js';

import { useAuth } from '../../context/AuthContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import { supabase } from '../../lib/supabase';
import {
  fetchMentionNotifications,
  markAllMentionNotificationsRead,
  markMentionNotificationRead,
} from '../../services/chatService';
import type { PersistentMentionNotification } from '../../types/workspaceChat';
import { mergeUniqueMentionNotification } from '../../utils/chatHelpers';

function formatRelativeTime(isoString: string): string {
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) return '';
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return 'just now';
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
  return new Date(ts).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

/**
 * Global Navbar bell displaying persistent & real-time workspace @mention notifications.
 */
export default function MentionNotificationsBell() {
  const { user } = useAuth();
  const { currentWorkspace } = useWorkspace();
  const navigate = useNavigate();

  const [isOpen, setIsOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notifications, setNotifications] = useState<PersistentMentionNotification[]>([]);
  const reqGenRef = useRef(0);
  const containerRef = useRef<HTMLDivElement>(null);

  const loadNotifications = useCallback(async (wsId?: string, userId?: string) => {
    const gen = ++reqGenRef.current;
    if (!wsId || !userId) {
      setNotifications([]);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const list = await fetchMentionNotifications(wsId);
      if (reqGenRef.current !== gen) return;
      setNotifications(list);
    } catch (err: unknown) {
      if (reqGenRef.current !== gen) return;
      setError(err instanceof Error ? err.message : 'Failed to load mention notifications.');
    } finally {
      if (reqGenRef.current === gen) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    reqGenRef.current += 1;
    setNotifications([]);
    setIsOpen(false);
    void loadNotifications(currentWorkspace?.id, user?.id);
  }, [currentWorkspace?.id, user?.id, loadNotifications]);

  // Real-time persistent notifications subscription
  useEffect(() => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    if (!wsId || !userId) return;

    let cancelled = false;
    let channel: RealtimeChannel | null = null;

    const subscribeNotifications = async () => {
      try {
        await supabase.realtime.setAuth();
      } catch {
        // ignore realtime auth setup errors
      }
      if (cancelled) return;

      channel = supabase
        .channel(`navbar_mentions:${userId}:${wsId}`)
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'notifications',
            filter: `user_id=eq.${userId}`,
          },
          (payload) => {
            if (cancelled) return;
            const row = payload.new as {
              id?: string;
              user_id?: string;
              workspace_id?: string | null;
              conversation_id?: string | null;
              message_id?: string | null;
              sender_id?: string | null;
              event_type?: string;
              title?: string | null;
              body?: string | null;
              read_at?: string | null;
              created_at?: string;
            };
            if (!row?.id || row.event_type !== 'chat_mention') return;
            if (row.workspace_id && row.workspace_id !== wsId) return;

            const item: PersistentMentionNotification = {
              id: row.id,
              user_id: userId,
              workspace_id: row.workspace_id || wsId,
              conversation_id: row.conversation_id || null,
              message_id: row.message_id || null,
              sender_id: row.sender_id || null,
              event_type: 'chat_mention',
              title: row.title || 'You were mentioned in chat',
              body: row.body || '',
              is_read: Boolean(row.read_at),
              read_at: row.read_at || null,
              created_at: row.created_at || new Date().toISOString(),
            };
            setNotifications((prev) => mergeUniqueMentionNotification(prev, item));
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'UPDATE',
            schema: 'public',
            table: 'notifications',
            filter: `user_id=eq.${userId}`,
          },
          (payload) => {
            if (cancelled) return;
            const row = payload.new as { id?: string; event_type?: string; read_at?: string | null };
            if (!row?.id || row.event_type !== 'chat_mention') return;
            setNotifications((prev) =>
              prev.map((n) =>
                n.id === row.id
                  ? { ...n, is_read: Boolean(row.read_at), read_at: row.read_at || null }
                  : n
              )
            );
          }
        )
        .subscribe();
    };

    void subscribeNotifications();

    return () => {
      cancelled = true;
      channel?.unsubscribe();
    };
  }, [currentWorkspace?.id, user?.id]);

  // Outside click / Escape dismissal
  useEffect(() => {
    if (!isOpen) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setIsOpen(false);
      }
    };
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setIsOpen(false);
    };
    document.addEventListener('mousedown', handlePointerDown);
    window.addEventListener('keydown', handleKey);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      window.removeEventListener('keydown', handleKey);
    };
  }, [isOpen]);

  const unreadCount = useMemo(
    () => notifications.filter((n) => !n.is_read).length,
    [notifications]
  );

  if (!user || !currentWorkspace) return null;

  const handleOpenNotification = (item: PersistentMentionNotification) => {
    const nowIso = new Date().toISOString();
    setNotifications((prev) =>
      prev.map((n) => (n.id === item.id ? { ...n, is_read: true, read_at: n.read_at || nowIso } : n))
    );
    void markMentionNotificationRead(item.id).catch((err: unknown) => {
      setError(err instanceof Error ? err.message : 'Failed to mark notification as read.');
      setNotifications((prev) =>
        prev.map((n) => (n.id === item.id ? { ...n, is_read: item.is_read, read_at: item.read_at } : n))
      );
    });
    setIsOpen(false);

    if (item.conversation_id) {
      const msgQuery = item.message_id ? `?messageId=${encodeURIComponent(item.message_id)}` : '';
      navigate(`/workspace-chat/${item.conversation_id}${msgQuery}`);
    } else {
      navigate('/workspace-chat');
    }
  };

  const handleMarkAllRead = () => {
    const nowIso = new Date().toISOString();
    const prevUnreadIds = new Set(notifications.filter((n) => !n.is_read).map((n) => n.id));
    setNotifications((prev) =>
      prev.map((n) => (n.is_read ? n : { ...n, is_read: true, read_at: n.read_at || nowIso }))
    );
    void markAllMentionNotificationsRead(currentWorkspace.id).catch((err: unknown) => {
      setError(err instanceof Error ? err.message : 'Failed to mark all notifications as read.');
      setNotifications((prev) =>
        prev.map((n) => (prevUnreadIds.has(n.id) ? { ...n, is_read: false, read_at: null } : n))
      );
    });
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setIsOpen((v) => !v)}
        aria-label={`Notifications${unreadCount > 0 ? ` (${unreadCount} unread)` : ''}`}
        title="Mention notifications"
        className="relative flex size-8 items-center justify-center rounded-md border border-white/10 bg-white/[0.03] text-neutral-300 transition-colors hover:border-white/25 hover:bg-white/[0.08] hover:text-white"
      >
        <Bell className="size-4" />
        {unreadCount > 0 && (
          <span className="absolute -right-1 -top-1 flex min-w-4 items-center justify-center rounded-full bg-amber-400 px-1 py-0.2 font-mono text-[10px] font-bold leading-none text-black">
            {unreadCount > 99 ? '99+' : unreadCount}
          </span>
        )}
      </button>

      {isOpen && (
        <div
          role="region"
          aria-label="Mention notifications"
          className="absolute right-0 top-10 z-50 w-80 overflow-hidden rounded-xl border border-white/15 bg-[#0b0b0e] text-white shadow-2xl sm:w-96"
        >
          <div className="flex items-center justify-between border-b border-white/[0.08] bg-[#08080a] px-4 py-3">
            <div className="flex items-center gap-2">
              <AtSign className="size-3.5 text-amber-300" />
              <h3 className="text-xs font-semibold text-white">Mentions</h3>
              {unreadCount > 0 && (
                <span className="rounded-full bg-amber-400/20 px-1.5 py-0.5 font-mono text-[10px] font-medium text-amber-200">
                  {unreadCount} new
                </span>
              )}
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={handleMarkAllRead}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-neutral-400 transition-colors hover:text-white"
              >
                <CheckCheck className="size-3.5" />
                Mark all read
              </button>
            )}
          </div>

          {error && (
            <div className="flex items-center justify-between gap-2 border-b border-red-500/30 bg-red-500/10 px-4 py-2 text-[11px] text-red-200">
              <span className="truncate">{error}</span>
              <button
                type="button"
                onClick={() => void loadNotifications(currentWorkspace.id, user.id)}
                className="inline-flex shrink-0 items-center gap-1 font-semibold text-white underline hover:text-neutral-200"
              >
                <RefreshCw className="size-3" />
                Retry
              </button>
            </div>
          )}

          <div className="max-h-80 divide-y divide-white/[0.05] overflow-y-auto">
            {loading && notifications.length === 0 ? (
              <div className="flex items-center justify-center py-8 text-xs text-neutral-400">
                <Loader2 className="mr-2 size-4 animate-spin" />
                Loading notifications...
              </div>
            ) : notifications.length === 0 ? (
              <div className="px-4 py-10 text-center">
                <p className="text-xs font-medium text-neutral-300">No @mentions yet</p>
                <p className="mt-1 text-[11px] text-neutral-500">
                  When teammates @mention you in channels or group chats, they appear here.
                </p>
              </div>
            ) : (
              notifications.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => handleOpenNotification(item)}
                  className={`flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-white/[0.05] ${
                    !item.is_read ? 'bg-amber-500/[0.05]' : ''
                  }`}
                >
                  <div className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md border border-amber-500/30 bg-amber-500/15 text-amber-200">
                    <AtSign className="size-3.5" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-xs font-semibold leading-snug text-white">
                        {item.title}
                      </p>
                      {!item.is_read && (
                        <span
                          className="mt-1 size-2 shrink-0 rounded-full bg-amber-400"
                          title="Unread"
                        />
                      )}
                    </div>
                    {item.body && (
                      <p className="mt-1 line-clamp-2 text-[11px] text-neutral-400">
                        {item.body}
                      </p>
                    )}
                    <p className="mt-1 font-mono text-[10px] text-neutral-500">
                      {formatRelativeTime(item.created_at)}
                    </p>
                  </div>
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
