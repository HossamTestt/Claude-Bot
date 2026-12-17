"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { age, ago, pct, price, scoreColor, short, usd } from "@/lib/format";
import type { Dashboard, FlowRow, PumpFeedRow } from "@/lib/types";
import { Badge } from "./ui";

interface CandlePoint {
  t: number;
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
}

interface TechnicalsData {
  signal: string;
  bounce_score: number;
  rsi_14: number | null;
  ema_9: number | null;
  ema_21: number | null;
  supports: number[];
  resistances: number[];
  nearest_support: number | null;
  nearest_resistance: number | null;
  dist_to_support_pct: number | null;
  dist_to_resistance_pct: number | null;
  summary: string;
  candles: CandlePoint[];
}

function TechnicalChart({ ta }: { ta: TechnicalsData }) {
  const cs = ta.candles;
  if (cs.length < 2) {
    return <div className="py-4 text-center text-[11px] text-slate-400">{ta.summary}</div>;
  }
  const W = 560;
  const H = 170;
  const pad = 10;
  const prices = cs.flatMap((c) => [c.h, c.l]).concat(ta.supports.slice(0, 2), ta.resistances.slice(0, 2));
  const minP = Math.min(...prices);
  const maxP = Math.max(...prices);
  const span = Math.max(maxP - minP, minP * 0.001, 1e-12);
  const y = (p: number) => H - pad - ((p - minP) / span) * (H - pad * 2);
  const step = (W - pad * 2) / cs.length;
  const bw = Math.max(2, Math.min(8, step * 0.62));

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-44 w-full rounded bg-ink-950/90">
      {ta.supports.slice(0, 2).map((s, i) => (
        <g key={`sup-${i}`}>
          <line x1={pad} y1={y(s)} x2={W - pad} y2={y(s)} stroke="#22c55e" strokeWidth="1" strokeDasharray="4 3" strokeOpacity="0.85" />
          <text x={pad + 4} y={Math.max(12, y(s) - 3)} fill="#4ade80" fontSize="9" fontFamily="monospace">
            S{i + 1} {price(s)}
          </text>
        </g>
      ))}
      {ta.resistances.slice(0, 2).map((r, i) => (
        <g key={`res-${i}`}>
          <line x1={pad} y1={y(r)} x2={W - pad} y2={y(r)} stroke="#ef4444" strokeWidth="1" strokeDasharray="4 3" strokeOpacity="0.85" />
          <text x={pad + 4} y={Math.min(H - 4, y(r) + 10)} fill="#f87171" fontSize="9" fontFamily="monospace">
            R{i + 1} {price(r)}
          </text>
        </g>
      ))}
      {cs.map((c, idx) => {
        const cx = pad + idx * step + step / 2;
        const up = c.c >= c.o;
        const color = up ? "#22c55e" : "#ef4444";
        const top = y(Math.max(c.o, c.c));
        const bot = y(Math.min(c.o, c.c));
        const bh = Math.max(1.5, bot - top);
        return (
          <g key={`${c.t}-${idx}`}>
            <line x1={cx} y1={y(c.h)} x2={cx} y2={y(c.l)} stroke={color} strokeWidth="1" />
            <rect x={cx - bw / 2} y={top} width={bw} height={bh} fill={color} rx="0.5" />
          </g>
        );
      })}
    </svg>
  );
}

export type SelectedToken =
  | { kind: "flow"; row: FlowRow }
  | { kind: "pump"; row: PumpFeedRow };

