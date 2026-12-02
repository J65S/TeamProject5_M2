'use strict';
const $ = (id) => document.getElementById(id);
const state = { data: null, calendarMode: 'demo', source: 'demo', conversation: {}, busy: false, generation: 0, records: [], startedAt: new Date().toISOString(), calendarSnapshot: null, planResult: null, previousPlan: null, revision: 0, viewDay: null, focusBlock: 0 };
const dashboard = window.TaskPilotDashboard;

function node(tag, className, text) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
}
function duration(minutes) {
  const hours = Math.floor(minutes / 60), rest = minutes % 60;
  return [hours ? `${hours}h` : '', rest ? `${rest}m` : ''].filter(Boolean).join(' ') || '0m';
}
function prettyDate(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
}
async function api(path, payload, timeout = 15000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(path, { method: payload === undefined ? 'GET' : 'POST',
      headers: payload === undefined ? {} : { 'Content-Type': 'application/json' },
      body: payload === undefined ? undefined : JSON.stringify(payload), signal: controller.signal });
    const data = await response.json();
    if (!response.ok) {
      const error = new Error(data.error || 'That didn’t work. Please try again.');
      error.conversation = data.conversation;
      throw error;
    }
    return data;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('That took too long. Try again or ask your facilitator for help.');
    if (error instanceof TypeError) throw new Error('TaskPilot isn’t connected. Ask your facilitator to restart the local app.');
    throw error;
  } finally { clearTimeout(timer); }
}
function saveFile(name, content, type) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const anchor = node('a');
  anchor.href = url; anchor.download = name; document.body.append(anchor); anchor.click(); anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function assistantMessage(text, label = 'Study planner') {
  const outer = node('article', 'assistant-message');
  const avatar = node('span', 'assistant-avatar', '✧'); avatar.setAttribute('aria-hidden', 'true');
  const body = node('div', 'assistant-body');
  const heading = node('div', 'assistant-label', 'TaskPilot');
  heading.append(node('span', 'engine-label', label));
  const prose = node('div', 'assistant-text');
  text.split(/\n\s*\n/).forEach(paragraph => {
    const p = node('p');
    paragraph.split(/(\*\*[^*]+\*\*)/g).forEach(part => p.append(part.startsWith('**') && part.endsWith('**') ? node('strong', '', part.slice(2, -2)) : document.createTextNode(part)));
    prose.append(p);
  });
  body.append(heading, prose); outer.append(avatar, body);
  $('conversation').append(outer);
  scrollConversation();
  return body;
}
function renderPlan(body, result) {
  const plan = result.plan;
  if (!plan) return;
  if (plan.blocks.length) {
    const blocks = node('div', 'answer-plan');
    plan.blocks.forEach((block, index) => {
      const row = node('div', 'answer-block');
      const main = node('div', 'block-main');
      main.append(node('strong', '', block.task), node('small', '', `${block.course} · Due ${deadlineLabel(block)}`));
      if (block.first_step) main.append(node('small', '', 'First step: ' + block.first_step));
      const unfinished = plan.unfinished.find((task) => task.task_id === block.task_id);
      main.append(node('span', 'block-state', unfinished ? `Work on it for ${duration(block.minutes)} · ${duration(unfinished.remaining_minutes)} still needed` : `Estimated to finish in ${duration(block.minutes)}`));
      if (block.overdue) main.append(node('span', 'answer-warning', 'Past-due: check whether this still needs to be done.'));
      row.append(node('span', 'block-number', index + 1), main, node('span', 'block-time', `${block.start ? clockRange(block) : `${block.start_minute}–${block.start_minute + block.minutes} min`}`));
      blocks.append(row);
    });
    body.append(blocks);
  }
  const remaining = result.answer_facts?.remaining_work_minutes ??
    plan.unfinished.reduce((sum, task) => sum + task.remaining_minutes, 0);
  const estimate = node('p', 'work-estimate');
  estimate.append(node('strong', '', 'Estimated work left after this session'),
    node('span', '', `${duration(remaining)} across assignments if you follow this plan.`));
  body.append(estimate);
  body.append(node('p', 'answer-meta', `Based on ${state.source === 'demo' ? 'fictional example assignments' : 'your project syllabus files'}. Earliest deadlines first. Calendar blocks use Eastern time when shown.`));
  const download = node('button', 'download-answer', '↓ Save this plan');
  if (plan.blocks.some(b => b.start)) {
    const ics = node('button', 'download-answer', '＋ Download calendar blocks (.ics)');
    ics.addEventListener('click', () => saveCalendar(plan)); body.append(ics);
  }
  download.addEventListener('click', () => saveFile(`TaskPilot-plan-${plan.as_of}.txt`, result.text, 'text/plain;charset=utf-8'));
  body.append(download);
  (result.warnings || []).forEach((warning) => body.append(node('p', 'answer-warning', warning)));
}
async function sendQuestion(message) {
  if (state.busy || !state.data || !message.trim()) return;
  const generation = state.generation;
  const eveningStart = $('pref-evening').value;
  const prefs = {evening_start_hour: eveningStart === '' ? null : Number(eveningStart), start_hour: Number($('pref-start').value), end_hour: Number($('pref-end').value), buffer: Number($('pref-buffer').value), block_minutes: Number($('pref-block').value), break_minutes: Number($('pref-break').value)};
  state.busy = true; $('send-button').disabled = true;
  syncControls();
  $('conversation').append(node('div', 'user-message', message));
  $('question').value = '';
  $('chat-status').textContent = 'Waiting for the AI agents to interpret your request and check the calendar…';
  scrollConversation();
  const record = { asked_at: new Date().toISOString(), question: message, source: state.source, calendar_mode: state.calendarMode, preferences: prefs, previous_minutes: state.conversation.context?.minutes ?? null };
  state.records.push(record); $('save-chat').disabled = false;
  const started = performance.now();
  const progress = setInterval(() => { if (generation === state.generation) $('chat-status').textContent = `Waiting for AI reply · ${Math.floor((performance.now()-started)/1000)} seconds`; },1000);
  try {
    const { conversation, ...result } = await api('/api/chat', {
      message, source: state.source, as_of: state.data.today, calendar_mode: state.calendarMode,
      preferences: prefs, conversation: state.conversation,
    }, 190000);
    record.response_ms = Math.round(performance.now() - started); record.result = result;
    if (generation !== state.generation) return;
    state.conversation = conversation;
    if (result.plan) {
      state.previousPlan = state.planResult; state.planResult = result; state.revision += 1; state.focusBlock = 0;
      state.viewDay = result.plan.blocks[0] ? dashboard.dayOf(result.plan.blocks[0].start) : result.context?.day || state.data.today;
      $('board-notice').hidden = true; renderDashboard();
      if (result.calendar?.availability_status==='no_opening') showBoardNotice(result.calendar.explanation);
      $('presentation-status').textContent = `Plan updated. ${duration(result.plan.scheduled_minutes)} of proposed focused study.`;
    } else if (result.kind === 'plan') {
      showBoardNotice(result.calendar?.notice || 'This request did not produce a verified schedule. Any previous proposal is shown for reference.');
    } else {
      // Clarifications and acknowledgments must stay visible in presentation
      // mode, where the full conversation is deliberately collapsed.
      showBoardNotice(result.answer);
    }
    const label = {
      ai_cached_confirmation: 'AI · plan confirmation',
      verified_plan_summary: 'Plan summary',
    }[result.engine] || `AI · ${result.model || 'two agents'}`;
    const body = assistantMessage(result.chat_reply, label);
    if (result.plan || result.calendar) {
      const details = node('details','plan-details'); details.append(node('summary','', 'View study blocks & calendar details'));
      renderPlan(details, result); renderCalendarDetails(details, result); body.append(details);
    }
    renderExtras(body, result);
    $('chat-status').textContent = '';
    scrollConversation();

  } catch (error) {
    record.error = error.message; record.response_ms = Math.round(performance.now() - started);
    if (generation === state.generation) {
      if (error.conversation) state.conversation = error.conversation;
      assistantMessage(error.message, 'Connection issue'); showBoardNotice('The new request did not complete. Your last proposal is still shown; it has not been updated.');
      $('question').value = message;
      $('chat-status').textContent = 'Your question is back in the box so you can try again.';
    }
  } finally {
    clearInterval(progress); state.busy = false; syncControls();
    if (generation === state.generation) {
      // Returning focus in a desktop chat should not move the page or steal
      // focus from a control the user moved to while the reply was loading.
      if (document.activeElement === document.body && !matchMedia('(pointer: coarse)').matches &&
          !document.body.classList.contains('presentation-mode')) $('question').focus({ preventScroll: true });
    }
  }
}
function resetConversation() {
  state.generation += 1; state.conversation = {}; state.records = []; state.startedAt = new Date().toISOString();
  $('conversation').replaceChildren(); $('question').value = '';
  $('chat-status').textContent = ''; $('save-chat').disabled = true;
  $('presentation-status').textContent='';
  state.planResult = null; state.previousPlan = null; state.revision = 0; state.focusBlock = 0; state.viewDay = state.data?.today || null;
  $('board-notice').hidden = true; renderDashboard();
}
function renderAssignments() {
  $('assignment-list').replaceChildren();
  const demo = state.source === 'demo';
  $('source-title').textContent = demo ? 'December demo assignments' : state.source === 'syllabi-relative' ? 'Text-file interview week' : 'December 1–7 text files';
  $('source-summary').textContent = `${state.data.assignments.length} ${demo ? 'fictional assignments, ready to try' : 'records, including completed work'}`;
  $('source-description').textContent = demo ? 'These fictional assignments have fixed deadlines from December 8–19, 2026.' : state.source === 'syllabi-relative' ? 'The text-file demo offsets are anchored to the conversation date. Original December dates remain in the snapshot for comparison. Progress and deadlines are fictional.' : 'All fixed dates in these text files fall in December 1–7, 2026. Descriptions and progress values are fictional demonstration data, not your Canvas records.';
  state.data.assignments.forEach((task) => {
    const row = node('li'), title = node('div', '', task.task), due = node('div', 'assignment-due', deadlineLabel(task));
    title.append(node('small', '', `${task.course} · ${(task.status || 'not_started').replaceAll('_',' ')}`));
    if (task.description) title.append(node('small','',task.description)); due.append(node('small', '', `${duration(task.estimated_minutes)}${task.overdue ? ' · past-due' : ''}`)); row.append(title, due); $('assignment-list').append(row);
  });
  if (!state.data.assignments.length) $('assignment-list').append(node('li', 'empty-workspace', 'No valid assignments found. Ask your facilitator to review the source files.'));
}
async function loadWorkspace() {
  state.data = null; $('send-button').disabled = true; $('source').disabled = true;
  $('page-error').hidden = true;
  try {
    const workspace = await api('/api/workspace');
    state.data = state.source === 'demo' ? workspace.data : await api(state.source === 'syllabi-relative' ? '/api/assignments-relative' : '/api/assignments');
    state.viewDay = state.data.today;
    renderAssignments(); syncControls(); await loadCalendar();
  } catch (error) { $('page-error').textContent = error.message; $('page-error').hidden = false; }
  finally { $('source').disabled = false; }
}
function scrollConversation() {
  fitChatToViewport(false);
  const conversation = $('conversation');
  conversation.scrollTop = conversation.scrollHeight;
}
const viewport = window.visualViewport;
function fitChatToViewport(revealComposer) {
  const height = viewport?.height || window.innerHeight;
  const conversation = $('conversation');
  const atLatest = conversation.scrollTop + conversation.clientHeight >= conversation.scrollHeight - 2;
  document.documentElement.style.setProperty('--chat-viewport-height', `${height}px`);
  const panel = document.querySelector('.chat-panel');
  document.documentElement.style.setProperty('--chat-panel-top', `${panel.getBoundingClientRect().top + window.scrollY}px`);
  if (atLatest) conversation.scrollTop = conversation.scrollHeight;
  if (!revealComposer || document.activeElement !== $('question')) return;
  const form = $('chat-form').getBoundingClientRect();
  const bottom = (viewport?.offsetTop || 0) + height;
  if (form.bottom > bottom - 12) window.scrollBy(0, form.bottom - bottom + 12);
}
viewport?.addEventListener('resize', () => fitChatToViewport(true));
window.addEventListener('resize', () => fitChatToViewport(true));
fitChatToViewport();
$('question').addEventListener('focus', () => {
  if (matchMedia('(pointer: coarse)').matches) fitChatToViewport(true);
});
$('chat-form').addEventListener('submit', (event) => { event.preventDefault(); sendQuestion($('question').value.trim()); });
$('question').addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if ($('chat-form').reportValidity()) sendQuestion($('question').value.trim()); } });
document.querySelectorAll('[data-question]').forEach((button) => button.addEventListener('click', () => sendQuestion(button.dataset.question)));
$('new-chat').addEventListener('click', () => { resetConversation(); $('question').focus(); });
$('source').addEventListener('change', async () => { state.source = $('source').value; resetConversation(); await loadWorkspace(); });
$('save-chat').addEventListener('click', () => {
  saveFile(`TaskPilot-conversation-${new Date().toISOString().replace(/[:.]/g, '-')}.json`, JSON.stringify({
    format: 'taskpilot-interview-transcript-v1', started_at: state.startedAt, exported_at: new Date().toISOString(),
    source: state.source, initial_assignment_snapshot: state.data, records: state.records,
    note: 'Observed interactions only. AI answer evidence is included per reply. Task success, user feedback, consent, and participant details must be recorded separately. Failed requests have no substitute answer.'
  }, null, 2), 'application/json');
});
loadWorkspace();

