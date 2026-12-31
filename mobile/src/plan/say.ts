/**
 * "Am I free Thursday at 4?", answered in words.
 *
 * The server only works out which day and hour were asked about. The answer
 * is made here, because the calendar is here and stays here.
 *
 * Said aloud, the answer goes through the server to become a voice. So
 * `names: false` leaves out what is in the calendar and says only when:
 * "something in your calendar, 4:00 – 4:30 pm". Tasks are on the server
 * already and keep their names.
 *
 * It says what is booked and never "you are free", which nobody can know.
 */

import { addDays, instantOf, localDate } from '@/actions/when';
import type { TaskResponse } from '@/api/types';
import type { PhoneEvent } from '@/../modules/phone-actions';
import {
  allDayOn,
  anyTime,
  clashesWith,
  endOf,
  gapsOn,
  nextDay,
  onDay,
  otherTimes,
  spanSaid,
  timeSaid,
  type Gap,
  type PlanEntry,
} from './plan';

export type PlanLanguage = 'english' | 'hinglish' | 'hindi';

export interface PlanAsk {
  /** YYYY-MM-DD */
  date: string;
  days: number;
  /** HH:MM, or null for the whole day. */
  time: string | null;
  minutes: number | null;
  language?: PlanLanguage;
}

export interface PlanFacts {
  entries: PlanEntry[];
  tasks?: TaskResponse[];
  events?: PhoneEvent[];
  calendarOn: boolean;
}

export interface PlanSaid {
  text: string;
  /** What is in the way, named. Null when nothing is. */
  overlaps: string | null;
  /** Other times with nothing booked, when something is in the way. */
  other: string | null;
}

const MINUTE = 60_000;
/** A stretch this long is a part of the day, not an appointment. */
const STRETCH = 120;
const MOST_NAMED = 4;

interface Words {
  today: string;
  tomorrow: string;
  locale: string;
  at: (day: string, time: string) => string;
  during: (day: string, span: string) => string;
  nothing: (when: string) => string;
  have: (day: string, things: string) => string;
  gaps: (spans: string) => string;
  dayGaps: (day: string, spans: string) => string;
  noGap: string;
  dayFull: (day: string) => string;
  dayEmpty: (day: string) => string;
  others: (times: string) => string;
  or: string;
  passed: string;
  noHour: (things: string) => string;
  inCalendar: string;
  allDay: (things: string) => string;
  noNamesAllDay: string;
  tasksOnly: string;
}

const EN: Words = {
  today: 'today',
  tomorrow: 'tomorrow',
  locale: 'en-IN',
  at: (day, time) => `${day} at ${time}`,
  during: (day, span) => `${day}, ${span}`,
  nothing: (when) => `Nothing is booked ${when}.`,
  have: (day, things) => `${day} you have ${things}.`,
  gaps: (spans) => `Nothing is booked ${spans}.`,
  dayGaps: (day, spans) => `${day}: nothing booked ${spans}.`,
  noGap: 'There is no gap left.',
  dayFull: (day) => `${day}: no gap.`,
  dayEmpty: (day) => `${day}: nothing booked.`,
  others: (times) => `Nothing is booked at ${times}.`,
  or: 'or',
  passed: 'That time has already passed.',
  noHour: (things) => `Also for that day, with no time set: ${things}.`,
  inCalendar: 'something in your calendar',
  allDay: (things) => `All day in your calendar: ${things}.`,
  noNamesAllDay: 'There is also something marked all day in your calendar.',
  tasksOnly: 'This is from your tasks only. Your calendar is not connected.',
};

