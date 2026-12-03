import { useState, type DragEvent } from 'react';
import { ArrowUpRight, Bot, CalendarDays, CheckCircle2, CircleUserRound } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { agentStateLabel, agentTaskHref } from '@/services/agentTasksApi';
import type { TaskStatus } from '@/lib/taskBoardStatus';

export type { TaskStatus } from '@/lib/taskBoardStatus';
export type TaskPriority = 'low' | 'normal' | 'high' | 'urgent';

export interface TaskAssigneeProfile {
  id: string;
  display_name?: string | null;
  email?: string | null;
  avatar_url?: string | null;
}

export interface TaskAssigneeItem {
  user_id: string;
  is_primary: boolean;
  profiles?: TaskAssigneeProfile | null;
}

export interface KanbanTaskItem {
  id: string;
  workspace_id: string;
  meeting_id: string;
  title: string;
  description?: string | null;
  deadline_utc?: string | null;
  priority: TaskPriority;
  status: TaskStatus;
  blocked_by?: string | null;
  execution_type?: 'human' | 'agent';
  github_repository_id?: number | null;
  github_pr_url?: string | null;
  agent_run_status?: string | null;
  source_excerpt: string;
  external_owner_label?: string | null;
  created_by?: string;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
  task_assignees?: TaskAssigneeItem[];
  meetings?: {
    id: string;
    title: string;
    starts_at?: string;
    ai_processing?: boolean;
  } | null;
}

interface KanbanCardProps {
  task: KanbanTaskItem;
  canMove: boolean;
  onOpenDetails: (task: KanbanTaskItem) => void;
  isUpdating: boolean;
  submitted?: boolean;
}

export function getTaskAssignee(task: KanbanTaskItem) {
  if (task.execution_type === 'agent') return { name: 'AI Agent', avatarUrl: undefined };
  const profile = (task.task_assignees?.find((assignee) => assignee.is_primary) ?? task.task_assignees?.[0])?.profiles;
  const name = profile?.display_name || profile?.email?.split('@')[0] || task.external_owner_label;
  return { name: name || 'Unassigned', avatarUrl: profile?.avatar_url };
}

export function getTaskDeadline(task: KanbanTaskItem) {
  const date = task.deadline_utc ? new Date(task.deadline_utc) : null;
  if (!date || Number.isNaN(date.getTime())) return null;
  return { date, overdue: task.status !== 'done' && date.getTime() < Date.now() };
}

export function KanbanCard({ task, canMove, onOpenDetails, isUpdating, submitted = false }: KanbanCardProps) {
  const { user } = useAuth();
  const directAgent = task.execution_type === 'agent';
  const canUseAgent = task.meetings?.ai_processing === true && Boolean(user && (
    directAgent ? task.created_by === user.id : task.task_assignees?.some(({ user_id }) => user_id === user.id)
  ));
  const [isDragging, setIsDragging] = useState(false);
  const { name, avatarUrl } = getTaskAssignee(task);
  const deadline = getTaskDeadline(task);

  function handleDragStart(event: DragEvent<HTMLElement>) {
    if (!canMove || isUpdating) {
      event.preventDefault();
      return;
    }
    setIsDragging(true);
    event.dataTransfer.setData('text/plain', task.id);
    event.dataTransfer.effectAllowed = 'move';
  }

  return (
    <article
      draggable={canMove && !isUpdating}
      onDragStart={handleDragStart}
      onDragEnd={() => setIsDragging(false)}
      aria-busy={isUpdating}
      className={`group grid min-w-0 gap-3.5 rounded-xl border border-slate-200 bg-white px-4 py-3.5 shadow-sm transition-colors hover:border-slate-300 dark:border-white/10 dark:bg-[#101013] dark:hover:border-white/25
        ${canMove && !isUpdating ? 'cursor-grab active:cursor-grabbing' : ''}
        ${isDragging || isUpdating ? 'opacity-55' : ''}`}
    >
      <h3 className="line-clamp-3 break-words text-sm font-semibold leading-relaxed text-slate-900 dark:text-neutral-100">
        {task.title}
      </h3>

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 text-xs">
        <span className="flex min-w-0 max-w-full items-center gap-2 text-slate-700 dark:text-neutral-200">
          {avatarUrl ? (
            <img src={avatarUrl} alt="" className="size-5 shrink-0 rounded-full object-cover" />
          ) : (
            <CircleUserRound aria-hidden="true" className="size-5 shrink-0 text-slate-500 dark:text-neutral-400" />
          )}
          <span className="min-w-0 break-words">{name}</span>
        </span>
        <span className={`flex items-center gap-1.5 whitespace-nowrap ${deadline?.overdue ? 'font-semibold text-red-700 dark:text-red-300' : 'text-slate-600 dark:text-neutral-400'}`}>
          <CalendarDays aria-hidden="true" className="size-3.5" />
          {deadline ? (
            <>
              {deadline.overdue && <span className="sr-only">Overdue </span>}
              <time dateTime={deadline.date.toISOString()}>
                {deadline.date.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}
              </time>
            </>
          ) : 'No deadline'}
        </span>
      </div>

      {(directAgent || canUseAgent) && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-indigo-700 dark:text-indigo-300">
          {directAgent && <span className="inline-flex items-center gap-1.5"><Bot className="size-4" aria-hidden /> {task.status === 'done' ? 'Done' : task.status === 'blocked' ? 'Blocked' : agentStateLabel(task.agent_run_status)}</span>}
          {canUseAgent && <Link className="font-semibold hover:underline" to={agentTaskHref(task.workspace_id, task.id)}>
            {directAgent ? 'Open agent task' : 'Work with AI Agent'}
          </Link>}
        </div>
      )}

      <div className="flex items-center justify-between gap-2 border-t border-slate-100 pt-1.5 dark:border-white/10">
        {submitted && (
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-800 dark:bg-emerald-400/15 dark:text-emerald-200">
            <CheckCircle2 aria-hidden="true" className="size-3.5" /> Submitted
          </span>
        )}
        <button
          id={`task-details-trigger-${task.id}`}
          type="button"
          aria-haspopup="dialog"
          aria-label={`More info about ${task.title}`}
          onClick={() => onOpenDetails(task)}
          className="ml-auto inline-flex min-h-9 cursor-pointer items-center gap-1.5 rounded-lg px-2.5 text-xs font-semibold text-indigo-700 transition-colors hover:bg-indigo-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:text-indigo-200 dark:hover:bg-indigo-400/15"
        >
          More info <ArrowUpRight aria-hidden="true" className="size-3.5" />
        </button>
      </div>
    </article>
  );
}
