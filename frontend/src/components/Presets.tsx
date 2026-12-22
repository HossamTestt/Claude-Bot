"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Panel } from "./ui";

interface Row { name: string; saved_at: string | null; error: string | null; settings_mode: string | null }
interface State { presets: Row[]; last_loaded: string | null; error: string | null }

/** Your named presets (backend/presets.json). `onLoaded` runs after the settings were replaced. */
export function Presets({ onLoaded }: { onLoaded: () => void }) {
  const [st, setSt] = useState<State | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    api<State>("presets").then(setSt).catch((e) => setMsg({ ok: false, text: `Presets unavailable: ${e.message}` }));
  }, []);

  async function run(action: "save" | "load" | "rename" | "delete", body: Record<string, unknown>, text: string) {
    setBusy(true);
    try {
      setSt(await api<State>(`presets/${action}`, { method: "POST", body }));
      setMsg({ ok: true, text });
      if (action === "save") setName("");
      if (action === "load") onLoaded();
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  function save() {
    const n = name.trim();
    const exists = st?.presets.some((p) => p.name === n) ?? false;
    if (exists && !confirm(`Replace the preset ${n} with the current settings?`)) return;
    run("save", { name: n, overwrite: exists }, `Saved ${n}`);
  }

  function rename(p: Row) {
    const to = prompt(`New name for ${p.name}`, p.name)?.trim();
    if (to && to !== p.name) run("rename", { name: p.name, to }, `Renamed to ${to}`);
  }

  const btn = "rounded-md bg-ink-800 px-3 py-1.5 text-[14px] text-bone hover:bg-ink-700 disabled:opacity-40";
  return (
    <Panel title="My presets">
      <div className="max-w-[640px]">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); save(); }}>
          <input aria-label="Preset name" placeholder="my-scalp" value={name} onChange={(e) => setName(e.target.value)} maxLength={30}
            className="min-w-0 flex-1 rounded-md border border-line bg-ink-950 px-3 py-1.5 text-[15px] text-bone placeholder:text-faint focus:border-neon focus:outline-none" />
          <button disabled={busy || !name.trim()} className="rounded-md bg-neon px-4 text-[14px] font-medium text-ink-950 disabled:opacity-40">Save current settings</button>
        </form>
        {(st?.error || msg) && <p role="status" className={`mt-3 text-[14px] ${st?.error || !msg?.ok ? "text-down" : "text-up"}`}>{st?.error ?? msg?.text}</p>}
        <ul className="mt-3 divide-y divide-line">
          {st?.presets.map((p) => (
            <li key={p.name} className="flex flex-wrap items-center gap-2 py-3 text-[15px] text-bone">
              <span className="min-w-0 flex-1 basis-48">{p.name}
                <span className="text-muted">{p.settings_mode ? ` ${p.settings_mode.toLowerCase()}` : ""}{p.name === st.last_loaded ? ", loaded last" : ""}</span>
                {p.error && <span className="block text-[13px] text-down">{p.error}</span>}</span>
              <button className={btn} disabled={busy || !!p.error} aria-label={`Load ${p.name}`}
                onClick={() => confirm(`Load ${p.name}? It replaces all current settings and switches to paper trading.`) && run("load", { name: p.name }, `Loaded ${p.name} in paper mode`)}>Load</button>
              <button className={btn} disabled={busy} aria-label={`Rename ${p.name}`} onClick={() => rename(p)}>Rename</button>
              <button className={btn} disabled={busy} aria-label={`Delete ${p.name}`}
                onClick={() => confirm(`Delete the preset ${p.name}?`) && run("delete", { name: p.name }, `Deleted ${p.name}`)}>Delete</button>
            </li>
          ))}
        </ul>
        {st && !st.error && st.presets.length === 0 && <p className="mt-3 text-[14px] text-muted">No presets yet. Set the bot up the way you like, then save it under a name.</p>}
        <p className="mt-3 text-[13px] text-faint">A preset always loads in paper mode. Open trades keep the exits they were opened with. The blacklist is shared by all presets.</p>
      </div>
    </Panel>
  );
}
