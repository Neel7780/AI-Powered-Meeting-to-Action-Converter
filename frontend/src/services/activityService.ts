import { supabase, isSupabaseConfigured } from '../lib/supabase';
import { reviewApi } from './reviewApi';
import type { ActivityItem } from '../types/activity';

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

export async function fetchWorkspaceActivities(
  workspaceId?: string,
  options?: { includeDemo?: boolean }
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

  // 2. Fetch real tasks with approaching deadlines
  const { data: dbTasks, error: tasksError } = await supabase
    .from('tasks')
    .select(`
      id,
      title,
      description,
      deadline_utc,
      priority,
      status,
      source_excerpt,
      meetings ( id, title )
    `)
    .eq('workspace_id', workspaceId)
    .order('deadline_utc', { ascending: true })
    .limit(20);

  if (tasksError) {
    throw new Error(tasksError.message || 'Failed to load workspace tasks');
  }

  // 3. Fetch recent workspace messages
  const { data: dbMessages, error: messagesError } = await supabase
    .from('messages')
    .select(`
      id,
      conversation_id,
      content,
      created_at,
      sender:profiles!sender_id ( id, display_name, avatar_url ),
      conversations ( id, name, type )
    `)
    .eq('workspace_id', workspaceId)
    .order('created_at', { ascending: false })
    .limit(25);

  if (messagesError) {
    throw new Error(messagesError.message || 'Failed to load workspace messages');
  }

  const dynamicActivities: ActivityItem[] = [];

  // Map DB messages
  if (dbMessages && dbMessages.length > 0) {
    for (const m of dbMessages) {
      const senderName = (m.sender as any)?.display_name || 'Team Member';
      const convName = (m.conversations as any)?.name || 'general';
      const isMention = m.content.includes('@');
      dynamicActivities.push({
        id: `db-msg-${m.id}`,
        type: isMention ? 'mention' : 'chat',
        title: `${isMention ? 'Mention' : 'Message'} from ${senderName} in #${convName}`,
        actor: {
          id: (m.sender as any)?.id || 'unknown',
          name: senderName,
          initials: senderName.charAt(0).toUpperCase(),
          color: 'bg-indigo-600 text-white',
        },
        timestamp: m.created_at,
        displayTime: new Date(m.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        dateGroup: formatDateGroup(m.created_at),
        content: m.content,
        sourceContext: {
          type: 'channel',
          id: m.conversation_id,
          name: convName,
          label: `${isMention ? '@ Mention' : 'Message'} in #${convName}`,
        },
        isRead: readIds.has(`db-msg-${m.id}`),
        meta: {
          messageId: m.id,
          conversationId: m.conversation_id,
          channelName: convName,
          messagesThread: [
            {
              id: m.id,
              sender: {
                id: (m.sender as any)?.id || 'unknown',
                name: senderName,
                initials: senderName.charAt(0).toUpperCase(),
                color: 'bg-indigo-600 text-white',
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

  // Map DB tasks with deadlines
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

export async function updateActivityTaskStatus(
  workspaceId: string | undefined,
  taskId: string,
  newStatus: 'todo' | 'in_progress' | 'blocked' | 'done'
): Promise<boolean> {
  if (!isSupabaseConfigured) return true;

  let backendUpdated = false;
  if (workspaceId) {
    try {
      await reviewApi.updateTaskStatus(workspaceId, taskId, newStatus);
      backendUpdated = true;
    } catch (apiErr) {
      console.warn('[ActivityService] reviewApi.updateTaskStatus fallback:', apiErr);
    }
  }

  if (!backendUpdated) {
    // Only update status — client grant does not permit writing updated_at directly
    const { error } = await supabase
      .from('tasks')
      .update({ status: newStatus })
      .eq('id', taskId);

    if (error) {
      console.error('[ActivityService] Direct task status update error:', error);
      throw new Error(error.message || 'Failed to update task status in database');
    }
  }

  return true;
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
