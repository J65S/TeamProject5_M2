"""Check response structure and task references without policing AI wording."""
from datetime import datetime
from .calendar_planner import ZONE
from .workload import format_duration


def inventory_reply(inventory):
    if not inventory:
        return 'You have no open assignments in this list.'
    heading = 'You have 1 open assignment.' if len(inventory) == 1 else f'You have {len(inventory)} open assignments.'
    lines = [heading, '']
    for item in inventory:
        due = datetime.fromisoformat(item['due'])
        if due.tzinfo is not None:
            due = due.astimezone(ZONE)
        deadline = f'{due:%b} {due.day}'
        if due.tzinfo is not None:
            clock = due.strftime('%I:%M %p').lstrip('0')
            deadline += f' at {clock} ET'
        estimate = format_duration(item['estimated_minutes'])
        lines.append(f"• {item['task']} ({item['course']}) · Due {deadline} · {estimate}")
    return '\n'.join(lines)


class ReplyValidationError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code=code


def validate_guidance(reply, intent, verified):
    text=reply.get('guidance')
    if not isinstance(text,str) or not text.strip() or len(text)>5000:
        raise ReplyValidationError('empty_guidance','The AI returned empty or unreadable coaching.')
    blocks=(verified.get('plan') or {}).get('blocks',[])
    target=blocks[0]['task_id'] if blocks else None
    if 'task_id' in reply and reply['task_id'] != target:
        raise ReplyValidationError('wrong_task','The AI recommendation referenced a different assignment from the checked plan.')


def timing_guidance(intent, verified):
    if intent['action'] == 'clarify':
        return intent['clarification_reason']
    plan = verified.get('plan')
    if plan is None:
        return 'I couldn’t update the study proposal.'
    if not plan['blocks']:
        return 'No study blocks fit the requested window.' if intent['minutes'] else 'No study blocks scheduled.'
    first = plan['blocks'][0]
    start = datetime.fromisoformat(first['start']).astimezone(ZONE).strftime('%I:%M %p').lstrip('0')
    return f"The updated proposal starts at {start} with {first['task']}."


def session_guidance(intent, verified, active):
    def clock(stamp):
        return datetime.fromisoformat(stamp).astimezone(ZONE).strftime('%I:%M %p').lstrip('0')

    def time_range(blocks):
        return f"{clock(blocks[0]['start'])} to {clock(blocks[-1]['end'])}"

    plan = verified.get('plan')
    if plan is None and intent.get('shift_target') and not verified['calendar'].get('notice'):
        start = clock(intent['shift_target'])
        message = f"I couldn’t fit {format_duration(intent['minutes'])} starting at {start}."
        conflict = verified['calendar'].get('shift_conflict')
        if conflict:
            message += f" That overlaps {conflict} or its calendar buffer."
        else:
            message += ' The study window or assignment deadlines leave too little time.'
        alternative = verified['calendar'].get('shift_alternative')
        if alternative:
            message += f" {time_range(alternative)} fits for {alternative[0]['task']}. Would you like to use that time?"
        return message
    if not plan or not plan['blocks']:
        return timing_guidance(intent, verified)

    first = plan['blocks'][0]
    if intent.get('shift_target'):
        return (f"That works. I moved your session to {time_range(plan['blocks'])}. "
                f"You still have {format_duration(plan['elapsed_minutes'])}. Start with {first['task']}.")
    if active.get('scheduled_start'):
        if first['start'] != active['scheduled_start']:
            return f"Your revised plan opens with {first['task']} from {time_range([first])}."
        if active.get('minutes') != intent['minutes']:
            return f"I adjusted the plan for {format_duration(intent['minutes'])}. Start with {first['task']}."
        return f"Your plan still starts at {clock(first['start'])} with {first['task']}."
    return (f"You’ve got {format_duration(first['minutes'])} from {time_range([first])}. "
            f"Use it to get started on {first['task']}.")


