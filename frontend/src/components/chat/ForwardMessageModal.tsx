import { useState, useMemo } from 'react';
import { X, Search, Hash, MessageSquare, Send, Loader2, Check } from 'lucide-react';
import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import { useAuth } from '../../context/AuthContext';
import * as chatService from '../../services/chatService';
import { sanitizeConversationLabel } from '../../utils/chatHelpers';
import type { WorkspaceMessage } from '../../types/workspaceChat';
import ChatModalShell from './ChatModalShell';

interface ForwardMessageModalProps {
  message: WorkspaceMessage;
  onClose: () => void;
}

export default function ForwardMessageModal({
  message,
  onClose,
}: ForwardMessageModalProps) {
  const { currentWorkspace } = useWorkspace();
  const { user } = useAuth();
  const { conversations } = useChat();

  const [search, setSearch] = useState('');
  const [selectedConvId, setSelectedConvId] = useState<string | null>(null);
  const [comment, setComment] = useState('');
  const [isForwarding, setIsForwarding] = useState(false);
  const [isSuccess, setIsSuccess] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');

  const filteredConversations = useMemo(() => {
    const q = search.trim().toLowerCase();
    return conversations.filter((c) => {
      if (c.id === message.conversation_id) return false;
      const name = (c.name || '').toLowerCase();
      return name.includes(q);
    });
  }, [conversations, search, message.conversation_id]);

  const handleForward = async () => {
    if (!selectedConvId || !currentWorkspace || !user) return;
    setIsForwarding(true);
    setErrorMessage('');

    try {
      const senderName = message.sender?.display_name || 'Member';
      let forwardContent = `> **Forwarded from ${senderName}:**\n> ${message.content.replace(/\n/g, '\n> ')}`;
      if (comment.trim()) {
        forwardContent = `${comment.trim()}\n\n${forwardContent}`;
      }

      await chatService.sendMessage({
        workspaceId: currentWorkspace.id,
        conversationId: selectedConvId,
        senderId: user.id,
        content: forwardContent,
      });

      setIsSuccess(true);
      setTimeout(() => {
        onClose();
      }, 800);
    } catch (err: unknown) {
      console.error('Failed to forward message:', err);
      const msg = err instanceof Error ? err.message : 'Failed to forward message';
      setErrorMessage(msg);
      setIsForwarding(false);
    }
  };

  return (
    <ChatModalShell
      isOpen
      onClose={onClose}
      ariaLabel="Forward message"
      maxWidthClass="max-w-md"
      containerClassName="p-5"
    >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] pb-3">
          <h3 className="text-sm font-semibold text-white">Forward Message</h3>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md p-1 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
            aria-label="Close modal"
          >
            <X className="size-4" />
          </button>
        </div>

        {/* Message Preview */}
        <div className="my-3 rounded-r-md border-l-2 border-white/30 bg-white/[0.04] p-3 text-xs">
          <p className="font-semibold text-white">
            {message.sender?.display_name || 'Member'}
          </p>
          <p className="mt-1 line-clamp-3 text-neutral-300">{message.content}</p>
        </div>

        {/* Search destination */}
        <div className="relative my-3">
          <Search className="absolute left-3 top-2.5 size-4 text-neutral-500" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search channels or DMs..."
            className="field pl-9 text-xs"
          />
        </div>

        {/* Conversation List */}
        <div className="max-h-48 space-y-1 overflow-y-auto">
          {filteredConversations.length === 0 ? (
            <p className="py-4 text-center text-xs text-neutral-500">
              No conversations found.
            </p>
          ) : (
            filteredConversations.map((conv) => {
              const isSelected = selectedConvId === conv.id;
              const isChannel = conv.type === 'channel';

              return (
                <button
                  key={conv.id}
                  type="button"
                  onClick={() => setSelectedConvId(conv.id)}
                  className={`flex w-full items-center justify-between rounded-md border px-3 py-2 text-left text-xs transition-colors ${
                    isSelected
                      ? 'border-white/20 bg-white/[0.08] font-medium text-white'
                      : 'border-transparent text-neutral-300 hover:bg-white/[0.04]'
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    {isChannel ? (
                      <Hash className="size-3.5 shrink-0 text-neutral-400" />
                    ) : (
                      <MessageSquare className="size-3.5 shrink-0 text-neutral-400" />
                    )}
                    <span className="truncate">
                      {sanitizeConversationLabel(
                        conv.name,
                        conv.type,
                        isChannel ? 'channel' : 'Direct Message'
                      )}
                    </span>
                  </div>
                  {isSelected && <Check className="size-3.5 shrink-0 text-white" />}
                </button>
              );
            })
          )}
        </div>

        {/* Optional Comment */}
        <div className="mt-3">
          <input
            type="text"
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Add an optional comment..."
            className="field text-xs"
          />
        </div>

        {/* Error message */}
        {errorMessage && (
          <p className="mt-2 rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1.5 text-xs text-red-300">
            {errorMessage}
          </p>
        )}

        {/* Actions */}
        <div className="mt-4 flex items-center justify-end gap-2 border-t border-white/[0.06] pt-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-white/15 px-3.5 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={!selectedConvId || isForwarding || isSuccess}
            onClick={handleForward}
            className="inline-flex items-center gap-1.5 rounded-md bg-white px-4 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-40"
          >
            {isForwarding ? (
              <>
                <Loader2 className="size-3.5 animate-spin" /> Forwarding...
              </>
            ) : isSuccess ? (
              <>
                <Check className="size-3.5" /> Sent
              </>
            ) : (
              <>
                <Send className="size-3.5" /> Forward
              </>
            )}
          </button>
        </div>
    </ChatModalShell>
  );
}
