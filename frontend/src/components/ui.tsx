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
          <h2 className="text-[17px] font-semibold text-bone">{title}</h2>
          {note && <p className="mt-0.5 max-w-[80ch] text-[14px] text-muted">{note}</p>}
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

const GOOD = "bg-up/15 text-up", BAD = "bg-down/15 text-down", WARN = "bg-caution/15 text-caution", INFO = "bg-cyanx/15 text-cyanx";
const BADGE: Record<string, string> = {
  PASS: GOOD, OK: GOOD, OPPORTUNITY: GOOD, HIGH_PRIORITY: GOOD, FILLED: GOOD,
  REJECT: BAD, ERROR: BAD, DOWN: BAD, HALTED: BAD, FAILED: BAD, LIVE: BAD,
  REVIEW: WARN, DEGRADED: WARN, APPROVAL: WARN, WATCHLIST: WARN, SUBMITTED: WARN,
  IDLE: INFO, RUNNING: INFO, PAPER: INFO, OPEN: INFO,
};

/** "HIGH_PRIORITY" reads as "High priority". */
export const humanize = (s: string) => (s.charAt(0).toUpperCase() + s.slice(1).toLowerCase()).replaceAll("_", " ");

export function Badge({ children, kind }: { children: ReactNode; kind?: string }) {
  const k = kind ?? (typeof children === "string" ? children : "");
  return (
    <span className={`inline-flex items-center rounded-md px-2 py-0.5 text-[12px] font-medium whitespace-nowrap ${BADGE[k] ?? "bg-ink-700 text-muted"}`}>
      {typeof children === "string" && /^[A-Z_ ]+$/.test(children) ? humanize(children) : children}
    </span>
  );
}

/** A small set of views of the same panel. */
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: [T, string][]; onChange: (v: T) => void; label: string }) {
  return (
    <div role="group" aria-label={label} className="flex rounded-lg bg-ink-950 p-0.5 text-[13px]">
      {options.map(([v, text]) => (
        <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}
          className={`rounded-md px-3 py-1 font-medium ${v === value ? "bg-ink-700 text-bone" : "text-muted hover:text-bone"}`}>{text}</button>
      ))}
    </div>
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