def plan_summary(verified):
    plan = verified['plan']
    lines = [f"Available: {format_duration(plan['available_minutes'])}. Focus: {format_duration(plan['scheduled_minutes'])}. "
             f"Breaks: {format_duration(plan['break_minutes'])}. Unallocated: {format_duration(plan['unused_minutes'])}."]
    reason = verified.get('calendar', {}).get('unused_reason')
    if reason:
        lines.append(reason)
    if plan.get('split_confirmed'):
        lines.append('Study is split across calendar openings. The gaps between openings are outside your study budget.')
    return '\n'.join(lines)


def plan_replies(intent, verified, facts, active):
    """Publish plan replies only from the checked allocation and source facts."""
    plan = verified['plan']
    budget = plan['available_minutes']
    focus = sum(block['minutes'] for block in plan['blocks'])
    breaks = sum(pause['minutes'] for pause in plan.get('breaks', []))
    if (budget != intent['minutes'] or focus != plan['scheduled_minutes']
            or breaks != plan['break_minutes'] or focus + breaks != plan['elapsed_minutes']
            or focus + breaks + plan['unused_minutes'] != budget or plan['unused_minutes'] < 0):
        raise ValueError('Checked plan does not reconcile with the study budget.')
    for item in [*plan['blocks'], *plan.get('breaks', [])]:
        elapsed = (datetime.fromisoformat(item['end']) - datetime.fromisoformat(item['start'])).total_seconds()
        if elapsed != item['minutes'] * 60:
            raise ValueError('Checked block duration does not match its timestamps.')

    if budget == 0:
        message = 'You have no study time available, so I haven’t scheduled any work. Tell me a different availability window if you’d like to reschedule.'
        return message, message
    guidance = session_guidance(intent, verified, active)
    if intent.get('request_kind') == 'feasibility':
        verdict = ('Yes, this plan covers the estimated work.' if facts['can_finish_all'] else
                   'No, this session cannot cover all the estimated work.')
        guidance = f"{verdict} Your assignments total {facts['total_work']}. {guidance}"
    answer = compose_reply(guidance, intent, verified, facts)
    chat = guidance + '\n\n' + plan_summary(verified)
    if intent.get('request_kind') == 'feasibility':
        chat += f" Estimated work left after this session: {facts['remaining_work']}."
    return answer, chat


def schedule_lines(verified):
    plan = verified['plan']
    zone=verified.get('calendar',{}).get('timezone','America/New_York')
    lines = [f'Study schedule ({zone}):']
    if not plan['blocks']:
        lines.append('No blocks scheduled.' if not plan['available_minutes'] else 'No eligible work fits before its listed deadline in the available opening.')
    breaks = {pause['end']: pause for pause in plan.get('breaks', [])}
    for block in plan['blocks']:
        start,end=datetime.fromisoformat(block['start']),datetime.fromisoformat(block['end'])
        pause = breaks.get(block['start'])
        if pause:
            before = datetime.fromisoformat(pause['start'])
            lines.append(f"  {before.strftime('%I:%M %p')}–{start.strftime('%I:%M %p')} | Break ({pause['minutes']} minutes)")
        lines.append(f"  {start.strftime('%a, %b %d %Y · %I:%M %p')}–{end.strftime('%I:%M %p')} | {block['task']} ({format_duration(block['minutes'])}); due {block.get('due_at') or block['due_date']}")
    return lines


def compose_reply(guidance, intent, verified, facts):
    """Show the real allocation by default, alongside natural AI guidance."""
    plan=verified.get('plan')
    if not plan:
        notice=verified.get('calendar',{}).get('notice')
        return guidance.strip()+ ('\n\n'+notice if notice else '')
    lines = [guidance.strip(), '', *schedule_lines(verified)]
    lines.append(plan_summary(verified))
    lines.append(f"Estimated assignment workload: {facts['total_work']}.")
    lines.append(f"Estimated work remaining after this proposed session: {facts['remaining_work']}.")
    for risk in facts.get('deadline_risks',[]):
        lines.append('Deadline risk: '+', '.join(risk['task_names'])+' — the known free time cannot cover the estimated work before the listed deadline. Confirm date-only cutoff times.')
    if plan.get('blocked'):
        lines.append('Some remaining work has unfinished prerequisites and was not scheduled.')
    return '\n'.join(lines)
