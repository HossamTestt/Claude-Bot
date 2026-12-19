import { pct } from "@/lib/format";
import type { LabGroup, LabSide, SignalLabReport } from "@/lib/types";
import { PROFILE_LABEL } from "./Overview";
import { Empty, Panel } from "./ui";

const VERDICT: Record<string, { text: string; cls: string }> = {
  positive: { text: "Profitable so far", cls: "text-up" },
  negative: { text: "Losing", cls: "text-down" },
  unclear: { text: "No clear result", cls: "text-muted" },
};

/** The average as a dot and its 95% range as a bar, on an axis shared by every row. */
function Range({ side, at, color, name }: { side: LabSide; at: (v: number) => string; color: string; name: string }) {
  if (side.mean_pct === null) return <div className="h-4" />;
  const ci = side.ci95_pct;
  const label = `${name}: average ${pct(side.mean_pct, 1, true)}${ci ? `, likely between ${pct(ci[0], 1, true)} and ${pct(ci[1], 1, true)}` : ""}`;
  return (
    <div className="relative h-4" title={label} role="img" aria-label={label}>
      {ci && <div className="absolute top-[7px] h-0.5 rounded-full opacity-70" style={{ left: at(ci[0]), width: `calc(${at(ci[1])} - ${at(ci[0])})`, background: color }} />}
      <div className="absolute top-0.5 h-3 w-3 -translate-x-1/2 rounded-full ring-2 ring-ink-850" style={{ left: at(side.mean_pct), background: color }} />
    </div>
  );
}

function verdict(side: LabSide, min: number) {
  if (side.n < min) return <span className="text-faint">{side.n} of {min} needed</span>;
  const v = VERDICT[side.verdict] ?? VERDICT.unclear;
  return <span className={v.cls}>{v.text}</span>;
}

export function SignalLabPanel({ lab, error }: { lab: SignalLabReport | undefined; error: string | null }) {
  const title = "Are the new rules better?";
  if (!lab) return <Panel title={title}><Empty>{error ? `Could not load the signal results: ${error}` : "Loading…"}</Empty></Panel>;
  const note = `After every buy signal, bought or not, the bot follows the price for ${lab.track_minutes} minutes and replays both sets of rules on it.`;
  if (lab.overall.signals === 0) {
    return (
      <Panel title={title} note={note}>
        <Empty>{lab.active > 0 ? `Following ${lab.active} signal${lab.active > 1 ? "s" : ""} now. The first result appears after ${lab.track_minutes} minutes.` : "No signals yet. They are recorded while the bot scans, even when trading is halted."}</Empty>
      </Panel>
    );
  }
  const rows: [string, LabGroup][] = [["All signals", lab.overall], ...Object.entries(lab.by_profile).map(([k, g]): [string, LabGroup] => [PROFILE_LABEL[k] ?? k, g])];
  const values = rows.flatMap(([, g]) => [g.baseline, g.current]).flatMap((s) => [s.mean_pct ?? 0, ...(s.ci95_pct ?? [])]);
  const max = Math.max(2, Math.ceil(Math.max(...values.map(Math.abs)) / 2) * 2);
  const at = (v: number) => `${((v + max) / (2 * max)) * 100}%`;
  const cols = "grid grid-cols-[minmax(0,1fr)_62px_104px] items-center gap-x-3 md:gap-x-5 md:grid-cols-[150px_minmax(0,1fr)_70px_60px_150px]";
  return (
    <Panel title={title} note={note}>
      <div className="mb-4 flex flex-wrap gap-x-6 gap-y-1 text-[14px] text-muted">
        <span className="flex items-center gap-2"><i className="h-3 w-3 rounded-full bg-series-old" aria-hidden />Old rules: buy at the signal</span>
        <span className="flex items-center gap-2"><i className="h-3 w-3 rounded-full bg-series-new" aria-hidden />Current settings</span>
        <span className="md:ml-auto">{lab.overall.signals} finished, {lab.active} being followed{lab.incomplete ? `, ${lab.incomplete} lost their price feed` : ""}</span>
      </div>
      <div className={`${cols} hidden text-[13px] text-faint md:grid`} aria-hidden>
        <span />
        <div className="relative h-5">
          {[-max, 0, max].map((v) => <span key={v} className="num absolute -translate-x-1/2 whitespace-nowrap" style={{ left: at(v) }}>{v === 0 ? "break-even" : pct(v, 0, true)}</span>)}
        </div>
        <span className="text-right">Average</span><span className="text-right">Won</span><span>Evidence</span>
      </div>
      <ul className="divide-y divide-line">
        {rows.map(([name, g]) => (
          <li key={name} className="py-3 last:pb-0">
            {([["Old rules", g.baseline, "var(--color-series-old)"], ["Current settings", g.current, "var(--color-series-new)"]] as const).map(([label, side, color], i) => (
              <div key={label} className={`${cols} py-0.5 text-[14px]`}>
                <span className={`col-span-3 md:col-span-1 ${i ? "hidden md:block" : "font-medium text-bone"}`}>{i ? "" : name}</span>
                <div className="relative col-span-3 md:col-span-1">
                  <div className="absolute inset-y-0 left-1/2 w-px bg-line" aria-hidden />
                  <Range side={side} at={at} color={color} name={`${name}, ${label.toLowerCase()}`} />
                </div>
                <span className="num text-bone md:text-right"><span className="mr-2 text-muted md:hidden">{i ? "Current" : "Old"}</span>{pct(side.mean_pct, 1, true)}</span>
                <span className="num text-right text-muted">{side.win_rate === null ? "n/a" : pct(side.win_rate * 100, 0)}<span className="md:hidden"> won</span></span>
                <span className="text-right text-[13px] md:text-left">{verdict(side, lab.min_sample)}</span>
              </div>
            ))}
          </li>
        ))}
      </ul>
      <p className="mt-4 max-w-[85ch] text-[13px] text-faint">
        Simulated, after {lab.cost_pct}% in costs. The bar is the range the true average probably lies in. Failed swaps and sudden liquidity loss are
        not included, so real results would be worse. The current settings buy fewer signals because they skip coins that never dip and turn up.
      </p>
    </Panel>
  );
}
