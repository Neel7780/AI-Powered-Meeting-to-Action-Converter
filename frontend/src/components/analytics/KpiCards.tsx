import type { WorkspaceKpiSummary } from '../../services/analyticsApi';

export function formatTurnaround(hours: number | null) {
  if (hours === null) return '—';
  if (hours >= 24) return `${Number((hours / 24).toFixed(1))}d`;
  if (hours < 1) return `${Math.round(hours * 60)}m`;
  return `${hours}h`;
}

export function KpiCards({ kpis }: { kpis: WorkspaceKpiSummary }) {
  const metrics = [
    {
      label: 'Completion',
      value: `${kpis.completion_rate}%`,
      detail: `${kpis.completed_tasks} of ${kpis.total_tasks} tasks done`,
    },
    {
      label: 'Overdue',
      value: kpis.currently_overdue,
      detail: 'Open past their deadline',
      tone: kpis.currently_overdue ? 'danger' : undefined,
    },
    {
      label: 'Blocked',
      value: kpis.status_breakdown.blocked,
      detail: 'Marked blocked on the board',
      tone: kpis.status_breakdown.blocked ? 'attention' : undefined,
    },
    {
      label: 'Avg. turnaround',
      value: formatTurnaround(kpis.avg_cycle_time_hours),
      detail: kpis.avg_cycle_time_hours === null ? 'No recorded completion times' : 'From creation to completion',
    },
  ];

  return (
    <dl className="analytics-panel analytics-metrics" aria-label="Workspace task totals">
      {metrics.map(({ label, value, detail, tone }) => (
        <div key={label} className="analytics-metric">
          <dt>{label}</dt>
          <dd className="analytics-value" data-tone={tone}>{value}</dd>
          <dd className="analytics-muted">{detail}</dd>
        </div>
      ))}
    </dl>
  );
}
