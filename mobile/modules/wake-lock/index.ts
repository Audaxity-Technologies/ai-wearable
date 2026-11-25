/**
 * Keeping the CPU awake while recording.
 *
 * See the Kotlin module for why this is needed and what it measured. The
 * short version: a microphone foreground service keeps audio capture alive
 * when the screen is off, but not the JavaScript timer that rotates and
 * uploads segments, so a locked phone recorded into one unbounded file.
 *
 * Every function here is safe to call on a runtime that has no native
 * module - Expo Go, or iOS, where this is not implemented. They report
 * failure instead of throwing, so the recorder can fall back to holding the
 * screen awake rather than crash.
 */

import { requireOptionalNativeModule } from 'expo-modules-core';

interface WakeLockNativeModule {
  acquire(): boolean;
  release(): boolean;
  isHeld(): boolean;
}

const native = requireOptionalNativeModule<WakeLockNativeModule>(
  'AudaxityWakeLock',
);

/** Whether a partial wake lock can be taken at all on this runtime. */
export const wakeLockAvailable = native != null;

/**
 * Keep the CPU running with the screen off.
 *
 * Returns false when unavailable or refused, which the caller must treat as
 * "the screen has to stay on instead" rather than ignoring.
 */
export function acquireWakeLock(): boolean {
  try {
    return native?.acquire() ?? false;
  } catch {
    return false;
  }
}

/**
 * Release it. Safe to call when nothing is held, and safe to call twice -
 * the native lock is not reference counted on purpose.
 */
export function releaseWakeLock(): void {
  try {
    native?.release();
  } catch {
    // Releasing a lock that is already gone is not a failure worth
    // surfacing; the only thing that matters is that it is not held.
  }
}

export function wakeLockHeld(): boolean {
  try {
    return native?.isHeld() ?? false;
  } catch {
    return false;
  }
}
