/**
 * The ways to open the lock: PIN, fingerprint, account password.
 */

import { useCallback } from 'react';

import { phone } from '@/../modules/phone-actions';
import { ApiError, type AudaxityApi } from '@/api/client';
import { useApi } from '@/api/hooks';
import { useLock } from '@/store/lock';
import { useSettings } from '@/store/settings';

/** This phone can offer it at all (an older installed app cannot). */
export function fingerprintState(): 'ready' | 'none' | 'unavailable' {
  try {
    return phone?.fingerprintState?.() ?? 'unavailable';
  } catch {
    return 'unavailable';
  }
}

const codeOf = (error: unknown) => (error as { code?: string } | null)?.code ?? '';

async function signed(api: AudaxityApi, deviceId: string, title: string) {
  const { challenge } = await api.lockChallenge(deviceId);
  const signature = await phone!.signWithFingerprint(challenge, title);
  return { device_id: deviceId, challenge, signature };
}

/** Said to the user, or null when they simply changed their mind. */
export function whyNot(error: unknown): string | null {
  switch (codeOf(error)) {
    case 'cancelled':
      return null;
    case 'blocked':
      return 'Too many tries with the fingerprint. Use your PIN.';
    case 'changed':
      return 'The fingerprints on this phone changed, so use your PIN. You can turn the fingerprint back on in Settings.';
    default:
      return error instanceof Error ? error.message : String(error);
  }
}

export function useUnlock() {
  const api = useApi();
  const deviceId = useSettings((s) => s.deviceId);
  const open = useLock((s) => s.open);
  const remember = useLock((s) => s.remember);
  const fingerprint = useLock((s) => s.fingerprint) && fingerprintState() === 'ready';

  const withSecret = useCallback(
    async (way: { pin: string } | { password: string }) => {
      const opened = await api!.openLock(way);
      open(opened);
      return opened;
    },
    [api, open],
  );

  const withFinger = useCallback(
    async (title: string) => {
      try {
        const opened = await api!.openLock(await signed(api!, deviceId, title));
        open(opened);
        return opened;
      } catch (error) {
        // The key is gone, here or on the server. Stop offering it.
        const refused = error instanceof ApiError && error.code === 'wrong_unlock';
        if (codeOf(error) === 'changed' || refused) remember({ fingerprint: false });
        throw error;
      }
    },
    [api, deviceId, open, remember],
  );

  /** Needs a proof just made; the client asks for one if it is missing. */
  const setFingerprint = useCallback(
    async (on: boolean) => {
      if (!on) {
        phone?.forgetFingerprintKey?.();
        remember({ fingerprint: false });
        await api!.removeLockDevice(deviceId);
        return;
      }
      await api!.addLockDevice(deviceId, await phone!.makeFingerprintKey());
      // Tried once now, so it is known to work before it is relied on.
      open(await api!.openLock(await signed(api!, deviceId, 'Turn on fingerprint')));
      remember({ fingerprint: true });
    },
    [api, deviceId, open, remember],
  );

  return { api, deviceId, withSecret, withFinger, setFingerprint, fingerprint };
}
