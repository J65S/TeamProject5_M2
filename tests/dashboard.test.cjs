const test = require('node:test');
const assert = require('node:assert/strict');
const { dayOf, nextDay, timelineItems, upcomingUnfinished, comparePlans } = require('../web/dashboard.js');
const block = (id, minutes, start, end) => ({ task_id: id, task: id, course: 'Course', minutes, start, end });
const b1 = block('Reading', 45, '2026-11-17T10:30:00-05:00', '2026-11-17T11:15:00-05:00');
const b2 = block('Graphs', 20, '2026-11-17T11:25:00-05:00', '2026-11-17T11:45:00-05:00');
const result = { plan: { blocks: [b1, b2] }, calendar: { windows: [{ start: b1.start, end: b2.end }] } };

test('calendar dates use Eastern time instead of the browser zone', () => {
  assert.equal(dayOf('2026-11-17T02:00:00Z'), '2026-11-16');
  assert.equal(nextDay('2026-12-31'), '2027-01-01');
});
test('timeline shows checked blocks, real events and only actual inter-block breaks', () => {
  const cal = { events: [{ title: 'Class', start: '2026-11-17T09:00:00-05:00', end: '2026-11-17T10:15:00-05:00' }] };
  const original = JSON.stringify({ result, cal });
  const items = timelineItems(result, cal, '2026-11-17');
  assert.equal(items.filter(i => i.kind === 'study').length, 2);
  assert.equal(items.find(i => i.kind === 'break').to - items.find(i => i.kind === 'break').from, 10);
  assert.equal(items.find(i => i.kind === 'calendar').label, 'Class');
  assert.equal(JSON.stringify({ result, cal }), original);
});
test('busy gaps between separate windows are not presented as study breaks', () => {
  const later = block('Graphs', 20, '2026-11-17T17:15:00-05:00', '2026-11-17T17:35:00-05:00');
  const split = { plan: { blocks: [b1, later] }, calendar: { windows: [{ start: b1.start, end: b1.end }, { start: later.start, end: later.end }] } };
  assert.equal(timelineItems(split, null, '2026-11-17').filter(i => i.kind === 'break').length, 0);
});
test('all-day events are clipped to the selected day and midnight is exclusive', () => {
  const cal = { events: [{ title: 'Away', start: '2026-11-17T00:00:00-05:00', end: '2026-11-18T00:00:00-05:00' }] };
  assert.equal(timelineItems(null, cal, '2026-11-17')[0].to, 1440);
  assert.equal(timelineItems(null, cal, '2026-11-18').length, 0);
});
test('stale or unavailable snapshots never fabricate free-time commitments', () => {
  const cal = { stale: true, events: [{ title: 'Old', start: b1.start, end: b1.end }] };
  assert.deepEqual(timelineItems(null, cal, '2026-11-17'), []);
  assert.deepEqual(timelineItems(null, { error: 'Unavailable' }, '2026-11-17'), []);
});
test('comparison shows changed durations and date moves', () => {
  const changed = { plan: { blocks: [b1, { ...b2, minutes: 5, end: '2026-11-17T11:30:00-05:00' }] } };
  const diff = comparePlans(result, changed);
  assert.equal(diff.length, 1); assert.equal(diff[0].task, 'Graphs'); assert.equal(diff[0].before, 20); assert.equal(diff[0].after, 5);
  const moved = { plan: { blocks: [{ ...b1, start: '2026-11-18T08:00:00-05:00', end: '2026-11-18T08:45:00-05:00' }] } };
  assert.equal(comparePlans({ plan: { blocks: [b1] } }, moved)[0].moved, true);
});
test('completion labels require explicit reported-completion context', () => {
  assert.equal(comparePlans(result, { plan: { blocks: [b2] }, context: { completed_task_ids: ['Reading'] } })[0].kind, 'reported-complete');
  assert.equal(comparePlans(result, { plan: { blocks: [b2] } })[0].kind, 'removed');
});
test('same allocations do not create fake changes after a budget update', () => {
  assert.deepEqual(comparePlans({ ...result, minutes: 180 }, { ...result, minutes: 120 }), []);
  assert.deepEqual(comparePlans({ plan: { blocks: [] } }, { plan: { blocks: [] } }), []);
});

test('deadline note follows the earliest upcoming unfinished assignment after a replan', () => {
  const day = '2026-12-07';
  const now = Date.parse('2026-12-07T09:30:00-05:00');
  const assignment_snapshot = { assignments: [
    { id: 'past', due_at: '2026-12-07T09:00:00-05:00' },
    { id: 'reading', due_at: '2026-12-08T17:00:00-05:00' },
    { id: 'graphs', due_date: '2026-12-08' },
    { id: 'later', due_date: '2026-12-09' },
  ] };
  const unfinished = [
    { task_id: 'past', remaining_minutes: 12 },
    { task_id: 'graphs', remaining_minutes: 50 },
    { task_id: 'reading', remaining_minutes: 20 },
    { task_id: 'later', remaining_minutes: 90 },
  ];
  const next = entries => upcomingUnfinished({ assignment_snapshot, plan: { unfinished: entries } }, day, now);
  assert.equal(next(unfinished).minutes, 20);
  assert.equal(next(unfinished.filter(item => item.task_id !== 'reading')).task.id, 'graphs');
  assert.equal(next(unfinished.filter(item => ['past', 'later'].includes(item.task_id))), undefined);
});
