import { useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  Check,
  Loader2,
  MessageSquare,
  RefreshCw,
  Search,
  Users,
  X,
} from 'lucide-react';

import { useAuth } from '../../context/AuthContext';
import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import {
  extractErrorMessage,
  filterWorkspaceMembersForDm,
  findExistingDmForUser,
  findExistingGroupDm,
} from '../../utils/chatHelpers';
import ChatModalShell from './ChatModalShell';

interface NewDmModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export default function NewDmModal({ isOpen, onClose }: NewDmModalProps) {
  const { user } = useAuth();
  const { currentWorkspace } = useWorkspace();
  const {
    workspaceMembers,
    loadingMembers,
    membersError,
    conversations,
    onlineUsers,
    openDM,
    createGroupConversation,
    setActiveConversationId,
    refreshConversations,
  } = useChat();

  const [query, setQuery] = useState('');
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [groupName, setGroupName] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [failedAvatars, setFailedAvatars] = useState<Record<string, boolean>>({});

  // Reset picker selections whenever modal closes or the active workspace changes
  // so member selections never leak across workspaces.
  useEffect(() => {
    setQuery('');
    setSelectedUserIds([]);
    setGroupName('');
    setError('');
    setIsSubmitting(false);
  }, [isOpen, currentWorkspace?.id]);

  const eligibleMembers = useMemo(
    () => filterWorkspaceMembersForDm(workspaceMembers, user?.id, ''),
    [workspaceMembers, user?.id]
  );

  const filteredMembers = useMemo(
    () => filterWorkspaceMembersForDm(workspaceMembers, user?.id, query),
    [workspaceMembers, user?.id, query]
  );

  const isGroup = selectedUserIds.length >= 2;
  const existingSingleDm = useMemo(
    () =>
      selectedUserIds.length === 1
        ? findExistingDmForUser(conversations, selectedUserIds[0])
        : null,
    [conversations, selectedUserIds]
  );
  const existingGroupDm = useMemo(
    () => (isGroup ? findExistingGroupDm(conversations, selectedUserIds) : null),
    [conversations, isGroup, selectedUserIds]
  );

  const toggleSelectUser = (userId: string) => {
    setError('');
    setSelectedUserIds((prev) =>
      prev.includes(userId) ? prev.filter((id) => id !== userId) : [...prev, userId]
    );
  };

  const removeSelectedUser = (userId: string) => {
    setSelectedUserIds((prev) => prev.filter((id) => id !== userId));
  };

  const handleOpenExisting = (convId: string) => {
    setActiveConversationId(convId);
    onClose();
  };

