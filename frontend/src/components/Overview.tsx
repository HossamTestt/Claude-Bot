"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { ago, pct, price, signedUsd, usd } from "@/lib/format";
import type { Dashboard, FlowRow, MarketMood, PositionRow, ReviewRow, WaitingEntry } from "@/lib/types";
import { CoinLink } from "./TokenDetailModal";
import { Empty, Panel } from "./ui";

type OpenCoin = (mint: string, symbol: string | null) => void;

export const PROFILE_LABEL: Record<string, string> = {
  PUMP_FUN_EARLY_LAUNCH: "Pump.fun launch",
  PUMPSWAP_DEX: "PumpSwap",
  DEX_SCALPING: "DEX scalp",
  NEW_POOL: "New pool",
  SNIPE: "Snipe",
  STANDARD: "Standard",
};

export const SOURCE_LABEL: Record<string, string> = {
  pumpfun: "Pump.fun launches",
  dex: "DEX coins",
  telegram: "Telegram channels",
  calls: "Call groups",
  copy_wallets: "Copy trading",
  manual: "Bought by you",
};

export const EXIT_LABEL: Record<string, string> = {
  TAKE_PROFIT: "Take profit",
  TRAILING_STOP: "Trailing stop",
  STOP_LOSS: "Stop loss",
  COPIED_SELL: "Copied wallet sold",
  MAX_HOLD: "Time limit",
  BREAKEVEN_STOP: "Stop at entry price",
  STALLED: "Going nowhere",
  LIQUIDITY_DROP: "Liquidity collapsed",
  MANUAL: "Closed by you",
  EMERGENCY: "Emergency stop",
};

const tone = (v: number | null | undefined) => (v === null || v === undefined ? "text-muted" : v > 0 ? "text-up" : v < 0 ? "text-down" : "text-bone");

// ------------------------------------------------------------------ hero: money + market mood
/** Which money the big number is: real wallet, a running demo (virtual balance) or the plain paper account (virtual). */
export function accountLabel(d: Dashboard | null): string {
  if (d?.portfolio?.mode === "LIVE") return "Wallet value (real money)";
  const demo = d?.status.demo;
  if (demo && (demo.phase === "RUNNING" || demo.phase === "ENDING")) return `Demo account (virtual money, started with ${usd(demo.starting_balance_usd, 0)})`;
  return "Paper account value (virtual money)";
}

export function Hero({ d }: { d: Dashboard | null }) {
  const pf = d?.portfolio;
  return (
    <section className="grid gap-x-10 gap-y-8 pt-2 pb-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]" aria-label="Summary">
      <div>
        <div className="text-[15px] text-muted">{accountLabel(d)}</div>
        <div className="wide mt-1 text-[clamp(44px,6vw,68px)] leading-none font-semibold text-bone">{pf?.unavailable ? "n/a" : usd(pf?.equity_usd)}</div>
        {pf?.unavailable ? (
          <p className="mt-3 text-[13px] text-down">Account value unavailable ({pf.unavailable}).</p>
        ) : (
          <dl className="mt-6 flex flex-wrap gap-x-9 gap-y-3 text-[14px]">
            <div><dt className="text-muted">Open trades</dt><dd className={`num mt-0.5 text-lg ${tone(pf?.unrealized_pnl_usd)}`}>{signedUsd(pf?.unrealized_pnl_usd)}</dd></div>
            <div><dt className="text-muted">Closed today</dt><dd className={`num mt-0.5 text-lg ${tone(pf?.realized_today_usd)}`}>{signedUsd(pf?.realized_today_usd)}</dd></div>
            <div><dt className="text-muted">Cash</dt><dd className="num mt-0.5 text-lg text-bone">{usd(pf?.cash_usd)}</dd></div>
          </dl>
        )}
      </div>
      <MoodStrip m={d?.status.market_mood} />
    </section>
  );
}

