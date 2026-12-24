import { AudioModule } from 'expo-audio';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { ApiError, type AudaxityApi } from '../api/client';
import { useSettings } from '../store/settings';
import { captureSnapshot, nativeCapture } from './nativeCapture';
import { importCaptureReceipts } from './captureHandoff';
import { capturePlace, type CapturedPlace } from './place';
import * as outbox from './outbox';
import type { RecorderStatus } from './useRecorder';

const message = (error: unknown) => error instanceof Error ? error.message : String(error);
const pause = () => new Promise<void>((resolve) => setTimeout(resolve, 100));

/** A fix is given only to audio recorded close to when it was taken. */
const FIX_NEAR_MS = 5 * 60 * 1000;

interface Fix {
  place: CapturedPlace;
  at: number;
}

/**
 * The place for one native segment.
 *
 * The Android service records in the background, where this app cannot read
 * a location, so fixes are taken by the app instead: one when recording
 * starts and one on each upload pass while the app is open. A segment gets
 * a fix only if it was recorded within five minutes of it; anything else
 * gets no place, never a guess borrowed from further away.
 */
function placeFor(startedAt: string, durationS: number, fixes: (Fix | null)[]): CapturedPlace | null {
  const start = Date.parse(startedAt);
  if (Number.isNaN(start)) return null;
  const end = start + durationS * 1000;
  let best: { fix: Fix; gap: number } | null = null;
  for (const fix of fixes) {
    if (!fix) continue;
    const gap = fix.at < start ? start - fix.at : fix.at > end ? fix.at - end : 0;
    if (gap <= FIX_NEAR_MS && (!best || gap < best.gap)) best = { fix, gap };
  }
  return best?.fix.place ?? null;
}

