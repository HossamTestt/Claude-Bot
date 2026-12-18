"use client";

import { useState } from "react";
import { AgentGrid } from "@/components/AgentGrid";
import { Demo } from "@/components/Demo";
import { AnalystPanel, ExecutorPanel, FilterPanel, IntegrationsPanel, LoggerPanel, MarketFlow, PerformancePanel, ProposalsPanel, RiskPanel, ScoutPanel } from "@/components/Panels";
import { Settings } from "@/components/Settings";
import { TokenDetailModal, type SelectedToken } from "@/components/TokenDetailModal";
import { TopBar } from "@/components/TopBar";
import { TradeHistory } from "@/components/TradeHistory";
import { useDashboard } from "@/hooks/useDashboard";

const TABS = ["Terminal", "Demo", "Trade History", "Settings"] as const;

export default function Home() {
  const { data, error, connection, lastOk, refresh } = useDashboard(3000);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Terminal");
  const [tick, setTick] = useState(0);
  const [selected, setSelected] = useState<SelectedToken | null>(null);
  const changed = () => {
    refresh();
    setTick((t) => t + 1);
  };

  return (
    <main className="mx-auto flex w-full max-w-[1800px] flex-col gap-3 p-3 md:p-4">
      <TopBar data={data} connection={connection} lastOk={lastOk} onChanged={changed} />

      {connection === "disconnected" && (
        <div className="rounded border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-200" role="alert">
          Backend disconnected: {error}. {data ? "Showing the last received snapshot — values may be outdated." : "No data available."}
        </div>
      )}

      <nav className="flex gap-1" aria-label="Views">
        {TABS.map((t) => (
          <button key={t} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}
            className={`rounded-md px-3 py-1.5 text-[11px] font-semibold tracking-wider uppercase ${tab === t ? "bg-neon/15 text-sky-100 ring-1 ring-neon/50" : "text-slate-400 hover:text-slate-200"}`}>
            {t}
          </button>
        ))}
      </nav>

      {tab === "Terminal" && (
        <>
          <AgentGrid agents={data?.agents} />
          <ProposalsPanel rows={data?.proposals} mode={data?.status.mode} onChanged={changed} />
          <div className="grid gap-3 xl:grid-cols-12">
            <div className="xl:col-span-8"><MarketFlow rows={data?.market_flow} pumpFeed={data?.pump_feed} onSelect={setSelected} /></div>
            <div className="grid gap-3 xl:col-span-4"><ScoutPanel d={data} onSelect={setSelected} /><IntegrationsPanel rows={data?.integrations} /></div>
          </div>
          <div className="grid gap-3 lg:grid-cols-2 xl:grid-cols-3">
            <FilterPanel f={data?.filter} />
            <AnalystPanel rows={data?.analyst} />
            <RiskPanel r={data?.risk} positions={data?.positions} />
          </div>
          <div className="grid gap-3 xl:grid-cols-2">
            <ExecutorPanel rows={data?.positions} onChanged={changed} />
            <PerformancePanel d={data} />
          </div>
          <LoggerPanel logs={data?.logs} />
        </>
      )}
      {tab === "Demo" && <Demo onChanged={changed} />}
      {tab === "Trade History" && <TradeHistory refreshKey={tick + (data ? data.status.scan_count + data.status.monitor_count : 0)} />}
      {tab === "Settings" && <Settings d={data} onChanged={changed} />}
      <TokenDetailModal selection={selected} dashboard={data} onClose={() => setSelected(null)} />

      <footer className="pb-2 text-center text-[10px] text-slate-600">
        GROK BOT Terminal · All figures come from the backend. Automated trading carries substantial risk of loss; nothing here is financial advice.
      </footer>
    </main>
  );
}