const MOOD: Record<MarketMood["mood"], { word: string; cls: string }> = {
  HOT: { word: "Hot", cls: "text-up" },
  NORMAL: { word: "Normal", cls: "text-bone" },
  COLD: { word: "Cold", cls: "text-down" },
  UNKNOWN: { word: "Not enough data yet", cls: "text-muted" },
};

export function MoodStrip({ m }: { m: MarketMood | undefined }) {
  const changes = [...(m?.changes ?? [])].sort((a, b) => a - b);
  const W = 600;
  const H = 72;
  const mid = H / 2;
  const bw = changes.length ? W / changes.length : 0;
  // square-root scale so a +900% outlier doesn't flatten everyone else
  const h = (v: number) => (Math.sqrt(Math.min(Math.abs(v), 100)) / 10) * (mid - 2);
  const effect = !m || m.mood === "UNKNOWN"
    ? "The bot judges each coin on its own until it has seen enough of the market."
    : m.mood === "COLD"
      ? m.gate ? "Keeping cash: no new trades until the market turns." : "Cold, but the mood check is turned off in Settings, so trades are still allowed."
      : "New trades are allowed when a coin passes its own checks.";
  return (
    <div aria-label="Market mood">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <div className="text-[15px] text-muted">Market mood: <span className={`font-semibold ${MOOD[m?.mood ?? "UNKNOWN"].cls}`}>{MOOD[m?.mood ?? "UNKNOWN"].word}</span></div>
        {m?.at && <div className="text-[13px] text-faint">updated {ago(m.at)}</div>}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="mt-3 h-[72px] w-full" role="img"
        aria-label={changes.length ? `${changes.length} coins from the latest scan, sorted by 1-hour change` : "no coins scanned yet"}>
        <line x1="0" x2={W} y1={mid} y2={mid} stroke="var(--color-line)" strokeWidth="1" />
        {changes.map((v, i) => {
          const hh = Math.max(1.5, h(v));
          return (
            <rect key={i} className="strip-bar" style={{ transformOrigin: `0 ${mid}px`, animationDelay: `${i * 6}ms` }}
              x={i * bw + bw * 0.18} width={Math.max(1, bw * 0.64)} y={v >= 0 ? mid - hh : mid} height={hh}
              fill={v >= 0 ? "var(--color-up)" : "var(--color-down)"} opacity={0.85} />
          );
        })}
      </svg>
      <div className="mt-1 flex justify-between text-[13px] text-faint"><span>falling hardest</span><span>rising most</span></div>
      <p className="mt-3 text-[15px] text-bone">{m && m.mood !== "UNKNOWN" ? `${capital(m.reason)}.` : m ? `${capital(m.reason)}.` : "Waiting for the first scan."}</p>
      <p className="mt-0.5 text-[14px] text-muted">{effect}</p>
    </div>
  );
}

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

