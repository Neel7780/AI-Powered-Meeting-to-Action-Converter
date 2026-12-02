import { useState } from 'react';
import { Hash, Lock, X, Loader2 } from 'lucide-react';

import { useChat } from '../../context/ChatContext';

interface CreateChannelModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function CreateChannelModal({
  isOpen,
  onClose,
}: CreateChannelModalProps) {
  const { createChannel } = useChat();

  const [name, setName] = useState('');
  const [topic, setTopic] = useState('');
  const [description, setDescription] = useState('');
  const [isPrivate, setIsPrivate] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanName = name.trim().toLowerCase().replace(/\s+/g, '-').replace(/[^a-z0-9_-]/g, '');

    if (!cleanName) {
      setError('Please provide a valid channel name.');
      return;
    }

    setLoading(true);
    setError('');

    try {
      await createChannel({
        name: cleanName,
        topic: topic.trim() || undefined,
        description: description.trim() || undefined,
        isPrivate,
      });

      onClose();
      setName('');
      setTopic('');
      setDescription('');
      setIsPrivate(false);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to create channel.';
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Create a channel"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-md rounded-xl border border-white/12 bg-[#0b0b0e] p-6 text-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-white/[0.08] pb-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex size-8 items-center justify-center rounded-md border border-white/10 bg-white/[0.04] text-neutral-300">
              {isPrivate ? <Lock className="size-4" /> : <Hash className="size-4" />}
            </div>
            <h2 className="text-sm font-semibold text-white">Create a channel</h2>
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

        <form onSubmit={handleSubmit} className="mt-4 space-y-4">
          {error && (
            <div className="rounded-md border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
              {error}
            </div>
          )}

          <div>
            <label className="field-label">Channel Name</label>
            <div className="flex items-center rounded-md border border-white/10 bg-[#060608] px-3 py-2 transition-colors focus-within:border-white/30 focus-within:ring-1 focus-within:ring-white/15">
              <span className="text-sm font-semibold text-neutral-500">#</span>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. sprint-retrospective"
                className="ml-2 w-full bg-transparent text-sm text-white placeholder-neutral-500 outline-none"
              />
            </div>
            <p className="mt-1.5 text-[11px] text-neutral-500">
              Lowercase letters, numbers, dashes, or underscores.
            </p>
          </div>

          <div>
            <label className="field-label">Topic (Optional)</label>
            <input
              type="text"
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="What is this channel about?"
              className="field"
            />
          </div>

          <div>
            <label className="field-label">Description (Optional)</label>
            <textarea
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Provide context or purpose for members"
              className="field resize-none"
            />
          </div>

          {/* Visibility toggle */}
          <label className="flex cursor-pointer items-start justify-between gap-3 rounded-lg border border-white/[0.08] bg-[#08080a] p-3 transition-colors hover:border-white/15">
            <div>
              <p className="text-xs font-semibold text-white">
                {isPrivate ? 'Private Channel' : 'Public Channel'}
              </p>
              <p className="mt-0.5 text-[11px] text-neutral-400">
                {isPrivate
                  ? 'Only invited members can view this channel and its messages.'
                  : 'Anyone in the workspace can view and join this channel.'}
              </p>
            </div>
            <input
              type="checkbox"
              checked={isPrivate}
              onChange={(e) => setIsPrivate(e.target.checked)}
              className="mt-0.5 size-4 rounded border-white/20 bg-[#060608] accent-white"
            />
          </label>

          <div className="flex justify-end gap-2 border-t border-white/[0.06] pt-3">
            <button
              type="button"
              onClick={onClose}
              className="rounded-md border border-white/15 px-4 py-2 text-xs font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={loading || !name.trim()}
              className="inline-flex items-center gap-2 rounded-md bg-white px-4 py-2 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-40"
            >
              {loading && <Loader2 className="size-3.5 animate-spin" />}
              Create Channel
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
