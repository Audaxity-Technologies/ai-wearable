/**
 * Segmented recording.
 *
 * Audio is captured in fixed-length segments rather than one long file. The
 * reasons are in the architecture doc: bounded memory on the wearable, a
 * resumable upload on flaky networks, and the backend can start transcribing
 * segment 1 while segment 5 is still being recorded.
 *
 * Each segment gets a client-generated UUID that doubles as the server's
 * idempotency key, so retrying an upload can never duplicate audio.
 */

import {
  AudioModule,
  RecordingPresets,
  setAudioModeAsync,
  useAudioRecorder,
} from 'expo-audio';
import * as Crypto from 'expo-crypto';
import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';

import {
  acquireWakeLock,
  releaseWakeLock,
} from '../../modules/wake-lock';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState } from 'react-native';
import { nativeCapture } from './nativeCapture';
import { useNativeRecorder } from './useNativeRecorder';

import { ApiError, AudaxityApi } from '../api/client';
import { useSettings } from '../store/settings';
import * as outbox from './outbox';
import { capturePlace, hasPlacePermission } from './place';
import {
  IDLE_CLOSE_SECONDS,
  SegmentActivity,
  describeSkip,
} from './vad';

/**
 * Whether the server has refused this segment for good.
 *
 * A 4xx means the request itself is wrong, and sending the identical bytes
 * again cannot change the answer. Two exceptions are genuinely retryable
 * and must not be discarded: 408 (timeout) and 429 (rate limited), which
 * say "later", not "never".
 *
 * Anything else - a network error, a 5xx - is treated as transient, which
 * is the safe direction: a segment wrongly kept is retried, while a segment
 * wrongly rejected stops being sent.
 */
function permanentlyRejected(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  if (error.status === 408 || error.status === 429) return false;
  return error.status >= 400 && error.status < 500;
}

/** Named so this hold can never be released by unrelated code. */
const KEEP_AWAKE_TAG = 'audaxity-recording';

export type RecorderState = 'idle' | 'starting' | 'recording' | 'stopping';

export interface RecorderStatus {
  nativeCapture?: boolean;
  state: RecorderState;
  sessionId: string | null;
  elapsedSeconds: number;
  /** Segments the energy gate discarded as too quiet to be worth a
   * request. Surfaced so the saving is visible and so a gate that is
   * wrongly discarding everything is noticeable rather than silent. */
  segmentsSkipped: number;
  secondsSkipped: number;
  segmentsCaptured: number;
  pendingUploads: number;
  /** Segments the server refused for good. Shown, never swallowed. */
  rejectedUploads: number;
  error: string | null;
  /** False when the foreground service is unavailable (Expo Go). */
  backgroundCapture: boolean;
  /** True when the CPU is held awake, so the screen may sleep safely. */
  cpuWakeLock: boolean;
}

function uuid(): string {
  return Crypto.randomUUID();
}

/**
 * Recording failures used to land only in UI state, which meant a phone that
 * captured nothing gave no clue why. These go to the Metro console too.
 */
function log(message: string): void {
  console.log(`[recorder] ${message}`);
}

function logError(message: string, error: unknown): void {
  console.error(`[recorder] ${message}:`, error);
}

// The installed native module is fixed for the lifetime of this JS runtime.
export const useRecorder = nativeCapture ? useNativeRecorder : useExpoRecorder;

