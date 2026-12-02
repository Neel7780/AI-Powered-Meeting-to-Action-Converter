import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { AlertCircle, Quote, ChevronDown, CheckCircle2, Clock, Link as LinkIcon, Bot, ExternalLink, GitFork, GitPullRequest, MessageSquare } from 'lucide-react';
import { WhatsAppShareButton } from './WhatsAppShareButton';

export type TaskStatus = 'todo' | 'in_progress' | 'blocked' | 'done';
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
  } | null;
}

export interface KanbanCardProps {
  task: KanbanTaskItem;
  allTasks?: KanbanTaskItem[];
  onStatusChange?: (taskId: string, newStatus: TaskStatus) => Promise<void> | void;
  onOpenDependencyModal?: (task: KanbanTaskItem) => void;
  onOpenPrereqDialog?: (task: KanbanTaskItem) => void;
  onRunGitHubAgent?: (task: KanbanTaskItem) => void;
  onDragStart?: (taskId: string) => void;
  onDragEnd?: () => void;
  isUpdating?: boolean;
}

const priorityConfig: Record<
  TaskPriority,
  { label: string; badgeClass: string; dotClass: string }
> = {
  urgent: {
    label: 'Urgent',
    badgeClass: 'bg-red-50 text-red-700 border-red-200 dark:bg-red-500/15 dark:text-red-400 dark:border-red-500/30',
    dotClass: 'bg-red-500',
  },
  high: {
    label: 'High',
    badgeClass: 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-500/15 dark:text-amber-400 dark:border-amber-500/30',
    dotClass: 'bg-amber-500',
  },
  normal: {
    label: 'Normal',
    badgeClass: 'bg-slate-100 text-slate-700 border-slate-200 dark:bg-neutral-800 dark:text-neutral-300 dark:border-neutral-700',
    dotClass: 'bg-slate-400 dark:bg-neutral-400',
  },
  low: {
    label: 'Low',
    badgeClass: 'bg-slate-50 text-slate-500 border-slate-200 dark:bg-neutral-900 dark:text-neutral-500 dark:border-neutral-800',
    dotClass: 'bg-slate-300 dark:bg-neutral-600',
  },
};

const statusOptions: { value: TaskStatus; label: string }[] = [
  { value: 'todo', label: 'To Do' },
  { value: 'in_progress', label: 'In Progress' },
  { value: 'blocked', label: 'Blocked' },
  { value: 'done', label: 'Done' },
];

