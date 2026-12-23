"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Dashboard } from "@/lib/types";
import { Blacklist } from "./Blacklist";
import { Channels } from "./Channels";
import { SOURCE_LABEL } from "./Overview";
import { Presets } from "./Presets";
import { Panel } from "./ui";

/** One setting as served by GET /config/schema (backend/app/schemas/settings_catalog.py, shared with the Telegram bot). */
export interface SettingDef {
  key: string; // "field", or nested: "filters.field", "sources.dex.field"
  label: string;
  kind: "int" | "float" | "bool" | "choice" | "multi" | "text";
  unit: string;
  step: number;
  risk: string;
  min: number | null;
  max: number | null;
  choices: string[] | null;
}
export interface SettingSection { id: string; title: string; settings: SettingDef[] }

type Cfg = Record<string, unknown>;

const LIVE = "live";
const PRESETS = "presets";
const BLACKLIST = "blacklist";
const REAL_MONEY = "Let this source buy with real money? It does so only while live trading is authorized.";
const isRealMoney = (key: string, on: unknown) => key.startsWith("sources.") && key.endsWith(".paper") && Boolean(on);
const PHRASE = "I AUTHORIZE LIVE TRADING WITH REAL FUNDS";

const CHOICE_LABELS: Record<string, string> = {
  PUMP_FUN_EARLY_LAUNCH: "Pump.fun early launch",
  PUMPSWAP_DEX: "PumpSwap (graduated)",
  DEX_SCALPING: "DEX scalping",
  NEW_POOL: "New pools",
  SNIPE: "Snipe",
  STANDARD: "Standard",
  PAPER: "Paper (virtual money)",
  APPROVAL: "Ask me first",
  CLOSE_ALL: "Close everything",
  HOLD: "Hold positions, stop buying",
  BASIC: "Basic",
  ADVANCED: "Advanced",
  TRADE: "Trade",
  medium: "Medium",
  high: "High",
  veryHigh: "Very high",
  SCALP: "Scalp",
};

export function readSetting(cfg: Cfg, key: string): unknown {
  return key.split(".").reduce<unknown>((o, k) => (o as Cfg | undefined)?.[k], cfg);
}

/** Nested PATCH body: {"filters.min_liquidity_usd": 5} → {filters: {min_liquidity_usd: 5}}. */
export function toPatch(values: Record<string, unknown>): Cfg {
  const out: Cfg = {};
  for (const [key, v] of Object.entries(values)) {
    const parts = key.split(".");
    const name = parts.pop()!;
    let o = out;
    for (const p of parts) o = (o[p] ??= {}) as Cfg;
    o[name] = v;
  }
  return out;
}

// settings sections with a list of channels or wallets under them
const LISTS: Record<string, "telegram" | "calls" | "copy_wallets"> = { src_telegram: "telegram", src_calls: "calls", src_copy: "copy_wallets" };

function realSources(cfg: Cfg): string {
  return Object.entries((cfg.sources ?? {}) as Record<string, Cfg>)
    .filter(([, r]) => r.enabled && !r.paper).map(([k]) => SOURCE_LABEL[k] ?? k).join(", ");
}

