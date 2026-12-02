import { supabase } from '../lib/supabase';
import { getApiUrl, requestApi } from '../lib/api';
import { consumeSseChunk } from '../utils/sseParser';
import type {
  ChatApiResponse,
  ChatRequestPayload,
  ChatSession,
  GitHubChatAccess,
  MeetingOption,
} from '../types/chat';

async function getSessionToken(): Promise<string | undefined> {
  try {
    const { data } = await supabase.auth.getSession();
    return data.session?.access_token;
  } catch {
    return undefined;
  }
}

/**
 * Send a user query to the Meeting Chatbot API with the current user's Supabase JWT.
 */
export async function sendChatMessage(payload: ChatRequestPayload): Promise<ChatApiResponse> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl('/api/chat/message'), {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${res.status}: Failed to get answer`);
  }

  return data as ChatApiResponse;
}

export interface ChatStreamHandlers {
  onToken: (delta: string) => void;
  onDone?: (response: ChatApiResponse) => void;
}

/**
 * Stream a user query progressively from the Meeting Chatbot SSE endpoint.
 */
export async function sendChatMessageStream(
  payload: ChatRequestPayload,
  handlers: ChatStreamHandlers
): Promise<ChatApiResponse> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl('/api/chat/message/stream'), {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${res.status}: Failed to stream answer`);
  }

  let sseBuffer = '';
  let assembledAnswer = '';
  let finalResponse: ChatApiResponse | null = null;

  const handleEvent = (event: Record<string, unknown>) => {
    if (event.type === 'token' && typeof event.delta === 'string') {
      assembledAnswer += event.delta;
      handlers.onToken(event.delta);
    } else if (event.type === 'done') {
      finalResponse = {
        answer: typeof event.answer === 'string' ? event.answer : assembledAnswer,
        citations: Array.isArray(event.citations) ? (event.citations as ChatApiResponse['citations']) : [],
        suggested_followups: Array.isArray(event.suggested_followups)
          ? (event.suggested_followups as string[])
          : [],
        meeting_context_count:
          typeof event.meeting_context_count === 'number' ? event.meeting_context_count : 0,
        session_id: typeof event.session_id === 'string' ? event.session_id : payload.session_id,
      };
      handlers.onDone?.(finalResponse);
    } else if (event.type === 'error') {
      throw new Error(typeof event.detail === 'string' ? event.detail : 'Streaming failed');
    }
  };

  if (!res.body) {
    const rawText = await res.text();
    consumeSseChunk('', `${rawText}\n\n`, handleEvent);
    if (finalResponse) return finalResponse;
    return {
      answer: assembledAnswer,
      citations: [],
      suggested_followups: [],
      meeting_context_count: 0,
      session_id: payload.session_id,
    };
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    const chunkText = decoder.decode(value, { stream: true });
    sseBuffer = consumeSseChunk(sseBuffer, chunkText, handleEvent);
  }

  const tail = decoder.decode();
  if (tail || sseBuffer.trim()) {
    consumeSseChunk(sseBuffer, `${tail}\n\n`, handleEvent);
  }

  if (finalResponse) return finalResponse;
  return {
    answer: assembledAnswer,
    citations: [],
    suggested_followups: [],
    meeting_context_count: 0,
    session_id: payload.session_id,
  };
}

/**
 * Fetch meetings in the workspace to populate the meeting scoping dropdown.
 */
export async function getWorkspaceChatMeetings(workspaceId: string): Promise<MeetingOption[]> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl(`/api/chat/workspaces/${workspaceId}/meetings`), {
    method: 'GET',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  const data = await res.json().catch(() => []);
  if (!res.ok) {
    console.error(`Failed to fetch workspace chat meetings: HTTP ${res.status}`, data);
    return [];
  }

  return (Array.isArray(data) ? data : []) as MeetingOption[];
}

/**
 * Fetch all chat sessions for a workspace.
 */
export async function getChatSessions(workspaceId: string): Promise<ChatSession[]> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl(`/api/chat/sessions?workspace_id=${workspaceId}`), {
    method: 'GET',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  const data = await res.json().catch(() => []);
  if (!res.ok) {
    return [];
  }
  return (Array.isArray(data) ? data : []) as ChatSession[];
}

/**
 * Create a new chat session in the workspace.
 */
export async function createChatSession(
  workspaceId: string,
  title: string = 'New Conversation',
  meetingId?: string | null
): Promise<ChatSession> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl('/api/chat/sessions'), {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({
      workspace_id: workspaceId,
      title,
      selected_meeting_id: meetingId || null,
    }),
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${res.status}: Failed to create chat session`);
  }
  return data as ChatSession;
}

/**
 * Get full session details and messages for a chat session.
 */
export async function getChatSession(sessionId: string): Promise<ChatSession> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl(`/api/chat/sessions/${sessionId}`), {
    method: 'GET',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${res.status}: Failed to get chat session`);
  }
  return data as ChatSession;
}

/**
 * Delete a chat session and all its messages.
 */
export async function deleteChatSession(sessionId: string): Promise<void> {
  const token = await getSessionToken();

  const res = await fetch(getApiUrl(`/api/chat/sessions/${sessionId}`), {
    method: 'DELETE',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail : `Error ${res.status}: Failed to delete chat session`);
  }
}

export const getGitHubChatAccess = (workspaceId: string) =>
  requestApi<GitHubChatAccess>(`/api/chat/workspaces/${workspaceId}/github/access`);

export const confirmGitHubDraft = (workspaceId: string, draftId: string) =>
  requestApi<ChatApiResponse>(`/api/chat/workspaces/${workspaceId}/github/drafts/${draftId}/confirm`, {
    method: 'POST',
  });
