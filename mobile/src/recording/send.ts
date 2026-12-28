/** The queue, the server and the phone's files, joined up for `drain`. */

import { File } from 'expo-file-system';

import { ApiError, type AudaxityApi } from '../api/client';
import { drain } from './drain';
import * as outbox from './outbox';

/**
 * Whether the server has refused this segment for good.
 *
 * A 4xx means the request itself is wrong, and sending the identical bytes
 * again cannot change the answer. Four mean "later", not "never", and must
 * not be discarded: 401 (sign in again), 408 (timeout), 423 (locked) and
 * 429 (rate limited).
 *
 * Anything else - a network error, a 5xx - is treated as transient, which
 * is the safe direction: a segment wrongly kept is retried, while a segment
 * wrongly rejected stops being sent.
 */
function permanentlyRejected(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  if ([401, 408, 423, 429].includes(error.status)) return false;
  return error.status >= 400 && error.status < 500;
}

function onPhone(uri: string): boolean {
  try {
    return new File(uri).exists;
  } catch {
    return true; // Unknown is not gone: let the upload say what is wrong.
  }
}

/** Send everything waiting. Call it through `oneAtATime`, never directly. */
export async function sendWaiting(api: AudaxityApi): Promise<void> {
  await drain({
    rows: await outbox.pending(100),
    onPhone,
    onServer: async (row) =>
      (await api.getTranscript(row.session_id)).segments.some((s) => s.segment_id === row.id),
    refused: permanentlyRejected,
    outbox,
    send: (row) =>
      api.uploadSegment({
        segmentId: row.id,
        sessionId: row.session_id,
        seq: row.seq,
        startedAt: row.started_at,
        durationS: row.duration_s,
        uri: row.uri,
        peak: row.peak,
        speechMs: row.speech_ms,
        place: {
          lat: row.place_lat,
          lon: row.place_lon,
          accuracyM: row.place_accuracy_m,
          label: row.place_label,
          locality: row.place_locality,
          region: row.place_region,
          country: row.place_country,
        },
      }),
  });
}
