"""Read-only calendar snapshots and deterministic, deadline-aware free windows."""
from datetime import datetime, time, timedelta
import json
import re
from zoneinfo import ZoneInfo
from .paths import PROJECT_ROOT
from .workload import deadline_at, completed_ids, blocking_dependencies

CALENDAR_FILE = PROJECT_ROOT / '.local' / 'calendar.json'
DEMO_CALENDAR_FILE = PROJECT_ROOT / 'data' / 'demo_calendar.json'
ZONE = ZoneInfo('America/New_York')


def preferences(value=None):
    value = {} if value is None else value
    if not isinstance(value, dict):
        raise ValueError('Study preferences must be an object.')
    result = dict(start_hour=8, end_hour=22, buffer=15, break_minutes=10, block_minutes=50)
    for key in result:
        if key in value:
            result[key] = value[key]
        if isinstance(result[key], bool) or not isinstance(result[key], int):
            raise ValueError('Study preferences must be whole numbers.')
    if not 0 <= result['start_hour'] < result['end_hour'] <= 24:
        raise ValueError('Choose study hours between 0 and 24, with an end after the start.')
    if not 0 <= result['buffer'] <= 120 or not 0 <= result['break_minutes'] <= 60 or not 15 <= result['block_minutes'] <= 120:
        raise ValueError('Use a 0–120 minute buffer, 0–60 minute break, and 15–120 minute focus block.')
    evening_start = value.get('evening_start_hour', 20)
    if evening_start is not None and (type(evening_start) is not int or not 0 <= evening_start <= 23):
        raise ValueError('Choose an evening start hour between 0 and 23, or leave it blank.')
    result['evening_start_hour'] = evening_start
    return result


def calendar_snapshot(mode, today=None):
    today = today or datetime.now(ZONE).date()
    if mode == 'demo':
        with DEMO_CALENDAR_FILE.open() as source:
            sample = json.load(source)
        def event(title, day, start, end):
            d = today + timedelta(days=day)
            return dict(title=title, start=datetime.combine(d, time.fromisoformat(start), ZONE).isoformat(), end=datetime.combine(d, time.fromisoformat(end), ZONE).isoformat())
        now = datetime.combine(today, time(9, 30), ZONE)
        return dict(timezone=str(ZONE), mode='demo', simulated_now=now.isoformat(), synced_at=now.isoformat(),
                    coverage_start=datetime.combine(today, time(), ZONE).isoformat(),
                    coverage_end=datetime.combine(today+timedelta(days=7), time(), ZONE).isoformat(),
                    label=sample['label'], description=sample['description'],
                    busy_day=(today+timedelta(days=2)).isoformat(),
                    events=[event(e['title'],e['day_offset'],e['start'],e['end']) for e in sample['events']])
    if mode == 'manual':
        now = datetime.now(ZONE)
        return dict(timezone=str(ZONE), mode='manual', synced_at=now.isoformat(),
                    coverage_start=datetime.combine(today,time(),ZONE).isoformat(),
                    coverage_end=datetime.combine(today+timedelta(days=8),time(),ZONE).isoformat(),
                    events=[], description='Manual availability only. Google Calendar conflicts have not been checked.')
    if mode != 'personal':
        raise ValueError('Choose personal, demo or manual calendar mode.')
    try:
        result = json.loads(CALENDAR_FILE.read_text())
        ZoneInfo(result['timezone'])
        for key in ('synced_at','coverage_start','coverage_end'):
            if datetime.fromisoformat(result[key]).tzinfo is None:
                raise ValueError('Calendar timestamps need timezones.')
        if datetime.fromisoformat(result['coverage_end']) <= datetime.fromisoformat(result['coverage_start']):
            raise ValueError('Invalid calendar coverage.')
        for e in result['events']:
            if not isinstance(e['title'],str) or datetime.fromisoformat(e['start']).tzinfo is None or datetime.fromisoformat(e['end']).tzinfo is None or datetime.fromisoformat(e['end']) <= datetime.fromisoformat(e['start']):
                raise ValueError('Invalid calendar event.')
        result['mode'] = 'personal'
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return dict(mode='personal', error='Google Calendar snapshot is missing or invalid. Refresh Google Calendar, use the demo, or choose Manual availability to plan without checking Google conflicts.')


