"use client";

import { useState } from "react";
import { AgentGrid } from "@/components/AgentGrid";
import { Demo } from "@/components/Demo";
import { AnalysisPanel, DiscoveryPanel } from "@/components/Discovery";
import { Hero, PinnedPanel, PositionsPanel, ReviewPanel } from "@/components/Overview";
import { AnalystPanel, FilterPanel, IntegrationsPanel, LoggerPanel, MarketFlow, PerformancePanel, ProposalsPanel, RiskPanel, ScoutPanel } from "@/components/Panels";
import { RealAccount } from "@/components/RealAccount";
import { Settings } from "@/components/Settings";
import { SignalLabPanel } from "@/components/SignalLab";
import { coinSelection, TokenDetailModal, type SelectedToken } from "@/components/TokenDetailModal";
import { TopBar } from "@/components/TopBar";
import { TradeHistory } from "@/components/TradeHistory";
import { useAnalysis } from "@/hooks/useAnalysis";
import { useDashboard } from "@/hooks/useDashboard";

/** One tab per question: what is happening, is it working, why this coin, is the bot healthy. */
const TABS = ["Now", "Results", "Coins", "System", "Demo", "Settings"] as const;

function Results({ d, refreshKey, openCoin }: { d: ReturnType<typeof useDashboard>["data"]; refreshKey: number; openCoin: (mint: string, symbol: string | null) => void }) {
  const { analysis, error } = useAnalysis();
  return (
    <>
      <SignalLabPanel lab={analysis?.signal_lab} error={error} />
      <PerformancePanel d={d} />
      <div className="grid items-start gap-5 xl:grid-cols-12">
        <div className="min-w-0 xl:col-span-5"><ReviewPanel review={d?.review} loaded={Boolean(d)} /></div>
        <div className="min-w-0 xl:col-span-7"><AnalysisPanel a={analysis} err={error} /></div>
      </div>
      <TradeHistory refreshKey={refreshKey} onOpen={openCoin} />
    </>
  );
}

export default function Home() {
  const { data, error, connection, lastOk, refresh } = useDashboard(3000);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Now");
  const [tick, setTick] = useState(0);
  const [selected, setSelected] = useState<SelectedToken | null>(null);
  const openCoin = (mint: string, symbol: string | null) => setSelected(coinSelection(data, mint, symbol));
  const changed = () => {
    refresh();
    setTick((t) => t + 1);
  };
  const broken = (data?.agents.filter((a) => a.last_error).length ?? 0) + (data?.status.discovery_health?.down.length ?? 0);

  return (
    <>
      <div className="z-30 border-b border-line bg-ink-950 md:sticky md:top-0">
        <div className="mx-auto w-full max-w-[1400px] px-4 md:px-8">
          <TopBar data={data} connection={connection} lastOk={lastOk} onChanged={changed} />
          <nav className="-mx-2 flex overflow-x-auto [scrollbar-width:none]" aria-label="Views">
            {TABS.map((t) => (
              <button key={t} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}
                className={`border-b-[3px] px-2.5 py-2.5 text-[15px] sm:px-3.5 font-medium whitespace-nowrap ${tab === t ? "border-neon text-bone" : "border-transparent text-muted hover:text-bone"}`}>
                {t}
                {t === "System" && broken > 0 && <span className="num ml-1.5 text-[13px] text-caution" title={`${broken} part(s) reporting a problem`}>{broken}</span>}
              </button>
            ))}
          </nav>
        </div>
      </div>

      <main className="mx-auto flex w-full max-w-[1400px] flex-col gap-5 px-4 py-6 md:px-8">
        {connection === "disconnected" && (
          <div className="rounded-lg bg-down/15 px-4 py-3 text-[14px] text-bone" role="alert">
            Backend disconnected: {error}. {data ? "Showing the last snapshot received; values may be out of date." : "No data available."}
          </div>
        )}

        {tab === "Now" && (
          <>
            <Hero d={data} />
            <ProposalsPanel rows={data?.proposals} mode={data?.status.mode} onChanged={changed} />
            <div className="grid items-start gap-5 xl:grid-cols-12">
              <div className="flex min-w-0 flex-col gap-5 xl:col-span-8">
                <PositionsPanel rows={data?.positions} waiting={data?.status.waiting_entries} flow={data?.market_flow} onChanged={changed} onOpen={openCoin} />
                <MarketFlow rows={data?.market_flow} pumpFeed={data?.pump_feed} onSelect={setSelected} />
              </div>
              <div className="flex min-w-0 flex-col gap-5 xl:col-span-4">
                <RiskPanel r={data?.risk} />
                <PinnedPanel d={data} onChanged={changed} onOpen={openCoin} />
              </div>
            </div>
            <RealAccount status={data?.status} />
          </>
        )}
        {tab === "Results" && <Results d={data} refreshKey={tick + (data ? data.status.scan_count + data.status.monitor_count : 0)} openCoin={openCoin} />}
        {tab === "Coins" && (
          <div className="grid items-start gap-5 xl:grid-cols-12">
            <div className="min-w-0 xl:col-span-7"><FilterPanel f={data?.filter} onOpen={openCoin} /></div>
            <div className="flex min-w-0 flex-col gap-5 xl:col-span-5">
              <AnalystPanel rows={data?.analyst} snipe={data?.status.strategy === "SNIPE"} onOpen={openCoin} />
              <ScoutPanel d={data} onSelect={setSelected} />
            </div>
          </div>
        )}
        {tab === "System" && (
          <>
            <div className="grid items-start gap-5 xl:grid-cols-2">
              <AgentGrid agents={data?.agents} />
              <IntegrationsPanel rows={data?.integrations} />
            </div>
            <DiscoveryPanel d={data} />
            <LoggerPanel logs={data?.logs} />
          </>
        )}
        {tab === "Demo" && <Demo onChanged={changed} />}
        {tab === "Settings" && <Settings d={data} onChanged={changed} />}
        <TokenDetailModal selection={selected} dashboard={data} onClose={() => setSelected(null)} />

        <footer className="pt-2 pb-4 text-[13px] text-faint">
          All figures come from the bot&apos;s backend. Automated trading can lose money; nothing here is financial advice.
        </footer>
      </main>
    </>
  );
}