export const KanbanCard: React.FC<KanbanCardProps> = ({
  task,
  allTasks = [],
  onStatusChange,
  onOpenDependencyModal,
  onOpenPrereqDialog,
  onRunGitHubAgent,
  onDragStart,
  onDragEnd,
  isUpdating = false,
}) => {
  const [showExcerpt, setShowExcerpt] = useState(false);
  const [isMenuOpen, setIsMenuOpen] = useState(false);
  const [isDragging, setIsDragging] = useState(false);

  const priority = priorityConfig[task.priority] || priorityConfig.normal;
  const blockingTask = task.blocked_by ? allTasks.find((t) => t.id === task.blocked_by) : null;

  // Find primary assignee or fallback to first assignee
  const primaryAssignee =
    task.task_assignees?.find((a) => a.is_primary)?.profiles ||
    task.task_assignees?.[0]?.profiles;

  const assigneeDisplayName =
    primaryAssignee?.display_name ||
    primaryAssignee?.email?.split('@')[0] ||
    task.external_owner_label ||
    'Unassigned';

  // Format deadline and check if overdue
  let isOverdue = false;
  let deadlineFormatted = '';

  if (task.deadline_utc) {
    try {
      const d = new Date(task.deadline_utc);
      const now = new Date();
      isOverdue = task.status !== 'done' && d < now;
      deadlineFormatted = d.toLocaleDateString(undefined, {
        month: 'short',
        day: 'numeric',
      });
    } catch {
      deadlineFormatted = task.deadline_utc;
    }
  }

  const handleDragStart = (e: React.DragEvent<HTMLDivElement>) => {
    setIsDragging(true);
    e.dataTransfer.setData('text/plain', task.id);
    e.dataTransfer.setData('application/json', JSON.stringify({ taskId: task.id, status: task.status }));
    e.dataTransfer.effectAllowed = 'move';
    onDragStart?.(task.id);
  };

  const handleDragEnd = () => {
    setIsDragging(false);
    onDragEnd?.();
  };

  const handleStatusSelect = async (newStatus: TaskStatus) => {
    setIsMenuOpen(false);
    if (newStatus !== task.status) {
      await onStatusChange?.(task.id, newStatus);
    }
  };

  return (
    <div
      draggable={Boolean(onStatusChange) && !isUpdating}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
      className={`group relative rounded-lg border bg-white p-4 text-slate-900 shadow-sm transition-all duration-200 select-none dark:bg-[#080808] dark:text-white dark:shadow-md
        ${isDragging ? 'opacity-40 scale-[0.98] border-indigo-400 dark:border-white/40 ring-2 ring-indigo-400/20 dark:ring-white/20' : 'border-slate-200 hover:border-slate-300 hover:shadow dark:border-[#202020] dark:hover:border-white/25 dark:hover:bg-[#0c0c0c]'}
        ${isUpdating ? 'pointer-events-none opacity-60' : onStatusChange ? 'cursor-grab active:cursor-grabbing' : ''}
      `}
    >
      {/* Top row: Priority, Agent Badge, Dependency & WhatsApp Share */}
      <div className="flex items-center justify-between gap-2 mb-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Priority Pill */}
          <span
            className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium border ${priority.badgeClass}`}
          >
            <span className={`size-1.5 rounded-full ${priority.dotClass}`} />
            {priority.label}
          </span>

          {/* AI Agent Execution Badge */}
          {task.execution_type === 'agent' ? (
            <span
              title="This task is automated for AI Agent Execution"
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-purple-50 text-purple-700 border border-purple-200 dark:bg-purple-900/30 dark:text-purple-300 dark:border-purple-800/40 font-medium"
            >
              <Bot className="size-3 text-purple-600 dark:text-purple-400" />
              Agent
            </span>
          ) : null}

          {task.github_pr_url && (
            <a
              href={task.github_pr_url}
              target="_blank"
              rel="noreferrer"
              onClick={(e) => e.stopPropagation()}
              title="Open linked GitHub Pull Request"
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100 dark:bg-emerald-900/30 dark:text-emerald-300 dark:border-emerald-800/40 font-medium"
            >
              <GitPullRequest className="size-3" />
              <span>PR</span>
              <ExternalLink className="size-2.5" />
            </a>
          )}

          {/* Blocked by indicator with tooltip & modal trigger */}
          {task.blocked_by && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenDependencyModal?.(task);
              }}
              title={blockingTask ? `Blocked by: "${blockingTask.title}" (${blockingTask.status}). Click to view chain.` : 'Blocked by prerequisite task. Click to manage.'}
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] bg-red-100 hover:bg-red-200 text-red-700 border border-red-200 dark:bg-red-900/30 dark:hover:bg-red-900/50 dark:text-red-400 dark:border-red-800/40 transition-colors cursor-pointer"
            >
              <AlertCircle className="size-3 text-red-500" />
              <span>{blockingTask ? `Blocked: ${blockingTask.title.slice(0, 15)}...` : 'Blocked'}</span>
            </button>
          )}
        </div>

        {/* WhatsApp 1-Tap Share Button */}
        <WhatsAppShareButton
          taskTitle={task.title}
          deadlineUtc={task.deadline_utc}
          priority={task.priority}
          status={task.status}
          assigneeName={assigneeDisplayName}
          meetingTitle={task.meetings?.title}
        />
      </div>

      {/* Task Title */}
      <h3 className="text-sm font-semibold tracking-tight text-slate-900 mb-1.5 line-clamp-2 group-hover:text-indigo-600 dark:text-white dark:group-hover:text-neutral-100">
        {task.title}
      </h3>

      {/* Optional Description */}
      {task.description && (
        <p className="text-xs text-slate-500 line-clamp-2 mb-3 leading-relaxed dark:text-neutral-400">
          {task.description}
        </p>
      )}

      {/* Source Excerpt Quote Toggle */}
      {task.source_excerpt && (
        <div className="mb-3">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setShowExcerpt(!showExcerpt);
            }}
            className="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-slate-800 transition-colors dark:text-neutral-400 dark:hover:text-white"
          >
            <Quote className="size-3 text-slate-400 dark:text-neutral-500" />
            <span>{showExcerpt ? 'Hide transcript quote' : 'View transcript quote'}</span>
          </button>

          {showExcerpt && (
            <div className="mt-1.5 rounded bg-slate-50 p-2.5 border border-slate-200 text-[11px] text-slate-700 italic leading-snug dark:bg-black/60 dark:border-white/10 dark:text-neutral-300">
              &ldquo;{task.source_excerpt}&rdquo;
              <Link to={`/meetings/${task.meeting_id}?tab=transcript&task=${task.id}`}
                className="mt-2 inline-flex items-center gap-1 font-medium not-italic text-indigo-600 hover:underline dark:text-indigo-300">
                <LinkIcon className="size-3" />{task.meetings?.title ? `Open ${task.meetings.title}` : 'Open source meeting'}
              </Link>
            </div>
          )}
        </div>
      )}

      {/* Card Footer: Assignee, Deadline & Status Dropdown */}
      <div className="pt-2 border-t border-slate-100 flex items-center justify-between gap-2 text-xs dark:border-[#1a1a1a]">
        {/* Assignee Badge */}
        <div
          className="flex items-center gap-1.5 min-w-0"
          title={`Assigned to: ${assigneeDisplayName}`}
        >
          {primaryAssignee?.avatar_url ? (
            <img
              src={primaryAssignee.avatar_url}
              alt={assigneeDisplayName}
              className="size-5 rounded-full object-cover ring-1 ring-slate-200 shrink-0 dark:ring-white/20"
            />
          ) : (
            <div className="size-5 rounded-full bg-slate-100 border border-slate-200 flex items-center justify-center text-[10px] text-slate-700 shrink-0 font-medium dark:bg-neutral-800 dark:border-neutral-700 dark:text-neutral-300">
              {assigneeDisplayName.charAt(0).toUpperCase()}
            </div>
          )}
          <span className="truncate text-slate-600 text-[11px] dark:text-neutral-300">
            {assigneeDisplayName}
          </span>
        </div>

        {/* Right side: Deadline indicator & Status Selector */}
        <div className="flex items-center gap-2 shrink-0">
          {deadlineFormatted && (
            <div
              className={`inline-flex items-center gap-1 text-[11px] ${
                isOverdue
                  ? 'text-red-600 font-semibold dark:text-red-400'
                  : 'text-slate-500 dark:text-neutral-400'
              }`}
              title={isOverdue ? 'Task is overdue!' : `Due: ${deadlineFormatted}`}
            >
              <Clock className="size-3" />
              <span>{deadlineFormatted}</span>
            </div>
          )}

          {/* 2-Way Prerequisite Q&A Button */}
          {onOpenPrereqDialog && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenPrereqDialog(task);
              }}
              title="2-Way Prerequisite Q&A with Manager"
              aria-label="Ask about prerequisites"
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] bg-indigo-50 hover:bg-indigo-100 text-indigo-700 border border-indigo-200/80 hover:border-indigo-300 transition-colors dark:bg-indigo-950/40 dark:hover:bg-indigo-950/70 dark:text-indigo-300 dark:border-indigo-900/60"
            >
              <MessageSquare className="size-3 text-indigo-600 dark:text-indigo-400" />
              <span>Prereqs</span>
            </button>
          )}

          {task.execution_type === 'agent' && onRunGitHubAgent && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onRunGitHubAgent(task);
              }}
              title="Run AI GitHub Agent for this task"
              aria-label="Run GitHub Agent"
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] bg-purple-50 hover:bg-purple-100 text-purple-700 border border-purple-200/80 transition-colors dark:bg-purple-950/40 dark:hover:bg-purple-950/70 dark:text-purple-300 dark:border-purple-800/60"
            >
              <Bot className="size-3" />
              <span>Run GitHub</span>
            </button>
          )}

          {/* Dependency Chains Button */}
          {onOpenDependencyModal && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onOpenDependencyModal(task);
              }}
              title="Configure Task Dependencies & Workflow Chains"
              aria-label="Manage dependencies"
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 hover:border-slate-300 transition-colors dark:bg-neutral-900 dark:hover:bg-neutral-800 dark:text-neutral-300 dark:border-neutral-800 dark:hover:border-neutral-700"
            >
              <GitFork className="size-3 opacity-60 text-indigo-500" />
              <span>Chains</span>
            </button>
          )}

          {/* Quick Status Selector Dropdown */}
          {onStatusChange && <div className="relative">
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setIsMenuOpen(!isMenuOpen);
              }}
              title="Change task status"
              aria-label="Change status"
              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[11px] bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 hover:border-slate-300 transition-colors dark:bg-neutral-900 dark:hover:bg-neutral-800 dark:text-neutral-300 dark:border-neutral-800 dark:hover:border-neutral-700"
            >
              <span>Move</span>
              <ChevronDown className="size-3 opacity-60" />
            </button>

            {isMenuOpen && (
              <>
                <div
                  className="fixed inset-0 z-40"
                  onClick={(e) => {
                    e.stopPropagation();
                    setIsMenuOpen(false);
                  }}
                />
                <div
                  onClick={(e) => e.stopPropagation()}
                  className="absolute right-0 bottom-full mb-1 z-50 w-36 rounded-md border border-slate-200 bg-white py-1 shadow-xl text-xs dark:border-neutral-800 dark:bg-[#121212]"
                >
                  <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400 dark:text-neutral-500">
                    Move status
                  </div>
                  {statusOptions.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => handleStatusSelect(opt.value)}
                      className={`flex w-full items-center justify-between px-2.5 py-1.5 text-xs text-left transition-colors
                        ${opt.value === task.status ? 'bg-indigo-50 text-indigo-700 font-medium dark:bg-white/10 dark:text-white' : 'text-slate-700 hover:bg-slate-100 dark:text-neutral-400 dark:hover:bg-white/5 dark:hover:text-white'}
                      `}
                    >
                      <span>{opt.label}</span>
                      {opt.value === task.status && (
                        <CheckCircle2 className="size-3.5 text-indigo-600 dark:text-emerald-400" />
                      )}
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>}
        </div>
      </div>
    </div>
  );
};

export default KanbanCard;
