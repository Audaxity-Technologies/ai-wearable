/**
 * The arithmetic behind the profile page: which square a day is, how dark it
 * is, and how a total is said. No React in here, so it can be tested alone.
 */

import type { Standing, StandingDay } from '../api/types';

const DAY_MS = 86_400_000;

/** Days are added in UTC: a local clock change would make one 23 hours. */
export function addDays(date: string, n: number): string {
  return new Date(Date.parse(`${date}T00:00:00Z`) + n * DAY_MS).toISOString().slice(0, 10);
}

export function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY_MS);
}

export const total = (day?: StandingDay): number =>
  day ? day.talks + day.done + day.approved + day.asked : 0;

/** 0 is empty, 4 the darkest. */
export function level(count: number): 0 | 1 | 2 | 3 | 4 {
  if (count <= 0) return 0;
  if (count === 1) return 1;
  if (count <= 3) return 2;
  if (count <= 6) return 3;
  return 4;
}

export interface Week {
  /** Monday to Sunday; null for a day that has not come yet. */
  days: ({ date: string; level: number } | null)[];
  /** "Dec", on the first week of a month that has room for its name. */
  month: string | null;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** The last `count` weeks, oldest first. */
export function weeksOf(
  standing: Pick<Standing, 'grid_from' | 'today' | 'days'>,
  count: number,
): Week[] {
  const byDate = new Map(standing.days.map((day) => [day.date, day]));
  const all = Math.floor(daysBetween(standing.grid_from, standing.today) / 7) + 1;
  const first = Math.max(0, all - count);
  const weeks: Week[] = [];
  let named = -3;
  for (let w = first; w < all; w += 1) {
    const monday = addDays(standing.grid_from, w * 7);
    const days = Array.from({ length: 7 }, (_, d) => {
      const date = addDays(monday, d);
      return date > standing.today ? null : { date, level: level(total(byDate.get(date))) };
    });
    // A month is named on the week its first day falls in. The first week
    // drawn is named too, unless the next month starts right beside it.
    const starts = days.find((day) => day?.date.endsWith('-01'));
    const at = weeks.length;
    const alone = at === 0 && addDays(monday, 20).slice(0, 7) === monday.slice(0, 7);
    const named_by = starts?.date ?? (alone ? monday : null);
    let month: string | null = null;
    if (named_by && at - named >= 3) {
      month = MONTHS[Number(named_by.slice(5, 7)) - 1];
      named = at;
    }
    weeks.push({ days, month });
  }
  return weeks;
}

const plural = (n: number, one: string, many = `${one}s`): string =>
  `${n.toLocaleString('en-IN')} ${n === 1 ? one : many}`;

/** "12 hours", "43 minutes". */
export function spoken(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  return minutes >= 60 ? plural(Math.floor(minutes / 60), 'hour') : plural(Math.max(1, minutes), 'minute');
}

/** What a day held, for the line under the grid. */
export function dayLine(day?: StandingDay): string {
  if (!day || total(day) === 0) return 'Nothing here';
  return [
    day.talks ? plural(day.talks, 'talk') : null,
    day.done ? `${day.done} done` : null,
    day.approved ? `${day.approved} approved` : null,
    day.asked ? plural(day.asked, 'question') : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

const KNOWN_AS: Record<NonNullable<Standing['talks_mostly']>, string> = {
  morning: 'Morning talker',
  afternoon: 'Afternoon talker',
  evening: 'Evening talker',
  night: 'Night owl',
};

/** "Evening talker, here since Dec 2026". */
export function knownAs({ talks_mostly, since }: Pick<Standing, 'talks_mostly' | 'since'>): string {
  const month = new Date(`${since}T00:00:00Z`).toLocaleDateString('en-IN', {
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });
  return talks_mostly ? `${KNOWN_AS[talks_mostly]}, here since ${month}` : `Here since ${month}`;
}

/** The card in words, for a phone or browser that cannot send the picture. */
export function asWords(standing: Standing): string {
  return [
    `${standing.display_name} on Audaxity`,
    `${spoken(standing.talk_s)} of talks remembered`,
    `${plural(standing.talks, 'talk')}, ${standing.done} done, ${plural(standing.active_days, 'day')} active`,
  ].join('\n');
}
