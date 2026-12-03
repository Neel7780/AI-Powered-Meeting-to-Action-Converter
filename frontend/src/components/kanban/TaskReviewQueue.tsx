import { Inbox } from 'lucide-react';
import { isTaskAwaitingReview } from '@/lib/taskBoardStatus';
import type { TaskWorkSummary } from '@/services/taskSubmissionsApi';
import { KanbanCard, type KanbanTaskItem } from './KanbanCard';

export function TaskReviewQueue({ tasks, work, onOpen }: {
  tasks: KanbanTaskItem[];
  work: Record<string, TaskWorkSummary>;
  onOpen: (task: KanbanTaskItem) => void;
}) {
  const ready = tasks.filter((task) => isTaskAwaitingReview(task.status, work[task.id]?.review_count))
    .sort((first, second) => Date.parse(work[second.id].latest_at) - Date.parse(work[first.id].latest_at));
  if (!ready.length) return null;

  return (
    <section aria-label="Submitted for review" className="mb-5 border-b border-slate-200 pb-5 dark:border-white/15">
      <div className="mb-3 flex items-center gap-2">
        <Inbox aria-hidden="true" className="size-4 text-emerald-700 dark:text-emerald-300" />
        <h2 className="text-sm font-semibold text-slate-900 dark:text-white">Submitted for review</h2>
        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-xs font-medium text-emerald-800 dark:bg-emerald-400/15 dark:text-emerald-200">{ready.length}</span>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {ready.map((task) => (
          <KanbanCard key={task.id} task={task} canMove={false} isUpdating={false} submitted onOpenDetails={onOpen} />
        ))}
      </div>
    </section>
  );
}
