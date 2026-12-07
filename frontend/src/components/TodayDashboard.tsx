import type { AttentionOverview, AttentionSeverity } from "../types";

interface TodayDashboardProps {
  overview: AttentionOverview | null;
  loading: boolean;
  error: string | null;
  onOpenTarget: (target: string) => void;
  onRetry: () => void;
}

const SEVERITY_ORDER: Record<AttentionSeverity, number> = {
  urgent: 0,
  attention: 1,
  info: 2,
};

export default function TodayDashboard({
  overview,
  loading,
  error,
  onOpenTarget,
  onRetry,
}: TodayDashboardProps) {
  const items = [...(overview?.items ?? [])].sort(
    (left, right) =>
      SEVERITY_ORDER[left.severity] - SEVERITY_ORDER[right.severity],
  );

  return (
    <section className="attention-dashboard" aria-label="Today attention overview">
      {error && (
        <div className="attention-error" role="alert">
          <span>Attention refresh unavailable: {error}</span>
          <button type="button" onClick={onRetry}>Retry</button>
        </div>
      )}

      {!overview && loading && (
        <div className="attention-state">Loading attention summary…</div>
      )}

      {overview && (overview.total_actionable ?? 0) > 0 && (
        <>
          <div className="attention-hero">
            <div>
              <h2>Needs Attention</h2>
              <p>Start with the next queue that can advance work.</p>
            </div>
            <div className="attention-total">
              <strong>{overview.total_actionable}</strong>
              <small>items that can advance work now</small>
            </div>
          </div>
          <div className="attention-grid">
            {items.map((item) => (
              <article
                className={`attention-card ${item.severity}`}
                data-testid="attention-card"
                key={item.kind}
              >
                <div className="attention-card-topline">
                  <span className="attention-card-severity">{item.severity}</span>
                  <strong>{item.count}</strong>
                </div>
                <h3>{item.label}</h3>
                <p>{item.detail}</p>
                <button
                  className="attention-card-action"
                  type="button"
                  onClick={() => onOpenTarget(item.target)}
                >
                  Open queue
                  <span aria-hidden="true">→</span>
                </button>
              </article>
            ))}
          </div>
        </>
      )}

      {overview && (overview.total_actionable ?? 0) === 0 && !loading && (
        <div className="attention-state all-clear">
          <span aria-hidden="true">✓</span>
          <h2>All clear</h2>
          <p>All clear — no Agent, task, skill, or sync item needs action.</p>
        </div>
      )}
      <div>
        <button type="button" className="view-btn" onClick={() => onOpenTarget("#tasks?queue=achievement")}>
          View Achievement queue
        </button>
      </div>
    </section>
  );
}
