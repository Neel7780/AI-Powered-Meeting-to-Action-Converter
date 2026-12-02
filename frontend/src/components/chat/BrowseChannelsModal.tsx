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
} from 'lucide-react';

import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import { extractErrorMessage } from '../../utils/chatHelpers';
import type { ChannelDiscoveryItem } from '../../types/chat';
import ChatModalShell from './ChatModalShell';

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
  const { currentWorkspace } = useWorkspace();
  const { discoverPublicChannels, joinPublicChannel, setActiveConversationId } = useChat();

  const [query, setQuery] = useState('');
  const [channels, setChannels] = useState<ChannelDiscoveryItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [joiningId, setJoiningId] = useState<string | null>(null);
  const searchReqGenRef = useRef(0);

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
      return;
    }

    const wsId = currentWorkspace?.id;
    const timer = setTimeout(() => {
      void fetchChannels(query, wsId);
    }, 200);

    return () => {
      clearTimeout(timer);
      searchReqGenRef.current += 1;
    };
  }, [isOpen, query, currentWorkspace?.id, fetchChannels]);

  const handleJoin = async (channel: ChannelDiscoveryItem) => {
    if (channel.is_member) {
      setActiveConversationId(channel.id);
      onClose();
      return;
    }

    setJoiningId(channel.id);
    setError(null);
    try {
      await joinPublicChannel(channel.id);
      onClose();
    } catch (err: unknown) {
      setError(extractErrorMessage(err, 'Failed to join channel'));
    } finally {
      setJoiningId(null);
    }
  };

  return (
    <ChatModalShell
      isOpen={isOpen}
      onClose={onClose}
      ariaLabel="Browse channels"
      maxWidthClass="max-w-2xl"
      containerClassName="flex h-[88vh] max-h-[640px] flex-col sm:h-[85vh]"
    >
      <>
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex size-9 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-neutral-300">
              <Compass className="size-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-white">Browse Channels</h2>
              <p className="text-xs text-neutral-400">
                Discover and join public channels in this workspace
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
            aria-label="Close modal"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* Search & Actions Bar */}
        <div className="flex flex-col gap-2.5 border-b border-white/[0.06] bg-[#08080a] px-6 py-3 sm:flex-row sm:items-center">
          <div className="flex flex-1 items-center rounded-md border border-white/10 bg-[#060608] px-3 py-2 transition-colors focus-within:border-white/30 focus-within:ring-1 focus-within:ring-white/15">
            <Search className="size-4 shrink-0 text-neutral-500" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by channel name or description..."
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

          {onCreateChannel && (
            <button
              type="button"
              onClick={() => {
                onClose();
                onCreateChannel();
              }}
              className="inline-flex items-center justify-center gap-1.5 rounded-md bg-white px-3.5 py-2 text-xs font-semibold text-black transition-colors hover:bg-neutral-200"
            >
              <Plus className="size-3.5" />
              <span>Create Channel</span>
            </button>
          )}
        </div>

        {/* Error banner */}
        {error && (
          <div className="mx-6 mt-3 flex items-center gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
            <AlertCircle className="size-4 shrink-0 text-red-400" />
            <span className="flex-1">{error}</span>
          </div>
        )}

        {/* Channel List */}
        <div className="flex-1 space-y-2 overflow-y-auto p-6">
          {loading && channels.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-16 text-neutral-400">
              <Loader2 className="size-6 animate-spin text-neutral-300" />
              <p className="mt-2 font-mono text-[11px] uppercase tracking-wider text-neutral-500">
                Finding public channels
              </p>
            </div>
          ) : channels.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-16 text-center">
              <div className="mb-3 flex size-11 items-center justify-center rounded-lg border border-white/10 bg-white/[0.03] text-neutral-500">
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
              return (
                <div
                  key={chan.id}
                  className="flex items-center justify-between gap-4 rounded-lg border border-white/[0.08] bg-[#08080a] p-3.5 transition-colors hover:border-white/20 hover:bg-[#101015]"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="flex size-7 shrink-0 items-center justify-center rounded-md border border-white/10 bg-white/[0.04] text-neutral-300">
                        <Hash className="size-3.5" />
                      </div>
                      <span className="truncate text-sm font-semibold text-white">
                        {chan.name}
                      </span>
                      <span className="inline-flex items-center gap-1 rounded border border-white/10 bg-white/[0.03] px-2 py-0.5 font-mono text-[10px] text-neutral-400">
                        <Users className="size-3 text-neutral-500" />
                        {chan.member_count} {chan.member_count === 1 ? 'member' : 'members'}
                      </span>
                    </div>

                    {(chan.topic || chan.description) && (
                      <p className="mt-1.5 line-clamp-2 text-xs text-neutral-400">
                        {chan.topic || chan.description}
                      </p>
                    )}
                  </div>

                  <div className="shrink-0">
                    {chan.is_member ? (
                      <button
                        type="button"
                        onClick={() => handleJoin(chan)}
                        className="inline-flex items-center gap-1 rounded-md border border-white/15 bg-white/[0.04] px-3 py-1.5 text-xs font-medium text-neutral-200 transition-colors hover:border-white/30 hover:bg-white/[0.08]"
                      >
                        <Check className="size-3.5 text-emerald-400" />
                        <span>Joined</span>
                      </button>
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

        {/* Footer */}
        <div className="border-t border-white/[0.06] bg-[#08080a] px-6 py-3 text-right">
          <span className="font-mono text-[11px] text-neutral-500">
            {channels.length} {channels.length === 1 ? 'channel' : 'channels'} available
          </span>
        </div>
      </>
    </ChatModalShell>
  );
}
