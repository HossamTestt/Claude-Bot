import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { isAllowedPath } from "@/lib/proxyPaths";
import { Presets } from "./Presets";

const state = { presets: [{ name: "my-scalp", saved_at: null, error: null, settings_mode: "ADVANCED" }, { name: "broken", saved_at: null, error: "take_profit_pct: bad", settings_mode: null }],
  last_loaded: null, error: null };
let posts: [string, unknown][] = [];

beforeEach(() => {
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") posts.push([url, JSON.parse(String(init.body))]);
    return new Response(JSON.stringify(state), { status: 200 });
  }));
});

describe("Presets", () => {
  it("asks before loading, and a preset that is not valid cannot be loaded", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValue(true);
    const loaded = vi.fn();
    render(<Presets onLoaded={loaded} />);
    const load = await screen.findByRole("button", { name: "Load my-scalp" });
    expect(screen.getByRole("button", { name: "Load broken" })).toBeDisabled();
    expect(screen.getByText("take_profit_pct: bad")).toBeInTheDocument();
    fireEvent.click(load);
    expect(posts).toEqual([]);
    fireEvent.click(load);
    await waitFor(() => expect(loaded).toHaveBeenCalled());
    expect(posts).toEqual([["/api/proxy/presets/load", { name: "my-scalp" }]]);
    expect(ask).toHaveBeenCalledTimes(2);
  });

  it("saves the current settings, and asks before replacing a preset", async () => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    ask.mockClear();
    render(<Presets onLoaded={() => {}} />);
    await screen.findByText("my-scalp");
    fireEvent.change(screen.getByLabelText("Preset name"), { target: { value: "new-one" } });
    fireEvent.click(screen.getByRole("button", { name: "Save current settings" }));
    await waitFor(() => expect(posts).toEqual([["/api/proxy/presets/save", { name: "new-one", overwrite: false }]]));
    expect(ask).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByLabelText("Preset name")).toHaveValue(""));
    fireEvent.change(screen.getByLabelText("Preset name"), { target: { value: "my-scalp" } });
    fireEvent.click(screen.getByRole("button", { name: "Save current settings" }));
    await waitFor(() => expect(posts[1]).toEqual(["/api/proxy/presets/save", { name: "my-scalp", overwrite: true }]));
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it("paths", () => {
    expect(isAllowedPath("presets/rename")).toBe(true);
    expect(isAllowedPath("presets/other")).toBe(false);
  });
});
