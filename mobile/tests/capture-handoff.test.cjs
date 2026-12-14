const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');
const context = { exports: {} };
vm.runInNewContext(ts.transpileModule(
  fs.readFileSync(require.resolve('../src/recording/captureHandoff.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS } },
).outputText, context);
const { importCaptureReceipts } = context.exports;

test('a failed SQLite commit never acknowledges native audio', async () => {
  const acknowledgements = [];
  await assert.rejects(importCaptureReceipts([{ id: 'a' }], async () => {
    throw new Error('disk full');
  }, (id) => acknowledgements.push(id)), /disk full/);
  assert.deepEqual(acknowledgements, []);
});

test('a crash after commit can replay the stable ID without creating a duplicate', async () => {
  const committed = new Set();
  const enqueue = async (receipt) => { committed.add(receipt.id); };
  const receipts = [{ id: 'a' }, { id: 'b' }];
  await assert.rejects(importCaptureReceipts(receipts, enqueue, () => { throw new Error('bridge lost'); }));
  assert.deepEqual([...committed], ['a']);
  const acknowledged = [];
  await importCaptureReceipts(receipts, enqueue, (id) => {
    assert.equal(committed.has(id), true);
    acknowledged.push(id);
  });
  assert.deepEqual([...committed], ['a', 'b']);
  assert.deepEqual(acknowledged, ['a', 'b']);
});