def free_windows(calendar, prefs, now):
    zone = ZoneInfo(calendar['timezone'])
    lower = max(now, datetime.fromisoformat(calendar['coverage_start']))
    upper = min(now + timedelta(days=7), datetime.fromisoformat(calendar['coverage_end']))
    busy = []
    for e in calendar['events']:
        start, end = datetime.fromisoformat(e['start']), datetime.fromisoformat(e['end'])
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError('Calendar events need explicit timezones.')
        busy.append((start - timedelta(minutes=prefs['buffer']), end + timedelta(minutes=prefs['buffer'])))
    windows = []
    for day in range(8):
        d = lower.astimezone(zone).date() + timedelta(days=day)
        start = max(lower, datetime.combine(d, time(prefs['start_hour']), zone))
        end_of_day = datetime.combine(d + timedelta(days=1), time(), zone) if prefs['end_hour'] == 24 else datetime.combine(d, time(prefs['end_hour']), zone)
        end = min(upper, end_of_day)
        if end <= start:
            continue
        cursor = start
        for a, b in sorted(busy):
            if b <= cursor or a >= end:
                continue
            if a > cursor:
                windows.append([cursor, min(a, end)])
            cursor = max(cursor, b)
        if cursor < end:
            windows.append([cursor, end])
    return windows


