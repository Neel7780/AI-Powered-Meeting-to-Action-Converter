import type {
  DraftFollowUpResponse,
  FollowUpParticipant,
  FollowUpTone,
} from '../types/review.ts';

export interface FollowUpTargetPayload {
  targetParticipantId: string | null;
  targetUserId: string | null;
  targetName: string | null;
}

/** Returns a stable unique option value for every meeting participant or non-attending assignee. */
export function getParticipantOptionValue(participant: FollowUpParticipant): string {
  if (participant.participant_id) {
    return `part:${participant.participant_id}`;
  }
  if (participant.user_id) {
    return `user:${participant.user_id}`;
  }
  return `ext:${participant.name}`;
}

/** Formats a picker label with email/discriminator details so same-name guests stay distinct. */
export function formatParticipantOptionLabel(
  participant: FollowUpParticipant,
  participantPool: FollowUpParticipant[]
): string {
  const normalizedName = participant.name.trim().toLowerCase();
  const sameNameCount = participantPool.filter(
    (item) => item.name.trim().toLowerCase() === normalizedName
  ).length;

  const details: string[] = [];
  if (participant.email) {
    details.push(participant.email);
  } else if (!participant.user_id || sameNameCount > 1) {
    const shortId = participant.participant_id ? ` #${participant.participant_id.slice(0, 6)}` : '';
    details.push(`No email${shortId}`);
  }

  if (participant.is_attendee === false) {
    details.push('Assignee');
  }
  if (participant.task_count > 0) {
    details.push(`${participant.task_count} task${participant.task_count === 1 ? '' : 's'}`);
  }

  return details.length > 0 ? `${participant.name} (${details.join(' · ')})` : participant.name;
}

/** Resolves the API target parameters for a selected dropdown value without silently falling back to team-wide. */
export function buildFollowUpRequestTarget(
  targetId: string,
  participantPool: FollowUpParticipant[]
): FollowUpTargetPayload {
  if (targetId === 'all') {
    return { targetParticipantId: null, targetUserId: null, targetName: null };
  }

  const targetUser = participantPool.find(
    (p) =>
      getParticipantOptionValue(p) === targetId ||
      (p.participant_id && p.participant_id === targetId) ||
      (p.user_id && p.user_id === targetId) ||
      `ext:${p.name}` === targetId ||
      p.name === targetId
  );

  if (targetUser) {
    return {
      targetParticipantId: targetUser.participant_id || null,
      targetUserId: targetUser.user_id || null,
      targetName: targetUser.name,
    };
  }

  if (targetId.startsWith('part:')) {
    return {
      targetParticipantId: targetId.slice(5),
      targetUserId: null,
      targetName: null,
    };
  }

  if (targetId.startsWith('user:')) {
    return {
      targetParticipantId: null,
      targetUserId: targetId.slice(5),
      targetName: null,
    };
  }

  if (targetId.startsWith('ext:')) {
    return {
      targetParticipantId: null,
      targetUserId: null,
      targetName: targetId.slice(4),
    };
  }

  return {
    targetParticipantId: null,
    targetUserId: targetId,
    targetName: null,
  };
}

/** Verifies a draft response matches the requested selection before binding it to the UI. */
export function isFollowUpResponseCompatible(
  targetId: string,
  draft: Pick<DraftFollowUpResponse, 'target_participant_id' | 'target_user_id' | 'target_name'>
): boolean {
  if (targetId === 'all') {
    return !draft.target_participant_id && !draft.target_user_id && !draft.target_name;
  }
  return Boolean(draft.target_participant_id || draft.target_user_id || draft.target_name);
}

/** Returns true only when a non-empty draft is loaded for the currently selected recipient and tone. */
export function hasMatchingFollowUpDraft(params: {
  loading: boolean;
  errorMsg: string | null;
  draftSelectionKey: string | null;
  selectedTargetId: string;
  tone: FollowUpTone;
  markdownBody: string;
}): boolean {
  const currentSelectionKey = `${params.selectedTargetId}:${params.tone}`;
  return (
    !params.loading &&
    !params.errorMsg &&
    params.draftSelectionKey === currentSelectionKey &&
    Boolean(params.markdownBody)
  );
}

/** Formats inline markdown into WhatsApp-friendly bold/plain text. */
export function formatWhatsAppInline(text: string): string {
  return text.replace(/\*\*(.+?)\*\*/g, '*$1*').replace(/`/g, '');
}

/** Builds a prefilled wa.me share URL from the current follow-up subject and markdown body. */
export function buildWhatsAppShareUrl(subject: string, markdownContent: string): string {
  const lines: string[] = [`*${formatWhatsAppInline(subject)}*`, ''];
  let tableHeaders: string[] = [];

  for (const rawLine of markdownContent.replace(/\\n/g, '\n').split('\n')) {
    const clean = rawLine.trim();
    if (clean.startsWith('|')) {
      if (/^\|?[\s:|-]+\|?$/.test(clean)) continue;
      const cells = clean
        .replace(/^\|/, '')
        .replace(/\|$/, '')
        .split('|')
        .map((c) => formatWhatsAppInline(c.trim()));
      if (tableHeaders.length === 0) {
        tableHeaders = cells;
        continue;
      }
      const labeled = cells
        .map((cell, idx) => (cell ? (tableHeaders[idx] ? `${tableHeaders[idx]}: ${cell}` : cell) : ''))
        .filter(Boolean);
      if (labeled.length > 0) {
        lines.push(`• ${labeled.join(' | ')}`);
      }
      continue;
    }

    tableHeaders = [];
    if (/^#{1,3}\s+/.test(clean)) {
      const heading = clean.replace(/^#{1,3}\s+/, '');
      lines.push('');
      lines.push(`*${heading.toUpperCase()}*`);
    } else if (/^[-*]\s+\[\s*\]\s+/.test(clean)) {
      lines.push(`☐ ${formatWhatsAppInline(clean.replace(/^[-*]\s+\[\s*\]\s+/, ''))}`);
    } else if (/^[-*]\s+\[[xX]\]\s+/.test(clean)) {
      lines.push(`✅ ${formatWhatsAppInline(clean.replace(/^[-*]\s+\[[xX]\]\s+/, ''))}`);
    } else if (clean.startsWith('- ') || clean.startsWith('* ')) {
      lines.push(`• ${formatWhatsAppInline(clean.slice(2))}`);
    } else if (/^[-*_]{3,}$/.test(clean)) {
      continue;
    } else if (clean) {
      lines.push(formatWhatsAppInline(clean));
    }
  }

  return `https://wa.me/?text=${encodeURIComponent(lines.join('\n').trim())}`;
}
