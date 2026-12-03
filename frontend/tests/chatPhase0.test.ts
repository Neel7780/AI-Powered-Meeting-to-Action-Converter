import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import test from 'node:test';

import {
  SIGNED_URL_TTL_SECONDS,
  buildCompositeBeforeCursorFilter,
  buildMentionNotificationTitle,
  buildMentionPickerOptions,
  buildParentPreview,
  computeInitialUnreadCounts,
  createLinkPreviewLoader,
  createWorkspaceLoadController,
  enrichWorkspaceConversations,
  extractDmOtherUserIdFromName,
  extractErrorMessage,
  extractFirstUrl,
  extractSafeHostname,
  filterWorkspaceMembersForDm,
  findExistingDmForUser,
  findExistingGroupDm,
  getOldestMessageCursor,
  hydrateMessageParents,
  isInternalConversationIdentifier,
  isUserMentionedInContent,
  mergeUniqueMentionNotification,
  normalizeDescMessagePage,
  reconcileUnreadCounts,
  resolveActiveConversationId,
  resolveDmConversationDisplay,
  sanitizeAttachmentUrl,
  sanitizeConversationLabel,
  shouldNegativelyCacheLinkPreviewStatus,
  tokenizeInlineMessage,
} from '../src/utils/chatHelpers.ts';
import { STICKER_LIST, getStickerLabel } from '../src/components/chat/stickers.ts';
import type { Conversation, UserProfile } from '../src/types/workspaceChat.ts';

const FRONTEND_ROOT = resolve(import.meta.dirname, '..');

test('Priority 1: normalizeDescMessagePage returns latest messages chronologically and accurate hasMore', () => {
  // Simulated DB response ordered created_at DESC with limit + 1 (limit = 3, 4 rows returned)
  const descRows = [
    { id: 'm100', created_at: '2026-11-18T10:04:00Z' },
    { id: 'm99', created_at: '2026-11-18T10:03:00Z' },
    { id: 'm98', created_at: '2026-11-18T10:02:00Z' },
    { id: 'm97', created_at: '2026-11-18T10:01:00Z' },
  ];

  const page1 = normalizeDescMessagePage(descRows, 3);
  assert.equal(page1.hasMore, true);
  assert.deepEqual(
    page1.items.map((m) => m.id),
    ['m98', 'm99', 'm100']
  );

  // Final older page with <= limit rows
  const finalPage = normalizeDescMessagePage(descRows.slice(2), 3);
  assert.equal(finalPage.hasMore, false);
  assert.deepEqual(
    finalPage.items.map((m) => m.id),
    ['m97', 'm98']
  );

  const exactPage = normalizeDescMessagePage(descRows.slice(0, 3), 3);
  assert.equal(exactPage.hasMore, false);
  assert.deepEqual(exactPage.items.map((m) => m.id), ['m98', 'm99', 'm100']);

  const minimumPage = normalizeDescMessagePage(descRows, 0);
  assert.equal(minimumPage.hasMore, true);
  assert.deepEqual(minimumPage.items.map((m) => m.id), ['m100']);
});

test('Priority 2: hydrateMessageParents resolves local, cross-page, deleted, and sticker parents', () => {
  const baseMsg = {
    conversation_id: 'c1',
    workspace_id: 'w1',
    sender_id: 'u1',
    is_sticker: false,
    edited_at: null,
    deleted_at: null,
    updated_at: '2026-11-18T10:00:00Z',
    attachments: [],
    reactions: [],
  };

  const messages = [
    {
      ...baseMsg,
      id: 'm1',
      parent_id: null,
      content: 'sticker:lgtm',
      is_sticker: true,
      created_at: '2026-11-18T10:00:00Z',
      sender: { id: 'u1', display_name: 'Alice', email: 'a@example.com', avatar_url: null },
    },
    {
      ...baseMsg,
      id: 'm2',
      parent_id: 'm1',
      content: 'Thanks Alice!',
      created_at: '2026-11-18T10:01:00Z',
      sender: { id: 'u2', display_name: 'Bob', email: 'b@example.com', avatar_url: null },
    },
    {
      ...baseMsg,
      id: 'm3',
      parent_id: 'm_older_deleted',
      content: 'Following up on that',
      created_at: '2026-11-18T10:02:00Z',
      sender: { id: 'u2', display_name: 'Bob', email: 'b@example.com', avatar_url: null },
    },
  ];

  const hydrated = hydrateMessageParents(
    messages,
    {
      m_older_deleted: {
        id: 'm_older_deleted',
        content: 'Old secret text',
        deleted_at: '2026-11-18T09:50:00Z',
        is_sticker: false,
        sender_name: 'Charlie',
      },
    },
    getStickerLabel
  );

  assert.equal(hydrated[0].parent, undefined);
  assert.deepEqual(hydrated[1].parent, {
    id: 'm1',
    content: 'LGTM 👍',
    sender_name: 'Alice',
  });
  assert.deepEqual(hydrated[2].parent, {
    id: 'm_older_deleted',
    content: 'This message was deleted.',
    sender_name: 'Charlie',
  });

  // Direct buildParentPreview check
  assert.equal(
    buildParentPreview({ id: 'x', content: 'Hello', sender_name: '' }).sender_name,
    'Member'
  );
  assert.equal(buildParentPreview({
    id: 'plain', content: 'Original text', sender_name: 'Alice', is_sticker: false,
  }, () => 'Sticker label').content, 'Original text');
  assert.equal(buildParentPreview({
    id: 'sticker', content: 'sticker:lgtm', sender_name: 'Alice', is_sticker: true,
  }).content, 'sticker:lgtm');
  const parentless = { ...messages[1], id: 'orphan', parent_id: 'missing-parent' };
  assert.deepEqual(hydrateMessageParents([parentless]), [parentless]);
});

test('Priority 3: extractFirstUrl, sanitizeAttachmentUrl, and end-to-end link preview wiring', () => {
  assert.equal(
    extractFirstUrl('Check https://example.com/docs/spec.pdf, then reply!'),
    'https://example.com/docs/spec.pdf'
  );
  assert.equal(extractFirstUrl('No links here'), null);
  assert.equal(extractFirstUrl('javascript:alert(1)'), null);

  assert.equal(sanitizeAttachmentUrl('https://cdn.example.com/img.png'), 'https://cdn.example.com/img.png');
  assert.equal(sanitizeAttachmentUrl('javascript:alert(1)'), '');
  assert.equal(sanitizeAttachmentUrl('http://insecure.example.com/a.png'), '');
  assert.equal(sanitizeAttachmentUrl(null), '');

  const chatServiceSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/services/chatService.ts'), 'utf8');
  assert.ok(
    chatServiceSrc.includes("getApiUrl(`/api/chat/link-preview?url="),
    'chatService.fetchLinkPreview must use /api/chat/link-preview'
  );
  assert.ok(
    chatServiceSrc.includes('linkPreviewLoader') && chatServiceSrc.includes('resolveAuthToken'),
    'chatService.fetchLinkPreview must authenticate and cache previews'
  );

  const messageItemSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/components/chat/MessageItem.tsx'), 'utf8');
  assert.ok(
    messageItemSrc.includes('LinkPreviewCard') && messageItemSrc.includes('extractFirstUrl'),
    'MessageItem must render LinkPreviewCard for messages with URLs'
  );
});

test('Priority 4: stickers use static Tailwind classes and cannot be edited', () => {
  for (const sticker of STICKER_LIST) {
    assert.match(sticker.textClass, /^text-/);
    assert.match(sticker.descClass, /^text-/);
  }

  const stickerPickerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/StickerPickerPopover.tsx'),
    'utf8'
  );
  const messageItemSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/components/chat/MessageItem.tsx'), 'utf8');

  assert.equal(stickerPickerSrc.includes('text-${'), false);
  assert.equal(messageItemSrc.includes('text-${'), false);
  assert.ok(messageItemSrc.includes('isOwn && !message.is_sticker'));
  assert.ok(messageItemSrc.includes('isGrouped && message.edited_at && !isDeleted'));
});

test('Priority 6 & 8: mobile details overlay, objectURL cleanup, lightbox Escape/Close, clipboard paste', () => {
  const pageSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/pages/WorkspaceChatPage.tsx'), 'utf8');
  assert.ok(pageSrc.includes('fixed inset-0 z-50 flex justify-end lg:hidden'));

  const composerSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/components/chat/MessageComposer.tsx'), 'utf8');
  assert.ok(composerSrc.includes('URL.revokeObjectURL'));
  assert.ok(composerSrc.includes('onPaste={handlePaste}'));

  const messageItemSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/components/chat/MessageItem.tsx'), 'utf8');
  assert.ok(messageItemSrc.includes("e.key === 'Escape'"));
  assert.ok(messageItemSrc.includes('aria-label="Close image preview"'));
});

