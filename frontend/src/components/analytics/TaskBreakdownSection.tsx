import { ArrowUpRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { MeetingYieldItem, WorkspaceKpiSummary } from '../../services/analyticsApi';

export function TaskBreakdownSection({ kpis }: { kpis: WorkspaceKpiSummary }) {
  const status = kpis.status_breakdown;
  const priority = kpis.priority_breakdown;
  const statuses = [
    { label: 'Done', count: status.done, tone: 'done' },
    { label: 'In progress', count: status.in_progress, tone: 'progress' },
    { label: 'To do', count: status.todo, tone: 'todo' },
    { label: 'Blocked', count: status.blocked, tone: 'blocked' },
  ];
  const priorities = [
    { label: 'Urgent', count: priority.urgent },
    { label: 'High', count: priority.high },
    { label: 'Normal', count: priority.normal },
    { label: 'Low', count: priority.low },
  ];
  const hasTiming = kpis.on_time_completions + kpis.late_completions > 0;

  return (
    <section className="analytics-panel analytics-section" aria-labelledby="analytics-workflow">
      <h2 id="analytics-workflow">Task breakdown</h2>
      <div className="analytics-stack" aria-hidden="true">
        {statuses.filter(({ count }) => count > 0).map(({ label, count, tone }) => (
          <span key={label} data-status={tone} style={{ flexGrow: count }} />
        ))}
      </div>
      <dl className="analytics-legend">
        {statuses.map(({ label, count, tone }) => (
          <div key={label}>
            <dt><span className="analytics-dot" data-status={tone} />{label}</dt>
            <dd>{count}</dd>
          </div>
        ))}
      </dl>
      <div className="analytics-section-divider">
        <h3>Priority across all tasks</h3>
        <dl className="analytics-legend">
          {priorities.map(({ label, count }) => (
            <div key={label}><dt>{label}</dt><dd>{count}</dd></div>
          ))}
        </dl>
      </div>
      {hasTiming && (
        <div className="analytics-section-divider">
          <h3>Late completions</h3>
          <p className="analytics-muted">
            {kpis.late_completions} of {kpis.completed_tasks} completed tasks finished after a recorded deadline.
          </p>
        </div>
      )}
    </section>
  );
}

export function MeetingFollowThrough({ meetingYield }: { meetingYield: MeetingYieldItem[] }) {
  const meetings = meetingYield.filter(({ total_tasks }) => total_tasks > 0);

  return (
    <section className="analytics-panel analytics-section" aria-labelledby="analytics-meetings">
      <h2 id="analytics-meetings">Meeting follow-through</h2>
      <p className="analytics-muted">Completion of tasks in this date range from recent meetings.</p>
      {meetings.length === 0 ? (
        <p className="analytics-empty">No recent meetings have tasks in this date range.</p>
      ) : (
        <ul className="analytics-list">
          {meetings.map((meeting) => (
            <li className="analytics-meeting-row" key={meeting.meeting_id}>
              <div className="min-w-0">
                <Link className="analytics-link analytics-title-link" to={`/meetings/${meeting.meeting_id}`}>
                  {meeting.meeting_title} <ArrowUpRight aria-hidden="true" size={14} />
                </Link>
                {meeting.starts_at && <p className="analytics-muted">{new Date(meeting.starts_at).toLocaleDateString()}</p>}
              </div>
              <div className="analytics-meeting-progress">
                <span>{meeting.completed_tasks} of {meeting.total_tasks} done</span>
                <progress aria-label={`Completion for ${meeting.meeting_title}`} value={meeting.completed_tasks} max={meeting.total_tasks} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
