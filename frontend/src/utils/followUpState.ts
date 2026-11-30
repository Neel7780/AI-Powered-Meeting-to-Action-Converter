import type {
  DraftFollowUpResponse,
  FollowUpParticipant,
  FollowUpTone,
} from '../types/review.ts';

export interface FollowUpTargetPayload {
  targetUserId: string | null;
  targetName: string | null;
}

/** Resolves the API target parameters for a selected dropdown value without silently falling back to team-wide. */
export function buildFollowUpRequestTarget(
  targetId: string,
  participantPool: FollowUpParticipant[]
): FollowUpTargetPayload {
  if (targetId === 'all') {
    return { targetUserId: null, targetName: null };
  }

  const targetUser = participantPool.find(
    (p) => (p.user_id && p.user_id === targetId) || `ext:${p.name}` === targetId || p.name === targetId
  );

  if (targetUser) {
    return {
      targetUserId: targetUser.user_id || null,
      targetName: targetUser.name,
    };
  }

  if (targetId.startsWith('ext:')) {
    return {
      targetUserId: null,
      targetName: targetId.slice(4),
    };
  }

  return {
    targetUserId: targetId,
    targetName: null,
  };
}

/** Verifies a draft response matches the requested selection before binding it to the UI. */
export function isFollowUpResponseCompatible(
  targetId: string,
  draft: Pick<DraftFollowUpResponse, 'target_user_id' | 'target_name'>
): boolean {
  if (targetId === 'all') {
    return !draft.target_user_id && !draft.target_name;
  }
  return Boolean(draft.target_user_id || draft.target_name);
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
