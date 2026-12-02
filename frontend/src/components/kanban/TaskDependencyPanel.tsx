import { useState, useMemo } from 'react';
import type { KanbanTaskItem } from './KanbanCard';
import {
  Unlink,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Bot,
  User,
  Sparkles,
} from 'lucide-react';
import { getTaskBoardStatus, taskBoardStatusLabels, type TaskBoardStatus } from '@/lib/taskBoardStatus';
import { Button } from '@/components/ui/button';

export interface TaskDependencyPanelProps {
  onDone: () => void;
  task: KanbanTaskItem;
  allTasks: KanbanTaskItem[];
  githubRepositories?: Array<{ repository_id: number; full_name: string }>;
  onUpdateDependency: (
    taskId: string,
    blockedById: string | null,
    executionType?: 'human' | 'agent',
    githubRepositoryId?: number | null
  ) => Promise<void> | void;
  onStatusChange?: (newStatus: TaskBoardStatus) => Promise<void> | void;
}

export function TaskDependencyPanel({ onDone, task, allTasks, githubRepositories = [], onUpdateDependency, onStatusChange }: TaskDependencyPanelProps) {
  const [selectedBlockedBy, setSelectedBlockedBy] = useState<string>(task.blocked_by || '');
  const [executionType, setExecutionType] = useState<'human' | 'agent'>(
    task.execution_type === 'agent' ? 'agent' : 'human'
  );
  const [githubRepoId, setGithubRepoId] = useState<number | null>(task.github_repository_id ?? null);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState('');

  // 1. Current blocking task (Prerequisite)
  const currentBlockingTask = useMemo(() => {
    return allTasks.find((t) => t.id === selectedBlockedBy);
  }, [allTasks, selectedBlockedBy]);

  // 2. Downstream tasks (Tasks that are waiting for THIS task to complete)
  const downstreamTasks = useMemo(() => {
    return allTasks.filter((t) => t.blocked_by === task.id);
  }, [allTasks, task.id]);

  // 3. Detect Circular Dependency:
  // If user selects Task X, check if Task X is already blocked by task.id (or transitive cycle)
  const isCircular = useMemo(() => {
    if (!selectedBlockedBy) return false;
    if (selectedBlockedBy === task.id) return true;

    // Check if selected task depends on current task
    const targetTask = allTasks.find((t) => t.id === selectedBlockedBy);
    if (targetTask?.blocked_by === task.id) return true;

    return false;
  }, [selectedBlockedBy, task.id, allTasks]);

  // 4. Eligible tasks that can be chosen as prerequisites (exclude self & tasks that depend on this task)
  const eligiblePrerequisites = useMemo(() => {
    const downstreamIds = new Set(downstreamTasks.map((t) => t.id));
    return allTasks.filter((t) => t.id !== task.id && !downstreamIds.has(t.id));
  }, [allTasks, task.id, downstreamTasks]);

  async function saveDependency(blockedBy: string | null) {
    setIsSaving(true);
    setError('');
    try {
      await onUpdateDependency(task.id, blockedBy, executionType, executionType === 'agent' ? githubRepoId : null);
      onDone();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not update the dependency.');
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <>
      {/* Form Body */}
      <div className="space-y-6">
        {/* 1. Execution Routing (Human vs AI Agent) */}
        <div>
          <label className="block text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-neutral-300 mb-2">
            Task Execution Mode
          </label>
          <div className="grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => setExecutionType('human')}
              className={`flex items-center gap-3 rounded-xl border p-3 text-left transition-all ${
                executionType === 'human'
                  ? 'border-indigo-500 bg-indigo-50/60 ring-2 ring-indigo-500/20 dark:border-indigo-400 dark:bg-indigo-950/20'
                  : 'border-slate-200 bg-white hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:hover:bg-white/5'
              }`}
            >
              <div className="grid size-9 shrink-0 place-items-center rounded-lg bg-indigo-100 text-indigo-700 dark:bg-indigo-900/50 dark:text-indigo-300">
                <User className="size-4" />
              </div>
              <div>
                <p className="text-xs font-semibold text-slate-900 dark:text-white">Team member</p>
                <p className="text-[11px] text-slate-500 dark:text-neutral-400">Assign to a workspace member</p>
              </div>
            </button>

            <button
              type="button"
              onClick={() => setExecutionType('agent')}
              className={`flex items-center gap-3 rounded-xl border p-3 text-left transition-all ${
                executionType === 'agent'
                  ? 'border-purple-500 bg-purple-50/60 ring-2 ring-purple-500/20 dark:border-purple-400 dark:bg-purple-950/20'
                  : 'border-slate-200 bg-white hover:bg-slate-50 dark:border-white/10 dark:bg-transparent dark:hover:bg-white/5'
              }`}
            >
              <div className="grid size-9 shrink-0 place-items-center rounded-lg bg-purple-100 text-purple-700 dark:bg-purple-900/50 dark:text-purple-300">
                <Bot className="size-4" />
              </div>
              <div>
                <p className="text-xs font-semibold text-purple-900 dark:text-purple-300 flex items-center gap-1">
                  AI assistance <Sparkles className="size-3 text-purple-500" />
                </p>
                <p className="text-[11px] text-slate-500 dark:text-neutral-400">Mark for AI assistance</p>
              </div>
            </button>
          </div>
          {executionType === 'agent' && githubRepositories.length > 0 && (
            <div className="mt-3">
              <label htmlFor="agent-repo-select" className="block text-[11px] font-medium text-slate-600 dark:text-neutral-300 mb-1">
                Target GitHub Repository (Optional)
              </label>
              <select
                id="agent-repo-select"
                value={githubRepoId ?? ''}
                onChange={(e) => setGithubRepoId(e.target.value ? Number(e.target.value) : null)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs text-slate-900 focus:border-purple-500 focus:outline-none dark:border-white/15 dark:bg-[#141418] dark:text-white"
              >
                <option value="">-- Choose when running GitHub Agent --</option>
                {githubRepositories.map((repo) => (
                  <option key={repo.repository_id} value={repo.repository_id}>
                    {repo.full_name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {/* 2. Prerequisite Dependency Selector (Blocked By) */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <label htmlFor="prerequisite-select" className="text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-neutral-300">
              Prerequisite Task (Must Complete First)
            </label>
            {selectedBlockedBy && (
              <button
                type="button"
                onClick={() => void saveDependency(null)}
                className="inline-flex items-center gap-1 text-[11px] text-red-600 hover:text-red-700 dark:text-red-400"
              >
                <Unlink className="size-3" /> Remove dependency
              </button>
            )}
          </div>

          <select
            id="prerequisite-select"
            value={selectedBlockedBy}
            onChange={(e) => setSelectedBlockedBy(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-xs text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20 dark:border-white/15 dark:bg-[#141418] dark:text-white"
          >
            <option value="">-- No Dependency (Independent Task) --</option>
            {eligiblePrerequisites.map((t) => (
              <option key={t.id} value={t.id}>
                [{taskBoardStatusLabels[getTaskBoardStatus(t.status)]}] {t.title.slice(0, 65)}{t.title.length > 65 ? '...' : ''}
              </option>
            ))}
          </select>

          {/* Circular Dependency Warning */}
          {isCircular && (
            <div className="mt-2.5 flex items-center gap-2 rounded-lg border border-red-200 bg-red-50 p-2.5 text-xs text-red-700 dark:border-red-500/30 dark:bg-red-950/20 dark:text-red-300">
              <AlertTriangle className="size-4 shrink-0 text-red-500" />
              <span>
                <strong>Circular Dependency Detected!</strong> This task cannot depend on a task that already depends on it.
              </span>
            </div>
          )}

          {/* Status of prerequisite task */}
          {currentBlockingTask && !isCircular && (
            <div className="mt-2.5 rounded-lg border border-slate-200 bg-slate-50/80 p-3 text-xs dark:border-white/10 dark:bg-white/[0.03]">
              <div className="flex items-center justify-between">
                <span className="text-slate-500 dark:text-neutral-400">Prerequisite State:</span>
                <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium ${
                  currentBlockingTask.status === 'done'
                    ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-300'
                    : 'bg-amber-100 text-amber-800 dark:bg-amber-500/20 dark:text-amber-300'
                }`}>
                  {currentBlockingTask.status === 'done' ? (
                    <><CheckCircle2 className="size-3" /> Completed</>
                  ) : (
                    <><Clock className="size-3" /> Incomplete (blocking this task)</>
                  )}
                </span>
              </div>
              <p className="mt-1 font-medium text-slate-800 dark:text-neutral-200 truncate">
                "{currentBlockingTask.title}"
              </p>
              {currentBlockingTask.status === 'done' && task.status === 'blocked' && onStatusChange && (
                <button
                  type="button"
                  onClick={() => onStatusChange('todo')}
                  className="mt-2 inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-600 hover:text-emerald-700 dark:text-emerald-400"
                >
                  Prerequisite is done! Click to Unblock task ➔ Move to To Do
                </button>
              )}
            </div>
          )}
        </div>

        {/* 3. Downstream Dependent Tasks (What depends on this task) */}
        {downstreamTasks.length > 0 && (
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-700 dark:text-neutral-300 mb-2">
              Downstream Dependents ({downstreamTasks.length})
            </p>
            <div className="space-y-1.5">
              {downstreamTasks.map((dep) => (
                <div
                  key={dep.id}
                  className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs dark:border-white/10 dark:bg-[#141418]"
                >
                  <span className="truncate text-slate-700 dark:text-neutral-300">{dep.title}</span>
                  <span className="shrink-0 text-[10px] font-mono uppercase text-slate-400 dark:text-neutral-500">
                    Waiting for this
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {error && <p role="alert" className="mt-4 text-sm text-red-700 dark:text-red-300">{error}</p>}

      {/* Footer actions */}
      <div className="mt-8 flex items-center justify-end gap-3 border-t border-slate-100 pt-4 dark:border-white/10">
        <Button variant="outline" size="sm" onClick={onDone} disabled={isSaving}>
          Cancel
        </Button>
        <Button
          size="sm"
          onClick={() => void saveDependency(selectedBlockedBy || null)}
          disabled={isSaving || isCircular}
          className="bg-indigo-600 text-white hover:bg-indigo-700 dark:bg-white dark:text-black dark:hover:bg-neutral-200"
        >
          {isSaving ? 'Saving...' : 'Apply Dependency'}
        </Button>
      </div>
    </>
  );
}
