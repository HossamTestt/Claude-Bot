"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { age, ago, pct, price, scoreColor, short, time, usd } from "@/lib/format";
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
    return <div className="py-4 text-center text-[13px] text-muted">{ta.summary}</div>;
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
          <line x1={pad} y1={y(s)} x2={W - pad} y2={y(s)} stroke="var(--color-up)" strokeWidth="1" strokeDasharray="4 3" strokeOpacity="0.85" />
          <text x={pad + 4} y={Math.max(12, y(s) - 3)} fill="var(--color-up)" fontSize="9" fontFamily="monospace">
            S{i + 1} {price(s)}
          </text>
        </g>
      ))}
      {ta.resistances.slice(0, 2).map((r, i) => (
        <g key={`res-${i}`}>
          <line x1={pad} y1={y(r)} x2={W - pad} y2={y(r)} stroke="var(--color-down)" strokeWidth="1" strokeDasharray="4 3" strokeOpacity="0.85" />
          <text x={pad + 4} y={Math.min(H - 4, y(r) + 10)} fill="var(--color-down)" fontSize="9" fontFamily="monospace">
            R{i + 1} {price(r)}
          </text>
        </g>
      ))}
      {cs.map((c, idx) => {
        const cx = pad + idx * step + step / 2;
        const up = c.c >= c.o;
        const color = up ? "var(--color-up)" : "var(--color-down)";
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

/** Opens the detail view for any coin known only by its mint (safety checks, scores, positions, picked coins). */
export function coinSelection(d: Dashboard | null, mint: string, symbol: string | null): SelectedToken {
  const flow = d?.market_flow.find((m) => m.mint === mint);
  if (flow) return { kind: "flow", row: flow };
  const pump = d?.pump_feed?.find((p) => p.mint === mint);
  if (pump) return { kind: "pump", row: pump };
  return {
    kind: "flow",
    row: { opportunity_id: 0, mint, symbol, state: "", score: null, tier: null, discovered_at: null, source: null, age_minutes: null,
      price_usd: null, liquidity_usd: null, market_cap_usd: null, volume_h1: null, volume_h24: null, price_change_h1: null },
  };
}

/** A coin name that opens its details. */
export function CoinLink({ mint, symbol, onOpen, className = "" }: { mint: string; symbol: string | null; onOpen?: (mint: string, symbol: string | null) => void; className?: string }) {
  const label = symbol ?? `${mint.slice(0, 6)}…`;
  if (!onOpen) return <span className={className}>{label}</span>;
  return (
    <button type="button" onClick={(e) => { e.stopPropagation(); onOpen(mint, symbol); }} title="Open coin details"
      className={`${className} cursor-pointer underline decoration-dotted decoration-1 underline-offset-4 hover:text-neon focus-visible:text-neon`}>
      {label}
    </button>
  );
}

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
  const [pinMsg, setPinMsg] = useState<{ mint: string; ok: boolean; text: string } | null>(null);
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

  const snipe = dashboard?.status.strategy === "SNIPE";
  const pinned = dashboard?.status.pinned_scalp?.some((p) => p.mint === mint) ?? false;
  const DECISION_EVENTS = new Set(["snipe_reject", "snipe_pass", "snipe_signal", "snipe_no_signal", "trade_rejected", "trade_approved",
    "execution_failed", "position_opened", "position_closed", "token_reject", "token_review", "token_pass"]);
  const decisions = (dashboard?.logs ?? [])
    .filter((l) => DECISION_EVENTS.has(l.event) && symbol !== "?" && (l.message.startsWith(`${symbol}:`) || l.message.startsWith(`$${symbol.replace(/^\$/, "")}:`)))
    .slice(0, 4);

  async function pinScalp() {
    try {
      await api("scalp-targets", { method: "POST", body: { mint, symbol: symbol === "?" ? null : symbol, hours: 24 } });
      setPinMsg({ mint, ok: true, text: "Added. The bot checks this coin on every scan for the next 24 hours and scalps a healthy pullback that bounces." });
    } catch (e) {
      setPinMsg({ mint, ok: false, text: (e as Error).message });
    }
  }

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
              <h2 className="text-base font-bold text-bone">{symbol}</h2>
              {name !== symbol && <span className="text-[13px] text-muted">{name}</span>}
              {selection.kind === "flow" ? (
                <Badge kind={selection.row.tier ?? selection.row.state}>{selection.row.state.replaceAll("_", " ")}</Badge>
              ) : (
                <Badge kind={selection.row.tx_type === "migrate" ? "WATCHLIST" : "PASS"}>
                  {selection.row.tx_type.toUpperCase()} · {selection.row.pool}
                </Badge>
              )}
            </div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[13px]">
              <code className="rounded bg-ink-950 px-2 py-0.5 text-muted">{short(mint, 8)}</code>
              <button
                type="button"
                onClick={copyMint}
                className="rounded border border-line bg-ink-850 px-2 py-0.5 text-[12px] font-medium text-cyanx hover:border-cyanx/60"
              >
                {copied ? "Copied!" : "Copy Mint"}
              </button>
              <a href={`https://pump.fun/coin/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[12px] text-up hover:border-up/60">
                Pump.fun ↗
              </a>
              <a href={`https://dexscreener.com/solana/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[12px] text-cyanx hover:border-cyanx/60">
                DexScreener ↗
              </a>
              <a href={`https://rugcheck.xyz/tokens/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[12px] text-caution hover:border-caution/60">
                RugCheck ↗
              </a>
              <a href={`https://solscan.io/token/${mint}`} target="_blank" rel="noreferrer" className="rounded border border-line px-2 py-0.5 text-[12px] text-muted hover:border-muted">
                Solscan ↗
              </a>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              <button type="button" onClick={pinScalp} disabled={!snipe || pinned}
                className="rounded-lg bg-neon px-3.5 py-1.5 text-[13px] font-medium text-ink-950 hover:bg-neon/90 disabled:cursor-not-allowed disabled:opacity-50">
                {pinned ? "Picked for scalping" : "Scalp this coin"}
              </button>
              {!snipe && <span className="text-[12px] text-faint">Switch the strategy to Snipe in Settings to scalp a coin you pick.</span>}
              {pinMsg && pinMsg.mint === mint && <span className={`text-[13px] ${pinMsg.ok ? "text-up" : "text-down"}`} role="status">{pinMsg.text}</span>}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-line px-2.5 py-1 text-[13px] font-bold text-muted hover:border-muted hover:text-bone"
            aria-label="Close details"
          >
            ✕
          </button>
        </div>

        {/* Market snapshot */}
        <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[12px] text-muted">Price</div>
            <div className="num mt-0.5 text-sm font-semibold text-bone">{flowMatch ? price(flowMatch.price_usd) : "—"}</div>
          </div>
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[12px] text-muted">Market Cap</div>
            <div className="num mt-0.5 text-sm font-semibold text-bone">
              {flowMatch?.market_cap_usd != null
                ? usd(flowMatch.market_cap_usd)
                : selection.kind === "pump" && selection.row.market_cap_sol != null
                  ? `${selection.row.market_cap_sol.toFixed(2)} SOL`
                  : "—"}
            </div>
          </div>
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[12px] text-muted">Liquidity</div>
            <div className="num mt-0.5 text-sm font-semibold text-bone">{flowMatch ? usd(flowMatch.liquidity_usd) : "—"}</div>
          </div>
          <div className="rounded border border-line bg-ink-900/90 p-2.5">
            <div className="text-[12px] text-muted">Vol 1h / 1h Chg</div>
            <div className="num mt-0.5 text-sm font-semibold text-bone">
              {flowMatch ? `${usd(flowMatch.volume_h1)} (${pct(flowMatch.price_change_h1, 1, true)})` : "—"}
            </div>
          </div>
        </div>

        {selection.kind === "pump" && (
          <div className="mt-3 rounded border border-line bg-ink-800 p-3 text-[13px] text-bone">
            <div className="font-semibold text-up">PumpPortal WebSocket Event</div>
            <div className="mt-1 flex flex-wrap gap-4 text-muted">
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
            <span className="text-[13px] font-semibold text-cyanx">Technicals · Support &amp; Resistance</span>
            {ta && (
              <div className="flex flex-wrap items-center gap-2 text-[12px]">
                <Badge kind={ta.signal === "BULLISH_BOUNCE" || ta.signal === "UPTREND" ? "PASS" : ta.signal === "AT_RESISTANCE" || ta.signal === "DOWNTREND" ? "REJECT" : "REVIEW"}>
                  {ta.signal}
                </Badge>
                <span className="num text-bone">Bounce: <b>{ta.bounce_score.toFixed(0)}/100</b></span>
                {ta.rsi_14 !== null && <span className="num text-muted">RSI: <b>{ta.rsi_14.toFixed(1)}</b></span>}
              </div>
            )}
          </div>
          {taLoading ? (
            <div className="py-6 text-center text-[13px] text-muted">Loading OHLCV &amp; Support/Resistance…</div>
          ) : ta ? (
            <>
              <TechnicalChart ta={ta} />
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[13px] text-muted">
                <span>{ta.summary}</span>
                <span className="num text-[12px] text-muted">
                  {ta.dist_to_support_pct !== null ? `Sup: -${ta.dist_to_support_pct}%` : ""}
                  {ta.dist_to_resistance_pct !== null ? ` · Res: +${ta.dist_to_resistance_pct}%` : ""}
                </span>
              </div>
            </>
          ) : (
            <div className="py-4 text-center text-[13px] text-muted">Technical chart unavailable for this token yet.</div>
          )}
        </div>

        {/* Filter Security Check */}
        <div className="mt-4 rounded border border-line bg-ink-900/80 p-3">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-semibold text-up">02 · Security Filter</span>
            {filterMatch ? <Badge kind={filterMatch.verdict}>{filterMatch.verdict}</Badge> : <span className="text-[13px] text-muted">Not filtered yet</span>}
          </div>
          {filterMatch && (
            <div className="mt-2 space-y-1.5 text-[13px]">
              {filterMatch.reasons.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-bone">
                  {filterMatch.reasons.map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              )}
              {filterMatch.unavailable.length > 0 && (
                <div className="text-caution/90">Unavailable checks: {filterMatch.unavailable.join(", ")}</div>
              )}
            </div>
          )}
        </div>

        {decisions.length > 0 && (
          <div className="mt-3 rounded-lg border border-line bg-ink-900/80 p-4">
            <div className="text-[14px] font-semibold text-bone">What the bot decided</div>
            <ul className="mt-2 space-y-1.5 text-[13px] text-muted">
              {decisions.map((l) => <li key={l.id}><span className="num text-faint">{time(l.at)}</span> {l.message.replace(/^\$?[^:]+:\s*/, "")}</li>)}
            </ul>
          </div>
        )}

        {/* Analyst Score */}
        <div className="mt-3 rounded border border-line bg-ink-900/80 p-3">
          <div className="flex items-center justify-between">
            <span className="text-[13px] font-semibold text-ai">{snipe ? "Standard score (for reference only in Snipe mode)" : "Analyst score"}</span>
            {analystMatch ? (
              <div className="flex items-center gap-2">
                <span className={`num text-sm font-bold ${scoreColor(analystMatch.score)}`}>{analystMatch.score.toFixed(1)} / 100</span>
                {snipe ? <span className="text-[12px] text-faint">does not decide trades</span> : <Badge kind={analystMatch.tier}>{analystMatch.tier}</Badge>}
              </div>
            ) : (
              <span className="text-[13px] text-muted">Not scored (must PASS filter first)</span>
            )}
          </div>
          {analystMatch && (
            <div className="mt-2 space-y-2 text-[13px]">
              <p className="text-bone">{analystMatch.explanation}</p>
              <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
                {Object.values(analystMatch.factors).map((f) => (
                  <div key={f.name} className="flex items-center justify-between rounded bg-ink-950/80 px-2 py-1">
                    <span className="text-muted">{f.name}</span>
                    <span className="num font-semibold text-bone">{f.score === null ? "n/a" : f.score.toFixed(0)}</span>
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
