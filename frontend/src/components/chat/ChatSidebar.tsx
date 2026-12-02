import { useState } from 'react';
import {
  AlertCircle,
  Hash,
  Lock,
  Plus,
  ChevronDown,
  ChevronRight,
  RefreshCw,
  Search,
  Compass,
  BellOff,
  SquarePen,
  Users,
} from 'lucide-react';

import { useAuth } from '../../context/AuthContext';
import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import CreateChannelModal from './CreateChannelModal';
import NewDmModal from './NewDmModal';
import BrowseChannelsModal from './BrowseChannelsModal';

interface ChatSidebarProps {
  onSelectConversation?: () => void;
  onOpenSearch?: () => void;
  onOpenBrowseChannels?: () => void;
  onOpenCreateChannel?: () => void;
}

export default function ChatSidebar({ onSelectConversation, onOpenSearch, onOpenBrowseChannels, onOpenCreateChannel }: ChatSidebarProps) {
  const { user } = useAuth();
  const { currentWorkspace, currentRole } = useWorkspace();
  const {
    conversations,
    activeConversationId,
    setActiveConversationId,
    loadingConversations,
    conversationsError,
    refreshConversations,
    onlineUsers,
    unreadCounts,
    isConversationMuted,
  } = useChat();

  const [filterText, setFilterText] = useState('');
  const [showChannels, setShowChannels] = useState(true);
  const [showDms, setShowDms] = useState(true);
  const [showCreateChannelModal, setShowCreateChannelModal] = useState(false);
  const [showBrowseChannelsModal, setShowBrowseChannelsModal] = useState(false);
  const [showNewDmModal, setShowNewDmModal] = useState(false);

  const channels = conversations.filter((c) => c.type === 'channel');
  const dms = conversations.filter((c) => c.type === 'dm');

  const filteredChannels = channels.filter((c) =>
    (c.name || '').toLowerCase().includes(filterText.toLowerCase().trim())
  );

  const filteredDms = dms.filter((c) =>
    (c.name || '').toLowerCase().includes(filterText.toLowerCase().trim())
  );

  const handleSelect = (id: string) => {
    setActiveConversationId(id);
    if (onSelectConversation) onSelectConversation();
  };

  const currentUserName =
    user?.user_metadata?.display_name ||
    user?.user_metadata?.full_name ||
    user?.email?.split('@')[0] ||
    'Member';

  return (
    <aside className="flex h-full w-full flex-col border-r border-white/[0.07] bg-[#070709] text-neutral-300 lg:w-64">
      {/* Workspace Chat Header */}
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-white/[0.06] bg-[#09090c] px-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-[13px] font-semibold tracking-tight text-white">
              {currentWorkspace?.name || 'Workspace'}
            </h2>
          </div>
          <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
            {currentRole || 'member'} · {onlineUsers.size} online
          </p>
        </div>

        <button
          type="button"
          onClick={() => setShowNewDmModal(true)}
          className="inline-flex size-8 items-center justify-center rounded-md border border-white/10 bg-white/[0.03] text-neutral-300 transition-colors hover:border-white/25 hover:bg-white/[0.08] hover:text-white"
          title="New Direct Message"
          aria-label="New Direct Message"
        >
          <SquarePen className="size-3.5" />
        </button>
      </div>

      {/* Quick Search & Filter */}
      <div className="space-y-2 border-b border-white/[0.05] p-3">
        {onOpenSearch && (
          <button
            type="button"
            onClick={onOpenSearch}
            className="flex w-full items-center justify-between rounded-md border border-white/10 bg-[#0b0b0e] px-2.5 py-1.5 text-xs text-neutral-400 transition-colors hover:border-white/20 hover:bg-white/[0.04] hover:text-neutral-200"
          >
            <span className="flex items-center gap-2">
              <Search className="size-3.5 shrink-0 text-neutral-500" />
              <span>Search messages</span>
            </span>
            <kbd className="hidden rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-neutral-500 sm:inline-block">
              Ctrl K
            </kbd>
          </button>
        )}

        <div className="flex items-center rounded-md border border-white/[0.08] bg-[#0a0a0c] px-2.5 py-1.5 transition-colors focus-within:border-white/25 focus-within:ring-1 focus-within:ring-white/15">
          <Search className="size-3.5 shrink-0 text-neutral-500" />
          <input
            type="text"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="Filter channels or DMs..."
            aria-label="Filter channels or direct messages"
            className="ml-2 w-full bg-transparent text-xs text-white placeholder-neutral-500 outline-none"
          />
        </div>
      </div>

      {/* Navigation List */}
      <div className="flex-1 space-y-5 overflow-y-auto px-2.5 py-3">
        {conversationsError && (
          <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
            <div className="flex items-start gap-2">
              <AlertCircle className="mt-0.5 size-3.5 shrink-0 text-red-400" />
              <div className="min-w-0 flex-1">
                <p className="font-semibold text-white">Failed to load chats</p>
                <p className="mt-0.5 text-[11px] leading-relaxed text-red-300/90">
                  {conversationsError}
                </p>
                <button
                  type="button"
                  onClick={() => void refreshConversations()}
                  className="mt-2.5 inline-flex items-center gap-1.5 rounded-md bg-white px-2.5 py-1 text-[11px] font-semibold text-black transition-colors hover:bg-neutral-200"
                >
                  <RefreshCw className="size-3" />
                  Retry
                </button>
              </div>
            </div>
          </div>
        )}

        {loadingConversations && conversations.length === 0 ? (
          <div className="space-y-2 px-1 py-1">
            {[1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="skeleton h-7 w-full" />
            ))}
          </div>
        ) : (
          <>
            {/* Channels Section */}
            <div>
              <div className="mb-1 flex items-center justify-between px-1.5">
                <button
                  type="button"
                  onClick={() => setShowChannels((v) => !v)}
                  className="flex items-center gap-1 font-mono text-[10px] font-medium uppercase tracking-wider text-neutral-500 transition-colors hover:text-neutral-200"
                >
                  {showChannels ? (
                    <ChevronDown className="size-3" />
                  ) : (
                    <ChevronRight className="size-3" />
                  )}
                  <span>Channels ({filteredChannels.length})</span>
                </button>

                <div className="flex items-center gap-0.5">
                  <button
                    type="button"
                    onClick={onOpenBrowseChannels ?? (() => setShowBrowseChannelsModal(true))}
                    className="rounded p-1 text-neutral-500 transition-colors hover:bg-white/[0.06] hover:text-white"
                    title="Browse Public Channels"
                    aria-label="Browse Public Channels"
                  >
                    <Compass className="size-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={onOpenCreateChannel ?? (() => setShowCreateChannelModal(true))}
                    className="rounded p-1 text-neutral-500 transition-colors hover:bg-white/[0.06] hover:text-white"
                    title="Create Channel"
                    aria-label="Create Channel"
                  >
                    <Plus className="size-3.5" />
                  </button>
                </div>
              </div>

              {showChannels && (
                <div className="space-y-0.5">
                  {filteredChannels.length === 0 ? (
                    <p className="px-2.5 py-2 text-xs text-neutral-500">
                      {filterText.trim() ? 'No matching channels' : 'No channels available yet'}
                    </p>
                  ) : (
                    filteredChannels.map((channel) => {
                      const isActive = activeConversationId === channel.id;
                      const unread = unreadCounts[channel.id] || 0;
                      const isMuted = isConversationMuted(channel.id);

                      return (
                        <button
                          key={channel.id}
                          type="button"
                          onClick={() => handleSelect(channel.id)}
                          className={`group flex w-full items-center justify-between rounded-md border px-2.5 py-1.5 text-[13px] transition-colors ${
                            isActive
                              ? 'border-white/[0.12] bg-white/[0.09] font-medium text-white'
                              : unread > 0
                                ? 'border-transparent font-medium text-white hover:bg-white/[0.04]'
                                : 'border-transparent text-neutral-400 hover:bg-white/[0.04] hover:text-neutral-100'
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-2">
                            {channel.is_private ? (
                              <Lock
                                className={`size-3.5 shrink-0 ${
                                  isActive
                                    ? 'text-white'
                                    : 'text-neutral-500 group-hover:text-neutral-300'
                                }`}
                              />
                            ) : (
                              <Hash
                                className={`size-3.5 shrink-0 ${
                                  isActive
                                    ? 'text-white'
                                    : 'text-neutral-500 group-hover:text-neutral-300'
                                }`}
                              />
                            )}
                            <span className="truncate">{channel.name}</span>
                          </span>

                          <span className="flex shrink-0 items-center gap-1.5">
                            {isMuted && (
                              <BellOff className="size-3 text-neutral-500" aria-label="Muted" />
                            )}
                            {unread > 0 && !isActive && (
                              <span className="rounded-full bg-white px-1.5 py-0.2 font-mono text-[10px] font-semibold text-black">
                                {unread}
                              </span>
                            )}
                          </span>
                        </button>
                      );
                    })
                  )}

                  <button
                    type="button"
                    onClick={onOpenBrowseChannels ?? (() => setShowBrowseChannelsModal(true))}
                    className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-xs text-neutral-500 transition-colors hover:bg-white/[0.04] hover:text-neutral-200"
                  >
                    <Compass className="size-3.5 text-neutral-500" />
                    <span>Browse channels</span>
                  </button>
                </div>
              )}
            </div>

            {/* Direct Messages Section */}
            <div>
              <div className="mb-1 flex items-center justify-between px-1.5">
                <button
                  type="button"
                  onClick={() => setShowDms((v) => !v)}
                  className="flex items-center gap-1 font-mono text-[10px] font-medium uppercase tracking-wider text-neutral-500 transition-colors hover:text-neutral-200"
                >
                  {showDms ? (
                    <ChevronDown className="size-3" />
                  ) : (
                    <ChevronRight className="size-3" />
                  )}
                  <span>Direct Messages ({filteredDms.length})</span>
                </button>

                <button
                  type="button"
                  onClick={() => setShowNewDmModal(true)}
                  className="rounded p-1 text-neutral-500 transition-colors hover:bg-white/[0.06] hover:text-white"
                  title="New Direct Message"
                  aria-label="Start Direct Message"
                >
                  <Plus className="size-3.5" />
                </button>
              </div>

              {showDms && (
                <div className="space-y-0.5">
                  {filteredDms.length === 0 ? (
                    <p className="px-2.5 py-2 text-xs text-neutral-500">
                      {filterText.trim() ? 'No matching conversations' : 'No direct messages yet'}
                    </p>
                  ) : (
                    filteredDms.map((dm) => {
                      const isActive = activeConversationId === dm.id;
                      const isGroupDm = Boolean(dm.other_users && dm.other_users.length > 1);
                      const isOnline = isGroupDm
                        ? Boolean(dm.other_users?.some((u) => onlineUsers.has(u.id)))
                        : dm.other_user?.id
                          ? onlineUsers.has(dm.other_user.id)
                          : false;
                      const unread = unreadCounts[dm.id] || 0;
                      const isMuted = isConversationMuted(dm.id);

                      return (
                        <button
                          key={dm.id}
                          type="button"
                          onClick={() => handleSelect(dm.id)}
                          className={`group flex w-full items-center justify-between rounded-md border px-2.5 py-1.5 text-[13px] transition-colors ${
                            isActive
                              ? 'border-white/[0.12] bg-white/[0.09] font-medium text-white'
                              : unread > 0
                                ? 'border-transparent font-medium text-white hover:bg-white/[0.04]'
                                : 'border-transparent text-neutral-400 hover:bg-white/[0.04] hover:text-neutral-100'
                          }`}
                        >
                          <span className="flex min-w-0 items-center gap-2">
                            <span className="relative shrink-0">
                              <span
                                className={`flex size-5 items-center justify-center rounded border text-[10px] font-semibold ${
                                  isActive
                                    ? 'border-white/25 bg-white text-black'
                                    : 'border-white/10 bg-[#141418] text-neutral-200'
                                }`}
                              >
                                {isGroupDm ? (
                                  <Users className="size-3" />
                                ) : (
                                  dm.name?.charAt(0).toUpperCase() || 'U'
                                )}
                              </span>
                              {isOnline && (
                                <span
                                  className="absolute -bottom-0.5 -right-0.5 size-2 rounded-full border border-[#070709] bg-emerald-400"
                                  title="Online"
                                />
                              )}
                            </span>
                            <span className="truncate">{dm.name}</span>
                          </span>

                          <span className="flex shrink-0 items-center gap-1.5">
                            {isGroupDm && (
                              <span className="font-mono text-[10px] text-neutral-500">
                                {(dm.other_users?.length || 0) + 1}
                              </span>
                            )}
                            {isMuted && (
                              <BellOff className="size-3 text-neutral-500" aria-label="Muted" />
                            )}
                            {unread > 0 && !isActive && (
                              <span className="rounded-full bg-white px-1.5 py-0.2 font-mono text-[10px] font-semibold text-black">
                                {unread}
                              </span>
                            )}
                          </span>
                        </button>
                      );
                    })
                  )}
                </div>
              )}
            </div>
          </>
        )}
      </div>

      {/* Compact User Presence Footer */}
      <div className="flex items-center gap-2.5 border-t border-white/[0.06] bg-[#060608] px-3.5 py-2.5">
        <div className="relative shrink-0">
          <div className="flex size-7 items-center justify-center rounded-md border border-white/10 bg-[#141418] text-xs font-semibold text-white">
            {currentUserName.charAt(0).toUpperCase()}
          </div>
          <span className="absolute -bottom-0.5 -right-0.5 size-2 rounded-full border border-[#060608] bg-emerald-400" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="truncate text-xs font-medium text-white">{currentUserName}</p>
          <p className="truncate text-[10px] text-neutral-500">Active</p>
        </div>
      </div>

      {/* Modals */}
      <CreateChannelModal
        isOpen={showCreateChannelModal}
        onClose={() => setShowCreateChannelModal(false)}
      />

      <BrowseChannelsModal
        isOpen={showBrowseChannelsModal}
        onClose={() => setShowBrowseChannelsModal(false)}
        onCreateChannel={() => {
          setShowBrowseChannelsModal(false);
          setShowCreateChannelModal(true);
        }}
      />

      <NewDmModal
        isOpen={showNewDmModal}
        onClose={() => setShowNewDmModal(false)}
      />
    </aside>
  );
}
