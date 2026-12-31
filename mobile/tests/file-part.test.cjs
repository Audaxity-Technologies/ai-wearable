// Sends a recording through the code Expo's `fetch` really uses on a phone.
// The browser build has another one, so trying it there proves nothing.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

function load(file, extra = {}) {
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const context = { exports: {}, Uint8Array, TextEncoder, Blob, encodeURIComponent, ...extra };
  vm.runInNewContext(code, context);
  return context.exports;
}

const src = path.join(__dirname, '../src');
const { filePart } = load(path.join(src, 'api/filePart.ts'));
const { convertFormDataAsync } = load(
  path.join(__dirname, '../node_modules/expo/src/winter/fetch/convertFormData.ts'),
  { require: () => ({ blobToArrayBufferAsync: (blob) => blob.arrayBuffer() }) },
);
/** The phone's form: whatever is appended is handed over as it is. */
const form = (...parts) => ({ entries: () => parts });

test('a recording goes out with its name, its type and every byte', async () => {
  const sound = Uint8Array.from([0, 255, 13, 10, 7]);
  const { body } = await convertFormDataAsync(
    form(['files', filePart(sound, 'clip0.m4a', 'audio/m4a')], ['durations', '8']), 'B');
  const sent = Buffer.from(body);
  const head = 'content-disposition: form-data; name="files"; filename="clip0.m4a"\r\ncontent-type: audio/m4a\r\n\r\n';
  const at = sent.indexOf(head);
  assert.ok(at > 0, sent.toString('latin1'));
  assert.deepEqual([...sent.subarray(at + head.length, at + head.length + 5)], [...sound]);
  assert.ok(sent.includes('name="durations"\r\n\r\n8\r\n--B--'));
});

test('the usual React Native file is refused, so nothing may use it', async () => {
  await assert.rejects(
    convertFormDataAsync(form(['file', { uri: 'file:///a.m4a', name: 'a.m4a', type: 'audio/m4a' }])),
    /Unsupported/,
  );
  const files = fs.readdirSync(src, { recursive: true }).filter((f) => /\.tsx?$/.test(f));
  const bad = files.filter((f) =>
    /\.append\(\s*[^,]+,\s*\{\s*uri\b/.test(fs.readFileSync(path.join(src, f), 'utf8')));
  assert.deepEqual(bad, []);
});
