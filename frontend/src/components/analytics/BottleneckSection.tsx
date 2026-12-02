import { ArrowUpRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { BottleneckTask } from '../../services/analyticsApi';

const previewCount = 4;
const priorityRank: Record<string, number> = { urgent: 0, high: 1, normal: 2, low: 3 };
const deadlineFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });

function Deadline({ value }: { value?: string | null }) {
  if (!value) return 'No deadline set';
  return <>Deadline <time dateTime={value}>{deadlineFormat.format(new Date(value))}</time></>;
}

export function BottleneckSection({ bottlenecks, onViewAll }: {
  bottlenecks: BottleneckTask[];
  onViewAll?: () => void;
}) {
  const blocked = bottlenecks
    .filter(({ status }) => status === 'blocked')
    .sort((a, b) => priorityRank[a.priority] - priorityRank[b.priority] || b.days_open - a.days_open);
  const listedTasks = onViewAll ? blocked.slice(0, previewCount) : blocked;

  return (
    <section className="analytics-panel analytics-section" aria-labelledby="analytics-blockers">
      <div className="analytics-section-heading">
        <h2 id="analytics-blockers">{onViewAll ? 'Blocked tasks' : 'Bottlenecks & blocked chains'}</h2>
        <Link className="analytics-link" to="/tasks">Task board <ArrowUpRight aria-hidden="true" size={14} /></Link>
      </div>
      {blocked.length === 0 ? (
        <p className="analytics-empty">No tasks are marked blocked in this date range.</p>
      ) : (
        <>
          <p className="analytics-muted">Highest priority first, then longest open.</p>
          <ul className="analytics-list">
            {listedTasks.map((item) => (
              <li key={item.task_id}>
                <div className="analytics-blocker-title">
                  <strong>{item.title}</strong>
                  <span className="analytics-priority" data-priority={item.priority}>{item.priority}</span>
                </div>
                <p className="analytics-muted">{item.assignee_name || 'Unassigned'} · {item.days_open}d open</p>
                <p className="analytics-muted"><Deadline value={item.deadline_utc} /></p>
                {item.blocked_by_title && (
                  <p className="analytics-muted">
                    Waiting on {item.blocked_by_title}
                    {' · '}<Deadline value={item.blocked_by_deadline_utc} />
                  </p>
                )}
              </li>
            ))}
          </ul>
          {onViewAll && blocked.length > previewCount && (
            <button type="button" className="analytics-link mt-3" onClick={onViewAll}>
              View all {blocked.length} blocked tasks
            </button>
          )}
        </>
      )}
    </section>
  );
}
