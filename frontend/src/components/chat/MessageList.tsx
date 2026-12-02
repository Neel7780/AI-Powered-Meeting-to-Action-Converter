import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowDown,
  Compass,
  Hash,
  Loader2,
  Menu,
  MessageSquare,
  Plus,
  RefreshCw,
  User as UserIcon,
} from 'lucide-react';

import type { WorkspaceMessage } from '../../types/workspaceChat';
import { useChat } from '../../context/ChatContext';
import { sanitizeConversationLabel } from '../../utils/chatHelpers';
import MessageItem from './MessageItem';

interface MessageListProps {
  onReply: (message: WorkspaceMessage) => void;
  onOpenSidebar?: () => void;
  onOpenBrowseChannels?: () => void;
  onOpenNewDm?: () => void;
}

function getDateLabel(isoString: string): string {
  const d = new Date(isoString);
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);

  if (d.toDateString() === today.toDateString()) return 'Today';
  if (d.toDateString() === yesterday.toDateString()) return 'Yesterday';
  return d.toLocaleDateString(undefined, {
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  });
}

export default function MessageList({
  onReply,
  onOpenSidebar,
  onOpenBrowseChannels,
  onOpenNewDm,
}: MessageListProps) {
  const {
    messages,
    loadingConversations,
    loadingMessages,
    loadingOlderMessages,
    hasMoreMessages,
    conversationsError,
    messagesError,
    loadOlderMessages,
    retryLoadMessages,
    refreshConversations,
    activeConversation,
    typingUsers,
    searchQuery,
    highlightedMessageId,
  } = useChat();

  const containerRef = useRef<HTMLDivElement>(null);
  const lastMessageIdRef = useRef<string | null>(null);
  const scrollLoadAttemptsRef = useRef<Record<string, number>>({});
  const [showScrollBottom, setShowScrollBottom] = useState(false);

  const scrollToBottom = (smooth = true) => {
    if (containerRef.current) {
      containerRef.current.scrollTo({
        top: containerRef.current.scrollHeight,
        behavior: smooth ? 'smooth' : 'auto',
      });
    }
  };

  useEffect(() => {
    lastMessageIdRef.current = null;
    scrollToBottom(false);
  }, [activeConversation?.id]);

  // Only scroll to bottom when a NEW message arrives at the end (not when prepending older history)
  const latestMessageId = messages.length > 0 ? messages[messages.length - 1].id : null;
  useEffect(() => {
    if (!latestMessageId) return;
    const prevLatestId = lastMessageIdRef.current;
    lastMessageIdRef.current = latestMessageId;

    if (!containerRef.current) return;
    if (prevLatestId === null) {
      scrollToBottom(false);
      return;
    }
    if (prevLatestId !== latestMessageId) {
      const { scrollTop, scrollHeight, clientHeight } = containerRef.current;
      const isNearBottom = scrollHeight - scrollTop - clientHeight < 180;
      if (isNearBottom) {
        scrollToBottom(true);
      }
    }
  }, [latestMessageId]);

  // Scroll smoothly to highlighted mention message (loading older history if needed)
  useEffect(() => {
    if (!highlightedMessageId || loadingMessages) return;

    const targetLoaded = messages.some((m) => m.id === highlightedMessageId);
    if (targetLoaded) {
      requestAnimationFrame(() => {
        const el = document.getElementById(`msg-${highlightedMessageId}`);
        el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      });
      return;
    }

    const attempts = scrollLoadAttemptsRef.current[highlightedMessageId] || 0;
    if (hasMoreMessages && !loadingOlderMessages && attempts < 3) {
      scrollLoadAttemptsRef.current[highlightedMessageId] = attempts + 1;
      void loadOlderMessages();
    }
  }, [
    highlightedMessageId,
    messages,
    loadingMessages,
    hasMoreMessages,
    loadingOlderMessages,
    loadOlderMessages,
  ]);

  const handleLoadOlder = async () => {
    const el = containerRef.current;
    const prevScrollHeight = el?.scrollHeight ?? 0;
    const prevScrollTop = el?.scrollTop ?? 0;

    await loadOlderMessages();

    if (el) {
      requestAnimationFrame(() => {
        const nextScrollHeight = el.scrollHeight;
        el.scrollTop = prevScrollTop + (nextScrollHeight - prevScrollHeight);
      });
    }
  };

  const handleScroll = () => {
    if (containerRef.current) {
      const { scrollTop, scrollHeight, clientHeight } = containerRef.current;
      const isAway = scrollHeight - scrollTop - clientHeight > 200;
      setShowScrollBottom(isAway);
    }
  };

  const filteredMessages = searchQuery.trim()
    ? messages.filter((m) =>
        m.content.toLowerCase().includes(searchQuery.trim().toLowerCase())
      )
    : messages;

  const typingNames = Object.values(typingUsers);

  if (loadingMessages || (loadingConversations && !activeConversation)) {
    return (
      <div className="flex-1 space-y-5 overflow-y-auto bg-transparent p-6">
        {[1, 2, 3, 4, 5].map((i) => (
          <div key={i} className="flex gap-3">
            <div className="skeleton size-9 shrink-0 rounded-lg" />
            <div className="flex-1 space-y-2">
              <div className="skeleton h-3.5 w-32" />
              <div className="skeleton h-3 w-3/4" />
            </div>
          </div>
        ))}
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="relative flex-1 overflow-y-auto px-2 py-4 sm:px-5"
    >
      {/* Workspace / Conversation Load Error State */}
      {!activeConversation && conversationsError ? (
        <div className="flex h-full flex-col items-center justify-center p-8 text-center">
          <div className="panel max-w-sm p-6">
            <div className="mx-auto flex size-11 items-center justify-center rounded-lg border border-red-500/30 bg-red-500/10 text-red-400">
              <AlertCircle className="size-5" />
            </div>
            <h3 className="mt-3 text-sm font-semibold text-white">Failed to load chats</h3>
            <p className="mt-1 text-xs leading-relaxed text-neutral-400">{conversationsError}</p>
            <button
              type="button"
              onClick={() => void refreshConversations()}
              className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-white px-4 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200"
            >
              <RefreshCw className="size-3.5" />
              Retry
            </button>
          </div>
        </div>
      ) : !activeConversation ? (
        <div className="flex h-full flex-col items-center justify-center p-8 text-center">
          <div className="chat-icon-box flex size-12 items-center justify-center rounded-lg border text-neutral-300">
            <MessageSquare className="size-5" />
          </div>
          <h3 className="mt-4 text-base font-semibold tracking-tight text-white">
            No conversation selected
          </h3>
          <p className="mt-1.5 max-w-md text-xs leading-relaxed text-neutral-400">
            Choose a channel or direct message from the sidebar, or start a new conversation.
          </p>
          <div className="mt-5 flex flex-wrap items-center justify-center gap-2">
            {onOpenSidebar && (
              <button
                type="button"
                onClick={onOpenSidebar}
                className="chat-secondary-btn inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium lg:hidden"
              >
                <Menu className="size-3.5" />
                <span>Open sidebar</span>
              </button>
            )}
            {onOpenBrowseChannels && (
              <button
                type="button"
                onClick={onOpenBrowseChannels}
                className="chat-secondary-btn inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium"
              >
                <Compass className="size-3.5" />
                <span>Browse Channels</span>
              </button>
            )}
            {onOpenNewDm && (
              <button
                type="button"
                onClick={onOpenNewDm}
                className="inline-flex items-center gap-1.5 rounded-md bg-white px-3 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200"
              >
                <Plus className="size-3.5" />
                <span>New Message</span>
              </button>
            )}
          </div>
        </div>
      ) : messagesError && messages.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center p-8 text-center">
          <div className="panel max-w-sm p-6">
            <div className="mx-auto flex size-11 items-center justify-center rounded-lg border border-red-500/30 bg-red-500/10 text-red-400">
              <AlertCircle className="size-5" />
            </div>
            <h3 className="mt-3 text-sm font-semibold text-white">Could not load messages</h3>
            <p className="mt-1 text-xs leading-relaxed text-neutral-400">{messagesError}</p>
            <button
              type="button"
              onClick={() => void retryLoadMessages()}
              className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-white px-4 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200"
            >
              <RefreshCw className="size-3.5" />
              Retry
            </button>
          </div>
        </div>
      ) : filteredMessages.length === 0 ? (
        <div className="flex h-full flex-col items-center justify-center p-8 text-center">
          <div className="chat-icon-box flex size-12 items-center justify-center rounded-lg border text-neutral-300">
            {activeConversation?.type === 'channel' ? (
              <Hash className="size-5" />
            ) : (
              <UserIcon className="size-5" />
            )}
          </div>

          <h3 className="mt-4 text-base font-semibold tracking-tight text-white">
            {searchQuery.trim()
              ? `No messages match "${searchQuery.trim()}"`
              : activeConversation?.type === 'channel'
                ? `Welcome to #${sanitizeConversationLabel(activeConversation.name, 'channel', 'channel')}`
                : `Start of conversation with ${sanitizeConversationLabel(activeConversation?.name, 'dm', 'team member')}`}
          </h3>

          <p className="mt-1.5 max-w-md text-xs leading-relaxed text-neutral-400">
            {searchQuery.trim()
              ? 'Try another keyword or clear the conversation filter.'
              : activeConversation?.type === 'channel'
                ? activeConversation.description ||
                  'This channel is ready for team discussions, meeting follow-ups, and decisions.'
                : 'Send a message, attach files, or drop a sticker to collaborate.'}
          </p>
        </div>
      ) : (
        <div className="mx-auto max-w-5xl space-y-0.5">
          {messagesError && (
            <div className="mb-3 flex items-center justify-between rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-200">
              <span className="flex items-center gap-1.5">
                <AlertCircle className="size-3.5 shrink-0 text-red-400" />
                {messagesError}
              </span>
              <button
                type="button"
                onClick={() => void retryLoadMessages()}
                className="inline-flex items-center gap-1 font-semibold text-white underline hover:text-neutral-200"
              >
                <RefreshCw className="size-3" />
                Retry
              </button>
            </div>
          )}

          {hasMoreMessages && !searchQuery.trim() && (
            <div className="mb-4 flex justify-center">
              <button
                type="button"
                disabled={loadingOlderMessages}
                onClick={() => void handleLoadOlder()}
                className="chat-secondary-btn inline-flex items-center gap-1.5 rounded-full border px-4 py-1.5 text-xs font-medium disabled:opacity-50"
              >
                {loadingOlderMessages && <Loader2 className="size-3.5 animate-spin" />}
                {loadingOlderMessages ? 'Loading older messages...' : 'Load older messages'}
              </button>
            </div>
          )}

          {filteredMessages.map((msg, idx) => {
            const prevMsg = filteredMessages[idx - 1];
            const currentDateLabel = getDateLabel(msg.created_at);
            const prevDateLabel = prevMsg ? getDateLabel(prevMsg.created_at) : null;
            const showDateHeader = currentDateLabel !== prevDateLabel;

            const isGrouped =
              Boolean(prevMsg) &&
              !showDateHeader &&
              prevMsg?.sender_id === msg.sender_id &&
              !msg.parent &&
              !prevMsg?.parent &&
              new Date(msg.created_at).getTime() - new Date(prevMsg.created_at).getTime() <
                5 * 60 * 1000;

            return (
              <div key={msg.id}>
                {showDateHeader && (
                  <div className="relative my-5 flex items-center justify-center">
                    <div className="absolute inset-0 flex items-center">
                      <div className="w-full border-t border-white/[0.06]" />
                    </div>
                    <span className="chat-pill relative rounded-full border px-3 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider">
                      {currentDateLabel}
                    </span>
                  </div>
                )}

                <MessageItem
                  message={msg}
                  isGrouped={isGrouped}
                  isHighlighted={highlightedMessageId === msg.id}
                  onReply={onReply}
                />
              </div>
            );
          })}
        </div>
      )}

      {/* Typing Indicator */}
      {typingNames.length > 0 && (
        <div className="chat-popover sticky bottom-2 left-4 mt-3 inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs text-neutral-300 shadow-lg backdrop-blur-md">
          <span className="flex gap-1">
            <span className="size-1.5 animate-bounce rounded-full bg-white [animation-delay:-0.3s]" />
            <span className="size-1.5 animate-bounce rounded-full bg-white [animation-delay:-0.15s]" />
            <span className="size-1.5 animate-bounce rounded-full bg-white" />
          </span>
          <span>
            {typingNames.join(', ')} {typingNames.length > 1 ? 'are' : 'is'} typing...
          </span>
        </div>
      )}

      {/* Scroll to bottom button */}
      {showScrollBottom && (
        <button
          type="button"
          onClick={() => scrollToBottom(true)}
          className="chat-popover fixed bottom-24 right-8 z-30 flex size-9 items-center justify-center rounded-full border text-white shadow-xl transition-colors hover:bg-white hover:text-black"
          title="Jump to recent messages"
          aria-label="Jump to recent messages"
        >
          <ArrowDown className="size-4" />
        </button>
      )}
    </div>
  );
}
