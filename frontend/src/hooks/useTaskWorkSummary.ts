import { useCallback, useEffect, useRef, useState } from 'react';
import { useAuth } from '@/context/AuthContext';
import { getTaskWorkSummary, type TaskWorkSummary } from '@/services/taskSubmissionsApi';

export function useTaskWorkSummary(workspaceId: string | undefined) {
  const { user } = useAuth();
  const scope = workspaceId && user?.id ? `${workspaceId}:${user.id}` : undefined;
  const [result, setResult] = useState<{ scope: string; items: Record<string, TaskWorkSummary> }>();
  const version = useRef(0);

  const refresh = useCallback(async () => {
    if (!workspaceId || !scope) return;
    const request = ++version.current;
    try {
      const items = await getTaskWorkSummary(workspaceId);
      if (request === version.current) {
        setResult({ scope, items: Object.fromEntries(items.map((item) => [item.task_id, item])) });
      }
    } catch (error) {
      if (request === version.current) console.warn('Could not load task work summaries', error);
    }
  }, [workspaceId, scope]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => { if (!document.hidden) void refresh(); }, 30_000);
    const refocus = () => { void refresh(); };
    window.addEventListener('focus', refocus);
    return () => {
      ++version.current;
      window.clearInterval(timer);
      window.removeEventListener('focus', refocus);
    };
  }, [refresh]);

  return { work: result && result.scope === scope ? result.items : {}, refresh };
}
