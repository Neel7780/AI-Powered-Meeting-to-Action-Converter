import { useState } from 'react';
import { UserPlus, Search, X, Loader2, Check, AlertCircle } from 'lucide-react';

import { useChat } from '../../context/ChatContext';

interface InviteMemberModalProps {
  isOpen: boolean;
  onClose: () => void;
  channelId: string;
  channelName: string;
  existingMemberIds: string[];
  onMemberAdded?: () => void;
}

export default function InviteMemberModal({
  isOpen,
  onClose,
  channelId,
  channelName,
  existingMemberIds,
  onMemberAdded,
}: InviteMemberModalProps) {
  const { workspaceMembers, addChannelMember } = useChat();

  const [query, setQuery] = useState('');
  const [addingId, setAddingId] = useState<string | null>(null);
  const [addedIds, setAddedIds] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);

  if (!isOpen) return null;

  const currentMemberIds = new Set([...existingMemberIds, ...addedIds]);

  const nonMembers = workspaceMembers.filter((m) => !currentMemberIds.has(m.id));

  const filteredMembers = nonMembers.filter((m) => {
    const q = query.toLowerCase().trim();
    if (!q) return true;
    const name = (m.display_name || '').toLowerCase();
    const email = (m.email || '').toLowerCase();
    return name.includes(q) || email.includes(q);
  });

  const handleAdd = async (userId: string) => {
    setAddingId(userId);
    setError(null);

    try {
      await addChannelMember(channelId, userId);
      setAddedIds((prev) => new Set([...prev, userId]));
      if (onMemberAdded) {
        onMemberAdded();
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to add member to channel');
    } finally {
      setAddingId(null);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Add members"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="flex h-[80vh] max-h-[550px] w-full max-w-md flex-col overflow-hidden rounded-xl border border-white/12 bg-[#0b0b0e] text-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex size-9 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-neutral-300">
              <UserPlus className="size-4" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-white">Add Members</h2>
              <p className="text-xs text-neutral-400">Add workspace members to #{channelName}</p>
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

        {/* Search */}
        <div className="border-b border-white/[0.06] bg-[#08080a] px-6 py-3">
          <div className="flex items-center rounded-md border border-white/10 bg-[#060608] px-3 py-2 transition-colors focus-within:border-white/30 focus-within:ring-1 focus-within:ring-white/15">
            <Search className="size-4 shrink-0 text-neutral-500" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by name or email..."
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

        {/* Error banner */}
        {error && (
          <div className="mx-6 mt-3 flex items-center gap-2 rounded-md border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
            <AlertCircle className="size-4 shrink-0 text-red-400" />
            <span className="flex-1">{error}</span>
          </div>
        )}

        {/* Member list */}
        <div className="flex-1 space-y-2 overflow-y-auto p-6">
          {nonMembers.length === 0 ? (
            <div className="flex flex-col items-center justify-center py-12 text-center">
              <div className="mb-3 flex size-11 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
                <Check className="size-5" />
              </div>
              <p className="text-sm font-semibold text-white">All members already added</p>
              <p className="mt-1 text-xs text-neutral-400">
                Every member in this workspace is already in #{channelName}.
              </p>
            </div>
          ) : filteredMembers.length === 0 ? (
            <div className="py-12 text-center text-xs text-neutral-500">
              No members found matching &quot;{query}&quot;
            </div>
          ) : (
            filteredMembers.map((member) => {
              const isAdding = addingId === member.id;
              const isAdded = addedIds.has(member.id);

              return (
                <div
                  key={member.id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-white/[0.08] bg-[#08080a] p-2.5 transition-colors hover:border-white/20 hover:bg-[#101015]"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <div className="flex size-8 shrink-0 items-center justify-center rounded-md border border-white/10 bg-[#14141a] text-xs font-semibold text-white">
                      {member.display_name?.charAt(0).toUpperCase() ||
                        member.email?.charAt(0).toUpperCase() ||
                        'U'}
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-semibold text-white">
                        {member.display_name || member.email?.split('@')[0] || 'User'}
                      </p>
                      <p className="truncate text-[10px] text-neutral-500">
                        {member.email}
                      </p>
                    </div>
                  </div>

                  <div className="shrink-0">
                    {isAdded ? (
                      <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-300">
                        <Check className="size-3.5" />
                        Added
                      </span>
                    ) : (
                      <button
                        type="button"
                        disabled={isAdding}
                        onClick={() => void handleAdd(member.id)}
                        className="inline-flex items-center gap-1 rounded-md bg-white px-3 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-40"
                      >
                        {isAdding ? (
                          <Loader2 className="size-3 animate-spin" />
                        ) : (
                          'Add'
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
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-white/15 px-4 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white"
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
