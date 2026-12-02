import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import type { RealtimeChannel } from '@supabase/supabase-js';

import { supabase } from '../lib/supabase';
import { useAuth } from './AuthContext';
import { useWorkspace } from './WorkspaceContext';
import type {
  Conversation,
  WorkspaceMessage,
  UserProfile,
  MessageAttachment,
  MessageReaction,
  ChannelDiscoveryItem,
  ChatMessageSearchResult,
  PinnedMessageItem,
  ChatNotificationItem,
  PersistentMentionNotification,
} from '../types/workspaceChat';
import * as chatService from '../services/chatService';
import { getStickerLabel } from '../components/chat/stickers';
import {
  buildMentionNotificationTitle,
  buildParentPreview,
  createWorkspaceLoadController,
  enrichWorkspaceConversations,
  extractErrorMessage,
  getOldestMessageCursor,
  isUserMentionedInContent,
  mergeUniqueMentionNotification,
  reconcileUnreadCounts,
  resolveActiveConversationId,
  sanitizeConversationLabel,
} from '../utils/chatHelpers';

interface ChatContextType {
  conversations: Conversation[];
  activeConversation: Conversation | null;
  activeConversationId: string | null;
  setActiveConversationId: (id: string | null) => void;
  messages: WorkspaceMessage[];
  loadingConversations: boolean;
  loadingMessages: boolean;
  loadingOlderMessages: boolean;
  hasMoreMessages: boolean;
  conversationsError: string | null;
  messagesError: string | null;
  workspaceMembers: UserProfile[];
  loadingMembers: boolean;
  membersError: string | null;
  onlineUsers: Set<string>;
  typingUsers: Record<string, string>; // userId -> displayName
  unreadCounts: Record<string, number>;
  searchQuery: string;
  setSearchQuery: (q: string) => void;
  loadOlderMessages: () => Promise<void>;
  retryLoadMessages: () => Promise<void>;
  sendMessage: (
    content: string,
    options?: {
      parentId?: string | null;
      isSticker?: boolean;
      attachments?: Array<{
        fileName: string;
        fileUrl: string;
        fileType: string;
        fileSize: number;
        storagePath: string;
      }>;
    }
  ) => Promise<void>;
  retrySendMessage: (tempId: string) => Promise<void>;
  editMessage: (messageId: string, newContent: string) => Promise<void>;
  deleteMessage: (messageId: string) => Promise<void>;
  toggleReaction: (messageId: string, emoji: string) => Promise<void>;
  createChannel: (params: {
    name: string;
    topic?: string;
    description?: string;
    isPrivate: boolean;
  }) => Promise<Conversation>;
  createGroupConversation: (params: {
    participantIds: string[];
    name?: string;
  }) => Promise<Conversation>;
  openDM: (targetUserId: string) => Promise<string>;
  joinChannel: (conversationId: string) => Promise<void>;
  joinPublicChannel: (channelId: string) => Promise<void>;
  leaveChannel: (conversationId: string) => Promise<void>;
  updateChannelDetails: (
    channelId: string,
    params: { name?: string; topic?: string; description?: string; isPrivate?: boolean }
  ) => Promise<Conversation>;
  addChannelMember: (channelId: string, userId: string) => Promise<void>;
  removeChannelMember: (channelId: string, userId: string) => Promise<void>;
  discoverPublicChannels: (query?: string) => Promise<ChannelDiscoveryItem[]>;
  searchMessages: (query: string, conversationId?: string) => Promise<ChatMessageSearchResult[]>;
  pinnedMessages: PinnedMessageItem[];
  loadingPins: boolean;
  pinMessage: (messageId: string) => Promise<void>;
  unpinMessage: (messageId: string) => Promise<void>;
  refreshPins: () => Promise<void>;
  mutedConversationIds: Set<string>;
  toggleMuteConversation: (conversationId: string) => void;
  isConversationMuted: (conversationId: string) => boolean;
  toastNotifications: ChatNotificationItem[];
  dismissToast: (id: string) => void;
  mentionNotifications: PersistentMentionNotification[];
  loadingMentionNotifications: boolean;
  mentionNotificationsError: string | null;
  unreadMentionCount: number;
  highlightedMessageId: string | null;
  jumpToMessage: (conversationId: string, messageId?: string | null, notificationId?: string | null) => void;
  markMentionRead: (notificationId: string) => Promise<void>;
  markAllMentionsRead: () => Promise<void>;
  retryLoadMentionNotifications: () => Promise<void>;
  sendTypingIndicator: () => void;
  refreshConversations: () => Promise<void>;
  refreshMembers: () => Promise<void>;
}

const ChatContext = createContext<ChatContextType | undefined>(undefined);

