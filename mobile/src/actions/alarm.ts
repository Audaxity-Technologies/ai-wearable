/**
 * Handing a reminder to the phone's own alarm clock.
 *
 * ## Why we do not build our own
 *
 * An alarm has to fire at a fixed moment whether or not this app is alive,
 * and on this hardware it provably is not. ColorOS freezes and kills this
 * process even while a microphone foreground service is running, a partial
 * wake lock is held and the app sits in the device-idle whitelist - that is
 * measured, not assumed (see docs/BACKGROUND_CAPTURE.md). An alarm that
 * depends on our process being scheduled at six in the morning is the one
 * thing this phone is most reliably hostile to.
 *
 * The system clock app has what we cannot get: it rings through silent and
 * Do Not Disturb, it survives a reboot, it survives this app being killed
 * or uninstalled, and the user already knows how to snooze and dismiss it.
 *
 * ## iOS is not implemented here
 *
 * This adapter uses Android's Clock intent. iOS 26 has AlarmKit, but an
 * authorized native AlarmKit adapter still needs to be built for Audaxity.
 *
 * ## This CREATES the alarm. It does not merely suggest one.
 *
 * The documentation reads as though `ACTION_SET_ALARM` without
 * `EXTRA_SKIP_UI` opens the clock app with the fields filled in, leaving
 * the user to save it. On this phone it does not. Firing the intent on a
 * CPH2643 running ColorOS created an enabled alarm immediately -
 * `settings get system next_alarm_formatted` returned "Thu 18:00" straight
 * afterwards - with no permission held and nothing to confirm. The clock
 * app opened only to show the result.
 *
 * Treat the behaviour as vendor-dependent and assume the destructive
 * reading: calling this may put a real alarm on the phone that only the
 * user can remove, because there is no public intent to delete a scheduled
 * alarm (ACTION_DISMISS_ALARM only touches one that is ringing or snoozed;
 * it was tried, and it left the alarm in place).
 *
 * So the confirmation BEFORE calling this is the only gate there is, and
 * it has to state the time plainly. That matters most for exactly the
 * times this product produces: "छे बजे" is six o'clock with nothing in it
 * to say morning or evening, and a 06:00 alarm for a 6pm interview wakes
 * somebody at dawn for nothing.
 */

import { Linking, Platform } from 'react-native';
import { phone } from '@/../modules/phone-actions';
import { clockCanRepresent } from './alarmDate';

/** Android's public alarm-clock intent. */
const ACTION_SET_ALARM = 'android.intent.action.SET_ALARM';
const EXTRA_HOUR = 'android.intent.extra.alarm.HOUR';
const EXTRA_MINUTES = 'android.intent.extra.alarm.MINUTES';
const EXTRA_MESSAGE = 'android.intent.extra.alarm.MESSAGE';

export type AlarmOutcome =
  | 'sent'
  | 'unsupported-platform'
  | 'no-time'
  | 'unsupported-date'
  | 'no-clock-app'
  | 'failed';

export interface AlarmRequest {
  /** YYYY-MM-DD when the reminder carries one. Absent means "the next
   *  time this clock reads that hour", which is what a Clock alarm is. */
  date?: string | null;
  tz?: string;
  /** 0-23. */
  hour: number;
  /** 0-59. */
  minute: number;
  /** Shown on the alarm in the clock app. */
  message: string;
}

/**
 * Pull an alarm time out of an action's payload.
 *
 * Returns null when there is no clock time, which is the common case: a
 * reminder for "Friday" has a date and no hour, and an alarm needs an hour.
 * Inventing 09:00 for it would be the app making up a time the user never
 * said.
 */
export function alarmTimeFrom(
  payload: Record<string, string>,
): { hour: number; minute: number } | null {
  const raw = payload.time;
  if (!raw) return null;

  const match = /^(\d{1,2}):(\d{2})(?::00)?$/.exec(raw.trim());
  if (!match) return null;

  const hour = Number(match[1]);
  const minute = Number(match[2]);
  if (!Number.isInteger(hour) || !Number.isInteger(minute)) return null;
  if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return null;
  return { hour, minute };
}

/**
 * Hand the alarm to the system clock app.
 *
 * On at least some phones this creates an enabled alarm outright, so only
 * call it once the user has confirmed the time.
 */
export async function setAlarm(request: AlarmRequest): Promise<AlarmOutcome> {
  if (Platform.OS !== 'android') return 'unsupported-platform';
  if (!clockCanRepresent(request)) return 'unsupported-date';

  if (phone) {
    return phone.setClockAlarm(request.hour, request.minute, request.message)
      ? 'sent'
      : 'no-clock-app';
  }
  // An installed build from before the native module.
  try {
    await Linking.sendIntent(ACTION_SET_ALARM, [
      { key: EXTRA_HOUR, value: request.hour },
      { key: EXTRA_MINUTES, value: request.minute },
      { key: EXTRA_MESSAGE, value: request.message },
    ]);
    return 'sent';
  } catch (error) {
    // A device with no app answering ACTION_SET_ALARM throws here. Rare,
    // but it must not look like the alarm was set.
    const message = error instanceof Error ? error.message : String(error);
    if (/No Activity found|ActivityNotFound/i.test(message)) {
      return 'no-clock-app';
    }
    return 'failed';
  }
}

/** What to tell the user, in their terms rather than the outcome's. */
export function describeOutcome(outcome: AlarmOutcome): string {
  switch (outcome) {
    case 'sent':
      return 'Handed to your clock app. Most phones create it straight away - check the alarm list if you are unsure.';
    case 'unsupported-platform':
      return 'Alarm scheduling on iOS is not implemented in Audaxity. Set it in the Clock app yourself.';
    case 'unsupported-date':
      return 'No alarm was created. This Clock handoff cannot safely represent the requested date and time zone. Use the dated Calendar reminder, or set the alarm manually.';
    case 'no-time':
      return 'This reminder has a day but no time, so there is nothing to set an alarm for.';
    case 'no-clock-app':
      return 'No clock app on this phone would accept the alarm.';
    case 'failed':
      return 'The clock app could not be opened.';
  }
}
