const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

const compiled = ts.transpileModule(
  fs.readFileSync(require.resolve('../src/actions/waiting.ts'), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } },
).outputText;

/** The module, with a phone, a store and an alarm clock that remember. */
function load({ os = 'android', states = ['active'] } = {}) {
  const set = [];
  let at = 0;
  const AppState = { get currentState() { return states[Math.min(at++, states.length - 1)]; } };
  const mocks = {
    'react-native': { AppState, Platform: { OS: os } },
    zustand: {
      create: (make) => {
        let state;
        const store = {
          getState: () => state,
          setState: (next) => { state = { ...state, ...(typeof next === 'function' ? next(state) : next) }; },
        };
        state = make(store.setState);
        return store;
      },
    },
    './carryOut': { carryOut: async (a, how) => { set.push([a.id, how.calendar]); return [`Set ${a.id}.`]; } },
  };
  const context = {
    exports: {}, require: (name) => mocks[name], Promise,
    setTimeout: (f) => setImmediate(f),
  };
  vm.runInNewContext(compiled, context);
  return { ...context.exports, set };
}

function server(rows, { google = false, taken = [] } = {}) {
  const told = [];
  return {
    told,
    toCarryOut: async () => rows,
    googleStatus: async () => ({ connected: google }),
    claimAction: async (id, again) => {
      if (taken.includes(id) && !again) return false;
      taken.push(id);
      return true;
    },
    actionCarried: async (id, result) => void told.push([id, result]),
  };
}
const row = (id, carry = 'waiting') => ({ id, title: id, carry });

test('each is set once, and the server is told what happened', async () => {
  const app = load();
  const api = server([row('a'), row('b')]);
  await Promise.all([app.carryOutWaiting(api), app.carryOutWaiting(api)]);
  await app.carryOutWaiting(api); // A second look finds them claimed.
  assert.deepEqual(app.set.map(([id]) => id), ['a', 'b']);
  assert.deepEqual(api.told, [['a', 'Set a.'], ['b', 'Set b.']]);
});

test('one another phone took is left to it', async () => {
  const app = load();
  await app.carryOutWaiting(server([row('a'), row('b')], { taken: ['a'] }));
  assert.deepEqual(app.set.map(([id]) => id), ['b']);
});

test('one that was taken and never finished is asked about, not repeated', async () => {
  const app = load();
  const api = server([row('a', 'claimed')], { taken: ['a'] });
  await app.carryOutWaiting(api);
  assert.equal(app.set.length, 0);
  assert.equal(app.useCarried.getState().unsure.length, 1);
  await app.setItAgain(api, row('a', 'claimed'));
  assert.equal(app.set.length, 1);
  assert.equal(app.useCarried.getState().unsure.length, 0);
});

test('nothing is taken while the app is behind another one, or in a browser', async () => {
  const behind = load({ states: ['background'] });
  const api = server([row('a')]);
  await behind.carryOutWaiting(api);
  assert.equal(behind.set.length + api.told.length, 0);
  const web = load({ os: 'web' });
  await web.carryOutWaiting(api);
  assert.equal(web.set.length, 0);
});

test('a connected Google Calendar is not written to twice', async () => {
  const app = load();
  await app.carryOutWaiting(server([row('a')], { google: true }));
  assert.deepEqual(app.set, [['a', false]]);
});
