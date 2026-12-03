import React, { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  ArrowUp,
  Calendar,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronUp,
  Copy,
  ExternalLink,
  Filter,
  LoaderCircle,
  Maximize2,
  MessageSquare,
  Minus,
  PanelLeft,
  PanelLeftClose,
  Plus,
  Quote,
  Sparkles,
  SquarePen,
  Trash2,
  X,
} from 'lucide-react';
import {
  confirmGitHubDraft,
  confirmSlackDraft,
  createChatSession,
  deleteChatSession,
  getChatSession,
  getChatSessions,
  getGitHubChatAccess,
  getWorkspaceChatMeetings,
  sendChatMessage,
  sendChatMessageStream,
} from '../../services/chatApi';
import { useAuth } from '../../context/AuthContext';
import type { ChatMessage, ChatMode, ChatSession, GitHubChatAccess, MeetingOption } from '../../types/chat';
import ChatReply from './ChatReply';

interface ChatInterfaceProps {
  workspaceId?: string;
  isCompact?: boolean;
  isOpen?: boolean;
  onClose?: () => void;
  onMinimize?: () => void;
  title?: string;
}

const STARTER_PROMPTS = [
  {
    icon: '📋',
    title: 'Summarize decisions',
    query: 'What key decisions and agreements were made across recent meetings?',
  },
  {
    icon: '🚨',
    title: 'Review blockers',
    query: 'Which tasks or deliverables are currently blocked or facing impediments?',
  },
  {
    icon: '👥',
    title: 'My assigned tasks',
    query: 'What action items and tasks are currently assigned to team members?',
  },
  {
    icon: '📝',
    title: 'Draft sprint notes',
    query: 'Draft a concise sprint update and key highlights from recent discussions.',
  },
];

const WORK_PROMPTS = [
  {
    icon: '📋',
    title: 'Plan a sprint',
    query: 'Help me plan a one-week sprint for a small software project.',
  },
  {
    icon: '💬',
    title: 'Draft a team update',
    query: 'Give me a short status update template for my software project team.',
  },
];

const GITHUB_PROMPTS: Array<{
  action: string;
  requiredActions?: string[];
  icon: string;
  title: string;
  query: string;
}> = [
  { action: 'read_repository', icon: '📁', title: 'Repository details', query: 'Show repository details' },
  { action: 'read_issues', icon: '📋', title: 'Open issues', query: 'Show recent open issues' },
  { action: 'read_pull_requests', icon: '🔀', title: 'Open pull requests', query: 'Show recent open pull requests' },
  {
    action: 'open_pull_request',
    requiredActions: ['create_branch', 'open_pull_request'],
    icon: '📝',
    title: 'Update README',
    query: 'Read README.md and suggest an update in a pull request',
  },
];

