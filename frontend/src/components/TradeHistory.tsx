"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { pct, price, short, signedUsd, time, usd } from "@/lib/format";
import type { TradeRow } from "@/lib/types";
import { EXIT_LABEL } from "./Overview";
import { CoinLink } from "./TokenDetailModal";
import { Badge, Empty, Panel } from "./ui";

const PAGE = 25;

export function TradeHistory({ refreshKey, onOpen }: { refreshKey: number; onOpen?: (mint: string, symbol: string | null) => void }) {
  const [search, setSearch] = useState("");
  const [side, setSide] = useState("");
  const [mode, setMode] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<{ total: number; items: TradeRow[] } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const q = new URLSearchParams({ limit: String(PAGE), offset: String(page * PAGE) });
    if (search.trim()) q.set("search", search.trim());
    if (side) q.set("side", side);
    if (mode) q.set("mode", mode);
    if (status) q.set("status", status);
    try {
      setData(await api(`trades?${q}`));
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [search, side, mode, status, page]);

  useEffect(() => {
    const t = setTimeout(load, 250);
    return () => clearTimeout(t);
  }, [load, refreshKey]);

  const sel = "rounded-md bg-ink-950 px-2 py-1.5 text-[13px] text-bone";
  return (
    <Panel title="Every order" bodyClass="p-0" right={<span className="num text-[12px] text-faint">{data ? `${data.total} orders` : ""}</span>}>
      <div className="flex flex-wrap gap-2 border-b border-line/60 px-3 py-2">
        <input aria-label="Search trades" placeholder="Search symbol / mint…" value={search} onChange={(e) => { setSearch(e.target.value); setPage(0); }}
          className="min-w-40 flex-1 rounded-md bg-ink-950 px-3 py-1.5 text-[13px] text-bone placeholder:text-faint" />
        <select aria-label="Side" className={sel} value={side} onChange={(e) => { setSide(e.target.value); setPage(0); }}><option value="">All sides</option><option>BUY</option><option>SELL</option></select>
        <select aria-label="Mode" className={sel} value={mode} onChange={(e) => { setMode(e.target.value); setPage(0); }}><option value="">All modes</option><option>PAPER</option><option>LIVE</option></select>
        <select aria-label="Status" className={sel} value={status} onChange={(e) => { setStatus(e.target.value); setPage(0); }}><option value="">All status</option><option>FILLED</option><option>FAILED</option><option>SUBMITTED</option><option>PENDING</option></select>
      </div>
      {error && <div className="px-3 py-2 text-[13px] text-down" role="alert">Unavailable: {error}</div>}
      {!data ? <Empty>Loading…</Empty> : data.items.length === 0 ? <Empty>No trades match.</Empty> : (
        <div className="scroll-thin overflow-auto">
          <table className="w-full text-left text-[13px]">
            <thead className="text-[13px] text-muted [&_th]:font-normal">
              <tr><th className="px-4 py-2.5">Time</th><th className="px-3">Token</th><th className="px-3">Side</th><th className="px-3">Mode</th><th className="px-3">Status</th>
                <th className="px-3 text-right">Notional</th><th className="px-3 text-right">Fill</th><th className="px-3 text-right">Fee</th><th className="px-3 text-right">Impact</th><th className="px-3 text-right">P&L</th><th className="px-3">Tx / Error</th></tr>
            </thead>
            <tbody className="num">
              {data.items.map((t) => (
                <tr key={t.id} className="border-t border-line/60 align-top [&>td]:py-2.5">
                  <td className="px-4 py-2.5 text-muted">{time(t.at)}<div className="text-[12px] text-faint">{t.at?.slice(0, 10)}</div></td>
                  <td className="px-3 font-semibold text-bone"><CoinLink mint={t.mint} symbol={t.symbol} onOpen={onOpen} /><div className="text-[12px] font-normal text-faint">{short(t.mint)}</div></td>
                  <td className={`px-2 text-bone`}>{t.side === "BUY" ? "Buy" : "Sell"}</td>
                  <td className="px-3"><Badge kind={t.mode}>{t.mode}</Badge></td>
                  <td className="px-3"><Badge kind={t.status}>{t.status}</Badge>{t.attempts > 1 && <div className="text-[13px] text-faint">{t.attempts} attempts</div>}</td>
                  <td className="px-3 text-right text-bone">{usd(t.notional_usd)}</td>
                  <td className="px-3 text-right text-muted">{price(t.fill_price_usd)}</td>
                  <td className="px-3 text-right text-muted">{usd(t.fee_usd, 4)}</td>
                  <td className="px-3 text-right text-muted">{pct(t.price_impact_pct, 2)}</td>
                  <td className={`px-3 text-right ${t.side !== "SELL" || t.position?.realized_pnl_usd == null ? "text-faint" : t.position.realized_pnl_usd >= 0 ? "text-up" : "text-down"}`}>
                    {t.side === "SELL" && t.position?.realized_pnl_usd != null ? signedUsd(t.position.realized_pnl_usd) : "—"}
                    {t.side === "SELL" && t.position?.exit_reason && <div className="text-[13px] text-faint">{EXIT_LABEL[t.position.exit_reason] ?? t.position.exit_reason}</div>}
                  </td>
                  <td className="max-w-56 px-3 text-[12px]">
                    {t.transactions.map((x) => (
                      <div key={x.signature} className="truncate text-muted" title={x.signature}>
                        {x.signature.startsWith("paper-") ? <span className="text-faint">simulated</span> : (
                          <a className="text-neon underline" href={`https://solscan.io/tx/${x.signature}`} target="_blank" rel="noreferrer noopener">{short(x.signature, 6)}</a>
                        )}{!x.signature.startsWith("paper-") && ` ${x.status.toLowerCase()}`}
                      </div>
                    ))}
                    {t.error && <div className="truncate text-down/90" title={t.error}>{t.error}</div>}
                    {t.route && <div className="text-faint">{t.route.join(" → ")}</div>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && data.total > PAGE && (
        <div className="flex items-center justify-end gap-2 border-t border-line/60 px-3 py-1.5 text-[13px]">
          <button className="rounded border border-line px-2 py-0.5 disabled:opacity-40" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Prev</button>
          <span className="num text-faint">{page + 1} / {Math.ceil(data.total / PAGE)}</span>
          <button className="rounded border border-line px-2 py-0.5 disabled:opacity-40" disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage((p) => p + 1)}>Next</button>
        </div>
      )}
    </Panel>
  );
}
