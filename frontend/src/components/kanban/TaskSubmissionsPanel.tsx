import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ArrowUpRight, CheckCircle2, Download, File, Inbox, Link2, LoaderCircle, Upload, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import {
  getTaskSubmissionDownload,
  getTaskSubmissions,
  MAX_SUBMISSION_FILES,
  MAX_SUBMISSION_FILE_BYTES,
  MAX_SUBMISSION_TOTAL_BYTES,
  setTaskWorkDone,
  submitTaskWork,
  type SubmissionPage,
  type TaskSubmission,
} from '@/services/taskSubmissionsApi';

const fieldClass = 'min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:border-white/15 dark:bg-[#18181d] dark:text-white dark:placeholder:text-neutral-500';

function formatFileSize(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / (1024 * 1024)).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;
}

function validateSubmission(link: string, files: File[], retained: TaskSubmission['attachments']) {
  if (!link && !files.length && !retained.length) return 'Add a link or select at least one file.';
  if (link) {
    try {
      const url = new URL(link);
      if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.href.length > 2048) {
        return 'Enter a valid HTTP or HTTPS link without embedded credentials.';
      }
    } catch {
      return 'Enter a valid HTTP or HTTPS link.';
    }
  }
  if (files.length + retained.length > MAX_SUBMISSION_FILES) return 'Select up to 5 files per submission.';
  if (files.some((file) => !file.size || file.size > MAX_SUBMISSION_FILE_BYTES)) {
    return 'Each file must be non-empty and no larger than 25 MB.';
  }
  const keptBytes = retained.reduce((size, file) => size + file.size_bytes, 0);
  if (files.reduce((size, file) => size + file.size, keptBytes) > MAX_SUBMISSION_TOTAL_BYTES) {
    return 'Attachments must total 50 MB or less.';
  }
  return '';
}

