import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import Home from "@/app/page";
import { dashboard } from "@/test/fixtures";
import { AgentGrid } from "./AgentGrid";
import { EquityCurve } from "./EquityCurve";
import { RealAccount } from "./RealAccount";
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
    expect(screen.getByText("2 rejected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Mint authority is active/ }));  // the reason expands; the name opens the coin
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
    render(<RiskPanel r={{ unavailable: "RpcError", halted: false, halt_reason: null }} />);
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
    expect(screen.getByText("Disconnected")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Daily drawdown");
    expect(screen.getByRole("button", { name: /Emergency stop/ })).toBeEnabled();
    expect(screen.getByRole("button", { name: /Resume trading/ })).toBeInTheDocument();
  });

  it("stop buying acts at once and leaves open trades alone", async () => {
    const ask = vi.spyOn(window, "confirm");
    const f = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ halted: true, closed_positions: 0 }), { status: 200 }));
    render(<TopBar data={dashboard()} connection="live" lastOk={Date.now()} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /Stop buying/ }));
    await waitFor(() => expect(screen.getByText(/Buying stopped/)).toBeInTheDocument());
    expect(ask).not.toHaveBeenCalled();
    expect(f).toHaveBeenCalledWith("/api/proxy/control/stop-buying", expect.objectContaining({ method: "POST" }));
  });

  it("emergency stop calls the kill-switch endpoint after confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const f = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ halted: true, closed_positions: 2 }), { status: 200 }));
    render(<TopBar data={dashboard()} connection="live" lastOk={Date.now()} onChanged={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /Emergency stop/ }));
    await waitFor(() => expect(screen.getByText(/Closed 2 position/)).toBeInTheDocument());
    expect(f).toHaveBeenCalledWith("/api/proxy/control/kill-switch", expect.objectContaining({ method: "POST" }));
  });
});

