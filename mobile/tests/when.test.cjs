const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(
  fs.readFileSync(require.resolve('../src/actions/when.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
).outputText;
const context = { exports: {}, Date, Intl };
vm.runInNewContext(compiled, context);
const { readings, asStored, asSaid, nextDateFor, instantOf, localDate } = context.exports;
const both = (raw, time) => Array.from(readings(raw, time), asStored);

test('"at 2" offers exactly 2 pm and 2 am, the likelier first', () => {
  assert.deepEqual(both('tomorrow at 2'), ['14:00', '02:00']);
  assert.deepEqual(both('2 baje'), ['14:00', '02:00']);
  assert.deepEqual(both(undefined, '05:30'), ['17:30', '05:30']);
  assert.deepEqual(both('at 9'), ['09:00', '21:00']);
  assert.deepEqual(both("12 o'clock"), ['12:00', '00:00']);
});

test('nothing is asked when the half of the day was said, or no hour was', () => {
  for (const raw of ['at 2 pm', '5 baje shaam', 'शाम 5 बजे', 'by the 18th', 'by 18 December',
    'in 2 weeks', 'next week', 'at 14:00', 'by 3 days', undefined]) {
    assert.deepEqual(both(raw), [], String(raw));
  }
});

test('times read the way people say them, on the day they next happen', () => {
  assert.equal(asSaid({ hour: 0, minute: 5 }), '12:05 am');
  assert.equal(asSaid({ hour: 14, minute: 0 }), '2:00 pm');
  const now = new Date(2026, 11, 17, 15, 0);
  assert.equal(nextDateFor({ hour: 14, minute: 0 }, now), '2026-12-18');
  assert.equal(nextDateFor({ hour: 16, minute: 0 }, now), '2026-12-17');
  assert.equal(localDate(new Date(2026, 0, 5, 1, 0)), '2026-01-05');
});

test('a wall-clock time becomes the right instant in its zone', () => {
  assert.equal(instantOf('2026-12-18', '14:00', 'Asia/Kolkata').toISOString(), '2026-12-18T08:30:00.000Z');
  assert.equal(instantOf('2026-07-01', '09:00', 'America/New_York').toISOString(), '2026-07-01T13:00:00.000Z');
  assert.equal(instantOf('soon', '09:00'), null);
});
