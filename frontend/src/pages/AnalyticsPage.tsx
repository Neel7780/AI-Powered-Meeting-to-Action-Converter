import { useEffect, useState, useCallback, useRef } from 'react';
import { RefreshCw, AlertCircle, LoaderCircle } from 'lucide-react';
import { useWorkspace } from '../context/WorkspaceContext';
import {
  fetchWorkspaceAnalytics,
  type WorkspaceAnalyticsResponse,
} from '../services/analyticsApi';
import { KpiCards } from '../components/analytics/KpiCards';
import { MemberEvaluationTable } from '../components/analytics/MemberEvaluationTable';
import { MeetingFollowThrough, TaskBreakdownSection } from '../components/analytics/TaskBreakdownSection';
import { BottleneckSection } from '../components/analytics/BottleneckSection';
import { canOrganise } from '../lib/workspaceRoles';
import '../components/analytics/analytics.css';

const timeframes = { '7d': 'Last 7 days', '30d': 'Last 30 days', '90d': 'Last 90 days', all: 'All time' } as const;
type Timeframe = keyof typeof timeframes;
const views = {
  overview: 'Overview',
  bottlenecks: 'Bottlenecks & blocked chains',
  meetings: 'Meetings',
  team: 'Team workload',
} as const;
type View = keyof typeof views;

export default function AnalyticsPage() {
  const { currentWorkspace, currentRole } = useWorkspace();
  const workspaceId = currentWorkspace?.id;

  const [timeframe, setTimeframe] = useState<Timeframe>('30d');
  const [view, setView] = useState<View>('overview');
  const [data, setData] = useState<WorkspaceAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const activeRequest = useRef<AbortController | null>(null);
  const visibleData = data?.workspace_id === workspaceId && data?.timeframe === timeframe ? data : null;

  const loadAnalytics = useCallback(async (isManual = false) => {
    if (!workspaceId) {
      setLoading(false);
      setRefreshing(false);
      setError(null);
      setData(null);
      return;
    }
    activeRequest.current?.abort();
    const request = new AbortController();
    activeRequest.current = request;
    setRefreshing(isManual);
    setLoading(!isManual);
    setError(null);

    try {
      const resp = await fetchWorkspaceAnalytics(workspaceId, timeframe, undefined, request.signal);
      if (!request.signal.aborted) setData(resp);
    } catch (err) {
      if (request.signal.aborted) return;
      console.error('Failed to load analytics:', err);
      setError(err instanceof Error ? err.message : 'Failed to fetch workspace analytics');
      setData(null);
    } finally {
      if (!request.signal.aborted) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [workspaceId, timeframe]);

  useEffect(() => {
    void loadAnalytics();
    return () => activeRequest.current?.abort();
  }, [loadAnalytics]);

  const canViewTeam = canOrganise(currentRole || visibleData?.user_role || '');
  const activeView = view === 'team' && !canViewTeam ? 'overview' : view;
  const allowedViews = (Object.keys(views) as View[]).filter((item) => item !== 'team' || canViewTeam);

  return (
    <div className="analytics-page">
      <header className="analytics-header">
        <div>
          <h1>Analytics</h1>
          <p className="analytics-muted">Task progress and follow-through for {currentWorkspace?.name || 'your workspace'}.</p>
        </div>

        <div className="analytics-controls">
          <label className="analytics-period">
            <span>Tasks created</span>
            <select
              value={timeframe}
              disabled={!workspaceId}
              onChange={(event) => setTimeframe(event.target.value as Timeframe)}
            >
              {(Object.keys(timeframes) as Timeframe[]).map((period) => (
                <option key={period} value={period}>{timeframes[period]}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="analytics-refresh"
            onClick={() => void loadAnalytics(true)}
            disabled={loading || refreshing || !workspaceId}
            aria-label={refreshing ? 'Refreshing analytics' : 'Refresh analytics'}
          >
            <RefreshCw size={16} aria-hidden="true" className={refreshing ? 'motion-safe:animate-spin' : undefined} />
          </button>
        </div>
      </header>

      <nav className="analytics-nav" aria-label="Analytics views">
        {allowedViews.map((item) => (
          <button key={item} type="button" aria-pressed={activeView === item} onClick={() => setView(item)}>
            {views[item]}
          </button>
        ))}
      </nav>

      <div className="analytics-content" aria-busy={loading || refreshing}>
        {loading && (
          <p className="analytics-panel analytics-state" role="status">
            <LoaderCircle size={18} className="motion-safe:animate-spin" aria-hidden="true" /> Loading analytics…
          </p>
        )}
        {error && (
          <div className="analytics-panel analytics-state" role="alert">
            <AlertCircle size={18} aria-hidden="true" />
            <span>{error}</span>
            <button type="button" className="analytics-link" onClick={() => void loadAnalytics(true)}>Try again</button>
          </div>
        )}
        {!workspaceId && !loading && <p className="analytics-panel analytics-state">Select a workspace to view analytics.</p>}
        {!loading && visibleData && (
          <>
            {activeView === 'overview' && (
              visibleData.kpis.total_tasks === 0 ? (
                <section className="analytics-panel analytics-section">
                  <h2>No tasks in this date range</h2>
                  <p className="analytics-muted">
                    {timeframe === 'all'
                      ? 'Analytics will appear once this workspace has tasks.'
                      : 'Try All time to include tasks created earlier.'}
                  </p>
                  {timeframe !== 'all' && (
                    <button type="button" className="analytics-link mt-3" onClick={() => setTimeframe('all')}>View all time</button>
                  )}
                </section>
              ) : (
                <>
                  <KpiCards kpis={visibleData.kpis} />
                  <div className="analytics-overview-grid">
                    <TaskBreakdownSection kpis={visibleData.kpis} />
                    <BottleneckSection
                      bottlenecks={visibleData.bottlenecks}
                      onViewAll={() => setView('bottlenecks')}
                    />
                  </div>
                </>
              )
            )}
            {activeView === 'bottlenecks' && <BottleneckSection bottlenecks={visibleData.bottlenecks} />}
            {activeView === 'meetings' && <MeetingFollowThrough meetingYield={visibleData.meeting_yield} />}
            {activeView === 'team' && (
              <MemberEvaluationTable memberEvaluations={visibleData.member_evaluations ?? []} />
            )}
          </>
        )}
      </div>
    </div>
  );
}
