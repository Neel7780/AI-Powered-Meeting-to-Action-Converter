import { useState, useRef, useEffect } from 'react';
import {
  Hash,
  Lock,
  Search,
  PanelRight,
  Menu,
  X,
  User as UserIcon,
  Users,
  Pin,
  MoreHorizontal,
  BellOff,
  Bell,
  Info,
} from 'lucide-react';

import { useChat } from '../../context/ChatContext';
import { sanitizeConversationLabel } from '../../utils/chatHelpers';

interface ConversationHeaderProps {
  onToggleSidebar?: () => void;
  onToggleDetails?: () => void;
  onOpenPinned?: () => void;
  onOpenMembers?: () => void;
  isDetailsOpen?: boolean;
  onOpenSearch?: () => void;
}

export default function ConversationHeader({
  onToggleSidebar,
  onToggleDetails,
  onOpenPinned,
  onOpenMembers,
  isDetailsOpen,
  onOpenSearch,
}: ConversationHeaderProps) {
  const {
    activeConversation,
    onlineUsers,
    searchQuery,
    setSearchQuery,
    pinnedMessages,
    isConversationMuted,
    toggleMuteConversation,
    workspaceMembers,
  } = useChat();
  const [showInlineSearch, setShowInlineSearch] = useState(false);
  const [showMoreMenu, setShowMoreMenu] = useState(false);
  const [failedAvatarUrl, setFailedAvatarUrl] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setShowMoreMenu(false);
      }
    };
    if (showMoreMenu) {
      document.addEventListener('mousedown', handleOutside);
    }
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [showMoreMenu]);

  if (!activeConversation) {
    return (
      <header className="flex h-14 shrink-0 items-center border-b border-white/[0.06] bg-[#08080a]/90 px-4 backdrop-blur-md">
        {onToggleSidebar && (
          <button
            type="button"
            onClick={onToggleSidebar}
            className="mr-3 rounded-md border border-white/10 p-1.5 text-neutral-400 hover:bg-white/[0.06] hover:text-white lg:hidden"
            aria-label="Open channels menu"
          >
            <Menu className="size-4" />
          </button>
        )}
        <p className="text-sm text-neutral-500">Select a conversation</p>
      </header>
    );
  }

  const isChannel = activeConversation.type === 'channel';
  const isGroupDm = !isChannel && Boolean(activeConversation.other_users && activeConversation.other_users.length > 1);
  const isOnline = isGroupDm
    ? Boolean(activeConversation.other_users?.some((u) => onlineUsers.has(u.id)))
    : activeConversation.other_user?.id
      ? onlineUsers.has(activeConversation.other_user.id)
      : false;
  const isMuted = isConversationMuted(activeConversation.id);
  const headerDisplayName = sanitizeConversationLabel(
    activeConversation.name,
    activeConversation.type,
    isChannel ? 'channel' : isGroupDm ? 'Group Conversation' : 'Direct Message'
  );
  const dmAvatarUrl = !isChannel && !isGroupDm ? activeConversation.other_user?.avatar_url : null;
  const showDmAvatar = Boolean(dmAvatarUrl && failedAvatarUrl !== dmAvatarUrl);

  // Member summary count & avatars
  const participantAvatars = isGroupDm
    ? activeConversation.other_users || []
    : !isChannel && activeConversation.other_user
      ? [activeConversation.other_user]
      : !activeConversation.is_private
        ? workspaceMembers.slice(0, 3)
        : [];
  const memberCountLabel = isGroupDm
    ? `${(activeConversation.other_users?.length || 0) + 1}`
    : isChannel && !activeConversation.is_private && workspaceMembers.length > 0
      ? `${workspaceMembers.length}`
      : null;

  return (
    <header className="relative z-20 flex h-14 shrink-0 items-center justify-between gap-3 border-b border-white/[0.06] bg-[#08080a]/90 px-4 backdrop-blur-md">
      {/* Left: Channel/DM identity */}
      <div className="flex min-w-0 items-center gap-3">
        {onToggleSidebar && (
          <button
            type="button"
            onClick={onToggleSidebar}
            className="rounded-md border border-white/10 p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.06] hover:text-white lg:hidden"
            title="Channels & Direct Messages"
            aria-label="Channels & Direct Messages"
          >
            <Menu className="size-4" />
          </button>
        )}

        <div className="flex min-w-0 items-center gap-2.5">
          {showDmAvatar ? (
            <img
              src={dmAvatarUrl || ''}
              alt={headerDisplayName}
              className="size-8 shrink-0 rounded-md border border-white/10 object-cover"
              onError={() => setFailedAvatarUrl(dmAvatarUrl || null)}
            />
          ) : (
            <div className="flex size-8 shrink-0 items-center justify-center rounded-md border border-white/10 bg-[#111115] text-neutral-300">
              {isChannel ? (
                activeConversation.is_private ? (
                  <Lock className="size-3.5" />
                ) : (
                  <Hash className="size-3.5" />
                )
              ) : isGroupDm ? (
                <Users className="size-3.5" />
              ) : headerDisplayName !== 'Direct Message' ? (
                <span className="text-xs font-semibold text-white">
                  {headerDisplayName.charAt(0).toUpperCase()}
                </span>
              ) : (
                <UserIcon className="size-3.5" />
              )}
            </div>
          )}

          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onToggleDetails}
                className="truncate text-left text-sm font-semibold tracking-tight text-white transition-colors hover:text-neutral-300"
                title="View conversation details"
              >
                {headerDisplayName}
              </button>

              {isMuted && (
                <span
                  className="inline-flex items-center gap-1 rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-neutral-400"
                  title="Notifications muted"
                >
                  <BellOff className="size-2.5" />
                  <span className="hidden sm:inline">Muted</span>
                </span>
              )}

              {!isChannel && (
                <span className="inline-flex items-center gap-1.5 text-[11px] text-neutral-400">
                  <span
                    className={`size-1.5 rounded-full ${
                      isOnline ? 'bg-emerald-400' : 'bg-neutral-600'
                    }`}
                  />
                  <span className="hidden sm:inline">
                    {isGroupDm
                      ? `${(activeConversation.other_users?.length || 0) + 1} members`
                      : isOnline
                        ? 'Active'
                        : 'Offline'}
                  </span>
                </span>
              )}
            </div>

            {isChannel && activeConversation.topic && (
              <p className="truncate text-[11px] text-neutral-500">
                {activeConversation.topic}
              </p>
            )}
          </div>
        </div>
      </div>

      {/* Right Actions */}
      <div className="flex shrink-0 items-center gap-1.5">
        {/* Compact Avatar Stack + Member Count */}
        {isChannel && onOpenMembers && (
          <button
            type="button"
            onClick={onOpenMembers}
            className="hidden items-center gap-1.5 rounded-md border border-white/10 bg-white/[0.03] px-2 py-1 text-xs text-neutral-300 transition-colors hover:border-white/20 hover:bg-white/[0.07] hover:text-white md:inline-flex"
            title="View channel members"
          >
            {participantAvatars.length > 0 && (
              <span className="flex -space-x-1.5">
                {participantAvatars.slice(0, 3).map((m) => (
                  <span
                    key={m.id}
                    className="flex size-4 items-center justify-center rounded-full border border-[#08080a] bg-[#1a1a22] text-[9px] font-semibold text-neutral-200"
                  >
                    {(m.display_name || m.email || 'U').charAt(0).toUpperCase()}
                  </span>
                ))}
              </span>
            )}
            <Users className="size-3 text-neutral-400" />
            {memberCountLabel && <span className="font-mono text-[11px]">{memberCountLabel}</span>}
          </button>
        )}

        {/* Pinned Messages Quick Access */}
        {onOpenPinned && (
          <button
            type="button"
            onClick={onOpenPinned}
            className="inline-flex items-center gap-1 rounded-md border border-white/10 bg-white/[0.03] px-2 py-1 text-xs text-neutral-300 transition-colors hover:border-white/20 hover:bg-white/[0.07] hover:text-white"
            title="Pinned messages"
            aria-label="Pinned messages"
          >
            <Pin className={`size-3.5 ${pinnedMessages.length > 0 ? 'text-amber-400' : 'text-neutral-400'}`} />
            {pinnedMessages.length > 0 && (
              <span className="font-mono text-[11px] text-neutral-200">
                {pinnedMessages.length}
              </span>
            )}
          </button>
        )}

        {/* Inline Filter within conversation */}
        {showInlineSearch ? (
          <div className="flex items-center rounded-md border border-white/20 bg-[#0c0c10] px-2 py-1">
            <Search className="size-3.5 text-neutral-400" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter conversation..."
              className="ml-2 w-24 bg-transparent text-xs text-white placeholder-neutral-500 outline-none sm:w-36"
              autoFocus
            />
            <button
              type="button"
              onClick={() => {
                setSearchQuery('');
                setShowInlineSearch(false);
              }}
              className="text-neutral-400 hover:text-white"
              aria-label="Close inline filter"
            >
              <X className="size-3.5" />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setShowInlineSearch(true)}
            className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
            title="Filter messages in this conversation"
            aria-label="Filter messages in this conversation"
          >
            <Search className="size-4" />
          </button>
        )}

        {/* Global Search Modal Trigger */}
        {onOpenSearch && (
          <button
            type="button"
            onClick={onOpenSearch}
            className="hidden items-center gap-1.5 rounded-md border border-white/10 bg-[#0c0c10] px-2.5 py-1 text-xs text-neutral-400 transition-colors hover:border-white/25 hover:text-white sm:inline-flex"
            title="Search workspace messages (Ctrl+K)"
          >
            <span>Search</span>
            <kbd className="rounded border border-white/10 bg-white/[0.04] px-1 py-0.2 font-mono text-[10px] text-neutral-500">
              ⌘K
            </kbd>
          </button>
        )}

        {/* Details Drawer Toggle */}
        {onToggleDetails && (
          <button
            type="button"
            onClick={onToggleDetails}
            className={`rounded-md border p-1.5 transition-colors ${
              isDetailsOpen
                ? 'border-white/20 bg-white/[0.1] text-white'
                : 'border-transparent text-neutral-400 hover:bg-white/[0.07] hover:text-white'
            }`}
            title="Conversation Details"
            aria-label="Conversation Details"
          >
            <PanelRight className="size-4" />
          </button>
        )}

        {/* More Options Menu */}
        <div ref={menuRef} className="relative">
          <button
            type="button"
            onClick={() => setShowMoreMenu((v) => !v)}
            className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
            title="Conversation actions"
            aria-label="Conversation actions"
          >
            <MoreHorizontal className="size-4" />
          </button>

          {showMoreMenu && (
            <div className="absolute right-0 top-10 z-50 w-52 rounded-lg border border-white/12 bg-[#0d0d11] p-1 text-xs text-neutral-200 shadow-2xl">
              {onToggleDetails && (
                <button
                  type="button"
                  onClick={() => {
                    setShowMoreMenu(false);
                    onToggleDetails();
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left hover:bg-white/[0.07]"
                >
                  <Info className="size-3.5 text-neutral-400" />
                  <span>Conversation details</span>
                </button>
              )}
              {onOpenPinned && (
                <button
                  type="button"
                  onClick={() => {
                    setShowMoreMenu(false);
                    onOpenPinned();
                  }}
                  className="flex w-full items-center justify-between rounded-md px-2.5 py-2 text-left hover:bg-white/[0.07]"
                >
                  <span className="flex items-center gap-2">
                    <Pin className="size-3.5 text-neutral-400" />
                    <span>Pinned messages</span>
                  </span>
                  <span className="font-mono text-[10px] text-neutral-500">
                    {pinnedMessages.length}
                  </span>
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  toggleMuteConversation(activeConversation.id);
                  setShowMoreMenu(false);
                }}
                className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left hover:bg-white/[0.07]"
              >
                {isMuted ? (
                  <>
                    <Bell className="size-3.5 text-neutral-400" />
                    <span>Unmute notifications</span>
                  </>
                ) : (
                  <>
                    <BellOff className="size-3.5 text-neutral-400" />
                    <span>Mute notifications</span>
                  </>
                )}
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
