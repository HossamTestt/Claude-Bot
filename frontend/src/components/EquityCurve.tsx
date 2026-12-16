import { usd } from "@/lib/format";

/** Lightweight SVG equity curve built only from persisted portfolio snapshots. */
export function EquityCurve({ points, height = 110 }: { points: { t: string | null; equity: number }[]; height?: number }) {
  if (points.length < 2) {
    return (
      <div className="flex h-[110px] items-center justify-center rounded border border-dashed border-line text-[11px] text-slate-500">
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
  const up = ys[ys.length - 1] >= ys[0];
  const stroke = up ? "#22d3ee" : "#ef4444";
  return (
    <figure className="relative" aria-label={`Equity curve from ${usd(ys[0])} to ${usd(ys[ys.length - 1])}`}>
      <svg viewBox={`0 0 ${w} ${height}`} className="h-[110px] w-full" preserveAspectRatio="none" role="img">
        <defs>
          <linearGradient id="eqfill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" stopColor={stroke} stopOpacity="0.28" />
            <stop offset="100%" stopColor={stroke} stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={`${d} L${w},${height} L0,${height} Z`} fill="url(#eqfill)" />
        <path d={d} fill="none" stroke={stroke} strokeWidth="1.8" vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="num pointer-events-none absolute top-1 right-2 text-right text-[10px] text-slate-400">
        <div>hi {usd(max)}</div>
        <div>lo {usd(min)}</div>
      </figcaption>
    </figure>
  );
}
