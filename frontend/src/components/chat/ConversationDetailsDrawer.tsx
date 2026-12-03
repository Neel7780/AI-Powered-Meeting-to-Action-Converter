import { useEffect, useRef, useState, useCallback, type MouseEvent } from 'react';
import {
  X,
  Hash,
  Lock,
  FileIcon,
  LogOut,
  Download,
  Loader2,
  Settings,
  UserPlus,
  UserMinus,
  Crown,
  Pin,
  Users,
} from 'lucide-react';

import type { ConversationMember, MessageAttachment } from '../../types/chat';
import { useAuth } from '../../context/AuthContext';
import { useChat } from '../../context/ChatContext';
import { useWorkspace } from '../../context/WorkspaceContext';
import {
  fetchConversationMembers,
  getSignedAttachmentUrl,
  sanitizeAttachmentUrl,
} from '../../services/chatService';
import { sanitizeConversationLabel } from '../../utils/chatHelpers';
import type { DetailsDrawerTab } from '../../pages/WorkspaceChatPage';
import EditChannelModal from './EditChannelModal';
import InviteMemberModal from './InviteMemberModal';

interface ConversationDetailsDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  activeTab?: DetailsDrawerTab;
  onTabChange?: (tab: DetailsDrawerTab) => void;
}

export default function ConversationDetailsDrawer({
  isOpen,
  onClose,
  activeTab: controlledTab,
  onTabChange,
}: ConversationDetailsDrawerProps) {
  const { user } = useAuth();
  const { currentRole } = useWorkspace();
  const {
    activeConversation,
    onlineUsers,
    messages,
    leaveChannel,
    removeChannelMember,
    pinnedMessages,
    unpinMessage,
    isConversationMuted,
    toggleMuteConversation,
  } = useChat();

  const [members, setMembers] = useState<ConversationMember[]>([]);
  const [loadingMembers, setLoadingMembers] = useState(false);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [leaveError, setLeaveError] = useState<string | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [refreshedUrls, setRefreshedUrls] = useState<Record<string, string>>({});
  const refreshAttemptedRef = useRef<Set<string>>(new Set());
  const [internalTab, setInternalTab] = useState<DetailsDrawerTab>('about');

  const activeTab = controlledTab ?? internalTab;
  const setActiveTab = (tab: DetailsDrawerTab) => {
    setInternalTab(tab);
    onTabChange?.(tab);
  };

  // Channel management modals & actions
  const [showEditModal, setShowEditModal] = useState(false);
  const [showInviteModal, setShowInviteModal] = useState(false);
  const [memberToRemove, setMemberToRemove] = useState<ConversationMember | null>(null);
  const [isRemovingMember, setIsRemovingMember] = useState(false);
  const [showConfirmLeave, setShowConfirmLeave] = useState(false);
  const [isLeaving, setIsLeaving] = useState(false);

  const isChannel = activeConversation?.type === 'channel';
  const isGroupDm =
    !isChannel && Boolean(activeConversation?.other_users && activeConversation.other_users.length > 1);
  const isGeneral = activeConversation?.name === 'general';
  const isWorkspaceAdmin = currentRole === 'admin' || currentRole === 'owner';
  const isChannelCreator = activeConversation?.created_by === user?.id;
  const canManageChannel = Boolean(isChannel && (isWorkspaceAdmin || isChannelCreator));

  const getEffectiveUrl = (att: MessageAttachment): string =>
    sanitizeAttachmentUrl(refreshedUrls[att.id] || att.file_url);

  const refreshFileUrl = async (att: MessageAttachment): Promise<string | null> => {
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

  const handleThumbError = async (att: MessageAttachment) => {
    if (!att.storage_path || refreshAttemptedRef.current.has(att.id)) return;
    refreshAttemptedRef.current.add(att.id);
    await refreshFileUrl(att);
  };

  const handleOpenFile = async (e: MouseEvent<HTMLAnchorElement>, att: MessageAttachment) => {
    if (!att.storage_path) return;
    e.preventDefault();
    setFileError(null);
    const freshUrl = await refreshFileUrl(att);
    if (freshUrl) {
      window.open(freshUrl, '_blank', 'noopener,noreferrer');
    } else {
      setFileError('Unable to open this file. It may have been deleted.');
    }
  };

  const loadMembers = useCallback(async () => {
    if (!activeConversation || activeConversation.type !== 'channel') {
      return;
    }
    setLoadingMembers(true);
    setMembersError(null);
    try {
      const data = await fetchConversationMembers(activeConversation.id);
      setMembers(data);
    } catch (err: unknown) {
      console.error('Failed to load conversation members:', err);
      setMembersError(err instanceof Error ? err.message : 'Failed to load members.');
    } finally {
      setLoadingMembers(false);
    }
  }, [activeConversation]);

  useEffect(() => {
    if (!isOpen || !activeConversation || activeConversation.type !== 'channel') {
      return;
    }
    void loadMembers();
  }, [isOpen, activeConversation, loadMembers]);

  if (!isOpen || !activeConversation) return null;

  const handleConfirmRemoveMember = async () => {
    if (!memberToRemove || !activeConversation) return;
    setIsRemovingMember(true);
    setMembersError(null);
    try {
      await removeChannelMember(activeConversation.id, memberToRemove.user_id);
      setMemberToRemove(null);
      await loadMembers();
    } catch (err: unknown) {
      setMembersError(
        err instanceof Error ? err.message : 'Failed to remove member from channel'
      );
    } finally {
      setIsRemovingMember(false);
    }
  };

  const handleConfirmLeave = async () => {
    if (!activeConversation) return;
    setIsLeaving(true);
    setLeaveError(null);
    try {
      await leaveChannel(activeConversation.id);
      setShowConfirmLeave(false);
      onClose();
    } catch (err: unknown) {
      setLeaveError(err instanceof Error ? err.message : 'Failed to leave channel.');
    } finally {
      setIsLeaving(false);
    }
  };

  const allAttachments: MessageAttachment[] = messages.flatMap(
    (m) => m.attachments || []
  );

  return (
    <div className="flex h-full w-full max-w-80 flex-col border-l border-white/[0.07] bg-[#09090c] text-neutral-200 lg:w-80">
      {/* Header */}
      <div className="flex h-14 shrink-0 items-center justify-between border-b border-white/[0.06] px-4">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
          Details
        </h3>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1.5 text-neutral-400 transition-colors hover:bg-white/[0.07] hover:text-white"
          aria-label="Close details panel"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* Tabs */}
      <div className="flex border-b border-white/[0.06] bg-[#070709] text-xs font-medium">
        <button
          type="button"
          onClick={() => setActiveTab('about')}
          className={`flex-1 py-2.5 text-center transition-colors ${
            activeTab === 'about'
              ? 'border-b-2 border-white bg-white/[0.03] font-semibold text-white'
              : 'text-neutral-500 hover:text-neutral-200'
          }`}
        >
          About
        </button>
        {isChannel && (
          <button
            type="button"
            onClick={() => setActiveTab('members')}
            className={`flex-1 py-2.5 text-center transition-colors ${
              activeTab === 'members'
                ? 'border-b-2 border-white bg-white/[0.03] font-semibold text-white'
                : 'text-neutral-500 hover:text-neutral-200'
            }`}
          >
            Members ({members.length})
          </button>
        )}
        <button
          type="button"
          onClick={() => setActiveTab('pinned')}
          className={`flex-1 py-2.5 text-center transition-colors ${
            activeTab === 'pinned'
              ? 'border-b-2 border-white bg-white/[0.03] font-semibold text-white'
              : 'text-neutral-500 hover:text-neutral-200'
          }`}
        >
          Pinned ({pinnedMessages.length})
        </button>
        <button
          type="button"
          onClick={() => setActiveTab('files')}
          className={`flex-1 py-2.5 text-center transition-colors ${
            activeTab === 'files'
              ? 'border-b-2 border-white bg-white/[0.03] font-semibold text-white'
              : 'text-neutral-500 hover:text-neutral-200'
          }`}
        >
          Files ({allAttachments.length})
        </button>
      </div>

      {/* Content */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {activeTab === 'about' && (
          <div className="space-y-4 text-xs">
            <div className="rounded-lg border border-white/[0.08] bg-[#0c0c10] p-3">
              <p className="eyebrow">
                {isChannel ? 'Channel' : isGroupDm ? 'Group Conversation' : 'Direct Message'}
              </p>
              <div className="mt-1.5 flex items-center gap-1.5 text-sm font-semibold text-white">
                {isChannel ? (
                  activeConversation.is_private ? (
                    <Lock className="size-3.5 text-neutral-400" />
                  ) : (
                    <Hash className="size-3.5 text-neutral-400" />
                  )
                ) : isGroupDm ? (
                  <Users className="size-3.5 text-neutral-400" />
                ) : null}
                <span className="truncate">
                  {sanitizeConversationLabel(
                    activeConversation.name,
                    activeConversation.type,
                    isChannel ? 'channel' : isGroupDm ? 'Group Conversation' : 'Direct Message'
                  )}
                </span>
                {isChannel && (
                  <span className="ml-auto rounded border border-white/10 bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-neutral-400">
                    {activeConversation.is_private ? 'Private' : 'Public'}
                  </span>
                )}
              </div>
            </div>

            {isGroupDm && activeConversation.other_users && (
              <div>
                <p className="eyebrow">Participants ({activeConversation.other_users.length + 1})</p>
                <div className="mt-2 space-y-1">
                  {activeConversation.other_users.map((participant) => {
                    const pOnline = onlineUsers.has(participant.id);
                    const pName = participant.display_name || participant.email?.split('@')[0] || 'Member';
                    return (
                      <div
                        key={participant.id}
                        className="flex items-center gap-2 rounded-md border border-white/[0.06] bg-white/[0.02] px-2.5 py-1.5"
                      >
                        <div className="relative shrink-0">
                          <div className="flex size-6 items-center justify-center rounded border border-white/10 bg-[#141418] text-[10px] font-semibold text-white">
                            {pName.charAt(0).toUpperCase()}
                          </div>
                          {pOnline && (
                            <span className="absolute -bottom-0.5 -right-0.5 size-2 rounded-full border border-[#09090c] bg-emerald-400" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-medium text-neutral-200">{pName}</p>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {isChannel && (
              <div className="space-y-3">
                <div>
                  <p className="eyebrow">Topic</p>
                  <p className="mt-1 text-neutral-300">
                    {activeConversation.topic || 'No topic set'}
                  </p>
                </div>

                <div>
                  <p className="eyebrow">Description</p>
                  <p className="mt-1 leading-relaxed text-neutral-400">
                    {activeConversation.description || 'No description provided.'}
                  </p>
                </div>
              </div>
            )}

            <div>
              <p className="eyebrow">Created</p>
              <p className="mt-1 text-neutral-300">
                {new Date(activeConversation.created_at).toLocaleDateString(undefined, {
                  month: 'short',
                  day: 'numeric',
                  year: 'numeric',
                })}
              </p>
            </div>

            {/* Notifications & Muting Toggle */}
            <div className="border-t border-white/[0.06] pt-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <p className="text-xs font-medium text-white">Mute Notifications</p>
                  <p className="text-[11px] text-neutral-500">
                    Silence banners for this conversation
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => toggleMuteConversation(activeConversation.id)}
                  className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border border-white/10 transition-colors ${
                    isConversationMuted(activeConversation.id)
                      ? 'bg-white'
                      : 'bg-white/10'
                  }`}
                  role="switch"
                  aria-checked={isConversationMuted(activeConversation.id)}
                  aria-label="Mute notifications"
                >
                  <span
                    className={`pointer-events-none inline-block size-4 translate-y-[1px] transform rounded-full shadow-sm transition ${
                      isConversationMuted(activeConversation.id)
                        ? 'translate-x-4 bg-black'
                        : 'translate-x-0.5 bg-neutral-300'
                    }`}
                  />
                </button>
              </div>
            </div>

            {isChannel && (
              <div className="space-y-2.5 border-t border-white/[0.06] pt-4">
                {canManageChannel && (
                  <button
                    type="button"
                    onClick={() => setShowEditModal(true)}
                    className="flex w-full items-center justify-center gap-2 rounded-md border border-white/15 bg-white/[0.03] py-2 text-xs font-medium text-white transition-colors hover:border-white/30 hover:bg-white/[0.08]"
                  >
                    <Settings className="size-3.5 text-neutral-400" />
                    <span>Edit Channel Details</span>
                  </button>
                )}

                {leaveError && (
                  <p className="rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1.5 text-[11px] text-red-300">
                    {leaveError}
                  </p>
                )}

                {isGeneral ? (
                  <div className="rounded-md border border-white/[0.06] bg-white/[0.02] p-2.5 text-center text-[11px] text-neutral-500">
                    The #general channel cannot be left.
                  </div>
                ) : showConfirmLeave ? (
                  <div className="space-y-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3">
                    <p className="text-xs font-semibold text-white">
                      Leave #{activeConversation.name}?
                    </p>
                    <p className="text-[11px] text-red-200/80">
                      {activeConversation.is_private
                        ? 'This is a private channel. You will need an invite to rejoin.'
                        : 'You can rejoin anytime from the channel browser.'}
                    </p>
                    <div className="flex items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={isLeaving}
                        onClick={handleConfirmLeave}
                        className="rounded-md bg-red-500/20 px-3 py-1.5 text-xs font-semibold text-red-300 border border-red-500/40 hover:bg-red-500/30 disabled:opacity-50"
                      >
                        {isLeaving ? 'Leaving...' : 'Confirm Leave'}
                      </button>
                      <button
                        type="button"
                        disabled={isLeaving}
                        onClick={() => setShowConfirmLeave(false)}
                        className="rounded-md border border-white/15 px-3 py-1.5 text-xs text-neutral-300 hover:bg-white/[0.06]"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setShowConfirmLeave(true)}
                    className="flex w-full items-center justify-center gap-2 rounded-md border border-red-500/25 bg-red-500/10 py-2 font-medium text-red-300 transition-colors hover:bg-red-500/20"
                  >
                    <LogOut className="size-3.5" />
                    Leave Channel
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {activeTab === 'members' && isChannel && (
          <div className="space-y-3">
            <div className="flex items-center justify-between border-b border-white/[0.06] pb-2">
              <span className="eyebrow">Members ({members.length})</span>
              <button
                type="button"
                onClick={() => setShowInviteModal(true)}
                className="inline-flex items-center gap-1 rounded-md border border-white/15 bg-white/[0.04] px-2 py-1 text-xs font-medium text-white transition-colors hover:border-white/30 hover:bg-white/[0.1]"
              >
                <UserPlus className="size-3.5" />
                <span>Add</span>
              </button>
            </div>

            {memberToRemove && (
              <div className="space-y-2 rounded-lg border border-red-500/30 bg-red-500/10 p-3">
                <p className="text-xs font-semibold text-white">
                  Remove {memberToRemove.profile?.display_name || 'member'}?
                </p>
                <p className="text-[11px] text-red-200/80">
                  They will lose access to #{activeConversation.name}.
                </p>
                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={isRemovingMember}
                    onClick={handleConfirmRemoveMember}
                    className="rounded-md border border-red-500/40 bg-red-500/20 px-2.5 py-1 text-xs font-medium text-red-300 hover:bg-red-500/30 disabled:opacity-50"
                  >
                    {isRemovingMember ? 'Removing...' : 'Remove'}
                  </button>
                  <button
                    type="button"
                    disabled={isRemovingMember}
                    onClick={() => setMemberToRemove(null)}
                    className="rounded-md border border-white/15 px-2.5 py-1 text-xs text-neutral-300 hover:bg-white/[0.06]"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            {loadingMembers ? (
              <div className="flex justify-center py-8">
                <Loader2 className="size-5 animate-spin text-neutral-400" />
              </div>
            ) : membersError ? (
              <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-center text-xs text-red-300">
                {membersError}
              </div>
            ) : members.length === 0 ? (
              <p className="py-6 text-center text-xs text-neutral-500">No members found</p>
            ) : (
              <div className="space-y-1">
                {members.map((m) => {
                  const isOnline = onlineUsers.has(m.user_id);
                  const isCreator = m.user_id === activeConversation.created_by;
                  const isSelf = m.user_id === user?.id;

                  return (
                    <div
                      key={m.user_id}
                      className="group flex items-center justify-between gap-2 rounded-md p-2 transition-colors hover:bg-white/[0.04]"
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-2.5">
                        <div className="relative shrink-0">
                          <div className="flex size-8 items-center justify-center rounded-md border border-white/10 bg-[#141418] text-xs font-semibold text-white">
                            {m.profile?.display_name?.charAt(0).toUpperCase() || 'U'}
                          </div>
                          {isOnline && (
                            <span className="absolute -bottom-0.5 -right-0.5 size-2.5 rounded-full border border-[#09090c] bg-emerald-400" />
                          )}
                        </div>

                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-1.5">
                            <p className="truncate text-xs font-medium text-white">
                              {m.profile?.display_name || 'Member'}
                              {isSelf && ' (You)'}
                            </p>
                            {isCreator && (
                              <span
                                className="inline-flex items-center gap-0.5 rounded border border-amber-500/25 bg-amber-500/10 px-1 py-0.2 font-mono text-[9px] text-amber-300"
                                title="Channel Creator"
                              >
                                <Crown className="size-2.5" />
                                Creator
                              </span>
                            )}
                          </div>
                          <p className="truncate text-[10px] text-neutral-500">
                            {m.profile?.email}
                          </p>
                        </div>
                      </div>

                      {canManageChannel && !isCreator && !isSelf && (
                        <button
                          type="button"
                          onClick={() => setMemberToRemove(m)}
                          className="rounded p-1 text-neutral-500 opacity-0 transition-all hover:bg-red-500/15 hover:text-red-400 group-hover:opacity-100"
                          title={`Remove ${m.profile?.display_name || 'member'}`}
                          aria-label={`Remove ${m.profile?.display_name || 'member'}`}
                        >
                          <UserMinus className="size-3.5" />
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {activeTab === 'pinned' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between border-b border-white/[0.06] pb-2">
              <span className="eyebrow">Pinned Messages ({pinnedMessages.length})</span>
            </div>

            {pinnedMessages.length === 0 ? (
              <div className="py-8 text-center">
                <div className="mx-auto flex size-10 items-center justify-center rounded-lg border border-white/10 bg-white/[0.03] text-neutral-500">
                  <Pin className="size-4" />
                </div>
                <p className="mt-2.5 text-xs font-medium text-neutral-300">
                  No pinned messages
                </p>
                <p className="mt-1 text-[11px] text-neutral-500">
                  Pin important decisions or links from any message menu.
                </p>
              </div>
            ) : (
              <div className="space-y-2">
                {pinnedMessages.map((pin) => (
                  <div
                    key={pin.id}
                    className="rounded-lg border border-white/[0.08] bg-[#0c0c10] p-3 text-xs transition-colors hover:border-white/15"
                  >
                    <div className="mb-1.5 flex items-center justify-between gap-1">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <div className="flex size-5 shrink-0 items-center justify-center rounded border border-white/10 bg-[#16161c] text-[10px] font-semibold text-white">
                          {pin.message_sender_name?.charAt(0).toUpperCase() || 'U'}
                        </div>
                        <span className="truncate text-[11px] font-medium text-white">
                          {pin.message_sender_name || 'Member'}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={() => void unpinMessage(pin.message_id)}
                        className="rounded p-1 text-neutral-500 hover:bg-white/[0.08] hover:text-white"
                        title="Unpin message"
                        aria-label="Unpin message"
                      >
                        <Pin className="size-3.5 text-amber-400" />
                      </button>
                    </div>
                    <p className="line-clamp-4 break-words rounded border border-white/[0.06] bg-[#070709] p-2 text-[11px] leading-relaxed text-neutral-300">
                      {pin.message_content || '(No text content)'}
                    </p>
                    <div className="mt-1.5 flex items-center justify-between font-mono text-[10px] text-neutral-500">
                      <span>by {pin.pinned_by_name || 'Member'}</span>
                      <span>
                        {new Date(pin.pinned_at).toLocaleDateString(undefined, {
                          month: 'short',
                          day: 'numeric',
                        })}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === 'files' && (
          <div>
            {fileError && (
              <p className="mb-2 rounded-md border border-red-500/30 bg-red-500/10 px-2.5 py-1.5 text-[11px] text-red-300">
                {fileError}
              </p>
            )}
            {allAttachments.length === 0 ? (
              <p className="py-8 text-center text-xs text-neutral-500">
                No files or images shared yet
              </p>
            ) : (
              <div className="space-y-2">
                {allAttachments.map((att) => {
                  const safeUrl = getEffectiveUrl(att);
                  if (!safeUrl && !att.storage_path) return null;
                  const isImg = att.file_type.startsWith('image/');
                  return (
                    <a
                      key={att.id}
                      href={safeUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={(e) => void handleOpenFile(e, att)}
                      className="flex items-center gap-2.5 rounded-lg border border-white/[0.08] bg-[#0c0c10] p-2 text-xs transition-colors hover:border-white/20 hover:bg-[#121217]"
                    >
                      {isImg ? (
                        <img
                          src={safeUrl}
                          alt={att.file_name}
                          onError={() => void handleThumbError(att)}
                          className="size-9 rounded border border-white/10 object-cover"
                        />
                      ) : (
                        <div className="flex size-9 shrink-0 items-center justify-center rounded border border-white/10 bg-white/[0.04] text-neutral-300">
                          <FileIcon className="size-4" />
                        </div>
                      )}
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium text-white">
                          {att.file_name}
                        </p>
                        <p className="font-mono text-[10px] text-neutral-500">
                          {(att.file_size / 1024).toFixed(0)} KB
                        </p>
                      </div>
                      <Download className="size-4 shrink-0 text-neutral-400" />
                    </a>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Modals */}
      {isChannel && (
        <>
          <EditChannelModal
            isOpen={showEditModal}
            onClose={() => setShowEditModal(false)}
            channel={activeConversation}
          />
          <InviteMemberModal
            isOpen={showInviteModal}
            onClose={() => setShowInviteModal(false)}
            channelId={activeConversation.id}
            channelName={activeConversation.name || ''}
            existingMemberIds={members.map((m) => m.user_id)}
            onMemberAdded={loadMembers}
          />
        </>
      )}
    </div>
  );
}
