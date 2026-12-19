"use client";

import { useState } from "react";
import { AgentGrid } from "@/components/AgentGrid";
import { Demo } from "@/components/Demo";
import { AnalysisPanel, DiscoveryPanel } from "@/components/Discovery";
import { Hero, PinnedPanel, PositionsPanel, ReviewPanel } from "@/components/Overview";
import { AnalystPanel, FilterPanel, IntegrationsPanel, LoggerPanel, MarketFlow, PerformancePanel, ProposalsPanel, RiskPanel, ScoutPanel } from "@/components/Panels";
import { RealAccount } from "@/components/RealAccount";
import { Settings } from "@/components/Settings";
import { coinSelection, TokenDetailModal, type SelectedToken } from "@/components/TokenDetailModal";
import { TopBar } from "@/components/TopBar";
import { TradeHistory } from "@/components/TradeHistory";
import { useDashboard } from "@/hooks/useDashboard";

const TABS = ["Overview", "Demo", "Trade history", "Settings"] as const;

export default function Home() {
  const { data, error, connection, lastOk, refresh } = useDashboard(3000);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Overview");
  const [tick, setTick] = useState(0);
  const [selected, setSelected] = useState<SelectedToken | null>(null);
  const openCoin = (mint: string, symbol: string | null) => setSelected(coinSelection(data, mint, symbol));
  const changed = () => {
    refresh();
    setTick((t) => t + 1);
  };

  return (
    <main className="mx-auto flex w-full max-w-[1480px] flex-col gap-6 px-4 py-5 md:px-8 md:py-7">
      <TopBar data={data} connection={connection} lastOk={lastOk} onChanged={changed} />

      {connection === "disconnected" && (
        <div className="rounded-lg border border-down/40 bg-down/10 px-4 py-2.5 text-[13px] text-bone" role="alert">
          Backend disconnected: {error}. {data ? "Showing the last snapshot received; values may be out of date." : "No data available."}
        </div>
      )}

      <nav className="flex gap-1 border-b border-line" aria-label="Views">
        {TABS.map((t) => (
          <button key={t} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}
            className={`-mb-px border-b-2 px-4 py-2.5 text-[14px] font-medium transition ${tab === t ? "border-neon text-bone" : "border-transparent text-muted hover:text-bone"}`}>
            {t}
          </button>
        ))}
      </nav>

      {tab === "Overview" && (
        <>
          <Hero d={data} />
          <RealAccount status={data?.status} />
          <ProposalsPanel rows={data?.proposals} mode={data?.status.mode} onChanged={changed} />
          <div className="grid gap-6 xl:grid-cols-12">
            <div className="flex min-w-0 flex-col gap-6 xl:col-span-8">
              <PositionsPanel rows={data?.positions} onChanged={changed} onOpen={openCoin} />
              <MarketFlow rows={data?.market_flow} pumpFeed={data?.pump_feed} onSelect={setSelected} />
              <div className="grid gap-6 lg:grid-cols-2">
                <FilterPanel f={data?.filter} onOpen={openCoin} />
                <AnalystPanel rows={data?.analyst} snipe={data?.status.strategy === "SNIPE"} onOpen={openCoin} />
              </div>
            </div>
            <div className="flex min-w-0 flex-col gap-6 xl:col-span-4">
              <PinnedPanel d={data} onChanged={changed} onOpen={openCoin} />
              <ReviewPanel review={data?.review} loaded={Boolean(data)} />
              <RiskPanel r={data?.risk} positions={data?.positions} />
              <ScoutPanel d={data} onSelect={setSelected} />
              <AgentGrid agents={data?.agents} />
              <DiscoveryPanel d={data} />
              <IntegrationsPanel rows={data?.integrations} />
            </div>
          </div>
          <PerformancePanel d={data} />
          <AnalysisPanel />
          <LoggerPanel logs={data?.logs} />
        </>
      )}
      {tab === "Demo" && <Demo onChanged={changed} />}
      {tab === "Trade history" && <TradeHistory refreshKey={tick + (data ? data.status.scan_count + data.status.monitor_count : 0)} onOpen={openCoin} />}
      {tab === "Settings" && <Settings d={data} onChanged={changed} />}
      <TokenDetailModal selection={selected} dashboard={data} onClose={() => setSelected(null)} />

      <footer className="pt-4 pb-2 text-center text-[12px] text-faint">
        All figures come from the bot&apos;s backend. Automated trading can lose money; nothing here is financial advice.
      </footer>
    </main>
  );
}