test('Priority 9: computeInitialUnreadCounts counts unread messages accurately per conversation', () => {
  const counts = computeInitialUnreadCounts({
    currentUserId: 'me',
    conversationIds: ['c_general', 'c_dm', 'c_never_opened'],
    lastReadByConv: {
      c_general: '2026-11-18T10:00:00Z',
      c_dm: '2026-11-18T10:05:00Z',
    },
    recentMessages: [
      // Read already
      { conversation_id: 'c_general', sender_id: 'alice', created_at: '2026-11-18T09:59:00Z', deleted_at: null },
      { conversation_id: 'c_general', sender_id: 'alice', created_at: '2026-11-18T10:00:00Z', deleted_at: null },
      // Own message (ignored)
      { conversation_id: 'c_general', sender_id: 'me', created_at: '2026-11-18T10:02:00Z', deleted_at: null },
      // Deleted message (ignored)
      { conversation_id: 'c_general', sender_id: 'alice', created_at: '2026-11-18T10:03:00Z', deleted_at: '2026-11-18T10:04:00Z' },
      // Two genuinely unread messages in c_general
      { conversation_id: 'c_general', sender_id: 'alice', created_at: '2026-11-18T10:04:00Z', deleted_at: null },
      { conversation_id: 'c_general', sender_id: 'bob', created_at: '2026-11-18T10:06:00Z', deleted_at: null },
      // All read in c_dm
      { conversation_id: 'c_dm', sender_id: 'bob', created_at: '2026-11-18T10:04:00Z', deleted_at: null },
      // Unopened public channel has two unread messages
      { conversation_id: 'c_never_opened', sender_id: 'alice', created_at: '2026-11-18T08:00:00Z', deleted_at: null },
      { conversation_id: 'c_never_opened', sender_id: 'alice', created_at: '2026-11-18T08:01:00Z', deleted_at: null },
      // Conversation not in accessible list (ignored)
      { conversation_id: 'c_inaccessible', sender_id: 'alice', created_at: '2026-11-18T10:10:00Z', deleted_at: null },
    ],
  });

  assert.deepEqual(counts, {
    c_general: 2,
    c_dm: 0,
    c_never_opened: 2,
  });
});

test('Hardening 1: signed URLs use 900s TTL, refresh on expiry, and delete calls backend DELETE endpoint', () => {
  assert.equal(SIGNED_URL_TTL_SECONDS, 900);

  const chatServiceSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/services/chatService.ts'), 'utf8');
  assert.equal(chatServiceSrc.includes('86400'), false, 'No 24h signed URL TTL should remain');
  assert.equal(
    chatServiceSrc.includes('createSignedUrl(storagePath, 3600)'),
    false,
    'No 1h signed URL TTL should remain'
  );
  assert.ok(
    chatServiceSrc.includes('createSignedUrls(storagePaths, SIGNED_URL_TTL_SECONDS)'),
    'Batch message signing must use SIGNED_URL_TTL_SECONDS (900)'
  );
  assert.ok(
    chatServiceSrc.includes('createSignedUrl(data.path, SIGNED_URL_TTL_SECONDS)'),
    'Upload signing must use SIGNED_URL_TTL_SECONDS (900)'
  );
  assert.ok(
    chatServiceSrc.includes('createSignedUrl(storagePath, SIGNED_URL_TTL_SECONDS)'),
    'On-demand refresh signing must use SIGNED_URL_TTL_SECONDS (900)'
  );
  assert.ok(
    chatServiceSrc.includes("getApiUrl(`/api/chat/messages/${encodeURIComponent(messageId)}`)") &&
      chatServiceSrc.includes("method: 'DELETE'"),
    'deleteMessage must call authenticated backend DELETE /api/chat/messages/{id}'
  );

  const messageItemSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/components/chat/MessageItem.tsx'), 'utf8');
  const drawerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ConversationDetailsDrawer.tsx'),
    'utf8'
  );
  assert.ok(
    messageItemSrc.includes('getSignedAttachmentUrl') && messageItemSrc.includes('onError='),
    'MessageItem must refresh expired signed URLs on error/click'
  );
  assert.ok(
    drawerSrc.includes('getSignedAttachmentUrl') && drawerSrc.includes('onError='),
    'ConversationDetailsDrawer must refresh expired signed URLs on error/click'
  );
});

test('Hardening 2: composite (created_at, id) cursor paginates identical timestamps with zero skips or duplicates', () => {
  // 8 messages where 5 share the exact same microsecond created_at timestamp
  const allRows = [
    { id: '00000000-0000-0000-0000-000000000001', created_at: '2026-11-18T10:00:00.000000+00:00' },
    { id: '00000000-0000-0000-0000-000000000002', created_at: '2026-11-18T10:01:00.123456+00:00' },
    { id: '00000000-0000-0000-0000-000000000003', created_at: '2026-11-18T10:01:00.123456+00:00' },
    { id: '00000000-0000-0000-0000-000000000004', created_at: '2026-11-18T10:01:00.123456+00:00' },
    { id: '00000000-0000-0000-0000-000000000005', created_at: '2026-11-18T10:01:00.123456+00:00' },
    { id: '00000000-0000-0000-0000-000000000006', created_at: '2026-11-18T10:01:00.123456+00:00' },
    { id: '00000000-0000-0000-0000-000000000007', created_at: '2026-11-18T10:02:00.000000+00:00' },
    { id: '00000000-0000-0000-0000-000000000008', created_at: '2026-11-18T10:02:00.000000+00:00' },
  ];

  // Simulate Postgres ORDER BY created_at DESC, id DESC + PostgREST .or() composite filter
  const queryDbPage = (limit: number, beforeCursor?: { createdAt: string; id: string }) => {
    const sortedDesc = [...allRows].sort((a, b) => {
      if (a.created_at !== b.created_at) return b.created_at.localeCompare(a.created_at);
      return b.id.localeCompare(a.id);
    });

    let filtered = sortedDesc;
    if (beforeCursor) {
      const filterStr = buildCompositeBeforeCursorFilter(beforeCursor);
      assert.equal(
        filterStr,
        `created_at.lt.${beforeCursor.createdAt},and(created_at.eq.${beforeCursor.createdAt},id.lt.${beforeCursor.id})`
      );
      filtered = sortedDesc.filter(
        (row) =>
          row.created_at < beforeCursor.createdAt ||
          (row.created_at === beforeCursor.createdAt && row.id < beforeCursor.id)
      );
    }

    return normalizeDescMessagePage(filtered.slice(0, limit + 1), limit);
  };

  const collected: typeof allRows = [];
  let cursor: { createdAt: string; id: string } | undefined;
  let pages = 0;

  while (true) {
    const page = queryDbPage(3, cursor);
    pages += 1;
    collected.unshift(...page.items);
    if (!page.hasMore) break;
    cursor = getOldestMessageCursor(collected) ?? undefined;
    assert.ok(cursor, 'Expected non-null oldest cursor while hasMore is true');
  }

  assert.equal(pages, 3);
  assert.equal(collected.length, allRows.length);
  assert.deepEqual(
    collected.map((m) => m.id),
    allRows.map((m) => m.id)
  );
  // Zero duplicates
  assert.equal(new Set(collected.map((m) => m.id)).size, allRows.length);

  // Reject malformed / PostgREST-injection cursor values
  assert.throws(() =>
    buildCompositeBeforeCursorFilter({
      createdAt: '2026-11-18T10:00:00Z),id.gt.0',
      id: '00000000-0000-0000-0000-000000000001',
    })
  );
  assert.throws(() =>
    buildCompositeBeforeCursorFilter({
      createdAt: '2026-11-18T10:00:00Z',
      id: 'not-a-uuid',
    })
  );
  assert.throws(() =>
    buildCompositeBeforeCursorFilter({
      createdAt: '2026-13-18T10:00:00Z',
      id: '00000000-0000-0000-0000-000000000001',
    }), /timestamp/
  );
  assert.equal(getOldestMessageCursor([]), null);
  assert.equal(getOldestMessageCursor([{ id: 'm1', created_at: '' }]), null);
  assert.equal(getOldestMessageCursor([{ id: '', created_at: '2026-11-18T10:00:00Z' }]), null);
});