  const handleSubmit = async () => {
    if (selectedUserIds.length === 0) return;

    // Avoid creating duplicate group conversations if an exact-participant group DM exists
    if (isGroup && existingGroupDm && !groupName.trim()) {
      handleOpenExisting(existingGroupDm.id);
      return;
    }

    setIsSubmitting(true);
    setError('');

    try {
      if (selectedUserIds.length === 1) {
        if (existingSingleDm) {
          setActiveConversationId(existingSingleDm.id);
        } else {
          await openDM(selectedUserIds[0]);
        }
      } else {
        await createGroupConversation({
          participantIds: selectedUserIds,
          name: groupName.trim() || undefined,
        });
      }
      onClose();
    } catch (err: unknown) {
      setError(extractErrorMessage(err, 'Failed to start conversation.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  const primaryActionLabel = isGroup
    ? existingGroupDm && !groupName.trim()
      ? 'Open Existing Group'
      : `Create Group (${selectedUserIds.length})`
    : existingSingleDm
      ? 'Open Direct Message'
      : 'Start Direct Message';

  return (
    <ChatModalShell
      isOpen={isOpen}
      onClose={onClose}
      ariaLabel="New message"
      maxWidthClass="max-w-lg"
      containerClassName="flex max-h-[88vh] flex-col p-5 sm:p-6"
      disableClose={isSubmitting}
    >
      {/* Header */}
      <div className="flex items-center justify-between border-b border-white/[0.08] pb-3.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-white/[0.04] text-neutral-300">
            {isGroup ? <Users className="size-4" /> : <MessageSquare className="size-4" />}
          </div>
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-white">
              {isGroup ? 'Create Group Conversation' : 'New Message'}
            </h2>
            <p className="truncate text-[11px] text-neutral-400">
              {currentWorkspace?.name
                ? `Message members in ${currentWorkspace.name}`
                : 'Select one person for a DM or multiple for a group chat'}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          disabled={isSubmitting}
          className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white disabled:opacity-40"
          aria-label="Close modal"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* Submission or Workspace Member Fetch Errors */}
      {(error || membersError) && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
          <AlertCircle className="mt-0.5 size-4 shrink-0 text-red-400" />
          <div className="min-w-0 flex-1">
            <p>{error || membersError}</p>
            {membersError && !error && (
              <button
                type="button"
                onClick={() => void refreshConversations()}
                className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-white px-2.5 py-1 text-[11px] font-semibold text-black transition-colors hover:bg-neutral-200"
              >
                <RefreshCw className="size-3" />
                Retry
              </button>
            )}
          </div>
        </div>
      )}

      {/* Selected Member Pills */}
      {selectedUserIds.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {selectedUserIds.map((id) => {
            const mem = workspaceMembers.find((m) => m.id === id);
            const displayName = mem?.display_name || mem?.email?.split('@')[0] || 'Member';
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

      {/* Existing Group DM Hint Banner */}
      {isGroup && existingGroupDm && (
        <div className="mt-3 flex items-center justify-between gap-3 rounded-lg border border-white/15 bg-white/[0.04] px-3 py-2 text-xs">
          <div className="min-w-0">
            <p className="font-medium text-white">Existing group chat found</p>
            <p className="truncate text-[11px] text-neutral-400">
              {existingGroupDm.name || 'Group conversation'} already includes these members.
            </p>
          </div>
          <button
            type="button"
            onClick={() => handleOpenExisting(existingGroupDm.id)}
            className="shrink-0 rounded-md border border-white/15 bg-white/[0.06] px-2.5 py-1 text-[11px] font-medium text-white transition-colors hover:bg-white/[0.12]"
          >
            Open
          </button>
        </div>
      )}

      {/* Optional Group Name Input when 2+ members are chosen */}
      {isGroup && (
        <div className="mt-3">
          <label className="field-label">Group Name (Optional)</label>
          <input
            type="text"
            value={groupName}
            onChange={(e) => setGroupName(e.target.value)}
            placeholder="e.g. Sprint 2 Triage"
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
          placeholder="Search workspace members by name or email..."
          aria-label="Search workspace members"
          className="ml-2 w-full bg-transparent text-xs text-white placeholder-neutral-500 outline-none"
          autoFocus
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

      {/* Members List */}
      <div className="mt-3 min-h-[12rem] flex-1 space-y-1 overflow-y-auto pr-0.5">
        {loadingMembers && workspaceMembers.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-12 text-neutral-400">
            <Loader2 className="size-5 animate-spin text-neutral-300" />
            <p className="mt-2 font-mono text-[11px] uppercase tracking-wider text-neutral-500">
              Loading workspace members
            </p>
          </div>
        ) : filteredMembers.length === 0 ? (
          <div className="flex flex-col items-center justify-center px-4 py-12 text-center">
            <div className="mb-2 flex size-10 items-center justify-center rounded-lg border border-white/10 bg-white/[0.03] text-neutral-500">
              <Users className="size-4" />
            </div>
            <p className="text-xs font-semibold text-white">
              {query.trim()
                ? `No members match "${query.trim()}"`
                : eligibleMembers.length === 0
                  ? 'No other members in this workspace yet'
                  : 'No matching workspace members'}
            </p>
            <p className="mt-1 max-w-xs text-[11px] text-neutral-500">
              {query.trim()
                ? 'Check the spelling or search by email address.'
                : 'Invite teammates to this workspace to message them directly.'}
            </p>
            {query.trim() && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="mt-3 rounded-md border border-white/15 px-3 py-1 text-[11px] font-medium text-neutral-200 transition-colors hover:bg-white/[0.06]"
              >
                Clear search
              </button>
            )}
          </div>
        ) : (
          filteredMembers.map((member) => {
            const isOnline = onlineUsers.has(member.id);
            const isSelected = selectedUserIds.includes(member.id);
            const existingDm = findExistingDmForUser(conversations, member.id);
            const showAvatarImage = Boolean(member.avatar_url && !failedAvatars[member.id]);

            return (
              <button
                key={member.id}
                type="button"
                onClick={() => toggleSelectUser(member.id)}
                className={`flex w-full items-center justify-between gap-3 rounded-lg border p-2.5 text-left transition-colors ${
                  isSelected
                    ? 'border-white/20 bg-white/[0.08] text-white'
                    : 'border-transparent text-neutral-300 hover:border-white/[0.08] hover:bg-white/[0.04]'
                }`}
              >
                <div className="flex min-w-0 items-center gap-3">
                  <div className="relative shrink-0">
                    {showAvatarImage ? (
                      <img
                        src={member.avatar_url || ''}
                        alt={member.display_name || member.email || 'Workspace member'}
                        className="size-9 rounded-lg border border-white/10 object-cover"
                        onError={() =>
                          setFailedAvatars((prev) => ({ ...prev, [member.id]: true }))
                        }
                      />
                    ) : (
                      <div className="flex size-9 items-center justify-center rounded-lg border border-white/10 bg-[#14141a] text-xs font-semibold text-white">
                        {member.display_name?.charAt(0).toUpperCase() || 'U'}
                      </div>
                    )}
                    {isOnline && (
                      <span
                        className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full border border-[#0b0b0e] bg-emerald-400"
                        title="Online"
                      />
                    )}
                  </div>

                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-xs font-semibold text-white">
                        {member.display_name}
                      </p>
                      {existingDm && (
                        <span className="shrink-0 rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-neutral-400">
                          Existing chat
                        </span>
                      )}
                    </div>
                    <p className="truncate text-[11px] text-neutral-500">
                      {member.email || 'Workspace member'}
                    </p>
                  </div>
                </div>

                <div className="flex shrink-0 items-center">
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

      {/* Footer / Submit Action */}
      <div className="mt-4 flex items-center justify-between gap-3 border-t border-white/[0.06] pt-3.5">
        <span className="font-mono text-[11px] text-neutral-500">
          {selectedUserIds.length === 0
            ? 'Select 1 person for DM or 2+ for a group'
            : isGroup
              ? `${selectedUserIds.length} members selected`
              : '1 member selected'}
        </span>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={isSubmitting}
            className="rounded-md border border-white/15 px-3.5 py-1.5 text-xs font-medium text-neutral-300 transition-colors hover:bg-white/[0.06] hover:text-white disabled:opacity-40"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={selectedUserIds.length === 0 || isSubmitting}
            onClick={() => void handleSubmit()}
            className="inline-flex items-center gap-2 rounded-md bg-white px-4 py-1.5 text-xs font-semibold text-black transition-colors hover:bg-neutral-200 disabled:opacity-40"
          >
            {isSubmitting && <Loader2 className="size-3.5 animate-spin" />}
            {primaryActionLabel}
          </button>
        </div>
      </div>
    </ChatModalShell>
  );
}
