/**
 * Text shared into Audaxity from another app.
 *
 * See the Kotlin module for why this cannot be done in JavaScript: an
 * Android share arrives as intent EXTRAS, not a URL, so `Linking` and
 * expo-router never see it.
 *
 * Everything here is safe on a runtime with no native module — iOS, Expo
 * Go, or a dev client built before this module existed. It reports "no
 * share" rather than throwing, so the app degrades to the paste box
 * instead of crashing on launch.
 */

import {
  requireOptionalNativeModule,
  type EventSubscription,
} from 'expo-modules-core';

export interface SharedPayload {
  /** The shared text. `null` only when `unsupported` is true. */
  text: string | null;
  /** The sharing app's subject — a page title, for a browser. */
  title: string | null;
  mimeType: string;
  /** Where Android was willing to say it came from. Often null. */
  sourceApp: string | null;
  /**
   * A file or image share, which is not handled yet. The app says so
   * rather than appearing to have saved something.
   */
  unsupported: boolean;
  /** A shared audio file (a call recording), as a content URI. */
  audioUri?: string | null;
}

/** A call the phone's own recorder saved. */
export interface CallRecording {
  id: string;
  uri: string;
  name: string;
  size: number;
  /** When the file was last written: when the call ended. */
  modifiedAt: number;
  durationMs: number;
  mimeType: string;
}

/** An audio file copied into the app's cache, ready to upload. */
export interface CopiedAudio {
  uri: string;
  name: string;
  mimeType: string;
  size: number;
  /** When the file was last changed, ms since epoch: the call's end. */
  modifiedAt: number | null;
}

interface ShareIntentNativeModule {
  getPending(): SharedPayload | null;
  hasPending(): boolean;
  pickAudio(): Promise<string | null>;
  copyAudio(uri: string): Promise<CopiedAudio>;
  findCallRecordings(sinceMs: number): Promise<CallRecording[]>;
  addListener(
    event: 'onShare',
    listener: (payload: SharedPayload) => void,
  ): EventSubscription;
}

const native = requireOptionalNativeModule<ShareIntentNativeModule>(
  'AudaxityShareIntent',
);

/** Whether this build can receive shares at all. */
export const shareIntentAvailable = native != null;

/**
 * What the native side last handed over, still unhandled.
 *
 * The native `getPending` consumes, which is right: without it every
 * development reload would re-deliver the same share and save it again.
 * But "consumes" also means the SECOND caller gets nothing, and React
 * calls things twice — StrictMode double-mounts in development, so the
 * mount that took the share is thrown away and the one that survives
 * sees null. The share vanishes.
 *
 * So it is consumed from the native side once and held here until
 * something says it is done with it.
 */
let held: SharedPayload | null = null;

/**
 * The waiting share, if any.
 *
 * Safe to call repeatedly: it returns the same payload until
 * `clearTakenShare` says it has been dealt with. Idempotent on purpose —
 * see `held`.
 */
export function takePendingShare(): SharedPayload | null {
  if (held) return held;
  try {
    held = native?.getPending() ?? null;
  } catch {
    held = null;
  }
  return held;
}

/**
 * Done with it: saved, or discarded.
 *
 * Must be called, or the next visit to the save screen reopens the same
 * share. Deliberately explicit rather than automatic, because "shown
 * once" and "handled" are different things and only the caller knows
 * which has happened.
 */
export function clearTakenShare(): void {
  held = null;
}

/**
 * Whether a share is waiting, WITHOUT consuming it.
 *
 * Used to decide whether to navigate; the screen that lands then takes
 * it. Kept separate from `takePendingShare` so that asking the question
 * cannot accidentally answer it and throw the share away.
 */
export function hasPendingShare(): boolean {
  if (held) return true;
  try {
    return native?.hasPending() ?? false;
  } catch {
    return false;
  }
}

/**
 * Called when a share arrives while the app is already open.
 *
 * The payload is stored natively as well as emitted, so a listener that
 * attaches after the event still finds it with `takePendingShare`.
 * Returns a no-op unsubscribe when unavailable.
 */
export function onShared(
  listener: (payload: SharedPayload) => void,
): () => void {
  if (!native) return () => {};
  try {
    const subscription = native.addListener('onShare', (payload) => {
      // A new share supersedes anything still held and unhandled.
      held = payload;
      listener(payload);
    });
    return () => subscription.remove();
  } catch {
    return () => {};
  }
}

/** Whether this build can pick and import audio files. */
export const audioImportAvailable = native != null && typeof native.pickAudio === 'function';

/** Open Android's file chooser for audio. Null when the user backs out. */
export async function pickAudio(): Promise<string | null> {
  if (!audioImportAvailable) return null;
  return native!.pickAudio();
}

/** Copy a picked or shared audio file somewhere it can be uploaded from. */
export async function copyAudio(uri: string): Promise<CopiedAudio> {
  if (!native) throw new Error('Importing audio needs the Android app.');
  return native.copyAudio(uri);
}

/** Calls the phone recorded after `sinceMs`, oldest first. */
export async function findCallRecordings(sinceMs: number): Promise<CallRecording[]> {
  if (!native || typeof native.findCallRecordings !== 'function') return [];
  try {
    return await native.findCallRecordings(sinceMs);
  } catch {
    return [];
  }
}
