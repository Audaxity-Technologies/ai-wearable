import { requireOptionalNativeModule } from 'expo-modules-core';

interface CaptureModule {
  startCapture(session: string, seconds: number): void;
  stopCapture(): void;
  captureSnapshot(): string;
  acknowledgeCapture(kind: 'segments' | 'closed', id: string): void;
}
export interface CaptureReceipt {
  id: string;
  sessionId: string;
  seq: number;
  uri: string;
  startedAt: string;
  durationS: number;
  /** Loudest sample in the segment, 0..32767. Stored so the silence
   *  threshold can be tuned from real recordings. */
  peak?: number;
  /** Milliseconds of the segment measured as sound. The duration a peak
   *  cannot give: a door slam and a sentence share a peak and nothing
   *  else. The server's gate decides on this. */
  speechMs?: number;
}
export interface CaptureSnapshot {
  active: boolean;
  ready?: boolean;
  sessionId?: string;
  startedAt?: number;
  count?: number;
  /** Segments dropped as silence before upload, and their seconds. The
   *  saving is shown rather than hidden: a gate wrongly discarding
   *  everything should be noticeable, not silent. */
  skipped?: number;
  skippedSeconds?: number;
  error?: string | null;
  segments: CaptureReceipt[];
  closed: string[];
}
const candidate = requireOptionalNativeModule<CaptureModule>('AudaxityWakeLock');
// Older installed builds have the wake-lock module but no capture service.
export const nativeCapture = candidate && typeof candidate.captureSnapshot === 'function'
  ? candidate : null;
export function captureSnapshot(): CaptureSnapshot {
  if (!nativeCapture) throw new Error('Install the updated Android build to use native recording.');
  return JSON.parse(nativeCapture.captureSnapshot()) as CaptureSnapshot;
}
