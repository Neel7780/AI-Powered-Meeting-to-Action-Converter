import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import test from 'node:test';

import {
  buildFollowUpRequestTarget,
  buildWhatsAppShareUrl,
  formatParticipantOptionLabel,
  getParticipantOptionValue,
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
  assert.deepEqual(reqUnknown, {
    targetParticipantId: null,
    targetUserId: 'stale-id-999',
    targetName: null,
  });

  // Same-name guests get distinct picker values, clear labels, and carry meeting_participants.id
  const sameNameGuests: FollowUpParticipant[] = [
    {
      participant_id: 'mp-111111',
      user_id: null,
      name: 'Alex Guest',
      email: 'alex.one@client.io',
      is_organiser: false,
      is_attendee: true,
      task_count: 0,
    },
    {
      participant_id: 'mp-222222',
      user_id: null,
      name: 'Alex Guest',
      email: 'alex.two@client.io',
      is_organiser: false,
      is_attendee: true,
      task_count: 0,
    },
    {
      participant_id: 'mp-333333',
      user_id: null,
      name: 'Sam Offline',
      email: null,
      is_organiser: false,
      is_attendee: true,
      task_count: 0,
    },
  ];
  const guest1Val = getParticipantOptionValue(sameNameGuests[0]);
  const guest2Val = getParticipantOptionValue(sameNameGuests[1]);
  assert.notEqual(guest1Val, guest2Val);
  assert.equal(formatParticipantOptionLabel(sameNameGuests[0], sameNameGuests), 'Alex Guest (alex.one@client.io)');
  assert.equal(formatParticipantOptionLabel(sameNameGuests[1], sameNameGuests), 'Alex Guest (alex.two@client.io)');
  assert.equal(formatParticipantOptionLabel(sameNameGuests[2], sameNameGuests), 'Sam Offline (No email #mp-333)');
  assert.deepEqual(buildFollowUpRequestTarget(guest2Val, sameNameGuests), {
    targetParticipantId: 'mp-222222',
    targetUserId: null,
    targetName: 'Alex Guest',
  });

  // WhatsApp URL reflects edited subject and Markdown content
  const waUrl = buildWhatsAppShareUrl(
    'Edited Subject: Action Items',
    '### Updated Section\n- [ ] **Confirm release**\n| Task | Owner |\n| :--- | :--- |\n| **Fix** | Alex |'
  );
  const decoded = decodeURIComponent(waUrl.split('text=')[1]);
  assert.ok(decoded.includes('*Edited Subject: Action Items*'));
  assert.ok(decoded.includes('*UPDATED SECTION*'));
  assert.ok(decoded.includes('☐ *Confirm release*'));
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
