import { ago } from "@/lib/format";
import type { AgentCard } from "@/lib/types";
import { Badge } from "./ui";

const ACCENT: Record<string, string> = {
  SCOUT: "text-cyanx",
  FILTER: "text-amber-300",
  ANALYST: "text-ai",
  EXECUTOR: "text-neon",
  RISK: "text-red-300",
  LOGGER: "text-slate-300",
  SUPERVISOR: "text-emerald-300",
};

function detail(a: AgentCard): string | null {
  const x = a as Record<string, unknown>;
  switch (a.name) {
    case "SCOUT":
      return x.last_candidates !== undefined ? `${x.last_candidates} cand · ${x.last_skipped_dedup ?? 0} dedup` : null;
    case "FILTER":
      return x.passed !== undefined ? `${x.passed} pass · ${x.rejected} rej · ${x.review} rev` : null;
    case "EXECUTOR":
      return x.filled !== undefined ? `${x.filled} filled · ${x.failed} failed` : null;
    case "RISK":
      return x.approved !== undefined ? `${x.approved} approved · ${x.rejected} rejected` : null;
    case "SUPERVISOR":
      return x.scan_count !== undefined ? `${x.scan_count} scans · ${x.monitor_count} monitors` : null;
    default:
      return null;
  }
}

export function AgentGrid({ agents }: { agents: AgentCard[] | undefined }) {
  if (!agents) {
    return (
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
        {Array.from({ length: 7 }).map((_, i) => (
          <div key={i} className="panel h-[104px] animate-pulse opacity-50" />
        ))}
      </div>
    );
  }
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
      {agents.map((a) => {
        const status = a.name === "RISK" && a.halted ? "HALTED" : a.status;
        return (
          <article key={a.code} className="panel px-3 py-2.5" aria-label={`Agent ${a.name}`}>
            <div className="flex items-center justify-between">
              <span className="num text-[10px] text-slate-500">AGENT {a.code}</span>
              <Badge kind={status}>{status}</Badge>
            </div>
            <div className={`mt-1 text-sm font-bold tracking-wider ${ACCENT[a.name] ?? "text-slate-200"}`}>{a.name}</div>
            <div className="truncate text-[10px] text-slate-500" title={a.role}>{a.role}</div>
            <div className="num mt-1.5 grid grid-cols-3 gap-1 text-[10px]">
              <div><div className="text-slate-500">tasks</div><div className="text-slate-200">{a.tasks_completed}</div></div>
              <div><div className="text-slate-500">errors</div><div className={a.errors ? "text-red-300" : "text-slate-200"}>{a.errors}</div></div>
              <div><div className="text-slate-500">ok%</div><div className="text-slate-200">{a.success_rate === null ? "n/a" : Math.round(a.success_rate * 100)}</div></div>
            </div>
            <div className="mt-1 truncate text-[10px] text-slate-500" title={a.last_error ?? undefined}>
              {a.last_error ? <span className="text-red-300">{a.last_error}</span> : detail(a) ?? `active ${ago(a.last_activity)}`}
            </div>
          </article>
        );
      })}
    </div>
  );
}
