const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(
  fs.readFileSync(require.resolve('../src/recording/drain.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
).outputText;

/** A phone with these files, a queue holding a row for each, and a server. */
function phone(ids) {
  const context = { exports: {}, Promise };
  vm.runInNewContext(compiled, context);
  const files = new Set(ids);
  const server = new Set();
  const status = Object.fromEntries(ids.map((id) => [id, 'pending']));
  const sent = [];
  const settle = (to) => async (id) => { if (status[id] !== 'uploaded') status[id] = to; };
  const pass = (over = {}) => context.exports.drain({
    rows: ids.filter((id) => ['pending', 'failed'].includes(status[id])).map((id) => ({ id, uri: id })),
    onPhone: (uri) => files.has(uri),
    onServer: async (row) => server.has(row.id),
    refused: (error) => error.refused === true,
    send: async (row) => {
      await new Promise((resolve) => setImmediate(resolve));
      if (!files.has(row.uri)) throw new Error('No such file');
      sent.push(row.id);
      server.add(row.id);
    },
    outbox: {
      markUploaded: async (id) => { status[id] = 'uploaded'; },
      markFailed: settle('failed'), markRejected: settle('rejected'), markLost: settle('lost'),
      deleteRecording: async (uri) => { files.delete(uri); },
    },
    ...over,
  });
  return { ...context.exports, pass, files, server, status, sent };
}

test('the lock screen and Home sending together send each piece once', async () => {
  const p = phone(['a', 'b', 'c']);
  await Promise.all([p.oneAtATime(() => p.pass()), p.oneAtATime(() => p.pass())]);
  assert.deepEqual(p.sent, ['a', 'b', 'c']);
  assert.deepEqual(p.status, { a: 'uploaded', b: 'uploaded', c: 'uploaded' });
});

test('asked for during a run, it runs once more, however many ask', async () => {
  const p = phone([]);
  let runs = 0;
  const work = async () => { runs += 1; await new Promise((resolve) => setImmediate(resolve)); };
  await Promise.all([1, 2, 3, 4].map(() => p.oneAtATime(work)));
  assert.equal(runs, 2);
  await p.oneAtATime(work);
  assert.equal(runs, 3);
});

test('a run that fails does not stop the next one', async () => {
  const p = phone(['a']);
  const failing = p.oneAtATime(async () => { throw new Error('no'); });
  const next = p.oneAtATime(() => p.pass());
  await assert.rejects(failing, /no/);
  await next;
  assert.equal(p.status.a, 'uploaded');
});

test('a queue already stuck behind a sent piece comes unstuck', async () => {
  const p = phone(['a', 'b']);
  p.status.a = 'failed';
  p.files.delete('a');
  p.server.add('a');
  await p.pass();
  assert.deepEqual(p.status, { a: 'uploaded', b: 'uploaded' });
  assert.deepEqual(p.sent, ['b']);
});

test('a piece gone from both places is lost, and holds nothing up', async () => {
  const p = phone(['a', 'b']);
  p.files.delete('a');
  await p.pass();
  assert.deepEqual(p.status, { a: 'lost', b: 'uploaded' });
});

test('when the server cannot say, a missing piece waits and the rest go', async () => {
  const p = phone(['a', 'b']);
  p.files.delete('a');
  await p.pass({ onServer: async () => { throw new Error('locked'); } });
  assert.deepEqual(p.status, { a: 'pending', b: 'uploaded' });
});

test('offline stops the pass and keeps every file', async () => {
  const p = phone(['a', 'b']);
  await p.pass({ send: async () => { throw new Error('offline'); } });
  assert.deepEqual(p.status, { a: 'failed', b: 'pending' });
  assert.deepEqual([...p.files], ['a', 'b']);
});

test('a refused piece is set aside, its file kept, and the rest go', async () => {
  const p = phone(['a', 'b']);
  await p.pass({ send: async (row) => { if (row.id === 'a') throw Object.assign(new Error('too long'), { refused: true }); } });
  assert.deepEqual(p.status, { a: 'rejected', b: 'uploaded' });
  assert.deepEqual([...p.files], ['a']);
});
