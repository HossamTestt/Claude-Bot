import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { isAllowedPath } from "@/lib/proxyPaths";
import { Blacklist } from "./Blacklist";

const COIN = "C".repeat(40), DEV = "D".repeat(40);

it("shows, blocks and unblocks, and keeps the address when the server refuses it", async () => {
  const posts: unknown[] = [];
  let refuse = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method === "POST") posts.push(JSON.parse(String(init.body)));
    return refuse ? new Response(JSON.stringify({ detail: "not a valid Solana address" }), { status: 400 })
      : new Response(JSON.stringify({ tokens: { [COIN]: "rugged before" }, devs: {} }), { status: 200 });
  }));
  render(<Blacklist />);
  expect(await screen.findByText("rugged before")).toBeInTheDocument();
  expect(screen.getByText(/No blocked dev wallets/)).toBeInTheDocument();
  const box = screen.getByLabelText("Address to block");
  expect(screen.getByRole("button", { name: "Block" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Dev wallet" }));
  fireEvent.change(box, { target: { value: ` ${DEV} ` } });
  fireEvent.change(screen.getByLabelText("Note (optional)"), { target: { value: "serial rugger" } });
  fireEvent.click(screen.getByRole("button", { name: "Block" }));
  await waitFor(() => expect(box).toHaveValue(""));
  fireEvent.click(screen.getByRole("button", { name: `Unblock ${COIN}` }));
  await waitFor(() => expect(posts).toEqual([{ address: DEV, kind: "devs", listed: true, note: "serial rugger" }, { address: COIN, kind: "tokens", listed: false }]));
  refuse = true;
  fireEvent.change(box, { target: { value: DEV } });
  fireEvent.click(screen.getByRole("button", { name: "Block" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("not a valid Solana address");
  expect(box).toHaveValue(DEV);
});

it("path", () => expect(isAllowedPath("blacklist")).toBe(true));
