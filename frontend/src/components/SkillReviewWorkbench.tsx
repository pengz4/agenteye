import { useCallback, useEffect, useState } from "react";
import {
  acknowledgeSkillFeedback,
  fetchSkillFeedbackOverview,
} from "../api";
import type { SkillFeedbackOverview } from "../types";
import { showToast } from "./Toast";

interface SkillReviewWorkbenchProps {
  overview?: SkillFeedbackOverview;
  onAcknowledge?: (fingerprint: string) => void | Promise<void>;
}

function label(value: string): string {
  return value.replace(/_/g, " ").replace(/\b\w/g, (char) => char.toUpperCase());
}

function formatTime(value: string): string {
  if (!value) return "Unknown";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString();
}

export default function SkillReviewWorkbench({
  overview: supplied,
  onAcknowledge,
}: SkillReviewWorkbenchProps) {
  const [overview, setOverview] = useState<SkillFeedbackOverview | null>(
    supplied ?? null,
  );
  const [error, setError] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setOverview(await fetchSkillFeedbackOverview());
      setError(null);
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : "Skill feedback overview failed",
      );
    }
  }, []);

  useEffect(() => {
    if (supplied) return;
    let active = true;
    fetchSkillFeedbackOverview()
      .then((result) => {
        if (active) {
          setOverview(result);
          setError(null);
        }
      })
      .catch((caught) => {
        if (active) {
          setError(
            caught instanceof Error
              ? caught.message
              : "Skill feedback overview failed",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [supplied]);

  const approveReview = async (fingerprint: string) => {
    const approved = confirm(
      "Approve this optimization review? This only acknowledges the evidence; no skill files will be changed.",
    );
    if (!approved) return;
    setPendingAction(fingerprint);
    try {
      if (onAcknowledge) {
        await onAcknowledge(fingerprint);
        setOverview((current) =>
          current
            ? {
                ...current,
                pending_count: Math.max(0, current.pending_count - 1),
                acknowledged_count: current.acknowledged_count + 1,
                recommendations: current.recommendations.map((item) =>
                  item.fingerprint === fingerprint
                    ? { ...item, status: "acknowledged" }
                    : item,
                ),
              }
            : current,
        );
      } else {
        await acknowledgeSkillFeedback(fingerprint);
        await refresh();
      }
      showToast("Review acknowledged. Skill files were not changed.", "success");
    } catch (caught) {
      const message =
        caught instanceof Error
          ? caught.message
          : "Could not acknowledge this review";
      setError(message);
      showToast(message, "error");
    } finally {
      setPendingAction(null);
    }
  };

  if (!overview) {
    return (
      <div className="empty-state" aria-busy={!error}>
        {error || "Loading Skill Review..."}
      </div>
    );
  }

  if (overview.status === "not_configured") {
    return (
      <section>
        <div className="page-head">
          <div>
            <h2 style={{ margin: 0 }}>Skill Feedback Health</h2>
            <p className="subhead">
              Recurring issues are reviewed after explicit evidence thresholds.
            </p>
          </div>
        </div>
        <div className="empty-state">
          Skill feedback ledger is not configured.
        </div>
      </section>
    );
  }

  return (
    <section>
      <div className="page-head">
        <div>
          <h2 style={{ margin: 0 }}>Skill Feedback Health</h2>
          <p className="subhead">
            {overview.window_days}-day rolling evidence. Threshold:{" "}
            {overview.threshold} distinct sessions per fingerprint.
          </p>
        </div>
        <button className="view-btn" onClick={() => void refresh()}>
          Refresh
        </button>
      </div>

      {error && <div role="alert" className="empty-state">{error}</div>}

      <div className="workbench-stat-grid">
        <article className="workbench-stat">
          <span>Pending reviews</span>
          <strong>{overview.pending_count}</strong>
          <small>{overview.acknowledged_count} acknowledged</small>
        </article>
        <article className="workbench-stat">
          <span>Recent issues</span>
          <strong>{overview.recent_issue_count}</strong>
          <small>{overview.affected_skill_count} affected skills</small>
        </article>
        <article className="workbench-stat">
          <span>Expired</span>
          <strong>{overview.expired_count}</strong>
          <small>Below the active threshold</small>
        </article>
        <article className="workbench-stat">
          <span>Issue types</span>
          <strong>{Object.keys(overview.issue_type_counts).length}</strong>
          <small>
            {Object.entries(overview.issue_type_counts)
              .map(([name, count]) => `${label(name)} ${count}`)
              .join(" · ") || "No recent events"}
          </small>
        </article>
      </div>

      <section className="panel">
        <div className="panel-head">
          <div>
            <h3>Recommendations</h3>
            <small>Evidence is suggestive, not proof of root cause</small>
          </div>
        </div>
        <div className="skill-review-list">
          {overview.recommendations.length ? (
            overview.recommendations.map((item) => (
              <article className="skill-review-card" key={item.fingerprint}>
                <div className="skill-review-card-head">
                  <div>
                    <strong>{item.skill}</strong>
                    <small>{label(item.issue_type || "recurring issue")}</small>
                  </div>
                  <span className={`skill-review-status ${item.status}`}>
                    {label(item.status)}
                  </span>
                </div>
                <p>{item.summary}</p>
                <div className="skill-review-evidence">
                  <span>{item.count} distinct sessions</span>
                  <span>
                    {item.window_days} days / threshold {item.threshold}
                  </span>
                  <span>Last seen {formatTime(item.last_seen_at)}</span>
                  <code>{item.fingerprint}</code>
                </div>
                {item.suggested_action && (
                  <p className="skill-review-action">{item.suggested_action}</p>
                )}
                {item.status === "pending" ? (
                  <div className="skill-review-confirmation">
                    <button
                      className="view-btn"
                      disabled={pendingAction !== null}
                      onClick={() => void approveReview(item.fingerprint)}
                    >
                      {pendingAction === item.fingerprint
                        ? "Acknowledging..."
                        : "Approve optimization review"}
                    </button>
                    <small>
                      Approval acknowledges this review only and does not modify the skill.
                    </small>
                  </div>
                ) : (
                  <small className="skill-review-disposition">
                    {item.status === "acknowledged"
                      ? "Review acknowledged; this does not modify the skill."
                      : "This recommendation is no longer active."}
                  </small>
                )}
              </article>
            ))
          ) : (
            <div className="empty-state">
              No skill has crossed the recurring-issue threshold.
            </div>
          )}
        </div>
      </section>

      <section className="panel skill-review-events">
        <div className="panel-head">
          <div>
            <h3>Recent evidence</h3>
            <small>Generic summaries only; no session IDs or paths</small>
          </div>
        </div>
        <div className="workbench-list">
          {overview.recent_issues.length ? (
            overview.recent_issues.map((event, index) => (
              <div
                className="workbench-event"
                key={`${event.fingerprint}-${event.timestamp}-${index}`}
              >
                <div>
                  <strong>{event.summary}</strong>
                  <small>
                    {event.skill} · {label(event.issue_type)}
                    {event.tool_name ? ` · ${event.tool_name}` : ""}
                  </small>
                </div>
                <time>{formatTime(event.timestamp)}</time>
              </div>
            ))
          ) : (
            <div className="empty-state">No recent feedback events.</div>
          )}
        </div>
      </section>
    </section>
  );
}
