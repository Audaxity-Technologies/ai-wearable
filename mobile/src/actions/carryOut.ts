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
import { Platform } from 'react-native';

import { phone } from '@/../modules/phone-actions';
import type { TaskResponse } from '@/api/types';
import { alarmTimeFrom, describeOutcome, setAlarm } from './alarm';
import { clockCanRepresent } from './alarmDate';
import { addToCalendar } from './calendar';
import { asSaid, asStored, instantOf } from './when';

export const MORNING = { hour: 9, minute: 0 };
const CHANNEL = 'reminders';

export function dayLabel(date: string): string {
  const [y, m, d] = date.split('-').map(Number);
  return new Date(y, m - 1, d).toLocaleDateString('en-IN', {
    weekday: 'short', day: 'numeric', month: 'short',
  });
}

/** What a scheduled reminder is about, so it can follow a task that moves. */
export const aboutTask = (taskId: string) => ({ kind: 'task_due', route: '/tasks', taskId });

export async function ring(
  it: { id: string; title: string; taskId?: string | null },
  at: Date,
): Promise<boolean> {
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
      identifier: `action-${it.id}`,
      content: {
        title: it.title,
        body: 'You asked to be reminded.',
        sound: 'default',
        data: it.taskId ? aboutTask(it.taskId) : { kind: 'task_due', route: '/tasks' },
      },
      trigger: {
        type: Notifications.SchedulableTriggerInputTypes.DATE,
        date: at,
        channelId: CHANNEL,
        // Some phones (Oppo, 2026-12-31) let any other kind come an hour late.
        delivery: 'alarmClock',
      },
    });
    return true;
  } catch (error) {
    console.warn('[reminder] could not be scheduled:', error);
    return false;
  }
}

/** What approving will set. Android's clock app holds only the next day, so
 *  anything later is a reminder from Audaxity and is not called an alarm. */
export function alarmLabel(date: string, time: { hour: number; minute: number } | null, tz?: string): string {
  if (!time) return `Reminder ${asSaid(MORNING)}`;
  const clock = Platform.OS === 'android' && clockCanRepresent({ ...time, date, tz });
  return `${clock ? 'Alarm' : 'Reminder'} ${asSaid(time)}`;
}

/** An approved action, or a task the user just typed in. */
export interface Carryable {
  id: string;
  title: string;
  source_quote?: string;
  payload: Record<string, string>;
  task_id?: string | null;
  minutes?: number | null;
}

export async function carryOut(
  action: Carryable,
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
    const entry = {
      title: action.title, quote: action.source_quote, tz, taskId: action.task_id, minutes: action.minutes,
    };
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
        (await ring({ id: action.id, title: action.title, taskId: action.task_id }, at))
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
  return addToCalendar(
    {
      title: task.title, quote: task.source_quotes[0], tz: task.tz, taskId: task.id, minutes: task.duration_min,
    },
    slot.at,
  );
}