/** JS only imports receipts/uploads; capture and rotation run inside Android. */
export function useNativeRecorder(api: AudaxityApi | null) {
  const tz = useSettings((s) => s.tz);
  const seconds = useSettings((s) => s.segmentSeconds);
  const flushing = useRef<Promise<void> | null>(null);
  const changing = useRef(false);
  const remember = useSettings((s) => s.capturePlace);
  const startFix = useRef<Fix | null>(null);
  const [status, setStatus] = useState<RecorderStatus>({
    state: 'idle', sessionId: null, elapsedSeconds: 0, segmentsSkipped: 0,
    secondsSkipped: 0, segmentsCaptured: 0, pendingUploads: 0,
    rejectedUploads: 0, error: null, backgroundCapture: true,
    cpuWakeLock: false, nativeCapture: true,
  });

  const refresh = useCallback(async () => {
    try {
    const snapshot = captureSnapshot();
    const [pendingUploads, rejectedUploads] = await Promise.all([outbox.pendingCount(), outbox.rejectedCount()]);
    setStatus((old) => ({
      ...old,
      state: changing.current ? old.state : snapshot.active ? 'recording' : 'idle',
      sessionId: snapshot.active ? snapshot.sessionId ?? null : null,
      elapsedSeconds: snapshot.active && snapshot.startedAt ? Math.floor((Date.now() - snapshot.startedAt) / 1000) : 0,
      segmentsCaptured: snapshot.count ?? 0,
      segmentsSkipped: snapshot.skipped ?? 0,
      secondsSkipped: snapshot.skippedSeconds ?? 0,
      pendingUploads, rejectedUploads,
      cpuWakeLock: snapshot.active,
      error: snapshot.error || old.error,
    }));
    } catch (error) {
      setStatus((old) => ({ ...old, error: message(error) }));
    }
  }, []);

  const flush = useCallback((): Promise<void> => {
    if (flushing.current) return flushing.current;
    const work = async () => {
      try {
        // Commit to SQLite BEFORE acknowledging. A crash between these steps
        // replays the same stable ID and INSERT OR IGNORE prevents duplicates.
        const snapshot = captureSnapshot();
        // One fresh fix per pass, only when there is audio to place and the
        // app is open (Android gives no location to a backgrounded app).
        let nowFix: Fix | null = null;
        if (remember && snapshot.segments.length > 0 && AppState.currentState === 'active') {
          const place = await capturePlace();
          if (place) nowFix = { place, at: Date.now() };
        }
        await importCaptureReceipts(
          snapshot.segments,
          (receipt) =>
            outbox.enqueue({
              ...receipt,
              place: remember
                ? placeFor(receipt.startedAt, receipt.durationS, [nowFix, startFix.current])
                : null,
            }),
          (id) => nativeCapture!.acknowledgeCapture('segments', id),
        );
        if (api) {
          const queued = await outbox.pending(100);
          for (const row of queued) {
            try {
              await api.uploadSegment({
                segmentId: row.id, sessionId: row.session_id, seq: row.seq,
                startedAt: row.started_at, durationS: row.duration_s, uri: row.uri,
                peak: row.peak, speechMs: row.speech_ms,
                place: {
                  lat: row.place_lat, lon: row.place_lon, accuracyM: row.place_accuracy_m,
                  label: row.place_label, locality: row.place_locality,
                  region: row.place_region, country: row.place_country,
                },
              });
              await outbox.markUploaded(row.id);
              await outbox.deleteRecording(row.uri);
            } catch (error) {
              if (error instanceof ApiError && error.status >= 400 && error.status < 500 && ![401, 408, 423, 429].includes(error.status)) {
                await outbox.markRejected(row.id, message(error));
              } else {
                await outbox.markFailed(row.id, message(error));
                break; // Offline: do not make one doomed request per file.
              }
            }
          }
          // Re-read after importing: a stopped session must never close while
          // a final native receipt is still waiting to enter the outbox.
          const latest = captureSnapshot();
          for (const session of latest.closed) {
            if (latest.segments.some((row) => row.sessionId === session)) continue;
            if (await outbox.unresolvedForSession(session)) continue;
            await api.closeSession(session);
            nativeCapture!.acknowledgeCapture('closed', session);
          }
        }
        await refresh();
      } catch (error) {
        setStatus((old) => ({ ...old, error: message(error) }));
      }
    };
    flushing.current = work().finally(() => { flushing.current = null; });
    return flushing.current;
  }, [api, refresh, remember]);

  const start = useCallback(async () => {
    if (changing.current) return;
    changing.current = true;
    setStatus((old) => ({ ...old, state: 'starting', error: null }));
    let session: string | null = null;
    try {
      if (captureSnapshot().active) return;
      if (!api) throw new Error('Set your server address in Settings first.');
      if (AppState.currentState !== 'active') throw new Error('Open Audaxity to start recording.');
      const permission = await AudioModule.requestRecordingPermissionsAsync();
      if (!permission.granted) throw new Error('Microphone permission is required to record.');
      session = (await api.openSession(tz)).id;
      nativeCapture!.startCapture(session, seconds);
      // Where recording started, taken while the app is certainly open.
      // Not awaited: a recording must not wait on a location fix.
      startFix.current = null;
      if (remember) {
        void capturePlace().then((place) => {
          if (place) startFix.current = { place, at: Date.now() };
        });
      }
      let ready = false;
      for (let i = 0; i < 50; i++) {
        await pause();
        const snapshot = captureSnapshot();
        if (snapshot.active && snapshot.ready && snapshot.sessionId === session) { ready = true; break; }
        if (snapshot.sessionId === session && snapshot.error) throw new Error(snapshot.error);
      }
      if (!ready) throw new Error('The microphone service did not start.');
    } catch (error) {
      nativeCapture!.stopCapture();
      // A service may have started just before the timeout: let its durable
      // close receipt drain normally rather than closing ahead of final audio.
      if (session && api && captureSnapshot().sessionId !== session) {
        await api.closeSession(session).catch(() => undefined);
      }
      setStatus((old) => ({ ...old, error: message(error) }));
    } finally {
      changing.current = false;
      await refresh();
    }
  }, [api, tz, seconds, refresh, remember]);

  const stop = useCallback(async (): Promise<string | null> => {
    if (changing.current) return null;
    changing.current = true;
    let session: string | null = null;
    setStatus((old) => ({ ...old, state: 'stopping' }));
    try {
      nativeCapture!.stopCapture();
      // Stop the microphone even if reading the receipt journal fails.
      session = captureSnapshot().sessionId ?? null;
      for (let i = 0; i < 100 && captureSnapshot().active; i++) await pause();
      if (captureSnapshot().active) throw new Error('Recording has not stopped. Use Stop in the recording notification.');
      await flush();
      return session;
    } catch (error) {
      setStatus((old) => ({ ...old, error: message(error) }));
      return null;
    } finally {
      changing.current = false;
      await refresh();
    }
  }, [flush, refresh]);

  useEffect(() => {
    void flush();
    const timer = setInterval(() => { void flush(); }, 5000);
    const subscription = AppState.addEventListener('change', (next) => { if (next === 'active') void flush(); });
    return () => { clearInterval(timer); subscription.remove(); };
    // Unmount/reload deliberately does not stop the native service.
  }, [flush]);
  return { status, start, stop, flush };
}