export function ChatProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const { currentWorkspace } = useWorkspace();

  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<WorkspaceMessage[]>([]);
  const [loadingConversations, setLoadingConversations] = useState(false);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [loadingOlderMessages, setLoadingOlderMessages] = useState(false);
  const [hasMoreMessages, setHasMoreMessages] = useState(false);
  const [conversationsError, setConversationsError] = useState<string | null>(null);
  const [messagesError, setMessagesError] = useState<string | null>(null);
  const [workspaceMembers, setWorkspaceMembers] = useState<UserProfile[]>([]);
  const [loadingMembers, setLoadingMembers] = useState(false);
  const [membersError, setMembersError] = useState<string | null>(null);
  const [onlineUsers, setOnlineUsers] = useState<Set<string>>(new Set());
  const [typingUsers, setTypingUsers] = useState<Record<string, string>>({});
  const [unreadCounts, setUnreadCounts] = useState<Record<string, number>>({});
  const [searchQuery, setSearchQuery] = useState('');
  const [pinnedMessages, setPinnedMessages] = useState<PinnedMessageItem[]>([]);
  const [loadingPins, setLoadingPins] = useState(false);
  const [mutedConversationIds, setMutedConversationIds] = useState<Set<string>>(new Set());
  const [toastNotifications, setToastNotifications] = useState<ChatNotificationItem[]>([]);
  const [mentionNotifications, setMentionNotifications] = useState<PersistentMentionNotification[]>([]);
  const [loadingMentionNotifications, setLoadingMentionNotifications] = useState(false);
  const [mentionNotificationsError, setMentionNotificationsError] = useState<string | null>(null);
  const [highlightedMessageId, setHighlightedMessageId] = useState<string | null>(null);

  // Refs for tracking active subscriptions and latest state without tearing down channels
  const typingTimeoutRef = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const highlightTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const seenMentionMessageIdsRef = useRef<Set<string>>(new Set());
  const clickedMentionMessageIdsRef = useRef<Set<string>>(new Set());
  const activeWorkspaceKeyRef = useRef<string>('');
  const activeConversationChannelRef = useRef<RealtimeChannel | null>(null);
  const workspacePresenceChannelRef = useRef<RealtimeChannel | null>(null);
  const typingBroadcastChannelRef = useRef<RealtimeChannel | null>(null);
  const workspaceMembersRef = useRef<UserProfile[]>([]);
  const conversationsRef = useRef<Conversation[]>([]);
  const messagesRef = useRef<WorkspaceMessage[]>([]);
  const activeConversationIdRef = useRef<string | null>(null);
  const mutedRef = useRef<Set<string>>(new Set());
  const failedMessagesRef = useRef<
    Record<
      string,
      {
        content: string;
        options?: {
          parentId?: string | null;
          isSticker?: boolean;
          attachments?: Array<{
            fileName: string;
            fileUrl: string;
            fileType: string;
            fileSize: number;
            storagePath: string;
          }>;
        };
      }
    >
  >({});

  const resolvedConversations = useMemo(
    () => enrichWorkspaceConversations(conversations, user?.id, workspaceMembers),
    [conversations, user?.id, workspaceMembers]
  );

  useEffect(() => {
    workspaceMembersRef.current = workspaceMembers;
  }, [workspaceMembers]);

  useEffect(() => {
    conversationsRef.current = resolvedConversations;
  }, [resolvedConversations]);

  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  useEffect(() => {
    mutedRef.current = mutedConversationIds;
  }, [mutedConversationIds]);

  // Load muted conversation IDs on workspace / user change
  useEffect(() => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    if (!wsId || !userId) {
      setMutedConversationIds(new Set());
      return;
    }
    const key = `actionpulse_chat_muted_${wsId}_${userId}`;
    try {
      const raw = localStorage.getItem(key);
      if (raw) {
        setMutedConversationIds(new Set(JSON.parse(raw)));
      } else {
        setMutedConversationIds(new Set());
      }
    } catch {
      setMutedConversationIds(new Set());
    }
  }, [currentWorkspace?.id, user?.id]);

  const toggleMuteConversation = useCallback((convId: string) => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    setMutedConversationIds((prev) => {
      const next = new Set(prev);
      if (next.has(convId)) {
        next.delete(convId);
      } else {
        next.add(convId);
      }
      if (wsId && userId) {
        try {
          localStorage.setItem(`actionpulse_chat_muted_${wsId}_${userId}`, JSON.stringify(Array.from(next)));
        } catch (err) {
          console.error('Failed to save muted conversations:', err);
        }
      }
      return next;
    });
  }, [currentWorkspace?.id, user?.id]);

  const isConversationMuted = useCallback((convId: string) => {
    return mutedConversationIds.has(convId);
  }, [mutedConversationIds]);

  const dismissToast = useCallback((id: string) => {
    setToastNotifications((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToastNotification = useCallback((item: ChatNotificationItem) => {
    setToastNotifications((prev) => {
      if (item.message_id && prev.some((t) => t.message_id === item.message_id && t.is_mention === item.is_mention)) {
        return prev;
      }
      return [...prev.slice(-3), item];
    });
    setTimeout(() => {
      setToastNotifications((prev) => prev.filter((t) => t.id !== item.id));
    }, 6000);
  }, []);

  const selectActiveConversation = useCallback((id: string | null) => {
    activeConversationIdRef.current = id;
    setActiveConversationId(id);
  }, []);

  const markMentionRead = useCallback(async (notificationId: string) => {
    if (!notificationId) return;
    if (notificationId.startsWith('rt-')) {
      const msgId = notificationId.slice(3);
      if (msgId) clickedMentionMessageIdsRef.current.add(msgId);
    }

    const nowIso = new Date().toISOString();
    let previousState: PersistentMentionNotification | undefined;
    setMentionNotifications((prev) =>
      prev.map((n) => {
        if (n.id === notificationId) {
          previousState = n;
          return { ...n, is_read: true, read_at: n.read_at || nowIso };
        }
        return n;
      })
    );

    if (notificationId.startsWith('rt-')) return;
    setMentionNotificationsError(null);
    try {
      await chatService.markMentionNotificationRead(notificationId);
    } catch (err: unknown) {
      console.error('Failed to mark mention notification as read:', err);
      if (previousState) {
        const revert = previousState;
        setMentionNotifications((prev) =>
          prev.map((n) => (n.id === notificationId ? revert : n))
        );
      }
      setMentionNotificationsError(
        extractErrorMessage(err, 'Failed to update notification read status.')
      );
    }
  }, []);

  const markAllMentionsRead = useCallback(async () => {
    const nowIso = new Date().toISOString();
    let previousUnreadIds = new Set<string>();
    setMentionNotifications((prev) => {
      previousUnreadIds = new Set(prev.filter((n) => !n.is_read).map((n) => n.id));
      prev.forEach((n) => {
        if (!n.is_read && n.message_id) clickedMentionMessageIdsRef.current.add(n.message_id);
      });
      return prev.map((n) => (n.is_read ? n : { ...n, is_read: true, read_at: n.read_at || nowIso }));
    });
    setMentionNotificationsError(null);
    try {
      await chatService.markAllMentionNotificationsRead(currentWorkspace?.id);
    } catch (err: unknown) {
      console.error('Failed to mark all mention notifications as read:', err);
      setMentionNotifications((prev) =>
        prev.map((n) =>
          previousUnreadIds.has(n.id) ? { ...n, is_read: false, read_at: null } : n
        )
      );
      setMentionNotificationsError(
        extractErrorMessage(err, 'Failed to mark notifications as read.')
      );
    }
  }, [currentWorkspace?.id]);

  const jumpToMessage = useCallback(
    (conversationId: string, messageId?: string | null, notificationId?: string | null) => {
      if (messageId) {
        clickedMentionMessageIdsRef.current.add(messageId);
      }
      if (notificationId) {
        void markMentionRead(notificationId);
      } else if (messageId) {
        const matched = mentionNotifications.find((n) => n.message_id === messageId && !n.is_read);
        if (matched) {
          void markMentionRead(matched.id);
        }
      }
      if (conversationId) {
        selectActiveConversation(conversationId);
      }
      if (highlightTimeoutRef.current) {
        clearTimeout(highlightTimeoutRef.current);
      }
      if (messageId) {
        setHighlightedMessageId(messageId);
        highlightTimeoutRef.current = setTimeout(() => {
          setHighlightedMessageId(null);
        }, 4500);
      } else {
        setHighlightedMessageId(null);
      }
    },
    [markMentionRead, mentionNotifications, selectActiveConversation]
  );

  const unreadMentionCount = useMemo(
    () => mentionNotifications.filter((n) => !n.is_read).length,
    [mentionNotifications]
  );

  const activeConversation =
    resolvedConversations.find((c) => c.id === activeConversationId) || null;

  const workspaceControllerRef = useRef<ReturnType<typeof createWorkspaceLoadController> | null>(
    null
  );

  const resetWorkspaceScopedState = useCallback(() => {
    workspaceMembersRef.current = [];
    setWorkspaceMembers([]);
    setLoadingMembers(false);
    setMembersError(null);
    conversationsRef.current = [];
    setConversations([]);
    selectActiveConversation(null);
    messagesRef.current = [];
    setMessages([]);
    setHasMoreMessages(false);
    setLoadingMessages(false);
    setLoadingOlderMessages(false);
    setUnreadCounts({});
    setOnlineUsers(new Set());
    setTypingUsers({});
    setPinnedMessages([]);
    setLoadingPins(false);
    setConversationsError(null);
    setMessagesError(null);
    setSearchQuery('');
    setToastNotifications([]);
    setMentionNotifications([]);
    setLoadingMentionNotifications(false);
    setMentionNotificationsError(null);
    setHighlightedMessageId(null);
    seenMentionMessageIdsRef.current.clear();
    clickedMentionMessageIdsRef.current.clear();
    if (highlightTimeoutRef.current) {
      clearTimeout(highlightTimeoutRef.current);
      highlightTimeoutRef.current = null;
    }
    failedMessagesRef.current = {};
  }, [selectActiveConversation]);

  const getWorkspaceController = useCallback(() => {
    if (!workspaceControllerRef.current) {
      workspaceControllerRef.current = createWorkspaceLoadController(
        {
          fetchWorkspaceMembers: chatService.fetchWorkspaceMembers,
          fetchWorkspaceConversations: chatService.fetchWorkspaceConversations,
          fetchInitialUnreadCounts: chatService.fetchInitialUnreadCounts,
          getActiveConversationId: () => activeConversationIdRef.current,
          isDocumentHidden: () => typeof document !== 'undefined' && document.hidden,
          resolveActiveConversationId,
          reconcileUnreadCounts,
        },
        {
          resetWorkspaceState: resetWorkspaceScopedState,
          setWorkspaceMembers: (members) => {
            workspaceMembersRef.current = members;
            setWorkspaceMembers(members);
          },
          setLoadingMembers,
          setMembersError,
          setConversations: (convList) => {
            conversationsRef.current = convList;
            setConversations(convList);
          },
          selectActiveConversation,
          updateUnreadCounts: setUnreadCounts,
          setLoadingConversations,
          setConversationsError,
          onMembersError: (err) => {
            console.error('Error loading workspace members:', err);
          },
          onWorkspaceLoadError: (err) => {
            console.error('Error loading chat workspace data:', err);
          },
        }
      );
    }
    return workspaceControllerRef.current;
  }, [resetWorkspaceScopedState, selectActiveConversation]);

  const loadMentionNotificationsForActiveWorkspace = useCallback(async () => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    const wsKey = wsId && userId ? `${wsId}:${userId}` : '';
    if (!wsId || !userId) return;

    setLoadingMentionNotifications(true);
    setMentionNotificationsError(null);
    try {
      const persistentMentions = await chatService.fetchMentionNotifications(wsId);
      if (activeWorkspaceKeyRef.current === wsKey) {
        setMentionNotifications((prev) => {
          let next = prev;
          for (const item of [...persistentMentions].reverse()) {
            next = mergeUniqueMentionNotification(next, item);
          }
          return next;
        });
      }
    } catch (err: unknown) {
      if (activeWorkspaceKeyRef.current === wsKey) {
        console.error('Error loading persistent mention notifications:', err);
        setMentionNotificationsError(
          extractErrorMessage(err, 'Failed to load @mention notifications.')
        );
      }
    } finally {
      if (activeWorkspaceKeyRef.current === wsKey) {
        setLoadingMentionNotifications(false);
      }
    }
  }, [currentWorkspace?.id, user?.id]);

  // 1. Load workspace members, conversations, initial unread counts, and mention notifications when workspace changes
  const loadWorkspaceData = useCallback(async () => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    const wsKey = wsId && userId ? `${wsId}:${userId}` : '';
    activeWorkspaceKeyRef.current = wsKey;

    await Promise.all([
      getWorkspaceController().load(wsId, userId),
      loadMentionNotificationsForActiveWorkspace(),
    ]);
  }, [
    currentWorkspace?.id,
    user?.id,
    getWorkspaceController,
    loadMentionNotificationsForActiveWorkspace,
  ]);

  const refreshMembers = useCallback(async () => {
    await getWorkspaceController().refreshMembers(currentWorkspace?.id, user?.id);
  }, [currentWorkspace?.id, user?.id, getWorkspaceController]);

  useEffect(() => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    activeWorkspaceKeyRef.current = wsId && userId ? `${wsId}:${userId}` : '';
    const controller = getWorkspaceController();
    controller.syncWorkspace(wsId, userId);
    void loadWorkspaceData();
    return () => {
      controller.invalidatePending();
    };
  }, [currentWorkspace?.id, user?.id, getWorkspaceController, loadWorkspaceData]);

  // Mark active conversation read when user returns to a hidden tab
  useEffect(() => {
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible' && activeConversationIdRef.current) {
        const activeId = activeConversationIdRef.current;
        void chatService.markConversationRead(activeId);
        setUnreadCounts((prev) => (prev[activeId] ? { ...prev, [activeId]: 0 } : prev));
      }
    };

    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      document.removeEventListener('visibilitychange', handleVisibilityChange);
    };
  }, []);

  // 2. Presence & Workspace-level Realtime Subscriptions
  useEffect(() => {
    const wsId = currentWorkspace?.id;
    const userId = user?.id;
    if (!wsId || !userId) return;

    let isCancelled = false;
    let presenceChannel: RealtimeChannel | null = null;
    let convSubscription: RealtimeChannel | null = null;
    let notifSubscription: RealtimeChannel | null = null;

    const triggerBrowserNotification = (title: string, body: string) => {
      if (
        typeof document !== 'undefined' &&
        document.hidden &&
        typeof window !== 'undefined' &&
        'Notification' in window &&
        window.Notification.permission === 'granted'
      ) {
        try {
          new window.Notification(title, { body });
        } catch {
          // ignore Notification constructor errors in restricted browsers
        }
      }
    };

    const setupWorkspaceRealtime = async () => {
      try {
        await supabase.realtime.setAuth();
      } catch (err) {
        console.debug('Failed to set Realtime auth token:', err);
      }

      if (isCancelled) return;

      // Private Presence Channel (authorized via realtime.messages RLS)
      const channelName = `presence:${wsId}`;
      presenceChannel = supabase.channel(channelName, {
        config: {
          private: true,
          presence: { key: userId },
        },
      });

      presenceChannel
        .on('presence', { event: 'sync' }, () => {
          if (isCancelled || !presenceChannel) return;
          const state = presenceChannel.presenceState();
          const activeIds = new Set<string>();
          Object.keys(state).forEach((key) => activeIds.add(key));
          setOnlineUsers(activeIds);
        })
        .on('presence', { event: 'join' }, ({ key }) => {
          if (isCancelled) return;
          setOnlineUsers((prev) => new Set(prev).add(key));
        })
        .on('presence', { event: 'leave' }, ({ key }) => {
          if (isCancelled) return;
          setOnlineUsers((prev) => {
            const updated = new Set(prev);
            updated.delete(key);
            return updated;
          });
        })
        .subscribe(async (status) => {
          if (status === 'SUBSCRIBED' && presenceChannel && !isCancelled) {
            await presenceChannel.track({
              user_id: userId,
              online_at: new Date().toISOString(),
            });
          }
        });

      workspacePresenceChannelRef.current = presenceChannel;

      // Workspace Conversation Changes & Workspace-wide Unread Counter (RLS-scoped to accessible conversations)
      convSubscription = supabase
        .channel(`conv_changes:${wsId}`)
        .on(
          'postgres_changes',
          {
            event: '*',
            schema: 'public',
            table: 'conversations',
            filter: `workspace_id=eq.${wsId}`,
          },
          () => {
            void loadWorkspaceData();
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'messages',
            filter: `workspace_id=eq.${wsId}`,
          },
          (payload) => {
            const incoming = payload.new as {
              id?: string;
              conversation_id?: string;
              sender_id?: string;
              content?: string;
              is_sticker?: boolean;
              deleted_at?: string | null;
              created_at?: string;
            };
            if (!incoming?.conversation_id || incoming.deleted_at) return;
            if (incoming.sender_id === userId) return;

            const cid = incoming.conversation_id;
            const sender = workspaceMembersRef.current.find((m) => m.id === incoming.sender_id);
            const conv = conversationsRef.current.find((c) => c.id === cid);
            const senderName = sender?.display_name || sender?.email?.split('@')[0] || 'A member';
            const convDisplayName = conv
              ? sanitizeConversationLabel(
                  conv.name,
                  conv.type,
                  conv.type === 'dm' ? senderName : 'channel'
                )
              : 'channel';
            const isGroupDm = Boolean(
              conv?.type === 'dm' && conv.other_users && conv.other_users.length >= 2
            );
            const isMentionableScope = !conv || conv.type === 'channel' || isGroupDm;
            const isMention = Boolean(
              isMentionableScope &&
                !incoming.is_sticker &&
                isUserMentionedInContent(incoming.content, user)
            );

            const isCurrentlyViewing =
              cid === activeConversationIdRef.current && !document.hidden;
            if (!isCurrentlyViewing) {
              setUnreadCounts((prev) => ({
                ...prev,
                [cid]: (prev[cid] || 0) + 1,
              }));
            }

            if (isMention) {
              const msgId = incoming.id || `${cid}-${Date.now()}`;
              const mentionTitle = buildMentionNotificationTitle(
                senderName,
                convDisplayName,
                conv?.type || 'channel'
              );
              const snippet = incoming.content || 'Mentioned you in chat';

              setMentionNotifications((prev) =>
                mergeUniqueMentionNotification(prev, {
                  id: `rt-${msgId}`,
                  user_id: userId,
                  workspace_id: wsId,
                  conversation_id: cid,
                  conversation_name: convDisplayName,
                  conversation_type: conv?.type || 'channel',
                  message_id: msgId,
                  sender_id: incoming.sender_id || null,
                  sender_name: senderName,
                  sender_avatar: sender?.avatar_url || null,
                  event_type: 'chat_mention',
                  title: mentionTitle,
                  body: snippet,
                  is_read: false,
                  read_at: null,
                  created_at: incoming.created_at || new Date().toISOString(),
                })
              );

              if (!seenMentionMessageIdsRef.current.has(msgId)) {
                seenMentionMessageIdsRef.current.add(msgId);
                pushToastNotification({
                  id: `toast-mention-${msgId}`,
                  conversation_id: cid,
                  conversation_name: conv?.type === 'dm' ? convDisplayName : `#${convDisplayName}`,
                  message_id: msgId,
                  sender_name: senderName,
                  title: mentionTitle,
                  content: snippet,
                  is_mention: true,
                  created_at: incoming.created_at || new Date().toISOString(),
                });
                triggerBrowserNotification(mentionTitle, snippet);
              }
              return;
            }

            // Ordinary new DM / channel message toast (suppressed when viewing or muted)
            if (!isCurrentlyViewing && !mutedRef.current.has(cid)) {
              const convName = conv?.type === 'dm' ? convDisplayName : `#${convDisplayName}`;
              const bodyText =
                incoming.content ||
                (incoming.is_sticker ? 'Sent a sticker' : 'Sent an attachment');

              pushToastNotification({
                id: `toast-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
                conversation_id: cid,
                conversation_name: convName,
                message_id: incoming.id || null,
                sender_name: senderName,
                content: bodyText,
                is_mention: false,
                created_at: incoming.created_at || new Date().toISOString(),
              });
            }
          }
        )
        .subscribe();

      // Persistent Mention Notifications Realtime Subscription (scoped strictly to current user)
      notifSubscription = supabase
        .channel(`chat_notifications:${userId}:${wsId}`)
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'notifications',
            filter: `user_id=eq.${userId}`,
          },
          (payload) => {
            if (isCancelled) return;
            const row = payload.new as {
              id?: string;
              user_id?: string;
              workspace_id?: string | null;
              conversation_id?: string | null;
              message_id?: string | null;
              sender_id?: string | null;
              event_type?: string;
              title?: string | null;
              body?: string | null;
              read_at?: string | null;
              created_at?: string;
            };
            if (!row?.id || row.event_type !== 'chat_mention') return;
            if (row.workspace_id && row.workspace_id !== wsId) return;

            const cid = row.conversation_id || '';
            const conv = cid ? conversationsRef.current.find((c) => c.id === cid) : undefined;
            const sender = row.sender_id
              ? workspaceMembersRef.current.find((m) => m.id === row.sender_id)
              : undefined;
            const senderName = sender?.display_name || sender?.email?.split('@')[0] || 'Teammate';
            const convDisplayName = conv
              ? sanitizeConversationLabel(conv.name, conv.type, 'channel')
              : 'channel';
            const title =
              row.title?.trim() ||
              buildMentionNotificationTitle(senderName, convDisplayName, conv?.type || 'channel');
            const snippet = row.body || 'Mentioned you';

            const wasAlreadyClicked = Boolean(
              row.message_id && clickedMentionMessageIdsRef.current.has(row.message_id)
            );
            const effectiveReadAt =
              row.read_at || (wasAlreadyClicked ? new Date().toISOString() : null);

            const persistentItem: PersistentMentionNotification = {
              id: row.id,
              user_id: userId,
              workspace_id: row.workspace_id || wsId,
              conversation_id: row.conversation_id || null,
              conversation_name: convDisplayName,
              conversation_type: conv?.type || 'channel',
              message_id: row.message_id || null,
              sender_id: row.sender_id || null,
              sender_name: senderName,
              sender_avatar: sender?.avatar_url || null,
              event_type: 'chat_mention',
              title,
              body: snippet,
              is_read: Boolean(effectiveReadAt),
              read_at: effectiveReadAt,
              created_at: row.created_at || new Date().toISOString(),
            };

            setMentionNotifications((prev) => mergeUniqueMentionNotification(prev, persistentItem));

            if (wasAlreadyClicked && !row.read_at) {
              void markMentionRead(row.id);
            }

            const dedupeKey = row.message_id || row.id;
            if (
              cid &&
              !effectiveReadAt &&
              !seenMentionMessageIdsRef.current.has(dedupeKey)
            ) {
              seenMentionMessageIdsRef.current.add(dedupeKey);
              pushToastNotification({
                id: `toast-mention-${dedupeKey}`,
                notification_id: row.id,
                conversation_id: cid,
                conversation_name: conv?.type === 'dm' ? convDisplayName : `#${convDisplayName}`,
                message_id: row.message_id || null,
                sender_name: senderName,
                title,
                content: snippet,
                is_mention: true,
                created_at: persistentItem.created_at,
              });
              triggerBrowserNotification(title, snippet);
            }
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'UPDATE',
            schema: 'public',
            table: 'notifications',
            filter: `user_id=eq.${userId}`,
          },
          (payload) => {
            if (isCancelled) return;
            const row = payload.new as {
              id?: string;
              event_type?: string;
              read_at?: string | null;
            };
            if (!row?.id || row.event_type !== 'chat_mention') return;
            setMentionNotifications((prev) =>
              prev.map((n) =>
                n.id === row.id
                  ? { ...n, is_read: Boolean(row.read_at), read_at: row.read_at || null }
                  : n
              )
            );
          }
        )
        .subscribe();
    };

    void setupWorkspaceRealtime();

    return () => {
      isCancelled = true;
      presenceChannel?.unsubscribe();
      convSubscription?.unsubscribe();
      notifSubscription?.unsubscribe();
      workspacePresenceChannelRef.current = null;
    };
  }, [currentWorkspace?.id, user, loadWorkspaceData, pushToastNotification, markMentionRead]);

  // Helper to load latest page of messages for a conversation
  const fetchLatestMessages = useCallback(async (convId: string) => {
    setLoadingMessages(true);
    setMessagesError(null);
    try {
      const { messages: latest, hasMore } = await chatService.fetchConversationMessages(convId, {
        limit: 50,
      });
      if (activeConversationIdRef.current === convId) {
        setMessages(latest);
        setHasMoreMessages(hasMore);
      }
    } catch (err: unknown) {
      console.error('Error fetching messages:', err);
      if (activeConversationIdRef.current === convId) {
        setMessagesError(
          extractErrorMessage(err, 'Failed to load messages for this conversation.')
        );
      }
    } finally {
      if (activeConversationIdRef.current === convId) {
        setLoadingMessages(false);
      }
    }
  }, []);

  const refreshPins = useCallback(async () => {
    const activeId = activeConversationIdRef.current;
    if (!activeId) {
      setPinnedMessages([]);
      return;
    }
    setLoadingPins(true);
    try {
      const pins = await chatService.fetchPinnedMessages(activeId);
      if (activeConversationIdRef.current === activeId) {
        setPinnedMessages(pins);
      }
    } catch (err) {
      console.debug('Failed to fetch pinned messages:', err);
    } finally {
      if (activeConversationIdRef.current === activeId) {
        setLoadingPins(false);
      }
    }
  }, []);

  const pinMessage = useCallback(
    async (messageId: string) => {
      await chatService.pinMessage(messageId);
      await refreshPins();
    },
    [refreshPins]
  );

  const unpinMessage = useCallback(
    async (messageId: string) => {
      await chatService.unpinMessage(messageId);
      await refreshPins();
    },
    [refreshPins]
  );

  const retryLoadMessages = useCallback(async () => {
    if (!activeConversationId) return;
    await fetchLatestMessages(activeConversationId);
  }, [activeConversationId, fetchLatestMessages]);

  const loadOlderMessages = useCallback(async () => {
    if (!activeConversationId || loadingOlderMessages || !hasMoreMessages) return;
    const beforeCursor = getOldestMessageCursor(messagesRef.current);
    if (!beforeCursor) return;

    setLoadingOlderMessages(true);
    try {
      const { messages: older, hasMore } = await chatService.fetchConversationMessages(
        activeConversationId,
        {
          limit: 50,
          beforeCursor,
        }
      );
      if (activeConversationIdRef.current === activeConversationId) {
        setMessages((prev) => {
          const existingIds = new Set(prev.map((m) => m.id));
          const uniqueOlder = older.filter((m) => !existingIds.has(m.id));
          return [...uniqueOlder, ...prev];
        });
        setHasMoreMessages(hasMore);
      }
    } catch (err: unknown) {
      console.error('Error loading older messages:', err);
      if (activeConversationIdRef.current === activeConversationId) {
        setMessagesError(extractErrorMessage(err, 'Failed to load older messages.'));
      }
    } finally {
      if (activeConversationIdRef.current === activeConversationId) {
        setLoadingOlderMessages(false);
      }
    }
  }, [activeConversationId, loadingOlderMessages, hasMoreMessages]);

  // 3. Load messages & subscribe to Realtime when active conversation changes
  useEffect(() => {
    const userId = user?.id;
    if (!activeConversationId || !userId) {
      setMessages([]);
      setHasMoreMessages(false);
      setMessagesError(null);
      return;
    }

    let isSubscribed = true;
    let convChannel: RealtimeChannel | null = null;
    let typingChannel: RealtimeChannel | null = null;

    setHasMoreMessages(false);
    void fetchLatestMessages(activeConversationId);
    void refreshPins();

    // Mark as read
    void chatService.markConversationRead(activeConversationId);
    setUnreadCounts((prev) => ({ ...prev, [activeConversationId]: 0 }));

    const setupConversationRealtime = async () => {
      try {
        await supabase.realtime.setAuth();
      } catch (err) {
        console.debug('Failed to set Realtime auth token:', err);
      }

      if (!isSubscribed) return;

      // 4. Subscribe to Realtime messages, attachments, and reactions for active conversation
      convChannel = supabase
        .channel(`chat_messages:${activeConversationId}`)
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'messages',
            filter: `conversation_id=eq.${activeConversationId}`,
          },
          async (payload) => {
            const newMsg = payload.new as WorkspaceMessage;
            const senderProfile = workspaceMembersRef.current.find(
              (m) => m.id === newMsg.sender_id
            ) || {
              id: newMsg.sender_id,
              display_name: 'Member',
              email: '',
              avatar_url: null,
            };

            let hydratedParent: WorkspaceMessage['parent'] = null;
            if (newMsg.parent_id) {
              const localParent = messagesRef.current.find((m) => m.id === newMsg.parent_id);
              if (localParent) {
                hydratedParent = buildParentPreview(
                  {
                    id: localParent.id,
                    content: localParent.content,
                    deleted_at: localParent.deleted_at,
                    is_sticker: localParent.is_sticker,
                    sender_name: localParent.sender?.display_name || 'Member',
                  },
                  getStickerLabel
                );
              } else {
                hydratedParent = await chatService.fetchMessageParentPreview(newMsg.parent_id);
              }
            }

            if (!isSubscribed) return;

            const formattedMsg: WorkspaceMessage = {
              ...newMsg,
              sender: senderProfile,
              parent: hydratedParent,
              attachments: newMsg.attachments || [],
              reactions: newMsg.reactions || [],
            };

            setMessages((prev) => {
              if (prev.some((m) => m.id === newMsg.id)) return prev;
              return [...prev, formattedMsg];
            });

            if (!document.hidden) {
              void chatService.markConversationRead(activeConversationId);
            }
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'UPDATE',
            schema: 'public',
            table: 'messages',
            filter: `conversation_id=eq.${activeConversationId}`,
          },
          (payload) => {
            const updated = payload.new as Partial<WorkspaceMessage> & { id: string };
            setMessages((prev) =>
              prev.map((msg) => {
                if (msg.id !== updated.id) return msg;
                const merged = { ...msg, ...updated };
                if (merged.deleted_at) {
                  merged.attachments = [];
                }
                return merged;
              })
            );
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'message_attachments',
            filter: `conversation_id=eq.${activeConversationId}`,
          },
          async (payload) => {
            const newAtt = payload.new as MessageAttachment;
            if (!newAtt?.message_id) return;

            let signedUrl = chatService.sanitizeAttachmentUrl(newAtt.file_url);
            if (newAtt.storage_path) {
              try {
                signedUrl = await chatService.getSignedAttachmentUrl(newAtt.storage_path);
              } catch (err) {
                console.debug('Failed to sign realtime attachment:', err);
              }
            }

            if (!isSubscribed) return;

            const resolvedAttachment: MessageAttachment = {
              ...newAtt,
              file_url: chatService.sanitizeAttachmentUrl(signedUrl),
            };

            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== resolvedAttachment.message_id || m.deleted_at) return m;
                const existing = m.attachments || [];
                if (existing.some((a) => a.id === resolvedAttachment.id)) return m;
                return { ...m, attachments: [...existing, resolvedAttachment] };
              })
            );
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'INSERT',
            schema: 'public',
            table: 'message_reactions',
            filter: `conversation_id=eq.${activeConversationId}`,
          },
          (payload) => {
            const reactionRow = payload.new as MessageReaction;
            if (!reactionRow?.message_id) return;

            setMessages((prev) =>
              prev.map((m) => {
                if (m.id !== reactionRow.message_id) return m;
                const existing = m.reactions || [];
                if (existing.some((r) => r.id === reactionRow.id)) return m;
                return { ...m, reactions: [...existing, reactionRow] };
              })
            );
          }
        )
        .on(
          'postgres_changes',
          {
            event: 'DELETE',
            schema: 'public',
            table: 'message_reactions',
          },
          (payload) => {
            // Under RLS, Realtime DELETE payloads only carry primary key (id) and are not filterable by non-PK columns
            const deletedReactionId = (payload.old as { id?: string })?.id;
            if (!deletedReactionId) return;

            setMessages((prev) =>
              prev.map((m) => {
                if (!m.reactions || !m.reactions.some((r) => r.id === deletedReactionId)) {
                  return m;
                }
                return {
                  ...m,
                  reactions: m.reactions.filter((r) => r.id !== deletedReactionId),
                };
              })
            );
          }
        )
        .on(
          'postgres_changes',
          {
            event: '*',
            schema: 'public',
            table: 'conversation_pins',
            filter: `conversation_id=eq.${activeConversationId}`,
          },
          () => {
            void refreshPins();
          }
        )
        .subscribe();

      activeConversationChannelRef.current = convChannel;

      // 5. Private Broadcast channel for typing indicators (authorized via realtime.messages RLS)
      typingChannel = supabase.channel(`typing:${activeConversationId}`, {
        config: {
          private: true,
        },
      });
      typingChannel
        .on('broadcast', { event: 'typing' }, ({ payload }) => {
          if (!payload?.userId || payload.userId === userId) return;

          const knownMember = workspaceMembersRef.current.find((m) => m.id === payload.userId);
          const resolvedName = knownMember?.display_name || payload.displayName || 'Someone';

          setTypingUsers((prev) => ({
            ...prev,
            [payload.userId]: resolvedName,
          }));

          if (typingTimeoutRef.current[payload.userId]) {
            clearTimeout(typingTimeoutRef.current[payload.userId]);
          }

          typingTimeoutRef.current[payload.userId] = setTimeout(() => {
            setTypingUsers((prev) => {
              const next = { ...prev };
              delete next[payload.userId];
              return next;
            });
          }, 2500);
        })
        .subscribe();

      typingBroadcastChannelRef.current = typingChannel;
    };

    void setupConversationRealtime();

    return () => {
      isSubscribed = false;
      convChannel?.unsubscribe();
      typingChannel?.unsubscribe();
      activeConversationChannelRef.current = null;
      typingBroadcastChannelRef.current = null;
      setTypingUsers({});
      Object.values(typingTimeoutRef.current).forEach((t) => clearTimeout(t));
      typingTimeoutRef.current = {};
    };
  }, [activeConversationId, user?.id, fetchLatestMessages]);

  // Send typing indicator
  const sendTypingIndicator = useCallback(() => {
    if (!typingBroadcastChannelRef.current || !user) return;
    const displayName =
      user.user_metadata?.display_name || user.user_metadata?.full_name || user.email?.split('@')[0] || 'User';

    typingBroadcastChannelRef.current.send({
      type: 'broadcast',
      event: 'typing',
      payload: {
        userId: user.id,
        displayName,
      },
    });
  }, [user]);

  const dispatchMentionsWithRetry = useCallback(
    async (messageId: string, msgContent: string, isSticker?: boolean) => {
      if (isSticker || !msgContent.includes('@')) return;
      const result = await chatService.triggerMessageMentionNotifications(messageId);
      if (!result.ok && result.error) {
        setMentionNotificationsError(result.error);
      }
    },
    []
  );

  // Send message action with optimistic updates and failure recovery
  const sendMessage = async (
    content: string,
    options?: {
      parentId?: string | null;
      isSticker?: boolean;
      attachments?: Array<{
        fileName: string;
        fileUrl: string;
        fileType: string;
        fileSize: number;
        storagePath: string;
      }>;
    }
  ) => {
    if (!currentWorkspace || !activeConversationId || !user) return;
    const targetConvId = activeConversationId;
    const tempId = `opt-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const currentUserProfile: UserProfile = {
      id: user.id,
      display_name:
        user.user_metadata?.display_name || user.user_metadata?.full_name || user.email?.split('@')[0] || 'You',
      email: user.email || '',
      avatar_url: user.user_metadata?.avatar_url || null,
    };

    let hydratedParent: WorkspaceMessage['parent'] = null;
    if (options?.parentId) {
      const localParent = messagesRef.current.find((m) => m.id === options.parentId);
      if (localParent) {
        hydratedParent = buildParentPreview(
          {
            id: localParent.id,
            content: localParent.content,
            deleted_at: localParent.deleted_at,
            is_sticker: localParent.is_sticker,
            sender_name: localParent.sender?.display_name || 'Member',
          },
          getStickerLabel
        );
      }
    }

    const optimisticMsg: WorkspaceMessage = {
      id: tempId,
      conversation_id: targetConvId,
      workspace_id: currentWorkspace.id,
      sender_id: user.id,
      parent_id: options?.parentId || null,
      content,
      is_sticker: Boolean(options?.isSticker),
      edited_at: null,
      deleted_at: null,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      sender: currentUserProfile,
      attachments: (options?.attachments || []).map((att, idx) => ({
        id: `temp-att-${idx}`,
        message_id: tempId,
        conversation_id: targetConvId,
        workspace_id: currentWorkspace.id,
        file_name: att.fileName,
        file_url: att.fileUrl,
        file_type: att.fileType,
        file_size: att.fileSize,
        storage_path: att.storagePath,
        created_at: new Date().toISOString(),
      })),
      reactions: [],
      parent: hydratedParent,
      isOptimistic: true,
      hasFailed: false,
    };

    // Optimistically show message immediately
    setMessages((prev) => [...prev, optimisticMsg]);

    try {
      const sent = await chatService.sendMessage({
        workspaceId: currentWorkspace.id,
        conversationId: targetConvId,
        senderId: user.id,
        content,
        parentId: options?.parentId,
        isSticker: options?.isSticker,
        attachments: options?.attachments,
      });

      if (sent) {
        void dispatchMentionsWithRetry(sent.id, content, options?.isSticker);
      }
      if (sent && activeConversationIdRef.current === targetConvId) {
        const messageWithParent: WorkspaceMessage = {
          ...sent,
          parent: hydratedParent,
          isOptimistic: false,
          hasFailed: false,
        };
        setMessages((prev) => {
          const filtered = prev.filter((m) => m.id !== tempId);
          if (filtered.some((m) => m.id === messageWithParent.id)) return filtered;
          return [...filtered, messageWithParent];
        });
        delete failedMessagesRef.current[tempId];
      }
    } catch (err) {
      console.error('Failed to send message:', err);
      failedMessagesRef.current[tempId] = { content, options };
      setMessages((prev) =>
        prev.map((m) => (m.id === tempId ? { ...m, isOptimistic: false, hasFailed: true } : m))
      );
    }
  };

  const retrySendMessage = useCallback(
    async (tempId: string) => {
      const item = failedMessagesRef.current[tempId];
      if (!item || !currentWorkspace || !user) return;
      const targetConvId = activeConversationIdRef.current;
      if (!targetConvId) return;

      setMessages((prev) =>
        prev.map((m) => (m.id === tempId ? { ...m, isOptimistic: true, hasFailed: false } : m))
      );

      try {
        const sent = await chatService.sendMessage({
          workspaceId: currentWorkspace.id,
          conversationId: targetConvId,
          senderId: user.id,
          content: item.content,
          parentId: item.options?.parentId,
          isSticker: item.options?.isSticker,
          attachments: item.options?.attachments,
        });

        if (sent) {
          void dispatchMentionsWithRetry(sent.id, item.content, item.options?.isSticker);
        }
        if (sent && activeConversationIdRef.current === targetConvId) {
          setMessages((prev) =>
            prev.map((m) => (m.id === tempId ? { ...sent, isOptimistic: false, hasFailed: false } : m))
          );
          delete failedMessagesRef.current[tempId];
        }
      } catch (err) {
        console.error('Retry send message failed:', err);
        setMessages((prev) =>
          prev.map((m) => (m.id === tempId ? { ...m, isOptimistic: false, hasFailed: true } : m))
        );
      }
    },
    [currentWorkspace, user, dispatchMentionsWithRetry]
  );

  const editMessage = async (messageId: string, newContent: string) => {
    await chatService.editMessage(messageId, newContent);
  };

  const deleteMessage = async (messageId: string) => {
    await chatService.deleteMessage(messageId);
    const deletedAt = new Date().toISOString();
    setMessages((prev) =>
      prev.map((msg) =>
        msg.id === messageId
          ? {
              ...msg,
              deleted_at: msg.deleted_at || deletedAt,
              content: 'This message was deleted.',
              attachments: [],
            }
          : msg
      )
    );
  };

  const toggleReaction = async (messageId: string, emoji: string) => {
    if (!currentWorkspace || !activeConversationId || !user) return;
    await chatService.toggleReaction({
      messageId,
      conversationId: activeConversationId,
      workspaceId: currentWorkspace.id,
      userId: user.id,
      emoji,
    });
  };

  const createChannel = async (params: {
    name: string;
    topic?: string;
    description?: string;
    isPrivate: boolean;
  }) => {
    if (!currentWorkspace || !user) throw new Error('No active workspace');
    const newChan = await chatService.createChannel({
      workspaceId: currentWorkspace.id,
      name: params.name,
      topic: params.topic,
      description: params.description,
      isPrivate: params.isPrivate,
      createdBy: user.id,
    });

    await loadWorkspaceData();
    selectActiveConversation(newChan.id);
    return newChan;
  };

  const createGroupConversation = useCallback(
    async (params: { participantIds: string[]; name?: string }) => {
      if (!currentWorkspace) throw new Error('No active workspace');
      const conv = await chatService.createGroupConversation({
        workspaceId: currentWorkspace.id,
        participantIds: params.participantIds,
        name: params.name,
      });
      await loadWorkspaceData();
      selectActiveConversation(conv.id);
      return conv;
    },
    [currentWorkspace, loadWorkspaceData, selectActiveConversation]
  );

  const searchMessages = useCallback(
    async (query: string, conversationId?: string) => {
      if (!currentWorkspace) return [];
      return chatService.searchWorkspaceMessages(currentWorkspace.id, query, conversationId);
    },
    [currentWorkspace]
  );

  const openDM = async (targetUserId: string): Promise<string> => {
    if (!currentWorkspace || !user) throw new Error('No active workspace');
    const dmId = await chatService.getOrCreateDM(currentWorkspace.id, targetUserId);
    await loadWorkspaceData();
    selectActiveConversation(dmId);
    return dmId;
  };

  const joinChannel = async (conversationId: string) => {
    if (!user) return;
    await chatService.joinChannel(conversationId, user.id);
    await loadWorkspaceData();
  };

  const joinPublicChannel = async (channelId: string) => {
    await chatService.joinPublicChannel(channelId);
    await loadWorkspaceData();
    selectActiveConversation(channelId);
  };

  const leaveChannel = async (conversationId: string) => {
    if (!user) return;
    await chatService.leaveChannel(conversationId, user.id);
    await loadWorkspaceData();
    const currentList = conversationsRef.current;
    const general = currentList.find((c) => c.name === 'general' && c.id !== conversationId);
    if (general) {
      selectActiveConversation(general.id);
    } else {
      const remaining = currentList.find((c) => c.id !== conversationId);
      selectActiveConversation(remaining ? remaining.id : null);
    }
  };

  const updateChannelDetails = async (
    channelId: string,
    params: { name?: string; topic?: string; description?: string; isPrivate?: boolean }
  ) => {
    const updated = await chatService.updateChannelDetails(channelId, params);
    setConversations((prev) =>
      prev.map((c) => (c.id === channelId ? { ...c, ...updated } : c))
    );
    return updated;
  };

  const addChannelMember = async (channelId: string, userId: string) => {
    await chatService.addChannelMember(channelId, userId);
  };

  const removeChannelMember = async (channelId: string, userId: string) => {
    await chatService.removeChannelMember(channelId, userId);
    if (user && userId === user.id) {
      await loadWorkspaceData();
      const general = conversations.find((c) => c.name === 'general' && c.id !== channelId);
      if (general) {
        selectActiveConversation(general.id);
      } else {
        const remaining = conversations.find((c) => c.id !== channelId);
        selectActiveConversation(remaining ? remaining.id : null);
      }
    }
  };

  const discoverPublicChannels = async (query?: string): Promise<ChannelDiscoveryItem[]> => {
    if (!currentWorkspace) return [];
    return chatService.discoverPublicChannels(currentWorkspace.id, query);
  };

  return (
    <ChatContext.Provider
      value={{
        conversations: resolvedConversations,
        activeConversation,
        activeConversationId,
        setActiveConversationId: selectActiveConversation,
        messages,
        loadingConversations,
        loadingMessages,
        loadingOlderMessages,
        hasMoreMessages,
        conversationsError,
        messagesError,
        workspaceMembers,
        loadingMembers,
        membersError,
        onlineUsers,
        typingUsers,
        unreadCounts,
        searchQuery,
        setSearchQuery,
        loadOlderMessages,
        retryLoadMessages,
        sendMessage,
        retrySendMessage,
        editMessage,
        deleteMessage,
        toggleReaction,
        createChannel,
        createGroupConversation,
        openDM,
        joinChannel,
        joinPublicChannel,
        leaveChannel,
        updateChannelDetails,
        addChannelMember,
        removeChannelMember,
        discoverPublicChannels,
        searchMessages,
        pinnedMessages,
        loadingPins,
        pinMessage,
        unpinMessage,
        refreshPins,
        mutedConversationIds,
        toggleMuteConversation,
        isConversationMuted,
        toastNotifications,
        dismissToast,
        mentionNotifications,
        loadingMentionNotifications,
        mentionNotificationsError,
        unreadMentionCount,
        highlightedMessageId,
        jumpToMessage,
        markMentionRead,
        markAllMentionsRead,
        retryLoadMentionNotifications: loadMentionNotificationsForActiveWorkspace,
        sendTypingIndicator,
        refreshConversations: loadWorkspaceData,
        refreshMembers,
      }}
    >
      {children}
    </ChatContext.Provider>
  );
}

export function useChat() {
  const context = useContext(ChatContext);
  if (!context) {
    throw new Error('useChat must be used inside a ChatProvider');
  }
  return context;
}
