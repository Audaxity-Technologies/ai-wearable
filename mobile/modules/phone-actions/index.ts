/**
 * What approving does on the phone: alarm, calendar, WhatsApp, email, and
 * fetching notices without a push service. See the Kotlin module.
 *
 * Null on iOS, web and older installed builds; callers say so to the user
 * rather than pretending something happened.
 */

import { requireOptionalNativeModule } from 'expo-modules-core';

/** One thing in the phone's calendar. All-day ones begin and end at midnight
 *  UTC, whatever zone the phone is in. */
export interface PhoneEvent {
  id: number;
  title: string;
  begin: number;
  end: number;
  allDay: boolean;
  /** The user marked it as not taking up their time. */
  free: boolean;
  /** Written by this app, so it may move it. */
  ours: boolean;
}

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
  ): Promise<{ id: number; name: string } | null>;
  /** Needs the calendar permission. Absent from builds before this one. */
  calendarEvents?(begin: number, end: number): Promise<PhoneEvent[]>;
  /** False unless this app wrote it and it is still there. */
  moveCalendarEvent?(id: number, begin: number, end: number): Promise<boolean>;
  /** The same. */
  removeCalendarEvent?(id: number): Promise<boolean>;
  openWhatsApp(text: string): boolean;
  openEmail(subject: string, body: string): boolean;
  openAppSettings(): boolean;
  copyText(text: string): void;
  /** Notes as a PDF. `path` is a plain file path inside the app's own storage;
   *  each line starts with h, t, p or s: heading, text, point, small. */
  writeNotes(path: string, title: string, lines: string[]): Promise<void>;
  /** A picture of the view with this `nativeID`, as it is on screen, in a PNG
   *  at `path`. */
  savePicture(nativeID: string, path: string): Promise<void>;
  /** `uri` is a content:// address. False when nothing can take the file. */
  shareFile(uri: string, mime: string, title: string): boolean;
  fingerprintState(): 'ready' | 'none' | 'unavailable';
  hasFingerprintKey(): boolean;
  forgetFingerprintKey(): void;
  /** Makes the key and returns its public half, base64. */
  makeFingerprintKey(): Promise<string>;
  /** Asks for the finger. Rejects with `code`: cancelled, blocked, changed. */
  signWithFingerprint(challenge: string, title: string): Promise<string>;
  /** Blank in recent apps; no screenshots. */
  hideScreen(on: boolean): boolean;
  watchNotices(baseUrl: string, token: string): void;
  stopNotices(): void;
  checkNotices(): Promise<number>;
}

export const phone = requireOptionalNativeModule<PhoneActionsModule>(
  'AudaxityPhoneActions',
);