function clockRange(block) {
  const fmt = {hour:'numeric',minute:'2-digit',timeZone:'America/New_York'};
  return `${new Date(block.start).toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'America/New_York'})} · ${new Date(block.start).toLocaleTimeString('en-US',fmt)}–${new Date(block.end).toLocaleTimeString('en-US',fmt)}`;
}
function renderCalendarDetails(body, result) {
  if (result.calendar) {
    const cal = result.calendar;
    const info = node('div','calendar-insight');
    info.append(node('strong','',cal.mode === 'demo' ? 'Demo calendar · 9:30 AM simulated' : cal.mode === 'manual' ? 'Manual availability · Google conflicts not checked' : '◷ Google Calendar · read-only snapshot'));
    info.append(node('p','',cal.notice || cal.explanation || 'No calendar window selected.'));
    if (cal.synced_at && cal.mode === 'personal') info.append(node('small','',`Last refreshed ${new Date(cal.synced_at).toLocaleString()} · primary calendar only`));
    if (cal.windows?.length) {
      info.append(node('p','', cal.mode==='manual' ? 'Manual planning hours (Google conflicts not checked):' : 'Checked study openings:'));
      cal.windows.forEach(w => info.append(node('div','window-chip',clockRange(w))));
    }
    body.append(info);
  }
}
function renderExtras(body, result) {
  if (result.follow_up) body.append(node('p','follow-up',result.follow_up));
  const actions = node('div','next-questions');
  (result.suggestions || []).forEach(question => {
    const button = node('button','',question+' ↗'); button.addEventListener('click',()=>sendQuestion(question)); actions.append(button);
  }); body.append(actions);
  if (result.calendar?.availability_status==='no_opening' && result.calendar.next_opening) {
    const day=dashboard.dayOf(result.calendar.next_opening.start);
    const button=node('button','',`Try ${prettyDate(day)} instead ↗`);
    button.addEventListener('click',()=>sendQuestion(`I have ${result.minutes} minutes on ${day}. Generate my study schedule.`));
    actions.append(button);
  }
}
function setCalendarMode(mode) {
  const draft=$('question').value;
  state.calendarMode=mode; state.calendarSnapshot=null; resetConversation();
  $('question').value=draft;
  for (const name of ['demo','personal','manual']) {
    $(`${name}-mode`).classList.toggle('selected',mode===name);
    $(`${name}-mode`).setAttribute('aria-pressed',String(mode===name));
  }
  $('mode-status').textContent=mode==='demo' ? 'Demo calendar · 9:30 AM simulated' : mode==='manual' ? 'Google conflicts not checked' : 'Read-only snapshot';
  $('refresh-calendar').hidden=mode!=='personal';
  $('refresh-status').textContent='';
  $('calendar-status').textContent='Loading the selected calendar…';
  if (state.data) renderAssignments();
  loadCalendar();
}
$('demo-mode').addEventListener('click',()=>setCalendarMode('demo'));
$('personal-mode').addEventListener('click',()=>setCalendarMode('personal'));
$('manual-mode').addEventListener('click',()=>setCalendarMode('manual'));
$('refresh-calendar').addEventListener('click',async()=>{
  $('refresh-calendar').disabled=true; $('refresh-status').textContent='Refreshing…';
  try { const r=await api('/api/calendar/refresh',{},180000); $('refresh-status').textContent=`Refreshed ${r.event_count} events. Ask a new question to use them.`; await loadCalendar(); }
  catch(e) { $('refresh-status').textContent=e.message; }
  finally { $('refresh-calendar').disabled=false; }
});
function saveCalendar(plan) {
  const stamp = iso => new Date(iso).toISOString().replace(/[-:]/g,'').replace(/\.\d{3}/,'');
  const escape = text => text.replace(/\\/g,'\\\\').replace(/\n/g,'\\n').replace(/,/g,'\\,').replace(/;/g,'\\;');
  const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//TaskPilot//Study Plan//EN'];
  plan.blocks.filter(b=>b.start).forEach((b,i)=>lines.push('BEGIN:VEVENT',`UID:${Date.now()}-${i}@taskpilot.local`,`DTSTAMP:${stamp(new Date().toISOString())}`,`DTSTART:${stamp(b.start)}`,`DTEND:${stamp(b.end)}`,`SUMMARY:${escape('Study: '+b.task)}`,'END:VEVENT'));
  lines.push('END:VCALENDAR'); saveFile('TaskPilot-study-blocks.ics',lines.join('\r\n')+'\r\n','text/calendar');
}

