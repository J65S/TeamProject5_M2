"""Shared conversation boundary for the terminal and dashboard."""
import re

from .ai_chat import run_ai_chat
from .calendar_planner import preferences
from .checked_reply import inventory_reply
from .workload import format_duration

HISTORY_LIMIT = 10
MESSAGE_LIMIT = 2000
REMAINING_REQUEST = re.compile(
    r"^(?:what(?:['’]?s)?|which|how much)\b[^?\n]*\b(?:left|remain(?:s|ing)?|unfinished)\b"
    r"[^?\n]*\bafter\s+(?:this(?:\s+(?:study\s+)?session)?|(?:the|my)\s+(?:study\s+)?session)\b",
    re.IGNORECASE,
)


def conversation_state(value=None):
    value = {} if value is None else value
    if not isinstance(value, dict):
        raise ValueError('Invalid conversation state.')
    context = value.get('context', {})
    active = value.get('active_plan_context', {})
    history = value.get('history', [])
    if (not isinstance(context, dict) or not isinstance(active, dict) or
        not isinstance(history, list) or len(history) > 12 or
        any(not isinstance(turn, dict) or turn.get('role') not in ('user', 'assistant') or
            not isinstance(turn.get('content'), str) or len(turn['content']) > MESSAGE_LIMIT
            for turn in history)):
        raise ValueError('Invalid conversation history.')
    return dict(context=context, active_plan_context=active, history=history[-HISTORY_LIMIT:])


async def handle_chat_turn(message, data, mode, prefs, conversation, *, explicit_minutes=None):
    """Run one checked turn and advance conversation state for either interface."""
    message = message.strip()
    if not 0 < len(message) <= MESSAGE_LIMIT:
        raise ValueError('Ask a question of 1–2000 characters.')
    history = conversation['history']
    user_turn = dict(role='user', content=message)
    payload = dict(message=message, data=data, calendar_mode=mode, preferences=preferences(prefs),
                   **conversation)
    if explicit_minutes is not None:
        payload['explicit_minutes'] = explicit_minutes
    # A failed inference still leaves the student's request as context for a retry.
    conversation['history'] = [*history, user_turn][-HISTORY_LIMIT:]
    if REMAINING_REQUEST.match(message):
        active = conversation['active_plan_context']
        estimates = active.get('remaining_by_task')
        if not isinstance(estimates, dict):
            answer = 'Make a study plan first, and I can show what would be left after it.'
        else:
            remaining = []
            for task in data['assignments']:
                minutes = estimates.get(task['id'])
                if type(minutes) is int and 0 < minutes <= task['estimated_minutes']:
                    remaining.append((task['task'], minutes))
            if remaining:
                total = format_duration(sum(minutes for _, minutes in remaining))
                items = '\n'.join(f'• {task} ({format_duration(minutes)})' for task, minutes in remaining)
                answer = f'If you follow this plan, about {total} of work will remain:\n{items}'
            else:
                answer = 'If you follow this plan, no estimated assignment work will remain.'
        result = dict(answer=answer, kind='overview', engine='verified_plan_summary',
                      plan=None, calendar=None, context=conversation['context'],
                      minutes=active.get('minutes'), follow_up='', suggestions=[])
    else:
        result = await run_ai_chat(payload)
    if (result.get('context') or {}).get('request_kind') == 'inventory':
        inventory = (result.get('answer_facts') or {}).get('inventory')
        if inventory is not None:
            result['answer'] = result['chat_reply'] = inventory_reply(inventory)
    result['chat_reply'] = result.get('chat_reply') or result['answer']
    result.setdefault('assignment_snapshot', data)
    result.setdefault('as_of', data['today'])
    result.setdefault('warnings', data.get('warnings', []))
    conversation['context'] = result.get('context') or {}
    if result.get('plan') is not None:
        active = dict(conversation['context'])
        if 'unfinished' in result['plan']:
            active['remaining_by_task'] = {
                task['task_id']: task['remaining_minutes'] for task in result['plan']['unfinished']
            }
        conversation['active_plan_context'] = active
    assistant_turn = dict(role='assistant', content=result['answer'][:MESSAGE_LIMIT])
    conversation['history'] = [*history, user_turn, assistant_turn][-HISTORY_LIMIT:]
    return result