test('Hardening 3: unread reconciliation avoids React 19 updater race and preserves hidden-tab unread counts', () => {
  const convs = [
    { id: 'c_random', name: 'random' },
    { id: 'c_general', name: 'general' },
    { id: 'c_dm', name: 'Alice' },
  ];

  // Resolves deterministically to #general when nothing is active, or preserves valid active id
  assert.equal(resolveActiveConversationId(null, convs), 'c_general');
  assert.equal(resolveActiveConversationId('c_dm', convs), 'c_dm');
  assert.equal(resolveActiveConversationId('missing', [convs[0], convs[2]]), 'c_random');
  assert.equal(resolveActiveConversationId(null, []), null);
  assert.deepEqual(reconcileUnreadCounts({
    initialUnreads: { c_dm: 5 },
    activeConversationId: null,
    isDocumentHidden: false,
  }), { c_dm: 5 });
  assert.deepEqual(reconcileUnreadCounts({
    initialUnreads: {},
    activeConversationId: 'c_new',
    isDocumentHidden: true,
  }), { c_new: 0 });
  assert.equal(resolveActiveConversationId('c_deleted', convs), 'c_general');

  // Visible tab zeroes the active conversation deterministically without mutating inside setState updater
  const visibleReconciled = reconcileUnreadCounts({
    initialUnreads: { c_general: 3, c_dm: 2, c_random: 1 },
    activeConversationId: 'c_general',
    isDocumentHidden: false,
    previousUnreads: { c_general: 1, c_dm: 0 },
  });
  assert.deepEqual(visibleReconciled, { c_general: 0, c_dm: 2, c_random: 1 });

  // Hidden tab MUST NOT wipe active conversation unread counts when conv_changes triggers loadWorkspaceData()
  const hiddenReconciled = reconcileUnreadCounts({
    initialUnreads: { c_general: 2, c_dm: 4, c_random: 0 },
    activeConversationId: 'c_general',
    isDocumentHidden: true,
    previousUnreads: { c_general: 5, c_dm: 4 },
  });
  assert.deepEqual(hiddenReconciled, { c_general: 5, c_dm: 4, c_random: 0 });

  // Hidden tab with higher server count takes server count rather than zeroing
  const hiddenServerHigher = reconcileUnreadCounts({
    initialUnreads: { c_general: 3, c_dm: 0 },
    activeConversationId: 'c_general',
    isDocumentHidden: true,
    previousUnreads: { c_general: 1 },
  });
  assert.deepEqual(hiddenServerHigher, { c_general: 3, c_dm: 0 });

  const chatContextSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/context/ChatContext.tsx'), 'utf8');
  assert.equal(
    chatContextSrc.includes('let nextActiveId'),
    false,
    'ChatContext must not mutate a local variable inside a setState updater'
  );
  assert.ok(
    chatContextSrc.includes('resolveActiveConversationId') &&
      chatContextSrc.includes('reconcileUnreadCounts') &&
      chatContextSrc.includes('document.hidden'),
    'ChatContext must use deterministic active resolution and hidden-tab unread reconciliation'
  );
});

test('Hardening 4: malformed URLs never crash LinkPreviewCard and 400/404 are cached while 5xx/network retry', async () => {
  // Malformed URL safety
  assert.equal(extractSafeHostname('https://docs.example.com/path'), 'docs.example.com');
  assert.equal(extractSafeHostname('https://[invalid-host'), 'https://[invalid-host');
  assert.equal(extractSafeHostname('not a url at all'), 'not a url at all');

  const cardSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/LinkPreviewCard.tsx'),
    'utf8'
  );
  assert.ok(cardSrc.includes('extractSafeHostname'));
  assert.equal(cardSrc.includes('new URL('), false);

  assert.equal(shouldNegativelyCacheLinkPreviewStatus(400), true);
  assert.equal(shouldNegativelyCacheLinkPreviewStatus(404), true);
  assert.equal(shouldNegativelyCacheLinkPreviewStatus(500), false);
  assert.equal(shouldNegativelyCacheLinkPreviewStatus(503), false);

  // Behavioral caching test: 400/404 cached; 5xx and network errors NOT cached
  const callsByUrl: Record<string, number> = {};
  let transientAttempts = 0;
  let networkAttempts = 0;

  const loader = createLinkPreviewLoader(async (url) => {
    callsByUrl[url] = (callsByUrl[url] || 0) + 1;
    if (url.includes('/blocked-400')) {
      return { status: 400, data: null };
    }
    if (url.includes('/missing-404')) {
      return { status: 404, data: null };
    }
    if (url.includes('/flaky-503')) {
      transientAttempts += 1;
      if (transientAttempts === 1) {
        return { status: 503, data: null };
      }
      return { status: 200, data: { url, title: 'Recovered 503' } };
    }
    if (url.includes('/network-err')) {
      networkAttempts += 1;
      if (networkAttempts === 1) {
        throw new Error('Network down');
      }
      return { status: 200, data: { url, title: 'Recovered Network' } };
    }
    return { status: 200, data: { url, title: 'OK Card' } };
  });

  // 400 negatively cached
  assert.equal(await loader.load('https://example.com/blocked-400'), null);
  assert.equal(await loader.load('https://example.com/blocked-400'), null);
  assert.equal(callsByUrl['https://example.com/blocked-400'], 1);

  // 404 negatively cached
  assert.equal(await loader.load('https://example.com/missing-404'), null);
  assert.equal(await loader.load('https://example.com/missing-404'), null);
  assert.equal(callsByUrl['https://example.com/missing-404'], 1);

  // 503 NOT cached -> retries and succeeds
  assert.equal(await loader.load('https://example.com/flaky-503'), null);
  assert.equal(loader.hasCached('https://example.com/flaky-503'), false);
  const recovered503 = await loader.load('https://example.com/flaky-503');
  assert.equal(recovered503?.title, 'Recovered 503');
  assert.equal(callsByUrl['https://example.com/flaky-503'], 2);

  // Network exception NOT cached -> retries and succeeds
  assert.equal(await loader.load('https://example.com/network-err'), null);
  assert.equal(loader.hasCached('https://example.com/network-err'), false);
  const recoveredNet = await loader.load('https://example.com/network-err');
  assert.equal(recoveredNet?.title, 'Recovered Network');
  assert.equal(callsByUrl['https://example.com/network-err'], 2);
});

test('link previews handle HTTP success boundaries and cache only displayable results', async () => {
  const loader = createLinkPreviewLoader(async (url) => {
    const status = Number(new URL(url).pathname.slice(1));
    return { status, data: status === 204 ? { url } : { url, title: 'Preview' } };
  });
  for (const [status, title, cached] of [
    [199, undefined, false],
    [200, 'Preview', true],
    [204, undefined, true],
    [299, 'Preview', true],
    [300, undefined, false],
  ] as const) {
    const url = `https://example.com/${status}`;
    const preview = await loader.load(url);
    if (title === undefined) {
      assert.equal(preview, null, `HTTP ${status} has no preview`);
    } else {
      assert.equal(preview?.title, title, `HTTP ${status} preview`);
    }
    assert.equal(loader.hasCached(url), cached, `HTTP ${status} cache`);
  }
  const empty = createLinkPreviewLoader(async () => ({ status: 200, data: null }));
  const emptyUrl = 'https://example.com/no-metadata';
  assert.equal(await empty.load(emptyUrl), null);
  assert.equal(empty.hasCached(emptyUrl), true);
  for (const data of [
    { url: 'https://example.com/summary', description: 'Description only' },
    { url: 'https://example.com/image', image: 'https://example.com/preview.png' },
  ]) {
    const previews = createLinkPreviewLoader(async () => ({ status: 200, data }));
    assert.deepEqual(await previews.load(data.url), data);
  }
});

test('link previews share in-flight requests and evict the oldest entry when full', async () => {
  let calls = 0;
  const loader = createLinkPreviewLoader(async (url) => {
    calls += 1;
    return { status: 200, data: { url, title: 'Preview' } };
  });
  const firstUrl = 'https://example.com/0';
  const [first, duplicate] = await Promise.all([loader.load(firstUrl), loader.load(` ${firstUrl} `)]);
  assert.equal(first?.title, 'Preview');
  assert.deepEqual(first, duplicate);
  assert.equal(calls, 1);
  assert.deepEqual(await loader.load(firstUrl), first);
  assert.equal(calls, 1);
  for (let index = 1; index < 200; index += 1) {
    await loader.load(`https://example.com/${index}`);
  }
  assert.equal(loader.hasCached(firstUrl), true);
  await loader.load('https://example.com/200');
  assert.equal(loader.hasCached(firstUrl), false);
  assert.equal(loader.hasCached('https://example.com/1'), true);
  loader.clear();
  assert.equal(loader.hasCached('https://example.com/200'), false);
});

