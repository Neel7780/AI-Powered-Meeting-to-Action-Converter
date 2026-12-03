import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, Bot, GitPullRequest, LoaderCircle, Send } from 'lucide-react';
import ChatReply from './ChatReply';
import { Button } from '@/components/ui/button';
import { agentStateLabel, agentTasksApi, type AgentAction, type AgentTask, type AgentThread } from '@/services/agentTasksApi';
import { reviewApi } from '@/services/reviewApi';
import type { WorkspaceMember } from '@/types/review';

interface Props {
  workspaceId: string;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
}

function taskState(task: AgentTask) {
  if (task.recovery_only) return 'Needs reassignment';
  if (task.status === 'done') return 'Done';
  if (task.status === 'blocked') return 'Blocked';
  return agentStateLabel(task.agent_state);
}

export default function AgentTasks({ workspaceId, selectedId, onSelect }: Props) {
  const [tasks, setTasks] = useState<AgentTask[]>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    agentTasksApi.list(workspaceId, controller.signal).then(setTasks, (err: Error) => {
      if (!controller.signal.aborted) setError(err.message);
    });
    return () => controller.abort();
  }, [workspaceId, revision]);

  const updateTask = useCallback((thread: AgentThread) => {
    setTasks((current) => current?.map((task) => task.id === thread.id ? thread : task));
  }, []);

  const groups = [
    { title: 'Delegated to AI', tasks: tasks?.filter((task) => task.execution_type === 'agent' && !task.recovery_only) },
    { title: 'Needs recovery', tasks: tasks?.filter((task) => task.recovery_only) },
    { title: 'Assigned to me', tasks: tasks?.filter((task) => task.execution_type === 'human') },
  ];

  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto md:grid-cols-[17rem_minmax(0,1fr)] md:overflow-hidden">
      <aside className="space-y-4 border-b border-slate-200 p-4 md:overflow-y-auto md:border-b-0 md:border-r dark:border-white/10" aria-label="Task list">
        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-300">{error} <button type="button" className="underline" onClick={() => { setError(''); setRevision((value) => value + 1); }}>Retry</button></p>}
        {!tasks && !error && <p className="text-sm text-slate-500 dark:text-neutral-400">Loading tasks…</p>}
        {tasks?.length === 0 && <p className="text-sm text-slate-600 dark:text-neutral-400">Tasks from AI-enabled meetings appear here when you delegate them to the agent or they’re assigned to you.</p>}
        {groups.map((group) => group.tasks?.length ? (
          <section key={group.title}>
            <h2 className="mb-2 text-xs font-semibold text-slate-600 dark:text-neutral-400">{group.title}</h2>
            <ul className="space-y-1">
              {group.tasks.map((task) => (
                <li key={task.id}>
                  <button type="button" aria-current={selectedId === task.id ? 'true' : undefined}
                    className={`w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-indigo-500/10 ${selectedId === task.id ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-200' : ''}`}
                    onClick={() => onSelect(task.id)}>
                    <span className="line-clamp-2 font-medium">{task.title}</span>
                    <span className="mt-0.5 block text-xs text-slate-600 dark:text-neutral-400">{taskState(task)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ) : null)}
      </aside>
      {selectedId ? (
        <TaskConversation key={selectedId} workspaceId={workspaceId} taskId={selectedId}
          onChange={updateTask}
          onRemove={() => { onSelect(null); setRevision((value) => value + 1); }} />
      ) : (
        <div className="grid min-h-56 place-items-center p-6 text-center text-sm text-slate-600 dark:text-neutral-400">
          <div>
            <Bot className="mx-auto mb-2 size-8 text-indigo-500" aria-hidden />
            Select a task to work with the AI Agent.
          </div>
        </div>
      )}
    </div>
  );
}

function TaskConversation({ workspaceId, taskId, onChange, onRemove }: {
  workspaceId: string;
  taskId: string;
  onChange: (thread: AgentThread) => void;
  onRemove: () => void;
}) {
  const [thread, setThread] = useState<AgentThread>();
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [pending, setPending] = useState<'send' | 'confirm' | 'manage'>();
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState<'edit' | 'reassign' | 'delete'>();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [assignee, setAssignee] = useState('');
  const [members, setMembers] = useState<WorkspaceMember[]>();
  const queued = thread?.agent_state === 'queued';
  const running = thread?.agent_state === 'running';
  const conversation = useRef<HTMLDivElement>(null);
  const messageCount = thread?.messages.length;

  useEffect(() => {
    if (conversation.current) conversation.current.scrollTop = conversation.current.scrollHeight;
  }, [messageCount]);

  useEffect(() => {
    const controller = new AbortController();
    agentTasksApi.thread(workspaceId, taskId, controller.signal).then((result) => {
      if (!controller.signal.aborted) { setThread(result); onChange(result); }
    }, (err: Error) => {
      if (!controller.signal.aborted) setError(err.message);
    });
    return () => controller.abort();
  }, [workspaceId, taskId, revision, onChange]);

  useEffect(() => {
    if ((!running && !queued) || pending) return;
    const controller = new AbortController();
    const timer = window.setInterval(() => {
      agentTasksApi.thread(workspaceId, taskId, controller.signal).then((result) => {
        if (!controller.signal.aborted) { setThread(result); onChange(result); }
      }, () => {});
    }, 3000);
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [workspaceId, taskId, running, queued, pending, onChange]);

  useEffect(() => {
    if (editing !== 'reassign' || members) return;
    let active = true;
    reviewApi.fetchWorkspaceMembers(workspaceId).then((result) => {
      if (active) setMembers(result);
    }, (err: Error) => {
      if (active) setError(err.message);
    });
    return () => { active = false; };
  }, [workspaceId, editing, members]);

  function updateThread(value: AgentThread) {
    setThread(value);
    onChange(value);
  }

  async function respond(event?: FormEvent, start = false) {
    event?.preventDefault();
    const request = start ? 'Work on this task. Produce the requested deliverable or ask me for the details you need.' : message.trim();
    if (!request || pending || running) return;
    setPending('send');
    setError('');
    try {
      updateThread(await agentTasksApi.send(workspaceId, taskId, request));
      if (!start) setMessage((current) => current === message ? '' : current);
    } catch (err) {
      setError((err as Error).message);
      setRevision((value) => value + 1);
    } finally {
      setPending(undefined);
    }
  }

  async function publishDraft(draftId: string) {
    setPending('confirm');
    setError('');
    try {
      updateThread(await agentTasksApi.confirm(workspaceId, taskId, draftId));
    } catch (err) {
      setError((err as Error).message);
      setRevision((value) => value + 1);
    } finally {
      setPending(undefined);
    }
  }

  async function manage(action: AgentAction) {
    setPending('manage');
    setError('');
    try {
      await agentTasksApi.manage(workspaceId, taskId, action);
      if (action.action === 'delete' || action.action === 'reassign') {
        onRemove();
      } else {
        updateThread(await agentTasksApi.thread(workspaceId, taskId));
        setEditing(undefined);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setPending(undefined);
    }
  }

  if (!thread) return <div className="p-6 text-sm">
    {error ? <p role="alert">{error} <button className="underline" type="button" onClick={() => { setError(''); setRevision((value) => value + 1); }}>Retry</button></p> : 'Loading conversation…'}
  </div>;

  const busy = Boolean(pending || running);
  const canWork = !thread.recovery_only && thread.status !== 'done' && thread.status !== 'blocked';
  const draft = thread.draft;

  return (
    <section className="flex min-h-0 min-w-0 flex-col" aria-label="Task conversation">
      <header className="space-y-2 border-b border-slate-200 p-4 sm:px-6 dark:border-white/10">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600 dark:text-neutral-400">
          <Link className="inline-flex items-center gap-1 hover:underline" to={`/meetings/${thread.meeting_id}?tab=tasks`}>
            {thread.meeting_title} <ArrowUpRight className="size-3" aria-hidden />
          </Link>
          <span>{taskState(thread)}</span>
        </div>
        <h2 className="break-words text-xl font-semibold">{thread.title}</h2>
        {thread.description && <p className="whitespace-pre-wrap break-words text-sm text-slate-600 dark:text-neutral-300">{thread.description}</p>}
        {thread.recovery_only && <p className="text-sm text-slate-600 dark:text-neutral-400">The person who delegated this task has left the workspace. Reassign or delete the task.</p>}
        {thread.execution_type === 'agent' && (
          <div className="flex flex-wrap gap-2 pt-1">
            {canWork && <Button size="sm" variant="outline" disabled={busy || !thread.messages.some(({ role }) => role === 'assistant')}
              onClick={() => void manage({ action: 'done' })}>Mark done</Button>}
            {!thread.recovery_only && <Button size="sm" variant="ghost" disabled={busy} onClick={() => {
              setTitle(thread.title); setDescription(thread.description ?? ''); setEditing('edit');
            }}>Edit task</Button>}
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => { setAssignee(''); setEditing('reassign'); }}>Reassign</Button>
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing('delete')}>Delete</Button>
          </div>
        )}
        {editing === 'edit' && <form className="grid gap-2 rounded-lg border p-3 dark:border-white/15" onSubmit={(event) => {
          event.preventDefault(); void manage({ action: 'edit', title: title.trim(), description });
        }}>
          <label className="grid gap-1 text-sm">Task title<input className="field" required maxLength={500} value={title} onChange={(event) => setTitle(event.target.value)} /></label>
          <label className="grid gap-1 text-sm">Task description<textarea className="field" maxLength={10000} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
          <div className="flex gap-2"><Button size="sm" disabled={busy || !title.trim()}>Save changes</Button><Button type="button" size="sm" variant="ghost" onClick={() => setEditing(undefined)}>Cancel</Button></div>
        </form>}
        {editing === 'reassign' && <form className="flex flex-wrap items-end gap-2 rounded-lg border p-3 dark:border-white/15" onSubmit={(event) => {
          event.preventDefault(); void manage({ action: 'reassign', assignee_id: assignee });
        }}>
          <label className="grid gap-1 text-sm">New assignee<select className="field" required value={assignee} onChange={(event) => setAssignee(event.target.value)}>
            <option value="">{members ? 'Select a member' : 'Loading members…'}</option>
            {members?.map((member) => <option key={member.id} value={member.user_id || member.id}>{member.full_name}</option>)}
          </select></label>
          <Button size="sm" disabled={busy || !assignee}>Confirm reassignment</Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(undefined)}>Cancel</Button>
        </form>}
        {editing === 'delete' && <div className="flex flex-wrap items-center gap-2 rounded-lg border p-3 dark:border-white/15">
          <p className="text-sm">Delete this task and its agent conversation?</p>
          <Button size="sm" variant="destructive" disabled={busy} onClick={() => void manage({ action: 'delete' })}>Delete task</Button>
          <Button size="sm" variant="ghost" onClick={() => setEditing(undefined)}>Cancel</Button>
        </div>}
      </header>

      <div ref={conversation} className="flex-1 space-y-4 p-4 md:min-h-0 md:overflow-y-auto sm:px-6" aria-live="polite">
        {thread.messages.length === 0 && canWork && !queued && <Button onClick={() => void respond(undefined, true)} disabled={busy}><Bot className="size-4" /> Start task</Button>}
        {thread.messages.map((item, index) => (
          <div key={index} className={`max-w-3xl space-y-2 break-words rounded-xl p-3 text-sm ${item.role === 'user' ? 'ml-auto bg-indigo-500/10' : 'mr-auto bg-[#171722] text-white'}`}>
            <p className="text-xs font-semibold">{item.role === 'user' ? 'You' : 'AI Agent'}</p>
            {item.role === 'assistant' ? <ChatReply content={item.content} allowLinks={false} /> : (
              <p className="whitespace-pre-wrap">{item.content}</p>
            )}
            {item.links.map((link) => <a key={link.url} href={link.url} target="_blank" rel="noreferrer" className="mr-3 inline-flex items-center gap-1 text-indigo-700 hover:underline dark:text-indigo-300">
              {link.label} <ArrowUpRight className="size-3" aria-hidden />
            </a>)}
          </div>
        ))}
        {draft && <section className="max-w-3xl space-y-3 rounded-xl border border-indigo-500/25 p-4">
          <h3 className="flex items-center gap-2 font-semibold"><GitPullRequest className="size-4" /> {draft.pr_title || draft.title || 'GitHub draft'}</h3>
          <p className="text-xs text-slate-600 dark:text-neutral-400">{draft.repository} · {draft.base_branch} ← {draft.branch_name}</p>
          <p className="whitespace-pre-wrap text-sm">{draft.body}</p>
          {draft.changes?.map((change) => <details key={change.path} className="rounded-lg bg-slate-100 p-2 dark:bg-white/5">
            <summary className="cursor-pointer break-all font-mono text-xs">{change.operation === 'delete' ? 'Delete' : 'Write'} {change.path}</summary>
            {change.content && <pre className="mt-2 max-h-64 overflow-auto text-xs">{change.content}</pre>}
          </details>)}
          <Button size="sm" disabled={busy || !canWork} onClick={() => void publishDraft(draft.id)}>Confirm and open pull request</Button>
        </section>}
        {queued && !busy && <p role="status" className="text-sm text-slate-600 dark:text-neutral-400">The agent will start automatically as soon as the task is ready.</p>}
        {busy && <p role="status" className="flex items-center gap-2 text-sm text-slate-600 dark:text-neutral-400"><LoaderCircle className="size-4 animate-spin" /> {pending === 'manage' ? 'Saving task…' : pending === 'confirm' ? 'Opening pull request…' : 'Agent is working…'}</p>}
        {error && <p role="alert" className="text-sm text-red-600 dark:text-red-300">{error}</p>}
      </div>

      {canWork && <form onSubmit={(event) => void respond(event)} className="flex items-end gap-2 border-t border-slate-200 p-4 sm:px-6 dark:border-white/10">
        <textarea className="field min-h-12 flex-1" aria-label="Message the task agent" placeholder="Send instructions, feedback, or missing context…" maxLength={4000}
          value={message} onChange={(event) => setMessage(event.target.value)} />
        <Button size="sm" disabled={busy || !message.trim()}><Send className="size-4" /> Send</Button>
      </form>}
    </section>
  );
}
