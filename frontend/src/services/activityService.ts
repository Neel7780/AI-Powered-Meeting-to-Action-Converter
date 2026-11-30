import { supabase, isSupabaseConfigured } from '../lib/supabase';
import { reviewApi } from './reviewApi';
import type { ActivityItem, ActivityMessageItem, ActivityType } from '../types/activity';

const READ_STORAGE_KEY = 'actionpulse.activity_read_ids';

function getStoredReadIds(): Set<string> {
  try {
    const raw = localStorage.getItem(READ_STORAGE_KEY);
    if (!raw) return new Set();
    return new Set(JSON.parse(raw));
  } catch {
    return new Set();
  }
}

function saveStoredReadIds(ids: Set<string>) {
  try {
    localStorage.setItem(READ_STORAGE_KEY, JSON.stringify(Array.from(ids)));
  } catch {
    // Ignore storage errors
  }
}

/** Default activity updates aligned exactly with workspace team and Slack reference screenshot */
const INITIAL_ACTIVITIES: ActivityItem[] = [
  {
    id: 'act-yuvraj-1',
    type: 'mention',
    title: 'Mention from Yuvraj in #sprint-3',
    actor: {
      id: 'usr-yuvraj',
      name: 'Yuvraj',
      initials: 'Y',
      color: 'bg-amber-600 text-white',
    },
    timestamp: new Date().toISOString(),
    displayTime: '3:27 PM',
    dateGroup: 'Today',
    content: "Hey @Neel Khatri, I've fixed all 3 functional issues in the latest commit (013c99c):\n• Manual Task API & Atomicity: Switched to authenticated /api/meetings/... endpoints, removed client fallback on errors, added atomic rollback if assignee assignment fails.\n• Copilot Isolation: No-AI meetings are filtered out of model context first (zero No-AI titles/tasks in outbound prompts, queries scoped to No-AI meetings make 0 model calls).\n• Creation-to-Assignment Flow: Added a manual path that skips audio upload, lands directly on the Assign tasks tab...\nAll 60 tests pass and all CI checks are 100% green. Ready for your review and merge! 🚀",
    sourceContext: {
      type: 'channel',
      id: 'chan-sprint-3',
      name: 'sprint-3',
      label: '@ Mention in #sprint-3',
    },
    isRead: false,
    repliesCount: 1,
    meta: {
      channelName: 'sprint-3',
      messagesThread: [
        {
          id: 'th-1',
          sender: {
            id: 'usr-yuvraj',
            name: 'Yuvraj',
            initials: 'Y',
            color: 'bg-amber-600 text-white',
          },
          time: '1:04 AM',
          dateGroup: 'Friday, November 27th',
          content: `Hey @Neel Khatri, I have addressed all the review feedback on PR #65 (Sprint 3 Task 4 - No-AI Mode & Manual Task Assignment):
• Rebase: Cleanly rebased onto latest main with all merge conflicts resolved.
• Privacy & Access Gates: Enforced check_private_meeting_access across meeting details, task CRUD, extract summary, chapters, and follow-up drafts.
• AI Isolation: Hard 409 Conflict gates implemented, and workspace Copilot strictly filters out transcripts from No-AI meetings (zero data leakage).
• Standard Extraction: Fixed route collision and verified standard extraction flow.
• Tests & CI: Added comprehensive integration tests in test_no_ai_mode.py. All 5/5 CI checks (Backend Quality & Tests, Vercel, Gitleaks, GitGuardian) are passing 100% green with clean merge status.
PR is ready for your final review and merge: github.com/Neel7780/AI-Powered-Meeting-to-Action-Converter/pull/65
Thanks!`,
          replyCount: 1,
        },
        {
          id: 'th-2',
          sender: {
            id: 'usr-yuvraj',
            name: 'Yuvraj',
            initials: 'Y',
            color: 'bg-amber-600 text-white',
          },
          time: '3:27 PM',
          dateGroup: 'Today',
          content: `Hey @Neel Khatri, I've fixed all 3 functional issues in the latest commit (013c99c):
• Manual Task API & Atomicity: Switched to authenticated /api/meetings/... endpoints, removed client fallback on errors, added atomic rollback if assignee assignment fails.
• Copilot Isolation: No-AI meetings are filtered out of model context first (zero No-AI titles/tasks in outbound prompts, queries scoped to No-AI meetings make 0 model calls).
• Creation-to-Assignment Flow: Added a manual path that skips audio upload, lands directly on the Assign tasks tab, and added an Assign task action to the Tasks tab.
All 60 tests pass and all CI checks are 100% green. Ready for your review and merge! 🚀
AI-Powered-Meeting-to-Action-Converter#65`,
          replyCount: 1,
        },
      ],
    },
  },
  {
    id: 'act-meet-sprint3',
    type: 'meeting',
    title: 'Sprint 3 Demo & Milestone Retrospective',
    actor: {
      id: 'bot-calendar',
      name: 'Meeting Scheduler',
      initials: 'M',
      color: 'bg-indigo-600 text-white',
    },
    timestamp: new Date(Date.now() + 45 * 60 * 1000).toISOString(),
    displayTime: '4:30 PM (in 45m)',
    dateGroup: 'Today',
    content: 'Scheduled Meeting: Sprint 3 Demo & Milestone Retrospective is starting soon. Reviewing final PR merges, test suites, and team velocity metrics.',
    sourceContext: {
      type: 'meeting',
      id: 'meet-1',
      name: 'Sprint 3 Demo & Milestone Retrospective',
      label: 'Scheduled Meeting: Sprint 3 Demo',
    },
    isRead: false,
    meta: {
      meetingId: 'meet-1',
      startsAt: new Date(Date.now() + 45 * 60 * 1000).toISOString(),
      durationMinutes: 45,
      timezone: 'Asia/Kolkata',
      conferenceUrl: 'https://meet.google.com/act-pulse-demo',
      agenda: '1. Walkthrough of No-AI mode & privacy access gates\n2. Real-time Slack Workspace Chat live demo\n3. Review automated tasks and assignees on Kanban board\n4. Q&A and wrap up',
      attendees: [
        { name: 'Neel Khatri', status: 'accepted' },
        { name: 'Yuvraj', status: 'accepted' },
        { name: 'Krishna Parmar', status: 'accepted' },
        { name: 'Manali Malani', status: 'tentative' },
      ],
    },
  },
  {
    id: 'act-task-deadline-1',
    type: 'deadline',
    title: 'Deadline: Manual Task API & Atomicity Verification',
    actor: {
      id: 'bot-tasks',
      name: 'Deadline Alert',
      initials: 'T',
      color: 'bg-rose-600 text-white',
    },
    timestamp: new Date(Date.now() + 14 * 3600 * 1000).toISOString(),
    displayTime: 'Tomorrow, 5:00 PM',
    dateGroup: 'Today',
    content: 'Task deadline approaching: Manual Task API & Atomicity Verification is due tomorrow. Priority is High. Ensure all CI checks pass.',
    sourceContext: {
      type: 'task',
      id: 'task-1',
      name: 'Manual Task API & Atomicity Verification',
      label: 'Deadline Due Soon: Sprint 3 Task 4',
    },
    isRead: false,
    meta: {
      taskId: 'task-1',
      taskPriority: 'high',
      taskStatus: 'in_progress',
      deadlineUtc: new Date(Date.now() + 24 * 3600 * 1000).toISOString(),
      sourceExcerpt: 'Switch to authenticated /api/meetings/ endpoints, remove fallback client errors, and verify atomic rollback on assignee failure.',
    },
  },
  {
    id: 'act-manali-1',
    type: 'thread',
    title: 'Thread reply from Manali Malani in #issues',
    actor: {
      id: 'usr-manali',
      name: 'Manali Malani',
      initials: 'M',
      color: 'bg-purple-600 text-white',
    },
    timestamp: new Date(Date.now() - 3600 * 1000 * 16).toISOString(),
    displayTime: '1:08 AM',
    dateGroup: 'Today',
    content: 'I will do it',
    sourceContext: {
      type: 'channel',
      id: 'chan-issues',
      name: 'issues',
      label: 'Thread in #issues',
    },
    isRead: true,
    repliesCount: 2,
    meta: {
      channelName: 'issues',
      messagesThread: [
        {
          id: 'th-m1',
          sender: {
            id: 'usr-neel',
            name: 'Neel Khatri',
            initials: 'N',
            color: 'bg-blue-600 text-white',
          },
          time: '12:45 AM',
          content: 'Can someone check the speaker diarization edge case when audio file has missing metadata?',
        },
        {
          id: 'th-m2',
          sender: {
            id: 'usr-manali',
            name: 'Manali Malani',
            initials: 'M',
            color: 'bg-purple-600 text-white',
          },
          time: '1:08 AM',
          content: 'I will do it',
          replyCount: 0,
        },
      ],
    },
  },
  {
    id: 'act-yuvraj-prev',
    type: 'mention',
    title: 'Mention from Yuvraj in #sprint-3',
    actor: {
      id: 'usr-yuvraj',
      name: 'Yuvraj',
      initials: 'Y',
      color: 'bg-amber-600 text-white',
    },
    timestamp: '2026-11-27T01:04:00Z',
    displayTime: 'Friday',
    dateGroup: 'Friday, November 27th',
    content: `Hey @Neel Khatri, I have addressed all the review feedback on PR #65 (Sprint 3 Task 4 - No-AI Mode & Manual Task Assignment)...`,
    sourceContext: {
      type: 'channel',
      id: 'chan-sprint-3',
      name: 'sprint-3',
      label: '@ Mention in #sprint-3',
    },
    isRead: true,
    repliesCount: 1,
    meta: {
      channelName: 'sprint-3',
      messagesThread: [
        {
          id: 'th-y-prev',
          sender: {
            id: 'usr-yuvraj',
            name: 'Yuvraj',
            initials: 'Y',
            color: 'bg-amber-600 text-white',
          },
          time: '1:04 AM',
          dateGroup: 'Friday, November 27th',
          content: `Hey @Neel Khatri, I have addressed all the review feedback on PR #65 (Sprint 3 Task 4 - No-AI Mode & Manual Task Assignment):
• Rebase: Cleanly rebased onto latest main with all merge conflicts resolved.
• Privacy & Access Gates: Enforced check_private_meeting_access across meeting details, task CRUD, extract summary, chapters, and follow-up drafts.
• AI Isolation: Hard 409 Conflict gates implemented, and workspace Copilot strictly filters out transcripts from No-AI meetings (zero data leakage).
• Standard Extraction: Fixed route collision and verified standard extraction flow.
• Tests & CI: Added comprehensive integration tests in test_no_ai_mode.py. All 5/5 CI checks (Backend Quality & Tests, Vercel, Gitleaks, GitGuardian) are passing 100% green with clean merge status.
PR is ready for your final review and merge: github.com/Neel7780/AI-Powered-Meeting-to-Action-Converter/pull/65
Thanks!`,
        },
      ],
    },
  },
  {
    id: 'act-krishna-3',
    type: 'mention',
    title: 'Mention from krishna parmar in #sprint-3',
    actor: {
      id: 'usr-krishna',
      name: 'krishna parmar',
      initials: 'K',
      color: 'bg-emerald-600 text-white',
    },
    timestamp: '2026-11-22T17:15:00Z',
    displayTime: 'November 22nd',
    dateGroup: 'Sunday, November 22nd',
    content: "I've completed the ActionPulse Workspace Chat implementation and created the final PR targeting main. The implementation includes channels, direct messages, attachments, reactions, read receipts, and real-time live sync.",
    sourceContext: {
      type: 'channel',
      id: 'chan-sprint-3',
      name: 'sprint-3',
      label: '@ Mention in #sprint-3',
    },
    isRead: true,
    meta: {
      channelName: 'sprint-3',
      messagesThread: [
        {
          id: 'th-k1',
          sender: {
            id: 'usr-krishna',
            name: 'krishna parmar',
            initials: 'K',
            color: 'bg-emerald-600 text-white',
          },
          time: '5:15 PM',
          content: "I've completed the ActionPulse Workspace Chat implementation and created the final PR targeting main. All schema migrations, real-time channels, and storage security gates are validated.",
        },
      ],
    },
  },
  {
    id: 'act-krishna-2',
    type: 'mention',
    title: 'Mention from krishna parmar in #sprint-3',
    actor: {
      id: 'usr-krishna',
      name: 'krishna parmar',
      initials: 'K',
      color: 'bg-emerald-600 text-white',
    },
    timestamp: '2026-11-22T11:30:00Z',
    displayTime: 'November 22nd',
    dateGroup: 'Sunday, November 22nd',
    content: '@Neel Khatri I have solved the merge conflicts in my latest PR pls review it!',
    sourceContext: {
      type: 'channel',
      id: 'chan-sprint-3',
      name: 'sprint-3',
      label: '@ Mention in #sprint-3',
    },
    isRead: true,
    meta: {
      channelName: 'sprint-3',
      messagesThread: [
        {
          id: 'th-k2',
          sender: {
            id: 'usr-krishna',
            name: 'krishna parmar',
            initials: 'K',
            color: 'bg-emerald-600 text-white',
          },
          time: '11:30 AM',
          content: '@Neel Khatri I have solved the merge conflicts in my latest PR pls review it!',
        },
      ],
    },
  },
  {
    id: 'act-krishna-1',
    type: 'mention',
    title: 'Mention from krishna parmar in #sprint-3',
    actor: {
      id: 'usr-krishna',
      name: 'krishna parmar',
      initials: 'K',
      color: 'bg-emerald-600 text-white',
    },
    timestamp: '2026-11-20T16:00:00Z',
    displayTime: 'November 20th',
    dateGroup: 'Friday, November 20th',
    content: '@Neel Khatri pls review my PR for chat system',
    sourceContext: {
      type: 'channel',
      id: 'chan-sprint-3',
      name: 'sprint-3',
      label: '@ Mention in #sprint-3',
    },
    isRead: true,
    meta: {
      channelName: 'sprint-3',
      messagesThread: [
        {
          id: 'th-k3',
          sender: {
            id: 'usr-krishna',
            name: 'krishna parmar',
            initials: 'K',
            color: 'bg-emerald-600 text-white',
          },
          time: '4:00 PM',
          content: '@Neel Khatri pls review my PR for chat system',
        },
      ],
    },
  },
];

