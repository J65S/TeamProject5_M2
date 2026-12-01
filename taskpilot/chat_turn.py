"""Shared conversation boundary for the terminal and dashboard."""
from .ai_chat import run_ai_chat
from .calendar_planner import preferences

HISTORY_LIMIT = 10
MESSAGE_LIMIT = 2000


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
    result = await run_ai_chat(payload)
    result['chat_reply'] = result.get('chat_reply') or result['answer']
    result.setdefault('assignment_snapshot', data)
    result.setdefault('as_of', data['today'])
    result.setdefault('warnings', data.get('warnings', []))
    conversation['context'] = result.get('context') or {}
    if result.get('plan') is not None:
        conversation['active_plan_context'] = conversation['context']
    assistant_turn = dict(role='assistant', content=result['answer'][:MESSAGE_LIMIT])
    conversation['history'] = [*history, user_turn, assistant_turn][-HISTORY_LIMIT:]
    return result
