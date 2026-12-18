"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { ago, short, usd } from "@/lib/format";
import type { FundsOverview, Status } from "@/lib/types";
import { Empty, Panel, Stat } from "./ui";

const sol = (v: number | null | undefined) => (v === null || v === undefined ? "n/a" : `${v.toFixed(4)} SOL`);

/** Funds the bot wallet holds in real money (what you deposited, e.g. through Telegram /deposit). Read-only: withdrawals stay in Telegram. */
export function RealAccount({ status, intervalMs = 15000 }: { status: Status | undefined; intervalMs?: number }) {
  const [f, setF] = useState<FundsOverview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try {
      const d = await api<FundsOverview>("funds");
      if (typeof d?.wallet_configured !== "boolean") throw new Error("unexpected response");
      setF(d);
      setErr(null);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      if (stop) return;
      if (document.visibilityState === "visible") await load();
      timer = setTimeout(tick, intervalMs);
    };
    tick();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [load, intervalMs]);

  const px = status?.sol_price_usd ?? null;
  const live = status?.live_authorized === true;
  const badge = live ? "Live trading is ON" : status?.live_trading_enabled_env ? "Live trading is locked (not authorized)" : "Live trading is off";
  const copy = async () => {
    if (!f?.address) return;
    try {
      await navigator.clipboard.writeText(f.address);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked: the address is still shown in full on hover */
    }
  };

  return (
    <Panel title="Real account (real money)" note="SOL in the bot wallet: what you deposited. Demo and paper trades never touch it."
      right={<span className={`rounded-full border px-2.5 py-0.5 text-[12px] ${live ? "border-down/50 text-down" : "border-line text-muted"}`}>{badge}</span>}>
      {err && !f ? <p className="text-[13px] text-muted" role="status">Wallet balance unavailable ({err}).</p>
        : !f ? <Empty>Loading…</Empty>
        : !f.wallet_configured ? (
          <p className="text-[13px] text-muted">No wallet is set up yet. Run <code>scripts/create_wallet.py</code>, set <code>WALLET_KEYPAIR_PATH</code> in the server <code>.env</code> and restart.</p>
        ) : (
          <div className="grid gap-x-10 gap-y-5 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
            <div>
              <div className="num text-4xl font-light text-bone" aria-label="Wallet balance">{f.balance_sol === null ? "n/a" : sol(f.balance_sol)}</div>
              <div className="num mt-1 text-[14px] text-muted">{f.balance_sol !== null && px ? `≈ ${usd(f.balance_sol * px)}` : "USD value unavailable"}</div>
              {f.error && <p className="mt-2 text-[13px] text-down" role="status">Balance read failed: {f.error}</p>}
              <dl className="mt-4 grid grid-cols-2 gap-4">
                <Stat label="Withdrawable" value={sol(f.withdrawable_sol)} />
                <Stat label="Reserved (open live trades)" value={sol(f.reserve_sol)} sub={f.open_live_positions ? `${f.open_live_positions} open` : undefined} />
              </dl>
              <div className="mt-4 text-[13px] text-muted">Deposit address (Solana, SOL only)</div>
              <div className="mt-1 flex items-center gap-2">
                <code className="num truncate text-[13px] text-bone" title={f.address ?? ""}>{f.address}</code>
                <button type="button" onClick={copy} className="shrink-0 rounded border border-line px-2 py-0.5 text-[12px] text-muted hover:text-bone">{copied ? "Copied" : "Copy"}</button>
              </div>
              <div className="mt-2 text-[12px] text-faint">
                Withdrawals go only to {f.withdraw_address ? short(f.withdraw_address, 4) : "an address you have not set (WITHDRAW_ADDRESS)"} and are requested from Telegram.
              </div>
            </div>
            <div>
              <div className="text-[13px] text-muted">Recent deposits and withdrawals</div>
              {f.recent.length === 0 ? <Empty>No deposits or withdrawals yet.</Empty> : (
                <ul className="mt-2 divide-y divide-line text-[13px]">
                  {f.recent.slice(0, 6).map((r) => (
                    <li key={r.id} className="flex items-center justify-between gap-3 py-1.5">
                      <span className="text-bone">{r.kind === "DEPOSIT" ? "Deposit" : r.kind === "WITHDRAWAL" ? "Withdrawal" : r.kind}</span>
                      <span className="num text-bone">{r.kind === "WITHDRAWAL" ? "-" : "+"}{r.amount_sol.toFixed(4)} SOL</span>
                      <span className="text-muted">{r.status.toLowerCase()}</span>
                      <span className="text-faint">{ago(r.at)}</span>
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