// ------------------------------------------------------------------ open positions as stop → target rails
/** Coins with a buy signal that the bot holds back until the price dips and turns up. */
function WaitingList({ rows, flow, onOpen }: { rows: WaitingEntry[]; flow?: FlowRow[]; onOpen?: OpenCoin }) {
  return (
    <div className="mt-4 border-t border-line pt-4">
      <h3 className="text-[14px] font-medium text-bone">Waiting for a dip before buying</h3>
      <ul className="mt-2 space-y-1.5 text-[14px]">
        {rows.map((w) => {
          const symbol = flow?.find((r) => r.mint === w.mint)?.symbol ?? null;
          return (
            <li key={w.mint} className="num flex flex-wrap items-baseline gap-x-4">
              <CoinLink mint={w.mint} symbol={symbol ?? w.mint.slice(0, 6)} onOpen={onOpen} className="font-medium text-bone" />
              <span className="text-muted">{pct((w.last_price_usd / w.signal_price_usd - 1) * 100, 1, true)} since the signal</span>
              <span className="text-muted">{pct((1 - w.low_usd / w.high_usd) * 100, 1)} dip so far</span>
              <span className="ml-auto text-faint">{ago(w.since)}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function PositionsPanel({ rows, waiting, flow, onChanged, onOpen }: { rows: PositionRow[] | undefined; waiting?: WaitingEntry[]; flow?: FlowRow[]; onChanged: () => void; onOpen?: OpenCoin }) {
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
    <Panel title="Open trades" note={rows && rows.length > 0 ? "Each one sits between its stop and its target" : undefined}>
      {err && <div className="mb-3 text-[13px] text-down" role="alert">{err}</div>}
      {!rows ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No open trades. The bot opens one when a coin passes every check.</Empty> : (
        <ul className="divide-y divide-line">
          {rows.map((p) => <PositionRail key={p.id} p={p} busy={busy === p.id} onClose={() => close(p.id)} onOpen={onOpen} />)}
        </ul>
      )}
      {waiting && waiting.length > 0 && <WaitingList rows={waiting} flow={flow} onOpen={onOpen} />}
    </Panel>
  );
}

function PositionRail({ p, busy, onClose, onOpen }: { p: PositionRow; busy: boolean; onClose: () => void; onOpen?: OpenCoin }) {
  const hasStop = p.trailing_active && p.trailing_stop_price_usd ? true : p.stop_loss_price_usd > 0;
  const stop = p.trailing_active && p.trailing_stop_price_usd ? p.trailing_stop_price_usd : p.stop_loss_price_usd;
  const level = p.tp_levels?.[p.tp_done ?? 0]; // the next take-profit level, when there is no single target
  const goal = p.take_profit_price_usd ?? (level ? p.entry_price_usd * (1 + level[0] / 100) : null);
  const target = goal ?? Math.max(p.last_price_usd ?? 0, p.entry_price_usd * 1.2); // only the length of the bar
  const lo = hasStop
    ? Math.min(stop, p.stop_loss_price_usd > 0 ? p.stop_loss_price_usd : stop, p.last_price_usd ?? stop)
    : Math.min(p.entry_price_usd * 0.8, p.last_price_usd ?? p.entry_price_usd * 0.8);
  const hi = Math.max(target, p.last_price_usd ?? target);
  const at = (v: number) => `${((v - lo) / (hi - lo || 1)) * 100}%`;
  const now = p.last_price_usd;
  return (
    <li className="py-4 first:pt-1 last:pb-0">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <CoinLink mint={p.mint} symbol={p.symbol ?? "?"} onOpen={onOpen} className="text-[15px] font-semibold text-bone" />
        {(p.profile || p.strategy) && <span className="text-[13px] text-ai">{PROFILE_LABEL[p.profile ?? p.strategy ?? ""] ?? p.profile}</span>}
        {p.source && <span className="text-[13px] text-muted">from {SOURCE_LABEL[p.source] ?? p.source}</span>}
        <span className="text-[13px] text-faint">{usd(p.cost_usd)} opened {ago(p.opened_at)}</span>
        {p.trailing_active && <span className="text-[13px] text-cyanx">trailing stop on</span>}
        {p.partial_at && <span className="text-[13px] text-cyanx">part sold for {usd(p.partial_proceeds_usd)}</span>}
        <span className={`num ml-auto text-[15px] font-medium ${tone(p.unrealized_pnl_usd)}`}>
          {signedUsd(p.unrealized_pnl_usd)} <span className="text-[13px]">{pct(p.unrealized_pnl_pct, 1, true)}</span>
        </span>
        <button disabled={busy || p.status !== "OPEN"} onClick={onClose}
          className="rounded-md bg-ink-800 px-3 py-1.5 text-[13px] text-bone hover:bg-ink-700 disabled:opacity-40">
          Close
        </button>
      </div>
      <div className="relative mt-4 h-2 rounded-full bg-ink-700" role="img"
        aria-label={`price ${price(now)}, stop ${hasStop ? price(stop) : "off"}, target ${goal ? price(goal) : "none"}`}>
        <div className="absolute inset-y-0 left-0 rounded-l-full bg-down/30" style={{ width: at(p.entry_price_usd) }} />
        <div className="absolute inset-y-0 right-0 rounded-r-full bg-up/25" style={{ left: at(p.entry_price_usd) }} />
        <div className="absolute -top-1 h-4 w-px bg-muted" style={{ left: at(p.entry_price_usd) }} title={`entry ${price(p.entry_price_usd)}`} />
        {now !== null && (
          <div className="absolute -top-1.5 h-5 w-5 -translate-x-1/2 rounded-full border-2 border-ink-850 bg-bone" style={{ left: at(now) }} title={`now ${price(now)}`} />
        )}
      </div>
      <div className="num mt-2.5 flex flex-wrap justify-between gap-x-3 text-[13px]">
        <span className="text-down">{p.trailing_active ? `Trailing stop ${price(stop)}` : hasStop ? `Stop ${price(stop)}` : "Stop off"}</span>
        <span className="text-faint">Entry {price(p.entry_price_usd)}{now !== null ? `, now ${price(now)}` : ""}</span>
        <span className="text-up">{p.take_profit_price_usd ? `Target ${price(goal)}` : level ? `Sells ${level[1]}% at ${price(goal)}` : "Trailing stop only"}</span>
      </div>
    </li>
  );
}

// ------------------------------------------------------------------ post-trade review
export function ReviewPanel({ review, loaded = true }: { review: Dashboard["review"] | undefined; loaded?: boolean }) {
  const prof = review?.by_profile ?? [];
  const exits = review?.by_exit ?? [];
  const chips = [{ title: "Where the coins came from", rows: review?.by_source ?? [], label: SOURCE_LABEL }, { title: "How trades ended", rows: exits, label: EXIT_LABEL }];
  return (
    <Panel title="What's working" note="Closed trades by profile, so you can see which kind of trade earns and which loses">
      {!loaded ? <Empty>Loading…</Empty> : prof.length === 0 ? <Empty>No closed trades yet. Results show up here after the first exit.</Empty> : (
        <div className="space-y-5">
          <table className="w-full text-left text-[13px]">
            <thead className="text-muted">
              <tr><th className="pb-2 font-normal">Profile</th><th className="pb-2 text-right font-normal">Trades</th><th className="pb-2 text-right font-normal">Won</th>
                <th className="pb-2 text-right font-normal">Avg</th><th className="pb-2 text-right font-normal">Result</th></tr>
            </thead>
            <tbody className="num">
              {prof.map((r: ReviewRow) => (
                <tr key={r.name} className="border-t border-line">
                  <td className="py-2 text-bone">{PROFILE_LABEL[r.name] ?? r.name}
                    {r.avg_hold_minutes !== null && <div className="text-[12px] text-faint">held {r.avg_hold_minutes.toFixed(0)} min on average</div>}</td>
                  <td className="py-2 text-right text-bone">{r.trades}</td>
                  <td className="py-2 text-right text-bone">{r.win_rate === null ? "n/a" : pct(r.win_rate * 100, 0)}</td>
                  <td className={`py-2 text-right ${tone(r.avg_pnl_pct)}`}>{pct(r.avg_pnl_pct, 1, true)}</td>
                  <td className={`py-2 text-right ${tone(r.pnl_usd)}`}>{signedUsd(r.pnl_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {chips.filter((c) => c.rows.length > 0).map((c) => (
          <div key={c.title}>
            <div className="mb-2 text-[13px] text-muted">{c.title}</div>
            <ul className="flex flex-wrap gap-2 text-[13px]">
              {c.rows.map((r) => (
                <li key={r.name} className="rounded-lg bg-ink-800 px-3 py-1.5">
                  <span className="text-bone">{c.label[r.name] ?? r.name}</span>{" "}
                  <span className="num text-muted">{r.trades}</span>{" "}
                  <span className={`num ${tone(r.pnl_usd)}`}>{signedUsd(r.pnl_usd)}</span>
                </li>
              ))}
            </ul>
          </div>
          ))}
          <p className="text-[12px] text-faint">Paper results are an upper bound: real fills would be slower and worse.</p>
        </div>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------------ coins you picked to scalp
const PIN_STATE: Record<string, { label: string; cls: string }> = {
  watching: { label: "Watching", cls: "text-muted" },
  waiting: { label: "Waiting for a setup", cls: "text-caution" },
  rejected: { label: "Failed a check", cls: "text-down" },
  bought: { label: "Bought", cls: "text-up" },
  blocked: { label: "Setup found, entry blocked", cls: "text-caution" },
};

export function PinnedPanel({ d, onChanged, onOpen }: { d: Dashboard | null; onChanged: () => void; onOpen?: OpenCoin }) {
  const [mint, setMint] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const rows = d?.status.pinned_scalp ?? [];
  const snipe = d?.status.strategy === "SNIPE";

  async function add(e: React.FormEvent) {
    e.preventDefault();
    const m = mint.trim();
    if (!/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(m)) {
      setMsg({ ok: false, text: "That doesn't look like a Solana coin address." });
      return;
    }
    setBusy(true);
    try {
      await api("scalp-targets", { method: "POST", body: { mint: m, hours: 24 } });
      setMint("");
      setMsg({ ok: true, text: "Added for 24 hours." });
      onChanged();
    } catch (err) {
      setMsg({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function remove(m: string) {
    setBusy(true);
    try {
      await api(`scalp-targets/${m}/remove`, { method: "POST" });
      onChanged();
    } catch (err) {
      setMsg({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Panel title="Coins you picked to scalp"
      note="The bot buys a healthy pullback that bounces. Every safety check and limit still applies.">
      <form onSubmit={add} className="flex gap-2">
        <label htmlFor="pin-mint" className="sr-only">Coin address</label>
        <input id="pin-mint" value={mint} onChange={(e) => setMint(e.target.value)} placeholder="Coin address" spellCheck={false} autoComplete="off"
          className="min-w-0 flex-1 rounded-lg border border-line bg-ink-950 px-3 py-2 text-[13px] text-bone placeholder:text-faint focus:border-neon/70 focus:outline-none" />
        <button type="submit" disabled={busy || !snipe || !mint.trim()}
          className="rounded-lg bg-neon px-3.5 py-2 text-[14px] font-medium text-ink-950 hover:brightness-110 disabled:opacity-40">
          Scalp it
        </button>
      </form>
      {!snipe && d && <p className="mt-2 text-[12px] text-faint">Switch the strategy to Snipe in Settings to use this.</p>}
      {msg && <p className={`mt-2 text-[13px] ${msg.ok ? "text-up" : "text-down"}`} role="status">{msg.text}</p>}
      {rows.length > 0 && (
        <ul className="mt-4 divide-y divide-line">
          {rows.map((r) => {
            const st = PIN_STATE[r.note?.state ?? "watching"] ?? PIN_STATE.watching;
            return (
              <li key={r.mint} className="py-3 first:pt-0 last:pb-0">
                <div className="flex items-baseline gap-3 text-[13px]">
                  <CoinLink mint={r.mint} symbol={r.symbol} onOpen={onOpen} className="font-medium text-bone" />
                  <span className={st.cls}>{st.label}</span>
                  <span className="ml-auto text-[12px] text-faint">until {new Date(r.until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                  <button onClick={() => remove(r.mint)} disabled={busy} className="text-[12px] text-muted hover:text-down disabled:opacity-40">Remove</button>
                </div>
                {r.note?.text && <p className="mt-1 text-[12px] text-muted">{r.note.text}</p>}
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}