describe("Home page", () => {
  it("renders backend data from the dashboard endpoint", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(dashboard()), { status: 200 }));
    render(<Home />);
    await waitFor(() => expect(screen.getByText("Connected")).toBeInTheDocument());
    expect(screen.getByText("$10.0K")).toBeInTheDocument(); // equity from backend
  });

  it("shows disconnected state when the backend is unreachable", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ detail: "backend unreachable" }), { status: 502 }));
    render(<Home />);
    await vi.advanceTimersByTimeAsync(10_000);
    await waitFor(() => expect(screen.getByText("Disconnected")).toBeInTheDocument());
    expect(screen.getByRole("alert")).toHaveTextContent("backend unreachable");
    expect(screen.queryByText("$10.0K")).not.toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe("Overview", () => {
  it("explains a cold market and draws one bar per scanned coin", async () => {
    const { Hero } = await import("./Overview");
    const d = dashboard();
    d.status.market_mood = { mood: "COLD", breadth_pct: 22, median_h1_pct: -9, sample: 40, at: new Date().toISOString(),
      reason: "only 22% of 40 coins are up this hour, typical coin -9.0%", changes: [-30, -12, -4, 2, 15], gate: true };
    const { container } = render(<Hero d={d} />);
    expect(screen.getByText("Cold")).toBeInTheDocument();
    expect(screen.getByText(/Keeping cash/)).toBeInTheDocument();
    expect(container.querySelectorAll("rect.strip-bar")).toHaveLength(5);
  });

  it("rejects an address that is not a Solana coin before calling the backend", async () => {
    const { PinnedPanel } = await import("./Overview");
    const f = vi.spyOn(globalThis, "fetch");
    const d = dashboard();
    d.status.strategy = "SNIPE";
    render(<PinnedPanel d={d} onChanged={() => {}} />);
    fireEvent.change(screen.getByLabelText("Coin address"), { target: { value: "not-an-address" } });
    fireEvent.click(screen.getByRole("button", { name: "Scalp it" }));
    expect(screen.getByText(/doesn't look like a Solana coin address/)).toBeInTheDocument();
    expect(f).not.toHaveBeenCalled();
  });
});

const funds = (over: Record<string, unknown> = {}) => ({
  network: "Solana mainnet-beta", asset: "SOL", wallet_configured: true, address: "4c9Ma5qakn3GFvosi1wCoJat3ZMEWsCEZDYXBKL8Sa8m",
  withdraw_address: "Zg244sX6wpfD4oYktir4oaFbaY16V3kg2A69Guue2kX", withdraw_enabled: true, balance_sol: 0.0212, withdrawable_sol: 0.0212,
  reserve_sol: 0, open_live_positions: 0, error: null,
  recent: [
    { id: 2, kind: "DEPOSIT", status: "CONFIRMED", amount_sol: 0.02, fee_sol: 0, counterparty: "x", signature: "s2", error: null, at: new Date().toISOString() },
    { id: 1, kind: "WITHDRAWAL", status: "CONFIRMED", amount_sol: 0.01, fee_sol: 0.000005, counterparty: "y", signature: "s1", error: null, at: new Date().toISOString() },
  ], ...over,
});

describe("RealAccount", () => {
  it("shows the real wallet balance in SOL and USD, the deposit address and recent transfers, with no withdraw button", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(funds()), { status: 200 }));
    render(<RealAccount status={dashboard().status} />);
    await waitFor(() => expect(screen.getByLabelText("Wallet balance")).toHaveTextContent("0.0212 SOL"));
    expect(screen.getByText(/≈ \$3\.18/)).toBeInTheDocument(); // 0.0212 SOL x $150
    expect(screen.getByText("4c9Ma5qakn3GFvosi1wCoJat3ZMEWsCEZDYXBKL8Sa8m")).toBeInTheDocument();
    expect(screen.getByText("Deposit")).toBeInTheDocument();
    expect(screen.getByText("Withdrawal")).toBeInTheDocument();
    expect(screen.getByText(/Zg24…e2kX/)).toBeInTheDocument(); // destination shown shortened
    expect(screen.queryByRole("button", { name: /withdraw/i })).not.toBeInTheDocument();
    expect(screen.getByText("Live trading is off")).toBeInTheDocument();
  });

  it("explains how to set up a wallet when none is configured and survives an outage", async () => {
    const f = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(funds({ wallet_configured: false, address: null })), { status: 200 }));
    const { unmount } = render(<RealAccount status={undefined} />);
    await waitFor(() => expect(screen.getByText(/No wallet is set up yet/)).toBeInTheDocument());
    unmount();
    f.mockImplementation(async () => new Response(JSON.stringify({ detail: "funds module unavailable" }), { status: 503 }));
    render(<RealAccount status={undefined} />);
    await waitFor(() => expect(screen.getByText(/Wallet balance unavailable \(funds module unavailable\)/)).toBeInTheDocument());
  });
});