const HINGLISH: Words = {
  today: 'aaj',
  tomorrow: 'kal',
  locale: 'en-IN',
  at: (day, time) => `${day} ${time} par`,
  during: (day, span) => `${day}, ${span}`,
  nothing: (when) => `${when} kuch booked nahi hai.`,
  have: (day, things) => `${day} aapka ${things} hai.`,
  gaps: (spans) => `${spans} kuch booked nahi hai.`,
  dayGaps: (day, spans) => `${day}: ${spans} kuch booked nahi.`,
  noGap: 'Uske baad koi gap nahi bacha.',
  dayFull: (day) => `${day}: koi gap nahi.`,
  dayEmpty: (day) => `${day}: kuch booked nahi.`,
  others: (times) => `${times} par kuch booked nahi hai.`,
  or: 'ya',
  passed: 'Wo time nikal chuka hai.',
  noHour: (things) => `Us din ye bhi hai, bina time ke: ${things}.`,
  inCalendar: 'calendar mein kuch',
  allDay: (things) => `Calendar mein poore din: ${things}.`,
  noNamesAllDay: 'Calendar mein poore din ka bhi kuch likha hai.',
  tasksOnly: 'Ye sirf aapke tasks se hai. Calendar connected nahi hai.',
};

const HINDI: Words = {
  today: 'आज',
  tomorrow: 'कल',
  locale: 'hi-IN',
  at: (day, time) => `${day} ${time} पर`,
  during: (day, span) => `${day}, ${span}`,
  nothing: (when) => `${when} कुछ बुक नहीं है।`,
  have: (day, things) => `${day} आपका ${things} है।`,
  gaps: (spans) => `${spans} कुछ बुक नहीं है।`,
  dayGaps: (day, spans) => `${day}: ${spans} कुछ बुक नहीं।`,
  noGap: 'उसके बाद कोई खाली समय नहीं बचा।',
  dayFull: (day) => `${day}: कोई खाली समय नहीं।`,
  dayEmpty: (day) => `${day}: कुछ बुक नहीं।`,
  others: (times) => `${times} पर कुछ बुक नहीं है।`,
  or: 'या',
  passed: 'वह समय निकल चुका है।',
  noHour: (things) => `उस दिन यह भी है, बिना समय के: ${things}।`,
  inCalendar: 'कैलेंडर में कुछ',
  allDay: (things) => `कैलेंडर में पूरे दिन: ${things}।`,
  noNamesAllDay: 'कैलेंडर में पूरे दिन का भी कुछ लिखा है।',
  tasksOnly: 'यह सिर्फ़ आपके कामों से है। कैलेंडर जुड़ा नहीं है।',
};

const WORDS: Record<PlanLanguage, Words> = { english: EN, hinglish: HINGLISH, hindi: HINDI };

const upper = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const dateOf = (date: string) => {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d);
};

function dayNamed(date: string, w: Words, now: number): string {
  if (date === addDays(0, new Date(now))) return w.today;
  if (date === addDays(1, new Date(now))) return w.tomorrow;
  return dateOf(date).toLocaleDateString(w.locale, { weekday: 'long', day: 'numeric', month: 'long' });
}

