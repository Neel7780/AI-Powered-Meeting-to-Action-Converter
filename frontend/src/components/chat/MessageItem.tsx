import { useEffect, useRef, useState, type MouseEvent } from 'react';
import {
  Smile,
  Reply,
  Pencil,
  Trash2,
  Copy,
  Check,
  FileIcon,
  Download,
  ExternalLink,
  X,
  AlertCircle,
  Pin,
  Forward,
  RefreshCw,
  Loader2,
  MoreHorizontal,
} from 'lucide-react';

import type { MessageAttachment, WorkspaceMessage } from '../../types/workspaceChat';
import { useAuth } from '../../context/AuthContext';
import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import { getSignedAttachmentUrl, sanitizeAttachmentUrl } from '../../services/chatService';
import { extractFirstUrl } from '../../utils/chatHelpers';
import { STICKER_LIST } from './stickers';
import EmojiPickerPopover from './EmojiPickerPopover';
import LinkPreviewCard from './LinkPreviewCard';
import ForwardMessageModal from './ForwardMessageModal';

interface MessageItemProps {
  message: WorkspaceMessage;
  isGrouped: boolean;
  onReply: (message: WorkspaceMessage) => void;
}

const QUICK_REACTIONS = ['👍', '❤️', '😂', '🎉', '🚀', '👀'];

