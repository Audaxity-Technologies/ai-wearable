/**
 * The phone's own calendar: reading it, adding to it, and moving what we
 * added.
 *
 * What is in it stays on the phone. It is used to draw the plan and to notice
 * clashes. One thing does leave: when somebody asks aloud whether they are
 * free, the answer has to be spoken, so the busy times go to the server and on
 * to the voice. Never what the events are called (`plan/say.ts`).
 *
 * Only events this app wrote are ever moved. The link from an event to the
 * task it was made from is kept here as two ids, so a renamed task still
 * finds its event.
 */

import AsyncStorage from '@react-native-async-storage/async-storage';
import { PermissionsAndroid, Platform } from 'react-native';

import { phone, type PhoneEvent } from '@/../modules/phone-actions';

const LINKS = 'audaxity.calendar.links.v1';
const KEEP_LINKS = 400;
const DAY = 24 * 60 * 60 * 1000;
/** How far ahead to look for the event a task already has. */
const LOOK_AHEAD = 120 * DAY;
export const HOUR_MIN = 60;

/** `absent`: a browser, or an app from before it could read a calendar. */
export type CalendarState = 'absent' | 'off' | 'on';

export interface CalendarRead {
  state: CalendarState;
  events: PhoneEvent[];
  /** Event id to task id. */
  links: Record<string, string>;
}

export async function calendarState(): Promise<CalendarState> {
  if (Platform.OS !== 'android' || !phone?.calendarEvents) return 'absent';
  return (await PermissionsAndroid.check(PermissionsAndroid.PERMISSIONS.READ_CALENDAR)) ? 'on' : 'off';
}

/** Asks to read it. Once refused for good, Android only listens in Settings. */
export async function allowCalendar(): Promise<void> {
  const answer = await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.READ_CALENDAR);
  if (answer === 'never_ask_again') phone?.openAppSettings();
}

async function readLinks(): Promise<Record<string, string>> {
  try {
    return JSON.parse((await AsyncStorage.getItem(LINKS)) ?? '{}') as Record<string, string>;
  } catch {
    return {};
  }
}

async function link(eventId: number, taskId: string) {
  // Ids of numbers sort by size, so the newest events are the ones kept.
  const kept = Object.entries({ ...(await readLinks()), [eventId]: taskId }).slice(-KEEP_LINKS);
  await AsyncStorage.setItem(LINKS, JSON.stringify(Object.fromEntries(kept)));
}

export async function readCalendar(begin: number, end: number): Promise<CalendarRead> {
  const state = await calendarState();
  if (state !== 'on') return { state, events: [], links: {} };
  return { state, events: await phone!.calendarEvents!(begin, end), links: await readLinks() };
}

export interface Entry {
  title: string;
  quote?: string;
  tz?: string;
  taskId?: string | null;
  minutes?: number | null;
}

/** Says what happened, including when nothing did. */
export async function addToCalendar(entry: Entry, at: Date): Promise<string> {
  if (!phone) return 'Not added to a calendar: this build cannot do that here.';
  const { READ_CALENDAR, WRITE_CALENDAR } = PermissionsAndroid.PERMISSIONS;
  const answer = await PermissionsAndroid.requestMultiple([READ_CALENDAR, WRITE_CALENDAR]);
  if (answer[WRITE_CALENDAR] !== 'granted' || answer[READ_CALENDAR] !== 'granted') {
    return 'Not added to your calendar: the calendar permission is off.';
  }
  const begin = at.getTime();
  try {
    // A date that moved: take its event along rather than leave two.
    if (entry.taskId) {
      const { events, links } = await readCalendar(Date.now() - DAY, Date.now() + LOOK_AHEAD);
      const there = events.find((e) => e.ours && links[e.id] === entry.taskId);
      if (there?.begin === begin) return 'Already in your calendar.';
      if (there && (await moveEvent(there, begin, entry.minutes))) return 'Moved in your calendar.';
    }
    const added = await phone.addCalendarEvent(
      entry.title,
      begin,
      begin + (entry.minutes ?? HOUR_MIN) * 60_000,
      entry.tz || Intl.DateTimeFormat().resolvedOptions().timeZone,
      `${entry.quote ? `“${entry.quote}”\n\n` : ''}From Audaxity.`,
      10,
    );
    if (!added) return 'Not added: there is no calendar on this phone.';
    if (entry.taskId) await link(added.id, entry.taskId);
    return `Added to your calendar (${added.name}).`;
  } catch (error) {
    return `Not added to your calendar: ${String(error)}`;
  }
}

async function moveEvent(event: PhoneEvent, begin: number, minutes?: number | null) {
  const length = minutes ? minutes * 60_000 : event.end - event.begin;
  return (await phone?.moveCalendarEvent?.(event.id, begin, begin + length)) ?? false;
}

/** The event made from a task that starts then, if there is one. */
async function eventOf(task: { id: string; title: string }, at: Date): Promise<PhoneEvent | undefined> {
  const { events, links } = await readCalendar(at.getTime(), at.getTime() + 60_000);
  const named = (title: string) => title.trim().toLowerCase() === task.title.trim().toLowerCase();
  return events.find((e) => e.ours && e.begin === at.getTime() && (links[e.id] === task.id || named(e.title)));
}

/** A removed task takes the event we made for it along. */
export async function removeFromCalendar(task: { id: string; title: string }, at: Date): Promise<void> {
  const event = await eventOf(task, at);
  if (event) await phone?.removeCalendarEvent?.(event.id);
}

/**
 * The event made from a task goes where the task went. Null when there was
 * none, which is nothing to report.
 */
export async function moveInCalendar(
  task: { id: string; title: string },
  from: Date,
  to: Date,
  minutes?: number | null,
): Promise<string | null> {
  try {
    const event = await eventOf(task, from);
    if (!event) return null;
    if (event.begin === to.getTime() && (!minutes || event.end - event.begin === minutes * 60_000)) return null;
    return (await moveEvent(event, to.getTime(), minutes))
      ? 'Changed in your calendar too.'
      : 'Your calendar still has the old time: change it there.';
  } catch {
    return 'Your calendar may still have the old time: check it there.';
  }
}
