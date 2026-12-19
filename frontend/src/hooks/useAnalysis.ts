"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { PerfAnalysis } from "@/lib/types";

/** Performance analysis and signal lab (one request, refreshed every minute). */
export function useAnalysis() {
  const [analysis, setAnalysis] = useState<PerfAnalysis | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const load = () =>
      api<PerfAnalysis>("performance/analysis")
        .then((r) => {
          if (!live) return;
          if (!r || !r.overall || !r.rejections) throw new Error("unexpected response");
          setAnalysis(r);
          setError(null);
        })
        .catch((e: Error) => live && setError(e.message));
    load();
    const t = setInterval(load, 60_000);
    return () => {
      live = false;
      clearInterval(t);
    };
  }, []);
  return { analysis, error };
}
