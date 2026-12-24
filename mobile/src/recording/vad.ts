/**
 * Deciding what is worth uploading.
 *
 * ## Why this is the highest-value code in the app
 *
 * Speech-to-text is about **94% of the running cost** — roughly $2.40 per
 * user per month at two hours a day, against $0.15 for every LLM call in the
 * product combined. Ambient wear is mostly not speech: walking, typing,
 * sitting, listening. Uploading all of it means paying Groq to transcribe
 * silence.
 *
 * It is also what makes a full-day test possible at all. Groq's free tier
 * allows **28,800 audio-seconds a day — eight hours**. Sixteen waking hours
 * of continuous capture is twice that. Dropping the silence brings a real
 * day back under the cap.
 *
 * ## What this is NOT
 *
 * It is an **energy gate**, not speech detection. It reads the recorder's
 * metering level and asks "is there sound loud enough to be a conversation
 * nearby". A television passes. A loud fan may pass. A whisper across the
 * room does not.
 *
 * That is named carefully because the honest claim matters downstream: the
 * capture receipt distinguishes *missed* audio from *silent* audio, and if
 * this module quietly reclassified "the gate said no" as "nothing was said",
 * the coverage figure on that screen would start lying — and not lying is
 * that screen's entire job. So a skipped segment is reported as **skipped**,
 * never as silent.
 *
 * A real VAD model (Silero is about 1MB) would be more accurate and is the
 * obvious upgrade. The gate is here first because it needs no download, no
 * native module and no permission, and because most of the saving comes from
 * the easy case: long stretches with nobody talking at all.
 *
 * ## The ten-second trap
 *
 * Groq bills a **minimum of ten seconds per request**. Naive gating chops
 * speech into many short clips and *increases* the bill while uploading less
 * audio. So `MIN_SPEECH_SECONDS` is 10: a segment is uploaded only when it
 * holds at least that much sound, and otherwise discarded whole. Segments are
 * never split at a pause.
 */

/**
 * Metering is in dBFS: 0 is clipping, -160 is digital silence. A quiet room
 * sits around -50 to -60, ordinary speech nearby around -30 to -20.
 *
 * -35, raised from -45 after the first real day of wear.
 *
 * The original reasoning was that letting a quiet segment through costs a
 * few cents while dropping a real commitment costs the product's promise,
 * so err towards keeping audio. The first morning showed the cost is not a
 * few cents: of eight segments, six were near-silence, and Whisper does not
 * return nothing for near-silence - it INVENTS. Those six came back as
 * ". Thank you.", "I'm going to go to the next video.", a line of
 * Portuguese, and - worst - "Oh, I'm going to interview you tomorrow.",
 * a fabricated commitment that echoed a real Hindi sentence nearby.
 *
 * So the asymmetry is the other way round from what it looked like. A
 * dropped quiet segment loses audio that was probably silence. A kept quiet
 * segment can manufacture a commitment the user never made, and put it in
 * their task list. Silence is not neutral here; it is actively dangerous.
 *
 * -35 is roughly conversational speech at arm's length. Speech across a
 * room may now be dropped. That is the trade being made deliberately, and
 * the skip counter on the home screen is what makes it visible rather than
 * silent.
 */
export const SPEECH_DB = -35;

/**
 * Seconds of sound a segment needs before it is worth uploading. Equal to
 * Groq's minimum billing unit, so a segment that costs a full request always
 * contains at least a request's worth of audio.
 */
// Lowered from 10 with the server's gate (gate.py): distant speech, such as
// a lecture, rarely reads loud for long.
export const MIN_SPEECH_SECONDS = 3;

/**
 * Sustained quiet after which the conversation is treated as over.
 *
 * This also fixes a real defect: `session_idle_timeout_s` has existed in the
 * backend config since phase 1 and is **used nowhere**, so a session only
 * ever closed when the user tapped stop. A day of wear would have produced
 * ONE session with a sixteen-hour transcript, which would exceed both the
 * model's context and the free tier's tokens-per-minute — the analysis would
 * simply fail, and a day of recording would yield nothing.
 *
 * Three minutes: long enough to survive a pause for thought or a lift, short
 * enough that a day becomes conversation-sized sessions.
 */