export function planAnswer(
  ask: PlanAsk,
  { entries, tasks = [], events = [], calendarOn }: PlanFacts,
  { names = true, now = Date.now(), title }: { names?: boolean; now?: number; title?: string } = {},
): PlanSaid {
  const w = WORDS[ask.language ?? 'english'] ?? EN;
  const named = (e: PlanEntry) => (names || e.kind !== 'event' ? e.title : w.inCalendar);
  const spanned = (e: PlanEntry) => `${named(e)}, ${e.guessed ? timeSaid(e.start) : spanSaid(e)}`;
  const list = (rows: PlanEntry[]) =>
    rows.slice(0, MOST_NAMED).map(spanned).join('; ') +
    (rows.length > MOST_NAMED ? ` +${rows.length - MOST_NAMED}` : '');
  const spans = (gaps: Gap[]) => gaps.map(spanSaid).join(', ');
  const tail = calendarOn ? [] : [w.tasksOnly];
  const done = (lines: string[], overlaps: string | null = null, other: string | null = null) => ({
    text: [...lines, ...tail].join(' '), overlaps, other,
  });

  const days = Array.from({ length: Math.min(Math.max(ask.days, 1), 14) }, (_, i) => nextDay(ask.date, i));

  /** The asked-for stretch on one day, or null for the whole of it. */
  const wantedOn = (date: string) => {
    const at = ask.time ? instantOf(date, ask.time) : null;
    return at ? { start: at.getTime(), ...endOf(at.getTime(), ask.minutes) } : null;
  };
  /** What is left of the gaps once cut to that stretch. */
  const gapsIn = (date: string, within: Gap | null) => {
    const long = ask.minutes && !ask.time ? ask.minutes * MINUTE : 0;
    return gapsOn(entries, date, now)
      .map((g) => (within ? { start: Math.max(g.start, within.start), end: Math.min(g.end, within.end) } : g))
      .filter((g) => g.end - g.start >= Math.max(long, 15 * MINUTE));
  };

  if (days.length > 1) {
    const lines = days.map((date) => {
      const day = upper(dayNamed(date, w, now));
      const wanted = wantedOn(date);
      const busy = wanted ? clashesWith(wanted, entries) : onDay(entries, date).filter((e) => !e.free);
      if (busy.length === 0 && !(wanted && wanted.end <= now)) return w.dayEmpty(day);
      const gaps = gapsIn(date, wanted);
      return gaps.length > 0 ? w.dayGaps(day, spans(gaps)) : w.dayFull(day);
    });
    return { text: [...lines, ...tail].join('\n'), overlaps: null, other: null };
  }

  const [date] = days;
  const day = dayNamed(date, w, now);
  const wanted = wantedOn(date);

  if (wanted) {
    if ((ask.minutes ? wanted.end : wanted.start) <= now) return done([w.passed]);
    const clashes = clashesWith({ ...wanted, title }, entries);
    const when = ask.minutes
      ? w.during(day, spanSaid(wanted))
      : w.at(day, timeSaid(wanted.start));
    if (clashes.length === 0) return done([upper(w.nothing(when))]);
    const have = upper(w.have(day, list(clashes)));
    const overlaps = clashes.slice(0, 2).map(named).join(' + ');
    if (ask.minutes && ask.minutes >= STRETCH) {
      const gaps = gapsIn(date, wanted);
      return done([have, gaps.length > 0 ? upper(w.gaps(spans(gaps))) : w.noGap], overlaps);
    }
    const times = otherTimes(wanted, entries, { now }).map((at) => {
      const on = localDate(new Date(at));
      return on === date ? timeSaid(at) : `${dayNamed(on, w, now)} ${timeSaid(at)}`;
    });
    const other = times.length > 0 ? upper(w.others(times.join(` ${w.or} `))) : null;
    return done(other ? [have, other] : [have], overlaps, other);
  }

  const all = onDay(entries, date);
  // What is over does not matter to somebody asking about today.
  const busy = all.filter((e) => e.end > now);
  const loose = anyTime(tasks, date).map((t) => t.title);
  const whole = allDayOn(events, date);
  const lines: string[] = [];
  if (all.length === 0) lines.push(upper(w.nothing(day)));
  else {
    const gaps = gapsIn(date, null);
    if (busy.length > 0) lines.push(upper(w.have(day, list(busy))));
    lines.push(gaps.length > 0 ? upper(w.gaps(spans(gaps))) : w.noGap);
  }
  if (whole.length > 0) {
    lines.push(names ? w.allDay(whole.map((e) => e.title || '—').slice(0, MOST_NAMED).join('; ')) : w.noNamesAllDay);
  }
  if (loose.length > 0) lines.push(w.noHour(loose.slice(0, MOST_NAMED).join('; ')));
  return done(lines);
}

/** One request to the voice takes this much. */
const MOST_SPOKEN = 200;

/** Cut where a breath would go: at lines and sentences, then at commas. */
export function spokenParts(text: string): string[] {
  const parts: string[] = [];
  for (const piece of text.split(/\n|(?<=[.।;,])\s+/)) {
    const last = parts[parts.length - 1];
    if (last && last.length + piece.length < MOST_SPOKEN) parts[parts.length - 1] = `${last} ${piece}`;
    else parts.push(piece.slice(0, MOST_SPOKEN));
  }
  return parts.filter(Boolean);
}
