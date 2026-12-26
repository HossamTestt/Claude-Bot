"use client";

import { useMemo, useState } from "react";
import { api } from "@/lib/api";
import { age, ago, pct, scoreColor, short, signedUsd, time, usd } from "@/lib/format";
import type { AnalystRow, Dashboard, FilterRow, FlowRow, Integration, LogRow, Proposal, PumpFeedRow } from "@/lib/types";
import { CoinLink, type SelectedToken } from "./TokenDetailModal";
import { EquityCurve } from "./EquityCurve";
import { Badge, Empty, humanize, Meter, Panel, Segmented, Stat } from "./ui";

const STATE_TONE: Record<string, string> = {
  FILTER_REJECTED: "text-down",
  FILTER_REVIEW: "text-caution",
  SCORE_REJECTED: "text-muted",
  WATCHLIST: "text-caution",
  OPPORTUNITY: "text-up",
  RISK_REJECTED: "text-down",
  AWAITING_APPROVAL: "text-caution",
  POSITION_OPEN: "text-cyanx",
  POSITION_CLOSED: "text-muted",
  EXECUTION_FAILED: "text-down",
};

// ------------------------------------------------------------------ market flow
export function MarketFlow({
  rows,
  pumpFeed,
  onSelect,
}: {
  rows: FlowRow[] | undefined;
  pumpFeed?: PumpFeedRow[];
  onSelect?: (sel: SelectedToken) => void;
}) {
  const [view, setView] = useState<"pipeline" | "pump">("pipeline");
  const pumpCount = pumpFeed?.length ?? 0;
  return (
    <Panel
      title="Coins the bot is looking at" note="Open a coin to see its chart, checks and what the bot decided"
      right={
        <Segmented label="Coin list" value={view} onChange={setView}
          options={[["pipeline", `Checked${rows ? ` (${rows.length})` : ""}`], ["pump", `Pump.fun live (${pumpCount})`]]} />
      }
      bodyClass="p-0"
    >
      {view === "pump" ? (
        !pumpFeed ? <Empty>Loading…</Empty> : pumpFeed.length === 0 ? <Empty>Waiting for live PumpPortal WebSocket events…</Empty> : (
          <div className="scroll-thin max-h-[560px] overflow-auto">
            <table className="w-full text-left text-[14px]">
              <thead className="sticky top-0 bg-ink-850 text-[13px] text-muted [&_th]:font-normal">
                <tr>
                  <th className="px-4 py-2.5">Token</th><th className="px-3">Event</th><th className="px-3">Pool</th>
                  <th className="px-3 text-right">MCap (SOL)</th><th className="px-3 text-right">Init Buy (SOL)</th><th className="px-3 text-right">Seen</th>
                </tr>
              </thead>
              <tbody className="num">
                {pumpFeed.map((p, idx) => (
                  <tr
                    key={`${p.mint}-${p.received_at}-${idx}`}
                    onClick={() => onSelect?.({ kind: "pump", row: p })}
                    className="cursor-pointer border-t border-line/70 transition hover:bg-ink-700/60"
                  >
                    <td className="px-4 py-2.5">
                      <div className="font-semibold text-bone">{p.symbol ?? p.name ?? "?"} <span className="font-normal text-muted">{p.name && p.symbol ? p.name : ""}</span></div>
                      <div className="text-[12px] text-muted" title={p.mint}>{short(p.mint)}</div>
                    </td>
                    <td className="px-3">
                      <span className={`rounded px-1.5 py-0.5 text-[12px] ${p.tx_type === "migrate" ? "bg-cyanx/15 text-cyanx" : "bg-ink-700 text-muted"}`}>
                        {p.tx_type === "migrate" ? "graduated" : "new coin"}
                      </span>
                    </td>
                    <td className="px-3 text-bone">{p.pool}</td>
                    <td className="px-3 text-right text-bone">{p.market_cap_sol === null ? "—" : p.market_cap_sol.toFixed(2)}</td>
                    <td className="px-3 text-right text-bone">{p.sol_amount === null ? "—" : p.sol_amount.toFixed(3)}</td>
                    <td className="px-3 text-right text-muted">{ago(p.received_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      ) : !rows ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No tokens discovered yet. The Scout runs on the configured scan interval.</Empty> : (
        <div className="scroll-thin max-h-[560px] overflow-auto">
          <table className="w-full text-left text-[14px]">
            <thead className="sticky top-0 bg-ink-850 text-[13px] text-muted [&_th]:font-normal">
              <tr>
                <th className="px-4 py-2.5">Token</th><th className="px-3">Age</th><th className="px-3 text-right">MCap</th>
                <th className="px-3 text-right">Liquidity</th><th className="px-3 text-right">Vol 1h</th><th className="px-3 text-right">1h</th>
                <th className="px-3 text-right">Score</th><th className="px-3">State</th>
              </tr>
            </thead>
            <tbody className="num">
              {rows.map((r) => (
                <tr
                  key={r.opportunity_id}
                  onClick={() => onSelect?.({ kind: "flow", row: r })}
                  className="cursor-pointer border-t border-line/70 transition hover:bg-ink-700/60"
                >
                  <td className="px-4 py-2.5">
                    <div className="font-semibold text-bone"><button type="button" className="hover:underline">{r.symbol ?? "?"}</button></div>
                    <div className="text-[12px] text-muted" title={r.mint}>{ago(r.discovered_at)}</div>
                  </td>
                  <td className="px-3 text-bone">{age(r.age_minutes)}</td>
                  <td className="px-3 text-right text-bone">{usd(r.market_cap_usd)}</td>
                  <td className="px-3 text-right text-bone">{usd(r.liquidity_usd)}</td>
                  <td className="px-3 text-right text-bone">{usd(r.volume_h1)}</td>
                  <td className={`px-2 text-right ${r.price_change_h1 === null ? "text-muted" : r.price_change_h1 >= 0 ? "text-up" : "text-down"}`}>{pct(r.price_change_h1, 1, true)}</td>
                  <td className={`px-2 text-right font-bold ${scoreColor(r.score)}`}>{r.score === null ? "—" : r.score.toFixed(0)}</td>
                  <td className={`px-3 text-[13px] whitespace-nowrap ${STATE_TONE[r.state] ?? "text-muted"}`}>{humanize(r.state)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ scout
export function ScoutPanel({ d, onSelect }: { d: Dashboard | null; onSelect?: (sel: SelectedToken) => void }) {
  const scout = d?.agents.find((a) => a.name === "SCOUT") as Record<string, unknown> | undefined;
  const st = d?.status;
  const scan = d?.config?.scan_interval_seconds as number | undefined;
  const opps = useMemo(() => {
    const byMint = new Map<string, AnalystRow>();
    for (const a of d?.analyst ?? []) {
      const prev = byMint.get(a.mint);
      if (!prev || a.score > prev.score) byMint.set(a.mint, a);
    }
    return Array.from(byMint.values()).sort((a, b) => b.score - a.score);
  }, [d?.analyst]);

  function openCandidate(a: AnalystRow) {
    if (!onSelect) return;
    const flow = d?.market_flow.find((m) => m.mint === a.mint);
    if (flow) {
      onSelect({ kind: "flow", row: flow });
      return;
    }
    onSelect({
      kind: "flow",
      row: {
        opportunity_id: a.id,
        mint: a.mint,
        symbol: a.symbol,
        state: a.tier,
        score: a.score,
        tier: a.tier,
        discovered_at: a.at,
        source: "analyst",
        age_minutes: null,
        price_usd: null,
        liquidity_usd: null,
        market_cap_usd: null,
        volume_h1: null,
        volume_h24: null,
        price_change_h1: null,
      },
    });
  }

  return (
    <Panel title="Scout" note="Finds new coins on every scan">
      {!d ? <Empty>Loading…</Empty> : (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2">
            <Stat label="Scans" value={st?.scan_count ?? 0} sub={st?.scan_paused ? "paused" : `every ${scan ?? "?"}s`} />
            <Stat label="Last scan" value={ago(st?.last_scan_at)} />
            <Stat label="Discovered" value={(scout?.last_discovered as number | undefined) ?? "n/a"} sub={`${(scout?.last_candidates as number | undefined) ?? 0} analysed`} />
          </div>
          <div>
            <div className="mb-1 flex items-center justify-between text-[12px] text-muted">
              <span>Best scores right now</span>
              <span className={st?.autonomous ? "text-up" : "text-caution"}>
                {st?.autonomous ? "Trades automatically" : "Signals only"}
              </span>
            </div>
            {opps.length === 0 ? <div className="text-[13px] text-muted">Waiting for a token to pass Filter &amp; get scored…</div> : (
              <ul className="space-y-1">
                {opps.slice(0, 6).map((o) => (
                  <li
                    key={o.id}
                    onClick={() => openCandidate(o)}
                    className="flex cursor-pointer items-center justify-between rounded px-1.5 py-0.5 text-[13px] transition hover:bg-ink-700/60"
                  >
                    <span className="font-semibold text-bone">{o.symbol ?? "?"}</span>
                    <span className={`num font-bold ${scoreColor(o.score)}`}>{o.score.toFixed(1)}</span>
                    {st?.strategy !== "SNIPE" && <Badge kind={o.tier}>{o.tier}</Badge>}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ filter
export function FilterPanel({ f, onOpen }: { f: Dashboard["filter"] | undefined; onOpen?: (mint: string, symbol: string | null) => void }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <Panel title="Safety checks" note="Can the coin be sold, is it real" right={f && (
      <div className="num flex gap-3 text-[13px]">
        <span className="text-up">{f.counts.PASS ?? 0} passed</span>
        <span className="text-down">{f.counts.REJECT ?? 0} rejected</span>
        <span className="text-caution">{f.counts.REVIEW ?? 0} to review</span>
      </div>
    )} bodyClass="p-0">
      {!f ? <Empty>Loading…</Empty> : f.recent.length === 0 ? <Empty>No security checks yet.</Empty> : (
        <ul className="scroll-thin max-h-[70vh] divide-y divide-line/60 overflow-auto">
          {f.recent.map((r: FilterRow) => (
            <li key={r.id} className="px-4 py-2.5">
              <div className="flex w-full items-center gap-2">
                <Badge kind={r.verdict}>{r.verdict}</Badge>
                <CoinLink mint={r.mint} symbol={r.symbol ?? short(r.mint)} onOpen={onOpen} className="shrink-0 text-[13px] font-semibold text-bone" />
                <button className="min-w-0 flex-1 truncate text-left text-[13px] text-muted hover:text-bone" onClick={() => setOpen(open === r.id ? null : r.id)} aria-expanded={open === r.id}>
                  {r.reasons[0] ?? "no rejection rule fired on available data"}
                </button>
              </div>
              {open === r.id && (
                <div className="mt-1.5 space-y-1 pl-1 text-[12px]">
                  {r.reasons.map((x, i) => <div key={i} className="text-down/90">• {x}</div>)}
                  {r.risk_indicators.map((x, i) => <div key={i} className="text-caution/80">△ {x}</div>)}
                  {r.unavailable.length > 0 && <div className="text-muted">Unavailable: {r.unavailable.join(", ")}</div>}
                  <div className="num text-faint">{Object.entries(r.facts).map(([k, v]) => `${k}=${v === null ? "none" : String(v)}`).join(" · ")}</div>
                  <div className="text-faint italic">A PASS is not a safety guarantee.</div>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ analyst
const FACTOR_LABEL: Record<string, string> = {
  momentum: "Momentum", volume_growth: "Volume growth", liquidity: "Liquidity", market_cap: "Market cap", buy_pressure: "Buy pressure",
  trade_activity: "Activity (proxy)", holder_distribution: "Holder distrib.", holder_growth: "Holder growth", volatility: "Volatility",
  token_age: "Token age", smart_wallets: "Smart wallets",
};

export function AnalystPanel({ rows, snipe = false, onOpen }: { rows: AnalystRow[] | undefined; snipe?: boolean; onOpen?: (mint: string, symbol: string | null) => void }) {
  const [sel, setSel] = useState(0);
  const a = rows?.[Math.min(sel, (rows?.length ?? 1) - 1)];
  return (
    <Panel title="Coin scores" note={snipe ? "Shown for reference: in Snipe mode the profile rules decide, not this score" : "A trade needs the minimum score"} right={rows && rows.length > 0 && (
      <select className="rounded border border-line bg-ink-850 px-1 py-0.5 text-[12px] text-muted" value={sel} onChange={(e) => setSel(Number(e.target.value))} aria-label="Select analysis">
        {rows.map((r, i) => <option key={r.id} value={i}>{r.symbol} · {r.score.toFixed(0)}</option>)}
      </select>
    )}>
      {!rows ? <Empty>Loading…</Empty> : !a ? <Empty>No analyses yet — only tokens that pass the Filter are scored.</Empty> : (
        <div className="space-y-2">
          <div className="flex items-end justify-between">
            <div>
              <CoinLink mint={a.mint} symbol={a.symbol} onOpen={onOpen} className="text-sm font-bold text-bone" />
              <div className="text-[12px] text-faint">{short(a.mint)} · {ago(a.at)}</div>
            </div>
            <div className="text-right">
              <div className={`num text-3xl leading-none font-semibold ${scoreColor(a.score)}`}>{a.score.toFixed(1)}</div>
              <div className="mt-1 flex items-center justify-end gap-1">{snipe ? null : <Badge kind={a.tier}>{a.tier}</Badge>}<span className="num text-[12px] text-faint">conf {(a.confidence * 100).toFixed(0)}%</span></div>
            </div>
          </div>
          <div className="space-y-1">
            {Object.values(a.factors).filter((f) => f.weight > 0 || f.score !== null).map((f) => (
              <div key={f.name} className="grid grid-cols-[96px_1fr_34px] items-center gap-2 text-[12px]" title={f.note}>
                <span className="truncate text-muted">{FACTOR_LABEL[f.name] ?? f.name}</span>
                {f.score === null ? <span className="text-faint italic">data unavailable</span> : (
                  <div className="h-1.5 overflow-hidden rounded bg-ink-700"><div className="h-full rounded bg-cyanx" style={{ width: `${f.score}%` }} /></div>
                )}
                <span className="num text-right text-muted">{f.score === null ? "—" : f.score.toFixed(0)}</span>
              </div>
            ))}
          </div>
          <p className="text-[12px] leading-relaxed text-muted">{a.explanation}</p>
          {a.ai_review && (
            <div className="rounded border border-ai/30 bg-ai/5 px-2 py-1 text-[12px] text-ai">
              AI advisor: {a.ai_review.status === "ok" ? (a.ai_review.veto ? `VETO — ${(a.ai_review.concerns ?? []).join("; ")}` : a.ai_review.summary) : `unavailable (${a.ai_review.error})`}
            </div>
          )}
          {a.warnings.length > 0 && <details className="text-[12px] text-caution/80"><summary className="cursor-pointer">{a.warnings.length} data warning(s)</summary>{a.warnings.map((w, i) => <div key={i}>• {w}</div>)}</details>}
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ risk
export function RiskPanel({ r }: { r: Dashboard["risk"] | undefined }) {
  return (
    <Panel title="Risk limits" right={r?.halted ? <Badge kind="HALTED">Halted</Badge> : r ? <Badge kind="OK">Active</Badge> : null}>
      {!r ? <Empty>Loading…</Empty> : r.unavailable ? <Empty>Risk data unavailable ({r.unavailable}).</Empty> : (
        <div className="space-y-4 text-[14px]">
          <div>
            <div className="mb-1 flex justify-between"><span className="text-muted">Money in open trades</span><span className="num text-bone">{pct(r.exposure_pct)} of {pct(r.max_exposure_pct, 0)}</span></div>
            <Meter value={r.exposure_pct} max={r.max_exposure_pct} label="Portfolio exposure" />
          </div>
          <div>
            <div className="mb-1 flex justify-between"><span className="text-muted">Lost today</span><span className="num text-bone">{pct(r.daily_drawdown_pct, 2)} of {pct(r.max_daily_drawdown_pct, 1)}</span></div>
            <Meter value={r.daily_drawdown_pct} max={r.max_daily_drawdown_pct} label="Daily drawdown" />
          </div>
          <div className="grid grid-cols-3 gap-2">
            <Stat label="Can still invest" value={usd(r.exposure_capacity_usd)} />
            <Stat label="Free slots" value={`${r.positions_capacity} of ${r.max_open_positions}`} />
            <Stat label="Losses in a row" value={`${r.consecutive_losses} of ${r.max_consecutive_losses}`} tone={(r.consecutive_losses ?? 0) > 0 ? "down" : undefined} />
          </div>
          <dl className="num grid grid-cols-2 gap-x-6 gap-y-1.5 border-t border-line pt-4 text-[14px]">
            <div className="flex justify-between"><dt className="text-muted">Stop-loss</dt><dd>{r.stop_loss_enabled === false ? "Off" : `-${r.stop_loss_pct}%`}</dd></div>
            <div className="flex justify-between"><dt className="text-muted">Target</dt><dd>+{r.take_profit_pct}%</dd></div>
            <div className="flex justify-between"><dt className="text-muted">Trailing from</dt><dd>+{r.trailing_activation_pct}%</dd></div>
            <div className="flex justify-between"><dt className="text-muted">Trade size</dt><dd>{r.max_position_pct}%</dd></div>
          </dl>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ logger
const LVL: Record<string, string> = { INFO: "text-cyanx", WARNING: "text-caution", ERROR: "text-down", CRITICAL: "text-down font-bold", DEBUG: "text-faint" };

export function LoggerPanel({ logs }: { logs: LogRow[] | undefined }) {
  const [agent, setAgent] = useState("ALL");
  const [level, setLevel] = useState("ALL");
  const agents = useMemo(() => Array.from(new Set((logs ?? []).map((l) => l.agent))).sort(), [logs]);
  const rows = (logs ?? []).filter((l) => (agent === "ALL" || l.agent === agent) && (level === "ALL" || l.level === level));
  return (
    <Panel title="Event log" bodyClass="p-0" right={
      <div className="flex gap-1">
        <select aria-label="Filter by agent" className="rounded-md bg-ink-950 px-2 py-1 text-[13px] text-bone" value={agent} onChange={(e) => setAgent(e.target.value)}>
          <option>ALL</option>{agents.map((a) => <option key={a}>{a}</option>)}
        </select>
        <select aria-label="Filter by level" className="rounded-md bg-ink-950 px-2 py-1 text-[13px] text-bone" value={level} onChange={(e) => setLevel(e.target.value)}>
          {["ALL", "INFO", "WARNING", "ERROR", "CRITICAL"].map((l) => <option key={l}>{l}</option>)}
        </select>
      </div>
    }>
      {!logs ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No events.</Empty> : (
        <ol className="scroll-thin num max-h-[420px] overflow-auto px-3 py-1.5 text-[13px] leading-[1.6]" aria-live="polite">
          {rows.map((l) => (
            <li key={l.id} className="flex gap-2">
              <span className="shrink-0 text-faint">{time(l.at)}</span>
              <span className={`w-16 shrink-0 ${LVL[l.level] ?? "text-muted"}`}>{humanize(l.level)}</span>
              <span className="hidden w-24 shrink-0 text-muted sm:block">{humanize(l.agent)}</span>
              <span className="min-w-0 break-words text-bone">{l.message}</span>
            </li>
          ))}
        </ol>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ performance
export function PerformancePanel({ d }: { d: Dashboard | null }) {
  const p = d?.performance;
  return (
    <Panel title="Performance" note={`Closed ${d?.portfolio.mode === "LIVE" ? "live" : "paper"} trades since the account started`}>
      {!p ? <Empty>Loading…</Empty> : (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
            <Stat label="Trades" value={p.total_trades} sub={`${p.wins}W / ${p.losses}L`} />
            <Stat label="Win rate" value={p.win_rate === null ? "n/a" : pct(p.win_rate * 100, 1)} />
            <Stat label="Realized" value={signedUsd(p.realized_pnl_usd)} tone={p.realized_pnl_usd >= 0 ? "up" : "down"} />
            <Stat label="Unrealized" value={signedUsd(p.unrealized_pnl_usd ?? null)} tone={(p.unrealized_pnl_usd ?? 0) >= 0 ? "up" : "down"} />
            <Stat label="Profit factor" value={p.profit_factor === null ? "n/a" : typeof p.profit_factor === "number" ? p.profit_factor.toFixed(2) : "no losses"} />
            <Stat label="Deepest fall" value={p.max_drawdown_equity_pct === null ? "n/a" : pct(p.max_drawdown_equity_pct, 2)} tone="down" sub={`fees ${usd(p.total_fees_usd)}`} />
          </div>
          <div className="grid grid-cols-2 gap-2 text-[13px]">
            <div className="rounded border border-line/70 bg-ink-900/50 px-2 py-1"><span className="text-faint">Best </span><span className="num text-up">{p.best_trade ? `${p.best_trade.symbol} ${signedUsd(p.best_trade.pnl_usd)}` : "n/a"}</span></div>
            <div className="rounded border border-line/70 bg-ink-900/50 px-2 py-1"><span className="text-faint">Worst </span><span className="num text-down">{p.worst_trade ? `${p.worst_trade.symbol} ${signedUsd(p.worst_trade.pnl_usd)}` : "n/a"}</span></div>
          </div>
          <EquityCurve points={d?.equity_curve ?? []} />
          <p className="text-[12px] text-faint">Paper-trading results do not predict live profitability.</p>
          {d?.status.paper_model && (
            <p className="text-[12px] text-faint" data-testid="paper-model">
              How paper fills are simulated: {d.status.paper_model.quote_source}; then {d.status.paper_model.extra_slippage_bps} bps extra
              slippage and {(d.status.paper_model.network_fee_lamports / 1e9).toFixed(6)} SOL fees per swap
              {d.status.paper_model.execution_delay_ms > 0 ? `, re-quoted after ${d.status.paper_model.execution_delay_ms} ms (worse quote kept)` : ", no execution delay"}
              {d.status.paper_model.swap_failure_pct > 0 ? `, ${d.status.paper_model.swap_failure_pct}% of swaps fail` : ""}. Entries above{" "}
              {d.status.paper_model.max_price_impact_pct}% price impact are refused. Partial fills: {d.status.paper_model.partial_fills}.
            </p>
          )}
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ proposals (approval mode)
export function ProposalsPanel({ rows, mode, onChanged }: { rows: Proposal[] | undefined; mode: string | undefined; onChanged: () => void }) {
  const [busy, setBusy] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  if (mode !== "APPROVAL" && (!rows || rows.length === 0)) return null;
  async function decide(id: number, d: "approve" | "reject") {
    setBusy(id);
    try {
      const r = await api<{ status: string; reasons?: string[] }>(`proposals/${id}/${d}`, { method: "POST" });
      setMsg(`#${id}: ${r.status}${r.reasons ? ` — ${r.reasons.join("; ")}` : ""}`);
    } catch (e) {
      setMsg(`#${id}: ${(e as Error).message}`);
    } finally {
      setBusy(null);
      onChanged();
    }
  }
  return (
    <Panel title="Trades waiting for your approval">
      {msg && <div className="mb-2 text-[12px] text-muted" role="status">{msg}</div>}
      {!rows || rows.length === 0 ? <Empty>No pending proposals.</Empty> : (
        <ul className="space-y-1.5">
          {rows.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-2 rounded border border-line/70 bg-ink-900/50 px-2 py-1.5 text-[13px]">
              <Badge kind="APPROVAL">#{p.id}</Badge>
              <span className="font-semibold text-bone">{p.side} {p.symbol}</span>
              <span className="num text-muted">{usd(p.size_usd)}</span>
              <span className="text-[12px] text-faint">exec {p.mode} · expires {time(p.expires_at)}</span>
              <span className="ml-auto flex gap-1">
                <button disabled={busy === p.id} onClick={() => decide(p.id, "approve")} className="rounded-md bg-neon px-3 py-1.5 text-[13px] font-medium text-ink-950 hover:brightness-110 disabled:opacity-40">Approve</button>
                <button disabled={busy === p.id} onClick={() => decide(p.id, "reject")} className="rounded-md bg-ink-700 px-3 py-1.5 text-[13px] text-bone disabled:opacity-40">Reject</button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-[12px] text-faint">Approving re-runs every risk check with fresh market data before execution.</p>
    </Panel>
  );
}

// ------------------------------------------------------------------ integrations
export function IntegrationsPanel({ rows }: { rows: Integration[] | undefined }) {
  return (
    <Panel title="Data connections">
      {!rows ? <Empty>Loading…</Empty> : (
        <ul className="space-y-1 text-[13px]">
          {rows.map((i) => (
            <li key={i.name} className="flex items-center gap-2" title={i.last_error ?? undefined}>
              <Badge kind={i.status}>{i.status === "UNCONFIGURED" ? "Needs a key" : i.status}</Badge>
              <span className="text-bone">{i.name}</span>
              <span className="num ml-auto text-[12px] text-faint">{i.latency_ms !== null ? `${i.latency_ms} ms, ` : ""}{i.success_count} ok, {i.error_count} failed</span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
