import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { isAllowedPath } from "@/lib/proxyPaths";
import { Settings, toPatch } from "./Settings";

const base = { unit: "", step: 1, risk: "", min: null, max: null, choices: null };
const sections = [{ id: "a", title: "Section A", settings: [
  { ...base, key: "snipe_take_profit_pct", label: "Take-profit", kind: "float", unit: "%" },
  { ...base, key: "filters.min_liquidity_usd", label: "Min liquidity", kind: "float" },
  { ...base, key: "mood_gate_enabled", label: "Mood gate", kind: "bool" },
  { ...base, key: "snipe_profiles", label: "Profiles", kind: "multi", choices: ["NEW_POOL", "DEX_SCALPING"] },
] }];
const trading = { snipe_take_profit_pct: 20, filters: { min_liquidity_usd: 100 }, mood_gate_enabled: true, snipe_profiles: ["NEW_POOL"] };
let patches: unknown[] = [];

beforeEach(() => {
  patches = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PATCH") patches.push(JSON.parse(String(init.body)).values);
    return new Response(JSON.stringify(url.endsWith("schema") ? { sections } : { trading }), { status: 200 });
  }));
});

describe("Settings", () => {
  it("draws every setting from the schema and saves nested values", async () => {
    render(<Settings d={null} onChanged={() => {}} />);
    fireEvent.change(await screen.findByLabelText(/Take-profit/), { target: { value: "25" } });
    fireEvent.change(screen.getByLabelText(/Min liquidity/), { target: { value: "500" } });
    fireEvent.click(screen.getByRole("button", { name: /Save changes \(2\)/ }));
    await waitFor(() => expect(patches).toEqual([{ snipe_take_profit_pct: 25, filters: { min_liquidity_usd: 500 } }]));
  });

  it("switches and profiles apply straight away", async () => {
    render(<Settings d={null} onChanged={() => {}} />);
    fireEvent.click(await screen.findByLabelText("Mood gate"));
    await waitFor(() => expect(patches).toEqual([{ mood_gate_enabled: false }]));
    await waitFor(() => expect(screen.getByRole("button", { name: "DEX scalping" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "DEX scalping" }));
    await waitFor(() => expect(patches[1]).toEqual({ snipe_profiles: ["NEW_POOL", "DEX_SCALPING"] }));
  });

  it("Basic mode shows only its own settings and the trading mode", async () => {
    const all = [
      { id: "basic", title: "Basic mode", settings: [{ ...base, key: "settings_mode", label: "Settings mode", kind: "choice", choices: ["BASIC", "ADVANCED"] }] },
      { id: "main", title: "Main", settings: [{ ...base, key: "mode", label: "Trading mode", kind: "choice", choices: ["PAPER"] }] },
      { id: "sol", title: "SOL", settings: [{ ...base, key: "tp_levels", label: "Levels", kind: "text" }] },
    ];
    let settings_mode = "BASIC";
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") {
        patches.push(JSON.parse(String(init.body)).values);
        settings_mode = "ADVANCED";
      }
      return new Response(JSON.stringify(url.endsWith("schema") ? { sections: all } : { trading: { settings_mode, mode: "PAPER", tp_levels: "" } }), { status: 200 });
    }));
    render(<Settings d={null} onChanged={() => {}} />);
    expect(await screen.findByRole("group", { name: "Trading mode" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "SOL" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    fireEvent.click(await screen.findByRole("button", { name: "SOL" }));
    fireEvent.change(screen.getByLabelText(/Levels/), { target: { value: "50:25" } });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/ }));
    await waitFor(() => expect(patches).toEqual([{ settings_mode: "ADVANCED" }, { tp_levels: "50:25" }]));
  });

  it("asks before a source may use real money", async () => {
    const src = [{ id: "src_dex", title: "Source: DEX coins", settings: [{ ...base, key: "sources.dex.paper", label: "Paper only", kind: "bool" }] }];
    let paper = true;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") {
        patches.push(JSON.parse(String(init.body)).values);
        paper = !paper;
      }
      return new Response(JSON.stringify(url.endsWith("schema") ? { sections: src } : { trading: { settings_mode: "BASIC", sources: { dex: { enabled: true, paper } } } }), { status: 200 });
    }));
    const ask = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    render(<Settings d={null} onChanged={() => {}} />);
    const sw = await screen.findByRole("switch", { name: /Paper only/ });
    fireEvent.click(sw);
    expect(patches).toEqual([]);
    fireEvent.click(sw);
    await waitFor(() => expect(patches).toEqual([{ sources: { dex: { paper: false } } }]));
    await waitFor(() => expect(screen.getByRole("switch", { name: /Paper only/ })).not.toBeChecked());
    fireEvent.click(screen.getByRole("switch", { name: /Paper only/ })); // back to paper: no question
    await waitFor(() => expect(patches).toHaveLength(2));
    expect(ask).toHaveBeenCalledTimes(2);
    ask.mockRestore();
  });

  it("opens the blacklist, in Basic mode too", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => new Response(JSON.stringify(
      url.endsWith("schema") ? { sections: [] } : url.endsWith("blacklist") ? { tokens: {}, devs: {} } : { trading: { settings_mode: "BASIC" } }), { status: 200 })));
    render(<Settings d={null} onChanged={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Blacklist" }));
    expect(await screen.findByText("No blocked coins.")).toBeInTheDocument();
  });

  it("helpers", () => {
    expect(toPatch({ "filters.a": 1, "filters.b": 2, c: 3 })).toEqual({ filters: { a: 1, b: 2 }, c: 3 });
    expect(isAllowedPath("config/schema")).toBe(true);
  });
});
