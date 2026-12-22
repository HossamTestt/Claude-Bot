/**
 * Dashboard authentication (fail closed).
 *
 * The dashboard forwards requests to the backend with the server-side BOT_API_KEY, so whoever reaches it can control the
 * bot. Rules:
 * - DASHBOARD_USER + DASHBOARD_PASSWORD set: HTTP Basic auth is required on every page and /api/proxy call.
 *   The password must be at least 12 characters (a short one is treated as not configured).
 * - Not set: the dashboard answers ONLY when DASHBOARD_AUTH_DISABLED=local-only AND DASHBOARD_BIND_HOST is a loopback
 *   address AND the request is addressed to localhost / 127.0.0.1 / [::1]. Anything else gets 503.
 *   The Host header is chosen by the client, so on its own it proves nothing: a server listening on 0.0.0.0 would let a
 *   remote client send "Host: localhost". The proxy cannot see the socket address, so it requires the bind host instead.
 *   start-bot.ps1 sets DASHBOARD_BIND_HOST from the same value it passes to `next start -H`, so the two cannot differ;
 *   any other launch (docker, an env file, a manual `npm start`) without it fails closed.
 * - DASHBOARD_REQUIRE_HTTPS=true (public deployments behind a TLS proxy): plain-HTTP requests are refused.
 */
import { NextRequest, NextResponse } from "next/server";

export type AuthEnv = {
  DASHBOARD_USER?: string;
  DASHBOARD_PASSWORD?: string;
  DASHBOARD_AUTH_DISABLED?: string;
  DASHBOARD_REQUIRE_HTTPS?: string;
  DASHBOARD_BIND_HOST?: string;
};

export type AuthResult = "allow" | "challenge" | "misconfigured" | "https_required";

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);
const LOCAL_BIND = new Set(["127.0.0.1", "::1", "[::1]", "localhost"]);
const MIN_PASSWORD = 12;

function safeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let r = 0;
  for (let i = 0; i < a.length; i++) r |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return r === 0;
}

export function hostName(host: string | null): string {
  const h = (host ?? "").trim().toLowerCase();
  if (h.startsWith("[")) return h.slice(0, h.indexOf("]") + 1);
  return h.split(":")[0];
}

export function authDecision(env: AuthEnv, host: string | null, authorization: string | null, forwardedProto: string | null): AuthResult {
  if (env.DASHBOARD_REQUIRE_HTTPS === "true" && (forwardedProto ?? "").toLowerCase() !== "https") return "https_required";
  const user = env.DASHBOARD_USER ?? "";
  const pass = env.DASHBOARD_PASSWORD ?? "";
  if (!user || pass.length < MIN_PASSWORD) {
    const loopbackOnly = LOCAL_BIND.has((env.DASHBOARD_BIND_HOST ?? "").trim().toLowerCase());
    return env.DASHBOARD_AUTH_DISABLED === "local-only" && loopbackOnly && LOCAL_HOSTS.has(hostName(host)) ? "allow" : "misconfigured";
  }
  const header = authorization ?? "";
  if (header.startsWith("Basic ")) {
    try {
      const [u, ...rest] = atob(header.slice(6)).split(":");
      if (safeEqual(u, user) && safeEqual(rest.join(":"), pass)) return "allow";
    } catch {
      /* malformed header: challenge again */
    }
  }
  return "challenge";
}

export function proxy(req: NextRequest) {
  const env: AuthEnv = {
    DASHBOARD_USER: process.env.DASHBOARD_USER,
    DASHBOARD_PASSWORD: process.env.DASHBOARD_PASSWORD,
    DASHBOARD_AUTH_DISABLED: process.env.DASHBOARD_AUTH_DISABLED,
    DASHBOARD_REQUIRE_HTTPS: process.env.DASHBOARD_REQUIRE_HTTPS,
    DASHBOARD_BIND_HOST: process.env.DASHBOARD_BIND_HOST,
  };
  const res = authDecision(env, req.headers.get("host"), req.headers.get("authorization"), req.headers.get("x-forwarded-proto"));
  if (res === "allow") return NextResponse.next();
  if (res === "https_required") return new NextResponse("HTTPS required", { status: 403 });
  if (res === "misconfigured") {
    return new NextResponse(
      "Dashboard locked: set DASHBOARD_USER and DASHBOARD_PASSWORD (12+ characters) on the server, " +
        "or run it on this computer only (start-bot.ps1).",
      { status: 503 },
    );
  }
  return new NextResponse("Authentication required", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="GROK BOT Terminal"' },
  });
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