function deadlineLabel(task) {
  return task.due_at ? new Date(task.due_at).toLocaleString('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZone:task.timezone || 'America/New_York',timeZoneName:'short'}) : prettyDate(task.due_date);
}

function syncControls() {
  const disabled = state.busy || !state.data;
  $('send-button').disabled = disabled;
  document.querySelectorAll('[data-question]').forEach(b => { b.disabled = disabled; });
  $('demo-mode').disabled = state.busy; $('personal-mode').disabled = state.busy; $('manual-mode').disabled=state.busy;
  $('source').disabled = state.busy;
}
async function loadCalendar() {
  if (!state.data) return;
  const generation = state.generation, mode = state.calendarMode;
  $('calendar-status').textContent = 'Loading calendar…';
  try {
    const snapshot = await api(`/api/calendar?mode=${encodeURIComponent(mode)}&as_of=${encodeURIComponent(state.data.today)}`);
    if (generation !== state.generation || mode !== state.calendarMode) return;
    state.calendarSnapshot = snapshot;
  } catch (e) {
    if (generation !== state.generation || mode !== state.calendarMode) return;
    state.calendarSnapshot = { error: e.message };
  }
  renderDashboard();
  const cal=state.calendarSnapshot;
  let status = cal?.error || '';
  if (!status && mode === 'manual') {
    status = 'Include your available time and start time, for example “I have one hour tomorrow after 6 PM.”';
  }
  if (!status && mode === 'personal') {
    const refresh = cal?.refresh_configured
      ? 'Refresh Google Calendar or switch to Manual availability.'
      : 'Refresh credentials are missing. See docs/CALENDAR_SETUP.md or switch to Manual availability.';
    if (cal?.stale) status = `Google snapshot is out of date. ${refresh}`;
    else if (!cal?.refresh_configured) status = refresh;
  }
  $('calendar-status').textContent = status;
}
function showBoardNotice(text) { $('board-notice').textContent = text; $('board-notice').hidden = false; }
function clock(stamp) { return new Date(stamp).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', timeZone: 'America/New_York' }); }
function svgNode(tag, attributes = {}, text) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  Object.entries(attributes).forEach(([key, value]) => el.setAttribute(key, String(value)));
  if (text !== undefined) el.textContent = text;
  return el;
}
function courseColor(course) { return [...course].reduce((n, c) => n + c.charCodeAt(0), 0) % 3; }
function renderTimeline() {
  const container = $('timeline'); container.replaceChildren();
  const day = state.viewDay || state.data?.today;
  if (!day) { container.append(node('p', 'timeline-empty', 'Loading your day…')); return; }
  $('timeline-date').textContent = prettyDate(day);
  const cal = state.calendarSnapshot;
  const items = dashboard.timelineItems(state.planResult, cal, day);
  const svg = svgNode('svg', { viewBox: '0 0 1000 250', role: 'group', 'aria-label': `${prettyDate(day)} in Eastern time: calendar commitments and proposed study blocks` });
  const startHour = Math.floor(items.reduce((minute, item) => Math.min(minute, item.from), 8 * 60) / 60);
  const endHour = Math.ceil(items.reduce((minute, item) => Math.max(minute, item.to), 22 * 60) / 60);
  const left = 96, width = 880;
  const x = minute => left + (minute - startHour * 60) / ((endHour - startHour) * 60) * width;
  svg.append(svgNode('rect', { x: left, y: 64, width, height: 64, rx: 12, class: 'lane-background' }), svgNode('rect', { x: left, y: 156, width, height: 64, rx: 12, class: 'lane-background study-lane' }));
  for (let hour = startHour; hour <= endHour; hour += 2) {
    const pos = x(hour * 60);
    svg.append(svgNode('line', { x1: pos, x2: pos, y1: 44, y2: 228, class: 'timeline-grid' }), svgNode('text', { x: pos, y: 30, 'text-anchor': 'middle', class: 'hour-label' }, `${hour % 12 || 12}${hour % 24 < 12 ? 'a' : 'p'}`));
  }
  svg.append(svgNode('text', { x: 8, y: 100, class: 'lane-label' }, 'EVENTS'), svgNode('text', { x: 8, y: 192, class: 'lane-label' }, 'STUDY'));
  for (const item of items) {
    const a = x(item.from), w = x(item.to) - a, isStudy = item.kind === 'study';
    const y = item.kind === 'calendar' ? 72 : 164;
    const group = svgNode('g', { class: `timeline-item ${item.kind}`, ...(isStudy ? { tabindex: '0', role: 'button', 'aria-label': `${item.label}, ${clock(item.start)} to ${clock(item.end)}. Show task details.` } : {}) });
    group.append(svgNode('title', {}, `${item.label} · ${clock(item.start)}–${clock(item.end)}`));
    group.append(svgNode('rect', { x: a, y, width: w, height: 48, rx: item.kind === 'break' ? 4 : 9, class: isStudy ? `course-${courseColor(item.course || '')}` : `${item.kind}-band` }));
    if (isStudy) {
      if (w < 12) group.append(svgNode('rect', { x: a - (12 - w) / 2, y, width: 12, height: 48, class: 'study-hit-area' }));
      if (w >= 18) group.append(svgNode('text', { x: a + w / 2, y: y + 30, 'text-anchor': 'middle', class: 'study-number' }, String(item.blockIndex + 1)));
      const choose = () => { state.focusBlock = item.blockIndex; renderInsight(); renderTaskButtons(); };
      group.addEventListener('click', choose);
      group.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } });
    } else if (item.kind === 'calendar' && w > 40) {
      const count = Math.max(3, Math.floor((w - 18) / 9));
      const label = item.label.length > count ? item.label.slice(0, count - 1) + '…' : item.label;
      group.append(svgNode('text', { x: a + 9, y: y + 29, class: 'event-label' }, label));
    }
    svg.append(group);
  }
  if (cal?.simulated_now && dashboard.dayOf(cal.simulated_now) === day) {
    const pos = x(dashboard.minuteOf(cal.simulated_now));
    svg.append(svgNode('line', { x1: pos, x2: pos, y1: 48, y2: 228, class: 'demo-clock-line' }));
    svg.append(svgNode('text', { x: pos + 6, y: 244, class: 'demo-clock-label' }, '9:30 AM'));
  }
  container.append(svg);
  if (state.planResult?.context?.timing_requested) {
    const first = svg.querySelector('.timeline-item.study');
    if (first) {
      const block = first.getBoundingClientRect();
      const viewport = container.getBoundingClientRect();
      if (block.left < viewport.left || block.right > viewport.right) {
        container.scrollLeft += block.left - viewport.left - 16;
      }
    }
  }
  const study = items.filter(i => i.kind === 'study');
  $('timeline-note').textContent = study.length
    ? 'Select a study block for its next step.'
    : state.planResult ? 'No study blocks for this day.' : '';
  $('view-today').setAttribute('aria-pressed', String(day === state.data?.today));
  $('view-tomorrow').setAttribute('aria-pressed', String(day === dashboard.nextDay(state.data?.today || day)));
}
function renderTaskButtons() {
  const list = $('plan-task-list'); list.replaceChildren();
  (state.planResult?.plan?.blocks || []).forEach((block, index) => {
    if (dashboard.dayOf(block.start) !== state.viewDay) return;
    const button = node('button', `task-chip course-chip-${courseColor(block.course || '')}`);
    button.type = 'button'; button.setAttribute('aria-pressed', String(index === state.focusBlock));
    button.append(node('span', 'task-index', index + 1), node('span', '', block.task), node('small', '', `${clock(block.start)}–${clock(block.end)} · ${duration(block.minutes)}`));
    button.addEventListener('click', () => {
      state.focusBlock = index;
      renderInsight();
      list.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
      button.setAttribute('aria-pressed', 'true');
    }); list.append(button);
  });
}
function renderInsight() {
  const result = state.planResult, block = result?.plan?.blocks[state.focusBlock];
  const sessionDay = result?.context?.day || result?.plan?.as_of;
  const now = result?.calendar?.simulated_now ? Date.parse(result.calendar.simulated_now) : Date.now();
  const due = result?.plan?.available_minutes > 0 && sessionDay && dashboard.upcomingUnfinished(result, sessionDay, now);
  const note = $('deadline-note');
  note.hidden = !due;
  note.textContent = due
    ? `${due.task.task} is due ${deadlineLabel(due.task)}. This plan leaves about ${duration(due.minutes)} unfinished. Set aside time before the deadline.`
    : '';
  const reasons = $('task-reasons'); reasons.replaceChildren();
  if (!block) {
    $('insight-heading').textContent = result ? 'No study blocks scheduled' : '';
    $('insight-step').textContent = result?.plan?.available_minutes === 0
      ? 'No study time is available for this session.'
      : result ? 'No study blocks were allocated. You can ask about a different window.' : '';
    return;
  }
  $('insight-heading').textContent = block.task;
  $('insight-step').textContent = block.first_step || 'The source does not include a first-step note. Ask TaskPilot to help you break this task down.';
  const task = result.assignment_snapshot?.assignments.find(t => t.id === block.task_id);
  const facts = [['Why this task?', `Deadline-first allocation · due ${deadlineLabel(block)}`], ['This block', `${clock(block.start)}–${clock(block.end)} · ${duration(block.minutes)}`], ['Course', block.course]];
  if (task) facts.push(['Estimated work', `${duration(task.estimated_minutes)} before this proposed session`]);
  facts.forEach(([label, value]) => { reasons.append(node('dt', '', label), node('dd', '', value)); });
}
function renderComparison() {
  const previous = state.previousPlan, current = state.planResult;
  $('plan-comparison').hidden = !previous || !current;
  if (!previous || !current) return;
  $('revision-label').textContent = `Proposal ${String(state.revision - 1).padStart(2, '0')} → ${String(state.revision).padStart(2, '0')}`;
  const summary = $('comparison-summary'); summary.replaceChildren();
  for (const [label, result] of [['BEFORE', previous], ['NOW', current]]) {
    const cell = node('div'); cell.append(node('small', '', label), node('strong', '', `${duration(result.minutes)} available`), node('span', '', `${duration(result.plan.scheduled_minutes)} focus · ${result.plan.blocks[0] ? prettyDate(dashboard.dayOf(result.plan.blocks[0].start)) : 'no blocks'}`)); summary.append(cell);
  }
  const list = $('comparison-list'); list.replaceChildren();
  const changes = dashboard.comparePlans(previous, current);
  changes.forEach(change => {
    const row = node('li');
    const labels = { added: 'Added', removed: 'Not in this proposal', 'reported-complete': 'Reported complete', updated: 'Adjusted' };
    row.append(node('span', `change-tag ${change.kind}`, labels[change.kind]), node('strong', '', change.task), node('small', '', change.kind === 'updated' ? `${duration(change.before)} → ${duration(change.after)}${change.moved ? ' · timing updated' : ''}` : change.kind === 'reported-complete' ? 'Based on your report' : duration(change.after || change.before)));
    list.append(row);
  });
  if (!changes.length) list.append(node('li', 'unchanged-note', 'The scheduled blocks are unchanged. The updated time budget is reflected above.'));
}
function renderDashboard() {
  const result = state.planResult, plan = result?.plan;
  $('plan-stats').hidden = !plan;
  $('next-step').hidden = !plan;
  $('stat-focus').textContent = plan ? duration(plan.scheduled_minutes) : '—';
  $('stat-breaks').textContent = plan ? duration(plan.break_minutes || 0) : '—';
  $('stat-unused').textContent = plan ? duration(plan.unused_minutes) : '—';
  renderTimeline(); renderInsight(); renderTaskButtons(); renderComparison();
}
async function setPresentation(enabled) {
  document.body.classList.toggle('presentation-mode', enabled);
  $('presentation-toggle').setAttribute('aria-pressed', String(enabled));
  $('presentation-toggle').textContent = enabled ? '⤡ Exit presentation' : '⛶ Present';
  $('presentation-status').textContent = enabled ? 'Presentation layout enabled. Press Escape to exit.' : 'Presentation layout closed.';
  if (!enabled && document.fullscreenElement) await document.exitFullscreen().catch(() => {});
}
$('presentation-toggle').addEventListener('click', () => setPresentation(!document.body.classList.contains('presentation-mode')));
$('fullscreen-toggle').addEventListener('click', async () => {
  if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
  else {
    try { await document.documentElement.requestFullscreen(); }
    catch (_) { $('presentation-status').textContent = 'Fullscreen is unavailable. The presentation layout is still active.'; }
  }
});
document.addEventListener('fullscreenchange', () => {
  $('fullscreen-toggle').textContent = document.fullscreenElement ? '⤡ Windowed' : '⛶ Fullscreen';
});
document.addEventListener('keydown', event => { if (event.key === 'Escape' && document.body.classList.contains('presentation-mode')) setPresentation(false); });
$('view-today').addEventListener('click', () => { if (state.data) { state.viewDay = state.data.today; renderTimeline(); renderTaskButtons(); } });
$('view-tomorrow').addEventListener('click', () => { if (state.data) { state.viewDay = dashboard.nextDay(state.data.today); renderTimeline(); renderTaskButtons(); } });
