"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { pct, signedUsd, usd } from "@/lib/format";
import type { DemoReport } from "@/lib/types";
import { EquityCurve } from "./EquityCurve";
import { Panel, Stat } from "./ui";

const PRESET_HOURS = [1, 4, 6, 12];

function remaining(endsAt: string, now: number): string {
  const ms = new Date(endsAt).getTime() - now;
  if (ms <= 0) return "0m";
  const h = Math.floor(ms / 3_600_000);
  const m = Math.floor((ms % 3_600_000) / 60_000);
  return h > 0 ? `${h}h ${m}m` : `${m}m ${Math.floor((ms % 60_000) / 1000)}s`;
}

function time(iso: string | null): string {
  return iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "—";
}

/** Timed paper run on a fresh virtual balance: "what would the bot do with $X over N hours?" */
export function Demo({ onChanged }: { onChanged: () => void }) {
  const [rep, setRep] = useState<DemoReport | null>(null);
  const [balance, setBalance] = useState("300");
  const [hours, setHours] = useState("6");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async () => {
    try {
      setRep(await api<DemoReport>("demo"));
    } catch (e) {
      setMsg({ ok: false, text: `Demo status unavailable: ${(e as Error).message}` });
    }
  }, []);

  useEffect(() => {
    const tick = () => {
      setNow(Date.now());
      load();
    };
    const first = setTimeout(tick, 0);
    const t = setInterval(tick, 5000);
    return () => {
      clearTimeout(first);
      clearInterval(t);
    };
  }, [load]);

  async function start() {
    const b = Number(balance);
    const h = Number(hours);
    if (!(b >= 10) || !(h > 0 && h <= 48)) {
      setMsg({ ok: false, text: "Balance must be ≥ $10 and duration between 0 and 48 hours." });
      return;
    }
    if (running && !window.confirm("A demo is already running. Start a new one? Open demo positions will be closed.")) return;
    setBusy(true);
    try {
      setRep(await api<DemoReport>("demo/start", { method: "POST", body: { starting_balance_usd: b, hours: h } }));
      setMsg({ ok: true, text: `Demo started: ${usd(b)} for ${h}h. The bot trades on paper with its normal rules.` });
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function stop() {
    if (!window.confirm("End the demo now and close its open positions at the current price?")) return;
    setBusy(true);
    try {
      setRep(await api<DemoReport>("demo/stop", { method: "POST" }));
      setMsg({ ok: true, text: "Demo ended." });
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const d = rep?.demo ?? null;
  const running = d?.phase === "RUNNING" || d?.phase === "ENDING";
  const m = rep?.metrics;
  const f = rep?.funnel;
  const elapsedPct = d
    ? Math.min(100, Math.max(0, ((Math.min(now, new Date(d.ended_at ?? d.ends_at).getTime()) - new Date(d.started_at).getTime()) /
        (new Date(d.ends_at).getTime() - new Date(d.started_at).getTime())) * 100))
    : 0;
  const tone = (v: number | null | undefined) => (v == null ? "neutral" : v >= 0 ? "up" : "down");

  return (
    <div className="grid gap-3">
      <Panel title="Demo trading" accent="cyan"
        right={d && <span className="num text-[10px] text-slate-400">{d.phase === "FINISHED" ? "finished" : d.phase === "ENDING" ? "closing positions…" : `ends in ${remaining(d.ends_at, now)}`}</span>}>
        <div className="flex flex-wrap items-end gap-3">
          <label className="text-[11px] text-slate-400">
            Virtual balance ($)
            <input type="number" min={10} value={balance} onChange={(e) => setBalance(e.target.value)} disabled={busy}
              className="num mt-1 block w-32 rounded border border-line bg-black/30 px-2 py-1.5 text-sm text-slate-100" />
          </label>
          <label className="text-[11px] text-slate-400">
            Duration (hours)
            <input type="number" min={0.25} max={48} step={0.25} value={hours} onChange={(e) => setHours(e.target.value)} disabled={busy}
              className="num mt-1 block w-24 rounded border border-line bg-black/30 px-2 py-1.5 text-sm text-slate-100" />
          </label>
          <div className="flex gap-1">
            {PRESET_HOURS.map((h) => (
              <button key={h} onClick={() => setHours(String(h))} disabled={busy}
                className={`rounded px-2 py-1.5 text-[11px] ${hours === String(h) ? "bg-cyan-400/15 text-cyan-200 ring-1 ring-cyan-400/50" : "text-slate-400 hover:text-slate-200"}`}>
                {h}h
              </button>
            ))}
          </div>
          <button onClick={start} disabled={busy}
            className="rounded-md bg-cyan-500/20 px-4 py-1.5 text-[12px] font-semibold text-cyan-100 ring-1 ring-cyan-400/50 hover:bg-cyan-500/30 disabled:opacity-50">
            {running ? "Restart demo" : "Start demo"}
          </button>
          {running && (
            <button onClick={stop} disabled={busy}
              className="rounded-md bg-red-500/15 px-4 py-1.5 text-[12px] font-semibold text-red-200 ring-1 ring-red-500/40 hover:bg-red-500/25 disabled:opacity-50">
              End now
            </button>
          )}
        </div>
        <p className="mt-2 text-[11px] text-slate-500">
          Paper only: real market data and real Jupiter quotes, simulated fills, no wallet. The bot uses its current Settings
          (score threshold, position size, stops). When time is up it stops opening trades and closes what is still open.
        </p>
        {msg && <p className={`mt-2 text-[11px] ${msg.ok ? "text-emerald-300" : "text-red-300"}`} role="status">{msg.text}</p>}
      </Panel>

      {d && rep && (
        <>
          <Panel title={`Result · ${usd(d.starting_balance_usd)} for ${d.hours}h`} accent={(rep.pnl_usd ?? 0) >= 0 ? "up" : "down"}
            right={<span className="num text-[10px] text-slate-500">{time(d.started_at)} → {time(d.ended_at ?? d.ends_at)}</span>}>
            <div className="mb-3 h-1.5 w-full overflow-hidden rounded bg-white/5" aria-label={`${elapsedPct.toFixed(0)}% of demo time elapsed`}>
              <div className="h-full bg-cyan-400/70" style={{ width: `${elapsedPct}%` }} />
            </div>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8">
              <Stat label="Equity" value={usd(rep.equity_usd)} tone={tone(rep.pnl_usd)} sub={`start ${usd(d.starting_balance_usd)}`} />
              <Stat label="P&L" value={signedUsd(rep.pnl_usd)} tone={tone(rep.pnl_usd)} sub={pct(rep.pnl_pct, 2, true)} />
              <Stat label="Trades" value={m?.total_trades ?? 0} sub={`${rep.open_positions ?? 0} open`} />
              <Stat label="Win / Loss" value={`${m?.wins ?? 0} / ${m?.losses ?? 0}`} sub={m?.win_rate != null ? `${(m.win_rate * 100).toFixed(0)}% win rate` : "no closed trades"} />
              <Stat label="Unrealized" value={signedUsd(rep.unrealized_pnl_usd)} tone={tone(rep.unrealized_pnl_usd)} />
              <Stat label="Best" value={signedUsd(m?.best_trade?.pnl_usd)} tone="up" sub={m?.best_trade?.symbol ?? "—"} />
              <Stat label="Worst" value={signedUsd(m?.worst_trade?.pnl_usd)} tone="down" sub={m?.worst_trade?.symbol ?? "—"} />
              <Stat label="Fees paid" value={usd(m?.total_fees_usd)} sub={`max DD ${usd(m?.max_drawdown_realized_usd)}`} />
            </div>
            {rep.halted && <p className="mt-2 text-[11px] text-red-300">Risk halted trading: {rep.halt_reason}</p>}
            <div className="mt-3"><EquityCurve points={rep.equity_curve ?? []} /></div>
          </Panel>

          <div className="grid gap-3 xl:grid-cols-3">
            <Panel title="Why it did (or didn't) trade" accent="ai">
              {f && (
                <ul className="num space-y-1.5 text-[12px] text-slate-300">
                  <li>Tokens checked by Filter: <b>{f.checked}</b></li>
                  <li className="pl-3 text-slate-400">PASS {f.filter.PASS ?? 0} · REVIEW {f.filter.REVIEW ?? 0} · REJECT {f.filter.REJECT ?? 0}</li>
                  <li>Scored by Analyst: <b>{f.scored}</b> · best score <b>{f.best_score ?? "—"}</b> (needs ≥ {f.min_score})</li>
                  <li className="pl-3 text-slate-400">{Object.entries(f.tiers).map(([k, v]) => `${k} ${v}`).join(" · ") || "none yet"}</li>
                  <li>Positions opened: <b>{f.entries}</b></li>
                </ul>
              )}
              {rep.position_sizing && (
                <p className="mt-3 text-[11px] text-slate-500">
                  Sizing: {rep.position_sizing.max_position_pct}% of equity per trade (≈ {usd((rep.equity_usd ?? 0) * rep.position_sizing.max_position_pct / 100)}),
                  max {rep.position_sizing.max_open_positions} open, max {rep.position_sizing.max_portfolio_exposure_pct}% exposure.
                </p>
              )}
            </Panel>
            <Panel title="Demo trades" className="xl:col-span-2" bodyClass="overflow-x-auto">
              {(rep.trades ?? []).length === 0 ? (
                <p className="text-[12px] text-slate-500">No trades yet. The bot only buys when a token passes every security check, scores above the threshold and the risk rules allow it.</p>
              ) : (
                <table className="num w-full text-[11px]">
                  <thead className="text-left text-slate-500">
                    <tr><th className="py-1">Token</th><th>Opened</th><th>Closed</th><th className="text-right">Size</th><th className="text-right">P&L</th><th className="text-right">%</th><th className="pl-3">Exit</th></tr>
                  </thead>
                  <tbody>
                    {rep.trades!.map((t) => (
                      <tr key={t.id} className="border-t border-line/60">
                        <td className="py-1 text-slate-200">{t.symbol ?? t.mint.slice(0, 6)}</td>
                        <td>{time(t.opened_at)}</td>
                        <td>{t.status === "CLOSED" ? time(t.closed_at) : <span className="text-cyan-300">open</span>}</td>
                        <td className="text-right">{usd(t.cost_usd)}</td>
                        <td className={`text-right ${(t.pnl_usd ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>{signedUsd(t.pnl_usd)}</td>
                        <td className={`text-right ${(t.pnl_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>{pct(t.pnl_pct, 1, true)}</td>
                        <td className="pl-3 text-slate-400">{t.exit_reason ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