def enrich_answer(result, data, mode='demo', prefs=None, now=None, message='', freshness_now=None,
                  max_windows=1, day=None, end_by=None, calendar=None, offer_other_days=True):
    prefs = preferences(prefs)
    if calendar is None:
        calendar = calendar_snapshot(mode, datetime.fromisoformat(data['today']).date())
    result['suggestions'] = ['What’s due tomorrow?', 'I have 30 minutes. Help me start small.', 'I have two hours. Can I finish everything?']
    result['follow_up'] = 'Would a shorter session or a longer study window work better for you?'
    result['calendar'] = {k: calendar[k] for k in ('mode', 'synced_at', 'timezone', 'simulated_now') if k in calendar}
    if 'error' in calendar:
        result['calendar']['notice'] = calendar['error']
        return result
    now = now or (datetime.fromisoformat(calendar['simulated_now']) if mode == 'demo' else datetime.now(ZONE))
    if mode == 'personal' and ((freshness_now or now) - datetime.fromisoformat(calendar['synced_at']) > timedelta(hours=24) or now >= datetime.fromisoformat(calendar['coverage_end'])):
        result['calendar']['notice'] = 'Calendar snapshot is stale. Refresh it before relying on free-time suggestions.'
        return result
    anchor_reason = ''
    if re.search(r'\bafter\s+(?:my\s+)?(?:work|class|shift|last event)\b', message, re.I):
        phrase = re.search(r'\bafter\s+(?:my\s+)?(work|class|shift|last event)\b', message, re.I)[1].lower()
        matching = [e for e in calendar['events'] if datetime.fromisoformat(e['end']).astimezone(ZONE).date() == now.astimezone(ZONE).date() and
                    (phrase == 'last event' or re.search('class' if phrase == 'class' else 'work|shift', e['title'], re.I))]
        if not matching:
            result.update(kind='clarification', plan=None, answer='Which event on your calendar is your work or class commitment? I won’t guess from an unfamiliar event title. You can also set your earliest study hour below.', follow_up='What hour are you free after that commitment?')
            return result
        event = max(matching, key=lambda e:e['end'])
        now = max(now, datetime.fromisoformat(event['end']))
        anchor_reason = f"You asked to study after {event['title']}, which ends at {datetime.fromisoformat(event['end']).strftime('%I:%M %p')}. "
    # Apply the budget across openings on the selected day only.
    all_windows=free_windows(calendar,prefs,now)
    day = day or now.astimezone(ZONE).date().isoformat()
    windows = [(a, min(b, end_by) if end_by else b) for a, b in all_windows
               if a.astimezone(ZONE).date().isoformat() == day and (end_by is None or a < end_by)]
    result['calendar']['windows'] = [dict(start=a.isoformat(), end=b.isoformat()) for a, b in windows]
    current = [e for e in calendar['events'] if datetime.fromisoformat(e['start']) <= now < datetime.fromisoformat(e['end'])]
    context = ('Using your manual availability; Google Calendar conflicts have not been checked. ' if mode=='manual' else anchor_reason or (f"You’re currently busy with {current[0]['title']}. " if current else 'I checked the calendar’s busy windows. '))
    result['calendar']['explanation'] = context + f"I leave {prefs['buffer']} minutes around events and keep study time between {prefs['start_hour']:02}:00 and {prefs['end_hour']:02}:00."
    if not windows and result.get('minutes') != 0:
        result['calendar']['availability_status']='no_opening'
        result['calendar']['explanation']+=f" No study opening exists on {day} within the requested window. A requested time budget is not free calendar time; no work is scheduled on that day."
        later = next(((a, b) for a, b in all_windows if a.astimezone(ZONE).date().isoformat() > day), None)
        if later and offer_other_days:
            a, b = later
            result['calendar']['next_opening']=dict(start=a.isoformat(),end=b.isoformat())
            result['calendar']['explanation']+=f" The next known opening is {a.strftime('%a, %b %d at %I:%M %p')}–{b.strftime('%I:%M %p')} ({calendar['timezone']}). This is an alternative day, not a scheduled session. Assignments already past their deadline cannot be placed there."
    if not result.get('plan'):
        if result.get('kind') == 'clarification':
            result['answer'] += '\n\n' + result['calendar']['explanation']
            result['follow_up'] = 'How long would you like your study session to be?'
        return result
    plan = result['plan']
    blocks, breaks, remaining, budget, elapsed = [], [], [], result['minutes'], 0
    session_start = windows[0][0] if windows else None
    session_end = min(windows[0][1], session_start + timedelta(minutes=budget)) if windows else None
    slots = [[a, min(b, a+timedelta(minutes=budget)), False] for a,b in windows[:max_windows]]
    elapsed_clock = 0
    blocked = []
    # Within the same deadline, start with the smaller estimate so tie ordering
    # does not depend on an assignment's alphabetical name.
    completed = completed_ids(data)
    for task in sorted(data['assignments'], key=lambda t: (deadline_at(t), t['estimated_minutes'], t['id'])):
        if task['id'] in completed:
            continue
        deps = blocking_dependencies(task, data)
        if deps:
            blocked.append(dict(task_id=task['id'], task=task['task'], dependencies=deps))
            remaining.append(dict(task_id=task['id'], task=task['task'], remaining_minutes=task['estimated_minutes']))
            continue
        needed = task['estimated_minutes']
        deadline = deadline_at(task)
        for slot in slots:
            while needed and elapsed_clock < budget:
                pause = prefs['break_minutes'] if slot[2] else 0
                start = slot[0] + timedelta(minutes=pause)
                available = int((min(slot[1], deadline)-start).total_seconds()//60)
                allocated = min(needed, prefs['block_minutes'], available, budget-elapsed_clock-pause)
                if allocated < 1 or (not task.get('can_split', True) and allocated < needed):
                    break
                end = start + timedelta(minutes=allocated)
                if pause:
                    breaks.append(dict(start=slot[0].isoformat(), end=start.isoformat(), minutes=pause))
                blocks.append(dict(task_id=task['id'], task=task['task'], course=task['course'], due_date=task['due_date'], overdue=task['overdue'], start_minute=elapsed_clock+pause, minutes=allocated, start=start.isoformat(), end=end.isoformat(), due_at=task.get('due_at'), timezone=task.get('timezone'), first_step=task.get('first_step', '')))
                slot[0], slot[2] = end, True
                needed -= allocated
                elapsed += allocated
                elapsed_clock += allocated+pause
        if needed:
            remaining.append(dict(task_id=task['id'], task=task['task'], remaining_minutes=needed))
    blocks.sort(key=lambda b: datetime.fromisoformat(b['start']))
    breaks.sort(key=lambda b: datetime.fromisoformat(b['start']))
    elapsed_before = 0
    pauses = {b['end']: b['minutes'] for b in breaks}
    for block in blocks:
        elapsed_before += pauses.get(block['start'], 0)
        block['start_minute'] = elapsed_before
        elapsed_before += block['minutes']
    split = sum(bool(slot[2]) for slot in slots) > 1
    plan.update(blocks=blocks, breaks=breaks, unfinished=remaining, scheduled_minutes=elapsed,
                elapsed_minutes=elapsed_clock, break_minutes=elapsed_clock-elapsed,
                unused_minutes=budget-elapsed_clock, blocked=blocked,
                session_limit_start=session_start.isoformat() if session_start else None,
                session_limit_end=session_end.isoformat() if session_end else None,
                shorter_window=sum(int((b-a).total_seconds()//60) for a,b in windows[:max_windows]) < budget,
                split_confirmed=split,
                calendar_span_minutes=int((datetime.fromisoformat(blocks[-1]['end'])-datetime.fromisoformat(blocks[0]['start'])).total_seconds()//60) if blocks else 0)
    if plan['unused_minutes']:
        calendar_info = result['calendar']
        if calendar_info.get('availability_status') == 'no_opening':
            calendar_info['unused_reason'] = 'There are no study openings within your selected hours.'
        elif plan['shorter_window']:
            calendar_info['unused_reason'] = 'The available study openings are shorter than your time budget.'
        else:
            calendar_info['unused_reason'] = 'The remaining time could not fit eligible work within the openings, deadlines, and break settings.'
    if blocks:
        first = blocks[0]
        result['answer'] = (f"{context}Your next study block is {first['task']}. Start {datetime.fromisoformat(first['start']).strftime('%a, %b %d at %I:%M %p')} ({calendar['timezone']}).\n\n"
                            f"This uses {elapsed_clock} minutes including {elapsed_clock-elapsed} minutes of breaks, with {elapsed} minutes of focused work. Work is ordered by deadline, with no suggested block after its listed due date.\n\n"
                            f"There are {sum(t['remaining_minutes'] for t in remaining) // 60}h {sum(t['remaining_minutes'] for t in remaining) % 60}m of estimated work still unfinished. A partial block means progress, not a finished assignment.")
        if plan['unused_minutes']:
            result['answer'] += f" {plan['unused_minutes']} minutes are unused. {result['calendar']['unused_reason']}"
        result['suggestions'] = ['I have 30 minutes. Find a smaller window.', 'I have two hours. Plan a longer session.', 'What assignments are due tomorrow?']
        result['follow_up'] = 'Does this start time work, or would you prefer to change your study hours below?'
    elif budget == 0:
        result['answer'] = 'With zero study time available, your schedule is empty.'
        result['follow_up'] = ''
    else:
        result['answer'] = 'I couldn’t fit study time before the listed deadlines within your preferred hours and known calendar coverage. I haven’t scheduled work after a deadline. Review overdue tasks, widen your study hours, or refresh your calendar.'
        result['follow_up'] = 'Could you widen your study hours, or check whether any overdue work is already complete?'
    from .workload import render_plan
    result['text'] = render_plan(plan) + '\n\nCalendar blocks:\n' + '\n'.join(f"{b['start']} to {b['end']}: {b['task']}" for b in blocks)
    return result
