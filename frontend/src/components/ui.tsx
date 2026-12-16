import type { ReactNode } from "react";

export function Panel({ title, code, accent = "neon", right, children, className = "", bodyClass = "" }: {
  title: string;
  code?: string;
  accent?: "neon" | "cyan" | "ai" | "up" | "down";
  right?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClass?: string;
}) {
  const bar = { neon: "bg-neon", cyan: "bg-cyanx", ai: "bg-ai", up: "bg-up", down: "bg-down" }[accent];
  return (
    <section className={`panel flex min-h-0 flex-col ${className}`} aria-label={title}>
      <header className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
        <div className="flex items-center gap-2">
          <span className={`h-3.5 w-1 rounded-full ${bar}`} aria-hidden />
          {code && <span className="num text-[10px] text-slate-500">{code}</span>}
          <h2 className="text-[11px] font-semibold tracking-[0.14em] text-slate-200 uppercase">{title}</h2>
        </div>
        {right}
      </header>
      <div className={`min-h-0 flex-1 p-3 ${bodyClass}`}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, tone, sub }: { label: string; value: ReactNode; tone?: "up" | "down" | "neutral" | "ai"; sub?: ReactNode }) {
  const c = tone === "up" ? "text-emerald-400" : tone === "down" ? "text-red-400" : tone === "ai" ? "text-fuchsia-300" : "text-slate-100";
  return (
    <div className="min-w-0">
      <div className="text-[10px] tracking-wider text-slate-500 uppercase">{label}</div>
      <div className={`num truncate text-sm font-semibold ${c}`}>{value}</div>
      {sub && <div className="num truncate text-[10px] text-slate-500">{sub}</div>}
    </div>
  );
}

const BADGE: Record<string, string> = {
  PASS: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  REJECT: "border-red-500/40 bg-red-500/10 text-red-300",
  REVIEW: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  OK: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  IDLE: "border-sky-500/40 bg-sky-500/10 text-sky-300",
  RUNNING: "border-cyan-400/50 bg-cyan-400/10 text-cyan-200",
  ERROR: "border-red-500/40 bg-red-500/10 text-red-300",
  DOWN: "border-red-500/40 bg-red-500/10 text-red-300",
  DEGRADED: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  UNCONFIGURED: "border-slate-500/40 bg-slate-500/10 text-slate-400",
  UNKNOWN: "border-slate-500/40 bg-slate-500/10 text-slate-400",
  STOPPED: "border-slate-500/40 bg-slate-500/10 text-slate-400",
  HALTED: "border-red-500/50 bg-red-500/15 text-red-300",
  PAPER: "border-cyan-400/50 bg-cyan-400/10 text-cyan-200",
  APPROVAL: "border-amber-400/50 bg-amber-400/10 text-amber-200",
  LIVE: "border-red-500/60 bg-red-500/15 text-red-200",
  HIGH_PRIORITY: "border-fuchsia-400/50 bg-fuchsia-500/10 text-fuchsia-200",
  OPPORTUNITY: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  WATCHLIST: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  FILLED: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  FAILED: "border-red-500/40 bg-red-500/10 text-red-300",
  SUBMITTED: "border-amber-500/40 bg-amber-500/10 text-amber-300",
  OPEN: "border-cyan-400/50 bg-cyan-400/10 text-cyan-200",
  CLOSED: "border-slate-500/40 bg-slate-500/10 text-slate-300",
};

export function Badge({ children, kind }: { children: ReactNode; kind?: string }) {
  const k = kind ?? (typeof children === "string" ? children : "");
  return (
    <span className={`inline-flex items-center rounded border px-1.5 py-px text-[10px] font-semibold tracking-wide whitespace-nowrap ${BADGE[k] ?? "border-slate-600/50 bg-slate-500/10 text-slate-300"}`}>
      {children}
    </span>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex h-full min-h-16 items-center justify-center px-2 text-center text-xs text-slate-500">{children}</div>;
}

export function Meter({ value, max, warnAt = 0.7, label }: { value: number | undefined; max: number | undefined; warnAt?: number; label: string }) {
  if (value === undefined || max === undefined || max <= 0) {
    return <div className="text-[10px] text-slate-500">{label}: n/a</div>;
  }
  const r = Math.max(0, Math.min(1, value / max));
  const color = r >= 1 ? "bg-red-500" : r >= warnAt ? "bg-amber-400" : "bg-cyanx";
  return (
    <div role="meter" aria-label={label} aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}>
      <div className="h-1.5 w-full overflow-hidden rounded bg-ink-700">
        <div className={`h-full ${color}`} style={{ width: `${r * 100}%` }} />
      </div>
    </div>
  );
}
