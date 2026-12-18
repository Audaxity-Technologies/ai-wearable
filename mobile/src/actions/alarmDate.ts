/**
 * Whether Android's Clock intent can faithfully represent a request.
 *
 * The intent accepts a wall-clock hour and minute, and nothing else. The
 * Clock app then picks the next occurrence of that time in DEVICE time.
 * That is the whole vocabulary: there is no field for "on the 16th".
 *
 * So when a reminder carries a date, handing the Clock an hour and minute
 * is only honest if the next occurrence of that time IS that date. "Pay the
 * invoice on the 16th at 11:00" sent to the Clock on the 14th creates an
 * alarm for the 15th, and the user is told their alarm is set.
 *
 * A reminder with no date is the opposite case, and the common one. "Remind
 * me at five" means the next five o'clock, which is exactly what the Clock
 * does unaided - so there is nothing to check and nothing to refuse.
 */
export function clockCanRepresent(
  request: { hour: number; minute: number; date?: string | null; tz?: string },
  now = new Date(),
): boolean {
  if (
    !Number.isInteger(request.hour) ||
    request.hour < 0 ||
    request.hour > 23 ||
    !Number.isInteger(request.minute) ||
    request.minute < 0 ||
    request.minute > 59
  ) {
    return false;
  }

  // No date is not a malformed date. The Clock's own "next occurrence of
  // this time" is precisely what was asked for.
  if (!request.date) return true;

  if (!/^\d{4}-\d{2}-\d{2}$/.test(request.date)) return false;

  // Clock apps normally use the next occurrence of this time in DEVICE time.
  const next = new Date(now);
  next.setHours(request.hour, request.minute, 0, 0);
  if (next <= now) next.setDate(next.getDate() + 1);
  // A DST jump must not silently change the selected clock time.
  if (next.getHours() !== request.hour || next.getMinutes() !== request.minute) {
    return false;
  }
  try {
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: request.tz || undefined,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hourCycle: 'h23',
    }).formatToParts(next);
    const part = (name: string) => parts.find((p) => p.type === name)?.value;
    return (
      `${part('year')}-${part('month')}-${part('day')}` === request.date &&
      Number(part('hour')) === request.hour &&
      Number(part('minute')) === request.minute
    );
  } catch {
    return false;
  }
}
