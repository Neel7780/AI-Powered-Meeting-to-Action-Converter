import type { MemberPerformanceItem } from '../../services/analyticsApi';
import { formatTurnaround } from './KpiCards';

export function MemberEvaluationTable({ memberEvaluations }: { memberEvaluations: MemberPerformanceItem[] }) {
  const members = [...memberEvaluations].sort((a, b) =>
    b.currently_overdue - a.currently_overdue || b.total_assigned - a.total_assigned,
  );

  return (
    <section className="analytics-panel analytics-section" aria-labelledby="analytics-team">
      <h2 id="analytics-team">Team workload</h2>
      <p className="analytics-muted">Members with the most overdue tasks appear first.</p>
      {members.length === 0 ? (
        <p className="analytics-empty">No team members to display.</p>
      ) : (
        <div className="analytics-table-scroll" tabIndex={0} role="region" aria-label="Team workload table">
          <table className="analytics-table" aria-labelledby="analytics-team">
            <thead>
              <tr>
                <th scope="col">Member</th>
                <th scope="col">Open</th>
                <th scope="col">Overdue</th>
                <th scope="col">Done / assigned</th>
                <th scope="col">Avg. turnaround</th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.user_id}>
                  <th scope="row">{member.display_name}</th>
                  <td>{member.total_assigned - member.completed_total}</td>
                  <td data-tone={member.currently_overdue ? 'danger' : undefined}>{member.currently_overdue}</td>
                  <td>{member.completed_total} / {member.total_assigned}</td>
                  <td>{formatTurnaround(member.avg_cycle_time_hours)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
