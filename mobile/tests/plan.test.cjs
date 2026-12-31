const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ts = require('typescript');

function load(file, mocks = {}) {
  const compiled = ts.transpileModule(fs.readFileSync(require.resolve(file), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const context = { exports: {}, require: (name) => mocks[name], Date, Intl };
  vm.runInNewContext(compiled, context);
  return context.exports;
}
const plan = load('../src/plan/plan.ts', { '@/actions/when': load('../src/actions/when.ts') });

const at = (h, m = 0, day = 14) => new Date(2030, 0, day, h, m).getTime();
const MORNING = at(6);
const task = (title, time, extra = {}) => ({
  id: title, title, status: 'pending', side: 'mine', due_date: '2030-01-14', due_time: time,
  needs_clarification: false, duration_min: null, ...extra,
});
const event = (title, begin, end, extra = {}) => ({
  id: begin, title, begin, end, allDay: false, free: false, ours: false, ...extra,
});
const spans = (rows) => Array.from(rows, (g) => [g.start, g.end]);
const titles = (rows) => Array.from(rows, (e) => e.title);

test('an unknown length is an hour, and says it is a guess', () => {
  const [a, b] = plan.planEntries({ tasks: [task('Dentist', '16:00'), task('Gym', '18:00:00', { duration_min: 30 })] });
  assert.deepEqual([a.start, a.end, a.guessed], [at(16), at(17), true]);
  assert.deepEqual([b.start, b.end, b.guessed], [at(18), at(18, 30), false]);
});

test('only what takes your own time is on the plan', () => {
  const rows = plan.planEntries({
    tasks: [
      task('Theirs', '10:00', { side: 'theirs' }),
      task('Done', '10:00', { status: 'done' }),
      task('Unsure when', '10:00', { needs_clarification: true }),
      task('No hour', null),
      task('Mine', '10:00:00'),
      task('Nobody said', '11:00', { side: 'unattributed' }),
    ],
  });
  assert.deepEqual(titles(rows), ['Mine', 'Nobody said']);
});

test('a task and the calendar entry made from it are one thing', () => {
  const rows = plan.planEntries({
    tasks: [task('Dentist', '16:00'), task('Renamed since', '10:00')],
    events: [
      event('dentist ', at(16), at(16, 45)),
      { ...event('Old name', at(10), at(11), { ours: true }), id: 7 },
      event('Dentist', at(9), at(10)),
    ],
    links: { 7: 'Renamed since' },
  });
  assert.deepEqual(titles(rows), ['Dentist', 'Renamed since', 'Dentist']);
  // The calendar says 45 minutes, so nobody has to guess any more.
  assert.deepEqual([rows[2].end, rows[2].guessed, rows[2].inCalendar], [at(16, 45), false, true]);
  // Our own hour, put there because we had to put something, is still a guess.
  assert.equal(rows[1].guessed, true);
});

test('one meeting in two calendars is one meeting', () => {
  const twice = [event('Standup', at(9), at(10)), { ...event('Standup', at(9), at(10)), id: 5 }];
  assert.equal(plan.planEntries({ tasks: [], events: twice }).length, 1);
});

test('a reminder asked for aloud is there, unless a task already is', () => {
  const action = (id, extra) => ({
    id, title: id, type: 'calendar_event', status: 'executed', task_id: null,
    payload: { date: '2030-01-14', time: '10:00' }, ...extra,
  });
  const rows = plan.planEntries({
    tasks: [],
    actions: [action('Call mum'), action('Has a task', { task_id: 't' }), action('Said no', { status: 'rejected' }),
      action('Message', { type: 'message' }), action('No hour', { payload: { date: '2030-01-14' } })],
  });
  assert.deepEqual(titles(rows), ['Call mum']);
});

test('back to back is not a clash, a minute over is', () => {
  const rows = plan.planEntries({ tasks: [], events: [event('Standup', at(9), at(10))] });
  assert.equal(plan.clashesWith({ start: at(10), end: at(11) }, rows).length, 0);
  assert.equal(plan.clashesWith({ start: at(8), end: at(9) }, rows).length, 0);
  assert.equal(plan.clashesWith({ start: at(9, 59), end: at(11) }, rows).length, 1);
});

test('a thing never clashes with itself, or with time marked free', () => {
  const rows = plan.planEntries({
    tasks: [task('Dentist', '16:00')],
    events: [event('Holiday cover', at(15), at(18), { free: true }), event('Lunch', at(16), at(17))],
  });
  const found = (it) => titles(plan.clashesWith({ start: at(16), end: at(17), ...it }, rows));
  assert.deepEqual(found({ taskId: 'Dentist' }), ['Lunch']);
  assert.deepEqual(found({ title: 'DENTIST' }), ['Lunch']);
  assert.deepEqual(found({ key: rows.find((e) => e.title === 'Dentist').key }), ['Lunch']);
  // Two things sharing a name at different times are two things.
  assert.deepEqual(titles(plan.clashesWith({ start: at(16, 30), end: at(17), title: 'Dentist' }, rows)), ['Dentist', 'Lunch']);
});

test('gaps run through the day, around overlapping things', () => {
  const rows = plan.planEntries({
    tasks: [],
    events: [event('A', at(10), at(12)), event('B', at(11), at(11, 30)), event('C', at(12, 10), at(13))],
  });
  // Ten minutes between A and C is not somewhere to put anything.
  assert.deepEqual(spans(plan.gapsOn(rows, '2030-01-14', MORNING)), [[at(8), at(10)], [at(13), at(21)]]);
  assert.deepEqual(spans(plan.gapsOn([], '2030-01-14', MORNING)), [[at(8), at(21)]]);
  // Today only what is left of it, and nothing once it is over.
  assert.deepEqual(spans(plan.gapsOn(rows, '2030-01-14', at(13, 2))), [[at(13, 5), at(21)]]);
  assert.deepEqual(spans(plan.gapsOn(rows, '2030-01-14', at(22))), []);
});

test('early, late and overnight things stretch the day they are on', () => {
  const rows = plan.planEntries({ tasks: [], events: [event('Run', at(6), at(7)), event('Flight', at(22), at(3, 0, 15))] });
  assert.deepEqual(spans(plan.gapsOn(rows, '2030-01-14', at(1))), [[at(7), at(22)]]);
  assert.deepEqual(titles(plan.onDay(rows, '2030-01-15')), ['Flight']);
  assert.deepEqual(spans(plan.gapsOn(rows, '2030-01-15', at(1))), [[at(3, 0, 15), at(21, 0, 15)]]);
});

test('two other times: the next gap, and the same time another day', () => {
  const rows = plan.planEntries({
    tasks: [],
    events: [event('Review', at(16), at(17, 20)), event('Class', at(16, 0, 15), at(17, 0, 15))],
  });
  const wanted = { start: at(16), end: at(17) };
  assert.deepEqual(Array.from(plan.otherTimes(wanted, rows, { now: MORNING })), [at(17, 30), at(16, 0, 16)]);
  // Too late to fit today: two later days instead.
  const late = { start: at(20, 30), end: at(21, 30) };
  const busy = plan.planEntries({ tasks: [], events: [event('Dinner', at(20), at(22))] });
  assert.deepEqual(Array.from(plan.otherTimes(late, busy, { now: MORNING })), [at(20, 30, 15), at(20, 30, 16)]);
  // Never a time that has gone.
  assert.ok(Array.from(plan.otherTimes(wanted, rows, { now: at(18, 5) }))[0] === at(18, 15));
});

test('all-day events are read as dates, not as hours', () => {
  const holiday = event('Pongal', Date.UTC(2030, 0, 14), Date.UTC(2030, 0, 15), { allDay: true });
  assert.equal(plan.planEntries({ tasks: [], events: [holiday] }).length, 0);
  assert.equal(plan.allDayOn([holiday], '2030-01-14').length, 1);
  assert.equal(plan.allDayOn([holiday], '2030-01-13').length + plan.allDayOn([holiday], '2030-01-15').length, 0);
});

test('times and lengths read the way people say them', () => {
  assert.equal(plan.spanSaid({ start: at(16), end: at(17, 30) }), '4:00 – 5:30 pm');
  assert.equal(plan.spanSaid({ start: at(11), end: at(13) }), '11:00 am – 1:00 pm');
  assert.equal(plan.lengthSaid(90), '1 h 30 min');
  assert.equal(plan.lengthSaid(45), '45 min');
  assert.equal(plan.whenSaid(at(17), at(16), MORNING), '5:00 pm');
  assert.equal(plan.whenSaid(at(16, 0, 15), at(16), MORNING), 'Tomorrow, 4:00 pm');
});

// --- "am I free?" in words -----------------------------------------------

const say = load('../src/plan/say.ts', { './plan': plan, '@/actions/when': load('../src/actions/when.ts') });
const facts = (tasks, events = [], calendarOn = true) => ({
  entries: plan.planEntries({ tasks, events }), tasks, events, calendarOn,
});
const ask = (extra = {}) => ({ date: '2030-01-14', days: 1, time: null, minutes: null, ...extra });
const answer = (a, f, o = {}) => say.planAnswer(a, f, { now: MORNING, ...o });

test('an hour with nothing in it, and one with something', () => {
  const f = facts([task('Dentist', '16:00', { duration_min: 60 })]);
  assert.equal(answer(ask({ time: '11:00' }), f).text, 'Nothing is booked today at 11:00 am.');
  const busy = answer(ask({ time: '16:30' }), f);
  assert.equal(
    busy.text,
    'Today you have Dentist, 4:00 – 5:00 pm. Nothing is booked at 5:00 pm or tomorrow 4:30 pm.',
  );
  assert.equal(busy.overlaps, 'Dentist');
});

test('what is in the calendar is not named when it would leave the phone', () => {
  const f = facts([], [event('Therapy', at(16), at(16, 30)), event('Diwali', Date.UTC(2030, 0, 14), Date.UTC(2030, 0, 15), { allDay: true })]);
  for (const a of [ask({ time: '16:00' }), ask(), ask({ days: 3 }), ask({ time: '15:00', minutes: 240 })]) {
    for (const language of ['english', 'hinglish', 'hindi']) {
      const said = JSON.stringify(answer({ ...a, language }, f, { names: false }));
      assert.ok(!/Therapy|Diwali/.test(said), said);
    }
  }
  assert.match(answer(ask({ time: '16:00' }), f, { names: false }).text, /something in your calendar, 4:00 – 4:30 pm/);
  assert.match(answer(ask({ time: '16:00' }), f).text, /Therapy/);
});

test('a whole day: what is on, the gaps, and what has no hour', () => {
  const said = answer(ask(), facts([task('Dentist', '16:00', { duration_min: 60 }), task('Buy milk', null)])).text;
  assert.equal(
    said,
    'Today you have Dentist, 4:00 – 5:00 pm. Nothing is booked 8:00 am – 4:00 pm, 5:00 – 9:00 pm. ' +
      'Also for that day, with no time set: Buy milk.',
  );
  assert.equal(answer(ask({ date: '2030-01-15' }), facts([])).text, 'Nothing is booked tomorrow.');
});

test('a part of the day gives the gaps inside it only', () => {
  const said = answer(ask({ time: '17:00', minutes: 240 }), facts([task('Gym', '18:00', { duration_min: 60 })])).text;
  assert.equal(said, 'Today you have Gym, 6:00 – 7:00 pm. Nothing is booked 5:00 – 6:00 pm, 7:00 – 9:00 pm.');
});

test('several days are a line each, and a wanted length rules out short gaps', () => {
  const f = facts([task('Exam', '09:00', { duration_min: 600 })]);
  assert.deepEqual(answer(ask({ days: 2 }), f).text.split('\n'), [
    'Today: nothing booked 8:00 – 9:00 am, 7:00 – 9:00 pm.', 'Tomorrow: nothing booked.',
  ]);
  assert.match(answer(ask({ days: 2, minutes: 90 }), f).text, /^Today: nothing booked 7:00 – 9:00 pm\./);
});

test('it owns up to a missing calendar and to a time that has gone', () => {
  assert.match(answer(ask({ time: '11:00' }), facts([], [], false)).text, /Your calendar is not connected\.$/);
  assert.equal(answer(ask({ time: '09:00' }), facts([]), { now: at(12) }).text, 'That time has already passed.');
});

test('it never says free, and answers in the language of the question', () => {
  const f = facts([task('Dentist', '16:00')]);
  for (const language of ['english', 'hinglish', 'hindi']) {
    for (const a of [ask(), ask({ time: '11:00' }), ask({ time: '16:00' }), ask({ days: 7 })]) {
      assert.ok(!/\bfree\b|\bkhali\b/i.test(answer({ ...a, language }, f).text));
    }
  }
  assert.equal(answer(ask({ time: '11:00', language: 'hinglish' }), f).text, 'Aaj 11:00 am par kuch booked nahi hai.');
  assert.equal(answer(ask({ time: '11:00', language: 'hindi' }), f).text, 'आज 11:00 am पर कुछ बुक नहीं है।');
});

test('a thing being set is not in its own way', () => {
  const f = facts([task('Dentist', '16:00')]);
  assert.equal(answer(ask({ time: '16:00' }), f, { title: 'dentist' }).overlaps, null);
});

test('an answer is cut for the voice at a breath, and loses nothing', () => {
  const text = answer(ask({ days: 7 }), facts([task('Exam', '09:00')])).text;
  const parts = Array.from(say.spokenParts(text));
  assert.ok(parts.length > 1 && parts.every((p) => p.length <= 200));
  assert.equal(parts.join(' '), text.replace(/\n/g, ' '));
});

test('after a talk, the first new thing that lands on an old one', () => {
  const { entries } = facts([task('Dentist', '16:00'), task('Same', '10:00')]);
  const action = (title, time, extra = {}) => ({
    type: 'calendar_event', title, task_id: null, needs_clarification: false,
    payload: { date: '2030-01-14', ...(time ? { time } : {}) }, ...extra,
  });
  const found = plan.firstClash([action('No hour'), action('Same', '10:00'), action('Call', '16:30')], entries);
  assert.deepEqual([found.action.title, found.other.title], ['Call', 'Dentist']);
  for (const quiet of [
    action('Call', '16:30', { type: 'message' }), action('Call', '16:30', { needs_clarification: true }),
    action('Call', '18:00'),
  ]) {
    assert.equal(plan.firstClash([quiet], entries), null);
  }
});

test('a reminder asked for in Live can be opened, so it can be removed', () => {
  const action = {
    id: 'a1', type: 'calendar_event', status: 'executed', task_id: null, title: 'Call Rahul',
    payload: { date: '2030-01-14', time: '11:30', via: 'live' },
  };
  const [entry] = plan.planEntries({ tasks: [], actions: [action] });
  assert.equal(entry.action.id, 'a1');
  assert.equal(entry.task, undefined);
  // Removed is rejected, on the server, and off the plan.
  assert.equal(plan.planEntries({ tasks: [], actions: [{ ...action, status: 'rejected' }] }).length, 0);
});

test('removing takes only its own reminder and calendar entry along', async () => {
  const cancelled = [];
  const gone = [];
  const move = load('../src/actions/moveTask.ts', {
    'expo-notifications': {
      getAllScheduledNotificationsAsync: async () => [
        { identifier: 'action-a1', content: { data: { kind: 'task_due', route: '/tasks' } } },
        { identifier: 'action-a2', content: { data: { kind: 'task_due' } } },
        { identifier: 'action-a3', content: { data: { taskId: 't1' } } },
        { identifier: 'moved-t1', content: { data: { taskId: 't1' } } },
        { identifier: 'evening', content: { data: {} } },
      ],
      cancelScheduledNotificationAsync: async (id) => void cancelled.push(id),
    },
    'react-native': { Platform: { OS: 'android' } },
    './alarm': { alarmTimeFrom: () => null },
    './alarmDate': { clockCanRepresent: () => false },
    './calendar': { removeFromCalendar: async (it, at) => void gone.push([it.title, at.getTime()]) },
    './carryOut': { MORNING: { hour: 9, minute: 0 } },
    './when': load('../src/actions/when.ts'),
  });
  await move.followRemoval(move.timed({ id: 'a1', title: 'Call Rahul', payload: { date: '2030-01-14', time: '11:30' } }));
  assert.deepEqual(cancelled.splice(0), ['action-a1']);
  assert.deepEqual(gone, [['Call Rahul', at(11, 30)]]);

  // A task takes every reminder about it, whatever they are called.
  await move.followRemoval({ id: 't1', title: 'Gym', due_date: null, due_time: null });
  assert.deepEqual(cancelled.splice(0), ['action-a3', 'moved-t1']);

  // Removed elsewhere: asked about as what it is, and only what is gone goes.
  const asked = [];
  await move.silenceRemoved(async (id, kind) => {
    asked.push(`${kind} ${id}`);
    if (id === 't1') throw new Error('offline');
    return id === 'a2';
  });
  assert.deepEqual(asked, ['action a1', 'action a2', 'task t1', 'task t1']);
  assert.deepEqual(cancelled, ['action-a2']);
});
