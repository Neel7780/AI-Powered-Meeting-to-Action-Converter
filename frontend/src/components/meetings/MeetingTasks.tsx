import { useState } from 'react';
import { getTaskBoardStatus, isTaskAwaitingReview, taskBoardStatuses, taskBoardStatusLabels } from '@/lib/taskBoardStatus';
import { Plus } from 'lucide-react';
import { KanbanColumn } from '../kanban/KanbanColumn';
import { TaskReviewQueue } from '../kanban/TaskReviewQueue';
import { useTaskWorkSummary } from '@/hooks/useTaskWorkSummary';
import { WorkflowChainsView } from '../kanban/WorkflowChainsView';
import { TaskDetailsDialog, type TaskDetailsSection } from '../kanban/TaskDetailsDialog';
import type { KanbanTaskItem, TaskStatus } from '../kanban/KanbanCard';
import { Button } from '../ui/button';
import { reviewApi } from '../../services/reviewApi';

export function MeetingTasks({
  tasks,
  canMoveTask: canMoveAssignedTask,
  onRefresh,
  onAssignTask,
  initialSubmissionTaskId,
}: {
  tasks: KanbanTaskItem[];
  canMoveTask: (task: KanbanTaskItem) => boolean;
  onRefresh: () => Promise<void>;
  onAssignTask?: () => void;
  initialSubmissionTaskId?: string;
}) {
  const canMoveTask = (task: KanbanTaskItem) => task.execution_type !== 'agent' && canMoveAssignedTask(task);
  const [view, setView] = useState<'board' | 'chains'>('board');
  const [query, setQuery] = useState('');
  const [details, setDetails] = useState<{ taskId: string; section: TaskDetailsSection } | undefined>(
    initialSubmissionTaskId ? { taskId: initialSubmissionTaskId, section: 'submissions' } : undefined,
  );
  const [updating, setUpdating] = useState(new Set<string>());
  const [error, setError] = useState('');
  const selected = tasks.find((task) => task.id === details?.taskId);
  const { work, refresh: refreshWork } = useTaskWorkSummary(tasks[0]?.workspace_id);
  const search = query.trim().toLocaleLowerCase();
  const visibleTasks = tasks.filter((task) => (
    [task.title, task.description, task.source_excerpt]
      .some((text) => text?.toLocaleLowerCase().includes(search))
  ));

  const saveTaskStatus = async (id: string, status: TaskStatus) => {
    const task = tasks.find((item) => item.id === id);
    if (!task || !canMoveTask(task) || task.status === status || updating.has(id)) return;
    setUpdating((previous) => new Set(previous).add(id));
    setError('');
    try {
      await reviewApi.updateTaskStatus(task.workspace_id, id, status);
      await onRefresh();
    } finally {
      setUpdating((previous) => new Set([...previous].filter((key) => key !== id)));
    }
  };

  const updateStatus = async (id: string, status: TaskStatus) => {
    try {
      await saveTaskStatus(id, status);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not move the task.');
    }
  };

  if (!tasks.length) return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-neutral-400">No confirmed tasks for this meeting yet.</p>
        {onAssignTask && (
          <Button size="sm" onClick={onAssignTask} className="bg-indigo-600 hover:bg-indigo-500 text-white">
            <Plus className="size-4" /> Assign task
          </Button>
        )}
      </div>
    </div>
  );
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant={view === 'board' ? 'secondary' : 'ghost'} aria-pressed={view === 'board'} onClick={() => setView('board')}>Board</Button>
          <Button size="sm" variant={view === 'chains' ? 'secondary' : 'ghost'} aria-pressed={view === 'chains'} onClick={() => setView('chains')}>Dependencies</Button>
          {view === 'board' && (
            <input type="search" aria-label="Search meeting tasks" placeholder="Search tasks" className="field max-w-64 text-sm"
              value={query} onChange={(event) => setQuery(event.target.value)} />
          )}
        </div>
        {onAssignTask && (
          <Button size="sm" onClick={onAssignTask} className="bg-indigo-600 hover:bg-indigo-500 text-white">
            <Plus className="size-4" /> Assign task
          </Button>
        )}
      </div>
      {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
      {view === 'board' && !visibleTasks.length && <p className="text-sm text-neutral-400">No matching tasks.</p>}
      {view === 'board' ? (
        <>
          <TaskReviewQueue tasks={visibleTasks} work={work}
            onOpen={(task) => setDetails({ taskId: task.id, section: 'submissions' })} />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {taskBoardStatuses.map((status) => <KanbanColumn key={status} status={status} title={taskBoardStatusLabels[status]}
              tasks={visibleTasks.filter((task) => (
                getTaskBoardStatus(task.status) === status && !isTaskAwaitingReview(task.status, work[task.id]?.review_count)
              ))}
              isSubmitted={(task) => Boolean(work[task.id]?.submitted_by_me)}
              canMoveTask={canMoveTask} onDropTask={updateStatus} updatingTaskIds={updating}
              onOpenDetails={(task) => setDetails({ taskId: task.id, section: 'overview' })} />)}
          </div>
        </>
      ) : <WorkflowChainsView tasks={tasks} canMoveTask={canMoveTask} onStatusChange={updateStatus}
        onOpenDependencyModal={(task) => setDetails({ taskId: task.id, section: 'chains' })} />}
      {details && selected && (
        <TaskDetailsDialog
          key={selected.id}
          task={selected}
          allTasks={tasks}
          initialSection={details.section}
          onClose={() => setDetails(undefined)}
          isUpdating={updating.has(selected.id)}
          onStatusChange={canMoveTask(selected) ? saveTaskStatus : undefined}
          onUpdateDependency={async (id, prerequisite) => {
            await reviewApi.updateTaskDependency(selected.workspace_id, id, prerequisite);
            await onRefresh();
          }}
          onPrerequisiteLinked={() => { void onRefresh(); }}
          onSubmissionsChanged={refreshWork}
        />
      )}
    </div>
  );
}