/** Local storage helpers scoped by authenticated user and workspace */
const getLocalSessions = (userId: string, wsId: string): ChatSession[] => {
  try {
    const raw = localStorage.getItem(`actionpulse_chat_sessions_${userId}_${wsId}`);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
};

const saveLocalSessions = (userId: string, wsId: string, list: ChatSession[]) => {
  try {
    localStorage.setItem(`actionpulse_chat_sessions_${userId}_${wsId}`, JSON.stringify(list));
  } catch {
    // ignore
  }
};

function groupSessions(list: ChatSession[]) {
  const today: ChatSession[] = [];
  const previous: ChatSession[] = [];
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();

  for (const s of list) {
    const time = new Date(s.updated_at || s.created_at).getTime();
    if (time >= startOfToday) {
      today.push(s);
    } else {
      previous.push(s);
    }
  }

  return { today, previous };
}

export default function ChatInterface(props: ChatInterfaceProps) {
  const { user } = useAuth();
  const userId = user?.id || 'anon';
  return <ScopedChatInterface key={`${userId}/${props.workspaceId ?? ''}`} {...props} userId={userId} />;
}

function ScopedChatInterface({
  workspaceId,
  isCompact = false,
  isOpen = true,
  onClose,
  onMinimize,
  title = 'AI Meeting Copilot',
  userId,
}: ChatInterfaceProps & { userId: string }) {
  const navigate = useNavigate();

  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [isHistoryOpen, setIsHistoryOpen] = useState(!isCompact);

  const [mode, setMode] = useState<ChatMode>('meetings');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [streamingMessageId, setStreamingMessageId] = useState<string | null>(null);
  const [meetings, setMeetings] = useState<MeetingOption[]>([]);
  const [selectedMeetingId, setSelectedMeetingId] = useState<string>('');
  const [githubAccess, setGitHubAccess] = useState<GitHubChatAccess | null>(null);
  const [githubError, setGitHubError] = useState('');
  const [accessRefresh, setAccessRefresh] = useState(0);
  const [selectedRepositoryId, setSelectedRepositoryId] = useState<number>();
  const [expandedCitations, setExpandedCitations] = useState<Record<string, boolean>>({});
  const [conversationSummary, setConversationSummary] = useState<string | null>(null);
  const [summarizedCount, setSummarizedCount] = useState(0);
  const [expandedDraftChanges, setExpandedDraftChanges] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const activeSessionIdRef = useRef<string | null>(activeSessionId);
  activeSessionIdRef.current = activeSessionId;
  const workspaceIdRef = useRef<string | undefined>(workspaceId);
  workspaceIdRef.current = workspaceId;
  const modeRef = useRef<ChatMode>(mode);
  modeRef.current = mode;

  // When reopened after being minimized, auto-focus input and scroll to bottom
  useEffect(() => {
    if (isOpen) {
      setTimeout(() => {
        messagesEndRef.current?.scrollIntoView({ behavior: 'auto' });
        inputRef.current?.focus();
      }, 50);
    }
  }, [isOpen]);

  const handleCopy = (id: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  // Load available meetings and chat sessions (scoped to both workspace and user)
  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;

    // Load local sessions immediately for instant UX
    const cached = getLocalSessions(userId, workspaceId);
    setSessions(cached);
    setActiveSessionId(null);
    setSelectedMeetingId('');
    setGitHubAccess(null);
    setGitHubError('');
    setSelectedRepositoryId(undefined);
    setMessages([]);
    setConversationSummary(null);
    setSummarizedCount(0);
    setExpandedCitations({});

    // Fetch backend sessions and merge
    getChatSessions(workspaceId)
      .then((serverSessions) => {
        if (cancelled || !serverSessions || serverSessions.length === 0) return;
        setSessions((prev) => {
          const map = new Map<string, ChatSession>();
          prev.forEach((s) => map.set(s.id, s));
          serverSessions.forEach((s) => {
            const existing = map.get(s.id);
            map.set(s.id, existing ? { ...existing, ...s } : s);
          });
          const merged = Array.from(map.values()).sort(
            (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime()
          );
          saveLocalSessions(userId, workspaceId, merged);
          return merged;
        });
      })
      .catch((err) => console.warn('Could not sync chat sessions with server:', err));

    getWorkspaceChatMeetings(workspaceId)
      .then((data) => {
        if (!cancelled) setMeetings(data);
      })
      .catch((err) => {
        console.error('Failed to load chat meetings:', err);
        if (!cancelled) setMeetings([]);
      });

    return () => {
      cancelled = true;
    };
  }, [workspaceId, userId]);

  useEffect(() => {
    if (!workspaceId || mode !== 'github') return;
    let active = true;
    getGitHubChatAccess(workspaceId).then((access) => {
      if (!active) return;
      setGitHubAccess(access);
      setSelectedRepositoryId((previous) => access.repositories.some((repo) => repo.repository_id === previous)
        ? previous : access.repositories[0]?.repository_id);
    }).catch((error: unknown) => {
      if (active) setGitHubError(error instanceof Error ? error.message : 'Unable to load GitHub access.');
    });
    return () => { active = false; };
  }, [workspaceId, mode, accessRefresh]);

  // Auto-scroll to bottom on new messages
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  const repository = githubAccess?.repositories.find((repo) => repo.repository_id === selectedRepositoryId);
  const canSend = Boolean(workspaceId && !loading && (mode !== 'github' || repository));

  const handleNewChat = () => {
    setActiveSessionId(null);
    setMessages([]);
    setConversationSummary(null);
    setSummarizedCount(0);
    setExpandedCitations({});
    setInput('');
    setTimeout(() => inputRef.current?.focus(), 100);
  };

  const handleModeChange = (nextMode: ChatMode) => {
    if (nextMode === mode) return;
    setMode(nextMode);
    setActiveSessionId(null);
    setMessages([]);
    setConversationSummary(null);
    setSummarizedCount(0);
    setExpandedCitations({});
    setInput('');
    if (nextMode === 'github') {
      setGitHubAccess(null);
      setGitHubError('');
    }
  };

  const handleCloseAndReset = () => {
    handleNewChat();
    onClose?.();
  };

  const handleSelectSession = async (session: ChatSession) => {
    if (mode === 'meetings' && activeSessionId === session.id) return;
    const targetSessionId = session.id;
    const targetWorkspaceId = workspaceId;

    setMode('meetings');
    setActiveSessionId(targetSessionId);
    setSelectedMeetingId(session.selected_meeting_id || '');
    setConversationSummary(null);
    setSummarizedCount(0);
    setExpandedCitations({});

    if (session.messages && session.messages.length > 0) {
      setMessages(session.messages);
    } else {
      setMessages([]);
      try {
        const detail = await getChatSession(targetSessionId);
        if (detail.messages) {
          const formatted: ChatMessage[] = detail.messages.map((m: any) => ({
            id: m.id,
            role: m.role,
            content: m.content,
            timestamp: new Date(m.created_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
            citations: m.citations || [],
            suggestedFollowups: m.suggested_followups || [],
          }));

          // Always bind message update to the originating thread's cache by session ID
          setSessions((prev) => {
            const updated = prev.map((s) => (s.id === targetSessionId ? { ...s, messages: formatted } : s));
            if (targetWorkspaceId) saveLocalSessions(userId, targetWorkspaceId, updated);
            return updated;
          });

          // Guard visible messages against current session and workspace
          if (activeSessionIdRef.current === targetSessionId && workspaceIdRef.current === targetWorkspaceId) {
            setMessages(formatted);
          }
        }
      } catch (err) {
        console.warn('Could not fetch server session detail:', err);
      }
    }
  };

  const handleDeleteSession = async (e: React.MouseEvent, sessionId: string) => {
    e.stopPropagation();
    try {
      await deleteChatSession(sessionId);
      // ONLY update local state and storage when deletion succeeds on the server
      setSessions((prev) => {
        const updated = prev.filter((s) => s.id !== sessionId);
        if (workspaceId) saveLocalSessions(userId, workspaceId, updated);
        return updated;
      });
      if (activeSessionId === sessionId) {
        handleNewChat();
      }
    } catch (err: any) {
      console.error('Failed to delete chat session:', err);
      alert(err.message || 'Failed to delete chat session from server. Local thread was kept.');
    }
  };

  const handleSend = async (queryText?: string) => {
    const text = (queryText || input).trim();
    if (!text || !canSend || !workspaceId) return;

    const targetMode = mode;
    const userMessage: ChatMessage = {
      id: `usr-${Date.now()}`,
      role: 'user',
      content: text,
      timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    };

    setMessages((prev) => [...prev, userMessage]);
    setInput('');
    setLoading(true);

    let currentSessionId = targetMode === 'meetings' ? activeSessionId : null;
    if (targetMode === 'meetings') {
      if (!currentSessionId) {
        const titleCandidate = text.length > 30 ? text.slice(0, 30) + '...' : text;
        let createdSession: ChatSession;
        try {
          createdSession = await createChatSession(workspaceId, titleCandidate, selectedMeetingId);
        } catch (err: any) {
          console.error('Backend session creation failed:', err);
          setLoading(false);
          const errorMessage: ChatMessage = {
            id: `err-${Date.now()}`,
            role: 'assistant',
            content: `⚠️ **Failed to create chat session:** ${err?.message || 'Server error. Please try again.'}`,
            timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
          };
          setMessages((prev) => [...prev, errorMessage]);
          return;
        }

        currentSessionId = createdSession.id;
        setActiveSessionId(currentSessionId);

        const newSession: ChatSession = {
          ...createdSession,
          messages: [userMessage],
        };
        setSessions((prev) => {
          const next = [newSession, ...prev.filter((s) => s.id !== currentSessionId)];
          saveLocalSessions(userId, workspaceId, next);
          return next;
        });
      } else {
        setSessions((prev) => {
          const next = prev.map((s) =>
            s.id === currentSessionId
              ? { ...s, messages: [...(s.messages || []), userMessage] }
              : s
          );
          saveLocalSessions(userId, workspaceId, next);
          return next;
        });
      }
    }

    const targetSessionId = currentSessionId;
    const targetWorkspaceId = workspaceId;
    const streamingId = `asst-${Date.now()}`;
    const streamingTimestamp = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    let streamedText = '';

    try {
      // Build recent 6-turn window and any newly overflowed turns since last summary
      const validHistory = messages
        .filter((m) => !m.id.startsWith('err-') && !m.content.startsWith('⚠️'))
        .map((m) => ({
          role: m.role,
          content: m.content.slice(0, 2000),
        }));
      const windowStart = Math.max(0, validHistory.length - 6);
      const historyTurns = validHistory.slice(windowStart);
      const overflowTurns = windowStart > summarizedCount
        ? validHistory.slice(summarizedCount, windowStart)
        : [];

      const res = targetMode === 'meetings'
        ? await sendChatMessageStream(
            {
              workspace_id: workspaceId,
              mode: 'meetings',
              meeting_id: selectedMeetingId ? selectedMeetingId : null,
              query: text,
              history: historyTurns,
              summary: conversationSummary,
              overflow_history: overflowTurns,
              session_id: targetSessionId,
            },
            {
              onToken: (delta) => {
                streamedText += delta;
                if (
                  modeRef.current !== targetMode
                  || activeSessionIdRef.current !== targetSessionId
                  || workspaceIdRef.current !== targetWorkspaceId
                ) {
                  return;
                }
                setStreamingMessageId(streamingId);
                setMessages((prev) => {
                  const idx = prev.findIndex((m) => m.id === streamingId);
                  if (idx === -1) {
                    return [
                      ...prev,
                      {
                        id: streamingId,
                        role: 'assistant',
                        content: streamedText,
                        timestamp: streamingTimestamp,
                      },
                    ];
                  }
                  const next = [...prev];
                  next[idx] = { ...next[idx], content: streamedText };
                  return next;
                });
              },
            }
          )
        : await sendChatMessage({
            workspace_id: workspaceId,
            mode: targetMode,
            meeting_id: null,
            repository_id: targetMode === 'github' ? repository?.repository_id : undefined,
            query: text,
            history: historyTurns,
            summary: conversationSummary,
            overflow_history: overflowTurns,
            session_id: null,
          });

      const assistantMessage: ChatMessage = {
        id: streamingId,
        role: 'assistant',
        content: res.answer,
        timestamp: streamingTimestamp,
        citations: res.citations || [],
        suggestedFollowups: res.suggested_followups || [],
        contextCount: res.meeting_context_count,
        githubDraft: res.github_draft ?? undefined,
        slackDraft: res.slack_draft ?? undefined,
        githubLinks: res.github_links || [],
      };

      // 1. Update originating thread's cache strictly by targetSessionId
      if (targetSessionId) {
        setSessions((sPrev) => {
          const sNext = sPrev.map((s) => {
            if (s.id === targetSessionId) {
              const existing = (s.messages || []).filter((m) => m.id !== streamingId);
              return {
                ...s,
                updated_at: new Date().toISOString(),
                messages: [...existing, assistantMessage],
              };
            }
            return s;
          });
          if (targetWorkspaceId) saveLocalSessions(userId, targetWorkspaceId, sNext);
          return sNext;
        });
      }

      // 2. Guard visible messages: ONLY finalize if the user is still viewing same mode, session, and workspace
      if (
        modeRef.current === targetMode
        && activeSessionIdRef.current === targetSessionId
        && workspaceIdRef.current === targetWorkspaceId
      ) {
        setMessages((prev) => {
          const exists = prev.some((m) => m.id === streamingId);
          return exists
            ? prev.map((m) => (m.id === streamingId ? assistantMessage : m))
            : [...prev, assistantMessage];
        });
        if (res.citations && res.citations.length > 0) {
          setExpandedCitations((prev) => ({ ...prev, [assistantMessage.id]: true }));
        }
        if (typeof res.conversation_summary === 'string') {
          setConversationSummary(res.conversation_summary || null);
          setSummarizedCount(windowStart);
        } else if (overflowTurns.length > 0) {
          setSummarizedCount(windowStart);
        }
      }
    } catch (err: any) {
      const errorMessage: ChatMessage = {
        id: `err-${Date.now()}`,
        role: 'assistant',
        content: `⚠️ **Unable to retrieve answer:** ${err?.message || 'Server error. Please try again.'}`,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      };

      if (targetSessionId) {
        setSessions((sPrev) => {
          const sNext = sPrev.map((s) => {
            if (s.id === targetSessionId) {
              const existing = (s.messages || []).filter((m) => m.id !== streamingId);
              return {
                ...s,
                updated_at: new Date().toISOString(),
                messages: [...existing, errorMessage],
              };
            }
            return s;
          });
          if (targetWorkspaceId) saveLocalSessions(userId, targetWorkspaceId, sNext);
          return sNext;
        });
      }

      if (
        modeRef.current === targetMode
        && activeSessionIdRef.current === targetSessionId
        && workspaceIdRef.current === targetWorkspaceId
      ) {
        setMessages((prev) => [...prev.filter((m) => m.id !== streamingId), errorMessage]);
      }
    } finally {
      setStreamingMessageId(null);
      setLoading(false);
      setTimeout(() => inputRef.current?.focus(), 100);
    }
  };

  const handleConfirm = async (message: ChatMessage) => {
    if (!message.githubDraft || !workspaceId || loading) return;
    setLoading(true);
    setMessages((prev) => prev.map((item) => item.id === message.id ? { ...item, githubDraft: undefined } : item));
    try {
      const res = await confirmGitHubDraft(workspaceId, message.githubDraft.id);
      const confirmedMessage: ChatMessage = {
        id: `asst-${Date.now()}`,
        role: 'assistant',
        content: res.answer,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        githubLinks: res.github_links || [],
      };
      if (modeRef.current === 'github' && workspaceIdRef.current === workspaceId) {
        setMessages((prev) => [...prev, confirmedMessage]);
      }
    } catch (err: any) {
      const errorMessage: ChatMessage = {
        id: `err-${Date.now()}`,
        role: 'assistant',
        content: `⚠️ **Unable to confirm GitHub change:** ${err?.message || 'Server error. Please try again.'}`,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      };
      if (modeRef.current === 'github' && workspaceIdRef.current === workspaceId) {
        setMessages((prev) => [
          ...prev.map((item) =>
            item.id === message.id && message.githubDraft?.action === 'implement_issue'
              ? { ...item, githubDraft: message.githubDraft }
              : item
          ),
          errorMessage,
        ]);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleConfirmSlack = async (message: ChatMessage) => {
    if (!message.slackDraft || !workspaceId || loading) return;
    setLoading(true);
    const savedDraft = message.slackDraft;
    setMessages((prev) => prev.map((item) => item.id === message.id ? { ...item, slackDraft: undefined } : item));
    try {
      const res = await confirmSlackDraft(workspaceId, savedDraft.id);
      const confirmedMessage: ChatMessage = {
        id: `asst-${Date.now()}`,
        role: 'assistant',
        content: res.answer,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      };
      if (workspaceIdRef.current === workspaceId) {
        setMessages((prev) => [...prev, confirmedMessage]);
      }
    } catch (err: any) {
      const errorMessage: ChatMessage = {
        id: `err-${Date.now()}`,
        role: 'assistant',
        content: `⚠️ **Unable to send Slack message:** ${err?.message || 'Server error. Please try again.'}`,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
      };
      if (workspaceIdRef.current === workspaceId) {
        setMessages((prev) => [...prev, errorMessage]);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const toggleCitations = (messageId: string) => {
    setExpandedCitations((prev) => ({
      ...prev,
      [messageId]: !prev[messageId],
    }));
  };

  const selectedMeetingTitle =
    meetings.find((m) => m.id === selectedMeetingId)?.title || 'All Workspace Meetings';
  const { today, previous } = groupSessions(sessions);
  const prompts = mode === 'meetings'
    ? STARTER_PROMPTS
    : mode === 'workspace'
      ? WORK_PROMPTS
      : GITHUB_PROMPTS.filter((prompt) => {
          const required = prompt.requiredActions ?? [prompt.action];
          return required.every((req) => repository?.actions.some((action) => action.id === req));
        });
  const placeholder = mode === 'github'
    ? (repository ? `Ask about ${repository.full_name}…` : 'Choose a repository to continue…')
    : mode === 'meetings'
      ? (selectedMeetingId ? `Ask about "${selectedMeetingTitle}"…` : 'Message Meeting Copilot…')
      : 'Ask for help with your project…';
  const scopeLabel = mode === 'github'
    ? (repository?.full_name || 'GitHub')
    : mode === 'meetings'
      ? selectedMeetingTitle
      : 'Workspace';

  return (
    <div className="flex h-full w-full dashboard-surface bg-[#08080c] text-white overflow-hidden">
      {/* 1. Left Chat History Sub-Panel (Foldable into a ChatGPT-style slim strip) */}
      <aside
        className={`${
          isHistoryOpen ? 'w-60 min-w-[240px]' : 'w-14 min-w-[56px]'
        } shrink-0 border-r border-white/[0.06] dashboard-surface bg-[#0c0c12]/95 backdrop-blur-md flex flex-col transition-all duration-300 overflow-hidden select-none`}
      >
        {isHistoryOpen ? (
          /* EXPANDED VIEW: Full Chat History with Titles & Delete */
          <>
            {/* Sub-panel Header */}
            <div className="p-3 border-b border-white/[0.06] flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setIsHistoryOpen(false)}
                  className="grid size-7 place-items-center rounded-lg border border-white/10 text-neutral-400 hover:text-white hover:bg-white/10 transition-colors"
                  title="Fold chat history into slim strip"
                >
                  <PanelLeftClose className="size-3.5" />
                </button>
                <span className="text-xs font-semibold uppercase tracking-wider text-neutral-300">
                  Chats
                </span>
              </div>
              <button
                type="button"
                onClick={handleNewChat}
                className="flex items-center gap-1 rounded-full border border-indigo-500/40 bg-indigo-500/10 px-2.5 py-1 text-[11px] font-medium text-white transition-all hover:border-indigo-400 hover:bg-indigo-500/20 active:scale-95"
                title="Start new chat"
              >
                <SquarePen className="size-3 text-indigo-400" />
                <span>New</span>
              </button>
            </div>

            {/* Sessions List */}
            <div className="flex-1 overflow-y-auto p-2 space-y-4">
              {sessions.length === 0 ? (
                <div className="p-4 text-center text-xs text-neutral-500">
                  No previous chats yet. Start a new conversation!
                </div>
              ) : (
                <>
                  {today.length > 0 && (
                    <div>
                      <p className="px-2 py-1 text-[10px] uppercase font-semibold text-neutral-500 tracking-wider">
                        Today
                      </p>
                      <div className="space-y-0.5">
                        {today.map((s) => (
                          <div
                            key={s.id}
                            onClick={() => handleSelectSession(s)}
                            className={`group relative flex items-center justify-between rounded-xl px-2.5 py-2 text-xs cursor-pointer transition-all ${
                              activeSessionId === s.id
                                ? 'bg-indigo-500/15 border border-indigo-500/30 text-white font-medium'
                                : 'text-neutral-400 hover:text-white hover:bg-white/5 border border-transparent'
                            }`}
                          >
                            <div className="flex items-center gap-2 min-w-0 flex-1 pr-2">
                              <MessageSquare className="size-3.5 shrink-0 opacity-60 group-hover:opacity-100" />
                              <span className="truncate">{s.title || 'New Conversation'}</span>
                            </div>
                            {/* Delete Button (🗑️) at the end */}
                            <button
                              type="button"
                              onClick={(e) => handleDeleteSession(e, s.id)}
                              className="opacity-0 group-hover:opacity-100 p-1 rounded hover:bg-rose-500/20 text-neutral-400 hover:text-rose-400 transition-all shrink-0"
                              title="Delete chat"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {previous.length > 0 && (
                    <div>
                      <p className="px-2 py-1 text-[10px] uppercase font-semibold text-neutral-500 tracking-wider">
                        Previous
                      </p>
                      <div className="space-y-0.5">
                        {previous.map((s) => (
                          <div
                            key={s.id}
                            onClick={() => handleSelectSession(s)}
                            className={`group relative flex items-center justify-between rounded-xl px-2.5 py-2 text-xs cursor-pointer transition-all ${
                              activeSessionId === s.id
                                ? 'bg-indigo-500/15 border border-indigo-500/30 text-white font-medium'
                                : 'text-neutral-400 hover:text-white hover:bg-white/5 border border-transparent'
                            }`}
                          >
                            <div className="flex items-center gap-2 min-w-0 flex-1 pr-2">
                              <MessageSquare className="size-3.5 shrink-0 opacity-60 group-hover:opacity-100" />
                              <span className="truncate">{s.title || 'New Conversation'}</span>
                            </div>
                            {/* Delete Button (🗑️) at the end */}
                            <button
                              type="button"
                              onClick={(e) => handleDeleteSession(e, s.id)}
                              className="opacity-0 group-hover:opacity-100 p-1 rounded hover:bg-rose-500/20 text-neutral-400 hover:text-rose-400 transition-all shrink-0"
                              title="Delete chat"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          </>
        ) : (
          /* COLLAPSED STRIP VIEW: Slim vertical icon rail like ChatGPT screenshot */
          <div className="flex flex-col items-center py-3 space-y-2.5 h-full">
            {/* Top Expand button */}
            <button
              type="button"
              onClick={() => setIsHistoryOpen(true)}
              className="grid size-9 place-items-center rounded-xl border border-white/10 text-neutral-400 hover:text-white hover:bg-white/10 transition-colors"
              title="Expand Chat History"
            >
              <PanelLeft className="size-4" />
            </button>

            {/* New Chat icon button (SquarePen like ChatGPT) */}
            <button
              type="button"
              onClick={handleNewChat}
              className="grid size-9 place-items-center rounded-xl border border-indigo-500/30 bg-indigo-500/10 text-indigo-400 hover:bg-indigo-500/25 hover:text-white transition-all shadow-sm"
              title="New Chat"
            >
              <SquarePen className="size-4" />
            </button>

            <div className="w-5 h-[1px] bg-white/10 my-0.5" />

            {/* Recent chats quick icon rail */}
            <div className="flex-1 w-full overflow-y-auto flex flex-col items-center space-y-1.5 px-1 py-1">
              {sessions.slice(0, 8).map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => handleSelectSession(s)}
                  className={`grid size-9 place-items-center rounded-xl transition-all ${
                    activeSessionId === s.id
                      ? 'bg-indigo-500/25 border border-indigo-500/50 text-indigo-300 shadow-sm'
                      : 'text-neutral-500 hover:text-neutral-200 hover:bg-white/5 border border-transparent'
                  }`}
                  title={s.title || 'Chat'}
                >
                  <MessageSquare className="size-4" />
                </button>
              ))}
            </div>
          </div>
        )}
      </aside>

      {/* 2. Main Chat Canvas */}
      <div className="flex-1 flex flex-col min-w-0 h-full">
        {/* Top Header / Scoping Bar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] dashboard-surface bg-[#0c0c12]/90 backdrop-blur-md px-4 sm:px-5 py-3">
          <div className="flex items-center gap-2.5">
            <div className="grid size-8 place-items-center rounded-xl border border-indigo-500/30 bg-indigo-500/10 text-indigo-400 shrink-0">
              <Sparkles className="size-4" />
            </div>
            <h2 className="text-sm font-semibold tracking-tight text-white">{title}</h2>
          </div>

          <div className="flex items-center gap-2">
            <select
              aria-label="Chat mode"
              value={mode}
              disabled={loading}
              onChange={(e) => handleModeChange(e.target.value as ChatMode)}
              className="h-8 rounded-full border border-white/10 dashboard-control bg-[#14141c] px-3 text-xs text-neutral-200 transition-colors hover:border-white/25 focus:border-indigo-500 focus:outline-none"
            >
              <option value="workspace">Workspace</option>
              <option value="meetings">Meetings</option>
              <option value="github">GitHub</option>
            </select>

            {/* Meeting Scoping Selector Pill */}
            {mode === 'meetings' && (
              <div className="relative flex items-center">
                <Filter className="pointer-events-none absolute left-2.5 size-3 text-neutral-400" />
                <select
                  aria-label="Meeting scope"
                  value={selectedMeetingId}
                  onChange={(e) => setSelectedMeetingId(e.target.value)}
                  title="Select meeting scope"
                  className={`h-8 appearance-none truncate rounded-full border border-white/10 dashboard-control bg-[#14141c] pl-7 pr-6 text-xs text-neutral-200 transition-colors hover:border-white/25 focus:border-indigo-500 focus:outline-none ${
                    isCompact ? 'max-w-[125px] sm:max-w-[155px]' : 'max-w-[190px] sm:max-w-[240px]'
                  }`}
                >
                  <option value="">🌐 All ({meetings.length})</option>
                  {meetings.map((m) => (
                    <option key={m.id} value={m.id}>
                      📅 {m.title}
                    </option>
                  ))}
                </select>
                <ChevronDown className="pointer-events-none absolute right-2 size-2.5 text-neutral-500" />
              </div>
            )}

            {/* + New Chat Button in header */}
            <button
              type="button"
              onClick={handleNewChat}
              title="Start a fresh new chat session"
              className="flex items-center gap-1.5 rounded-full border border-indigo-500/40 bg-indigo-500/10 px-3 py-1.5 text-xs font-medium text-white shadow-sm transition-all hover:border-indigo-400 hover:bg-indigo-500/20 active:scale-95"
            >
              <Plus className="size-3.5 text-indigo-400" />
              <span className={isCompact ? 'hidden sm:inline' : ''}>New Chat</span>
            </button>

            {/* Minimize button: hides window while preserving conversation state */}
            {(onMinimize || onClose) && (
              <button
                type="button"
                onClick={onMinimize || onClose}
                className="grid size-8 place-items-center rounded-full border border-white/10 text-neutral-400 transition-colors hover:border-white/25 hover:bg-white/5 hover:text-white"
                title="Minimize (keeps active conversation)"
                aria-label="Minimize Copilot"
              >
                <Minus className="size-3.5" />
              </button>
            )}

            {/* Expand to full page button (compact mode) */}
            {isCompact && (
              <button
                type="button"
                onClick={() => {
                  if (onClose) onClose();
                  navigate('/chat');
                }}
                className="grid size-8 place-items-center rounded-full border border-white/10 text-neutral-400 transition-colors hover:border-white/25 hover:bg-white/5 hover:text-white"
                title="Open full page"
                aria-label="Open full page"
              >
                <Maximize2 className="size-3.5" />
              </button>
            )}

            {/* Close button: closes modal and resets to fresh conversation */}
            {onClose && (
              <button
                type="button"
                onClick={handleCloseAndReset}
                className="grid size-8 place-items-center rounded-full border border-white/10 text-neutral-400 transition-colors hover:border-rose-500/40 hover:bg-rose-500/15 hover:text-rose-300"
                title="Close & reset conversation"
                aria-label="Close and reset chat"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
        </div>

        {mode === 'github' && (
          <div className="space-y-2 border-b border-white/[0.06] dashboard-surface bg-[#0c0c12]/80 px-4 sm:px-5 py-2.5 text-xs text-neutral-300">
            <div className="flex flex-wrap items-center gap-2">
              {githubAccess?.repositories.length ? (
                <select
                  aria-label="GitHub repository"
                  value={repository?.repository_id ?? ''}
                  disabled={loading}
                  onChange={(event) => {
                    setMessages([]);
                    setConversationSummary(null);
                    setSummarizedCount(0);
                    setInput('');
                    setSelectedRepositoryId(Number(event.target.value));
                  }}
                  className="h-8 max-w-full truncate rounded-full border border-white/10 dashboard-control bg-[#14141c] px-3 text-xs text-neutral-200"
                >
                  {githubAccess.repositories.map((item) => (
                    <option key={item.repository_id} value={item.repository_id}>{item.full_name}</option>
                  ))}
                </select>
              ) : githubAccess ? (
                <p>
                  {githubAccess.configured
                    ? 'No GitHub repositories are enabled for your account yet. '
                    : 'GitHub App integration is not configured yet. '}
                  <Link className="text-indigo-300 underline" to="/settings/github">GitHub settings</Link>
                </p>
              ) : !githubError && <p>Checking GitHub access…</p>}
              <button
                type="button"
                className="text-neutral-400 underline hover:text-white"
                onClick={() => {
                  setGitHubError('');
                  setAccessRefresh((n) => n + 1);
                }}
              >
                Refresh access
              </button>
            </div>
            {githubError && <p role="alert" className="text-amber-300">{githubError}</p>}
            {repository && (
              <details className="text-neutral-300">
                <summary className="cursor-pointer select-none">
                  {repository.level === 'read' ? 'Read only' : 'Read and write'} · {repository.actions.length} available {repository.actions.length === 1 ? 'action' : 'actions'}
                </summary>
                <ul className="mt-1.5 list-disc space-y-0.5 pl-5 text-neutral-400">
                  {repository.actions.map((action) => (
                    <li key={action.id}>{action.label}{action.mode === 'write' && ' (confirm first)'}</li>
                  ))}
                </ul>
                {repository.level === 'write'
                  && (!repository.actions.some((a) => a.id === 'create_branch')
                    || !repository.actions.some((a) => a.id === 'open_pull_request')) && (
                  <p className="mt-1.5 text-amber-300">
                    File writes and PR drafts need <strong>Contents: Read and write</strong> and{' '}
                    <strong>Pull requests: Read and write</strong> accepted on GitHub, then <strong>Sync access</strong> in{' '}
                    <Link className="underline" to="/settings/github">GitHub settings</Link>.
                  </p>
                )}
              </details>
            )}
          </div>
        )}

      {/* Main Canvas */}
      <div className="flex-1 overflow-y-auto px-4 py-6 flex flex-col">
        <div className="max-w-3xl mx-auto w-full h-full flex flex-col justify-between flex-1">
          {messages.length === 0 ? (
            /* Gemini & ChatGPT Empty State: Vertically Centered on Canvas with Mid-Screen Input Capsule */
            <div className="my-auto flex flex-col items-center justify-center text-center animate-fadeIn py-8 w-full">
              <div className="grid size-14 place-items-center rounded-2xl border border-indigo-500/20 bg-indigo-500/10 text-indigo-400 shadow-inner mb-6">
                <Sparkles className="size-7" />
              </div>
              <h1 className="text-2xl sm:text-4xl font-semibold tracking-tight text-white mb-2">
                {mode === 'workspace'
                  ? 'What are you working on?'
                  : mode === 'github'
                    ? 'Work with GitHub'
                    : 'How can I help with your meetings today?'}
              </h1>
              <p className="text-xs text-neutral-400 max-w-sm mb-8">
                {mode === 'workspace'
                  ? 'Plan a sprint, break down tasks, or draft a team update.'
                  : mode === 'github'
                    ? 'Ask about issues or pull requests, or draft a change to confirm.'
                    : 'Ask about your meetings and tasks.'}
              </p>

              {/* Mid-Screen Input Capsule */}
              <div className="w-full max-w-2xl px-2">
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    handleSend();
                  }}
                  className="relative flex items-center rounded-full border border-indigo-500/30 dashboard-control bg-[#14141c]/90 px-4 py-2.5 shadow-2xl backdrop-blur-md transition-all focus-within:border-indigo-400 focus-within:ring-2 focus-within:ring-indigo-500/20"
                >
                  <span
                    className="mr-2 grid size-7 place-items-center rounded-full bg-white/5 text-neutral-400"
                    title={`Active Scope: ${scopeLabel}`}
                  >
                    <Filter className="size-3.5" />
                  </span>

                  <textarea
                    ref={inputRef}
                    rows={1}
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={handleKeyDown}
                    placeholder={placeholder}
                    disabled={!canSend}
                    className="flex-1 max-h-32 min-h-[38px] resize-none bg-transparent py-2 text-sm text-white placeholder-neutral-500 outline-none disabled:opacity-50"
                  />

                  <button
                    type="submit"
                    disabled={!input.trim() || !canSend}
                    className={`ml-2 grid size-8 shrink-0 place-items-center rounded-full transition-all ${
                      input.trim() && canSend
                        ? 'bg-gradient-to-r from-indigo-500 to-purple-600 dashboard-on-accent shadow-md shadow-indigo-500/25 scale-100 hover:opacity-90'
                        : 'bg-white/10 text-neutral-500 cursor-not-allowed scale-95'
                    }`}
                    title="Send message"
                  >
                    <ArrowUp className="size-4 stroke-[2.5]" />
                  </button>
                </form>

                {/* Suggestion Chips beneath input */}
                {prompts.length > 0 && (
                  <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                    {prompts.map((p, i) => (
                      <button
                        key={i}
                        type="button"
                        disabled={!canSend}
                        onClick={() => handleSend(p.query)}
                        className="inline-flex items-center gap-1.5 rounded-full border border-white/10 dashboard-surface bg-[#121218] px-3.5 py-1.5 text-xs text-neutral-300 transition-all hover:border-indigo-500/40 hover:bg-white/[0.04] hover:text-white disabled:opacity-50"
                      >
                        <span>{p.icon}</span>
                        <span>{p.title}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ) : (
            /* Active Message Flow: Suggestions are gone, pure conversation */
            <div className="space-y-6 pb-4">
              {messages.map((msg, idx) => {
                const isUser = msg.role === 'user';
                const hasCitations = msg.citations && msg.citations.length > 0;
                const isCitationOpen = expandedCitations[msg.id];
                const isLatestAssistant = !isUser && idx === messages.length - 1;

                return (
                  <div
                    key={msg.id}
                    className={`flex gap-3.5 ${isUser ? 'justify-end' : 'justify-start'}`}
                  >
                    {!isUser && (
                      <div className="grid size-8 shrink-0 place-items-center rounded-xl border border-indigo-500/30 bg-indigo-500/10 text-indigo-400 mt-0.5">
                        <Sparkles className="size-4" />
                      </div>
                    )}

                    <div className={`space-y-2.5 ${isUser ? 'max-w-[80%]' : 'flex-1 min-w-0'}`}>
                      {/* Message Content */}
                      <div
                        className={
                          isUser
                            ? 'rounded-[22px] rounded-br-sm border border-white/10 dashboard-surface bg-[#1e1e28] px-4 py-3 text-sm text-white shadow-sm whitespace-pre-wrap leading-relaxed'
                            : 'space-y-2 text-neutral-100 text-sm leading-relaxed'
                        }
                      >
                        {isUser ? (
                          msg.content
                        ) : (
                          <>
                            <ChatReply content={msg.content} allowLinks={mode === 'workspace'} />
                            {streamingMessageId === msg.id && (
                              <span
                                aria-label="Generating response"
                                className="inline-block ml-1 h-3.5 w-1.5 align-middle rounded-xs bg-indigo-400 animate-pulse"
                              />
                            )}
                          </>
                        )}
                      </div>

                      {msg.githubDraft && (
                        <div className="rounded-xl border border-indigo-500/30 dashboard-surface bg-[#0e0e14] p-3 text-xs space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="font-medium text-white">
                              {msg.githubDraft.repository} ·{' '}
                              {msg.githubDraft.action === 'implement_issue'
                                ? (msg.githubDraft.issue_number ? `Implement #${msg.githubDraft.issue_number}` : 'Implement via PR')
                                : msg.githubDraft.action === 'comment'
                                  ? `Comment on #${msg.githubDraft.issue_number}`
                                  : 'New issue'}
                            </p>
                            {msg.githubDraft.action === 'implement_issue' && msg.githubDraft.branch_name && (
                              <span className="rounded bg-white/5 px-2 py-0.5 font-mono text-[11px] text-indigo-300">
                                {msg.githubDraft.base_branch || 'main'} → {msg.githubDraft.branch_name}
                              </span>
                            )}
                          </div>
                          {(msg.githubDraft.pr_title || msg.githubDraft.title) && (
                            <p className="font-medium text-neutral-200">{msg.githubDraft.pr_title || msg.githubDraft.title}</p>
                          )}
                          {msg.githubDraft.body && <p className="whitespace-pre-wrap text-neutral-300">{msg.githubDraft.body}</p>}
                          {msg.githubDraft.changes && msg.githubDraft.changes.length > 0 && (
                            <div className="space-y-1.5 pt-1">
                              <button
                                type="button"
                                onClick={() => setExpandedDraftChanges((prev) => ({ ...prev, [msg.id]: !prev[msg.id] }))}
                                className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-300 hover:text-indigo-200"
                              >
                                {expandedDraftChanges[msg.id] ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                                {expandedDraftChanges[msg.id] ? 'Hide' : 'Preview'} {msg.githubDraft.changes.length} file change{msg.githubDraft.changes.length === 1 ? '' : 's'}
                              </button>
                              {expandedDraftChanges[msg.id] && (
                                <div className="space-y-2 rounded-lg border border-white/10 bg-[#09090d] p-2">
                                  {msg.githubDraft.changes.map((change, idx) => (
                                    <div key={`${change.path}-${idx}`} className="space-y-1">
                                      <div className="flex items-center justify-between gap-2 font-mono text-[11px]">
                                        <span className="truncate text-neutral-200">{change.path}</span>
                                        <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] uppercase ${change.operation === 'delete' ? 'bg-rose-500/20 text-rose-300' : 'bg-emerald-500/20 text-emerald-300'}`}>
                                          {change.operation}
                                        </span>
                                      </div>
                                      {change.operation !== 'delete' && change.content && (
                                        <pre className="max-h-36 overflow-auto rounded bg-black/40 p-2 font-mono text-[11px] text-neutral-300">{change.content}</pre>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          )}
                          <button
                            type="button"
                            disabled={loading}
                            onClick={() => void handleConfirm(msg)}
                            className="rounded-md bg-indigo-600 px-3 py-1.5 font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                          >
                            {msg.githubDraft.action === 'implement_issue' ? 'Confirm & Open PR' : 'Confirm'}
                          </button>
                        </div>
                      )}

                      {msg.slackDraft && (
                        <div className="rounded-xl border border-emerald-500/30 dashboard-surface bg-[#0e0e14] p-3 text-xs space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="font-medium text-white">
                              Slack ·{' '}
                              {msg.slackDraft.action === 'notify_member'
                                ? `DM to ${msg.slackDraft.target_label || 'member'}`
                                : `#${msg.slackDraft.channel_name || msg.slackDraft.channel_id || 'channel'}`}
                            </p>
                            <span className="rounded bg-emerald-500/15 px-2 py-0.5 text-[10px] uppercase text-emerald-300">
                              Confirm Slack Send
                            </span>
                          </div>
                          {msg.slackDraft.title && (
                            <p className="font-medium text-neutral-200">{msg.slackDraft.title}</p>
                          )}
                          <p className="whitespace-pre-wrap text-neutral-300">{msg.slackDraft.body}</p>
                          <button
                            type="button"
                            disabled={loading}
                            onClick={() => void handleConfirmSlack(msg)}
                            className="rounded-md bg-emerald-600 px-3 py-1.5 font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                          >
                            Confirm &amp; Send to Slack
                          </button>
                        </div>
                      )}

                      {msg.githubLinks && msg.githubLinks.length > 0 && (
                        <div className="flex flex-wrap gap-2">
                          {msg.githubLinks.map((link) => (
                            <a
                              key={link.url}
                              href={link.url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex items-center gap-1 rounded border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-indigo-300 hover:text-white"
                            >
                              {link.label}
                              <ExternalLink className="size-3" />
                            </a>
                          ))}
                        </div>
                      )}

                      {/* Supporting Evidence / Citations Accordion */}
                      {hasCitations && (
                        <div className="rounded-xl border border-white/10 dashboard-surface bg-[#0e0e14] overflow-hidden">
                          <button
                            type="button"
                            onClick={() => toggleCitations(msg.id)}
                            className="flex w-full items-center justify-between px-3 py-2 text-xs text-neutral-400 transition-colors hover:bg-white/[0.03] hover:text-white"
                          >
                            <span className="flex items-center gap-1.5 font-medium text-indigo-400">
                              <Quote className="size-3.5" />
                              Supporting Citations ({msg.citations!.length})
                            </span>
                            {isCitationOpen ? (
                              <ChevronUp className="size-3.5" />
                            ) : (
                              <ChevronDown className="size-3.5" />
                            )}
                          </button>

                          {isCitationOpen && (
                            <div className="divide-y divide-white/5 border-t border-white/10 px-3 py-2 space-y-2">
                              {msg.citations!.map((cit, cIdx) => (
                                <div key={cIdx} className="pt-2 first:pt-0 space-y-1.5">
                                  <div className="flex flex-wrap items-center justify-between gap-1.5 text-[11px]">
                                    <span className="inline-flex items-center gap-1 rounded bg-white/5 px-1.5 py-0.5 font-mono uppercase text-indigo-300">
                                      {cit.source_type}
                                    </span>
                                    {cit.meeting_title && (
                                      <span className="truncate text-neutral-400">
                                        Meeting: <strong className="text-neutral-300">{cit.meeting_title}</strong>
                                      </span>
                                    )}
                                  </div>

                                  <blockquote className="border-l-2 border-indigo-500/40 pl-2.5 text-xs italic text-neutral-300">
                                    "{cit.excerpt}"
                                  </blockquote>

                                  {/* Interactive Action Buttons */}
                                  <div className="flex flex-wrap items-center gap-2 pt-1">
                                    {cit.meeting_id && (
                                      <button
                                        type="button"
                                        onClick={() => navigate(`/meetings/${cit.meeting_id}?tab=overview`)}
                                        className="inline-flex items-center gap-1 rounded border border-white/10 bg-white/5 px-2 py-0.5 text-[11px] font-medium text-neutral-300 hover:border-white/20 hover:bg-white/10 hover:text-white"
                                      >
                                        <Calendar className="size-3" />
                                        View Meeting
                                        <ExternalLink className="size-2.5" />
                                      </button>
                                    )}
                                    {(cit.task_id || cit.source_type === 'task') && (
                                      <button
                                        type="button"
                                        onClick={() => navigate('/kanban')}
                                        className="inline-flex items-center gap-1 rounded border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300 hover:bg-emerald-500/20"
                                      >
                                        <CheckSquare className="size-3" />
                                        View in Kanban
                                        <ExternalLink className="size-2.5" />
                                      </button>
                                    )}
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}

                      {/* Action Bar (Copy, Timestamp) */}
                      {!isUser && (
                        <div className="flex items-center gap-3 pt-1 text-[11px] text-neutral-500">
                          <button
                            type="button"
                            onClick={() => handleCopy(msg.id, msg.content)}
                            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 transition-colors hover:bg-white/5 hover:text-neutral-300"
                            title="Copy answer"
                          >
                            {copiedId === msg.id ? (
                              <>
                                <Check className="size-3 text-emerald-400" />
                                <span className="text-emerald-400">Copied</span>
                              </>
                            ) : (
                              <>
                                <Copy className="size-3" />
                                <span>Copy</span>
                              </>
                            )}
                          </button>
                          <span>•</span>
                          <span>{msg.timestamp}</span>
                        </div>
                      )}

                      {/* Suggested Follow-up Questions: ONLY on latest assistant message */}
                      {isLatestAssistant && !loading && msg.suggestedFollowups && msg.suggestedFollowups.length > 0 && (
                        <div className="pt-2 flex flex-wrap gap-1.5">
                          {msg.suggestedFollowups.map((followup, fIdx) => (
                            <button
                              key={fIdx}
                              type="button"
                              onClick={() => handleSend(followup)}
                              className="rounded-full border border-white/10 bg-white/[0.04] px-3 py-1 text-xs text-neutral-300 transition-all hover:border-indigo-500/40 hover:bg-indigo-500/10 hover:text-white"
                            >
                              💬 {followup}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}

              {/* Loading Indicator (only shown before first streamed token arrives) */}
              {loading && !streamingMessageId && (
                <div className="flex items-start gap-3.5">
                  <div className="grid size-8 shrink-0 place-items-center rounded-xl border border-indigo-500/30 bg-indigo-500/10 text-indigo-400">
                    <Sparkles className="size-4 animate-pulse" />
                  </div>
                  <div className="flex items-center gap-2.5 rounded-2xl border border-white/10 dashboard-surface bg-[#121218] px-4 py-2.5 text-xs text-neutral-400">
                    <LoaderCircle className="size-3.5 animate-spin text-indigo-400" />
                    <span>Preparing your answer…</span>
                  </div>
                </div>
              )}

              <div ref={messagesEndRef} />
            </div>
          )}
        </div>
      </div>

      {/* Docked Floating Capsule Input Bar: ONLY rendered when active messages exist */}
      {messages.length > 0 && (
        <div className="border-t border-white/5 dashboard-surface bg-[#09090e]/90 backdrop-blur-md px-4 py-3 sm:px-6">
          <div className="max-w-3xl mx-auto">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleSend();
              }}
              className="relative flex items-center rounded-full border border-white/15 dashboard-control bg-[#14141c] px-3.5 py-1.5 shadow-2xl transition-all focus-within:border-indigo-500/50 focus-within:ring-1 focus-within:ring-indigo-500/30"
            >
              {/* Filter icon pill */}
              <div className="mr-2 flex items-center" title={`Active Scope: ${scopeLabel}`}>
                <span className="grid size-7 place-items-center rounded-full bg-white/5 text-neutral-400">
                  <Filter className="size-3.5" />
                </span>
              </div>

              <textarea
                ref={inputRef}
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={placeholder}
                disabled={!canSend}
                className="flex-1 max-h-32 min-h-[36px] resize-none bg-transparent py-2 text-sm text-white placeholder-neutral-500 outline-none disabled:opacity-50"
              />

              {/* Circular upward-arrow send button */}
              <button
                type="submit"
                disabled={!input.trim() || !canSend}
                className={`ml-2 grid size-8 shrink-0 place-items-center rounded-full transition-all ${
                  input.trim() && canSend
                    ? 'bg-gradient-to-r from-indigo-500 to-purple-600 dashboard-on-accent shadow-md shadow-indigo-500/25 scale-100 hover:opacity-90'
                    : 'bg-white/10 text-neutral-500 cursor-not-allowed scale-95'
                }`}
                title="Send message"
              >
                <ArrowUp className="size-4 stroke-[2.5]" />
              </button>
            </form>

          </div>
        </div>
      )}
      </div>
    </div>
  );
}
