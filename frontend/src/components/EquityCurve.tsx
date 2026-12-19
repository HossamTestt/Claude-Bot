"use client";

import { useState } from "react";
import { usd } from "@/lib/format";

/** Account value over time, built only from persisted portfolio snapshots. Point at it to read a value. */
export function EquityCurve({ points, height = 130 }: { points: { t: string | null; equity: number }[]; height?: number }) {
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 2) {
    return (
      <div className="flex items-center justify-center rounded-lg bg-ink-800/60 px-4 text-center text-[13px] text-muted" style={{ height }}>
        Equity curve appears after ≥2 portfolio snapshots (taken every 30s while the bot runs).
      </div>
    );
  }
  const w = 600;
  const ys = points.map((p) => p.equity);
  const min = Math.min(...ys);
  const max = Math.max(...ys);
  const span = max - min || Math.max(1, max * 0.001);
  const x = (i: number) => (i / (points.length - 1)) * w;
  const y = (v: number) => height - 8 - ((v - min) / span) * (height - 16);
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.equity).toFixed(1)}`).join(" ");
  const h = hover === null ? null : points[Math.min(hover, points.length - 1)];
  const left = hover === null ? 0 : (Math.min(hover, points.length - 1) / (points.length - 1)) * 100;
  return (
    <figure aria-label={`Equity curve from ${usd(ys[0])} to ${usd(ys[ys.length - 1])}`}>
      <div className="relative" style={{ height }}
        onPointerMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setHover(Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / (r.width || 1))) * (points.length - 1)));
        }}
        onPointerLeave={() => setHover(null)}>
        <svg viewBox={`0 0 ${w} ${height}`} className="h-full w-full" preserveAspectRatio="none" aria-hidden>
          <line x1="0" x2={w} y1={y(ys[0])} y2={y(ys[0])} stroke="var(--color-faint)" strokeWidth="1" strokeDasharray="6 4" vectorEffect="non-scaling-stroke" />
          <path d={d} fill="none" stroke="var(--color-cyanx)" strokeWidth="2" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
        </svg>
        {h && (
          <>
            <div className="pointer-events-none absolute inset-y-0 w-px bg-muted/60" style={{ left: `${left}%` }} />
            <div className="pointer-events-none absolute h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-cyanx ring-2 ring-ink-850" style={{ left: `${left}%`, top: y(h.equity) }} />
            <div className="num pointer-events-none absolute top-0 rounded-md bg-ink-700 px-2 py-1 text-[13px] whitespace-nowrap text-bone"
              style={left > 60 ? { right: `calc(${100 - left}% + 10px)` } : { left: `calc(${left}% + 10px)` }}>
              {usd(h.equity)}{h.t && <span className="ml-2 text-muted">{new Date(h.t).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</span>}
            </div>
          </>
        )}
      </div>
      <figcaption className="num mt-1.5 flex flex-wrap justify-between gap-x-4 text-[13px] text-faint">
        <span>Started at {usd(ys[0])} (dashed line)</span><span>Low {usd(min)}, high {usd(max)}</span>
      </figcaption>
    </figure>
  );
}
