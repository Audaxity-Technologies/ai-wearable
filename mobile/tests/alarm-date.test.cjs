const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(
  fs.readFileSync(require.resolve('../src/actions/alarmDate.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS } },
).outputText;
const context = { exports: {}, Date, Intl };
vm.runInNewContext(compiled, context);
const { clockCanRepresent } = context.exports;
const now = new Date(2026, 11, 14, 10, 0);

test('today and the next morning are representable; later dates and past times are refused', () => {
  assert.equal(clockCanRepresent({ date: '2026-12-14', hour: 11, minute: 0 }, now), true);
  assert.equal(clockCanRepresent({ date: '2026-12-15', hour: 9, minute: 0 }, now), true);
  assert.equal(clockCanRepresent({ date: '2026-12-16', hour: 11, minute: 0 }, now), false);
  assert.equal(clockCanRepresent({ date: '2026-12-14', hour: 9, minute: 0 }, now), false);
});

test('invalid dates, invalid times and unknown zones never reach the Clock app', () => {
  // An empty date is deliberately NOT in this list. It means "no date was
  // given", which is the common case and which the Clock represents exactly;
  // treating it as malformed stopped undated reminders setting alarms at all.
  // See the undated test below.
  for (const override of [{ date: '2026-02-30' }, { hour: 24 }, { minute: -1 }, { tz: 'invalid/zone' }]) {
    assert.equal(clockCanRepresent({ date: '2026-12-14', hour: 11, minute: 0, ...override }, now), false);
  }
});

test('a destination zone must represent the same wall-clock date and time', () => {
  const request = { date: '2026-12-14', hour: 11, minute: 0 };
  const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  assert.equal(clockCanRepresent({ ...request, tz: localZone }, now), true);
  // These two zones cannot both match the device time at this instant.
  const matches = ['Pacific/Honolulu', 'Europe/Berlin'].map((tz) => clockCanRepresent({ ...request, tz }, now));
  assert.equal(matches.every(Boolean), false);
});

test('a reminder with no date is exactly what a Clock alarm is', () => {
  // "Remind me at five" means the next five o'clock. The Clock does that
  // unaided, so there is nothing to refuse - and refusing it was a
  // regression that stopped undated reminders creating alarms at all.
  const now = new Date('2026-12-14T10:00:00+05:30');
  assert.equal(clockCanRepresent({ hour: 17, minute: 0 }, now), true);
  assert.equal(clockCanRepresent({ date: '', hour: 17, minute: 0 }, now), true);
  assert.equal(clockCanRepresent({ date: null, hour: 17, minute: 0 }, now), true);
});

test('a malformed date is still refused', () => {
  const now = new Date('2026-12-14T10:00:00+05:30');
  assert.equal(clockCanRepresent({ date: 'next tuesday', hour: 17, minute: 0 }, now), false);
});

test('an impossible time is refused with or without a date', () => {
  const now = new Date('2026-12-14T10:00:00+05:30');
  assert.equal(clockCanRepresent({ hour: 24, minute: 0 }, now), false);
  assert.equal(clockCanRepresent({ hour: 9, minute: 60 }, now), false);
});