export default function MessageItem({
  message,
  isGrouped,
  onReply,
}: MessageItemProps) {
  const { user } = useAuth();
  const { currentRole } = useWorkspace();
  const {
    editMessage,
    deleteMessage,
    toggleReaction,
    pinnedMessages,
    pinMessage,
    unpinMessage,
    retrySendMessage,
  } = useChat();

  const [isEditing, setIsEditing] = useState(false);
  const [editText, setEditText] = useState(message.content);
  const [isCopied, setIsCopied] = useState(false);
  const [showEmojiPicker, setShowEmojiPicker] = useState(false);
  const [showConfirmDelete, setShowConfirmDelete] = useState(false);
  const [showForwardModal, setShowForwardModal] = useState(false);
  const [showMobileActions, setShowMobileActions] = useState(false);
  const [previewAttachment, setPreviewAttachment] = useState<MessageAttachment | null>(null);
  const [refreshedUrls, setRefreshedUrls] = useState<Record<string, string>>({});
  const refreshAttemptedRef = useRef<Set<string>>(new Set());
  const [actionError, setActionError] = useState<string | null>(null);

  const isOwn = user?.id === message.sender_id;
  const canDelete = isOwn || currentRole === 'admin' || currentRole === 'owner';
  const isDeleted = Boolean(message.deleted_at);
  const isPinned = Boolean(
    message.is_pinned || pinnedMessages?.some((p) => p.message_id === message.id)
  );

  useEffect(() => {
    if (!previewAttachment) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setPreviewAttachment(null);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [previewAttachment]);

  const getEffectiveAttachmentUrl = (att: MessageAttachment): string =>
    sanitizeAttachmentUrl(refreshedUrls[att.id] || att.file_url);

  const refreshAttachmentUrl = async (att: MessageAttachment): Promise<string | null> => {
    if (!att.storage_path) return null;
    try {
      const freshUrl = sanitizeAttachmentUrl(await getSignedAttachmentUrl(att.storage_path));
      if (freshUrl) {
        setRefreshedUrls((prev) => ({ ...prev, [att.id]: freshUrl }));
        return freshUrl;
      }
      return null;
    } catch {
      return null;
    }
  };

  const handleImageError = async (att: MessageAttachment) => {
    if (!att.storage_path || refreshAttemptedRef.current.has(att.id)) return;
    refreshAttemptedRef.current.add(att.id);
    await refreshAttachmentUrl(att);
  };

  const handleOpenAttachment = async (
    e: MouseEvent<HTMLAnchorElement>,
    att: MessageAttachment
  ) => {
    if (!att.storage_path) return;
    e.preventDefault();
    setActionError(null);
    const freshUrl = await refreshAttachmentUrl(att);
    if (freshUrl) {
      window.open(freshUrl, '_blank', 'noopener,noreferrer');
    } else {
      setActionError('Unable to access this attachment. It may have been deleted.');
    }
  };

  const stickerInfo = message.is_sticker
    ? STICKER_LIST.find((s) => s.id === message.content)
    : null;
  const firstLinkUrl =
    !isDeleted && !message.is_sticker ? extractFirstUrl(message.content) : null;

  const reactionCounts: Record<string, { count: number; userReacted: boolean }> = {};
  (message.reactions || []).forEach((r) => {
    if (!reactionCounts[r.emoji]) {
      reactionCounts[r.emoji] = { count: 0, userReacted: false };
    }
    reactionCounts[r.emoji].count += 1;
    if (r.user_id === user?.id) {
      reactionCounts[r.emoji].userReacted = true;
    }
  });

  const handleCopy = () => {
    navigator.clipboard.writeText(message.content);
    setIsCopied(true);
    setTimeout(() => setIsCopied(false), 2000);
  };

  const handleSaveEdit = async () => {
    if (!editText.trim()) return;
    setActionError(null);
    try {
      await editMessage(message.id, editText.trim());
      setIsEditing(false);
    } catch (err: unknown) {
      console.error('Failed to edit message:', err);
      setActionError(err instanceof Error ? err.message : 'Failed to save edit.');
    }
  };

  const handleDelete = async () => {
    setActionError(null);
    try {
      await deleteMessage(message.id);
      setShowConfirmDelete(false);
    } catch (err: unknown) {
      console.error('Failed to delete message:', err);
      setShowConfirmDelete(false);
      setActionError(err instanceof Error ? err.message : 'Failed to delete message.');
    }
  };

  const handleToggleReaction = async (emoji: string) => {
    setActionError(null);
    try {
      await toggleReaction(message.id, emoji);
    } catch (err: unknown) {
      console.error('Failed to toggle reaction:', err);
      setActionError(err instanceof Error ? err.message : 'Failed to update reaction.');
    }
  };

  const formatTime = (isoString: string) => {
    const date = new Date(isoString);
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  };

  const renderInlineTokens = (content: string) => {
    const tokenRegex = /(https?:\/\/[^\s]+|@[a-zA-Z0-9_\-\s]{1,30}\b)/g;
    const parts = content.split(tokenRegex);
    const myName = user?.user_metadata?.display_name || user?.email?.split('@')[0] || '';

    return parts.map((part, i) => {
      if (/^https?:\/\//.test(part)) {
        return (
          <a
            key={i}
            href={part}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 font-medium text-neutral-100 underline decoration-white/30 underline-offset-2 transition-colors hover:text-white hover:decoration-white"
          >
            {part}
            <ExternalLink className="inline size-3 text-neutral-400" />
          </a>
        );
      }
      if (part.startsWith('@')) {
        const mentionTarget = part.slice(1).trim().toLowerCase();
        const isMe =
          Boolean(myName && mentionTarget === myName.toLowerCase()) ||
          Boolean(user?.email && mentionTarget === user.email.toLowerCase());
        return (
          <span
            key={i}
            className={`inline-block rounded px-1.5 py-0.2 text-xs font-medium ${
              isMe
                ? 'border border-amber-500/35 bg-amber-500/15 text-amber-200'
                : 'border border-indigo-400/25 bg-indigo-500/15 text-indigo-200'
            }`}
          >
            {part}
          </span>
        );
      }
      return part;
    });
  };

  const renderMessageBody = (content: string) => {
    const lines = content.split('\n');
    const hasBlockquote = lines.some((line) => line.startsWith('> '));
    if (!hasBlockquote) {
      return renderInlineTokens(content);
    }

    const blocks: Array<{ isQuote: boolean; lines: string[] }> = [];
    for (const line of lines) {
      const isQuote = line.startsWith('> ');
      const cleaned = isQuote ? line.slice(2) : line;
      const last = blocks[blocks.length - 1];
      if (last && last.isQuote === isQuote) {
        last.lines.push(cleaned);
      } else {
        blocks.push({ isQuote, lines: [cleaned] });
      }
    }

    return (
      <div className="space-y-1.5">
        {blocks.map((block, bIdx) =>
          block.isQuote ? (
            <div
              key={bIdx}
              className="rounded-r-md border-l-2 border-white/25 bg-white/[0.03] px-3 py-1.5 text-xs text-neutral-300"
            >
              {block.lines.map((l, lIdx) => (
                <p key={lIdx}>{renderInlineTokens(l.replace(/^\*\*(.+)\*\*$/, '$1'))}</p>
              ))}
            </div>
          ) : (
            <p key={bIdx}>{renderInlineTokens(block.lines.join('\n'))}</p>
          )
        )}
      </div>
    );
  };

  return (
    <div
      className={`group relative flex gap-3 rounded-lg px-3 py-1.5 transition-colors hover:bg-white/[0.025] ${
        isGrouped ? 'pt-0.5' : 'mt-2.5 pt-1.5'
      } ${isPinned && !isDeleted ? 'border-l-2 border-amber-400/50 bg-amber-500/[0.03]' : ''}`}
    >
      {/* Sender Avatar */}
      {!isGrouped ? (
        <div className="flex size-9 shrink-0 select-none items-center justify-center rounded-lg border border-white/10 bg-[#121217] text-xs font-semibold text-white">
          {message.sender?.display_name?.charAt(0).toUpperCase() || 'U'}
        </div>
      ) : (
        <div className="w-9 shrink-0 pt-0.5 text-right">
          <span className="hidden font-mono text-[10px] text-neutral-500 group-hover:inline">
            {formatTime(message.created_at)}
          </span>
        </div>
      )}

      {/* Message Body */}
      <div className="min-w-0 flex-1">
        {/* Header (Sender & Timestamp) */}
        {!isGrouped && (
          <div className="mb-0.5 flex flex-wrap items-center gap-2">
            <span className="text-[13px] font-semibold text-white">
              {message.sender?.display_name || 'Member'}
            </span>
            <span className="font-mono text-[10px] text-neutral-500">
              {formatTime(message.created_at)}
            </span>
            {message.edited_at && !isDeleted && (
              <span className="font-mono text-[10px] text-neutral-500">(edited)</span>
            )}
            {isPinned && !isDeleted && (
              <span className="inline-flex items-center gap-1 rounded border border-amber-500/25 bg-amber-500/10 px-1.5 py-0.2 font-mono text-[10px] text-amber-300">
                <Pin className="size-2.5" /> Pinned
              </span>
            )}
            {message.isOptimistic && (
              <span className="inline-flex items-center gap-1 font-mono text-[10px] text-neutral-400">
                <Loader2 className="size-2.5 animate-spin" /> Sending
              </span>
            )}
          </div>
        )}

        {/* Thread / Reply Parent Preview */}
        {message.parent && (
          <div className="my-1.5 flex items-center gap-2 rounded-r-md border-l-2 border-white/25 bg-white/[0.03] px-2.5 py-1 text-xs text-neutral-300">
            <Reply className="size-3 shrink-0 text-neutral-500" />
            <span className="font-medium text-white">{message.parent.sender_name}:</span>
            <span className="truncate text-neutral-400">{message.parent.content}</span>
          </div>
        )}

        {/* Inline Editing */}
        {isEditing ? (
          <div className="mt-2 space-y-2">
            <textarea
              value={editText}
              onChange={(e) => setEditText(e.target.value)}
              className="w-full rounded-md border border-white/25 bg-[#0a0a0c] p-2.5 text-sm text-white outline-none focus:border-white/40 focus:ring-1 focus:ring-white/20"
              rows={2}
            />
            <div className="flex items-center gap-2 text-xs">
              <button
                type="button"
                onClick={handleSaveEdit}
                className="rounded-md bg-white px-3 py-1 font-semibold text-black transition-colors hover:bg-neutral-200"
              >
                Save
              </button>
              <button
                type="button"
                onClick={() => {
                  setIsEditing(false);
                  setEditText(message.content);
                }}
                className="rounded-md border border-white/15 px-3 py-1 font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : isDeleted ? (
          <p className="text-sm italic text-neutral-500">This message was deleted.</p>
        ) : stickerInfo ? (
          <div className="my-1.5 inline-block">
            <div
              className={`rounded-lg border border-white/15 bg-gradient-to-br ${stickerInfo.color} px-3.5 py-2 text-xs font-bold ${stickerInfo.textClass} shadow-md`}
            >
              {stickerInfo.label}
              <p className={`text-[10px] ${stickerInfo.descClass} font-normal`}>{stickerInfo.desc}</p>
            </div>
          </div>
        ) : (
          <div className="whitespace-pre-wrap break-words text-sm leading-relaxed text-neutral-200">
            {renderMessageBody(message.content)}
            {isGrouped && message.edited_at && !isDeleted && (
              <span className="ml-1.5 font-mono text-[10px] text-neutral-500">(edited)</span>
            )}
          </div>
        )}

        {/* Link Preview Card */}
        {firstLinkUrl && !isEditing && <LinkPreviewCard url={firstLinkUrl} />}

        {/* Failed Message Retry Alert */}
        {message.hasFailed && (
          <div className="mt-1.5 inline-flex items-center gap-2 rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1 text-xs text-red-300">
            <AlertCircle className="size-3.5 shrink-0 text-red-400" />
            <span>Failed to send</span>
            <button
              type="button"
              onClick={() => void retrySendMessage(message.id)}
              className="inline-flex items-center gap-1 rounded bg-white px-2 py-0.5 text-[10px] font-semibold text-black hover:bg-neutral-200"
            >
              <RefreshCw className="size-2.5" /> Retry
            </button>
          </div>
        )}

        {/* Inline Action Error */}
        {actionError && (
          <div className="mt-1.5 inline-flex items-center gap-1.5 rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1 text-[11px] text-red-300">
            <AlertCircle className="size-3 shrink-0 text-red-400" />
            <span>{actionError}</span>
            <button
              type="button"
              onClick={() => setActionError(null)}
              className="ml-1 text-red-300 hover:text-white"
              aria-label="Dismiss error"
            >
              <X className="size-3" />
            </button>
          </div>
        )}

        {/* Message Attachments */}
        {message.attachments && message.attachments.length > 0 && !isDeleted && (
          <div className="mt-2 flex flex-wrap gap-3">
            {message.attachments.map((att) => {
              const safeUrl = getEffectiveAttachmentUrl(att);
              if (!safeUrl && !att.storage_path) return null;
              const isImg = att.file_type.startsWith('image/');
              return isImg ? (
                <div key={att.id} className="group/att relative">
                  <img
                    src={safeUrl}
                    alt={att.file_name}
                    onClick={() => setPreviewAttachment(att)}
                    onError={() => void handleImageError(att)}
                    className="max-h-60 max-w-sm cursor-pointer rounded-lg border border-white/10 bg-[#0b0b0e] object-cover transition-opacity hover:opacity-90"
                  />
                  <a
                    href={safeUrl}
                    download={att.file_name}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={(e) => void handleOpenAttachment(e, att)}
                    className="absolute right-2 top-2 rounded-md border border-white/15 bg-black/75 p-1.5 text-white opacity-0 backdrop-blur-sm transition-opacity hover:bg-black group-hover/att:opacity-100"
                    title="Download"
                  >
                    <Download className="size-3.5" />
                  </a>
                </div>
              ) : (
                <a
                  key={att.id}
                  href={safeUrl}
                  download={att.file_name}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={(e) => void handleOpenAttachment(e, att)}
                  className="flex items-center gap-3 rounded-lg border border-white/10 bg-[#0c0c10] p-2.5 text-xs transition-colors hover:border-white/25 hover:bg-[#121218]"
                >
                  <div className="flex size-9 shrink-0 items-center justify-center rounded-md border border-white/10 bg-white/[0.04] text-neutral-300">
                    <FileIcon className="size-4" />
                  </div>
                  <div className="max-w-[200px]">
                    <p className="truncate font-medium text-white">{att.file_name}</p>
                    <p className="font-mono text-[10px] text-neutral-500">
                      {(att.file_size / 1024).toFixed(0)} KB · Download
                    </p>
                  </div>
                  <Download className="size-4 text-neutral-400" />
                </a>
              );
            })}
          </div>
        )}

        {/* Reactions List */}
        {Object.keys(reactionCounts).length > 0 && !isDeleted && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {Object.entries(reactionCounts).map(([emoji, { count, userReacted }]) => (
              <button
                key={emoji}
                type="button"
                onClick={() => void handleToggleReaction(emoji)}
                className={`flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs transition-colors ${
                  userReacted
                    ? 'border-white/30 bg-white/[0.12] font-medium text-white'
                    : 'border-white/10 bg-white/[0.03] text-neutral-300 hover:border-white/20 hover:bg-white/[0.07]'
                }`}
              >
                <span>{emoji}</span>
                <span className="font-mono text-[11px]">{count}</span>
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Mobile Action Trigger */}
      {!isDeleted && (
        <button
          type="button"
          onClick={() => setShowMobileActions((v) => !v)}
          className="self-start rounded-md p-1 text-neutral-500 hover:bg-white/[0.06] hover:text-white sm:hidden"
          aria-label="Message actions"
        >
          <MoreHorizontal className="size-4" />
        </button>
      )}

      {/* Hover Action Bar (Desktop hover + Mobile toggle) */}
      {!isDeleted && (
        <div
          className={`absolute right-3 -top-3 z-20 items-center gap-0.5 rounded-lg border border-white/12 bg-[#0d0d11] p-1 shadow-2xl ${
            showMobileActions ? 'flex' : 'hidden group-hover:flex group-focus-within:flex'
          }`}
        >
          {QUICK_REACTIONS.slice(0, 3).map((emoji) => (
            <button
              key={emoji}
              type="button"
              onClick={() => {
                void handleToggleReaction(emoji);
                setShowMobileActions(false);
              }}
              className="flex size-7 items-center justify-center rounded text-sm hover:bg-white/[0.08]"
              title={`React with ${emoji}`}
            >
              {emoji}
            </button>
          ))}

          <button
            type="button"
            onClick={() => {
              setShowEmojiPicker(true);
              setShowMobileActions(false);
            }}
            className="flex size-7 items-center justify-center rounded text-neutral-400 hover:bg-white/[0.08] hover:text-white"
            title="Add Reaction"
            aria-label="Add Reaction"
          >
            <Smile className="size-3.5" />
          </button>

          <button
            type="button"
            onClick={() => {
              onReply(message);
              setShowMobileActions(false);
            }}
            className="flex size-7 items-center justify-center rounded text-neutral-400 hover:bg-white/[0.08] hover:text-white"
            title="Reply"
            aria-label="Reply"
          >
            <Reply className="size-3.5" />
          </button>

          <button
            type="button"
            onClick={() => {
              handleCopy();
              setShowMobileActions(false);
            }}
            className="flex size-7 items-center justify-center rounded text-neutral-400 hover:bg-white/[0.08] hover:text-white"
            title="Copy Text"
            aria-label="Copy Text"
          >
            {isCopied ? <Check className="size-3.5 text-emerald-400" /> : <Copy className="size-3.5" />}
          </button>

          <button
            type="button"
            onClick={() => {
              void (isPinned ? unpinMessage(message.id) : pinMessage(message.id));
              setShowMobileActions(false);
            }}
            className={`flex size-7 items-center justify-center rounded ${
              isPinned
                ? 'text-amber-400 hover:bg-amber-500/15'
                : 'text-neutral-400 hover:bg-white/[0.08] hover:text-white'
            }`}
            title={isPinned ? 'Unpin Message' : 'Pin Message'}
            aria-label={isPinned ? 'Unpin Message' : 'Pin Message'}
          >
            <Pin className="size-3.5" />
          </button>

          <button
            type="button"
            onClick={() => {
              setShowForwardModal(true);
              setShowMobileActions(false);
            }}
            className="flex size-7 items-center justify-center rounded text-neutral-400 hover:bg-white/[0.08] hover:text-white"
            title="Forward Message"
            aria-label="Forward Message"
          >
            <Forward className="size-3.5" />
          </button>

          {isOwn && !message.is_sticker && (
            <button
              type="button"
              onClick={() => {
                setEditText(message.content);
                setIsEditing(true);
                setShowMobileActions(false);
              }}
              className="flex size-7 items-center justify-center rounded text-neutral-400 hover:bg-white/[0.08] hover:text-white"
              title="Edit Message"
              aria-label="Edit Message"
            >
              <Pencil className="size-3.5" />
            </button>
          )}

          {canDelete && (
            <button
              type="button"
              onClick={() => {
                setShowConfirmDelete(true);
                setShowMobileActions(false);
              }}
              className="flex size-7 items-center justify-center rounded text-neutral-400 hover:bg-red-500/15 hover:text-red-400"
              title="Delete Message"
              aria-label="Delete Message"
            >
              <Trash2 className="size-3.5" />
            </button>
          )}
        </div>
      )}

      {/* Popover for extra emojis */}
      <EmojiPickerPopover
        isOpen={showEmojiPicker}
        onClose={() => setShowEmojiPicker(false)}
        onSelect={(emoji) => void handleToggleReaction(emoji)}
      />

      {/* Confirmation Modal for Delete */}
      {showConfirmDelete && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Delete message"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
          onClick={() => setShowConfirmDelete(false)}
        >
          <div
            className="w-full max-w-sm rounded-xl border border-white/12 bg-[#0b0b0e] p-5 text-white shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="text-base font-semibold text-white">Delete message</h3>
            <p className="mt-2 text-xs leading-relaxed text-neutral-400">
              Are you sure you want to delete this message? This action cannot be undone.
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowConfirmDelete(false)}
                className="rounded-md border border-white/15 px-3 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleDelete}
                className="rounded-md border border-red-500/40 bg-red-500/20 px-3 py-1.5 text-xs font-semibold text-red-300 transition-colors hover:bg-red-500/30"
              >
                Delete
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Fullscreen Image Preview */}
      {previewAttachment && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Image preview"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/90 p-4 backdrop-blur-md"
          onClick={() => setPreviewAttachment(null)}
        >
          <button
            type="button"
            onClick={() => setPreviewAttachment(null)}
            aria-label="Close image preview"
            className="absolute right-4 top-4 rounded-full border border-white/15 bg-black/70 p-2 text-white transition-colors hover:bg-white hover:text-black"
          >
            <X className="size-5" />
          </button>
          <img
            src={getEffectiveAttachmentUrl(previewAttachment)}
            alt={previewAttachment.file_name || 'Expanded attachment'}
            onClick={(e) => e.stopPropagation()}
            onError={() => void handleImageError(previewAttachment)}
            className="max-h-[90vh] max-w-[90vw] rounded-lg border border-white/10 object-contain shadow-2xl"
          />
        </div>
      )}

      {/* Forward Message Modal */}
      {showForwardModal && (
        <ForwardMessageModal
          message={message}
          onClose={() => setShowForwardModal(false)}
        />
      )}
    </div>
  );
}
