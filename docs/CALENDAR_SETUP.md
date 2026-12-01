# Calendar modes and refresh

The header offers three independent calendar modes:

- **Use Demo Calendar:** 15 fictional commitments across seven rolling days, loaded from `data/demo_calendar.json` without Google sign-in or Calendar network calls. The dates start today so the presentation always has current events; day 3 is fully booked. Classes, work, an advising appointment and at least two study openings are included. The clock starts at 9:30 AM on the conversation date. No personal calendar file is read.
- **Manual availability:** uses your stated time budget, requested start/date and study preferences to generate clock-time blocks through the same scheduler. Google conflicts are explicitly not checked. Use this when Calendar authentication or refresh is unavailable.
- **My Google Calendar:** reads `.local/calendar.json`, initially retrieved through the Google Calendar connector in Codex. It uses the real current time in America/New_York, reports the refresh timestamp, and only knows the primary calendar's imported coverage.

The calendar and assignment sources are separate. Calendar mode does not make the example assignments real coursework. Expand the assignment panel to select project syllabus files if appropriate.

## Current connection

Codex can read your connected Google Calendar, but the local app cannot invoke Codex tools. An existing snapshot may be available; its timestamp and coverage are checked each time. Ask Codex to refresh your primary calendar for the next eight days when needed. The app refuses to propose verified free windows when the snapshot is more than 24 hours old or outside its covered period. Even a fresh snapshot may miss subsequent event changes; suggested windows are not reservations.

## Optional direct refresh

If you have an existing Google OAuth access token authorized for read-only calendar events, set `GOOGLE_CALENDAR_ACCESS_TOKEN` in the server environment or the ignored root `.env` file, and launch from the virtual environment so python-dotenv is available. Never put a token in JavaScript, a URL, a Git commit, or an interview transcript.