export function TaskSubmissionsPanel({ workspaceId, taskId, active, onChange, onMarkTaskDone, completingTask }: {
  workspaceId: string;
  taskId: string;
  active: boolean;
  onChange: () => Promise<void>;
  onMarkTaskDone?: () => Promise<void>;
  completingTask: boolean;
}) {
  const [page, setPage] = useState<SubmissionPage>();
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [link, setLink] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [retained, setRetained] = useState<TaskSubmission['attachments']>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [formError, setFormError] = useState('');
  const [progress, setProgress] = useState('');
  const [saved, setSaved] = useState(false);
  const [downloading, setDownloading] = useState('');
  const retryId = useRef<string | null>(null);
  const linkId = useId();
  const picker = useRef<HTMLInputElement>(null);
  const [downloadError, setDownloadError] = useState('');
  const [pendingMark, setPendingMark] = useState<boolean | null>(null);
  const [markError, setMarkError] = useState('');
  const ownSubmission = page?.my_submission;

  const load = useCallback(async (offset = 0) => {
    setLoading(true);
    setListError('');
    try {
      const next = await getTaskSubmissions(workspaceId, taskId, offset);
      setPage((previous) => offset && previous ? { ...next, items: [...previous.items, ...next.items] } : next);
    } catch (err) {
      setListError(err instanceof Error ? err.message : 'Could not load submissions.');
    } finally {
      setLoading(false);
    }
  }, [workspaceId, taskId]);

  useEffect(() => { if (active) void load(); }, [active, load]);

  function editFiles(next: File[]) {
    setFiles(next);
    setFormError('');
    setSaved(false);
    retryId.current = null;
  }

  function editSubmission(item: TaskSubmission) {
    editFiles([]);
    setLink(item.link_url ?? '');
    setRetained(item.attachments);
    setEditing(item.id);
  }

  async function toggleDone(done: boolean) {
    setMarkError('');
    setPendingMark(done);
    try {
      await setTaskWorkDone(workspaceId, taskId, done);
      await Promise.all([load(), onChange()]);
    } catch (err) {
      setMarkError(err instanceof Error ? err.message : 'Could not update the work status.');
    } finally {
      setPendingMark(null);
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const url = link.trim();
    setSaved(false);
    const error = validateSubmission(url, files, retained);
    setFormError(error);
    if (error || progress) return;
    setProgress('Preparing submission…');
    retryId.current ??= crypto.randomUUID();
    try {
      await submitTaskWork(
        workspaceId, taskId, retryId.current, url, files, editing, retained.map((file) => file.id), setProgress,
      );
      retryId.current = null;
      setLink('');
      setFiles([]);
      setRetained([]);
      setEditing(null);
      await Promise.all([load(), onChange()]);
      setSaved(true);
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not submit the work.');
    } finally {
      setProgress('');
    }
  }

  async function download(submissionId: string, attachmentId: string) {
    setDownloadError('');
    setDownloading(attachmentId);
    try {
      const { url } = await getTaskSubmissionDownload(workspaceId, taskId, submissionId, attachmentId);
      window.location.assign(url);
    } catch (err) {
      setDownloadError(err instanceof Error ? err.message : 'Could not download the file.');
    } finally {
      setDownloading('');
    }
  }

  if (loading && !page) return <p role="status" className="flex items-center gap-2 py-8 text-sm text-slate-600 dark:text-neutral-300">
    <LoaderCircle className="size-4 animate-spin" /> Loading submissions…
  </p>;

  return (
    <div className="space-y-6">
      {listError && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-red-50 p-3 dark:bg-red-950/40">
          <p role="alert" className="text-sm text-red-800 dark:text-red-200">{listError}</p>
          <Button size="sm" onClick={() => void load()}>Retry</Button>
        </div>
      )}

      {page?.can_submit && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 p-4 dark:border-white/10">
          <div>
            <label className="inline-flex cursor-pointer items-center gap-2 text-sm font-semibold">
              <input type="checkbox" role="switch" checked={pendingMark ?? page.marked_done} disabled={pendingMark !== null}
                onChange={(event) => void toggleDone(event.target.checked)}
                className="size-4 accent-emerald-600" />
              Mark as done
            </label>
            <p className="mt-1 text-xs text-slate-600 dark:text-neutral-300">Mark your work ready for review without a file or link.</p>
            {markError && <p role="alert" className="mt-2 text-xs text-red-700 dark:text-red-300">{markError}</p>}
          </div>
          {ownSubmission && !editing && (
            <Button type="button" className="bg-indigo-700 text-white hover:bg-indigo-800 dark:bg-indigo-300 dark:text-slate-950 dark:hover:bg-indigo-200"
              onClick={() => editSubmission(ownSubmission)}>Modify submission</Button>
          )}
        </div>
      )}

      {page?.can_submit && (!ownSubmission || editing) && (
        <form onSubmit={submit} className="space-y-4 rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-white/10 dark:bg-white/[0.04]">
          <div>
            <h3 className="font-semibold">{editing ? 'Modify submission' : 'Submit work'}</h3>
            <p className="mt-1 text-sm text-slate-600 dark:text-neutral-300">Attach files, add a link, or both. Your manager will receive an email.</p>
          </div>

          <fieldset disabled={Boolean(progress)} className="space-y-3">
            <div>
              <label htmlFor={linkId} className="mb-1.5 block text-sm font-medium">Work link</label>
              <input id={linkId} type="url" value={link} placeholder="https://…" className={fieldClass}
                maxLength={2048} onChange={(event) => {
                  setLink(event.target.value);
                  setFormError('');
                  setSaved(false);
                  retryId.current = null;
                }} />
            </div>

            <input ref={picker} type="file" multiple hidden onChange={(event) => {
              if (event.target.files?.length) editFiles([...files, ...event.target.files]);
              event.target.value = '';
            }} />
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <button type="button" onClick={() => picker.current?.click()}
                className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-300 px-3 text-sm font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:border-white/15 dark:text-neutral-200 dark:hover:bg-white/10">
                <Upload aria-hidden="true" className="size-4" /> Add files
              </button>
              <p className="text-xs text-slate-600 dark:text-neutral-400">Up to 5 files, 25 MB each and 50 MB total</p>
            </div>
            {(files.length > 0 || retained.length > 0) && (
              <ul className="space-y-1.5">
                {retained.map((file) => (
                  <li key={file.id} className="flex items-center gap-2 rounded-lg bg-white px-3 py-1.5 dark:bg-black/20">
                    <File aria-hidden="true" className="size-4 shrink-0 text-slate-500 dark:text-neutral-400" />
                    <span className="min-w-0 flex-1 break-words text-sm">{file.name}</span>
                    <span className="shrink-0 text-xs text-slate-600 dark:text-neutral-400">{formatFileSize(file.size_bytes)}</span>
                    <button type="button" aria-label={`Remove ${file.name}`} onClick={() => {
                      setRetained((previous) => previous.filter((item) => item.id !== file.id));
                      setFormError('');
                      retryId.current = null;
                    }}
                      className="grid size-8 shrink-0 place-items-center rounded-md text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-white/10">
                      <X aria-hidden="true" className="size-4" />
                    </button>
                  </li>
                ))}
                {files.map((file, index) => (
                  <li key={`${file.name}-${index}`} className="flex items-center gap-2 rounded-lg bg-white px-3 py-1.5 dark:bg-black/20">
                    <File aria-hidden="true" className="size-4 shrink-0 text-slate-500 dark:text-neutral-400" />
                    <span className="min-w-0 flex-1 break-words text-sm">{file.name}</span>
                    <span className="shrink-0 text-xs text-slate-600 dark:text-neutral-400">{formatFileSize(file.size)}</span>
                    <button type="button" aria-label={`Remove ${file.name}`} onClick={() => editFiles(files.filter((_, item) => item !== index))}
                      className="grid size-8 shrink-0 place-items-center rounded-md text-slate-600 hover:bg-slate-100 dark:text-neutral-300 dark:hover:bg-white/10">
                      <X aria-hidden="true" className="size-4" />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </fieldset>

          {formError && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{formError}</p>}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="submit" disabled={Boolean(progress)} className="bg-indigo-700 text-white hover:bg-indigo-800 dark:bg-indigo-300 dark:text-slate-950 dark:hover:bg-indigo-200">
              {progress && <LoaderCircle aria-hidden="true" className="size-4 animate-spin" />} {editing ? 'Save changes' : 'Submit work'}
            </Button>
            {editing && <Button type="button" variant="outline" disabled={Boolean(progress)} onClick={() => {
              setEditing(null);
              editFiles([]);
              setRetained([]);
              setLink('');
            }}>Cancel</Button>}
            {progress && <p role="status" className="text-sm text-slate-600 dark:text-neutral-300">{progress}</p>}
          </div>
        </form>
      )}

      {saved && !progress && <p role="status" className="flex items-center gap-1.5 text-sm text-emerald-700 dark:text-emerald-300">
        <CheckCircle2 aria-hidden="true" className="size-4" /> Work saved
      </p>}

      {page && (page.can_submit || page.can_review || page.items.length > 0) && (
        <section>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <h3 className="text-sm font-semibold">{page.can_review ? 'Submitted work' : 'Your submissions'}</h3>
            {page.can_review && onMarkTaskDone && (page.items.length > 0 || page.done_without_files.length > 0) && (
              <Button type="button" size="sm" disabled={completingTask} onClick={() => void onMarkTaskDone()}
                className="bg-emerald-700 text-white hover:bg-emerald-800 dark:bg-emerald-300 dark:text-emerald-950 dark:hover:bg-emerald-200">
                {completingTask ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <CheckCircle2 aria-hidden="true" />}
                Mark as done
              </Button>
            )}
          </div>
          {downloadError && <p role="alert" className="mb-3 text-sm text-red-700 dark:text-red-300">{downloadError}</p>}
          {page.items.length === 0 && page.done_without_files.length === 0 ? (
            <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-slate-300 py-8 text-slate-600 dark:border-white/15 dark:text-neutral-300">
              <Inbox aria-hidden="true" className="size-5" />
              <p className="text-sm font-medium">No submissions</p>
            </div>
          ) : (
            <ul className="space-y-3">
              {page.items.map((item) => (
                <li key={item.id} className="space-y-3 rounded-xl border border-slate-200 p-3.5 dark:border-white/10">
                  <div className="flex flex-wrap justify-between gap-x-4 gap-y-1">
                    <p className="min-w-0 break-words text-sm font-semibold">{item.submitter_name}</p>
                    <time dateTime={item.submitted_at} className="text-xs text-slate-600 dark:text-neutral-400">
                      {new Date(item.submitted_at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
                    </time>
                  </div>
                  {item.link_url && (
                    <a href={item.link_url} target="_blank" rel="noopener noreferrer"
                      className="flex min-h-9 items-center gap-2 break-all text-sm font-medium text-indigo-700 hover:underline dark:text-indigo-300">
                      <Link2 aria-hidden="true" className="size-4 shrink-0" />
                      <span>{item.link_url}</span><ArrowUpRight aria-hidden="true" className="size-3.5 shrink-0" />
                    </a>
                  )}
                  {item.attachments.map((attachment) => (
                    <button key={attachment.id} type="button" disabled={Boolean(downloading)}
                      onClick={() => void download(item.id, attachment.id)} aria-label={`Download ${attachment.name}`}
                      className="flex min-h-10 w-full items-center gap-2 rounded-lg bg-slate-100 px-3 py-2 text-left text-sm hover:bg-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500 dark:bg-white/[0.06] dark:hover:bg-white/10">
                      <File aria-hidden="true" className="size-4 shrink-0" />
                      <span className="min-w-0 flex-1 break-words">{attachment.name}</span>
                      <span className="shrink-0 text-xs text-slate-600 dark:text-neutral-400">{formatFileSize(attachment.size_bytes)}</span>
                      {downloading === attachment.id ? <LoaderCircle className="size-4 shrink-0 animate-spin" /> : <Download className="size-4 shrink-0" />}
                    </button>
                  ))}
                </li>
              ))}
            </ul>
          )}
          {page.done_without_files.length > 0 && (
            <ul className="mt-3 space-y-3">
              {page.done_without_files.map((name, index) => (
                <li key={`${name}-${index}`} className="rounded-xl border border-slate-200 p-3.5 dark:border-white/10">
                  <p className="text-sm font-semibold">{name}</p>
                  <p className="mt-1 text-xs text-slate-600 dark:text-neutral-300">Marked done · No files or links</p>
                </li>
              ))}
            </ul>
          )}
          {page.has_more && <Button size="sm" className="mt-3" disabled={loading} onClick={() => void load(page.items.length)}>Load more</Button>}
        </section>
      )}
      {page && !page.can_submit && !page.can_review && page.items.length === 0 && (
        <p className="text-sm text-slate-600 dark:text-neutral-300">Task assignees can submit their work here.</p>
      )}
    </div>
  );
}
