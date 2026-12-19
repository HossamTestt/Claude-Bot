"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Dashboard } from "@/lib/types";
import { Panel } from "./ui";

type Cfg = Record<string, unknown> & { filters: Record<string, unknown>; weights: Record<string, number> };

interface FieldDef {
  key: string;
  label: string;
  group?: "filters";
  step?: number;
  hint?: string;
}

const SECTIONS: { title: string; fields: FieldDef[] }[] = [
  { title: "Scoring", fields: [
    { key: "min_score", label: "Min score to trade", hint: "0–100" },
    { key: "watchlist_score", label: "Watchlist score" },
    { key: "high_priority_score", label: "High-priority score" },
    { key: "min_confidence", label: "Min confidence", step: 0.05, hint: "0–1" },
  ] },
  { title: "Position sizing & exits", fields: [
    { key: "max_position_pct", label: "Max position % equity", step: 0.1 },
    { key: "max_position_usd", label: "Max position $" },
    { key: "stop_loss_pct", label: "Stop-loss %", step: 0.5 },
    { key: "take_profit_pct", label: "Take-profit %", step: 0.5 },
    { key: "trailing_activation_pct", label: "Trailing activation %", step: 0.5 },
    { key: "trailing_distance_pct", label: "Trailing distance %", step: 0.5 },
    { key: "max_hold_minutes", label: "Max hold (min)" },
  ] },
  { title: "Scalping & re-entry (pullback, cooldown, limits)", fields: [
    { key: "scalp_pullback_pct", label: "Min dip pullback %", step: 1 },
    { key: "scalp_min_buys_m5", label: "Min 5m buys on bounce" },
    { key: "scalp_min_buy_ratio", label: "Min buy/sell ratio", step: 0.05 },
    { key: "scalp_max_reentries", label: "Max re-entries / token" },
    { key: "scalp_reentry_cooldown_minutes", label: "Re-entry cooldown (min)", step: 0.5 },
  ] },
  { title: "Snipe · sizing, exits & breakers (all profiles)", fields: [
    { key: "snipe_position_pct", label: "Position % equity", step: 0.5 },
    { key: "snipe_max_position_usd", label: "Max position $" },
    { key: "snipe_max_open_positions", label: "Max open positions" },
    { key: "snipe_max_exposure_pct", label: "Max exposure %", step: 1 },
    { key: "snipe_take_profit_pct", label: "Take-profit %", step: 0.5, hint: "DEX_SCALPING uses Position sizing & exits" },
    { key: "snipe_stop_loss_pct", label: "Stop-loss %", step: 0.5 },
    { key: "snipe_trailing_activation_pct", label: "Trailing activation %", step: 0.5 },
    { key: "snipe_trailing_distance_pct", label: "Trailing distance %", step: 0.5 },
    { key: "snipe_max_hold_minutes", label: "Max hold (min)", step: 1 },
    { key: "trailing_exec_buffer_pct", label: "Trail fires early by %", step: 0.1 },
    { key: "trailing_volatility_mult", label: "Trail ≥ N × move per check", step: 0.5 },
    { key: "liquidity_drop_exit_pct", label: "Exit if liquidity drops %", step: 5 },
    { key: "snipe_max_consecutive_losses", label: "Halt after N losses in a row" },
    { key: "snipe_max_daily_drawdown_pct", label: "Halt at daily drawdown %", step: 0.5 },
  ] },
  { title: "Pump.fun early launch (on-chain)", fields: [
    { key: "early_observation_seconds", label: "Watch before buying (s)" },
    { key: "early_max_age_minutes", label: "Max launch age (min)" },
    { key: "early_min_age_minutes", label: "Min launch age (min, 0 = off)", step: 1 },
    { key: "early_min_market_cap_usd", label: "Min market cap $ (0 = off)", step: 1000 },
    { key: "early_max_market_cap_usd", label: "Max market cap $ to enter (0 = off)", step: 5000 },
    { key: "early_min_progress_pct", label: "Min curve progress %", step: 1 },
    { key: "early_max_progress_pct", label: "Max curve progress %", step: 1 },
    { key: "early_min_real_sol", label: "Min real SOL in curve", step: 0.5 },
    { key: "early_max_roundtrip_cost_pct", label: "Max buy+sell cost %", step: 0.5 },
    { key: "early_curve_fee_bps", label: "Assumed curve fee (bps)" },
    { key: "early_min_txns", label: "Min trades" },
    { key: "early_min_buys", label: "Min buys" },
    { key: "early_min_sells", label: "Min sells" },
    { key: "early_min_buy_ratio", label: "Min buy/sell ratio", step: 0.05 },
    { key: "early_min_unique_buyers", label: "Min unique buyers" },
    { key: "early_max_creator_hold_pct", label: "Max creator holding %", step: 1 },
    { key: "early_max_top10_pct", label: "Max top-10 wallets %", step: 1 },
    { key: "early_max_single_holder_pct", label: "Max single wallet %", step: 1 },
    { key: "early_max_bundle_buys", label: "Max bundled buys" },
    { key: "early_max_top_buyer_volume_pct", label: "Max one buyer's volume %", step: 1 },
    { key: "early_max_round_trip_wallet_pct", label: "Max buy-and-sell wallets %", step: 1 },
    { key: "early_min_momentum_pct", label: "Min price change in window %", step: 0.5 },
    { key: "early_max_momentum_pct", label: "Max price change in window %", step: 1 },
    { key: "early_max_new_per_scan", label: "Launches checked / scan" },
    { key: "early_tx_sample", label: "Transactions read / check" },
  ] },
  { title: "PumpSwap & DEX filters", fields: [
    { key: "pumpswap_max_pair_age_hours", label: "PumpSwap profile: max pool age (h)", step: 1 },
    { key: "snipe_min_liquidity_usd", label: "Min liquidity $" },
    { key: "snipe_min_age_minutes", label: "Min pair age (min)" },
    { key: "snipe_min_txns_h1", label: "Min txns / 1h" },
    { key: "snipe_min_volume_h1_usd", label: "Min 1h volume $" },
    { key: "snipe_min_sell_share_pct", label: "Min sellers % of txns", step: 1 },
    { key: "snipe_max_turnover_h1", label: "Max 1h volume ÷ liquidity", step: 1 },
    { key: "snipe_max_avg_trade_usd", label: "Max avg trade $" },
    { key: "snipe_min_holders", label: "Min holders" },
    { key: "snipe_max_top10_holder_pct", label: "Max top-10 holders %" },
    { key: "snipe_max_single_holder_pct", label: "Max single holder %" },
  ] },
  { title: "PumpSwap entry", fields: [
    { key: "snipe_min_buys_m5", label: "Min 5m buys" },
    { key: "snipe_min_buy_ratio", label: "Min buy/sell ratio", step: 0.05 },
    { key: "snipe_min_m5_change_pct", label: "Min 5m momentum %", step: 0.5 },
    { key: "snipe_max_m5_change_pct", label: "Max 5m rise % (skip tops)", step: 1 },
    { key: "snipe_min_ta_score", label: "Min chart score", hint: "0–100" },
    { key: "snipe_max_rsi", label: "Max RSI" },
    { key: "snipe_min_room_to_resistance_pct", label: "Min room to resistance %", step: 0.5 },
  ] },
  { title: "New pools (just got liquidity)", fields: [
    { key: "new_pool_take_profit_pct", label: "Take-profit %", step: 1 },
    { key: "new_pool_stop_loss_pct", label: "Stop-loss %", step: 1 },
    { key: "new_pool_max_hold_minutes", label: "Max hold (min)", step: 1 },
    { key: "new_pool_min_age_minutes", label: "Min pool age (min)", step: 0.5 },
    { key: "new_pool_max_age_minutes", label: "Max pool age (min)", step: 1 },
    { key: "new_pool_min_liquidity_usd", label: "Min liquidity $", step: 1000 },
    { key: "new_pool_min_lp_locked_pct", label: "Min LP locked/burnt %", step: 5 },
    { key: "new_pool_max_top10_pct", label: "Max top-10 holders %", step: 1 },
    { key: "new_pool_min_buys_m5", label: "Min 5m buys" },
    { key: "new_pool_min_sells_m5", label: "Min 5m sells (proof selling works)" },
    { key: "new_pool_min_buy_ratio", label: "Min buy/sell ratio", step: 0.05 },
    { key: "new_pool_max_m5_change_pct", label: "Max 5m rise % (too late)", step: 1 },
    { key: "new_pool_liquidity_drop_exit_pct", label: "Exit if liquidity drops %", step: 1 },
  ] },
  { title: "DEX scalping (established pairs)", fields: [
    { key: "scalp_dex_min_pair_age_minutes", label: "Min pair age (min)" },
    { key: "scalp_dex_min_liquidity_usd", label: "Min liquidity $" },
    { key: "scalp_dex_max_pullback_pct", label: "Max pullback % (else breakdown)", step: 1 },
    { key: "scalp_dex_min_volume_ratio", label: "Min 5m volume vs hourly pace", step: 0.1 },
    { key: "scalp_dex_min_reward_risk", label: "Min reward/risk", step: 0.1 },
  ] },
  { title: "Re-entry engine", fields: [
    { key: "snipe_recheck_minutes", label: "Re-check token every (min)", step: 0.5 },
    { key: "snipe_loss_cooldown_minutes", label: "Wait after a loss (min)", step: 1 },
    { key: "snipe_token_window_hours", label: "Re-entry window (h)", step: 0.5 },
    { key: "reentry_max_pullback_pct", label: "Max dip % (else deteriorated)", step: 1 },
    { key: "reentry_min_liquidity_ratio", label: "Min liquidity vs last entry", step: 0.05 },
    { key: "reentry_stop_loss_extra_ta", label: "Extra chart score after a stop-loss", step: 1 },
    { key: "reentry_max_score_drop", label: "Max score drop vs last entry", step: 1 },
  ] },
  { title: "Risk limits", fields: [
    { key: "max_open_positions", label: "Max open positions" },
    { key: "max_portfolio_exposure_pct", label: "Max exposure %", step: 0.5 },
    { key: "max_daily_drawdown_pct", label: "Max daily drawdown %", step: 0.5 },
    { key: "max_consecutive_losses", label: "Max consecutive losses" },
    { key: "max_daily_trades", label: "Max trades / day" },
    { key: "max_slippage_bps", label: "Max slippage (bps)" },
    { key: "max_price_impact_pct", label: "Max price impact %", step: 0.1 },
    { key: "max_pool_share_pct", label: "Max % of pool liquidity", step: 0.1 },
  ] },
  { title: "Security filter", fields: [
    { key: "min_liquidity_usd", label: "Min liquidity $", group: "filters" },
    { key: "max_top10_holder_pct", label: "Max top-10 holders %", group: "filters" },
    { key: "max_single_holder_pct", label: "Max single holder %", group: "filters" },
    { key: "min_lp_locked_pct", label: "Min LP locked/burnt %", group: "filters" },
    { key: "min_token_age_minutes", label: "Min token age (min)", group: "filters" },
    { key: "max_token_age_hours", label: "Max token age (h)", group: "filters" },
  ] },
  { title: "Scheduling & simulation", fields: [
    { key: "scan_interval_seconds", label: "Scan interval (s)" },
    { key: "monitor_interval_seconds", label: "Monitor interval (s)" },
    { key: "max_candidates_per_scan", label: "Candidates / scan" },
    { key: "paper_extra_slippage_bps", label: "Paper extra slippage (bps)" },
    { key: "network_fee_lamports", label: "Network fee (lamports)" },
  ] },
];