test('Production fix regression: extractErrorMessage handles Error, PostgrestError objects, strings, and fallback', () => {
  assert.equal(
    extractErrorMessage(new Error('Network timeout'), 'Fallback message'),
    'Network timeout'
  );
  assert.equal(
    extractErrorMessage(
      {
        code: 'PGRST200',
        message: "Could not find a relationship between 'workspace_members' and 'user_id'",
      },
      'Fallback message'
    ),
    "Could not find a relationship between 'workspace_members' and 'user_id' (PGRST200)"
  );
  assert.equal(
    extractErrorMessage({ detail: 'Forbidden channel access' }, 'Fallback message'),
    'Forbidden channel access'
  );
  assert.equal(extractErrorMessage('Plain failure string', 'Fallback message'), 'Plain failure string');
  assert.equal(extractErrorMessage({}, 'Fallback message'), 'Fallback message');
  assert.equal(extractErrorMessage(null, 'Fallback message'), 'Fallback message');
});

test('Production fix regression: fetchWorkspaceMembers avoids PGRST200 embedded profiles join and ChatContext isolates member failure', () => {
  const serviceSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/services/chatService.ts'), 'utf8');
  const fetchMembersStart = serviceSrc.indexOf('export async function fetchWorkspaceMembers');
  const fetchMembersEnd = serviceSrc.indexOf('export async function fetchWorkspaceConversations');
  assert.ok(fetchMembersStart !== -1 && fetchMembersEnd > fetchMembersStart);
  const fetchMembersBody = serviceSrc.slice(fetchMembersStart, fetchMembersEnd);

  // Must NOT embed profiles:user_id on workspace_members (no FK between workspace_members and profiles)
  assert.equal(fetchMembersBody.includes('profiles:user_id'), false);
  assert.equal(fetchMembersBody.includes(".from('workspace_members')"), true);
  assert.equal(fetchMembersBody.includes(".from('profiles')"), true);

  const contextSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/context/ChatContext.tsx'), 'utf8');
  assert.equal(contextSrc.includes('createWorkspaceLoadController('), true);
  assert.equal(contextSrc.includes('resetWorkspaceScopedState'), true);
  assert.equal(contextSrc.includes('invalidatePending'), true);

  const helpersSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/utils/chatHelpers.ts'), 'utf8');
  assert.equal(helpersSrc.includes('extractErrorMessage('), true);

  const messageListSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MessageList.tsx'),
    'utf8'
  );
  assert.equal(messageListSrc.includes('!activeConversation && conversationsError'), true);
  assert.equal(messageListSrc.includes('No conversation selected'), true);
});

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function createMockWorkspaceHarness(adapters: {
  fetchWorkspaceMembers: Parameters<typeof createWorkspaceLoadController>[0]['fetchWorkspaceMembers'];
  fetchWorkspaceConversations: Parameters<typeof createWorkspaceLoadController>[0]['fetchWorkspaceConversations'];
  fetchInitialUnreadCounts: Parameters<typeof createWorkspaceLoadController>[0]['fetchInitialUnreadCounts'];
}) {
  const state = {
    workspaceMembers: [] as Array<{ id: string; display_name: string; email: string; avatar_url: string | null }>,
    conversations: [] as Array<{ id: string; workspace_id: string; type: 'channel' | 'dm'; name: string | null; is_private: boolean; created_by: string; created_at: string; updated_at: string }>,
    activeConversationId: null as string | null,
    unreadCounts: {} as Record<string, number>,
    loadingConversations: false,
    loadingMembers: false,
    membersError: null as string | null,
    conversationsError: null as string | null,
    resetCount: 0,
    memberErrors: [] as unknown[],
  };

  const controller = createWorkspaceLoadController(
    {
      ...adapters,
      getActiveConversationId: () => state.activeConversationId,
      isDocumentHidden: () => false,
    },
    {
      resetWorkspaceState: () => {
        state.resetCount += 1;
        state.workspaceMembers = [];
        state.conversations = [];
        state.activeConversationId = null;
        state.unreadCounts = {};
        state.membersError = null;
        state.conversationsError = null;
      },
      setWorkspaceMembers: (members) => {
        state.workspaceMembers = members;
      },
      setLoadingMembers: (loading) => {
        state.loadingMembers = loading;
      },
      setMembersError: (error) => {
        state.membersError = error;
      },
      setConversations: (convs) => {
        state.conversations = convs;
      },
      selectActiveConversation: (id) => {
        state.activeConversationId = id;
      },
      updateUnreadCounts: (updater) => {
        state.unreadCounts = updater(state.unreadCounts);
      },
      setLoadingConversations: (loading) => {
        state.loadingConversations = loading;
      },
      setConversationsError: (err) => {
        state.conversationsError = err;
      },
      onMembersError: (err) => {
        state.memberErrors.push(err);
      },
    }
  );

  return { state, controller };
}

test('refresh after invalidation keeps older same-workspace responses from replacing current data', async () => {
  const oldMembers = createDeferred<UserProfile[]>();
  const oldConversations = createDeferred<Conversation[]>();
  const currentMembers = [{ id: 'u-new', display_name: 'Current Member', email: 'current@example.com', avatar_url: null }];
  const currentConversation = {
    id: 'c-new', workspace_id: 'ws', type: 'channel' as const, name: 'announcements',
    is_private: false, created_by: 'u-me', created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
  };
  let memberLoads = 0;
  let conversationLoads = 0;
  const { controller, state } = createMockWorkspaceHarness({
    fetchWorkspaceMembers: async () => memberLoads++ === 0 ? oldMembers.promise : currentMembers,
    fetchWorkspaceConversations: async () => conversationLoads++ === 0 ? oldConversations.promise : [currentConversation],
    fetchInitialUnreadCounts: async () => ({}),
  });

  assert.equal(controller.syncWorkspace('ws', 'u-me'), true);
  assert.equal(controller.syncWorkspace('ws', 'u-me'), false);
  assert.equal(state.resetCount, 1);
  const older = controller.load('ws', 'u-me');
  assert.equal(state.loadingMembers, true);
  controller.invalidatePending();
  await controller.load('ws', 'u-me');

  oldMembers.reject(new Error('Stale member failure'));
  oldConversations.resolve([{ ...currentConversation, id: 'c-old' }]);
  await older;
  assert.deepEqual(state.workspaceMembers, currentMembers);
  assert.deepEqual(state.conversations, [currentConversation]);
  assert.equal(state.loadingMembers, false);
  assert.equal(state.membersError, null);
  assert.equal(state.activeConversationId, 'c-new');

  await controller.load('ws', null);
  assert.equal(memberLoads, 2);
  assert.equal(conversationLoads, 2);
  assert.equal(state.loadingMembers, false);
  assert.equal(state.loadingConversations, false);
  assert.deepEqual(state.conversations, []);
});

test('rapid workspace round trip never applies the first visit’s results', async () => {
  const firstVisit = createDeferred<Conversation[]>();
  let visits = 0;
  const { controller, state } = createMockWorkspaceHarness({
    fetchWorkspaceMembers: async () => [],
    fetchWorkspaceConversations: async () => visits++ === 0 ? firstVisit.promise : [],
    fetchInitialUnreadCounts: async () => ({}),
  });
  assert.equal(controller.syncWorkspace(null, null), true);
  assert.equal(controller.syncWorkspace('ws-a', null), false);
  assert.equal(controller.syncWorkspace(null, 'u-me'), false);
  const oldLoad = controller.load('ws-a', 'u-me');
  await controller.load('ws-b', 'u-me');
  controller.syncWorkspace('ws-a', 'u-me');
  await controller.load('ws-a', 'u-me');
  firstVisit.resolve([{
    id: 'old', name: 'old', workspace_id: 'ws-a', type: 'channel', is_private: false,
    created_by: 'u-me', created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
  }]);
  await oldLoad;
  assert.deepEqual(state.conversations, []);
  assert.equal(state.activeConversationId, null);
  assert.equal(state.resetCount, 4);
});

