/**
 * App settings, persisted on the device.
 *
 * `baseUrl` is the hosted server unless someone chose another in Settings
 * (`serverChosen`). An address saved by an older version, which always asked
 * for one, is not a choice: it moves to the hosted server.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { useCallback, useEffect, useState } from 'react';
import { create } from 'zustand';

import { HOSTED_SERVER } from '@/config/server';

const STORAGE_KEY = 'audaxity.settings.v1';

function newDeviceId(): string {
  return `dev-${Math.random().toString(36).slice(2)}-${Date.now().toString(36)}`;
}

export type Tried = 'answered' | 'asked';

export interface Settings {
  baseUrl: string;
  userId: string;
  tz: string;
  /** Seconds of audio per uploaded segment. */
  segmentSeconds: number;
  /** Stable per-install id, so re-registering updates one device row. */
  deviceId: string;
  /**
   * Attach a coarse place (~110m) to each recording.
   *
   * On by default since 2026-12-22, at the user's request: where something
   * was said is how people look for it. It still collects nothing until the
   * user grants location permission, which the Home screen asks for once,
   * and a segment with no place stays a normal state everywhere downstream.
   */
  capturePlace: boolean;
  /** The first-run tour has been seen (or skipped). */
  welcomed: boolean;
  /** The four first steps are on Home (see ui/FirstSteps). */
  guide: boolean;
  /** Which of them were really done; the others are read from the server. */
  tried: Tried[];
  /** Follow the phone, or always light / always dark. */
  themeMode: 'system' | 'light' | 'dark';
  /** Someone pointed the app at their own server on purpose. */
  serverChosen: boolean;
  /** Import every call the phone's own recorder saves (see recording/calls.ts). */
  importCalls: boolean;
}

export const DEFAULT_SETTINGS: Settings = {
  baseUrl: HOSTED_SERVER,
  userId: 'dev-user',
  tz:
    Intl.DateTimeFormat().resolvedOptions().timeZone?.trim() ||
    'UTC',
  segmentSeconds: 45,
  deviceId: '',
  // On by default: where something was said is how people look for it.
  // Nothing is captured until location permission is granted.
  capturePlace: true,
  welcomed: false,
  guide: false,
  tried: [],
  themeMode: 'system',
  serverChosen: false,
  importCalls: false,
};

interface SettingsState extends Settings {
  hydrated: boolean;
  set: (patch: Partial<Settings>) => Promise<void>;
  hydrate: () => Promise<void>;
}

export const useSettings = create<SettingsState>((setState, getState) => ({
  ...DEFAULT_SETTINGS,
  hydrated: false,

  hydrate: async () => {
    try {
      const raw = await AsyncStorage.getItem(STORAGE_KEY);
      if (raw) {
        const stored = JSON.parse(raw) as Partial<Settings>;
        const merged = { ...DEFAULT_SETTINGS, ...stored };
        if (!merged.serverChosen || !merged.baseUrl.trim()) {
          merged.baseUrl = HOSTED_SERVER;
          merged.serverChosen = false;
        }
        const known = !!merged.deviceId;
        if (!known) merged.deviceId = newDeviceId();
        setState({ ...merged, hydrated: true });
        if (!known) void getState().set({});
        return;
      }
    } catch {
      // Corrupt or unavailable storage must not block the app from starting.
    }
    setState({ hydrated: true, deviceId: newDeviceId() });
    // Kept at once: a fingerprint is registered under this id, and one that
    // changed at the next start would never open the lock.
    void getState().set({});
  },

  set: async (patch) => {
    setState(patch);
    const {
      baseUrl,
      userId,
      tz,
      segmentSeconds,
      deviceId,
      capturePlace,
      welcomed,
      guide,
      tried,
      themeMode,
      serverChosen,
      importCalls,
    } = getState();
    try {
      await AsyncStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          baseUrl,
          userId,
          tz,
          segmentSeconds,
          deviceId,
          capturePlace,
          welcomed,
          guide,
          tried,
          themeMode,
          serverChosen,
          importCalls,
        }),
      );
    } catch {
      // Keep the in-memory value; it simply will not survive a restart.
    }
  },
}));

/** One of the first steps was really done. Costs nothing once they are over. */
export function markTried(what: Tried): void {
  const { guide, tried, set } = useSettings.getState();
  if (guide && !tried.includes(what)) void set({ tried: [...tried, what] });
}

/** True once settings are loaded and a server has been configured. */
export function useIsConfigured(): boolean {
  return useSettings((s) => s.hydrated && s.baseUrl.trim().length > 0);
}

export function useHydrateSettings(): boolean {
  const hydrated = useSettings((s) => s.hydrated);
  const hydrate = useSettings((s) => s.hydrate);
  const [started, setStarted] = useState(false);

  useEffect(() => {
    if (!started) {
      setStarted(true);
      void hydrate();
    }
  }, [started, hydrate]);

  return hydrated;
}

/** Normalises what someone types into the server field. */
export function normaliseBaseUrl(input: string): string {
  const trimmed = input.trim().replace(/\/+$/, '');
  if (!trimmed) return '';
  if (!/^https?:\/\//i.test(trimmed)) return `http://${trimmed}`;
  return trimmed;
}

export function useSettingsActions() {
  const set = useSettings((s) => s.set);
  return useCallback(set, [set]);
}
