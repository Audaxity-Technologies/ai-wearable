/**
 * A task changed its day or hour. What was set on this phone for the old
 * time has to go with it, or the user is rung for something that moved.
 *
 * - Our own reminder is cancelled and set again.
 * - The calendar event we made is moved.
 * - An alarm in the clock app cannot be reached: Android lets an app add one
 *   there and gives no way to take it back. So it is said, not hidden.
 */

import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import type { ActionResponse, TaskResponse } from '@/api/types';
import { alarmTimeFrom } from './alarm';
import { clockCanRepresent } from './alarmDate';
import { moveInCalendar, removeFromCalendar } from './calendar';
import { MORNING, ring } from './carryOut';
import { asSaid, asStored, instantOf } from './when';

/** What is known about something set on this phone: a task, or a reminder
 *  asked for in Live that has none. */
export type Timed = Pick<TaskResponse, 'id' | 'title' | 'due_date' | 'due_time' | 'tz'>;

export const timed = ({ id, title, payload }: ActionResponse): Timed => ({
  id, title, due_date: payload.date ?? null, due_time: payload.time ?? null, tz: payload.tz,
});

function startOf(task: Timed): Date | null {
  return task.due_date ? instantOf(task.due_date, task.due_time ?? asStored(MORNING), task.tz) : null;
}

/** The clock app may hold an alarm for it, which only the user can turn off. */
export function alarmMayRing(task: Timed, now = new Date()): boolean {
  const clock = alarmTimeFrom({ time: task.due_time ?? '' });
  const at = startOf(task);
  return (
    Platform.OS === 'android' && !!clock && !!at && at > now &&
    clockCanRepresent({ ...clock, date: task.due_date, tz: task.tz })
  );
}

/** Asked before anything set on this phone is removed. */
export const removalQuestion = (it: Timed) =>
  `Remove this? Its reminder and calendar entry go too.${
    alarmMayRing(it) ? ' If you set an alarm, turn it off in your clock app.' : ''
  }`;

/** Whose reminder it is: a task's, or an approved action's own. */
type Gone = (id: string, kind: 'task' | 'action') => boolean | Promise<boolean>;

async function silence(gone: Gone): Promise<number> {
  let off = 0;
  for (const { identifier, content } of await Notifications.getAllScheduledNotificationsAsync()) {
    const task = content.data?.taskId;
    const action = /^action-(.+)$/.exec(identifier)?.[1];
    if (typeof task === 'string' ? !(await gone(task, 'task')) : !action || !(await gone(action, 'action'))) continue;
    await Notifications.cancelScheduledNotificationAsync(identifier);
    off += 1;
  }
  return off;
}

/** A removed task must not ring. The task is already gone, so a failure here
 *  is left for `silenceRemoved` rather than shown. */
export async function followRemoval(task: Timed): Promise<void> {
  if (Platform.OS === 'web') return;
  await silence((id) => id === task.id).catch(() => 0);
  const at = startOf(task);
  if (at) await removeFromCalendar(task, at).catch(() => undefined);
}

/** Reminders for things removed on another device, or by an older version of
 *  the app. Unless the server says it is gone, a reminder stays. */
export async function silenceRemoved(
  removed: (id: string, kind: 'task' | 'action') => Promise<boolean>,
): Promise<void> {
  if (Platform.OS === 'web') return;
  await silence((id, kind) => removed(id, kind).catch(() => false)).catch(() => 0);
}

/** One line per thing that followed, or could not. */
export async function followMove(before: TaskResponse, after: TaskResponse): Promise<string[]> {
  const from = startOf(before);
  const to = startOf(after);
  if (Platform.OS !== 'android' || !from || !to) return [];
  const moved = from.getTime() !== to.getTime();
  const lines: string[] = [];

  let rang = false;
  if (moved) {
    try {
      rang = (await silence((id) => id === before.id)) > 0;
      if (rang && to > new Date()) {
        lines.push(
          (await ring({ id: `moved-${after.id}`, title: after.title, taskId: after.id }, to))
            ? 'The reminder moved too.'
            : 'The old reminder is off, and a new one could not be set.',
        );
      }
    } catch {
      lines.push('Your reminder may still be for the old time.');
    }
  }

  // Under the old name: that is what the event was given.
  const said = await moveInCalendar({ id: before.id, title: before.title }, from, to, after.duration_min);
  if (said) lines.push(said);

  const clock = alarmTimeFrom({ time: before.due_time ?? '' });
  if (moved && !rang && clock && alarmMayRing(before)) {
    lines.push(`If you set an alarm for ${asSaid(clock)}, change it in your clock app.`);
  }
  return lines;
}
