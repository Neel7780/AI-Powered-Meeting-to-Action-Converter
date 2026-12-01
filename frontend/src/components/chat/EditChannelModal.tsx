import { useState, useEffect } from 'react';
import { Hash, Lock, X, Loader2, AlertCircle } from 'lucide-react';

import { useChat } from '../../context/ChatContext';
import type { Conversation } from '../../types/chat';

interface EditChannelModalProps {
  isOpen: boolean;
  onClose: () => void;
  channel: Conversation;
}

export default function EditChannelModal({
  isOpen,
  onClose,
  channel,
}: EditChannelModalProps) {
  const { updateChannelDetails } = useChat();

  const isGeneral = channel.name === 'general';

  const [name, setName] = useState(channel.name || '');
  const [topic, setTopic] = useState(channel.topic || '');
  const [description, setDescription] = useState(channel.description || '');
  const [isPrivate, setIsPrivate] = useState(Boolean(channel.is_private));
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isOpen) {
      setName(channel.name || '');
      setTopic(channel.topic || '');
      setDescription(channel.description || '');
      setIsPrivate(Boolean(channel.is_private));
      setError(null);
    }
  }, [isOpen, channel]);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    const cleanName = isGeneral
      ? 'general'
      : name
          .trim()
          .toLowerCase()
          .replace(/\s+/g, '-')
          .replace(/[^a-z0-9_-]/g, '');

    if (!cleanName || cleanName.length < 2) {
      setError('Channel name must be at least 2 characters long.');
      return;
    }

    if (cleanName.length > 80) {
      setError('Channel name cannot exceed 80 characters.');
      return;
    }

    setLoading(true);

    try {
      await updateChannelDetails(channel.id, {
        name: cleanName,
        topic: topic.trim() || undefined,
        description: description.trim() || undefined,
        isPrivate: isGeneral ? false : isPrivate,
      });
      onClose();
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to update channel details.';
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Channel Settings"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-xl border border-white/12 bg-[#0b0b0e] p-6 text-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] pb-4">
          <div className="flex items-center gap-2.5">
            <div className="flex size-9 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-neutral-300">
              {isPrivate ? <Lock className="size-4" /> : <Hash className="size-4" />}
            </div>
            <div>
              <h2 className="text-sm font-semibold text-white">Channel Settings</h2>
              <p className="text-xs text-neutral-400">Edit details for #{channel.name}</p>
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

        {/* Form */}
        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          {error && (
            <div className="flex items-center gap-2 rounded-md border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
              <AlertCircle className="size-4 shrink-0 text-red-400" />
              <span>{error}</span>
            </div>
          )}

          {/* Name Field */}
          <div>
            <label className="field-label">Channel Name</label>
            <div
              className={`flex items-center rounded-md border px-3 py-2 ${
                isGeneral
                  ? 'cursor-not-allowed border-white/[0.06] bg-white/[0.03] text-neutral-500'
                  : 'border-white/10 bg-[#060608] focus-within:border-white/30 focus-within:ring-1 focus-within:ring-white/15'
              }`}
            >
              <span className="text-sm font-semibold text-neutral-500">#</span>
              <input
                type="text"
                required
                disabled={isGeneral}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="channel-name"
                className="ml-2 w-full bg-transparent text-sm text-white outline-none disabled:text-neutral-500"
              />
            </div>
            {isGeneral ? (
              <p className="mt-1.5 text-[11px] font-medium text-amber-300/90">
                The #general channel cannot be renamed.
              </p>
            ) : (
              <p className="mt-1.5 text-[11px] text-neutral-500">
                Lowercase, without spaces or periods (e.g. project-updates).
              </p>
            )}
          </div>

          {/* Topic Field */}
          <div>
            <label className="field-label">
              Topic <span className="font-normal text-neutral-500">(optional)</span>
            </label>
            <input
              type="text"
              maxLength={250}
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="What is this channel about?"
              className="field"
            />
          </div>

          {/* Description Field */}
          <div>
            <label className="field-label">
              Description <span className="font-normal text-neutral-500">(optional)</span>
            </label>
            <textarea
              rows={3}
              maxLength={500}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Give members more context on how to use this channel."
              className="field resize-none"
            />
          </div>

          {/* Privacy Toggle */}
          <div className="rounded-lg border border-white/[0.08] bg-[#08080a] p-3">
            <div className="flex items-center justify-between gap-3">
              <div>
                <span className="text-xs font-semibold text-white">
                  {isPrivate ? 'Private Channel' : 'Public Channel'}
                </span>
                <p className="mt-0.5 text-[11px] text-neutral-400">
                  {isGeneral
                    ? 'The #general channel must remain public for all workspace members.'
                    : isPrivate
                      ? 'Only invited members can view and send messages.'
                      : 'Anyone in this workspace can find and join this channel.'}
                </p>
              </div>

              <label
                className={`relative inline-flex shrink-0 items-center ${
                  isGeneral ? 'cursor-not-allowed opacity-40' : 'cursor-pointer'
                }`}
              >
                <input
                  type="checkbox"
                  disabled={isGeneral}
                  checked={isPrivate}
                  onChange={(e) => setIsPrivate(e.target.checked)}
                  className="peer sr-only"
                />
                <div className="peer h-5 w-9 rounded-full border border-white/10 bg-white/10 after:absolute after:left-[2px] after:top-[2px] after:size-4 after:rounded-full after:bg-neutral-300 after:transition-all after:content-[''] peer-checked:bg-white peer-checked:after:translate-x-full peer-checked:after:bg-black" />
              </label>
            </div>
          </div>

          {/* Buttons */}
          <div className="flex items-center justify-end gap-2 border-t border-white/[0.06] pt-3">
            <button
              type="button"
              disabled={loading}
              onClick={onClose}
              className="rounded-md border border-white/15 px-4 py-2 text-xs font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white"
            >
              Cancel
            </button>

            <button
              type="submit"
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-md bg-white px-4 py-2 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-40"
            >
              {loading ? (
                <>
                  <Loader2 className="size-3.5 animate-spin" />
                  <span>Saving...</span>
                </>
              ) : (
                <span>Save Changes</span>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
