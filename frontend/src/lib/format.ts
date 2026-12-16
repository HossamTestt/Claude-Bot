/** Formatting helpers. All return an explicit "n/a" for missing data — never a fake value. */
export const NA = "n/a";

export function usd(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return NA;
  const sign = v < 0 ? "-" : "";
  const a = Math.abs(v);
  if (a >= 1e9) return `${sign}$${(a / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${sign}$${(a / 1e6).toFixed(2)}M`;
  if (a >= 1e4) return `${sign}$${(a / 1e3).toFixed(1)}K`;
  return `${sign}$${a.toFixed(digits)}`;
}

export function signedUsd(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return NA;
  return `${v >= 0 ? "+" : ""}${usd(v)}`;
}

export function price(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return NA;
  if (v === 0) return "$0";
  if (Math.abs(v) < 0.0001) return `$${v.toPrecision(3)}`;
  if (Math.abs(v) < 1) return `$${v.toFixed(6)}`;
  return `$${v.toFixed(4)}`;
}

export function pct(v: number | null | undefined, digits = 1, signed = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return NA;
  return `${signed && v > 0 ? "+" : ""}${v.toFixed(digits)}%`;
}

export function age(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined || Number.isNaN(minutes)) return NA;
  if (minutes < 60) return `${Math.max(0, Math.round(minutes))}m`;
  if (minutes < 60 * 48) return `${(minutes / 60).toFixed(1)}h`;
  return `${Math.round(minutes / 1440)}d`;
}

export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "never";
  const s = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${(s / 3600).toFixed(1)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function time(iso: string | null | undefined): string {
  if (!iso) return NA;
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}

export function short(mint: string, n = 4): string {
  return mint.length > n * 2 + 1 ? `${mint.slice(0, n)}…${mint.slice(-n)}` : mint;
}

export function scoreColor(score: number | null | undefined): string {
  if (score === null || score === undefined) return "text-slate-500";
  if (score >= 90) return "text-fuchsia-300";
  if (score >= 80) return "text-emerald-400";
  if (score >= 70) return "text-amber-300";
  return "text-slate-400";
}