export const IDLE_CLOSE_SECONDS = 180;

export type Activity = 'speech' | 'quiet' | 'unknown';

/**
 * Classify one metering sample.
 *
 * `undefined` means the platform gave us no level — which must count as
 * `unknown` and be treated as speech by the caller. Failing open is the only
 * safe direction: a gate that drops audio when it cannot measure would lose
 * recordings silently on any device whose metering is unavailable.
 */
export function classify(metering: number | undefined | null): Activity {
  if (metering === undefined || metering === null || Number.isNaN(metering)) {
    return 'unknown';
  }
  return metering >= SPEECH_DB ? 'speech' : 'quiet';
}

/**
 * Accumulates one segment's worth of samples.
 *
 * Deliberately a small class with no timers of its own: the recorder already
 * ticks, and a second clock would drift against it.
 *
 * Every count is in REAL seconds, not samples. Android throttles JavaScript
 * timers once the app is backgrounded - which is precisely when this product
 * is supposed to be working - so a tick can stand for many seconds of wall
 * clock. Counting samples would make a sixteen-hour day look like twenty
 * minutes to the idle close, and the conversation would never end.
 */
export class SegmentActivity {
  /** Seconds that held sound, or that we could not measure. */
  speechSeconds = 0;
  /** Seconds of measured quiet. */
  quietSeconds = 0;
  /** Consecutive quiet seconds, reset by any sound. */
  quietRunSeconds = 0;
  /** True once metering has failed, so the caller can stop trusting the gate. */
  meteringUnavailable = false;

  /**
   * Record one sample standing for `seconds` of real time.
   *
   * `seconds` is how long has passed since the previous sample, which is 1
   * when timers are running freely and more when the OS has throttled them.
   * The sample is assumed to represent that whole span - the best available
   * guess, since no audio level was measured for the seconds that were
   * skipped. It errs towards keeping audio: a loud sample extends the
   * segment's speech total, so throttling makes the gate more permissive
   * rather than less.
   */
  observe(metering: number | undefined | null, seconds = 1): Activity {
    const span = Math.max(1, Math.round(seconds));
    const activity = classify(metering);
    if (activity === 'speech') {
      this.speechSeconds += span;
      this.quietRunSeconds = 0;
    } else if (activity === 'quiet') {
      this.quietSeconds += span;
      this.quietRunSeconds += span;
    } else {
      // Unmeasurable: count it as sound and remember that the gate is blind,
      // so nothing is discarded on a device that cannot meter.
      this.meteringUnavailable = true;
      this.speechSeconds += span;
      this.quietRunSeconds = 0;
    }
    return activity;
  }

  get totalSeconds(): number {
    return this.speechSeconds + this.quietSeconds;
  }

  /**
   * Whether this segment is worth a request.
   *
   * Never discards when metering was unavailable, and never discards a
   * segment we could not measure at all — both are the fail-open case.
   */
  get worthUploading(): boolean {
    if (this.meteringUnavailable) return true;
    if (this.totalSeconds === 0) return true;
    return this.speechSeconds >= MIN_SPEECH_SECONDS;
  }

  /** Sustained quiet suggesting the conversation has ended. */
  get conversationOver(): boolean {
    return this.quietRunSeconds >= IDLE_CLOSE_SECONDS;
  }

  reset(): void {
    this.speechSeconds = 0;
    this.quietSeconds = 0;
    // `quietRunSeconds` deliberately survives a segment boundary: silence
    // does not restart because a 45-second segment happened to end, and the
    // idle close must be able to span several segments.
    this.meteringUnavailable = false;
  }
}

/** For the UI and the logs. Says *skipped*, never *silent*. */
export function describeSkip(activity: SegmentActivity): string {
  return (
    `skipped ${activity.totalSeconds}s with ` +
    `${activity.speechSeconds}s of sound (needs ${MIN_SPEECH_SECONDS}s)`
  );
}
