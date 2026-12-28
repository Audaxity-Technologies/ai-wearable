/**
 * Sending what was recorded: one sender for the whole app.
 *
 * The lock screen and Home both run a recorder, and each used to send the
 * queue by itself. Opening the lock had both at it at once: one sent a
 * segment and deleted its file while the other was still trying, and the
 * loser marked it "failed". That row could never succeed (its file was
 * gone), it blocked everything queued behind it, and the recording was never
 * closed, so 13 minutes of talk arrived in full and got no summary.
 */

import type { OutboxSegment } from './outbox';

let running: Promise<void> | null = null;
let queued: Promise<void> | null = null;

/**
 * Run `work` alone. Asked for during a run, it runs once more afterwards:
 * the run under way may have started before the last segment was saved.
 */
export function oneAtATime(work: () => Promise<void>): Promise<void> {
  if (!running) {
    running = work().finally(() => { running = null; });
    return running;
  }
  if (!queued) {
    queued = running.catch(() => undefined).then(() => {
      queued = null;
      return oneAtATime(work);
    });
  }
  return queued;
}

export interface Drain {
  rows: OutboxSegment[];
  send: (row: OutboxSegment) => Promise<unknown>;
  /** Whether the audio file is still on the phone. */
  onPhone: (uri: string) => boolean;
  /** Whether the server already holds this segment. Throws if unknown. */
  onServer: (row: OutboxSegment) => Promise<boolean>;
  /** The server refused it on its merits and always will. */
  refused: (error: unknown) => boolean;
  outbox: {
    markUploaded: (id: string) => Promise<void>;
    markFailed: (id: string, error: string) => Promise<void>;
    markRejected: (id: string, error: string) => Promise<void>;
    markLost: (id: string) => Promise<void>;
    deleteRecording: (uri: string) => Promise<void>;
  };
}

export async function drain({ rows, send, onPhone, onServer, refused, outbox }: Drain): Promise<void> {
  for (const row of rows) {
    if (!onPhone(row.uri)) {
      // Nothing left to send. Files are deleted once sent, so the server
      // almost certainly has it; ask, and never hold up the rest for it.
      try {
        if (await onServer(row)) await outbox.markUploaded(row.id);
        else await outbox.markLost(row.id);
      } catch {
        // Offline or locked: ask again on the next pass.
      }
      continue;
    }
    try {
      await send(row);
      await outbox.markUploaded(row.id);
      await outbox.deleteRecording(row.uri);
    } catch (error) {
      const why = error instanceof Error ? error.message : String(error);
      if (refused(error)) {
        await outbox.markRejected(row.id, why);
      } else {
        await outbox.markFailed(row.id, why);
        break; // Offline: do not make one doomed request per file.
      }
    }
  }
}
