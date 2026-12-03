import { requestApi } from '@/lib/api';
import { supabase } from '@/lib/supabase';

export interface TaskSubmission {
  id: string;
  submitter_name: string;
  submitted_at: string;
  link_url: string | null;
  attachments: { id: string; name: string; size_bytes: number }[];
}

export interface SubmissionPage {
  can_submit: boolean;
  can_review: boolean;
  items: TaskSubmission[];
  has_more: boolean;
  my_submission: TaskSubmission | null;
  marked_done: boolean;
  done_without_files: string[];
}

export interface TaskWorkSummary {
  task_id: string;
  submitted_by_me: boolean;
  review_count: number;
  latest_at: string;
}

export const MAX_SUBMISSION_FILES = 5;
export const MAX_SUBMISSION_FILE_BYTES = 25 * 1024 * 1024;
export const MAX_SUBMISSION_TOTAL_BYTES = 50 * 1024 * 1024;

function submissionPath(workspaceId: string, taskId: string) {
  return `/api/workspaces/${workspaceId}/tasks/${taskId}/submissions`;
}

export function getTaskSubmissions(workspaceId: string, taskId: string, offset = 0) {
  return requestApi<SubmissionPage>(`${submissionPath(workspaceId, taskId)}?offset=${offset}`);
}

export async function getTaskWorkSummary(workspaceId: string) {
  const items: TaskWorkSummary[] = [];
  const batchSize = 500;
  for (let offset = 0; ; offset += batchSize) {
    const { data, error } = await supabase.rpc('get_task_work_summary', { p_workspace_id: workspaceId })
      .order('task_id')
      .range(offset, offset + batchSize - 1);
    if (error) throw error;
    items.push(...(data as TaskWorkSummary[]));
    if (data.length < batchSize) return items;
  }
}

export function setTaskWorkDone(workspaceId: string, taskId: string, done: boolean) {
  return requestApi<void>(`${submissionPath(workspaceId, taskId)}/mark-done`, {
    method: 'PUT', body: JSON.stringify({ done }),
  });
}

export async function submitTaskWork(
  workspaceId: string, taskId: string, id: string, link: string, files: File[],
  replaces: string | null, retainAttachmentIds: string[],
  onProgress: (message: string) => void,
) {
  const path = submissionPath(workspaceId, taskId);
  const prepared = await requestApi<{ submitted: boolean; uploads: { index: number; path: string; token: string }[] }>(
    path, {
      method: 'POST',
      body: JSON.stringify({
        id, link: link || null, replaces_submission_id: replaces, retain_attachment_ids: retainAttachmentIds,
        files: files.map((file) => ({ name: file.name, size_bytes: file.size })),
      }),
    },
  );
  if (prepared.submitted) return;
  const bucket = supabase.storage.from('task-submissions');
  for (const [index, upload] of prepared.uploads.entries()) {
    onProgress(`Uploading file ${index + 1} of ${prepared.uploads.length}…`);
    const file = files[upload.index];
    const { error } = await bucket.uploadToSignedUrl(upload.path, upload.token, file);
    if (error) throw new Error(`Could not upload “${file.name}”. Retry to continue.`);
  }
  onProgress('Submitting work…');
  await requestApi<void>(`${path}/${id}`, { method: 'PATCH' });
}

export function getTaskSubmissionDownload(workspaceId: string, taskId: string, submissionId: string, attachmentId: string) {
  return requestApi<{ url: string }>(
    `${submissionPath(workspaceId, taskId)}/${submissionId}/files/${attachmentId}`,
  );
}
