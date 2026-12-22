/**
 * The design system: colour, type and space, in light and dark.
 *
 * ## The idea
 *
 * A warm paper base (cream by day, soft charcoal by night) and a family of
 * pastels, one per kind of thing in your life: people are pink, work is
 * lilac, decisions are butter, promises are mint, tasks are sky, and the
 * live recording is coral. Colour carries meaning, so a screen reads at a
 * glance, and no single brand colour has to do every job. Primary actions
 * are solid ink pills, the strongest contrast on either base.
 *
 * ## How light and dark work
 *
 * `colors`, `type` and `actColors` are *live* objects: `applyScheme`
 * rewrites them in place, and `themed(() => StyleSheet.create(...))`
 * rebuilds a screen's styles the next time they are read. The root layout
 * remounts the navigator when the scheme changes, so every screen redraws
 * from the new values without each one having to subscribe.
 */

export type Scheme = 'light' | 'dark';

const shared = {
  // The pastels are the same in both schemes: they are fills, and their
  // text is always `onPastel`, so they read on cream and on charcoal alike.
  coral: '#FF7A59',
  pink: '#FFB8D2',
  lilac: '#C9B8FF',
  mint: '#A8E6C3',
  butter: '#FFE08A',
  sky: '#A9D8FF',
  peach: '#FFD0B0',
  onPastel: '#1D1A16',
  record: '#FF5A3C',
};

const palettes = {
  light: {
    ...shared,
    bg: '#F6F1E8',
    surface: '#FFFFFF',
    surfaceAlt: '#EFE8DB',
    border: '#E7DFD0',
    text: '#1D1A16',
    textDim: '#6E675C',
    textFaint: '#A39B8E',
    ink: '#1D1A16',
    onInk: '#FBF7F0',
    accent: '#6C4DF6',
    accentDeep: '#4F33D1',
    accentSoft: '#E6DEFF',
    success: '#1F9D63',
    warning: '#C77A00',
    danger: '#D93A3A',
    dangerSoft: '#FDE4E1',
    recordSoft: '#FFE3DB',
    line: '#D9CFBE',
    tabBar: '#1D1A16',
    tabIcon: '#8E877C',
    tabIconActive: '#FBF7F0',
  },
  dark: {
    ...shared,
    bg: '#121110',
    surface: '#1C1A18',
    surfaceAlt: '#262320',
    border: '#302C27',
    text: '#F5EFE5',
    textDim: '#ABA395',
    textFaint: '#726B60',
    ink: '#F5EFE5',
    onInk: '#16140F',
    accent: '#B4A2FF',
    accentDeep: '#8F78FF',
    accentSoft: '#2B2540',
    success: '#5BD69A',
    warning: '#F2B035',
    danger: '#FF7B72',
    dangerSoft: '#3A1E1C',
    recordSoft: '#3A1D17',
    line: '#3A352E',
    tabBar: '#26231F',
    tabIcon: '#7E776B',
    tabIconActive: '#F5EFE5',
  },
};

export type Palette = typeof palettes.light;

let scheme: Scheme = 'dark';
let version = 0;

/** Live colours. Read them at render time, never copy them into a constant. */
export const colors: Palette = { ...palettes.dark };

/** A scheme's colours, without switching to it. For code that must
 *  depend on the scheme as a value (the root navigator's options). */
export function paletteFor(next: Scheme): Palette {
  return palettes[next];
}

export function currentScheme(): Scheme {
  return scheme;
}

export function themeVersion(): number {
  return version;
}

/** The families, by role. Android needs one family per weight. */
export const font = {
  display: 'BricolageGrotesque_700Bold',
  displayHeavy: 'BricolageGrotesque_800ExtraBold',
  displayMedium: 'BricolageGrotesque_600SemiBold',
  displayLight: 'BricolageGrotesque_300Light',
  serif: 'InstrumentSerif_400Regular',
  serifItalic: 'InstrumentSerif_400Regular_Italic',
  body: 'Inter_400Regular',
  bodyMedium: 'Inter_500Medium',
  bodySemi: 'Inter_600SemiBold',
  bodyBold: 'Inter_700Bold',
} as const;

function makeType() {
  return {
    hero: { fontFamily: font.displayHeavy, fontSize: 40, lineHeight: 44, color: colors.text, letterSpacing: -1 },
    title: { fontFamily: font.display, fontSize: 28, lineHeight: 32, color: colors.text, letterSpacing: -0.5 },
    heading: { fontFamily: font.displayMedium, fontSize: 19, lineHeight: 24, color: colors.text, letterSpacing: -0.2 },
    body: { fontFamily: font.body, fontSize: 15, color: colors.text, lineHeight: 22 },
    dim: { fontFamily: font.body, fontSize: 13, color: colors.textDim, lineHeight: 19 },
    tiny: { fontFamily: font.bodyMedium, fontSize: 11.5, color: colors.textFaint, lineHeight: 15 },
    label: {
      fontFamily: font.bodySemi,
      fontSize: 11.5,
      color: colors.textDim,
      letterSpacing: 1.2,
      textTransform: 'uppercase' as const,
    },
    serif: { fontFamily: font.serif, fontSize: 30, lineHeight: 34, color: colors.text },
    mono: { fontSize: 13, color: colors.textDim, fontFamily: 'monospace' as const },
  };
}

