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

import type { TaskResponse } from '@/api/types';
import { alarmTimeFrom } from './alarm';
import { clockCanRepresent } from './alarmDate';
import { moveInCalendar } from './calendar';
import { MORNING, ring } from './carryOut';
import { asSaid, asStored, instantOf } from './when';

function startOf(task: TaskResponse): Date | null {
  return task.due_date ? instantOf(task.due_date, task.due_time ?? asStored(MORNING), task.tz) : null;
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
      for (const { identifier, content } of await Notifications.getAllScheduledNotificationsAsync()) {
        if (content.data?.taskId !== before.id) continue;
        await Notifications.cancelScheduledNotificationAsync(identifier);
        rang = true;
      }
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
  if (moved && !rang && clock && from > new Date() && clockCanRepresent({ ...clock, date: before.due_date, tz: before.tz })) {
    lines.push(`If you set an alarm for ${asSaid(clock)}, change it in your clock app.`);
  }
  return lines;
}
