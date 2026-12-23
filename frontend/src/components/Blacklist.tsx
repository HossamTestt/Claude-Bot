"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { Panel } from "./ui";

type Kind = "tokens" | "devs";
type State = Record<Kind, Record<string, string>>; // address → your note

const KINDS: { id: Kind; one: string; title: string; empty: string }[] = [
  { id: "tokens", one: "Coin", title: "Blocked coins", empty: "No blocked coins." },
  { id: "devs", one: "Dev wallet", title: "Blocked dev wallets", empty: "No blocked dev wallets. Block one to skip every coin it creates." },
];

/** Coins and dev wallets the bot must never buy, whatever the source, mode or preset. */
export function Blacklist() {
  const [st, setSt] = useState<State | null>(null);
  const [kind, setKind] = useState<Kind>("tokens");
  const [address, setAddress] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<State>("blacklist").then(setSt).catch((e) => setError(`Blacklist unavailable: ${e.message}`));
  }, []);

  async function change(body: { address: string; kind: Kind; listed: boolean; note?: string }) {
    setBusy(true);
    setError(null);
    try {
      setSt(await api<State>("blacklist", { method: "POST", body }));
      if (body.listed) {
        setAddress("");
        setNote("");
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const input = "min-w-0 flex-1 rounded-md border border-line bg-ink-950 px-3 py-1.5 text-[15px] text-bone placeholder:text-faint focus:border-neon focus:outline-none";
  return (
    <Panel title="Blacklist">
      <div className="max-w-[640px]">
        <p className="text-[14px] text-muted">The bot never buys these, whatever the source, mode or preset. Coins you already hold are not sold.</p>
        <form className="mt-3 space-y-2" onSubmit={(e) => { e.preventDefault(); change({ address: address.trim(), kind, listed: true, note: note.trim() }); }}>
          <div role="group" aria-label="What to block" className="flex gap-2">
            {KINDS.map((k) => (
              <button key={k.id} type="button" aria-pressed={kind === k.id} onClick={() => setKind(k.id)}
                className={`rounded-md px-3 py-1.5 text-[14px] ${kind === k.id ? "bg-neon font-medium text-ink-950" : "bg-ink-800 text-muted hover:text-bone"}`}>{k.one}</button>
            ))}
          </div>
          <input aria-label="Address to block" placeholder={kind === "tokens" ? "Coin address" : "Dev wallet address"} value={address} maxLength={44}
            onChange={(e) => setAddress(e.target.value)} className={`${input} w-full`} />
          <div className="flex gap-2">
            <input aria-label="Note (optional)" placeholder="Note (optional)" value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} className={input} />
            <button disabled={busy || address.trim().length < 32} className="rounded-md bg-neon px-4 text-[14px] font-medium text-ink-950 disabled:opacity-40">Block</button>
          </div>
        </form>
        {error && <p role="alert" className="mt-3 text-[14px] text-down">{error}</p>}
        {st && KINDS.map((k) => {
          const rows = Object.entries(st[k.id]);
          return (
            <section key={k.id} aria-label={k.title} className="mt-6">
              <h3 className="text-[15px] font-medium text-bone">{k.title}</h3>
              {rows.length === 0 && <p className="mt-1 text-[14px] text-muted">{k.empty}</p>}
              <ul className="divide-y divide-line">
                {rows.map(([a, text]) => (
                  <li key={a} className="flex items-center gap-3 py-2.5 text-[14px] text-bone">
                    <span className="min-w-0 flex-1"><span className="num break-all">{a}</span>{text && <span className="block text-[13px] break-words text-muted">{text}</span>}</span>
                    <button disabled={busy} aria-label={`Unblock ${a}`} onClick={() => change({ address: a, kind: k.id, listed: false })}
                      className="rounded-md bg-ink-800 px-3 py-1.5 text-[14px] hover:bg-ink-700 disabled:opacity-40">Unblock</button>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
    </Panel>
  );
}
