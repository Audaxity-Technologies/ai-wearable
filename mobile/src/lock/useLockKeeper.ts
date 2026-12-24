/**
 * Locks when the app has been left long enough, keeps the proof fresh while
 * it is in use, and empties the screen's memory when it closes. Mounted once,
 * by the root layout.
 */

import type { QueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { AppState } from 'react-native';

import { phone } from '@/../modules/phone-actions';
import { AudaxityApi } from '@/api/client';
import { isLocked, useLock } from '@/store/lock';
import { useSession } from '@/store/session';
import { normaliseBaseUrl, useSettings } from '@/store/settings';

/** A proof lasts 30 minutes on the server. */
const RENEW_EVERY_MS = 8 * 60_000;

export function useLockKeeper(client: QueryClient, ready: boolean): boolean {
  const on = useLock((s) => s.on);
  const locked = useLock(isLocked);
  const token = useSession((s) => s.token);
  const baseUrl = useSettings((s) => s.baseUrl);
  const deviceId = useSettings((s) => s.deviceId);

  // The lock may have been turned on, off or changed from another phone.
  useEffect(() => {
    if (!ready || !token || !baseUrl) return;
    const api = new AudaxityApi(normaliseBaseUrl(baseUrl), token);
    let stale = false;
    const check = async () => {
      try {
        const status = await api.lockStatus(deviceId);
        if (stale) return;
        const lock = useLock.getState();
        if (!status.enabled) {
          if (lock.on) lock.forget();
          return;
        }
        lock.remember({
          on: true,
          afterSeconds: status.after_seconds,
          fingerprint: status.biometric && !!phone?.hasFingerprintKey?.(),
        });
        if (lock.token && !status.unlocked) lock.close();
      } catch {
        // Offline, or an older server with no lock. Leave things as they are.
      }
    };
    const renew = async () => {
      if (!useLock.getState().token || AppState.currentState !== 'active') return;
      try {
        useLock.setState({ token: (await api.renewLock()).token });
      } catch {
        // Locked by the server: the client has closed it already.
      }
    };
    void check();
    const timer = setInterval(() => void renew(), RENEW_EVERY_MS);
    const change = AppState.addEventListener('change', (state) => {
      const lock = useLock.getState();
      if (state === 'background') {
        useLock.setState({ leftAt: Date.now() });
      } else if (state === 'active' && lock.leftAt !== null) {
        const away = Date.now() - lock.leftAt;
        useLock.setState({ leftAt: null });
        // A clock turned back counts as away too long.
        if (lock.on && lock.token && (away < 0 || away >= lock.afterSeconds * 1000)) lock.close();
        else void renew();
        void check();
      }
    });
    return () => {
      stale = true;
      clearInterval(timer);
      change.remove();
    };
  }, [ready, token, baseUrl, deviceId]);

  // Answers already fetched would be on screen the moment it opened for
  // someone else, or in a picture of the app in the recents list.
  useEffect(() => {
    if (locked) client.clear();
  }, [locked, client]);
  useEffect(() => {
    phone?.hideScreen?.(on);
  }, [on]);

  return locked && !!token;
}