test('signing out while members are loading resets loading flags without starting a new fetch', async () => {
  const members = createDeferred<UserProfile[]>();
  let requests = 0;
  const { controller, state } = createMockWorkspaceHarness({
    fetchWorkspaceMembers: async () => {
      requests++;
      return members.promise;
    },
    fetchWorkspaceConversations: async () => [],
    fetchInitialUnreadCounts: async () => ({}),
  });
  await controller.load('ws', 'u-me');
  assert.equal(state.loadingMembers, true);
  await controller.load(null, 'u-me');
  assert.equal(requests, 1);
  assert.equal(state.loadingMembers, false);
  assert.equal(state.loadingConversations, false);
  members.resolve([{ id: 'old', display_name: 'Old Member', email: 'old@example.com', avatar_url: null }]);
  await new Promise<void>((resolve) => setImmediate(resolve));
  assert.deepEqual(state.workspaceMembers, []);
});

test('Workspace switch clears A members immediately and keeps B conversations usable if B member lookup fails', async () => {
  const membersA = [
    { id: 'u-a1', display_name: 'Alice A', email: 'a1@example.com', avatar_url: null },
  ];
  const convA = [
    {
      id: 'conv-a-gen',
      workspace_id: 'ws-a',
      type: 'channel' as const,
      name: 'general',
      is_private: false,
      created_by: 'u-a1',
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    },
  ];
  const convB = [
    {
      id: 'conv-b-gen',
      workspace_id: 'ws-b',
      type: 'channel' as const,
      name: 'general',
      is_private: false,
      created_by: 'u-b1',
      created_at: '2026-12-01T01:00:00Z',
      updated_at: '2026-12-01T01:00:00Z',
    },
    {
      id: 'conv-b-eng',
      workspace_id: 'ws-b',
      type: 'channel' as const,
      name: 'engineering',
      is_private: false,
      created_by: 'u-b1',
      created_at: '2026-12-01T01:05:00Z',
      updated_at: '2026-12-01T01:05:00Z',
    },
  ];

  const deferredMembersB = createDeferred<typeof membersA>();
  const deferredConvB = createDeferred<typeof convB>();
  const deferredUnreadB = createDeferred<Record<string, number>>();

  const { state, controller } = createMockWorkspaceHarness({
    fetchWorkspaceMembers: async (wsId) => {
      if (wsId === 'ws-a') return membersA;
      return deferredMembersB.promise;
    },
    fetchWorkspaceConversations: async (wsId) => {
      if (wsId === 'ws-a') return convA;
      return deferredConvB.promise;
    },
    fetchInitialUnreadCounts: async (wsId) => {
      if (wsId === 'ws-a') return { 'conv-a-gen': 3 };
      return deferredUnreadB.promise;
    },
  });

  // 1. Load Workspace A completely
  await controller.load('ws-a', 'u-me');
  assert.deepEqual(state.workspaceMembers.map((m) => m.id), ['u-a1']);
  assert.equal(state.activeConversationId, 'conv-a-gen');

  // 2. Switch to Workspace B: previous members, conversations, active conv, unreads cleared immediately
  controller.syncWorkspace('ws-b', 'u-me');
  assert.deepEqual(state.workspaceMembers, []);
  assert.deepEqual(state.conversations, []);
  assert.equal(state.activeConversationId, null);
  assert.deepEqual(state.unreadCounts, {});

  // 3. Start loading Workspace B; reject B's member lookup while B's conversations succeed
  const loadBPromise = controller.load('ws-b', 'u-me');
  deferredMembersB.reject(new Error('Workspace B members failed'));
  deferredConvB.resolve(convB);
  deferredUnreadB.resolve({ 'conv-b-gen': 0, 'conv-b-eng': 4 });
  await loadBPromise;

  // B must NOT retain A's members and conversations must remain usable with zero conversation error
  assert.deepEqual(state.workspaceMembers, []);
  assert.equal(state.conversationsError, null);
  assert.equal(state.membersError, 'Workspace B members failed');
  assert.equal(state.loadingConversations, false);
  assert.equal(state.loadingMembers, false);
  assert.deepEqual(state.conversations.map((c) => c.id), ['conv-b-gen', 'conv-b-eng']);
  assert.equal(state.activeConversationId, 'conv-b-gen');
  assert.deepEqual(state.unreadCounts, { 'conv-b-gen': 0, 'conv-b-eng': 4 });
  assert.equal(state.memberErrors.length, 1);
});

test('Race condition: stale A member, conversation, and unread responses finishing after B are discarded', async () => {
  const membersA = createDeferred<Array<{ id: string; display_name: string; email: string; avatar_url: string | null }>>();
  const convA = createDeferred<Array<{ id: string; workspace_id: string; type: 'channel'; name: string | null; is_private: boolean; created_by: string; created_at: string; updated_at: string }>>();
  const unreadA = createDeferred<Record<string, number>>();

  const membersBData = [
    { id: 'u-b1', display_name: 'Bob B', email: 'b1@example.com', avatar_url: null },
  ];
  const convBData = [
    {
      id: 'conv-b-general',
      workspace_id: 'ws-b',
      type: 'channel' as const,
      name: 'general',
      is_private: false,
      created_by: 'u-b1',
      created_at: '2026-12-01T02:00:00Z',
      updated_at: '2026-12-01T02:00:00Z',
    },
    {
      id: 'conv-b-alerts',
      workspace_id: 'ws-b',
      type: 'channel' as const,
      name: 'alerts',
      is_private: false,
      created_by: 'u-b1',
      created_at: '2026-12-01T02:01:00Z',
      updated_at: '2026-12-01T02:01:00Z',
    },
  ];

  const { state, controller } = createMockWorkspaceHarness({
    fetchWorkspaceMembers: (wsId) =>
      wsId === 'ws-a' ? membersA.promise : Promise.resolve(membersBData),
    fetchWorkspaceConversations: (wsId) =>
      wsId === 'ws-a' ? convA.promise : Promise.resolve(convBData),
    fetchInitialUnreadCounts: (wsId) =>
      wsId === 'ws-a' ? unreadA.promise : Promise.resolve({ 'conv-b-general': 0, 'conv-b-alerts': 2 }),
  });

  // Start Workspace A load (slow)
  const loadAPromise = controller.load('ws-a', 'u-me');

  // Switch immediately to Workspace B and let B complete first
  controller.invalidatePending();
  controller.syncWorkspace('ws-b', 'u-me');
  await controller.load('ws-b', 'u-me');

  assert.deepEqual(state.workspaceMembers.map((m) => m.id), ['u-b1']);
  assert.deepEqual(state.conversations.map((c) => c.id), ['conv-b-general', 'conv-b-alerts']);
  assert.equal(state.activeConversationId, 'conv-b-general');
  assert.deepEqual(state.unreadCounts, { 'conv-b-general': 0, 'conv-b-alerts': 2 });

  // Now resolve ALL delayed Workspace A responses AFTER B has finished
  membersA.resolve([
    { id: 'u-a-stale', display_name: 'Stale A', email: 'stale@example.com', avatar_url: null },
  ]);
  convA.resolve([
    {
      id: 'conv-a-stale',
      workspace_id: 'ws-a',
      type: 'channel',
      name: 'general',
      is_private: false,
      created_by: 'u-a-stale',
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    },
  ]);
  unreadA.resolve({ 'conv-a-stale': 99 });
  await loadAPromise;

  // B's state must be 100% intact with zero contamination from A
  assert.deepEqual(state.workspaceMembers.map((m) => m.id), ['u-b1']);
  assert.deepEqual(state.conversations.map((c) => c.id), ['conv-b-general', 'conv-b-alerts']);
  assert.equal(state.activeConversationId, 'conv-b-general');
  assert.deepEqual(state.unreadCounts, { 'conv-b-general': 0, 'conv-b-alerts': 2 });
  assert.equal(state.conversationsError, null);
  assert.equal(state.loadingConversations, false);
});

