/**
 * What is on when, what overlaps, and where the gaps are.
 *
 * Arithmetic only: no phone, no server, no guessing beyond one stated guess.
 * People say when something starts and hardly ever how long it takes, so a
 * thing with no known length is taken as an hour, and is marked `guessed` so
 * every screen can say so.
 *
 * "Free" is never claimed. A gap means nothing is booked in the calendar and
 * the tasks we can see, which is all anyone could know.
 */

import type { PhoneEvent } from '@/../modules/phone-actions';
import { addDays, asSaid, instantOf, localDate } from '@/actions/when';
import type { ActionResponse, TaskResponse } from '@/api/types';

const MINUTE = 60_000;
export const GUESS_MIN = 60;
/** The part of a day people make plans in. Stretched when something is
 *  booked, or wanted, outside it. */
const OPENS = 8;
const CLOSES = 21;
/** A gap shorter than this is a walk between two rooms. */
const SHORTEST_GAP = 15;

export interface PlanEntry {
  key: string;
  title: string;
  start: number;
  end: number;
  kind: 'task' | 'reminder' | 'event';
  /** Nobody said how long it takes; an hour is a guess. */
  guessed: boolean;
  /** In the calendar, but marked as not taking up time. */
  free: boolean;
  task?: TaskResponse;
  /** Asked for in Live, with no task behind it. */
  action?: ActionResponse;
  inCalendar: boolean;
}

export interface Gap {
  start: number;
  end: number;
}

const same = (a: string, b: string) =>
  a.trim().toLocaleLowerCase() === b.trim().toLocaleLowerCase();
const minuteOf = (ms: number) => Math.floor(ms / MINUTE);

/** The end of something that starts at `start`, and whether that is a guess. */
export function endOf(start: number, minutes?: number | null) {
  return { end: start + (minutes ?? GUESS_MIN) * MINUTE, guessed: !minutes };
}

/** Whose it is matters: what somebody else promised is not on your day. */
export const takesYourTime = (task: TaskResponse) =>
  task.status === 'pending' && task.side !== 'theirs' && !task.needs_clarification;

export function planEntries({
  tasks,
  actions = [],
  events = [],
  links = {},
}: {
  tasks: TaskResponse[];
  /** Approved ones. Only those with no task behind them add anything. */
  actions?: ActionResponse[];
  events?: PhoneEvent[];
  /** Calendar event id to task id, for the ones this phone added. */
  links?: Record<string, string>;
}): PlanEntry[] {
  const mine: PlanEntry[] = [];
  for (const task of tasks) {
    if (!takesYourTime(task) || !task.due_date || !task.due_time) continue;
    const at = instantOf(task.due_date, task.due_time, task.tz);
    if (!at) continue;
    const start = at.getTime();
    mine.push({
      key: `task-${task.id}`, title: task.title, start, ...endOf(start, task.duration_min),
      kind: 'task', free: false, task, inCalendar: false,
    });
  }
  for (const action of actions) {
    const { date, time, tz } = action.payload;
    if (action.task_id || action.status !== 'executed' || !date || !time) continue;
    if (action.type !== 'reminder' && action.type !== 'calendar_event') continue;
    const at = instantOf(date, time, tz);
    if (!at) continue;
    const start = at.getTime();
    mine.push({
      key: `action-${action.id}`, title: action.title, start, ...endOf(start),
      kind: 'reminder', free: false, action, inCalendar: false,
    });
  }

  const rest: PlanEntry[] = [];
  for (const event of events) {
    if (event.allDay) continue;
    // The same thing twice: a task and the calendar entry made from it.
    const twin = mine.find(
      (e) =>
        !e.inCalendar &&
        minuteOf(e.start) === minuteOf(event.begin) &&
        (same(e.title, event.title) || (!!e.task && links[event.id] === e.task.id)),
    );
    const guess = event.ours && event.end - event.begin === GUESS_MIN * MINUTE;
    if (twin) {
      twin.inCalendar = true;
      twin.free = event.free;
      // A length set in the calendar app is one somebody chose.
      if (twin.guessed && !guess && event.end > event.begin) {
        twin.end = event.end;
        twin.guessed = false;
      }
      continue;
    }
    // Or one meeting in both the work and the home calendar.
    if (rest.some((e) => e.start === event.begin && e.end === event.end && same(e.title, event.title))) {
      continue;
    }
    rest.push({
      key: `event-${event.id}-${event.begin}`,
      title: event.title.trim() || 'Busy',
      start: event.begin,
      end: Math.max(event.end, event.begin),
      kind: 'event',
      guessed: guess,
      free: event.free,
      inCalendar: true,
    });
  }
  return [...mine, ...rest].sort((a, b) => a.start - b.start || a.end - b.end);
}

const overlap = (a: Gap, b: Gap) => a.start < b.end && b.start < a.end;

/** What `it` would be in the way of. One thing ending as another starts is
 *  not a clash. */
export function clashesWith(
  it: Gap & { key?: string; title?: string; taskId?: string | null; free?: boolean },
  entries: PlanEntry[],
): PlanEntry[] {
  if (it.free) return [];
  return entries.filter(
    (e) =>
      !e.free &&
      e.key !== it.key &&
      !(it.taskId && e.task?.id === it.taskId) &&
      // Already in the calendar, from before it was asked about.
      !(it.title && same(e.title, it.title) && minuteOf(e.start) === minuteOf(it.start)) &&
      overlap(it, e),
  );
}

