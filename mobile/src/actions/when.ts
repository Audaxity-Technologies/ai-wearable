/**
 * Clock times, the way people say them.
 *
 * "At 2" is two times. The server refuses to guess between them, which is
 * right, but the question it leaves is a small one: 2 am or 2 pm? So the app
 * offers exactly those two, the likelier first, and nobody types a time.
 */

export interface ClockTime {
  hour: number;
  minute: number;
}

const two = (n: number) => String(n).padStart(2, '0');

/** "14:05", what the server stores. */
export const asStored = (t: ClockTime) => `${two(t.hour)}:${two(t.minute)}`;

/** "2:05 pm" */
export function asSaid({ hour, minute }: ClockTime): string {
  return `${hour % 12 || 12}:${two(minute)} ${hour < 12 ? 'am' : 'pm'}`;
}

/** Today where the phone is. Not `toISOString`, which is UTC: in India that
 *  is still yesterday until half past five in the morning. */
export function localDate(at: Date): string {
  return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
}

export function addDays(days: number, from = new Date()): string {
  return localDate(
    new Date(from.getFullYear(), from.getMonth(), from.getDate() + days),
  );
}

/** The day this time next comes round. */
export function nextDateFor(t: ClockTime, now = new Date()): string {
  const passed =
    t.hour * 60 + t.minute <= now.getHours() * 60 + now.getMinutes();
  return addDays(passed ? 1 : 0, now);
}

const HALF_SAID =
  /\b(?:am|pm|a\.m|p\.m|morning|afternoon|evening|night|tonight|noon|midnight|subah|dopahar|shaam|sham|raat)\b|सुबह|दोपहर|शाम|रात/i;

/** An hour somebody named: "at 2", "by 5:30", "2 baje", "3 o'clock".
 *  Not the 18 in "18th" or "18 December". */
function hourIn(raw: string): ClockTime | null {
  const match =
    /\b(\d{1,2}):(\d{2})\b/.exec(raw) ??
    /\b(\d{1,2})()\s*(?:o['’]?clock|baje|बजे)/i.exec(raw) ??
    /\b(?:at|by|around|before|after)\s+(\d{1,2})()(?!\d|\s*(?:st|nd|rd|th|days?|weeks?|hours?|minutes?|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|:)/i.exec(raw);
  if (!match) return null;
  const hour = Number(match[1]);
  const minute = Number(match[2] || 0);
  return hour <= 23 && minute <= 59 ? { hour, minute } : null;
}

/**
 * Both readings of an hour said without morning or evening, the likelier
 * first. Empty when there is no hour, or nothing unclear about it.
 */
export function readings(
  raw: string | undefined,
  time: string | undefined,
): ClockTime[] {
  if (raw && HALF_SAID.test(raw)) return [];
  const said = (time ? hourIn(time) : null) ?? (raw ? hourIn(raw) : null);
  if (!said || said.hour === 0 || said.hour > 12) return [];
  const am = { hour: said.hour % 12, minute: said.minute };
  const pm = { hour: am.hour + 12, minute: said.minute };
  // Eight to eleven is more often a morning; the rest, an afternoon.
  return said.hour >= 8 && said.hour <= 11 ? [am, pm] : [pm, am];
}

/** The instant a wall-clock time happens in a time zone. */
export function instantOf(date: string, time: string, tz?: string): Date | null {
  const [y, mo, d] = date.split('-').map(Number);
  const [h, mi] = time.split(':').map(Number);
  if ([y, mo, d, h, mi].some((n) => !Number.isInteger(n))) return null;
  if (!tz) return new Date(y, mo - 1, d, h, mi);
  const wanted = Date.UTC(y, mo - 1, d, h, mi);
  let guess = wanted;
  try {
    const format = new Intl.DateTimeFormat('en-GB', {
      timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    });
    // Twice: the first correction can land across a clock change.
    for (let i = 0; i < 2; i++) {
      const p = Object.fromEntries(
        format.formatToParts(new Date(guess)).map((x) => [x.type, Number(x.value)]),
      );
      guess += wanted - Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute);
    }
    return new Date(guess);
  } catch {
    return new Date(y, mo - 1, d, h, mi);
  }
}

/** The other way round: what a wall clock in that zone says at an instant. */
export function wallClock(at: number, tz?: string): { date: string; time: string } {
  const local = new Date(at);
  const here = {
    date: localDate(local),
    time: asStored({ hour: local.getHours(), minute: local.getMinutes() }),
  };
  if (!tz) return here;
  try {
    const p = Object.fromEntries(
      new Intl.DateTimeFormat('en-GB', {
        timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
      }).formatToParts(local).map((x) => [x.type, x.value]),
    );
    return { date: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}` };
  } catch {
    return here;
  }
}