function useExpoRecorder(api: AudaxityApi | null) {
  const tz = useSettings((s) => s.tz);
  const segmentSeconds = useSettings((s) => s.segmentSeconds);
  const capturePlaceEnabled = useSettings((s) => s.capturePlace);

    // Metering is what the energy gate reads. Without it every segment
  // classifies as `unknown` and nothing is ever skipped - which is the
  // safe direction, but costs the saving.
  const recorder = useAudioRecorder({
    ...RecordingPresets.HIGH_QUALITY,
    isMeteringEnabled: true,
  });
  const activityRef = useRef(new SegmentActivity());
  // `stop` is declared after `start`, so it cannot go in `start`'s
  // dependency array without a ReferenceError at render. A ref gives the
  // tick the latest `stop` without the cycle - and the tick genuinely
  // wants the latest one, not the one captured when recording began.
  const stopRef = useRef<(() => Promise<string | null>) | null>(null);
  const cpuAwakeRef = useRef(false);

  const [status, setStatus] = useState<RecorderStatus>({
    state: 'idle',
    sessionId: null,
    elapsedSeconds: 0,
    rejectedUploads: 0,
    segmentsSkipped: 0,
    secondsSkipped: 0,
    segmentsCaptured: 0,
    pendingUploads: 0,
    error: null,
    backgroundCapture: true,
    cpuWakeLock: false,
  });

  // Refs hold the live values the interval callbacks need; state alone would
  // capture stale values inside the timers.
  const sessionRef = useRef<string | null>(null);
  const seqRef = useRef(0);
  const elapsedRef = useRef(0);
  //: A session stopped while segments were still queued, to close once they land.
  const awaitingCloseRef = useRef<string | null>(null);
  const backgroundRef = useRef(true);
  const segmentStartRef = useRef<number>(0);
  // Wall-clock anchors. Every timing decision is made against these
  // rather than by counting ticks, because Android throttles JavaScript
  // timers once the app is backgrounded.
  const sessionStartRef = useRef<number>(0);
  const lastSampleRef = useRef<number>(0);
  const rotatingRef = useRef(false);
  const tickRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const flushRef = useRef<ReturnType<typeof setInterval> | null>(null);
  // Read through a ref so a toggle mid-recording takes effect on the
  // next segment without re-creating the rotation callback.
  const capturePlaceRef = useRef(false);

  const refreshPending = useCallback(async () => {
    const [count, rejected] = await Promise.all([
      outbox.pendingCount(),
      outbox.rejectedCount(),
    ]);
    setStatus((s) =>
      s.pendingUploads === count && s.rejectedUploads === rejected
        ? s
        : { ...s, pendingUploads: count, rejectedUploads: rejected },
    );
  }, []);

  /**
   * Close a session that was stopped while uploads were still queued.
   *
   * `stop()` deliberately refuses to close a session with segments still in
   * the outbox, so the backend never analyses half a conversation. Without
   * this, a session stopped offline would stay open forever once the queue
   * finally drained - which is exactly what happened in device testing.
   */
  const closeIfDrained = useCallback(async () => {
    const sessionId = awaitingCloseRef.current;
    if (!api || !sessionId) return;
    if ((await outbox.pendingForSession(sessionId)) > 0) return;
    try {
      await api.closeSession(sessionId);
      awaitingCloseRef.current = null;
      log(`closed session ${sessionId} after its uploads drained`);
    } catch (error) {
      logError('deferred close failed', error);
    }
  }, [api]);

  useEffect(() => {
    capturePlaceRef.current = capturePlaceEnabled;
  }, [capturePlaceEnabled]);

  /** Upload whatever is queued. Safe to call often: ingest is idempotent. */
  const flush = useCallback(async () => {
    if (!api) return;
    const queued = await outbox.pending();
    for (const segment of queued) {
      try {
        await api.uploadSegment({
          segmentId: segment.id,
          sessionId: segment.session_id,
          seq: segment.seq,
          startedAt: segment.started_at,
          durationS: segment.duration_s,
          uri: segment.uri,
          peak: segment.peak,
          speechMs: segment.speech_ms,
          place: {
            lat: segment.place_lat,
            lon: segment.place_lon,
            accuracyM: segment.place_accuracy_m,
            label: segment.place_label,
            locality: segment.place_locality,
            region: segment.place_region,
            country: segment.place_country,
          },
        });
        await outbox.markUploaded(segment.id);
        // The backend holds it now, so the local copy has no job. Without
        // this a day of wear leaves ~0.5GB in the app cache.
        await outbox.deleteRecording(segment.uri);
      } catch (error) {
        const message =
          error instanceof Error ? error.message : String(error);
        logError(`upload failed for segment ${segment.id}`, error);

        if (permanentlyRejected(error)) {
          // The server refused this segment on its merits and always will.
          // Retrying blocks every segment behind it - which is exactly what
          // happened: one 317-second segment, produced while the JS timer
          // was stalled, held up six good ones behind a 422 that could
          // never succeed. Set it aside and keep draining.
          await outbox.markRejected(segment.id, message);
          continue;
        }

        // Transient: a dropped connection, a restart, a rate limit. Stop
        // here rather than hammering the rest of the queue against a
        // server that is not answering. Recording is never blocked by a
        // failed upload.
        await outbox.markFailed(segment.id, message);
        break;
      }
    }
    await refreshPending();
    await closeIfDrained();
  }, [api, refreshPending, closeIfDrained]);

  /** Stop the current segment, queue it, and immediately start the next. */
  const rotateSegment = useCallback(
    async (final: boolean) => {
      if (rotatingRef.current) return;
      rotatingRef.current = true;
      try {
        const sessionId = sessionRef.current;
        log(`rotate(final=${final}): stopping recorder`);
        await recorder.stop();
        const uri = recorder.uri;
        const durationS = Math.max(
          1,
          Math.round((Date.now() - segmentStartRef.current) / 1000),
        );
        log(`rotate: uri=${uri ?? 'NULL'} duration=${durationS}s session=${sessionId ?? 'NULL'}`);

        if (!uri) {
          // Without a file there is nothing to queue; surface it rather than
          // silently dropping the audio.
          throw new Error(
            'The recorder produced no file. Nothing was captured for this segment.',
          );
        }

        const activity = activityRef.current;
        const skip = uri && sessionId && !activity.worthUploading;
        if (skip) {
          // Discarded whole, never split at a pause: Groq bills a minimum of
          // ten seconds per request, so chopping speech into short clips
          // would raise the bill while uploading less audio.
          log(`rotate: ${describeSkip(activity)}`);
          setStatus((s) => ({
            ...s,
            segmentsSkipped: s.segmentsSkipped + 1,
            secondsSkipped: s.secondsSkipped + activity.totalSeconds,
          }));
          await outbox.deleteRecording(uri);
        }

        if (uri && sessionId && !skip) {
          // One fix per segment, taken as the chunk closes, and never
          // carried over to the next one: place is the only axis of the
          // memory index that cannot be re-derived from stored audio, so a
          // borrowed value would corrupt it permanently. Resolves to null
          // on any failure, which is a normal state end to end.
          const place = capturePlaceRef.current
            ? await capturePlace()
            : null;

          // Say which branch we took. A silent null is indistinguishable
          // between "switched off", "permission refused" and "no fix", and
          // those need three different fixes. Logs WHETHER, never where:
          // a log of coarse points is still a record of where conversations
          // happened, and logs travel further than the database does.
          if (!capturePlaceRef.current) {
            log('rotate: place off (Settings -> Remember places)');
          } else if (!place) {
            const allowed = await hasPlacePermission();
            log(
              allowed
                ? 'rotate: place unavailable (no fix in time)'
                : 'rotate: place unavailable (location permission not granted)',
            );
          } else {
            log(
              `rotate: place captured (accuracy ${
                place.accuracyM ?? 'unknown'
              }m, named: ${place.label || place.locality ? 'yes' : 'no'})`,
            );
          }

          await outbox.enqueue({
            id: uuid(),
            sessionId,
            seq: seqRef.current,
            uri,
            startedAt: new Date(segmentStartRef.current).toISOString(),
            durationS,
            // What this gate measured, reported rather than only acted on.
            // The server applies the duration rule where a wrong judgement
            // is recoverable, so it needs the measurement even when this
            // gate decided to keep the segment.
            speechMs: activity.meteringUnavailable
              ? null
              : activity.speechSeconds * 1000,
            place,
          });
          log(`rotate: queued segment seq=${seqRef.current}`);
          seqRef.current += 1;
          setStatus((s) => ({ ...s, segmentsCaptured: s.segmentsCaptured + 1 }));
          void flush();
        }

        if (!final) {
          segmentStartRef.current = Date.now();
          await recorder.prepareToRecordAsync();
          recorder.record();
          log('rotate: next segment recording');
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        logError('rotate failed', error);
        setStatus((s) => ({ ...s, error: message }));
      } finally {
        // Reset after the rotation has read it. `quietRunSeconds`
        // deliberately survives, so the idle close can span segments.
        activityRef.current.reset();
        rotatingRef.current = false;
      }
    },
    [recorder, flush],
  );

  const start = useCallback(async () => {
    if (!api) {
      setStatus((s) => ({ ...s, error: 'Set your server address in Settings first.' }));
      return;
    }
    setStatus((s) => ({ ...s, state: 'starting', error: null }));

    try {
      log('start: requesting microphone permission');
      const permission = await AudioModule.requestRecordingPermissionsAsync();
      if (!permission.granted) {
        setStatus((s) => ({
          ...s,
          state: 'idle',
          error: 'Microphone permission is required to record.',
        }));
        return;
      }

      // Background capture needs a microphone-type foreground service, which
      // only exists in a dev build. Expo Go has no such service, so asking
      // for it makes prepareToRecordAsync reject outright. Rather than guess
      // the runtime (Constants reports Expo Go and dev builds identically),
      // try it and fall back - the failure is cheap and unambiguous.
      let background = true;
      log('start: setting audio mode (background capture)');
      await setAudioModeAsync({
        allowsRecording: true,
        playsInSilentMode: true,
        allowsBackgroundRecording: true,
      });

      log('start: opening session on the backend');
      const session = await api.openSession(tz);
      sessionRef.current = session.id;
      seqRef.current = 0;
      elapsedRef.current = 0;
      segmentStartRef.current = Date.now();
      sessionStartRef.current = segmentStartRef.current;
      lastSampleRef.current = segmentStartRef.current;
      log(`start: session ${session.id}; preparing recorder`);

      try {
        await recorder.prepareToRecordAsync();
      } catch (error) {
        background = false;
        logError('background recording unavailable, falling back', error);
        await setAudioModeAsync({
          allowsRecording: true,
          playsInSilentMode: true,
          allowsBackgroundRecording: false,
        });
        // If this throws too, it is a real failure and the outer catch
        // reports it.
        await recorder.prepareToRecordAsync();
      }

      recorder.record();
      backgroundRef.current = background;

      // Keeping the recording alive once the screen goes off needs TWO
      // different things, and having only one of them is what the first
      // real lock test exposed.
      //
      // The foreground service keeps audio capture running. It does not
      // keep the CPU running, so with the screen off the JavaScript timer
      // that closes and uploads a segment simply stops: 150 locked seconds
      // produced one 3.5MB segment instead of four, and it uploaded only
      // when the screen came back. Left alone for a day that is one
      // enormous file - about 460MB - which no transcription request would
      // accept.
      //
      // A PARTIAL_WAKE_LOCK is what keeps the CPU up while letting the
      // screen sleep, which is exactly a phone in a pocket.
      const cpuAwake = acquireWakeLock();
      if (cpuAwake) {
        log('start: partial wake lock held (cpu stays awake, screen may sleep)');
      }

      // The screen is held awake ALWAYS, not as a fallback.
      //
      // This is a measured retreat, not caution. The partial wake lock above
      // is held correctly - `dumpsys power` confirms it during and after -
      // and on this phone it still is not enough: with the screen off the
      // JavaScript timer stops anyway, by some route in ColorOS that logs
      // nothing. Two locked runs gave 2 rotations in 150 seconds and then
      // just 1 in 330, with the lock held, the process alive and no freeze
      // recorded. Ticking resumed the instant the screen came back.
      //
      // Inconsistent is worse than broken. A gate that always fails gets
      // designed around; this one would give a good morning and lose the
      // afternoon of a day that cannot be recorded again. So until segment
      // rotation moves into the native service and stops depending on the
      // JS thread at all, a recording that matters keeps the display lit.
      //
      // The CPU lock is still taken. It costs nothing on top of a screen
      // that is already on, and it is what will remain once this retreat
      // can be reversed.
      await activateKeepAwakeAsync(KEEP_AWAKE_TAG).catch((error: unknown) =>
        logError('keep-awake unavailable; locking will stop recording', error),
      );
      cpuAwakeRef.current = cpuAwake;
      log(`start: recorder running (background capture: ${background})`);

      setStatus({
        state: 'recording',
        sessionId: session.id,
        elapsedSeconds: 0,
        segmentsSkipped: 0,
        secondsSkipped: 0,
        segmentsCaptured: 0,
        backgroundCapture: background,
        cpuWakeLock: cpuAwake,
        pendingUploads: 0,
        rejectedUploads: 0,
        error: null,
      });

      // The tick advances a ref and *then* decides whether to rotate.
      // Rotating from inside a setState updater made the segment boundary a
      // side effect of rendering, which React is free to run twice or defer -
      // so a segment could be cut twice or not at all.
      tickRef.current = setInterval(() => {
        // Elapsed time is READ from the clock, never accumulated. A tick
        // that arrives late, or not at all, must not make the recording
        // think less time has passed than really has.
        const now = Date.now();
        const sinceLastSample = Math.max(
          1,
          Math.round((now - lastSampleRef.current) / 1000),
        );
        lastSampleRef.current = now;
        elapsedRef.current = Math.round((now - sessionStartRef.current) / 1000);
        const elapsed = elapsedRef.current;

        // One metering sample per second, feeding the energy gate. Read
        // defensively: a platform that reports no level must leave the gate
        // blind rather than crash the recorder, and a blind gate keeps
        // everything.
        let metering: number | undefined;
        try {
          metering = recorder.getStatus().metering;
        } catch {
          metering = undefined;
        }
        activityRef.current.observe(metering, sinceLastSample);

        setStatus((s) => ({ ...s, elapsedSeconds: elapsed }));

        // Sustained quiet ends the conversation. This is what stops a day of
        // wear becoming one session with a sixteen-hour transcript, which
        // would exceed the model's context and the free tier's tokens per
        // minute - the analysis would fail and the day would yield nothing.
        if (activityRef.current.conversationOver) {
          log(
            `tick: ${IDLE_CLOSE_SECONDS}s quiet, closing the conversation`,
          );
          void stopRef.current?.();
          return;
        }

        // A THRESHOLD, not a modulo. `elapsed % segmentSeconds === 0` only
        // fires if the tick lands on an exact multiple, so a single dropped
        // or late tick meant the condition was never true again and the
        // rest of the session became one unbounded segment. Comparing
        // against the segment's own start time cannot miss.
        if (now - segmentStartRef.current >= segmentSeconds * 1000) {
          log(`tick: ${elapsed}s elapsed, rotating segment`);
          void rotateSegment(false);
        }
      }, 1000);

      flushRef.current = setInterval(() => void flush(), 15000);
    } catch (error) {
      setStatus((s) => ({
        ...s,
        state: 'idle',
        error: error instanceof Error ? error.message : String(error),
      }));
    }
  }, [api, tz, recorder, segmentSeconds, rotateSegment, flush]);

  const stop = useCallback(async () => {
    setStatus((s) => ({ ...s, state: 'stopping' }));
    if (tickRef.current) clearInterval(tickRef.current);
    if (flushRef.current) clearInterval(flushRef.current);
    tickRef.current = null;
    flushRef.current = null;

    await rotateSegment(true);

    const sessionId = sessionRef.current;
    try {
      if (api && sessionId) {
        await flush();
        const stillQueued = await outbox.pendingForSession(sessionId);
        if (stillQueued === 0) {
          // Closing starts the pipeline, so only close once every segment has
          // actually landed. Otherwise the backend would analyse a partial
          // conversation.
          await api.closeSession(sessionId);
          awaitingCloseRef.current = null;
        } else {
          // Uploads are still queued. Remember to close this session the
          // moment the outbox drains, instead of leaving it open forever.
          awaitingCloseRef.current = sessionId;
          log(`stop: ${stillQueued} segment(s) still queued; close deferred`);
        }
      }
    } catch (error) {
      setStatus((s) => ({
        ...s,
        error: error instanceof Error ? error.message : String(error),
      }));
    }

    // Both are always released, even if neither was taken: a leaked wake
    // lock drains the phone until reboot, which is a far worse failure than
    // a recording that ended badly.
    releaseWakeLock();
    cpuAwakeRef.current = false;
    try {
      deactivateKeepAwake(KEEP_AWAKE_TAG);
    } catch {
      // Nothing was held, or the module is unavailable. Either is fine.
    }

    // Releasing the session also tears down the foreground service, so the
    // recording notification disappears the moment recording stops.
    await setAudioModeAsync({
      allowsRecording: false,
      allowsBackgroundRecording: false,
    }).catch(() => undefined);
    sessionRef.current = null;
    elapsedRef.current = 0;
    setStatus((s) => ({
      ...s,
      state: 'idle',
      sessionId: null,
      elapsedSeconds: 0,
    }));
    await refreshPending();
    return sessionId;
  }, [api, flush, rotateSegment, refreshPending]);

  // Flush when the app returns to the foreground, which is usually right
  // after the user has walked back into signal.
  useEffect(() => {
    const sub = AppState.addEventListener('change', (next) => {
      if (next === 'active') void flush();
    });
    return () => sub.remove();
  }, [flush]);

  useEffect(() => {
    void refreshPending();
    void outbox.pruneUploaded();
  }, [refreshPending]);

  useEffect(
    () => () => {
      if (tickRef.current) clearInterval(tickRef.current);
      if (flushRef.current) clearInterval(flushRef.current);
    },
    [],
  );

  // Kept current for the idle-close path above.
  useEffect(() => {
    stopRef.current = stop;
  }, [stop]);

  return { status, start, stop, flush };
}
