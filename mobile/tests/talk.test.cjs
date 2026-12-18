const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(
  fs.readFileSync(require.resolve('../src/talk/conversation.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
).outputText;
const context = { exports: {}, Set };
vm.runInNewContext(compiled, context);
const { EMPTY, step, liveAddress } = context.exports;
const run = (...messages) => messages.reduce(step, EMPTY);
const said = (role, text) => ({ type: 'transcript', role, text });

test('words join into one bubble until the turn ends', () => {
  const talk = run({ type: 'start' }, { type: 'ready' }, said('you', 'Kal kya'),
    said('you', ' hai?'), said('audaxity', 'Dentist'), { type: 'turn_complete' },
    said('audaxity', 'Aur?'));
  assert.deepEqual(Array.from(talk.lines, (l) => l.text), ['Kal kya hai?', 'Dentist', 'Aur?']);
});

test('sources belong to the last question and are listed once', () => {
  const source = { kind: 'task', id: '1' };
  const one = run(said('you', 'a'), { type: 'sources', sources: [source] },
    { type: 'sources', sources: [source] }, said('audaxity', 'b'));
  assert.equal(one.sources.length, 1);
  const next = [{ type: 'turn_complete' }, said('you', 'c')].reduce(step, one);
  assert.equal(next.sources.length, 0);
});

test('the server says why it ended and closing does not overwrite it', () => {
  const talk = run({ type: 'start' }, { type: 'ended', reason: 'quiet' },
    { type: 'closed', why: 'server', detail: '' });
  assert.match(talk.note, /quiet/);
  assert.equal(talk.phase, 'ended');
  assert.equal(run({ type: 'closed', why: 'done' }).note, null);
});

test('the address keeps its host, port and security', () => {
  assert.equal(liveAddress('http://10.0.0.2:8000/'), 'ws://10.0.0.2:8000/v1/live');
  assert.equal(liveAddress('https://x.in'), 'wss://x.in/v1/live');
});
