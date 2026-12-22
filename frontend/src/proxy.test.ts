import { describe, expect, it } from "vitest";
import { authDecision, hostName } from "./proxy";

const basic = (u: string, p: string) => "Basic " + btoa(`${u}:${p}`);

describe("dashboard auth (fail closed)", () => {
  it("refuses everything when no credentials are configured", () => {
    expect(authDecision({}, "localhost:3000", null, null)).toBe("misconfigured");
    expect(authDecision({}, "192.168.1.20:3000", null, null)).toBe("misconfigured");
  });

  it("local-only mode answers only requests addressed to this computer", () => {
    const env = { DASHBOARD_AUTH_DISABLED: "local-only", DASHBOARD_BIND_HOST: "127.0.0.1" };
    expect(authDecision(env, "localhost:3000", null, null)).toBe("allow");
    expect(authDecision(env, "127.0.0.1:3000", null, null)).toBe("allow");
    expect(authDecision(env, "[::1]:3000", null, null)).toBe("allow");
    expect(authDecision(env, "192.168.1.20:3000", null, null)).toBe("misconfigured");
    expect(authDecision(env, "bot.example.com", null, null)).toBe("misconfigured");
  });

  it("local-only mode refuses a spoofed Host header unless the server is bound to loopback", () => {
    // DASHBOARD_AUTH_DISABLED=local-only in an env file while listening on 0.0.0.0: "Host: localhost" from a remote client
    expect(authDecision({ DASHBOARD_AUTH_DISABLED: "local-only" }, "localhost:3000", null, null)).toBe("misconfigured");
    expect(authDecision({ DASHBOARD_AUTH_DISABLED: "local-only", DASHBOARD_BIND_HOST: "0.0.0.0" }, "localhost", null, null)).toBe("misconfigured");
    expect(authDecision({ DASHBOARD_AUTH_DISABLED: "local-only", DASHBOARD_BIND_HOST: "::1" }, "[::1]:3000", null, null)).toBe("allow");
  });

  it("requires the right credentials and a 12+ character password", () => {
    const env = { DASHBOARD_USER: "me", DASHBOARD_PASSWORD: "correct horse battery" };
    expect(authDecision(env, "bot.example.com", null, null)).toBe("challenge");
    expect(authDecision(env, "bot.example.com", basic("me", "wrong"), null)).toBe("challenge");
    expect(authDecision(env, "bot.example.com", basic("me", "correct horse battery"), null)).toBe("allow");
    expect(authDecision({ DASHBOARD_USER: "me", DASHBOARD_PASSWORD: "short" }, "bot.example.com", basic("me", "short"), null)).toBe("misconfigured");
  });

  it("can require HTTPS behind a TLS proxy", () => {
    const env = { DASHBOARD_USER: "me", DASHBOARD_PASSWORD: "correct horse battery", DASHBOARD_REQUIRE_HTTPS: "true" };
    expect(authDecision(env, "bot.example.com", basic("me", "correct horse battery"), "http")).toBe("https_required");
    expect(authDecision(env, "bot.example.com", basic("me", "correct horse battery"), "https")).toBe("allow");
  });

  it("parses host names", () => {
    expect(hostName("LOCALHOST:3000")).toBe("localhost");
    expect(hostName("[::1]:3000")).toBe("[::1]");
    expect(hostName(null)).toBe("");
  });
});
