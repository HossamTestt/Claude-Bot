import { ago, signedUsd } from "@/lib/format";
import type { Dashboard, PerfAnalysis, PerfGroup } from "@/lib/types";
import { EXIT_LABEL, PROFILE_LABEL } from "./Overview";
import { Badge, Empty, humanize, Panel } from "./ui";

const VERDICT: Record<string, string> = {
  insufficient_sample: "too few trades to judge",
  not_distinguishable_from_zero: "no edge shown yet",
  positive_expectancy_supported: "positive (95% CI above zero)",
  negative_expectancy_supported: "negative (95% CI below zero)",
};

/** Every discovery source: is it connected, is it delivering, what it rejected or failed on. */
export function DiscoveryPanel({ d }: { d: Dashboard | null }) {
  const h = d?.status.discovery_health;
  if (!h) return <Panel title="Discovery sources"><Empty>Loading…</Empty></Panel>;
  const backlog = Object.entries(h.backlog);
  return (
    <Panel title="Discovery sources" note={`${h.active} of ${h.sources.length} delivering`}>
      {h.down.length > 0 && (
        <p className="mb-3 rounded-lg bg-down/15 px-3 py-2 text-[14px] text-bone" role="alert">
          Not delivering: {h.down.join(", ")}. New tokens from these sources are missed until they reconnect.
        </p>
      )}
      <div className="scroll-thin overflow-x-auto"><table className="w-full min-w-[520px] text-[14px]">
        <thead className="text-left text-faint">
          <tr><th className="font-normal">Source</th><th className="font-normal">Last event</th><th className="num pb-1 text-right font-normal">/min</th>
            <th className="num pb-1 text-right font-normal" title="processed / rejected / duplicates">Used</th><th className="num pb-1 text-right font-normal" title="API errors / rate limited / reconnects">Errors</th></tr>
        </thead>
        <tbody>
          {h.sources.map((s) => (
            <tr key={s.name} title={[s.description, s.last_error].filter(Boolean).join(" — ")} className="border-t border-line/40">
              <td className="py-1"><Badge kind={s.alerting ? "FAILED" : s.connected ? "FILLED" : "SUBMITTED"}>{s.alerting ? "Down" : s.connected ? "Up" : "Waiting"}</Badge>{" "}
                <span className="text-bone">{s.name}</span></td>
              <td className="text-muted">{s.last_event_at ? ago(s.last_event_at) : "none yet"}</td>
              <td className="num text-right">{s.events_per_minute}</td>
              <td className="num text-right text-muted">{s.processed}/{s.rejected}/{s.duplicates}</td>
              <td className="num text-right text-muted">{s.api_errors}/{s.rate_limit_errors}/{s.reconnects}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
      {backlog.length > 0 && <p className="mt-2 text-[12px] text-faint">Backlog: {backlog.map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(", ")}</p>}
    </Panel>
  );
}

function Row({ name, g }: { name: string; g: PerfGroup }) {
  return (
    <tr className="border-t border-line/40">
      <td className="py-1 text-bone">{name}</td>
      <td className="num text-right">{g.trades}</td>
      <td className="num text-right">{g.win_rate === null ? "n/a" : `${Math.round(g.win_rate * 100)}%`}</td>
      <td className={`num text-right ${g.net_pnl_usd >= 0 ? "text-up" : "text-down"}`}>{signedUsd(g.net_pnl_usd)}</td>
      <td className="num text-right text-muted">{g.theoretical.pnl_usd === null ? "n/a" : signedUsd(g.theoretical.pnl_usd)}</td>
      <td className="py-1.5 pl-5 text-muted">{VERDICT[g.assessment.verdict] ?? g.assessment.verdict}</td>
    </tr>
  );
}

/** Paper results per profile, entry type and exit reason; the theoretical column uses displayed prices with no costs. */
export function AnalysisPanel({ a, err }: { a: PerfAnalysis | null; err: string | null }) {
  if (err && !a) return <Panel title="Paper trades in detail"><Empty>Could not load the analysis: {err}</Empty></Panel>;
  if (!a) return <Panel title="Paper trades in detail"><Empty>Loading…</Empty></Panel>;
  const groups: [string, Record<string, PerfGroup>][] = [["By profile", a.by_profile], ["First entry vs re-entry", a.by_entry], ["By exit reason", a.by_exit_reason]];
  const rej = Object.entries(a.rejections.profiles);
  return (
    <Panel title="Paper trades in detail" note="Paper trades. No conclusion below 30 trades; settings are never changed automatically.">
      <div className="scroll-thin overflow-x-auto"><table className="w-full min-w-[520px] text-[14px]">
        <thead className="text-left text-faint">
          <tr><th className="font-normal" /><th className="num pb-1 text-right font-normal">Trades</th><th className="num pb-1 text-right font-normal">Won</th>
            <th className="num pb-1 text-right font-normal">Net (simulated)</th><th className="num pb-1 text-right font-normal" title="Same trades at displayed prices, no fees or slippage">Theoretical</th>
            <th className="pl-5 font-normal">Evidence</th></tr>
        </thead>
        <tbody>
          <Row name="All trades" g={a.overall} />
          {groups.map(([title, rows]) => [
            <tr key={title}><td colSpan={6} className="pt-2 text-faint">{title}</td></tr>,
            ...Object.entries(rows).map(([k, g]) => <Row key={title + k} name={PROFILE_LABEL[k] ?? EXIT_LABEL[k] ?? humanize(k)} g={g} />),
          ])}
        </tbody>
      </table></div>
      {rej.length > 0 && (
        <div className="mt-3 space-y-1 text-[12px]">
          <p className="text-faint">Why tokens were turned down (last 7 days)</p>
          {rej.map(([p, r]) => (
            <p key={p}><span className="text-bone">{PROFILE_LABEL[p] ?? humanize(p)}</span>: {r.rejected} rejected, {r.passed_filters} passed
              {r.top_reasons[0] ? <span className="text-muted">, most often “{r.top_reasons[0][0]}” ({r.top_reasons[0][1]})</span> : null}</p>
          ))}
        </div>
      )}
    </Panel>
  );
}
