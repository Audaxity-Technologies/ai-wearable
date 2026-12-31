/**
 * Has this line been heard? Judged from loudness alone, on the phone.
 *
 * People should not have to press Stop, or guess how long is enough. A line
 * counts as heard once there has been enough speech in enough time, and the
 * speaker has paused. The server still has the last word on the sound itself.
 */

/** Three lines of six seconds are past the server's fifteen. */
export const LINE_SECONDS = 6;
/** Of which somebody must really have been talking. */
export const SPEECH_SECONDS = 3.2;
/** A breath this long after enough was said ends the line. */
const PAUSE_SECONDS = 0.7;
/** In a room too loud to hear the pause, it ends anyway. */
const NO_PAUSE_SECONDS = 3;
/** Nothing heard for this long: say so, then give up. */
const HINT_AFTER = 5;
const GIVE_UP_AFTER = 16;
const QUIETEST = -70;

export interface Ear {
  /** Seconds since the line began. */
  elapsed: number;
  speech: number;
  silence: number;
  /** The quietest it has been lately, in dB: what the room sounds like. */
  floor: number;
  /** When there was first enough. */
  fullAt: number | null;
}

export type Heard = 'listening' | 'too-quiet' | 'done' | 'nothing';

export function newEar(): Ear {
  return { elapsed: 0, speech: 0, silence: 0, floor: -40, fullAt: null };
}

/** Metering is dBFS (-160..0). Speech near a phone sits around -35..-8. */
export function isSpeech(db: number, floor: number): boolean {
  return db > Math.min(-22, Math.max(-46, floor + 10));
}

/** One reading. There is always one while a microphone really records, so
 *  none at all is silence: the microphone is dead or never started. */
export function hear(ear: Ear, db: number | undefined, seconds: number): Heard {
  ear.elapsed += seconds;
  // Silence is -160. No room is really quieter than this.
  const level = Math.max(QUIETEST, db ?? QUIETEST);
  ear.floor = level < ear.floor ? level : ear.floor + 0.8 * seconds;
  if (isSpeech(level, ear.floor)) {
    ear.speech += seconds;
    ear.silence = 0;
  } else {
    ear.silence += seconds;
  }

  if (ear.fullAt === null && howFull(ear) >= 1) ear.fullAt = ear.elapsed;
  if (ear.fullAt !== null) {
    if (ear.silence >= PAUSE_SECONDS) return 'done';
    if (ear.elapsed - ear.fullAt >= NO_PAUSE_SECONDS) return 'done';
    return 'listening';
  }
  if (ear.elapsed >= GIVE_UP_AFTER) return 'nothing';
  return ear.silence >= HINT_AFTER ? 'too-quiet' : 'listening';
}

/** 0..1, and never backwards. */
export function howFull(ear: Ear): number {
  return Math.min(1, ear.elapsed / LINE_SECONDS, ear.speech / SPEECH_SECONDS);
}

/** Which recording the server could not use, from its own words. */
export function badLine(message: string, lines: number): number | null {
  const found = /^Recording (\d+):/.exec(message);
  const index = found ? Number(found[1]) - 1 : -1;
  return index >= 0 && index < lines ? index : null;
}

export function plainReason(message: string): string {
  return message.replace(/^Recording \d+:\s*/, '');
}
