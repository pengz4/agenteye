import { useCallback, useEffect, useState } from "react";
import { fetchAttention } from "../api";
import type { AttentionOverview } from "../types";

const ATTENTION_POLL_MS = 30_000;

export function useAttention(
  { enabled = true }: { enabled?: boolean } = {},
) {
  const [overview, setOverview] = useState<AttentionOverview | null>(null);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await fetchAttention();
      setOverview(next);
      setError(null);
    } catch (caught) {
      setError(
        caught instanceof Error ? caught.message : "Attention refresh failed",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }

    setLoading(true);
    let timer: ReturnType<typeof window.setInterval> | null = null;

    const stop = () => {
      if (timer !== null) {
        window.clearInterval(timer);
        timer = null;
      }
    };
    const start = () => {
      if (timer === null) {
        timer = window.setInterval(() => void refresh(), ATTENTION_POLL_MS);
      }
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void refresh();
        start();
      } else {
        stop();
      }
    };

    handleVisibility();
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      stop();
    };
  }, [enabled, refresh]);

  return { overview, loading, error, refresh };
}