export function TokenDetailModal({
  selection,
  dashboard,
  onClose,
}: {
  selection: SelectedToken | null;
  dashboard: Dashboard | null;
  onClose: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [taState, setTaState] = useState<{ mint: string; data: TechnicalsData | null } | null>(null);

  const activeMint = selection?.row.mint ?? null;
  useEffect(() => {
    if (!activeMint) return;
    let cancelled = false;
    api<TechnicalsData>(`tokens/${activeMint}/technicals`)
      .then((res) => { if (!cancelled) setTaState({ mint: activeMint, data: res }); })
      .catch(() => { if (!cancelled) setTaState({ mint: activeMint, data: null }); });
    return () => { cancelled = true; };
  }, [activeMint]);

  const taLoading = Boolean(activeMint && taState?.mint !== activeMint);
  const ta = activeMint && taState?.mint === activeMint ? taState.data : null;

  useEffect(() => {
    if (!selection) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selection, onClose]);

  if (!selection) return null;

  const mint = selection.row.mint;
  const symbol = selection.row.symbol ?? "?";
  const name = selection.kind === "pump" ? (selection.row.name ?? symbol) : symbol;
  const filterMatch = dashboard?.filter.recent.find((f) => f.mint === mint);
  const analystMatch = dashboard?.analyst.find((a) => a.mint === mint);
  const flowMatch = selection.kind === "flow" ? selection.row : dashboard?.market_flow.find((m) => m.mint === mint);

  async function copyMint() {
    try {
      await navigator.clipboard.writeText(mint);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* ignore */
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={`Token details for ${symbol}`}
    >
      <div
        className="panel scroll-thin max-h-[88vh] w-full max-w-2xl overflow-y-auto border-cyanx/40 p-5 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-line pb-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-bold text-white">{symbol}</h2>
              {name !== symbol && <span className="text-xs text-slate-300">{name}</span>}
              {selection.kind === "flow" ? (
                <Badge kind={selection.row.tier ?? selection.row.state}>{selection.row.state.replaceAll("_", " ")}</Badge>
              ) : (
                <Badge kind={selection.row.tx_type === "migrate" ? "WATCHLIST" : "PASS"}>
                  {selection.row.tx_type.toUpperCase()} · {selection.row.pool}
                </Badge>
              )}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px]">
              <code className="rounded bg-ink-950 px-2 py-0.5 text-slate-300">{short(mint, 8)}</code>
              <button
                type="button"
                onClick={copyMint}
                className="rounded border border-line bg-ink-850 px-2 py-0.5 text-[10px] font-medium text-cyanx hover:border-cyanx/60"
              >
                {copied ? "Copied!" : "Copy Mint"}
              </button>
              <a href={`https://pump.fun/coin/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[10px] text-emerald-300 hover:border-emerald-400/60">
                Pump.fun ↗
              </a>
              <a href={`https://dexscreener.com/solana/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[10px] text-cyanx hover:border-cyanx/60">
                DexScreener ↗
              </a>
              <a href={`https://rugcheck.xyz/tokens/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[10px] text-amber-300 hover:border-amber-400/60">
                RugCheck ↗
              </a>
              <a href={`https://solscan.io/token/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[10px] text-slate-300 hover:border-slate-400">
                Solscan ↗
              </a>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-line px-2.5 py-1 text-xs font-bold text-slate-300 hover:border-slate-400 hover:text-white"
            aria-label="Close details"
          >
            ✕
          </button>
        </div>

        {/* Market snapshot */}
        <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[10px] uppercase text-slate-400">Price</div>
            <div className="num mt-0.5 text-sm font-semibold text-white">{flowMatch ? price(flowMatch.price_usd) : "—"}</div>
          </div>
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[10px] uppercase text-slate-400">Market Cap</div>
            <div className="num mt-0.5 text-sm font-semibold text-white">
              {flowMatch?.market_cap_usd != null
                ? usd(flowMatch.market_cap_usd)
                : selection.kind === "pump" && selection.row.market_cap_sol != null
                  ? `${selection.row.market_cap_sol.toFixed(2)} SOL`
                  : "—"}
            </div>
          </div>
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[10px] uppercase text-slate-400">Liquidity</div>
            <div className="num mt-0.5 text-sm font-semibold text-white">{flowMatch ? usd(flowMatch.liquidity_usd) : "—"}</div>
          </div>
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[10px] uppercase text-slate-400">Vol 1h / 1h Chg</div>
            <div className="num mt-0.5 text-sm font-semibold text-white">
              {flowMatch ? `${usd(flowMatch.volume_h1)} (${pct(flowMatch.price_change_h1, 1, true)})` : "—"}
            </div>
          </div>
        </div>

        {selection.kind === "pump" && (
          <div className="mt-3 rounded border border-emerald-500/30 bg-emerald-500/5 p-3 text-[11px] text-slate-200">
            <div className="font-semibold text-emerald-300">PumpPortal WebSocket Event</div>
            <div className="mt-1 flex flex-wrap gap-4 text-slate-300">
              <span>Seen: {ago(selection.row.received_at)}</span>
              <span>Init Buy: {selection.row.sol_amount != null ? `${selection.row.sol_amount.toFixed(3)} SOL` : "—"}</span>
              <span>Curve SOL: {selection.row.v_sol_in_bonding_curve != null ? `${selection.row.v_sol_in_bonding_curve.toFixed(2)} SOL` : "—"}</span>
              {flowMatch && <span>Age: {age(flowMatch.age_minutes)}</span>}
            </div>
          </div>
        )}

        {/* Technical Chart + Support / Resistance */}
        <div className="mt-4 rounded border border-line bg-ink-900/85 p-3">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-cyanx">Technicals · Support &amp; Resistance</span>
            {ta && (
              <div className="flex flex-wrap items-center gap-2 text-[10px]">
                <Badge kind={ta.signal === "BULLISH_BOUNCE" || ta.signal === "UPTREND" ? "PASS" : ta.signal === "AT_RESISTANCE" || ta.signal === "DOWNTREND" ? "REJECT" : "REVIEW"}>
                  {ta.signal}
                </Badge>
                <span className="num text-slate-200">Bounce: <b>{ta.bounce_score.toFixed(0)}/100</b></span>
                {ta.rsi_14 !== null && <span className="num text-slate-300">RSI: <b>{ta.rsi_14.toFixed(1)}</b></span>}
              </div>
            )}
          </div>
          {taLoading ? (
            <div className="py-6 text-center text-[11px] text-slate-400">Loading OHLCV &amp; Support/Resistance…</div>
          ) : ta ? (
            <>
              <TechnicalChart ta={ta} />
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-300">
                <span>{ta.summary}</span>
                <span className="num text-[10px] text-slate-400">
                  {ta.dist_to_support_pct !== null ? `Sup: -${ta.dist_to_support_pct}%` : ""}
                  {ta.dist_to_resistance_pct !== null ? ` · Res: +${ta.dist_to_resistance_pct}%` : ""}
                </span>
              </div>
            </>
          ) : (
            <div className="py-4 text-center text-[11px] text-slate-400">Technical chart unavailable for this token yet.</div>
          )}
        </div>

        {/* Filter Security Check */}
        <div className="mt-4 rounded border border-line bg-ink-900/80 p-3">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-emerald-300">02 · Security Filter</span>
            {filterMatch ? <Badge kind={filterMatch.verdict}>{filterMatch.verdict}</Badge> : <span className="text-[11px] text-slate-400">Not filtered yet</span>}
          </div>
          {filterMatch && (
            <div className="mt-2 space-y-1.5 text-[11px]">
              {filterMatch.reasons.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-slate-200">
                  {filterMatch.reasons.map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              )}
              {filterMatch.unavailable.length > 0 && (
                <div className="text-amber-300/90">Unavailable checks: {filterMatch.unavailable.join(", ")}</div>
              )}
            </div>
          )}
        </div>

        {/* Analyst Score */}
        <div className="mt-3 rounded border border-line bg-ink-900/80 p-3">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-purple-300">03 · Analyst Score</span>
            {analystMatch ? (
              <div className="flex items-center gap-2">
                <span className={`num text-sm font-bold ${scoreColor(analystMatch.score)}`}>{analystMatch.score.toFixed(1)} / 100</span>
                <Badge kind={analystMatch.tier}>{analystMatch.tier}</Badge>
              </div>
            ) : (
              <span className="text-[11px] text-slate-400">Not scored (must PASS filter first)</span>
            )}
          </div>
          {analystMatch && (
            <div className="mt-2 space-y-2 text-[11px]">
              <p className="text-slate-200">{analystMatch.explanation}</p>
              <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
                {Object.values(analystMatch.factors).map((f) => (
                  <div key={f.name} className="flex items-center justify-between rounded bg-ink-950/80 px-2 py-1">
                    <span className="text-slate-300">{f.name}</span>
                    <span className="num font-semibold text-white">{f.score === null ? "n/a" : f.score.toFixed(0)}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