Select **My Google Calendar**, then click **Refresh Google Calendar** beside the Calendar controls. This uses only Google's read endpoint for the primary calendar, expands recurring events, follows pagination, ignores cancelled/declined/transparent events, and handles all-day busy events. A successful full retrieval replaces the snapshot. Failure keeps the previous one. The implementation follows [Google's events.list reference](https://developers.google.com/workspace/calendar/api/v3/reference/events/list).

Retrieval retains the source calendar's timezone for date-only events, then converts events to America/New_York for planning. Explicit offsets and named event timezones are respected; all-day end dates remain exclusive, including across daylight-saving transitions. Overriding the response timezone previously risked shifting all-day busy boundaries for accounts outside Eastern time.

For automatic access-token renewal, supply all three variables instead (or alongside the access token):

```text
GOOGLE_CLIENT_ID=<the OAuth client that issued your refresh token>
GOOGLE_CLIENT_SECRET=<that client's secret>
GOOGLE_REFRESH_TOKEN=<your account's refresh token>
```

These values belong only in the server environment or ignored root `.env`. The app reads `.env` on each refresh; editing an expired token does not require restarting. An explicitly exported environment variable takes precedence over `.env`. Renewed access tokens stay in memory and are not added to calendar snapshots or transcripts. A rejected access token is renewed and retried once when these three settings are available. Missing settings, HTTP 401/403/429, revoked refresh credentials and network failures produce specific errors and preserve the previous snapshot.

The Google Cloud project must have the **Google Calendar API enabled**. Authorize the intended test account with `https://www.googleapis.com/auth/calendar.events.readonly` (existing `calendar.readonly` also works); free/busy-only access cannot retrieve assignment-context event titles. If the OAuth consent app is in Testing, add that account as a test user. Obtain the refresh token through your existing OAuth authorization flow with offline access. See [Google's refresh-token documentation](https://developers.google.com/identity/protocols/oauth2/web-server#offline) and [Calendar scopes](https://developers.google.com/workspace/calendar/api/auth).

**Callback configuration:** TaskPilot's existing integration consumes tokens; it does not implement Google browser login or a local OAuth callback. No TaskPilot redirect URI is used by its refresh endpoint. The authorization tool that issues your tokens must use a callback registered for that same OAuth client. Do not configure an invented `/callback` route in this app. The Codex Google connector's sign-in does not supply tokens to the Python process.

Live direct refresh cannot be verified without the account's valid access token or the three refresh settings above. Calendar loading in demo/manual modes needs none of these. AI replies still require the existing NRP configuration and network connection.

## Scheduling and exports

Study hours, buffer time, block duration, and breaks are adjustable below the chat. Changes apply to the next request. Tasks are ordered by deadline. Recorded exact cutoff times are enforced; date-only records do not establish an exact official cutoff. Off-calendar commitments and task progress are also unknown. “After work” requires a matching calendar event title; unfamiliar employer names are not automatically classified as work.

**Download calendar blocks (.ics)** downloads events locally for explicit import. No Google events are created or updated automatically. Review the times before importing. Private-mode replies/transcripts may include event titles; use demo mode for anonymous, reproducible interview fixtures, or use the owner's calendar as authorized and document that choice. The private snapshot itself is never served as a static file.

## Presentation clicks

1. Run `python agent.py` and choose **2** for the dashboard.
2. Click **Use Demo Calendar**. Keep **December demo assignments** as the assignment source. The description shows the current fully booked date; all dates move with the conversation date.
3. Ask **“I have three hours today. Generate my study schedule around the demo calendar.”** Before December 8, the first task is Reading response, due December 8 at 5 PM Eastern. With default preferences, today has 10:30–11:45, 17:15–18:45 and 20:15–22:00 openings. The scheduler uses multiple openings when needed and shows any unallocated time.
4. Ask **“I now only have one hour today. Please update my study plan.”** Check that the budget is now one hour and that the current totals and before/after comparison reflect the new plan.
5. Optionally request two hours on the displayed fully booked ISO date. It must allocate no study blocks that day. Click **Try [next date] instead** to request the next known opening; work whose deadlines have passed stays unfinished. TaskPilot does not silently move a today-only request to another day or invent later deadlines.
6. Click **My Google Calendar**. The demo commitments and proposals clear. Click **Refresh Google Calendar** to exercise direct refresh. Without configured credentials you receive a clear setup error; choose **Manual availability**, then ask **“I have one hour tomorrow after 6 PM. Generate my study schedule.”** to continue planning without Google conflict checks.
7. Click **Present** for the existing larger layout, optionally **Fullscreen**. Demo events never enter `.local/calendar.json` or Google. Calendar export remains an explicit local `.ics` download under **View study blocks & calendar details**.

## Verification record — November 17, 2026

The existing two-agent workflow, scheduling allocation loop, assignment priority rules, interface components and dependencies were retained. Calendar source loading, token refresh/error handling, explicit manual mode and a small calendar-availability brief were changed. A follow-up opening offered on a future date now retains that date instead of sending the student back to “today.” Existing uncommitted dashboard work was preserved.

- **147 Python checks and 8 JavaScript checks pass.** Calendar-specific checks cover local-only demo loading, rolling dates, the fully booked day, an alternate-day plan, deadline enforcement, manual planning, malformed/stale snapshots, renewed/rejected credentials, HTTP/network failures, pagination, event filters, named timezones, all-day exclusive ends, DST, foreign-calendar midnight boundaries and retaining the previous snapshot on partial failure. Provider responses in auth tests were mocked; these do not establish live Google access.
- **Normal UI, real NRP/two-agent requests:** selected Use Demo Calendar, requested three hours, and observed Reading response 10:30–11:15 plus Graph traversal 11:25–11:45. The first assignment is due that night. A one-hour follow-up changed Graph traversal to 11:25–11:30; total focus 50 minutes plus a 10-minute break. All study blocks avoided busy events and their 15-minute buffers.
- **Busy-day UI:** November 19 had no openings and allocated zero minutes. The first run exposed misleading AI guidance despite the correct empty schedule. After adding explicit no-opening facts to the existing agent input, the next run explained the unavailable day and offered November 20. Clicking Try Fri, Nov 20 instead generated Team project draft blocks 08:00–08:50 and 09:00–09:45, before class at 10:00 and before the task's November 21 deadline: 95 minutes focus, 10 minutes break, 15 minutes unallocated. Earlier-deadline tasks remained unfinished.
- **Google failure/recovery UI:** switching to My Google Calendar cleared demo commitments and proposals. The saved snapshot was stale. Refresh reported missing credentials. Selecting Manual availability still generated Graph traversal practice for November 18, 18:00–18:50, from the request for one hour tomorrow after 6 PM.
- **Export UI:** Download calendar blocks (.ics) completed. The exported manual study block had `DTSTART:20261118T230000Z` and `DTEND:20261118T235000Z`, correctly representing 18:00–18:50 Eastern. No Google write was performed.

**Limits:** no Google access token or refresh credentials were configured, so live Google retrieval, account consent/project permissions and actual token renewal could not be exercised. The app has no OAuth login callback to test. AI narration still showed existing factual problems: one reply called proposed work already done and included stray JSON; other replies suggested past-deadline work or implied a Calendar lookup in manual mode. The checked schedule/timeline and manual-mode notice remained correct. The no-opening context improved that specific response but does not fix all agent narration failures. No new M3 ten-case evaluation or pass-rate improvement is claimed.
