import { useCallback, useEffect, useState } from 'react';
import { apiGet, describeApiError, HomeData } from '../api';

export interface HomeScreenData {
  data: HomeData | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
}

export function useHomeData(token: string | null, refreshKey = 0): HomeScreenData {
  const [data, setData] = useState<HomeData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiGet<HomeData>('/app/home', token);
      setData(res);
    } catch (err) {
      setError(describeApiError(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    if (!token) {
      setData(null);
      return;
    }
    load();
  }, [token, refreshKey, tick, load]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, loading, error, reload };
}
