import { useEffect, useState, useMemo, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { supabase } from '@/lib/supabase';
import { useWorkspace } from '@/context/WorkspaceContext';
import { useAuth } from '@/context/AuthContext';
import { KanbanColumn } from '@/components/kanban/KanbanColumn';
import { TaskDependencyModal } from '@/components/kanban/TaskDependencyModal';
import { TaskPrerequisiteDialog } from '@/components/kanban/TaskPrerequisiteDialog';
import { WorkflowChainsView } from '@/components/kanban/WorkflowChainsView';
import { reviewApi } from '@/services/reviewApi';
import { confirmGitHubDraft, getGitHubChatAccess } from '@/services/chatApi';
import type { KanbanTaskItem, TaskStatus } from '@/components/kanban/KanbanCard';
import type { GitHubChatRepository, GitHubDraft } from '@/types/chat';
import {
  Users,
  UserCheck,
  Calendar,
  Search,
  RefreshCw,
  Plus,
  CheckCircle2,
  AlertTriangle,
  GitFork,
  GitPullRequest,
  ExternalLink,
  LayoutGrid,
  Bot,
  User,
  TrendingUp,
  X,
} from 'lucide-react';
import { Button } from '@/components/ui/button';

interface MeetingOption {
  id: string;
  title: string;
  starts_at?: string;
}

export interface KanbanBoardProps {
  workspaceId?: string;
}

export function KanbanBoard({ workspaceId: propWorkspaceId }: KanbanBoardProps = {}) {
  const { currentWorkspace, loading: workspaceLoading } = useWorkspace();
  const { user: authUser } = useAuth();
  const activeWorkspaceId = propWorkspaceId || currentWorkspace?.id;
  const currentUserId = authUser?.id || null;

  const [tasks, setTasks] = useState<KanbanTaskItem[]>([]);
  const [meetings, setMeetings] = useState<MeetingOption[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [updatingTaskIds, setUpdatingTaskIds] = useState<Set<string>>(new Set());

  // Sprint 2 Feature State: Active View & Dependency Modal
  const [activeView, setActiveView] = useState<'kanban' | 'chains'>('kanban');
  const [selectedTaskForDependency, setSelectedTaskForDependency] = useState<KanbanTaskItem | null>(null);
  const [prereqModalTask, setPrereqModalTask] = useState<KanbanTaskItem | null>(null);
  const [isPrereqModalOpen, setIsPrereqModalOpen] = useState(false);
  const [githubRepositories, setGitHubRepositories] = useState<GitHubChatRepository[]>([]);
  const [agentTask, setAgentTask] = useState<KanbanTaskItem | null>(null);
  const [agentRepoId, setAgentRepoId] = useState<number | ''>('');
  const [agentLoading, setAgentLoading] = useState(false);
  const [agentAnswer, setAgentAnswer] = useState('');
  const [agentDraft, setAgentDraft] = useState<GitHubDraft | null>(null);
  const [agentLinks, setAgentLinks] = useState<Array<{ label: string; url: string }>>([]);
  const [agentError, setAgentError] = useState<string | null>(null);

  const handleOpenPrereqDialog = (task: KanbanTaskItem) => {
    setPrereqModalTask(task);
    setIsPrereqModalOpen(true);
  };

  const handlePrerequisiteLinked = (taskId: string, blockedById: string) => {
    setTasks((prev) =>
      prev.map((t) =>
        t.id === taskId
          ? { ...t, blocked_by: blockedById, status: t.status === 'done' ? 'done' : 'blocked' }
          : t
      )
    );
  };

  // Filter states
  const [filterType, setFilterType] = useState<'all' | 'assigned'>('all');
  const [executionFilter, setExecutionFilter] = useState<'all' | 'human' | 'agent'>('all');
  const [selectedMeetingId, setSelectedMeetingId] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState('');

  // Reset workspace-specific states whenever activeWorkspaceId changes
  useEffect(() => {
    setSelectedMeetingId('all');
    setTasks([]);
    setMeetings([]);
    setGitHubRepositories([]);
    setAgentTask(null);
    setErrorMsg(null);
  }, [activeWorkspaceId]);

  // Fetch tasks and meetings from Supabase strictly scoped to activeWorkspaceId
  const fetchData = useCallback(async (isManualRefresh = false) => {
    if (!activeWorkspaceId) {
      setTasks([]);
      setMeetings([]);
      setGitHubRepositories([]);
      setIsLoading(false);
      setIsRefreshing(false);
      return;
    }

    if (isManualRefresh) {
      setIsRefreshing(true);
    } else {
      setIsLoading(true);
    }
    setErrorMsg(null);

    try {
      const [taskRes, meetingRes, ghAccess] = await Promise.all([
        supabase
          .from('tasks')
          .select(`
            id,
            workspace_id,
            meeting_id,
            title,
            description,
            deadline_utc,
            priority,
            status,
            blocked_by,
            execution_type,
            github_repository_id,
            github_pr_url,
            agent_run_status,
            created_by,
            source_excerpt,
            external_owner_label,
            created_at,
            updated_at,
            completed_at,
            meetings (
              id,
              title,
              starts_at
            ),
            task_assignees (
              user_id,
              is_primary
            )
          `)
          .eq('workspace_id', activeWorkspaceId)
          .order('created_at', { ascending: false }),
        supabase
          .from('meetings')
          .select('id, title, starts_at')
          .eq('workspace_id', activeWorkspaceId)
          .eq('lifecycle', 'active')
          .order('starts_at', { ascending: false }),
        getGitHubChatAccess(activeWorkspaceId).catch(() => null),
      ]);

      setGitHubRepositories(ghAccess?.repositories || []);

      const meetingList = (meetingRes.data || []) as MeetingOption[];
      setMeetings(meetingList);
      setSelectedMeetingId((prev) => {
        if (prev === 'all') return 'all';
        return meetingList.some((m) => m.id === prev) ? prev : 'all';
      });

      if (taskRes.error) {
        console.error('Supabase tasks fetch error:', taskRes.error.message);
        setErrorMsg(`Failed to load tasks: ${taskRes.error.message}`);
        setTasks([]);
      } else {
        const rawTasks = (taskRes.data || []) as any[];
        const userIds = Array.from(
          new Set(
            rawTasks
              .flatMap((t) => (t.task_assignees || []).map((a: any) => a.user_id))
              .filter(Boolean)
          )
        );

        const profileMap = new Map<string, any>();
        if (userIds.length > 0) {
          try {
            const { data: profiles, error: pErr } = await supabase
              .from('profiles')
              .select('id, display_name, email, avatar_url')
              .in('id', userIds);
            if (!pErr && profiles) {
              profiles.forEach((p) => profileMap.set(p.id, p));
            }
          } catch (pErr) {
            console.warn('Profile lookup warning:', pErr);
          }
        }

        const mapped: KanbanTaskItem[] = rawTasks.map((t) => ({
          ...t,
          execution_type:
            t.execution_type || (t.external_owner_label === 'AI Agent' ? 'agent' : 'human'),
          task_assignees: (t.task_assignees || []).map((a: any) => ({
            user_id: a.user_id,
            is_primary: Boolean(a.is_primary),
            profiles: profileMap.get(a.user_id) || {
              id: a.user_id,
              display_name: null,
              email: null,
              avatar_url: null,
            },
          })),
        }));
        setTasks(mapped);
      }
    } catch (err: unknown) {
      console.error('Network exception while fetching tasks:', err);
      setErrorMsg(`Failed to load tasks: ${err instanceof Error ? err.message : String(err)}`);
      setTasks([]);
    } finally {
      setIsLoading(false);
      setIsRefreshing(false);
    }
  }, [activeWorkspaceId]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // Setup Supabase Realtime subscription for both tasks and task_assignees
  useEffect(() => {
    if (!activeWorkspaceId) return;

    const channel = supabase
      .channel(`realtime:kanban:${activeWorkspaceId}`)
      .on(
        'postgres_changes',
        {
          event: '*',
          schema: 'public',
          table: 'tasks',
          filter: `workspace_id=eq.${activeWorkspaceId}`,
        },
        (payload) => {
          if (payload.eventType === 'UPDATE') {
            const updatedRow = payload.new as any;
            setTasks((prev) =>
              prev.map((t) => (t.id === updatedRow.id ? { ...t, ...updatedRow } : t))
            );
          } else if (payload.eventType === 'INSERT') {
            fetchData(true);
          } else if (payload.eventType === 'DELETE') {
            const oldRow = payload.old as { id: string };
            setTasks((prev) => prev.filter((t) => t.id !== oldRow.id));
          }
        }
      )
      .on(
        'postgres_changes',
        {
          event: '*',
          schema: 'public',
          table: 'task_assignees',
        },
        () => {
          fetchData(true);
        }
      )
      .subscribe();

    return () => {
      supabase.removeChannel(channel);
    };
  }, [fetchData, activeWorkspaceId]);

  // Handle Status Change with backend validation & cascade
  const handleStatusChange = async (taskId: string, newStatus: TaskStatus) => {
    const targetTask = tasks.find((t) => t.id === taskId);
    if (!targetTask || targetTask.status === newStatus) return;

    // Prerequisite check: Cannot move task out of blocked if prerequisite is not completed
    if (newStatus !== 'blocked' && targetTask.blocked_by) {
      const prereq = tasks.find((t) => t.id === targetTask.blocked_by);
      if (prereq && prereq.status !== 'done') {
        setErrorMsg(`Cannot advance "${targetTask.title}": Prerequisite task is not completed yet.`);
        return;
      }
    }

    const previousStatus = targetTask.status;

    // Optimistic UI update
    setTasks((prev) =>
      prev.map((t) => {
        if (t.id === taskId) {
          return { ...t, status: newStatus };
        }
        // If this task is completed ('done'), automatically unblock downstream tasks
        if (newStatus === 'done' && t.blocked_by === taskId && t.status === 'blocked') {
          return { ...t, status: 'todo' };
        }
        // If moved backwards from done, re-block downstream tasks
        if (previousStatus === 'done' && newStatus !== 'done' && t.blocked_by === taskId && t.status !== 'blocked') {
          return { ...t, status: 'blocked' };
        }
        return t;
      })
    );

    setUpdatingTaskIds((prev) => new Set(prev).add(taskId));

    try {
      if (activeWorkspaceId) {
        await reviewApi.updateTaskStatus(activeWorkspaceId, taskId, newStatus);
      } else {
        await supabase
          .from('tasks')
          .update({ status: newStatus })
          .eq('id', taskId);
      }
    } catch (err: any) {
      console.warn('Backend update failed, trying direct Supabase fallback:', err);
      try {
        const { error } = await supabase
          .from('tasks')
          .update({ status: newStatus })
          .eq('id', taskId);

        if (error) {
          throw error;
        } else if (newStatus === 'done') {
          await supabase
            .from('tasks')
            .update({ status: 'todo' })
            .eq('blocked_by', taskId)
            .eq('status', 'blocked');
        } else if (previousStatus === 'done') {
          await supabase
            .from('tasks')
            .update({ status: 'blocked' })
            .eq('blocked_by', taskId)
            .neq('status', 'blocked');
        }
      } catch (dbErr: any) {
        console.error('Supabase status update error:', dbErr?.message || err?.message);
        setTasks((prev) =>
          prev.map((t) => (t.id === taskId ? { ...t, status: previousStatus } : t))
        );
        setErrorMsg(`Failed to move task: ${dbErr?.message || err?.message || 'Update error'}`);
      }
    } finally {
      setUpdatingTaskIds((prev) => {
        const next = new Set(prev);
        next.delete(taskId);
        return next;
      });
    }
  };

  // 5. Sprint 2: Handle Task Dependency & Execution Routing Update
  const handleUpdateDependency = async (
    taskId: string,
    blockedById: string | null,
    executionType?: 'human' | 'agent',
    githubRepositoryId?: number | null
  ) => {
    setTasks((prev) => {
      const prerequisite = blockedById ? prev.find((t) => t.id === blockedById) : null;
      return prev.map((t) => {
        if (t.id === taskId) {
          // If a prerequisite is set that is not 'done', auto-mark this task as 'blocked'
          let newStatus = t.status;
          if (blockedById && prerequisite && prerequisite.status !== 'done') {
            newStatus = 'blocked';
          } else if (!blockedById && t.status === 'blocked') {
            newStatus = 'todo';
          }
          const nextExecutionType = executionType || t.execution_type;
          return {
            ...t,
            blocked_by: blockedById,
            status: newStatus,
            execution_type: nextExecutionType,
            github_repository_id: nextExecutionType === 'agent'
              ? (githubRepositoryId ?? t.github_repository_id ?? null)
              : null,
          };
        }
        return t;
      });
    });

    try {
      if (activeWorkspaceId) {
        await reviewApi.updateTaskDependency(
          activeWorkspaceId,
          taskId,
          blockedById,
          executionType,
          githubRepositoryId
        );
      }
    } catch (err: any) {
      console.warn('Backend dependency update warning, falling back to local state:', err);
      if (err?.message) {
        setErrorMsg(`Failed to update dependency: ${err.message}`);
      }
    }
  };

  const handleOpenRunGitHubAgent = (task: KanbanTaskItem) => {
    setAgentTask(task);
    setAgentRepoId(task.github_repository_id || githubRepositories[0]?.repository_id || '');
    setAgentAnswer('');
    setAgentDraft(null);
    setAgentLinks([]);
    setAgentError(null);
  };

  const handleExecuteGitHubAgent = async () => {
    if (!activeWorkspaceId || !agentTask || !agentRepoId || agentLoading) return;
    setAgentLoading(true);
    setAgentError(null);
    try {
      const res = await reviewApi.runTaskGitHubAgent(activeWorkspaceId, agentTask.id, Number(agentRepoId));
      setAgentAnswer(res.answer || '');
      setAgentDraft(res.github_draft ?? null);
      setAgentLinks(res.github_links || []);
      setTasks((prev) =>
        prev.map((t) =>
          t.id === agentTask.id
            ? {
                ...t,
                github_repository_id: Number(agentRepoId),
                agent_run_status: res.github_draft ? 'draft_ready' : t.agent_run_status,
              }
            : t
        )
      );
    } catch (err: any) {
      setAgentError(err?.message || 'Failed to run GitHub agent.');
    } finally {
      setAgentLoading(false);
    }
  };

  const handleConfirmAgentDraft = async () => {
    if (!activeWorkspaceId || !agentTask || !agentDraft || agentLoading) return;
    setAgentLoading(true);
    setAgentError(null);
    try {
      const res = await confirmGitHubDraft(activeWorkspaceId, agentDraft.id);
      const links = res.github_links || [];
      const prLink = links.find((l) => l.url.includes('/pull/')) || links[0];
      setAgentDraft(null);
      setAgentAnswer(res.answer || 'GitHub action confirmed.');
      setAgentLinks(links);
      setTasks((prev) =>
        prev.map((t) =>
          t.id === agentTask.id
            ? {
                ...t,
                github_pr_url: prLink?.url || t.github_pr_url,
                agent_run_status: prLink ? 'pr_opened' : 'completed',
                status: t.status === 'todo' ? 'in_progress' : t.status,
              }
            : t
        )
      );
    } catch (err: any) {
      setAgentError(err?.message || 'Failed to confirm GitHub draft.');
    } finally {
      setAgentLoading(false);
    }
  };

  // 6. Filter & Search Logic
  const filteredTasks = useMemo(() => {
    return tasks.filter((task) => {
      // Assignment filter: "All Workspace Tasks" vs "Assigned to Me"
      if (filterType === 'assigned') {
        const isAssigned = Boolean(
          currentUserId &&
          task.task_assignees?.some((a) => a.user_id === currentUserId)
        );
        if (!isAssigned) return false;
      }

      // Execution type filter
      if (executionFilter === 'agent' && task.execution_type !== 'agent') return false;
      if (executionFilter === 'human' && task.execution_type === 'agent') return false;

      // Meeting filter
      if (selectedMeetingId !== 'all') {
        if (task.meeting_id !== selectedMeetingId) return false;
      }

      // Search query
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        const matchesTitle = task.title.toLowerCase().includes(q);
        const matchesDesc = task.description?.toLowerCase().includes(q) || false;
        const matchesQuote = task.source_excerpt.toLowerCase().includes(q);
        if (!matchesTitle && !matchesDesc && !matchesQuote) return false;
      }

      return true;
    });
  }, [tasks, filterType, executionFilter, currentUserId, selectedMeetingId, searchQuery]);

  // 7. Group into Kanban columns
  const todoTasks = useMemo(() => filteredTasks.filter((t) => t.status === 'todo'), [filteredTasks]);
  const inProgressTasks = useMemo(() => filteredTasks.filter((t) => t.status === 'in_progress'), [filteredTasks]);
  const blockedTasks = useMemo(() => filteredTasks.filter((t) => t.status === 'blocked'), [filteredTasks]);
  const doneTasks = useMemo(() => filteredTasks.filter((t) => t.status === 'done'), [filteredTasks]);

  const totalCount = filteredTasks.length;
  const doneCount = doneTasks.length;
  const blockedCount = blockedTasks.length;

  const segmentClass = (on: boolean) =>
    `inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-medium transition-colors ${
      on ? 'bg-white text-black' : 'text-neutral-400 hover:text-white'
    }`;

  return (
    <div className="mx-auto max-w-[1600px] p-4 sm:p-6 lg:p-8">
      {/* Page header with View Switcher (Kanban Board vs Workflow Chains) */}
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="mt-2 text-3xl font-medium tracking-tight text-white">Tasks</h1>
          <p className="mt-2 text-sm text-neutral-400">
            Manage assignments, progress, and dependencies.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {/* View switcher: Kanban vs Workflow Chains */}
          <div className="inline-flex rounded-lg border border-white/10 bg-white/[0.04] p-1">
            <button
              type="button"
              onClick={() => setActiveView('kanban')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                activeView === 'kanban'
                  ? 'bg-white text-black shadow-sm'
                  : 'text-neutral-400 hover:text-white'
              }`}
            >
              <LayoutGrid className="size-3.5" />
              <span>Kanban Board</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveView('chains')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                activeView === 'chains'
                  ? 'bg-white text-black shadow-sm'
                  : 'text-neutral-400 hover:text-white'
              }`}
            >
              <GitFork className="size-3.5 text-indigo-400" />
              <span>Dependencies</span>
              {blockedCount > 0 && (
                <span className="ml-1 rounded-full bg-red-500/20 px-1.5 py-0.2 text-[10px] text-red-400 font-mono">
                  {blockedCount}
                </span>
              )}
            </button>
          </div>

          <Button
            variant="ghost"
            size="sm"
            asChild
            className="hidden sm:inline-flex border border-white/10 bg-white/[0.03] text-xs text-neutral-300 hover:text-white"
            title="View Sprint Velocity & Progress Diff"
          >
            <Link to="/velocity">
              <TrendingUp className="size-3.5 text-emerald-400 mr-1" />
              <span>Sprint Velocity</span>
            </Link>
          </Button>

          <Button
            variant="ghost"
            size="sm"
            onClick={() => fetchData(true)}
            disabled={isRefreshing}
            title="Refresh tasks"
          >
            <RefreshCw className={isRefreshing ? 'animate-spin' : ''} />
            <span className="hidden sm:inline">Refresh</span>
          </Button>

          <Button asChild size="sm">
            <Link to="/meetings">
              <Plus />
              New meeting
            </Link>
          </Button>
        </div>
      </div>

      {/* Filter Toolbar & Statistics */}
      <div className="mb-5 flex flex-col gap-3 border-y border-white/10 py-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap items-center gap-2.5">
          {/* Filter 1: All Workspace Tasks vs. Assigned to Me */}
          <div className="inline-flex rounded-md border border-white/10 bg-white/[0.02] p-0.5">
            <button
              type="button"
              onClick={() => setFilterType('all')}
              aria-pressed={filterType === 'all'}
              className={segmentClass(filterType === 'all')}
            >
              <Users className="size-3.5" />
              All tasks
            </button>
            <button
              type="button"
              onClick={() => setFilterType('assigned')}
              aria-pressed={filterType === 'assigned'}
              className={segmentClass(filterType === 'assigned')}
            >
              <UserCheck className="size-3.5" />
              Assigned to me
            </button>
          </div>

          {/* Filter 2: Execution Mode (Human vs Agent) */}
          <div className="inline-flex rounded-md border border-white/10 bg-white/[0.02] p-0.5">
            <button
              type="button"
              onClick={() => setExecutionFilter('all')}
              className={segmentClass(executionFilter === 'all')}
            >
              All types
            </button>
            <button
              type="button"
              onClick={() => setExecutionFilter('human')}
              className={segmentClass(executionFilter === 'human')}
              title="Tasks assigned to human team members"
            >
              <User className="size-3 text-slate-400" />
              Human
            </button>
            <button
              type="button"
              onClick={() => setExecutionFilter('agent')}
              className={segmentClass(executionFilter === 'agent')}
              title="Automated tasks executed by AI Agents"
            >
              <Bot className="size-3 text-purple-400" />
              Agent
            </button>
          </div>

          {/* Filter 3: Filter by Meeting */}
          <div className="relative">
            <Calendar className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-neutral-500" />
            <select
              aria-label="Filter by meeting"
              value={selectedMeetingId}
              onChange={(e) => setSelectedMeetingId(e.target.value)}
              className="field h-8 w-auto cursor-pointer py-0 pl-8 text-xs"
            >
              <option value="all">All source meetings</option>
              {meetings.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.title}
                </option>
              ))}
            </select>
          </div>

          {/* Search Bar */}
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-neutral-500" />
            <input
              type="text"
              aria-label="Search tasks"
              placeholder="Search tasks, chains, or quotes..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="field h-8 w-44 py-0 pl-8 text-xs sm:w-56"
            />
          </div>
        </div>

        {/* Summary Counter */}
        <div className="flex items-center gap-3 font-mono text-[11px] uppercase tracking-wider text-neutral-500">
          <span>
            Total <span className="text-white">{totalCount}</span>
          </span>
          <span className="h-3 w-px bg-white/10" />
          <span className="inline-flex items-center gap-1.5 text-emerald-400">
            <CheckCircle2 className="size-3.5" />
            Done {doneCount}
          </span>
          {blockedCount > 0 && (
            <>
              <span className="h-3 w-px bg-white/10" />
              <span className="inline-flex items-center gap-1.5 text-red-400">
                <AlertTriangle className="size-3.5" />
                Blocked {blockedCount}
              </span>
            </>
          )}
        </div>
      </div>

      {/* Error notification banner if any */}
      {errorMsg && (
        <div role="alert" className="mb-5 flex items-center justify-between gap-3 rounded-md border border-red-500/25 bg-red-500/10 px-3 py-2 text-xs text-red-400">
          <span>{errorMsg}</span>
          <button
            type="button"
            onClick={() => setErrorMsg(null)}
            className="shrink-0 font-medium underline-offset-4 hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Main Content Area */}
      {workspaceLoading || isLoading ? (
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-4">
          {[1, 2, 3, 4].map((i) => (
            <div
              key={i}
              className="flex h-[520px] animate-pulse flex-col gap-3 rounded-xl border border-white/10 dashboard-surface bg-[#040404] p-4"
            >
              <div className="h-6 w-24 rounded bg-white/5" />
              <div className="h-28 w-full rounded-lg bg-white/5" />
              <div className="h-28 w-full rounded-lg bg-white/5" />
            </div>
          ))}
        </div>
      ) : !activeWorkspaceId ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-white/10 dashboard-surface bg-[#060606] p-12 text-center">
          <Users className="size-10 text-neutral-500 mb-3" />
          <h3 className="text-lg font-medium text-white">No Workspace Selected</h3>
          <p className="mt-1 text-sm text-neutral-400 max-w-md">
            Please select or create a workspace to view and manage its tasks and workflow chains.
          </p>
        </div>
      ) : activeView === 'chains' ? (
        /* Sprint 2 View: Interactive Workflow Chains & Dependency Graph (Meeting-Aware) */
        <WorkflowChainsView
          tasks={filteredTasks}
          allTasks={tasks}
          onOpenDependencyModal={(task) => setSelectedTaskForDependency(task)}
          onStatusChange={handleStatusChange}
        />
      ) : (
        /* Sprint 1 View: 4-Column Kanban Board */
        <div className="grid grid-cols-1 items-start gap-5 md:grid-cols-2 lg:grid-cols-4">
          <KanbanColumn
            status="todo"
            title="To Do"
            tasks={todoTasks}
            allTasks={tasks}
            onStatusChange={handleStatusChange}
            onDropTask={handleStatusChange}
            onOpenDependencyModal={(task) => setSelectedTaskForDependency(task)}
            onOpenPrereqDialog={handleOpenPrereqDialog}
            onRunGitHubAgent={handleOpenRunGitHubAgent}
            updatingTaskIds={updatingTaskIds}
          />

          <KanbanColumn
            status="in_progress"
            title="In Progress"
            tasks={inProgressTasks}
            allTasks={tasks}
            onStatusChange={handleStatusChange}
            onDropTask={handleStatusChange}
            onOpenDependencyModal={(task) => setSelectedTaskForDependency(task)}
            onOpenPrereqDialog={handleOpenPrereqDialog}
            onRunGitHubAgent={handleOpenRunGitHubAgent}
            updatingTaskIds={updatingTaskIds}
          />

          <KanbanColumn
            status="blocked"
            title="Blocked"
            tasks={blockedTasks}
            allTasks={tasks}
            onStatusChange={handleStatusChange}
            onDropTask={handleStatusChange}
            onOpenDependencyModal={(task) => setSelectedTaskForDependency(task)}
            onOpenPrereqDialog={handleOpenPrereqDialog}
            onRunGitHubAgent={handleOpenRunGitHubAgent}
            updatingTaskIds={updatingTaskIds}
          />

          <KanbanColumn
            status="done"
            title="Done"
            tasks={doneTasks}
            allTasks={tasks}
            onStatusChange={handleStatusChange}
            onDropTask={handleStatusChange}
            onOpenDependencyModal={(task) => setSelectedTaskForDependency(task)}
            onOpenPrereqDialog={handleOpenPrereqDialog}
            onRunGitHubAgent={handleOpenRunGitHubAgent}
            updatingTaskIds={updatingTaskIds}
          />
        </div>
      )}

      {/* Task Dependency & Workflow Chain Modal */}
      <TaskDependencyModal
        isOpen={Boolean(selectedTaskForDependency)}
        onClose={() => setSelectedTaskForDependency(null)}
        task={selectedTaskForDependency}
        allTasks={tasks}
        githubRepositories={githubRepositories}
        onUpdateDependency={handleUpdateDependency}
        onStatusChange={handleStatusChange}
        onOpenPrereqDialog={handleOpenPrereqDialog}
      />

      {/* Run GitHub Agent Modal for AI-Assigned Tasks */}
      {agentTask && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm">
          <div className="w-full max-w-xl rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-[#202020] dark:bg-[#0c0c0e] dark:text-white space-y-4">
            <div className="flex items-start justify-between gap-3 border-b border-slate-100 pb-3 dark:border-white/10">
              <div>
                <h3 className="text-base font-semibold flex items-center gap-2">
                  <Bot className="size-4 text-purple-500" />
                  Run GitHub Agent
                </h3>
                <p className="mt-0.5 text-xs text-slate-500 dark:text-neutral-400">{agentTask.title}</p>
              </div>
              <button
                type="button"
                onClick={() => setAgentTask(null)}
                className="rounded-lg p-1 text-slate-400 hover:text-slate-700 dark:hover:text-white"
              >
                <X className="size-4" />
              </button>
            </div>

            {githubRepositories.length > 0 ? (
              <div className="space-y-1.5">
                <label htmlFor="kanban-agent-repo" className="block text-xs font-medium text-slate-600 dark:text-neutral-300">
                  Target Repository
                </label>
                <select
                  id="kanban-agent-repo"
                  value={agentRepoId}
                  disabled={agentLoading}
                  onChange={(e) => setAgentRepoId(e.target.value ? Number(e.target.value) : '')}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs text-slate-900 dark:border-white/15 dark:bg-[#141418] dark:text-white"
                >
                  {githubRepositories.map((repo) => (
                    <option key={repo.repository_id} value={repo.repository_id}>
                      {repo.full_name}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <p className="text-xs text-amber-600 dark:text-amber-300">
                No GitHub repositories are connected to this workspace yet. Connect a repository in Workspace Settings first.
              </p>
            )}

            {agentError && (
              <p className="rounded-lg border border-rose-500/30 bg-rose-500/10 p-2.5 text-xs text-rose-500 dark:text-rose-300">
                {agentError}
              </p>
            )}

            {agentAnswer && (
              <div className="max-h-56 overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs whitespace-pre-wrap dark:border-white/10 dark:bg-[#141418] dark:text-neutral-200">
                {agentAnswer}
              </div>
            )}

            {agentDraft && (
              <div className="rounded-xl border border-indigo-500/30 bg-indigo-500/5 p-3 text-xs space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold">
                    {agentDraft.repository} · {agentDraft.action === 'implement_issue' ? 'PR Proposal' : 'Issue Proposal'}
                  </span>
                  {agentDraft.branch_name && (
                    <span className="font-mono text-[11px] text-indigo-400">
                      {agentDraft.base_branch || 'main'} → {agentDraft.branch_name}
                    </span>
                  )}
                </div>
                {(agentDraft.pr_title || agentDraft.title) && (
                  <p className="font-medium">{agentDraft.pr_title || agentDraft.title}</p>
                )}
                {agentDraft.changes && agentDraft.changes.length > 0 && (
                  <ul className="space-y-1 font-mono text-[11px] text-slate-600 dark:text-neutral-300">
                    {agentDraft.changes.map((c, idx) => (
                      <li key={`${c.path}-${idx}`}>{c.operation.toUpperCase()} {c.path}</li>
                    ))}
                  </ul>
                )}
                <Button size="sm" disabled={agentLoading} onClick={handleConfirmAgentDraft}>
                  <GitPullRequest className="size-3.5" />
                  {agentDraft.action === 'implement_issue' ? 'Confirm & Open PR' : 'Confirm'}
                </Button>
              </div>
            )}

            {agentLinks.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {agentLinks.map((link) => (
                  <a
                    key={link.url}
                    href={link.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-600 hover:underline dark:text-emerald-300"
                  >
                    {link.label}
                    <ExternalLink className="size-3" />
                  </a>
                ))}
              </div>
            )}

            <div className="flex justify-end gap-2 border-t border-slate-100 pt-3 dark:border-white/10">
              <Button variant="outline" size="sm" onClick={() => setAgentTask(null)} disabled={agentLoading}>
                Close
              </Button>
              {githubRepositories.length > 0 && (
                <Button size="sm" onClick={handleExecuteGitHubAgent} disabled={agentLoading || !agentRepoId}>
                  {agentLoading ? 'Running…' : agentAnswer ? 'Re-run Agent' : 'Draft Implementation'}
                </Button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 2-Way Task Prerequisite Communication Dialog */}
      <TaskPrerequisiteDialog
        isOpen={isPrereqModalOpen}
        onClose={() => {
          setIsPrereqModalOpen(false);
          setPrereqModalTask(null);
        }}
        task={prereqModalTask}
        allTasks={tasks}
        workspaceId={activeWorkspaceId}
        onPrerequisiteLinked={handlePrerequisiteLinked}
      />
    </div>
  );
}

export default KanbanBoard;
