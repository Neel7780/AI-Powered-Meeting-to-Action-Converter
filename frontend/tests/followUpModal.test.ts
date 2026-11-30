import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import test from 'node:test';

import {
  buildFollowUpRequestTarget,
  buildWhatsAppShareUrl,
  hasMatchingFollowUpDraft,
  isFollowUpResponseCompatible,
} from '../src/utils/followUpState.ts';
import type { DraftFollowUpResponse, FollowUpParticipant, FollowUpTone } from '../src/types/review.ts';

const FRONTEND_ROOT = resolve(import.meta.dirname, '..');

test('Switching from All to Alex and failing second draft invalidates stale draft and disables send/share', async () => {
  const participants: FollowUpParticipant[] = [
    { user_id: 'u-alex', name: 'Alex', email: 'alex@workspace.io', is_organiser: false, task_count: 1 },
    { user_id: 'u-sam', name: 'Sam', email: 'sam@workspace.io', is_organiser: true, task_count: 1 },
  ];

  // Minimal controller mirroring FollowUpModal state transitions
  let selectedTargetId = 'all';
  const tone: FollowUpTone = 'executive';
  let loading = false;
  let errorMsg: string | null = null;
  let draftSelectionKey: string | null = null;
  let markdownBody = '';
  let recipientEmails: string[] = [];

  const clearDraft = () => {
    draftSelectionKey = null;
    markdownBody = '';
    recipientEmails = [];
  };

  let callCount = 0;
  const mockDraftApi = async (targetUserId: string | null, targetName: string | null): Promise<DraftFollowUpResponse> => {
    callCount += 1;
    if (callCount === 1) {
      return {
        meeting_id: 'm-1',
        meeting_title: 'Weekly Sync',
        target_user_id: null,
        target_name: null,
        tone: 'executive',
        subject: 'Team Recap',
        content_markdown: 'Hi Team,\n- All deliverables',
        content_html: '<p>Hi Team</p>',
        whatsapp_share_url: 'https://wa.me/?text=team',
        recipient_emails: ['alex@workspace.io', 'sam@workspace.io'],
        participants,
      };
    }
    if (callCount === 2) {
      throw new Error('Targeted draft failed');
    }
    return {
      meeting_id: 'm-1',
      meeting_title: 'Weekly Sync',
      target_user_id: targetUserId,
      target_name: targetName,
      tone: 'executive',
      subject: 'Follow-Up for Alex',
      content_markdown: 'Hi Alex,\n- Your action item',
      content_html: '<p>Hi Alex</p>',
      whatsapp_share_url: 'https://wa.me/?text=alex',
      recipient_emails: ['alex@workspace.io'],
      participants,
    };
  };

  const runGenerate = async (targetId: string) => {
    clearDraft();
    loading = true;
    errorMsg = null;
    try {
      const req = buildFollowUpRequestTarget(targetId, participants);
      const res = await mockDraftApi(req.targetUserId, req.targetName);
      if (!isFollowUpResponseCompatible(targetId, res)) {
        throw new Error('Response mismatch');
      }
      markdownBody = res.content_markdown;
      recipientEmails = res.recipient_emails;
      draftSelectionKey = `${targetId}:${tone}`;
    } catch (err: any) {
      clearDraft();
      errorMsg = err.message;
    } finally {
      loading = false;
    }
  };

  // 1. Initial All Attendees draft succeeds
  await runGenerate('all');
  assert.equal(
    hasMatchingFollowUpDraft({ loading, errorMsg, draftSelectionKey, selectedTargetId, tone, markdownBody }),
    true
  );
  assert.deepEqual(recipientEmails, ['alex@workspace.io', 'sam@workspace.io']);

  // 2. Switch to Alex; second draft request fails
  selectedTargetId = 'u-alex';
  await runGenerate('u-alex');

  assert.equal(errorMsg, 'Targeted draft failed');
  assert.equal(
    hasMatchingFollowUpDraft({ loading, errorMsg, draftSelectionKey, selectedTargetId, tone, markdownBody }),
    false
  );
  assert.deepEqual(recipientEmails, []);
  assert.equal(markdownBody, '');

  // 3. Retry succeeds with Alex's individual draft (only Alex's email)
  await runGenerate('u-alex');
  assert.equal(errorMsg, null);
  assert.equal(
    hasMatchingFollowUpDraft({ loading, errorMsg, draftSelectionKey, selectedTargetId, tone, markdownBody }),
    true
  );
  assert.deepEqual(recipientEmails, ['alex@workspace.io']);
});

test('FollowUpModal rejects mismatched team-wide fallback and renders WhatsApp URL cleanly', () => {
  assert.equal(
    isFollowUpResponseCompatible('u-alex', { target_user_id: null, target_name: null }),
    false
  );
  assert.equal(
    isFollowUpResponseCompatible('u-alex', { target_user_id: 'u-alex', target_name: 'Alex' }),
    true
  );

  const reqUnknown = buildFollowUpRequestTarget('stale-id-999', []);
  assert.deepEqual(reqUnknown, { targetUserId: 'stale-id-999', targetName: null });

  const waUrl = buildWhatsAppShareUrl('Follow-Up', '| Task | Owner |\n| :--- | :--- |\n| **Fix** | Alex |');
  const decoded = decodeURIComponent(waUrl.split('text=')[1]);
  assert.ok(decoded.includes('Task: *Fix* | Owner: Alex'));
});

test('FollowUpModal component gates Send, WhatsApp, Copy, and Retry on matching draft state', () => {
  const modalSource = readFileSync(
    resolve(FRONTEND_ROOT, 'src/components/meetings/FollowUpModal.tsx'),
    'utf8'
  );
  assert.match(modalSource, /clearDraftPayload\(\)/);
  assert.match(modalSource, /hasMatchingFollowUpDraft\(/);
  assert.match(modalSource, /\) : errorMsg \? \(/);
  assert.match(modalSource, /href=\{hasMatchingDraft \? activeWhatsappUrl : undefined\}/);
  assert.match(modalSource, /disabled=\{!hasMatchingDraft \|\| sending \|\| recipientEmails\.length === 0\}/);
});