/** The first thing waiting for a yes that lands on something already there. */
export function firstClash(
  actions: ActionResponse[],
  entries: PlanEntry[],
): { action: ActionResponse; other: PlanEntry } | null {
  for (const action of actions) {
    const { date, time, tz } = action.payload;
    if (action.type === 'message' || action.needs_clarification || !date || !time) continue;
    const at = instantOf(date, time, tz)?.getTime();
    if (at === undefined || at < Date.now()) continue;
    const [other] = clashesWith(
      { start: at, ...endOf(at), title: action.title, taskId: action.task_id }, entries,
    );
    if (other) return { action, other };
  }
  return null;
}

const dayStart = (date: string) => {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d).getTime();
};
const clockOn = (date: string, hour: number) => {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d, hour).getTime();
};
export const nextDay = (date: string, days = 1) => {
  const [y, m, d] = date.split('-').map(Number);
  return addDays(days, new Date(y, m - 1, d));
};

export function onDay(entries: PlanEntry[], date: string): PlanEntry[] {
  const day = { start: dayStart(date), end: dayStart(nextDay(date)) };
  return entries.filter((e) => overlap({ start: e.start, end: Math.max(e.end, e.start + 1) }, day));
}

/** Tasks for a day that nobody gave an hour. */
export const anyTime = (tasks: TaskResponse[], date: string) =>
  tasks.filter((t) => takesYourTime(t) && t.due_date === date && !t.due_time);

/** All-day events begin and end at midnight UTC, so they are read as dates. */
export function allDayOn(events: PhoneEvent[], date: string): PhoneEvent[] {
  const day = Date.parse(`${date}T00:00:00Z`);
  const seen = new Set<string>();
  return events.filter((e) => {
    if (!e.allDay || e.begin > day || e.end <= day || seen.has(e.title)) return false;
    seen.add(e.title);
    return true;
  });
}

/** Where nothing is booked that day, from now on. */
export function gapsOn(entries: PlanEntry[], date: string, now = Date.now()): Gap[] {
  const busy = onDay(entries, date).filter((e) => !e.free);
  const midnight = dayStart(nextDay(date));
  const from = Math.max(
    Math.min(clockOn(date, OPENS), ...busy.map((e) => Math.max(e.start, dayStart(date)))),
    roundUp(now, 5),
  );
  const to = Math.min(midnight, Math.max(clockOn(date, CLOSES), ...busy.map((e) => e.end)));
  const gaps: Gap[] = [];
  let at = from;
  for (const e of busy) {
    if (e.start - at >= SHORTEST_GAP * MINUTE) gaps.push({ start: at, end: Math.min(e.start, to) });
    at = Math.max(at, e.end);
  }
  if (to - at >= SHORTEST_GAP * MINUTE) gaps.push({ start: at, end: to });
  return gaps;
}

const roundUp = (ms: number, minutes: number) =>
  Math.ceil(ms / (minutes * MINUTE)) * minutes * MINUTE;

/**
 * Two other times something could go: the next gap that day, and the same
 * time on the next day it fits. Only ever offered, never chosen.
 */
export function otherTimes(
  wanted: Gap,
  entries: PlanEntry[],
  { now = Date.now(), days = 7, except }: { now?: number; days?: number; except?: string } = {},
): number[] {
  const length = wanted.end - wanted.start;
  const busy = entries.filter((e) => !e.free && e.key !== except);
  const fits = (start: number) =>
    start > now && !busy.some((e) => overlap({ start, end: start + length }, e));
  const from = new Date(wanted.start);
  const date = localDate(from);
  const found: number[] = [];

  const close = Math.max(clockOn(date, CLOSES), wanted.end);
  for (let t = roundUp(Math.max(wanted.start + 1, now + 1), 15); t + length <= close; t += 15 * MINUTE) {
    if (fits(t)) {
      found.push(t);
      break;
    }
  }
  for (let i = 1; i <= days && found.length < 2; i++) {
    const [y, m, d] = nextDay(date, i).split('-').map(Number);
    const t = new Date(y, m - 1, d, from.getHours(), from.getMinutes()).getTime();
    if (fits(t)) found.push(t);
  }
  return found;
}

const clock = (ms: number) => {
  const at = new Date(ms);
  return { hour: at.getHours(), minute: at.getMinutes() };
};

export const timeSaid = (ms: number) => asSaid(clock(ms));

/** "4:00 – 5:00 pm" */
export function spanSaid({ start, end }: Gap): string {
  const [from, to] = [timeSaid(start), timeSaid(end)];
  const half = to.slice(-3);
  return `${from.endsWith(half) ? from.slice(0, -3) : from} – ${to}`;
}

/** "1 h 30 min" */
export function lengthSaid(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = Math.round(minutes % 60);
  return [h ? `${h} h` : '', m ? `${m} min` : ''].filter(Boolean).join(' ') || '0 min';
}

/** "Tomorrow, 4:00 pm", or just the time when it is the day being talked about. */
export function whenSaid(ms: number, near: number, now = Date.now()): string {
  const day = localDate(new Date(ms));
  if (day === localDate(new Date(near))) return timeSaid(ms);
  const name =
    day === addDays(0, new Date(now))
      ? 'Today'
      : day === addDays(1, new Date(now))
        ? 'Tomorrow'
        : new Date(ms).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric' });
  return `${name}, ${timeSaid(ms)}`;
}
