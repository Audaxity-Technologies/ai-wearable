/**
 * What approving does on the phone: alarm, calendar, WhatsApp, email, and
 * fetching notices without a push service. See the Kotlin module.
 *
 * Null on iOS, web and older installed builds; callers say so to the user
 * rather than pretending something happened.
 */

import { requireOptionalNativeModule } from 'expo-modules-core';

interface PhoneActionsModule {
  /** False when no clock app answers. */
  setClockAlarm(hour: number, minute: number, label: string): boolean;
  /** Needs the calendar permission. Null when there is no calendar. */
  addCalendarEvent(
    title: string,
    begin: number,
    end: number,
    zone: string,
    notes: string,
    remindMinutes: number,
  ): Promise<string | null>;
  openWhatsApp(text: string): boolean;
  openEmail(subject: string, body: string): boolean;
  openAppSettings(): boolean;
  watchNotices(baseUrl: string, token: string): void;
  stopNotices(): void;
  checkNotices(): Promise<number>;
}

export const phone = requireOptionalNativeModule<PhoneActionsModule>(
  'AudaxityPhoneActions',
);
