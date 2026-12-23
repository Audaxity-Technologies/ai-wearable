/**
 * What approving a dated action does on this phone.
 *
 * - **Alarm**: the clock app when it can hold the time (it only knows "the
 *   next 2 o'clock", so today or tomorrow), otherwise a ringing reminder
 *   from this app on the day.
 * - **Calendar**: an event in the phone's own calendar, which syncs wherever
 *   that calendar does.
 * - **A day without an hour**: a reminder at nine that morning. Said on the
 *   card before approving, since nobody named nine.
 *
 * Returns one line per thing, including what did not work: "approved" must
 * never be mistaken for "done".
 */

import * as Notifications from 'expo-notifications';
import { PermissionsAndroid, Platform } from 'react-native';

import { phone } from '@/../modules/phone-actions';
import type { ActionResponse, TaskResponse } from '@/api/types';
import { alarmTimeFrom, describeOutcome, setAlarm } from './alarm';
import { clockCanRepresent } from './alarmDate';
import { asSaid, asStored, instantOf } from './when';

export const MORNING = { hour: 9, minute: 0 };
const CHANNEL = 'reminders';

export function dayLabel(date: string): string {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString('en-IN', {
    weekday: 'short', day: 'numeric', month: 'short',
  });
}

async function ring(action: ActionResponse, at: Date): Promise<boolean> {
  if (Platform.OS === 'web') return false;
  try {
    const allowed =
      (await Notifications.getPermissionsAsync()).granted ||
      (await Notifications.requestPermissionsAsync()).granted;
    if (!allowed) return false;
    if (Platform.OS === 'android') {
      await Notifications.setNotificationChannelAsync(CHANNEL, {
        name: 'Reminders you approved',
        importance: Notifications.AndroidImportance.MAX,
        sound: 'default',
        vibrationPattern: [0, 500, 300, 500, 300, 500],
        // Rings at alarm volume, so a phone on silent still says something.
        audioAttributes: {
          usage: Notifications.AndroidAudioUsage.ALARM,
          contentType: Notifications.AndroidAudioContentType.SONIFICATION,
        },
      });
    }
    await Notifications.scheduleNotificationAsync({
      identifier: `action-${action.id}`,
      content: {
        title: action.title,
        body: 'You asked to be reminded.',
        sound: 'default',
        data: { kind: 'task_due', route: '/tasks' },
      },
      trigger: {
        type: Notifications.SchedulableTriggerInputTypes.DATE,
        date: at,
        channelId: CHANNEL,
      },
    });
    return true;
  } catch (error) {
    console.warn('[reminder] could not be scheduled:', error);
    return false;
  }
}

async function addToCalendar(
  entry: { title: string; quote?: string; tz?: string },
  at: Date,
): Promise<string> {
  if (!phone) return 'Not added to a calendar: this build cannot do that here.';
  const { READ_CALENDAR, WRITE_CALENDAR } = PermissionsAndroid.PERMISSIONS;
  const answer = await PermissionsAndroid.requestMultiple([READ_CALENDAR, WRITE_CALENDAR]);
  if (answer[WRITE_CALENDAR] !== 'granted' || answer[READ_CALENDAR] !== 'granted') {
    return 'Not added to your calendar: the calendar permission is off.';
  }
  try {
    const name = await phone.addCalendarEvent(
      entry.title,
      at.getTime(),
      at.getTime() + 60 * 60 * 1000,
      entry.tz || Intl.DateTimeFormat().resolvedOptions().timeZone,
      `${entry.quote ? `“${entry.quote}”\n\n` : ''}From Audaxity.`,
      10,
    );
    return name
      ? `Added to your calendar (${name}).`
      : 'Not added: there is no calendar on this phone.';
  } catch (error) {
    return `Not added to your calendar: ${String(error)}`;
  }
}

export async function carryOut(
  action: ActionResponse,
  want: { alarm: boolean; calendar: boolean },
): Promise<string[]> {
  const { date, tz } = action.payload;
  if (!date) return [];
  const time = alarmTimeFrom(action.payload);
  const at = instantOf(date, asStored(time ?? MORNING), tz);
  if (!at || at <= new Date()) {
    return ['That time has already passed, so no reminder was set.'];
  }
  const when = `${dayLabel(date)} at ${asSaid(time ?? MORNING)}`;

  const done: string[] = [];
  // First, because it may ask permission, and setting an alarm can bring
  // the clock app to the front and hide the question.
  if (want.calendar && time) {
    const entry = { title: action.title, quote: action.source_quote, tz };
    done.push(await addToCalendar(entry, at));
  }
  if (want.alarm) {
    const request = { date, tz, ...(time ?? MORNING), message: action.title };
    if (time && Platform.OS === 'android' && clockCanRepresent(request)) {
      const outcome = await setAlarm(request);
      done.push(
        outcome === 'sent'
          ? `Alarm set in your clock app for ${when}.`
          : describeOutcome(outcome),
      );
    } else {
      done.push(
        (await ring(action, at))
          ? `Audaxity will remind you on ${when}.`
          : 'No reminder was set: allow notifications for Audaxity first.',
      );
    }
  }
  return done;
}

export interface CalendarSlot {
  at: Date;
  /** Nobody named an hour, so it goes in at nine. Said on the button. */
  assumed: boolean;
}

/**
 * When a task would go in the calendar, or null when it cannot: no phone
 * calendar here, no day, a day nobody is sure of, or one already gone.
 */
export function calendarSlot(task: TaskResponse, now = new Date()): CalendarSlot | null {
  if (!phone || !task.due_date || task.needs_clarification) return null;
  const at = instantOf(task.due_date, task.due_time ?? asStored(MORNING), task.tz);
  return at && at > now ? { at, assumed: !task.due_time } : null;
}

/** Says what happened, including when nothing did. */
export function addTaskToCalendar(task: TaskResponse, slot: CalendarSlot): Promise<string> {
  return addToCalendar({ title: task.title, quote: task.source_quotes[0], tz: task.tz }, slot.at);
}