const PHRASE = "I AUTHORIZE LIVE TRADING WITH REAL FUNDS";

const PROFILES: [string, string][] = [
  ["PUMP_FUN_EARLY_LAUNCH", "Pump.fun early launch"],
  ["PUMPSWAP_DEX", "PumpSwap (graduated)"],
  ["DEX_SCALPING", "DEX scalping"],
  ["NEW_POOL", "New pools (just got liquidity)"],
];

export function Settings({ d, onChanged }: { d: Dashboard | null; onChanged: () => void }) {
  const [cfg, setCfg] = useState<Cfg | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [phrase, setPhrase] = useState("");

  useEffect(() => {
    api<{ trading: Cfg }>("config").then((r) => setCfg(r.trading)).catch((e) => setMsg({ ok: false, text: `Config unavailable: ${e.message}` }));
  }, []);

  const val = (f: FieldDef) => {
    const k = `${f.group ?? ""}.${f.key}`;
    if (k in draft) return draft[k];
    const src = f.group ? cfg?.filters : cfg;
    return String((src as Record<string, unknown> | undefined)?.[f.key] ?? "");
  };

  async function save() {
    if (!cfg) return;
    const values: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(draft)) {
      const [group, key] = k.split(".");
      const n = Number(v);
      if (v.trim() === "" || Number.isNaN(n)) {
        setMsg({ ok: false, text: `${key}: not a number` });
        return;
      }
      if (group) values[group] = { ...(values[group] as object), [key]: n };
      else values[key] = n;
    }
    if (Object.keys(values).length === 0) return;
    setBusy(true);
    try {
      const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values } });
      setCfg(r.trading);
      setDraft({});
      setMsg({ ok: true, text: "Saved. New values apply from the next cycle." });
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function action(path: string, body?: unknown, okText?: string) {
    setBusy(true);
    try {
      await api(path, { method: "POST", body });
      setMsg({ ok: true, text: okText ?? "Done." });
      const r = await api<{ trading: Cfg }>("config");
      setCfg(r.trading);
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function toggleAutonomous() {
    if (!cfg) return;
    setBusy(true);
    try {
      const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: { autonomous: !cfg.autonomous } } });
      setCfg(r.trading);
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const st = d?.status;
  const mode = (cfg?.mode as string) ?? st?.mode;
  const input = "num w-full rounded border border-line bg-ink-850 px-2 py-1 text-[13px] text-bone focus:border-neon focus:outline-none";
  const modeBtn = (m: string, cls: string) =>
    `rounded-md border px-3 py-1.5 text-[13px] font-bold ${mode === m ? cls : "border-line text-muted hover:text-bone"}`;

  return (
    <Panel title="Settings" accent="ai">
      {!cfg ? <div className="text-[13px] text-faint">{msg?.text ?? "Loading configuration…"}</div> : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] text-faint">Trading mode</span>
            <button disabled={busy} className={modeBtn("PAPER", "border-cyan-400/60 bg-cyan-400/10 text-cyanx")} onClick={() => action("control/mode", { mode: "PAPER" }, "Mode: PAPER")}>PAPER</button>
            <button disabled={busy} className={modeBtn("APPROVAL", "border-amber-400/60 bg-amber-400/10 text-caution")} onClick={() => action("control/mode", { mode: "APPROVAL" }, "Mode: APPROVAL")}>APPROVAL</button>
            <span className={modeBtn("LIVE", "border-red-500/70 bg-red-500/15 text-down")}>LIVE {st?.live_authorized ? "· AUTHORIZED" : "· LOCKED"}</span>
            <label className="ml-auto flex items-center gap-2 text-[13px] text-muted">
              <input type="checkbox" checked={Boolean(cfg.pump_graduated_only)} onChange={async () => {
                setBusy(true);
                try {
                  const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: { pump_graduated_only: !cfg.pump_graduated_only } } });
                  setCfg(r.trading);
                  setMsg({ ok: true, text: `Pump.fun graduated-only ${r.trading.pump_graduated_only ? "enabled" : "disabled"}.` });
                  onChanged();
                } catch (e) { setMsg({ ok: false, text: `Error: ${(e as Error).message}` }); } finally { setBusy(false); }
              }} disabled={busy} /> Pump.fun movers only
            </label>
            <label className="flex items-center gap-2 text-[13px] text-muted">
              <input type="checkbox" checked={Boolean(cfg.scalp_enabled)} onChange={async () => {
                setBusy(true);
                try {
                  const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: { scalp_enabled: !cfg.scalp_enabled } } });
                  setCfg(r.trading);
                  setMsg({ ok: true, text: `Scalping ${r.trading.scalp_enabled ? "enabled" : "disabled"}.` });
                  onChanged();
                } catch (e) { setMsg({ ok: false, text: `Error: ${(e as Error).message}` }); } finally { setBusy(false); }
              }} disabled={busy} /> Scalping mode
            </label>
            <label className="flex items-center gap-2 text-[13px] text-muted">
              <input type="checkbox" checked={Boolean(cfg.autonomous)} onChange={toggleAutonomous} disabled={busy} /> Autonomous execution
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[12px] text-faint">Strategy</span>
            {(["STANDARD", "SNIPE"] as const).map((sname) => (
              <button key={sname} disabled={busy}
                className={`rounded-md border px-3 py-1.5 text-[13px] font-bold ${cfg.strategy === sname
                  ? sname === "SNIPE" ? "border-fuchsia-400/60 bg-fuchsia-500/10 text-ai" : "border-cyan-400/60 bg-cyan-400/10 text-cyanx"
                  : "border-line text-muted hover:text-bone"}`}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: { strategy: sname } } });
                    setCfg(r.trading);
                    setMsg({ ok: true, text: `Strategy: ${sname}. Open positions keep the exit rules they were opened with.` });
                    onChanged();
                  } catch (e) { setMsg({ ok: false, text: `Error: ${(e as Error).message}` }); } finally { setBusy(false); }
                }}>
                {sname === "SNIPE" ? "SNIPE · snatch & run" : "STANDARD"}
              </button>
            ))}
            <span className="text-[12px] text-faint">
              {cfg.strategy === "SNIPE"
                ? "Three independent profiles, each with its own filters: Pump.fun launches (on-chain, watched before buying), graduated PumpSwap pools, and pullback scalps on established DEX pairs. Real tokens only; quick exits; disciplined re-entry."
                : "Full security filter + score threshold before any entry."}
            </span>
          </div>

          {cfg.strategy === "SNIPE" && (
            <div className="flex flex-wrap items-center gap-3 text-[13px]">
              <span className="text-[12px] text-faint">Profiles</span>
              {PROFILES.map(([pk, plabel]) => {
                const on = ((cfg.snipe_profiles as string[] | undefined) ?? []).includes(pk);
                return (
                  <label key={pk} className="flex items-center gap-1.5 text-muted">
                    <input type="checkbox" checked={on} disabled={busy} onChange={async () => {
                      const cur = (cfg.snipe_profiles as string[] | undefined) ?? [];
                      const next = on ? cur.filter((x) => x !== pk) : [...cur, pk];
                      setBusy(true);
                      try {
                        const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: { snipe_profiles: next } } });
                        setCfg(r.trading);
                        setMsg({ ok: true, text: `${plabel} ${on ? "off" : "on"}` });
                        onChanged();
                      } catch (e) { setMsg({ ok: false, text: `Error: ${(e as Error).message}` }); } finally { setBusy(false); }
                    }} /> {plabel}
                  </label>
                );
              })}
            </div>
          )}

          <details className="rounded border border-red-500/30 bg-red-500/5 p-2 text-[13px]">
            <summary className="cursor-pointer font-semibold text-down">Live trading authorization</summary>
            <div className="mt-2 space-y-2 text-muted">
              {!st?.live_trading_enabled_env ? (
                <p>Live trading is <b>disabled on the server</b> (LIVE_TRADING_ENABLED=false). See CONFIGURATION.md → “Enabling live trading safely”. It cannot be enabled from this page.</p>
              ) : st.live_authorized ? (
                <div className="flex items-center gap-2">
                  <span>Authorized for wallet <span className="num">{st.live_wallet}</span>.</span>
                  <button disabled={busy} className="rounded border border-line px-2 py-1 text-[13px] hover:border-amber-400/60" onClick={() => action("control/live/revoke", undefined, "Live trading revoked")}>Revoke</button>
                </div>
              ) : (
                <>
                  <p>Real funds will be traded autonomously by the dedicated wallet configured on the server. Preflight checks run before authorization. Type the phrase exactly:</p>
                  <p className="num text-down">{PHRASE}</p>
                  <div className="flex gap-2">
                    <input aria-label="Live authorization phrase" className={input} value={phrase} onChange={(e) => setPhrase(e.target.value)} />
                    <button disabled={busy || phrase !== PHRASE} className="rounded border border-red-500/60 bg-red-500/10 px-3 text-[13px] font-bold text-down disabled:opacity-40"
                      onClick={() => action("control/live/authorize", { confirmation: phrase }, "LIVE trading authorized")}>Authorize</button>
                  </div>
                </>
              )}
            </div>
          </details>

          {msg && (
            <div className={`rounded border px-3 py-2 text-[13px] ${msg.ok ? "border-emerald-500/40 bg-emerald-500/10 text-up" : "border-red-500/40 bg-red-500/10 text-down"}`} role="status">
              {msg.text}
            </div>
          )}

          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {SECTIONS.map((s) => (
              <fieldset key={s.title} className="space-y-1.5">
                <legend className="mb-1 text-[12px] text-faint">{s.title}</legend>
                {s.fields.map((f) => {
                  const k = `${f.group ?? ""}.${f.key}`;
                  return (
                    <label key={k} className="grid grid-cols-[1fr_110px] items-center gap-2 text-[13px] text-muted">
                      <span>{f.label}{f.hint && <span className="text-faint"> ({f.hint})</span>}</span>
                      <input className={`${input} ${k in draft ? "border-neon" : ""}`} type="number" step={f.step ?? 1} value={val(f)} onChange={(e) => setDraft((x) => ({ ...x, [k]: e.target.value }))} />
                    </label>
                  );
                })}
              </fieldset>
            ))}
          </div>
          <div className="flex items-center gap-3">
            <button disabled={busy || Object.keys(draft).length === 0} onClick={save} className="rounded-md border border-neon/70 bg-neon/15 px-4 py-1.5 text-[13px] font-bold text-cyanx disabled:opacity-40">SAVE CHANGES</button>
            <button disabled={busy || Object.keys(draft).length === 0} onClick={() => setDraft({})} className="text-[13px] text-muted disabled:opacity-40">Discard</button>
            <button disabled={busy} onClick={() => action("control/scan-now", undefined, "Scan complete")} className="ml-auto rounded-md border border-cyan-400/50 px-3 py-1.5 text-[13px] text-cyanx disabled:opacity-40">Run scan now</button>
          </div>
          {msg && <div className={`text-[13px] ${msg.ok ? "text-up" : "text-down"}`} role="status">{msg.text}</div>}
          <p className="text-[12px] text-faint">Defaults are initial configurable values, not validated or optimal trading settings. API keys and wallet secrets are configured only in the server environment.</p>
        </div>
      )}
    </Panel>
  );
}
