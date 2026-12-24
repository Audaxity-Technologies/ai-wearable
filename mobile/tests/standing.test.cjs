const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

function load(file, mocks = {}) {
  const js = ts.transpileModule(fs.readFileSync(require.resolve(file), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const context = { exports: {}, require: (name) => mocks[name], decodeURIComponent, Error, Date, Map };
  vm.runInNewContext(js, context);
  return context.exports;
}
const plain = (value) => JSON.parse(JSON.stringify(value));

const s = load('../src/profile/standing.ts');
const day = (date, talks = 0, done = 0, approved = 0, asked = 0) => ({ date, talks, done, approved, asked });
// Thursday 24 December 2026; the grid starts on a Monday, 52 weeks earlier.
const YEAR = { grid_from: '2025-12-22', today: '2026-12-24', days: [day('2026-12-24', 1), day('2025-12-22', 9)] };

test('the year is whole weeks and stops at today', () => {
  const weeks = s.weeksOf(YEAR, 53);
  assert.equal(weeks.length, 53);
  assert.deepEqual(plain(weeks[0].days[0]), { date: '2025-12-22', level: 4 });
  assert.deepEqual(plain(weeks[52].days[3]), { date: '2026-12-24', level: 1 });
  assert.equal(weeks[52].days[4], null);
  assert.ok(weeks.slice(0, 52).every((w) => w.days.every(Boolean)));
});

test('a short grid is the latest weeks, not the first', () => {
  const weeks = s.weeksOf(YEAR, 18);
  assert.equal(weeks.length, 18);
  assert.equal(weeks[17].days[3].date, '2026-12-24');
});

test('every month is named once and no two names touch', () => {
  const weeks = s.weeksOf(YEAR, 53);
  const at = weeks.flatMap((w, i) => (w.month ? [i] : []));
  assert.ok(at.every((n, i) => i === 0 || n - at[i - 1] >= 3));
  const names = weeks.map((w) => w.month).filter(Boolean);
  assert.equal(names[0], 'Jan'); // the last days of December have no room
  for (const month of ['Feb', 'Jun', 'Nov']) assert.equal(names.filter((n) => n === month).length, 1);
});

test('totals are said the way a person would', () => {
  assert.equal(s.spoken(20), '1 minute');
  assert.equal(s.spoken(43 * 60), '43 minutes');
  assert.equal(s.spoken(3600), '1 hour');
  assert.equal(s.spoken(12.9 * 3600), '12 hours');
  assert.equal(s.dayLine(undefined), 'Nothing here');
  assert.equal(s.dayLine(day('2026-12-24', 2, 1, 0, 1)), '2 talks · 1 done · 1 question');
  assert.equal(s.knownAs({ talks_mostly: 'night', since: '2026-12-14' }), 'Night owl, here since Dec 2026');
  assert.equal(s.knownAs({ talks_mostly: null, since: '2026-12-14' }), 'Here since Dec 2026');
});

function sharing({ phone, takes = true } = {}) {
  const did = [];
  class Directory {
    constructor(...parts) { this.uri = parts.map((p) => p.uri ?? p).join('/'); this.exists = true; }
    delete() { did.push('delete'); }
    create() { did.push('create'); }
  }
  class File extends Directory { get contentUri() { return `content://${this.uri}`; } }
  const native = phone ?? {
    savePicture: async (id, path) => { did.push(['picture', id, path]); },
    shareFile: (uri, mime) => { did.push(['send', mime]); return takes; },
  };
  const out = load('../src/actions/shareCard.ts', {
    'expo-file-system': { Directory, File, Paths: { cache: { uri: 'file:///cache' } } },
    'react-native': { Share: { share: async ({ message }) => { did.push(['text', message]); } } },
    '@/../modules/phone-actions': { phone: native },
  });
  return { ...out, did };
}

test('the card goes out as a picture, and the last one is removed first', async () => {
  const { shareCard, did } = sharing();
  await shareCard('profile-card', 'words');
  assert.deepEqual(plain(did), [
    'delete', 'create', ['picture', 'profile-card', '/cache/shared-card/Audaxity card.png'], ['send', 'image/png'],
  ]);
});

test('an older build sends words, and a refusal is not silent', async () => {
  const old = sharing({ phone: { shareFile: () => true } });
  await old.shareCard('profile-card', 'words');
  assert.deepEqual(plain(old.did), [['text', 'words']]);
  await assert.rejects(sharing({ takes: false }).shareCard('x', 'words'));
});
