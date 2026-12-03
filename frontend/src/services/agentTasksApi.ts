import { requestApi } from '@/lib/api';
import type { GitHubDraft } from '@/types/chat';

export interface AgentTask {
  id: string;
  title: string;
  description: string | null;
  meeting_id: string;
  meeting_title: string;
  execution_type: 'human' | 'agent';
  status: string;
  agent_state: string;
  recovery_only: boolean;
}

export interface AgentThread extends AgentTask {
  messages: Array<{
    role: 'user' | 'assistant';
    content: string;
    links: Array<{ label: string; url: string }>;
  }>;
  draft: GitHubDraft | null;
}

export type AgentAction =
  | { action: 'done' | 'delete' }
  | { action: 'edit'; title: string; description: string }
  | { action: 'reassign'; assignee_id: string };

const taskPath = (workspace: string, task?: string) =>
  `/api/workspaces/${workspace}/agent-tasks${task ? `/${task}` : ''}`;

function post<T>(path: string, data: unknown) {
  return requestApi<T>(path, { method: 'POST', body: JSON.stringify(data) });
}

export const agentTasksApi = {
  list: (workspace: string, signal?: AbortSignal) => requestApi<AgentTask[]>(taskPath(workspace), { signal }),
  thread: (workspace: string, task: string, signal?: AbortSignal) =>
    requestApi<AgentThread>(taskPath(workspace, task), { signal }),
  send: (workspace: string, task: string, message: string) =>
    post<AgentThread>(`${taskPath(workspace, task)}/messages`, { message }),
  confirm: (workspace: string, task: string, draftId: string) =>
    post<AgentThread>(`${taskPath(workspace, task)}/confirm`, { draft_id: draftId }),
  manage: (workspace: string, task: string, action: AgentAction) =>
    post(`${taskPath(workspace, task)}/manage`, action),
};

export function agentTaskHref(workspace: string, task: string) {
  return `/chat?${new URLSearchParams({ view: 'agent-tasks', workspace, task })}`;
}

export function agentStateLabel(state?: string | null) {
  switch (state) {
    case 'queued': return 'Queued';
    case 'running': return 'Working';
    case 'needs_input': return 'Needs input';
    case 'drafted': return 'GitHub draft ready';
    case 'ready_for_review': return 'Ready for review';
    case 'pr_opened': return 'Pull request opened';
    case 'failed': return 'Needs attention';
    default: return 'Ready to start';
  }
}
