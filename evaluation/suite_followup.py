"""Invoke the same AI engine with recorded prior-turn context for evaluation."""
import asyncio
import json
from pathlib import Path
import sys
from taskpilot.ai_chat import AIRequestError
from taskpilot.chat_turn import conversation_state, handle_chat_turn

async def main():
    try:
        payload = json.loads(Path(sys.argv[1]).read_text())
        state = conversation_state(payload)
        result = await handle_chat_turn(payload['message'], payload['data'], payload['calendar_mode'],
                                        payload.get('preferences'), state)
        print(json.dumps(result))
    except AIRequestError as exc:
        print(json.dumps(dict(engine='ai_unavailable',error=str(exc))))
        return 1

if __name__=='__main__': sys.exit(asyncio.run(main()) or 0)
