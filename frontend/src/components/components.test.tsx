import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Home from "@/app/page";
import { dashboard } from "@/test/fixtures";
import { AgentGrid } from "./AgentGrid";
import { EquityCurve } from "./EquityCurve";
import { AnalystPanel, FilterPanel, MarketFlow, RiskPanel } from "./Panels";
import { TopBar } from "./TopBar";

afterEach(() => vi.restoreAllMocks());

describe("AgentGrid", () => {
  it("renders loading skeletons without data and 7 agent cards with data", () => {
    const { container, rerender } = render(<AgentGrid agents={undefined} />);
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(7);
    rerender(<AgentGrid agents={dashboard().agents} />);
    for (const n of ["SCOUT", "FILTER", "ANALYST", "EXECUTOR", "RISK", "LOGGER", "SUPERVISOR"]) {
      expect(screen.getByLabelText(`Agent ${n}`)).toBeInTheDocument();
    }
  });
});

describe("MarketFlow", () => {
  it("shows explicit empty state and n/a for missing values", () => {
    const { rerender } = render(<MarketFlow rows={[]} />);
    expect(screen.getByText(/No tokens discovered yet/)).toBeInTheDocument();
    rerender(<MarketFlow rows={[{ opportunity_id: 1, mint: "MintAAAAAAAAAAAA", symbol: "TEST", state: "FILTER_REVIEW", score: null, tier: null,
      discovered_at: null, source: "x", age_minutes: null, price_usd: null, liquidity_usd: null, market_cap_usd: 1_500_000, volume_h1: null,
      volume_h24: null, price_change_h1: null }]} />);
    expect(screen.getByText("TEST")).toBeInTheDocument();
    expect(screen.getAllByText("n/a").length).toBeGreaterThanOrEqual(3);
    expect(screen.getByText("$1.50M")).toBeInTheDocument();
  });
});

describe("FilterPanel", () => {
  it("expands reasons and states that PASS is not a guarantee", () => {
    render(<FilterPanel f={{ counts: { PASS: 1, REJECT: 2 }, recent: [
      { id: 1, symbol: "RUG", mint: "m", verdict: "REJECT", reasons: ["Mint authority is active"], risk_indicators: ["[warn] x"], facts: { liquidity_usd: 5 }, unavailable: ["lp_lock_status"], at: null },
    ] }} />);
    expect(screen.getByText("2 rej")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /RUG/ }));
    expect(screen.getByText(/Unavailable: lp_lock_status/)).toBeInTheDocument();
    expect(screen.getByText(/not a safety guarantee/)).toBeInTheDocument();
  });
});

describe("AnalystPanel", () => {
  it("shows score, factors and marks unavailable factors", () => {
    render(<AnalystPanel rows={[{ id: 1, symbol: "GOOD", mint: "m", score: 86.4, tier: "OPPORTUNITY", confidence: 0.95, explanation: "Score 86.4",
      warnings: ["holder_growth: data unavailable"], ai_review: null, at: null, factors: {
        momentum: { name: "momentum", score: 80, weight: 15, value: null, note: "" },
        holder_growth: { name: "holder_growth", score: null, weight: 5, value: null, note: "needs history" },
      } }]} />);
    expect(screen.getByText("86.4")).toBeInTheDocument();
    expect(screen.getByText("data unavailable")).toBeInTheDocument();
  });
});

describe("RiskPanel / EquityCurve", () => {
  it("renders unavailable states instead of numbers", () => {
    render(<RiskPanel r={{ unavailable: "RpcError", halted: false, halt_reason: null }} positions={[]} />);
    expect(screen.getByText(/Risk data unavailable/)).toBeInTheDocument();
    render(<EquityCurve points={[{ t: null, equity: 1 }]} />);
    expect(screen.getByText(/appears after ≥2 portfolio snapshots/)).toBeInTheDocument();
  });
});

describe("TopBar", () => {
  it("shows connection state, mode and halt banner", () => {
    const d = dashboard();
    d.status.halted = true;
    d.status.halt_reason = "Daily drawdown 5.2% ≥ limit 5.0%";
    render(<TopBar data={d} connection="disconnected" lastOk={null} onChanged={() => {}} />);
    expect(screen.getByText("DISCONNECTED")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Daily drawdown");
    expect(screen.getByRole("button", { name: /EMERGENCY STOP/ })).toBeEnabled();
    expect(screen.getByRole("button", { name: /RESUME TRADING/ })).toBeInTheDocument();
  });

  it("emergency stop calls the kill-switch endpoint after confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const f = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ halted: true, closed_positions: 2 }), { status: 200 }));
    render(<TopBar data={dashboard()} connection="live" lastOk={Date.now()} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /EMERGENCY STOP/ }));
    await waitFor(() => expect(screen.getByText(/Closed 2 position/)).toBeInTheDocument());
    expect(f).toHaveBeenCalledWith("/api/proxy/control/kill-switch", expect.objectContaining({ method: "POST" }));
  });
});

describe("Home page", () => {
  it("renders backend data from the dashboard endpoint", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(dashboard()), { status: 200 }));
    render(<Home />);
    await waitFor(() => expect(screen.getByText("CONNECTED")).toBeInTheDocument());
    expect(screen.getByText("$10.0K")).toBeInTheDocument(); // equity from backend
  });

  it("shows disconnected state when the backend is unreachable", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ detail: "backend unreachable" }), { status: 502 }));
    render(<Home />);
    await vi.advanceTimersByTimeAsync(10_000);
    await waitFor(() => expect(screen.getByText("DISCONNECTED")).toBeInTheDocument());
    expect(screen.getByRole("alert")).toHaveTextContent("backend unreachable");
    expect(screen.queryByText("$10.0K")).not.toBeInTheDocument();
    vi.useRealTimers();
  });
});
