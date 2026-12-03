import type {
  Conversation,
  LinkPreviewData,
  PersistentMentionNotification,
  UserProfile,
  WorkspaceMessage,
} from '../types/workspaceChat';

export const SIGNED_URL_TTL_SECONDS = 900;

export interface MessageCursor {
  createdAt: string;
  id: string;
}

export interface ParentSourceRecord {
  id: string;
  content: string;
  deleted_at?: string | null;
  is_sticker?: boolean;
  sender_name: string;
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const ISO_TIMESTAMP_PATTERN =
  /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})$/i;

export function sanitizeAttachmentUrl(url?: string | null): string {
  if (!url) return '';
  const trimmed = url.trim();
  return /^https:\/\//i.test(trimmed) ? trimmed : '';
}

export function extractFirstUrl(content: string): string | null {
  if (!content) return null;
  const match = content.match(/https?:\/\/[^\s<>()]+/i);
  if (!match) return null;
  const cleaned = match[0].replace(/[.,!?;:'"]+$/, '');
  return /^https?:\/\/[^\s]+$/i.test(cleaned) ? cleaned : null;
}

export function extractSafeHostname(url: string): string {
  try {
    return new URL(url).hostname || url;
  } catch {
    return url;
  }
}

export function shouldNegativelyCacheLinkPreviewStatus(status: number): boolean {
  return status === 400 || status === 404;
}

export interface LinkPreviewFetchResult {
  status: number;
  data: LinkPreviewData | null;
}

export function createLinkPreviewLoader(
  fetcher: (normalizedUrl: string, token?: string) => Promise<LinkPreviewFetchResult>,
  maxEntries = 200
) {
  const cache = new Map<string, LinkPreviewData | null>();
  const inflight = new Map<string, Promise<LinkPreviewData | null>>();

  const setCache = (key: string, value: LinkPreviewData | null) => {
    if (cache.size >= maxEntries) {
      const oldestKey = cache.keys().next().value;
      if (oldestKey) cache.delete(oldestKey);
    }
    cache.set(key, value);
  };

  const load = async (url: string, token?: string): Promise<LinkPreviewData | null> => {
    const normalizedUrl = url.trim();
    if (!/^https?:\/\//i.test(normalizedUrl)) return null;

    if (cache.has(normalizedUrl)) {
      return cache.get(normalizedUrl) ?? null;
    }

    const existing = inflight.get(normalizedUrl);
    if (existing) {
      return existing;
    }

    const promise = (async (): Promise<LinkPreviewData | null> => {
      try {
        const res = await fetcher(normalizedUrl, token);
        if (res.status >= 200 && res.status < 300) {
          const data = res.data;
          const result = data && (data.title || data.description || data.image) ? data : null;
          setCache(normalizedUrl, result);
          return result;
        }
        if (shouldNegativelyCacheLinkPreviewStatus(res.status)) {
          setCache(normalizedUrl, null);
        }
        return null;
      } catch {
        // Transient network error: do not cache so later retries can succeed
        return null;
      } finally {
        inflight.delete(normalizedUrl);
      }
    })();

    inflight.set(normalizedUrl, promise);
    return promise;
  };

  return {
    load,
    clear: () => {
      cache.clear();
      inflight.clear();
    },
    hasCached: (url: string) => cache.has(url.trim()),
  };
}

export function buildCompositeBeforeCursorFilter(cursor: MessageCursor): string {
  const rawCreatedAt = cursor.createdAt.trim();
  const id = cursor.id.trim();

  if (!ISO_TIMESTAMP_PATTERN.test(rawCreatedAt) || Number.isNaN(Date.parse(rawCreatedAt))) {
    throw new Error('Invalid composite pagination cursor timestamp.');
  }
  if (!UUID_PATTERN.test(id)) {
    throw new Error('Invalid composite pagination cursor id.');
  }

  // Replace space separator with T while preserving exact Postgres sub-millisecond precision
  const createdAt = rawCreatedAt.replace(' ', 'T');
  return `created_at.lt.${createdAt},and(created_at.eq.${createdAt},id.lt.${id})`;
}

export function getOldestMessageCursor<T extends { created_at: string; id: string }>(
  chronologicalMessages: T[]
): MessageCursor | null {
  const oldest = chronologicalMessages[0];
  if (!oldest?.created_at || !oldest?.id) return null;
  return { createdAt: oldest.created_at, id: oldest.id };
}

export function normalizeDescMessagePage<T>(
  rowsDesc: T[],
  limit: number
): { items: T[]; hasMore: boolean } {
  const safeLimit = Math.max(1, limit);
  const hasMore = rowsDesc.length > safeLimit;
  const pageSlice = hasMore ? rowsDesc.slice(0, safeLimit) : rowsDesc.slice();
  return {
    items: pageSlice.reverse(),
    hasMore,
  };
}

export function resolveActiveConversationId(
  currentActiveId: string | null,
  conversations: Array<{ id: string; name?: string | null }>
): string | null {
  if (currentActiveId && conversations.some((c) => c.id === currentActiveId)) {
    return currentActiveId;
  }
  const general = conversations.find((c) => c.name === 'general') || conversations[0];
  return general ? general.id : null;
}

export function reconcileUnreadCounts(params: {
  initialUnreads: Record<string, number>;
  activeConversationId: string | null;
  isDocumentHidden: boolean;
  previousUnreads?: Record<string, number>;
}): Record<string, number> {
  const { initialUnreads, activeConversationId, isDocumentHidden, previousUnreads = {} } = params;
  const next: Record<string, number> = { ...initialUnreads };

  if (!activeConversationId) {
    return next;
  }

  if (!isDocumentHidden) {
    next[activeConversationId] = 0;
  } else {
    const serverCount = next[activeConversationId] ?? 0;
    const prevCount = previousUnreads[activeConversationId] ?? 0;
    next[activeConversationId] = Math.max(serverCount, prevCount);
  }

  return next;
}

export function buildParentPreview(
  parent: ParentSourceRecord,
  stickerLabelResolver?: (stickerId: string) => string | undefined
): { id: string; content: string; sender_name: string } {
  let previewText = parent.content;
  if (parent.deleted_at) {
    previewText = 'This message was deleted.';
  } else if (parent.is_sticker && stickerLabelResolver) {
    previewText = stickerLabelResolver(parent.content) || parent.content;
  }

  return {
    id: parent.id,
    content: previewText,
    sender_name: parent.sender_name || 'Member',
  };
}

export function hydrateMessageParents(
  messages: WorkspaceMessage[],
  externalParents: Record<string, ParentSourceRecord> = {},
  stickerLabelResolver?: (stickerId: string) => string | undefined
): WorkspaceMessage[] {
  const localById: Record<string, ParentSourceRecord> = {};
  for (const m of messages) {
    localById[m.id] = {
      id: m.id,
      content: m.content,
      deleted_at: m.deleted_at,
      is_sticker: m.is_sticker,
      sender_name: m.sender?.display_name || 'Member',
    };
  }

  return messages.map((msg) => {
    if (!msg.parent_id) return msg;
    const parentSource = localById[msg.parent_id] || externalParents[msg.parent_id];
    if (!parentSource) return msg;
    return {
      ...msg,
      parent: buildParentPreview(parentSource, stickerLabelResolver),
    };
  });
}

export function computeInitialUnreadCounts(params: {
  currentUserId: string;
  conversationIds: string[];
  lastReadByConv: Record<string, string>;
  recentMessages: Array<{
    conversation_id: string;
    sender_id: string;
    created_at: string;
    deleted_at?: string | null;
  }>;
}): Record<string, number> {
  const { currentUserId, conversationIds, lastReadByConv, recentMessages } = params;
  const allowed = new Set(conversationIds);
  const counts: Record<string, number> = {};

  for (const convId of conversationIds) {
    counts[convId] = 0;
  }

  for (const msg of recentMessages) {
    if (!allowed.has(msg.conversation_id)) continue;
    if (msg.deleted_at) continue;
    if (msg.sender_id === currentUserId) continue;

    const lastReadIso = lastReadByConv[msg.conversation_id];
    if (!lastReadIso) {
      counts[msg.conversation_id] = (counts[msg.conversation_id] || 0) + 1;
      continue;
    }

    const msgTs = Date.parse(msg.created_at);
    const readTs = Date.parse(lastReadIso);
    if (!Number.isNaN(msgTs) && !Number.isNaN(readTs) && msgTs > readTs) {
      counts[msg.conversation_id] = (counts[msg.conversation_id] || 0) + 1;
    }
  }

  return counts;
}

/**
 * Extracts a human-readable error message from standard Error instances,
 * plain Supabase PostgREST error objects ({ message, code }), or strings.
 */
export function extractErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) {
    return err.message.trim();
  }
  if (typeof err === 'string' && err.trim()) {
    return err.trim();
  }
  if (err && typeof err === 'object') {
    const record = err as { message?: unknown; detail?: unknown; code?: unknown };
    const msg =
      typeof record.message === 'string' && record.message.trim()
        ? record.message.trim()
        : typeof record.detail === 'string' && record.detail.trim()
          ? record.detail.trim()
          : '';
    if (msg) {
      return typeof record.code === 'string' && record.code.trim()
        ? `${msg} (${record.code.trim()})`
        : msg;
    }
  }
  return fallback;
}

export interface WorkspaceLoadAdapters {
  fetchWorkspaceMembers: (workspaceId: string) => Promise<UserProfile[]>;
  fetchWorkspaceConversations: (workspaceId: string, currentUserId: string) => Promise<Conversation[]>;
  fetchInitialUnreadCounts: (
    workspaceId: string,
    currentUserId: string,
    conversationIds: string[]
  ) => Promise<Record<string, number>>;
  getActiveConversationId: () => string | null;
  isDocumentHidden: () => boolean;
  resolveActiveConversationId?: typeof resolveActiveConversationId;
  reconcileUnreadCounts?: typeof reconcileUnreadCounts;
}

export interface WorkspaceStateSink {
  resetWorkspaceState: () => void;
  setWorkspaceMembers: (members: UserProfile[]) => void;
  setLoadingMembers?: (loading: boolean) => void;
  setMembersError?: (error: string | null) => void;
  setConversations: (conversations: Conversation[]) => void;
  selectActiveConversation: (id: string | null) => void;
  updateUnreadCounts: (
    updater: (prev: Record<string, number>) => Record<string, number>
  ) => void;
  setLoadingConversations: (loading: boolean) => void;
  setConversationsError: (error: string | null) => void;
  onMembersError?: (err: unknown) => void;
  onWorkspaceLoadError?: (err: unknown) => void;
}

/**
 * Coordinates workspace-scoped async loads with request generation IDs and immediate
 * workspace-switch resets so stale responses or member failures never leak across workspaces.
 */
export function createWorkspaceLoadController(
  adapters: WorkspaceLoadAdapters,
  sink: WorkspaceStateSink
) {
  let hasInitialized = false;
  let activeKey = '';
  let currentGen = 0;
  let membersGen = 0;

  const toKey = (wsId?: string | null, userId?: string | null) =>
    wsId && userId ? `${wsId}:${userId}` : '';

  const syncWorkspace = (wsId?: string | null, userId?: string | null): boolean => {
    const nextKey = toKey(wsId, userId);
    if (hasInitialized && nextKey === activeKey) {
      return false;
    }
    hasInitialized = true;
    activeKey = nextKey;
    currentGen += 1;
    membersGen += 1;
    sink.resetWorkspaceState();
    return true;
  };

  const invalidatePending = () => {
    currentGen += 1;
    membersGen += 1;
  };

  const refreshMembers = async (wsId?: string | null, userId?: string | null): Promise<void> => {
    const nextKey = toKey(wsId, userId);
    if (!hasInitialized || nextKey !== activeKey) {
      syncWorkspace(wsId, userId);
    }

    const requestMembersGen = ++membersGen;
    const isMembersStale = () => membersGen !== requestMembersGen || activeKey !== nextKey;

    if (!wsId || !userId) {
      sink.setWorkspaceMembers([]);
      sink.setMembersError?.(null);
      sink.setLoadingMembers?.(false);
      return;
    }

    sink.setLoadingMembers?.(true);
    sink.setMembersError?.(null);

    try {
      const members = await adapters.fetchWorkspaceMembers(wsId);
      if (isMembersStale()) return;
      sink.setWorkspaceMembers(members);
      sink.setMembersError?.(null);
    } catch (memberErr) {
      if (isMembersStale()) return;
      sink.setWorkspaceMembers([]);
      sink.setMembersError?.(
        extractErrorMessage(memberErr, 'Failed to load workspace members.')
      );
      sink.onMembersError?.(memberErr);
    } finally {
      if (!isMembersStale()) {
        sink.setLoadingMembers?.(false);
      }
    }
  };

  const load = async (wsId?: string | null, userId?: string | null): Promise<void> => {
    const nextKey = toKey(wsId, userId);
    if (!hasInitialized || nextKey !== activeKey) {
      syncWorkspace(wsId, userId);
    }

    const requestGen = ++currentGen;
    const isStale = () => currentGen !== requestGen || activeKey !== nextKey;

    if (!wsId || !userId) {
      sink.setLoadingConversations(false);
      sink.setLoadingMembers?.(false);
      return;
    }

    sink.setLoadingConversations(true);
    sink.setConversationsError(null);

    // Fetch workspace members independently so a member-fetch failure or slow response
    // never blocks conversations and never retains members from a previous workspace.
    void refreshMembers(wsId, userId);

    try {
      const convList = await adapters.fetchWorkspaceConversations(wsId, userId);
      if (isStale()) return;

      sink.setConversations(convList);

      const resolveActive = adapters.resolveActiveConversationId ?? resolveActiveConversationId;
      const reconcileUnreads = adapters.reconcileUnreadCounts ?? reconcileUnreadCounts;

      const currentActiveConvId = adapters.getActiveConversationId();
      const resolvedActiveId = resolveActive(currentActiveConvId, convList);
      if (resolvedActiveId !== currentActiveConvId) {
        sink.selectActiveConversation(resolvedActiveId);
      }

      const initialUnreads = await adapters.fetchInitialUnreadCounts(
        wsId,
        userId,
        convList.map((c) => c.id)
      );
      if (isStale()) return;

      const latestActiveId = adapters.getActiveConversationId() ?? resolvedActiveId;
      const isDocumentHidden = adapters.isDocumentHidden();
      sink.updateUnreadCounts((prev) =>
        reconcileUnreads({
          initialUnreads,
          activeConversationId: latestActiveId,
          isDocumentHidden,
          previousUnreads: prev,
        })
      );
    } catch (err: unknown) {
      if (isStale()) return;
      sink.onWorkspaceLoadError?.(err);
      sink.setConversationsError(
        extractErrorMessage(err, 'Unable to load workspace channels and messages.')
      );
    } finally {
      if (!isStale()) {
        sink.setLoadingConversations(false);
      }
    }
  };

  return {
    syncWorkspace,
    invalidatePending,
    refreshMembers,
    load,
  };
}

/**
 * Filters active-workspace members for DM/Group DM creation by excluding the current user
 * and matching case-insensitively on display_name and email.
 */
export function filterWorkspaceMembersForDm(
  members: UserProfile[],
  currentUserId?: string | null,
  query = ''
): UserProfile[] {
  const normalizedQuery = query.trim().toLowerCase();
  return members.filter((member) => {
    if (currentUserId && member.id === currentUserId) return false;
    if (!normalizedQuery) return true;
    const nameMatch = (member.display_name || '').toLowerCase().includes(normalizedQuery);
    const emailMatch = (member.email || '').toLowerCase().includes(normalizedQuery);
    return nameMatch || emailMatch;
  });
}

/**
 * Finds an existing 1:1 DM conversation in the current workspace for a single target user.
 */
export function findExistingDmForUser(
  conversations: Conversation[],
  targetUserId: string
): Conversation | null {
  if (!targetUserId) return null;
  return (
    conversations.find((conv) => {
      if (conv.type !== 'dm') return false;
      const otherUsers = conv.other_users || [];
      if (otherUsers.length > 1) return false;
      return conv.other_user?.id === targetUserId || otherUsers[0]?.id === targetUserId;
    }) ?? null
  );
}

/**
 * Finds an existing multi-user group DM whose non-self participant set matches selectedUserIds.
 */
export function findExistingGroupDm(
  conversations: Conversation[],
  selectedUserIds: string[]
): Conversation | null {
  const uniqueSelected = Array.from(new Set(selectedUserIds.filter(Boolean))).sort();
  if (uniqueSelected.length < 2) return null;

  return (
    conversations.find((conv) => {
      if (conv.type !== 'dm') return false;
      const otherUsers = conv.other_users || [];
      if (otherUsers.length < 2) return false;
      const participantIds = Array.from(new Set(otherUsers.map((u) => u.id).filter(Boolean))).sort();
      if (participantIds.length !== uniqueSelected.length) return false;
      return participantIds.every((id, idx) => id === uniqueSelected[idx]);
    }) ?? null
  );
}

const GENERIC_USER_NAMES = new Set(['unknown user', 'user', 'member', 'direct message', '']);

/**
 * Returns true if a string looks like an internal conversation identifier
 * (e.g. `dm:<uuid>:<uuid>`, `gdm:<hex>`, or a bare UUID) that should never be shown to users.
 */
export function isInternalConversationIdentifier(value?: string | null): boolean {
  if (!value) return false;
  const trimmed = value.trim();
  if (!trimmed) return false;
  return (
    /^dm:/i.test(trimmed) ||
    /^gdm:/i.test(trimmed) ||
    UUID_PATTERN.test(trimmed)
  );
}

/**
 * Ensures user-facing conversation labels never expose internal `dm:`/`gdm:`/UUID identifiers.
 */
export function sanitizeConversationLabel(
  rawName?: string | null,
  type: 'channel' | 'dm' = 'channel',
  fallback?: string
): string {
  const trimmed = rawName?.trim() || '';
  if (trimmed && !isInternalConversationIdentifier(trimmed)) {
    return trimmed;
  }
  return fallback || (type === 'dm' ? 'Direct Message' : 'channel');
}

/**
 * Extracts the non-current participant UUID from an internal 1:1 DM name (`dm:<uuid1>:<uuid2>`).
 */
export function extractDmOtherUserIdFromName(
  convName?: string | null,
  currentUserId?: string | null
): string | null {
  if (!convName) return null;
  const trimmed = convName.trim();
  if (!/^dm:/i.test(trimmed)) return null;
  const uuidParts = trimmed
    .slice(3)
    .split(':')
    .map((p) => p.trim())
    .filter((p) => UUID_PATTERN.test(p));
  if (uuidParts.length === 0) return null;
  return uuidParts.find((id) => !currentUserId || id !== currentUserId) ?? uuidParts[0] ?? null;
}

function resolveUserDisplayName(profile?: Partial<UserProfile> | null): string | null {
  if (!profile) return null;
  const displayName = profile.display_name?.trim() || '';
  if (
    displayName &&
    !GENERIC_USER_NAMES.has(displayName.toLowerCase()) &&
    !isInternalConversationIdentifier(displayName)
  ) {
    return displayName;
  }
  const email = profile.email?.trim() || '';
  if (email.includes('@')) {
    const localPart = email.split('@')[0]?.trim();
    if (localPart && !isInternalConversationIdentifier(localPart)) {
      return localPart;
    }
  }
  return null;
}

/**
 * Resolves participant profile metadata and human-readable display names for 1:1 and group DMs,
 * excluding the current logged-in user and preventing raw internal `dm:` / `gdm:` / UUID strings.
 */
export function resolveDmConversationDisplay(
  conv: Conversation,
  currentUserId?: string | null,
  workspaceMembersById?: ReadonlyMap<string, UserProfile>
): Conversation {
  if (conv.type !== 'dm') {
    const safeName = sanitizeConversationLabel(conv.name, 'channel', 'channel');
    return safeName === conv.name ? conv : { ...conv, name: safeName };
  }

  const rawCandidates = (conv.other_users && conv.other_users.length > 0
    ? conv.other_users
    : conv.other_user
      ? [conv.other_user]
      : []
  ).filter((u) => Boolean(u?.id) && (!currentUserId || u.id !== currentUserId));

  // Deduplicate by user ID while preserving order
  const candidateMap = new Map<string, UserProfile>();
  for (const u of rawCandidates) {
    if (!candidateMap.has(u.id)) {
      candidateMap.set(u.id, u);
    }
  }

  if (candidateMap.size === 0) {
    const parsedId = extractDmOtherUserIdFromName(conv.name, currentUserId);
    if (parsedId) {
      const fromWorkspace = workspaceMembersById?.get(parsedId);
      candidateMap.set(
        parsedId,
        fromWorkspace ?? {
          id: parsedId,
          display_name: 'Direct Message',
          email: '',
          avatar_url: null,
        }
      );
    }
  }

  const enrichedOtherUsers: UserProfile[] = Array.from(candidateMap.values()).map((u) => {
    const wsProfile = workspaceMembersById?.get(u.id);
    const resolvedName =
      resolveUserDisplayName(wsProfile) ||
      resolveUserDisplayName(u) ||
      'Direct Message';
    return {
      id: u.id,
      display_name: resolvedName,
      email: u.email || wsProfile?.email || '',
      avatar_url: u.avatar_url || wsProfile?.avatar_url || null,
    };
  });

  const otherUser = enrichedOtherUsers[0];
  const isGroup =
    enrichedOtherUsers.length > 1 || Boolean(conv.name && /^gdm:/i.test(conv.name.trim()));

  let displayName: string;
  if (isGroup) {
    const customTopic =
      conv.topic?.trim() && !isInternalConversationIdentifier(conv.topic)
        ? conv.topic.trim()
        : '';
    const customName =
      conv.name?.trim() && !isInternalConversationIdentifier(conv.name)
        ? conv.name.trim()
        : '';
    const participantNames = enrichedOtherUsers
      .map((u) => resolveUserDisplayName(u))
      .filter((name): name is string => Boolean(name));

    displayName =
      customTopic ||
      customName ||
      (participantNames.length > 0 ? participantNames.join(', ') : 'Group Conversation');
  } else {
    const otherName = resolveUserDisplayName(otherUser);
    const customTopic =
      conv.topic?.trim() && !isInternalConversationIdentifier(conv.topic)
        ? conv.topic.trim()
        : '';
    displayName = otherName || customTopic || 'Direct Message';
  }

  return {
    ...conv,
    other_user: otherUser,
    other_users: enrichedOtherUsers,
    name: displayName,
  };
}

/**
 * Enriches workspace conversations with active workspace member profiles and safe DM display names.
 */
export function enrichWorkspaceConversations(
  conversations: Conversation[],
  currentUserId?: string | null,
  workspaceMembers: UserProfile[] = []
): Conversation[] {
  const membersById = new Map<string, UserProfile>();
  for (const m of workspaceMembers) {
    if (m?.id) membersById.set(m.id, m);
  }
  return conversations.map((conv) =>
    resolveDmConversationDisplay(conv, currentUserId, membersById)
  );
}

const EMAIL_STRIP_RE = /[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/g;

function escapeRegexLiteral(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

export interface MentionCandidateUser {
  id?: string | null;
  email?: string | null;
  display_name?: string | null;
  user_metadata?: {
    display_name?: string | null;
    full_name?: string | null;
  } | null;
}

const MASS_MENTION_RE = /(?:^|[^a-zA-Z0-9._+-])@(?:everyone|all)(?:$|[^a-zA-Z0-9_.-])/i;

/**
 * Boundary-safe check determining whether `content` explicitly @mentions `targetUser`.
 * Supports `<@uuid>`, `@[Full Name]`, `@Full Name`, `@FirstName`, `@email_local`,
 * and `@everyone` / `@all` when `options.allowMassMention` is enabled (default true).
 * Ignores email addresses (e.g. `user@manali.com`) and substring false positives.
 */
export function isUserMentionedInContent(
  content?: string | null,
  targetUser?: MentionCandidateUser | null,
  options?: { allowMassMention?: boolean }
): boolean {
  if (!content || !targetUser || !content.includes('@')) return false;

  const sanitized = content.replace(EMAIL_STRIP_RE, ' ');
  if (options?.allowMassMention !== false && MASS_MENTION_RE.test(sanitized)) {
    return true;
  }
  const uid = targetUser.id?.trim();
  if (uid && new RegExp(`<@${escapeRegexLiteral(uid)}>`, 'i').test(sanitized)) {
    return true;
  }

  const rawAliases: string[] = [];
  const candidates = [
    targetUser.display_name,
    targetUser.user_metadata?.display_name,
    targetUser.user_metadata?.full_name,
  ];
  for (const name of candidates) {
    const trimmed = name?.trim() || '';
    if (trimmed.length >= 2) {
      rawAliases.push(trimmed);
      const firstWord = trimmed.split(/\s+/)[0]?.trim() || '';
      if (firstWord.length >= 2 && firstWord.toLowerCase() !== trimmed.toLowerCase()) {
        rawAliases.push(firstWord);
      }
    }
  }
  const email = targetUser.email?.trim() || '';
  if (email.includes('@')) {
    const local = email.split('@')[0]?.trim() || '';
    if (local.length >= 2) rawAliases.push(local);
  }

  const uniqueAliases = Array.from(new Set(rawAliases.map((a) => a.toLowerCase()))).sort(
    (a, b) => b.length - a.length
  );

  for (const alias of uniqueAliases) {
    const escaped = escapeRegexLiteral(alias);
    const pattern = new RegExp(
      `(?:^|[^a-zA-Z0-9._+-])@(?:\\[${escaped}\\]|${escaped})(?:$|[^a-zA-Z0-9_.-])`,
      'i'
    );
    if (pattern.test(sanitized)) {
      return true;
    }
  }

  return false;
}

export type MentionPickerOption =
  | { kind: 'mass'; id: '__everyone__' | '__all__'; handle: '@everyone' | '@all'; label: string }
  | { kind: 'member'; id: string; member: UserProfile };

/**
 * Computes mention autocomplete choices for the composer `@` picker so both
 * `MentionPicker` and `MessageComposer` share identical visibility & Enter-key rules.
 */
export function buildMentionPickerOptions(
  query: string,
  members: UserProfile[],
  allowEveryone: boolean
): MentionPickerOption[] {
  const options: MentionPickerOption[] = [];
  const trimmed = query.trim().toLowerCase();
  const hasWhitespace = /\s/.test(query);

  if (allowEveryone && !hasWhitespace) {
    const showEveryone = !trimmed || 'everyone'.includes(trimmed);
    const showAllAlias = trimmed.length > 0 && 'all'.includes(trimmed);
    if (showEveryone) {
      options.push({
        kind: 'mass',
        id: '__everyone__',
        handle: '@everyone',
        label: 'Notify everyone in this conversation',
      });
    }
    if (showAllAlias) {
      options.push({
        kind: 'mass',
        id: '__all__',
        handle: '@all',
        label: 'Alias for @everyone (notify everyone)',
      });
    }
  }

  const filteredMembers = (!trimmed
    ? members
    : members.filter((m) => {
        const name = (m.display_name || '').toLowerCase();
        const email = (m.email || '').toLowerCase();
        return name.includes(trimmed) || email.includes(trimmed);
      })
  ).slice(0, 8);

  for (const member of filteredMembers) {
    options.push({ kind: 'member', id: member.id, member });
  }

  return options;
}

export type InlineMessageSegment =
  | { type: 'text'; value: string }
  | { type: 'link'; value: string }
  | { type: 'mention'; value: string };

/**
 * Splits a message into text, URL, and boundary-safe `@mention` segments without
 * swallowing prose words after `@everyone`/`@all` or splitting email addresses.
 */
export function tokenizeInlineMessage(
  content: string,
  members: UserProfile[] = []
): InlineMessageSegment[] {
  if (!content) return [];

  const displayNames = Array.from(
    new Set(
      members
        .map((m) => m.display_name?.trim() || '')
        .filter((name) => name.length >= 2)
    )
  ).sort((a, b) => b.length - a.length);

  const memberPatterns = displayNames.map((n) => `@${escapeRegexLiteral(n)}(?=$|[^a-zA-Z0-9_.-])`);
  const tokenParts = [
    'https?:\\/\\/[^\\s]+',
    '<@[0-9a-fA-F-]{8,}>',
    '@\\[[^\\]]{1,40}\\]',
    '@(?:everyone|all)(?=$|[^a-zA-Z0-9_.-])',
    ...memberPatterns,
    '@[a-zA-Z0-9._-]+',
  ];
  const tokenRe = new RegExp(tokenParts.join('|'), 'gi');

  const segments: InlineMessageSegment[] = [];
  let cursor = 0;

  for (let match = tokenRe.exec(content); match !== null; match = tokenRe.exec(content)) {
    const token = match[0];
    const start = match.index;

    if (token.startsWith('@') && start > 0 && /[a-zA-Z0-9._+-]/.test(content[start - 1])) {
      continue;
    }

    if (start > cursor) {
      segments.push({ type: 'text', value: content.slice(cursor, start) });
    }

    segments.push({
      type: /^https?:\/\//i.test(token) ? 'link' : 'mention',
      value: token,
    });
    cursor = start + token.length;
  }

  if (cursor < content.length) {
    segments.push({ type: 'text', value: content.slice(cursor) });
  }

  return segments;
}

/**
 * Builds the human-readable mention notification headline (e.g. "Krishna mentioned you in #general").
 */
export function buildMentionNotificationTitle(
  senderName: string,
  conversationName?: string | null,
  conversationType: 'channel' | 'dm' = 'channel'
): string {
  const safeSender = senderName.trim() || 'Teammate';
  const cleanConv = sanitizeConversationLabel(
    conversationName,
    conversationType,
    conversationType === 'channel' ? 'channel' : 'group conversation'
  );
  const location = conversationType === 'channel' ? `#${cleanConv}` : cleanConv;
  return `${safeSender} mentioned you in ${location}`;
}

/**
 * Merges a persistent/realtime mention notification while deduplicating by both `id` and `message_id`.
 */
export function mergeUniqueMentionNotification(
  existing: PersistentMentionNotification[],
  incoming: PersistentMentionNotification
): PersistentMentionNotification[] {
  const bySameIdentity = existing.findIndex(
    (item) =>
      item.id === incoming.id ||
      (Boolean(incoming.message_id) && item.message_id === incoming.message_id)
  );
  if (bySameIdentity === -1) {
    return [incoming, ...existing];
  }
  const current = existing[bySameIdentity];
  // Prefer authoritative persistent UUID over synthetic realtime `rt-` ID
  const isIncomingSynthetic = incoming.id.startsWith('rt-');
  const isCurrentSynthetic = current.id.startsWith('rt-');
  const merged: PersistentMentionNotification =
    !isIncomingSynthetic && isCurrentSynthetic
      ? {
          ...incoming,
          is_read: current.is_read || incoming.is_read,
          read_at: current.read_at || incoming.read_at || null,
        }
      : {
          ...current,
          ...incoming,
          id: isCurrentSynthetic ? incoming.id : current.id,
          is_read: current.is_read || incoming.is_read,
          read_at: current.read_at || incoming.read_at || null,
        };
  const next = [...existing];
  next[bySameIdentity] = merged;
  return next;
}

