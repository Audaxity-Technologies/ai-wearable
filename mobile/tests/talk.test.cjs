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
const { EMPTY, step, liveAddress, opening } = context.exports;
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

const asked = (offer, state = 'ask') => ({ type: 'offer', state, offer, decision: 'approve',
  items: [{ title: 'Call the dentist', when: 'tomorrow at 2' }] });

test('the card shows what is being asked, and goes when it is settled', () => {
  const asking = run({ type: 'start' }, { type: 'ready' }, asked('a'));
  assert.equal(asking.offer.items[0].title, 'Call the dentist');
  assert.equal(step(asking, asked('a', 'tap')).offer.state, 'tap');
  const settled = step(asking, { type: 'decided', offer: 'a', decision: 'approve',
    done: ['Call the dentist'], failed: [] });
  assert.equal(settled.offer, null);
  assert.equal(settled.decided.done.length, 1);
});

test('news about an old card does not take away the new one', () => {
  const talk = run(asked('a'), asked('b'));
  assert.equal(step(talk, asked('a', 'gone')).offer.offer, 'b');
  assert.equal(step(talk, { type: 'decided', offer: 'a', decision: 'approve', done: [], failed: [] })
    .offer.offer, 'b');
});

test('nothing is left to press once the talk is over', () => {
  for (const end of [{ type: 'ended', reason: 'locked' }, { type: 'closed', why: 'done' }]) {
    const talk = [asked('a'), { type: 'who' }, end].reduce(step, EMPTY);
    assert.equal(talk.offer, null);
    assert.equal(talk.who, false);
  }
  assert.match(run({ type: 'ended', reason: 'locked' }).note, /locked/);
});

test('the opening message carries the proof only when there is one', () => {
  assert.deepEqual(JSON.parse(opening('t', null)), { token: 't', can: ['approvals', 'plan'] });
  assert.deepEqual(JSON.parse(opening('t', 'u', 'approvals')),
    { token: 't', unlock: 'u', can: ['approvals', 'plan'], about: 'approvals' });
});

test('asking about a day leaves a way to open it; a look before setting something does not', () => {
  const about = { type: 'plan', id: '1', date: '2030-01-14', days: 1, time: '16:00', minutes: null };
  assert.equal(step(EMPTY, about).day, '2030-01-14');
  assert.equal(step(EMPTY, { ...about, title: 'Dentist' }).day, null);
});