test('Race condition: stale A failure or completion does not reset B loading state or set error in B', async () => {
  const convA = createDeferred<never>();
  const convB = createDeferred<Array<{ id: string; workspace_id: string; type: 'channel'; name: string | null; is_private: boolean; created_by: string; created_at: string; updated_at: string }>>();
  const unreadB = createDeferred<Record<string, number>>();

  const { state, controller } = createMockWorkspaceHarness({
    fetchWorkspaceMembers: async () => [],
    fetchWorkspaceConversations: (wsId) => (wsId === 'ws-a' ? convA.promise : convB.promise),
    fetchInitialUnreadCounts: (wsId) =>
      wsId === 'ws-b' ? unreadB.promise : Promise.resolve({}),
  });

  const loadAPromise = controller.load('ws-a', 'u-me');

  // Switch to B while B's requests are still in flight
  controller.syncWorkspace('ws-b', 'u-me');
  const loadBPromise = controller.load('ws-b', 'u-me');
  assert.equal(state.loadingConversations, true);

  // Stale A fails while B is still loading: must NOT clear B's loading flag or set error in B
  convA.reject(new Error('Workspace A failed late'));
  await loadAPromise;

  assert.equal(state.loadingConversations, true);
  assert.equal(state.conversationsError, null);

  // Finish B cleanly
  convB.resolve([
    {
      id: 'conv-b-only',
      workspace_id: 'ws-b',
      type: 'channel',
      name: 'general',
      is_private: false,
      created_by: 'u-b1',
      created_at: '2026-12-01T03:00:00Z',
      updated_at: '2026-12-01T03:00:00Z',
    },
  ]);
  unreadB.resolve({ 'conv-b-only': 0 });
  await loadBPromise;

  assert.equal(state.loadingConversations, false);
  assert.equal(state.conversationsError, null);
  assert.deepEqual(state.conversations.map((c) => c.id), ['conv-b-only']);
});



test('workspace chat remounts when the signed-in user or active workspace changes', () => {
  const page = readFileSync(resolve(FRONTEND_ROOT, 'src/pages/WorkspaceChatPage.tsx'), 'utf8');
  assert.match(page, /const chatScope = .*user\?\.id.*currentWorkspace\?\.id/);
  assert.match(page, /<ChatProvider key=\{chatScope\}>/);
});

test('DM discovery: filterWorkspaceMembersForDm searches name and email, excludes self, and matches workspace scope', () => {
  const wsAMembers = [
    { id: 'u-me', display_name: 'Krish', email: 'krish@actionpulse.dev', avatar_url: null },
    { id: 'u-1', display_name: 'Ananya Rao', email: 'ananya@team.io', avatar_url: null },
    { id: 'u-2', display_name: 'Neel Shah', email: 'neel.product@gmail.com', avatar_url: null },
  ];

  // Excludes self
  const allEligible = filterWorkspaceMembersForDm(wsAMembers, 'u-me', '');
  assert.deepEqual(allEligible.map((m) => m.id), ['u-1', 'u-2']);

  // Matches display_name case-insensitively
  const byName = filterWorkspaceMembersForDm(wsAMembers, 'u-me', 'ananya');
  assert.deepEqual(byName.map((m) => m.id), ['u-1']);

  // Matches email case-insensitively
  const byEmail = filterWorkspaceMembersForDm(wsAMembers, 'u-me', 'PRODUCT@GMAIL');
  assert.deepEqual(byEmail.map((m) => m.id), ['u-2']);
  assert.deepEqual(
    filterWorkspaceMembersForDm([{ ...wsAMembers[2], display_name: null }], 'u-me', 'PRODUCT@GMAIL')
      .map((m) => m.id),
    ['u-2']
  );

  // Empty search result handling
  assert.deepEqual(filterWorkspaceMembersForDm(wsAMembers, 'u-me', 'nonexistent-person'), []);
});

test('DM discovery: findExistingDmForUser and findExistingGroupDm locate 1:1 DMs and deduplicate group DMs', () => {
  const u1 = { id: 'u-1', display_name: 'Alice', email: 'alice@a.com', avatar_url: null };
  const u2 = { id: 'u-2', display_name: 'Bob', email: 'bob@a.com', avatar_url: null };

  const conversations = [
    {
      id: 'ch-gen',
      workspace_id: 'ws-a',
      type: 'channel' as const,
      name: 'general',
      is_private: false,
      created_by: 'u-me',
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
    },
    {
      id: 'dm-1on1-u1',
      workspace_id: 'ws-a',
      type: 'dm' as const,
      name: 'Alice',
      is_private: true,
      created_by: 'u-me',
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
      other_user: u1,
      other_users: [u1],
    },
    {
      id: 'dm-group-u1-u2',
      workspace_id: 'ws-a',
      type: 'dm' as const,
      name: 'Sprint Trio',
      is_private: true,
      created_by: 'u-me',
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
      other_user: u1,
      other_users: [u1, u2],
    },
  ];

  // Single 1:1 DM lookup finds u-1 only (not u-2 via group DM)
  assert.equal(findExistingDmForUser(conversations, 'u-1')?.id, 'dm-1on1-u1');
  assert.equal(findExistingDmForUser(conversations, 'u-2'), null);
  assert.equal(findExistingDmForUser([conversations[2]], 'u-1'), null);
  assert.equal(findExistingDmForUser([{ ...conversations[1], other_user: undefined }], 'u-1')?.id, 'dm-1on1-u1');
  assert.equal(findExistingDmForUser([{ ...conversations[1], other_users: undefined }], 'u-1')?.id, 'dm-1on1-u1');

  // Exact participant set matches group DM regardless of selection order
  assert.equal(findExistingGroupDm(conversations, ['u-2', 'u-1'])?.id, 'dm-group-u1-u2');
  assert.equal(findExistingGroupDm(conversations, ['u-1', 'u-2', 'u-3']), null);
  assert.equal(findExistingGroupDm(conversations, ['u-1']), null);
  assert.equal(findExistingGroupDm([{ ...conversations[2], other_users: undefined }], ['u-1', 'u-2']), null);
});

test('DM UI & Modal wiring: NewDmModal uses ChatModalShell and WorkspaceChatPage hoists modal across layouts', () => {
  const newDmSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/NewDmModal.tsx'),
    'utf8'
  );
  assert.equal(newDmSrc.includes('<ChatModalShell'), true);
  assert.equal(newDmSrc.includes('filterWorkspaceMembersForDm'), true);
  assert.equal(newDmSrc.includes('findExistingGroupDm'), true);
  assert.equal(newDmSrc.includes('loadingMembers'), true);
  assert.equal(newDmSrc.includes('membersError'), true);

  const sidebarSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ChatSidebar.tsx'),
    'utf8'
  );
  assert.equal(sidebarSrc.includes('New Message'), true);
  assert.equal(sidebarSrc.includes('Start a direct message'), true);
  assert.equal(sidebarSrc.includes('onOpenNewDm'), true);

  const pageSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/pages/WorkspaceChatPage.tsx'),
    'utf8'
  );
  assert.equal(pageSrc.includes('onOpenNewDm'), true);
  assert.equal(pageSrc.includes('<NewDmModal'), true);
});

