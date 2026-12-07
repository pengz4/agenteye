import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import TodayDashboard from "../components/TodayDashboard";
import { AppProvider } from "../state";
import WorkspaceSidebar from "../components/WorkspaceSidebar";
import type { AttentionOverview } from "../types";

const overview: AttentionOverview = {
  generated_at: "2026-12-03T00:00:00+00:00",
  total_actionable: 7,
  items: [
    {
      kind: "skill_review",
      severity: "info",
      count: 2,
      label: "Skill feedback needs review",
      detail: "Review recurring skill issues.",
      target: "#skills",
    },
    {
      kind: "waiting_agent",
      severity: "urgent",
      count: 1,
      label: "Agents waiting for input",
      detail: "Return before starting more work.",
      target: "#active?state=waiting",
    },
    {
      kind: "task_review",
      severity: "attention",
      count: 4,
      label: "Tasks need review",
      detail: "Confirm or reopen recent tasks.",
      target: "#tasks?queue=pending",
    },
  ],
  counts: {
    waiting_agents: 1,
    task_reviews: 4,
    achievement_pending: 0,
    coach_pending: 0,
    skill_reviews: 2,
    obsidian_dirty: 0,
  },
};

describe("TodayDashboard", () => {
  it("keeps the Achievement queue accessible when there are no actionable items", () => {
    const onOpenTarget = vi.fn();
    render(<TodayDashboard
      overview={{ ...overview, total_actionable: 0, items: [] }}
      loading={false}
      error={null}
      onOpenTarget={onOpenTarget}
      onRetry={vi.fn()}
    />);
    expect(screen.getByRole("heading", { name: "All clear" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "View Achievement queue" }));
    expect(onOpenTarget).toHaveBeenCalledWith("#tasks?queue=achievement");
  });
  it("renders urgent work first with counts, details, and concrete actions", () => {
    render(
      <TodayDashboard
        overview={overview}
        loading={false}
        error={null}
        onOpenTarget={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    const cards = screen.getAllByTestId("attention-card");
    expect(cards[0]).toHaveTextContent("Agents waiting for input");
    expect(cards[0]).toHaveTextContent("1");
    expect(cards[0]).toHaveTextContent("Return before starting more work.");
    expect(within(cards[0]).getByRole("button", { name: /Open queue/ })).toBeVisible();
  });

  it("opens the exact attention target", () => {
    const onOpenTarget = vi.fn();
    render(
      <TodayDashboard
        overview={overview}
        loading={false}
        error={null}
        onOpenTarget={onOpenTarget}
        onRetry={vi.fn()}
      />,
    );

    fireEvent.click(
      within(
        screen.getByText("Tasks need review").closest("[data-testid='attention-card']")!,
      ).getByRole("button", { name: /Open queue/ }),
    );
    expect(onOpenTarget).toHaveBeenCalledWith("#tasks?queue=pending");
  });

  it("shows loading, retryable error, and all-clear states explicitly", () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <TodayDashboard
        overview={null}
        loading
        error={null}
        onOpenTarget={vi.fn()}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByText("Loading attention summary…")).toBeInTheDocument();

    rerender(
      <TodayDashboard
        overview={null}
        loading={false}
        error="503 Service Unavailable"
        onOpenTarget={vi.fn()}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Attention refresh unavailable");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();

    rerender(
      <TodayDashboard
        overview={{ ...overview, total_actionable: 0, items: [] }}
        loading={false}
        error={null}
        onOpenTarget={vi.fn()}
        onRetry={onRetry}
      />,
    );
    expect(
      screen.getByText(
        "All clear — no Agent, task, skill, or sync item needs action.",
      ),
    ).toBeInTheDocument();
  });

  it("keeps the last useful counts visible during a failed refresh", () => {
    render(
      <TodayDashboard
        overview={overview}
        loading={false}
        error="503 Service Unavailable"
        onOpenTarget={vi.fn()}
        onRetry={vi.fn()}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("503 Service Unavailable");
    expect(screen.getByText("Tasks need review")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
  });

  it("does not render private source payload fields", () => {
    const privateOverview = {
      ...overview,
      private_task_title: "PRIVATE TITLE",
      items: overview.items.map((item) => ({
        ...item,
        session_id: "PRIVATE-SESSION",
        path: "/private/vault",
      })),
    } as AttentionOverview;

    const { container } = render(
      <TodayDashboard
        overview={privateOverview}
        loading={false}
        error={null}
        onOpenTarget={vi.fn()}
        onRetry={vi.fn()}
      />,
    );
    expect(container).not.toHaveTextContent("PRIVATE");
    expect(container).not.toHaveTextContent("/private/vault");
  });
});

it("shows attention counts in Today and review workspace navigation", () => {
  const attention = {
    ...overview,
    counts: {
      ...overview.counts,
      achievement_pending: 3,
      coach_pending: 1,
      obsidian_dirty: 5,
    },
    total_actionable: 16,
  };
  render(
    <AppProvider>
      <WorkspaceSidebar
        activeCount={0}
        previousCount={0}
        taskCount={0}
        attention={attention}
      />
    </AppProvider>,
  );

  const navigation = screen.getByRole("navigation", { name: "Workspace navigation" });
  for (const [name, count] of [
    ["Today", "16"],
    ["Task Review", "8"],
    ["Skill Review", "2"],
    ["Obsidian", "5"],
  ]) {
    expect(within(navigation).getByRole("button", { name: new RegExp(name) }))
      .toHaveTextContent(count);
  }
});
