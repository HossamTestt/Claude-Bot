// @vitest-environment node
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET, PATCH, POST } from "./[...path]/route";

const HOST = "127.0.0.1:3000";
const JSON_TYPE = { "content-type": "application/json" };
const ctx = (path: string) => ({ params: Promise.resolve({ path: path.split("/") }) });
const req = (method: string, headers: Record<string, string>) =>
  new NextRequest(`http://${HOST}/api/proxy/control/kill-switch`, { method, headers: { host: HOST, ...headers }, body: method === "GET" ? undefined : "{}" });

describe("dashboard proxy: cross-site requests", () => {
  const backend = vi.fn(async () => new Response("{}", { status: 200 }));
  beforeEach(() => {
    backend.mockClear();
    vi.stubGlobal("fetch", backend);
    vi.stubEnv("BOT_API_KEY", "k".repeat(40));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it.each([
    ["a form post (text/plain)", { "content-type": "text/plain", "sec-fetch-site": "cross-site" }],
    ["text/plain from the same page", { "content-type": "text/plain", "sec-fetch-site": "same-origin" }],
    ["JSON from another site", { ...JSON_TYPE, "sec-fetch-site": "cross-site", origin: "https://evil.example" }],
    ["another port on this computer", { ...JSON_TYPE, "sec-fetch-site": "same-site", origin: "http://127.0.0.1:4000" }],
    ["a foreign Origin without Sec-Fetch-Site", { ...JSON_TYPE, origin: "https://evil.example" }],
    ["a null Origin", { ...JSON_TYPE, origin: "null" }],
    ["no sign of where it came from", { ...JSON_TYPE }],
  ])("refuses %s and never reaches the backend", async (_name, headers) => {
    for (const [method, handler] of [["POST", POST], ["PATCH", PATCH]] as const) {
      expect((await handler(req(method, headers), ctx("control/kill-switch"))).status).toBe(403);
    }
    expect(backend).not.toHaveBeenCalled();
  });

  it("forwards the dashboard's own requests", async () => {
    expect((await POST(req("POST", { ...JSON_TYPE, "sec-fetch-site": "same-origin" }), ctx("control/kill-switch"))).status).toBe(200);
    expect((await POST(req("POST", { ...JSON_TYPE, origin: `http://${HOST}` }), ctx("control/kill-switch"))).status).toBe(200);
    expect((await GET(req("GET", {}), ctx("dashboard"))).status).toBe(200);
    expect(backend).toHaveBeenCalledTimes(3);
  });
});
