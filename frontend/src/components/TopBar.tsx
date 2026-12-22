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

  async function stopBuying() {
    setBusy(true); // no confirmation: it closes nothing and Resume undoes it
    try {
      await api("control/stop-buying", { method: "POST" });
      setMsg("Buying stopped. Open trades are still managed.");
    } catch (e) {
      setMsg(`Stop buying failed: ${(e as Error).message}`);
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
  const btn = "rounded-lg px-3.5 py-2 text-[14px] font-medium disabled:opacity-40";

  return (
    <header className="flex flex-wrap items-center gap-x-6 gap-y-2 pt-3 pb-1">
      <h1 className="wide text-[19px] font-bold text-bone">Grok Bot</h1>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[14px]">
        <span className={`font-medium ${sys.tone}`}>{sys.label}</span>
        {modeLabel && <span className={st?.mode === "LIVE" ? "font-semibold text-down" : "text-muted"}>{modeLabel}</span>}
        {st?.strategy === "SNIPE" ? <span className="hidden text-muted md:inline">Snipe strategy</span> : st ? <span className="hidden text-muted md:inline">Standard strategy</span> : null}
        {st?.mode === "APPROVAL" && <span className="text-faint">executes as {st.execution_mode ?? "n/a"}</span>}
        <span className="num hidden text-muted md:inline">SOL {usd(st?.sol_price_usd ?? null)}</span>
        <span className="flex items-center gap-2" title={lastOk ? `last update ${ago(new Date(lastOk).toISOString())}` : "no data yet"}>
          <span className={`h-2 w-2 rounded-full ${c.dot} ${connection === "live" ? "pulse-dot" : ""}`} aria-hidden />
          <span className="text-muted">{c.label}</span>
        </span>
      </div>

      <div className="ml-auto flex flex-wrap items-center gap-2">
        {msg && <span className="w-full truncate text-[13px] text-muted sm:w-auto sm:max-w-72" role="status">{msg}</span>}
        <button onClick={toggleScan} disabled={busy || !data}
          className={`${btn} bg-ink-800 text-bone hover:bg-ink-700`}>
          {st?.scan_paused ? "Start scanning" : "Pause scanning"}
        </button>
        {!st?.halted && (
          <button onClick={stopBuying} disabled={busy || !data} className={`${btn} bg-ink-800 text-down hover:bg-ink-700`}>
            Stop buying
          </button>
        )}
        <button onClick={emergency} disabled={busy || !data} className={`${btn} bg-down text-ink-950 hover:brightness-110`}>
          Emergency stop
        </button>
      </div>
      {st?.halted && (
        <div className="flex w-full flex-wrap items-center gap-x-5 gap-y-2 rounded-lg bg-down/15 px-4 py-2.5 text-[14px] text-bone" role="alert">
          <p className="min-w-0 flex-1 basis-72">
            <b className="font-semibold">No new trades.</b> {st.halt_reason ?? "Unknown reason"}. Open trades still have their stops.
          </p>
          <button onClick={resume} disabled={busy || !data} className={`${btn} bg-neon text-ink-950 hover:brightness-110`}>Resume trading</button>
        </div>
      )}
    </header>
  );
}
