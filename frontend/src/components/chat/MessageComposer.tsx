import {
  useState,
  useRef,
  useEffect,
  useMemo,
  type ChangeEvent,
  type ClipboardEvent,
  type KeyboardEvent,
} from 'react';
import {
  Send,
  Paperclip,
  Smile,
  Sticker,
  X,
  FileIcon,
  Loader2,
  AlertCircle,
  Reply,
} from 'lucide-react';

import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import { uploadChatAttachment } from '../../services/chatService';
import {
  buildMentionPickerOptions,
  sanitizeConversationLabel,
} from '../../utils/chatHelpers';
import EmojiPickerPopover from './EmojiPickerPopover';
import StickerPickerPopover from './StickerPickerPopover';
import MentionPicker from './MentionPicker';

interface UploadingFile {
  file: File;
  previewUrl?: string;
  isImage: boolean;
  progress: number;
  uploadedData?: {
    fileName: string;
    fileUrl: string;
    fileType: string;
    fileSize: number;
    storagePath: string;
  };
  error?: string;
}

interface MessageComposerProps {
  replyingTo: {
    id: string;
    senderName: string;
    excerpt: string;
  } | null;
  onCancelReply: () => void;
}

export default function MessageComposer({
  replyingTo,
  onCancelReply,
}: MessageComposerProps) {
  const { currentWorkspace } = useWorkspace();
  const { activeConversation, sendMessage, sendTypingIndicator, workspaceMembers } = useChat();

  const [text, setText] = useState('');
  const [isSending, setIsSending] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [showEmojiPicker, setShowEmojiPicker] = useState(false);
  const [showStickerPicker, setShowStickerPicker] = useState(false);
  const [attachedFiles, setAttachedFiles] = useState<UploadingFile[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionStartIndex, setMentionStartIndex] = useState<number>(0);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const typingThrottleRef = useRef<number>(0);
  const previewUrlsRef = useRef<Set<string>>(new Set());

  const MAX_FILE_SIZE = 10 * 1024 * 1024; // 10MB
  const ALLOWED_EXTENSIONS = [
    'png', 'jpg', 'jpeg', 'gif', 'webp', 'svg',
    'pdf', 'txt', 'csv', 'doc', 'docx', 'xls', 'xlsx', 'zip', 'mp3', 'wav', 'mp4'
  ];

  useEffect(() => {
    const urls = previewUrlsRef.current;
    return () => {
      urls.forEach((url) => URL.revokeObjectURL(url));
      urls.clear();
    };
  }, []);

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 180)}px`;
    }
  }, [text]);

  const isChannelOrGroupDm = Boolean(
    activeConversation &&
      (activeConversation.type === 'channel' ||
        (activeConversation.other_users && activeConversation.other_users.length > 1))
  );

  const mentionOptions = useMemo(() => {
    if (mentionQuery === null) return [];
    return buildMentionPickerOptions(mentionQuery, workspaceMembers, isChannelOrGroupDm);
  }, [mentionQuery, workspaceMembers, isChannelOrGroupDm]);

  const handleTextChange = (e: ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    const cursor = e.target.selectionStart;
    setText(val);
    setErrorMessage('');

    const beforeCursor = val.slice(0, cursor);
    const mentionMatch = beforeCursor.match(/(?:^|[\s(\[{])@([a-zA-Z0-9._\-\s]{0,25})$/);
    if (mentionMatch) {
      const nextQuery = mentionMatch[1];
      const opts = buildMentionPickerOptions(nextQuery, workspaceMembers, isChannelOrGroupDm);
      if (opts.length > 0) {
        setMentionQuery(nextQuery);
        setMentionStartIndex(cursor - nextQuery.length - 1);
      } else {
        setMentionQuery(null);
      }
    } else {
      setMentionQuery(null);
    }

    const now = Date.now();
    if (now - typingThrottleRef.current > 1500) {
      sendTypingIndicator();
      typingThrottleRef.current = now;
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (mentionQuery !== null && mentionOptions.length > 0) {
      if (e.key === 'ArrowUp' || e.key === 'ArrowDown' || e.key === 'Enter' || e.key === 'Tab') {
        return;
      }
      if (e.key === 'Escape') {
        setMentionQuery(null);
        return;
      }
    }

    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleFiles = async (files: FileList | File[] | null) => {
    if (!files || files.length === 0 || !currentWorkspace || !activeConversation) return;

    const fileList = Array.from(files);
    const validFiles: File[] = [];

    for (const f of fileList) {
      if (f.size > MAX_FILE_SIZE) {
        setErrorMessage(`File "${f.name}" exceeds the 10MB limit.`);
        continue;
      }
      const ext = f.name.split('.').pop()?.toLowerCase();
      if (ext && !ALLOWED_EXTENSIONS.includes(ext)) {
        setErrorMessage(`File extension ".${ext}" is not supported.`);
        continue;
      }
      validFiles.push(f);
    }

    if (validFiles.length === 0) return;

    const newUploads: UploadingFile[] = validFiles.map((f) => {
      const previewUrl = f.type.startsWith('image/') ? URL.createObjectURL(f) : undefined;
      if (previewUrl) {
        previewUrlsRef.current.add(previewUrl);
      }
      return {
        file: f,
        isImage: f.type.startsWith('image/'),
        previewUrl,
        progress: 15,
      };
    });

    setAttachedFiles((prev) => [...prev, ...newUploads]);

    for (let i = 0; i < newUploads.length; i++) {
      const item = newUploads[i];
      try {
        setAttachedFiles((prev) =>
          prev.map((f) => (f.file === item.file ? { ...f, progress: 45 } : f))
        );

        const uploaded = await uploadChatAttachment(
          currentWorkspace.id,
          activeConversation.id,
          item.file
        );

        setAttachedFiles((prev) =>
          prev.map((f) =>
            f.file === item.file
              ? { ...f, progress: 100, uploadedData: uploaded }
              : f
          )
        );
      } catch (err: unknown) {
        const message = err instanceof Error ? err.message : 'Upload failed';
        setAttachedFiles((prev) =>
          prev.map((f) =>
            f.file === item.file
              ? { ...f, error: message, progress: 0 }
              : f
          )
        );
      }
    }
  };

  const handlePaste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const items = e.clipboardData?.items;
    if (!items || items.length === 0) return;

    const pastedFiles: File[] = [];
    for (let i = 0; i < items.length; i += 1) {
      const item = items[i];
      if (item.kind === 'file') {
        const file = item.getAsFile();
        if (file) {
          pastedFiles.push(file);
        }
      }
    }

    if (pastedFiles.length > 0) {
      e.preventDefault();
      void handleFiles(pastedFiles);
    }
  };

  const removeAttachment = (fileToRemove: File) => {
    setAttachedFiles((prev) => {
      const target = prev.find((f) => f.file === fileToRemove);
      if (target?.previewUrl) {
        URL.revokeObjectURL(target.previewUrl);
        previewUrlsRef.current.delete(target.previewUrl);
      }
      return prev.filter((f) => f.file !== fileToRemove);
    });
  };

  const handleSend = async () => {
    if (isSending) return;

    const stillUploading = attachedFiles.some((f) => !f.uploadedData && !f.error);
    if (stillUploading) {
      setErrorMessage('Please wait for files to finish uploading.');
      return;
    }

    const trimmed = text.trim();
    const readyAttachments = attachedFiles
      .filter((f) => f.uploadedData)
      .map((f) => f.uploadedData!);

    if (!trimmed && readyAttachments.length === 0) return;

    setIsSending(true);
    setErrorMessage('');

    try {
      await sendMessage(trimmed, {
        parentId: replyingTo?.id || null,
        attachments: readyAttachments,
      });

      attachedFiles.forEach((item) => {
        if (item.previewUrl) {
          URL.revokeObjectURL(item.previewUrl);
          previewUrlsRef.current.delete(item.previewUrl);
        }
      });
      setText('');
      setAttachedFiles([]);
      onCancelReply();
      if (textareaRef.current) {
        textareaRef.current.style.height = 'auto';
        textareaRef.current.focus();
      }
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to send message';
      setErrorMessage(message);
    } finally {
      setIsSending(false);
    }
  };

  const handleSendSticker = async (stickerCode: string) => {
    if (!currentWorkspace || !activeConversation) return;
    setIsSending(true);
    try {
      await sendMessage(stickerCode, {
        isSticker: true,
        parentId: replyingTo?.id || null,
      });
      onCancelReply();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to send sticker';
      setErrorMessage(message);
    } finally {
      setIsSending(false);
    }
  };

  return (
    <div
      className={`chat-toolbar relative border-t p-3 transition-colors sm:px-5 sm:py-3.5 ${
        isDragging ? 'bg-white/[0.03] ring-1 ring-inset ring-white/30' : ''
      }`}
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragging(true);
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setIsDragging(false);
        handleFiles(e.dataTransfer.files);
      }}
    >
      <div className="mx-auto max-w-5xl">
        {/* Replying Banner */}
        {replyingTo && (
          <div className="chat-card mb-2 flex items-center justify-between rounded-md border px-3 py-1.5 text-xs text-neutral-300">
            <div className="flex min-w-0 items-center gap-2">
              <Reply className="size-3.5 shrink-0 text-neutral-400" />
              <span className="shrink-0 font-semibold text-white">
                Replying to {replyingTo.senderName}:
              </span>
              <span className="truncate text-neutral-400">{replyingTo.excerpt}</span>
            </div>
            <button
              type="button"
              onClick={onCancelReply}
              className="rounded p-1 text-neutral-400 transition-colors hover:bg-white/[0.08] hover:text-white"
              aria-label="Cancel reply"
            >
              <X className="size-3.5" />
            </button>
          </div>
        )}

        {/* Attachment Previews */}
        {attachedFiles.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-2">
            {attachedFiles.map((item, idx) => (
              <div
                key={idx}
                className={`relative flex items-center gap-2 rounded-lg border p-1.5 pr-2.5 text-xs ${
                  item.error
                    ? 'border-red-500/30 bg-red-500/10 text-red-300'
                    : 'chat-card text-neutral-200'
                }`}
              >
                {item.isImage && item.previewUrl ? (
                  <img
                    src={item.previewUrl}
                    alt={item.file.name}
                    className="size-9 rounded border border-white/10 object-cover"
                  />
                ) : (
                  <div className="flex size-9 items-center justify-center rounded border border-white/10 bg-white/[0.04] text-neutral-300">
                    <FileIcon className="size-4" />
                  </div>
                )}

                <div className="max-w-[140px]">
                  <p className="truncate font-medium text-white">{item.file.name}</p>
                  {item.error ? (
                    <p className="text-[10px] text-red-400">{item.error}</p>
                  ) : !item.uploadedData ? (
                    <div className="w-full">
                      <div className="flex items-center gap-1 font-mono text-[10px] text-neutral-400">
                        <Loader2 className="size-2.5 animate-spin" /> {item.progress}%
                      </div>
                      <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-white/10">
                        <div
                          className="h-full rounded-full bg-white transition-all duration-300"
                          style={{ width: `${item.progress}%` }}
                        />
                      </div>
                    </div>
                  ) : (
                    <p className="font-mono text-[10px] text-neutral-500">
                      {(item.file.size / 1024).toFixed(0)} KB
                    </p>
                  )}
                </div>

                <button
                  type="button"
                  onClick={() => removeAttachment(item.file)}
                  className="ml-1 rounded p-1 text-neutral-400 transition-colors hover:bg-white/[0.08] hover:text-white"
                  aria-label={`Remove ${item.file.name}`}
                >
                  <X className="size-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}

        {/* Error Alert */}
        {errorMessage && (
          <div className="mb-2 flex items-center gap-2 rounded-md border border-red-500/30 bg-red-500/10 px-3 py-1.5 text-xs text-red-300">
            <AlertCircle className="size-3.5 shrink-0 text-red-400" />
            <span>{errorMessage}</span>
          </div>
        )}

        {/* Mention Picker Popover */}
        {mentionQuery !== null && mentionOptions.length > 0 && (() => {
          const insertMentionToken = (tokenText: string) => {
            const before = text.slice(0, mentionStartIndex);
            const after = text.slice(textareaRef.current?.selectionStart || text.length);
            const newText = `${before}@${tokenText} ${after}`;
            setText(newText);
            setMentionQuery(null);
            setTimeout(() => {
              if (textareaRef.current) {
                const newCursorPos = before.length + tokenText.length + 2;
                textareaRef.current.selectionStart = newCursorPos;
                textareaRef.current.selectionEnd = newCursorPos;
                textareaRef.current.focus();
              }
            }, 0);
          };

          return (
            <MentionPicker
              query={mentionQuery}
              members={workspaceMembers}
              allowEveryone={isChannelOrGroupDm}
              onSelectMassMention={(token) => insertMentionToken(token)}
              onSelect={(member) => {
                const displayName = member.display_name || member.email?.split('@')[0] || 'Member';
                insertMentionToken(displayName);
              }}
              onClose={() => setMentionQuery(null)}
            />
          );
        })()}

        {/* Main Composer Box */}
        <div className="chat-input-shell rounded-xl border transition-colors">
          <textarea
            ref={textareaRef}
            value={text}
            onChange={handleTextChange}
            onKeyDown={handleKeyDown}
            onPaste={handlePaste}
            placeholder={`Message ${
              activeConversation?.type === 'channel'
                ? '#' + sanitizeConversationLabel(activeConversation.name, 'channel', 'channel')
                : sanitizeConversationLabel(activeConversation?.name, 'dm', 'Direct Message')
            }... (@ to mention)`}
            rows={1}
            className="max-h-44 w-full resize-none rounded-t-xl border-none bg-transparent px-4 py-3 text-sm text-white placeholder-neutral-500 outline-none"
          />

          {/* Toolbar & Action Buttons */}
          <div className="flex items-center justify-between border-t border-white/[0.06] px-3 py-2">
            <div className="flex items-center gap-1">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => handleFiles(e.target.files)}
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                title="Attach File or Image (Max 10MB)"
                aria-label="Attach File or Image"
                className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.08] hover:text-white"
              >
                <Paperclip className="size-4" />
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowEmojiPicker((v) => !v);
                  setShowStickerPicker(false);
                }}
                title="Insert Emoji"
                aria-label="Insert Emoji"
                className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.08] hover:text-white"
              >
                <Smile className="size-4" />
              </button>

              <button
                type="button"
                onClick={() => {
                  setShowStickerPicker((v) => !v);
                  setShowEmojiPicker(false);
                }}
                title="Send Team Sticker"
                aria-label="Send Team Sticker"
                className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.08] hover:text-white"
              >
                <Sticker className="size-4" />
              </button>
            </div>

            <div className="flex items-center gap-3">
              <span className="hidden font-mono text-[10px] text-neutral-500 sm:inline">
                Enter to send · Shift+Enter newline
              </span>

              <button
                type="button"
                disabled={isSending || (!text.trim() && attachedFiles.length === 0)}
                onClick={handleSend}
                aria-label="Send message"
                className="inline-flex size-8 items-center justify-center rounded-md bg-white text-black transition-colors hover:bg-neutral-200 disabled:cursor-not-allowed disabled:bg-white/10 disabled:text-neutral-500"
              >
                {isSending ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <Send className="size-4" />
                )}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Popovers */}
      <EmojiPickerPopover
        isOpen={showEmojiPicker}
        onClose={() => setShowEmojiPicker(false)}
        onSelect={(emoji) => {
          setText((prev) => prev + emoji);
          if (textareaRef.current) textareaRef.current.focus();
        }}
      />

      <StickerPickerPopover
        isOpen={showStickerPicker}
        onClose={() => setShowStickerPicker(false)}
        onSelect={handleSendSticker}
      />
    </div>
  );
}
