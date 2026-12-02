import { useState } from 'react';
import { Search, X, Loader2, MessageSquare, Users, Check } from 'lucide-react';

import { useAuth } from '../../context/AuthContext';
import { useChat } from '../../context/ChatContext';

interface NewDmModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function NewDmModal({ isOpen, onClose }: NewDmModalProps) {
  const { user } = useAuth();
  const { workspaceMembers, onlineUsers, openDM, createGroupConversation } = useChat();

  const [query, setQuery] = useState('');
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [groupName, setGroupName] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState('');

  if (!isOpen) return null;

  const eligibleMembers = workspaceMembers.filter((m) => m.id !== user?.id);

  const filteredMembers = eligibleMembers.filter((m) => {
    const q = query.trim().toLowerCase();
    if (!q) return true;
    return (
      (m.display_name && m.display_name.toLowerCase().includes(q)) ||
      (m.email && m.email.toLowerCase().includes(q))
    );
  });

  const toggleSelectUser = (userId: string) => {
    setSelectedUserIds((prev) =>
      prev.includes(userId) ? prev.filter((id) => id !== userId) : [...prev, userId]
    );
  };

  const removeSelectedUser = (userId: string) => {
    setSelectedUserIds((prev) => prev.filter((id) => id !== userId));
  };

  const handleSubmit = async () => {
    if (selectedUserIds.length === 0) return;
    setIsSubmitting(true);
    setError('');

    try {
      if (selectedUserIds.length === 1) {
        await openDM(selectedUserIds[0]);
      } else {
        await createGroupConversation({
          participantIds: selectedUserIds,
          name: groupName.trim() || undefined,
        });
      }
      onClose();
      setSelectedUserIds([]);
      setGroupName('');
      setQuery('');
    } catch (err: unknown) {
      const message =
        err instanceof Error ? err.message : 'Failed to start conversation.';
      setError(message);
    } finally {
      setIsSubmitting(false);
    }
  };

  const isGroup = selectedUserIds.length >= 2;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="New conversation"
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
              {isGroup ? <Users className="size-4" /> : <MessageSquare className="size-4" />}
            </div>
            <h2 className="text-sm font-semibold text-white">
              {isGroup ? 'New Group Conversation' : 'Direct Messages'}
            </h2>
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

        {error && (
          <div className="mt-3 rounded-md border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-300">
            {error}
          </div>
        )}

        {/* Selected Member Pills */}
        {selectedUserIds.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {selectedUserIds.map((id) => {
              const mem = workspaceMembers.find((m) => m.id === id);
              const displayName = mem?.display_name || mem?.email?.split('@')[0] || 'User';
              return (
                <span
                  key={id}
                  className="inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/[0.08] px-2.5 py-1 text-xs font-medium text-white"
                >
                  {displayName}
                  <button
                    type="button"
                    onClick={() => removeSelectedUser(id)}
                    className="rounded-full p-0.5 text-neutral-400 hover:bg-white/10 hover:text-white"
                    aria-label={`Remove ${displayName}`}
                  >
                    <X className="size-3" />
                  </button>
                </span>
              );
            })}
          </div>
        )}

        {/* Optional Group Name Input when 2+ members are chosen */}
        {isGroup && (
          <div className="mt-3">
            <input
              type="text"
              value={groupName}
              onChange={(e) => setGroupName(e.target.value)}
              placeholder="Group name (optional)..."
              maxLength={80}
              className="field text-xs"
            />
          </div>
        )}

        {/* Member Search */}
        <div className="mt-3 flex items-center rounded-md border border-white/10 bg-[#060608] px-3 py-2 transition-colors focus-within:border-white/30 focus-within:ring-1 focus-within:ring-white/15">
          <Search className="size-4 shrink-0 text-neutral-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by name or email..."
            className="ml-2 w-full bg-transparent text-xs text-white placeholder-neutral-500 outline-none"
            autoFocus
          />
        </div>

        {/* Members List */}
        <div className="mt-3 max-h-60 space-y-1 overflow-y-auto">
          {filteredMembers.length === 0 ? (
            <div className="p-6 text-center text-xs text-neutral-500">
              No matching workspace members found.
            </div>
          ) : (
            filteredMembers.map((member) => {
              const isOnline = onlineUsers.has(member.id);
              const isSelected = selectedUserIds.includes(member.id);

              return (
                <button
                  key={member.id}
                  type="button"
                  onClick={() => toggleSelectUser(member.id)}
                  className={`flex w-full items-center justify-between rounded-md border p-2.5 text-left transition-colors ${
                    isSelected
                      ? 'border-white/20 bg-white/[0.08] text-white'
                      : 'border-transparent text-neutral-300 hover:bg-white/[0.04]'
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className="relative">
                      <div className="flex size-9 items-center justify-center rounded-lg border border-white/10 bg-[#14141a] text-xs font-semibold text-white">
                        {member.display_name?.charAt(0).toUpperCase() || 'U'}
                      </div>
                      {isOnline && (
                        <span className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full border border-[#0b0b0e] bg-emerald-400" />
                      )}
                    </div>

                    <div>
                      <p className="text-xs font-semibold text-white">
                        {member.display_name}
                      </p>
                      <p className="text-[11px] text-neutral-500">{member.email}</p>
                    </div>
                  </div>

                  <div className="flex items-center">
                    {isSelected ? (
                      <div className="flex size-5 items-center justify-center rounded-full bg-white text-black">
                        <Check className="size-3.5" />
                      </div>
                    ) : (
                      <div className="size-5 rounded-full border border-white/20" />
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>

        {/* Footer / Submit Button */}
        {selectedUserIds.length > 0 && (
          <div className="mt-4 flex justify-end border-t border-white/[0.06] pt-3">
            <button
              type="button"
              disabled={isSubmitting}
              onClick={handleSubmit}
              className="inline-flex items-center gap-2 rounded-md bg-white px-4 py-2 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-40"
            >
              {isSubmitting && <Loader2 className="size-3.5 animate-spin" />}
              {isGroup
                ? `Start Group Chat (${selectedUserIds.length} members)`
                : 'Start Direct Message'}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
