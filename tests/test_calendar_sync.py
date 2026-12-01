from datetime import datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from taskpilot import calendar_sync as sync


class CalendarSyncTests(TestCase):
    def setUp(self):
        folder=TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'calendar.json'
        self.path.write_text('{"previous": true}')
        self.start_patch(patch.object(sync,'CALENDAR_FILE',self.path))
        self.settings=dict(GOOGLE_CALENDAR_ACCESS_TOKEN='test-access',GOOGLE_CLIENT_ID='',GOOGLE_CLIENT_SECRET='',GOOGLE_REFRESH_TOKEN='')
        self.start_patch(patch.object(sync,'calendar_settings',lambda:self.settings.copy()))

    def start_patch(self,p):
        value=p.start(); self.addCleanup(p.stop); return value

    def reply(self,value):
        return BytesIO(json.dumps(value).encode())

    def error(self,status,url='https://www.googleapis.com/calendar/v3/calendars/primary/events'):
        return HTTPError(url,status,'provider-body-must-not-leak',{},BytesIO(b'secret-provider-body'))

    def test_missing_credentials_is_actionable_and_keeps_snapshot(self):
        self.settings['GOOGLE_CALENDAR_ACCESS_TOKEN']=''
        with patch.object(sync,'urlopen') as network, self.assertRaisesRegex(sync.CalendarSyncError,'GOOGLE_CALENDAR_ACCESS_TOKEN'):
            sync.refresh_calendar()
        network.assert_not_called()
        self.assertTrue(json.loads(self.path.read_text())['previous'])

    def test_refresh_reads_updated_env_file_without_mutating_environment(self):
        # Existing dotenv loading previously retained the first access token in
        # os.environ, so editing .env could not repair expired credentials.
        with TemporaryDirectory() as folder, patch.object(sync,'ENV_FILE',Path(folder)/'.env'), patch.dict(sync.os.environ,{},clear=True):
            env=sync.ENV_FILE
            env.write_text('GOOGLE_CALENDAR_ACCESS_TOKEN=first\n')
            self.assertEqual(CalendarSyncTests.original_settings()['GOOGLE_CALENDAR_ACCESS_TOKEN'],'first')
            env.write_text('GOOGLE_CALENDAR_ACCESS_TOKEN=replacement\n')
            self.assertEqual(CalendarSyncTests.original_settings()['GOOGLE_CALENDAR_ACCESS_TOKEN'],'replacement')
            self.assertNotIn('GOOGLE_CALENDAR_ACCESS_TOKEN',sync.os.environ)

    original_settings=staticmethod(sync.calendar_settings)

    def test_http_errors_are_specific_and_never_expose_provider_body(self):
        for status,phrase in ((401,'expired'),(403,'calendar.events.readonly'),(429,'rate-limiting')):
            with self.subTest(status=status),patch.object(sync,'urlopen',side_effect=self.error(status)):
                with self.assertRaises(sync.CalendarSyncError) as caught: sync.refresh_calendar()
                self.assertIn(phrase,str(caught.exception)); self.assertNotIn('secret',str(caught.exception))
                self.assertTrue(json.loads(self.path.read_text())['previous'])

    def test_network_failure_keeps_previous_snapshot(self):
        with patch.object(sync,'urlopen',side_effect=URLError('private-network-details')),self.assertRaisesRegex(sync.CalendarSyncError,'could not be reached'):
            sync.refresh_calendar()
        self.assertTrue(json.loads(self.path.read_text())['previous'])

    def test_expired_access_token_renews_once_then_retrieves_events(self):
        self.settings.update(GOOGLE_CLIENT_ID='test-client',GOOGLE_CLIENT_SECRET='test-secret',GOOGLE_REFRESH_TOKEN='test-refresh')
        replies=[self.error(401),self.reply({'access_token':'renewed-access'}),self.reply({'items':[]})]
        with patch.object(sync,'urlopen',side_effect=replies) as network:
            result=sync.refresh_calendar()
        requests=[c.args[0] for c in network.call_args_list]
        self.assertEqual(requests[1].full_url,'https://oauth2.googleapis.com/token')
        self.assertEqual(parse_qs(requests[1].data.decode())['grant_type'],['refresh_token'])
        self.assertEqual(requests[2].get_header('Authorization'),'Bearer renewed-access')
        self.assertEqual(result['event_count'],0)
        self.assertNotIn('access',self.path.read_text())

    def test_rejected_refresh_does_not_loop_or_replace_snapshot(self):
        self.settings.update(GOOGLE_CALENDAR_ACCESS_TOKEN='',GOOGLE_CLIENT_ID='client',GOOGLE_CLIENT_SECRET='secret',GOOGLE_REFRESH_TOKEN='refresh')
        with patch.object(sync,'urlopen',side_effect=self.error(400,'https://oauth2.googleapis.com/token')) as network,self.assertRaisesRegex(sync.CalendarSyncError,'renew Calendar access'):
            sync.refresh_calendar()
        self.assertEqual(network.call_count,1)
        self.assertTrue(json.loads(self.path.read_text())['previous'])

    def test_pagination_recurring_filters_timezone_and_exclusive_all_day_end(self):
        timed=dict(summary='Class',start={'dateTime':'2026-11-17T14:00:00Z'},end={'dateTime':'2026-11-17T15:00:00Z'})
        all_day=dict(summary='Away',start={'date':'2026-11-01'},end={'date':'2026-11-02'})
        named_zone=dict(summary='Lab',start={'dateTime':'2026-11-18T10:00:00','timeZone':'America/Chicago'},end={'dateTime':'2026-11-18T11:00:00','timeZone':'America/Chicago'})
        skipped=[{**timed,'status':'cancelled'},{**timed,'transparency':'transparent'},{**timed,'attendees':[{'self':True,'responseStatus':'declined'}]}]
        with patch.object(sync,'urlopen',side_effect=[self.reply({'items':[timed,*skipped],'nextPageToken':'page2'}),self.reply({'timeZone':'America/New_York','items':[all_day,named_zone]})]) as network:
            result=sync.refresh_calendar()
        self.assertEqual(result['event_count'],3)
        first,second=[parse_qs(urlsplit(c.args[0].full_url).query) for c in network.call_args_list]
        self.assertEqual(first['singleEvents'],['true']); self.assertEqual(second['pageToken'],['page2'])
        self.assertNotIn('timeZone',first)  # Preserve Google's source calendar zone.
        events=json.loads(self.path.read_text())['events']
        self.assertIn('09:00:00-05:00',events[0]['start'])
        self.assertEqual(datetime.fromisoformat(events[1]['end'])-datetime.fromisoformat(events[1]['start']),timedelta(hours=25))
        self.assertIn('11:00:00-05:00',events[2]['start'])
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)

    def test_failure_on_second_page_never_saves_partial_calendar(self):
        with patch.object(sync,'urlopen',side_effect=[self.reply({'items':[],'nextPageToken':'page2'}),URLError('offline')]),self.assertRaises(sync.CalendarSyncError):
            sync.refresh_calendar()
        self.assertTrue(json.loads(self.path.read_text())['previous'])

    def test_all_day_events_keep_foreign_calendar_midnight_boundaries(self):
        item=dict(summary='Away',start={'date':'2026-11-17'},end={'date':'2026-11-18'})
        with patch.object(sync,'urlopen',return_value=self.reply({'timeZone':'America/Los_Angeles','items':[item]})):
            sync.refresh_calendar()
        event=json.loads(self.path.read_text())['events'][0]
        self.assertEqual(event['start'],'2026-11-17T03:00:00-05:00')
        self.assertEqual(event['end'],'2026-11-18T03:00:00-05:00')

    def test_malformed_event_does_not_replace_the_previous_snapshot(self):
        item=dict(start={'dateTime':'2026-11-17T09:00:00','timeZone':'Unknown/Zone'},end={'date':'2026-11-18'})
        with patch.object(sync,'urlopen',return_value=self.reply({'items':[item]})),self.assertRaisesRegex(sync.CalendarSyncError,'unreadable dates or timezone'):
            sync.refresh_calendar()
        self.assertTrue(json.loads(self.path.read_text())['previous'])