test('DM names & avatars: resolves 1:1 DM participant name from profile/UUID and never exposes raw dm:/gdm:/UUID strings', () => {
  const meId = '2ccfa7ca-888b-4255-a3d6-03314d027f5f';
  const manaliId = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee';
  const ananyaId = 'bbbbbbbb-cccc-4ddd-8eee-ffffffffffff';
  const rawDmKey = `dm:${meId}:${manaliId}`;

  assert.equal(isInternalConversationIdentifier(rawDmKey), true);
  assert.equal(isInternalConversationIdentifier('gdm:1234567890abcdef'), true);
  assert.equal(isInternalConversationIdentifier(manaliId), true);
  assert.equal(isInternalConversationIdentifier('Manali'), false);
  assert.equal(isInternalConversationIdentifier('   '), false);
  assert.equal(isInternalConversationIdentifier(null), false);
  assert.equal(sanitizeConversationLabel(rawDmKey, 'dm'), 'Direct Message');
  assert.equal(sanitizeConversationLabel('  Engineering  ', 'channel'), 'Engineering');
  assert.equal(sanitizeConversationLabel('', 'dm', 'Fallback label'), 'Fallback label');
  assert.equal(extractDmOtherUserIdFromName(rawDmKey, meId), manaliId);
  assert.equal(extractDmOtherUserIdFromName(`dm:${meId}`, meId), meId);

  const members = [
    { id: meId, display_name: 'Neel', email: 'neel@team.io', avatar_url: null },
    {
      id: manaliId,
      display_name: 'Manali',
      email: 'manali@team.io',
      avatar_url: 'https://cdn.example.com/manali.png',
    },
    { id: ananyaId, display_name: 'Ananya', email: 'ananya@team.io', avatar_url: null },
  ];

  // 1. Even if DB row has raw `dm:<uuid1>:<uuid2>` name and empty other_users,
  // excluding current user resolves Manali + her avatar cleanly
  const raw1on1Conv = {
    id: 'conv-dm-1',
    workspace_id: 'ws-1',
    type: 'dm' as const,
    name: rawDmKey,
    is_private: true,
    created_by: meId,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    other_users: [{ id: meId, display_name: 'Neel', email: 'neel@team.io', avatar_url: null }],
  };

  const [resolved1on1] = enrichWorkspaceConversations([raw1on1Conv], meId, members);
  assert.equal(resolved1on1.name, 'Manali');
  assert.equal(resolved1on1.other_user?.id, manaliId);
  assert.equal(resolved1on1.other_user?.avatar_url, 'https://cdn.example.com/manali.png');

  // 2. Missing profile falls back cleanly to Direct Message (never dm:... or UUID)
  const [missingProfileConv] = enrichWorkspaceConversations([raw1on1Conv], meId, []);
  assert.equal(missingProfileConv.name, 'Direct Message');
  assert.equal(missingProfileConv.name.includes('dm:'), false);
  assert.equal(missingProfileConv.name.includes(manaliId), false);

  const [resolvedChannel] = enrichWorkspaceConversations([{
    ...raw1on1Conv, type: 'channel', name: '  Engineering  ',
  }], meId);
  assert.equal(resolvedChannel.name, 'Engineering');

  const emailProfile = {
    id: manaliId, display_name: 'Unknown User', email: 'teammate@example.com', avatar_url: null,
  };
  const profileViaEmail = resolveDmConversationDisplay({
    ...raw1on1Conv, name: 'Direct Message', other_users: [], other_user: emailProfile,
  }, meId);
  assert.equal(profileViaEmail.name, 'teammate');
  assert.equal(profileViaEmail.other_user?.email, 'teammate@example.com');

  const savedProfile = members[1];
  const partialProfile = { ...savedProfile, email: '', avatar_url: null };
  const enrichedProfile = resolveDmConversationDisplay({
    ...raw1on1Conv, name: 'Personal chat', other_users: [partialProfile],
  }, meId, new Map([[savedProfile.id, savedProfile]]));
  assert.equal(enrichedProfile.name, 'Manali');
  assert.equal(enrichedProfile.other_user?.email, savedProfile.email);
  assert.equal(enrichedProfile.other_user?.avatar_url, savedProfile.avatar_url);

  const fallbackTopic = resolveDmConversationDisplay({
    ...raw1on1Conv,
    name: 'Direct Message',
    topic: '  Release updates  ',
    other_users: [],
    other_user: { ...emailProfile, display_name: rawDmKey, email: `${manaliId}@example.com` },
  }, meId);
  assert.equal(fallbackTopic.name, 'Release updates');

  const namedGroup = resolveDmConversationDisplay({
    ...raw1on1Conv, name: '  Release Team  ', topic: meId, other_users: [members[1], members[2]],
  }, meId);
  assert.equal(namedGroup.name, 'Release Team');
  const emptyGroup = resolveDmConversationDisplay({
    ...raw1on1Conv, name: 'gdm:empty', other_users: [],
  }, meId);
  assert.equal(emptyGroup.name, 'Group Conversation');
  const partiallyNamedGroup = resolveDmConversationDisplay({
    ...raw1on1Conv, name: 'gdm:partial', other_users: [
      savedProfile,
      { id: ananyaId, display_name: 'Unknown User', email: '', avatar_url: null },
    ],
  }, meId);
  assert.equal(partiallyNamedGroup.name, 'Manali');

  // 3. Group DM with topic uses custom topic; without topic uses participant display names
  const groupWithTopic = resolveDmConversationDisplay(
    {
      id: 'conv-gdm-1',
      workspace_id: 'ws-1',
      type: 'dm',
      name: 'gdm:abcdef1234567890',
      topic: 'Sprint 2 Sync',
      is_private: true,
      created_by: meId,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
      other_users: [members[1], members[2]],
    },
    meId
  );
  assert.equal(groupWithTopic.name, 'Sprint 2 Sync');

  const groupWithoutTopic = resolveDmConversationDisplay(
    {
      id: 'conv-gdm-2',
      workspace_id: 'ws-1',
      type: 'dm',
      name: 'gdm:fedcba0987654321',
      topic: null,
      is_private: true,
      created_by: meId,
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-01T00:00:00Z',
      other_users: [members[1], members[2]],
    },
    meId
  );
  assert.equal(groupWithoutTopic.name, 'Manali, Ananya');

  // 4. UI & Context wiring verify sanitization & peer avatar support
  const contextSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/context/ChatContext.tsx'), 'utf8');
  assert.equal(contextSrc.includes('enrichWorkspaceConversations('), true);

  const sidebarSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ChatSidebar.tsx'),
    'utf8'
  );
  assert.equal(sidebarSrc.includes('sanitizeConversationLabel'), true);
  assert.equal(sidebarSrc.includes('dm.other_user?.avatar_url'), true);

  const headerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ConversationHeader.tsx'),
    'utf8'
  );
  assert.equal(headerSrc.includes('sanitizeConversationLabel'), true);
  assert.equal(headerSrc.includes('activeConversation.other_user?.avatar_url'), true);

  const drawerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ConversationDetailsDrawer.tsx'),
    'utf8'
  );
  assert.equal(drawerSrc.includes('sanitizeConversationLabel'), true);

  const composerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MessageComposer.tsx'),
    'utf8'
  );
  assert.equal(composerSrc.includes('sanitizeConversationLabel'), true);

  const listSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MessageList.tsx'),
    'utf8'
  );
  assert.equal(listSrc.includes('sanitizeConversationLabel'), true);

  const forwardSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ForwardMessageModal.tsx'),
    'utf8'
  );
  assert.equal(forwardSrc.includes('sanitizeConversationLabel'), true);

  const searchSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ChatSearchModal.tsx'),
    'utf8'
  );
  assert.equal(searchSrc.includes('sanitizeConversationLabel'), true);
});

