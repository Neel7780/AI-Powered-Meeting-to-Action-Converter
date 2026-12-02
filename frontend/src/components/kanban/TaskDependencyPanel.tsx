import { useState, useMemo } from 'react';
import type { KanbanTaskItem } from './KanbanCard';
import {
  Unlink,
  AlertTriangle,
  CheckCircle2,
  Clock,
} from 'lucide-react';
import { getTaskBoardStatus, taskBoardStatusLabels, type TaskBoardStatus } from '@/lib/taskBoardStatus';
import { Button } from '@/components/ui/button';

export interface TaskDependencyPanelProps {
  onDone: () => void;
  task: KanbanTaskItem;
  allTasks: KanbanTaskItem[];
  onUpdateDependency: (taskId: string, blockedById: string | null) => Promise<void> | void;
  onStatusChange?: (newStatus: TaskBoardStatus) => Promise<void> | void;
}

export function TaskDependencyPanel({ onDone, task, allTasks, onUpdateDependency, onStatusChange }: TaskDependencyPanelProps) {
  const [selectedBlockedBy, setSelectedBlockedBy] = useState<string>(task.blocked_by || '');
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
      await onUpdateDependency(task.id, blockedBy);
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
