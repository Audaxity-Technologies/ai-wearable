const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(
  fs.readFileSync(require.resolve('../src/actions/shareNotes.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
).outputText;

/** The module, on a phone that remembers what it was asked to do. */
function load({ phone = {}, takes = true } = {}) {
  const did = [];
  class Directory {
    constructor(...parts) { this.uri = parts.map((p) => p.uri ?? p).join('/'); this.exists = true; }
    delete() { did.push(['delete', this.uri]); }
    create() { did.push(['create', this.uri]); }
  }
  class File extends Directory {
    get contentUri() { return `content://${this.uri}`; }
  }
  const native = phone && {
    writeNotes: async (path, title, lines) => { did.push(['write', path, title, [...lines]]); },
    shareFile: (uri, mime) => { did.push(['send', mime]); return takes; },
    copyText: (text) => { did.push(['copy', text]); },
    ...phone,
  };
  const mocks = {
    'expo-file-system': { Directory, File, Paths: { cache: { uri: 'file:///cache' } } },
    'react-native': { Share: { share: async ({ message }) => { did.push(['text', message]); } } },
    '@/../modules/phone-actions': { phone: native },
  };
  const context = { exports: {}, require: (name) => mocks[name], decodeURIComponent, Error };
  vm.runInNewContext(compiled, context);
  return { ...context.exports, did };
}

const NOTES = {
  title: 'Kerala trip: plan',
  lines: [
    { kind: 'small', text: '24 Dec · 10:00' },
    { kind: 'text', text: 'We picked the dates.' },
    { kind: 'heading', text: 'Trains' },
    { kind: 'point', text: 'Book the night one' },
    { kind: 'point', text: 'खिड़की वाली सीट' },
  ],
};

test('as text it reads as notes do', () => {
  assert.equal(load().asText(NOTES), [
    'Kerala trip: plan', '24 Dec · 10:00', '', 'We picked the dates.', '',
    'Trains', '• Book the night one', '• खिड़की वाली सीट', '', 'Shared from Audaxity',
  ].join('\n'));
});

test('the PDF gets every line, and only the newest file is kept', async () => {
  const app = load();
  await app.sharePdf(NOTES);
  assert.deepEqual(app.did.map(([what]) => what), ['delete', 'create', 'write', 'send']);
  const [, path, title, lines] = app.did[2];
  assert.equal(path, '/cache/shared-notes/Kerala trip plan.pdf');
  assert.equal(title, 'Kerala trip: plan');
  assert.deepEqual(lines.map((l) => l[0]).join(''), 'sthpp');
  assert.equal(lines[4], 'pखिड़की वाली सीट');
});

test('it says so when no app can take a PDF', async () => {
  await assert.rejects(load({ takes: false }).sharePdf(NOTES), /No app/);
});

test('text is offered only where it arrives whole, or is all there is', () => {
  const long = { title: 'Lecture', lines: Array(100).fill({ kind: 'point', text: 'x'.repeat(40) }) };
  const app = load();
  assert.equal(app.canSharePdf, true);
  assert.equal(app.canShareText(NOTES), true);
  assert.equal(app.canShareText(long), false);
  const web = load({ phone: null });
  assert.equal(web.canSharePdf, false);
  assert.equal(web.canShareText(long), true);
});
