/**
 * Cross-site request check for the dashboard proxy.
 *
 * The proxy adds the backend key to whatever it forwards, so another website open in the same browser could otherwise
 * post to it and press the bot's buttons. Anything that changes state must come from the dashboard's own page.
 */
export function crossSiteIssue(method: string, headers: Headers): string | null {
  if (method === "GET" || method === "HEAD") return null;
  // an HTML form cannot send application/json, and a cross-site fetch that does needs a CORS permission we never give
  const type = (headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
  if (type !== "application/json") return "requests must be application/json";
  const site = headers.get("sec-fetch-site");
  if (site !== null) return site === "same-origin" ? null : "cross-site request refused";
  // browsers leave Sec-Fetch-Site out on plain http to another machine: compare the Origin with the address asked for
  const origin = headers.get("origin");
  const host = headers.get("host");
  if (!origin || !host) return "request origin unknown";
  try {
    return new URL(origin).host === host.toLowerCase() ? null : "cross-site request refused";
  } catch {
    return "cross-site request refused";
  }
}
