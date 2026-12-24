/**
 * Keep importing calls while the app is open: now, whenever it comes back
 * to the front, and every five minutes.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { AppState } from 'react-native';

import { useApi } from '../api/hooks';
import { useSettings } from '../store/settings';
import { importNewCalls } from './calls';

export function useCallImport(): void {
  const api = useApi();
  const tz = useSettings((s) => s.tz);
  const on = useSettings((s) => s.importCalls);
  const queries = useQueryClient();

  useEffect(() => {
    if (!api || !on) return;
    const run = () =>
      void importNewCalls(api, tz).then((sent) => {
        if (sent > 0) void queries.invalidateQueries({ queryKey: ['sessions'] });
      });
    run();
    const timer = setInterval(run, 5 * 60 * 1000);
    const subscription = AppState.addEventListener('change', (next) => {
      if (next === 'active') run();
    });
    return () => {
      clearInterval(timer);
      subscription.remove();
    };
  }, [api, tz, on, queries]);
}