describe("account label", () => {
  it("says whether the big number is a demo, paper or real money", async () => {
    const { accountLabel } = await import("./Overview");
    const d = dashboard();
    expect(accountLabel(d)).toBe("Paper account value (virtual money)");
    d.status.demo = { phase: "RUNNING", starting_balance_usd: 300, hours: 6, started_at: "", ends_at: "", ended_at: null, end_reason: null, final_equity_usd: null };
    expect(accountLabel(d)).toMatch(/^Demo account \(virtual money, started with \$300/);
    d.portfolio = { ...d.portfolio, mode: "LIVE" };
    expect(accountLabel(d)).toBe("Wallet value (real money)");
  });
});

describe("Discovery and analysis panels", () => {
  it("lists every source and warns when one is not delivering", async () => {
    const { DiscoveryPanel } = await import("./Discovery");
    const d = dashboard();
    const src = { kind: "websocket" as const, description: "", enabled: true, last_event_at: null, events_per_minute: 0, events_total: 0, processed: 0,
      rejected: 0, duplicates: 0, api_errors: 0, rate_limit_errors: 0, reconnects: 2, last_error: "closed" };
    d.status.discovery_health = { active: 1, down: ["chain:pump"], backlog: { chain_events_unprocessed: 4 },
      sources: [{ ...src, name: "chain:pump", connected: false, alerting: true }, { ...src, name: "pumpportal", connected: true, alerting: false, events_per_minute: 31 }] };
    render(<DiscoveryPanel d={d} />);
    expect(screen.getByRole("alert")).toHaveTextContent("chain:pump");
    expect(screen.getByText("31")).toBeInTheDocument();
    expect(screen.getByText(/chain events unprocessed 4/)).toBeInTheDocument();
  });

  it("shows simulated next to theoretical results and refuses to judge a small sample", async () => {
    const { AnalysisPanel } = await import("./Discovery");
    const g = { trades: 3, wins: 1, win_rate: 0.333, net_pnl_usd: -1.2, gross_pnl_usd: -1, fees_usd: 0.2, slippage_usd: 0.1, profit_factor: 0.5,
      avg_hold_minutes: 12, max_drawdown_usd: 2, theoretical: { trades_with_mid_prices: 2, pnl_usd: 0.4, executable_pnl_same_trades_usd: -0.8 },
      assessment: { verdict: "insufficient_sample" } };
    const body = { overall: g, by_profile: { NEW_POOL: g }, by_entry: {}, by_exit_reason: {},
      rejections: { profiles: { DEX_SCALPING: { rejected: 9, passed_filters: 1, rejection_rate: 0.9, top_reasons: [["liquidity # < #", 7]] } } } };
    render(<AnalysisPanel a={body as never} err={null} />);
    expect(await screen.findByText("New pool")).toBeInTheDocument();
    expect(screen.getAllByText("too few trades to judge").length).toBe(2);
    expect(screen.getByText(/9 rejected, 1 passed/)).toBeInTheDocument();
  });
});

describe("Coin names open the coin details", () => {
  it("opens the detail view from a safety-check row and from the score panel, and still expands the reasons", async () => {
    const d = dashboard();
    const row = { id: 7, symbol: "2027", mint: "FfyvMint", verdict: "PASS" as const, reasons: [], risk_indicators: [], facts: {}, unavailable: [], at: null };
    const opened: [string, string | null][] = [];
    render(<FilterPanel f={{ counts: { PASS: 1 }, recent: [row] }} onOpen={(m, s) => opened.push([m, s])} />);
    fireEvent.click(screen.getByRole("button", { name: "2027" }));
    expect(opened[0]).toEqual(["FfyvMint", "2027"]);
    expect(screen.queryByText(/not a safety guarantee/)).toBeNull();  // opening the coin does not toggle the row
    const scored = { id: 3, symbol: "CHEPE", mint: "ChepeMint", score: 47.8, tier: "REJECT", confidence: 1, factors: {}, explanation: "", warnings: [], ai_review: null, at: null };
    render(<AnalystPanel rows={[...d.analyst, scored]} onOpen={(m, s) => opened.push([m, s])} />);
    fireEvent.click(screen.getByRole("button", { name: "CHEPE" }));
    expect(opened[1]).toEqual(["ChepeMint", "CHEPE"]);
  });

  it("builds a detail selection for a coin that is not in the live feed", async () => {
    const { coinSelection } = await import("./TokenDetailModal");
    const sel = coinSelection(dashboard(), "UnknownMint111", "2027");
    expect(sel.kind).toBe("flow");
    expect(sel.row.mint).toBe("UnknownMint111");
    expect(sel.row.symbol).toBe("2027");
  });
});

describe("Signal lab and waiting coins", () => {
  const side = (over = {}) => ({ n: 40, win_rate: 0.5, mean_pct: -4.2, ci95_pct: [-7, -1.4] as [number, number], verdict: "negative", ...over });

  it("compares old and current rules and gives no verdict on a small sample", async () => {
    const { SignalLabPanel } = await import("./SignalLab");
    const g = { signals: 40, entered: 3, baseline: side(), current: side({ n: 12, mean_pct: 2.1, ci95_pct: null, verdict: "insufficient_sample" }) };
    render(<SignalLabPanel error={null} lab={{ min_sample: 30, cost_pct: 3, track_minutes: 35, active: 2, incomplete: 0, overall: g, by_profile: {} }} />);
    expect(screen.getByText("Losing")).toBeInTheDocument();
    expect(screen.getByText("12 of 30 needed")).toBeInTheDocument();
    expect(screen.getByText("+2.1%")).toBeInTheDocument();
  });

  it("lists coins that wait for a dip", async () => {
    const { PositionsPanel } = await import("./Overview");
    render(<PositionsPanel rows={[]} onChanged={() => {}} waiting={[{ mint: "MintABCDEF", signal_price_usd: 1, last_price_usd: 1.02, high_usd: 1.04, low_usd: 1.02, since: new Date().toISOString() }]} />);
    expect(screen.getByText(/\+2\.0% since the signal/)).toBeInTheDocument();
  });
});
