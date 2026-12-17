"use client";

import { useMemo, useState } from "react";
import { api } from "@/lib/api";
import { age, ago, pct, price, scoreColor, short, signedUsd, time, usd } from "@/lib/format";
import type { AnalystRow, Dashboard, FilterRow, FlowRow, Integration, LogRow, PositionRow, Proposal, PumpFeedRow } from "@/lib/types";
import type { SelectedToken } from "./TokenDetailModal";
import { EquityCurve } from "./EquityCurve";
import { Badge, Empty, Meter, Panel, Stat } from "./ui";

const STATE_TONE: Record<string, string> = {
  FILTER_REJECTED: "text-red-300",
  FILTER_REVIEW: "text-amber-300",
  SCORE_REJECTED: "text-slate-400",
  WATCHLIST: "text-amber-300",
  OPPORTUNITY: "text-emerald-300",
  RISK_REJECTED: "text-red-300",
  AWAITING_APPROVAL: "text-amber-200",
  POSITION_OPEN: "text-cyanx",
  POSITION_CLOSED: "text-slate-300",
  EXECUTION_FAILED: "text-red-300",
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
      title="Live Market Flow"
      accent="cyan"
      right={
        <div className="flex items-center gap-1.5 text-[10px]">
          <button
            type="button"
            onClick={() => setView("pipeline")}
            className={`rounded px-2 py-0.5 font-medium transition ${view === "pipeline" ? "bg-cyanx/25 text-cyan-200 ring-1 ring-cyanx/40" : "text-slate-300 hover:text-white"}`}
          >
            Pipeline {rows ? `(${rows.length})` : ""}
          </button>
          <button
            type="button"
            onClick={() => setView("pump")}
            className={`rounded px-2 py-0.5 font-medium transition ${view === "pump" ? "bg-emerald-500/25 text-emerald-200 ring-1 ring-emerald-400/40" : "text-slate-300 hover:text-white"}`}
          >
            Pump.fun Live ({pumpCount})
          </button>
        </div>
      }
      bodyClass="p-0"
    >
      {view === "pump" ? (
        !pumpFeed ? <Empty>Loading…</Empty> : pumpFeed.length === 0 ? <Empty>Waiting for live PumpPortal WebSocket events…</Empty> : (
          <div className="scroll-thin max-h-[360px] overflow-auto">
            <table className="w-full text-left text-[11px]">
              <thead className="sticky top-0 bg-ink-850 text-[10px] tracking-wider text-slate-400 uppercase">
                <tr>
                  <th className="px-3 py-1.5">Token</th><th className="px-2">Event</th><th className="px-2">Pool</th>
                  <th className="px-2 text-right">MCap (SOL)</th><th className="px-2 text-right">Init Buy (SOL)</th><th className="px-3 text-right">Seen</th>
                </tr>
              </thead>
              <tbody className="num">
                {pumpFeed.map((p, idx) => (
                  <tr
                    key={`${p.mint}-${p.received_at}-${idx}`}
                    onClick={() => onSelect?.({ kind: "pump", row: p })}
                    className="cursor-pointer border-t border-line/70 transition hover:bg-ink-700/60"
                  >
                    <td className="px-3 py-1.5">
                      <div className="font-semibold text-white">{p.symbol ?? p.name ?? "?"} <span className="font-normal text-slate-300">{p.name && p.symbol ? p.name : ""}</span></div>
                      <div className="text-[10px] text-slate-400" title={p.mint}>{short(p.mint)}</div>
                    </td>
                    <td className="px-2">
                      <span className={`rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${p.tx_type === "migrate" ? "bg-purple-500/25 text-purple-200" : "bg-emerald-500/25 text-emerald-200"}`}>
                        {p.tx_type}
                      </span>
                    </td>
                    <td className="px-2 text-slate-200">{p.pool}</td>
                    <td className="px-2 text-right text-slate-200">{p.market_cap_sol === null ? "—" : p.market_cap_sol.toFixed(2)}</td>
                    <td className="px-2 text-right text-slate-200">{p.sol_amount === null ? "—" : p.sol_amount.toFixed(3)}</td>
                    <td className="px-3 text-right text-slate-300">{ago(p.received_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      ) : !rows ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No tokens discovered yet. The Scout runs on the configured scan interval.</Empty> : (
        <div className="scroll-thin max-h-[360px] overflow-auto">
          <table className="w-full text-left text-[11px]">
            <thead className="sticky top-0 bg-ink-850 text-[10px] tracking-wider text-slate-400 uppercase">
              <tr>
                <th className="px-3 py-1.5">Token</th><th className="px-2">Age</th><th className="px-2 text-right">MCap</th>
                <th className="px-2 text-right">Liquidity</th><th className="px-2 text-right">Vol 1h</th><th className="px-2 text-right">1h</th>
                <th className="px-2 text-right">Score</th><th className="px-3">State</th>
              </tr>
            </thead>
            <tbody className="num">
              {rows.map((r) => (
                <tr
                  key={r.opportunity_id}
                  onClick={() => onSelect?.({ kind: "flow", row: r })}
                  className="cursor-pointer border-t border-line/70 transition hover:bg-ink-700/60"
                >
                  <td className="px-3 py-1.5">
                    <div className="font-semibold text-white">{r.symbol ?? "?"}</div>
                    <div className="text-[10px] text-slate-400" title={r.mint}>{short(r.mint)} · {ago(r.discovered_at)}</div>
                  </td>
                  <td className="px-2 text-slate-200">{age(r.age_minutes)}</td>
                  <td className="px-2 text-right text-slate-200">{usd(r.market_cap_usd)}</td>
                  <td className="px-2 text-right text-slate-200">{usd(r.liquidity_usd)}</td>
                  <td className="px-2 text-right text-slate-200">{usd(r.volume_h1)}</td>
                  <td className={`px-2 text-right ${r.price_change_h1 === null ? "text-slate-400" : r.price_change_h1 >= 0 ? "text-emerald-400" : "text-red-400"}`}>{pct(r.price_change_h1, 1, true)}</td>
                  <td className={`px-2 text-right font-bold ${scoreColor(r.score)}`}>{r.score === null ? "—" : r.score.toFixed(0)}</td>
                  <td className={`px-3 text-[10px] font-medium ${STATE_TONE[r.state] ?? "text-slate-300"}`}>{r.state.replaceAll("_", " ")}</td>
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
    <Panel title="Scout · Candidate Output" code="01" accent="cyan">
      {!d ? <Empty>Loading…</Empty> : (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2">
            <Stat label="Scans" value={st?.scan_count ?? 0} sub={st?.scan_paused ? "paused" : `every ${scan ?? "?"}s`} />
            <Stat label="Last scan" value={ago(st?.last_scan_at)} />
            <Stat label="Discovered" value={(scout?.last_discovered as number | undefined) ?? "n/a"} sub={`${(scout?.last_candidates as number | undefined) ?? 0} analysed`} />
          </div>
          <div>
            <div className="mb-1 flex items-center justify-between text-[10px] tracking-wider text-slate-400 uppercase">
              <span>Top Agent Candidates</span>
              <span className={st?.autonomous ? "text-emerald-300" : "text-amber-300"}>
                {st?.autonomous ? "Auto-trade ON" : "Signal-only"}
              </span>
            </div>
            {opps.length === 0 ? <div className="text-[11px] text-slate-400">Waiting for a token to pass Filter &amp; get scored…</div> : (
              <ul className="space-y-1">
                {opps.slice(0, 6).map((o) => (
                  <li
                    key={o.id}
                    onClick={() => openCandidate(o)}
                    className="flex cursor-pointer items-center justify-between rounded px-1.5 py-0.5 text-[11px] transition hover:bg-ink-700/60"
                  >
                    <span className="font-semibold text-white">{o.symbol ?? "?"}</span>
                    <span className={`num font-bold ${scoreColor(o.score)}`}>{o.score.toFixed(1)}</span>
                    <Badge kind={o.tier}>{o.tier === "REJECT" ? "TOP PASS" : o.tier}</Badge>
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
export function FilterPanel({ f }: { f: Dashboard["filter"] | undefined }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <Panel title="Filter · Security" code="02" accent="up" right={f && (
      <div className="num flex gap-2 text-[10px]">
        <span className="text-emerald-300">{f.counts.PASS ?? 0} pass</span>
        <span className="text-red-300">{f.counts.REJECT ?? 0} rej</span>
        <span className="text-amber-300">{f.counts.REVIEW ?? 0} rev</span>
      </div>
    )} bodyClass="p-0">
      {!f ? <Empty>Loading…</Empty> : f.recent.length === 0 ? <Empty>No security checks yet.</Empty> : (
        <ul className="scroll-thin max-h-[300px] divide-y divide-line/60 overflow-auto">
          {f.recent.map((r: FilterRow) => (
            <li key={r.id} className="px-3 py-1.5">
              <button className="flex w-full items-center gap-2 text-left" onClick={() => setOpen(open === r.id ? null : r.id)} aria-expanded={open === r.id}>
                <Badge kind={r.verdict}>{r.verdict}</Badge>
                <span className="text-[11px] font-semibold text-slate-200">{r.symbol ?? short(r.mint)}</span>
                <span className="truncate text-[10px] text-slate-500">{r.reasons[0] ?? "no rejection rule fired on available data"}</span>
              </button>
              {open === r.id && (
                <div className="mt-1.5 space-y-1 pl-1 text-[10px]">
                  {r.reasons.map((x, i) => <div key={i} className="text-red-200/90">• {x}</div>)}
                  {r.risk_indicators.map((x, i) => <div key={i} className="text-amber-200/80">△ {x}</div>)}
                  {r.unavailable.length > 0 && <div className="text-slate-400">Unavailable: {r.unavailable.join(", ")}</div>}
                  <div className="num text-slate-500">{Object.entries(r.facts).map(([k, v]) => `${k}=${v === null ? "none" : String(v)}`).join(" · ")}</div>
                  <div className="text-slate-500 italic">A PASS is not a safety guarantee.</div>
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

export function AnalystPanel({ rows }: { rows: AnalystRow[] | undefined }) {
  const [sel, setSel] = useState(0);
  const a = rows?.[Math.min(sel, (rows?.length ?? 1) - 1)];
  return (
    <Panel title="Analyst · AI Scoring" code="03" accent="ai" right={rows && rows.length > 0 && (
      <select className="rounded border border-line bg-ink-850 px-1 py-0.5 text-[10px] text-slate-300" value={sel} onChange={(e) => setSel(Number(e.target.value))} aria-label="Select analysis">
        {rows.map((r, i) => <option key={r.id} value={i}>{r.symbol} · {r.score.toFixed(0)}</option>)}
      </select>
    )}>
      {!rows ? <Empty>Loading…</Empty> : !a ? <Empty>No analyses yet — only tokens that pass the Filter are scored.</Empty> : (
        <div className="space-y-2">
          <div className="flex items-end justify-between">
            <div>
              <div className="text-sm font-bold text-slate-100">{a.symbol}</div>
              <div className="text-[10px] text-slate-500">{short(a.mint)} · {ago(a.at)}</div>
            </div>
            <div className="text-right">
              <div className={`num text-3xl leading-none font-black ${scoreColor(a.score)}`}>{a.score.toFixed(1)}</div>
              <div className="mt-1 flex items-center justify-end gap-1"><Badge kind={a.tier}>{a.tier}</Badge><span className="num text-[10px] text-slate-500">conf {(a.confidence * 100).toFixed(0)}%</span></div>
            </div>
          </div>
          <div className="space-y-1">
            {Object.values(a.factors).filter((f) => f.weight > 0 || f.score !== null).map((f) => (
              <div key={f.name} className="grid grid-cols-[96px_1fr_34px] items-center gap-2 text-[10px]" title={f.note}>
                <span className="truncate text-slate-400">{FACTOR_LABEL[f.name] ?? f.name}</span>
                {f.score === null ? <span className="text-slate-600 italic">data unavailable</span> : (
                  <div className="h-1.5 overflow-hidden rounded bg-ink-700"><div className="h-full bg-gradient-to-r from-ai to-neon" style={{ width: `${f.score}%` }} /></div>
                )}
                <span className="num text-right text-slate-300">{f.score === null ? "—" : f.score.toFixed(0)}</span>
              </div>
            ))}
          </div>
          <p className="text-[10px] leading-relaxed text-slate-400">{a.explanation}</p>
          {a.ai_review && (
            <div className="rounded border border-ai/30 bg-ai/5 px-2 py-1 text-[10px] text-fuchsia-200">
              AI advisor: {a.ai_review.status === "ok" ? (a.ai_review.veto ? `VETO — ${(a.ai_review.concerns ?? []).join("; ")}` : a.ai_review.summary) : `unavailable (${a.ai_review.error})`}
            </div>
          )}
          {a.warnings.length > 0 && <details className="text-[10px] text-amber-200/80"><summary className="cursor-pointer">{a.warnings.length} data warning(s)</summary>{a.warnings.map((w, i) => <div key={i}>• {w}</div>)}</details>}
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ executor
export function ExecutorPanel({ rows, onChanged }: { rows: PositionRow[] | undefined; onChanged: () => void }) {
  const [busy, setBusy] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function close(id: number) {
    if (!confirm("Close this position at market now?")) return;
    setBusy(id);
    setErr(null);
    try {
      await api(`positions/${id}/close`, { method: "POST" });
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
      onChanged();
    }
  }
  return (
    <Panel title="Executor · Positions" code="04" accent="neon" bodyClass="p-0" right={rows && <span className="text-[10px] text-slate-500">{rows.length} open</span>}>
      {err && <div className="px-3 pt-2 text-[10px] text-red-300" role="alert">{err}</div>}
      {!rows ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No open positions.</Empty> : (
        <div className="scroll-thin overflow-auto">
          <table className="w-full text-left text-[11px]">
            <thead className="bg-ink-850 text-[10px] tracking-wider text-slate-500 uppercase">
              <tr><th className="px-3 py-1.5">Token</th><th className="px-2 text-right">Entry</th><th className="px-2 text-right">Current</th><th className="px-2 text-right">Size</th><th className="px-2 text-right">uPnL</th><th className="px-2">Status</th><th className="px-2" /></tr>
            </thead>
            <tbody className="num">
              {rows.map((p) => (
                <tr key={p.id} className="border-t border-line/60">
                  <td className="px-3 py-1.5"><div className="font-semibold text-slate-100">{p.symbol}</div><div className="text-[10px] text-slate-500">{p.mode} · {ago(p.opened_at)}</div></td>
                  <td className="px-2 text-right text-slate-300">{price(p.entry_price_usd)}</td>
                  <td className="px-2 text-right text-slate-100" title={`updated ${ago(p.last_price_at)}`}>{price(p.last_price_usd)}</td>
                  <td className="px-2 text-right text-slate-300">{usd(p.cost_usd)}</td>
                  <td className={`px-2 text-right ${(p.unrealized_pnl_usd ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>{signedUsd(p.unrealized_pnl_usd)}<div className="text-[10px]">{pct(p.unrealized_pnl_pct, 1, true)}</div></td>
                  <td className="px-2"><Badge kind={p.status}>{p.status}</Badge>{p.trailing_active && <div className="text-[9px] text-cyanx">TRAILING</div>}</td>
                  <td className="px-2"><button disabled={busy === p.id || p.status !== "OPEN"} onClick={() => close(p.id)} className="rounded border border-line px-1.5 py-0.5 text-[10px] text-slate-300 hover:border-red-500/60 hover:text-red-300 disabled:opacity-40">Close</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ risk
export function RiskPanel({ r, positions }: { r: Dashboard["risk"] | undefined; positions: PositionRow[] | undefined }) {
  return (
    <Panel title="Risk Manager" code="05" accent="down" right={r?.halted ? <Badge kind="HALTED">HALTED</Badge> : r ? <Badge kind="OK">ARMED</Badge> : null}>
      {!r ? <Empty>Loading…</Empty> : r.unavailable ? <Empty>Risk data unavailable ({r.unavailable}).</Empty> : (
        <div className="space-y-2.5 text-[11px]">
          <div>
            <div className="mb-1 flex justify-between"><span className="text-slate-400">Exposure</span><span className="num text-slate-200">{pct(r.exposure_pct)} / {pct(r.max_exposure_pct, 0)}</span></div>
            <Meter value={r.exposure_pct} max={r.max_exposure_pct} label="Portfolio exposure" />
          </div>
          <div>
            <div className="mb-1 flex justify-between"><span className="text-slate-400">Daily drawdown</span><span className="num text-slate-200">{pct(r.daily_drawdown_pct, 2)} / {pct(r.max_daily_drawdown_pct, 1)}</span></div>
            <Meter value={r.daily_drawdown_pct} max={r.max_daily_drawdown_pct} label="Daily drawdown" />
          </div>
          <div className="grid grid-cols-3 gap-2">
            <Stat label="Risk capacity" value={usd(r.exposure_capacity_usd)} />
            <Stat label="Slots" value={`${r.positions_capacity}/${r.max_open_positions}`} />
            <Stat label="Loss streak" value={`${r.consecutive_losses}/${r.max_consecutive_losses}`} tone={(r.consecutive_losses ?? 0) > 0 ? "down" : undefined} />
          </div>
          <div className="num grid grid-cols-4 gap-1 rounded border border-line/70 bg-ink-900/60 p-1.5 text-center text-[10px]">
            <div><div className="text-slate-500">SL</div><div className="text-red-300">-{r.stop_loss_pct}%</div></div>
            <div><div className="text-slate-500">TP</div><div className="text-emerald-300">+{r.take_profit_pct}%</div></div>
            <div><div className="text-slate-500">TRAIL@</div><div className="text-cyanx">+{r.trailing_activation_pct}%</div></div>
            <div><div className="text-slate-500">SIZE</div><div className="text-slate-200">{r.max_position_pct}%</div></div>
          </div>
          {positions && positions.length > 0 && (
            <div className="space-y-0.5">
              {positions.map((p) => (
                <div key={p.id} className="num flex justify-between text-[10px]">
                  <span className="text-slate-300">{p.symbol}</span>
                  <span className="text-red-300">SL {price(p.trailing_active && p.trailing_stop_price_usd ? p.trailing_stop_price_usd : p.stop_loss_price_usd)}</span>
                  <span className="text-emerald-300">TP {price(p.take_profit_price_usd)}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ logger
const LVL: Record<string, string> = { INFO: "text-sky-300", WARNING: "text-amber-300", ERROR: "text-red-400", CRITICAL: "text-red-300 font-bold", DEBUG: "text-slate-500" };

export function LoggerPanel({ logs }: { logs: LogRow[] | undefined }) {
  const [agent, setAgent] = useState("ALL");
  const [level, setLevel] = useState("ALL");
  const agents = useMemo(() => Array.from(new Set((logs ?? []).map((l) => l.agent))).sort(), [logs]);
  const rows = (logs ?? []).filter((l) => (agent === "ALL" || l.agent === agent) && (level === "ALL" || l.level === level));
  return (
    <Panel title="Logger · Event Stream" code="06" accent="neon" bodyClass="p-0" right={
      <div className="flex gap-1">
        <select aria-label="Filter by agent" className="rounded border border-line bg-ink-850 px-1 text-[10px] text-slate-300" value={agent} onChange={(e) => setAgent(e.target.value)}>
          <option>ALL</option>{agents.map((a) => <option key={a}>{a}</option>)}
        </select>
        <select aria-label="Filter by level" className="rounded border border-line bg-ink-850 px-1 text-[10px] text-slate-300" value={level} onChange={(e) => setLevel(e.target.value)}>
          {["ALL", "INFO", "WARNING", "ERROR", "CRITICAL"].map((l) => <option key={l}>{l}</option>)}
        </select>
      </div>
    }>
      {!logs ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No events.</Empty> : (
        <ol className="scroll-thin num max-h-[320px] overflow-auto px-3 py-1.5 text-[10.5px] leading-[1.55]" aria-live="polite">
          {rows.map((l) => (
            <li key={l.id} className="flex gap-2">
              <span className="shrink-0 text-slate-600">{time(l.at)}</span>
              <span className={`w-14 shrink-0 ${LVL[l.level] ?? "text-slate-400"}`}>{l.level}</span>
              <span className="w-20 shrink-0 text-cyanx/80">{l.agent}</span>
              <span className="break-words text-slate-300">{l.message}</span>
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
    <Panel title="Performance" accent="up" right={<span className="text-[10px] text-slate-500">{d?.portfolio.mode ?? ""} · closed trades</span>}>
      {!p ? <Empty>Loading…</Empty> : (
        <div className="space-y-3">
          <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
            <Stat label="Trades" value={p.total_trades} sub={`${p.wins}W / ${p.losses}L`} />
            <Stat label="Win rate" value={p.win_rate === null ? "n/a" : pct(p.win_rate * 100, 1)} />
            <Stat label="Realized" value={signedUsd(p.realized_pnl_usd)} tone={p.realized_pnl_usd >= 0 ? "up" : "down"} />
            <Stat label="Unrealized" value={signedUsd(p.unrealized_pnl_usd ?? null)} tone={(p.unrealized_pnl_usd ?? 0) >= 0 ? "up" : "down"} />
            <Stat label="Profit factor" value={p.profit_factor === null ? "n/a" : typeof p.profit_factor === "number" ? p.profit_factor.toFixed(2) : "∞"} />
            <Stat label="Max DD" value={p.max_drawdown_equity_pct === null ? "n/a" : pct(p.max_drawdown_equity_pct, 2)} tone="down" sub={`fees ${usd(p.total_fees_usd)}`} />
          </div>
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            <div className="rounded border border-line/70 bg-ink-900/50 px-2 py-1"><span className="text-slate-500">Best </span><span className="num text-emerald-300">{p.best_trade ? `${p.best_trade.symbol} ${signedUsd(p.best_trade.pnl_usd)}` : "n/a"}</span></div>
            <div className="rounded border border-line/70 bg-ink-900/50 px-2 py-1"><span className="text-slate-500">Worst </span><span className="num text-red-300">{p.worst_trade ? `${p.worst_trade.symbol} ${signedUsd(p.worst_trade.pnl_usd)}` : "n/a"}</span></div>
          </div>
          <EquityCurve points={d?.equity_curve ?? []} />
          <p className="text-[10px] text-slate-500">Paper-trading results do not predict live profitability.</p>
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
    <Panel title="Trade Proposals · Awaiting Approval" accent="ai">
      {msg && <div className="mb-2 text-[10px] text-slate-400" role="status">{msg}</div>}
      {!rows || rows.length === 0 ? <Empty>No pending proposals.</Empty> : (
        <ul className="space-y-1.5">
          {rows.map((p) => (
            <li key={p.id} className="flex flex-wrap items-center gap-2 rounded border border-line/70 bg-ink-900/50 px-2 py-1.5 text-[11px]">
              <Badge kind="APPROVAL">#{p.id}</Badge>
              <span className="font-semibold text-slate-100">{p.side} {p.symbol}</span>
              <span className="num text-slate-300">{usd(p.size_usd)}</span>
              <span className="text-[10px] text-slate-500">exec {p.mode} · expires {time(p.expires_at)}</span>
              <span className="ml-auto flex gap-1">
                <button disabled={busy === p.id} onClick={() => decide(p.id, "approve")} className="rounded border border-emerald-500/60 px-2 py-0.5 text-[10px] text-emerald-300 hover:bg-emerald-500/10 disabled:opacity-40">Approve</button>
                <button disabled={busy === p.id} onClick={() => decide(p.id, "reject")} className="rounded border border-red-500/60 px-2 py-0.5 text-[10px] text-red-300 hover:bg-red-500/10 disabled:opacity-40">Reject</button>
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-2 text-[10px] text-slate-500">Approving re-runs every risk check with fresh market data before execution.</p>
    </Panel>
  );
}

// ------------------------------------------------------------------ integrations
export function IntegrationsPanel({ rows }: { rows: Integration[] | undefined }) {
  return (
    <Panel title="Integrations" accent="cyan">
      {!rows ? <Empty>Loading…</Empty> : (
        <ul className="space-y-1 text-[11px]">
          {rows.map((i) => (
            <li key={i.name} className="flex items-center gap-2" title={i.last_error ?? undefined}>
              <Badge kind={i.status}>{i.status === "UNCONFIGURED" ? "NEEDS CREDENTIALS" : i.status}</Badge>
              <span className="text-slate-200">{i.name}</span>
              <span className="num ml-auto text-[10px] text-slate-500">{i.latency_ms !== null ? `${i.latency_ms}ms · ` : ""}{i.success_count}✓ {i.error_count}✗</span>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