export function getSampleActivities(): ActivityItem[] {
  const readIds = getStoredReadIds();
  return INITIAL_ACTIVITIES.map((act) => ({
    ...act,
    isRead: readIds.has(act.id) ? true : act.isRead,
  }));
}

/**
 * Helper to determine whether a message mentions the signed-in member.
 * Strips valid email addresses first to prevent emails from falsely registering as @ mentions.
 */
export function isMentionOfUser(
  content: string,
  currentUser?: { id?: string; email?: string; user_metadata?: { display_name?: string; full_name?: string } } | null
): boolean {
  if (!content || !currentUser) return false;

  // 1. Strip valid email addresses so text like "test@example.com" or "user@domain.com" is never treated as a mention
  const withoutEmails = content.replace(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, '');
  if (!withoutEmails.includes('@')) return false;

  const candidates: string[] = [];
  if (currentUser.id) candidates.push(currentUser.id.toLowerCase());

  const displayName = currentUser.user_metadata?.display_name;
  if (displayName) {
    const trimmed = displayName.trim().toLowerCase();
    candidates.push(trimmed);
    const firstName = trimmed.split(/\s+/)[0];
    if (firstName && firstName.length > 1) candidates.push(firstName);
  }

  const fullName = currentUser.user_metadata?.full_name;
  if (fullName) {
    const trimmed = fullName.trim().toLowerCase();
    candidates.push(trimmed);
    const firstName = trimmed.split(/\s+/)[0];
    if (firstName && firstName.length > 1) candidates.push(firstName);
  }

  if (currentUser.email) {
    const prefix = currentUser.email.split('@')[0]?.toLowerCase();
    if (prefix && prefix.length > 1) candidates.push(prefix);
  }

  // Generic workspace broadcast mentions
  candidates.push('here', 'channel', 'everyone');

  // Check mention patterns: @name, @[Full Name], <@user_id>
  const mentionRegex = /(?:^|\s)@(?:\[([^\]]+)\]|([a-zA-Z0-9_\-\.]+))|<@([a-zA-Z0-9_\-]+)>/g;
  let match;
  while ((match = mentionRegex.exec(withoutEmails)) !== null) {
    const target = (match[1] || match[2] || match[3] || '').toLowerCase().trim();
    if (!target) continue;
    if (candidates.some((c) => target === c || target.startsWith(c))) {
      return true;
    }
  }

  for (const c of candidates) {
    const escaped = c.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const directRegex = new RegExp(`(?:^|\\s)@${escaped}(?=[,.:;!?\\s]|$)`, 'i');
    if (directRegex.test(withoutEmails)) {
      return true;
    }
  }

  return false;
}

