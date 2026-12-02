import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router-dom';
import { ArrowUpRight, Bot, CalendarDays, Check, CircleUserRound, GitFork, Inbox, List, MessageSquare, Quote, X } from 'lucide-react';
import { getTaskBoardStatus, taskBoardStatuses, taskBoardStatusLabels, type TaskBoardStatus } from '@/lib/taskBoardStatus';
import { getTaskAssignee, getTaskDeadline, type KanbanTaskItem, type TaskStatus } from './KanbanCard';
import { TaskDependencyPanel } from './TaskDependencyPanel';
import { TaskPrerequisitePanel } from './TaskPrerequisitePanel';
import { TaskSubmissionsPanel } from './TaskSubmissionsPanel';
import { WhatsAppShareButton } from './WhatsAppShareButton';

const sections = [
  { id: 'overview', label: 'Overview', icon: List },
  { id: 'submissions', label: 'Submissions', icon: Inbox },
  { id: 'chains', label: 'Chains', icon: GitFork },
  { id: 'prerequisites', label: 'Prerequisites', icon: MessageSquare },
  { id: 'agent', label: 'GitHub Agent', icon: Bot },
] as const;

export type TaskDetailsSection = (typeof sections)[number]['id'];

interface TaskDetailsDialogProps {
  task: KanbanTaskItem;
  allTasks: KanbanTaskItem[];
  initialSection: TaskDetailsSection;
  onClose: () => void;
  onStatusChange?: (taskId: string, status: TaskStatus) => Promise<void>;
  onUpdateDependency: (taskId: string, blockedBy: string | null, executionType?: 'human' | 'agent', githubRepositoryId?: number | null) => Promise<void>;
  onPrerequisiteLinked: () => void;
  onSubmissionsChanged: () => Promise<void>;
  githubRepositories?: Array<{ repository_id: number; full_name: string }>;
  onOpenAgent?: () => void;
  agentPanel?: ReactNode;
  isUpdating: boolean;
}

const statusAppearance: Record<TaskBoardStatus, string> = {
  todo: 'bg-slate-100 text-slate-700 dark:bg-white/10 dark:text-neutral-200',
  blocked: 'bg-red-50 text-red-800 dark:bg-red-500/15 dark:text-red-300',
  done: 'bg-emerald-50 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-300',
};