test('Part 4 @mention notifications: boundary detection, title formatting, dedupe, and UI jump/scroll wiring', () => {
  const manaliUser = {
    id: 'user-manali-1',
    email: 'manali.malani@team.io',
    user_metadata: { display_name: 'Manali Malani', full_name: 'Manali Malani' },
  };

  assert.equal(isUserMentionedInContent('Hey @Manali please review', manaliUser), true);
  assert.equal(isUserMentionedInContent('cc @[Manali Malani] on this', manaliUser), true);
  assert.equal(isUserMentionedInContent('Ping <@user-manali-1>', manaliUser), true);
  assert.equal(isUserMentionedInContent('Ping @manali.malani', manaliUser), true);
  // Ignores email addresses and partial prefix matches
  assert.equal(isUserMentionedInContent('Send mail to test@manali.com', manaliUser), false);
  assert.equal(isUserMentionedInContent('Hey @Man check later', manaliUser), false);

  assert.equal(
    buildMentionNotificationTitle('Krishna', 'general', 'channel'),
    'Krishna mentioned you in #general'
  );
  assert.equal(
    buildMentionNotificationTitle('Krishna', 'gdm:123456', 'dm'),
    'Krishna mentioned you in group conversation'
  );

  // Synthetic realtime notification upgrades seamlessly to persistent DB notification without duplication
  const rtItem = {
    id: 'rt-msg-1',
    user_id: 'user-manali-1',
    workspace_id: 'ws-1',
    conversation_id: 'conv-1',
    message_id: 'msg-1',
    event_type: 'chat_mention',
    title: 'Krishna mentioned you in #general',
    body: 'Hey @Manali check this',
    is_read: false,
    created_at: '2026-12-02T12:00:00Z',
  };
  const dbItem = {
    ...rtItem,
    id: 'db-notif-uuid-1',
  };
  const merged = mergeUniqueMentionNotification(mergeUniqueMentionNotification([], rtItem), dbItem);
  assert.equal(merged.length, 1);
  assert.equal(merged[0].id, 'db-notif-uuid-1');

  // If synthetic notification was clicked/read BEFORE persisted DB notification arrived via Realtime,
  // upgrading to the persistent UUID must preserve read state so unread count never regresses!
  const clickedRtItem = { ...rtItem, is_read: true, read_at: '2026-12-02T12:00:02Z' };
  const mergedClicked = mergeUniqueMentionNotification(
    mergeUniqueMentionNotification([], clickedRtItem),
    dbItem
  );
  assert.equal(mergedClicked.length, 1);
  assert.equal(mergedClicked[0].id, 'db-notif-uuid-1');
  assert.equal(mergedClicked[0].is_read, true);
  assert.equal(mergedClicked[0].read_at, '2026-12-02T12:00:02Z');

  // Calling again with same DB notification or reversed order stays idempotent
  assert.equal(mergeUniqueMentionNotification(merged, dbItem).length, 1);
  assert.equal(mergeUniqueMentionNotification([dbItem], rtItem).length, 1);

  const serviceSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/services/chatService.ts'), 'utf8');
  assert.equal(serviceSrc.includes('triggerMessageMentionNotifications('), true);
  assert.equal(serviceSrc.includes('/api/chat/notifications'), true);
  assert.equal(serviceSrc.includes('throw new Error('), true);

  const contextSrc = readFileSync(resolve(FRONTEND_ROOT, 'src/context/ChatContext.tsx'), 'utf8');
  assert.equal(contextSrc.includes("table: 'notifications'"), true);
  assert.equal(contextSrc.includes('seenMentionMessageIdsRef'), true);
  assert.equal(contextSrc.includes('clickedMentionMessageIdsRef'), true);
  assert.equal(contextSrc.includes('dispatchMentionsWithRetry('), true);
  assert.equal(contextSrc.includes('mentionNotificationsError'), true);
  assert.equal(contextSrc.includes('jumpToMessage'), true);
  assert.equal(contextSrc.includes('unreadMentionCount'), true);

  const bellSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/notifications/MentionNotificationsBell.tsx'),
    'utf8'
  );
  assert.equal(bellSrc.includes('Retry'), true);

  const toastSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ChatNotificationToast.tsx'),
    'utf8'
  );
  assert.equal(toastSrc.includes('jumpToMessage('), true);

  const msgListSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MessageList.tsx'),
    'utf8'
  );
  assert.equal(msgListSrc.includes('scrollIntoView('), true);

  const msgItemSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MessageItem.tsx'),
    'utf8'
  );
  assert.equal(msgItemSrc.includes('id={`msg-${message.id}`}'), true);
  assert.equal(msgItemSrc.includes('allowMassMention: isChannelOrGroupDm'), true);

  // @everyone & @all boundary matching + composer picker wiring
  assert.equal(isUserMentionedInContent('Hey @everyone!', manaliUser), true);
  assert.equal(isUserMentionedInContent('Notice @all please read', manaliUser), true);
  assert.equal(isUserMentionedInContent('Email ops@everyone.com or @allhands', manaliUser), false);
  assert.equal(
    isUserMentionedInContent('Hey @everyone', manaliUser, { allowMassMention: false }),
    false
  );

  const pickerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MentionPicker.tsx'),
    'utf8'
  );
  assert.equal(pickerSrc.includes('@everyone'), true);
  assert.equal(pickerSrc.includes('onSelectMassMention'), true);

  const composerSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/MessageComposer.tsx'),
    'utf8'
  );
  assert.equal(composerSrc.includes('allowEveryone={isChannelOrGroupDm}'), true);
  assert.equal(composerSrc.includes('onSelectMassMention={(token) => insertMentionToken(token)}'), true);

  const sampleMembers = [
    { id: 'u1', display_name: 'Manali Malani', email: 'manali@team.io', avatar_url: null },
    { id: 'u2', display_name: 'Ananya Rao', email: 'ananya@team.io', avatar_url: null },
  ];
  assert.equal(
    buildMentionPickerOptions('', sampleMembers, true).map((o) =>
      o.kind === 'mass' ? o.handle : o.member.display_name
    )[0],
    '@everyone'
  );
  assert.equal(
    buildMentionPickerOptions('al', sampleMembers, true).some(
      (o) => o.kind === 'mass' && o.handle === '@all'
    ),
    true
  );
  // Trailing space closes mass mention & empty member list so Enter sends message cleanly
  assert.equal(buildMentionPickerOptions('everyone ', sampleMembers, true).length, 0);
  // 1:1 DMs do not offer @everyone or @all
  assert.equal(
    buildMentionPickerOptions('all', sampleMembers, false).some((o) => o.kind === 'mass'),
    false
  );

  // Tokenizer separates @everyone from prose words & preserves email addresses
  assert.deepEqual(
    tokenizeInlineMessage('Hey @everyone check @Manali Malani or ops@all.com', sampleMembers),
    [
      { type: 'text', value: 'Hey ' },
      { type: 'mention', value: '@everyone' },
      { type: 'text', value: ' check ' },
      { type: 'mention', value: '@Manali Malani' },
      { type: 'text', value: ' or ops@all.com' },
    ]
  );

  const navbarSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/layout/Navbar.tsx'),
    'utf8'
  );
  assert.equal(navbarSrc.includes('MentionNotificationsBell'), true);
});

test('PR2 regression: BrowseChannelsView replaces chat pane, gates header/composer, refreshes members live, and wires dashboard theme', async () => {
  const newDmSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/NewDmModal.tsx'),
    'utf8'
  );
  assert.equal(newDmSrc.includes('refreshMembers'), true);

  const pageSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/pages/WorkspaceChatPage.tsx'),
    'utf8'
  );
  assert.equal(pageSrc.includes('<BrowseChannelsView'), true);
  assert.equal(pageSrc.includes('showBrowseChannels ?'), true);
  assert.equal(pageSrc.includes('activeConversation &&'), true);
  assert.equal(pageSrc.includes('useDashboardTheme'), true);
  assert.equal(pageSrc.includes('data-dashboard-theme'), true);
  assert.equal(pageSrc.includes('DashboardLightContext.Provider'), true);
  assert.equal(pageSrc.includes('dashboardTheme={{ light, toggle: toggleTheme }}'), true);

  const modalShellSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/ChatModalShell.tsx'),
    'utf8'
  );
  assert.equal(modalShellSrc.includes('useDashboardLight'), true);
  assert.equal(modalShellSrc.includes('data-dashboard-theme'), true);
  assert.equal(modalShellSrc.includes('chat-surface'), true);

  const browseSrc = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/chat/BrowseChannelsModal.tsx'),
    'utf8'
  );
  assert.equal(browseSrc.includes('export function BrowseChannelsView'), true);
  assert.equal(browseSrc.includes('leaveChannel'), true);
  assert.equal(browseSrc.includes('recentlyJoined'), true);
  assert.equal(browseSrc.includes('Open'), true);

  const themeCss = readFileSync(
    resolve(FRONTEND_ROOT, 'src/dashboard-theme.css'),
    'utf8'
  );
  assert.equal(themeCss.includes('--chat-stage:'), true);
  assert.equal(themeCss.includes('[data-dashboard-theme] .chat-stage'), true);

  // Verify refreshMembers keeps workspace race isolation and only updates members
  let memberFetchCount = 0;
  const deferredMembersA = createDeferred<
    Array<{ id: string; display_name: string | null; email: string | null }>
  >();
  const { state, controller } = createMockWorkspaceHarness({
    fetchWorkspaceConversations: async () => [],
    fetchWorkspaceMembers: async (wsId) => {
      memberFetchCount += 1;
      if (wsId === 'ws-a' && memberFetchCount === 2) {
        return deferredMembersA.promise;
      }
      return [{ id: `u-${wsId}-${memberFetchCount}`, display_name: `User ${wsId}`, email: null }];
    },
    fetchInitialUnreadCounts: async () => ({}),
  });

  await controller.load('ws-a', 'u-me');
  assert.deepEqual(
    state.workspaceMembers.map((m) => m.id),
    ['u-ws-a-1']
  );

  // Start slow live member refresh for ws-a, then switch to ws-b before it resolves
  const inflightRefreshA = controller.refreshMembers('ws-a', 'u-me');
  await controller.load('ws-b', 'u-me');
  assert.deepEqual(
    state.workspaceMembers.map((m) => m.id),
    ['u-ws-b-3']
  );

  deferredMembersA.resolve([{ id: 'u-ws-a-stale', display_name: 'Stale', email: null }]);
  await inflightRefreshA;
  assert.deepEqual(
    state.workspaceMembers.map((m) => m.id),
    ['u-ws-b-3']
  );

  await controller.refreshMembers('ws-b', 'u-me');
  assert.deepEqual(
    state.workspaceMembers.map((m) => m.id),
    ['u-ws-b-4']
  );
});