export function Settings({ d, onChanged }: { d: Dashboard | null; onChanged: () => void }) {
  const [cfg, setCfg] = useState<Cfg | null>(null);
  const [sections, setSections] = useState<SettingSection[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [phrase, setPhrase] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  useEffect(() => {
    Promise.all([api<{ trading: Cfg }>("config"), api<{ sections: SettingSection[] }>("config/schema")])
      .then(([c, s]) => { setSections(s.sections); setCfg(c.trading); })
      .catch((e) => setMsg({ ok: false, text: `Config unavailable: ${e.message}` }));
  }, []);

  async function run(fn: () => Promise<void>, okText: string) {
    setBusy(true);
    try {
      await fn();
      setMsg({ ok: true, text: okText });
      onChanged();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const patch = (values: Record<string, unknown>, okText: string) => run(async () => {
    const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: toPatch(values) } });
    setCfg(r.trading);
  }, okText);

  const action = (path: string, body: unknown, okText: string) => run(async () => {
    await api(path, { method: "POST", body });
    setCfg((await api<{ trading: Cfg }>("config")).trading);
  }, okText);

  async function save() {
    const values: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(draft)) {
      if (defs.get(k)?.kind === "text") {
        values[k] = v.trim();
        continue;
      }
      if (v.trim() === "" || Number.isNaN(Number(v))) {
        setMsg({ ok: false, text: `${defs.get(k)?.label ?? k}: not a number` });
        return;
      }
      values[k] = Number(v);
    }
    await run(async () => {
      const r = await api<{ trading: Cfg }>("config", { method: "PATCH", body: { values: toPatch(values) } });
      setCfg(r.trading);
      setDraft({});
    }, "Saved. New values apply from the next cycle.");
  }

  const defs = new Map(sections.flatMap((s) => s.settings).map((f) => [f.key, f]));
  const st = d?.status;
  const changes = Object.keys(draft).length;
  const input = "num w-full rounded-md border border-line bg-ink-950 px-3 py-1.5 text-[15px] text-bone focus:border-neon focus:outline-none";
  const pick = (on: boolean) =>
    `rounded-md px-3 py-1.5 text-[14px] ${on ? "bg-neon font-medium text-ink-950" : "bg-ink-800 text-muted hover:text-bone"}`;

  function choose(f: SettingDef, c: string) {
    const label = CHOICE_LABELS[c] ?? c;
    if (f.key === "mode") return action("control/mode", { mode: c }, `Mode: ${c}`);
    if (f.kind === "multi") {
      const cur = (readSetting(cfg!, f.key) as string[]) ?? [];
      const on = cur.includes(c);
      return patch({ [f.key]: on ? cur.filter((x) => x !== c) : [...cur, c] }, `${label} ${on ? "off" : "on"}`);
    }
    return patch({ [f.key]: c }, `${f.label}: ${label}`);
  }

  function field(f: SettingDef) {
    const v = readSetting(cfg!, f.key);
    if (f.kind === "bool") {
      return (
        <label key={f.key} className="flex cursor-pointer items-center justify-between gap-6 py-3 text-[15px] text-bone">
          <span>{f.label}</span>
          <input type="checkbox" role="switch" checked={Boolean(v)} disabled={busy} className="peer sr-only"
            onChange={() => (!isRealMoney(f.key, v) || confirm(REAL_MONEY)) && patch({ [f.key]: !v }, `${f.label}: ${v ? "off" : "on"}`)} />
          <span aria-hidden className={`flex h-6 w-11 shrink-0 items-center rounded-full p-0.5 transition-colors peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-neon ${v ? "bg-neon" : "bg-ink-700"}`}>
            <span className={`h-5 w-5 rounded-full transition-transform ${v ? "translate-x-5 bg-ink-950" : "bg-muted"}`} />
          </span>
        </label>
      );
    }
    if (f.kind === "choice" || f.kind === "multi") {
      return (
        <div key={f.key} role="group" aria-label={f.label} className="py-3 text-[15px] text-bone">
          <span>{f.label}</span>
          <div className="mt-2 flex flex-wrap gap-2">
            {(f.choices ?? []).map((c) => {
              const on = Array.isArray(v) ? v.includes(c) : v === c;
              return <button key={c} type="button" aria-pressed={on} disabled={busy} className={pick(on)} onClick={() => choose(f, c)}>{CHOICE_LABELS[c] ?? c}</button>;
            })}
            {f.key === "mode" && v === "LIVE" && <span className="rounded-md bg-down px-3 py-1.5 text-[14px] font-medium text-ink-950">Live (real money)</span>}
          </div>
        </div>
      );
    }
    const edited = f.key in draft;
    return (
      <label key={f.key} className="grid grid-cols-[1fr_130px] items-center gap-6 py-2.5 text-[15px] text-bone">
        <span>{f.label}{f.unit && <span className="text-muted"> ({f.unit})</span>}
          {edited && <span className="num block text-[13px] text-neon">was {String(v ?? "empty")}</span>}</span>
        <input className={`${input} ${edited ? "border-neon" : ""}`} type={f.kind === "text" ? "text" : "number"} step={f.kind === "int" ? 1 : "any"}
          placeholder={f.kind === "text" ? "50:25, 100:50" : undefined}
          min={f.min ?? undefined} max={f.max ?? undefined} value={draft[f.key] ?? String(v ?? "")}
          onChange={(e) => {
            const x = e.target.value;
            setDraft((old) => {
              const next = { ...old, [f.key]: x };
              if (x === String(v ?? "")) delete next[f.key]; // typed back to the saved value: nothing to save
              return next;
            });
          }} />
      </label>
    );
  }

  if (!cfg) return <Panel title="Settings"><p className="text-[14px] text-muted">{msg?.text ?? "Loading settings…"}</p></Panel>;

  const q = query.trim().toLowerCase();
  const basic = cfg.settings_mode === "BASIC";
  const mode = defs.get("mode");
  // Basic mode: only its own few settings, the coin sources and paper / approval do anything, so only they are shown
  const visible = basic
    ? sections.filter((s) => s.id === "basic" || s.id.startsWith("src_")).map((s) => (s.id === "basic" && mode ? { ...s, settings: [...s.settings, mode] } : s))
    : sections;
  const current = visible.some((s) => s.id === open) || open === LIVE || open === PRESETS || open === BLACKLIST ? open : visible[0]?.id;
  const shown = q
    ? visible.map((s) => ({ ...s, settings: s.settings.filter((f) => f.label.toLowerCase().includes(q)) })).filter((s) => s.settings.length > 0)
    : visible.filter((s) => s.id === current);
  const nav = (on: boolean) => `w-full rounded-lg px-3 py-2 text-left text-[15px] whitespace-nowrap ${on ? "bg-ink-800 font-medium text-bone" : "text-muted hover:text-bone"}`;

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[270px_minmax(0,1fr)]">
      <aside className="min-w-0 lg:sticky lg:top-[125px]">
        <input type="search" aria-label="Find a setting" placeholder="Find a setting" value={query} onChange={(e) => setQuery(e.target.value)}
          className="w-full rounded-lg border border-line bg-ink-850 px-3 py-2 text-[15px] text-bone placeholder:text-faint focus:border-neon focus:outline-none" />
        <nav aria-label="Setting groups" className="scroll-thin mt-3 flex gap-1 overflow-x-auto lg:max-h-[calc(100vh-18rem)] lg:flex-col lg:overflow-y-auto">
          {visible.map((s) => {
            const edited = s.settings.filter((f) => f.key in draft).length;
            return (
              <button key={s.id} type="button" aria-current={!q && s.id === current ? "true" : undefined} className={`${nav(!q && s.id === current)} shrink-0`}
                onClick={() => { setOpen(s.id); setQuery(""); }}>
                {s.title}{edited > 0 && <span className="num ml-2 text-[13px] text-neon">{edited} changed</span>}
              </button>
            );
          })}
          <button type="button" aria-current={!q && current === PRESETS ? "true" : undefined} className={`${nav(!q && current === PRESETS)} shrink-0`}
            onClick={() => { setOpen(PRESETS); setQuery(""); }}>My presets</button>
          <button type="button" aria-current={!q && current === BLACKLIST ? "true" : undefined} className={`${nav(!q && current === BLACKLIST)} shrink-0`}
            onClick={() => { setOpen(BLACKLIST); setQuery(""); }}>Blacklist</button>
          <button type="button" aria-current={!q && current === LIVE ? "true" : undefined} className={`${nav(!q && current === LIVE)} shrink-0`}
            onClick={() => { setOpen(LIVE); setQuery(""); }}>Live trading (real money)</button>
        </nav>
      </aside>

      <div className="flex min-w-0 flex-col gap-5">
        {shown.map((s) => (
          <Panel key={s.id} title={s.title}>
            {s.id.startsWith("src_") && <p className="mb-2 max-w-[640px] text-[14px] text-muted">These limits come on top of the safety checks and the strategy filters: they can only be stricter. A coin bought by one source is never bought by another.</p>}
            {basic && s.id === "basic" && <p className="mb-2 max-w-[640px] text-[14px] text-muted">The safety checks always run, with their default limits. Your Advanced settings are kept and come back when you switch.</p>}
            <div className="max-w-[640px] divide-y divide-line">{s.settings.map(field)}</div>
            {!q && LISTS[s.id] && <Channels key={s.id} source={LISTS[s.id]} />}
          </Panel>
        ))}
        {q && shown.length === 0 && <p className="text-[15px] text-muted">No setting matches “{query}”. Try a shorter word, such as “stop” or “size”.</p>}
        {!q && current === PRESETS && (
          <Presets onLoaded={() => {
            setDraft({});
            api<{ trading: Cfg }>("config").then((c) => setCfg(c.trading)).catch((e) => setMsg({ ok: false, text: e.message }));
            onChanged();
          }} />
        )}
        {!q && current === BLACKLIST && <Blacklist />}
        {!q && current === LIVE && (
          <Panel title="Live trading (real money)">
            <div className="max-w-[70ch] space-y-3 text-[15px] text-muted">
              <p>Every coin source stays on paper until you switch off “Paper only” in its settings. Sources that may use real money now: <span className="text-bone">{realSources(cfg) || "none"}</span>.</p>
              {!st?.live_trading_enabled_env ? (
                <p>Live trading is turned off on the server (LIVE_TRADING_ENABLED=false) and cannot be turned on from this page. CONFIGURATION.md explains how, under “Enabling live trading safely”.</p>
              ) : st.live_authorized ? (
                <div className="flex flex-wrap items-center gap-3">
                  <span>Authorized for wallet <span className="num text-bone">{st.live_wallet}</span>.</span>
                  <button disabled={busy} className="rounded-md bg-ink-700 px-3 py-1.5 text-[14px] text-bone" onClick={() => action("control/live/revoke", undefined, "Live trading revoked")}>Revoke</button>
                </div>
              ) : (
                <>
                  <p>The bot would trade real funds on its own, from the wallet set up on the server. Checks run before it is authorized. Type this phrase exactly:</p>
                  <p className="font-medium text-down">{PHRASE}</p>
                  <div className="flex gap-2">
                    <input aria-label="Live authorization phrase" className={input} value={phrase} onChange={(e) => setPhrase(e.target.value)} />
                    <button disabled={busy || phrase !== PHRASE} className="rounded-md bg-down px-4 text-[14px] font-medium text-ink-950 disabled:opacity-40"
                      onClick={() => action("control/live/authorize", { confirmation: phrase }, "Live trading authorized")}>Authorize</button>
                  </div>
                </>
              )}
            </div>
          </Panel>
        )}

        <div className={`flex flex-wrap items-center gap-3 rounded-xl px-5 py-3 ${changes ? "sticky bottom-4 z-20 bg-ink-700" : ""}`}>
          <button disabled={busy || !changes} onClick={save} className="rounded-lg bg-neon px-4 py-2 text-[15px] font-medium text-ink-950 hover:brightness-110 disabled:opacity-40">Save changes{changes ? ` (${changes})` : ""}</button>
          {changes > 0 && <button disabled={busy} onClick={() => setDraft({})} className="text-[14px] text-bone">Discard</button>}
          {msg && <span className={`text-[14px] ${msg.ok ? "text-up" : "text-down"}`} role="status">{msg.text}</span>}
          <button disabled={busy} onClick={() => action("control/scan-now", undefined, "Scan complete")} className="ml-auto rounded-lg bg-ink-800 px-3.5 py-2 text-[14px] text-bone hover:bg-ink-700 disabled:opacity-40">Run a scan now</button>
        </div>
        <p className="max-w-[80ch] px-5 text-[13px] text-faint">Switches and choices apply at once; numbers apply when you save. The same settings are in Telegram under /settings. Starting values are not proven trading settings.</p>
      </div>
    </div>
  );
}
