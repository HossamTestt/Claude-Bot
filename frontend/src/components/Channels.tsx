"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Source = "telegram" | "calls" | "copy_wallets";
interface Reader { state: string; detail: string }
interface Channel { source: Source; ref: string; title: string | null; ok: boolean; note: string }
interface Call { at: string; channel: string; title: string; source: Source | null; mint: string; result: string }
interface State { reader: Reader; wallets: Reader; channels: Channel[]; recent: Call[] }

const READER: Record<string, string> = {
  CONNECTED: "Connected",
  IDLE: "Nothing to read yet",
  OFF: "Not running",
  NOT_CONFIGURED: "Not set up",
  LOGIN_NEEDED: "Login needed",
  ERROR: "Cannot connect, trying again",
};

const TEXT: Record<Source, { title: string; input: string; hint: string; empty: string; latest: string }> = {
  telegram: { title: "Channels", input: "Channel link, @name or id", hint: "@name, t.me link or id", latest: "Latest calls",
    empty: "None yet. The reading account must be a member of a channel before the bot can read it." },
  calls: { title: "Call groups", input: "Channel link, @name or id", hint: "@name, t.me link or id", latest: "Latest calls",
    empty: "None yet. The reading account must be a member of a group before the bot can read it." },
  copy_wallets: { title: "Wallets", input: "Wallet address", hint: "Solana wallet address", latest: "Latest trades",
    empty: "None yet. Add the address of a wallet whose buys you want to copy." },
};

/** The channels or copied wallets of one source, whether each can be read, and its latest calls. */
export function Channels({ source }: { source: Source }) {
  const [st, setSt] = useState<State | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const load = () => api<State>("sources").then(setSt).catch((e) => setError(e.message));
    load();
    const t = setInterval(load, 10_000);
    return () => clearInterval(t);
  }, []);

  async function change(channel: string, listed: boolean) {
    setBusy(true);
    setError(null);
    try {
      setSt(await api<State>("sources/channels", { method: "POST", body: { source, channel, listed } }));
      if (listed) setName("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const rows = st?.channels.filter((c) => c.source === source) ?? [];
  const calls = st?.recent.filter((c) => c.source === source).slice(0, 10) ?? [];
  const text = TEXT[source];
  const reader = source === "copy_wallets" ? st?.wallets : st?.reader;
  return (
    <section aria-label={text.title} className="mt-6 max-w-[640px]">
      <h3 className="text-[15px] font-medium text-bone">{text.title}</h3>
      {reader && <p className="mt-1 text-[14px] text-muted">{READER[reader.state] ?? reader.state}{reader.detail && `, ${reader.detail}`}</p>}
      <form className="mt-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); change(name.trim(), true); }}>
        <input aria-label={text.input} placeholder={text.hint} value={name} onChange={(e) => setName(e.target.value)} maxLength={200}
          className="min-w-0 flex-1 rounded-md border border-line bg-ink-950 px-3 py-1.5 text-[15px] text-bone placeholder:text-faint focus:border-neon focus:outline-none" />
        <button disabled={busy || !name.trim()} className="rounded-md bg-neon px-4 text-[14px] font-medium text-ink-950 disabled:opacity-40">Add</button>
      </form>
      {error && <p role="alert" className="mt-2 text-[14px] text-down">{error}</p>}
      <ul className="mt-2 divide-y divide-line">
        {rows.map((c) => (
          <li key={c.ref} className="flex items-center gap-3 py-2.5 text-[15px] text-bone">
            <span className="min-w-0 flex-1 break-words">{c.title ?? c.ref}
              <span className={`block text-[13px] ${c.ok ? "text-up" : "text-muted"}`}>{c.title ? `${c.ref}, ` : ""}{c.note}</span></span>
            <button disabled={busy} aria-label={`Remove ${c.ref}`} onClick={() => change(c.ref, false)}
              className="rounded-md bg-ink-800 px-3 py-1.5 text-[14px] hover:bg-ink-700 disabled:opacity-40">Remove</button>
          </li>
        ))}
      </ul>
      {st && rows.length === 0 && <p className="mt-2 text-[14px] text-muted">{text.empty}</p>}
      {calls.length > 0 && (
        <>
          <h3 className="mt-5 text-[15px] font-medium text-bone">{text.latest}</h3>
          <ul className="mt-1 divide-y divide-line">
            {calls.map((c, i) => (
              <li key={`${c.at}-${i}`} className="py-2 text-[14px] break-words text-muted">
                <span className="text-bone">{c.title}</span> {c.mint && <span className="num">{c.mint.slice(0, 8)}</span>} {c.result}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
