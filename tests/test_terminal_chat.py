import asyncio
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from taskpilot.agent import main
from taskpilot.ai_chat import AIRequestError, safe_error


class TerminalChatTests(TestCase):
    def run_main(self,args, replies, inputs=None):
        out,err=StringIO(),StringIO()
        mock=AsyncMock(side_effect=replies)
        with patch('sys.argv',['agent.py',*args]), patch('taskpilot.chat_turn.run_ai_chat',mock), redirect_stdout(out),redirect_stderr(err):
            if inputs is None:
                result=asyncio.run(main())
            else:
                with patch('builtins.input',side_effect=inputs):
                    result=asyncio.run(main())
        return result,out.getvalue(),err.getvalue(),mock

    def reply(self,answer='What time do you have available?',context=None):
        return dict(answer=answer,follow_up='',plan=None,context=context or {},model='gpt-oss',engine='two_agent_ai')

    def test_natural_request_goes_to_ai_without_time_regex(self):
        _,out,_,mock=self.run_main(['--request','I feel overwhelmed'],[self.reply()])
        self.assertEqual(mock.call_args.args[0]['message'],'I feel overwhelmed')
        self.assertIn('What time do you have available?',out)
        self.assertNotIn('Here’s a possible way',out)

    def test_followup_carries_context_and_history(self):
        first=self.reply('When would you like to start?',{'minutes':90})
        _,out,_,mock=self.run_main([],[first,self.reply('After your last event.')],['I have 90 minutes','After my day','/quit'])
        second=mock.call_args_list[1].args[0]
        self.assertEqual(second['context']['minutes'],90)
        self.assertEqual(second['history'][0]['content'],'I have 90 minutes')
        self.assertEqual(second['message'],'After my day')

    def test_terminal_defaults_to_december_and_uses_dashboard_reply(self):
        reply = self.reply('Verbose answer for exports.')
        reply.update(chat_reply='The shared dashboard reply.', plan={'blocks': [], 'available_minutes': 0})
        _, out, _, mock = self.run_main(['--as-of', '2026-12-07', '--request', 'I have no time'], [reply])
        assignments = mock.call_args.args[0]['data']['assignments']
        self.assertEqual(len(assignments), 12)
        self.assertEqual(assignments[0]['due_date'], '2026-12-08')
        self.assertIn('The shared dashboard reply.', out)
        self.assertNotIn('Verbose answer for exports.', out)

    def test_terminal_keeps_active_plan_context_after_an_information_reply(self):
        active = self.reply('Plan for today.', {'day': '2026-12-07', 'minutes': 120})
        active['plan'] = {'blocks': [], 'available_minutes': 120}
        lookup = self.reply('Tomorrow’s deadlines.', {'day': '2026-12-08'})
        _, _, _, mock = self.run_main([], [active, lookup, self.reply()],
                                      ['I have two hours today', 'What’s due tomorrow?', 'Can you move it to tonight?', '/quit'])
        followup = mock.call_args.args[0]
        self.assertEqual(followup['context']['day'], '2026-12-08')
        self.assertEqual(followup['active_plan_context'], active['context'])

    def test_failure_is_visible_and_not_a_successful_fallback(self):
        code,out,err,_=self.run_main(['--request','I have an hour'],[AIRequestError('NRP timed out at analyst stage')])
        self.assertEqual(code,1)
        self.assertNotIn('Here’s a possible way',out)
        self.assertIn('analyst stage',err)
        self.assertIn('No template answer',err)

    def test_remaining_work_uses_latest_plan_without_another_ai_request(self):
        original = self.reply('Two-hour plan.', {'minutes': 120})
        original['plan'] = {'blocks': [], 'available_minutes': 120, 'unfinished': [
            {'task_id': 'demo-2', 'remaining_minutes': 25},
        ]}
        revised = self.reply('Four-hour plan.', {'minutes': 240})
        revised['plan'] = {'blocks': [], 'available_minutes': 240, 'unfinished': [
            {'task_id': 'demo-3', 'remaining_minutes': 45},
        ]}
        _, out, _, mock = self.run_main([], [original, revised], [
            'I have two hours today', 'I now have four hours',
            'Whats left after this session', 'what tasks do i haev left after this', '/quit',
        ])
        self.assertEqual(mock.await_count, 2)
        self.assertEqual(out.count('Project outline (45 minutes)'), 2)
        self.assertNotIn('Graph traversal practice (25 minutes)', out)

    def test_structured_result_is_ai_result(self):
        _,out,_,_=self.run_main(['--request','help','--json'],[self.reply()])
        import json
        self.assertEqual(json.loads(out)['engine'],'two_agent_ai')

    def test_inventory_uses_one_line_per_assignment_and_friendly_deadlines(self):
        reply = self.reply('Raw inventory.', {'request_kind': 'inventory'})
        reply['answer_facts'] = {'inventory': [
            {'task': 'Reading response', 'course': 'English Composition',
             'due': '2026-12-08T17:00:00-05:00', 'estimated_minutes': 45},
            {'task': 'Project outline', 'course': 'Software Engineering',
             'due': '2026-12-09', 'estimated_minutes': 120},
        ]}
        _, out, _, _ = self.run_main(['--request', 'List my assignments'], [reply])
        self.assertIn('Due Dec 8 at 5:00 PM ET · 45 minutes\n', out)
        self.assertIn('Due Dec 9 · 2 hours', out)
        self.assertNotIn('Raw inventory.', out)

    def test_diagnostic_excludes_exception_body(self):
        error=safe_error(ValueError('secret private provider request'),'answer validation')
        self.assertNotIn('secret',error)
        self.assertIn('answer validation',error)

    def test_failed_turn_remains_in_history_for_the_next_request(self):
        _,_,_,mock=self.run_main([],[AIRequestError('provider failed'),self.reply('Here is your next opening.')],
                                ['I have 3 hours can you help me or no?','Whenever i havve time next','/quit'])
        self.assertEqual(mock.call_args_list[1].args[0]['history'][0]['content'],'I have 3 hours can you help me or no?')