export const type = makeType();

function makeActColors(): Record<string, string> {
  return {
    commitment: colors.mint,
    assignment: colors.sky,
    requirement: colors.butter,
    decision: colors.lilac,
    suggestion: colors.textDim,
    question: colors.textDim,
    discussion: colors.textFaint,
  };
}

/** One colour per speech act, so the distinction is visible at a glance. */
export const actColors: Record<string, string> = makeActColors();

/**
 * One colour per place on the day ring. Assigned by time spent, so the
 * place you were at most is always the first colour.
 */
export const placePalette = [
  '#FF9F7A',
  '#7FD1A8',
  '#F5C451',
  '#B4A2FF',
  '#7CC4F5',
  '#F59AC0',
] as const;

/** Recorded, but we were never told where. Never a palette colour. */
export const placeUnknown = '#8A8275';

/** Switch every live token to `next`. The caller remounts the UI. */
export function applyScheme(next: Scheme): void {
  scheme = next;
  Object.assign(colors, palettes[next]);
  Object.assign(type, makeType());
  Object.assign(actColors, makeActColors());
  version += 1;
}

/**
 * Styles that follow the theme: `themed(() => StyleSheet.create({...}))`.
 * The factory runs again the first time styles are read after a switch.
 */
export function themed<T extends object>(factory: () => T): T {
  let built: T | null = null;
  let at = -1;
  const current = () => {
    if (built === null || at !== version) {
      built = factory();
      at = version;
    }
    return built;
  };
  return new Proxy({} as T, {
    get: (_t, key) => (current() as Record<PropertyKey, unknown>)[key],
    has: (_t, key) => key in current(),
    ownKeys: () => Reflect.ownKeys(current()),
    getOwnPropertyDescriptor: (_t, key) => ({
      value: (current() as Record<PropertyKey, unknown>)[key],
      enumerable: true,
      configurable: true,
    }),
  });
}

/** `alpha('#RRGGBB', 0.2)` -> '#RRGGBB33'. */
export function alpha(hex: string, opacity: number): string {
  const a = Math.round(Math.min(1, Math.max(0, opacity)) * 255)
    .toString(16)
    .padStart(2, '0');
  return `${hex.slice(0, 7)}${a}`;
}

export const space = {
  xs: 4,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 24,
  xxl: 32,
} as const;

export const radius = { sm: 10, md: 14, lg: 22, xl: 28, pill: 999 } as const;

export function formatDate(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString('en-IN', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  });
}

export function formatTime(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('en-IN', {
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** A YYYY-MM-DD day, said the way a person would: "today", "tomorrow",
 *  "Sat, 19 Dec". Read as a local date; `new Date(iso)` would read UTC. */
export function formatDay(date: string): string {
  const [y, m, d] = date.split('-').map(Number);
  if (![y, m, d].every(Number.isInteger)) return date;
  const now = new Date();
  const away = Math.round(
    (new Date(y, m - 1, d).getTime() -
      new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()) /
      86_400_000,
  );
  if (away === 0) return 'today';
  if (away === 1) return 'tomorrow';
  if (away === -1) return 'yesterday';
  return new Date(y, m - 1, d).toLocaleDateString('en-IN', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  });
}

/** "tomorrow, 2:00 pm". The hour is left out while it is still in doubt. */
export function formatDue(date: string, time?: string | null): string {
  const [h, min] = (time ?? '').split(':').map(Number);
  if (!time || !Number.isInteger(h) || !Number.isInteger(min)) return formatDay(date);
  const clock = `${h % 12 || 12}:${String(min).padStart(2, '0')} ${h < 12 ? 'am' : 'pm'}`;
  return `${formatDay(date)}, ${clock}`;
}

/** When something happened: "yesterday, 08:30 pm". */
export function formatWhen(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  const day = formatDay(`${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`);
  return `${day[0].toUpperCase()}${day.slice(1)}, ${formatTime(iso)}`;
}

const LANGUAGES: Record<string, string> = { hi: 'Hindi', en: 'English', ur: 'Urdu' };
export const languageName = (code: string): string => LANGUAGES[code] ?? code;

export function formatDuration(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  if (total >= 3600) {
    // "160:30" reads as a clock time; a long recording reads in hours.
    const h = Math.floor(total / 3600);
    const min = Math.floor((total % 3600) / 60);
    return min ? `${h} h ${min} min` : `${h} h`;
  }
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
