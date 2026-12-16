"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { Dashboard } from "@/lib/types";

export type Connection = "connecting" | "live" | "stale" | "disconnected";

/** Polls the backend dashboard snapshot. Keeps the last good snapshot but marks it stale on failure. */
export function useDashboard(intervalMs = 3000) {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [connection, setConnection] = useState<Connection>("connecting");
  const [lastOk, setLastOk] = useState<number | null>(null);
  const failures = useRef(0);

  const refresh = useCallback(async () => {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), Math.max(intervalMs * 3, 8000));
    try {
      const d = await api<Dashboard>("dashboard", { signal: ctl.signal });
      setData(d);
      setError(null);
      setConnection("live");
      setLastOk(Date.now());
      failures.current = 0;
    } catch (e) {
      failures.current += 1;
      setError(e instanceof Error ? e.message : String(e));
      setConnection(failures.current >= 3 ? "disconnected" : "stale");
    } finally {
      clearTimeout(t);
    }
  }, [intervalMs]);

  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      if (stop) return;
      if (document.visibilityState === "visible") await refresh();
      timer = setTimeout(tick, intervalMs);
    };
    tick();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [refresh, intervalMs]);

  return { data, error, connection, lastOk, refresh };
}