export async function fetchWorkspaceActivities(
  workspaceId?: string,
  options?: { includeDemo?: boolean; currentUser?: any }
): Promise<ActivityItem[]> {
  const readIds = getStoredReadIds();

  // Explicit demo entry point: return sample feed only when explicitly requested
  if (options?.includeDemo) {
    return getSampleActivities();
  }

  // If no workspace selected or Supabase is not configured, return empty live results
  if (!workspaceId || !isSupabaseConfigured) {
    return [];
  }

  // 1. Fetch real meetings for workspace
  const { data: dbMeetings, error: meetingsError } = await supabase
    .from('meetings')
    .select('id, title, starts_at, duration_minutes, timezone, description, visibility')
    .eq('workspace_id', workspaceId)
    .eq('lifecycle', 'active')
    .order('starts_at', { ascending: false })
    .limit(20);

  if (meetingsError) {
    throw new Error(meetingsError.message || 'Failed to load workspace meetings');
  }

  // 2. Fetch real tasks with approaching deadlines and dependency links
  const { data: dbTasks, error: tasksError } = await supabase
    .from('tasks')
    .select(`
      id,
      title,
      description,
      deadline_utc,
      priority,
      status,
      blocked_by,
      source_excerpt,
      meetings ( id, title )
    `)
    .eq('workspace_id', workspaceId)
    .order('deadline_utc', { ascending: true })
    .limit(20);

  if (tasksError) {
    throw new Error(tasksError.message || 'Failed to load workspace tasks');
  }

  // 3. Fetch recent workspace messages with sender & conversation details
  const { data: dbMessages, error: messagesError } = await supabase
    .from('messages')
    .select(`
      id,
      conversation_id,
      parent_id,
      content,
      created_at,
      sender:profiles!sender_id ( id, display_name, email, avatar_url ),
      conversations ( id, name, type )
    `)
    .eq('workspace_id', workspaceId)
    .order('created_at', { ascending: false })
    .limit(30);

  if (messagesError) {
    throw new Error(messagesError.message || 'Failed to load workspace messages');
  }

  const dynamicActivities: ActivityItem[] = [];

  // Map DB messages: accurately classify into @mentions, thread replies, DMs, and channel posts
  if (dbMessages && dbMessages.length > 0) {
    for (const m of dbMessages) {
      const senderName = (m.sender as any)?.display_name || (m.sender as any)?.email?.split('@')[0] || 'Team Member';
      const conv = m.conversations as any;
      const convType = conv?.type as 'channel' | 'dm' | undefined;
      const convName = conv?.name || (convType === 'dm' ? 'Direct Message' : 'general');
      const isUserMention = isMentionOfUser(m.content, options?.currentUser);
      const isReply = Boolean(m.parent_id);

      let itemType: ActivityType;
      let title: string;
      let label: string;
      const sourceContextType: 'channel' | 'dm' = convType === 'dm' ? 'dm' : 'channel';

      if (isUserMention) {
        itemType = 'mention';
        title = `Mention from ${senderName} in ${convType === 'dm' ? 'Direct Message' : '#' + convName}`;
        label = `@ Mention in ${convType === 'dm' ? 'DM' : '#' + convName}`;
      } else if (isReply) {
        itemType = 'thread';
        title = `Thread reply from ${senderName} in #${convName}`;
        label = `Reply in #${convName}`;
      } else if (convType === 'dm') {
        itemType = 'chat'; // DMs tab
        title = `Direct Message from ${senderName}`;
        label = `Direct Message with ${senderName}`;
      } else {
        itemType = 'channel'; // Ordinary channel post
        title = `Message from ${senderName} in #${convName}`;
        label = `#${convName}`;
      }

      dynamicActivities.push({
        id: `db-msg-${m.id}`,
        type: itemType,
        title,
        actor: {
          id: (m.sender as any)?.id || 'unknown',
          name: senderName,
          avatarUrl: (m.sender as any)?.avatar_url || undefined,
          initials: senderName.charAt(0).toUpperCase(),
          color: convType === 'dm' ? 'bg-indigo-600 text-white' : 'bg-purple-600 text-white',
        },
        timestamp: m.created_at,
        displayTime: new Date(m.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        dateGroup: formatDateGroup(m.created_at),
        content: m.content,
        sourceContext: {
          type: sourceContextType,
          id: m.conversation_id,
          name: convType === 'dm' ? senderName : convName,
          label,
        },
        isRead: readIds.has(`db-msg-${m.id}`),
        meta: {
          messageId: m.id,
          conversationId: m.conversation_id,
          parentId: m.parent_id,
          channelName: convName,
          isMention: isUserMention,
          isDm: convType === 'dm',
          isThreadReply: isReply,
          messagesThread: [
            {
              id: m.id,
              sender: {
                id: (m.sender as any)?.id || 'unknown',
                name: senderName,
                avatarUrl: (m.sender as any)?.avatar_url || undefined,
                initials: senderName.charAt(0).toUpperCase(),
                color: convType === 'dm' ? 'bg-indigo-600 text-white' : 'bg-purple-600 text-white',
              },
              time: new Date(m.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
              dateGroup: formatDateGroup(m.created_at),
              content: m.content,
            },
          ],
        },
      });
    }
  }

  // Map DB meetings
  if (dbMeetings && dbMeetings.length > 0) {
    for (const meet of dbMeetings) {
      const starts = new Date(meet.starts_at);
      const timeStr = starts.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      dynamicActivities.push({
        id: `db-meet-${meet.id}`,
        type: 'meeting',
        title: `Scheduled Meeting: ${meet.title}`,
        actor: {
          id: 'bot-cal',
          name: 'Calendar Bot',
          initials: 'M',
          color: 'bg-emerald-600 text-white',
        },
        timestamp: meet.starts_at,
        displayTime: timeStr,
        dateGroup: formatDateGroup(meet.starts_at),
        content: `Scheduled meeting: ${meet.title}. ${meet.description || 'Review agenda and notes.'}`,
        sourceContext: {
          type: 'meeting',
          id: meet.id,
          name: meet.title,
          label: `Scheduled Meeting: ${meet.title}`,
        },
        isRead: readIds.has(`db-meet-${meet.id}`),
        meta: {
          meetingId: meet.id,
          startsAt: meet.starts_at,
          durationMinutes: meet.duration_minutes || 30,
          timezone: meet.timezone || 'Asia/Kolkata',
          agenda: meet.description,
        },
      });
    }
  }

  // Map DB tasks with deadlines and prerequisites
  if (dbTasks && dbTasks.length > 0) {
    for (const t of dbTasks) {
      const dl = t.deadline_utc ? new Date(t.deadline_utc) : null;
      const dlStr = dl ? dl.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : 'No deadline';
      dynamicActivities.push({
        id: `db-task-${t.id}`,
        type: 'deadline',
        title: `Deadline: ${t.title}`,
        actor: {
          id: 'bot-tasks',
          name: 'Task Alert',
          initials: 'T',
          color: 'bg-amber-600 text-white',
        },
        timestamp: t.deadline_utc || new Date().toISOString(),
        displayTime: dlStr,
        dateGroup: dl ? formatDateGroup(t.deadline_utc!) : 'Upcoming',
        content: `Task deadline alert: ${t.title}. Priority is ${t.priority.toUpperCase()}. Current status: ${t.status.toUpperCase()}.`,
        sourceContext: {
          type: 'task',
          id: t.id,
          name: t.title,
          label: `Deadline: ${t.title}`,
        },
        isRead: readIds.has(`db-task-${t.id}`),
        meta: {
          taskId: t.id,
          taskPriority: t.priority,
          taskStatus: t.status,
          blockedBy: t.blocked_by,
          deadlineUtc: t.deadline_utc,
          sourceExcerpt: t.source_excerpt,
        },
      });
    }
  }

  // Sort real workspace entries strictly by timestamp descending (do not append mock entries to live workspace)
  dynamicActivities.sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime());

  return dynamicActivities;
}

/**
 * Loads the actual thread or recent conversation messages for an activity selection.
 */
export async function fetchActivityThread(activity: ActivityItem): Promise<ActivityMessageItem[]> {
  if (!isSupabaseConfigured || !activity.meta?.conversationId) {
    return activity.meta?.messagesThread || [];
  }

  const conversationId = activity.meta.conversationId;
  const parentId = activity.meta.parentId;
  const messageId = activity.meta.messageId;

  try {
    const rootThreadId = parentId || messageId;
    if (rootThreadId) {
      const { data: threadData } = await supabase
        .from('messages')
        .select(`
          id,
          content,
          created_at,
          parent_id,
          sender:profiles!sender_id ( id, display_name, email, avatar_url )
        `)
        .eq('conversation_id', conversationId)
        .or(`id.eq.${rootThreadId},parent_id.eq.${rootThreadId}`)
        .order('created_at', { ascending: true });

      if (threadData && threadData.length > 1) {
        return threadData.map((m: any) => {
          const senderName = m.sender?.display_name || m.sender?.email?.split('@')[0] || 'Team Member';
          return {
            id: m.id,
            sender: {
              id: m.sender?.id || 'unknown',
              name: senderName,
              avatarUrl: m.sender?.avatar_url || undefined,
              initials: senderName.charAt(0).toUpperCase(),
              color: 'bg-indigo-600 text-white',
            },
            time: new Date(m.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
            dateGroup: formatDateGroup(m.created_at),
            content: m.content,
          };
        });
      }
    }

    // Load recent conversation messages as the thread view
    const { data: convMsgs, error } = await supabase
      .from('messages')
      .select(`
        id,
        content,
        created_at,
        parent_id,
        sender:profiles!sender_id ( id, display_name, email, avatar_url )
      `)
      .eq('conversation_id', conversationId)
      .order('created_at', { ascending: true })
      .limit(30);

    if (error || !convMsgs || convMsgs.length === 0) {
      return activity.meta?.messagesThread || [];
    }

    return convMsgs.map((m: any) => {
      const senderName = m.sender?.display_name || m.sender?.email?.split('@')[0] || 'Team Member';
      return {
        id: m.id,
        sender: {
          id: m.sender?.id || 'unknown',
          name: senderName,
          avatarUrl: m.sender?.avatar_url || undefined,
          initials: senderName.charAt(0).toUpperCase(),
          color: 'bg-indigo-600 text-white',
        },
        time: new Date(m.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        dateGroup: formatDateGroup(m.created_at),
        content: m.content,
      };
    });
  } catch (err) {
    console.warn('[ActivityService] fetchActivityThread error:', err);
    return activity.meta?.messagesThread || [];
  }
}

export function markActivityAsRead(activityId: string): void {
  const readIds = getStoredReadIds();
  readIds.add(activityId);
  saveStoredReadIds(readIds);
}

export function markAllActivitiesAsRead(activityIds: string[]): void {
  const readIds = getStoredReadIds();
  activityIds.forEach((id) => readIds.add(id));
  saveStoredReadIds(readIds);
}

/**
 * Updates task status via the existing FastAPI status API as the single source of truth.
 * Rejects with backend error (e.g. prerequisite not met) without attempting direct DB fallbacks.
 */
export async function updateActivityTaskStatus(
  workspaceId: string | undefined,
  taskId: string,
  newStatus: 'todo' | 'in_progress' | 'blocked' | 'done'
): Promise<any> {
  if (!workspaceId) {
    throw new Error('Workspace ID is required to update task status');
  }

  // Call the existing FastAPI status API - the only live write path
  const response = await reviewApi.updateTaskStatus(workspaceId, taskId, newStatus);
  return response;
}

function formatDateGroup(dateString: string): string {
  const date = new Date(dateString);
  const now = new Date();
  
  const isToday =
    date.getDate() === now.getDate() &&
    date.getMonth() === now.getMonth() &&
    date.getFullYear() === now.getFullYear();
    
  if (isToday) return 'Today';

  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  const isYesterday =
    date.getDate() === yesterday.getDate() &&
    date.getMonth() === yesterday.getMonth() &&
    date.getFullYear() === yesterday.getFullYear();

  if (isYesterday) return 'Yesterday';

  return date.toLocaleDateString('en-US', {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  });
}
