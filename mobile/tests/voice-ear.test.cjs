const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(fs.readFileSync(require.resolve('../src/voice/ear.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const context = { exports: {} };
vm.runInNewContext(compiled, context);
const ear = context.exports;

/** Plays [seconds, dB] pieces in tenths of a second; says when and how it ended. */
function play(...pieces) {
  const e = ear.newEar();
  const seen = new Set();
  let t = 0;
  for (const [seconds, db] of pieces) {
    for (let i = 0; i < seconds * 10; i++) {
      // Speech dips between words. A fan does not.
      const now = db !== undefined && db > -30 && i % 5 === 4 ? db - 14 : db;
      const heard = ear.hear(e, now, 0.1);
      t += 0.1;
      seen.add(heard);
      if (heard === 'done' || heard === 'nothing') return { heard, at: t, seen };
    }
  }
  return { heard: 'listening', at: t, seen };
}

test('a line read normally ends at the pause after it', () => {
  const { heard, at } = play([0.8, -60], [7, -18], [3, -60]);
  assert.equal(heard, 'done');
  assert.ok(at > 7.8 && at < 9, `ended at ${at}`);
});

test('a quick reader is not asked for more, only waited for', () => {
  const { heard, at } = play([4.5, -18], [5, -60]);
  assert.equal(heard, 'done');
  assert.ok(at >= 6 && at < 7, `ended at ${at}`);
});

test('a short word is not a line', () => {
  assert.notEqual(play([1, -18], [8, -60]).heard, 'done');
});

test('silence is said, then given up on', () => {
  const { heard, seen } = play([30, -60]);
  assert.equal(heard, 'nothing');
  assert.ok(seen.has('too-quiet'));
});

test('a dead microphone is silence', () => {
  const { heard, seen } = play([30, undefined]);
  assert.equal(heard, 'nothing');
  assert.ok(seen.has('too-quiet'));
  assert.equal(play([1, -160], [7, -18], [3, -160]).heard, 'done');
});

test('a fan is not a voice, and a voice over a fan is', () => {
  assert.equal(play([30, -38]).heard, 'nothing');
  assert.equal(play([1, -38], [7, -12], [3, -38]).heard, 'done');
});

test('a room with no quiet in it still ends', () => {
  const { heard, at } = play([20, -15]);
  assert.equal(heard, 'done');
  assert.ok(at < 12, `ended at ${at}`);
});

test('three lines are past what the server needs', () => {
  assert.ok(ear.LINE_SECONDS * 3 >= 15);
});

test('only the recording the server named is asked for again', () => {
  assert.equal(ear.badLine('Recording 2: That was too quiet.', 3), 1);
  assert.equal(ear.badLine('Audaxity is starting up.', 3), null);
  assert.equal(ear.badLine('Recording 9: x', 3), null);
  assert.equal(ear.plainReason('Recording 2: That was too quiet.'), 'That was too quiet.');
});
