import { useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { BottleneckTask } from '../../services/analyticsApi';

const previewCount = 4;
const priorityRank: Record<string, number> = { urgent: 0, high: 1, normal: 2, low: 3 };

export function BottleneckSection({ bottlenecks }: { bottlenecks: BottleneckTask[] }) {
  const [expanded, setExpanded] = useState(false);
  const blocked = bottlenecks
    .filter(({ status }) => status === 'blocked')
    .sort((a, b) => priorityRank[a.priority] - priorityRank[b.priority] || b.days_open - a.days_open);

  return (
    <section className="analytics-panel analytics-section" aria-labelledby="analytics-blockers">
      <div className="analytics-section-heading">
        <h2 id="analytics-blockers">Blocked tasks</h2>
        <Link className="analytics-link" to="/tasks">Task board <ArrowUpRight aria-hidden="true" size={14} /></Link>
      </div>
      {blocked.length === 0 ? (
        <p className="analytics-empty">No tasks are marked blocked in this date range.</p>
      ) : (
        <>
          <p className="analytics-muted">Highest priority first, then longest open.</p>
          <ul className="analytics-list" id="analytics-blocked-list">
            {(expanded ? blocked : blocked.slice(0, previewCount)).map((item) => (
              <li key={item.task_id}>
                <div className="analytics-blocker-title">
                  <strong>{item.title}</strong>
                  <span className="analytics-priority" data-priority={item.priority}>{item.priority}</span>
                </div>
                <p className="analytics-muted">{item.assignee_name || 'Unassigned'} · {item.days_open}d open</p>
                {item.blocked_by_title && <p className="analytics-muted">Waiting on {item.blocked_by_title}</p>}
              </li>
            ))}
          </ul>
          {blocked.length > previewCount && (
            <button
              type="button"
              className="analytics-link mt-3"
              aria-expanded={expanded}
              aria-controls="analytics-blocked-list"
              onClick={() => setExpanded(!expanded)}
            >
              {expanded ? 'Show fewer' : `Show all ${blocked.length} blocked tasks`}
            </button>
          )}
        </>
      )}
    </section>
  );
}
