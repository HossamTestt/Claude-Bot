import { ago } from "@/lib/format";
import type { AgentCard } from "@/lib/types";
import { Panel } from "./ui";

const NAME: Record<string, string> = {
  SCOUT: "Scout", FILTER: "Filter", ANALYST: "Analyst", EXECUTOR: "Executor", RISK: "Risk", LOGGER: "Logger", SUPERVISOR: "Supervisor",
};

const STATUS: Record<string, { label: string; cls: string }> = {
  RUNNING: { label: "working", cls: "text-cyanx" },
  IDLE: { label: "idle", cls: "text-muted" },
  ERROR: { label: "error", cls: "text-down" },
  HALTED: { label: "halted", cls: "text-down" },
  STOPPED: { label: "stopped", cls: "text-faint" },
};

function detail(a: AgentCard): string | null {
  const x = a as Record<string, unknown>;
  switch (a.name) {
    case "SCOUT":
      return x.last_candidates !== undefined ? `${x.last_candidates} coins in the last scan` : null;
    case "FILTER":
      return x.passed !== undefined ? `${x.passed} passed, ${x.rejected} rejected` : null;
    case "EXECUTOR":
      return x.filled !== undefined ? `${x.filled} filled, ${x.failed} failed` : null;
    case "RISK":
      return x.approved !== undefined ? `${x.approved} approved, ${x.rejected} rejected` : null;
    case "SUPERVISOR":
      return x.scan_count !== undefined ? `${x.scan_count} scans, ${x.monitor_count} position checks` : null;
    default:
      return null;
  }
}

/** The seven agents as one quiet list: they matter mostly when something is wrong. */
export function AgentGrid({ agents }: { agents: AgentCard[] | undefined }) {
  const errors = agents?.filter((a) => a.last_error).length ?? 0;
  return (
    <Panel title="Bot pipeline" note={!agents ? undefined : errors ? `${errors} part${errors > 1 ? "s" : ""} reported an error` : "All parts working normally"}>
      {!agents ? (
        <ul className="space-y-3">{Array.from({ length: 7 }).map((_, i) => <li key={i} className="h-9 animate-pulse rounded-lg bg-ink-800" />)}</ul>
      ) : (
        <ul className="divide-y divide-line">
          {agents.map((a) => {
            const status = a.name === "RISK" && a.halted ? "HALTED" : a.status;
            const s = STATUS[status] ?? { label: status.toLowerCase(), cls: "text-muted" };
            return (
              <li key={a.code} className="py-2.5 first:pt-0 last:pb-0" aria-label={`Agent ${a.name}`}>
                <div className="flex items-baseline gap-3 text-[13px]">
                  <span className="w-20 shrink-0 font-medium text-bone">{NAME[a.name] ?? a.name}</span>
                  <span className={`w-16 shrink-0 ${s.cls}`}>{s.label}</span>
                  <span className="min-w-0 flex-1 truncate text-muted" title={a.last_error ?? a.role}>
                    {a.last_error ? <span className="text-down">{a.last_error}</span> : detail(a) ?? `active ${ago(a.last_activity)}`}
                  </span>
                  <span className="num shrink-0 text-[12px] text-faint">{a.tasks_completed} done{a.errors ? `, ${a.errors} errors` : ""}</span>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}
