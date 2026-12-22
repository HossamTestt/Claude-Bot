/**
 * Server-side proxy to the backend API. The backend API key lives only in the server
 * environment (BOT_API_KEY) and is injected here — it is never sent to the browser.
 */
import { NextRequest, NextResponse } from "next/server";
import { isAllowedPath } from "@/lib/proxyPaths";
import { crossSiteIssue } from "@/lib/sameOrigin";


async function forward(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const joined = path.join("/");
  if (!isAllowedPath(joined)) {
    return NextResponse.json({ detail: "not found" }, { status: 404 });
  }
  const refused = crossSiteIssue(req.method, req.headers);
  if (refused) return NextResponse.json({ detail: refused }, { status: 403 });
  const backend = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
  const key = process.env.BOT_API_KEY;
  if (!key) {
    return NextResponse.json({ detail: "dashboard server is missing BOT_API_KEY" }, { status: 503 });
  }
  const url = `${backend}/api/v1/${joined}${req.nextUrl.search}`;
  const init: RequestInit = {
    method: req.method,
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    cache: "no-store",
    signal: AbortSignal.timeout(60_000),
  };
  if (req.method !== "GET") init.body = await req.text();
  try {
    const res = await fetch(url, init);
    const body = await res.text();
    return new NextResponse(body, {
      status: res.status,
      headers: { "Content-Type": res.headers.get("content-type") ?? "application/json", "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "backend unreachable" }, { status: 502 });
  }
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
