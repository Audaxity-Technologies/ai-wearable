/**
 * "Close the day": one quiet notification at nine, set by the phone itself.
 *
 * Local rather than pushed, so it needs no push service. It is scheduled
 * only on a day that has something in it: no talks, no notification. That
 * is also why it is one-shot and not a daily repeat, which would nag on
 * empty days.
 *
 * The counts are as of the last time the app looked, hence "including". No
 * names or words from a conversation: this shows on a locked screen.
 */

import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';

import { pushSupported } from './push';

const ID = 'close-the-day';
/** Its own channel, so it can be turned off in Android's settings alone. */
const CHANNEL = 'evening';
const HOUR = 21;

function localDate(at: Date): string {
  const two = (n: number) => String(n).padStart(2, '0');
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
}

export async function planEvening(
  day: { date: string; talks: number; promises: number },
  now = new Date(),
): Promise<void> {
  if (!pushSupported || day.date !== localDate(now)) return;
  const at = new Date(now);
  at.setHours(HOUR, 0, 0, 0);
  if (at <= now) return;

  try {
    if (day.talks === 0) {
      await Notifications.cancelScheduledNotificationAsync(ID);
      return;
    }
    if (!(await Notifications.getPermissionsAsync()).granted) return;
    if (Platform.OS === 'android') {
      await Notifications.setNotificationChannelAsync(CHANNEL, {
        name: 'Close the day',
        importance: Notifications.AndroidImportance.DEFAULT,
      });
    }
    const promises =
      day.promises > 0
        ? `, including ${day.promises} promise${day.promises === 1 ? '' : 's'}`
        : '';
    // The same identifier replaces the one set earlier today.
    await Notifications.scheduleNotificationAsync({
      identifier: ID,
      content: {
        title: 'Close the day',
        body: `See what came out of today's talks${promises}.`,
        data: { kind: 'close_day', route: '/lifeline' },
      },
      trigger: {
        type: Notifications.SchedulableTriggerInputTypes.DATE,
        date: at,
        channelId: CHANNEL,
      },
    });
  } catch (error) {
    console.warn('[evening] could not be scheduled:', error);
  }
}
