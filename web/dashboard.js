/* Display-only transforms. Scheduling and completion decisions stay in Python. */
(function (root) {
  'use strict';
  const zone = 'America/New_York';
  function dayOf(stamp) {
    const parts = new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(stamp));
    const get = type => parts.find(p => p.type === type).value;
    return `${get('year')}-${get('month')}-${get('day')}`;
  }
  function minuteOf(stamp) {
    const parts = new Intl.DateTimeFormat('en-US', { timeZone: zone, hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(new Date(stamp));
    return Number(parts.find(p => p.type === 'hour').value) * 60 + Number(parts.find(p => p.type === 'minute').value) + Number(parts.find(p => p.type === 'second').value) / 60;
  }
  function nextDay(day) {
    const d = new Date(`${day}T12:00:00Z`); d.setUTCDate(d.getUTCDate() + 1);
    return d.toISOString().slice(0, 10);
  }
  function onDay(item, day) {
    const a = dayOf(item.start), b = dayOf(item.end);
    if (a > day || b < day || (b === day && minuteOf(item.end) === 0)) return null;
    const start = a < day ? 0 : minuteOf(item.start), end = b > day ? 1440 : minuteOf(item.end);
    return end > start ? { ...item, from: start, to: end } : null;
  }
  function timelineItems(result, calendar, day) {
    const events = calendar && !calendar.stale && !calendar.error ? calendar.events || [] : [];
    const blocks = result?.plan?.blocks || [];
    const canceled = result?.calendar?.canceled_events || [];
    const items = events
      .filter(event => !canceled.some(e => e.title === event.title && e.start === event.start && e.end === event.end))
      .map(e => ({ ...e, kind: 'calendar', label: e.title }));
    blocks.forEach((b, index) => items.push({ ...b, kind: 'study', label: b.task, blockIndex: index }));
    const breaks = result?.plan?.breaks;
    if (breaks) {
      breaks.forEach(pause => items.push({ ...pause, kind: 'break', label: 'Break' }));
    } else {
      const windows = result?.calendar?.windows || [];
      for (let i = 1; i < blocks.length; i++) {
        const previous = blocks[i - 1], current = blocks[i];
        const sameWindow = windows.some(w => w.start <= previous.end && current.start <= w.end);
        if (sameWindow && new Date(current.start) > new Date(previous.end)) {
          items.push({ start: previous.end, end: current.start, kind: 'break', label: 'Break' });
        }
      }
    }
    return items.map(i => onDay(i, day)).filter(Boolean).sort((a, b) => a.from - b.from);
  }
  function upcomingUnfinished(result, sessionDay, now) {
    const lastDay = nextDay(sessionDay);
    const assignments = new Map((result.assignment_snapshot?.assignments || []).map(task => [task.id, task]));
    const dueSoon = [];
    for (const item of result.plan.unfinished) {
      const task = assignments.get(item.task_id);
      if (!task || item.remaining_minutes <= 0) continue;
      const day = task.due_at ? dayOf(task.due_at) : task.due_date;
      const cutoff = task.due_at ? Date.parse(task.due_at) : Infinity;
      if (day >= sessionDay && day <= lastDay && cutoff >= now) {
        dueSoon.push({ task, day, cutoff, minutes: item.remaining_minutes });
      }
    }
    dueSoon.sort((a, b) => a.day.localeCompare(b.day) || a.cutoff - b.cutoff);
    return dueSoon[0];
  }
  function aggregate(result) {
    const tasks = new Map();
    for (const b of result?.plan?.blocks || []) {
      const key = b.task_id;
      if (!tasks.has(key)) tasks.set(key, { id: key, task: b.task, minutes: 0, windows: [] });
      const t = tasks.get(key); t.minutes += b.minutes; t.windows.push(`${b.start}/${b.end}`);
    }
    return tasks;
  }
  function comparePlans(previous, current) {
    const before = aggregate(previous), after = aggregate(current), changes = [];
    const completed = new Set(current?.context?.completed_task_ids || []);
    for (const [id, task] of before) {
      const next = after.get(id);
      if (!next) changes.push({ kind: completed.has(id) ? 'reported-complete' : 'removed', task: task.task, before: task.minutes, after: 0 });
      else if (task.minutes !== next.minutes || JSON.stringify(task.windows) !== JSON.stringify(next.windows)) {
        changes.push({ kind: 'updated', task: task.task, before: task.minutes, after: next.minutes, moved: JSON.stringify(task.windows) !== JSON.stringify(next.windows) });
      }
    }
    for (const [id, task] of after) if (!before.has(id)) changes.push({ kind: 'added', task: task.task, before: 0, after: task.minutes });
    return changes;
  }
  const api = { dayOf, minuteOf, nextDay, timelineItems, upcomingUnfinished, comparePlans };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (root) root.TaskPilotDashboard = api;
})(typeof window === 'undefined' ? null : window);
