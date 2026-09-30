import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";

/** GETs `path` (re-fetching when it changes); `reload()` refreshes after a mutation. */
export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(path));
  const [version, setVersion] = useState(0);
  const hasData = useRef(false);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    // Keep showing the previous data while refreshing, instead of flashing skeletons.
    if (!hasData.current) setLoading(true);
    api<T>(path, { signal: controller.signal })
      .then((result) => {
        hasData.current = true;
        setData(result);
        setError(null);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Something went wrong.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [path, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return { data, error, loading, reload, setData };
}