export function TaskDetailsDialog({
  task, allTasks, initialSection, onClose, onStatusChange, onUpdateDependency, onPrerequisiteLinked, onSubmissionsChanged,
  githubRepositories, onOpenAgent, agentPanel, isUpdating,
}: TaskDetailsDialogProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const heading = useId();
  const [section, setSection] = useState(initialSection);
  const [openedSubmissions, setOpenedSubmissions] = useState(initialSection === 'submissions');
  const [statusError, setStatusError] = useState('');
  const boardStatus = getTaskBoardStatus(task.status);
  const deadline = getTaskDeadline(task);
  const { name } = getTaskAssignee(task);
  const prerequisite = allTasks.find((candidate) => candidate.id === task.blocked_by);
  const triggerId = `task-details-trigger-${task.id}`;

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const previousOverflow = document.body.style.overflow;
    element.showModal();
    document.body.style.overflow = 'hidden';
    return () => {
      element.close();
      document.body.style.overflow = previousOverflow;
    };
  }, []);

  function closeDetails() {
    onClose();
    requestAnimationFrame(() => {
      if (document.activeElement === document.body) document.getElementById(triggerId)?.focus();
    });
  }

  function showSection(next: TaskDetailsSection) {
    if (next === 'agent') onOpenAgent?.();
    if (next === 'submissions') setOpenedSubmissions(true);
    setSection(next);
    if (content.current) content.current.scrollTop = 0;
  }

  async function moveTask(status: TaskBoardStatus) {
    setStatusError('');
    try {
      await onStatusChange?.(task.id, status);
    } catch (err: unknown) {
      setStatusError(err instanceof Error ? err.message : 'Could not move the task.');
    }
  }

  return createPortal(
    <dialog
      ref={dialog}
      aria-labelledby={heading}
      onCancel={(event) => { event.preventDefault(); closeDetails(); }}
      onClick={(event) => { if (event.target === event.currentTarget) closeDetails(); }}
      className="fixed inset-x-0 bottom-0 top-auto m-0 max-h-[92dvh] w-full max-w-none overflow-hidden rounded-t-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-2xl backdrop:bg-black/65 backdrop:backdrop-blur-sm sm:bottom-auto sm:top-1/2 sm:mx-auto sm:w-[calc(100%-3rem)] sm:max-w-2xl sm:-translate-y-1/2 sm:rounded-2xl dark:border-white/15 dark:bg-[#111114] dark:text-white"
    >
      <div className="flex max-h-[calc(92dvh-2px)] flex-col">
        <header className="flex shrink-0 items-start justify-between gap-4 px-5 pb-4 pt-5 sm:px-7 sm:pt-6">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${statusAppearance[boardStatus]}`}>
                {taskBoardStatusLabels[boardStatus]}
              </span>
              {(task.execution_type === 'agent' || task.external_owner_label === 'AI Agent') && (
                <span className="inline-flex items-center gap-1 text-xs font-medium text-violet-700 dark:text-violet-300">
                  <Bot aria-hidden="true" className="size-3.5" /> Agent
                </span>
              )}
            </div>
            <h2 id={heading} className="mt-3 break-words text-lg font-semibold leading-snug tracking-tight sm:text-xl">
              {task.title}
            </h2>
          </div>
          <button
            type="button"
            aria-label="Close task details"
            onClick={closeDetails}
            className="grid size-10 shrink-0 cursor-pointer place-items-center rounded-lg text-slate-600 hover:bg-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:text-neutral-300 dark:hover:bg-white/10"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        </header>

        <nav aria-label="Task details sections" className="flex shrink-0 flex-wrap gap-x-1 border-b border-slate-200 px-3 sm:gap-x-3 sm:px-7 dark:border-white/10">
          {sections.filter(({ id }) => id !== 'agent' || (task.execution_type === 'agent' && onOpenAgent)).map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              aria-current={section === id ? 'true' : undefined}
              onClick={() => showSection(id)}
              className={`inline-flex min-h-11 shrink-0 cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap border-b-2 px-2 text-xs font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 sm:px-3 sm:text-sm ${section === id
                ? 'border-indigo-600 text-indigo-800 dark:border-indigo-400 dark:text-indigo-200'
                : 'border-transparent text-slate-600 hover:text-slate-900 dark:text-neutral-400 dark:hover:text-white'}`}
            >
              <Icon aria-hidden="true" className="hidden size-4 shrink-0 sm:block" /> {label}
            </button>
          ))}
        </nav>

        <div ref={content} className="min-h-0 space-y-5 overflow-y-auto overscroll-contain p-5 sm:p-7">
          {openedSubmissions && (
            <div hidden={section !== 'submissions'}>
              <TaskSubmissionsPanel workspaceId={task.workspace_id} taskId={task.id}
                active={section === 'submissions'} onChange={onSubmissionsChanged}
                onMarkTaskDone={onStatusChange && task.status !== 'done' ? () => moveTask('done') : undefined}
                completingTask={isUpdating} />
            </div>
          )}
          {section === 'chains' && (
            <TaskDependencyPanel task={task} allTasks={allTasks} githubRepositories={githubRepositories} onUpdateDependency={onUpdateDependency}
              onStatusChange={onStatusChange && !isUpdating ? moveTask : undefined} onDone={() => showSection('overview')} />
          )}
          {section === 'prerequisites' && (
            <TaskPrerequisitePanel task={task} allTasks={allTasks} onPrerequisiteLinked={onPrerequisiteLinked} />
          )}
          {section === 'agent' && agentPanel}
          {section === 'overview' && (
            <>
              <dl className="grid grid-cols-2 gap-3">
                <div className="min-w-0 rounded-xl bg-slate-50 p-3 dark:bg-white/[0.05]">
                  <dt className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-neutral-400"><CircleUserRound className="size-4" /> Assignee</dt>
                  <dd className="mt-1.5 break-words text-sm font-medium">{name}</dd>
                </div>
                <div className="min-w-0 rounded-xl bg-slate-50 p-3 dark:bg-white/[0.05]">
                  <dt className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-neutral-400"><CalendarDays className="size-4" /> Deadline</dt>
                  <dd className={`mt-1.5 text-sm font-medium ${deadline?.overdue ? 'text-red-700 dark:text-red-300' : ''}`}>
                    {deadline ? (
                      <>
                        <time dateTime={deadline.date.toISOString()}>{deadline.date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}</time>
                        {deadline.overdue && <span className="block text-xs">Overdue</span>}
                      </>
                    ) : 'No deadline'}
                  </dd>
                </div>
              </dl>

              {task.description && (
                <section>
                  <h3 className="text-sm font-semibold">Description</h3>
                  <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-700 dark:text-neutral-300">{task.description}</p>
                </section>
              )}

              {task.blocked_by && (
                <section className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 dark:border-amber-400/20 dark:bg-amber-400/10">
                  <h3 className="text-sm font-semibold text-amber-900 dark:text-amber-200">Linked prerequisite</h3>
                  <p className="mt-1 break-words text-sm text-amber-900 dark:text-amber-100">{prerequisite?.title ?? 'A task on the board'}</p>
                </section>
              )}

              {task.source_excerpt && (
                <section>
                  <h3 className="flex items-center gap-2 text-sm font-semibold"><Quote aria-hidden="true" className="size-4 text-indigo-600 dark:text-indigo-300" /> Transcript quote</h3>
                  <blockquote className="mt-2 whitespace-pre-wrap break-words border-l-2 border-indigo-300 pl-3 text-sm leading-relaxed text-slate-700 dark:border-indigo-400/60 dark:text-neutral-300">
                    {task.source_excerpt}
                  </blockquote>
                  <Link onClick={closeDetails} to={`/meetings/${task.meeting_id}?tab=transcript&task=${task.id}`}
                    className="mt-2 inline-flex min-h-9 items-center gap-1 text-xs font-semibold text-indigo-700 hover:underline dark:text-indigo-300">
                    Open source meeting <ArrowUpRight aria-hidden="true" className="size-3.5" />
                  </Link>
                </section>
              )}

              <div className="flex flex-wrap items-end justify-between gap-4 border-t border-slate-200 pt-4 dark:border-white/10">
                {onStatusChange && (
                  <fieldset disabled={isUpdating} className="min-w-0">
                    <legend className="mb-2 text-sm font-semibold">Move task</legend>
                    <div className="flex flex-wrap gap-1.5">
                      {taskBoardStatuses.map((status) => (
                        <button key={status} type="button" aria-pressed={boardStatus === status}
                          disabled={task.status === status} onClick={() => void moveTask(status)}
                          className={`inline-flex min-h-9 items-center gap-1 rounded-lg border px-2.5 text-xs font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 ${boardStatus === status
                            ? 'border-indigo-200 bg-indigo-50 text-indigo-800 dark:border-indigo-400/30 dark:bg-indigo-400/15 dark:text-indigo-200'
                            : 'cursor-pointer border-slate-200 text-slate-700 hover:bg-slate-100 disabled:opacity-50 dark:border-white/15 dark:text-neutral-200 dark:hover:bg-white/10'}`}>
                          {boardStatus === status && <Check aria-hidden="true" className="size-3.5" />} {taskBoardStatusLabels[status]}
                        </button>
                      ))}
                    </div>
                  </fieldset>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  {task.github_pr_url && (
                    <a href={task.github_pr_url} target="_blank" rel="noreferrer"
                      className="inline-flex min-h-9 items-center gap-1 text-xs font-semibold text-indigo-700 hover:underline dark:text-indigo-300">
                      Linked pull request <ArrowUpRight aria-hidden="true" className="size-3.5" />
                    </a>
                  )}
                  <WhatsAppShareButton className="min-h-9" taskTitle={task.title} deadlineUtc={task.deadline_utc} priority={task.priority}
                    status={boardStatus} assigneeName={name} meetingTitle={task.meetings?.title} />
                </div>
              </div>
            </>
          )}
          {statusError && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{statusError}</p>}
        </div>
      </div>
    </dialog>,
    document.body,
  );
}
