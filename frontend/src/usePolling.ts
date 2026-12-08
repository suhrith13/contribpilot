import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

export function usePolling<T>(path: string | null, intervalMs = 5000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    if (!path) return;
    try {
      setData(await api<T>(path));
      setError("");
    } catch (failure) {
      setError((failure as Error).message);
    }
  }, [path]);

  useEffect(() => {
    setData(null);
    refresh();
    const timer = setInterval(refresh, intervalMs);
    return () => clearInterval(timer);
  }, [refresh, intervalMs]);

  return { data, error, refresh };
}
