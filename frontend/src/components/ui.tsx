import type { ReactNode } from "react";

export function Panel({ title, note, right, children, className = "", bodyClass = "" }: {
  title: string;
  /** a short plain-language line under the title */
  note?: ReactNode;
  /** kept for older callers; colour now carries meaning only */
  code?: string;
  accent?: string;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClass?: string;
}) {
  return (
    <section className={`panel flex min-h-0 flex-col ${className}`} aria-label={title}>
      <header className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-5 pt-4 pb-3">
        <div className="min-w-0">
          <h2 className="text-[15px] font-semibold text-bone">{title}</h2>
          {note && <p className="mt-0.5 text-[13px] text-muted">{note}</p>}
        </div>
        {right}
      </header>
      <div className={`min-h-0 flex-1 px-5 pb-5 ${bodyClass}`}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, tone, sub }: { label: string; value: ReactNode; tone?: "up" | "down" | "neutral" | "ai"; sub?: ReactNode }) {
  const c = tone === "up" ? "text-up" : tone === "down" ? "text-down" : tone === "ai" ? "text-ai" : "text-bone";
  return (
    <div className="min-w-0">
      <div className="text-[13px] text-muted">{label}</div>
      <div className={`num truncate text-lg font-medium ${c}`}>{value}</div>
      {sub && <div className="num truncate text-[12px] text-faint">{sub}</div>}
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
    <span className={`inline-flex items-center rounded-full border px-2 py-px text-[11px] font-medium whitespace-nowrap ${BADGE[k] ?? "border-slate-600/50 bg-slate-500/10 text-slate-300"}`}>
      {children}
    </span>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="flex h-full min-h-20 items-center justify-center px-4 text-center text-[13px] text-muted">{children}</div>;
}

export function Meter({ value, max, warnAt = 0.7, label }: { value: number | undefined; max: number | undefined; warnAt?: number; label: string }) {
  if (value === undefined || max === undefined || max <= 0) {
    return <div className="text-[12px] text-faint">{label}: n/a</div>;
  }
  const r = Math.max(0, Math.min(1, value / max));
  const color = r >= 1 ? "bg-down" : r >= warnAt ? "bg-caution" : "bg-up";
  return (
    <div role="meter" aria-label={label} aria-valuenow={value} aria-valuemin={0} aria-valuemax={max}>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-ink-700">
        <div className={`h-full ${color}`} style={{ width: `${r * 100}%` }} />
      </div>
    </div>
  );
}
