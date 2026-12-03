export const taskBoardStatusLabels = {
  todo: 'To Do',
  blocked: 'Blocked',
  done: 'Done',
} as const;

export type TaskBoardStatus = keyof typeof taskBoardStatusLabels;
export type TaskStatus = TaskBoardStatus | 'in_progress';

export const taskBoardStatuses = Object.keys(taskBoardStatusLabels) as TaskBoardStatus[];

export function getTaskBoardStatus(status: TaskStatus): TaskBoardStatus {
  return status === 'in_progress' ? 'todo' : status;
}

export function isTaskAwaitingReview(status: TaskStatus, reviewCount = 0) {
  return status !== 'done' && reviewCount > 0;
}
