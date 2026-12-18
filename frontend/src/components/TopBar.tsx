"use client";

import { useState } from "react";
import type { Connection } from "@/hooks/useDashboard";
import { api } from "@/lib/api";
import { ago, signedUsd, usd } from "@/lib/format";
import type { Dashboard } from "@/lib/types";
import { Badge } from "./ui";

const CONN: Record<Connection, { label: string; dot: string }> = {
  connecting: { label: "CONNECTING", dot: "bg-slate-400" },
  live: { label: "CONNECTED", dot: "bg-emerald-400" },
  stale: { label: "RETRYING", dot: "bg-amber-400" },
  disconnected: { label: "DISCONNECTED", dot: "bg-red-500" },
};

export function TopBar({ data, connection, lastOk, onChanged }: { data: Dashboard | null; connection: Connection; lastOk: number | null; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const st = data?.status;
  const pf = data?.portfolio;
  const c = CONN[connection];

  async function emergency() {
    if (!confirm("EMERGENCY STOP: halt all new trading and run the configured emergency procedure (default: close all positions)?")) return;
    setBusy(true);
    try {
      const r = await api<{ closed_positions: number }>("control/kill-switch", { method: "POST", body: { reason: "dashboard emergency stop" } });
      setMsg(`Halted. Closed ${r.closed_positions} position(s).`);
    } catch (e) {
      setMsg(`Kill switch failed: ${(e as Error).message}`);
    } finally {
      setBusy(false);
      onChanged();
    }
  }

  async function resume() {
    if (!confirm("Resume trading? Risk limits still apply.")) return;
    setBusy(true);
    try {
      await api("control/resume", { method: "POST" });
      setMsg("Trading resumed.");
    } catch (e) {
      setMsg(`Resume failed: ${(e as Error).message}`);
    } finally {
      setBusy(false);
      onChanged();
    }
  }

  async function toggleScan() {
    setBusy(true);
    try {
      const endpoint = st?.scan_paused ? "control/scan-start" : "control/scan-pause";
      await api(endpoint, { method: "POST" });
      setMsg(st?.scan_paused ? "Scanner started." : "Scanner paused.");
    } catch (e) {
      setMsg(`Scan toggle failed: ${(e as Error).message}`);
    } finally {
      setBusy(false);
      onChanged();
    }
  }

  const sysState = !st ? "UNKNOWN" : st.halted ? "HALTED" : st.scan_paused ? "PAUSED" : st.running ? "RUNNING" : "STOPPED";

  return (
    <header className="panel flex flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3">
      <div className="flex items-center gap-3">
        <div className="glow-neon grid h-9 w-9 place-items-center rounded-lg border border-neon/60 bg-neon/10 text-neon">
          <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden>
            <path d="M4 17l5-5 4 4 7-8" />
            <path d="M15 8h5v5" />
          </svg>
        </div>
        <div>
          <h1 className="text-sm font-bold tracking-[0.22em] text-white">GROK BOT TERMINAL</h1>
          <p className="text-[10px] tracking-wider text-slate-500">SOLANA AUTONOMOUS AI TRADING</p>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs">
        <div className="flex items-center gap-2">
          <span className="text-[10px] text-slate-500">SYSTEM</span>
          <Badge kind={sysState}>{sysState}</Badge>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[10px] text-slate-500">MODE</span>
          {st ? <Badge kind={st.mode}>{st.mode === "LIVE" ? "LIVE · REAL FUNDS" : st.mode}</Badge> : <Badge>n/a</Badge>}
          {st?.strategy === "SNIPE" && <Badge kind="HIGH_PRIORITY">SNIPE</Badge>}
          {st && st.mode === "APPROVAL" && <span className="text-[10px] text-slate-500">exec: {st.execution_mode ?? "n/a"}</span>}
        </div>
        <div>
          <span className="text-[10px] text-slate-500">{pf?.mode === "LIVE" ? "WALLET (SOL→USD)" : "PAPER CASH"} </span>
          <span className="num font-semibold text-slate-100">{usd(pf?.cash_usd)}</span>
        </div>
        <div>
          <span className="text-[10px] text-slate-500">EQUITY </span>
          <span className="num font-semibold text-cyanx">{usd(pf?.equity_usd)}</span>
          <span className={`num ml-2 text-[11px] ${(pf?.unrealized_pnl_usd ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>
            {pf?.unrealized_pnl_usd !== undefined ? `uPnL ${signedUsd(pf.unrealized_pnl_usd)}` : ""}
          </span>
        </div>
        <div>
          <span className="text-[10px] text-slate-500">SOL </span>
          <span className="num text-slate-300">{usd(st?.sol_price_usd ?? null)}</span>
        </div>
        <div className="flex items-center gap-2" title={lastOk ? `last update ${ago(new Date(lastOk).toISOString())}` : "no data yet"}>
          <span className={`h-2 w-2 rounded-full ${c.dot} ${connection === "live" ? "pulse-dot" : ""}`} aria-hidden />
          <span className="text-[10px] tracking-wider text-slate-400">{c.label}</span>
        </div>
      </div>

      <div className="ml-auto flex items-center gap-2">
        {msg && <span className="max-w-64 truncate text-[11px] text-slate-300" role="status">{msg}</span>}
        <button
          onClick={toggleScan}
          disabled={busy || !data}
          className={`rounded-md border px-3 py-2 text-xs font-bold tracking-wider disabled:opacity-40 ${
            st?.scan_paused
              ? "border-emerald-400/70 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30"
              : "border-cyanx/60 bg-cyanx/15 text-cyan-200 hover:bg-cyanx/25"
          }`}
        >
          {st?.scan_paused ? "▶ START SCAN" : "❚❚ PAUSE SCAN"}
        </button>
        {st?.halted ? (
          <button onClick={resume} disabled={busy || !data} className="rounded-md border border-emerald-500/60 bg-emerald-500/10 px-3 py-2 text-xs font-bold tracking-wider text-emerald-300 hover:bg-emerald-500/20 disabled:opacity-40">
            RESUME TRADING
          </button>
        ) : null}
        <button onClick={emergency} disabled={busy || !data} className="rounded-md border border-red-500/70 bg-red-600/20 px-3 py-2 text-xs font-bold tracking-wider text-red-200 shadow-[0_0_14px_rgba(239,68,68,0.35)] hover:bg-red-600/35 disabled:opacity-40">
          ■ EMERGENCY STOP
        </button>
      </div>
      {st?.halted && (
        <div className="w-full rounded border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs text-red-200" role="alert">
          Trading halted: {st.halt_reason ?? "unknown reason"}. No new positions will be opened. Existing positions keep stop-loss monitoring.
        </div>
      )}
    </header>
  );
}
