export type ActivityType = 'mention' | 'chat' | 'meeting' | 'deadline' | 'thread' | 'channel';

export interface ActivityActor {
  id: string;
  name: string;
  avatarUrl?: string;
  color?: string;
  initials?: string;
}

export interface ActivityMessageItem {
  id: string;
  sender: ActivityActor;
  time: string;
  dateGroup?: string;
  content: string;
  replyCount?: number;
}

export interface ActivitySourceContext {
  type: 'channel' | 'dm' | 'meeting' | 'task';
  id: string;
  name: string;
  label: string; // e.g. "@ Mention in #sprint-3", "Scheduled Meeting: Sprint 3 Demo", "Deadline: Sprint 3 Task 4"
}

export interface ActivityItem {
  id: string;
  type: ActivityType;
  title: string;
  actor: ActivityActor;
  timestamp: string; // ISO date string
  displayTime: string;
  dateGroup: string; // e.g. "Today", "Friday, November 27th"
  content: string;
  sourceContext: ActivitySourceContext;
  isRead: boolean;
  repliesCount?: number;
  meta?: {
    // Chat context
    messageId?: string;
    conversationId?: string;
    parentId?: string | null;
    channelName?: string;
    messagesThread?: ActivityMessageItem[];
    isMention?: boolean;
    isDm?: boolean;
    isThreadReply?: boolean;
    // Meeting context
    meetingId?: string;
    startsAt?: string;
    durationMinutes?: number;
    timezone?: string;
    conferenceUrl?: string;
    agenda?: string;
    attendees?: Array<{ name: string; avatarUrl?: string; status?: 'accepted' | 'tentative' | 'pending' }>;
    // Task / Deadline context
    taskId?: string;
    blockedBy?: string | null;
    taskPriority?: 'low' | 'normal' | 'high' | 'urgent';
    taskStatus?: 'todo' | 'in_progress' | 'blocked' | 'done';
    deadlineUtc?: string;
    sourceExcerpt?: string;
  };
}

export type ActivityTabFilter = 'all' | 'mention' | 'chat' | 'meeting' | 'deadline' | 'thread';
