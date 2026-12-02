export interface ChatCitation {
  source_type: 'meeting' | 'transcript' | 'decision' | 'action' | 'task';
  meeting_id?: string | null;
  meeting_title?: string | null;
  task_id?: string | null;
  task_title?: string | null;
  task_status?: 'todo' | 'in_progress' | 'blocked' | 'done' | string | null;
  speaker?: string | null;
  excerpt: string;
}

export type ChatMode = 'workspace' | 'meetings' | 'github';

export interface GitHubChatRepository {
  repository_id: number;
  full_name: string;
  level: 'read' | 'write';
  actions: Array<{ id: string; label: string; mode: 'read' | 'write' }>;
}

export interface GitHubChatAccess {
  configured: boolean;
  repositories: GitHubChatRepository[];
}

export interface GitHubFileChange {
  path: string;
  operation: 'upsert' | 'delete';
  content?: string | null;
}

export interface GitHubDraft {
  id: string;
  repository: string;
  action: 'create_issues' | 'comment' | 'implement_issue';
  title: string | null;
  issue_number: number | null;
  body: string;
  branch_name?: string | null;
  base_branch?: string | null;
  pr_title?: string | null;
  changes?: GitHubFileChange[] | null;
  task_id?: string | null;
}

export interface GitHubChatLink {
  label: string;
  url: string;
}

export interface SlackDraft {
  id: string;
  action: 'send_message' | 'notify_member' | 'publish_report';
  channel_id?: string | null;
  channel_name?: string | null;
  target_user_id?: string | null;
  target_label?: string | null;
  title?: string | null;
  body: string;
  repository_id?: number | null;
  task_id?: string | null;
}

export interface ChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: string;
  citations?: ChatCitation[];
  suggestedFollowups?: string[];
  contextCount?: number;
  githubDraft?: GitHubDraft;
  slackDraft?: SlackDraft;
  githubLinks?: GitHubChatLink[];
}

export type AiChatMessage = ChatMessage;

export interface ChatRequestPayload {
  workspace_id: string;
  mode?: ChatMode;
  meeting_id?: string | null;
  repository_id?: number;
  query: string;
  history?: Array<{ role: string; content: string }>;
  summary?: string | null;
  overflow_history?: Array<{ role: string; content: string }>;
  session_id?: string | null;
}

export interface ChatApiResponse {
  answer: string;
  citations: ChatCitation[];
  suggested_followups: string[];
  meeting_context_count: number;
  session_id?: string | null;
  github_draft?: GitHubDraft | null;
  slack_draft?: SlackDraft | null;
  github_links?: GitHubChatLink[];
  conversation_summary?: string | null;
}

export interface MeetingOption {
  id: string;
  title: string;
  starts_at: string;
  status: string;
}

export interface ChatSession {
  id: string;
  workspace_id: string;
  title: string;
  selected_meeting_id?: string | null;
  created_at: string;
  updated_at: string;
  messages?: ChatMessage[];
}

