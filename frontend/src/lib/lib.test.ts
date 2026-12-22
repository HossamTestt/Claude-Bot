import { describe, expect, it } from "vitest";
import { age, ago, NA, pct, price, short, signedUsd, usd } from "./format";
import { isAllowedPath } from "./proxyPaths";

describe("format", () => {
  it("never fabricates values for missing data", () => {
    for (const f of [usd, signedUsd, price, pct, age]) {
      expect(f(null)).toBe(NA);
      expect(f(undefined)).toBe(NA);
    }
    expect(ago(null)).toBe("never");
  });
  it("formats money, prices and percentages", () => {
    expect(usd(1234.5)).toBe("$1234.50");
    expect(usd(2_500_000)).toBe("$2.50M");
    expect(signedUsd(-12.5)).toBe("-$12.50");
    expect(signedUsd(3)).toBe("+$3.00");
    expect(price(0.00000123)).toBe("$0.00000123");
    expect(pct(12.345, 1, true)).toBe("+12.3%");
    expect(age(30)).toBe("30m");
    expect(age(180)).toBe("3.0h");
    expect(short("ABCDEFGHIJKLMNOP")).toBe("ABCD…MNOP");
  });
});

describe("proxy allow-list", () => {
  it("allows only known backend routes", () => {
    expect(isAllowedPath("dashboard")).toBe(true);
    expect(isAllowedPath("proposals/12/approve")).toBe(true);
    expect(isAllowedPath("discovery/health")).toBe(true);
    expect(isAllowedPath("performance/analysis")).toBe(true);
    expect(isAllowedPath("control/kill-switch")).toBe(true);
    expect(isAllowedPath("control/stop-buying")).toBe(true);
    expect(isAllowedPath("control/live/authorize")).toBe(true);
    expect(isAllowedPath("funds")).toBe(true); // read-only wallet overview
    expect(isAllowedPath("funds/withdraw")).toBe(false); // withdrawals never go through the browser
    expect(isAllowedPath("../admin")).toBe(false);
    expect(isAllowedPath("docs")).toBe(false);
    expect(isAllowedPath("proposals/abc/approve")).toBe(false);
    expect(isAllowedPath("dashboard//x")).toBe(false);
  });
});
