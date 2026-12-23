/** Backend paths the dashboard proxy is allowed to forward (everything else → 404). */
const ALLOWED: RegExp[] = [
  /^dashboard$/,
  /^trades$/,
  /^positions$/,
  /^logs$/,
  /^performance$/,
  /^performance\/analysis$/,
  /^discovery\/health$/,
  /^integrations$/,
  /^config$/,
  /^config\/schema$/,
  /^blacklist$/,
  /^presets$/,
  /^sources$/,
  /^sources\/channels$/,
  /^presets\/(save|load|rename|delete)$/,
  /^opportunities\/\d+\/timeline$/,
  /^tokens\/[A-Za-z0-9]+\/technicals$/,
  /^control\/(kill-switch|stop-buying|resume|mode|scan-now|scan-pause|scan-start|live\/authorize|live\/revoke)$/,
  /^proposals\/\d+\/(approve|reject)$/,
  /^positions\/\d+\/close$/,
  /^funds$/,  // read-only wallet overview; withdrawals are Telegram/API only, never through the browser proxy
  /^demo$/,
  /^demo\/(start|stop)$/,
  /^scalp-targets$/,
  /^scalp-targets\/[1-9A-HJ-NP-Za-km-z]{32,44}\/remove$/,
];

export function isAllowedPath(path: string): boolean {
  if (path.includes("..") || path.includes("//")) return false;
  return ALLOWED.some((re) => re.test(path));
}
