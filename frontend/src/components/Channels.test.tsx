import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { isAllowedPath } from "@/lib/proxyPaths";
import { Channels } from "./Channels";

describe("Channels", () => {
  it("shows its own channels, adds and removes, and keeps the text when the server refuses it", async () => {
    const posts: unknown[] = [];
    const state = {
      reader: { state: "LOGIN_NEEDED", detail: "run the script" },
      wallets: { state: "CONNECTED", detail: "1 of 1 wallets" },
      channels: [{ source: "calls", ref: "@alpha", title: "Alpha", ok: true, note: "listening" }, { source: "telegram", ref: "@other", title: null, ok: false, note: "x" }],
      recent: [{ at: "t", channel: "@alpha", title: "Alpha", source: "calls", mint: "MintMintMint", result: "skipped: liquidity" }],
    };
    let refuse = false;
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === "POST") posts.push(JSON.parse(String(init.body)));
      return refuse ? new Response(JSON.stringify({ detail: "not a Telegram channel" }), { status: 400 }) : new Response(JSON.stringify(state), { status: 200 });
    }));
    render(<Channels source="calls" />);
    expect(await screen.findByText(/Login needed, run the script/)).toBeInTheDocument();
    expect(screen.queryByText("@other")).not.toBeInTheDocument();
    expect(screen.getByText(/skipped: liquidity/)).toBeInTheDocument();
    const box = screen.getByLabelText(/Channel link/);
    fireEvent.change(box, { target: { value: " @beta " } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(box).toHaveValue(""));
    fireEvent.click(screen.getByRole("button", { name: "Remove @alpha" }));
    await waitFor(() => expect(posts).toEqual([{ source: "calls", channel: "@beta", listed: true }, { source: "calls", channel: "@alpha", listed: false }]));
    refuse = true;
    fireEvent.change(box, { target: { value: "bad name" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not a Telegram channel");
    expect(box).toHaveValue("bad name");
  });

  it("shows copied wallets with their own connection, not the Telegram one", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      reader: { state: "LOGIN_NEEDED", detail: "" }, wallets: { state: "CONNECTED", detail: "1 of 1 wallets" },
      channels: [{ source: "copy_wallets", ref: "WalletAddress", title: null, ok: true, note: "listening" }], recent: [],
    }), { status: 200 })));
    render(<Channels source="copy_wallets" />);
    expect(await screen.findByText("Connected, 1 of 1 wallets")).toBeInTheDocument();
    expect(screen.queryByText(/Login needed/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Wallet address")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove WalletAddress" })).toBeInTheDocument();
  });

  it("paths", () => {
    expect(isAllowedPath("sources/channels")).toBe(true);
    expect(isAllowedPath("sources/other")).toBe(false);
  });
});
