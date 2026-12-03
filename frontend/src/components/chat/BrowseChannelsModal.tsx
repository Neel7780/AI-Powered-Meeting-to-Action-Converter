import { useState, useEffect, useCallback, useRef } from 'react';
import {
  Hash,
  Search,
  X,
  Users,
  Check,
  Loader2,
  Compass,
  Plus,
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  LogOut,
  Menu,
  RefreshCw,
} from 'lucide-react';

import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import { extractErrorMessage } from '../../utils/chatHelpers';
import type { ChannelDiscoveryItem } from '../../types/chat';
import ChatModalShell from './ChatModalShell';

interface BrowseChannelsViewProps {
  isOpen: boolean;
  onClose: () => void;
  onCreateChannel?: () => void;
  onOpenSidebar?: () => void;
  variant?: 'panel' | 'modal';
}

export function BrowseChannelsView({
  isOpen,
  onClose,
  onCreateChannel,
  onOpenSidebar,
  variant = 'panel',
}: BrowseChannelsViewProps) {
  const { currentWorkspace } = useWorkspace();
  const {
    discoverPublicChannels,
    joinPublicChannel,
    leaveChannel,
    setActiveConversationId,
  } = useChat();

  const [query, setQuery] = useState('');
  const [channels, setChannels] = useState<ChannelDiscoveryItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [joiningId, setJoiningId] = useState<string | null>(null);
  const [leavingId, setLeavingId] = useState<string | null>(null);
  const [recentlyJoined, setRecentlyJoined] = useState<{ id: string; name: string } | null>(null);
  const searchReqGenRef = useRef(0);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  const fetchChannels = useCallback(
    async (searchQuery: string, workspaceId?: string) => {
      const gen = ++searchReqGenRef.current;
      setLoading(true);
      setError(null);
      try {
        const results = await discoverPublicChannels(searchQuery.trim() || undefined);
        if (searchReqGenRef.current !== gen || currentWorkspace?.id !== workspaceId) {
          return;
        }
        setChannels(results);
      } catch (err: unknown) {
        if (searchReqGenRef.current !== gen || currentWorkspace?.id !== workspaceId) {
          return;
        }
        setError(extractErrorMessage(err, 'Failed to search public channels'));
      } finally {
        if (searchReqGenRef.current === gen && currentWorkspace?.id === workspaceId) {
          setLoading(false);
        }
      }
    },
    [discoverPublicChannels, currentWorkspace?.id]
  );

  useEffect(() => {
    searchReqGenRef.current += 1;
    if (!isOpen) {
      setQuery('');
      setChannels([]);
      setError(null);
      setLoading(false);
      setJoiningId(null);
      setLeavingId(null);
      setRecentlyJoined(null);
      return;
    }

    const wsId = currentWorkspace?.id;
    const timer = setTimeout(() => {
      void fetchChannels(query, wsId);
    }, 180);

    return () => {
      clearTimeout(timer);
      searchReqGenRef.current += 1;
    };
  }, [isOpen, query, currentWorkspace?.id, fetchChannels]);

  useEffect(() => {
    if (!isOpen || variant !== 'panel') return;
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onCloseRef.current();
      }
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [isOpen, variant]);

  const handleOpenChannel = (channelId: string) => {
    setActiveConversationId(channelId);
    onClose();
  };

  const handleJoin = async (channel: ChannelDiscoveryItem) => {
    if (channel.is_member) {
      handleOpenChannel(channel.id);
      return;
    }

    setJoiningId(channel.id);
    setError(null);
    try {
      await joinPublicChannel(channel.id);
      setChannels((prev) =>
        prev.map((c) =>
          c.id === channel.id
            ? { ...c, is_member: true, member_count: c.member_count + 1 }
            : c
        )
      );
      setRecentlyJoined({ id: channel.id, name: channel.name || 'channel' });
    } catch (err: unknown) {
      setError(extractErrorMessage(err, 'Failed to join channel'));
    } finally {
      setJoiningId(null);
    }
  };

  const handleLeave = async (channel: ChannelDiscoveryItem) => {
    if (!channel.is_member || channel.name === 'general') return;

    setLeavingId(channel.id);
    setError(null);
    try {
      await leaveChannel(channel.id);
      setChannels((prev) =>
        prev.map((c) =>
          c.id === channel.id
            ? { ...c, is_member: false, member_count: Math.max(0, c.member_count - 1) }
            : c
        )
      );
      setRecentlyJoined((prev) => (prev?.id === channel.id ? null : prev));
    } catch (err: unknown) {
      setError(extractErrorMessage(err, 'Failed to leave channel'));
    } finally {
      setLeavingId(null);
    }
  };

  if (!isOpen) return null;

  return (
    <section
      aria-label="Browse public channels"
      className="chat-stage flex h-full min-h-0 flex-1 flex-col overflow-hidden"
    >
      {/* Header */}
      <div className="chat-header flex h-14 shrink-0 items-center justify-between gap-3 border-b px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          {variant === 'panel' && onOpenSidebar && (
            <button
              type="button"
              onClick={onOpenSidebar}
              className="chat-icon-btn rounded-md border p-1.5 lg:hidden"
              aria-label="Open channels menu"
            >
              <Menu className="size-4" />
            </button>
          )}
          <div className="chat-icon-box flex size-8 shrink-0 items-center justify-center rounded-lg border">
            <Compass className="size-4" />
          </div>
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-white">Browse Channels</h2>
            <p className="hidden truncate text-xs text-neutral-400 sm:block">
              Discover, join, or leave public channels in {currentWorkspace?.name || 'this workspace'}
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {onCreateChannel && (
            <button
              type="button"
              onClick={() => {
                onClose();
                onCreateChannel();
              }}
              className="inline-flex items-center justify-center gap-1.5 rounded-md bg-white px-3 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200"
            >
              <Plus className="size-3.5" />
              <span className="hidden sm:inline">Create Channel</span>
            </button>
          )}

          <button
            type="button"
            onClick={onClose}
            className="chat-secondary-btn inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs font-medium"
            aria-label="Close channel browser"
          >
            {variant === 'panel' ? (
              <>
                <ArrowLeft className="size-3.5" />
                <span className="hidden sm:inline">Back to chat</span>
              </>
            ) : (
              <X className="size-4" />
            )}
          </button>
        </div>
      </div>

      {/* Search Bar */}
      <div className="chat-toolbar flex flex-col gap-2.5 border-b px-4 py-3 sm:flex-row sm:items-center sm:px-6">
        <div className="chat-input-shell flex flex-1 items-center rounded-md border px-3 py-2">
          <Search className="size-4 shrink-0 text-neutral-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by channel name or description..."
            aria-label="Search public channels"
            className="ml-2 w-full bg-transparent text-xs text-white placeholder-neutral-500 outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              className="text-xs text-neutral-400 hover:text-white"
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {/* Recently Joined Quick-Open Banner */}
      {recentlyJoined && (
        <div className="mx-4 mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-200 sm:mx-6">
          <span className="flex items-center gap-2 font-medium">
            <Check className="size-4 shrink-0 text-emerald-400" />
            Joined #{recentlyJoined.name}
          </span>
          <button
            type="button"
            onClick={() => handleOpenChannel(recentlyJoined.id)}
            className="inline-flex items-center gap-1 rounded-md bg-white px-3 py-1 text-[11px] font-semibold text-black transition-colors hover:bg-neutral-200"
          >
            <span>Open channel</span>
            <ArrowRight className="size-3" />
          </button>
        </div>
      )}

      {/* Error banner */}
      {error && (
        <div className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300 sm:mx-6">
          <div className="flex min-w-0 items-center gap-2">
            <AlertCircle className="size-4 shrink-0 text-red-400" />
            <span className="truncate">{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void fetchChannels(query, currentWorkspace?.id)}
            className="inline-flex shrink-0 items-center gap-1 font-semibold text-white underline"
          >
            <RefreshCw className="size-3" />
            Retry
          </button>
        </div>
      )}

      {/* Channel List */}
      <div className="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
        <div className="mx-auto max-w-4xl space-y-2.5">
          {loading && channels.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-16 text-neutral-400">
              <Loader2 className="size-6 animate-spin text-neutral-300" />
              <p className="mt-2 font-mono text-[11px] uppercase tracking-wider text-neutral-500">
                Finding public channels
              </p>
            </div>
          ) : channels.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-16 text-center">
              <div className="chat-icon-box mb-3 flex size-11 items-center justify-center rounded-lg border text-neutral-500">
                <Hash className="size-5" />
              </div>
              <p className="text-sm font-semibold text-white">No public channels found</p>
              <p className="mt-1 max-w-sm text-xs text-neutral-400">
                {query
                  ? `No public channels matched "${query}". Try another query or create a new channel.`
                  : 'There are no public channels in this workspace yet.'}
              </p>
            </div>
          ) : (
            channels.map((chan) => {
              const isJoining = joiningId === chan.id;
              const isLeaving = leavingId === chan.id;
              const canLeave = chan.is_member && chan.name !== 'general';
              return (
                <div
                  key={chan.id}
                  className="chat-card chat-card-hover flex flex-col justify-between gap-3 rounded-lg border p-3.5 transition-colors sm:flex-row sm:items-center sm:gap-4"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="chat-icon-box flex size-7 shrink-0 items-center justify-center rounded-md border text-neutral-300">
                        <Hash className="size-3.5" />
                      </div>
                      <span className="truncate text-sm font-semibold text-white">
                        {chan.name}
                      </span>
                      <span className="chat-pill inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] text-neutral-400">
                        <Users className="size-3 text-neutral-500" />
                        {chan.member_count} {chan.member_count === 1 ? 'member' : 'members'}
                      </span>
                      {chan.is_member && (
                        <span className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                          <Check className="size-2.5" />
                          Joined
                        </span>
                      )}
                    </div>

                    {(chan.topic || chan.description) && (
                      <p className="mt-1.5 line-clamp-2 text-xs text-neutral-400">
                        {chan.topic || chan.description}
                      </p>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-2">
                    {chan.is_member ? (
                      <>
                        <button
                          type="button"
                          onClick={() => handleOpenChannel(chan.id)}
                          className="inline-flex items-center gap-1.5 rounded-md bg-white px-3 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200"
                        >
                          <span>Open</span>
                          <ArrowRight className="size-3" />
                        </button>
                        {canLeave && (
                          <button
                            type="button"
                            disabled={isLeaving}
                            onClick={() => void handleLeave(chan)}
                            className="chat-secondary-btn inline-flex items-center gap-1 rounded-md border px-2.5 py-1.5 text-xs font-medium disabled:opacity-50"
                          >
                            {isLeaving ? (
                              <Loader2 className="size-3.5 animate-spin" />
                            ) : (
                              <LogOut className="size-3.5" />
                            )}
                            <span>{isLeaving ? 'Leaving...' : 'Leave'}</span>
                          </button>
                        )}
                      </>
                    ) : (
                      <button
                        type="button"
                        disabled={isJoining}
                        onClick={() => void handleJoin(chan)}
                        className="inline-flex items-center gap-1.5 rounded-md bg-white px-3.5 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-50"
                      >
                        {isJoining ? (
                          <>
                            <Loader2 className="size-3.5 animate-spin" />
                            <span>Joining...</span>
                          </>
                        ) : (
                          <span>Join</span>
                        )}
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Footer */}
      <div className="chat-toolbar border-t px-4 py-3 text-right sm:px-6">
        <span className="font-mono text-[11px] text-neutral-500">
          {channels.length} {channels.length === 1 ? 'channel' : 'channels'} available
        </span>
      </div>
    </section>
  );
}

interface BrowseChannelsModalProps {
  isOpen: boolean;
  onClose: () => void;
  onCreateChannel?: () => void;
}

export default function BrowseChannelsModal({
  isOpen,
  onClose,
  onCreateChannel,
}: BrowseChannelsModalProps) {
  return (
    <ChatModalShell
      isOpen={isOpen}
      onClose={onClose}
      ariaLabel="Browse channels"
      maxWidthClass="max-w-2xl"
      containerClassName="flex h-[88vh] max-h-[640px] flex-col sm:h-[85vh]"
    >
      <BrowseChannelsView
        isOpen={isOpen}
        onClose={onClose}
        onCreateChannel={onCreateChannel}
        variant="modal"
      />
    </ChatModalShell>
  );
}
