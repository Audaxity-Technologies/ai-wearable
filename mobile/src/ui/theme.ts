/** Design tokens. Dark-first: this is an app you glance at, often one-handed. */

export const colors = {
  bg: '#0B0D12',
  surface: '#151922',
  surfaceAlt: '#1D222D',
  border: '#272D3A',
  text: '#E9ECF2',
  textDim: '#9BA3B4',
  textFaint: '#6B7383',

  /**
   * Taken from the logo rather than chosen beside it.
   *
   * The mark is built from #205FC3, #5A92FB and #C6D4FB, and the UI was
   * using #4C8DFF - close enough to look like a mistake rather than a
   * decision when the two sat together.
   */
  accent: '#5A92FB',
  /** The deep blue of the mark's right stroke. For pressed and filled. */
  accentDeep: '#205FC3',
  /** The pale blue of the waveform. For tints and selected rows. */
  accentSoft: '#C6D4FB',
  record: '#FF4D4F',
  success: '#34C77B',
  warning: '#F2B035',
  danger: '#FF6B6B',
} as const;

/** One colour per speech act, so the distinction is visible at a glance. */
export const actColors: Record<string, string> = {
  commitment: colors.success,
  assignment: colors.accent,
  requirement: colors.warning,
  decision: '#A78BFA',
  suggestion: colors.textDim,
  question: colors.textDim,
  discussion: colors.textFaint,
};

/**
 * One colour per place on the day ring.
 *
 * Assigned by how long the day was spent somewhere, not by name, so the
 * place you were at most is always the first colour and a day reads the
 * same way twice. Six is deliberate: beyond that they stop being
 * distinguishable at the width of a tick mark, and a seventh place in one
 * day shares with the first rather than introducing a hue nobody can name.
 *
 * Chosen to stay apart on the dark background AND to differ in lightness as
 * well as hue, so the ring is still readable without colour vision.
 */
export const placePalette = [
  '#5A92FB',
  '#34C77B',
  '#F2B035',
  '#A78BFA',
  '#38BDF8',
  '#FB7185',
] as const;

/** Recorded, but we were never told where. Never a palette colour: an
 *  absence of data must not look like a place. */
export const placeUnknown = '#5A6478';

export const space = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
} as const;

export const radius = { sm: 8, md: 12, lg: 16, pill: 999 } as const;

export const type = {
  title: { fontSize: 26, fontWeight: '700' as const, color: colors.text },
  heading: { fontSize: 18, fontWeight: '600' as const, color: colors.text },
  body: { fontSize: 15, color: colors.text, lineHeight: 21 },
  dim: { fontSize: 13, color: colors.textDim, lineHeight: 18 },
  tiny: { fontSize: 11, color: colors.textFaint },
  mono: { fontSize: 13, color: colors.textDim, fontFamily: 'monospace' as const },
};

export function formatDate(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  });
}

export function formatTime(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString(undefined, {
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

/** Human label for a pipeline status, phrased as progress not jargon. */
export function statusLabel(status: string): string {
  switch (status) {
    case 'open':
      return 'Recording';
    case 'queued':
    case 'transcribing':
      return 'Transcribing…';
    case 'transcribed':
    case 'analyzing':
      return 'Understanding…';
    case 'analyzed':
    case 'memory_written':
    case 'actions_proposed':
      return 'Finishing…';
    case 'analyzed_degraded':
      return 'Partly processed';
    case 'ready':
      return 'Ready';
    case 'failed':
      return 'Failed';
    default:
      return status;
  }
}
