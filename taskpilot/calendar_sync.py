"""Read-only primary-calendar refresh with optional OAuth token renewal."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = 'taskpilot'

from .calendar_planner import CALENDAR_FILE, ZONE
from .paths import ENV_FILE


class CalendarSyncError(ValueError):
    """Actionable errors safe to display; never includes provider bodies/tokens."""


def calendar_settings():
    values = {}
    try:
        from dotenv import dotenv_values
        values.update(dotenv_values(ENV_FILE))
    except ImportError:
        pass
    values.update(os.environ)
    return {key: (values.get(key) or '').strip() for key in (
        'GOOGLE_CALENDAR_ACCESS_TOKEN','GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','GOOGLE_REFRESH_TOKEN')}


def refresh_status():
    settings=calendar_settings()
    return dict(refresh_configured=bool(settings['GOOGLE_CALENDAR_ACCESS_TOKEN'] or all(settings[k] for k in ('GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','GOOGLE_REFRESH_TOKEN'))))


def read_google(request):
    try:
        with urlopen(request,timeout=15) as response:
            return json.load(response)
    except HTTPError as exc:
        exc.close()
        if exc.code==401:
            message='Google access token expired or was rejected. Supply a valid GOOGLE_CALENDAR_ACCESS_TOKEN or configure GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and GOOGLE_REFRESH_TOKEN for renewal.'
        elif exc.code==403:
            message='Google denied Calendar access. Enable the Calendar API and grant calendar.events.readonly (or calendar.readonly) for this account.'
        elif exc.code==429:
            message='Google Calendar is rate-limiting requests. Wait briefly and refresh again.'
        elif request.full_url=='https://oauth2.googleapis.com/token':
            message='Google could not renew Calendar access. Check the OAuth client credentials and obtain a new refresh token if it expired or was revoked.'
        else:
            message=f'Google Calendar returned HTTP {exc.code}. Try refreshing again.'
        raise CalendarSyncError(message) from None
    except (URLError,TimeoutError,OSError):
        raise CalendarSyncError('Google Calendar could not be reached. Check your connection and retry; manual availability and the local demo remain available.') from None
    except (ValueError,TypeError):
        raise CalendarSyncError('Google returned an unreadable Calendar response. The previous snapshot was kept.') from None


def renew_access(settings):
    keys=('GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','GOOGLE_REFRESH_TOKEN')
    if not all(settings[k] for k in keys):
        raise CalendarSyncError('Google refresh needs GOOGLE_CALENDAR_ACCESS_TOKEN, or all of GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and GOOGLE_REFRESH_TOKEN. Configure these in the ignored root .env file. You can still use Manual availability or Use Demo Calendar.')
    payload=dict(client_id=settings[keys[0]],client_secret=settings[keys[1]],refresh_token=settings[keys[2]],grant_type='refresh_token')
    data=read_google(Request('https://oauth2.googleapis.com/token',data=urlencode(payload).encode(),headers={'Content-Type':'application/x-www-form-urlencoded'}))
    token=data.get('access_token')
    if not isinstance(token,str) or not token:
        raise CalendarSyncError('Google did not return an access token. Check the OAuth refresh credentials.')
    return token


def refresh_calendar():
    settings=calendar_settings()
    token=settings['GOOGLE_CALENDAR_ACCESS_TOKEN'] or renew_access(settings)
    renewed=not bool(settings['GOOGLE_CALENDAR_ACCESS_TOKEN'])
    now = datetime.now(ZONE)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=8)
    events, page = [], None
    for _ in range(100):
        # Keep the response's calendar timezone for date-only/all-day events;
        # overriding it here loses their original midnight boundaries.
        query = dict(timeMin=start.isoformat(), timeMax=end.isoformat(), singleEvents='true', maxResults=250)
        if page:
            query['pageToken'] = page
        req = Request('https://www.googleapis.com/calendar/v3/calendars/primary/events?' + urlencode(query), headers={'Authorization': 'Bearer '+token})
        try:
            data=read_google(req)
        except CalendarSyncError as exc:
            # One retry only, and only for rejected access credentials.
            if not renewed and str(exc).startswith('Google access token') and all(settings[k] for k in ('GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET','GOOGLE_REFRESH_TOKEN')):
                token=renew_access(settings); renewed=True
                req=Request(req.full_url,headers={'Authorization':'Bearer '+token})
                data=read_google(req)
            else:
                raise
        if not isinstance(data,dict) or not isinstance(data.get('items',[]),list):
            raise CalendarSyncError('Google returned an unreadable event list. The previous snapshot was kept.')
        for e in data.get('items', []):
            declined = any(a.get('self') and a.get('responseStatus') == 'declined' for a in e.get('attendees', []))
            if e.get('status') == 'cancelled' or e.get('transparency') == 'transparent' or declined:
                continue
            def stamp(value):
                if 'dateTime' in value:
                    result = datetime.fromisoformat(value['dateTime'].replace('Z', '+00:00'))
                    if result.tzinfo is None:
                        if not value.get('timeZone'):
                            raise CalendarSyncError('A Google event has no timezone. The previous snapshot was kept.')
                        result=result.replace(tzinfo=ZoneInfo(value['timeZone']))
                    return result.astimezone(ZONE).isoformat()
                zone=ZoneInfo(value.get('timeZone') or data.get('timeZone') or str(ZONE))
                return datetime.fromisoformat(value['date']).replace(tzinfo=zone).astimezone(ZONE).isoformat()
            try:
                event=dict(title=e.get('summary') or 'Busy', start=stamp(e['start']), end=stamp(e['end']))
            except CalendarSyncError:
                raise
            except (KeyError,TypeError,ValueError):
                raise CalendarSyncError('A Google event has unreadable dates or timezone data. The previous snapshot was kept.') from None
            if datetime.fromisoformat(event['end'])<=datetime.fromisoformat(event['start']):
                raise CalendarSyncError('A Google event has an invalid time range. The previous snapshot was kept.')
            events.append(event)
        page = data.get('nextPageToken')
        if not page:
            break
    else:
        raise ValueError('Calendar has too many pages; refresh was not saved.')
    snapshot = dict(timezone=str(ZONE), synced_at=now.isoformat(), coverage_start=start.isoformat(), coverage_end=end.isoformat(), events=events)
    CALENDAR_FILE.parent.mkdir(exist_ok=True)
    temporary = CALENDAR_FILE.with_suffix('.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as out:
        json.dump(snapshot, out)
    temporary.replace(CALENDAR_FILE)
    return dict(synced_at=snapshot['synced_at'], event_count=len(events))


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Optional calendar refresh helper. Start TaskPilot with python agent.py; this file does not launch the app.')
    parser.add_argument('--refresh', action='store_true', help='Refresh the saved calendar using GOOGLE_CALENDAR_ACCESS_TOKEN')
    args = parser.parse_args()
    if not args.refresh:
        parser.print_help()
        return 0
    try:
        result = refresh_calendar()
    except (ValueError, OSError) as exc:
        print(f'Calendar refresh unavailable: {exc}', file=sys.stderr)
        return 1
    print(f"Calendar refreshed: {result['event_count']} events; synced at {result['synced_at']}.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
