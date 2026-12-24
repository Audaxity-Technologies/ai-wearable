/**
 * Whether Audaxity is locked on this phone, and the proof when it is not.
 *
 * The proof (`token`) lives in memory only: closing the app locks it. The
 * server is what enforces any of this. It answers 423 to everything private
 * without a proof, so a changed app, or this file getting it wrong, shows an
 * empty screen rather than somebody's life. What is remembered here is only
 * enough to show the lock before the server has been asked.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { create } from 'zustand';

const STORAGE_KEY = 'audaxity.lock.v1';

export interface Proof {
  token: string;
  expires_in: number;
}

interface Remembered {
  on: boolean;
  afterSeconds: number;
  /** This phone's fingerprint opens it. */
  fingerprint: boolean;
  /** The lock has been offered on Home, once. */
  offered: boolean;
}

interface LockState extends Remembered {
  hydrated: boolean;
  token: string | null;
  /** When the app was last left, to know how long it was away. */
  leftAt: number | null;
  /** The one private conversation open right now. Requests about it, and no
   *  others, ask the server to show what is hidden. */
  reading: string | null;
  /** Where to go once open: where they were, or a notification's screen. */
  next: string | null;
  /** Somebody is waiting for "it is me" (see `proveItsYou`). */
  proving: { why: string; answer: (ok: boolean) => void } | null;

  hydrate: () => Promise<void>;
  remember: (patch: Partial<Remembered>) => void;
  open: (proof: Proof) => void;
  close: () => void;
  forget: () => void;
}

const NOTHING: Remembered = { on: false, afterSeconds: 60, fingerprint: false, offered: false };

export const useLock = create<LockState>((set, get) => ({
  ...NOTHING,
  hydrated: false,
  token: null,
  leftAt: null,
  reading: null,
  next: null,
  proving: null,

  hydrate: async () => {
    try {
      const raw = await AsyncStorage.getItem(STORAGE_KEY);
      if (raw) set({ ...NOTHING, ...(JSON.parse(raw) as Partial<Remembered>) });
    } catch {
      // Forgotten is safe: the server still refuses, and says it is locked.
    }
    set({ hydrated: true });
  },

  remember: (patch) => {
    set(patch);
    const { on, afterSeconds, fingerprint, offered } = get();
    void AsyncStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ on, afterSeconds, fingerprint, offered }),
    ).catch(() => undefined);
  },

  open: (proof) => {
    set({ token: proof.token });
    if (!get().on) get().remember({ on: true });
    get().proving?.answer(true);
  },

  close: () => {
    get().proving?.answer(false);
    set({ token: null, reading: null });
    if (!get().on) get().remember({ on: true });
  },

  forget: () => {
    get().proving?.answer(false);
    set({ token: null, reading: null, next: null, leftAt: null });
    get().remember({ on: false, afterSeconds: 60, fingerprint: false });
  },
}));

export const isLocked = (s: Pick<LockState, 'on' | 'token'>): boolean => s.on && !s.token;

/**
 * Asks for the PIN or finger again, over whatever is on screen. True once
 * proved, false if they turned away. Two askers share one question.
 */
export function proveItsYou(why: string): Promise<boolean> {
  return new Promise((resolve) => {
    const before = useLock.getState().proving;
    useLock.setState({
      proving: {
        why: before?.why ?? why,
        answer: (ok) => {
          useLock.setState({ proving: null });
          before?.answer(ok);
          resolve(ok);
        },
      },
    });
  });
}

/** What the lock adds to a request. */
export function lockHeaders(path: string): Record<string, string> {
  const { token, reading } = useLock.getState();
  if (!token) return {};
  return {
    'X-Unlock': token,
    ...(reading && path.split(/[/?&=]/).includes(reading) ? { 'X-Show-Private': '1' } : {}),
  };
}
