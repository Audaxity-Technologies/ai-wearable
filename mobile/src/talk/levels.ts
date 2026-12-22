/**
 * What a voice sounds like right now, for drawing only.
 *
 * Each is [loudness, low, mid, high], all 0..1. The object is mutated in
 * place ~12 times a second (by the native module's `onLevel`, or by the
 * browser's analyser) and read once a frame by the orb, so it never passes
 * through React state.
 */
export interface Levels {
  mic: [number, number, number, number];
  voice: [number, number, number, number];
}

export function newLevels(): Levels {
  return { mic: [0, 0, 0, 0], voice: [0, 0, 0, 0] };
}

export function quiet(levels: Levels): void {
  levels.mic.fill(0);
  levels.voice.fill(0);
}
