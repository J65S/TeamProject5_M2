import asyncio
import copy
from datetime import datetime
from unittest import TestCase
from unittest.mock import patch

from taskpilot.ai_chat import prepare_plan, run_ai_chat, validate_intent
from taskpilot.calendar_planner import ZONE, calendar_snapshot
from taskpilot.conversation import example_week
from taskpilot.checked_reply import session_guidance, timing_guidance
from taskpilot.flow import remember_confirmation, confirmation_reply
from taskpilot.grounding import ground_intent, answer_facts, check_answer_facts, vague_hours


class GuidedFlowTests(TestCase):
    def setUp(self):
        self.data=example_week('2026-11-17')
        self.payload=dict(message='I have 3 hours today',data=self.data,calendar_mode='demo',preferences={},context={},history=[])
        self.calendar=calendar_snapshot('demo',datetime.fromisoformat(self.data['today']).date())

    def intent(self,message,**context):
        return validate_intent(ground_intent(dict(action='answer',minutes=None),{**self.payload,'message':message,'context':context},self.calendar),self.data)

    def remembered(self):
        result=dict(answer='Start at 10:30.',model='gpt-oss',plan={'blocks':[{'task':'Reading response'}]},
                    acceptance_text='Sounds good—start with the reading response, one paragraph at a time.',
                    context={'minutes':180},evidence={'critic_passed':True})
        return remember_confirmation(result,self.payload)

    def test_vague_hours_with_typo_asks_for_precision(self):
        self.assertTrue(vague_hours({**self.payload,'message':'I have a few hourz today, what work should I get done?'}))
        self.assertFalse(vague_hours(self.payload))
        self.assertEqual(self.intent('I have a few hourz today, what work should I get done?')['action'],'clarify')

    def test_bare_answer_to_hours_question_and_followup_guidance(self):
        self.assertEqual(self.intent('three',awaiting='hours')['minutes'],180)
        self.assertEqual(self.intent('Can you help me figure that out')['action'],'clarify')
        self.assertEqual(self.intent('I have 3 hours figure it out')['action'],'plan')

    def test_confirmation_uses_reviewed_ai_text_without_worker(self):
        result=self.remembered()
        payload={**self.payload,'message':'Yeah that works','context':result['context']}
        with patch('taskpilot.ai_chat.asyncio.create_subprocess_exec',side_effect=AssertionError('No new planning cycle')):
            accepted=asyncio.run(run_ai_chat(payload))
        self.assertEqual(accepted['answer'],result['acceptance_text'])
        self.assertFalse(accepted['evidence']['new_inference'])
        self.assertNotIn('confirmation',accepted['context'])

    def test_edited_or_stale_or_changed_source_confirmation_is_rejected(self):
        result=self.remembered()
        for variation in ('edited','expired','source','new_request'):
            payload=copy.deepcopy({**self.payload,'message':'yes','context':result['context']})
            if variation=='edited': payload['context']['confirmation']['text']='Invented reply'
            if variation=='expired':
                with patch('taskpilot.flow.time.time',return_value=10**12): self.assertIsNone(confirmation_reply(payload))
                continue
            if variation=='source': payload['data']['assignments'][0]['estimated_minutes']=999
            if variation=='new_request': payload['message']='yes but start after work'
            self.assertIsNone(confirmation_reply(payload))

    def test_plan_uses_openings_without_requiring_a_second_request(self):
        intent=self.intent('I have three hours. What should I work on?')
        verified=prepare_plan(intent,self.data,'demo',{})
        self.assertTrue(verified['plan']['split_confirmed'])
        self.assertIsNone(answer_facts(intent,self.data,verified)['next_opening'])

    def test_replanning_replaces_budget_and_keeps_totals_in_sync(self):
        prior = {}
        for message, budget in [('I have two hours today', 120), ('I now have 3 hours today', 180),
                                ('I only have 45 minutes today', 45), ('I have zero available minutes today', 0)]:
            with self.subTest(message=message):
                intent = self.intent(message, **prior)
                plan = prepare_plan(intent, self.data, 'demo', {})['plan']
                self.assertEqual(plan['available_minutes'], budget)
                self.assertEqual(plan['scheduled_minutes'] + plan['break_minutes'] + plan['unused_minutes'], budget)
                self.assertEqual(plan['break_minutes'], sum(pause['minutes'] for pause in plan['breaks']))
                self.assertEqual(bool(plan['blocks']), budget > 0)
                self.assertEqual(plan['split_confirmed'], budget >= 120)
                prior = intent

    def test_unnamed_cancellation_only_prompts_when_it_can_add_time(self):
        for hours, would_help in [(3, False), (7, True)]:
            intent = self.intent(f'I have {hours} hours today because something was canceled.')
            result = prepare_plan(intent, self.data, 'demo', {})
            self.assertEqual(bool(result['calendar'].get('cancellation_question')), would_help)
            self.assertEqual(bool(result['plan']['unused_minutes']), would_help)
            self.assertEqual(result['calendar']['canceled_events'], [])
        intent['awaiting'] = 'canceled_event'
        followup = self.intent('Work shift', **intent)
        new = prepare_plan(followup, self.data, 'demo', {})
        self.assertGreater(new['plan']['scheduled_minutes'], result['plan']['scheduled_minutes'])
        self.assertEqual(new['calendar']['canceled_events'][0]['title'], 'Work shift')

    def test_manual_mode_preserves_budget_while_asking_for_window(self):
        day = datetime.now(ZONE).date().isoformat()
        data = example_week(day)
        payload = {**self.payload, 'data': data, 'calendar_mode': 'manual', 'message': 'I have 3 hours tomorrow'}
        intent = ground_intent({'action': 'plan'}, payload, {'events': []})
        self.assertEqual(intent['awaiting'], 'start')
        self.assertEqual(intent['minutes'], 180)
        payload.update(context=intent, message='From 6 PM to 7 PM')
        intent = validate_intent(ground_intent({'action': 'answer'}, payload, {'events': []}), data)
        plan = prepare_plan(intent, data, 'manual', {})['plan']
        self.assertEqual(plan['elapsed_minutes'], 50)
        self.assertEqual(plan['unused_minutes'], 130)

    def test_reschedule_entire_active_plan_into_free_evening(self):
        prefs = {'buffer': 0, 'block_minutes': 70}
        active = self.intent('I have 2 hours today')
        original = prepare_plan(active, self.data, 'demo', prefs)['plan']
        self.assertTrue(any(block['start'][11:16] < '20:00' for block in original['blocks']))

        # A deadline answer about tomorrow must not move the active plan's date.
        payload = {**self.payload, 'message': 'Can you do it all at night?', 'preferences': prefs,
                   'context': self.intent('What assignments are due tomorrow?'), 'active_plan_context': active}
        intent = validate_intent(ground_intent({'action': 'answer'}, payload, self.calendar), self.data)
        verified = prepare_plan(intent, self.data, 'demo', prefs)
        plan = verified['plan']
        self.assertEqual(intent['day'], self.data['today'])
        self.assertEqual(plan['available_minutes'], 120)
        self.assertEqual((plan['scheduled_minutes'], plan['break_minutes'], plan['unused_minutes']), (110, 10, 0))
        self.assertTrue(all(block['start'][11:16] >= '20:00' and block['end'][11:16] <= '22:00'
                            for block in plan['blocks']))
        self.assertIn('starts at 8:00 PM', timing_guidance(intent, verified))

    def test_clock_followups_respect_booked_windows_and_buffers(self):
        active = self.intent('I have 2 hours today')
        for message, first_start, unused in [('tonight', '20:15', 15), ('after 8 PM', '20:15', 15),
                                             ('between 7 and 10 PM', '20:15', 15),
                                             ('between 7 and 8 PM', None, 120)]:
            with self.subTest(message=message):
                intent = self.intent(message, **active)
                verified = prepare_plan(intent, self.data, 'demo', {})
                plan = verified['plan']
                self.assertEqual(plan['unused_minutes'], unused)
                self.assertEqual(plan['scheduled_minutes'] + plan['break_minutes'] + unused, 120)
                self.assertEqual(plan['blocks'][0]['start'][11:16] if plan['blocks'] else None, first_start)
                self.assertNotIn('next_opening', verified['calendar'])
                if first_start is None:
                    self.assertIn('No study blocks fit', timing_guidance(intent, verified))

    def test_unconfigured_evening_requests_a_window_and_keeps_plan_budget(self):
        prior = self.intent('I have 2 hours today')
        payload = {**self.payload, 'message': 'At night', 'context': prior,
                   'preferences': {'evening_start_hour': None}}
        clarification = ground_intent({'action': 'plan'}, payload, self.calendar)
        self.assertEqual(clarification['action'], 'clarify')
        self.assertEqual(clarification['awaiting'], 'timing_window')
        self.assertEqual(clarification['minutes'], 120)
        reply = self.intent('8–10 PM', **clarification)
        self.assertEqual(reply['action'], 'plan')
        self.assertTrue(reply['not_before'].endswith('20:00:00-05:00'))
        self.assertTrue(reply['not_after'].endswith('22:00:00-05:00'))

    def test_relative_delay_uses_active_block_start_and_retains_budget(self):
        for opening in ('I’m wiped after work. Can we do half an hour later tonight?',
                        'im wiped after work can we do half an hour later tonight'):
            active = self.intent(opening)
            first = prepare_plan(active, self.data, 'demo', {})
            block = first['plan']['blocks'][0]
            self.assertEqual(block['start'][11:16], '20:15')
            self.assertEqual(block['end'][11:16], '20:45')
            self.assertIn('8:15 PM to 8:45 PM', session_guidance(active, first, {}))
        active['scheduled_start'] = block['start']
        payload = {**self.payload, 'message': 'Actually, can we push that back 30 minutes?',
                   'active_plan_context': active}
        intent = validate_intent(ground_intent({'action': 'answer', 'minutes': 30}, payload, self.calendar), self.data)
        shifted = prepare_plan(intent, self.data, 'demo', {})
        block = shifted['plan']['blocks'][0]
        self.assertEqual(shifted['plan']['available_minutes'], 30)
        self.assertEqual((block['start'][11:16], block['end'][11:16]), ('20:45', '21:15'))
        self.assertIn('8:45 PM to 9:15 PM', session_guidance(intent, shifted, active))

        booked = {**self.calendar, 'events': [*self.calendar['events'], {
            'title': 'Evening commitment', 'start': '2026-11-17T21:00:00-05:00',
            'end': '2026-11-17T21:10:00-05:00',
        }]}
        with patch('taskpilot.ai_chat.calendar_snapshot', return_value=booked):
            conflict = prepare_plan(intent, self.data, 'demo', {})
        self.assertIsNone(conflict['plan'])
        guidance = session_guidance(intent, conflict, active)
        self.assertIn('couldn’t fit', guidance)
        self.assertIn('Evening commitment', guidance)
        self.assertIn('9:25 PM to 9:55 PM', guidance)

    def test_future_calendar_opening_button_keeps_the_selected_date(self):
        result=self.remembered()
        result['answer_facts']={'next_opening':{'start':'2026-11-20T11:30:00-05:00','end':'2026-11-20T13:45:00-05:00'}}
        result=remember_confirmation(result,self.payload)
        question=result['suggestions'][0]
        self.assertIn('on 2026-11-20',question)
        intent=self.intent(question,minutes=120,_grounded=True,day='2026-11-20')
        self.assertEqual(intent['day'],'2026-11-20')
        self.assertEqual(intent['max_windows'],2)

    def test_explicit_another_opening_updates_same_day_plan_with_breaks(self):
        intent=self.intent('Use another opening today',max_windows=1)
        # Retain the actual availability from prior user history.
        payload={**self.payload,'message':'Use another opening today','history':[{'role':'user','content':'I have 3 hours today'}]}
        intent=validate_intent(ground_intent({'action':'plan'},payload,self.calendar),self.data)
        plan=prepare_plan(intent,self.data,'demo',{})['plan']
        self.assertTrue(plan['split_confirmed'])
        self.assertEqual(intent['max_windows'],2)
        self.assertLessEqual(plan['elapsed_minutes'],180)
        self.assertEqual(plan['elapsed_minutes'],plan['scheduled_minutes']+plan['break_minutes'])
        self.assertGreater(plan['calendar_span_minutes'],plan['elapsed_minutes'])
        self.assertTrue(all(b['start'][:10]=='2026-11-17' for b in plan['blocks']))

    def test_clarification_cannot_dump_backlog_or_delegate_priority(self):
        intent={'action':'clarify','minutes':None}
        facts={'required_answer_phrases':[]}
        for reply in ('You have hours of work. Which assignment seems most urgent?', 'many '*60+'How many minutes?'):
            with self.assertRaises(ValueError): check_answer_facts(reply,intent,facts)

    def test_hour_reply_budget_survives_later_opening_request(self):
        intent=self.intent('Use another opening today',minutes=180,_grounded=True)
        self.assertEqual(intent['minutes'],180)
        self.assertEqual(intent['action'],'plan')

    def test_missing_ai_greeting_reuses_checked_instruction(self):
        result=self.remembered()
        result['context'].pop('confirmation')
        result.update(acceptance_text='',answer='Start with Reading response. Take it one paragraph at a time.')
        result=remember_confirmation(result,self.payload)
        accepted=confirmation_reply({**self.payload,'message':'yes','context':result['context']})
        self.assertEqual(accepted['answer'],'Sounds good. Start with Reading response.')

    def test_confirmation_does_not_claim_agent_will_do_student_work(self):
        result=self.remembered()
        result.update(acceptance_text='Got it, I’ll start studying.',answer='Start with Reading response.')
        result=remember_confirmation(result,self.payload)
        accepted=confirmation_reply({**self.payload,'message':'yes','context':result['context']})
        self.assertNotIn('I’ll',accepted['answer'])

    def test_invalid_precise_budget_is_not_misrouted_to_fuzzy_question(self):
        self.assertFalse(vague_hours({**self.payload,'message':'I have -1 hour'}))
        self.assertFalse(vague_hours({**self.payload,'message':'I have 3 hours, not a few hours'}))

    def test_ai_followup_question_is_preserved_without_app_duplicate(self):
        result=self.remembered()
        result['answer']='Start with Reading response at 10:30. Does that sound good?'
        result=remember_confirmation(result,self.payload)
        self.assertEqual(result['answer'],'Start with Reading response at 10:30. Does that sound good?')
        self.assertEqual(result['follow_up'],'')
