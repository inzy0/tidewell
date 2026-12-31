import { useCallback, useEffect, useState } from "react";
import { useApi } from "../App";

/** Load once (and again whenever the API mode or session changes). */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const session = useApi();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const reload = useCallback(async () => {
    setLoading(true);
    try { setData(await fn()); setError(null); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setLoading(false); }
  }, [session, ...deps]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { reload(); }, [reload]);
  return { data, error, loading, reload, setData };
}
