import { AlertCircle, Bot, MessageSquare } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import AgentTasks from '../components/chat/AgentTasks';
import ChatInterface from '../components/chat/ChatInterface';
import { useWorkspace } from '../context/WorkspaceContext';

export default function ChatPage() {
  const { currentWorkspace, workspaces } = useWorkspace();
  const [params, setParams] = useSearchParams();
  const showAgentTasks = params.get('view') === 'agent-tasks';
  const linkedWorkspace = showAgentTasks ? workspaces.find(({ id }) => id === params.get('workspace')) : undefined;
  const workspaceId = (linkedWorkspace || currentWorkspace)?.id;

  if (!workspaceId) {
    return (
      <div className="flex min-h-[70vh] items-center justify-center p-6 text-center">
        <div className="panel max-w-md p-8">
          <AlertCircle className="mx-auto size-8 text-neutral-500" />
          <h2 className="mt-3 text-lg font-medium text-white">No Workspace Selected</h2>
          <p className="mt-1 text-sm text-neutral-400">
            Select or create a workspace to ask about your meetings.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="h-[calc(100dvh-61px)] w-full flex flex-col">
      <nav aria-label="AI Assistant sections" className="flex shrink-0 gap-2 border-b border-slate-200 px-4 pt-2 text-sm dark:border-white/10">
        <Link to="/chat" aria-current={!showAgentTasks ? 'page' : undefined}
          className={`inline-flex items-center gap-2 border-b-2 px-3 py-2 font-medium ${showAgentTasks ? 'border-transparent' : 'border-indigo-500 text-indigo-600 dark:text-indigo-300'}`}>
          <MessageSquare className="size-4" aria-hidden /> Chat
        </Link>
        <Link to={showAgentTasks ? `/chat?${params}` : '/chat?view=agent-tasks'} aria-current={showAgentTasks ? 'page' : undefined}
          className={`inline-flex items-center gap-2 border-b-2 px-3 py-2 font-medium ${showAgentTasks ? 'border-indigo-500 text-indigo-600 dark:text-indigo-300' : 'border-transparent'}`}>
          <Bot className="size-4" aria-hidden /> Agent Tasks
        </Link>
      </nav>
      {showAgentTasks ? <AgentTasks key={workspaceId} workspaceId={workspaceId} selectedId={params.get('task')}
        onSelect={(id) => {
          const next = new URLSearchParams(params);
          if (id) next.set('task', id);
          else next.delete('task');
          setParams(next);
        }} /> : <div className="min-h-0 flex-1"><ChatInterface workspaceId={workspaceId} isCompact={false} /></div>}
    </div>
  );
}
