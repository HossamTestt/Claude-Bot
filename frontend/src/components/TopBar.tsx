"use client";

import { useState } from "react";
import type { Connection } from "@/hooks/useDashboard";
import { api } from "@/lib/api";
import { ago, usd } from "@/lib/format";
import type { Dashboard } from "@/lib/types";

const CONN: Record<Connection, { label: string; dot: string }> = {
  connecting: { label: "Connecting", dot: "bg-faint" },
  live: { label: "Connected", dot: "bg-up" },
  stale: { label: "Retrying", dot: "bg-caution" },
  disconnected: { label: "Disconnected", dot: "bg-down" },
};

const SYS: Record<string, { label: string; tone: string }> = {
  RUNNING: { label: "Running", tone: "text-up" },
  PAUSED: { label: "Scanning paused", tone: "text-caution" },
  HALTED: { label: "Trading halted", tone: "text-down" },
  STOPPED: { label: "Stopped", tone: "text-muted" },
  UNKNOWN: { label: "Waiting for the backend", tone: "text-muted" },
};

export function TopBar({ data, connection, lastOk, onChanged }: { data: Dashboard | null; connection: Connection; lastOk: number | null; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const st = data?.status;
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

  const sys = SYS[sysState];
  const modeLabel = !st ? null : st.mode === "LIVE" ? "Live trading with real funds" : st.mode === "APPROVAL" ? "Approval mode" : "Paper trading";
  const btn = "rounded-lg px-3.5 py-2 text-[13px] font-medium transition disabled:opacity-40";

  return (
    <header className="flex flex-wrap items-center gap-x-8 gap-y-3 px-1 py-2">
      <div className="flex items-baseline gap-3">
        <h1 className="text-xl font-semibold text-bone">Grok Bot</h1>
        <span className="text-[13px] text-faint">Solana memecoins</span>
      </div>

      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[13px]">
        <span className={`font-medium ${sys.tone}`}>{sys.label}</span>
        {modeLabel && <span className={st?.mode === "LIVE" ? "font-semibold text-down" : "text-muted"}>{modeLabel}</span>}
        {st?.strategy === "SNIPE" ? <span className="text-ai">Snipe strategy</span> : st ? <span className="text-muted">Standard strategy</span> : null}
        {st?.mode === "APPROVAL" && <span className="text-faint">executes as {st.execution_mode ?? "n/a"}</span>}
        <span className="num text-faint">SOL {usd(st?.sol_price_usd ?? null)}</span>
        <span className="flex items-center gap-2" title={lastOk ? `last update ${ago(new Date(lastOk).toISOString())}` : "no data yet"}>
          <span className={`h-2 w-2 rounded-full ${c.dot} ${connection === "live" ? "pulse-dot" : ""}`} aria-hidden />
          <span className="text-muted">{c.label}</span>
        </span>
      </div>

      <div className="ml-auto flex flex-wrap items-center gap-2">
        {msg && <span className="max-w-72 truncate text-[13px] text-muted" role="status">{msg}</span>}
        <button onClick={toggleScan} disabled={busy || !data}
          className={`${btn} border border-line bg-ink-850 text-bone hover:border-neon/60`}>
          {st?.scan_paused ? "Start scanning" : "Pause scanning"}
        </button>
        {st?.halted ? (
          <button onClick={resume} disabled={busy || !data} className={`${btn} border border-up/50 text-up hover:bg-up/10`}>
            Resume trading
          </button>
        ) : null}
        <button onClick={emergency} disabled={busy || !data} className={`${btn} bg-down/90 text-ink-950 hover:bg-down`}>
          Emergency stop
        </button>
      </div>
      {st?.halted && (
        <div className="w-full rounded-lg border border-down/40 bg-down/10 px-4 py-2.5 text-[13px] text-bone" role="alert">
          Trading halted: {st.halt_reason ?? "unknown reason"}. No new positions will be opened. Open positions keep their stop-loss monitoring.
        </div>
      )}
    </header>
  );
}
